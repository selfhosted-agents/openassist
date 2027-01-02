"""`core.sandbox.runner.client.run`: one command, over the socket, read back as a `RunnerResult` — and the
one thing this module decides on its own, a connection it could not make.
"""

from __future__ import annotations

import errno
import shutil
import socket
import tempfile
import threading
import time
from pathlib import Path

import pytest

from core.sandbox.runner import client as client_mod
from core.sandbox.runner import server as server_mod
from core.sandbox.runner.protocol import SOCKET_ENV


@pytest.fixture(autouse=True)
def _reset_boot_id_cache():
    """`boot_id()`'s cache is process-global state (`client_mod._cached_boot_id`, `client_mod._boot_id_generation`), so one test's fetch must not answer another's — the same reason `tests/runner/conftest.py` clears `_seen_nonces` between tests."""
    client_mod._cached_boot_id = ""
    client_mod._boot_id_generation = 0
    yield
    client_mod._cached_boot_id = ""
    client_mod._boot_id_generation = 0


@pytest.fixture
def listening():
    # See `tests/runner/test_server.py`'s own fixture for why this is not `tmp_path`.
    sock_dir = tempfile.mkdtemp(prefix="oa-rt-")
    sock_path = str(Path(sock_dir) / "runner.sock")
    thread = threading.Thread(target=server_mod.serve, args=(sock_path,), daemon=True)
    thread.start()
    try:
        # A connect probe: `bind()` makes the file before `listen()`, so the file alone is not ready.
        for _ in range(100):
            try:
                probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                probe.settimeout(0.1)
                probe.connect(sock_path)
                probe.close()
                break
            except OSError:
                time.sleep(0.02)
        else:
            raise RuntimeError("the runner never started accepting connections")
        yield sock_path
    finally:
        shutil.rmtree(sock_dir, ignore_errors=True)


def test_no_socket_configured_answers_runner_unavailable_without_touching_the_network(
        monkeypatch):
    monkeypatch.delenv(SOCKET_ENV, raising=False)
    result = client_mod.run("echo hi", cwd="/workspace", timeout_s=5.0, trace_id="t1")
    assert result.status == "runner_unavailable"
    assert result.exit is None
    assert SOCKET_ENV in result.output


def test_a_socket_path_with_nothing_listening_answers_runner_unavailable(tmp_path,
                                                                         monkeypatch):
    monkeypatch.setenv(SOCKET_ENV, str(tmp_path / "nothing-here.sock"))
    result = client_mod.run("echo hi", cwd="/workspace", timeout_s=5.0, trace_id="t1")
    assert result.status == "runner_unavailable"
    assert result.exit is None


def test_an_allowed_command_round_trips_and_the_output_is_decoded(listening, workspace,
                                                                  monkeypatch, mint_ticket):
    (workspace / "kept.txt").write_text("x")
    monkeypatch.setenv(SOCKET_ENV, listening)
    command = "ls -a"
    result = client_mod.run(command, cwd=workspace, timeout_s=10.0, trace_id="t1",
                            ticket=mint_ticket(command=command, cwd=str(workspace),
                                               trace_id="t1"))
    assert result.status == "ok"
    assert result.exit == 0
    assert "kept.txt" in result.output
    assert result.nonce, "an ok result carries no nonce for the agent to report"


def test_a_commands_own_timeout_comes_back_as_a_timeout_result(listening, workspace,
                                                                monkeypatch, mint_ticket):
    monkeypatch.setenv(SOCKET_ENV, listening)
    command = "sleep 5"
    result = client_mod.run(command, cwd=workspace, timeout_s=0.3, trace_id="t1",
                            ticket=mint_ticket(command=command, cwd=str(workspace),
                                               trace_id="t1"))
    assert result.status == "timeout"
    assert result.exit is None


def test_a_nonzero_exit_is_an_ok_result_the_model_reads_and_decides(listening, workspace,
                                                                    monkeypatch, mint_ticket):
    """A failing COMMAND is not a failing CALL — the runner ran it, and said so."""
    monkeypatch.setenv(SOCKET_ENV, listening)
    command = "exit 3"
    result = client_mod.run(command, cwd=workspace, timeout_s=10.0, trace_id="t1",
                            ticket=mint_ticket(command=command, cwd=str(workspace),
                                               trace_id="t1"))
    assert result.status == "ok"
    assert result.exit == 3


def test_no_ticket_at_all_is_refused_and_the_caller_reads_the_reason(listening, workspace,
                                                                     monkeypatch):
    monkeypatch.setenv(SOCKET_ENV, listening)
    result = client_mod.run("echo hi", cwd=workspace, timeout_s=10.0, trace_id="t1")
    assert result.status == "refused"
    assert result.reason == "no_ticket"


def test_a_stale_socket_file_is_rebound_not_refused(workspace, monkeypatch, mint_ticket):
    """A crashed previous runner leaves the socket file behind."""
    sock_dir = tempfile.mkdtemp(prefix="oa-rt-")
    try:
        sock_path = str(Path(sock_dir) / "runner.sock")
        # A plain file where the socket should be — the shape a crash leaves, close enough:
        # `serve()` unlinks whatever is there before it binds.
        stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        stale.bind(sock_path)
        stale.close()

        thread = threading.Thread(target=server_mod.serve, args=(sock_path,), daemon=True)
        thread.start()
        # A connect probe: the stale file already exists before `serve()` rebinds it.
        for _ in range(100):
            try:
                probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                probe.settimeout(0.1)
                probe.connect(sock_path)
                probe.close()
                break
            except OSError:
                time.sleep(0.02)
        else:
            raise RuntimeError("the rebound runner never started listening")
        monkeypatch.setenv(SOCKET_ENV, sock_path)
        command = "echo back"
        result = client_mod.run(command, cwd=workspace, timeout_s=5.0, trace_id="t1",
                                ticket=mint_ticket(command=command, cwd=str(workspace),
                                                   trace_id="t1"))
        assert result.status == "ok"
        assert result.output.strip() == "back"
    finally:
        shutil.rmtree(sock_dir, ignore_errors=True)


def test_an_enotconn_from_the_half_close_still_reads_the_reply(listening, workspace,
                                                                monkeypatch, mint_ticket):
    """Darwin raises `ENOTCONN` from `shutdown(SHUT_WR)` once the runner has already answered and closed its end (bsd semantics; Linux returns 0 in the same spot) — the reply is still sitting in this socket's receive buffer, so an unguarded `OSError` there used to report a clean round trip as `runner_unavailable` (the flake this wall is named for)."""
    monkeypatch.setenv(SOCKET_ENV, listening)

    def _raise_enotconn(self, *_a, **_k):
        raise OSError(errno.ENOTCONN, "Socket is not connected")

    monkeypatch.setattr(socket.socket, "shutdown", _raise_enotconn)
    command = "echo hi"
    result = client_mod.run(command, cwd=workspace, timeout_s=10.0, trace_id="t1",
                            ticket=mint_ticket(command=command, cwd=str(workspace),
                                               trace_id="t1"))
    assert result.status == "ok", result
    assert result.output.strip() == "hi"


def test_a_passing_twin_proves_the_half_close_still_fails_closed_with_no_reply(
        tmp_path, monkeypatch):
    """`shutdown` raising `ENOTCONN` is swallowed so a reply already in flight is not lost."""
    sock_dir = tempfile.mkdtemp(prefix="oa-rt-")
    try:
        sock_path = str(Path(sock_dir) / "runner.sock")
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(sock_path)
        server.listen(1)

        def accept_read_the_request_and_close_without_a_reply():
            # Drain the request before closing, or the kernel answers a reset on some platforms.
            conn, _addr = server.accept()
            with conn:
                conn.settimeout(5)
                request = b""
                while b"\n" not in request:
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    request += chunk

        thread = threading.Thread(target=accept_read_the_request_and_close_without_a_reply,
                                  daemon=True)
        thread.start()
        try:
            monkeypatch.setenv(SOCKET_ENV, sock_path)

            def _raise_enotconn(self, *_a, **_k):
                raise OSError(errno.ENOTCONN, "Socket is not connected")

            monkeypatch.setattr(socket.socket, "shutdown", _raise_enotconn)
            result = client_mod.run("echo hi", cwd="/workspace", timeout_s=5.0, trace_id="t1")
            assert result.status == "runner_unavailable"
            assert "no answer" in result.output, result
        finally:
            thread.join(timeout=5)
            server.close()
    finally:
        shutil.rmtree(sock_dir, ignore_errors=True)


# ---------------------------------------------------------- boot_id() --

def test_boot_id_asks_the_runner_and_matches_its_real_boot_id(listening, monkeypatch):
    from core.sandbox.runner import ticket as ticket_mod

    monkeypatch.setenv(SOCKET_ENV, listening)
    assert client_mod.boot_id() == ticket_mod.BOOT_ID


def test_boot_id_is_cached_so_a_second_call_makes_no_round_trip(listening, monkeypatch):
    monkeypatch.setenv(SOCKET_ENV, listening)
    first = client_mod.boot_id()
    # BREAK THE SOCKET: a second call that actually tried a round trip would reach nothing
    # and answer "", not the cached value — the only way this assertion can pass is the cache.
    monkeypatch.setenv(SOCKET_ENV, str(Path(listening).parent / "nothing-listens-here.sock"))
    assert client_mod.boot_id() == first


def test_refresh_true_asks_again_rather_than_trusting_the_cache(listening, monkeypatch):
    monkeypatch.setenv(SOCKET_ENV, listening)
    first = client_mod.boot_id()
    real_fetch = client_mod._fetch_boot_id
    calls = []

    def counting_fetch():
        calls.append(1)
        return real_fetch()

    monkeypatch.setattr(client_mod, "_fetch_boot_id", counting_fetch)
    second = client_mod.boot_id(refresh=True)
    assert calls == [1], "refresh=True did not ask the runner again"
    assert second == first, "the runner's own boot id did not change; only the ask should"


def test_boot_id_is_empty_with_no_socket_configured(monkeypatch):
    monkeypatch.delenv(SOCKET_ENV, raising=False)
    assert client_mod.boot_id() == ""


def test_boot_id_does_not_hold_its_lock_across_the_network_call(monkeypatch):
    """The fetch itself must not run under `_boot_id_lock`, or one slow or unreachable runner stalls every other concurrent caller."""
    release = threading.Event()

    def slow_fetch():
        release.wait(timeout=5)
        return "slow-boot-id"

    monkeypatch.setattr(client_mod, "_fetch_boot_id", slow_fetch)

    started = threading.Event()

    def runner():
        started.set()
        client_mod.boot_id()

    thread = threading.Thread(target=runner, daemon=True)
    thread.start()
    assert started.wait(timeout=2), "the background call never started"
    try:
        # Succeeds at once only if `boot_id()` released the lock before `_fetch_boot_id`.
        acquired = client_mod._boot_id_lock.acquire(timeout=1.0)
        assert acquired, "the lock was still held while a slow fetch was in flight"
        client_mod._boot_id_lock.release()
    finally:
        release.set()
        thread.join(timeout=5)


def test_a_failed_fetch_is_not_cached_so_the_next_call_retries(monkeypatch):
    """A failed fetch must not poison the cache: a runner that is not up yet (or between a restart and this process noticing) is retried next time, not remembered as boot-less for the rest of this process's life."""
    answers = iter(["", "real-boot-id"])
    monkeypatch.setattr(client_mod, "_fetch_boot_id", lambda: next(answers))
    assert client_mod.boot_id() == "", "a failed fetch produced a non-empty cache"
    assert client_mod.boot_id() == "real-boot-id", "an empty fetch was cached, starving a retry"


# ------------------------------------------------- boot-id cache generations --

def test_a_refresh_invalidates_the_disproven_id_before_it_fetches_again(monkeypatch):
    """`refresh=True` is itself the report that the cached value is wrong (a `wrong_boot` refusal)."""
    client_mod._cached_boot_id = "disproven-id"
    fetch_started = threading.Event()
    release = threading.Event()

    def slow_fetch():
        fetch_started.set()
        release.wait(timeout=5)
        return "new-id"

    monkeypatch.setattr(client_mod, "_fetch_boot_id", slow_fetch)
    thread = threading.Thread(target=lambda: client_mod.boot_id(refresh=True), daemon=True)
    thread.start()
    try:
        assert fetch_started.wait(timeout=2), "the refresh never reached its own fetch"
        assert client_mod._cached_boot_id == "", (
            "the disproven id was still cached while its own refresh was in flight")
    finally:
        release.set()
        thread.join(timeout=5)


def test_a_passing_twin_proves_an_ordinary_call_still_caches_its_own_fetch(monkeypatch):
    """A plain (non-refresh) call with an empty cache must still cache what it fetches."""
    monkeypatch.setattr(client_mod, "_fetch_boot_id", lambda: "fresh-id")
    assert client_mod.boot_id() == "fresh-id"
    assert client_mod._cached_boot_id == "fresh-id"


def test_an_older_in_flight_fetch_cannot_overwrite_a_newer_refresh(monkeypatch):
    """A plain call that found the cache empty can still be mid-fetch when a `wrong_boot` refresh starts and finishes first."""
    a_started = threading.Event()
    a_release = threading.Event()

    def slow_fetch():
        a_started.set()
        a_release.wait(timeout=5)
        return "stale-id"

    monkeypatch.setattr(client_mod, "_fetch_boot_id", slow_fetch)
    thread_a = threading.Thread(target=client_mod.boot_id, daemon=True)
    thread_a.start()
    try:
        assert a_started.wait(timeout=2), "the ordinary call never reached its own fetch"

        monkeypatch.setattr(client_mod, "_fetch_boot_id", lambda: "fresh-id")
        second = client_mod.boot_id(refresh=True)
        assert second == "fresh-id"
        assert client_mod._cached_boot_id == "fresh-id"

        a_release.set()
        thread_a.join(timeout=5)
        assert client_mod._cached_boot_id == "fresh-id", (
            "an older in-flight fetch overwrote the refresh's newer id")
    finally:
        a_release.set()
        thread_a.join(timeout=5)


def test_answers_is_none_with_no_runner_named_false_when_it_is_not_there_and_true_when_it_takes_a_connection(listening, monkeypatch, tmp_path):
    """What the agent's `/healthz` says of the runner (`core.cell.app`): a host with no runner lists none, a named runner that is gone is down, a live one is up."""
    monkeypatch.delenv(SOCKET_ENV, raising=False)
    assert client_mod.answers() is None
    monkeypatch.setenv(SOCKET_ENV, str(tmp_path / "gone.sock"))
    assert client_mod.answers() is False
    monkeypatch.setenv(SOCKET_ENV, listening)
    assert client_mod.answers() is True

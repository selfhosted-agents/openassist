"""`core.sandbox.runner.server`: the listener, and the one request handler under it."""

from __future__ import annotations

import base64
import errno
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

from core.sandbox.runner import protocol
from core.sandbox.runner import server as server_mod
from core.sandbox.runner.protocol import MAX_OUTPUT_BYTES


def _decode(reply: dict) -> str:
    return base64.b64decode(reply["output"] or "").decode()


# ------------------------------------------------------------------- handle_request --

def test_an_allowed_command_runs_and_the_output_is_base64(workspace, mint_ticket):
    (workspace / "kept.txt").write_text("x")
    command = "ls -a"
    reply = server_mod.handle_request(
        {"command": command, "cwd": str(workspace), "timeout_s": 10, "trace_id": "t1",
         "ticket": mint_ticket(command=command, cwd=str(workspace), trace_id="t1")})
    assert reply["status"] == "ok"
    assert reply["exit"] == 0
    assert "kept.txt" in _decode(reply)


def _activate(workspace) -> str:
    """A venv's `activate`, in miniature: it puts its own bin first on PATH, and `probe` is found there."""
    (workspace / "bin").mkdir(exist_ok=True)
    (workspace / "bin" / "probe").write_text("#!/bin/sh\necho FROM-THE-VENV\n")
    (workspace / "bin" / "probe").chmod(0o755)
    (workspace / "activate").write_text(f'PATH="{workspace}/bin:$PATH"\nexport PATH\n')
    return ". ./activate && probe"


def test_a_command_a_human_tapped_runs_unlocked_and_every_other_is_locked(workspace, mint_ticket):
    """The lock comes off for the signed `approved` claim and for nothing else."""
    command = _activate(workspace)
    for name, flag, worked in (("a tapped command", True, True), ("no flag", None, False), ("a false flag", False, False)):
        reply = server_mod.handle_request({"command": command, "cwd": str(workspace), "trace_id": "t-tap", "timeout_s": 20,
                                           "ticket": mint_ticket(command=command, cwd=str(workspace), trace_id="t-tap", approved=flag)})
        assert reply["status"] == "ok", (name, reply)
        assert (reply["exit"] == 0 and "FROM-THE-VENV" in _decode(reply)) is worked, (name, reply["exit"], _decode(reply))


def test_a_request_cannot_name_its_own_approval_and_a_forged_claim_breaks_the_signature(workspace, mint_ticket):
    """The flag is read from the signed body alone."""
    command = _activate(workspace)
    plain = mint_ticket(command=command, cwd=str(workspace), trace_id="t-forge")
    reply = server_mod.handle_request({"command": command, "cwd": str(workspace), "trace_id": "t-forge", "timeout_s": 20,
                                       "ticket": plain, "approved": True})
    assert reply["status"] == "ok" and reply["exit"] != 0 and "FROM-THE-VENV" not in _decode(reply), reply

    body, _, signature = mint_ticket(command=command, cwd=str(workspace), trace_id="t-forge2").partition(".")
    claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    claims["approved"] = True
    forged = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode() + "." + signature
    reply = server_mod.handle_request({"command": command, "cwd": str(workspace), "trace_id": "t-forge2", "timeout_s": 20, "ticket": forged})
    assert reply["status"] == "refused" and reply["reason"] == "bad_signature", reply


def test_a_command_past_its_timeout_comes_back_timeout(workspace, mint_ticket):
    command = "sleep 5"
    reply = server_mod.handle_request(
        {"command": command, "cwd": str(workspace), "timeout_s": 0.3, "trace_id": "t1",
         "ticket": mint_ticket(command=command, cwd=str(workspace), trace_id="t1")})
    assert reply["status"] == "timeout"
    assert reply["exit"] is None


def test_the_output_is_capped_the_same_as_before(workspace, mint_ticket):
    command = f"yes x | head -c {MAX_OUTPUT_BYTES + 40000}"
    reply = server_mod.handle_request(
        {"command": command, "cwd": str(workspace), "timeout_s": 10,
         "trace_id": "t1",
         "ticket": mint_ticket(command=command, cwd=str(workspace), trace_id="t1")})
    out = _decode(reply)
    assert "bytes from the middle are not kept" in out
    assert len(out.encode()) < MAX_OUTPUT_BYTES + 200


def test_a_blank_command_is_an_exception_and_nothing_runs(workspace):
    reply = server_mod.handle_request(
        {"command": "   ", "cwd": str(workspace), "timeout_s": 10, "trace_id": "t1"})
    assert reply["status"] == "exception"
    assert reply["exit"] is None


def test_a_popen_failure_carries_the_exception_text_as_the_reason(workspace, monkeypatch,
                                                                    mint_ticket):
    """A `Popen` failure's reply must carry its exception text in `reason`, same as `output`."""
    def _raise(*_a, **_k):
        raise OSError("no such file or directory: 'nonexistent-shell'")
    monkeypatch.setattr(server_mod, "run_shell", _raise)
    command = "anything"
    reply = server_mod.handle_request(
        {"command": command, "cwd": str(workspace), "timeout_s": 10, "trace_id": "t1",
         "ticket": mint_ticket(command=command, cwd=str(workspace), trace_id="t1")})
    assert reply["status"] == "exception"
    assert reply["nonce"]
    assert reply["reason"], reply
    assert reply["reason"] in _decode(reply)


@pytest.mark.parametrize("timeout_s", [float("nan"), float("inf"), float("-inf")])
def test_a_non_finite_timeout_is_an_exception_naming_the_field_and_nothing_runs(
        workspace, mint_ticket, timeout_s):
    """`json` round-trips NaN/Infinity, and either one reaching `communicate()` raises a non-`OSError` that killed the handler thread with no reply."""
    command = "true"
    reply = server_mod.handle_request(
        {"command": command, "cwd": str(workspace), "timeout_s": timeout_s, "trace_id": "t1",
         "ticket": mint_ticket(command=command, cwd=str(workspace), trace_id="t1")})
    assert reply["status"] == "exception"
    assert reply["exit"] is None
    assert "timeout_s" in _decode(reply)


def test_a_cwd_under_the_workspace_is_created_on_first_use(workspace, mint_ticket):
    sub = str(Path(workspace) / "runs" / "ab12cd34")
    assert not Path(sub).exists()
    resolved_sub = str(Path(sub).resolve())
    reply = server_mod.handle_request(
        {"command": "pwd", "cwd": sub, "timeout_s": 10, "trace_id": "t1",
         "ticket": mint_ticket(command="pwd", cwd=resolved_sub, trace_id="t1")})
    assert reply["status"] == "ok"
    assert Path(sub).is_dir()
    assert _decode(reply).strip() == resolved_sub


@pytest.mark.parametrize("escape", [
    "/etc",
    "/",
    "../../etc",
])
def test_a_cwd_outside_the_workspace_is_refused_including_dotdot(workspace, escape):
    reply = server_mod.handle_request(
        {"command": "pwd", "cwd": escape, "timeout_s": 10, "trace_id": "t1"})
    assert reply["status"] == "exception"
    assert "not under" in _decode(reply)


def test_the_cwd_refusal_names_the_configured_root_not_the_compile_time_default(
        workspace):
    """The refusal sentence names the effective workspace root."""
    reply = server_mod.handle_request(
        {"command": "pwd", "cwd": "/", "timeout_s": 10, "trace_id": "t1"})
    assert reply["status"] == "exception"
    assert f"is not under {workspace.resolve()}" in _decode(reply)


def test_the_commands_environment_is_named_and_nothing_else_rides_along(workspace,
                                                                        monkeypatch,
                                                                        mint_ticket):
    """Swap `named_env` for `{**os.environ, RUN_SHELL_ENV: trace_id}` in `handle_request` and this is the assertion that goes red."""
    monkeypatch.setenv("OPENASSIST_HOST_ADAPTER_CELL_TOKEN", "a-real-looking-bearer")
    monkeypatch.setenv("OPENASSIST_GATEWAY_TOKEN", "another-one")
    command = "env | sort"
    reply = server_mod.handle_request(
        {"command": command, "cwd": str(workspace), "timeout_s": 10, "trace_id": "t9",
         "ticket": mint_ticket(command=command, cwd=str(workspace), trace_id="t9")})
    out = _decode(reply)
    shell_added = {"PWD", "OLDPWD", "SHLVL", "_"}
    names = {line.split("=", 1)[0] for line in out.splitlines() if "=" in line}
    assert names - shell_added <= {"PATH", "HOME", "LANG", "TERM", "OPENASSIST_RUN_TRACE", "XDG_CONFIG_HOME", "XDG_CACHE_HOME",
                                   *protocol.USER_CONFIG}, names
    assert "OPENASSIST_RUN_TRACE=t9" in out
    assert "OPENASSIST_HOST_ADAPTER_CELL_TOKEN" not in out
    assert "OPENASSIST_GATEWAY_TOKEN" not in out
    assert "TERM=dumb" in out
    assert f"HOME={workspace / protocol.HOMES_DIR / protocol._home_key('t9')}" in out, "the run's own home, not the shared workspace root"


def _command_env(workspace, mint_ticket, trace="t9"):
    command = "env | sort"
    reply = server_mod.handle_request(
        {"command": command, "cwd": str(workspace), "timeout_s": 10, "trace_id": trace,
         "ticket": mint_ticket(command=command, cwd=str(workspace), trace_id=trace)})
    return {line.split("=", 1)[0]: line.split("=", 1)[1]
            for line in _decode(reply).splitlines() if "=" in line}


def test_a_runner_in_a_box_passes_its_command_the_proxy_and_the_bundle_and_nothing_else(
        workspace, monkeypatch, mint_ticket):
    """A box has no network card; the proxy and CA in its environment are a command's only way out."""
    from core.sandbox.runner.protocol import EGRESS_ENV, EGRESS_SWITCH_ENV
    monkeypatch.setenv(EGRESS_SWITCH_ENV, "1")
    for name in EGRESS_ENV:
        monkeypatch.setenv(name, "v-" + name)
    monkeypatch.setenv("OPENASSIST_GATEWAY_TOKEN", "another-one")
    monkeypatch.setenv("ALL_PROXY", "not-listed")
    env = _command_env(workspace, mint_ticket)
    for name in EGRESS_ENV:
        assert env.get(name) == "v-" + name, name
    assert EGRESS_SWITCH_ENV not in env
    assert "OPENASSIST_GATEWAY_TOKEN" not in env and "ALL_PROXY" not in env


def test_without_the_box_switch_a_proxy_in_the_runners_environment_goes_nowhere(
        workspace, monkeypatch, mint_ticket):
    """The host and container lanes: a runner whose own environment names a proxy hands a command nothing but PATH and LANG, as before the box lane existed."""
    from core.sandbox.runner.protocol import EGRESS_ENV
    for name in EGRESS_ENV:
        monkeypatch.setenv(name, "v-" + name)
    env = _command_env(workspace, mint_ticket)
    assert not (set(EGRESS_ENV) & set(env)), set(EGRESS_ENV) & set(env)


# ------------------------------------------------------------- the exec ticket --

def test_no_ticket_at_all_is_refused_and_nothing_runs(workspace):
    marker = workspace / "should-not-exist"
    reply = server_mod.handle_request(
        {"command": f"touch {marker}", "cwd": str(workspace), "timeout_s": 10,
         "trace_id": "t1"})
    assert reply["status"] == "refused"
    assert reply["reason"] == "no_ticket"
    assert not marker.exists(), "the command ran despite no ticket being presented"


def test_a_ticket_signed_for_a_different_command_is_refused_fingerprint_mismatch(
        workspace, mint_ticket):
    marker = workspace / "should-not-exist"
    reply = server_mod.handle_request(
        {"command": f"touch {marker}", "cwd": str(workspace), "timeout_s": 10,
         "trace_id": "t1",
         "ticket": mint_ticket(command="echo something-else", cwd=str(workspace),
                               trace_id="t1")})
    assert reply["status"] == "refused"
    assert reply["reason"] == "fingerprint_mismatch"
    assert not marker.exists()


def test_a_ticket_already_spent_is_refused_replayed(workspace, mint_ticket):
    """The same ticket's first presentation succeeds, which is what makes the second presentation's refusal a replay guard and not a ticket that never worked."""
    command = "echo hi"
    ticket = mint_ticket(command=command, cwd=str(workspace), trace_id="t1", nonce="once")
    first = server_mod.handle_request(
        {"command": command, "cwd": str(workspace), "timeout_s": 10, "trace_id": "t1",
         "ticket": ticket})
    assert first["status"] == "ok", first

    # THE EXACT SAME CALL AGAIN, so a mismatch on the command cannot be the reason this is
    # refused — only the nonce already being spent can be.
    second = server_mod.handle_request(
        {"command": command, "cwd": str(workspace), "timeout_s": 10,
         "trace_id": "t1", "ticket": ticket})
    assert second["status"] == "refused"
    assert second["reason"] == "replayed"


def test_an_ok_reply_carries_the_tickets_own_nonce_for_the_cell_to_report(workspace,
                                                                          mint_ticket):
    command = "echo hi"
    reply = server_mod.handle_request(
        {"command": command, "cwd": str(workspace), "timeout_s": 10, "trace_id": "t1",
         "ticket": mint_ticket(command=command, cwd=str(workspace), trace_id="t1",
                               nonce="n-report")})
    assert reply["status"] == "ok"
    assert reply["nonce"] == "n-report"


# -------------------------------------------------------------------------- serve() --

@pytest.fixture
def listening(workspace):
    # A short flat directory: `sun_path` caps near 104 bytes on macOS and `tmp_path` is deeper.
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


def _one_shot(sock_path: str, payload: dict | None, timeout: float = 5.0) -> bytes:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        sock.connect(sock_path)
        if payload is not None:
            sock.sendall((json.dumps(payload) + "\n").encode())
        try:
            # Darwin raises `ENOTCONN` once the server has answered and closed (the reply is buffered);
            # `core.sandbox.runner.client._half_close` swallows it for the same reason.
            sock.shutdown(socket.SHUT_WR)
        except OSError:
            pass
        chunks = []
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            chunks.append(chunk)
    return b"".join(chunks)


def test_the_socket_file_is_0660(listening):
    mode = os.stat(listening).st_mode & 0o777
    assert mode == 0o660, oct(mode)


def test_one_connection_runs_one_command_and_answers_one_line(listening, workspace,
                                                               mint_ticket):
    command = "echo hi"
    raw = _one_shot(listening, {"command": command, "cwd": str(workspace),
                                "timeout_s": 10, "trace_id": "t1",
                                "ticket": mint_ticket(command=command, cwd=str(workspace),
                                                      trace_id="t1")})
    reply = json.loads(raw.decode().strip())
    assert reply["status"] == "ok" and reply["exit"] == 0
    assert _decode(reply).strip() == "hi"


def test_a_bare_health_connect_gets_no_reply_and_the_server_keeps_serving(listening,
                                                                          workspace,
                                                                          mint_ticket):
    """`docker compose`'s healthcheck connects and disconnects without sending a line."""
    raw = _one_shot(listening, None)
    assert raw == b""
    # STILL SERVING, not wedged by the bare connect above.
    command = "echo still-alive"
    raw = _one_shot(listening, {"command": command, "cwd": str(workspace),
                                "timeout_s": 10, "trace_id": "t2",
                                "ticket": mint_ticket(command=command, cwd=str(workspace),
                                                      trace_id="t2")})
    reply = json.loads(raw.decode().strip())
    assert _decode(reply).strip() == "still-alive"


def test_a_non_finite_timeout_over_the_socket_still_gets_one_reply_line(listening,
                                                                       workspace,
                                                                       mint_ticket):
    command = "true"
    raw = _one_shot(listening, {"command": command, "cwd": str(workspace),
                                "timeout_s": float("nan"), "trace_id": "t1",
                                "ticket": mint_ticket(command=command, cwd=str(workspace),
                                                      trace_id="t1")})
    reply = json.loads(raw.decode().strip())
    assert reply["status"] == "exception"
    assert "timeout_s" in _decode(reply)


# ---------------------------------------- the {"boot": true} route --

def test_a_boot_request_answers_the_runners_own_boot_id(listening):
    raw = _one_shot(listening, {"boot": True})
    reply = json.loads(raw.decode().strip())
    assert reply == {"boot_id": server_mod.ticket_mod.BOOT_ID}


def test_a_boot_request_never_reaches_handle_request_or_a_concurrency_slot(listening,
                                                                           monkeypatch):
    def must_not_be_called(_payload):
        raise AssertionError("a boot request reached handle_request")

    monkeypatch.setattr(server_mod, "handle_request", must_not_be_called)
    raw = _one_shot(listening, {"boot": True})
    reply = json.loads(raw.decode().strip())
    assert reply == {"boot_id": server_mod.ticket_mod.BOOT_ID}


def test_a_passing_twin_proves_a_non_boolean_boot_value_is_not_the_boot_request(listening):
    """`"boot": "true"` (a string, not the JSON boolean) must fall through to the ordinary command path and be refused there."""
    raw = _one_shot(listening, {"boot": "true"})
    reply = json.loads(raw.decode().strip())
    assert "boot_id" not in reply
    assert reply["status"] == "exception"
    assert "needs a command" in _decode(reply)


# ----------------------------------------------------- the peer-credential wall (runner) --

def _serving_with(allowed: dict):
    sock_dir = tempfile.mkdtemp(prefix="oa-rp-")
    sock_path = str(Path(sock_dir) / "runner.sock")
    threading.Thread(target=server_mod.serve, args=(sock_path, allowed), daemon=True).start()
    for _ in range(100):
        try:
            probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            probe.connect(sock_path)
            probe.close()
            return sock_dir, sock_path
        except OSError:
            time.sleep(0.02)
    raise RuntimeError("the runner never started accepting connections")


def test_a_peer_at_a_uid_the_table_does_not_list_gets_nothing_from_the_runner():
    """Wrong uid: closed before a byte is read, so not even the boot id comes back."""
    sock_dir, path = _serving_with({"agent": os.getuid() + 1})
    try:
        assert _expect_refused(path, {"boot": True}) == b""
    finally:
        shutil.rmtree(sock_dir, ignore_errors=True)


def _expect_refused(path: str, payload: dict) -> bytes:
    """Read a connection the uid table refuses."""
    try:
        return _one_shot(path, payload)
    except (ConnectionResetError, BrokenPipeError):
        return b""
    except OSError as exc:
        if exc.errno != errno.ENOTCONN:
            raise
        return b""


def test_each_shape_of_the_refusal_race_reads_as_no_reply(monkeypatch):
    """Deterministic twin of the macOS flake above: every OS/timing shape of the refused peer's write racing the server's close (RST, EPIPE, ENOTCONN-on-recv) must read as 'the server answered nothing', and anything else must still raise so real failures stay loud."""
    this = sys.modules[__name__]

    def _raising(exc):
        def _shot(*_a, **_k):
            raise exc
        return _shot

    for exc in (ConnectionResetError("Connection reset by peer"),
                BrokenPipeError("Broken pipe"),
                OSError(errno.ENOTCONN, "Socket is not connected")):
        monkeypatch.setattr(this, "_one_shot", _raising(exc))
        assert _expect_refused("no-such-socket", {"boot": True}) == b"", exc

    monkeypatch.setattr(this, "_one_shot",
                        _raising(OSError(errno.ETIMEDOUT, "timed out")))
    with pytest.raises(OSError):
        _expect_refused("no-such-socket", {"boot": True})


def test_negative_control_the_listed_uid_is_answered():
    sock_dir, path = _serving_with({"agent": os.getuid()})
    try:
        assert "boot_id" in json.loads(_one_shot(path, {"boot": True}).decode())
    finally:
        shutil.rmtree(sock_dir, ignore_errors=True)

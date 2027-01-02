"""Live progress down the runner socket: `run_shell(on_output=)`, `protocol.Snapshots`, and the opt-
in `"stream": true` request.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import socket
import tempfile
import threading
import time
from pathlib import Path

import pytest

from core.sandbox.runner import client as client_mod
from core.sandbox.runner import server as server_mod
from core.sandbox.runner.protocol import SNAPSHOT_BYTES, SNAPSHOT_EVERY_S, SOCKET_ENV, Snapshots, run_shell

ENV = {"PATH": os.environ.get("PATH", "/usr/bin:/bin")}
#: Prints a numbered line every 0.1 s for about 1.5 s: enough for two or three snapshots and never one per line.
TICKING = "i=0; while [ $i -lt 15 ]; do echo line $i; i=$((i+1)); sleep 0.1; done"


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def test_a_snapshot_is_the_last_4_kib_at_most_twice_a_second_and_only_when_bytes_arrived():
    clock, sent = Clock(), []
    snap = Snapshots(lambda tail, total, lines: sent.append((tail, total, lines)), clock=clock)
    snap(b"a\n")
    assert sent == []                                       # inside the first interval: nothing yet
    clock.now += SNAPSHOT_EVERY_S
    snap(b"b\n")
    assert sent == [(b"a\nb\n", 4, 2)]
    clock.now += 0.1
    snap(b"x" * 10_000 + b"\n")
    assert len(sent) == 1                                   # rate-limited
    clock.now += SNAPSHOT_EVERY_S
    snap(b"")                                               # a quiet pipe flushes what is pending
    tail, total, lines = sent[-1]
    assert len(tail) == SNAPSHOT_BYTES and tail.endswith(b"x\n") and (total, lines) == (10_005, 3)
    clock.now += 5
    snap(b"")
    assert len(sent) == 2                                   # no new bytes, no snapshot


def test_run_shell_hands_on_output_the_stream_and_returns_the_same_raw(tmp_path):
    seen = []
    snap = Snapshots(lambda tail, total, lines: seen.append((time.monotonic(), tail, total, lines)))
    status, code, raw = run_shell(TICKING, cwd=tmp_path, env=ENV, timeout_s=30, on_output=snap)
    plain = run_shell(TICKING, cwd=tmp_path, env=ENV, timeout_s=30)
    assert (status, code, raw) == plain
    assert 2 <= len(seen) <= 4, seen
    assert all(b - a >= SNAPSHOT_EVERY_S - 0.01 for (a, *_), (b, *_) in zip(seen, seen[1:]))
    assert seen[-1][1] in raw and seen[-1][3] == seen[-1][1].count(b"\n") <= 15


def test_a_failing_on_output_never_fails_the_command(tmp_path):
    def boom(_chunk):
        raise RuntimeError("a watcher fell over")
    assert run_shell("echo hi", cwd=tmp_path, env=ENV, timeout_s=10, on_output=boom)[:2] == ("ok", 0)


# --------------------------------------------------------------------------- the socket ----

def test_without_the_flag_the_server_sends_nothing_but_the_reply(workspace, mint_ticket):
    lines = []
    reply = server_mod.handle_request({"command": TICKING, "cwd": str(workspace), "timeout_s": 30, "trace_id": "t1",
                                       "ticket": mint_ticket(command=TICKING, cwd=str(workspace), trace_id="t1")}, lines.append)
    assert lines == [] and reply["status"] == "ok"


def test_with_the_flag_the_server_sends_progress_lines_then_the_same_reply(workspace, mint_ticket):
    lines = []
    reply = server_mod.handle_request({"command": TICKING, "cwd": str(workspace), "timeout_s": 30, "trace_id": "t2", "stream": True,
                                       "ticket": mint_ticket(command=TICKING, cwd=str(workspace), trace_id="t2")}, lines.append)
    assert reply["status"] == "ok" and set(reply) == {"exit", "output", "status", "nonce"}
    assert lines and all(set(line) == {"progress", "bytes", "lines"} for line in lines)
    assert base64.b64decode(lines[-1]["progress"]).startswith(b"line 0\n")


class _Recorder:
    """A fake runner on a real socket: records the request bytes, then answers `progress` lines and a final reply."""

    def __init__(self, path: str, progress: list[dict]) -> None:
        self.path, self.progress, self.request = path, progress, b""
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(path)
        self.server.listen(1)
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self) -> None:
        conn, _ = self.server.accept()
        with conn:
            while not self.request.endswith(b"\n"):
                self.request += conn.recv(65536)
            for line in self.progress:
                conn.sendall((json.dumps(line) + "\n").encode())
            conn.sendall(b'{"exit": 0, "output": "' + base64.b64encode(b"done") + b'", "status": "ok", "nonce": "n"}\n')


@pytest.fixture
def sock_dir():
    path = tempfile.mkdtemp(prefix="oa-lp-")
    yield path
    shutil.rmtree(path, ignore_errors=True)


def test_the_client_request_is_byte_identical_without_on_output(sock_dir, monkeypatch):
    path = str(Path(sock_dir) / "r.sock")
    fake = _Recorder(path, [])
    monkeypatch.setenv(SOCKET_ENV, path)
    got = client_mod.run("echo hi", cwd="/workspace", timeout_s=5, trace_id="t", ticket="k")
    assert got.output == "done" and got.status == "ok"
    assert fake.request == (json.dumps({"command": "echo hi", "cwd": "/workspace", "timeout_s": 5, "trace_id": "t",
                                        "ticket": "k"}) + "\n").encode()


def test_the_client_streams_progress_to_on_output_and_reads_the_final_line(sock_dir, monkeypatch):
    path = str(Path(sock_dir) / "r.sock")
    fake = _Recorder(path, [{"progress": base64.b64encode(b"one\n").decode(), "bytes": 4, "lines": 1},
                            {"progress": base64.b64encode(b"one\ntwo\n").decode(), "bytes": 8, "lines": 2}])
    monkeypatch.setenv(SOCKET_ENV, path)
    seen = []
    got = client_mod.run("echo hi", cwd="/workspace", timeout_s=5, trace_id="t", ticket="k", on_output=lambda *a: seen.append(a))
    assert json.loads(fake.request)["stream"] is True
    assert seen == [(b"one\n", 4, 1), (b"one\ntwo\n", 8, 2)]
    assert (got.exit, got.output, got.status, got.nonce) == (0, "done", "ok", "n")

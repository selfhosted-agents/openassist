"""Ask the runner to run one command, over its socket, and read back one answer.

`run()` never raises on a connection failure: it is a `RunnerResult` with status `"runner_unavailable"`.
`boot_id()` asks the runner's `BOOT_ID` (a ticket binds to it), cached for the process's life and re-asked
on `wrong_boot`.
"""

from __future__ import annotations

import base64
import json
import os
import socket
import threading
from dataclasses import dataclass
from pathlib import Path

from core.sandbox.runner.protocol import SOCKET_ENV
from core.sandbox.runner.unpack import Unpacked
from core.runtime import in_container
from core.util import hops

__all__ = ["RunnerResult", "boot_id", "run", "cancel", "answers", "put", "unpack"]

#: Past the command's own timeout, so the socket never races the server's subprocess timeout.
CONNECT_GRACE_S = 10.0

#: A short fixed deadline: the boot id is a few bytes, never worth a command's timeout.
BOOT_ID_TIMEOUT_S = 5.0

#: What unpacking a repo may take: a large repo's tarball (about 100 MB) is hundreds of megabytes of files on a tmpfs.
UNPACK_TIMEOUT_S = 300.0


@dataclass(frozen=True)
class RunnerResult:
    exit: int | None
    #: Already decoded from the wire's base64 — the caller reads text, never bytes.
    output: str
    status: str  # "ok" | "timeout" | "exception" | "runner_unavailable" | "refused"
    #: Set on `"refused"` (the runner's code: `no_ticket`, `no_public_key`, `bad_signature`, `expired`,
    #: `fingerprint_mismatch`, `trace_mismatch`, `replayed`) and on `"exception"` (the `Popen` failure text).
    #: Empty on `"ok"` and `"timeout"`.
    reason: str = ""
    #: The ticket's nonce, so the caller reports this attempt to the gateway exactly once. Empty on a refusal.
    nonce: str = ""


def run(command: str, *, cwd: str | Path, timeout_s: float, trace_id: str,
        ticket: str = "", on_output=None) -> RunnerResult:
    """One command, run where the runner runs it; `cwd` and `trace_id` are carried, not interpreted. `ticket`
    is the sentinel's signed permission for this exact call; empty is refused `no_ticket`.

    `on_output(tail, total_bytes, total_lines)` asks for streaming and gets each progress snapshot; its
    failure never fails the call. Without it the request is byte-identical to a non-streaming one."""
    sock_path = os.environ.get(SOCKET_ENV)
    if not sock_path:
        return RunnerResult(None, f"{SOCKET_ENV} is not set", "runner_unavailable")
    request = {"command": command, "cwd": str(cwd), "timeout_s": timeout_s, "trace_id": trace_id, "ticket": ticket}
    if on_output is not None:
        request["stream"] = True
    payload = (json.dumps(request) + "\n").encode()
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout_s + CONNECT_GRACE_S)
            sock.connect(sock_path)
            _check_the_runner(sock)
            sock.sendall(payload)
            _half_close(sock)
            raw = _read_reply(sock) if on_output is None else _read_streamed(sock, on_output)
    except OSError as exc:
        return RunnerResult(None, f"{type(exc).__name__}: {exc}", "runner_unavailable")
    if not raw:
        return RunnerResult(None, "the runner closed the connection with no answer",
                            "runner_unavailable")
    try:
        reply = json.loads(raw)
    except (ValueError, TypeError):
        return RunnerResult(None, "the runner answered something that was not JSON",
                            "runner_unavailable")
    if not isinstance(reply, dict):
        return RunnerResult(None, "the runner's answer was not the shape this expects",
                            "runner_unavailable")
    try:
        output = base64.b64decode(reply.get("output") or "").decode(errors="replace")
    except (ValueError, TypeError):
        output = ""
    exit_code = reply.get("exit")
    return RunnerResult(exit_code if isinstance(exit_code, int) else None,
                        output, str(reply.get("status") or "exception"),
                        reason=str(reply.get("reason") or ""),
                        nonce=str(reply.get("nonce") or ""))


def put(path: str, data: bytes, *, trace_id: str = "", offset: int = 0, drop: bool = False, timeout_s: float = 60.0) -> str:
    """Write `data` at `offset` of `path` in a runner `sources/` folder (`server.handle_put`), or `drop` it;
    "" when done, else why. The one caller is `core.agent.fetchsource`."""
    sock_path = os.environ.get(SOCKET_ENV)
    if not sock_path:
        return f"{SOCKET_ENV} is not set"
    payload = (json.dumps({"put": True, "path": path, "trace_id": trace_id, "offset": offset, "drop": drop,
                           "data": base64.b64encode(data).decode("ascii")}) + "\n").encode()
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout_s)
            sock.connect(sock_path)
            _check_the_runner(sock)
            sock.sendall(payload)
            _half_close(sock)
            reply = json.loads(_read_reply(sock))
    except (OSError, ValueError, TypeError) as exc:
        return f"the runner could not be reached: {type(exc).__name__}"
    if not isinstance(reply, dict):
        return "the runner answered something this does not read"
    return "" if isinstance(reply.get("written"), int) else str(reply.get("error") or "the runner wrote nothing")


def unpack(path: str, *, trace_id: str = "", name: str = "", keep: bool = False, timeout_s: float = UNPACK_TIMEOUT_S) -> Unpacked:
    """Ask the runner to unpack `path`, a repo tarball in a `sources/` directory of its workspace, beside that directory (`server.handle_unpack`,
    `core.sandbox.runner.unpack`); the answer says the folder it made or why it made none. The one caller is `core.agent.fetchsource`."""
    sock_path = os.environ.get(SOCKET_ENV)
    if not sock_path:
        return Unpacked(error=f"{SOCKET_ENV} is not set")
    payload = (json.dumps({"unpack": True, "path": path, "trace_id": trace_id, "name": name, "keep": keep}) + "\n").encode()
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout_s)
            sock.connect(sock_path)
            _check_the_runner(sock)
            sock.sendall(payload)
            _half_close(sock)
            reply = json.loads(_read_reply(sock))
    except (OSError, ValueError, TypeError) as exc:
        return Unpacked(error=f"the runner could not be reached: {type(exc).__name__}")
    if not isinstance(reply, dict) or not (reply.get("error") or isinstance(reply.get("folder"), str)):
        return Unpacked(error="the runner answered something this does not read")
    if reply.get("error"):
        return Unpacked(error=str(reply["error"]))
    names = reply.get("dropped_names") if isinstance(reply.get("dropped_names"), list) else []
    return Unpacked(folder=reply["folder"], files=int(reply.get("files") or 0), dropped=int(reply.get("dropped") or 0),
                    dropped_names=tuple(str(n) for n in names))


def cancel(trace_id: str) -> int:
    """Tell the runner to kill every command this run has going, on a connection of its own (the command's is busy waiting for its answer).
    How many groups it took; 0 when there is no runner, it cannot be reached, or the run had none: a Stop must never fail for want of one."""
    sock_path = os.environ.get(SOCKET_ENV)
    if not sock_path or not trace_id:
        return 0
    payload = (json.dumps({"cancel": True, "trace_id": trace_id}) + "\n").encode()
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(BOOT_ID_TIMEOUT_S)
            sock.connect(sock_path)
            _check_the_runner(sock)
            sock.sendall(payload)
            _half_close(sock)
            reply = json.loads(_read_reply(sock))
    except (OSError, ValueError, TypeError):
        return 0
    taken = reply.get("cancelled") if isinstance(reply, dict) else 0
    return taken if isinstance(taken, int) and not isinstance(taken, bool) else 0


def answers(timeout_s: float = 1.0) -> bool | None:
    """Whether the runner takes a connection now: None when this process names no runner (the host lane, which runs commands itself), else True or False. A bare
    connect that sends nothing is the runner's own health check (`server.py`: no reply, and it goes on serving), so nothing runs and nothing is signed for it."""
    sock_path = os.environ.get(SOCKET_ENV)
    if not sock_path:
        return None
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout_s)
            sock.connect(sock_path)
            _check_the_runner(sock)
    except OSError:
        return False
    return True


def _check_the_runner(sock: socket.socket) -> None:
    """In a container, send nothing to a socket the table's runner uid does not hold. Raises
    an OSError, which both callers already read as "the runner is not there"."""
    if in_container():
        hops.verify_callee(sock, "runner")


def _half_close(sock: socket.socket) -> None:
    """Tell the runner this side has nothing left to send, best-effort.

    The reply is already complete (every payload ends in `\\n`). On Darwin `shutdown(SHUT_WR)` after the peer
    closed raises `ENOTCONN` with the reply still unread, so it is swallowed, not reported as
    `runner_unavailable`; kept so a slow runner still gets its EOF early.
    """
    try:
        sock.shutdown(socket.SHUT_WR)
    except OSError:
        pass


def _read_reply(sock: socket.socket) -> bytes:
    chunks: list[bytes] = []
    while True:
        chunk = sock.recv(65536)
        if not chunk:
            break
        chunks.append(chunk)
        if b"\n" in chunk:
            break
    return b"".join(chunks).split(b"\n", 1)[0]


def _read_streamed(sock: socket.socket, on_output) -> bytes:
    """The final line of a streamed reply, every progress line before it handed to `on_output` (`protocol.Snapshots`'s shape)."""
    buffer = b""
    while True:
        while b"\n" not in buffer:
            chunk = sock.recv(65536)
            if not chunk:
                return buffer
            buffer += chunk
        line, buffer = buffer.split(b"\n", 1)
        try:
            got = json.loads(line)
        except (ValueError, TypeError):
            return line
        if not (isinstance(got, dict) and "progress" in got):
            return line
        try:
            on_output(base64.b64decode(str(got["progress"])), int(got.get("bytes") or 0), int(got.get("lines") or 0))
        except Exception:                                                  # noqa: BLE001 - a watcher never fails the command
            pass


#: `boot_id()`'s cache, "" until a fetch succeeds; a failed fetch is never cached, so it is retried.
_boot_id_lock = threading.Lock()
_cached_boot_id = ""
#: Bumped when a `refresh=True` call disproves the cache; a fetch started before the bump never writes back.
_boot_id_generation = 0


def _fetch_boot_id() -> str:
    """One request for the runner's `BOOT_ID` over the `run()` socket; no ticket. "" on anything unusable
    (no socket, unreachable, a malformed answer): the set `run()` folds into `runner_unavailable`."""
    sock_path = os.environ.get(SOCKET_ENV)
    if not sock_path:
        return ""
    payload = (json.dumps({"boot": True}) + "\n").encode()
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(BOOT_ID_TIMEOUT_S)
            sock.connect(sock_path)
            _check_the_runner(sock)
            sock.sendall(payload)
            _half_close(sock)
            raw = _read_reply(sock)
    except OSError:
        return ""
    try:
        reply = json.loads(raw)
    except (ValueError, TypeError):
        return ""
    if not isinstance(reply, dict):
        return ""
    return str(reply.get("boot_id") or "")


def boot_id(*, refresh: bool = False) -> str:
    """The runner's boot id, cached for the process's life (it changes only on a restart).

    `refresh=True` is for `core.agent.bash` after `wrong_boot`, and for
    `core.agent.gate.guard_refuses_the_resume` before minting: a resumed tap is spent at `authorize`, so a
    stale id would burn it. "" when unreachable.

    The fetch is never made under `_boot_id_lock`, which guards only the cache, so one slow runner does not
    serialize every caller. A refresh clears the disproven value at once, and `_boot_id_generation` makes sure
    a fetch started before a refresh can never write back over a newer answer.
    """
    global _cached_boot_id, _boot_id_generation
    with _boot_id_lock:
        if refresh:
            _cached_boot_id = ""
            _boot_id_generation += 1
        elif _cached_boot_id:
            return _cached_boot_id
        my_generation = _boot_id_generation
    fetched = _fetch_boot_id()
    with _boot_id_lock:
        if fetched and _boot_id_generation == my_generation:
            _cached_boot_id = fetched
    return fetched

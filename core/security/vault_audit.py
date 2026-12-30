"""The vault's own custody trail: one durable, chained line per `get`/`put`/`delete`/`list`/`status`.

Fails the caller closed: for a credential store an unrecorded hand-over is the failure, so no
value reaches a model and no entry changes without a line (`docs/specs/3-gateway.md`, "The vault (hostd)"). Describing
surfaces leave `list`/`status` rows only when what they describe changed (`vault.revision`) and
otherwise read through `last_reads()`, which refuses a trail it could not append to, so an unread
trail never looks empty. A trail this process has seen non-empty is never created again
(`_SEEN_NON_EMPTY`): a cut one fails closed until restored, or a restart begins a new chain.
The chain mirrors the gateway's (`prev` is the previous line's SHA-256, a named genesis, an
existing tail continued), and every tail read and append holds an `fcntl.flock` on the file:
`openassist vault` (`core/cli/vault.py`) appends from a second process too.
"""

from __future__ import annotations

import contextvars
import fcntl
import json
import os
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TextIO

from core.security import audit as audit_mod
from core.util import shape
from core.util.fingerprint import sha256_hex

__all__ = ["VaultError", "VaultAuditUnavailable", "caller", "actor", "grant", "named",
           "UNNAMED", "CHAIN_GENESIS", "audit_path", "audit", "writable", "audit_trail", "trail_view", "last_reads",
           "trail_head"]


class VaultError(RuntimeError):
    """The store refused. The message names the path and never the value.

    One type for every backend: every caller's recovery is to name the unreachable secret and stop.
    """


class VaultAuditUnavailable(VaultError):
    """The custody log would not take a row, so the call that would have produced one does not finish.

    A subclass of `VaultError`, so generic handlers still catch it; hostd's routes catch it first and
    answer a fixed 503 (`vault-audit-unavailable`): "the log is down" is not "this credential is bad".
    """


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def audit_path() -> Path:
    """The vault's own append-only log, beside the gateway's.

    A file, not an `events` row: hostd holds no database, and both processes can append to a file.
    """
    return audit_mod.vault_audit_dir() / "vault.jsonl"


#: Who is asking, set once per request by hostd's `authorize()` to `"<scope>:<METHOD> <route path>"`,
#: so every store call that request makes is attributed without threading a caller string. Empty
#: outside hostd (the CLI runs as a person at a terminal).
caller: contextvars.ContextVar[str] = contextvars.ContextVar("caller", default="")

#: WHO the access is for and WHAT AUTHORIZED IT, set beside `caller` by `named()`. `actor` is the
#: service the hop table named (or the turn's principal, the box, the terminal's user); `grant` is
#: the policy block or credential that opened the route (`services.vault.console>bearer:full`). A
#: row carries both beside `by` (the route), so "who read this name, under which grant" is one line.
actor: contextvars.ContextVar[str] = contextvars.ContextVar("actor", default="")
grant: contextvars.ContextVar[str] = contextvars.ContextVar("grant", default="")

#: Written when nothing named the caller. A row is never blank: an access nobody attributed is
#: itself the finding, and a wall drives every in-tree caller to prove none of them writes this.
UNNAMED = "unnamed"


def named(by: str, who: str, because: str) -> None:
    """Name the caller of every vault access this request or command goes on to make."""
    caller.set(by)
    actor.set(who)
    grant.set(because)

#: The `prev` of the first line this chain writes: the gateway's `audit.ChainGenesis` value, for a
#: separate chain. A string, not `""`, so an empty field never reads as a legitimate start.
CHAIN_GENESIS = "genesis"

#: Thread-level, taken before the file is opened: `flock` locks an open file description, so two
#: threads' `open()` calls would not exclude each other. `flock` covers the cross-process case
#: (the CLI appending in the same container), which is also why the last line is never cached.
_CHAIN_LOCK = threading.Lock()

#: The trails (by path) this process has seen non-empty, added under `_CHAIN_LOCK`, never removed. `audit()`
#: creates only a trail not in it and writes only into one with bytes: a trail deleted or emptied under a running
#: process would otherwise restart from genesis and hide the cut. A fresh process starts a new chain on purpose
#: (`docs/running/README.md`, "A cut custody trail").
_SEEN_NON_EMPTY: set[str] = set()


#: The audit chain's own line hash (`core.security.audit._line_hash`), so the shape of this chain is the gateway's and not a second design.
_line_hash = sha256_hex


def _segments(handle: TextIO) -> Iterator[str]:
    """The open file's lines as `read().splitlines()` would split them, one physical line in memory at a time.

    The trail only grows, so no reader may hold more than a line plus what it returns
    (`tests/security/test_vault_audit_bounded.py`). It stops at the first end of file: the walks
    take no lock, and a row another process is writing would otherwise read as a break.
    """
    for physical in handle:
        yield from physical.splitlines()
        if not physical.endswith("\n"):
            return


def _pread_exact(fd: int, size: int, offset: int) -> bytes:
    """`size` bytes at `offset`, reading on after a short read. A file that ended early (it shrank under a writer
    that ignores the lock) is an `OSError`: a row chained to a spliced tail is worse than no row."""
    pieces, got = [], 0
    while got < size:
        piece = os.pread(fd, size - got, offset + got)
        if not piece:
            raise OSError(f"the custody log ended {size - got} bytes short of where it was being read")
        pieces.append(piece)
        got += len(piece)
    return b"".join(pieces)


def _ends_in_newline(fd: int) -> bool:
    """True for an empty file or one whose last byte is a newline. False means the last line was torn (a crash
    mid-write), and the next row must start on a line of its own."""
    size = os.fstat(fd).st_size
    return size == 0 or _pread_exact(fd, 1, size - 1) == b"\n"


def _last_line(fd: int, block: int = 4096) -> str:
    """The last non-blank line of the file open as `fd`, read backwards in doubling blocks, or "" for a file with none."""
    end = os.fstat(fd).st_size
    tail = b""
    while end > 0:
        start = max(0, end - block)
        tail = _pread_exact(fd, end - start, start) + tail
        end = start
        segments = tail.decode("utf-8", errors="replace").splitlines()
        for segment in reversed(segments if end == 0 else segments[1:]):
            if segment.strip():
                return segment
        block *= 2
    return ""


def _no_create(path: str, flags: int) -> int:
    """An `opener` for `open()` that drops `O_CREAT`: the file `a+` would have made is a cut trail started again."""
    return os.open(path, flags & ~os.O_CREAT)


def _cut(target: Path, why: str) -> VaultAuditUnavailable:
    return VaultAuditUnavailable(
        f"the custody log at {target} {why}, and this process has seen it with rows in it. Refusing to start a new "
        f"chain over a cut one. Put the trail back, or restart this process to begin a new chain on purpose "
        f"(docs/running/README.md, \"A cut custody trail\").")


def _seen(fd: int, target: Path) -> None:
    """Record that this process has seen `target` with bytes in it. Takes `_CHAIN_LOCK`: never call it holding it."""
    if os.fstat(fd).st_size:
        with _CHAIN_LOCK:
            _SEEN_NON_EMPTY.add(str(target))


def _open_trail() -> int:
    """A descriptor on the trail, opened as `audit()` opens it (`a+`) minus the create, or `VaultAuditUnavailable`.

    One open is both the check and the read, so nothing can cut the trail in between. A trail this
    process saw with rows that is empty now is refused like a missing one.
    """
    target = audit_path()
    try:
        fd = os.open(target, os.O_RDWR | os.O_APPEND)
    except OSError as exc:
        raise VaultAuditUnavailable(
            f"the custody log at {target} cannot take a row: {type(exc).__name__}: {exc}. Refusing rather "
            f"than answering from a trail nobody could read or append to.") from exc
    try:
        _seen(fd, target)
        if not os.fstat(fd).st_size and str(target) in _SEEN_NON_EMPTY:
            raise _cut(target, "has been emptied")
    except BaseException:
        os.close(fd)
        raise
    return fd


def audit(action: str, mount: str, path: str, *, outcome: str = "ok", by: str = "",
          who: str = "", because: str = "") -> None:
    """One durable line per custody event, chained to the one before it. No parameter here can take
    a value, which is the only reliable way to keep one out of a log.

    Writes and every `get` are always audited (a read key has left the vault). Polling surfaces ask
    `revision`/`revisions` first and call `list`/`status` only on change. The last line is read fresh
    under the append lock on every call, since this process is not the only writer. Raises
    `VaultAuditUnavailable` when the row cannot be written. A trail this process has seen non-empty
    is never created again nor written into once empty: both are a cut.
    """
    target = audit_path()
    resolved_by = by or caller.get()
    # The request's own name wins over a store's default (`who`/`because`): an admission check run
    # inside a hostd request is that request's access, not "core".
    resolved_who, resolved_because = actor.get() or who or UNNAMED, grant.get() or because or UNNAMED
    with _CHAIN_LOCK:
        key = str(target)
        try:
            if key in _SEEN_NON_EMPTY:
                try:
                    handle = open(target, "a+", encoding="utf-8", errors="replace", opener=_no_create)
                except FileNotFoundError:
                    raise _cut(target, "is gone") from None
            else:
                shape.ensure_folder(target.parent)
                handle = open(target, "a+", encoding="utf-8", errors="replace")
            with handle:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
                try:
                    if os.fstat(handle.fileno()).st_size:
                        _SEEN_NON_EMPTY.add(key)
                    elif key in _SEEN_NON_EMPTY:
                        raise _cut(target, "has been emptied")
                    last = _last_line(handle.fileno())
                    prev = _line_hash(last) if last else CHAIN_GENESIS
                    line = json.dumps({"ts": _now_iso(), "action": action, "mount": mount,
                                       "path": path, "outcome": outcome, "by": resolved_by,
                                       "actor": resolved_who, "grant": resolved_because,
                                       "prev": prev})
                    # O_APPEND lands the write at the real end atomically; the lock orders the read.
                    # A tail with no newline is a crash mid-write, so the row starts its own line
                    # rather than gluing onto the torn one and vanishing while the chain verifies.
                    handle.write(("" if _ends_in_newline(handle.fileno()) else "\n") + line + "\n")
                    handle.flush()
                    _SEEN_NON_EMPTY.add(key)
                finally:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except VaultAuditUnavailable:
            raise
        except Exception as exc:                                          # noqa: BLE001
            raise VaultAuditUnavailable(
                f"the custody log at {target} would not take a row for {action} {mount}/"
                f"{path}: {type(exc).__name__}: {exc}. Refusing rather than proceeding "
                f"unmonitored."
            ) from exc


def _walk(limit: int, keep: Callable[[dict], bool] | None = None
          ) -> tuple[deque[tuple[int, int, dict]], int, int | None, int | None]:
    """One streaming pass over the trail: `(newest, rows, break_at, break_pos)`, holding `limit` records at most.

    `newest` is the last `limit` parseable records `keep` accepts, each `(position among the rows, file line,
    record)`; `rows` counts every parseable line. `break_at`/`break_pos` locate the first break (None when the
    chain holds); the position indexes rows, so blank or bad lines cannot shift a verdict. Walks the whole file
    (a tamper lives in the prefix a limit would skip) without holding it. A missing file is no rows; an
    unreadable one raises `VaultAuditUnavailable`.
    """
    target = audit_path()
    newest: deque[tuple[int, int, dict]] = deque(maxlen=max(limit, 0))
    rows, prev_hash = 0, CHAIN_GENESIS
    break_at: int | None = None
    break_pos: int | None = None
    chained_yet = False  # once a `prev` has been seen, a line without one is a break, not history
    try:
        with target.open("r", encoding="utf-8", errors="replace") as handle:
            _seen(handle.fileno(), target)
            for index, line in enumerate(_segments(handle)):
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    record = None
                if not isinstance(record, dict):
                    prev_hash = _line_hash(line)
                    continue             # a torn final line on a crash, or JSON that is no row, is not a reason to stop
                has_prev = record.get("prev") is not None
                if break_at is None:
                    if has_prev:
                        if record["prev"] != prev_hash:
                            break_at, break_pos = index + 1, rows
                    elif chained_yet:
                        # A line with no `prev` is history only before the chain starts; stripping the
                        # field is the cheapest tamper there is.
                        break_at, break_pos = index + 1, rows
                chained_yet = chained_yet or has_prev
                prev_hash = _line_hash(line)
                if keep is None or keep(record):
                    newest.append((rows, index + 1, record))
                rows += 1
    except FileNotFoundError:
        return deque(), 0, None, None
    except OSError as exc:
        raise VaultAuditUnavailable(
            f"the custody log at {target} exists but could not be read: {type(exc).__name__}: {exc}."
        ) from exc
    return newest, rows, break_at, break_pos


def writable() -> None:
    """Raise `VaultAuditUnavailable` unless the trail could take a row right now; write none.

    `audit()`'s open without `O_CREAT`: a missing trail is a cut one, and creating it would hide it
    from the anchor. A caller that also reads the trail uses `last_reads` instead.
    """
    os.close(_open_trail())


def audit_trail(limit: int = 50) -> tuple[dict, ...]:
    """The most recent custody events, newest last, chain verified while reading.

    Returns the newest `limit` rows for display. The first break, if any, rides along as one more
    row, `{"break_at": <line no>}`, so `openassist vault audit` can print it without a second pass.
    """
    newest, _, break_at, _ = _walk(limit)
    trail = [record for _, _, record in newest]
    if break_at is not None:
        trail = [*trail, {"break_at": break_at}]
    return tuple(trail)


def trail_view(limit: int, *, mount: str | None = None, path: str | None = None) -> dict:
    """`{rows, lines, break_at}` for the console's access log: the newest `limit` rows that match, newest first.

    Each row carries `line` and `linked` (true only when the next row's `prev` confirms its hash; the last row of an
    unbroken log is confirmed by the anchored head). The break is decided over parsed rows, never file lines.
    `mount`/`path` narrow to one credential; `lines` counts every parseable row. Leaves no row.
    """
    newest, lines, break_at, break_pos = _walk(
        limit, lambda r: (mount is None or r.get("mount") == mount) and (path is None or r.get("path") == path))
    first_unlinked = None if break_pos is None else max(break_pos - 1, 0)
    rows = [{**r, "line": n, "linked": first_unlinked is None or i < first_unlinked} for i, n, r in newest]
    return {"rows": rows[::-1], "lines": lines, "break_at": break_at}


def last_reads() -> dict[tuple[str, str], str]:
    """`(mount, name) -> ts` of the last `get` that handed a value out, for the metadata endpoint.

    Unverified (`audit_trail` verifies). One open is the check and the read (`_open_trail`); a trail that is
    missing, unreadable, unappendable or fails mid-read raises, since `{}` would show every credential unused.
    """
    seen: dict[tuple[str, str], str] = {}
    fd = _open_trail()
    try:
        handle = os.fdopen(fd, "r", encoding="utf-8", errors="replace")
    except BaseException:
        os.close(fd)
        raise
    try:
        with handle:
            for line in _segments(handle):
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(row, dict) and row.get("action") == "get" and row.get("outcome") == "ok":
                    seen[(str(row.get("mount")), str(row.get("path")))] = str(row.get("ts") or "")
    except OSError as exc:
        raise VaultAuditUnavailable(
            f"the custody log at {audit_path()} could not be read: {type(exc).__name__}: {exc}.") from exc
    return seen


def trail_head(at: int = 0) -> dict:
    """`{"lines", "head", "at_hash"}`: how long the trail is and what its last line hashes to, for the
    console's external anchor (`core/security/vault_anchor.py`).

    `head` is the last line's SHA-256 (genesis when empty), the next row's `prev`. `at_hash` is line `at`'s
    hash (None past the end or at 0), so an earlier anchor can be rechecked. Read under the writers' shared
    lock; a missing file is empty, other failures raise. Not a custody access: it leaves no row.
    """
    lines, last, at_hash = 0, "", None
    target = audit_path()
    try:
        with _CHAIN_LOCK, target.open("r", encoding="utf-8", errors="replace") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_SH)
            try:
                if os.fstat(handle.fileno()).st_size:
                    _SEEN_NON_EMPTY.add(str(target))
                for line in _segments(handle):
                    if line.strip():
                        lines, last = lines + 1, line
                        if lines == at:
                            at_hash = _line_hash(line)
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except FileNotFoundError:
        pass
    return {"lines": lines, "head": _line_hash(last) if lines else CHAIN_GENESIS, "at_hash": at_hash}

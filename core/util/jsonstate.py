"""One JSON file on a volume: read through a cache keyed on stat, written under a lock by an atomic replace.

`JsonState` is a path (resolved per call: the data directory is set per instance and per test) plus how the file is spelled;
`raw` and `view` are the same cache for a caller that has only a path. A read stats the file and trusts a cached copy only while
`(st_mtime_ns, st_ctime_ns, st_size, st_ino, st_dev)` is unchanged: no timer, so a reader on a decision path costs one `stat` and never
a stale allow. The change time is in the key because a tool can put an old mtime back (`cp -p`, `touch -r`) and only the kernel's
ctime moves then. A copy read while the file's mtime is under `RACY_NS` old is not trusted next time (an in-place
rewrite of the same size inside one clock tick leaves the stat key unmoved); a write by this process drops the entry.
ONE CLOCK: reader and filesystem timestamps agree within `RACY_NS` (named Docker volumes); keep decision state off NFS, SMB or host binds. `write` is `atomic_write_bytes` under
`file_lock` (an `flock` on a file beside it, across threads and processes, nested in the thread that holds it); a read-modify-write
holds `locked()` around both halves. `tests/architecture/test_one_json_state_helper.py` names the lock and rename users left.
"""

from __future__ import annotations

import collections
import contextlib
import fcntl
import json
import os
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from core.util import shape
from core.util.atomic import atomic_write_bytes

__all__ = ["JsonState", "RACY_NS", "file_lock", "forget", "forget_all", "raw", "view", "write_bytes"]

#: A copy read from a file whose mtime is younger than this is read again next time (see the module's note on freshness). Two seconds
#: covers a filesystem whose timestamps are that coarse; a file untouched for longer than that is cached.
RACY_NS = 2_000_000_000

#: Files kept parsed at once: a bound on a long run of tests or instances, not on anything one process reads (a dozen files).
_MAX_ENTRIES = 256


class _Entry:
    __slots__ = ("stamp", "data", "trusted", "parsed")

    def __init__(self, stamp: tuple[int, int, int, int, int], data: bytes, trusted: bool, parsed: tuple[Any] | None = None) -> None:
        self.stamp, self.data, self.trusted, self.parsed = stamp, data, trusted, parsed


_entries: collections.OrderedDict[str, _Entry] = collections.OrderedDict()
_guard = threading.Lock()


def _stamp(key: str) -> tuple[int, int, int, int, int] | None:
    try:
        seen = os.stat(key)
    except FileNotFoundError:
        return None
    return seen.st_mtime_ns, seen.st_ctime_ns, seen.st_size, seen.st_ino, seen.st_dev


def forget(path: Path) -> None:
    """Drop the cached copy of `path`, so the next read opens the file."""
    with _guard:
        _entries.pop(os.fspath(path), None)


def forget_all() -> None:
    """Drop every cached copy: for a test that counts opens from a cold start."""
    with _guard:
        _entries.clear()


def raw(path: Path) -> bytes | None:
    """The bytes of the file at `path`, or None when there is no such file; any other `OSError` is raised.

    The same bytes object comes back for as long as the file is unchanged, so a function cached on its argument (`lru_cache`) is cached
    on the file's content."""
    key = os.fspath(path)
    stamp = _stamp(key)
    if stamp is None:
        forget(path)
        return None
    with _guard:
        hit = _entries.get(key)
        if hit is not None and hit.trusted and hit.stamp == stamp:
            _entries.move_to_end(key)
            return hit.data
    began = time.time_ns()
    try:
        with open(key, "rb") as handle:
            data = handle.read()
    except FileNotFoundError:
        forget(path)
        return None
    trusted = began - max(stamp[0], stamp[1]) > RACY_NS        # both: a tool can put an old mtime back, and only the ctime is then young
    with _guard:
        prior = _entries.get(key)
        # The same bytes read again keep their object and what was parsed from it.
        same = prior is not None and prior.stamp == stamp and prior.data == data
        kept = prior.data if same else data
        _entries[key] = _Entry(stamp, kept, trusted, prior.parsed if same else None)
        _entries.move_to_end(key)
        while len(_entries) > _MAX_ENTRIES:
            _entries.popitem(last=False)
    return kept


def view(path: Path, default: Any = None) -> Any:
    """The file parsed as JSON, or `default` when there is no such file; `ValueError` when it is not UTF-8 JSON, `OSError` when it cannot be read.

    The SAME object comes back to every reader while the file is unchanged: read it, never change it. `JsonState.read` is the copy."""
    data = raw(path)
    if data is None:
        return default
    key = os.fspath(path)
    with _guard:
        hit = _entries.get(key)
        if hit is not None and hit.data is data and hit.parsed is not None:
            return hit.parsed[0]
    value = json.loads(data.decode("utf-8"))
    with _guard:
        hit = _entries.get(key)
        if hit is not None and hit.data is data:
            hit.parsed = (value,)
    return value


def write_bytes(path: Path, data: bytes) -> None:
    """`data` as the file at `path`, whole or not at all (`atomic_write_bytes`), and the cached copy dropped. The caller holds the lock a read-modify-write needs."""
    atomic_write_bytes(path, data)
    forget(path)


_held = threading.local()


@contextlib.contextmanager
def file_lock(path: Path, *, nofollow: bool = False) -> Iterator[None]:
    """An exclusive advisory lock on the file at `path` (made, with its folder, in the folder's shape), held across threads and processes.

    Nested in the thread that holds it, it waits for nothing (two `flock`s on two descriptors of one file would wait on each other).
    `nofollow` refuses a lock file that is a link (a folder an agent can write)."""
    key = os.fspath(path)
    held = getattr(_held, "paths", None)
    if held is None:
        held = _held.paths = set()
    if key in held:
        yield
        return
    shape.ensure_folder(path.parent)
    flags = os.O_RDWR | os.O_CREAT | os.O_APPEND | (os.O_NOFOLLOW if nofollow else 0)
    descriptor = os.open(path, flags, shape.modes(path.parent)[1])
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        held.add(key)
        try:
            yield
        finally:
            held.discard(key)
    finally:
        os.close(descriptor)                      # closing releases the lock


class JsonState:
    """One JSON file: `where()` is its path now, `lock` the lock file beside it (default `<file>.lock`, `nofollow` refuses one that is a link), the rest how a write spells it."""

    def __init__(self, where: Callable[[], Path], *, lock: Callable[[], Path] | None = None, nofollow: bool = False, indent: int | None = None,
                 compact: bool = False, sort_keys: bool = False, newline: bool = False) -> None:
        self._where, self._lock, self._nofollow = where, lock, nofollow
        self._dump = {"indent": indent, "sort_keys": sort_keys, "separators": (",", ":") if compact else None}
        self._newline = newline

    def path(self) -> Path:
        return self._where()

    def lock_path(self) -> Path:
        return self._lock() if self._lock is not None else self.path().with_suffix(".lock")

    def raw(self) -> bytes | None:
        """The file's bytes (see `raw`)."""
        return raw(self.path())

    def view(self, default: Any = None) -> Any:
        """The file parsed, shared with every other reader: read it, never change it (see `view`)."""
        return view(self.path(), default)

    def read(self, default: Any = None) -> Any:
        """A copy of the file parsed, which the caller may change; `default` when there is no such file."""
        data = self.raw()
        return default if data is None else json.loads(data.decode("utf-8"))

    def encode(self, value: Any) -> bytes:
        return (json.dumps(value, **self._dump) + ("\n" if self._newline else "")).encode()

    def locked(self) -> contextlib.AbstractContextManager[None]:
        """The lock a read-modify-write holds around both halves."""
        return file_lock(self.lock_path(), nofollow=self._nofollow)

    def write(self, value: Any) -> None:
        """`value` as the file, whole or not at all, under the lock."""
        with self.locked():
            write_bytes(self.path(), self.encode(value))

    def delete(self) -> bool:
        """Remove the file under the lock: True when there was one."""
        target = self.path()
        with self.locked():
            try:
                target.unlink()
            except FileNotFoundError:
                return False
        forget(target)
        return True

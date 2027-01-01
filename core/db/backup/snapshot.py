"""`deploy/backup.sh`'s archive, and `deploy/restore.sh`'s last step for a database it put back.

`python -I -m core.db.backup.snapshot ROOT VOLUME...` writes a tar of each `ROOT/VOLUME` to standard output, each SQLite
database as SQLite's own copy (a byte copy of a live one is torn) without its `-wal`, `-shm` and `-journal`, and never
`archive.NEVER`. The walk holds descriptors, as `volumes.py` does (`O_NOFOLLOW`, metadata and bytes from one open file),
so a note swapped for a link to `../secrets/.vault-key` stops the backup; a database's path must name the opened file
before and after its copy. A link goes in as a link, which `restore.sh` refuses.

`--settle ROOT` reads the archive's member names on standard input after `restore.sh` extracted them, and removes each
journal the archive did not hold beside a database it put back: SQLite would replay it onto the restored pages.
"""

from __future__ import annotations

import errno
import hashlib
import os
import posixpath
import sqlite3
import stat
import sys
import tarfile
import tempfile
import time
from contextlib import closing
from pathlib import Path
from typing import BinaryIO, Iterable, Iterator

from core.db.backup.archive import NEVER

__all__ = ["COMPANIONS", "copy_database", "is_database", "settle", "write"]

#: The first 16 bytes of every SQLite database file.
MAGIC = b"SQLite format 3\x00"
#: The files SQLite keeps beside a database while it is open or after it was not closed cleanly.
COMPANIONS = ("-wal", "-shm", "-journal")
#: How long a read waits for a rollback-mode writer to release its lock before the backup stops.
BUSY_S = 10.0
_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
#: `O_NONBLOCK` so that a pipe put where a file was is opened, measured as no file and refused, not waited on.
_FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


def is_database(path: Path) -> bool:
    """Whether `path` is a regular file that starts as a SQLite database does; a link is never one."""
    try:
        if not path.is_file() or path.is_symlink():
            return False
        with open(path, "rb") as handle:
            return handle.read(len(MAGIC)) == MAGIC
    except OSError:
        return False


def _companion_of(path: Path) -> bool:
    return any(path.name.endswith(c) and is_database(path.with_name(path.name[: -len(c)])) for c in COMPANIONS)


def _sha256(path: Path) -> bytes:
    with open(path, "rb") as handle:
        return hashlib.file_digest(handle, "sha256").digest()


def _open(uri: str, mode: str) -> sqlite3.Connection:
    reader = sqlite3.connect(f"{uri}?{mode}", uri=True, timeout=BUSY_S)
    try:
        reader.execute("SELECT count(*) FROM sqlite_master").fetchone()   # opening is lazy: this is the open
    except sqlite3.Error:
        reader.close()
        raise
    return reader


def _copy(reader: sqlite3.Connection, target: Path) -> None:
    target.unlink(missing_ok=True)
    with closing(reader), closing(sqlite3.connect(target)) as copy:
        reader.backup(copy)


def copy_database(source: Path, target: Path) -> None:
    """A whole copy of the database at `source` in `target`, made through SQLite without writing to `source`.

    The volume is mounted read-only. SQLite reads a WAL database there only while its `-shm` exists, which it does while
    a writer has it open. A database no process holds has no `-wal` to miss, so it is read `immutable`, which takes no
    lock: hostd opens `spend.db` for one call and closes it, and a call that lands meanwhile changes pages under the read
    and leaves no `-wal` to show for it. So that copy counts only if the file's bytes are the same after it as before it
    and no journal is there; else the copy is made again, for up to `BUSY_S`.

    Never `immutable` beside a `-journal`: that is a rollback-mode writer mid-transaction, waited on for `BUSY_S`, or
    one that was killed, whose hot journal only a writer can replay; `immutable` would copy its half-written pages."""
    uri = source.resolve().as_uri()
    journal, wal = (source.with_name(source.name + c) for c in ("-journal", "-wal"))
    deadline = time.monotonic() + BUSY_S
    while True:
        try:
            reader = _open(uri, "mode=ro")
        except sqlite3.OperationalError as exc:
            if journal.exists():
                raise sqlite3.OperationalError(
                    f"{source.name} has an unfinished transaction in {journal.name}: start the stack once so its "
                    f"writer replays it, then back up again ({exc})") from None
            stopped: sqlite3.Error = exc
        else:
            return _copy(reader, target)
        if not wal.exists():
            before, torn = _sha256(source), None
            try:
                _copy(_open(uri, "immutable=1"), target)
            except sqlite3.DatabaseError as exc:
                torn = exc
            if not wal.exists() and not journal.exists() and _sha256(source) == before:
                if torn is not None:
                    raise torn
                return None
            stopped = sqlite3.OperationalError(f"{source.name} kept changing while it was copied")
        if time.monotonic() >= deadline:
            raise stopped
        time.sleep(0.01)   # the writer's call is a few milliseconds


def _changed(arc: str) -> OSError:
    return OSError(f"{arc} changed while it was read: back up again once nothing is moving files")


class _Reader:
    """Reads exactly `size` bytes from an open descriptor, so a file that shrank under the copy stops the archive."""

    def __init__(self, fd: int) -> None:
        self._fd = fd

    def read(self, n: int = -1) -> bytes:
        return os.read(self._fd, n if n >= 0 else 1 << 20)


def _entries(root: Path, volume: str) -> Iterator[tuple[str, int, int, str, os.stat_result]]:
    """(archive name, folder descriptor, entry descriptor or -1 for a link, its name in that folder, its fstat): the
    volume's folder, then everything under it, folders before what they hold, in name order, never through a link.
    Only the volume's own folder (the stack's mount) is followed. A descriptor is valid until the next entry."""
    top = os.open(root / volume, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    parent = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        yield volume, parent, top, volume, os.fstat(top)
        yield from _within(top, volume)
    finally:
        os.close(top)
        os.close(parent)


def _within(here: int, arc: str) -> Iterator[tuple[str, int, int, str, os.stat_result]]:
    for name in sorted(os.listdir(here)):
        try:
            mode = os.stat(name, dir_fd=here, follow_symlinks=False).st_mode
        except FileNotFoundError:
            continue
        path = f"{arc}/{name}"
        if stat.S_ISLNK(mode):
            yield path, here, -1, name, os.stat(name, dir_fd=here, follow_symlinks=False)
            continue
        if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
            continue
        try:
            fd = os.open(name, _DIR if stat.S_ISDIR(mode) else _FILE, dir_fd=here)
        except FileNotFoundError:
            continue
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.ENOTDIR, errno.ENXIO, errno.EISDIR):
                raise _changed(path) from None
            raise
        try:
            info = os.fstat(fd)
            if stat.S_IFMT(info.st_mode) != stat.S_IFMT(mode):
                raise _changed(path)
            yield path, here, fd, name, info
            if stat.S_ISDIR(info.st_mode):
                yield from _within(fd, path)
        finally:
            os.close(fd)


def _names(path: Path, info: os.stat_result) -> bool:
    """Whether `path`, resolved from the root as SQLite resolves it, is the file the walk opened."""
    try:
        now = os.stat(path)
    except OSError:
        return False
    return stat.S_ISREG(now.st_mode) and (now.st_dev, now.st_ino) == (info.st_dev, info.st_ino)


def _member(arc: str, st: os.stat_result, kind: bytes, link: str = "") -> tarfile.TarInfo:
    member = tarfile.TarInfo(arc)
    member.type, member.linkname = kind, link
    member.mode, member.uid, member.gid, member.mtime = stat.S_IMODE(st.st_mode), st.st_uid, st.st_gid, int(st.st_mtime)
    member.size = st.st_size if kind == tarfile.REGTYPE else 0
    return member


def write(root: Path, volumes: Iterable[str], out: BinaryIO) -> int:
    """The archive of `volumes` under `root`, streamed to `out`; answers how many databases went in as SQLite's copies."""
    copied = 0
    with tempfile.TemporaryDirectory(prefix="snapshot.") as scratch, \
            tarfile.open(fileobj=out, mode="w|", format=tarfile.GNU_FORMAT) as archive:
        for volume in volumes:
            for arc, here, fd, name, st in _entries(root, volume):
                if arc in NEVER or _companion_of(root / arc):
                    continue
                if fd < 0:
                    archive.addfile(_member(arc, st, tarfile.SYMTYPE, os.readlink(name, dir_fd=here)))
                elif stat.S_ISDIR(st.st_mode):
                    archive.addfile(_member(arc, st, tarfile.DIRTYPE))
                elif os.pread(fd, len(MAGIC), 0) == MAGIC:
                    copy = Path(scratch) / "copy"
                    if not _names(root / arc, st):
                        raise _changed(arc)
                    copy_database(root / arc, copy)
                    if not _names(root / arc, st):
                        raise _changed(arc)
                    member = _member(arc, st, tarfile.REGTYPE)
                    member.size = copy.stat().st_size
                    with open(copy, "rb") as handle:
                        archive.addfile(member, handle)
                    copy.unlink()
                    copied += 1
                else:
                    archive.addfile(_member(arc, st, tarfile.REGTYPE), _Reader(fd))
    return copied


def settle(root: Path, members: Iterable[str]) -> list[str]:
    """Remove each journal the archive did not hold beside a database it put back; answers what was removed."""
    held = {posixpath.normpath(name.strip()) for name in members if name.strip()}
    removed = []
    for name in sorted(held):
        if not is_database(root / name):
            continue
        for companion in COMPANIONS:
            leftover = root / (name + companion)
            if name + companion not in held and leftover.is_file() and not leftover.is_symlink():
                leftover.unlink()
                removed.append(name + companion)
    return removed


def main(argv: list[str]) -> int:
    if argv[:1] == ["--settle"] and len(argv) == 2:
        for name in settle(Path(argv[1]), sys.stdin.read().splitlines()):
            print(f"restore: removed {name}, the journal of the database that file replaced", file=sys.stderr)
        return 0
    if len(argv) < 2 or argv[0].startswith("-"):
        print("usage: python -m core.db.backup.snapshot ROOT VOLUME...  |  --settle ROOT < member-names", file=sys.stderr)
        return 2
    try:
        write(Path(argv[0]), argv[1:], sys.stdout.buffer)
    except (OSError, sqlite3.Error, tarfile.TarError) as exc:
        print(f"backup: the archive did not finish: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

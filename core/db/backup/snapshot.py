"""`deploy/backup.sh`'s archive, and `deploy/restore.sh`'s last step for a database it put back.

`python -I -m core.db.backup.snapshot ROOT VOLUME...` writes a tar of each `ROOT/VOLUME` to standard output, as
`tar -C ROOT -cf - VOLUME...` would, but for two things:

- **A SQLite database is copied by SQLite, never read file by file.** Its pages are split between the file and its
  `-wal`, which the writer checkpoints at any moment, so a byte copy of a live database is torn or fails half way
  (`File removed before we read it`). Each one goes in as a copy made with SQLite's backup API, under its own name,
  owner, mode and time, and its `-wal`, `-shm` and `-journal` stay out.
- **`archive.NEVER` stays out**, as everywhere else a backup is made.

`python -I -m core.db.backup.snapshot --settle ROOT` reads an archive's member names on standard input, after
`restore.sh` extracted it with the stack down: beside each database the archive put back, a `-wal`, `-shm` or
`-journal` the archive did not hold is a leftover of the database it replaced, which SQLite would replay onto the
restored pages. It is removed. A database the archive did not hold keeps its own.
"""

from __future__ import annotations

import os
import sqlite3
import sys
import tarfile
import tempfile
from contextlib import closing
from pathlib import Path
from typing import BinaryIO, Iterable

from core.db.backup.archive import NEVER

__all__ = ["COMPANIONS", "copy_database", "is_database", "settle", "write"]

#: The first 16 bytes of every SQLite database file.
MAGIC = b"SQLite format 3\x00"
#: The files SQLite keeps beside a database while it is open or after it was not closed cleanly.
COMPANIONS = ("-wal", "-shm", "-journal")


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


def copy_database(source: Path, target: Path) -> None:
    """A whole copy of the database at `source` in `target`, made through SQLite without writing to `source`.

    The volume is mounted read-only. SQLite reads a WAL database there only while its `-shm` exists, which it does while
    the writer has it open. A database no process holds has no `-wal` to miss, so it is read `immutable`; if a writer
    opened it meanwhile (its `-wal` is there afterwards), the copy is made again the first way."""
    uri = source.resolve().as_uri()
    for attempt in range(2):
        if attempt == 0:
            try:
                reader = sqlite3.connect(f"{uri}?mode=ro", uri=True)
                reader.execute("SELECT count(*) FROM sqlite_master").fetchone()   # opening is lazy: this is the open
            except sqlite3.OperationalError:
                if source.with_name(source.name + "-wal").exists():
                    raise
                reader = sqlite3.connect(f"{uri}?immutable=1", uri=True)
                immutable = True
            else:
                immutable = False
        else:
            reader = sqlite3.connect(f"{uri}?mode=ro", uri=True)
            immutable = False
        target.unlink(missing_ok=True)
        with closing(reader), closing(sqlite3.connect(target)) as copy:
            reader.backup(copy)
        if not (immutable and source.with_name(source.name + "-wal").exists()):
            return
    raise sqlite3.OperationalError(f"{source.name} changed while it was copied")


def _walk(root: Path, volume: str) -> Iterable[Path]:
    """The volume's folder, then everything under it, folders before what they hold, in name order; links are not followed."""
    top = root / volume
    yield top
    for folder, dirs, files in os.walk(top):
        dirs.sort()
        here = Path(folder)
        for name in sorted([*dirs, *files]):
            yield here / name


def write(root: Path, volumes: Iterable[str], out: BinaryIO) -> int:
    """The archive of `volumes` under `root`, streamed to `out`; answers how many databases went in as SQLite's copies."""
    copied = 0
    with tempfile.TemporaryDirectory(prefix="snapshot.") as scratch, \
            tarfile.open(fileobj=out, mode="w|", format=tarfile.GNU_FORMAT) as archive:
        for volume in volumes:
            for path in _walk(root, volume):
                arcname = path.relative_to(root).as_posix()
                if arcname in NEVER or _companion_of(path):
                    continue
                info = archive.gettarinfo(str(path), arcname=arcname)
                if info.isreg() and is_database(path):
                    copy = Path(scratch) / "copy.db"
                    copy_database(path, copy)
                    info.size = copy.stat().st_size
                    with open(copy, "rb") as handle:
                        archive.addfile(info, handle)
                    copy.unlink()
                    copied += 1
                elif info.isreg():
                    with open(path, "rb") as handle:
                        archive.addfile(info, handle)
                else:
                    archive.addfile(info)
    return copied


def settle(root: Path, members: Iterable[str]) -> list[str]:
    """Remove each journal the archive did not hold beside a database it put back; answers what was removed."""
    held = {name.rstrip("/") for name in members if name.strip()}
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

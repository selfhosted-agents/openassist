"""`deploy/backup.sh`'s archive of a running stack: each SQLite database is SQLite's own copy, never read file by file
while its writer checkpoints, and a restore of it is whole (`core/db/backup/snapshot.py`)."""

from __future__ import annotations

import io
import os
import re
import sqlite3
import stat
import subprocess
import sys
import tarfile
import threading
from pathlib import Path

import pytest

from core.db.backup import snapshot
from core.db.backup.archive import NEVER

REPO = Path(__file__).resolve().parents[2]
VOLUMES = ("secrets", "memory", "memwrite", "policy")


def _tree(root: Path) -> Path:
    for volume in VOLUMES:
        (root / volume).mkdir(parents=True)
    (root / "memory" / "MEMORY.md").write_text("# notes\n")
    (root / "memory" / "people").mkdir()
    (root / "memory" / "people" / "mara.md").write_text("Mara keeps bees.\n")
    os.symlink("people/mara.md", root / "memory" / "mara")
    (root / "secrets" / ".vault-key").write_bytes(b"k" * 32)
    os.chmod(root / "secrets" / ".vault-key", 0o600)
    for name in NEVER:
        (root / name).write_text("{}")
    (root / "policy" / "policy-overlay.json").write_text('{"allow": []}')
    return root / "secrets" / "spend.db"


def _open_wal(db: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE IF NOT EXISTS spent (id INTEGER PRIMARY KEY, cents INTEGER, note BLOB)")
    conn.commit()
    return conn


class _Writer(threading.Thread):
    """hostd's part: a commit after a commit, a checkpoint every few, until stopped."""

    def __init__(self, db: Path) -> None:
        super().__init__(daemon=True)
        self.conn, self.stop, self.rows, self.error = _open_wal(db), threading.Event(), 0, None
        self.moved = threading.Condition()

    def commits(self, rows: int) -> bool:
        """Wait for `rows` commits in all; False if the writer failed or could not commit for a minute."""
        with self.moved:
            self.moved.wait_for(lambda: self.rows >= rows or self.error is not None, timeout=60)
        return self.rows >= rows and self.error is None

    def run(self) -> None:
        try:
            while not self.stop.is_set():
                self.conn.execute("INSERT INTO spent (cents, note) VALUES (?, ?)", (self.rows, os.urandom(1500)))
                self.conn.commit()
                with self.moved:
                    self.rows += 1
                    self.moved.notify_all()
                if self.rows % 25 == 0:
                    self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except Exception as exc:  # noqa: BLE001 - reported by the test
            with self.moved:
                self.error = exc
                self.moved.notify_all()


def _archive_while_writing(root: Path, db: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[bytes, int]:
    """The archive, and how many rows were committed before it began. The backup's read is held open until the writer has committed
    beside it, so the overlap is made, not hoped for: a backup that locks the writer out fails here."""
    writer = _Writer(db)
    passed: list[bool] = []

    class Reader(sqlite3.Connection):
        def backup(self, target, **kwargs):  # noqa: ANN001, ANN003, ANN202
            self.execute("BEGIN")
            self.execute("SELECT count(*) FROM spent").fetchone()   # BEGIN takes no lock until the first read
            passed.append(writer.commits(writer.rows + 2))          # two: the first may have been on its way already
            super().backup(target, **kwargs)
            self.execute("COMMIT")

    connect, out = sqlite3.connect, io.BytesIO()
    writer.start()
    try:
        assert writer.commits(200), writer.error
        before = writer.rows
        with monkeypatch.context() as patch:
            patch.setattr(snapshot.sqlite3, "connect", lambda *args, **kwargs: connect(*args, factory=Reader, **kwargs))
            assert snapshot.write(root, VOLUMES, out) == 1
    finally:
        writer.stop.set()
        writer.join()
        writer.conn.close()
    assert writer.error is None and passed == [True], "the writer kept writing through the backup"
    return out.getvalue(), before


def _restore_flags() -> list[str]:
    """`restore.sh`'s excludes. Its `--overwrite --anchored` are GNU tar's, which the image runs; a Mac's tar has neither."""
    body = "\n".join(ln for ln in (REPO / "deploy" / "restore.sh").read_text(encoding="utf-8").splitlines() if not ln.lstrip().startswith("#"))
    return [f"--exclude={n}" for n in re.findall(r"--exclude=(\S+)", body)]


def test_a_backup_of_a_database_being_written_restores_whole(tmp_path, monkeypatch):
    db = _tree(tmp_path / "live")
    data, before = _archive_while_writing(tmp_path / "live", db, monkeypatch)
    names = tarfile.open(fileobj=io.BytesIO(data)).getnames()
    assert "secrets/spend.db" in names
    assert not [n for n in names if n.endswith(snapshot.COMPANIONS)], "no -wal, -shm or -journal: the copy is whole on its own"
    assert not set(NEVER) & set(names)

    restored = tmp_path / "restored"
    restored.mkdir()
    (tmp_path / "file.tar").write_bytes(data)
    subprocess.run(["tar", "-xf", str(tmp_path / "file.tar"), *_restore_flags(), "-C", str(restored)], check=True)
    with sqlite3.connect(restored / "secrets" / "spend.db") as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        rows = conn.execute("SELECT count(*), max(cents) FROM spent").fetchone()
    assert rows[0] >= before and rows[1] == rows[0] - 1, "every row committed before the copy, none torn"
    assert (restored / "memory" / "people" / "mara.md").read_text() == "Mara keeps bees.\n"
    assert os.readlink(restored / "memory" / "mara") == "people/mara.md", "a link stays a link"
    assert stat.S_IMODE((restored / "secrets" / ".vault-key").stat().st_mode) == 0o600
    assert stat.S_IMODE((restored / "secrets" / "spend.db").stat().st_mode) == stat.S_IMODE(db.stat().st_mode)


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root reads a folder whatever its mode")
def test_a_database_no_process_holds_on_a_read_only_folder_is_copied_too(tmp_path):
    """A stopped stack: no `-wal`, and the volume mounted read-only, where SQLite cannot open it the usual way."""
    db = _tree(tmp_path / "v")
    conn = _open_wal(db)
    conn.execute("INSERT INTO spent (cents) VALUES (7)")
    conn.commit()
    conn.close()
    assert not db.with_name("spend.db-wal").exists()
    os.chmod(db.parent, 0o555)
    try:
        snapshot.copy_database(db, tmp_path / "copy.db")
    finally:
        os.chmod(db.parent, 0o755)
    with sqlite3.connect(tmp_path / "copy.db") as copy:
        assert copy.execute("SELECT cents FROM spent").fetchall() == [(7,)]


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root reads a folder whatever its mode")
@pytest.mark.parametrize("when", ["open", "backup"])
def test_a_database_written_and_closed_while_it_is_read_is_copied_again_not_torn(tmp_path, monkeypatch, when):
    """hostd opens `spend.db` for one call and closes it, so a running stack's database is often at rest when the backup looks. A call
    that lands during the read leaves no `-wal` behind it, only other pages; one that is still open leaves the `-wal`."""
    db = _tree(tmp_path / "v")
    conn = _open_wal(db)
    conn.execute("CREATE INDEX by_cents ON spent(cents)")
    conn.executemany("INSERT INTO spent (cents, note) VALUES (1, ?)", [(os.urandom(1500),)] * 50)
    conn.commit()
    conn.close()
    connect, calls = sqlite3.connect, []

    def a_call(closes: bool) -> None:
        calls.append(connect(db))
        db.parent.chmod(0o755)
        calls[-1].execute("UPDATE spent SET cents = 2")
        calls[-1].execute("INSERT INTO spent (cents, note) VALUES (2, ?)", (os.urandom(90_000),))
        calls[-1].commit()
        if closes:
            calls[-1].close()
            db.parent.chmod(0o555)

    class Reader(sqlite3.Connection):
        def backup(self, target, **kwargs):  # noqa: ANN001, ANN003, ANN202
            if when == "backup" and not calls:
                a_call(closes=True)
            super().backup(target, **kwargs)

    def opened(target, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        if when == "open" and "mode=ro" in str(target) and not calls:
            a_call(closes=False)   # its `-wal` is there by the time the refusal of this open is looked at
            raise sqlite3.OperationalError("unable to open database file")
        return connect(target, *args, factory=Reader, **kwargs)

    db.parent.chmod(0o555)
    try:
        with monkeypatch.context() as patch:
            patch.setattr(snapshot.sqlite3, "connect", opened)
            snapshot.copy_database(db, tmp_path / "copy.db")
    finally:
        db.parent.chmod(0o755)
        calls[0].close()
    with sqlite3.connect(tmp_path / "copy.db") as copy:
        assert copy.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert copy.execute("SELECT cents, count(*) FROM spent GROUP BY cents").fetchall() == [(2, 51)]


def test_a_restore_drops_the_old_journal_beside_a_database_it_put_back_and_no_other(tmp_path):
    root = tmp_path / "v"
    (root / "secrets").mkdir(parents=True)
    for name in ("spend.db", "other.db"):
        conn = _open_wal(root / "secrets" / name)
        conn.close()
    (root / "secrets" / "spend.db-wal").write_bytes(b"old frames")
    (root / "secrets" / "spend.db-shm").write_bytes(b"old index")
    (root / "secrets" / "other.db-wal").write_bytes(b"its own frames")
    (root / "secrets" / "notes.txt-wal").write_bytes(b"not a journal: notes.txt is no database")
    (root / "secrets" / "notes.txt").write_text("x")
    removed = snapshot.settle(root, ["secrets/", "secrets/spend.db", "secrets/notes.txt"])
    assert removed == ["secrets/spend.db-wal", "secrets/spend.db-shm"]
    assert (root / "secrets" / "other.db-wal").exists() and (root / "secrets" / "notes.txt-wal").exists()


def test_a_journal_the_archive_held_is_kept(tmp_path):
    """A file `backup.sh` made before this held the journal with its database: tar put both back together."""
    root = tmp_path / "v"
    (root / "secrets").mkdir(parents=True)
    _open_wal(root / "secrets" / "spend.db").close()
    (root / "secrets" / "spend.db-wal").write_bytes(b"frames from the same backup")
    assert snapshot.settle(root, ["secrets/spend.db", "secrets/spend.db-wal"]) == []


def test_the_command_writes_the_archive_to_standard_output_and_says_how_it_is_used(tmp_path):
    _tree(tmp_path / "v")
    done = subprocess.run([sys.executable, "-I", "-m", "core.db.backup.snapshot", str(tmp_path / "v"), *VOLUMES],
                          cwd=REPO, capture_output=True, check=False)
    assert done.returncode == 0, done.stderr
    assert "memory/MEMORY.md" in tarfile.open(fileobj=io.BytesIO(done.stdout)).getnames()
    assert snapshot.main([]) == 2 and snapshot.main(["--settle"]) == 2


_KILLED_WRITER = """
import os, sqlite3, sys
conn = sqlite3.connect(sys.argv[1], isolation_level=None)
conn.execute("PRAGMA journal_mode=DELETE")
conn.execute("PRAGMA cache_size=1")
conn.execute("CREATE TABLE spent (id INTEGER PRIMARY KEY, note BLOB)")
conn.executemany("INSERT INTO spent (note) VALUES (?)", [(b"c" * 2000,)] * 50)
conn.execute("BEGIN")
conn.executemany("UPDATE spent SET note = ? WHERE id = ?", [(b"u" * 2000, i) for i in range(1, 51)])
os._exit(0)
"""


def _hot_journal(folder: Path) -> Path:
    """A rollback-mode database whose writer was killed mid-transaction: its pages half written, its `-journal` hot.

    A process of its own: SQLite may share one page cache among a process's connections, and a connection another test left
    open then gives this one room to keep its pages in memory, so nothing is half written and the journal is not hot."""
    db = folder / "crashed" / "spend.db"
    db.parent.mkdir()
    subprocess.run([sys.executable, "-I", "-c", _KILLED_WRITER, str(db)], check=True)
    assert b"u" * 1000 in db.read_bytes(), "the killed writer's pages reached the file"
    return db


def test_a_hot_rollback_journal_stops_the_copy_instead_of_reading_its_half_written_pages(tmp_path):
    db = _hot_journal(tmp_path)
    assert db.with_name("spend.db-journal").stat().st_size > 0
    os.chmod(db.parent, 0o555)
    try:
        with pytest.raises(sqlite3.OperationalError, match="unfinished transaction in spend.db-journal"):
            snapshot.copy_database(db, tmp_path / "copy.db")
    finally:
        os.chmod(db.parent, 0o755)


def test_a_note_swapped_for_a_link_between_its_listing_and_its_read_stops_the_backup(tmp_path, monkeypatch):
    """The walk saw a note; before it opens it, the note becomes a link to the vault key beside it in the backup."""
    _tree(tmp_path / "v")
    note = tmp_path / "v" / "memory" / "people" / "mara.md"
    real_stat = os.stat

    def swap_after_looking(path, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        seen = real_stat(path, *args, **kwargs)
        if path == "mara.md" and not note.is_symlink():
            note.unlink()
            os.symlink("../../secrets/.vault-key", note)
        return seen

    monkeypatch.setattr(snapshot.os, "stat", swap_after_looking)
    with pytest.raises(OSError, match="memory/people/mara.md changed while it was read"):
        snapshot.write(tmp_path / "v", VOLUMES, io.BytesIO())


def test_a_database_swapped_while_it_is_copied_stops_the_backup(tmp_path, monkeypatch):
    db = _tree(tmp_path / "v")
    _open_wal(db).close()
    other = tmp_path / "other.db"
    _open_wal(other).close()
    copy = snapshot.copy_database

    def swap_then_copy(source, target):  # noqa: ANN001, ANN202
        os.replace(other, source)
        copy(source, target)

    monkeypatch.setattr(snapshot, "copy_database", swap_then_copy)
    with pytest.raises(OSError, match="secrets/spend.db changed while it was read"):
        snapshot.write(tmp_path / "v", VOLUMES, io.BytesIO())


def test_a_link_goes_in_as_a_link_and_a_file_as_the_bytes_it_held(tmp_path):
    _tree(tmp_path / "v")
    out = io.BytesIO()
    snapshot.write(tmp_path / "v", VOLUMES, out)
    with tarfile.open(fileobj=io.BytesIO(out.getvalue())) as archive:
        link = archive.getmember("memory/mara")
        assert link.issym() and link.linkname == "people/mara.md"
        key = archive.getmember("secrets/.vault-key")
        assert key.isreg() and stat.S_IMODE(key.mode) == 0o600
        assert archive.extractfile("memory/people/mara.md").read() == b"Mara keeps bees.\n"


def test_a_database_named_another_way_in_the_archive_keeps_the_journal_it_held(tmp_path):
    root = tmp_path / "v"
    (root / "secrets").mkdir(parents=True)
    _open_wal(root / "secrets" / "spend.db").close()
    (root / "secrets" / "spend.db-wal").write_bytes(b"frames from the same backup")
    assert snapshot.settle(root, ["./secrets/./spend.db", "secrets/spend.db-wal"]) == []

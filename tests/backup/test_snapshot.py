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
import time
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

    def run(self) -> None:
        try:
            while not self.stop.is_set():
                self.conn.execute("INSERT INTO spent (cents, note) VALUES (?, ?)", (self.rows, os.urandom(1500)))
                self.conn.commit()
                self.rows += 1
                if self.rows % 25 == 0:
                    self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except Exception as exc:  # noqa: BLE001 - reported by the test
            self.error = exc


def _archive_while_writing(root: Path, db: Path) -> tuple[bytes, int]:
    writer = _Writer(db)
    writer.start()
    while writer.rows < 200 and writer.error is None:
        time.sleep(0.01)
    before = writer.rows
    out = io.BytesIO()
    try:
        assert snapshot.write(root, VOLUMES, out) == 1
    finally:
        writer.stop.set()
        writer.join()
        writer.conn.close()
    assert writer.error is None and writer.rows > before, "the writer kept writing through the backup"
    return out.getvalue(), before


def _restore_flags() -> list[str]:
    """`restore.sh`'s excludes. Its `--overwrite --anchored` are GNU tar's, which the image runs; a Mac's tar has neither."""
    body = "\n".join(ln for ln in (REPO / "deploy" / "restore.sh").read_text(encoding="utf-8").splitlines() if not ln.lstrip().startswith("#"))
    return [f"--exclude={n}" for n in re.findall(r"--exclude=(\S+)", body)]


def test_a_backup_of_a_database_being_written_restores_whole(tmp_path):
    db = _tree(tmp_path / "live")
    data, before = _archive_while_writing(tmp_path / "live", db)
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

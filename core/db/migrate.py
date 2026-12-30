"""Numbered migrations applied at startup, idempotently.

Only Python opens this database (`web`, `cell`, the CLI); the Go gateway keeps its own JSONL ledgers.
"""

from __future__ import annotations

import re
import sqlite3
import time
from pathlib import Path
from core import datadir
from core.util import shared_file
from core.util import shape

SCHEMA_DIR = Path(__file__).parent / "schema"
_MIGRATION_RE = re.compile(r"^(\d{3})_([a-z0-9_]+)\.sql$")

#: The human-readable spelling. Follows `datadir.DEFAULT_DATA_DIR` and is anchored to the home directory,
#: never the caller's directory or the checkout.
DEFAULT_DB = "~/.openassist/data/openassist.db"


def db_path() -> Path:
    """Where the event DB lives: `OPENASSIST_DB` wins, else it derives from `OPENASSIST_DATA_DIR`
    (`core/profile.py` rules 1 and 2). Read from the environment, not `core.profile`, to avoid an import
    cycle.
    """

    return datadir.derived("OPENASSIST_DB", "openassist.db")


def connect(path: Path | str | None = None, *,
            isolation_level: str | None = "") -> sqlite3.Connection:
    """Open the event DB in WAL mode with a 30 s busy timeout: `web` and `cell` both write it.

    `isolation_level=""` means sqlite3's deferred default. `None` is autocommit, for a poller that must not
    keep serving the snapshot an implicit transaction opened with.
    """
    target = Path(path) if path is not None else db_path()
    shape.ensure_folder(target.parent)
    extra = {} if isolation_level == "" else {"isolation_level": isolation_level}
    shared_file.create_group_writable(target)
    conn = sqlite3.connect(target, timeout=30.0, **extra)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def read_only(path: Path | str, *, timeout: float = 10.0,
              check_same_thread: bool = True,
              immutable: bool = False) -> sqlite3.Connection:
    """Open a database this process must not write to.

    `?mode=ro` makes a write a driver refusal, for callers reporting on another instance's database. It
    does not create the file, so a mistyped path fails loudly.

    `immutable=1` claims the file never changes: right for a database whose writer is gone, wrong for a live
    one (a frozen stream reads as idle). Never the first attempt; callers opt in.
    """
    query = "immutable=1" if immutable else "mode=ro"
    conn = sqlite3.connect(f"file:{Path(path)}?{query}", uri=True, timeout=timeout,
                           check_same_thread=check_same_thread)
    conn.row_factory = sqlite3.Row
    return conn


def open_readonly(path: Path | str | None = None, *,
                  allow_immutable: bool = True) -> sqlite3.Connection:
    """Open the event DB as a reader, falling back to `immutable=1` where allowed.

    `mode=ro` still touches `-shm`, which a read-only bind mount forbids; `immutable=1` reads the main file
    alone and misses what is in the WAL. `allow_immutable=False` is for the live watcher
    (`core/views/surfaces/live.py`): an immutable handle would stay stale forever, and a loud error is better.
    """
    target = Path(path) if path is not None else db_path()
    if not target.exists():
        raise FileNotFoundError(
            f"No event database at {target}. Run `openassist migrate` on the host first."
        )
    attempts = [False, True] if allow_immutable else [False]
    for immutable in attempts:
        try:
            conn = read_only(target, check_same_thread=False, immutable=immutable)
            conn.execute("SELECT 1 FROM sqlite_master LIMIT 1")
            return conn
        except sqlite3.OperationalError:
            continue
    if not allow_immutable:
        raise sqlite3.OperationalError(
            f"could not open {target} read-write-visible. The immutable fallback is "
            f"deliberately refused here: it would serve a snapshot forever and the live "
            f"stream would report a frozen system as an idle one."
        )
    raise sqlite3.OperationalError(f"could not open {target} for reading")


def discover() -> list[tuple[int, str, Path]]:
    out = []
    seen: dict[int, str] = {}
    for f in sorted(SCHEMA_DIR.glob("*.sql")):
        m = _MIGRATION_RE.match(f.name)
        if not m:
            raise ValueError(
                f"Migration {f.name} is misnamed. Expected NNN_lower_snake.sql"
            )
        version = int(m.group(1))
        # Two files with the same number are refused here: `migrate()` would apply one and silently skip
        # the other forever.
        if version in seen:
            raise ValueError(
                f"Migrations {seen[version]} and {f.name} both claim number {version}. "
                f"Only one of them would ever run, and nothing would say so. Renumber the "
                f"newer one — migrations are applied in number order, not by date."
            )
        seen[version] = f.name
        out.append((version, m.group(2), f))
    return out


def applied_version(conn: sqlite3.Connection) -> int:
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_version'"
    ).fetchone()
    if row is None:
        return 0
    got = conn.execute("SELECT MAX(version) AS v FROM schema_version").fetchone()
    return got["v"] or 0


def first_applied_ms(conn: sqlite3.Connection) -> int | None:
    """When this database was first built, epoch ms: the earliest migration's stamp, the install's first boot
    (`None` for a database with no `schema_version` yet)."""
    if applied_version(conn) == 0:
        return None
    got = conn.execute("SELECT MIN(applied_at) AS at FROM schema_version").fetchone()
    return int(got["at"]) if got["at"] is not None else None


def statements(sql: str) -> list[str]:
    """Split a migration into statements (`executescript` commits, see `migrate`), accumulating lines until
    SQLite says a statement is complete, so a semicolon in a literal does not split it."""
    out: list[str] = []
    buf = ""
    for line in sql.splitlines(keepends=True):
        buf += line
        if buf.strip() and sqlite3.complete_statement(buf):
            out.append(buf.strip())
            buf = ""
    remainder = [
        ln for ln in buf.splitlines() if ln.strip() and not ln.strip().startswith("--")
    ]
    if remainder:
        raise ValueError(f"Migration ends mid-statement: {buf.strip()[:80]!r}")
    return out


_ADD_COLUMN_RE = re.compile(
    r"^\s*ALTER\s+TABLE\s+\S+\s+ADD\s+(COLUMN\s+)?", re.I)


def _is_add_column(stmt: str) -> bool:
    """Is this statement an `ALTER TABLE … ADD COLUMN`? A narrow shape test, so a statement that only mentions
    those words does not inherit the "duplicate column" tolerance. Leading comments are stripped first, since
    `statements()` hands over whole lines and every migration opens with comments.
    """
    body = "\n".join(
        line for line in stmt.splitlines() if not line.strip().startswith("--")).strip()
    return bool(_ADD_COLUMN_RE.match(body))


def apply_statements(conn: sqlite3.Connection, sql: str) -> None:
    """Execute one migration's statements on `conn`, inside the caller's transaction.
    `tests/db/test_migrations.py` re-applies every migration through this, so the tolerance is the real
    path's."""
    for stmt in statements(sql):
        try:
            conn.execute(stmt)
        except sqlite3.OperationalError as exc:
            # A duplicate column on `ALTER TABLE … ADD COLUMN` means the end state already holds (an applied
            # migration was edited once). Tolerated for that pair only; any other error rolls back.
            if "duplicate column name" in str(exc).lower() and _is_add_column(stmt):
                continue
            raise


def migrate(conn: sqlite3.Connection) -> list[int]:
    """Apply every migration newer than the recorded version; returns what ran ([] when there is none).

    Each migration and its `schema_version` row are one explicit transaction, since sqlite3 autocommits DDL
    and `executescript` commits first; a failure rolls back to nothing.

    `BEGIN IMMEDIATE`, not `BEGIN`: a deferred begin pins a stale WAL snapshot, so a second migrator would
    re-apply and fail on `database is locked` without waiting. The version is re-read inside the lock. The
    bump stays a plain `INSERT`, so a genuine double apply still raises.
    """
    ran: list[int] = []
    for version, name, path in discover():
        if version <= applied_version(conn):
            continue
        conn.commit()  # ensure no implicit transaction is already open
        conn.execute("BEGIN IMMEDIATE")
        try:
            # Under the lock: another migrator may have applied this version since the check above.
            if version <= applied_version(conn):
                conn.execute("COMMIT")
                continue
            apply_statements(conn, path.read_text())
            conn.execute(
                "INSERT INTO schema_version (version, applied_at, name) VALUES (?, ?, ?)",
                (version, int(time.time() * 1000), name),
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        ran.append(version)
    return ran

def schema_drift(conn: sqlite3.Connection) -> dict[str, dict[str, list[str]]]:
    """Does this live database match what the migrations would build from scratch? Returns
    `{table: {"missing": [...], "extra": [...]}}`, empty when it matches.

    `schema_version` records that a migration ran, not what it was, so an edited applied migration leaves
    two schemas under one version. Only the real file shows it, so it is checked at runtime.
    """
    reference = connect(":memory:")
    migrate(reference)

    def shape(c) -> dict[str, set[str]]:
        # Virtual-table shadow tables (`<vtab>_…`) are made at runtime and are not drift.
        virtual = [r["name"] for r in c.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND sql LIKE 'CREATE VIRTUAL%'")]
        names = [r["name"] for r in c.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
            if not any(r["name"].startswith(v + "_") for v in virtual)]
        out: dict[str, set[str]] = {}
        for table in names:
            try:
                out[table] = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
            except sqlite3.OperationalError:
                # A virtual table whose module is not loaded (sqlite-vec's `vec0`) is skipped on both sides:
                # this check does not cover virtual tables.
                continue
        return out

    live_shape, want_shape = shape(conn), shape(reference)
    out: dict[str, dict[str, list[str]]] = {}
    for table in sorted(set(live_shape) | set(want_shape)):
        want = want_shape.get(table, set())
        have = live_shape.get(table, set())
        missing, extra = sorted(want - have), sorted(have - want)
        # A table only live is reported as a missing table, not as extra columns.
        if table not in want_shape:
            out[table] = {"missing": [], "extra": sorted(have), "unexpected_table": True}
        elif missing or extra:
            out[table] = {"missing": missing, "extra": extra}
    return out

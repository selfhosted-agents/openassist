"""The access log: one row for each call through the memory door.

A row says what crossed and under which posture, never the text (`text_hash`). A failed row write is
logged and the call goes on: the log reports, it does not gate.

The writer owns the file: the console's door writes `memory_access` in `openassist.db`, the room's door
writes `memory_reads` in `agent.db`. `rows` reads both as one log; an id encodes time and file
(`ts * 2 + 1` for the room's), and a file never stamps at or before its last time, so one cursor pages both.
"""

from __future__ import annotations

import contextlib
import json
import logging
import sqlite3
from collections.abc import Iterable
from pathlib import Path

from core.db import migrate as migrations
from core.memory.ownerlog import Access
from core.types import now_ms
from core.util.fingerprint import sha256_hex

__all__ = ["record", "rows", "struck_before", "posture_text", "agent_file", "AGENT_FILE", "RETENTION_DAYS"]

log = logging.getLogger(__name__)

#: The room's own database, beside the console's.
AGENT_FILE = "agent.db"
#: The room keeps this many days of its rows and sweeps them itself; the console sweeps its own (`core.jobs.builtin.ACCESS_RETENTION_DAYS`).
RETENTION_DAYS = 90
_SWEEP_EVERY_MS = 3_600_000

_COLUMNS = "run, turn, kind, tool, namespace, path, paths, line, text_hash, claim_id, bytes, posture"

#: `agent.db` is made and migrated by its one writer, here: it is not the console's schema, and nothing else reads or writes it.
_READS = """
CREATE TABLE IF NOT EXISTS memory_reads (
  id        INTEGER PRIMARY KEY AUTOINCREMENT,
  ts        INTEGER NOT NULL,
  run       TEXT    NOT NULL,
  turn      TEXT    NOT NULL DEFAULT '',
  kind      TEXT    NOT NULL CHECK (kind IN ('digest', 'read', 'search', 'refused')),
  namespace TEXT    NOT NULL DEFAULT '',
  path      TEXT    NOT NULL DEFAULT '',
  line      INTEGER NOT NULL DEFAULT 0,
  text_hash TEXT    NOT NULL DEFAULT '',
  claim_id  TEXT    NOT NULL DEFAULT '',
  bytes     INTEGER NOT NULL DEFAULT 0,
  posture   TEXT    NOT NULL DEFAULT '',
  tool      TEXT    NOT NULL DEFAULT '',
  paths     TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_memory_reads_ts ON memory_reads(ts);
"""

#: When this process last swept the room's rows.
_swept_at = 0


def posture_text(posture: object | None) -> str:
    """`memory`, `internet`, both joined by `+`, or `clean`; `""` for none or a non-posture (unknown, never `clean`)."""
    flags = {n: getattr(posture, n, None) for n in ("memory", "internet")}
    if not all(isinstance(flag, bool) for flag in flags.values()):
        return ""       # none, or flags that are not flags: no word is better than a false one
    return "+".join(n for n, flag in flags.items() if flag) or "clean"


def agent_file(conn: sqlite3.Connection) -> Path:
    """The room's database beside the one `conn` is open on. A database with no file (one in memory) has no sibling, and answers `Path()`, whose name is empty."""
    main = next((file for _seq, name, file in conn.execute("PRAGMA database_list") if name == "main"), "")
    return Path(main).with_name(AGENT_FILE) if main else Path()


def _stamped(table: str) -> str:
    """The SQL for a row's time: now, or one past the file's newest, whichever is later."""
    return f"(SELECT MAX(?, COALESCE(MAX(ts), 0) + 1) FROM {table})"


def record(conn: sqlite3.Connection, *, run: str, turn: str, kind: str, tool: str,
           posture: object | None, text: str = "", nbytes: int = 0, namespace: str = "",
           path: str = "", paths: Iterable[str] = (), line: int = 0, claim_id: str = "",
           room: bool = False) -> None:
    """Append one row to the console's table or the room's file; `text` is hashed, `paths` are the notes handed over."""
    digest = sha256_hex(text)[:16] if text else ""
    listed = json.dumps(list(paths)) if paths else ""
    values = (run, turn, kind, tool, namespace, path[:512], listed, line, digest, claim_id, nbytes, posture_text(posture))
    try:
        if room:
            _record_in_the_rooms_file(agent_file(conn), values)
            return
        with conn:
            conn.execute(f"INSERT INTO memory_access (ts, {_COLUMNS}) VALUES ({_stamped('memory_access')}, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (now_ms(), *values))
    except (sqlite3.Error, OSError):
        log.warning("could not record a memory %s for %s", kind, run, exc_info=True)


def struck_before(conn: sqlite3.Connection, tool: str, text: str) -> bool:
    """Did a run recorded under `tool` and this `text` strike all it matched, with a strike of its own not undone since?"""
    try:
        return conn.execute(
            "SELECT 1 FROM memory_access a JOIN memory_writes w ON w.trace_id = a.run WHERE a.tool = ? AND a.text_hash = ? "
            "AND a.namespace LIKE 'struck % standing 0 unread 0' AND w.committed_ms IS NOT NULL AND w.reverts_audit_id IS NULL "
            "AND NOT EXISTS (SELECT 1 FROM memory_writes u WHERE u.reverts_audit_id = w.audit_id AND u.committed_ms IS NOT NULL) LIMIT 1",
            (tool, sha256_hex(text)[:16])).fetchone() is not None
    except sqlite3.Error:
        log.warning("could not read whether a %s was done before", tool, exc_info=True)
        return False


def _record_in_the_rooms_file(file: Path, values: tuple) -> None:
    global _swept_at
    if not file.name:
        raise OSError("this database has no file for the room's rows to sit beside")
    with contextlib.closing(migrations.connect(file)) as agent:
        agent.executescript(_READS)
        with agent:
            agent.execute(f"INSERT INTO memory_reads (ts, {_COLUMNS}) VALUES ({_stamped('memory_reads')}, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (now_ms(), *values))
        if now_ms() - _swept_at > _SWEEP_EVERY_MS:
            _swept_at = now_ms()
            with agent:
                agent.execute("DELETE FROM memory_reads WHERE ts < ?", (now_ms() - RETENTION_DAYS * 86_400_000,))


def rows(conn: sqlite3.Connection, *, run: str = "", tool: str = "", since: int = 0,
         before: int = 0, limit: int = 50) -> list[Access]:
    """The log newest first, the console's rows and the room's together (`AccessLog.access_log`). The room's file is read and never made."""
    found = _from(conn, "memory_access", 0, run, tool, since, before, limit)
    file = agent_file(conn)
    if file.name and file.is_file():
        try:
            with contextlib.closing(migrations.read_only(file)) as agent:
                found += _from(agent, "memory_reads", 1, run, tool, since, before, limit)
        except sqlite3.Error:
            log.warning("could not read the room's memory rows", exc_info=True)
    return sorted(found, key=lambda a: a.id, reverse=True)[:limit]


def _from(conn: sqlite3.Connection, table: str, side: int, run: str, tool: str, since: int, before: int, limit: int) -> list[Access]:
    """One file's rows, each with the id the two files share: `ts * 2 + side`. `before` is such an id, so a row is older than it when its time is under `(before - side + 1) // 2`."""
    found = conn.execute(
        f"SELECT ts * 2 + {side}, ts, run, turn, tool, posture, namespace, path, paths, bytes, kind FROM {table} "
        "WHERE ts >= ? AND (? = '' OR run = ?) AND (? = '' OR tool = ?) AND (? = 0 OR ts < ?) "
        "ORDER BY ts DESC LIMIT ?", (since, run, run, tool, tool, before, (before - side + 1) // 2, limit))
    return [Access(i, at, who, call, what, posture, ns, path, _listed(paths), nbytes, kind)
            for i, at, who, call, what, posture, ns, path, paths, nbytes, kind in found]


def _listed(paths: str) -> tuple[str, ...]:
    try:
        return tuple(str(p) for p in json.loads(paths)) if paths else ()
    except (ValueError, TypeError):
        return ()

"""The flush at the seams: a conversation's facts are extracted when it ends, not at 03:00.

A conversation idle for `flush_idle_minutes` (`core.memory.domain.caps`), or archived, is read by
`core.memory.app.extract.extract` scoped to it, with the same model class and checks. Claims land in
today's note, `[own]` when the owner said them in a run that read nothing from outside,
`[tainted-derived]` otherwise (the assistant's own words in such a chat say so in their source, `extract.ASSISTANT_WORDS`);
curation alone promotes into `MEMORY.md`.

`sessions.flushed_ms` (migration 107) is the newest message read. A pass that did not complete is retried
after `flush_retry_minutes`, remembered in process only (a restart costs one retry).
"""

from __future__ import annotations

import sqlite3

from core.memory import ports as memory_types
from core.memory.factory import service as memory_service
from core.jobs.scheduler import hooks as scheduler_hooks
from core.sessions import store as sessions_mod
from core.types import now_ms

__all__ = ["due", "flush", "tainted"]

_MINUTE_MS = 60_000
_HOUR_MS = 3_600_000

#: session id -> when its last incomplete pass began. Not stored: see the module note.
_tried: dict[str, int] = {}


def due(conn: sqlite3.Connection, *, now: int | None = None) -> list[tuple[str, int]]:
    """`(session_id, flushed_ms)` for idle or archived conversations with unread words, oldest first, at most
    `flush_batch`. Overhead and background-task sessions are never read (`extract._session_messages`)."""
    cap = memory_service(conn).caps()
    now = now_ms() if now is None else now
    rows = conn.execute(
        "SELECT s.id, COALESCE(s.flushed_ms, 0) AS since, MAX(m.created_ms) AS last "
        "FROM sessions s JOIN messages m ON m.session_id = s.id "
        f"WHERE COALESCE(s.overhead, 0) = 0 AND {sessions_mod.OWN_WORDS} AND m.content != '' "
        "AND m.role IN ('user', 'assistant') AND m.created_ms > COALESCE(s.flushed_ms, 0) "
        "GROUP BY s.id "
        "HAVING MAX(m.created_ms) >= ? AND (s.archived = 1 OR MAX(m.created_ms) <= ?) "
        "ORDER BY last ASC",
        (now - cap["flush_lookback_hours"] * _HOUR_MS,
         now - cap["flush_idle_minutes"] * _MINUTE_MS)).fetchall()
    wait = cap["flush_retry_minutes"] * _MINUTE_MS
    ready = [(r["id"], int(r["since"])) for r in rows if now - _tried.get(r["id"], -wait) >= wait]
    return ready[:cap["flush_batch"]]


def tainted(conn: sqlite3.Connection, session_id: str) -> bool:
    """Did any run in this conversation read outside content (`lineage.of_run`)? One tainted run taints the
    whole read: the flush cannot tell which of the owner's words it shaped."""
    memory = memory_service(conn)
    traces = [r[0] for r in conn.execute(
        "SELECT DISTINCT trace_id FROM messages WHERE session_id = ? AND trace_id IS NOT NULL",
        (session_id,))]
    return any(memory.lineage_of_run(t, scheduler_hooks.outside_content) != memory_types.LINEAGE_OWN
               for t in traces)


def _corrected(memory, day: str, trace_id: str, asker, session_id: str, decisions: list[dict]) -> str:
    """The supersede step on what this conversation just said, so a corrected fact is struck now and not at the night's curation: the words to add to the
    line ("" when nothing was struck). A failure is said, not raised; the night's pass tries again."""
    try:
        cur = memory.curate(trace_id=trace_id, day=day, attended=False, snapshot=False, asker=asker, session=session_id, promote=False)
    except Exception as exc:                                          # noqa: BLE001
        return f", supersede: {type(exc).__name__}"
    decisions.extend(cur.decisions)
    return f", supersede: {cur.failed}" if cur.failed else f", {len(cur.superseded)} replaced" if cur.superseded else ""


def flush(conn: sqlite3.Connection, trace_id: str, asker, sessions: list[tuple[str, int]]
          ) -> tuple[str, list[dict], tuple[str, str] | None]:
    """Extract each of `sessions` into today's note: the summary line, the decisions, and the first trouble as
    `("failed" | "blocked", reason)` or None. One conversation's failure is said, not raised."""
    memory = memory_service(conn)
    day = memory.today()
    decisions: list[dict] = []
    said: list[str] = []
    trouble: tuple[str, str] | None = None
    for session_id, since in sessions:
        newest = conn.execute("SELECT MAX(created_ms) FROM messages WHERE session_id = ?",
                              (session_id,)).fetchone()[0]
        try:
            done = memory.extract(day=day, trace_id=trace_id, asker=asker, session_id=session_id,
                                  since_ms=since, tainted=tainted(conn, session_id))
        except Exception as exc:                                      # noqa: BLE001
            said.append(f"{session_id[:8]}: {type(exc).__name__}")
            _tried[session_id] = now_ms()
            trouble = trouble or ("failed", type(exc).__name__)
            continue
        decisions.extend(done.decisions)
        said.append(f"{session_id[:8]}: {done.summary()}{_corrected(memory, day, trace_id, asker, session_id, decisions) if not (done.failed or done.why) else ''}")
        if done.failed or (done.why and "nothing said" not in done.why):
            _tried[session_id] = now_ms()
            if done.failed:
                trouble = trouble or ("failed", done.failed)
            else:
                trouble = trouble or ("blocked", done.why)
        else:
            _tried.pop(session_id, None)
            with conn:
                conn.execute("UPDATE sessions SET flushed_ms = ? WHERE id = ?",
                             (newest, session_id))
    return " · ".join(said), decisions, trouble

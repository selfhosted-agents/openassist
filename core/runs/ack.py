"""A failed operation the owner has seen: the one writer of `operations.acked_ms`, so the feed stops raising it.

`failed` finds the row a card names; `stamp` marks the ones dismissed, and only a failure not yet dismissed. Which
failures are one piece of news is the feed's rule (`core.views.surfaces.activity.unacked_siblings`), put together
by the route (`core/api/v1/runs.py`), which is behind the owner's bearer and closed to automation.
"""

from __future__ import annotations

import sqlite3

from core.types import now_ms

__all__ = ["failed", "stamp"]


def failed(conn: sqlite3.Connection, operation_id: int) -> sqlite3.Row | None:
    """The failed operation with this id (dismissed or not), or None: a run that is still going or finished well has no card to dismiss."""
    return conn.execute("SELECT id, trace_id FROM operations WHERE id = ? AND status = 'failed'", (operation_id,)).fetchone()


def stamp(conn: sqlite3.Connection, ids: list[int]) -> list[int]:
    """Mark these failures seen, committed. Returns the ones this call marked, in the order given; one already marked keeps its first time."""
    marks = ",".join("?" * len(ids))
    fresh = {row["id"] for row in conn.execute(
        f"SELECT id FROM operations WHERE id IN ({marks}) AND status = 'failed' AND acked_ms IS NULL", ids)}
    if fresh:
        at = now_ms()
        conn.execute(f"UPDATE operations SET acked_ms = ?, updated_ms = ? WHERE id IN ({','.join('?' * len(fresh))})", (at, at, *fresh))
        conn.commit()
    return [i for i in ids if i in fresh]

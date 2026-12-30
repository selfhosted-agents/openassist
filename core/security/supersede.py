"""A card the run has moved past: one live card per pause.

The guard files a card the moment it holds a call, before the loop's critic looks; a challenged call
is usually re-issued differently and held again, so one pause could show several cards, and a tap on
a stale one decided a call nobody waits on. The run's newest `pending_approval` checkpoint
(`core/agent/turn.py`, `core/agent/loop/hold.py`) names the live call; every other undecided card of the
trace is closed as `expire_stale` closes one (`decision='expired'`, terminal, no tag, so it can only
stop an action), with `decided_via='withdrawn'`. Its own module because `audit.ingest` calls it, and
`approval_queue` imports `approval_decide`, which imports `audit`.
"""

from __future__ import annotations

import json
import sqlite3

from core.db.run_stop import CHALLENGED, CHALLENGED_CALL, WITHDRAWN
from core.runs.cancel import PARKED
from core.types import now_ms

__all__ = ["VIA", "CHALLENGED", "CHALLENGED_CALL", "SUPERSEDED", "REINSTALLED", "FORGOTTEN", "RETIRED", "BY_MESSAGE", "live_span",
           "withdraw_cards", "withdraw_in", "withdraw_superseded", "supersede_held_runs"]

#: `approvals.decided_via` on a card closed because the run moved past it — not a tap
#: (`single`/`bulk`), not the clock (`expired`), not a stop (`cancel.CARD_VIA`).
VIA = WITHDRAWN
SUPERSEDED = "withdrawn: superseded by a later call in the same run"
REINSTALLED = "withdrawn: superseded by a later install of the same connector"
RETIRED = "withdrawn: this kind of card is retired; a connector is added from the Connectors page"
FORGOTTEN = "withdrawn: the console restarted and forgot the install this card belonged to; add the connector again"


def live_span(conn: sqlite3.Connection, trace_id: str) -> str | None:
    """The span of the call this trace is waiting on, or None when it is waiting on none.

    None for every card that is not a held tool call — a route-level cloud ask, a task's
    run, an offer, a model deletion, a plan to agree — because none of them writes a
    `pending_approval` checkpoint; and None once the call ran (`done`).
    """
    # `replay.last_checkpoint`'s read, spelled here because this module cannot import
    # `replay`: `audit` imports this, and `replay` reaches `audit` again through
    # `memory.index` -> `memory.safe_write`.
    row = conn.execute(
        "SELECT payload FROM checkpoints WHERE trace_id = ? AND kind = 'pending_approval' "
        "ORDER BY seq DESC LIMIT 1", (trace_id,)).fetchone()
    try:
        held = json.loads(row[0]) if row is not None else None
    except (TypeError, ValueError):
        held = None
    if not isinstance(held, dict) or held.get("done"):
        return None
    return str(held.get("span_id") or "") or None


def withdraw_in(conn: sqlite3.Connection, ids: list[int], reason: str) -> list[int]:
    """Close these undecided cards inside the caller's transaction, which commits them: a card already decided is left as it was."""
    stamp = now_ms()
    return [card for card in ids if conn.execute(
        "UPDATE approvals SET decided_at = ?, decision = 'expired', decided_by = 'system', decided_via = ?, "
        "decided_reason = ? WHERE id = ? AND decided_at IS NULL", (stamp, VIA, reason, card)).rowcount == 1]


def withdraw_cards(conn: sqlite3.Connection, ids: list[int], reason: str) -> list[int]:
    """Close these undecided cards on `withdraw_superseded`'s write shape, each on its own so a tap that landed first owns its row.
    For a card that belongs to no run, which the run's checkpoint cannot name as stale: the caller knows which ones another replaced."""
    closed = []
    for card in ids:
        with conn:
            closed += withdraw_in(conn, [card], reason)
    return closed


def withdraw_superseded(conn: sqlite3.Connection, trace_id: str, *,
                        parked: bool = True) -> list[int]:
    """Close this trace's undecided cards for any call but the one it waits on. Their ids.

    A no-op unless the trace waits on a held call (`live_span`). `parked` (default) also requires the
    run to be parked, since a mid-leg fold may still see the previous pause's checkpoint. The decide
    route passes False: a tap on a card other than the live one is stale whatever the run is doing.
    Never `close_paused_run`: the run stays parked on its live card.
    """
    span = live_span(conn, trace_id)
    if span is None:
        return []
    if parked:
        run = conn.execute("SELECT status FROM runs WHERE trace_id = ?",
                           (trace_id,)).fetchone()
        if run is None or run["status"] not in PARKED:
            return []
    # WHY IT IS CLOSED, from the run's own record: the loop writes the challenged call as a
    # `tool_call` span with status `challenged` (`audit._apply` keeps that word when the
    # guard's line folds in after it).
    rows = conn.execute(
        f"SELECT a.id, {CHALLENGED_CALL} AS challenged FROM approvals a "
        "WHERE a.trace_id = ? AND a.decided_at IS NULL AND a.span_id IS NOT ?",
        (trace_id, span)).fetchall()
    stamp = now_ms()
    closed: list[int] = []
    for row in rows:
        # ROW BY ROW, `expire_stale`'s shape: a tap that landed first owns its row.
        with conn:
            applied = conn.execute(
                "UPDATE approvals SET decided_at = ?, decision = 'expired', "
                "decided_by = 'system', decided_via = ?, decided_reason = ? "
                "WHERE id = ? AND decided_at IS NULL",
                (stamp, VIA, CHALLENGED if row["challenged"] else SUPERSEDED,
                 row["id"])).rowcount == 1
        if applied:
            closed.append(int(row["id"]))
    return closed


BY_MESSAGE = "withdrawn: superseded by your later message #{}"
SAYS = "Superseded by your next message."


def supersede_held_runs(conn: sqlite3.Connection, session_id: str, message_id: int) -> list[str]:
    """A new message on a held conversation settles each run parked on a card, `superseded`.

    The cards are withdrawn with a reason naming `message_id`, and the held turn's bubble
    says so, in one transaction per run (`close_paused_run`, the closer a deny shares).
    Returns the traces closed. Only PARKED runs (a card, a plan, a preview) of its own turns.
    """
    # DEFERRED: `approval_decide` imports `audit`, which imports this module.
    from core.security.approval_decide import close_paused_run

    marks = ",".join("?" * len(PARKED))
    traces = [r["trace_id"] for r in conn.execute(
        "SELECT DISTINCT trace_id FROM messages WHERE session_id = ? AND role = 'assistant' "
        f"AND kind IS NULL AND status IN ({marks}) AND trace_id IS NOT NULL",
        (session_id, *PARKED)).fetchall()]
    closed = []
    for trace in traces:
        stamp = now_ms()

        def _withdraw(c: sqlite3.Connection, trace=trace, stamp=stamp) -> None:
            c.execute(
                "UPDATE approvals SET decided_at = ?, decision = 'expired', "
                "decided_by = 'system', decided_via = ?, decided_reason = ? "
                "WHERE trace_id = ? AND decided_at IS NULL",
                (stamp, VIA, BY_MESSAGE.format(message_id), trace))

        if close_paused_run(conn, trace, SAYS, "superseded", parked=PARKED,
                            then=_withdraw):
            closed.append(trace)
    return closed

"""What a stopped run's row and cards say: the pieces `core.db.events` needs to settle one.

Here because `core.runs` sits above `core.db`; `core.runs.cancel` re-exports them.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Collection

from core.outcome import Outcome

STATUS = "cancelled"

#: The run statuses a run parks in (stopped to ask a person); `core/runs/inflight.PAUSED_STATUSES` is wider.
PARKED = ("needs_approval", "needs_spec")

#: `approvals.decided_via` on a card closed because its run was stopped; `approval_telemetry` leaves these out
#: of the per-class numbers.
CARD_VIA = "stopped"

#: The parked status that is a held plan (`core.agent.loop.hold`): it waits only on a yes or a no.
HELD_PLAN = "needs_spec"

#: The plan card's Reject reason (`POST /runs/{id}/cancel`) and the page's sentence for it, declared also in
#: `frontend/src/contract/wire.ts`; `tests/contract/test_plan_reject_lockstep.py` holds them together.
PLAN_REJECTED = "plan-rejected"
PLAN_REJECTED_SAYS = "Plan rejected. Nothing ran."

#: `approvals.decided_via` on a card its run moved past (a later call, message or the end); re-exported by
#: `core.security.supersede`.
WITHDRAWN = "withdrawn"
CHALLENGED = "withdrawn: the reviewer challenged this call"
RUN_ENDED = "withdrawn: the run ended without waiting on this call"
#: SQL, for a query that names `approvals` as `a`: the reviewer sent the card's call back, so nothing waits on it. The call's newest
#: `tool_call` row decides, so a call id the model reused that later pauses is a card again. Re-exported by `core.security.supersede`.
CHALLENGED_CALL = ("COALESCE((SELECT e.outcome FROM events e WHERE e.trace_id = a.trace_id AND e.span_id = a.span_id AND e.kind = 'tool_call' "
                   f"ORDER BY e.id DESC LIMIT 1), '') = '{Outcome.SENT_BACK.value}'")

__all__ = ["STATUS", "PARKED", "CARD_VIA", "WITHDRAWN", "CHALLENGED", "CHALLENGED_CALL", "RUN_ENDED",
           "HELD_PLAN", "PLAN_REJECTED", "PLAN_REJECTED_SAYS",
           "stopped_while_waiting", "close_cards", "withdraw_ended"]


def withdraw_ended(conn: sqlite3.Connection, trace_id: str, *, stamp: int, spare: Collection[str] = ()) -> int:
    """Withdraw every undecided card of a run that ended, in the caller's transaction, shaped like
    `expire_stale` (`expired`, no tag) so a withdrawn card can only stop an action.

    `spare` is the spans a parked call waits on (`core.util.parkfiles.open_spans`): a task run ends `ok`
    with calls parked for the morning, and those cards stay.
    """
    kept = sorted(spare)
    return conn.execute(
        "UPDATE approvals AS a SET decided_at = ?, decision = 'expired', decided_by = 'system', "
        f"decided_via = ?, decided_reason = CASE WHEN {CHALLENGED_CALL} THEN ? ELSE ? END "
        "WHERE trace_id = ? AND decided_at IS NULL"
        + (f" AND (span_id IS NULL OR span_id NOT IN ({','.join('?' * len(kept))}))" if kept else ""),
        (stamp, WITHDRAWN, CHALLENGED, RUN_ENDED, trace_id, *kept)).rowcount


def stopped_while_waiting(reason: str | None = None) -> str:
    """What a run that was stopped while PARKED says, on the row and in its pause bubble."""
    said = "Stopped by you while it was waiting; nothing it was waiting to do has run."
    return f"{said} Reason: {reason.strip()}." if reason and reason.strip() else said


def close_cards(conn: sqlite3.Connection, trace_id: str, *, by: str, said: str,
                stamp: int) -> int:
    """Close every card `trace_id` still holds as refused by its stop; returns how many.

    Writes in the caller's transaction and commits nothing, so a card is never open on a finished run. No
    `decided_mac`: an untagged closed card is what `replay.plan_resume` refuses to resume from.
    """
    return conn.execute(
        "UPDATE approvals SET decided_at = ?, decision = 'denied', decided_by = ?, "
        "decided_via = ?, decided_reason = ? WHERE trace_id = ? AND decided_at IS NULL",
        (stamp, by, CARD_VIA, said, trace_id)).rowcount

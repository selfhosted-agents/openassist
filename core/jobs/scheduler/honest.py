"""Did a task's run do its work? The occurrence says `ok` only when it did.

A run that comes back `ok` has only finished. Two signals on its own record say it did not do its work:

* every tool call it tried failed or was refused (a call held for a card, `needs_approval`, or parked for
  the owner, `parked`, is a wait, not a failure: `core/views/reads/parked.says`);
* it made no tool call and wrote no answer.

Who said no is the record's too: the safety check's refusal is `allowed = 0` on the call (`REFUSED_SAID`,
shown as "Refused"); the owner's Deny is that row plus an `approvals` row decided `denied` (`DECLINED_SAID`).
The sentence returned leads the occurrence's reason, before the model's words. Never retried.
"""

from __future__ import annotations

import sqlite3

from core.types import LOADED, WAITS as _WAITS

__all__ = ["UNFINISHED", "REFUSED_SAID", "DECLINED_SAID", "WAITS", "unfinished", "verdict", "tool_calls"]

#: The occurrence status for a run that finished and did not do the work. Not `failed` (the run did not break, and `failed` is the one status offered a second attempt) and not `ok`.
UNFINISHED = "unfinished"
#: What the occurrence says first when the safety check refused every tool the run tried: shown as "Refused"
#: (`core/jobs/scheduler/outcomes.code_of`), where a tool that failed on its own is "Didn't finish".
REFUSED_SAID = ("The safety check refused the one tool it tried, so the work was not done.",
                "The safety check refused every tool it tried, so the work was not done.")
#: What it says first when the owner said no on the card of every tool it tried: theirs, never the safety check's, and no code (the pages say "Didn't finish").
DECLINED_SAID = ("You said no to the one tool it tried, so the work was not done.",
                 "You said no to every tool it tried, so the work was not done.")
#: A call's statuses that are a wait, not a try (`core.types.WAITS`): held for a card, or parked by the sentinel
#: (`core/agent/dispatch.py` writes `parked`, `allowed = 0`). A run whose only call was parked finished.
WAITS = frozenset(_WAITS)


def verdict(conn: sqlite3.Connection, trace_id: str | None, output: str) -> str | None:
    """None when the run did its work as far as its record says; otherwise the plain sentence for why it did not."""
    if not trace_id:
        return None
    # A `loaded` row is a held-back tool made callable, not a tool tried: the run did nothing with it. `declined` is the owner's Deny on the call's card (`approval_decide.decide`).
    calls = conn.execute(
        "SELECT e.status, e.allowed, EXISTS (SELECT 1 FROM approvals a WHERE a.trace_id = e.trace_id AND a.span_id = e.span_id AND a.decision = 'denied') AS declined "
        "FROM events e WHERE e.trace_id = ? AND e.kind = 'tool_call' AND COALESCE(e.status, '') != ?", (trace_id, LOADED)).fetchall()
    tried = [c for c in calls if c["status"] not in WAITS]
    if tried and not any(c["status"] == "ok" and c["allowed"] != 0 for c in tried):
        if all(c["allowed"] == 0 for c in tried):
            if not any(c["declined"] for c in tried):
                return REFUSED_SAID[len(tried) > 1]
            if all(c["declined"] for c in tried):
                return DECLINED_SAID[len(tried) > 1]
        return ("Every tool it tried failed or was refused, so the work was not done." if len(tried) > 1
                else "The one tool it tried failed or was refused, so the work was not done.")
    if not calls and not (output or "").strip():
        return "It finished without doing anything or saying anything."
    return None


def unfinished(conn: sqlite3.Connection, trace_id: str | None, output: str | None) -> str | None:
    """The occurrence's reason when a run that came back `ok` did not do its work (`verdict`'s sentence, then the model's own words), else None. Every path that closes an occurrence `ok`
    asks this: the scheduled run, the one resumed after a crash and the one resumed after an approval."""
    return f"{said} {output or ''}".strip()[:500] if (said := verdict(conn, trace_id, output or "")) else None


def tool_calls(conn: sqlite3.Connection, traces: list[str]) -> dict[str, int]:
    """How many tool calls each run made, by trace, in one statement: a held-back tool only loaded (`LOADED`) is none, as `verdict` counts it. A trace with none is absent. The Tasks
    list, History and Today say "Answered" for a run that ended `ok` having made none: its words are all it did."""
    if not traces:
        return {}
    marks = ",".join("?" * len(traces))
    return {str(r["trace_id"]): int(r["n"]) for r in conn.execute(
        f"SELECT trace_id, COUNT(*) AS n FROM events WHERE kind = 'tool_call' AND COALESCE(status, '') != ? AND trace_id IN ({marks}) GROUP BY trace_id", (LOADED, *traces))}

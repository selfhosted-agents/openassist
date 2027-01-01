"""Where a run's model calls ran, as each recorded it (`events.on_machine`, migration 136).

The admission gate measured the endpoint when the client was built; the row keeps 1 (stayed), 0 (left)
or NULL (unrecorded). A provider's name proves nothing (`ollama-local` can point elsewhere). One call
that left makes the run Cloud; Local needs every call recorded as stayed, so an unrecorded call
leaves the run unsaid, never Local.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping

from core.types import SENT_STATUS

__all__ = ["COLUMNS", "LEFT", "NEVER_LEFT", "SENT", "SENT_KEY", "UNSAID", "of_events", "stayed"]

#: A prompt that left for an endpoint: a model call, or a chain member sent it that failed (`SENT_STATUS`).
#: A member passed over unasked, or a `resumed` row, made no call.
SENT = (f"((e.kind = 'model_call' AND COALESCE(e.status, '') <> 'resumed') "
         f"OR (e.kind = 'model_skip' AND e.status = '{SENT_STATUS}'))")

#: The key a run's closing `model_call` row keeps in its `timings` when the prompt never left (`{"sent": false}`, `core/agent/events._terminal`): that row is the run's ending, not a call.
SENT_KEY = "sent"
NEVER_LEFT = f"(e.kind = 'model_call' AND COALESCE(CASE WHEN json_valid(e.timings) THEN json_extract(e.timings, '$.{SENT_KEY}') END = 0, 0))"
#: `SENT` without the closing rows that say nothing left: what a sentence about what WENT to a model ("sent MEMORY.md to ...") asks.
LEFT = f"({SENT} AND NOT {NEVER_LEFT})"
#: What the place of a run is read from: `LEFT`, and a closing row of a model on this machine (a run refused there stayed there). A cloud model the prompt never left for
#: counts for nothing. The browser's twin is `neverLeft` in `frontend/src/surfaces/chat/receiptFacts.ts`.
_PLACED = f"({LEFT} OR ({SENT} AND e.on_machine = 1))"

#: Calls, stayed and left, summed on the spend's join (events aliased `e`); unrecorded is in `calls` only.
COLUMNS = (f"COALESCE(SUM({_PLACED}), 0) AS calls, "
           f"COALESCE(SUM({_PLACED} AND e.on_machine = 1), 0) AS here, "
           f"COALESCE(SUM({_PLACED} AND e.on_machine = 0), 0) AS away")

#: The same columns on a store behind 136, which has no `on_machine`: nothing was recorded, so every run is unsaid.
UNSAID = "0 AS calls, 0 AS here, 0 AS away"


def stayed(counts: Mapping) -> bool | None:
    """Whether the run stayed on this machine, from the `COLUMNS` of its row. None until a call says, and when any call went unrecorded."""
    if counts["away"]:
        return False
    return True if counts["calls"] and counts["here"] == counts["calls"] else None


def _never_left(event: Mapping) -> bool:
    """`NEVER_LEFT` of a row already read. The room writes `timings`, so a text that is not an object says nothing."""
    try:
        said = json.loads(event.get("timings") or "{}")
    except (TypeError, ValueError):
        return False
    return event.get("kind") == "model_call" and isinstance(said, dict) and said.get(SENT_KEY) is False


def of_events(events: Iterable[Mapping]) -> bool | None:
    """`stayed` over a run's event rows already read (`SELECT *`), counted as `COLUMNS` counts them."""
    calls = here = away = 0
    for event in events:
        kind, status = event.get("kind"), event.get("status")
        if not ((kind == "model_call" and status != "resumed") or (kind == "model_skip" and status == SENT_STATUS)):
            continue
        if event.get("on_machine") != 1 and _never_left(event):
            continue
        calls += 1
        here += event.get("on_machine") == 1
        away += event.get("on_machine") == 0
    return stayed({"calls": calls, "here": here, "away": away})

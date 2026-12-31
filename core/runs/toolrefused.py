"""A refused tool call: the one rule behind the chat's "Refused" row and Activity's Refused reading, and the reason the row gives.

A call is refused when it did not run because the safety check, the console's own gate or the owner said no: `allowed = 0` on its `events` row, whatever its status
(`denied`, `challenged`, ...). A call held for a card or parked for the owner's morning also writes `allowed = 0`, but it is a wait (`core.types.WAITS`) and is never
refused. `frontend/src/kernel/lib/calls.ts` `isRefused` is this rule's twin, and `frontend/tests/fixtures/refused-rule.json` holds both to one table (`tests/api/test_events_refusals.py`).

The reason is the sentence the model was given, minus the lead that names the rule ("Denied by policy [no-secret-paths]: ..."): a rule's id is for the log, never for the
owner's eyes. The browser cuts it to its first clause.
"""

from __future__ import annotations

import re

from core.types import WAITS

__all__ = ["is_refused", "sql", "why", "WHY_CHARS"]

#: The most characters of a reason a row carries.
WHY_CHARS = 300

_LEAD = re.compile(r"^(?:Denied by policy|Refused|Not run)(?:\s*\[[^\]\n]*\])?\s*[:.]\s*")
_RULE_ID = re.compile(r"\s*\[[a-z][a-z0-9_.:-]*\]")


def is_refused(allowed: int | None, status: str | None) -> bool:
    """Is a tool call row, with this `allowed` and `status`, a refused call?"""
    return allowed == 0 and (status or "") not in WAITS


def sql(alias: str = "") -> str:
    """The `WHERE` terms that pick the refused tool calls, for a table of `events` named `alias` (no alias for the table itself)."""
    at = f"{alias}." if alias else ""
    return f"{at}kind = 'tool_call' AND {at}allowed = 0 AND COALESCE({at}status, '') NOT IN ({', '.join(repr(w) for w in WAITS)})"


def why(says: str | None) -> str:
    """The reason a refused call was given, in the model's own words without the rule that said it, cut at `WHY_CHARS`; empty when there are none."""
    text = _RULE_ID.sub("", _LEAD.sub("", " ".join(str(says or "").split()), count=1))
    return text[:WHY_CHARS].strip()

"""What became of a tool call, said once: the `outcome` on every `tool_call` row of `events` (migration 169) and the one derivation and the one set of questions every reader asks it.

`of` is the only place `allowed` and `status` are read together to say what a call came to; `Event` calls it when a call is recorded and the audit fold when it moves a row.
A reader names the outcomes it means (`REFUSALS`, `WAITS`, `PERFORMED`) and filters with `sql`; none re-derives them from `allowed` or `status`
(`tests/repo/test_one_outcome.py`). The browser holds the same eight words in `frontend/src/kernel/lib/calls.ts`.

Beneath the database layer on purpose: `core.db` reads it too.
"""

from __future__ import annotations

from enum import StrEnum

__all__ = ["Outcome", "REFUSALS", "WAITS", "PERFORMED", "of", "sql"]


class Outcome(StrEnum):
    """One word per tool call. A call that stopped on a card and ran later is two rows: `held`, then what it came to."""

    #: It ran and gave an answer.
    RAN = "ran"
    #: It ran and went wrong: a tool error, a non-zero exit, a service that said no.
    FAILED = "failed"
    #: It did not run: the safety check, the console's own gate or the owner said no.
    REFUSED = "refused"
    #: It did not run: the critic returned it to the model before any card, and the same call sent again goes to the owner.
    SENT_BACK = "sent_back"
    #: It stopped on the owner's card.
    HELD = "held"
    #: It is parked for the owner's morning (a task's pause).
    PARKED = "parked"
    #: It was never decided: the owner steered mid-reply, or it is the call just allowed, sent again.
    SKIPPED = "skipped"
    #: A held-back plugin tool, made callable and nothing more: no call.
    LOADED = "loaded"


#: What every screen calls "Refused": the call did not run because something or someone said no. A call the critic sent back is one: it never ran (`docs/specs/6-interface.md`, `facts.today`).
REFUSALS = (Outcome.REFUSED, Outcome.SENT_BACK)
#: A wait, neither a try nor a refusal: no count of what a turn's calls came to includes it.
WAITS = (Outcome.HELD, Outcome.PARKED)
#: Calls that reached their tool.
PERFORMED = (Outcome.RAN, Outcome.FAILED)

#: The statuses the loop writes that name an outcome whatever `allowed` says (a held or parked call writes `allowed = 0` too).
_BY_STATUS = {"loaded": Outcome.LOADED, "parked": Outcome.PARKED, "needs_approval": Outcome.HELD, "challenged": Outcome.SENT_BACK, "denied": Outcome.REFUSED,
              "skipped": Outcome.SKIPPED}


def of(allowed: int | None, status: str | None) -> Outcome:
    """The outcome of a call recorded with this `allowed` (1 let, 0 said no, NULL nobody decided) and `status`."""
    if named := _BY_STATUS.get(status or ""):
        return named
    if allowed == 0:
        return Outcome.REFUSED
    return Outcome.FAILED if status == "error" else Outcome.RAN


def sql(outcomes: tuple[Outcome, ...] | Outcome, alias: str = "") -> str:
    """The `outcome IN (...)` term for these outcomes, on the `events` table named `alias` (no alias: the table itself). These are this module's own words, never a request's."""
    chosen = (outcomes,) if isinstance(outcomes, Outcome) else outcomes
    return f"{alias + '.' if alias else ''}outcome IN ({', '.join(repr(str(o)) for o in chosen)})"

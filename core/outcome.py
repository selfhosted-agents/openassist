"""What became of a tool call, said once: the `outcome` on every `tool_call` row of `events` (migration 170) and the one derivation and the one set of questions every reader asks it.

`of` is the only place `allowed`, `status` and the failure `reason` are read together to say what a call came to; `Event` calls it when a call is recorded and the audit fold when it moves a row.
`CASE_SQL` is the same rule for a row that has none (migration 170 holds a frozen copy, a test holds the two equal; the door's boot fills a row an older build left bare).
A reader names the outcomes it means (`REFUSALS`, `WAITS`, `PERFORMED`) and filters with `sql`; none re-derives them from `allowed` or `status`
(`tests/repo/test_one_outcome.py`). A reader that keeps a call out of a taint or egress decision asks `performed`, which also keeps a row with no outcome.
The browser holds the same nine words in `frontend/src/kernel/lib/calls.ts`.

Beneath the database layer on purpose: `core.db` reads it too.
"""

from __future__ import annotations

from enum import StrEnum

__all__ = ["Outcome", "REFUSALS", "WAITS", "PERFORMED", "FAILURES", "NOT_RUN_REASON", "REASON_SQL", "CASE_SQL", "of", "sql", "not_sql", "performed"]


class Outcome(StrEnum):
    """One word per tool call. A call that stopped on a card and ran later is two rows: `held`, then what it came to."""

    #: It ran and gave an answer.
    RAN = "ran"
    #: It ran and went wrong: a tool error, a non-zero exit, a service that said no.
    FAILED = "failed"
    #: It ended in an error and the tool itself said nothing was done (failure reason `not_run`). An error with no such word is `failed`: nothing else proves it did not run.
    NOT_RUN = "not_run"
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
#: Calls that ended in an error, reached or not: what a connector's failure count says.
FAILURES = (Outcome.FAILED, Outcome.NOT_RUN)

#: The failure reason (`core.runs.record.TOOL_FAILURES`, filed on `tool_outputs.reason`) that says the call did nothing: the only proof an errored call did not run.
NOT_RUN_REASON = "not_run"

#: The failure reason a row's `tool_outputs` holds, as SQL over `events` (its key is `(trace_id, event_id)`, unique): what `of` is given for a row read back from the database.
REASON_SQL = "(SELECT o.reason FROM tool_outputs o WHERE o.trace_id = events.trace_id AND o.event_id = events.id)"

#: The statuses the loop writes that name an outcome whatever `allowed` says (a held or parked call writes `allowed = 0` too).
_BY_STATUS = {"loaded": Outcome.LOADED, "parked": Outcome.PARKED, "needs_approval": Outcome.HELD, "challenged": Outcome.SENT_BACK, "denied": Outcome.REFUSED,
              "skipped": Outcome.SKIPPED}


def of(allowed: int | None, status: str | None, reason: str | None = None) -> Outcome:
    """The outcome of a call recorded with this `allowed` (1 let, 0 said no, NULL nobody decided), `status` and failure `reason` (`tool_outputs.reason`).
    An error is `failed` unless `reason` proves it never ran: a call nobody decided may still have executed (a broker that failed after taking the request)."""
    if named := _BY_STATUS.get(status or ""):
        return named
    if allowed == 0:
        return Outcome.REFUSED
    if status == "error":
        return Outcome.NOT_RUN if reason == NOT_RUN_REASON else Outcome.FAILED
    return Outcome.RAN


def _case() -> str:
    """`of` as SQL over an `events` row's `allowed` and `status` and the `reason` filed on its `tool_outputs` row, built from the same table, for a row that has no outcome.
    Only for `UPDATE events`: it names the row being updated as `events`."""
    named = "".join(f"\n  WHEN status = '{status}' THEN '{outcome.value}'" for status, outcome in _BY_STATUS.items())
    return (f"CASE{named}\n  WHEN allowed = 0 THEN '{Outcome.REFUSED.value}'\n  WHEN status = 'error' AND {REASON_SQL} = '{NOT_RUN_REASON}' THEN '{Outcome.NOT_RUN.value}'"
            f"\n  WHEN status = 'error' THEN '{Outcome.FAILED.value}'\n  ELSE '{Outcome.RAN.value}' END")


CASE_SQL = _case()


def sql(outcomes: tuple[Outcome, ...] | Outcome, alias: str = "", *, unknown: bool = False) -> str:
    """The `outcome IN (...)` term for these outcomes, on the `events` table named `alias` (no alias: the table itself). `unknown` also keeps a row whose outcome was never written
    (for a reader that must not lose a call because nobody wrote its word). These are this module's own words, never a request's."""
    chosen = (outcomes,) if isinstance(outcomes, Outcome) else outcomes
    column = f"{alias + '.' if alias else ''}outcome"
    term = f"{column} IN ({', '.join(repr(str(o)) for o in chosen)})"
    return f"({column} IS NULL OR {term})" if unknown else term


def not_sql(outcomes: tuple[Outcome, ...] | Outcome, alias: str = "") -> str:
    """The term for a row that is none of these outcomes, a row with no outcome included (`NOT outcome IN (...)` is NULL for it, and drops the row)."""
    chosen = (outcomes,) if isinstance(outcomes, Outcome) else outcomes
    return f"COALESCE({alias + '.' if alias else ''}outcome, '') NOT IN ({', '.join(repr(str(o)) for o in chosen)})"


def performed(alias: str = "") -> str:
    """The calls that reached their tool, and a row with no outcome: what a taint or egress decision counts, since an outside read it lost would read as the model's own."""
    return sql(PERFORMED, alias, unknown=True)

"""WHY AN OCCURRENCE FAILED, as a code the Tasks list can act on, never read out of what a model said.

A failed occurrence's words come from this process's sentences, the console's record of a turn the room
never took, or the model's last words. Matching "sentinel" in that text would read a model's sentence as
the system's, so the code is worked out from the status and facts the console wrote (`core/runs/refusal.py`'s
checkpoint, the constants below), only for a `failed` or `unfinished` occurrence. The daemon's sentences
are matched whole; the relay's (`MINT_REFUSED`, `MINT_UNREACHED`) by their start, only when no run happened.

`unreachable`: the sentinel could not be asked; nothing ran; it is tried again. `refused`: it said no, or
the safety check refused every tool tried (an `unfinished` reason opening with `honest.REFUSED_SAID`, which
only the console writes). `tools_fill_window`: the tools offered fill the model's window, so nothing was sent. `not_on_this_machine`: the task is held to this machine and its model is not on it.
"""

from __future__ import annotations

from core.jobs.scheduler import honest as honest_mod

__all__ = ["FAILED", "MINT_REFUSED", "MINT_UNREACHED", "NOT_REACHED", "NOT_STARTED", "STOPPED", "STILL_RUNNING", "PAST_ITS_BUDGET", "REFUSED", "TOOLS_FILL_WINDOW",
           "NOT_ON_THIS_MACHINE", "UNREACHABLE", "code_of"]

NOT_REACHED = "The sentinel could not be reached, so nothing ran. It is tried again shortly; if it stays down, run it again from its page, or it runs at its next time."
#: A job the sentinel would not mint a capability for did not run at all.
NOT_STARTED = "The sentinel would not start this run, so nothing ran. Run it again from its page; a repeating job also runs at its next time."
#: How the console's record of a turn the room never took begins (`core/agent/loop/relay.py`): with no model run,
#: the occurrence was refused or never reached the sentinel, whatever words follow.
MINT_REFUSED = "the sentinel did not mint a capability for this turn: "
MINT_UNREACHED = "the sentinel could not be reached, so this turn did not run: "

#: What a stopped occurrence says. Never the run's own output: a stop that lands after the first word leaves that word (`The`) as the run's output, and the Tasks list showed it as the reason.
STOPPED = "Stopped before it finished."
#: What the clock says of an occurrence it found running when it started and took back from the agent, which is still finishing it.
STILL_RUNNING = "The console restarted while this was running. The assistant is still finishing it, and the result is recorded here when it ends."
#: What the clock says of an occurrence it followed after a restart and stopped waiting for: the assistant went on saying it held the run past the longest the job may take (`queue.budget_s`).
PAST_ITS_BUDGET = "This ran past the longest it is allowed to take, so it is marked failed here. If the assistant finished it later, the result is in its run."

UNREACHABLE, REFUSED, TOOLS_FILL_WINDOW, NOT_ON_THIS_MACHINE = "unreachable", "refused", "tools_fill_window", "not_on_this_machine"
#: The statuses an occurrence ends in when it failed: only these have a code.
FAILED = frozenset({"failed", "error", "dead", "refused", "budget_exceeded", "timeout"})


def code_of(status: str | None, reason: str | None, refusal: dict | None = None, *, ran: bool = False) -> str | None:
    """The code of a failed or unfinished occurrence, or None (did not fail, no record, or look-alike words).

    `ran` says the run reached the loop (a run row exists for its trace): a failed mint has a trace and no
    run row, and a run that started and ended on matching words ended on the model's words."""
    if str(status or "") == honest_mod.UNFINISHED:
        return REFUSED if str(reason or "").startswith(honest_mod.REFUSED_SAID) else None
    if str(status or "") not in FAILED:
        return None
    if refusal and refusal.get("reason") in (TOOLS_FILL_WINDOW, NOT_ON_THIS_MACHINE):
        return refusal["reason"]
    said = str(reason or "")
    if ran:
        return None
    if said == NOT_REACHED or said.startswith(MINT_UNREACHED):
        return UNREACHABLE
    if said == NOT_STARTED or said.startswith(MINT_REFUSED):
        return REFUSED
    return None

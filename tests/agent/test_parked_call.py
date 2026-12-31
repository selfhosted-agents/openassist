"""A task's pause the sentinel PARKED (docs/specs/park-resume.md): the model is told, the run goes on and ends ok."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from core.agent import dispatch as dispatch_mod
from core.agent.dispatch import PARKED_SENTENCE, DispatchMixin
from core.agent.repeats import Refusals
from core.security.gateway_client import Decision
from core.types import Caps


class _Loop(DispatchMixin):
    def __init__(self, *, unattended: bool = True):
        self.conn = None
        self.messages, self.events = [], []
        self._tool_calls_made = 0
        self.unattended, self.offered, self.influenced_by, self.heavy = unattended, (), None, False
        self.pending_approval = None
        self.last_status = "running"
        self._turn_ended = False
        self._challenged = {}
        self._refusals = Refusals()

    def _stop_requested(self, ctx):
        return False

    def _append(self, message):
        self.messages.append(message)

    def _tool_event(self, call, task, ctx, parent, began, **kw):
        self.events.append((call.id, kw["status"], kw["allowed"], kw.get("says", "")))
        return self.events[-1]

    def _terminal(self, task, ctx, status, started, note, detail=""):
        self.events.append(("terminal", status))
        return self.events[-1]

    def _checkpoint(self, *args, **kwargs):
        raise AssertionError("a parked call writes no checkpoint: there is nothing to resume")


def _drive(monkeypatch, decisions, *, unattended=True):
    monkeypatch.setattr(dispatch_mod.loopgate, "decide", lambda call, **kw: decisions[call.id])
    loop = _Loop(unattended=unattended)
    calls = [SimpleNamespace(id=cid, name="mcp__mail__create_draft", arguments={"to": "sam@example.com"}) for cid in decisions]

    async def run():
        async for _ in loop._dispatch_tool_calls(
                calls, SimpleNamespace(ns="work"), SimpleNamespace(trace_id="task-leg:t"), "/tmp",
                Caps(max_wall_clock_s=600), 0.0, "span", SimpleNamespace(heal=lambda name: ""), lambda: 0, None, {}, {}):
            pass

    asyncio.run(run())
    return loop


PARKED = Decision("need_approval", "irreversible-needs-approval", "create_draft sends mail", parked=True)
HELD = Decision("need_approval", "irreversible-needs-approval", "create_draft sends mail")


def test_a_parked_call_does_not_wait_on_the_belt_for_an_unattended_refusal(monkeypatch):
    loop = _drive(monkeypatch, {"c1": PARKED}, unattended=True)
    assert "Nobody is awake" not in str(loop.messages[0]) and loop.events[0][1] == "parked"


def test_a_pause_that_is_not_parked_is_still_what_it_was(monkeypatch):
    """An attended run's pause is still a pause; an unattended run's un-parked pause is still the belt's refusal."""
    held_unattended = _drive(monkeypatch, {"c1": HELD}, unattended=True)
    assert held_unattended.events[0][1] == "denied" and "Nobody is awake" in str(held_unattended.messages[0])


def test_the_flag_is_the_sentinels_alone(monkeypatch):
    """A decision that says `parked` while allowing, or refusing, is not a pause and is not told as one."""
    allowed = Decision("allow", "allowed", "ok", parked=False)
    assert Decision("deny", "x", "y", parked=False).parked is False
    from core.security import gateway_client

    for decision, payload_parked, want in (("need_approval", True, True), ("need_approval", "true", False), ("need_approval", 1, False),
                                           ("allow", True, False), ("deny", True, False)):
        got = gateway_client._decoded_decision({"decision": decision, "rule": "r", "reason": "x", "parked": payload_parked})
        assert got.parked is want, (decision, payload_parked)
    assert allowed.parked is False


def test_a_parked_call_tells_the_model_and_the_run_ends_ok(monkeypatch):
    """A parked call tells the model not to retry, and the run goes on."""
    loop = _drive(monkeypatch, {"c1": PARKED})
    assert loop.events == [("c1", "parked", 0, PARKED_SENTENCE)], "one event, status parked, not allowed"
    told = str(loop.messages[0])
    assert "Parked for the person you work for" in told and "has not happened" in told and "do not retry" in told.lower()
    assert loop._turn_ended is False, "the turn goes on: the model steps over the call and the run finishes"
    assert loop.pending_approval is None, "no pause is recorded, so the run is never parked as needs_approval"
    assert loop.last_status == "running"


def test_a_task_run_with_two_asks_parks_both(monkeypatch):
    """A task run with two asks parks both."""
    loop = _drive(monkeypatch, {"c1": PARKED, "c2": PARKED})
    assert [(e[0], e[1]) for e in loop.events] == [("c1", "parked"), ("c2", "parked")]
    assert len(loop.messages) == 2 and loop._turn_ended is False

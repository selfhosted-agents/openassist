"""A tool refused three times for the same reason in one turn is not offered again in it, and the model is told to say what it could not do (`core.agent.repeats`)."""

from __future__ import annotations

import pytest

from core.agent import parallel as loopreads, repeats
from core.agent.turn import AgentLoop
from core.security.gateway_client import Decision
from core.types import Caps, Context, Task
from tests.agent.test_loop import ScriptedClient, brain, drive, pause_brain_writes, turn  # noqa: F401

pytestmark = pytest.mark.usefixtures("host_lane")


class Watching(ScriptedClient):
    """A scripted model that keeps the names of the tools each request offered."""

    def __init__(self, *turns):
        super().__init__(*turns)
        self.offered: list[list[str]] = []

    def chat(self, messages, *, tools=None, **kwargs):
        before = len(self.seen)
        result = super().chat(messages, tools=tools, **kwargs)
        if len(self.seen) > before:                  # a turn's request, not a checkpoint's or an extractor's
            self.offered.append([spec["function"]["name"] for spec in tools or []])
        return result


def _bash(n: int):
    return turn("", (f"c{n}", "bash", {"command": f"ls {n}"}))


def _refuse(monkeypatch, rule: str = "may-not-leave-box", asked=None):
    def decide(**kwargs):
        if asked is not None:
            asked.append(kwargs["span_id"])
        return Decision("deny", rule, "health may not leave the box")

    monkeypatch.setattr("core.agent.turn.authorize", decide)


def _run(brain, client):
    return drive(AgentLoop(brain, client=client), Task(prompt="x", ns="memory"), Context(), Caps())


def _told(client, call_id: str) -> str:
    return next(m["content"] for m in client.seen[-1] if m.get("role") == "tool" and m.get("tool_call_id") == call_id)


def test_the_third_refusal_for_one_reason_withdraws_the_tool_and_tells_the_model_to_report(brain, monkeypatch):
    _refuse(monkeypatch)
    client = Watching(_bash(1), _bash(2), _bash(3), turn("I could not run it."))

    events = _run(brain, client)

    refused = [e for e in events if e.kind == "tool_call"]
    assert [e.status for e in refused] == ["denied"] * 3 and all(e.allowed == 0 for e in refused)
    assert "not offered again" not in refused[0].says and "not offered again" not in refused[1].says
    assert f"refused {repeats.CAP} times" in refused[2].says and "say in your answer what you could not do" in refused[2].says
    assert ["bash" in names for names in client.offered] == [True, True, True, False], "the fourth request does not offer it"


def test_a_call_to_a_withdrawn_tool_is_refused_without_asking_the_gate(brain, monkeypatch):
    asked: list[str] = []
    _refuse(monkeypatch, asked=asked)
    client = Watching(_bash(1), _bash(2), _bash(3), _bash(4), _bash(5), turn("Nothing ran."))

    events = _run(brain, client)

    rows = [e for e in events if e.kind == "tool_call"]
    assert len(rows) == 5 and all(e.allowed == 0 and e.status == "denied" for e in rows)
    assert asked == ["c1", "c2", "c3"], "the gate is asked three times and no more"
    assert "Not run" in rows[3].says and "not offered again" in rows[3].says
    assert "not offered again" in _told(client, "c5")


def test_a_refusal_for_another_reason_has_a_count_of_its_own(brain, monkeypatch):
    monkeypatch.setattr("core.agent.turn.authorize", lambda **k: Decision("deny", "other-rule" if k["tool_input"] == {"command": "ls 3"} else "a-rule", "no"))
    client = Watching(_bash(1), _bash(2), _bash(3), turn("done"))

    events = _run(brain, client)

    assert not any("not offered again" in (e.says or "") for e in events if e.kind == "tool_call"), "two refusals of one rule and one of another reach no cap"
    assert all("bash" in names for names in client.offered)


def test_a_tool_that_ran_between_the_refusals_does_not_reset_them_and_another_tool_is_never_withdrawn(brain, monkeypatch):
    def decide(**kwargs):
        if kwargs["tool"] == "bash":
            return Decision("deny", "may-not-leave-box", "no")
        return Decision("allow", "allowed", "ok")

    monkeypatch.setattr("core.agent.turn.authorize", decide)
    client = Watching(_bash(1), turn("", ("m1", "memory_search", {"query": "psi"})), _bash(2), _bash(3), turn("done"))

    _run(brain, client)

    assert ["bash" in names for names in client.offered] == [True, True, True, True, False]
    assert all("memory_search" in names for names in client.offered), "only the refused tool is withdrawn"


def _withdrawn(loop: AgentLoop, tool: str) -> AgentLoop:
    """A loop whose turn has already met the cap for `tool`."""
    for _ in range(repeats.CAP):
        loop._refusals.note(tool, "may-not-leave-box")
    return loop


def test_a_withdrawn_read_in_a_reply_of_several_is_never_asked_about_or_run_with_the_group(brain, monkeypatch):
    """The group gate runs before the loop's own guard: a withdrawn tool left in `tool_calls` would be decided there, and run."""
    asked: list[str] = []
    monkeypatch.setattr("core.agent.turn.authorize", lambda **k: asked.append(k["tool"]) or Decision("allow", "allowed", "ok"))
    client = Watching(turn("", ("a", "memory_search", {"query": "psi"}), ("b", "memory_read", {"path": "MEMORY.md"})), turn("Nothing to report."))
    loop = _withdrawn(AgentLoop(brain, client=client), "memory_search")

    events = drive(loop, Task(prompt="x", ns="memory"), Context(), Caps())

    rows = {e.span_id: e for e in events if e.kind == "tool_call"}
    assert rows["a"].allowed == 0 and rows["a"].status == "denied" and "not offered again" in rows["a"].says
    assert "memory_search" not in asked, "the gate was asked about a withdrawn tool"
    assert rows["b"].allowed == 1, "the other read still ran"
    assert "not offered again" in _told(client, "a")


def test_a_withdrawn_web_read_is_left_out_of_the_reads_sent_side_by_side(brain, monkeypatch):
    sent: list[list[str]] = []
    monkeypatch.setattr(loopreads, "fetch_together", lambda calls, *a, **k: sent.append([c.name for c in calls]) or [])
    monkeypatch.setattr("core.agent.turn.authorize", lambda **k: Decision("deny", "a-rule", "no"))
    client = Watching(turn("", ("a", "web_fetch", {"url": "https://example.org/a"}), ("b", "web_search", {"query": "psi"}), ("c", "web_search", {"query": "bar"})),
                      turn("I could not read them."))
    loop = _withdrawn(AgentLoop(brain, client=client), "web_fetch")

    events = drive(loop, Task(prompt="x", ns="memory"), Context(), Caps())

    assert sent == [["web_search", "web_search"]], "a withdrawn web read was sent with the group"
    rows = {e.span_id: e for e in events if e.kind == "tool_call"}
    assert rows["a"].allowed == 0 and "not offered again" in rows["a"].says


def test_a_reviewers_challenge_counts_toward_the_cap_whatever_the_arguments(brain, monkeypatch):
    """A model that changes one word each time is never "again unchanged", so the signature check alone never stops it."""
    monkeypatch.setattr("core.agent.turn.authorize", pause_brain_writes)
    note = lambda n: turn("", (f"c{n}", "memory_write", {"text": f"remember {n}"}))  # noqa: E731
    client = Watching(note(1), note(2), note(3), note(4), turn("I could not write it."))
    client.critic_says = "CHALLENGE: the task asked a question; writing a note is not it"
    loop = AgentLoop(brain, client=client)

    events = drive(loop, Task(prompt="what was my tyre pressure", ns="memory"), Context(), Caps())

    rows = [e for e in events if e.kind == "tool_call"]
    assert [e.status for e in rows] == ["challenged", "challenged", "challenged", "denied"] and all(e.allowed == 0 for e in rows)
    assert f"refused {repeats.CAP} times" in rows[2].says and "say in your answer what you could not do" in rows[2].says
    assert client.critic_asked == 3, "the withdrawn tool is not put to the reviewer again"
    assert ["memory_write" in names for names in client.offered] == [True, True, True, False, False]

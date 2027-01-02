"""A background task runs under the mode of the turn that started it."""
from __future__ import annotations

import asyncio

import pytest

from core.agent import toolbox as tools_mod
from core.agent.turn import AgentLoop
from core.db.events import SqliteEventSink
from core.agent.loop import mode as mode_mod
from core.agent.loop import replay as replay_mod
from core.runs.record import ToolResult
from core.security.gateway_client import Decision
from core.sessions import store as sessions_mod
from core.agent.subagents import escalate as escalate_mod
from core.agent.subagents import retry as retry_mod
from core.agent.subagents import tasks as subagents
from core.types import Caps, Context, Task, now_ms
from tests.agent.test_loop import ScriptedClient, turn
from tests.doubles import parent_run

WRITE = "memory_write"


@pytest.fixture
def ran(monkeypatch):
    """What the tools actually performed; the policy gate allows everything."""
    seen: list[str] = []

    def perform(name, arguments, **kwargs):
        seen.append(name)
        return ToolResult("ran")

    monkeypatch.setattr("core.agent.turn.authorize",
                        lambda **kw: Decision("allow", "allowed", "ok"))
    monkeypatch.setattr(tools_mod, "perform", perform)
    return seen


def _parent(conn, mode="act", approved=False):
    conversation = sessions_mod.create(conn, title="c").id
    trace = parent_run(conn, conversation)
    mode_mod.stamp(conn, trace, type("R", (), {"mode": mode, "plan_approved": approved})())
    return trace


def _child(conn, parent):
    return subagents.create_row(conn, parent, "span-1", title="look it up")


def _columns(conn, trace):
    return tuple(conn.execute("SELECT mode, plan_approved FROM runs WHERE trace_id = ?",
                              (trace,)).fetchone())


def _drive_write(conn, trace):
    """The child's first act: one write, run the way a background task runs it."""
    SqliteEventSink(conn).start_run(trace, "a task", "work", "cheap", "provider:ollama-local",
                                    Caps(), now_ms(), source="subagent")
    adapter = AgentLoop(conn, client=ScriptedClient(turn("", ("c1", WRITE, {"path": "x.md", "text": "x"})),
                                                    turn("done")),
                        checkpointer=replay_mod.make_checkpointer(conn))

    async def go():
        return [e async for e in adapter.run_task(
            Task(prompt="x", ns="work"), Context(trace_id=trace), Caps())]

    asyncio.run(go())
    return adapter


def _cards(conn, trace):
    return [(r["tool"], r["rule"]) for r in conn.execute(
        "SELECT tool, rule FROM approvals WHERE trace_id = ? ORDER BY id", (trace,))]


@pytest.mark.parametrize("mode,approved", [("plan", False), ("plan", True)])
def test_a_child_row_carries_its_parents_mode_and_plan_approval(brain, mode, approved):
    parent = _parent(brain, mode, approved)
    assert _columns(brain, _child(brain, parent)) == (mode, int(approved))


def test_an_act_parents_child_row_is_the_column_defaults(brain):
    parent = _parent(brain)
    assert _columns(brain, _child(brain, parent)) == ("act", 0)


def test_the_mode_is_read_from_the_parents_row_not_from_any_request(brain):
    """A resumed parent leg rebuilds its request from the row with no mode, so the row is all the spawn has."""
    parent = _parent(brain, "plan")
    assert getattr(subagents.parent_request(brain, parent), "mode", "act") == "act"
    assert _columns(brain, _child(brain, parent)) == ("plan", 0)


def test_in_an_unapproved_plan_the_childs_first_write_files_a_card_under_its_own_trace(brain, ran):
    parent = _parent(brain, "plan")
    child = _child(brain, parent)
    adapter = _drive_write(brain, child)

    assert _cards(brain, child) == [(WRITE, "MODE:plan")]
    assert _cards(brain, parent) == []
    assert ran == [] and adapter.last_status == "needs_approval"


def test_the_parents_allow_for_this_task_does_not_free_the_child(brain, ran):
    parent = _parent(brain, "plan")
    brain.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "decided_at, decision, scope) VALUES (?, 'g', 'work', ?, 'MODE:plan', 'x', ?, ?, "
        "'approved', 'run')", (parent, WRITE, now_ms(), now_ms()))
    brain.commit()
    child = _child(brain, parent)
    _drive_write(brain, child)

    assert _cards(brain, child) == [(WRITE, "MODE:plan")] and ran == []


def test_an_act_parents_child_writes_with_no_card(brain, ran):
    child = _child(brain, _parent(brain))
    adapter = _drive_write(brain, child)

    assert ran == [WRITE] and _cards(brain, child) == []
    assert adapter.last_status == "ok"
    assert _columns(brain, child) == ("act", 0), "the run did not write the row either"


def test_a_plan_approved_parents_child_runs_as_act_does(brain, ran):
    child = _child(brain, _parent(brain, "plan", True))
    adapter = _drive_write(brain, child)

    assert ran == [WRITE] and _cards(brain, child) == [] and adapter.last_status == "ok"


def _stuck(conn, parent):
    child = _child(conn, parent)
    with conn:
        conn.execute("UPDATE runs SET status = ? WHERE trace_id = ?",
                     (escalate_mod.STUCK_STATUSES[0], child))
    return child


@pytest.mark.parametrize("mode,approved", [("plan", False), ("plan", True)])
def test_the_retry_row_of_a_stuck_child_carries_the_same_pair(brain, mode, approved):
    stuck = _stuck(brain, _parent(brain, mode, approved))
    retry = retry_mod.create_escalation_row(brain, stuck, task="again", route_why="stuck")
    assert _columns(brain, retry) == (mode, int(approved))


def test_a_retry_of_an_act_childs_row_is_the_column_defaults(brain):
    stuck = _stuck(brain, _parent(brain))
    retry = retry_mod.create_escalation_row(brain, stuck, task="again", route_why="stuck")
    assert _columns(brain, retry) == ("act", 0)


def test_in_an_unapproved_plan_the_retrys_first_write_files_its_own_card(brain, ran):
    stuck = _stuck(brain, _parent(brain, "plan"))
    retry = retry_mod.create_escalation_row(brain, stuck, task="again", route_why="stuck")
    _drive_write(brain, retry)
    assert _cards(brain, retry) == [(WRITE, "MODE:plan")] and ran == []

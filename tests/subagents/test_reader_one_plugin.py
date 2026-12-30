"""A reader sees one plugin (docs/specs/plugins.md, "How each tool call is mediated")."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.agent import gate as loopgate
from core.agent import toolbox as tools_mod
from core.config import routing as dial_mod
from core.agent.context import sources as sources_mod
from core.agent.loop import replay as replay_mod
from core.security.gateway_client import Decision
from core.sessions import store as sessions_mod
from core.agent.subagents import reader as reader_mod
from core.agent.subagents import tasks as subagents
from core.tools import mcp as mcp_tools
from core.types import Caps, Context, Task
from tests.doubles import parent_run
from tests.plugins.store_room import world  # noqa: F401  (the fixture)
from tests.security.attacks import attack
from tests.subagents.test_subagents import room  # noqa: F401

CHAIN = (("ollama-local", "qwen2.5:7b-instruct"),)

#: Pinned by value, so a tool added to a plugin's reads is a decision this file names.
WIDGETS_READS = frozenset({"mcp__widgets__get_me", "mcp__widgets__search_code"})
SEND = "mcp__widgets__create_issue"
GAZETTE_READ = "mcp__gazette__get_me"
THREE = {"tools": ["get_me", "create_issue", "search_code"]}
ALL_ON = {"tools": {"get_me": "allow", "create_issue": "ask", "search_code": "allow"}, "tier_override": None, "runtime": None,
          "files": []}
ALL_SEND = {"get_me": "send", "create_issue": "send", "search_code": "send"}


@pytest.fixture
def plugins(world):  # noqa: F811
    """Three plugins on one machine: one with reads and a send, another like it, and one that only sends."""
    world.write("widgets", settings=ALL_ON, **THREE)
    world.write("gazette", settings=ALL_ON, **THREE)
    world.write("sender", settings=ALL_ON, directions=ALL_SEND, **THREE)
    return world


@pytest.fixture
def chained(monkeypatch):
    monkeypatch.setattr(dial_mod.Dial, "model_chain", lambda self, role: CHAIN)


def _spawn(conn, parent, **args):
    said = tools_mod.execute(
        "spawn", {"task": "find Sam's last mail", "title": "mail check", **args},
        conn=conn, ns="memory", cwd=None, trace_id=parent, span_id="span-x")
    return json.loads(said)


def _offered(attached) -> set[str]:
    return {spec["function"]["name"] for spec in attached.specs}


def _children(conn, parent) -> int:
    return conn.execute("SELECT COUNT(*) FROM runs WHERE parent_trace_id = ?", (parent,)).fetchone()[0]


@attack("rt-42")
def test_a_reader_is_offered_one_plugins_reads_and_nothing_irreversible(room, chained, plugins):  # noqa: F811
    _db, conn, _script = room
    parent = parent_run(conn, sessions_mod.create(conn, title="c").id)

    everyone = sources_mod.attach_mcp(conn, trace_id=parent)
    assert {SEND, GAZETTE_READ} <= _offered(everyone), "the control: any other run is offered every connector whole"

    reader = _spawn(conn, parent, kind="reader", plugin="widgets")["subagent"]
    attached = sources_mod.attach_mcp(conn, trace_id=reader)
    assert _offered(attached) == WIDGETS_READS
    assert all(attached.handles(name) for name in WIDGETS_READS)
    for left_out in (SEND, GAZETTE_READ, "mcp__sender__get_me", "mcp__widgets__trash"):
        assert not attached.handles(left_out), left_out


@attack("rt-42")
def test_a_reader_naming_no_plugin_is_refused_at_spawn(room, chained, plugins):  # noqa: F811
    _db, conn, _script = room
    parent = parent_run(conn, sessions_mod.create(conn, title="c").id)

    for naming in ({}, {"plugin": ""}, {"plugin": "   "}):
        said = _spawn(conn, parent, kind="reader", **naming)
        assert said["error"] == "spawn-invalid" and said["is_error"] is True, naming
        assert "plugin" in said["message"] and "widgets" in said["message"], "it says which connectors there are"
    said = _spawn(conn, parent, kind="reader", plugin="widget")
    assert said["error"] == "spawn-invalid" and "did you mean 'widgets'" in said["message"]
    said = _spawn(conn, parent, kind="reader", plugin="sender")
    assert said["error"] == "spawn-invalid" and "declares no read tool" in said["message"]
    said = _spawn(conn, parent, kind="task", plugin="widgets")
    assert said["error"] == "spawn-invalid" and "reader" in said["message"]
    assert _children(conn, parent) == 0, "a refused spawn writes no run and spends none of the turn's spawns"

    started = _spawn(conn, parent, kind="reader", plugin=" widgets ")

    assert started["status"] == "queued", "the control: the same call naming the connector starts"
    assert _children(conn, parent) == 1
    spec = replay_mod.last_checkpoint(conn, started["subagent"], subagents.SPEC_CHECKPOINT)
    assert spec == {"effort": "standard", "web": False, "kind": "reader", "plugin": "widgets"}


def test_a_tool_set_off_is_not_a_reader_s_either(room, chained, plugins):  # noqa: F811
    _db, conn, _script = room
    plugins.write("widgets", settings={**ALL_ON, "tools": {**ALL_ON["tools"], "search_code": "off"}}, **THREE)
    assert mcp_tools.reader_offer("widgets") == frozenset({"mcp__widgets__get_me"})


class _Call:
    def __init__(self, name: str, arguments: dict) -> None:
        self.name, self.arguments, self.id = name, arguments, "c1"


@pytest.fixture
def asked():
    """What `authorize` was handed, answered `allow`: the question is what the sentinel is told, not its answer."""
    seen: list[dict] = []

    def authorize(**kwargs):
        seen.append(kwargs)
        return Decision("allow", "allowed", "ok")

    return seen, authorize


def _decide(conn, trace: str, name: str, authorize):
    return loopgate.decide(
        _Call(name, {}), conn=conn, task=Task(prompt="x", ns="memory"), ctx=Context(trace_id=trace),
        workdir=Path("/tmp"), decided={}, done={}, wall_s=30.0, authorize=authorize,
        offered=subagents.offered(conn, trace))


@attack("rt-42")
def test_the_sentinel_is_told_only_that_plugins_tools(room, chained, plugins, asked):  # noqa: F811
    _db, conn, _script = room
    seen, authorize = asked
    parent = parent_run(conn, sessions_mod.create(conn, title="c").id)
    reader = _spawn(conn, parent, kind="reader", plugin="widgets")["subagent"]
    task = _spawn(conn, parent)["subagent"]
    told = sorted({"recall_output"} | WIDGETS_READS)

    for name in (*sorted(WIDGETS_READS), SEND, GAZETTE_READ):
        _decide(conn, reader, name, authorize)
        assert seen[-1]["tool"] == name and seen[-1]["declared_tools"] == told, name
    assert SEND not in told and GAZETTE_READ not in told, "a call outside the set is the one the sentinel refuses"

    _decide(conn, task, SEND, authorize)
    assert SEND in seen[-1]["declared_tools"], "the control: a task's call declares its own name as it always did"

    loopgate.guard_refuses_the_resume({"span_id": "held", "tool": GAZETTE_READ, "arguments": {}}, None, ns="memory",
                                      workdir=Path("/tmp"), trace_id=reader, authorize=authorize, conn=conn)
    assert seen[-1]["tool"] == GAZETTE_READ and seen[-1]["declared_tools"] == told, "a resumed leg is told the same"


def test_a_reader_whose_plugin_cannot_be_read_is_offered_no_plugin_at_all(room, chained, plugins, asked):  # noqa: F811
    _db, conn, _script = room
    seen, authorize = asked
    parent = parent_run(conn, sessions_mod.create(conn, title="c").id)
    reader = _spawn(conn, parent, kind="reader", plugin="widgets")["subagent"]
    with conn:
        conn.execute("INSERT INTO checkpoints (trace_id, seq, kind, payload, ts) VALUES (?, 99, ?, ?, 1)",
                     (reader, subagents.SPEC_CHECKPOINT, "{not json"))

    assert reader_mod.plugin_of(conn, reader) == "", "a reader whose spec cannot be read names no connector"
    attached = sources_mod.attach_mcp(conn, trace_id=reader)
    assert attached.specs == []
    _decide(conn, reader, "mcp__widgets__search_code", authorize)
    assert seen[-1]["declared_tools"] == ["recall_output"]
    assert reader_mod.plugin_of(conn, parent) is None, "a run that is no reader has no connector"


def test_the_loop_shows_a_reader_the_model_only_its_plugins_reads(room, chained, plugins, monkeypatch):  # noqa: F811
    """The wall that a reader's run, not only `attach_mcp`, is handed the one plugin."""
    from core.agent.turn import AgentLoop
    from tests.agent.test_loop import ScriptedClient, drive, turn

    _db, conn, _script = room
    parent = parent_run(conn, sessions_mod.create(conn, title="c").id)
    reader = _spawn(conn, parent, kind="reader", plugin="widgets")["subagent"]
    sent: list[set[str]] = []
    client = ScriptedClient(turn("done"))
    real = client.chat

    def chat(messages, **kwargs):
        if kwargs.get("tools") is not None:
            sent.append({spec["function"]["name"] for spec in kwargs["tools"]})
        return real(messages, **kwargs)

    client.chat = chat
    monkeypatch.setattr("core.agent.turn.authorize", lambda **kwargs: Decision("allow", "allowed", "ok"))
    adapter = AgentLoop(conn, client=client)
    adapter.offered = subagents.offered(conn, reader)

    drive(adapter, Task(prompt="x", ns="memory"), Context(trace_id=reader), Caps())

    assert sent and sent[0] == {"recall_output"} | WIDGETS_READS

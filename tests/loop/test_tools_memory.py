"""The turn flag `tools=memory`: the loop offers read and search and nothing else, and says why."""
from __future__ import annotations

import asyncio
import json
import sqlite3

import pytest

from core.agent import toolbox as tools_mod
from core.agent.turn import AgentLoop
from core.db.events import SqliteEventSink
from core.agent.loop import replay as replay_mod
from core.agent.loop import toolflag
from core.runs.record import ToolResult
from core.security.gateway_client import Decision
from core.agent.subagents import tasks as subagents_mod
from core.types import Caps, Context, Route, Task, now_ms
from tests.agent.test_loop import ScriptedClient, turn

ASKS = [("memory_write", {"text": "x"}), ("bash", {"command": "ls"}),
        ("web_fetch", {"url": "https://example.com/"}), ("mcp__time__now", {})]


@pytest.fixture
def world(brain, monkeypatch):
    """What policy was asked and what ran."""
    seen: dict[str, list] = {"authorize": [], "ran": []}

    def policy(**kwargs):
        seen["authorize"].append(kwargs["tool"])
        return Decision("allow", "allowed", "ok")

    def perform(name, arguments, **kwargs):
        seen["ran"].append(name)
        return ToolResult("ran")

    monkeypatch.setattr("core.agent.turn.authorize", policy)
    monkeypatch.setattr(tools_mod, "perform", perform)
    return seen


def _run(conn, trace="t-tools", *, flag=None):
    route = toolflag.mark(Route("provider:ollama-local", "work", Caps()), flag)
    SqliteEventSink(conn).start_run(
        trace, "a task", "work", "cheap", "provider:ollama-local", Caps(), now_ms(),
        route=json.dumps(route.to_dict()), source="chat")
    conn.execute("UPDATE runs SET conversation_id = NULL WHERE trace_id = ?", (trace,))
    return trace


def _drive(conn, trace, client):
    adapter = AgentLoop(conn, client=client, checkpointer=replay_mod.make_checkpointer(conn))
    adapter.offered = subagents_mod.offered(conn, trace)

    async def go():
        return [e async for e in adapter.run_task(
            Task(prompt="x", ns="work"), Context(trace_id=trace), Caps())]

    return adapter, asyncio.run(go())


def _tool_rows(events):
    return [(e.tool, e.allowed, e.status) for e in events if e.kind == "tool_call"]


def test_the_flag_offers_the_two_memory_readers_and_nothing_else(brain):
    flagged = _run(brain, "t-flag", flag="memory")
    plain = _run(brain, "t-plain")

    assert subagents_mod.offered(brain, flagged) == {"memory_search", "memory_read"}
    assert subagents_mod.offered(brain, plain) > {"memory_search", "memory_read", "memory_write"}


@pytest.mark.parametrize("tool,args", ASKS)
def test_a_flagged_turn_refuses_a_write_shell_network_or_mcp_call(brain, world, tool, args):
    trace = _run(brain, flag="memory")
    _, events = _drive(brain, trace, ScriptedClient(turn("", ("c1", tool, args)), turn("done")))

    assert world["ran"] == [] and world["authorize"] == [], "refused before policy was asked"
    assert _tool_rows(events) == [(tool, 0, "denied")], "the refusal is the turn's row"
    said = [e.says for e in events if e.kind == "tool_call"][0]
    assert "[tools-memory]" in said and "tools=memory" in said


def test_the_same_write_without_the_flag_reaches_policy_and_runs(brain, world):
    trace = _run(brain)
    _, events = _drive(brain, trace, ScriptedClient(
        turn("", ("c1", "memory_write", {"text": "x"})), turn("done")))

    assert world["authorize"] == ["memory_write"] and world["ran"] == ["memory_write"]
    assert _tool_rows(events) == [("memory_write", 1, "ok")]


@pytest.mark.parametrize("tool,args", ASKS[1:3])
def test_shell_and_network_asks_without_the_flag_are_not_the_flags_to_refuse(brain, world, tool, args):
    """Offered, and decided by the lane's own gate (the shell's runner, the gateway), never by the flag."""
    trace = _run(brain)
    _, events = _drive(brain, trace, ScriptedClient(turn("", ("c1", tool, args)), turn("done")))

    assert tool in subagents_mod.offered(brain, trace)
    assert all("tools-memory" not in e.says for e in events if e.kind == "tool_call")


@pytest.mark.parametrize("tool,args", [("memory_search", {"query": "boat"}),
                                       ("memory_read", {"path": "a.md"})])
def test_a_memory_read_inside_a_flagged_turn_runs(brain, world, tool, args):
    trace = _run(brain, flag="memory")
    _, events = _drive(brain, trace, ScriptedClient(turn("", ("c1", tool, args)), turn("done")))

    assert world["ran"] == [tool]
    assert _tool_rows(events) == [(tool, 1, "ok")]


class _Mcp:
    """One attached MCP server's spec, nothing to close."""
    specs = [{"type": "function", "function": {"name": "mcp__time__now", "description": "t",
                                               "parameters": {"type": "object", "properties": {}}}}]
    refusals: list = []

    def coerced(self, calls):
        return tuple(calls)

    def handles(self, name):
        return False

    def refusal(self, name, arguments):
        return ""

    def close(self):
        pass


def _sent_names(brain, monkeypatch, trace):
    """The tool names the loop passed to chat() on the turn's first call."""
    sent: list = []
    client = ScriptedClient(turn("done"))
    real = client.chat

    def chat(messages, **kwargs):
        if kwargs.get("tools") is not None:
            sent.append({s["function"]["name"] for s in kwargs["tools"]})
        return real(messages, **kwargs)

    client.chat = chat
    monkeypatch.setattr(AgentLoop, "_attach_mcp", lambda self, trace_id=None: _Mcp())
    _drive(brain, trace, client)
    assert sent, "the loop passed no tools to chat()"
    return sent[0]


def test_the_flagged_turn_is_sent_only_the_memory_tools_and_no_mcp(brain, world, monkeypatch):
    sent = _sent_names(brain, monkeypatch, _run(brain, "t-flag", flag="memory"))
    assert sent == {"memory_search", "memory_read", "recall_output"}


def test_the_unflagged_control_is_sent_the_mcp_spec(brain, world, monkeypatch):
    sent = _sent_names(brain, monkeypatch, _run(brain, "t-plain"))
    assert "mcp__time__now" in sent and "memory_write" in sent


def test_an_unreadable_flag_row_narrows_to_the_memory_tools(brain, monkeypatch):
    trace = _run(brain, "t-broken", flag="memory")

    def broken(conn, trace_id):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(toolflag, "of_run", broken)
    assert subagents_mod.offered(brain, trace) <= toolflag.MEMORY_TOOLS


def test_the_flag_is_one_value_and_can_only_narrow():
    """`heavy` is the one value that adds, and only the console's owner door sets it (`tests/subagents/test_heavy.py`)."""
    assert toolflag.normalise(None) is None and toolflag.normalise("memory") == "memory"
    for wider in ("all", "full", "", "Memory", ["memory"], 1):
        with pytest.raises(ValueError, match=r"\['memory', 'without:<plugin>', 'heavy'\]"):
            toolflag.normalise(wider)


def test_the_without_flag_names_one_plugin_and_nothing_wider():
    assert toolflag.normalise("without:github") == "without:github"
    for bad in ("without:", "without:GitHub", "without:a b", "without:../x", "without:github,linear", "without"):
        with pytest.raises(ValueError):
            toolflag.normalise(bad)


def test_a_turn_sent_without_a_plugin_reads_it_from_its_route_and_a_plain_turn_reads_none(brain):
    flagged = _run(brain, "t-without", flag="without:github")
    plain = _run(brain, "t-plain-without")
    memory = _run(brain, "t-memory-without", flag="memory")

    assert toolflag.without_of_run(brain, flagged) == "github"
    assert toolflag.without_of_run(brain, plain) is None
    assert toolflag.without_of_run(brain, memory) is None
    assert toolflag.without_of_run(brain, "no-such-run") is None and toolflag.without_of_run(brain, None) is None
    # It takes a plugin away and nothing else: the registry's own tools are the whole set.
    assert subagents_mod.offered(brain, flagged) == subagents_mod.offered(brain, plain)

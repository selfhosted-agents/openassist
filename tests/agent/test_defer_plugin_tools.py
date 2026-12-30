"""When the plugins' tools are too many to send whole (`core.tools.discovery.deferred`): the loop asks the plugins, and then it is `tool_search`, the pins and what a search or a call has loaded."""

from __future__ import annotations

import pytest

from core.agent.turn import AgentLoop
from core.security.gateway_client import Decision
from core.tools import mcp as mcptools
from core.types import Caps, Context, Task
from tests.agent.test_fence_mark import opens
from tests.agent.test_loop import ScriptedClient, allow_all, brain, drive, turn   # noqa: F401
from tests.tools.test_tool_search import BIG, attached as plugin


# --- the loop, end to end ---


class Recording(ScriptedClient):
    """What tool list each of the loop's own calls was sent."""

    def __init__(self, *turns):
        super().__init__(*turns)
        self.lists: list[list[str]] = []

    def chat(self, messages, *, model, tools=None, **kw):
        seen = len(self.seen)
        answer = super().chat(messages, model=model, tools=tools, **kw)
        if len(self.seen) > seen:
            self.lists.append([t["function"]["name"] for t in tools or []])
        return answer


def test_an_approval_resume_sends_the_tool_list_the_leg_before_it_sent_and_a_found_tool_that_was_called_is_still_in_it(brain, monkeypatch):
    """The first leg finds a tool and calls it, and the call waits for a card."""
    from core.sessions import store as sessions_mod

    asking = lambda **kw: Decision("need_approval", "ask", "asked") if kw["tool"] == "mcp__acme__fork_repo" else allow_all(**kw)   # noqa: E731
    monkeypatch.setattr("core.agent.turn.authorize", asking)
    big = [(name, description + " " + "x" * 4000, read) for name, description, read in BIG]
    monkeypatch.setattr(AgentLoop, "_attach_mcp", lambda self, trace_id=None: plugin(("acme", big)))
    one = Recording(turn("", ("c1", mcptools.SEARCH, {"queries": ["fork a repository"]})), turn("", ("c2", "mcp__acme__fork_repo", {"name": "x"})))
    leg = AgentLoop(brain, client=one, model="qwen2.5:7b-instruct")
    drive(leg, Task(prompt="Fork the repo", ns="memory"), Context(trace_id="t-1"), Caps())
    assert leg.last_status == "needs_approval"
    before = one.lists[-1]
    assert before[-1] == "mcp__acme__fork_repo", "the found tool was the last thing the first leg added"

    chat = sessions_mod.create(brain, title="t").id
    brain.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, conversation_id) VALUES ('t-1', 'a task', 'work', 'cheap', 'ollama', 1, 'ok', ?)", (chat,))
    brain.execute("INSERT INTO events (trace_id, span_id, ts, kind, tool, allowed, status) VALUES ('t-1', 'c2', 10, 'tool_call', 'mcp__acme__fork_repo', 1, 'needs_approval')")
    brain.commit()
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    held = plugin(("acme", big))
    held.call = lambda name, arguments, **kw: "forked"
    monkeypatch.setattr(AgentLoop, "_attach_mcp", lambda self, trace_id=None: held)
    two = Recording(turn("done"))
    resumed = AgentLoop(brain, client=two, model="qwen2.5:7b-instruct")
    resumed.messages = [{"role": "user", "content": "Fork the repo"}]
    resumed.approved_call = {"span_id": "c2", "tool": "mcp__acme__fork_repo", "arguments": {"name": "x"}}
    drive(resumed, Task(prompt="Fork the repo", ns="memory"), Context(trace_id="t-1"), Caps())

    assert two.lists[0] == before, "the resumed leg's first call sends the very list the first leg's last call did"


def test_a_run_with_big_plugins_sends_a_search_and_the_pins_and_a_found_tool_is_appended_to_a_list_that_otherwise_stays_the_same(brain, monkeypatch):
    """A search loads a found tool at the end of the list, and its description reaches the model fenced."""
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    held = plugin(("acme", [(name, description + " " + "x" * (0 if read else 8000), read) for name, description, read in BIG]))   # big writes defer
    monkeypatch.setattr(AgentLoop, "_attach_mcp", lambda self, trace_id=None: held)
    client = Recording(turn("", ("c1", mcptools.SEARCH, {"queries": ["fork a repository"]})), turn("done"))

    events = drive(AgentLoop(brain, client=client, model="qwen2.5:7b-instruct"),
                   Task(prompt="Fork the repo", ns="memory"), Context(), Caps())

    first, second = client.lists
    plugin_tools = lambda names: [n for n in names if n.startswith("mcp__") or n == mcptools.SEARCH]   # noqa: E731
    assert plugin_tools(first) == [mcptools.SEARCH], "a connector that holds no folder pins nothing"
    assert first.index("recall_output") < first.index(mcptools.SEARCH), "the registry's own tools lead and the connectors' come last, where a load can only append"
    assert second == [*first, "mcp__acme__fork_repo"], "the found tool joined at the end and nothing before it moved"
    assert [e.status for e in events if e.kind == "tool_call"] == ["ok"]
    found = next(m["content"] for m in client.seen[1] if m.get("role") == "tool")
    assert found.startswith("Connector tools found by tool_search") and opens(found, "plugins", "tool_search"), (
        "the found tools' descriptions are a connector's words and reach the model fenced as data")
    assert "mcp__acme__fork_repo: Fork a repository" in found and found.count("[loaded]") == 1


def test_an_empty_reply_that_spent_tokens_is_asked_again_with_what_a_search_over_the_message_finds(brain, monkeypatch):
    """An empty reply is asked again with the tools a search over the message finds."""
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    held = plugin(("acme", [(name, description + " " + "x" * 4000, read) for name, description, read in BIG]))
    monkeypatch.setattr(AgentLoop, "_attach_mcp", lambda self, trace_id=None: held)
    client = Recording(turn("", tokens_out=35), turn("done"))

    drive(AgentLoop(brain, client=client, model="qwen2.5:7b-instruct"), Task(prompt="Fork the repo", ns="memory"), Context(), Caps())

    first, retry = client.lists[:2]
    assert "mcp__acme__fork_repo" not in first
    assert retry == [*first, "mcp__acme__fork_repo"], "the search over the message loaded its tool; the whole list was not dumped"


@pytest.mark.parametrize("tool, reviewed", [("mcp__acme__get_thing", 0), ("mcp__acme__create_issue", 1)])
def test_a_plugin_read_at_ask_files_with_no_reviewer_and_a_plugin_write_at_ask_is_still_reviewed(brain, monkeypatch, tool, reviewed):
    """A plugin read at Ask files with no reviewer; a plugin write at Ask is reviewed."""
    monkeypatch.setattr("core.agent.turn.authorize", lambda **kw: Decision("need_approval", "ask", "asked"))
    held = plugin(("acme", BIG))
    monkeypatch.setattr(AgentLoop, "_attach_mcp", lambda self, trace_id=None: held)
    client = ScriptedClient(turn("", ("c1", tool, {})))
    adapter = AgentLoop(brain, client=client, model="qwen2.5:7b-instruct")

    drive(adapter, Task(prompt="x", ns="memory"), Context(), Caps())

    assert adapter.last_status == "needs_approval" and adapter.pending_approval["tool"] == tool, "a card either way"
    assert client.critic_asked == reviewed


def test_a_run_offers_again_the_plugin_tools_its_conversation_already_called(brain, monkeypatch):
    """A run offers again the plugin tools its own conversation called, and no other's."""
    from core.sessions import store as sessions_mod

    chat, other = sessions_mod.create(brain, title="t").id, sessions_mod.create(brain, title="u").id
    for trace, conversation in (("t-before", chat), ("t-now", chat), ("t-elsewhere", other)):
        brain.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, conversation_id) "
                      "VALUES (?, 'a task', 'work', 'cheap', 'ollama', 1, 'ok', ?)", (trace, conversation))
    for ts, trace, tool in ((10, "t-before", "mcp__acme__fork_repo"), (20, "t-before", "bash"), (30, "t-before", "mcp__acme__fork_repo"),
                            (40, "t-elsewhere", "mcp__acme__add_comment"), (50, "t-before", "mcp__gone__x")):
        brain.execute("INSERT INTO events (trace_id, span_id, ts, kind, tool, allowed) VALUES (?, ?, ?, 'tool_call', ?, 1)", (trace, f"s{ts}", ts, tool))
    brain.commit()
    held = plugin(("acme", [(name, description + " " + "x" * (0 if read else 8000), read) for name, description, read in BIG]))   # big writes defer
    monkeypatch.setattr(AgentLoop, "_attach_mcp", lambda self, trace_id=None: held)
    client = Recording(turn("done"))

    drive(AgentLoop(brain, client=client, model="qwen2.5:7b-instruct"), Task(prompt="Fork it again", ns="memory"), Context(trace_id="t-now"), Caps())

    [offered] = client.lists
    assert [n for n in offered if n.startswith("mcp__")] == ["mcp__acme__fork_repo"], "the one this conversation called is offered again"

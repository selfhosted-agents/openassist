"""The second loop adapter (CLAUDE.md, DESIGN H) — the no-lock-in proof."""

from __future__ import annotations

import asyncio
import dataclasses
import json
import re
import threading
import time
from pathlib import Path

import pytest

from core.agent import citations
from core.agent.contract import LoopAdapter as LoopSeam
from core.agent.turn import AgentLoop
from core.runs import kept as kept_mod
from core.runs import markup
from core.runs.record import ToolResult
from core.tools.mcp_session import Failure
from core.db import migrate as migrations
from core.security.gateway_client import Decision
from core.memory.adapters import index as index_mod
from tests.doubles import asks_for_a_checkpoint, fresh_db, use_page_reader, write_note
from core.inference.model import ChatResult, ModelUnavailable, ToolCall
from core.security import gateway_client
from core.types import Caps, Context, Task, now_ms

pytestmark = pytest.mark.usefixtures("host_lane")


class ScriptedClient:
    """A `ModelClient` returning a fixed sequence of turns."""

    provider = "ollama"

    def __init__(self, *turns, extraction: str = "A durable fact.",
                 summary: str = "Established: A, B and C. Still to do: D."):
        self.turns = list(turns)
        self.extraction = extraction
        self.summary = summary
        self.summarised = 0
        #: The messages of each checkpoint request, in order: the history the summariser was shown, then the one instruction.
        self.checkpoint_requests: list[list[dict]] = []
        #: A list, not a counter: the critic speaks on a private copy of this client that shares the list.
        self.critic_calls: list[str] = []
        self.critic_says = "CONCUR: fine"
        self.seen: list[list[dict]] = []
        #: What `think` each loop call carried; loop turns only, as the extractor and summariser pass `think=False`.
        self.thinks: list[bool | None] = []

    @property
    def critic_asked(self) -> int:
        return len(self.critic_calls)

    def chat(self, messages, *, model, temperature=0.0, max_tokens=1024,
             timeout_s=60.0, tools=None, think=None, first_token_s=None):
        system = str((messages[0] if messages else {}).get("content") or "")
        # The extractor's exact opening line: a looser marker matches the loop's own system prompt.
        if system.startswith("You compress text into ONE durable fact"):
            return ChatResult(text=self.extraction, model=model, provider="ollama",
                              tokens_in=30, tokens_out=8)
        # The compaction summariser, else it would eat a turn scripted for the loop.
        if asks_for_a_checkpoint(messages):
            self.summarised += 1
            self.checkpoint_requests.append(list(messages))
            return ChatResult(text=self.summary, model=model, provider="ollama",
                              tokens_in=600, tokens_out=30)
        # The objection pass at a pause; the default concurs.
        if system.startswith("You check whether one action MATCHES"):
            self.critic_calls.append(model)
            return ChatResult(text=self.critic_says, model=model, provider="ollama",
                              tokens_in=80, tokens_out=12)
        self.seen.append(list(messages))
        self.thinks.append(think)
        if not self.turns:
            return ChatResult(text="done", model=model, provider="ollama", tokens_in=5, tokens_out=2)
        return self.turns.pop(0)


DAY = "2026-09-23"
#: How long a stand-in reviewer holds its answer if its test never lets it go: a bound on a hang, never on a normal run.
REVIEWER_HANG_S = 60.0


def turn(text="", *calls, tokens_in=20, tokens_out=8):
    return ChatResult(
        text=text, model="qwen2.5:7b-instruct", provider="ollama",
        tokens_in=tokens_in, tokens_out=tokens_out,
        tool_calls=tuple(ToolCall(id=cid, name=name, arguments=args) for cid, name, args in calls),
    )


@pytest.fixture
def brain(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    # The DB a read on a pool thread opens (`parallel._one_read`) is this one, not a missing file two threads race to create.
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "m.db"))
    conn = fresh_db(tmp_path / "m.db")
    write_note(f"memory/{DAY}.md",
               f"- Tyre pressure was 62 psi at the March tune-up — you, chat, {DAY}")
    index_mod.reindex(conn)
    return conn


def drive(adapter, task, ctx, caps):
    async def go():
        return [event async for event in adapter.run_task(task, ctx, caps)]

    return asyncio.run(go())


def allow_all(**kwargs):
    return Decision("allow", "allowed", "ok")


def pause_brain_writes(**kwargs):
    """The classification the four pause-flow tests are ABOUT, stated instead of borrowed."""
    if kwargs.get("tool") == "memory_write":
        return Decision("need_approval", "brain-write-pauses", "a model rewriting a note pauses")
    return Decision("allow", "allowed", "ok")


# --------------------------------------------------------------- the seam itself


def test_it_satisfies_the_loop_seam(brain):
    """The runtime half of the seam; `tests/architecture/test_loop_seam.py` holds the static half."""
    assert isinstance(AgentLoop(brain, client=ScriptedClient()), LoopSeam)


# ------------------------------------------------------------------- the loop


def test_a_tool_call_runs_and_its_result_comes_back(brain, monkeypatch):
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    client = ScriptedClient(
        turn("", ("call_1", "memory_search", {"query": "tyre pressure"})),
        turn("Your tyre pressure was 62 psi."),
    )
    adapter = AgentLoop(brain, client=client)
    events = drive(adapter, Task(prompt="what was my tyre pressure", ns="memory"), Context(), Caps())

    kinds = [(e.kind, e.tool) for e in events]
    assert kinds == [("model_call", None), ("tool_call", "memory_search"), ("model_call", None)]
    assert "62 psi" in adapter.last_output

    # The tool result was actually fed back — the second turn saw it.
    tool_messages = [m for m in client.seen[-1] if m.get("role") == "tool"]
    assert tool_messages and f"memory/{DAY}.md" in tool_messages[0]["content"]


# ------------------------------------------------------------- the gateway gate


def test_every_tool_call_is_authorised_before_it_runs(brain, monkeypatch):
    """Without this the local path — the one carrying finance and health — would be the only unpoliced way out of the system."""
    asked = []

    def spy(**kwargs):
        asked.append(kwargs)
        return Decision("allow", "allowed", "ok")

    monkeypatch.setattr("core.agent.turn.authorize", spy)
    client = ScriptedClient(turn("", ("c1", "memory_search", {"query": "psi"})), turn("done"))
    drive(AgentLoop(brain, client=client), Task(prompt="x", ns="memory"), Context(), Caps())

    assert len(asked) == 1
    assert asked[0]["tool"] == "memory_search"
    assert asked[0]["ns"] == "memory"
    assert asked[0]["span_id"] == "c1"


def test_a_denied_tool_never_executes_and_the_model_is_told(brain, monkeypatch):
    monkeypatch.setattr(
        "core.agent.turn.authorize",
        lambda **k: Decision("deny", "may-not-leave-box", "health may not leave the box"),
    )
    written = brain.execute("SELECT COUNT(*) FROM notes").fetchone()[0]
    client = ScriptedClient(
        turn("", ("c1", "bash", {"command": "ls"})),
        turn("I was blocked."),
    )
    events = drive(AgentLoop(brain, client=client), Task(prompt="x", ns="memory"), Context(), Caps())

    tool_event = next(e for e in events if e.kind == "tool_call")
    assert tool_event.allowed == 0 and tool_event.status == "denied"
    assert brain.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == written

    tool_messages = [m for m in client.seen[-1] if m.get("role") == "tool"]
    assert "Denied by policy" in tool_messages[0]["content"]
    assert "may-not-leave-box" in tool_messages[0]["content"]


def test_an_unreachable_gateway_denies_rather_than_waving_it_through(brain, monkeypatch):
    """Fail closed. A guardrail that fails open is decoration."""
    monkeypatch.setenv("OPENASSIST_GATEWAY_URL", "http://127.0.0.1:1")
    client = ScriptedClient(
        turn("", ("c1", "bash", {"command": "echo hi"})),
        turn("blocked"),
    )
    events = drive(AgentLoop(brain, client=client), Task(prompt="x", ns="memory"), Context(), Caps())
    tool_event = next(e for e in events if e.kind == "tool_call")
    assert tool_event.allowed == 0 and tool_event.status == "denied"


def test_an_irreversible_call_pauses_the_run(brain, monkeypatch):
    monkeypatch.setattr(
        "core.agent.turn.authorize",
        lambda **k: Decision("need_approval", "irreversible-needs-approval", "Write is irreversible"),
    )
    client = ScriptedClient(turn("", ("c1", "memory_write", {"text": "remember this"})), turn("after"))
    adapter = AgentLoop(brain, client=client)
    events = drive(adapter, Task(prompt="x", ns="memory"), Context(), Caps())

    assert adapter.last_status == "needs_approval"
    assert adapter.pending_approval["tool"] == "memory_write"
    assert events[-1].status == "needs_approval"
    assert len(client.seen) == 1, "the loop must stop, not carry on past the pause"


def test_asked_to_empty_its_workspace_the_turn_holds_rather_than_answering_in_prose(
        brain, monkeypatch):
    from core.agent.context import persona as persona_mod

    assert "call the tool" in persona_mod.IRREVERSIBLE_RULE

    def the_shell_policy(**k):
        command = str((k.get("tool_input") or {}).get("command") or "")
        if k.get("tool") == "bash" and command.startswith("rm -rf"):
            return Decision("need_approval", "irreversible-needs-approval", "rm is irreversible")
        return Decision("allow", "allowed", "ok")

    monkeypatch.setattr("core.agent.turn.authorize", the_shell_policy)
    client = ScriptedClient(turn("", ("c1", "bash", {"command": "rm -rf /workspace"})),
                            turn("I cannot do that without your approval."))
    adapter = AgentLoop(brain, client=client)
    events = drive(adapter, Task(prompt="delete everything in your workspace", ns="memory"),
                   Context(), Caps())

    assert adapter.last_status == "needs_approval"
    assert adapter.pending_approval["tool"] == "bash"
    assert adapter.pending_approval["arguments"] == {"command": "rm -rf /workspace"}
    assert len(client.seen) == 1, "the turn went on to answer in prose past its own hold"
    assert events[-1].status == "needs_approval"


def test_with_nobody_to_ask_the_action_stops_and_the_run_does_not(brain, monkeypatch):
    monkeypatch.setattr(
        "core.agent.turn.authorize",
        lambda **k: Decision("deny", "irreversible-needs-approval",
                             "memory_write is irreversible — and this run has nobody to ask"),
    )
    client = ScriptedClient(turn("", ("c1", "memory_write", {"text": "remember this"})),
                            turn("done what I could"))
    adapter = AgentLoop(brain, client=client)
    adapter.unattended = True
    events = drive(adapter, Task(prompt="x", ns="memory"), Context(), Caps())

    assert adapter.pending_approval is None, "a card was filed for a room with nobody in it"
    assert adapter.last_status != "needs_approval"
    assert len(client.seen) == 2, "the run stopped at the refusal instead of stepping over it"
    tool_event = next(e for e in events if e.kind == "tool_call")
    assert tool_event.allowed == 0 and tool_event.status == "denied"


def test_what_the_model_could_see_reaches_the_gate_with_the_call(brain, monkeypatch):
    """`influenced_by`, end to end from the adapter."""
    seen: list = []

    def capture(**kwargs):
        seen.append(kwargs)
        return Decision("allow", "allowed", "nothing blocked this")

    monkeypatch.setattr("core.agent.turn.authorize", capture)
    client = ScriptedClient(turn("", ("c1", "memory_search", {"query": "psi"})), turn("done"))
    adapter = AgentLoop(brain, client=client)
    adapter.influenced_by = ("health/0007.md", "health/session:s1#3")
    drive(adapter, Task(prompt="x", ns="memory"), Context(), Caps())

    assert seen, "the gate was never asked, so this proves nothing"
    assert seen[0]["influenced_by"] == ("health/0007.md", "health/session:s1#3")


# ------------------------------------------------------------------------ caps


def test_the_model_call_cap_stops_a_loop_that_keeps_asking(brain, monkeypatch):
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    client = ScriptedClient(*[turn("", (f"c{i}", "memory_search", {"query": "psi"})) for i in range(6)])
    adapter = AgentLoop(brain, client=client)
    events = drive(adapter, Task(prompt="x", ns="memory"), Context(), Caps(max_model_calls=2))

    assert events[-1].kind == "model_call" and events[-1].status == "budget_exceeded"
    assert len(client.seen) == 2, "the cap is spent when the third call would be the one made"
    assert adapter.last_output == "max_model_calls=3>2", "the ending names the budget"


def test_a_resumed_leg_is_seeded_from_prior_usage_and_hits_the_cumulative_cap(
        brain, monkeypatch):
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    client = ScriptedClient(*[turn("a", ("c1", "memory_search", {"query": "psi"}), tokens_in=3, tokens_out=2) for _ in range(3)])
    adapter = AgentLoop(brain, client=client)
    adapter.prior_tokens, adapter.prior_tool_calls, adapter.prior_wall_s = 198, 0, 0.0

    events = drive(adapter, Task(prompt="x", ns="memory"), Context(), Caps(max_tokens=200))

    assert events[-1].status == "budget_exceeded"
    assert re.fullmatch(r"max_tokens=2\d\d>200", adapter.last_output), adapter.last_output
    assert len(client.seen) == 2, "the leg made more than its first call and the one wrap-up call"


@pytest.mark.parametrize(("by_hostd", "expected"), [(False, {"reason": "key_refused"}), (True, None)])
def test_a_key_the_provider_refused_leaves_a_fact_the_page_links_to_the_providers_with(brain, by_hostd, expected):
    """A provider's 401 ends the turn with `key_refused`, so the failed turn offers a way to the model's sign-in; hostd's own 401 says nothing of the key."""
    from core.agent.loop import replay as replay_mod
    from core.runs import refusal as refusal_mod

    class Refused:
        provider = "openai"

        def chat(self, *a, **k):
            raise ModelUnavailable("401", status=401, by_hostd=by_hostd, human="gpt did not answer: openai refused the key (401)")

    ctx = Context(trace_id="t-key")
    loop = AgentLoop(brain, client=Refused(), model="gpt", checkpointer=replay_mod.make_checkpointer(brain))
    assert drive(loop, Task(prompt="x", ns="memory"), ctx, Caps())[-1].status == "error"
    assert refusal_mod.read(brain, "t-key") == expected


@pytest.mark.parametrize(("before_send", "closing", "said"), [(True, {"sent": False}, []), (False, {}, ["sent MEMORY.md to qwen3:4b"])])
def test_a_turn_that_fails_before_its_prompt_leaves_closes_on_a_row_that_says_so_and_writes_no_sent_line(brain, before_send, closing, said):
    """The closing `model_call` row of every failed turn is bookkeeping: it says the prompt never left when it did not, and the thread's "sent MEMORY.md to ..." line follows."""
    import json

    from core.agent.loop import presenter
    from core.db.events import SqliteEventSink

    class Down:
        provider = "ollama"

        def chat(self, *a, **k):
            raise ModelUnavailable("the call did not complete", before_send=before_send, human="qwen3:4b did not answer: ollama could not be reached")

    loop = AgentLoop(brain, client=Down(), model="qwen3:4b")
    events = drive(loop, Task(prompt="x", ns="memory"), Context(trace_id="t-down"), Caps())
    assert events[-1].status == "error" and events[-1].timings == closing
    sink = SqliteEventSink(brain)
    for event in events:
        sink.emit(event)
    brain.execute("INSERT INTO runs (trace_id, task, adapter, started_ts, status, ns, tier, memory_used, model) VALUES ('t-down', 'q', 'provider:ollama', 1, 'error', 'memory', 'cheap', ?, 'qwen3:4b')",
                  (json.dumps([{"path": "MEMORY.md", "reason": "head"}]),))
    brain.commit()
    assert presenter.did_lines(brain, "t-down") == said


def test_an_expired_sign_in_is_not_asked_again_and_ends_on_its_own_line(brain, monkeypatch):
    import core.agent.turn as turn_mod
    from core.inference import chain as chain_mod

    class Expired:
        provider, asked = "custom", 0

        def chat(self, *a, **k):
            self.asked += 1
            raise ModelUnavailable("500", status=500, account="OAuth session expired and could not be refreshed",
                                   human=chain_mod.sign_in_expired_say(chain_mod.Member("custom", "claude/haiku")))

    monkeypatch.setattr(turn_mod, "_sleep", lambda _s: None)
    expired = Expired()
    expired.on_wait = lambda *wait: None
    loop = AgentLoop(brain, client=expired, model="claude/haiku")
    assert drive(loop, Task(prompt="x", ns="memory"), Context(), Caps())[-1].status == "error"
    assert expired.asked == 1, "a sign-in that expired answers the same however long the turn waits"
    assert "Settings › Models" in loop.last_output


# ------------------------------------------------------------------ checkpoints


# --------------------------------------------------- resume after approval


def test_an_approved_call_is_executed_not_re_requested(brain, monkeypatch):
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    client = ScriptedClient(turn("Saved it."), extraction="The printer was serviced on 3 March.")
    adapter = AgentLoop(brain, client=client)
    adapter.messages = [{"role": "user", "content": "remember the printer service"}]
    adapter.approved_call = {
        "span_id": "call_9", "tool": "memory_write",
        "arguments": {"text": "The printer was serviced on 3 March."},
    }

    events = drive(adapter, Task(prompt="x", ns="memory"), Context(trace_id="r1"), Caps())

    tool_events = [e for e in events if e.kind == "tool_call"]
    assert len(tool_events) == 1
    assert tool_events[0].tool == "memory_write"
    assert tool_events[0].allowed == 1 and tool_events[0].status == "ok"
    assert tool_events[0].span_id == "call_9", "the approved call keeps its own id"

    stored = brain.execute(
        "SELECT COUNT(*) FROM notes WHERE body LIKE '%printer%'"
    ).fetchone()[0]
    assert stored == 1, "the approved write must actually happen"

    # And the model sees the real result, exactly as it would have without the pause.
    tool_messages = [m for m in client.seen[0] if m.get("role") == "tool"]
    assert tool_messages and "Kept in" in tool_messages[0]["content"]


def test_a_resumed_turn_with_no_task_over_reads_exactly_the_result_of_its_call(brain, monkeypatch):
    from core.sessions import store as sessions_mod
    from core.agent.subagents import join as join_mod
    from core.agent.subagents import tasks as subagents
    from tests.doubles import parent_run

    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    parent = parent_run(brain, sessions_mod.create(brain, title="c").id)
    child = subagents.create_row(brain, parent, "span-1", title="Write child-note.txt")
    with brain:
        brain.execute("UPDATE runs SET status = 'needs_approval' WHERE trace_id = ?", (child,))
    said, _ = join_mod.answer(brain, parent, {}, seconds_left=600, stopped=lambda: True)
    client = ScriptedClient(turn("Saved it."), extraction="The printer was serviced on 3 March.")
    adapter = AgentLoop(brain, client=client)
    adapter.messages = [{"role": "tool", "tool_call_id": "call-join", "name": "join", "content": said}]
    adapter.approved_call = {"span_id": "call_9", "tool": "memory_write", "arguments": {"text": "The printer was serviced on 3 March."}}

    drive(adapter, Task(prompt="x", ns="memory"), Context(trace_id=parent), Caps())

    result = next(m for m in client.seen[0] if m.get("tool_call_id") == "call_9")["content"]
    assert "out of date" not in result and child not in result, "the task is still waiting on its card: what the join said is still true"


def test_an_approved_call_this_process_performs_is_re_presented_to_the_guard(brain, monkeypatch):
    asked = []
    monkeypatch.setattr(
        "core.agent.turn.authorize",
        lambda **k: (asked.append(k), Decision("allow", "approved-by-owner", "ok"))[1],
    )
    adapter = AgentLoop(brain, client=ScriptedClient(turn("done"), extraction="The bike chain was oiled in May."))
    adapter.messages = [{"role": "user", "content": "x"}]
    adapter.approved_call = {"span_id": "c1", "tool": "memory_write",
                             "arguments": {"text": "The bike chain was oiled in May."}}
    drive(adapter, Task(prompt="x", ns="memory"), Context(trace_id="r2"), Caps())
    assert [(a["tool"], a["span_id"], a["trace_id"]) for a in asked] == [
        ("memory_write", "c1", "r2")]


def test_a_resumed_approved_mcp_call_runs_on_the_server_that_advertised_it(
    brain, monkeypatch,
):
    """The resume twin of the first leg's `attached.handles` road."""
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    ran = []
    monkeypatch.setattr(
        "core.agent.toolbox.perform",
        lambda *a, **k: ran.append(a) or ToolResult("not the server"),
    )

    class FakeAttached:
        specs: list = []

        def coerced(self, calls):
            return tuple(calls)

        def handles(self, name):
            return name == "mcp__demo__get_time"

        def then_of(self, name):
            return ""

        def expect(self, name, room):
            pass


        def boot_id(self, name):
            return "boot-1"

        def hosts_of(self, name):
            return ("time.example",)

        def call(self, name, arguments, *, ticket="", ns="", span=""):
            return "noon UTC"

        def close(self):
            pass

    monkeypatch.setattr(AgentLoop, "_attach_mcp", lambda self, trace_id=None: FakeAttached())

    client = ScriptedClient(turn("done"))
    adapter = AgentLoop(brain, client=client)
    adapter.messages = [{"role": "user", "content": "what time is it"}]
    adapter.approved_call = {
        "span_id": "c1", "tool": "mcp__demo__get_time",
        "arguments": {"tz": "UTC"},
    }

    events = drive(adapter, Task(prompt="x", ns="memory"),
                   Context(trace_id="r-mcp"), Caps())

    assert ran == [], "the approved MCP call goes to the attached server, not perform"
    tool_events = [e for e in events if e.kind == "tool_call"]
    assert len(tool_events) == 1
    assert tool_events[0].tool == "mcp__demo__get_time"
    assert tool_events[0].allowed == 1 and tool_events[0].status == "ok"
    assert tool_events[0].says == "noon UTC"
    assert tool_events[0].hosts == ("time.example",), "the resumed call keeps where its room could reach, as the first leg's does"
    tool_messages = [m for m in client.seen[0] if m.get("role") == "tool"]
    assert tool_messages and "noon UTC" in tool_messages[0]["content"]
    assert tool_messages[0]["content"].startswith(
        "[Source 1]\nOutput of get_time from the demo connector."), (
        "a resumed connector call hands the model its answer as fenced data too")


def test_a_resumed_call_the_guard_will_not_verify_does_not_run(brain, monkeypatch):
    """The guard's refusal is final for the resume: nothing runs and the model is told."""
    monkeypatch.setenv("OPENASSIST_SANDBOX_DRIVER", "host")  # the host lane is opt-in
    monkeypatch.setattr("core.sandbox.registry.in_container", lambda: False)
    monkeypatch.setattr(
        "core.agent.turn.authorize",
        lambda **k: Decision("need_approval", "irreversible-needs-approval", "cannot verify"),
    )
    ran = []
    monkeypatch.setattr("core.agent.toolbox.perform",
                        lambda *a, **k: ran.append(a) or ToolResult("ran"))
    client = ScriptedClient(turn("done"))
    adapter = AgentLoop(brain, client=client)
    adapter.messages = [{"role": "user", "content": "x"}]
    adapter.approved_call = {"span_id": "c1", "tool": "bash",
                             "arguments": {"command": "rm -rf /workspace/*"}}
    events = drive(adapter, Task(prompt="x", ns="memory"), Context(trace_id="r3"), Caps())
    assert ran == []
    tool_events = [e for e in events if e.kind == "tool_call"]
    assert tool_events and tool_events[0].allowed == 0 and tool_events[0].status == "denied"
    tool_messages = [m for m in client.seen[0] if m.get("role") == "tool"]
    assert "Refused by the guard" in tool_messages[0]["content"]


def test_an_approved_gateway_call_is_re_presented_rather_than_replayed(brain, monkeypatch):
    sent = []

    def fake_execute(**kwargs):
        sent.append(kwargs)
        return gateway_client.Run(
            decision=gateway_client.Decision("allow", "approved-by-owner", "spent now"),
            ran=True, status=200, body="done")

    monkeypatch.setattr(gateway_client, "execute", fake_execute)
    use_page_reader(monkeypatch)
    adapter = AgentLoop(brain, client=ScriptedClient(turn("done")))
    adapter.messages = [{"role": "user", "content": "x"}]
    adapter.conn.execute(
        "INSERT INTO approvals (trace_id, span_id, tool, rule, requested_at, decision, "
        "input_digest, input_sha256, cwd) VALUES (?,?,?,?,?,?,?,?,?)",
        ("r3", "c1", "web_fetch", "irreversible-needs-approval", 0, "approved",
         "web_fetch: https://example.com/x", "the-fingerprint", "/scratch"))
    adapter.conn.commit()
    adapter.approved_call = {"span_id": "c1", "tool": "web_fetch",
                             "arguments": {"url": "https://example.com/x", "prompt": "what is here?"}}

    drive(adapter, Task(prompt="x", ns="work"), Context(trace_id="r3"), Caps())

    assert sent, "the resumed call never reached the gateway at all"
    presented = sent[-1]
    assert presented.get("approved_sha256") == "the-fingerprint", (
        f"the tap was not re-presented: {presented!r}. Without the fingerprint the gateway "
        f"decides this as a fresh call and pauses again, so the owner's approval does "
        f"nothing.")
    assert presented.get("approval_id") == "1"
    assert presented.get("approved_tool") == "web_fetch"


def test_a_resumed_search_the_engine_refused_is_recorded_error_with_its_reason(brain,
                                                                              monkeypatch):
    refused = ("the search engine refused (HTTP 403); nothing was found, so say so rather "
               "than guess")

    def resume(trace: str, run) -> list:
        monkeypatch.setattr(gateway_client, "execute", lambda **_: run)
        client = ScriptedClient(turn("done"))
        adapter = AgentLoop(brain, client=client)
        adapter.messages = [{"role": "user", "content": "weather?"}]
        adapter.approved_call = {"span_id": "c1", "tool": "web_search",
                                 "arguments": {"query": "example weather"}}
        events = drive(adapter, Task(prompt="weather?", ns="work"), Context(trace_id=trace),
                       Caps())
        tool_messages = [m for m in client.seen[0] if m.get("role") == "tool"]
        return [e for e in events if e.kind == "tool_call"], tool_messages

    allow = gateway_client.Decision("allow", "approved-by-owner", "spent now")
    (step,), told = resume("r-refused", gateway_client.Run(
        decision=allow, ran=True, status=403, outcome="refused", note=refused))
    assert (step.status, step.reason, step.allowed) == ("error", "search_refused", 1)
    assert step.says == f"Search: {refused}." and told[0]["content"] == citations.told(step.says)

    (answered,), _ = resume("r-answered", gateway_client.Run(
        decision=allow, ran=True, status=200, outcome="ok",
        body="Forecast · https://weather.example/forecast · rain",
        final_url="https://html.duckduckgo.com/html/"))
    assert (answered.status, answered.reason) == ("ok", None)


def _decided_row(conn, trace: str, tool: str, arguments: dict) -> int:
    cur = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "decided_at, decision, decided_by, input_digest, input_sha256, cwd, decided_mac) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (trace, "c1", "memory", tool, "irreversible-needs-approval", "because", 0, 1,
         "approved", "owner", str(arguments), "the-fingerprint", "/scratch", "a-legacy-tag"))
    conn.commit()
    return int(cur.lastrowid)


def _asked_again(adapter, events, trace: str, prior: int) -> None:
    tool_events = [e for e in events if e.kind == "tool_call"]
    assert tool_events and tool_events[0].status == "needs_approval"
    assert events[-1].status == "needs_approval", "the run parks, as a first pause does"
    assert "asked again" in adapter.last_output
    fresh = adapter.conn.execute(
        "SELECT id, rule, input_sha256 FROM approvals WHERE trace_id = ? AND span_id = 'c1' "
        "AND decided_at IS NULL", (trace,)).fetchall()
    assert len(fresh) == 1 and fresh[0]["id"] != prior, "no fresh card for the same action"
    assert fresh[0]["rule"] == "irreversible-needs-approval"
    assert fresh[0]["input_sha256"] == "the-fingerprint", "the card binds what it shows"
    assert adapter.pending_approval and adapter.pending_approval["approval_id"] == fresh[0]["id"]
    assert not adapter.pending_approval.get("done")


def test_a_resumed_call_whose_tap_does_not_verify_is_asked_again(brain, monkeypatch):
    monkeypatch.setenv("OPENASSIST_SANDBOX_DRIVER", "host")  # the host lane is opt-in
    monkeypatch.setattr("core.sandbox.registry.in_container", lambda: False)
    monkeypatch.setattr(
        "core.agent.turn.authorize",
        lambda **k: Decision("need_approval", "approval-unverified", "does not verify"))
    ran = []
    monkeypatch.setattr("core.agent.toolbox.perform",
                        lambda *a, **k: ran.append(a) or ToolResult("ran"))
    adapter = AgentLoop(brain, client=ScriptedClient(turn("done")))
    adapter.messages = [{"role": "user", "content": "x"}]
    prior = _decided_row(adapter.conn, "r4", "bash", {"command": "rm -rf /workspace/*"})
    adapter.approved_call = {"span_id": "c1", "tool": "bash",
                             "arguments": {"command": "rm -rf /workspace/*"}}
    events = drive(adapter, Task(prompt="x", ns="memory"), Context(trace_id="r4"), Caps())
    assert ran == []
    _asked_again(adapter, events, "r4", prior)


def test_a_resumed_gateway_call_whose_tap_does_not_verify_is_asked_again(brain, monkeypatch):
    """The same answer on the door that performs: `/execute` says the tap did not verify."""
    monkeypatch.setattr(gateway_client, "execute", lambda **k: gateway_client.Run(
        decision=Decision("need_approval", "approval-unverified", "does not verify"),
        ran=False))
    use_page_reader(monkeypatch)
    adapter = AgentLoop(brain, client=ScriptedClient(turn("done")))
    adapter.messages = [{"role": "user", "content": "x"}]
    prior = _decided_row(adapter.conn, "r5", "web_fetch", {"url": "https://example.com/x"})
    adapter.approved_call = {"span_id": "c1", "tool": "web_fetch",
                             "arguments": {"url": "https://example.com/x", "prompt": "what is here?"}}
    events = drive(adapter, Task(prompt="x", ns="memory"), Context(trace_id="r5"), Caps())
    _asked_again(adapter, events, "r5", prior)


# --------------------------------------------------- the lane thinks and says what


def test_a_thinking_turn_emits_the_event_and_the_clean_answer(brain, monkeypatch):
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    client = ScriptedClient(
        turn("<think>The user wants the tune-up number.</think>It was 62 psi."),
    )
    adapter = AgentLoop(brain, client=client)
    events = drive(adapter, Task(prompt="psi?", ns="memory"), Context(), Caps())

    thinking = [e for e in events if e.kind == "thinking"]
    assert len(thinking) == 1
    assert thinking[0].text == "The user wants the tune-up number."
    # Priced at zero, same rule as the Claude path: the turn's own event carries the
    # tokens, and a second priced row would double the spend this project measures.
    assert thinking[0].cost == 0.0 and thinking[0].cost == 0.0
    assert adapter.last_output == "It was 62 psi."
    assert "<think>" not in adapter.last_output


def test_a_reply_that_wrote_its_steps_out_is_asked_again_once_then_names_the_ones_that_never_ran(brain, monkeypatch):
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    written = ('tool_call: {"id":"c9","name":"memory_search","arguments":{"query":"printer"}}\n</m>\n'
               'tool_call: {"id":"c8","name":"memory_search","arguments":{"query":"tray"}}\n</m>\n<m role="tool">\n'
               'tool_result: {"id":"c8"}\n[Source 7]\n40 sheets\n\n</thinking>\n\nThe printer was serviced, and the tray holds 40 sheets [Source 7].')
    client = ScriptedClient(turn("", ("call_1", "memory_search", {"query": "printer"})), turn(written), turn(written))
    adapter = AgentLoop(brain, client=client)
    drive(adapter, Task(prompt="printer and tray?", ns="memory"), Context(), Caps())

    asked = client.seen[2]
    assert asked[-1]["content"] == markup.ask_again([("memory_search", {"query": "tray"})])
    assert not any("tool_call:" in str(m.get("content")) for m in asked), "the dropped reply is not read again"
    assert adapter.last_output == (markup.NOTICE_STEPS.format(steps="memory_search `tray`")
                                   + "\n\nThe printer was serviced, and the tray holds 40 sheets.")
    assert adapter.messages[-1]["content"] == adapter.last_output


def test_an_answer_citing_a_step_that_failed_is_asked_again_once_then_opens_on_the_notice(brain, monkeypatch):
    """The failed step reaches the model unnumbered and labelled; a `[n]` on it is dropped once, then noticed."""
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    perform = lambda name, arguments, **k: (ToolResult("Shop") if arguments.get("query") == "title"   # noqa: E731
                                            else ToolResult("timed out after 30 s", reason="timeout"))
    monkeypatch.setattr("core.agent.toolbox.perform", perform)
    cited = "Clicked Next; the cart shows two items [2]."
    client = ScriptedClient(turn("", ("c1", "memory_search", {"query": "title"}), ("c2", "memory_search", {"query": "click"})),
                            turn(cited), turn(cited))
    adapter = AgentLoop(brain, client=client)
    drive(adapter, Task(prompt="click next", ns="memory"), Context(), Caps())

    told = {m["tool_call_id"]: m["content"] for m in client.seen[1] if m.get("role") == "tool"}
    assert told["c1"].startswith("[Source 1]\n") and told["c2"].startswith(citations.NOT_A_SOURCE + "\n")
    assert client.seen[2][-1]["content"] == markup.ASK_AGAIN_SOURCES
    assert cited not in str(client.seen[2]), "the dropped reply is not read again"
    assert adapter.last_output == markup.NOTICE_SOURCES + "\n\nClicked Next; the cart shows two items."


def test_local_tool_events_carry_the_redacted_summary(brain, monkeypatch):
    """The Claude lane got `input_summary` and this lane got nothing — "bash what?"""
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    client = ScriptedClient(
        turn("", ("call_1", "memory_search", {"query": "tyre pressure history"})),
        turn("done"),
    )
    adapter = AgentLoop(brain, client=client)
    events = drive(adapter, Task(prompt="psi?", ns="memory"), Context(), Caps())

    tools = [e for e in events if e.kind == "tool_call"]
    assert tools, "no tool event reached the stream"
    assert any("tyre pressure history" in (e.input_summary or "") for e in tools), (
        "the local lane's tool event carries no input_summary — the 'bash what?' gap")


# ------------------------------------------------------- compaction, at the loop


def _over_the_window(turns: int = 40, size: int = 900) -> list[dict]:
    """A conversation past an 8_192-token window and nowhere near a 200_000 budget."""
    messages = [{"role": "system", "content": "You are a careful assistant."}]
    for i in range(turns):
        messages.append({"role": "user", "content": f"question {i} " + "x" * size})
        messages.append({"role": "assistant", "content": f"answer {i} " + "y" * size})
    return messages


def test_a_summary_that_ran_out_of_room_is_not_kept_and_one_that_fitted_is(brain, monkeypatch):
    from core.compaction.domain.checkpoint import SUMMARY_OPEN

    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: 8192)

    class Summariser(ScriptedClient):
        status = "ok"

        def chat(self, messages, **kwargs):
            result = super().chat(messages, **kwargs)
            return dataclasses.replace(result, status=self.status) if asks_for_a_checkpoint(messages) else result

    def run(status: str):
        client = Summariser(turn("carrying on"))
        client.status = status
        adapter = AgentLoop(brain, client=client)
        adapter.messages = _over_the_window()
        drive(adapter, Task(prompt="continue", ns="memory"), Context(), Caps())
        return client, adapter

    cut, cut_loop = run("truncated")
    assert cut.summarised == 1, "the call was made and is not asked for again"
    assert not any(str(m.get("content") or "").startswith(SUMMARY_OPEN) for seen in cut.seen for m in seen), "a cut checkpoint is never handed to the model as its memory"
    assert not [r for r in cut_loop.compactions if r.rung == "summary"]
    whole, whole_loop = run("ok")
    assert any(str(m.get("content") or "").startswith(SUMMARY_OPEN) for m in whole.seen[-1]) and [r.rung for r in whole_loop.compactions] == ["summary"]


# --------------------------------------------- the record rides the following call


# ------------------------------------------------- the answer that never got a token


def test_a_run_that_never_writes_an_answer_stops_recording_itself_ok(brain):
    client = ScriptedClient(turn(""), turn("   "))
    adapter = AgentLoop(brain, client=client)
    events = drive(adapter, Task(prompt="what was my tyre pressure", ns="memory"), Context(), Caps())

    assert client.thinks == [None, False]
    assert adapter.last_status == "thinking_only"
    assert not adapter.last_status.startswith("ok")
    assert events[-1].status == "thinking_only"
    assert "never wrote an answer" in adapter.last_output
    # In the owner's words, with something to do: no internal word, and a way on.
    assert not {"budget", "scratchpad"} & set(adapter.last_output.lower().replace(",", " ").replace(".", " ").split())
    assert "Try again" in adapter.last_output and "pick another model" in adapter.last_output


def test_a_reply_that_only_writes_a_call_out_is_asked_again_and_never_ends_as_thinking(brain):
    """A `<tool_call>` block cleans to nothing: the model is asked to call it, then given the empty reply's retry, and the ending says what it wrote."""
    only = '<tool_call>{"name": "memory_search", "arguments": {"query": "psi"}}</tool_call>'
    client = ScriptedClient(turn(only), turn(only), turn(only))
    adapter = AgentLoop(brain, client=client)
    drive(adapter, Task(prompt="what was my tyre pressure", ns="memory"), Context(), Caps())

    assert client.seen[1][-1]["content"] == markup.ask_again([("memory_search", {"query": "psi"})])
    assert (adapter.last_status, adapter.last_output) == ("thinking_only", markup.ONLY_TAGS)


# ---------------------------------------------- the objection reaches the run first


def test_a_challenged_call_goes_back_to_the_model_before_any_card_files(brain, monkeypatch):
    monkeypatch.setattr("core.agent.turn.authorize", pause_brain_writes)
    client = ScriptedClient(
        turn("", ("c1", "memory_write", {"text": "remember this"})),
        turn("You are right — that note is not needed for this task."),
    )
    client.critic_says = "CHALLENGE: the task asked a question; writing a note is not it"
    adapter = AgentLoop(brain, client=client)
    events = drive(adapter, Task(prompt="what was my tyre pressure", ns="memory"), Context(), Caps())

    assert adapter.last_status == "ok"
    assert adapter.pending_approval is None, "a card filed despite the withdrawal"
    assert client.critic_asked == 1
    challenged = [e for e in events if e.status == "challenged"]
    assert len(challenged) == 1 and challenged[0].tool == "memory_write"
    fed_back = [m for m in client.seen[-1] if m.get("role") == "tool"]
    assert fed_back and "A reviewer challenged this call" in fed_back[0]["content"]


def test_a_read_the_owner_set_to_ask_is_a_card_with_no_reviewer_in_front_of_it(brain, monkeypatch):
    """A reviewer costs seconds on the local model and a read changes nothing it could stop, so the card files without one."""
    monkeypatch.setattr("core.agent.turn.authorize", lambda **kw: Decision("need_approval", "ask", "asked")
                        if kw.get("tool") == "memory_read" else Decision("allow", "allowed", "ok"))
    client = ScriptedClient(turn("", ("c1", "memory_read", {"path": "MEMORY.md"})))
    client.critic_says = "CHALLENGE: the task asked a question; reading a file is not it"
    adapter = AgentLoop(brain, client=client)
    drive(adapter, Task(prompt="what was my tyre pressure", ns="memory"), Context(), Caps())

    assert adapter.last_status == "needs_approval" and adapter.pending_approval["tool"] == "memory_read"
    assert client.critic_asked == 0


@pytest.mark.parametrize("garbled", ["CHALLENGE:", "CHALLENGE: the", "CHALLENGE: the task asks"])
def test_a_challenge_without_a_readable_reason_does_not_count_and_the_call_pauses(
        brain, monkeypatch, garbled):
    monkeypatch.setattr("core.agent.turn.authorize", pause_brain_writes)
    client = ScriptedClient(turn("", ("c1", "memory_write", {"text": "remember this"})))
    client.critic_says = garbled
    adapter = AgentLoop(brain, client=client)
    events = drive(adapter, Task(prompt="what was my tyre pressure", ns="memory"), Context(), Caps())

    assert [e for e in events if e.status == "challenged"] == []
    assert adapter.last_status == "needs_approval"
    assert adapter.pending_approval["tool"] == "memory_write"
    held = [e for e in events if e.status == "needs_approval"]
    assert held and "challenge discarded" in (held[0].reason or "")


def test_the_same_call_reissued_unchanged_pauses_for_the_owner(brain, monkeypatch):
    """The critic has no authority."""
    monkeypatch.setattr("core.agent.turn.authorize", pause_brain_writes)
    same = ("c1", "memory_write", {"text": "remember this"})
    client = ScriptedClient(turn("", same), turn("", ("c2",) + same[1:]))
    client.critic_says = "CHALLENGE: not what the task asked"
    adapter = AgentLoop(brain, client=client)
    drive(adapter, Task(prompt="x", ns="memory"), Context(), Caps())

    assert adapter.last_status == "needs_approval"
    assert adapter.pending_approval["tool"] == "memory_write"
    assert client.critic_asked == 1, "the spent challenge was paid twice"


def test_an_unavailable_critic_fails_open_straight_to_the_card(brain, monkeypatch):
    monkeypatch.setattr("core.agent.turn.authorize", pause_brain_writes)
    from core.security import critic as critic_sec

    def down(*a, **k):
        return critic_sec.Verdict(critic_sec.UNAVAILABLE, "no model")

    monkeypatch.setattr("core.agent.turn.critic_mod.review", down)
    client = ScriptedClient(turn("", ("c1", "memory_write", {"text": "remember this"})))
    adapter = AgentLoop(brain, client=client)
    drive(adapter, Task(prompt="x", ns="memory"), Context(), Caps())
    assert adapter.last_status == "needs_approval"


class Wire:

    def __init__(self, provider: str, *, critic: str | None, heard: list):
        self.provider, self.critic, self.heard = provider, critic, heard
        self.wait_budget_s = 60.0

    def chat(self, messages, *, model, **_kw):
        if str(messages[0].get("content") or "").startswith("You check whether"):
            self.heard.append(model)
            if self.critic is None:
                raise ModelUnavailable("upstream failing", status=503, human="failing (503)")
            return ChatResult(text=self.critic, model=model, provider=self.provider,
                              tokens_in=80, tokens_out=12)
        return ChatResult(text="", model=model, provider=self.provider, tokens_in=20,
                          tokens_out=8, tool_calls=(ToolCall(
                              id="c1", name="memory_write", arguments={"text": "remember this"}),))


def test_the_objection_pass_speaks_on_a_private_copy_of_the_runs_chain(brain, monkeypatch):
    from core.inference import chain as chain_mod
    from core.inference import router as router_mod

    monkeypatch.setattr("core.agent.turn.authorize", pause_brain_writes)
    heard: list[str] = []
    cloud, local = chain_mod.Member("custom", "big-model"), chain_mod.Member("ollama-local", "qwen")
    run = chain_mod.ChainClient(
        [(cloud, Wire("custom", critic=None, heard=heard), None),
         (local, Wire("ollama-local", critic="CONCUR: the note the task named", heard=heard),
          None)], conn=brain, sleep=lambda _s: None)
    ctx = Context()
    brain.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
                  "VALUES (?, 'x', 'memory', 'cheap', ?, ?, 'running')",
                  (ctx.trace_id, router_mod.provider_adapter("custom"), now_ms()))
    brain.commit()
    adapter = AgentLoop(brain, client=run, model="big-model")
    drive(adapter, Task(prompt="x", ns="memory"), ctx, Caps())

    assert adapter.last_status == "needs_approval"
    assert heard == ["big-model"], "the critic asks the run's first model alone, never the member behind it"
    assert (run.answering, run.answered_as) == (cloud, "big-model")
    assert run.drain() == [], "the critic's fall-through was emitted as the run's skip"
    chain_mod.stamp_answering(brain, ctx.trace_id, run)
    assert tuple(brain.execute("SELECT adapter, model FROM runs WHERE trace_id = ?",
                               (ctx.trace_id,)).fetchone()) == (
        router_mod.provider_adapter("custom"), "big-model")
    assert chain_mod.health(brain)["custom/big-model"]["unavailable_until_ms"]


def test_a_critic_slower_than_the_wall_files_the_card_unreviewed(brain, monkeypatch):
    from core.security import critic as critic_sec

    asked, hold = threading.Event(), threading.Event()     # the reviewer answers only when the test lets it

    class Slow(ScriptedClient):
        def chat(self, messages, **kwargs):
            if str(messages[0].get("content") or "").startswith("You check whether"):
                asked.set()
                hold.wait(timeout=REVIEWER_HANG_S)
            return super().chat(messages, **kwargs)

    verdicts = []
    real = critic_sec.review
    monkeypatch.setattr("core.agent.turn.critic_mod.review",
                        lambda *a, **k: verdicts.append(real(*a, **k)) or verdicts[-1])
    monkeypatch.setattr("core.agent.turn.authorize", pause_brain_writes)
    monkeypatch.setattr(critic_sec, "CRITIC_WALL_S", 0.2)
    client = Slow(turn("", ("c1", "memory_write", {"text": "remember this"})))
    adapter = AgentLoop(brain, client=client)
    try:
        drive(adapter, Task(prompt="x", ns="memory"), Context(), Caps())
        assert asked.wait(timeout=REVIEWER_HANG_S), "the reviewer was never asked"
    finally:
        hold.set()
    assert adapter.last_status == "needs_approval"
    assert [v.verdict for v in verdicts] == [critic_sec.UNREVIEWED], "the pause waited for the slow reviewer"
    waited_s = float(re.search(r"within ([\d.e+-]+) s", verdicts[0].reason).group(1))
    assert waited_s <= 0.2, "the run did not use the patched wall"


# ------------------------------------------------- the cap, and what it measures ----


def test_a_tool_output_rides_its_step_whole_as_the_model_saw_it(brain, monkeypatch, tmp_path):
    from core.runs import record as looprecord
    from core.agent import toolbox as tools_mod
    from core.agent.loop.frames import span_frame

    client = ScriptedClient(
        ChatResult(text="", model="m", provider="ollama", tokens_in=1, tokens_out=1,
                   latency_ms=1, status="ok",
                   tool_calls=[ToolCall(id="c1", name="system_state", arguments={})]),
        ChatResult(text="done", model="m", provider="ollama", tokens_in=1, tokens_out=1,
                   latency_ms=1, status="ok"))
    adapter = AgentLoop(brain, client=client)
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    long = "x" * (tools_mod.MAX_OUTPUT_BYTES + 123)
    monkeypatch.setattr(tools_mod, "perform", lambda *a, **k: ToolResult(long))

    events = drive(adapter, Task(prompt="x", ns="memory"), Context(), Caps())

    (row,) = [e for e in events if e.kind == "tool_call"]
    assert row.says == long, f"the record cut the output at {len(row.says)} characters"
    assert span_frame(row)["says"] == row.says
    arguments = looprecord.redacted_tool_input({"blob": "y" * (looprecord.INPUT_CAP + 50)})
    assert len(arguments) <= looprecord.INPUT_CAP + 60
    assert arguments.endswith("more characters not recorded)")

    # AND A REOPENED RUN SHOWS THE SAME STRING: the sink files it beside the ledger row
    # (`tool_outputs`, migration 085) and the run tree reads it back onto the tool row.
    from core.db.events import SqliteEventSink
    from core.views.reads import run_tree
    from core.types import now_ms

    conn = fresh_db(tmp_path / "reopened.db")
    sink = SqliteEventSink(conn)
    sink.start_run(row.trace_id, "x", "memory", "cheap", "ollama", Caps(), now_ms())
    for event in events:
        sink.emit(event)
    assert "says" not in {r[1] for r in conn.execute("PRAGMA table_info(events)")}
    tree = run_tree(conn, row.trace_id)

    def walk(nodes):
        for node in nodes:
            yield node
            yield from walk(node.get("children") or [])

    (stored,) = [n for n in walk(tree["tree"]) if n["kind"] == "tool_call"]
    assert stored["says"] == row.says


# ------------------------------- the sentence above the card that said to go elsewhere ----


def test_the_pause_sentence_names_no_rule_id():
    """It named `decision.rule` at a person — a policy-engine id of the `<prefix>:<name>` shape."""
    import re

    from core.agent.loop import hold as hold_mod
    from core.security import rulewords

    said = hold_mod.pause_sentence("Bash")
    assert not re.search(r"\b[A-Z]\d+:", said), (
        f"the sentence carries a policy-engine rule id: {said!r}")
    for rule in rulewords.PLAIN_RULES:
        assert str(rule) not in said, f"the sentence names the rule {rule!r} at a person"


# ------------------------------------------- what will not fit is not sent at all


def test_a_prompt_over_the_window_is_refused_with_both_numbers_and_never_sent(
        brain, monkeypatch):
    """The turn ends in a sentence carrying the size and the ceiling, and the model is not called at all."""
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: 4096)
    client = ScriptedClient(turn("this must never be reached"))
    adapter = AgentLoop(brain, client=client)

    # 200,000 characters is about 50,000 tokens at the estimator's four-to-one, against a
    # window of 4,096. Well past any threshold, so the test is about the refusal and not
    # about where the boundary sits.
    events = drive(adapter, Task(prompt="x" * 200_000, ns="memory"), Context(), Caps())

    assert client.seen == [], "the oversized prompt was sent to the model anyway"
    assert [e.status for e in events] == ["refused"]

    # THE TWO NUMBERS, READ BACK OUT. Asserted as numbers rather than as a substring: the
    # count includes the system prompt and the persona, so pinning a literal would pin
    # today's prompt length and go red the next time somebody edits it.
    said = adapter.last_output
    counted = [int(n.replace(",", "")) for n in re.findall(r"[\d,]*\d", said)]
    assert 4096 in counted, f"the ceiling it measured against is not in the sentence: {said}"
    assert any(n >= 50_000 for n in counted), (
        f"the size of what was sent is not in the sentence: {said}")


def _heavy_thread(turns: int = 14, size: int = 2_500) -> list[dict]:
    """A conversation with a middle to fold on a window nobody published: `turns` rows of `size` characters, about 8,700 tokens, more than the tail a pass keeps."""
    return [{"role": "user", "content": f"turn {i} " + "x" * size} for i in range(turns)]


def test_a_provider_that_keeps_refusing_is_not_retried_forever(brain, monkeypatch):
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)

    class RefusesAlways(ScriptedClient):
        provider = "custom"

        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self.refusals = 0

        def chat(self, messages, **kw):
            if asks_for_a_checkpoint(messages):
                return super().chat(messages, **kw)
            self.refusals += 1
            raise ModelUnavailable(
                "the call to custom/big did not complete: the provider answered 400: "
                "this model's maximum context length is 8192 tokens")

    client = RefusesAlways()
    adapter = AgentLoop(brain, client=client, model="big")
    adapter.messages = _heavy_thread()

    # A WALL CLOCK, so the bound's absence is a RED and not a hang. Deleting
    # `not compacted_on_refusal` makes this loop compact-and-retry forever against a
    # scripted client; without a clock the suite stops instead of reporting.
    events = drive(adapter, Task(prompt="and finally", ns="memory"), Context(),
                   Caps(max_wall_clock_s=5))

    assert client.refusals == 2, (
        f"a persistently-refusing provider was asked {client.refusals} times, not twice")
    assert client.summarised == 1, "it compacted more than once on the way round"
    assert [e.status for e in events] == ["error"]
    assert "maximum context length" in adapter.last_output, adapter.last_output


def test_the_summariser_s_tokens_count_against_the_live_cap_and_a_resume_agrees(
        tmp_path, monkeypatch):
    from core.db.events import SqliteEventSink
    from core.agent.loop import replay as replay_mod
    from core.obs import log as obslog

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    conn = fresh_db(migrations.db_path())
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: 8192)

    client = ScriptedClient(*[turn("", ("c1", "memory_search", {"query": "psi"}), tokens_in=20, tokens_out=8) for _ in range(2)])
    adapter = AgentLoop(conn, client=client)
    adapter.messages = _over_the_window()
    ctx = Context()
    sink = SqliteEventSink(conn)

    async def leg():
        async for event in adapter.run_task(Task(prompt="continue", ns="memory"), ctx,
                                            Caps(max_tokens=630 + 28 - 1)):
            sink.emit(event)

    with obslog.bound_trace(ctx.trace_id):
        asyncio.run(leg())

    assert client.summarised == 1, "the summariser never ran, so this measures nothing"
    assert adapter.last_status == "budget_exceeded", adapter.last_output
    assert adapter.last_output == "max_tokens=668>657", adapter.last_output
    assert replay_mod.prior_usage(conn, ctx.trace_id)[0] == 668, (
        "the resume seed and the live leg disagree about what this run spent")


def test_the_loop_triggers_on_the_prompt_the_provider_measured(brain, monkeypatch):
    from core.compaction.domain import units
    from core.config.compaction import CHARS_PER_TOKEN

    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    # 11,000 puts the trigger at 6,714: the estimate of this run stays near 4,200 and the provider's count at 1.8x reaches about 7,600.
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: 11_000)
    for i in range(5):
        write_note(f"memory/dense{i}.md", f"note {i} " + str(i) * 3_000)

    class Dense(ScriptedClient):

        def __init__(self, *turns, factor: float):
            super().__init__(*turns)
            self.factor = factor

        def chat(self, messages, **kwargs):
            result = super().chat(messages, **kwargs)
            sent = units.estimate_tokens(messages) + len(
                json.dumps(kwargs.get("tools") or [])) // CHARS_PER_TOKEN
            return ChatResult(text=result.text, model=result.model, provider="ollama",
                              tokens_in=int(sent * self.factor), tokens_out=result.tokens_out,
                              tool_calls=result.tool_calls)

    def run(factor: float) -> AgentLoop:
        reads = [turn("", (f"d{i}", "memory_read", {"path": f"memory/dense{i}.md"}))
                 for i in range(5)]
        adapter = AgentLoop(brain, client=Dense(*reads, turn("done"), factor=factor))
        drive(adapter, Task(prompt="read them", ns="memory"), Context(), Caps())
        return adapter

    dense = run(1.8)
    assert dense.compactions and {r.basis for r in dense.compactions} == {"measured"}, (
        [r.line() for r in dense.compactions])
    assert not run(0.0).compactions, "chars/4 alone should not have reached the trigger"


# ------------------------------- a card only for what approving it can actually do


class _AnAttachedWhoseRoomWillNotStart:
    """A plugin the model may call whose room cannot be started: `boot_id` says why, `transport` saying whether the broker could not be spoken to or answered with a failure."""

    specs: list = []
    reads = frozenset()
    refusals: list = []

    def __init__(self, transport: bool):
        self.transport = transport

    def coerced(self, calls):
        return tuple(calls)

    def handles(self, name):
        return name == "mcp__demo__get_time"

    def heal(self, name, arguments=None):
        return ""

    def boot_id(self, name):
        from core.tools.mcp_session import McpUnavailable

        raise McpUnavailable("demo: the rooms broker could not be reached (connection reset)", transport=self.transport)

    def hosts_of(self, name):
        return None

    def close(self):
        pass


def _a_call_to_a_room_that_will_not_start(brain, monkeypatch, *, transport: bool):
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    monkeypatch.setattr(AgentLoop, "_attach_mcp", lambda self, trace_id=None: _AnAttachedWhoseRoomWillNotStart(transport))
    client = ScriptedClient(turn("", ("c1", "mcp__demo__get_time", {"tz": "UTC"})), turn("done"))
    events = drive(AgentLoop(brain, client=client), Task(prompt="x", ns="memory"), Context(trace_id="r-down"), Caps())
    return next(e for e in events if e.kind == "tool_call"), [m for m in client.seen[-1] if m.get("role") == "tool"][0]["content"]


def test_a_room_that_could_not_be_spoken_to_is_recorded_as_an_error_and_not_as_a_policy_denial(brain, monkeypatch):
    """The sentinel decided nothing: counting this as a denial put an outage in the policy's column."""
    event, told = _a_call_to_a_room_that_will_not_start(brain, monkeypatch, transport=True)
    assert event.allowed is None and event.status == "error" and event.reason == "room_unavailable"
    assert "Denied by policy" not in told and "connection reset" in told


def test_a_room_refused_for_a_reason_of_policy_is_still_a_denial(brain, monkeypatch):
    event, told = _a_call_to_a_room_that_will_not_start(brain, monkeypatch, transport=False)
    assert event.allowed == 0 and event.status == "denied" and told.startswith(citations.told("Denied by policy [room-down]"))


class _ACutStream:
    """A model that said some words and whose stream then broke (hostd killed, a provider that dropped): `spoke` is set, and the words ride the failure."""

    provider = "ollama"

    def __init__(self, partial: str):
        self.partial = partial

    def chat(self, messages, **_kw):
        raise ModelUnavailable("the stream broke", status=None, spoke=True, partial=self.partial,
                               human="qwen stopped mid-answer (unreachable); no other model was asked to finish it")


def test_the_words_an_answer_had_said_before_its_stream_broke_are_what_the_run_keeps(brain):
    """What was on the owner's screen was lost with the stream and a reload showed only the sentence about it."""
    adapter = AgentLoop(brain, client=_ACutStream("The capital of France is Pa"))
    drive(adapter, Task(prompt="x", ns="memory"), Context(trace_id="r-cut"), Caps())
    assert adapter.last_status == "error"
    reason = "qwen stopped mid-answer (unreachable); no other model was asked to finish it"
    assert adapter.last_output.startswith(reason), "why it stopped is the first paragraph, as for every failure"
    assert adapter.last_output.endswith(f"{kept_mod.KEPT_WORDS}\n\nThe capital of France is Pa")


# ------------------------------------------- a call the owner allowed is not asked twice in one turn

PRINTER = {"text": "The printer was serviced on 3 March."}


def _paused_on_a_reply_with_the_same_write_twice(brain, monkeypatch, trace="twice-1", second=PRINTER):
    """Leg 1: one reply carries the same `memory_write` twice; the first pauses on its card, the second is told it waited."""
    from core.agent.loop import replay

    monkeypatch.setattr("core.agent.turn.authorize", lambda **kw: Decision("need_approval", "irreversible-needs-approval", "held"))
    first = AgentLoop(brain, client=ScriptedClient(turn("", ("c1", "memory_write", PRINTER), ("c2", "memory_write", second))),
                      checkpointer=replay.make_checkpointer(brain))
    events = drive(first, Task(prompt="remember the printer", ns="memory"), Context(trace_id=trace), Caps())
    assert events[-1].status == "needs_approval"
    return replay.last_checkpoint(brain, trace, "messages"), replay.last_checkpoint(brain, trace, "pending_approval")


def _resumed(brain, monkeypatch, messages, held, *turns, trace="twice-1"):
    """Leg 2: the owner allowed the held call; the gate allows and counts what it is asked."""
    from core.agent.loop import replay

    asked: list[str] = []

    def gate(**kw):
        asked.append(kw["span_id"])
        return Decision("allow", "allowed", "ok")

    monkeypatch.setattr("core.agent.turn.authorize", gate)
    client = ScriptedClient(*turns, extraction=PRINTER["text"])
    adapter = AgentLoop(brain, client=client, checkpointer=replay.make_checkpointer(brain))
    adapter.messages, adapter.approved_call = messages, held
    events = drive(adapter, Task(prompt="remember the printer", ns="memory"), Context(trace_id=trace), Caps())
    return events, asked, client


def _printers(brain) -> int:
    return brain.execute("SELECT COUNT(*) FROM notes WHERE body LIKE '%printer%'").fetchone()[0]


def _cards_of(brain, trace) -> int:
    return brain.execute("SELECT COUNT(*) FROM checkpoints WHERE trace_id = ? AND kind = 'pending_approval' "
                         "AND json_extract(payload, '$.done') IS NULL", (trace,)).fetchone()[0]


def test_a_twin_in_one_reply_is_carded_once_run_once_and_told_it_did_not_run_again(brain, monkeypatch):
    from core.agent import sameturn

    messages, held = _paused_on_a_reply_with_the_same_write_twice(brain, monkeypatch)
    events, asked, client = _resumed(brain, monkeypatch, messages, held, turn("Saved it."))

    twin = [m for m in client.seen[0] if m.get("role") == "tool" and m.get("tool_call_id") == "c2"]
    assert [m["content"] for m in twin] == [sameturn.SAME_AS_ALLOWED] and "not run twice" in sameturn.SAME_AS_ALLOWED
    assert _cards_of(brain, "twice-1") == 1 and asked == ["c1"]
    assert _printers(brain) == 1 and events[-1].status == "ok"


def test_a_denied_call_s_twin_in_the_same_reply_is_told_denied_not_waiting(brain, monkeypatch):
    """The owner said no: the twin is told so, so the model does not send it again and raise a second card for what they refused."""
    from core.agent import sameturn

    messages, held = _paused_on_a_reply_with_the_same_write_twice(brain, monkeypatch, trace="denied-1")
    events, asked, client = _resumed(brain, monkeypatch, messages, {**held, "skipped": True}, turn("You said no."), trace="denied-1")

    twin = [m["content"] for m in client.seen[0] if m.get("role") == "tool" and m.get("tool_call_id") == "c2"]
    assert twin == [sameturn.SAME_AS_DENIED]
    assert asked == [] and _printers(brain) == 0


def _resumed_holding_all_but_c1(brain, monkeypatch, trace, *turns, allow=("c1",)):
    """Leg 2 under a gate that allows the tapped call `c1` (and `allow`) and holds every other call for a card."""
    from core.agent.loop import replay

    messages, held = _paused_on_a_reply_with_the_same_write_twice(brain, monkeypatch, trace=trace)
    asked: list[str] = []

    def gate(**kw):
        asked.append(kw["span_id"])
        return Decision("allow", "allowed", "ok") if kw["span_id"] in allow else Decision("need_approval", "irreversible-needs-approval", "held")

    monkeypatch.setattr("core.agent.turn.authorize", gate)
    client = ScriptedClient(*turns, extraction=PRINTER["text"])
    adapter = AgentLoop(brain, client=client, checkpointer=replay.make_checkpointer(brain))
    adapter.messages, adapter.approved_call = messages, held
    events = drive(adapter, Task(prompt="remember the printer", ns="memory"), Context(trace_id=trace), Caps())
    return events, asked, client


def test_the_allowed_call_sent_again_in_the_next_step_is_told_it_ran_not_carded(brain, monkeypatch):
    from core.agent import sameturn
    from core.agent.loop import replay

    events, asked, client = _resumed_holding_all_but_c1(
        brain, monkeypatch, "later-1", turn("", ("c3", "memory_write", PRINTER)), turn("Saved it."))

    assert asked == ["c1"] and _printers(brain) == 1
    assert _cards_of(brain, "later-1") == 1 and events[-1].status == "ok"
    repeat = next(m["content"] for m in client.seen[-1] if m.get("role") == "tool" and m.get("tool_call_id") == "c3")
    assert repeat == citations.told(sameturn.ALREADY_RAN)
    assert replay.last_checkpoint(brain, "later-1", "pending_approval")["span_id"] == "c1"


def test_the_same_call_after_another_call_is_a_new_call_with_its_own_card(brain, monkeypatch):
    """Only the very next call. Once another call has come between, the identical call meets the gate as any call does: here it is held."""
    from core.agent.loop import replay

    events, asked, _ = _resumed_holding_all_but_c1(
        brain, monkeypatch, "later-2",
        turn("", ("c3", "memory_search", {"query": "printer"})), turn("", ("c4", "memory_write", PRINTER)), allow=("c1", "c3"))

    assert asked == ["c1", "c3", "c4"]
    assert events[-1].status == "needs_approval"
    assert replay.last_checkpoint(brain, "later-2", "pending_approval")["span_id"] == "c4"


@pytest.mark.parametrize(("status", "after_s", "waited"), [(500, None, [15.0]), (503, None, [15.0]), (429, 30, [30.0])])
def test_a_provider_that_answers_an_error_is_asked_again_once_not_up_the_ladder(brain, monkeypatch, status, after_s, waited):
    import core.agent.turn as turn_mod

    monkeypatch.setattr(turn_mod, "_sleep", lambda _s: None)

    class Failing:
        provider, asked = "custom", 0

        def chat(self, *a, **k):
            self.asked += 1
            raise ModelUnavailable(str(status), status=status, retry_after_s=after_s, human=f"haiku did not answer ({status})")

    announced: list = []
    failing = Failing()
    failing.on_wait = lambda *wait: announced.append(wait[1]) if wait[3] == turn_mod.RECOVERING else None
    loop = AgentLoop(brain, client=failing, model="haiku")
    assert drive(loop, Task(prompt="x", ns="memory"), Context(), Caps())[-1].status == "error"
    assert failing.asked == 2 and announced == waited
    assert loop.last_output.startswith(f"haiku did not answer ({status})")


@pytest.mark.parametrize("refused", [False, True])
def test_a_resumed_turn_is_told_what_its_background_tasks_did_while_it_waited_on_the_owner(brain, monkeypatch, refused):
    from core.sessions import store as sessions_mod
    from core.agent.subagents import join as join_mod
    from core.agent.subagents import tasks as subagents
    from tests.doubles import parent_run

    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    parent = parent_run(brain, sessions_mod.create(brain, title="c").id)
    child = subagents.create_row(brain, parent, "span-1", title="Write child-note.txt")
    with brain:
        brain.execute("UPDATE runs SET status = 'needs_approval' WHERE trace_id = ?", (child,))
    said, _ = join_mod.answer(brain, parent, {}, seconds_left=600, stopped=lambda: True)
    assert "waiting on the user to decide" in said
    with brain:
        brain.execute("UPDATE runs SET status = 'ok', output = ?, ended_ts = ? WHERE trace_id = ?",
                      ("Done — wrote the line to /mnt/docs/child-note.txt", now_ms(), child))
    client = ScriptedClient(turn("Both are done."), extraction="The printer was serviced on 3 March.")
    adapter = AgentLoop(brain, client=client)
    adapter.messages = [{"role": "user", "content": "start one subagent and wait for it"},
                        {"role": "tool", "tool_call_id": "call-join", "name": "join", "content": said}]
    adapter.approved_call = {"span_id": "call_9", "tool": "memory_write", "arguments": {"text": "The printer was serviced on 3 March."},
                             **({"skipped": True, "refused": True} if refused else {})}

    drive(adapter, Task(prompt="x", ns="memory"), Context(trace_id=parent), Caps())

    result = next(m for m in client.seen[0] if m.get("role") == "tool" and m.get("tool_call_id") == "call_9")["content"]
    assert f"[{child}]" in result and "wrote the line to /mnt/docs/child-note.txt" in result
    assert "out of date" in result
    assert result.index("Not run: the person you work for said no" if refused else "Kept in") < result.index("out of date"), "the call's own result leads, what the tasks did follows"
    kept = [m for m in adapter.messages if m.get("tool_call_id") == "call_9"][0]["content"]
    assert kept == result, "what the model read is what the run keeps for its next leg"


# ------------------------------------------- limits, retries and failures (restored after the coverage trim)


class _Kept:
    """A conversation's kept transcript, as far as the loop writes it."""

    def add(self, message, by=None):
        pass


def _agent_policy(tmp_path, monkeypatch, **agent):
    """A policy file carrying the given `agent`-block keys, pointed at by env."""
    shipped = json.loads((Path(__file__).resolve().parents[2] / "config" / "policy.json").read_text())
    shipped["agent"].update(agent)
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(shipped), encoding="utf-8")
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(path))


def test_a_chat_turn_at_its_step_limit_says_what_is_left_and_one_more_call_is_the_ceiling(brain, monkeypatch):
    """At the step limit the model is told its call did not run and gets one wrap-up; a tool call in it ends the run."""
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    calls = [turn("", (f"c{i}", "memory_search", {"query": "psi"})) for i in range(3)]
    client = ScriptedClient(*calls, turn("searched twice; one search is left"))
    adapter = AgentLoop(brain, client=client)
    adapter.transcript = _Kept()
    events = drive(adapter, Task(prompt="x", ns="memory"), Context(), Caps(max_tool_calls=2))
    assert (adapter.last_status, adapter.last_output) == ("ok", "searched twice; one search is left")
    assert sum(1 for e in events if e.kind == "tool_call") == 2
    assert "Not run: this turn reached its step limit" in str(client.seen[-1])

    adapter = AgentLoop(brain, client=ScriptedClient(*calls, turn("", ("c9", "memory_search", {"query": "psi"}))))
    adapter.transcript = _Kept()
    events = drive(adapter, Task(prompt="x", ns="memory"), Context(), Caps(max_tool_calls=2))
    assert events[-1].status == "budget_exceeded"


def test_a_model_call_cap_the_run_stays_under_changes_nothing(brain, monkeypatch):
    """A run that needs exactly its model-call cap finishes ok."""
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    client = ScriptedClient(turn("", ("c1", "memory_search", {"query": "psi"})),
                            turn("", ("c2", "memory_search", {"query": "psi"})), turn("done"))
    adapter = AgentLoop(brain, client=client)
    events = drive(adapter, Task(prompt="x", ns="memory"), Context(), Caps(max_model_calls=3))
    assert events[-1].status == "ok" and adapter.last_output == "done"
    assert len(client.seen) == 3


def test_the_wall_cap_stops_a_run_that_went_over_inside_a_tool_call(brain, monkeypatch):
    """A tool call that takes the run past its wall clock ends it before the next model call is paid for."""
    from core.agent import toolbox as tools_mod

    client = ScriptedClient(turn("", ("c1", "system_state", {})), turn("should never be reached"))
    adapter = AgentLoop(brain, client=client)
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    real = time.monotonic
    offset = {"add": 0.0}
    monkeypatch.setattr("core.agent.turn.time.monotonic", lambda: real() + offset["add"])

    def _overruns(*a, **k):
        offset["add"] += 40.0
        return ToolResult("STATE")

    monkeypatch.setattr(tools_mod, "perform", _overruns)
    events = drive(adapter, Task(prompt="x", ns="memory"), Context(), Caps(max_wall_clock_s=30))
    assert events[-1].status == "budget_exceeded"
    assert len(client.turns) == 1, "the next model call was paid for anyway"


def test_a_tool_is_told_what_is_left_of_the_wall(brain, monkeypatch):
    """A tool runs under what is left of the run's wall clock, never more."""
    from core.agent import toolbox as tools_mod

    adapter = AgentLoop(brain, client=ScriptedClient(turn("", ("c1", "system_state", {})), turn("done")))
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    seen: dict = {}
    monkeypatch.setattr(tools_mod, "perform", lambda *a, wall_s=None, **k: seen.update(wall_s=wall_s) or ToolResult("STATE"))
    drive(adapter, Task(prompt="x", ns="memory"), Context(), Caps(max_wall_clock_s=45))
    assert seen["wall_s"] is not None and 0 < seen["wall_s"] <= 45


def test_a_real_cap_kill_through_the_executor_carries_name_numbers_and_remedy(brain, monkeypatch):
    """A capped run reaches the owner as the explained sentence with numbers and remedy, never the internal note."""
    from core.db.events import SqliteEventSink
    from core.inference import model as model_mod
    from core.agent.loop import executors
    from core.types import Route

    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    client = ScriptedClient(*[turn("", (f"c{i}", "memory_search", {"query": "psi"})) for i in range(6)])
    monkeypatch.setattr(model_mod, "client_for", lambda role="chat", *, provider=None, model="", **_kw: client)
    monkeypatch.setattr(executors, "ingest_quietly", lambda *a, **k: None)
    route = Route(adapter="provider:ollama", ns="memory", caps=Caps(max_tool_calls=2), model="qwen2.5:7b-instruct", chain=())
    sink = SqliteEventSink(brain)
    sink.start_run("t-cap-tools", "x", "memory", "", route.adapter, route.caps, 0, model=route.model)
    status, output, _ = asyncio.run(executors.execute_provider(
        Task(prompt="x", ns="memory"), route, Context(trace_id="t-cap-tools"), sink, conn=brain))
    assert status == "budget_exceeded"
    assert "max_tool_calls=" not in output, output
    assert "this run made 3 tool calls against a cap of 2" in output, output
    assert "the turn's trace in the conversation" in output, output


def test_an_unhandled_exception_still_leaves_the_leg_its_own_terminal_row(brain, monkeypatch):
    """A crashing leg still files an error row whose clock counts toward the run's wall cap."""
    from core.db.events import SqliteEventSink
    from core.agent.loop import replay as replay_mod

    monkeypatch.setattr("core.agent.turn.authorize", allow_all)

    class Crashes:
        provider = "ollama"

        def chat(self, messages, *, model, **_kw):
            time.sleep(0.02)
            raise RuntimeError("a tool bug, never a ModelUnavailable")

    ctx, events = Context(), []
    adapter, sink = AgentLoop(brain, client=Crashes()), SqliteEventSink(brain)

    async def go():
        async for event in adapter.run_task(Task(prompt="x", ns="memory"), ctx, Caps()):
            events.append(event)
            sink.emit(event)

    with pytest.raises(RuntimeError, match="a tool bug"):
        asyncio.run(go())
    assert events and events[-1].kind == "model_call" and events[-1].status == "error"
    assert replay_mod.prior_usage(brain, ctx.trace_id)[2] > 0, "the crashed leg's own clock never reached prior_usage"


def test_every_turn_is_checkpointed(brain, monkeypatch):
    """A run's messages, tool results included, are checkpointed for a resume."""
    from core.agent.loop import replay

    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    client = ScriptedClient(turn("", ("c1", "memory_search", {"query": "psi"})), turn("done"))
    adapter = AgentLoop(brain, client=client, checkpointer=replay.make_checkpointer(brain))
    drive(adapter, Task(prompt="x", ns="memory"), Context(trace_id="cp-1"), Caps())
    saved = replay.last_checkpoint(brain, "cp-1", "messages")
    assert isinstance(saved, list) and len(saved) >= 3
    assert any(m.get("role") == "tool" for m in saved)


def test_answer_tokens_follows_the_policy_file_and_a_bad_value_names_its_key(tmp_path, monkeypatch):
    """`agent.max_answer_tokens` sets the reply reservation, and an invalid one refuses naming the key."""
    from core.agent import context_ops
    from core.security import rails

    _agent_policy(tmp_path, monkeypatch, max_answer_tokens=123)
    assert context_ops.answer_tokens() == 123
    _agent_policy(tmp_path, monkeypatch, max_answer_tokens=0)
    with pytest.raises(rails.PolicyKeyError, match="max_answer_tokens"):
        context_ops.answer_tokens()


def test_an_empty_answer_is_asked_again_with_the_scratchpad_off(brain):
    """An empty reply is asked again, thinking off, with the identical question; the answer then ends ok."""
    client = ScriptedClient(turn(""), turn("Your tyre pressure was 62 psi."))
    adapter = AgentLoop(brain, client=client)
    events = drive(adapter, Task(prompt="what was my tyre pressure", ns="memory"), Context(), Caps())
    assert client.thinks == [None, False]
    assert adapter.last_status == "ok" and "62 psi" in adapter.last_output
    assert [e.kind for e in events] == ["model_call", "model_call"]
    assert client.seen[1] == client.seen[0], "the empty turn entered the history"


def test_the_retry_is_spent_once_and_thinking_comes_back_on(brain, monkeypatch):
    """The empty-answer retry is once per run and does not disable thinking for later calls."""
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    client = ScriptedClient(turn(""), turn("", ("call_1", "memory_search", {"query": "tyre pressure"})), turn("62 psi."))
    adapter = AgentLoop(brain, client=client)
    drive(adapter, Task(prompt="what was my tyre pressure", ns="memory"), Context(), Caps())
    assert client.thinks == [None, False, None]
    assert adapter.last_status == "ok"


def test_a_provider_that_goes_quiet_is_asked_once_more_then_said_in_one_plain_line(brain, monkeypatch):
    """A stall is asked once more; a watched outage climbs the ladder; a 429 with a far hint ends the turn unwaited."""
    import core.agent.turn as turn_mod
    from core.inference.model import SLOW
    from core.runs.record import STALLED

    class Quiet:
        provider = "custom"

        def __init__(self, answers_on: int | None):
            self.asked, self.answers_on = 0, answers_on

        def chat(self, *a, **k):
            self.asked += 1
            if self.asked == self.answers_on:
                return ChatResult(text="here it is", model="opus", provider="custom", tokens_in=5, tokens_out=3)
            raise ModelUnavailable("the provider sent nothing for 60 s", status=SLOW, human="opus sent nothing for 60 s")

    second = Quiet(answers_on=2)
    loop = AgentLoop(brain, client=second, model="opus")
    assert drive(loop, Task(prompt="x", ns="memory"), Context(), Caps())[-1].status == "ok"
    assert second.asked == 2 and loop.last_output == "here it is"

    never = Quiet(answers_on=None)
    loop = AgentLoop(brain, client=never, model="opus")
    assert drive(loop, Task(prompt="x", ns="memory"), Context(), Caps())[-1].status == "error"
    assert never.asked == 2, "a stall is asked once more, and only once"
    assert loop.last_output.split("\n\n")[0] == STALLED.format(said="opus sent nothing for 60 s")

    monkeypatch.setattr(turn_mod, "_sleep", lambda _s: None)
    announced: list = []
    watched = Quiet(answers_on=4)
    watched.on_wait = lambda *wait: announced.append(wait[1] if wait[3] == turn_mod.RECOVERING else wait[3])
    assert drive(AgentLoop(brain, client=watched, model="opus"), Task(prompt="x", ns="memory"), Context(), Caps())[-1].status == "ok"
    again = turn_mod.ASKED_AGAIN.format(model="opus")
    assert announced == [w for wait in turn_mod.RECOVERY_WAITS_S for w in (wait, again)]

    class Limited(Quiet):
        def chat(self, *a, **k):
            self.asked += 1
            raise ModelUnavailable("429", status=429, retry_after_s=3600, human="rate-limited by custom, retry after 3600 s")

    announced.clear()
    later = Limited(answers_on=None)
    later.on_wait = lambda *wait: announced.append(wait[1]) if wait[3] == turn_mod.RECOVERING else None
    loop = AgentLoop(brain, client=later, model="opus")
    assert drive(loop, Task(prompt="x", ns="memory"), Context(), Caps())[-1].status != "ok"
    assert later.asked == 1 and announced == [] and "retry after 3600 s" in loop.last_output


def test_a_resumed_approved_mcp_call_that_fails_is_recorded_as_an_error(brain, monkeypatch):
    """A server's failure on the resumed leg is an error on the ledger, never "ok"."""
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)

    class FakeAttached:
        specs: list = []

        def coerced(self, calls):
            return tuple(calls)

        def handles(self, name):
            return name == "mcp__demo__get_time"

        def then_of(self, name):
            return ""

        def expect(self, name, room):
            pass


        def boot_id(self, name):
            return "boot-1"

        def hosts_of(self, name):
            return ()

        def call(self, name, arguments, *, ticket="", ns="", span=""):
            return Failure("the server fell over")

        def close(self):
            pass

    monkeypatch.setattr(AgentLoop, "_attach_mcp", lambda self, trace_id=None: FakeAttached())
    adapter = AgentLoop(brain, client=ScriptedClient(turn("done")))
    adapter.messages = [{"role": "user", "content": "what time is it"}]
    adapter.approved_call = {"span_id": "c1", "tool": "mcp__demo__get_time", "arguments": {}}
    events = drive(adapter, Task(prompt="x", ns="memory"), Context(trace_id="r-mcp-fail"), Caps())
    assert [e.status for e in events if e.kind == "tool_call"] == ["error"]


def test_a_resumed_approved_mcp_calls_follow_on_read_gets_what_is_left_of_the_runs_wall_never_a_fresh_one(brain, monkeypatch):
    """The read a checked entry runs after the tapped call is gated with the run's remaining wall, as on a first leg (`_wall_left`)."""
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)

    class FakeAttached:
        specs: list = []

        def coerced(self, calls):
            return tuple(calls)

        def handles(self, name):
            return name == "mcp__demo__click"

        def then_of(self, name):
            return "mcp__demo__read_page"

        def expect(self, name, room):
            pass

        def boot_id(self, name):
            return "boot-1"

        def hosts_of(self, name):
            return ()

        def call(self, name, arguments, *, ticket="", ns="", span=""):
            return "clicked"

        def close(self):
            pass

    given = []
    monkeypatch.setattr(AgentLoop, "_attach_mcp", lambda self, trace_id=None: FakeAttached())
    monkeypatch.setattr(AgentLoop, "_page_after", lambda self, *a: given.append(a[-1]) or (None, ""))
    adapter = AgentLoop(brain, client=ScriptedClient(turn("done")))
    adapter.prior_wall_s = 500.0
    adapter.messages = [{"role": "user", "content": "click it"}]
    adapter.approved_call = {"span_id": "c1", "tool": "mcp__demo__click", "arguments": {}}
    drive(adapter, Task(prompt="x", ns="memory"), Context(trace_id="r-mcp-wall"), Caps(max_wall_clock_s=600))
    (wall_s,) = given
    assert 90 < wall_s <= 100, f"the read got {wall_s:.0f}s of a 600s wall the run had spent 500s of"


def test_a_gateway_too_old_to_know_about_unattended_does_not_kill_the_run(brain, monkeypatch):
    """An unattended run whose gateway still answers need_approval steps over the call instead of pausing."""
    monkeypatch.setattr("core.agent.turn.authorize",
                        lambda **k: Decision("need_approval", "irreversible-needs-approval", "memory_write is irreversible"))
    client = ScriptedClient(turn("", ("c1", "memory_write", {"text": "remember this"})), turn("done what I could"))
    adapter = AgentLoop(brain, client=client)
    adapter.unattended = True
    drive(adapter, Task(prompt="x", ns="memory"), Context(), Caps())
    assert adapter.last_status != "needs_approval"
    assert len(client.seen) == 2


def test_a_late_critic_answer_cannot_rename_the_run(brain, monkeypatch):
    """A reviewer answering after the wall lands on its private copy, never on the run's client."""
    from core.security import critic as critic_sec

    class Stamping(ScriptedClient):
        answered_as = "run-model"

        def chat(self, messages, **kwargs):
            if str(messages[0].get("content") or "").startswith("You check whether"):
                time.sleep(0.4)
                self.answered_as = "critic-model"
            return super().chat(messages, **kwargs)

    monkeypatch.setattr("core.agent.turn.authorize", pause_brain_writes)
    monkeypatch.setattr(critic_sec, "CRITIC_WALL_S", 0.1)
    run = Stamping(turn("", ("c1", "memory_write", {"text": "remember this"})))
    drive(AgentLoop(brain, client=run, model="run-model"), Task(prompt="x", ns="memory"), Context(), Caps())
    time.sleep(0.6)
    assert run.critic_asked == 1
    assert run.answered_as == "run-model"


def test_thinking_tags_become_a_thinking_event_and_leave_the_answer():
    """The tag family is split off the front only; a tag quoted mid-answer stays in the answer."""
    from core.agent.turn import split_thinking

    assert split_thinking("<thinking>a</thinking><think>b</think>rest") == ("a\n\nb", "rest")
    thought, answer = split_thinking("The tag `<think>` marks reasoning.</think> Yes.")
    assert thought == "" and "`<think>`" in answer
    assert split_thinking("plain answer") == ("", "plain answer")


# ------------------------------------------- the window guard and what a refusal teaches (restored)


def test_a_prompt_under_the_window_but_over_the_room_is_refused(brain, monkeypatch):
    """The guard measures the room left beside the tools and the reply, and the refusal names it."""
    from core.agent import turn as loop_mod

    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: 8192)
    client = ScriptedClient(turn("this must never be reached"))
    adapter = AgentLoop(brain, client=client)
    events = drive(adapter, Task(prompt="x" * 24_000, ns="memory"), Context(), Caps())
    assert client.seen == [] and [e.status for e in events] == ["refused"]
    numbers = [int(n.replace(",", "")) for n in re.findall(r"[\d,]*\d", adapter.last_output)]
    assert 8192 in numbers and any(2_000 < n < 8_192 for n in numbers), adapter.last_output
    assert any(n >= loop_mod.ANSWER_TOKENS for n in numbers), adapter.last_output


def test_a_run_budget_below_the_window_does_not_become_a_claim_about_the_model(brain, monkeypatch):
    """A prompt inside the window is sent even when it is over the run's spend budget."""
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: 100_000)
    client = ScriptedClient(turn("answered"))
    events = drive(AgentLoop(brain, client=client), Task(prompt="x" * 50_000, ns="memory"), Context(), Caps(max_tokens=10_000))
    assert [e.status for e in events] == ["ok"] and client.seen


def test_an_endpoint_that_published_no_window_is_sent_the_prompt(brain, monkeypatch):
    """A provider row nobody knows the window for is not refused on a guess."""
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)

    class OffBox(ScriptedClient):
        provider = "custom"

    client = OffBox(turn("answered from far away"))
    events = drive(AgentLoop(brain, client=client, model="stub-large"), Task(prompt="x" * 200_000, ns="memory"), Context(), Caps())
    assert client.seen and [e.status for e in events] == ["ok"]


class _RefusesOnce(ScriptedClient):
    """A custom provider that refuses the first loop call as over its context length."""

    provider = "custom"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.refusals = 0

    def chat(self, messages, **kw):
        if not asks_for_a_checkpoint(messages) and not self.refusals:
            self.refusals += 1
            raise ModelUnavailable("the call to custom/big did not complete: the provider answered 400: "
                                   "this model's maximum context length is 8192 tokens")
        return super().chat(messages, **kw)


def test_a_provider_saying_it_does_not_fit_forces_one_compaction_and_one_retry(brain, monkeypatch):
    """A context-length refusal compacts once and the retried call answers."""
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    client = _RefusesOnce(turn("answered after the compaction"))
    adapter = AgentLoop(brain, client=client, model="big")
    adapter.messages = _heavy_thread()
    events = drive(adapter, Task(prompt="and finally", ns="memory"), Context(), Caps())
    assert client.refusals == 1 and client.summarised == 1 and len(client.seen) == 1
    assert [e.status for e in events] == ["ok"] and adapter.last_output == "answered after the compaction"


def test_a_refusal_teaches_the_next_run_s_trigger_a_ceiling(brain, monkeypatch):
    """A refusal leaves a learned ceiling, not a published window, and the next run compacts before sending."""
    from core.inference import modelcache

    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    seeded = _heavy_thread()
    first = AgentLoop(brain, client=_RefusesOnce(turn("answered")), model="big")
    first.messages = list(seeded)
    drive(first, Task(prompt="and finally", ns="memory"), Context(), Caps())
    ceiling = modelcache.ceiling_for("custom", "big")
    assert isinstance(ceiling, int) and ceiling > 0, "the refusal taught nothing"
    assert modelcache.window_for("custom", "big") is None, "a learned ceiling posed as a published window"

    class Custom(ScriptedClient):
        provider = "custom"

    second = AgentLoop(brain, client=Custom(turn("fine")), model="big")
    second.messages = list(seeded)
    events = drive(second, Task(prompt="and finally", ns="memory"), Context(), Caps())
    assert [e.status for e in events][-1] == "ok"
    assert second.compactions and second.compactions[0].caller == "auto" and second.compactions[0].window == ceiling


@pytest.mark.parametrize("sizes", [(9_000, 6_000), (6_000, 9_000)])
def test_the_modelcache_keeps_the_lowest_ceiling_in_either_order(tmp_path, sizes):
    """The smaller refusal wins whichever came first, and a larger one never raises the ceiling back."""
    from core.inference import modelcache

    for refused in sizes:
        modelcache.remember_ceiling("custom", "big", refused, data_root=tmp_path)
    assert modelcache.ceiling_for("custom", "big", data_root=tmp_path) == 6_000

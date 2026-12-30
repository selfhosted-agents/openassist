"""Stop ends a run whose tool is running, now, and nothing it started is left going."""

from __future__ import annotations

import json
import os
import threading
import time

import pytest

from core.agent.turn import AgentLoop
from core.db import migrate as migrations
from core.db.events import SqliteEventSink
from core.runs import cancel as cancel_mod
from core.types import Caps, Context, Task, now_ms
from tests.agent.test_loop import ScriptedClient, allow_all, brain, drive, turn  # noqa: F401
from tests.procs import gone

pytestmark = pytest.mark.usefixtures("host_lane")


def test_a_stop_during_a_minute_long_command_ends_the_run_in_two_seconds_and_the_process_is_gone(brain, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setenv("OPENASSIST_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("OPENASSIST_BASH_SECONDS", "120")
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    monkeypatch.setattr("core.agent.bash.ceiling_s", lambda: 120.0)
    ctx = Context()
    SqliteEventSink(brain).start_run(ctx.trace_id, "a task", "memory", "cheap", "ollama", Caps(), now_ms())
    napping = f"sleep 61.{os.getpid()}"                    # no other run on this machine shares the command line `gone` looks for
    client = ScriptedClient(turn("", ("c1", "bash", {"command": napping})), turn("never asked"))
    path = brain.execute("PRAGMA database_list").fetchone()[2]

    def stop_after_it_starts():
        time.sleep(0.6)
        with migrations.connect(path) as other:
            cancel_mod.request(other, ctx.trace_id, by="owner", reason="test")

    threading.Thread(target=stop_after_it_starts, daemon=True).start()
    began = time.monotonic()
    adapter = AgentLoop(brain, client=client)
    events = drive(adapter, Task(prompt="x", ns="memory"), ctx, Caps())

    took = time.monotonic() - began
    assert took < 3.0, f"Stop took {took:.1f} s: it waited for the command"
    assert adapter.last_status == cancel_mod.STATUS and events[-1].status == cancel_mod.STATUS
    assert len(client.seen) == 1, "the model was asked again after the stop"
    says = next(e.says for e in events if e.kind == "tool_call")
    assert "stopped by you" in says
    assert gone(napping), "the command is still running"


def test_the_loops_watcher_cuts_the_model_call_this_run_is_waiting_on_and_no_other(brain):  # noqa: F811
    from core.inference import cut as cut_mod

    loop = AgentLoop(brain, client=ScriptedClient())
    ours, theirs = cut_mod.watched("t-ours"), cut_mod.watched("t-theirs")
    with ours as mine, theirs as other:
        model = loop._cutters("t-ours", None)[2]
        assert model() == 1 and mine.stopped and not other.stopped
        assert model() == 0, "the watcher repeats its cut every poll: the count of what a stop took must not grow"


def test_stopping_the_rooms_starts_none_again_and_a_call_after_it_is_an_answer_not_a_crash():
    from core.tools.mcp import Attached
    from core.tools.mcp_session import Failure, McpUnavailable, RoomSession

    class Broker:
        stopped: list = []

        def stop(self, room):
            self.stopped.append(room)

    session = RoomSession("mail", store=None, broker=Broker(), trace_id="t-1")
    session._room, session._boot = "room-1", "boot-1"
    attached = Attached()
    attached._by_tool["mcp__mail__read"] = (session, "read")

    attached.stop()

    assert Broker.stopped == ["room-1"], "the room was not stopped"
    assert isinstance(session.call("read", {}, ticket="t", ns="work"), Failure)
    with pytest.raises(McpUnavailable, match="stopped this run"):
        session.boot_id()
    assert "mcp__mail__read" in attached._by_tool, "stopping forgot the connector, so a call racing the stop would raise KeyError"


def test_a_call_the_owner_approved_is_let_finish_when_a_stop_lands_and_says_so(brain, monkeypatch, tmp_path):  # noqa: F811
    """The owner's tap is what an irreversible call runs on. Cutting it mid-flight leaves an error over an effect that may have happened, and the next run might do it again."""
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    cutters = []
    monkeypatch.setattr(AgentLoop, "_cutters", staticmethod(lambda trace, attached: [lambda: cutters.append("cut") or 1]))
    ctx = Context(trace_id="r-approved")
    SqliteEventSink(brain).start_run(ctx.trace_id, "a task", "memory", "cheap", "ollama", Caps(), now_ms())
    path = brain.execute("PRAGMA database_list").fetchone()[2]
    from core.agent import toolbox as tools_mod
    from core.runs.record import ToolResult

    def perform(name, arguments, **kw):
        with migrations.connect(path) as other:
            cancel_mod.request(other, ctx.trace_id, by="owner", reason="test")     # the owner pressed Stop while the approved send was executing
        time.sleep(0.8)                                                           # long enough for the watcher to have cut it, were it not shielded
        return ToolResult("sent")
    monkeypatch.setattr(tools_mod, "perform", perform)
    from core.agent.loop import replay
    adapter = AgentLoop(brain, client=ScriptedClient(turn("never asked")), checkpointer=replay.make_checkpointer(brain))
    adapter.messages = [{"role": "user", "content": "send it"}]
    adapter.approved_call = {"span_id": "call_9", "tool": "memory_write", "arguments": {"text": "x"}}
    said: list = []
    adapter.announce = lambda kind, trace, payload: said.append((kind, payload))

    events = drive(adapter, Task(prompt="x", ns="memory"), ctx, Caps())

    done = next(e for e in events if e.kind == "tool_call")
    assert (done.status, done.says) == ("ok", "sent"), "the approved call was cut or lost its result"
    assert cutters == [], "a stop cut an irreversible call executing under the owner's ticket"
    assert adapter.last_status == cancel_mod.STATUS
    facts = json.loads(brain.execute("SELECT payload FROM checkpoints WHERE trace_id = ? AND kind = 'stopped'", (ctx.trace_id,)).fetchone()[0])
    assert facts["let_finish"] == ["memory_write"]
    assert said == [("finishing", {"tool": "memory_write"})], "the screen was told nothing while the stop waited on the approved call"


def test_a_plugin_call_nobody_tapped_is_cut_at_once_and_the_stop_names_it_as_cut_with_its_outcome_unknown(brain, monkeypatch):  # noqa: F811
    """Only a call the owner approved is let finish. Any other plugin call, a write or not, is cut the moment the stop lands, and what the run says is that it was cut."""
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    released, started = threading.Event(), threading.Event()

    class Room:
        specs: list = []

        def coerced(self, calls):
            return tuple(calls)

        def handles(self, name):
            return name == "mcp__mail__send"

        def heal(self, name, arguments=None):
            return ""

        def then_of(self, name):
            return ""

        def boot_id(self, name):
            return "boot-1"

        def hosts_of(self, name):
            return ()

        def call(self, name, arguments, *, ticket="", ns="", span=""):
            started.set()
            released.wait(5.0)                                  # a send that would run for as long as nothing stops it
            return "sent, maybe"

        def stop(self):
            released.set()
            return 1

        def close(self):
            pass

    monkeypatch.setattr(AgentLoop, "_attach_mcp", lambda self, trace_id=None: Room())
    ctx = Context(trace_id="r-cut-in-flight")
    SqliteEventSink(brain).start_run(ctx.trace_id, "a task", "memory", "cheap", "ollama", Caps(), now_ms())
    path = brain.execute("PRAGMA database_list").fetchone()[2]

    def stop_after_it_starts():
        started.wait(5.0)                                   # the stop lands while the call is in flight, not by the clock
        with migrations.connect(path) as other:
            cancel_mod.request(other, ctx.trace_id, by="owner", reason="test")

    threading.Thread(target=stop_after_it_starts, daemon=True).start()
    from core.agent.loop import replay
    began = time.monotonic()
    adapter = AgentLoop(brain, client=ScriptedClient(turn("", ("c1", "mcp__mail__send", {"to": "a@b.example"})), turn("never asked")),
                        checkpointer=replay.make_checkpointer(brain))
    drive(adapter, Task(prompt="x", ns="memory"), ctx, Caps())

    assert time.monotonic() - began < 3.0, "the stop waited for the connector call"
    assert adapter.last_status == cancel_mod.STATUS
    facts = json.loads(brain.execute("SELECT payload FROM checkpoints WHERE trace_id = ? AND kind = 'stopped'", (ctx.trace_id,)).fetchone()[0])
    assert {"cut": "in_flight", "tool": "mcp__mail__send"} in facts["cut"]
    assert facts["let_finish"] == []


def test_the_loops_watcher_cuts_the_commands_and_the_plugin_rooms(brain):  # noqa: F811
    """A stop cuts the run's commands and its plugin rooms."""
    loop = AgentLoop(brain, client=ScriptedClient())

    class Attached:
        stopped = 0

        def stop(self):
            self.stopped += 1

    attached = Attached()
    cuts = loop._cutters("t-1", attached)

    assert [cut.__name__ for cut in cuts] == ["commands", "rooms", "model"]
    cuts[1]()
    assert attached.stopped == 1, "a connector's room is not stopped with the run"

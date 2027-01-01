"""Where a turn's background tasks went is part of the turn's receipt."""

from __future__ import annotations

import json
import os
from pathlib import Path

from core.db.events import SqliteEventSink
from core.agent.loop.frames import span_frame
from core.views.reads import subagent_tree
from core.views.reads.trace import steps_of
from core.sessions import transcript as transcript_mod
from core.agent.subagents import tasks as subagents
from core.types import Caps, Event

T0 = 1_000_000
PARENT = "t-parent"


def _parent(conn) -> SqliteEventSink:
    sink = SqliteEventSink(conn)
    sink.start_run(PARENT, "read the two files", "work", "cheap", "provider:ollama-local", Caps(), T0,
                   raw_prompt="read the two files", model="qwen2.5:7b-instruct")
    return sink


def _spawn_event(child: str, *, span: str = "call-spawn", status: str = "ok") -> Event:
    return Event(trace_id=PARENT, span_id=span, kind="tool_call", ts=T0 + 20, tool="spawn", status=status, latency_ms=4,
                 tool_input={"task": "read", "title": "read"},
                 says=json.dumps({"subagent": child, "title": "read", "status": "queued", "model": "openai/gpt-5",
                                  "why": "the model you picked for this chat: gpt-5 on openai", "note": "n"}))


def _spawn(sink: SqliteEventSink, child: str, *, span: str = "call-spawn", status: str = "ok") -> None:
    sink.emit(_spawn_event(child, span=span, status=status))


def _started_child(conn, sink: SqliteEventSink, *, adapter: str = "provider:openai") -> str:
    child = subagents.create_row(conn, PARENT, "call-spawn", title="read", effort="standard",
                                 route_why="the model you picked for this chat: gpt-5 on openai", task="read")
    sink.start_run(child, "A task handed to you from a chat", "work", "cheap", adapter, Caps(), T0 + 500, model="gpt-5")
    return child


def _calls(sink: SqliteEventSink, child: str) -> None:
    sink.emit(Event(trace_id=child, span_id="m1", kind="model_call", ts=T0 + 600, provider="openai", model="gpt-5",
                    tokens_in=10, tokens_out=3, latency_ms=50, on_machine=False))
    sink.emit(Event(trace_id=child, span_id="m0", kind="model_call", ts=T0 + 590, provider="ollama-local",
                    model="qwen2.5:7b-instruct", latency_ms=5, on_machine=True))
    sink.emit(Event(trace_id=child, span_id="t1", kind="tool_call", ts=T0 + 700, tool="mcp__github__get_file",
                    status="ok", latency_ms=20, tool_input={}, hosts=("api.github.com",)))
    sink.emit(Event(trace_id=child, span_id="t2", kind="tool_call", ts=T0 + 710, tool="web_fetch", status="ok",
                    latency_ms=20, tool_input={"url": "https://example.com"}))
    sink.emit(Event(trace_id=child, span_id="t3", kind="tool_call", ts=T0 + 720, tool="mcp__files__read_file",
                    status="ok", latency_ms=2, tool_input={}, hosts=()))


def test_the_spawn_step_carries_where_its_task_went(db):
    sink = _parent(db)
    child = _started_child(db, sink)
    _spawn(sink, child)
    _calls(sink, child)

    (spawn,) = [s for s in steps_of(db, PARENT)["steps"] if s.get("tool") == "spawn"]

    reach = spawn["reach"]
    assert [(r["kind"], r.get("provider") or r.get("tool")) for r in reach] == [
        ("model_call", "ollama-local"), ("model_call", "openai"), ("tool_call", "mcp__github__get_file"),
        ("tool_call", "web_fetch"), ("tool_call", "mcp__files__read_file")]
    hosts = {r["tool"]: r["hosts"] for r in reach if "hosts" in r}
    assert hosts == {"mcp__github__get_file": ["api.github.com"], "mcp__files__read_file": []}
    assert next(r for r in reach if r.get("provider") == "ollama-local")["local"] is True
    assert next(r for r in reach if r.get("provider") == "openai")["local"] is False
    assert all(set(r) <= set(transcript_mod._REACH_KEYS) for r in reach), "the reach carried more than the receipt reads"


def test_the_reloaded_thread_carries_the_same_reach_on_the_same_call(db):
    """The stored trace and the thread's `work` agree, or a receipt would read differently once you walked away and came back."""
    sink = _parent(db)
    child = _started_child(db, sink)
    _spawn(sink, child)
    _calls(sink, child)

    (spawn,) = [s for s in steps_of(db, PARENT)["steps"] if s.get("tool") == "spawn"]
    (line,) = [l for l in transcript_mod.work_by_trace(db, [PARENT])[PARENT] if l["tool"] == "spawn"]

    assert line["reach"] == spawn["reach"]


def test_a_spawn_that_started_nothing_has_no_reach(db):
    sink = _parent(db)
    sink.emit(Event(trace_id=PARENT, span_id="call-spawn", kind="tool_call", ts=T0 + 20, tool="spawn", status="ok",
                    tool_input={}, says=json.dumps({"error": "spawn-no-route", "is_error": True, "message": "no model"})))

    (spawn,) = [s for s in steps_of(db, PARENT)["steps"] if s.get("tool") == "spawn"]
    (line,) = [l for l in transcript_mod.work_by_trace(db, [PARENT])[PARENT] if l["tool"] == "spawn"]

    assert "reach" not in spawn and "reach" not in line


def test_the_card_a_spawn_paused_on_is_not_the_call_that_started_the_task(db):
    sink = _parent(db)
    child = _started_child(db, sink)
    _calls(sink, child)
    sink.emit(Event(trace_id=PARENT, span_id="call-spawn", kind="tool_call", ts=T0 + 10, tool="spawn",
                    status="needs_approval", allowed=0, tool_input={}))
    _spawn(sink, child)

    lines = [l for l in transcript_mod.work_by_trace(db, [PARENT])[PARENT] if l["tool"] == "spawn"]

    assert [("reach" in l, l["status"]) for l in lines] == [(False, "needs_approval"), (True, "ok")]


def test_a_task_does_not_lend_its_reach_to_another_turns_spawn(db):
    sink = _parent(db)
    child = _started_child(db, sink)
    _calls(sink, child)
    other = SqliteEventSink(db)
    other.start_run("t-other", "q", "work", "cheap", "provider:ollama-local", Caps(), T0, raw_prompt="q")
    other.emit(Event(trace_id="t-other", span_id="call-spawn", kind="tool_call", ts=T0 + 20, tool="spawn", status="ok",
                     tool_input={}, says=json.dumps({"error": "spawn-limit", "is_error": True, "message": "x"})))

    (line,) = [l for l in transcript_mod.work_by_trace(db, ["t-other"])["t-other"] if l["tool"] == "spawn"]

    assert "reach" not in line


def _spawn_lines(db):
    (step,) = [s for s in steps_of(db, PARENT)["steps"] if s.get("tool") == "spawn"]
    (line,) = [l for l in transcript_mod.work_by_trace(db, [PARENT])[PARENT] if l["tool"] == "spawn"]
    return step, line


def test_a_task_that_has_not_started_is_unfinished_and_its_reach_is_empty_not_absent(db):
    """A task outlives the turn that spawned it, and the receipt must be able to tell a task with no calls YET from a spawn that started nothing."""
    sink = _parent(db)
    queued = subagents.create_row(db, PARENT, "call-spawn", title="read", effort="standard", route_why="w", task="read")
    _spawn(sink, queued)

    step, line = _spawn_lines(db)

    assert (step["reach"], step["unfinished"]) == ([], 1)
    assert (line["reach"], line["unfinished"]) == ([], 1)


def test_a_running_task_is_unfinished_and_one_that_ended_is_not_in_both_readings(db):
    sink = _parent(db)
    child = _started_child(db, sink)
    _spawn(sink, child)
    _calls(sink, child)
    step, line = _spawn_lines(db)
    assert (step["unfinished"], line["unfinished"]) == (1, 1)

    sink.finish_run(child, "ok", T0 + 900, "done")
    step, line = _spawn_lines(db)
    assert (step["unfinished"], line["unfinished"]) == (0, 0)
    assert line["reach"] == step["reach"] and len(step["reach"]) == 5, "what it did stays when it ends"


def test_a_task_parked_on_a_card_is_not_over_and_a_cancelled_or_failed_one_is(db):
    sink = _parent(db)
    child = _started_child(db, sink)
    _spawn(sink, child)
    for status, unfinished in (("needs_approval", 1), ("needs_spec", 1), ("cancelled", 0), ("error", 0), ("ok", 0)):
        db.execute("UPDATE runs SET status = ? WHERE trace_id = ?", (status, child))
        step, line = _spawn_lines(db)
        assert (status, step["unfinished"], line["unfinished"]) == (status, unfinished, unfinished)


def test_a_spawn_that_started_nothing_says_nothing_is_unfinished_and_a_card_it_paused_on_says_nothing(db):
    sink = _parent(db)
    sink.emit(Event(trace_id=PARENT, span_id="call-held", kind="tool_call", ts=T0 + 10, tool="spawn", status="needs_approval", allowed=0,
                    tool_input={}))
    sink.emit(Event(trace_id=PARENT, span_id="call-spawn", kind="tool_call", ts=T0 + 20, tool="spawn", status="ok",
                    tool_input={}, says=json.dumps({"error": "spawn-no-route", "is_error": True, "message": "no model"})))

    steps = [s for s in steps_of(db, PARENT)["steps"] if s.get("tool") == "spawn"]
    lines = [l for l in transcript_mod.work_by_trace(db, [PARENT])[PARENT] if l["tool"] == "spawn"]

    assert [(s["status"], s.get("unfinished")) for s in steps] == [("needs_approval", None), ("ok", 0)]
    assert [(l["status"], l.get("unfinished")) for l in lines] == [("needs_approval", None), ("ok", 0)]


def test_a_task_does_not_lend_its_unfinished_state_to_another_turns_spawn(db):
    _parent(db)
    subagents.create_row(db, PARENT, "call-spawn", title="read", effort="standard", route_why="w", task="read")
    other = SqliteEventSink(db)
    other.start_run("t-other", "q", "work", "cheap", "provider:ollama-local", Caps(), T0, raw_prompt="q")
    other.emit(Event(trace_id="t-other", span_id="call-spawn", kind="tool_call", ts=T0 + 20, tool="spawn", status="ok", tool_input={},
                     says=json.dumps({"error": "spawn-limit", "is_error": True, "message": "x"})))

    (line,) = [l for l in transcript_mod.work_by_trace(db, ["t-other"])["t-other"] if l["tool"] == "spawn"]

    assert line["unfinished"] == 0


def _task(db, sink, span: str, adapter: str, *calls: bool | None) -> str:
    """A started task whose model calls recorded `calls` (`events.on_machine`: what the admission gate measured, None when nobody recorded it)."""
    child = subagents.create_row(db, PARENT, span, title="read", effort="standard", route_why="w", task="t")
    sink.start_run(child, "A task", "work", "cheap", adapter, Caps(), T0 + 800, model="qwen2.5:7b-instruct")
    for n, measured in enumerate(calls):
        sink.emit(Event(trace_id=child, span_id=f"{span}-m{n}", kind="model_call", ts=T0 + 900 + n, provider="x", model="m", latency_ms=5, on_machine=measured))
    return child


def test_a_node_says_where_it_ran_as_its_calls_recorded_it_and_never_as_the_provider_reads(db):
    sink = _parent(db)
    cloud = _task(db, sink, "c1", "provider:openai", False)
    here = _task(db, sink, "c2", "provider:ollama-local", True)
    repointed = _task(db, sink, "c3", "provider:ollama-local", False)      # `ollama-local` pointed at another host through its card: the slug says local, the gate did not
    loopback = _task(db, sink, "c4", "provider:custom", True)               # `custom` pointed at a loopback server: the slug says nothing, the gate measured it here

    nodes = {n["trace_id"]: n for n in subagent_tree(db, PARENT)["subagents"]}

    assert [nodes[t]["local"] for t in (cloud, here, repointed, loopback)] == [False, True, False, True]
    assert (nodes[cloud]["provider"], nodes[here]["provider"]) == ("openai", "ollama-local"), "the slug still says who answers"


def test_a_task_that_has_not_started_has_no_endpoint_to_name(db):
    _parent(db)
    queued = subagents.create_row(db, PARENT, "c5", title="later", effort="standard", route_why="w", task="t")

    (node,) = subagent_tree(db, PARENT)["subagents"]

    assert (node["trace_id"], node["provider"], node["local"]) == (queued, None, None)


def test_a_task_nobody_recorded_is_never_local_and_one_call_that_left_makes_the_task_cloud(db):
    sink = _parent(db)
    unsaid = _task(db, sink, "c1", "provider:ollama-local", None)           # a row with no client behind it
    not_yet = _task(db, sink, "c2", "provider:ollama-local")                # started, no model call yet
    half = _task(db, sink, "c3", "provider:ollama-local", True, None)       # one stayed, one nobody recorded
    left_once = _task(db, sink, "c4", "provider:ollama-local", True, False)  # a chain that fell through to the cloud

    nodes = {n["trace_id"]: n for n in subagent_tree(db, PARENT)["subagents"]}

    assert [nodes[t]["local"] for t in (unsaid, not_yet, half, left_once)] == [None, None, None, False]


FIXTURE = Path(__file__).resolve().parents[2] / "frontend" / "tests" / "fixtures" / "wire" / "child-reach.json"


def _stage(db) -> dict:
    """The spawn call as the stored trace and the reloaded thread read it at this moment."""
    (step,) = [s for s in steps_of(db, PARENT)["steps"] if s.get("tool") == "spawn"]
    (line,) = [l for l in transcript_mod.work_by_trace(db, [PARENT])[PARENT] if l["tool"] == "spawn"]
    keys = ("kind", "tool", "status", "allowed", "span_id", "reach", "unfinished")
    return {"spawn_step": {k: step[k] for k in keys if k in step}, "work_line": {k: line[k] for k in keys if k in line}}


def test_the_pages_fixture_is_what_the_server_really_sends(db):
    """The receipt and the strip are tested against this file, not objects typed by hand."""
    sink = _parent(db)
    parent_call = Event(trace_id=PARENT, span_id="m-parent", kind="model_call", ts=T0 + 10, provider="ollama-local", model="qwen2.5:7b-instruct",
                        latency_ms=30, on_machine=True)
    sink.emit(parent_call)
    child = subagents.create_row(db, PARENT, "call-spawn", title="read", effort="standard",
                                 route_why="the model you picked for this chat: gpt-5 on openai", task="read")
    sink.emit(_spawn_event(child))
    stages = {"queued": _stage(db)}
    sink.start_run(child, "A task handed to you from a chat", "work", "cheap", "provider:openai", Caps(), T0 + 500, model="gpt-5")
    _calls(sink, child)
    stages["running"] = _stage(db)
    sink.finish_run(child, "ok", T0 + 900, "done")
    stages["ended"] = _stage(db)
    (node,) = subagent_tree(db, PARENT)["subagents"]
    running = stages["running"]

    repointed = Event(trace_id=PARENT, span_id="m-repointed", kind="model_call", ts=T0 + 11, provider="ollama-local", model="qwen2.5:7b-instruct",
                      latency_ms=30, on_machine=False)
    shape = {**running, "node": node, "stages": stages,
             "live": {"model": span_frame(parent_call), "model_repointed": span_frame(repointed), "spawn": span_frame(_spawn_event(child))}}
    written = json.dumps(shape, indent=2, sort_keys=True).replace(child, "t-child") + "\n"
    if os.environ.get("OA_WRITE_FIXTURES"):
        FIXTURE.write_text(written, encoding="utf-8")

    assert FIXTURE.read_text(encoding="utf-8") == written
    assert [stages[k]["spawn_step"]["unfinished"] for k in ("queued", "running", "ended")] == [1, 1, 0]
    assert "reach" not in shape["live"]["spawn"] and "unfinished" not in shape["live"]["spawn"]
    assert shape["live"]["model"]["local"] is True and shape["live"]["model_repointed"]["local"] is False


def test_the_sessions_revision_moves_when_a_task_ends_so_the_page_reads_the_thread_again(db):
    """`Chat.tsx` reads the stored thread again when the `sessions` revision moves and no turn of its own is running."""
    from core.views.reads.push import revisions

    sink = _parent(db)
    child = _started_child(db, sink)
    _spawn(sink, child)
    seen = [revisions(db)["sessions"]]
    for status in ("needs_approval", "running", "ok"):
        db.execute("UPDATE runs SET status = ? WHERE trace_id = ?", (status, child))
        seen.append(revisions(db)["sessions"])
    assert all(before != after for before, after in zip(seen, seen[1:])), seen      # the page compares with the last string it read, so each step moves it


def _sent_and_failed(sink: SqliteEventSink, child: str, n: int, *, on_machine: bool | None, status: str = "failed") -> None:
    """The row the chain writes for a member (`anthropic`) it sent the prompt to and that failed; `status="skipped"` is a member it passed over without asking."""
    sink.emit(Event(trace_id=child, span_id=f"skip{n}", kind="model_skip", ts=T0 + 880 + n, provider="anthropic", model="claude", latency_ms=40,
                    status=status, on_machine=on_machine, input_summary=json.dumps({"model": "anthropic/claude", "status": 500})))


def test_a_task_whose_cloud_member_was_sent_the_prompt_and_failed_is_cloud_though_a_local_member_answered(db):
    sink = _parent(db)
    answered_here = _task(db, sink, "c1", "provider:ollama-local", True)
    fell_back = _task(db, sink, "c2", "provider:ollama-local", True)
    only_passed_over = _task(db, sink, "c3", "provider:ollama-local", True)
    unmeasured = _task(db, sink, "c4", "provider:ollama-local", True)
    _sent_and_failed(sink, fell_back, 1, on_machine=False)
    _sent_and_failed(sink, only_passed_over, 2, on_machine=False, status="skipped")
    _sent_and_failed(sink, unmeasured, 3, on_machine=None)

    nodes = {n["trace_id"]: n for n in subagent_tree(db, PARENT)["subagents"]}

    assert [nodes[t]["local"] for t in (answered_here, fell_back, only_passed_over, unmeasured)] == [True, False, True, None]


def test_the_spawn_step_and_line_carry_the_member_that_was_sent_the_prompt_and_failed_and_not_the_one_passed_over(db):
    sink = _parent(db)
    child = _started_child(db, sink)
    _spawn(sink, child)
    _calls(sink, child)
    _sent_and_failed(sink, child, 1, on_machine=False)
    _sent_and_failed(sink, child, 2, on_machine=True, status="skipped")

    (spawn,) = [s for s in steps_of(db, PARENT)["steps"] if s.get("tool") == "spawn"]
    (line,) = [l for l in transcript_mod.work_by_trace(db, [PARENT])[PARENT] if l["tool"] == "spawn"]

    for reach in (spawn["reach"], line["reach"]):
        sent = [r for r in reach if r["kind"] == "model_skip"]
        assert [(r["provider"], r["status"], r.get("local")) for r in sent] == [("anthropic", "failed", False)]


def test_a_task_whose_prompt_never_left_says_so_in_the_turns_reach(db):
    """The receipt reads the task's calls from `reach`: a cloud model the task could not reach is not somewhere it went."""
    sink = _parent(db)
    child = _started_child(db, sink)
    _spawn(sink, child)
    sink.emit(Event(trace_id=child, span_id="m1", kind="model_call", ts=T0 + 600, provider="openai", model="gpt-5", status="model_unavailable",
                    on_machine=False, timings={"sent": False, "ttft_ms": 4}))
    (spawn,) = [s for s in steps_of(db, PARENT)["steps"] if s.get("tool") == "spawn"]
    assert [r.get("timings") for r in spawn["reach"]] == [{"sent": False}]

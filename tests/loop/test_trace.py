"""The per-turn trace (`core/views/reads/trace.py`): one ordered list of what a run did."""

from __future__ import annotations

import importlib.util
import json
import time
from pathlib import Path

from tests.doubles import fresh_db
from tests.plugins import widgets
from tests.plugins.store_room import world  # noqa: F401  (the fixture)
from core.db.events import SqliteEventSink
from core.views.reads.trace import STEP_KINDS, steps_of
from core.security import metered as metered_mod
from core.sessions import transcript as transcript_mod
from core.types import Caps, Event

REPO = Path(__file__).resolve().parents[2]
T0 = 1_000_000


def _start(conn, trace: str, prompt: str = "what is my boat called?") -> SqliteEventSink:
    sink = SqliteEventSink(conn)
    sink.start_run(trace, prompt, "work", "cheap", "provider:custom", Caps(), T0,
                   raw_prompt=prompt, model="stub-large")
    return sink


def _call(trace: str, span: str, ts: int, **extra) -> Event:
    return Event(trace_id=trace, span_id=span, kind="model_call", ts=ts, provider="custom",
                 model="stub-large", tier="cheap", tokens_in=40, tokens_out=9,
                 latency_ms=300, **extra)


def _thought(trace: str, parent: str, ts: int, text: str) -> Event:
    return Event(trace_id=trace, span_id=f"th-{ts}", parent_id=parent, kind="thinking",
                 ts=ts, allowed=None, latency_ms=None, text=text)


def _tool(trace: str, span: str, parent: str, ts: int, *, status: str = "ok",
          says: str = "", allowed: int = 1, reason: str | None = None) -> Event:
    return Event(trace_id=trace, span_id=span, parent_id=parent, kind="tool_call", ts=ts,
                 tool="memory_search", allowed=allowed, status=status, latency_ms=20,
                 input_summary="boat", tool_input={"query": "boat"}, says=says,
                 reason=reason)


def _kinds(trace: dict) -> list[str]:
    return [step["kind"] for step in trace["steps"]]


def test_thinking_is_in_the_trace_after_the_run_settles(db):
    """The thinking a run wrote is in the trace once the run settles."""
    sink = _start(db, "t-settle")
    sink.emit(_call("t-settle", "turn-1", T0 + 100))
    sink.emit(_thought("t-settle", "turn-1", T0 + 101, "first, the notes"))
    sink.emit(_thought("t-settle", "turn-1", T0 + 102, "then, the answer"))

    running = steps_of(db, "t-settle")
    assert _kinds(running) == ["prompt", "model_call", "thinking", "thinking"], (
        "a run still going has no answer step yet")

    sink.finish_run("t-settle", "ok", T0 + 200, "It is called the Heron.")
    trace = steps_of(db, "t-settle")
    assert trace["contract"] == "trace/2" and trace["status"] == "ok"
    assert _kinds(trace) == ["prompt", "model_call", "thinking", "thinking", "answer"]
    thoughts = [s for s in trace["steps"] if s["kind"] == "thinking"]
    assert [t["text"] for t in thoughts] == ["first, the notes", "then, the answer"]
    assert [t["index"] for t in thoughts] == [0, 1]
    assert all(t["parent_id"] == "turn-1" and "span_id" not in t for t in thoughts), (
        "a thought names the call that produced it, never its own span")
    assert trace["steps"][-1] == {"seq": 4, "kind": "answer", "ts": T0 + 200,
                                  "text": "It is called the Heron.", "status": "ok"}
    assert [s["seq"] for s in trace["steps"]] == list(range(5))
    assert set(_kinds(trace)) <= set(STEP_KINDS)


def test_the_page_readers_call_is_named_without_being_overhead(db):
    """The reader answers a question about a page FOR the owner, so it is not the control plane's thinking."""
    trace_id = "t-reader"
    sink = _start(db, trace_id, prompt="what does the page say")
    sink.emit(_call(trace_id, "reader-1", T0 + 20))
    db.execute("UPDATE events SET purpose = 'reader' WHERE span_id = 'reader-1'")
    db.commit()
    sink.emit(_call(trace_id, "turn-1", T0 + 100))
    sink.finish_run(trace_id, "ok", T0 + 200, "It says so.")

    steps = steps_of(db, trace_id)["steps"]

    assert steps[1]["purpose"] == "reader" and "overhead" not in steps[1] and "says" not in steps[1]
    assert "purpose" not in steps[2]


def test_a_two_leg_trace_is_in_emission_order(db):
    """The ordering rule, every clause."""
    trace_id = "t-two-legs"
    sink = _start(db, trace_id, prompt="think first, then recall: boat")
    # An overhead call, written the way `metered.record` writes one: the row, then the flag.
    sink.emit(_call(trace_id, "overhead-1", T0 + 20))
    db.execute("UPDATE events SET overhead = 1, purpose = 'compaction' WHERE span_id = ?",
               ("overhead-1",))
    db.commit()
    sink.emit(Event(trace_id=trace_id, span_id="skip-1", kind="model_skip", ts=T0 + 10,
                    provider="custom", model="stub-small", allowed=None, latency_ms=0,
                    status="skipped", input_summary='{"status": 429}'))
    sink.emit(_call(trace_id, "zz-leg-1", T0 + 100))
    sink.emit(_thought(trace_id, "zz-leg-1", T0 + 101, "leg one, first"))
    sink.emit(_thought(trace_id, "zz-leg-1", T0 + 102, "leg one, second"))
    sink.emit(_tool(trace_id, "call-1", "zz-leg-1", T0 + 200, says="1 file(s) match"))
    sink.emit(_thought(trace_id, "gone-leg", T0 + 250, "a thought whose call never landed"))
    sink.emit(_call(trace_id, "aa-leg-2", T0 + 300))
    sink.emit(_thought(trace_id, "aa-leg-2", T0 + 301, "leg two"))
    sink.finish_run(trace_id, "ok", T0 + 400, "The Heron.")

    trace = steps_of(db, trace_id)
    steps = trace["steps"]
    assert _kinds(trace) == ["prompt", "model_call", "model_skip", "model_call", "thinking",
                             "thinking", "tool_call", "thinking", "model_call", "thinking",
                             "answer"], "events go in id order, not by ts and not by span id"
    assert steps[0] == {"seq": 0, "kind": "prompt", "ts": T0,
                        "text": "think first, then recall: boat",
                        "retention": "retention off: text not stored"}
    assert steps[1]["overhead"] is True and steps[1]["purpose"] == "compaction"
    assert steps[1]["says"] == metered_mod.says_for("compaction")
    assert "overhead" not in steps[3] and "purpose" not in steps[3], (
        "the answer's own call is not flagged as the control plane's thinking")
    assert steps[2]["status"] == "skipped" and steps[2]["model"] == "stub-small"
    assert [steps[i]["text"] for i in (4, 5, 9)] == ["leg one, first", "leg one, second",
                                                     "leg two"]
    assert steps[7]["text"] == "a thought whose call never landed", 'a thought with no call is placed by its own clock'
    assert steps[7]["parent_id"] == "gone-leg"
    tool = steps[6]
    assert tool["input"] == {"query": "boat"} and tool["says"] == "1 file(s) match"
    assert tool["step"] == 1 and tool["tool"] == "memory_search"
    assert steps[-1]["kind"] == "answer" and steps[-1]["text"] == "The Heron."


def test_a_paused_run_resumes_on_the_same_trace_and_the_pause_says_nothing(db):
    """An approval pause is the tool call that stopped; the resumed leg's rows follow it."""
    trace_id = "t-paused"
    sink = _start(db, trace_id)
    sink.emit(_call(trace_id, "leg-1", T0 + 100))
    sink.emit(_tool(trace_id, "call-held", "leg-1", T0 + 110, status="needs_approval",
                    allowed=0))
    sink.finish_run(trace_id, "needs_approval", T0 + 120, "Waiting for you to approve it.")
    paused = steps_of(db, trace_id)
    assert _kinds(paused) == ["prompt", "model_call", "tool_call", "answer"]
    assert paused["steps"][-1]["status"] == "needs_approval"

    from core.agent.loop import replay
    plan = replay.plan_resume(db, trace_id)
    assert replay.claim_resume(db, plan)
    resuming = steps_of(db, trace_id)
    assert _kinds(resuming) == ["prompt", "model_call", "tool_call"], 'a resumed run is running again'
    assert resuming["ended_ts"] is None, "a running leg carried the pause's end stamp"

    sink.emit(_tool(trace_id, "call-held", "leg-1", T0 + 500, says="what the call returned"))
    sink.emit(_call(trace_id, "leg-2", T0 + 600))
    sink.finish_run(trace_id, "ok", T0 + 700, "Done.")
    settled = steps_of(db, trace_id)
    assert settled["ended_ts"] == T0 + 700, "the leg's own end is the run's end"
    steps = settled["steps"]
    assert [s["kind"] for s in steps] == ["prompt", "model_call", "tool_call", "tool_call",
                                          "model_call", "answer"]
    assert (steps[2]["status"], steps[2]["says"], steps[2]["step"]) == (
        "needs_approval", "", 1), "the pause said nothing live and says nothing here"
    assert (steps[3]["status"], steps[3]["says"], steps[3]["step"]) == (
        "ok", "what the call returned", 2)


def test_a_decided_pause_step_carries_the_decision_that_answered_it(db):
    """The decision that lifted a pause rides the step it answered."""
    from core.security.approvals import decide

    trace_id = "t-decided-pause"
    sink = _start(db, trace_id)
    sink.emit(_call(trace_id, "leg-1", T0 + 100))
    sink.emit(_tool(trace_id, "call-held", "leg-1", T0 + 110, status="needs_approval",
                    allowed=0))
    db.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at) "
        "VALUES (?, 'call-held', 'work', 'memory_search', 'irreversible-needs-approval', "
        "'because', ?)", (trace_id, T0 + 110))
    db.commit()
    approval_id = db.execute("SELECT id FROM approvals WHERE trace_id = ?",
                             (trace_id,)).fetchone()[0]
    assert decide(db, approval_id, "approved", by="owner", scope="once")
    row = db.execute("SELECT decided_at FROM approvals WHERE id = ?",
                     (approval_id,)).fetchone()
    sink.emit(_tool(trace_id, "call-held", "leg-1", T0 + 200, says="what came back"))
    sink.finish_run(trace_id, "ok", T0 + 300, "Done.")

    steps = steps_of(db, trace_id)["steps"]
    paused = next(s for s in steps
                 if s["kind"] == "tool_call" and s["status"] == "needs_approval")
    assert (paused["approval_id"], paused["decision"], paused["decided_at"],
           paused["decided_by"], paused["decided_via"], paused["scope"]) == (
        approval_id, "approved", row["decided_at"], "owner", "single", "once")

    executed = next(s for s in steps if s["kind"] == "tool_call" and s["status"] == "ok")
    assert "approval_id" not in executed and "decision" not in executed, (
        "the row that ran is not the row that was decided")

    # THE CONTROL: a pause nobody has decided yet carries none of the six fields.
    undecided_trace = "t-undecided-pause"
    sink2 = _start(db, undecided_trace)
    sink2.emit(_call(undecided_trace, "leg-1", T0 + 100))
    sink2.emit(_tool(undecided_trace, "call-waiting", "leg-1", T0 + 110,
                     status="needs_approval", allowed=0))
    sink2.finish_run(undecided_trace, "needs_approval", T0 + 120, "Waiting for you.")
    waiting = next(s for s in steps_of(db, undecided_trace)["steps"]
                  if s["kind"] == "tool_call")
    assert waiting["status"] == "needs_approval"
    assert not ({"approval_id", "decision", "decided_at", "decided_by", "decided_via",
                "scope"} & set(waiting)), (
        f"an undecided pause must carry none of the six fields, got {waiting}")


def test_a_step_a_wall_stopped_names_the_rule_and_why(db):
    """The full trace says which wall stopped a call and why, as the inline trace does."""
    trace_id = "t-walls"
    sink = _start(db, trace_id)
    sink.emit(_call(trace_id, "leg-1", T0 + 100))
    sink.emit(_tool(trace_id, "call-held", "leg-1", T0 + 110, status="needs_approval", allowed=0))
    db.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at) "
        "VALUES (?, 'call-held', 'work', 'web_fetch', 'fetch-url-not-issued', "
        "'This turn read something from outside first.', ?)", (trace_id, T0 + 110))
    db.commit()
    sink.emit(_tool(trace_id, "call-refused", "leg-1", T0 + 120, status="denied", allowed=0,
                    says="Denied by policy [path-outside-namespace]: It names a folder this chat was not given."))
    sink.emit(_tool(trace_id, "call-ran", "leg-1", T0 + 130, says="Denied by policy [made-up]: words a tool returned"))
    sink.finish_run(trace_id, "needs_approval", T0 + 140, "Waiting for you.")

    calls = {s["span_id"]: s for s in steps_of(db, trace_id)["steps"] if s["kind"] == "tool_call"}
    assert (calls["call-held"]["rule"], calls["call-held"]["why"]) == (
        "fetch-url-not-issued", "This turn read something from outside first.")
    assert (calls["call-refused"]["rule"], calls["call-refused"]["why"]) == (
        "path-outside-namespace", "It names a folder this chat was not given.")
    assert not {"rule", "why"} & set(calls["call-ran"]), "a call that ran was stopped by no wall, whatever its output says"


def test_a_pause_closed_by_a_stop_reads_denied_via_stopped(db):
    """A stop that lands on a parked run closes its card as refused (`cancel.close_cards`): `decision: "denied"`."""
    from core.runs import cancel as cancel_mod

    trace_id = "t-stopped-pause"
    sink = _start(db, trace_id)
    sink.emit(_call(trace_id, "leg-1", T0 + 100))
    sink.emit(_tool(trace_id, "call-held", "leg-1", T0 + 110, status="needs_approval",
                    allowed=0))
    db.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at) "
        "VALUES (?, 'call-held', 'work', 'memory_search', 'irreversible-needs-approval', "
        "'because', ?)", (trace_id, T0 + 110))
    db.commit()
    sink.finish_run(trace_id, "needs_approval", T0 + 120, "Waiting for you.")

    cancel_mod.request(db, trace_id, by="owner")

    paused = next(s for s in steps_of(db, trace_id)["steps"] if s["kind"] == "tool_call")
    assert (paused["decision"], paused["decided_via"], paused["decided_by"]) == (
        "denied", cancel_mod.CARD_VIA, "owner")
    assert cancel_mod.CARD_VIA == "stopped"

    db.execute("UPDATE approvals SET decided_via = NULL WHERE trace_id = ?", (trace_id,))
    db.commit()
    paused = next(s for s in steps_of(db, trace_id)["steps"] if s["kind"] == "tool_call")
    assert "decided_via" in paused and paused["decided_via"] is None


def _recarded(db, trace_id: str) -> tuple[SqliteEventSink, list[int]]:
    """A span asked twice (AskedAgain) and decided twice, on a clock that runs the way a real one does."""
    from core.security.approvals import decide
    from core.types import now_ms

    sink = _start(db, trace_id)
    sink.emit(_call(trace_id, "leg-1", now_ms() - 5_000))
    sink.emit(_tool(trace_id, "call-recarded", "leg-1", now_ms() - 4_000,
                    status="needs_approval", allowed=0))
    ids = []
    for _ in range(2):
        ids.append(db.execute(
            "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, "
            "requested_at) VALUES (?, 'call-recarded', 'work', 'memory_search', "
            "'irreversible-needs-approval', 'because', ?)", (trace_id, now_ms())).lastrowid)
    db.commit()
    assert decide(db, ids[0], "denied", by="owner")
    time.sleep(0.005)
    sink.emit(_tool(trace_id, "call-recarded", "leg-1", now_ms(), status="needs_approval",
                    allowed=0))
    time.sleep(0.005)
    assert decide(db, ids[1], "approved", by="owner")
    sink.emit(_tool(trace_id, "call-recarded", "leg-1", now_ms() + 10, says="answered"))
    sink.finish_run(trace_id, "ok", now_ms() + 20, "Done.")
    return sink, ids


def _pauses(db, trace_id: str) -> list[dict]:
    return [s for s in steps_of(db, trace_id)["steps"]
            if s["kind"] == "tool_call" and s["status"] == "needs_approval"]


def test_a_re_carded_span_pairs_each_pause_with_its_own_decision(db):
    """A re-carded span asks twice under one span id (AskedAgain) and is decided twice."""
    _, (first_id, second_id) = _recarded(db, "t-recarded")
    pauses = _pauses(db, "t-recarded")
    assert len(pauses) == 2
    assert (pauses[0]["approval_id"], pauses[0]["decision"]) == (first_id, "denied")
    assert (pauses[1]["approval_id"], pauses[1]["decision"]) == (second_id, "approved")


def test_live_and_stored_agree_on_the_decision(db):
    """The decision a live tab reads on the `resumed` frame and the decision a reload reads on the paused step."""
    from core.agent.loop import replay as replay_mod
    from core.agent.loop import runbus as runbus_mod
    from core.security.approvals import decide

    trace_id = "t-live-and-stored"
    runbus_mod._reset_for_tests()
    sink = _start(db, trace_id)
    sink.emit(_call(trace_id, "leg-1", T0 + 100))
    sink.emit(_tool(trace_id, "call-held", "leg-1", T0 + 110, status="needs_approval",
                    allowed=0))
    db.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at) "
        "VALUES (?, 'call-held', 'work', 'memory_search', 'irreversible-needs-approval', "
        "'because', ?)", (trace_id, T0 + 110))
    db.commit()
    approval_id = db.execute("SELECT id FROM approvals WHERE trace_id = ?",
                             (trace_id,)).fetchone()[0]
    assert decide(db, approval_id, "approved", by="owner", via="single", scope="once")

    runbus_mod.reopen(trace_id, decision=replay_mod.latest_decision(db, trace_id))
    live = dict(runbus_mod.backlog_of(trace_id))["resumed"]

    sink.emit(_tool(trace_id, "call-held", "leg-1", T0 + 200, says="what came back"))
    sink.finish_run(trace_id, "ok", T0 + 300, "Done.")
    stored = next(s for s in steps_of(db, trace_id)["steps"]
                 if s["kind"] == "tool_call" and s["status"] == "needs_approval")

    for key in ("approval_id", "decision", "decided_at", "decided_by", "decided_via",
               "scope"):
        assert live[key] == stored[key], f'{key}: live={live.get(key)!r} stored={stored.get(key)!r}'


def test_the_resumed_frame_names_only_the_decision_this_leg_lifts(db):
    """`replay.latest_decision` is the trace's newest decision, not this leg's."""
    from types import SimpleNamespace

    from core.agent.loop import resume as resume_mod
    from core.security.approvals import decide
    from core.types import now_ms

    trace_id = "t-lifted"
    sink = _start(db, trace_id)
    sink.emit(_tool(trace_id, "call-held", "leg-1", T0 + 110, status="needs_approval",
                    allowed=0))
    sink.finish_run(trace_id, "needs_approval", now_ms() - 1_000, "Waiting for you.")
    approval_id = db.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at) "
        "VALUES (?, 'call-held', 'work', 'memory_search', 'irreversible-needs-approval', "
        "'because', ?)", (trace_id, T0 + 110)).lastrowid
    db.commit()
    assert decide(db, approval_id, "approved", by="owner", scope="once")

    parked = SimpleNamespace(trace_id=trace_id, status="needs_approval")
    lifted = resume_mod._the_decision_it_lifts(db, parked)
    assert lifted is not None and lifted["approval_id"] == approval_id

    # PAUSED AGAIN after that tap, and nobody has decided the new pause yet.
    db.execute("UPDATE runs SET ended_ts = ? WHERE trace_id = ?", (now_ms() + 60_000, trace_id))
    db.commit()
    assert resume_mod._the_decision_it_lifts(db, parked) is None, (
        "the earlier leg's decision was announced as lifting this pause")
    # A CRASH RECOVERY'S PLAN: the dead process left the run `running`, and no pause is lifted.
    assert resume_mod._the_decision_it_lifts(
        db, SimpleNamespace(trace_id=trace_id, status="running")) is None


def test_an_unknown_run_is_a_404(tmp_path, monkeypatch):
    """The route answers exactly what the reader does — a run, or the same 404 its sibling `/runs/{trace_id}` gives."""
    from fastapi.testclient import TestClient

    from core.api import create_app

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    path = tmp_path / "openassist.db"
    conn = fresh_db(path)
    sink = _start(conn, "t-known")
    sink.emit(_call("t-known", "turn-1", T0 + 100))
    sink.finish_run("t-known", "ok", T0 + 200, "fine")
    conn.close()
    client = TestClient(create_app(path))

    missing = client.get("/api/v1/runs/never-ran/trace")
    assert missing.status_code == 404
    assert missing.json() == client.get("/api/v1/runs/never-ran").json(), (
        "the trace's 404 is not the same shape as the run's")
    known = client.get("/api/v1/runs/t-known/trace")
    assert known.status_code == 200
    assert _kinds(known.json()) == ["prompt", "model_call", "answer"]


def test_reasoning_reloads_in_the_order_it_was_thought(db):
    """Two thinking blocks under two model calls whose span ids sort opposite to the order they were thought in."""
    sink = _start(db, "t-reload")
    sink.emit(_call("t-reload", "zz-first-call", T0 + 100))
    sink.emit(_thought("t-reload", "zz-first-call", T0 + 101, "thought on the first call"))
    sink.emit(_call("t-reload", "aa-second-call", T0 + 200))
    sink.emit(_thought("t-reload", "aa-second-call", T0 + 201, "thought on the second call"))

    assert transcript_mod.reasoning_by_trace(db, ["t-reload"])["t-reload"] == [
        "thought on the first call", "thought on the second call"]


def test_hand_inserted_thinking_orders_by_seq_in_the_trace_and_by_id_in_the_transcript(db):
    """`steps_of` places a parent's thoughts by `seq` (the thoughts query's own `ORDER BY seq, id`)."""
    trace_id = "t-adversarial"
    sink = _start(db, trace_id)
    sink.emit(_call(trace_id, "zz-first", T0 + 100))
    sink.emit(_call(trace_id, "aa-second", T0 + 200))
    db.execute("INSERT INTO thinking (trace_id, span_id, seq, ts, text) VALUES (?,?,?,?,?)",
               (trace_id, "zz-first", 1, T0 + 105, "seq one, inserted first"))
    db.execute("INSERT INTO thinking (trace_id, span_id, seq, ts, text) VALUES (?,?,?,?,?)",
               (trace_id, "zz-first", 0, T0 + 101, "seq zero, inserted second"))
    db.commit()
    sink.finish_run(trace_id, "ok", T0 + 300, "done")

    trace = steps_of(db, trace_id)
    thoughts = [s for s in trace["steps"]
               if s["kind"] == "thinking" and s["parent_id"] == "zz-first"]
    assert [t["text"] for t in thoughts] == [
        "seq zero, inserted second", "seq one, inserted first"], (
        "steps_of must order a parent's thinking by seq, not by id")
    assert [t["index"] for t in thoughts] == [0, 1]

    assert transcript_mod.reasoning_by_trace(db, [trace_id])[trace_id] == [
        "seq one, inserted first", "seq zero, inserted second"], (
        "reasoning_by_trace must order by id (arrival), not by seq")


def test_a_model_calls_recorded_waits_ride_on_its_step(db):
    """`timings` (migration 077) is on `events` and `run_tree`'s `SELECT *` has always carried it."""
    trace_id = "t-waited"
    sink = _start(db, trace_id)
    waits = {"attempts": [{"status": 429, "waited_s": 4.0}, {"status": 429, "waited_s": 8.0}]}
    sink.emit(_call(trace_id, "turn-1", T0 + 100, timings=waits))
    sink.finish_run(trace_id, "ok", T0 + 200, "It is called the Heron.")

    trace = steps_of(db, trace_id)
    call = trace["steps"][1]
    assert call["kind"] == "model_call"
    assert call["timings"] == waits, 'steps_of dropped the recorded waits a retried model call left behind'


def test_the_chain_s_own_wait_rides_the_step_after_it_and_the_contract_holds(db):
    """The chain's one wait on a rate limit is an ATTEMPT on the call that follows it — `{status: 429, waited_s,
    by: "chain"}` beside the wire's own — read back whole, so a reopened trace draws the same wait row a live
    one did."""
    from core.views.reads.trace import TRACE_CONTRACT

    trace_id = "t-chain-waited"
    sink = _start(db, trace_id)
    waits = {"attempts": [{"status": 429, "waited_s": 30.0, "by": "chain"},
                          {"status": 429, "waited_s": 4.0}]}
    sink.emit(_call(trace_id, "turn-1", T0 + 100, timings=waits))
    sink.finish_run(trace_id, "ok", T0 + 200, "It opens at nine.")

    trace = steps_of(db, trace_id)
    assert trace["steps"][1]["timings"] == waits
    assert TRACE_CONTRACT == 2 and trace["contract"] == "trace/2"


def test_a_call_with_no_retry_carries_no_timings_key(db):
    """`{}` (no attempts) is not the same fact as "we never asked"."""
    trace_id = "t-no-wait"
    sink = _start(db, trace_id)
    sink.emit(_call(trace_id, "turn-1", T0 + 100))
    sink.finish_run(trace_id, "ok", T0 + 200, "fine")
    call = steps_of(db, trace_id)["steps"][1]
    assert "timings" not in call


def test_a_corrupt_timings_row_omits_the_key_and_the_rest_of_the_trace_still_renders(db):
    """The room (untrusted) writes `events.timings`."""
    trace_id = "t-corrupt-timings"
    sink = _start(db, trace_id)
    sink.emit(_call(trace_id, "turn-1", T0 + 100))
    db.execute("UPDATE events SET timings = ? WHERE span_id = ?", ("not json", "turn-1"))
    db.commit()
    sink.finish_run(trace_id, "ok", T0 + 200, "It is called the Heron.")

    trace = steps_of(db, trace_id)
    assert _kinds(trace) == ["prompt", "model_call", "answer"], 'a corrupt timings value must not drop the step'
    assert "timings" not in trace["steps"][1]


def test_a_turn_the_loop_ran_reads_back_as_the_frames_it_published(tmp_path, monkeypatch):
    """The real `AgentLoop` rather than hand-built events: a model that thinks, searches, then thinks and answers."""
    from core.agent.turn import AgentLoop
    from core.agent.loop import runbus
    from core.agent.loop.frames import frame_for_event
    from core.inference.model import ChatResult, ToolCall
    from core.security.gateway_client import Decision
    from core.types import Context, Task

    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("core.agent.turn.authorize",
                        lambda **_: Decision("allow", "allowed", "ok"))
    conn = fresh_db(tmp_path / "loop.db")

    class Thinker:
        provider = "ollama"
        replies = [
            ChatResult(text="", thinking="search the notes first", model="m", provider="ollama",
                       tokens_in=30, tokens_out=6,
                       tool_calls=(ToolCall(id="call-1", name="memory_search",
                                            arguments={"query": "boat"}),)),
            ChatResult(text="The notes say nothing about a boat.", thinking="nothing found",
                       model="m", provider="ollama", tokens_in=50, tokens_out=9),
        ]

        def chat(self, messages, **_):
            return self.replies.pop(0)

    trace_id = "t-loop"
    sink = _start(conn, trace_id)
    runbus._reset_for_tests()
    runbus.register(trace_id)
    adapter = AgentLoop(conn, client=Thinker(), model="m")

    async def drive():
        async for event in adapter.run_task(Task(prompt="what is my boat called?", ns="memory"),
                                            Context(trace_id=trace_id), Caps()):
            sink.emit(event)
            runbus.publish(trace_id, *frame_for_event(event))

    import asyncio
    asyncio.run(drive())
    sink.finish_run(trace_id, adapter.last_status, T0 + 1, adapter.last_output)

    spans = [p for name, p in runbus.backlog_of(trace_id) if name == "span"]
    runbus._reset_for_tests()
    trace = steps_of(conn, trace_id)
    conn.close()
    assert _kinds(trace) == ["prompt", "model_call", "thinking", "tool_call", "model_call",
                             "thinking", "answer"]
    steps = trace["steps"][1:-1]
    for frame, step in zip(spans, steps, strict=True):
        shared = (set(frame) & set(step)) - {"trace_id"}
        assert {k: frame[k] for k in shared} == {k: step[k] for k in shared}, frame["kind"]
    assert [s["text"] for s in steps if s["kind"] == "thinking"] == [
        "search the notes first", "nothing found"]
    assert steps[2]["step"] == 1 and steps[2]["says"], "the tool step carries what came back"
    assert trace["steps"][-1]["text"] == "The notes say nothing about a boat."


def test_a_failed_tool_step_carries_its_reason_live_and_stored(tmp_path, monkeypatch):
    """The owner's failure, driven through the real `AgentLoop` with no model: a turn searches the web."""
    from core.agent.turn import AgentLoop
    from core.agent.loop import runbus
    from core.agent.loop.frames import frame_for_event
    from core.inference.model import ChatResult, ToolCall
    from core.security import gateway_client
    from core.security.gateway_client import Decision, Run
    from core.types import Context, Task

    refused = ("the search engine refused (HTTP 403); nothing was found, so say so rather "
               "than guess")
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("core.agent.turn.authorize",
                        lambda **_: Decision("allow", "allowed", "ok"))
    monkeypatch.setattr(gateway_client, "execute", lambda **_: Run(
        decision=Decision("allow", "allowed", "ok"), ran=True, status=403,
        outcome="refused", note=refused))
    conn = fresh_db(tmp_path / "loop.db")

    class Searcher:
        provider = "ollama"
        replies = [
            ChatResult(text="", model="m", provider="ollama", tokens_in=30, tokens_out=6,
                       tool_calls=(ToolCall(id="call-notes", name="memory_search",
                                            arguments={"query": "weather"}),
                                   ToolCall(id="call-web", name="web_search",
                                            arguments={"query": "fernhollow weather"}))),
            ChatResult(text="The search engine refused, so I cannot say.", model="m",
                       provider="ollama", tokens_in=50, tokens_out=9),
        ]

        def chat(self, messages, **_):
            return self.replies.pop(0)

    trace_id = "t-refused"
    sink = _start(conn, trace_id, "what is the weather in fernhollow?")
    runbus._reset_for_tests()
    runbus.register(trace_id)
    adapter = AgentLoop(conn, client=Searcher(), model="m")

    async def drive():
        async for event in adapter.run_task(Task(prompt="weather?", ns="memory"),
                                            Context(trace_id=trace_id), Caps()):
            sink.emit(event)
            runbus.publish(trace_id, *frame_for_event(event))

    import asyncio
    asyncio.run(drive())
    sink.finish_run(trace_id, adapter.last_status, T0 + 1, adapter.last_output)
    live = {p["span_id"]: p for name, p in runbus.backlog_of(trace_id)
            if name == "span" and p.get("kind") == "tool_call"}
    runbus._reset_for_tests()
    stored = {s["span_id"]: s for s in steps_of(conn, trace_id)["steps"]
              if s["kind"] == "tool_call"}
    conn.close()

    for half in (live, stored):
        web, notes = half["call-web"], half["call-notes"]
        assert (web["status"], web["reason"], web["says"]) == (
            "error", "search_refused", f"Search: {refused}.")
        assert notes["status"] == "ok" and "reason" not in notes
    for span in ("call-web", "call-notes"):
        shared = (set(live[span]) & set(stored[span])) - {"trace_id"}
        assert {k: live[span][k] for k in shared} == {k: stored[span][k] for k in shared}
        assert ("reason" in live[span]) == ("reason" in stored[span]), span


def _generator():
    """`deploy/wire-contract.py`, loaded by path — a hyphen is not a module name."""
    path = REPO / "deploy" / "wire-contract.py"
    spec = importlib.util.spec_from_file_location("openassist_wire_contract", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)                                      # type: ignore[union-attr]
    return module


FIXTURE = REPO / "frontend" / "tests" / "fixtures" / "wire" / "turn-trace.json"


def test_the_wire_fixture_is_what_the_generator_writes_today():
    """The committed fixture against a fresh run, byte for byte."""
    assert FIXTURE.read_text(encoding="utf-8") == _generator().render(), (
        "frontend/tests/fixtures/wire/turn-trace.json is not what "
        "`uv run python deploy/wire-contract.py` writes now — regenerate it")


def test_the_stored_trace_agrees_with_the_live_frames_on_every_field_they_share():
    """The parity the fixture exists for, checked here too so it cannot be regenerated into disagreement."""
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    spans = [payload for name, payload in fixture["frames"] if name == "span"]
    steps = [s for s in fixture["trace"]["steps"]
            if s["kind"] not in ("prompt", "memory", "answer")]
    assert [s["kind"] for s in spans] == [s["kind"] for s in steps]
    for frame, step in zip(spans, steps, strict=True):
        shared = (set(frame) & set(step)) - {"trace_id"}
        assert shared >= {"kind", "parent_id"}, shared
        assert {k: frame[k] for k in shared} == {k: step[k] for k in shared}, (
            f"the live {frame['kind']} and the stored one disagree")
    done = next(payload for name, payload in fixture["frames"] if name == "done")
    answer = fixture["trace"]["steps"][-1]
    assert (answer["kind"], answer["text"], answer["status"]) == (
        "answer", done["output"], done["status"])

    # THE MEMORY STEP, the same parity one field at a time: `routed.memory` is what the context stage handed
    # the live frame BEFORE this run made a single model call, and the stored step must carry the identical
    # items, item for item — not merely the same count or the same paths, which could pass while the claim
    # text or the bytes had drifted between the live and the stored producer.
    routed = next(payload for name, payload in fixture["frames"] if name == "routed")
    memory_step = next(s for s in fixture["trace"]["steps"] if s["kind"] == "memory")
    assert fixture["trace"]["steps"][1] is memory_step, "memory is not the step right after prompt"
    assert routed["memory"], "the fixture's own turn must use memory, or this asserts nothing"
    assert memory_step["items"] == routed["memory"]
    assert memory_step["count"] == len(routed["memory"])
    sized = [item.get("bytes") for item in routed["memory"] if item.get("bytes") is not None]
    assert memory_step["bytes"] == (sum(sized) if sized else None)


def test_a_turn_without_memory_has_no_memory_step_on_either_side(db):
    """The negative space `test_the_stored_trace_agrees_with_the_live_frames_on_every_field_
    they_share` cannot cover, because the fixture's own turn always uses memory: a run whose
    `routed` frame carries no memory (`routed_frame`'s default) and whose row's
    `memory_used` is null must not grow a `memory` step, live or stored."""
    from core.agent.loop.frames import routed_frame
    from types import SimpleNamespace

    trace_id = "t-no-memory"
    sink = _start(db, trace_id)
    sink.emit(_call(trace_id, "turn-1", T0 + 100))
    sink.finish_run(trace_id, "ok", T0 + 200, "fine")

    trace = steps_of(db, trace_id)
    assert "memory" not in _kinds(trace), 'a run with no memory_used must not grow a memory step on reload'

    spec = SimpleNamespace(goal="hi", compiler="rules")
    route = SimpleNamespace(ns="work", tier="cheap", adapter="provider:custom", model="m",
                            rules_fired=(), caps=None, allowed=True, reason="",
                            local_only=False)
    live = routed_frame(spec, route, T0)
    assert live["memory"] is None, "a turn that used no memory must not carry an empty list"


def test_a_memory_step_with_nothing_sized_reports_bytes_as_none(db):
    """The same 'unsizable, not a confident zero' rule `core/views/reads/runs.py`'s `memory_bytes` follows."""
    trace_id = "t-memory-unsized"
    sink = _start(db, trace_id)
    db.execute(
        "UPDATE runs SET memory_used = ? WHERE trace_id = ?",
        (json.dumps([{"path": "gone.md", "line_no": 1, "reason": "pinned"}]), trace_id))
    db.commit()
    sink.emit(_call(trace_id, "turn-1", T0 + 100))
    sink.finish_run(trace_id, "ok", T0 + 200, "fine")

    step = next(s for s in steps_of(db, trace_id)["steps"] if s["kind"] == "memory")
    assert step["bytes"] is None, "nothing in the list is sized, so bytes must be None"
    assert step["count"] == 1


def test_a_stored_tool_step_of_a_checked_connector_carries_the_words_the_live_frame_did(db, world):  # noqa: F811
    world.list_plugins({**widgets.entry_dict(), "verbs": {"create_issue": "Filing an issue"}})
    world.install()
    sink = _start(db, "t-doing")
    sink.emit(_call("t-doing", "turn-1", T0 + 100))
    sink.emit(Event(trace_id="t-doing", span_id="c-1", parent_id="turn-1", kind="tool_call", ts=T0 + 110, tool="mcp__widgets__create_issue", allowed=1, status="ok",
                    latency_ms=20, input_summary="title", tool_input={"title": "x"}))
    sink.emit(Event(trace_id="t-doing", span_id="c-2", parent_id="turn-1", kind="tool_call", ts=T0 + 120, tool="memory_search", allowed=1, status="ok",
                    latency_ms=20, input_summary="boat", tool_input={"query": "boat"}))
    said = {step["tool"]: step.get("doing") for step in steps_of(db, "t-doing")["steps"] if step["kind"] == "tool_call"}
    assert said == {"mcp__widgets__create_issue": "Filing an issue", "memory_search": None}

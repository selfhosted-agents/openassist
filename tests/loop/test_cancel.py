"""Stopping a run, and the difference between stopping it and hiding it."""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from core.runs.record import ToolResult
from core.runs import cancel as cancel_mod
from core.api import create_app
from core.api.v1 import runs as runs_routes
from core.db import migrate as migrations
from tests.doubles import fresh_db
from core.db.events import SqliteEventSink
from core.types import Caps, now_ms

TOKEN = "cancel-test-token"


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    path = tmp_path / "openassist.db"
    conn = fresh_db(path)
    conn.close()
    return path


@pytest.fixture
def conn(db):
    c = migrations.connect(db)
    yield c
    c.close()


def start(conn, trace_id="t-live", status="running", ended=None):
    sink = SqliteEventSink(conn)
    sink.start_run(trace_id, "a long task", "work", "cheap", "provider:ollama-local",
                   Caps(), now_ms())
    if ended is not None:
        sink.finish_run(trace_id, status, ended, "done")
    return trace_id


def test_asking_a_live_run_to_stop_is_recorded_where_another_process_can_see_it(conn):
    """A row, not a set in memory."""
    trace = start(conn)
    assert cancel_mod.requested(conn, trace) is False

    out = cancel_mod.request(conn, trace, by="owner")
    assert out["already"] is False and out["requested_ms"]

    # Read back through a SEPARATE connection — the daemon's point of view.
    other = migrations.connect(conn.execute("PRAGMA database_list").fetchone()[2])
    try:
        assert cancel_mod.requested(other, trace) is True
    finally:
        other.close()


def test_asking_twice_is_not_an_error(conn):
    """Two taps on a button that takes a moment to bite is how people use a button that takes a moment to bite."""
    trace = start(conn)
    first = cancel_mod.request(conn, trace)
    second = cancel_mod.request(conn, trace)
    assert second["already"] is True
    assert second["requested_ms"] == first["requested_ms"], "the second tap moved the record"


def test_a_finished_run_refuses_and_says_how_it_finished(conn):
    """Not an error the user made — a race they lost."""
    trace = start(conn, "t-done", status="ok", ended=now_ms())
    with pytest.raises(cancel_mod.CancelRefused) as caught:
        cancel_mod.request(conn, trace)
    assert "already finished" in str(caught.value) and "ok" in str(caught.value)


def _resumed_after_a_pause(conn, trace_id):
    """A run parks, is approved, and its second leg starts: the claim (which clears any stop) is the write `resume_run` makes before the leg runs."""
    from core.agent.loop import replay

    start(conn, trace_id)
    SqliteEventSink(conn).finish_run(trace_id, "needs_approval", now_ms(), "Paused.")
    plan = replay.plan_resume(conn, trace_id)
    assert replay.claim_resume(conn, plan)
    return trace_id


def test_a_resumed_leg_can_be_stopped(conn):
    """The pause stamped `ended_ts`, and a running second leg still carries it until its own `finish_run` lands."""
    trace = _resumed_after_a_pause(conn, "t-resumed")

    out = cancel_mod.request(conn, trace)

    assert out["already"] is False
    assert cancel_mod.requested(conn, trace) is True


def test_a_queued_run_can_be_stopped_and_a_finished_one_names_its_status(conn):
    """Queued is a run that has not started; stopping it before it starts is the cheapest stop there is."""
    conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
                 "VALUES ('t-queued', 'later', 'work', 'cheap', 'ollama', ?, 'queued')",
                 (now_ms(),))
    conn.commit()
    assert cancel_mod.request(conn, "t-queued")["already"] is False
    assert cancel_mod.requested(conn, "t-queued") is True

    start(conn, "t-over", status="ok", ended=now_ms())
    with pytest.raises(cancel_mod.CancelRefused) as caught:
        cancel_mod.request(conn, "t-over")
    assert "(ok)" in str(caught.value)


def test_clearing_lets_a_cancelled_run_be_resumed(conn):
    """Resuming something you stopped is a legitimate thing to want — you stopped it to look at something."""
    trace = start(conn)
    cancel_mod.request(conn, trace)
    cancel_mod.clear(conn, trace)
    assert cancel_mod.requested(conn, trace) is False


@pytest.mark.anonymous
def test_the_endpoint_requires_a_token_and_refuses_a_finished_run(db):
    client = TestClient(create_app(db))
    conn = migrations.connect(db)
    try:
        start(conn, "t-api-live")
        start(conn, "t-api-done", status="ok", ended=now_ms())
    finally:
        conn.close()

    # Cancelling is a mutation on a run that is spending money. It is guarded.
    assert client.post("/api/v1/runs/t-api-live/cancel").status_code == 401

    auth = {"Authorization": f"Bearer {TOKEN}"}
    assert client.post("/api/v1/runs/t-api-live/cancel", headers=auth).status_code == 200
    conflict = client.post("/api/v1/runs/t-api-done/cancel", headers=auth)
    assert conflict.status_code == 409
    body = conflict.json()
    assert body["error"] == "not_cancellable" and "hint" in body


def _adapter(conn, client):
    from core.agent.turn import AgentLoop
    return AgentLoop(conn, client=client, model="fake")


async def _drive(adapter, trace, limit=20):
    from core.types import Context, Task
    events = []
    async for event in adapter.run_task(
        Task(prompt="go forever", ns="work"),
        Context(trace_id=trace),
        Caps(max_wall_clock_s=30),
    ):
        events.append(event)
        assert len(events) < limit, "the loop ignored the stop and kept going"
    return events


def test_the_local_loop_actually_stops_when_asked(conn):
    """The half that makes the button real."""
    trace = start(conn, "t-loop")

    class NeverStops:
        """A model that always asks for another tool call. Without a stop, this loops until
        the wall-clock cap — which is exactly the situation the button exists for."""

        def chat(self, *args, **kwargs):
            from core.inference.model import ChatResult, ToolCall
            return ChatResult(
                text="", model="fake", provider="ollama", tokens_in=1, tokens_out=1,
                tool_calls=[ToolCall(id=f"call-{now_ms()}", name="memory_read",
                                     arguments={"path": "x.md"})],
            )

    adapter = _adapter(conn, NeverStops())
    cancel_mod.request(conn, trace)          # asked BEFORE the first turn

    asyncio.run(_drive(adapter, trace))

    assert adapter.last_status == cancel_mod.STATUS, f'the loop finished {adapter.last_status!r} rather than stopping'
    assert adapter.last_status != "failed", 'a run you stopped is something you did, not an incident'


def test_a_stop_mid_turn_lands_before_the_next_tool_call(conn, monkeypatch):
    """The boundary the docstring claimed and the loop did not have."""
    # THE STOP IS TRIGGERED INSIDE THE STUB, so the tool must actually be dispatched — and `web_fetch` is
    # dispatched by asking the GATEWAY to decide and perform it in one round trip, which is the seam to stub.
    from core.agent import turn as adapter_loop
    from core.security.gateway_client import Decision, Run

    trace = start(conn, "t-midturn")
    ran: list[str] = []

    def fake_run_through_the_gateway(name, arguments, **kwargs):
        ran.append(name)
        if len(ran) == 1:
            cancel_mod.request(conn, trace)   # the stop arrives while tool one is running
        return Run(decision=Decision("allow", "allowed", "ok"), ran=True,
                   status=200, body="ok"), "HTTP 200\nok"

    monkeypatch.setattr(adapter_loop.tools_mod, "run_through_the_gateway",
                        fake_run_through_the_gateway)

    class ThreeCalls:
        def chat(self, *args, **kwargs):
            from core.inference.model import ChatResult, ToolCall
            return ChatResult(
                text="", model="fake", provider="ollama", tokens_in=1, tokens_out=1,
                tool_calls=[ToolCall(id=f"a-{now_ms()}", name="fetch_source",
                                     arguments={"source": "pypi:one"}),
                            ToolCall(id=f"b-{now_ms()}", name="fetch_source",
                                     arguments={"source": "pypi:two"}),
                            ToolCall(id=f"c-{now_ms()}", name="fetch_source",
                                     arguments={"source": "pypi:three"})],
            )

    adapter = _adapter(conn, ThreeCalls())
    asyncio.run(_drive(adapter, trace))

    assert ran == ["fetch_source"], f'the stop was ignored for {len(ran) - 1} further tool call(s): {ran}'
    assert adapter.last_status == cancel_mod.STATUS


def test_a_stop_does_not_split_a_group_of_reads_that_had_already_started(conn, monkeypatch):
    """**THE ONE PLACE THE MID-TURN BOUNDARY NARROWED, written down rather than discovered.**"""
    from core.security.gateway_client import Decision

    monkeypatch.setattr("core.agent.turn.authorize",
                        lambda **kw: Decision("allow", "allowed", "ok"))
    from core.agent import turn as adapter_loop

    ran: list[str] = []
    monkeypatch.setattr(adapter_loop.tools_mod, "perform",
                        lambda name, arguments, **kw: (ran.append(str(arguments))
                                                       or ToolResult("ok")))

    class ThreeReads:
        turns = 0

        def chat(self, *args, **kwargs):
            from core.inference.model import ChatResult, ToolCall
            ThreeReads.turns += 1
            if ThreeReads.turns > 1:
                return ChatResult(text="done", model="fake", provider="ollama")
            return ChatResult(
                text="", model="fake", provider="ollama", tokens_in=1, tokens_out=1,
                tool_calls=[ToolCall(id=f"r{i}", name="memory_read",
                                     arguments={"path": f"{i}.md"}) for i in (1, 2, 3)])

    # WHOLE. All three reads run, because they were started together.
    asyncio.run(_drive(_adapter(conn, ThreeReads()), start(conn, "t-readgroup")))
    assert len(ran) == 3, "the group was split, so the reads were not running together"

    # AND STOPPABLE, at the boundary before it. A stop already pending when the turn opens
    # means the group never starts at all.
    ran.clear()
    ThreeReads.turns = 0
    trace = start(conn, "t-readgroup-stopped")
    cancel_mod.request(conn, trace)
    adapter = _adapter(conn, ThreeReads())
    asyncio.run(_drive(adapter, trace))
    assert ran == [], "a stop taken before the turn opened did not stop the group"
    assert adapter.last_status == cancel_mod.STATUS


def test_a_stop_during_the_final_call_does_not_record_ok(conn):
    """A recorded run, as a test."""
    trace = start(conn, "t-lastcall")

    class AnswersSlowly:
        def chat(self, *args, **kwargs):
            from core.inference.model import ChatResult
            cancel_mod.request(conn, trace)    # pressed while this call was in flight
            return ChatResult(text="the answer that was already paid for", model="fake",
                              provider="ollama", tokens_in=10, tokens_out=20,
                              tool_calls=[])

    adapter = _adapter(conn, AnswersSlowly())
    asyncio.run(_drive(adapter, trace))

    assert adapter.last_status == cancel_mod.STATUS, f'a stopped run recorded {adapter.last_status!r}'
    assert adapter.last_output == "the answer that was already paid for", 'the answer was thrown away'


def test_a_run_that_was_asked_to_stop_cannot_finish_ok(conn):
    """The ledger half, which is not the adapter's to get right."""
    sink = SqliteEventSink(conn)
    for trace, status in (("t-fin-ok", "ok"), ("t-fin-composite", "ok:rate_limited")):
        sink.start_run(trace, "a long task", "work", "cheap", "ollama", Caps(), now_ms())
        cancel_mod.request(conn, trace)
        sink.finish_run(trace, status, now_ms(), "the answer")

        row = conn.execute(
            "SELECT status, output FROM runs WHERE trace_id = ?", (trace,)).fetchone()
        assert row["status"] == cancel_mod.STATUS, (
            f"a stopped run recorded {row['status']!r} from a terminal {status!r}")
        assert row["output"] == "the answer", "the paid-for answer was dropped"

    # And the rule is narrow: a run nobody stopped is untouched, including a failure.
    sink.start_run("t-fin-clean", "a task", "work", "cheap", "ollama", Caps(), now_ms())
    sink.finish_run("t-fin-clean", "ok", now_ms(), "done")
    assert conn.execute(
        "SELECT status FROM runs WHERE trace_id = 't-fin-clean'").fetchone()["status"] == "ok"


def _tool_calling_model(calls: list, on_first=None):
    """A model that always asks for another tool call, counting its calls; `on_first` runs inside the first one."""
    from core.inference.model import ChatResult, ToolCall

    class NeverStops:
        def chat(self, *args, **kwargs):
            calls.append(1)
            if on_first is not None and len(calls) == 1:
                on_first()
            return ChatResult(
                text="", model="fake", provider="ollama", tokens_in=1, tokens_out=1,
                tool_calls=[ToolCall(id=f"call-{len(calls)}", name="memory_read",
                                     arguments={"path": "x.md"})])

    return NeverStops()


def _in_a_conversation(conn, trace_id: str):
    from core.sessions import store as sessions_mod

    session = sessions_mod.create(conn, title="doomed")
    sessions_mod.link_run(conn, trace_id, session.id, "chat")
    return session


def _parked_on_a_card(conn, trace_id: str, *, session=None) -> int:
    """A local-lane pause, the whole shape: the checkpoint the resume would read, the card."""
    from core.agent.loop import replay
    from core.sessions import store as sessions_mod

    start(conn, trace_id)
    replay.checkpoint(conn, trace_id, "messages", [{"role": "user", "content": "go"}])
    replay.checkpoint(conn, trace_id, "pending_approval", {
        "span_id": f"span-{trace_id}", "tool": "bash", "arguments": {"command": "rm x"},
        "ns": "work", "cwd": ""})
    card = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "input_digest) VALUES (?, ?, 'work', 'bash', 'irreversible-needs-approval', "
        "'irreversible', ?, 'rm x')", (trace_id, f"span-{trace_id}", now_ms())).lastrowid
    conn.commit()
    SqliteEventSink(conn).finish_run(trace_id, "needs_approval", now_ms(), "Paused: bash.")
    if session is not None:
        sessions_mod.link_run(conn, trace_id, session.id, "chat")
        sessions_mod.append(conn, session.id, "assistant", "Paused: bash.",
                            trace_id=trace_id, status="needs_approval")
    return int(card)


def _pending_traces(conn) -> set:
    from core.security import approvals as approvals_mod

    return {row["trace_id"] for row in approvals_mod.pending_approvals(conn)}


def test_deleting_a_conversation_stops_the_turn_it_had_running(conn):
    """T1."""
    from core.sessions import store as sessions_mod

    trace = start(conn, "t-del-running")
    session = _in_a_conversation(conn, trace)
    calls: list = []
    adapter = _adapter(conn, _tool_calling_model(
        calls, on_first=lambda: sessions_mod.delete(conn, session.id)))

    asyncio.run(_drive(adapter, trace))

    assert adapter.last_status == cancel_mod.STATUS
    assert calls == [1], "the model was asked again after its conversation was deleted"
    row = conn.execute("SELECT conversation_id, cancel_requested_ms FROM runs "
                       "WHERE trace_id = ?", (trace,)).fetchone()
    assert row["cancel_requested_ms"], "the delete never asked the run to stop"
    assert row["conversation_id"] is None, "the run stays, as a ledger entry"
    assert sessions_mod.get(conn, session.id) is None


def test_deleting_a_conversation_ends_the_run_it_had_parked_and_closes_its_card(conn):
    """T2."""
    from core.agent.loop import replay
    from core.sessions import store as sessions_mod

    session = sessions_mod.create(conn, title="doomed")
    card = _parked_on_a_card(conn, "t-del-parked", session=session)
    assert "t-del-parked" in _pending_traces(conn)

    sessions_mod.delete(conn, session.id)

    run = conn.execute("SELECT status, output, ended_ts FROM runs WHERE trace_id = ?",
                       ("t-del-parked",)).fetchone()
    assert run["status"] == cancel_mod.STATUS and run["ended_ts"]
    assert "its conversation was deleted" in run["output"]
    row = conn.execute("SELECT decided_at, decision, decided_by, decided_via, decided_mac "
                       "FROM approvals WHERE id = ?", (card,)).fetchone()
    assert row["decided_at"] and row["decision"] == "denied"
    assert (row["decided_by"], row["decided_via"]) == ("owner", cancel_mod.CARD_VIA)
    assert row["decided_mac"] is None, "a stop authorises nothing, so it signs nothing"
    assert not replay.plan_resume(conn, "t-del-parked").resumable
    assert "t-del-parked" not in _pending_traces(conn)


def test_a_stop_between_the_plan_and_the_resume_is_not_wiped(conn, monkeypatch):
    """T3."""
    from core.agent.loop import replay, resume as resume_mod, run as run_mod
    from core.security import audit as audit_mod

    trace = start(conn, "t-race")
    card = audit_mod.file_cloud_ask(conn, trace_id=trace, ns="work", principal="owner",
                                    digest="send it")
    SqliteEventSink(conn).finish_run(trace, "needs_approval", now_ms(), "Paused: cloud.")
    conn.execute("UPDATE approvals SET decided_at = ?, decision = 'approved', "
                 "decided_by = 'owner' WHERE id = ?", (now_ms(), card))
    conn.commit()
    assert replay.plan_resume(conn, trace).resumable

    real_plan = replay.plan_resume

    def plan_then_stop(c, trace_id, **kw):
        plan = real_plan(c, trace_id, **kw)
        cancel_mod.request(c, trace_id)                 # pressed as the resume was starting
        return plan

    ran: list = []

    async def executes(*args, **kwargs):
        ran.append(args)
        return "ok", "the leg ran", 1

    monkeypatch.setattr(replay, "plan_resume", plan_then_stop)
    monkeypatch.setattr(run_mod, "execute_provider", executes)
    from core.agent.loop import runbus as runbus_mod
    runbus_mod.reopen(trace)                            # a room's resume: the door follows this topic

    outcome = asyncio.run(resume_mod.resume_run(conn, trace))

    assert ran == [], "the resume executed a leg over the stop"
    assert outcome.status == "error" and "stopped while this resume was starting" in outcome.output
    (ending,) = [p for n, p in runbus_mod.backlog_of(trace) if n == "done"]
    assert ending["stopped_underneath"] is True, "the door that relays this ending must not append 'cannot resume' beside the stop"
    assert conn.execute("SELECT status FROM runs WHERE trace_id = ?",
                        (trace,)).fetchone()["status"] == cancel_mod.STATUS
    assert conn.execute("SELECT COUNT(*) FROM events WHERE trace_id = ? AND status = 'resumed'",
                        (trace,)).fetchone()[0] == 0, "a resume that did not happen was marked"


def test_a_run_that_parks_after_a_stop_settles_cancelled_with_no_card(conn):
    """T4."""
    from types import SimpleNamespace

    from core.agent.loop import hold as hold_mod
    from core.types import Context

    trace = start(conn, "t-park-after")
    cancel_mod.request(conn, trace)
    spec = SimpleNamespace(to_prompt=lambda: "what is on my calendar")
    route = SimpleNamespace(model="cloud-model", tier="standard", ns="work")

    outcome = hold_mod._pause_for_cloud_ask(
        conn, spec, route, Context(trace_id=trace, system_prompt="you are"), [], "owner",
        SqliteEventSink(conn))

    assert outcome.status == cancel_mod.STATUS, "the run parked over a stop"
    assert conn.execute("SELECT status FROM runs WHERE trace_id = ?",
                        (trace,)).fetchone()["status"] == cancel_mod.STATUS
    assert conn.execute("SELECT COUNT(*) FROM approvals WHERE trace_id = ? "
                        "AND decided_at IS NULL", (trace,)).fetchone()[0] == 0
    assert trace not in _pending_traces(conn)
    card = conn.execute("SELECT decision, decided_by, decided_via, decided_reason FROM approvals "
                        "WHERE trace_id = ?", (trace,)).fetchall()
    assert card, "the ask filed no card to settle"
    for row in card:
        assert (row["decision"], row["decided_by"], row["decided_via"]) == (
            "denied", "owner", cancel_mod.CARD_VIA), "the stop's word was taken by the withdraw"
        assert row["decided_reason"] == cancel_mod.stopped_while_waiting()


def test_a_parked_run_can_be_stopped_and_a_terminal_one_still_cannot(conn):
    """T6."""
    from core.sessions import store as sessions_mod

    session = sessions_mod.create(conn, title="kept")
    card = _parked_on_a_card(conn, "t-stop-parked", session=session)
    start(conn, "t-stop-spec")
    SqliteEventSink(conn).finish_run("t-stop-spec", "needs_spec", now_ms(), "Here is what...")

    for trace in ("t-stop-parked", "t-stop-spec"):
        assert cancel_mod.request(conn, trace)["already"] is False
        assert conn.execute("SELECT status FROM runs WHERE trace_id = ?",
                            (trace,)).fetchone()["status"] == cancel_mod.STATUS
    assert conn.execute("SELECT decided_via FROM approvals WHERE id = ?",
                        (card,)).fetchone()["decided_via"] == cancel_mod.CARD_VIA
    bubble = conn.execute("SELECT status, content FROM messages WHERE trace_id = ?",
                          ("t-stop-parked",)).fetchone()
    assert bubble["status"] == cancel_mod.STATUS and "Stopped" in bubble["content"]

    start(conn, "t-stop-refused", status="refused", ended=now_ms())
    with pytest.raises(cancel_mod.CancelRefused) as caught:
        cancel_mod.request(conn, "t-stop-refused")
    assert "(refused)" in str(caught.value)
    with pytest.raises(cancel_mod.CancelRefused):
        cancel_mod.request(conn, "t-stop-parked")          # stopped is over too


def test_the_endpoint_stops_a_parked_run(db):
    """T6, at the door: POST /runs/{id}/cancel on a parked run is a 200 with the same shape."""
    client = TestClient(create_app(db))
    conn = migrations.connect(db)
    try:
        _parked_on_a_card(conn, "t-api-parked")
    finally:
        conn.close()

    reply = client.post("/api/v1/runs/t-api-parked/cancel",
                        headers={"Authorization": f"Bearer {TOKEN}"})

    assert reply.status_code == 200
    assert set(reply.json()) == {"trace_id", "requested_ms", "already"}


def test_bookkeeping_for_a_turn_whose_conversation_was_deleted_is_quiet(conn, monkeypatch):
    """T7. The turn ends after its conversation is gone."""
    import concurrent.futures

    from core import chat as chat_mod
    from core.agent.loop.outcome import RunOutcome
    from core.sessions import store as sessions_mod

    captured: dict = {}

    def launch(_db_path, request, **kwargs):
        captured.update(kwargs, trace_id=request.trace_id)
        future: concurrent.futures.Future = concurrent.futures.Future()
        future.set_result(None)
        return future

    monkeypatch.setattr(chat_mod.runbus_mod, "launch", launch)
    session = sessions_mod.create(conn, title="gone soon")
    chat_mod.turn(conn, ":memory:", session, "say something", picked={},
                  source="chat", kind="chat", label="chat")
    sessions_mod.delete(conn, session.id)

    frame = captured["finish"](conn, RunOutcome(captured["trace_id"], "cancelled",
                                                "stopped by you"))

    assert frame == {}
    assert conn.execute("SELECT COUNT(*) FROM messages WHERE session_id = ?",
                        (session.id,)).fetchone()[0] == 0


def test_the_owner_can_still_resume_a_run_the_owner_cancelled(conn, monkeypatch):
    """T8."""
    from core.agent.loop import replay, resume as resume_mod, run as run_mod

    trace = start(conn, "t-resume-cancelled")
    replay.checkpoint(conn, trace, "messages", [{"role": "user", "content": "go"}])
    cancel_mod.request(conn, trace)
    SqliteEventSink(conn).finish_run(trace, cancel_mod.STATUS, now_ms(), "stopped by you")

    ran: list = []

    async def executes(*args, **kwargs):
        ran.append(args)
        return "ok", "carried on", 1

    monkeypatch.setattr(run_mod, "execute_provider", executes)

    outcome = asyncio.run(resume_mod.resume_run(conn, trace))

    assert len(ran) == 1 and outcome.status == "ok"
    row = conn.execute("SELECT status, cancel_requested_ms, resumed_count FROM runs "
                       "WHERE trace_id = ?", (trace,)).fetchone()
    assert (row["status"], row["cancel_requested_ms"], row["resumed_count"]) == ("ok", None, 1)


def test_a_call_that_fails_while_a_stop_waits_ends_the_run_cancelled(conn):
    """The stop lands during a call that then fails."""
    from core.inference.model import ModelUnavailable

    trace = start(conn, "t-fail-after-stop")

    class FailsAfterTheStop:
        def chat(self, *args, **kwargs):
            cancel_mod.request(conn, trace)             # pressed while this call was out
            raise ModelUnavailable("upstream 502", status=502, human="did not answer (502)")

    adapter = _adapter(conn, FailsAfterTheStop())
    asyncio.run(_drive(adapter, trace))

    assert adapter.last_status == cancel_mod.STATUS, (
        f"a stopped run whose last call failed settled {adapter.last_status!r}")
    assert adapter.compactions == []


def test_a_stop_pressed_while_the_summary_is_being_written_ends_the_run_cancelled(conn, monkeypatch):
    """A compaction pass that was already under way when the stop landed does not make the run `ok`."""
    from core.inference.model import ChatResult
    from tests.agent.test_loop import _over_the_window
    from tests.doubles import asks_for_a_checkpoint

    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: 8192)
    trace = start(conn, "t-stop-in-a-pass")
    asked: list[bool] = []

    class StoppedWhileSummarising:
        provider = "ollama"

        def chat(self, messages, *, model, **kwargs):
            asked.append(asks_for_a_checkpoint(messages))
            if asked[-1]:
                cancel_mod.request(conn, trace)                  # pressed while the summary was out
            return ChatResult(text="Established: A, B and C.", model=model, provider="ollama", tokens_in=600, tokens_out=30)

    adapter = _adapter(conn, StoppedWhileSummarising())
    adapter.messages = _over_the_window()
    asyncio.run(_drive(adapter, trace))

    assert adapter.last_status == cancel_mod.STATUS, f"a stopped run settled {adapter.last_status!r}"
    assert asked.count(True) == 1, f"the pass asked for more than one summary: {asked}"


def test_an_approval_tapped_before_the_stop_does_not_carry_the_run_past_it(conn, monkeypatch):
    """Approve, then stop, before the resume reads its plan."""
    from core.agent.loop import replay, resume as resume_mod, run as run_mod

    card = _parked_on_a_card(conn, "t-approved-then-stopped")
    conn.execute("UPDATE approvals SET decided_at = ?, decision = 'approved', "
                 "decided_by = 'owner' WHERE id = ?", (now_ms(), card))
    conn.commit()
    assert replay.plan_resume(conn, "t-approved-then-stopped").resumable

    cancel_mod.request(conn, "t-approved-then-stopped")
    ran: list = []

    async def executes(*args, **kwargs):
        ran.append(args)
        return "ok", "the call ran", 1

    monkeypatch.setattr(run_mod, "execute_provider", executes)

    assert not replay.plan_resume(conn, "t-approved-then-stopped").resumable
    outcome = asyncio.run(resume_mod.resume_run(conn, "t-approved-then-stopped"))
    assert ran == [] and outcome.status == "error"
    assert conn.execute("SELECT decision FROM approvals WHERE id = ?",
                        (card,)).fetchone()["decision"] == "approved", (
        "the stop rewrote a decision a human made")


def test_a_stop_after_the_resume_claimed_the_run_comes_before_the_approved_call(
        conn, monkeypatch):
    """The resumed leg's first act is the approved call, and a stop that landed after the claim is still in time."""
    from core.agent import turn as loop_mod

    trace = start(conn, "t-approved-call")
    executed: list = []
    monkeypatch.setattr(loop_mod.loopgate, "guard_refuses_the_resume", lambda *a, **k: None)
    monkeypatch.setattr(loop_mod.tools_mod, "perform",
                        lambda *a, **k: executed.append(a) or ToolResult("ran"))
    calls: list = []
    adapter = _adapter(conn, _tool_calling_model(calls))
    adapter.approved_call = {"span_id": "span-held", "tool": "memory_read",
                             "arguments": {"path": "x.md"}}
    cancel_mod.request(conn, trace)

    asyncio.run(_drive(adapter, trace))

    assert executed == [], "the approved call ran after the stop"
    assert calls == [] and adapter.last_status == cancel_mod.STATUS


def _stop_over_http(db, trace, monkeypatch, *, agent):
    """POST the stop with the agent configured and answering as `agent` says (None for silent)."""
    from core.clients import cell as cell_client
    from core.jobs.scheduler import ready as ready_mod

    monkeypatch.setenv(cell_client.CELL_URL_ENV, "http://agent:8081")
    monkeypatch.setattr(ready_mod, "_answer", lambda url, headers=None, timeout=None: agent)
    reply = TestClient(create_app(db)).post(f"/api/v1/runs/{trace}/cancel", headers={"Authorization": f"Bearer {TOKEN}"})
    assert reply.status_code == 200
    return reply.json()


def test_a_stop_the_agent_cannot_hear_says_what_will_happen(db, conn, monkeypatch):
    """The stop is a row the agent reads at its next boundary."""
    trace = start(conn, "t-agent-down")
    body = _stop_over_http(db, trace, monkeypatch, agent=None)
    assert body["says"] == cancel_mod.STOPPED_WITH_THE_AGENT_AWAY and "not answering" in body["says"] and "back" in body["says"]
    assert cancel_mod.requested(conn, trace), "the stop was recorded all the same"


def test_a_stop_asks_the_silent_agent_for_one_probe_and_no_longer(db, conn, monkeypatch):
    """What `_the_agent_is_away` says of its own cost: the stop waits the health probe's patience for an agent that does not answer, and only for a run that is going."""
    from core.jobs.scheduler import ready as ready_mod

    asked: list[float | None] = []
    trace = start(conn, "t-agent-probe")
    monkeypatch.setattr(ready_mod, "_answer", lambda url, headers=None, timeout=None: asked.append(timeout))
    from core.clients import cell as cell_client

    monkeypatch.setenv(cell_client.CELL_URL_ENV, "http://agent:8081")
    assert TestClient(create_app(db)).post(f"/api/v1/runs/{trace}/cancel", headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 200
    assert asked == [runs_routes.STOP_PROBE_S]


def test_a_stop_is_answered_at_once_however_long_the_agent_takes_to_say_it_is_there(db, conn, monkeypatch):
    """Click to acknowledged: the stop is a row, recorded before the agent is asked anything, and the agent's health is
    asked with `STOP_PROBE_S` of patience, so a busy agent never holds the answer. What is held is that order and that
    patience, not a wall-clock time a loaded runner can miss."""
    from core.jobs.scheduler import ready as ready_mod

    trace = start(conn, "t-agent-slow")
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    seen: list[tuple[float | None, bool]] = []

    def slow_agent(url, headers=None, timeout=None):       # the request's own thread: a connection of its own
        other = migrations.connect(path)
        try:
            seen.append((timeout, cancel_mod.requested(other, trace)))
        finally:
            other.close()

    monkeypatch.setattr(ready_mod, "_answer", slow_agent)
    from core.clients import cell as cell_client

    monkeypatch.setenv(cell_client.CELL_URL_ENV, "http://agent:8081")
    client = TestClient(create_app(db))
    assert client.post(f"/api/v1/runs/{trace}/cancel", headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 200
    assert seen == [(runs_routes.STOP_PROBE_S, True)], "asked once, with the short patience, after the stop was recorded"


def test_a_stop_says_nothing_extra_while_the_agent_answers(db, conn, monkeypatch):
    trace = start(conn, "t-agent-up")
    assert set(_stop_over_http(db, trace, monkeypatch, agent={"status": "ok"})) == {"trace_id", "requested_ms", "already"}


def test_a_run_parked_on_a_card_ends_here_so_the_agent_being_away_changes_nothing(db, conn, monkeypatch):
    _parked_on_a_card(conn, "t-parked-agent-down")
    assert set(_stop_over_http(db, "t-parked-agent-down", monkeypatch, agent=None)) == {"trace_id", "requested_ms", "already"}

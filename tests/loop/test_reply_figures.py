"""A finished reply's figures are kept once, beside its run, with the model that wrote it (`core.agent.loop.replyfigures`)."""

from __future__ import annotations

import json

import pytest

from core import chat as chat_mod
from core.agent.loop import replay as replay_mod
from core.agent.loop import replyfigures
from core.db.events import SqliteEventSink
from core.runs import replycheck
from core.sessions import store as sessions_mod
from core.types import Caps, Event, now_ms
from tests.doubles import ReplayClient, fresh_db, use_scripted_model
from tests.loop.test_resume_second_pause import TRACE, _resume, conn, paused  # noqa: F401

REPLY = "Sure! The ferry leaves at 9:40 and you can board now. Would you like me to book it?"
PICKED = {"allow_cloud": True}


def _figures(conn, trace: str) -> list[dict]:
    return [json.loads(r[0]) for r in conn.execute("SELECT payload FROM checkpoints WHERE trace_id = ? AND kind = ?", (trace, replycheck.KIND))]


def _turn(tmp_path, monkeypatch, reply: str):
    db = tmp_path / "openassist.db"
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(db))
    conn = fresh_db(db)
    use_scripted_model(monkeypatch, lambda: ReplayClient([{"text": reply}]))
    session = sessions_mod.create(conn, title="ferries")
    turn = chat_mod.turn(conn, db, session, "When does the ferry leave?", picked=PICKED, source="chat", kind="chat", label="chat")
    return conn, session, turn, turn.future.result(timeout=30)


def test_a_normal_turn_keeps_its_replys_figures_once_with_the_model_and_no_text(tmp_path, monkeypatch, threads_end_with_the_test):
    conn, _session, turn, outcome = _turn(tmp_path, monkeypatch, REPLY)

    assert outcome.status == "ok"
    provider, model = conn.execute("SELECT provider, model FROM events WHERE trace_id = ? AND kind = 'model_call' ORDER BY id DESC", (turn.trace_id,)).fetchone()
    assert model, "the control: the call names a model"
    assert _figures(conn, turn.trace_id) == [{
        "rules": replycheck.RULES, "provider": provider, "model": model,
        "words": 18, "opening": "acknowledgement", "ends_in_offer": True, "question_marks": 1, "cut_off": False}]


def test_a_check_that_breaks_costs_the_figures_and_never_the_answer(tmp_path, monkeypatch, threads_end_with_the_test, caplog):
    def broken(*_a, **_k):
        raise RuntimeError(REPLY)

    monkeypatch.setattr(replycheck, "check", broken)
    conn, session, turn, outcome = _turn(tmp_path, monkeypatch, REPLY)

    assert outcome.status == "ok" and _figures(conn, turn.trace_id) == []
    row = conn.execute("SELECT content FROM messages WHERE session_id = ? AND role = 'assistant'", (session.id,)).fetchone()
    assert row["content"] == REPLY
    assert "RuntimeError" in caplog.text and "ferry" not in caplog.text, "the log names the fault and not the reply"


def _run(conn, trace: str, *, call: str = "ok", **columns) -> str:
    SqliteEventSink(conn).start_run(trace, "a task", "work", "", "provider:acme", Caps(), now_ms(), raw_prompt="When does it leave?", source="chat")
    columns = {"conversation_id": sessions_mod.create(conn, title="t").id, **columns}
    for name, value in columns.items():
        conn.execute(f"UPDATE runs SET {name} = ? WHERE trace_id = ?", (value, trace))
    conn.commit()
    SqliteEventSink(conn).emit(Event(trace_id=trace, span_id=f"{trace}-1", kind="model_call", provider="acme", model="small", status=call))
    return trace


@pytest.mark.parametrize("status", ["cancelled", "error", "refused", "needs_approval", "thinking_only", "budget_exceeded"])
def test_an_ending_that_is_not_a_finished_reply_is_not_measured(conn, status):  # noqa: F811
    trace = _run(conn, "t-ended")
    replyfigures.record(conn, trace, status, REPLY)
    assert _figures(conn, trace) == []


def test_only_a_reply_in_a_conversation_is_measured(conn):  # noqa: F811
    parent = _run(conn, "t-parent")
    for trace, columns in (("t-job", {"job": "digest"}), ("t-task", {"parent_trace_id": parent}), ("t-shot", {"conversation_id": None})):
        replyfigures.record(conn, _run(conn, trace, **columns), "ok", REPLY)
        assert _figures(conn, trace) == [], trace
    replyfigures.record(conn, parent, "ok", REPLY)
    assert len(_figures(conn, parent)) == 1, "the control"


def test_a_reply_whose_last_call_hit_the_length_limit_is_kept_as_cut_off(conn):  # noqa: F811
    trace = _run(conn, "t-cut", call="truncated")
    replyfigures.record(conn, trace, "ok", REPLY)
    (kept,) = _figures(conn, trace)
    assert kept["cut_off"] is True and kept["ends_in_offer"] is None and kept["model"] == "small"


def test_a_reply_finished_after_an_approval_is_measured_once(conn, paused, monkeypatch):  # noqa: F811
    conn.execute("UPDATE runs SET conversation_id = ? WHERE trace_id = ?", (sessions_mod.create(conn, title="t").id, TRACE))
    conn.commit()

    async def leg(task, route, ctx, sink, **kwargs):
        return "ok", REPLY, 1

    outcome, _told = _resume(conn, monkeypatch, leg)

    assert outcome.status == "ok"
    assert [f["words"] for f in _figures(conn, TRACE)] == [18]
    assert replay_mod.plan_resume(conn, TRACE).kind == "none"

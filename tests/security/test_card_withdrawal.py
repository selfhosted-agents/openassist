"""A card must not outlive the question it belongs to: a later message, or the run's end."""

from __future__ import annotations

import pytest

from core.db.events import SqliteEventSink
from core.security import supersede as supersede_mod
from core.sessions import store as sessions_mod
from core.types import Caps, now_ms
from tests.doubles import fresh_db


@pytest.fixture()
def conn(tmp_path):
    c = fresh_db(tmp_path / "t.db")
    return c


def _card(conn, trace, span="s1"):
    cur = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "input_digest) VALUES (?, ?, 'work', 'WebFetch', 'r', 'x', ?, 'd')",
        (trace, span, now_ms()))
    conn.commit()
    return cur.lastrowid


def _run(conn, trace, status):
    sink = SqliteEventSink(conn)
    sink.start_run(trace, "a task", "work", "cheap", "claude_code", Caps(), now_ms())
    sink.finish_run(trace, status, now_ms(), "out")


def _row(conn, card):
    return conn.execute("SELECT * FROM approvals WHERE id = ?", (card,)).fetchone()


def test_a_message_on_a_held_conversation_withdraws_its_cards_and_settles_the_run(conn):
    session = sessions_mod.create(conn, title="c")
    sessions_mod.append(conn, session.id, "user", "fetch it")
    _run(conn, "held", "needs_approval")
    sessions_mod.append(conn, session.id, "assistant", "Paused: approve it.",
                        trace_id="held", status="needs_approval")
    card = _card(conn, "held")
    later = sessions_mod.append(conn, session.id, "user", "never mind")

    assert supersede_mod.supersede_held_runs(conn, session.id, later.id) == ["held"]

    row = _row(conn, card)
    assert row["decided_via"] == "withdrawn" and row["decision"] == "expired"
    assert row["decided_mac"] is None and str(later.id) in row["decided_reason"]
    assert conn.execute("SELECT status FROM runs WHERE trace_id = 'held'"
                        ).fetchone()["status"] == "superseded"
    bubble = conn.execute("SELECT content, status FROM messages WHERE trace_id = 'held'"
                          ).fetchone()
    assert "superseded by your next message" in bubble["content"].lower()
    assert bubble["status"] == "superseded"


def test_the_call_a_withdrawn_card_held_is_told_it_never_ran_and_why(conn):
    """The next message closed the card, the replay told the held call "the run ended before this step", and the agent said its commands "kept failing… timing out"."""
    from core.security.approval_decide import NOT_RUN_WHEN
    from core.sessions import blocks as blocks_mod

    session = sessions_mod.create(conn, title="c")
    asked = sessions_mod.append(conn, session.id, "user", "unpack it")
    _run(conn, "held", "needs_approval")
    conn.execute("UPDATE runs SET conversation_id = ?, anchor_message_id = ? WHERE trace_id = 'held'", (session.id, asked.id))
    keeper = blocks_mod.Keeper(conn, session.id, "held", asked.id)
    keeper.add({"role": "user", "content": "unpack it"})
    keeper.add({"role": "assistant", "content": "", "tool_calls": [
        {"id": "s1", "type": "function", "function": {"name": "bash", "arguments": '{"command": "tar xzf sources/x.tar.gz"}'}}]})
    sessions_mod.append(conn, session.id, "assistant", "Paused: approve it.", trace_id="held", status="needs_approval")
    _card(conn, "held")
    later = sessions_mod.append(conn, session.id, "user", "what stopped you?")

    assert supersede_mod.supersede_held_runs(conn, session.id, later.id) == ["held"]

    told = [m["content"] for m in sessions_mod.history_without(conn, session.id, later.id) if m.get("tool_call_id") == "s1"]
    assert NOT_RUN_WHEN["superseded"] == "Not run: the person you work for sent a new message before deciding. Nothing ran."
    assert told == [NOT_RUN_WHEN["superseded"] + " It had asked for a yes because: x"], "the model is told the card's own reason, not left to guess one"

@pytest.mark.parametrize("said", [
    "Waiting on your approval of the plan. Nothing has run.",
    "Here is what I understood. Send it, change it, or say what is wrong.",
])
def test_a_message_on_a_held_plan_or_preview_supersedes_it(conn, said):
    """A run held at `needs_spec` (plan mode, or the spec preview) is parked on a card too."""
    session = sessions_mod.create(conn, title="c")
    sessions_mod.append(conn, session.id, "user", "plan it")
    _run(conn, "held", "needs_spec")
    sessions_mod.append(conn, session.id, "assistant", said, trace_id="held",
                        status="needs_spec")
    card = _card(conn, "held")
    later = sessions_mod.append(conn, session.id, "user", "yes, go")

    assert supersede_mod.supersede_held_runs(conn, session.id, later.id) == ["held"]

    row = _row(conn, card)
    assert row["decided_via"] == "withdrawn" and row["decision"] == "expired"
    assert conn.execute("SELECT status FROM runs WHERE trace_id = 'held'"
                        ).fetchone()["status"] == "superseded"
    bubble = conn.execute("SELECT content, status FROM messages WHERE trace_id = 'held'"
                          ).fetchone()
    assert bubble["status"] == "superseded"
    assert "superseded by your next message" in bubble["content"].lower()


def test_a_conversation_with_nothing_held_is_left_alone(conn):
    session = sessions_mod.create(conn, title="c")
    sessions_mod.append(conn, session.id, "assistant", "done", trace_id="t", status="ok")
    assert supersede_mod.supersede_held_runs(conn, session.id, 1) == []


def test_another_conversations_held_run_is_not_touched(conn):
    mine, other = sessions_mod.create(conn, title="a"), sessions_mod.create(conn, title="b")
    _run(conn, "theirs", "needs_approval")
    sessions_mod.append(conn, other.id, "assistant", "Paused", trace_id="theirs",
                        status="needs_approval")
    card = _card(conn, "theirs")
    assert supersede_mod.supersede_held_runs(conn, mine.id, 1) == []
    assert _row(conn, card)["decided_at"] is None


@pytest.mark.parametrize("status", ["ok", "error:budget_exceeded", "refused", "failed"])
def test_a_run_that_ends_withdraws_its_own_cards(conn, status):
    _run(conn, "t", "running")
    card = _card(conn, "t")
    SqliteEventSink(conn).finish_run("t", status, now_ms(), "out")
    row = _row(conn, card)
    assert row["decided_via"] == "withdrawn" and row["decision"] == "expired"
    assert row["decided_mac"] is None


def test_a_challenged_calls_card_says_so_when_the_run_ends(conn):
    _run(conn, "t", "running")
    conn.execute("INSERT INTO events (trace_id, span_id, kind, status, outcome, ts) "
                 "VALUES ('t', 's1', 'tool_call', 'challenged', 'sent_back', ?)", (now_ms(),))
    card = _card(conn, "t")
    SqliteEventSink(conn).finish_run("t", "ok", now_ms(), "out")
    assert "challenged" in _row(conn, card)["decided_reason"]


def test_a_run_that_parks_keeps_its_card(conn):
    _run(conn, "t", "running")
    card = _card(conn, "t")
    SqliteEventSink(conn).finish_run("t", "needs_approval", now_ms(), "paused")
    assert _row(conn, card)["decided_at"] is None


def test_the_chat_turn_itself_supersedes_the_held_run_before_it_launches(conn, monkeypatch):
    """The wiring: `chat.turn` is the one door both faces send a message through."""
    from concurrent.futures import Future

    from core import chat as chat_mod

    monkeypatch.setattr(chat_mod.cell_client, "configured", lambda: False)
    monkeypatch.setattr(chat_mod.runbus_mod, "launch", lambda *a, **k: Future())
    session = sessions_mod.create(conn, title="c")
    _run(conn, "held", "needs_approval")
    sessions_mod.append(conn, session.id, "assistant", "Paused", trace_id="held",
                        status="needs_approval")
    card = _card(conn, "held")
    chat_mod.turn(conn, None, session, "a follow-up", picked={},
                  source="chat", kind="chat", label="chat")
    assert _row(conn, card)["decided_via"] == "withdrawn"
    bubble = conn.execute("SELECT content, status FROM messages WHERE trace_id = 'held'"
                          ).fetchone()
    assert bubble["status"] == "superseded"
    assert "superseded by your next message" in bubble["content"].lower()

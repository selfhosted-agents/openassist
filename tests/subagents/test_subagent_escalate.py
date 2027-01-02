"""`should_escalate` — the exclusion chain deciding whether a stuck `light` subagent earns one automatic re-run
on `chat`."""

from __future__ import annotations

import pytest

from core.db.events import SqliteEventSink
from core.config import routing as dial_mod
from core.agent.subagents.escalate import should_escalate
from core.outcome import of as outcome_of
from core.types import Caps, new_id, now_ms


def _run(conn, trace_id: str, *, effort: str = "light", status: str = "error") -> str:
    sink = SqliteEventSink(conn)
    sink.start_run(trace_id, "a task", "work", "cheap", "fake", Caps(), now_ms())
    conn.execute("UPDATE runs SET effort = ?, began_ms = ? WHERE trace_id = ?",
                 (effort, now_ms(), trace_id))
    sink.finish_run(trace_id, status, now_ms(), "an answer")
    return trace_id


def _event(conn, trace_id: str, ts: int, *, status: str = "ok", allowed: int = 1) -> None:
    conn.execute(
        "INSERT INTO events (trace_id, span_id, kind, ts, tool, allowed, status, outcome) "
        "VALUES (?, ?, 'tool_call', ?, 'Bash', ?, ?, ?)",
        (trace_id, new_id(), ts, allowed, status, outcome_of(allowed, status).value))


def _resumed_marker(conn, trace_id: str, ts: int) -> None:
    conn.execute(
        "INSERT INTO events (trace_id, span_id, kind, ts, latency_ms, status) "
        "VALUES (?, ?, 'model_call', ?, 0, 'resumed')", (trace_id, new_id(), ts))


class _FakeDial:
    """Just enough of `Dial` for this module: two named chains, nothing else resolved."""

    def __init__(self, light=(), chat=()):
        self._chains = {"background": tuple(light), "chat": tuple(chat)}

    def model_chain(self, role: str):
        return self._chains.get(role, ())


def _fix_chains(monkeypatch, *, light=(("ollama-local", "small"),),
                chat=(("openai", "gpt-4o"),)):
    monkeypatch.setattr(dial_mod, "current", lambda: _FakeDial(light, chat))


def test_no_such_run_is_not_escalated(db):
    ok, reason = should_escalate(db, "no-such-trace")
    assert (ok, reason) == (False, "no such run")


SMALL = (("ollama-local", "small"),)
CHAT = (("openai", "gpt-4o"),)


def _denied(db, trace):
    _event(db, trace, 1_000, status="denied", allowed=0)


def _constrained(db, trace):
    db.execute("UPDATE runs SET constrained = 1 WHERE trace_id = ?", (trace,))


@pytest.mark.parametrize("effort,status,light,chat,mark,expected", [
    ("standard", "error", SMALL, CHAT, None, (False, "not effort=light")),
    ("light", "ok", SMALL, CHAT, None, (False, "ended ok, not stuck")),
    # a policy deny will deny again on the bigger model: the model was never the weak link
    ("light", "error", SMALL, CHAT, _denied, (False, "denied a tool call, not weak")),
    ("light", "error", SMALL, CHAT, _constrained, (False, "denied a tool call, not weak")),
    ("light", "error", (), CHAT, None, (False, "no background model set")),
    ("light", "budget_exceeded", SMALL, (), None, (False, "no chat model set")),
    # retrying on the model that already failed is not an escalation
    ("light", "error", SMALL, SMALL, None, (False, "light already answers on the chat model")),
    # the reason is why it is stuck: it names the light model that failed, the retry names the chat one
    ("light", "budget_exceeded", SMALL, CHAT, None, (True, "ran out of budget on ollama-local/small")),
])
def test_the_exclusion_chain(db, monkeypatch, effort, status, light, chat, mark, expected):
    monkeypatch.setattr(dial_mod, "current", lambda: _FakeDial(light, chat))
    _run(db, "t", effort=effort, status=status)
    if mark:
        mark(db, "t")
    assert should_escalate(db, "t") == expected


def test_a_denial_in_an_earlier_resolved_leg_does_not_block_a_clean_final_one(db, monkeypatch):
    """The boundary is the LATEST resume marker: a denial the owner already approved past."""
    _fix_chains(monkeypatch)
    _run(db, "resumed-clean", effort="light", status="error")
    _event(db, "resumed-clean", 1_000, status="denied", allowed=0)     # the earlier leg
    _resumed_marker(db, "resumed-clean", 2_000)
    _event(db, "resumed-clean", 3_000, status="ok", allowed=1)         # this leg's own call
    ok, _reason = should_escalate(db, "resumed-clean")
    assert ok is True

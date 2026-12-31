"""Migration 169: every tool call carries one `outcome`, backfilled from `allowed` and `status` by the rule `core.outcome.of` states, written with the row, and moved with it."""

from __future__ import annotations

import itertools
import pytest

from core import outcome as mod
from core.db import migrate as migrations
from core.db.events import SqliteEventSink
from core.outcome import Outcome
from core.security import audit
from core.types import Event
from tests.doubles import fresh_db

STATUSES = (None, "ok", "error", "denied", "challenged", "needs_approval", "parked", "loaded", "skipped")
CASES = [
    # (what became of it, allowed, status, outcome)
    ("refused by the safety check", 0, "denied", Outcome.REFUSED),
    ("sent back by the reviewer, so it never ran", 0, "challenged", Outcome.SENT_BACK),
    ("refused with no status written", 0, None, Outcome.REFUSED),
    ("refused, and the status says it failed", 0, "error", Outcome.REFUSED),
    ("held on a card for the owner", 0, "needs_approval", Outcome.HELD),
    ("parked for the owner's morning", 0, "parked", Outcome.PARKED),
    ("ran", 1, "ok", Outcome.RAN),
    ("ran and failed on its own", 1, "error", Outcome.FAILED),
    ("failed before it was decided", None, "error", Outcome.FAILED),
    ("stepped over because the owner spoke", None, "skipped", Outcome.SKIPPED),
    ("a held-back tool only loaded", None, "loaded", Outcome.LOADED),
    ("no gate decision recorded", None, "ok", Outcome.RAN),
]


@pytest.mark.parametrize(("case", "allowed", "status", "expected"), CASES, ids=[c[0] for c in CASES])
def test_a_call_comes_to_one_outcome(case, allowed, status, expected):
    assert mod.of(allowed, status) is expected


def test_every_outcome_is_a_refusal_a_wait_a_performed_call_or_neither_and_never_two():
    groups = [set(mod.REFUSALS), set(mod.WAITS), set(mod.PERFORMED)]
    assert all(not a & b for a, b in itertools.combinations(groups, 2))
    assert set(Outcome) - set().union(*groups) == {Outcome.SKIPPED, Outcome.LOADED}


def test_the_sql_for_an_outcome_names_the_words_and_the_alias():
    assert mod.sql(mod.REFUSALS) == "outcome IN ('refused', 'sent_back')"
    assert mod.sql(Outcome.LOADED, "e") == "e.outcome IN ('loaded')"


def test_the_browser_holds_the_same_words():
    """`wire.ts` says the `Outcome` the trace and turn frames carry; a word added on one side and not the other fails here."""
    from pathlib import Path

    text = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "contract" / "wire.ts").read_text(encoding="utf-8")
    declared = text.split("export type CallOutcome =", 1)[1].split(";", 1)[0]
    assert {w.strip(' "\n|') for w in declared.split("|")} == {o.value for o in Outcome}


def test_a_database_from_before_the_column_is_backfilled_by_the_same_rule(tmp_path, monkeypatch):
    """Every `allowed` and `status` a row could hold goes through the migration's own SQL, and comes out as `of` says."""
    real = migrations.discover
    monkeypatch.setattr(migrations, "discover", lambda: [m for m in real() if m[0] < 169])
    conn = migrations.connect(tmp_path / "old.db")
    migrations.migrate(conn)
    assert "outcome" not in {r["name"] for r in conn.execute("PRAGMA table_info(events)")}
    combos = list(itertools.product((None, 0, 1), STATUSES))
    for n, (allowed, status) in enumerate(combos):
        conn.execute("INSERT INTO events (trace_id, span_id, ts, kind, tool, allowed, status) VALUES ('t', ?, ?, 'tool_call', 'x', ?, ?)", (f"s{n}", n, allowed, status))
    conn.execute("INSERT INTO events (trace_id, span_id, ts, kind, status) VALUES ('t', 'model', 99, 'model_call', 'error')")
    conn.commit()

    monkeypatch.setattr(migrations, "discover", real)
    assert 169 in migrations.migrate(conn)

    rows = {(r["allowed"], r["status"]): r["outcome"] for r in conn.execute("SELECT allowed, status, outcome FROM events WHERE kind = 'tool_call'")}
    assert rows == {(allowed, status): mod.of(allowed, status).value for allowed, status in combos}
    assert conn.execute("SELECT outcome FROM events WHERE kind = 'model_call'").fetchone()["outcome"] is None, "only a tool call has one"


def _tool(conn, *, span="c1", allowed=1, status="ok", **kw):
    SqliteEventSink(conn).emit(Event(trace_id="t", span_id=span, kind="tool_call", tool="mcp__gmail__send", ts=1, allowed=allowed, status=status, **kw))


@pytest.fixture
def db(tmp_path):
    conn = fresh_db(tmp_path / "o.db")
    yield conn
    conn.close()


def _outcomes(conn):
    return [r["outcome"] for r in conn.execute("SELECT outcome FROM events WHERE kind = 'tool_call' ORDER BY id")]


@pytest.mark.parametrize(("case", "allowed", "status", "expected"), CASES, ids=[c[0] for c in CASES])
def test_a_call_is_written_with_its_outcome(db, case, allowed, status, expected):
    _tool(db, allowed=allowed, status=status)
    assert _outcomes(db) == [expected.value]


def test_a_tool_call_row_is_never_written_without_one(db):
    call = Event(trace_id="t", span_id="c1", kind="tool_call", tool="x", ts=1, allowed=1, status="ok")
    assert call.outcome == "ran", "the event names its outcome when it is built"
    call.outcome = None
    with pytest.raises(ValueError, match="outcome"):
        SqliteEventSink(db).emit(call)
    assert db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0


def test_a_writer_that_names_the_outcome_keeps_it(db):
    _tool(db, allowed=1, status="ok", outcome=Outcome.HELD.value)
    assert _outcomes(db) == ["held"]


def test_a_model_call_has_no_outcome(db):
    SqliteEventSink(db).emit(Event(trace_id="t", span_id="m", kind="model_call", ts=1, provider="p", model="m"))
    assert db.execute("SELECT outcome FROM events").fetchone()["outcome"] is None


def test_the_audit_fold_moves_the_outcome_with_the_row(db):
    """A call the loop recorded as run and the gateway then says it refused, or the other way: `allowed` and `outcome` still agree."""
    _tool(db, span="held", allowed=0, status="needs_approval")
    _tool(db, span="silent", allowed=None, status="ok")
    for span, decision in (("held", "deny"), ("silent", "deny")):
        audit._apply(db, {"trace_id": "t", "span_id": span, "decision": decision, "rule": "r", "tool": "mcp__gmail__send"}, {"unmatched": 0, "allowed": 0, "denied": 0, "approvals": 0, "executed": 0})
    rows = db.execute("SELECT allowed, status, outcome FROM events WHERE kind = 'tool_call' ORDER BY id").fetchall()
    assert [(r["outcome"], mod.of(r["allowed"], r["status"]).value) for r in rows] == [("refused", "refused"), ("refused", "refused")]

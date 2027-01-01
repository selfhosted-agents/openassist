"""Migration 169: every tool call carries one `outcome`, backfilled from `allowed` and `status` by the rule `core.outcome.of` states, written with the row, and moved with it."""

from __future__ import annotations

import itertools
import pytest

from core import outcome as mod
from core.db import migrate as migrations
from core.db import events as events_db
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
    ("could not start: its room was down and nobody decided it", None, "error", Outcome.NOT_RUN),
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
    assert set(Outcome) - set().union(*groups) == {Outcome.NOT_RUN, Outcome.SKIPPED, Outcome.LOADED}
    assert set(mod.FAILURES) == {Outcome.FAILED, Outcome.NOT_RUN}, "a connector's failure count says both: one reached its tool, one never did"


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


def _tool(conn, *, span="c1", allowed=1, status="ok", tool="mcp__gmail__send", **kw):
    SqliteEventSink(conn).emit(Event(trace_id="t", span_id=span, kind="tool_call", tool=tool, ts=1, allowed=allowed, status=status, **kw))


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


def test_a_writer_that_names_the_outcome_it_derives_keeps_it(db):
    _tool(db, allowed=0, status="needs_approval", outcome=Outcome.HELD.value)
    assert _outcomes(db) == ["held"]


def test_a_writer_that_names_an_outcome_its_row_does_not_say_is_refused(db):
    """Two answers to one question is the bug this column ends: a row whose `outcome` the rule would not derive from its `allowed` and `status` is never written."""
    with pytest.raises(ValueError, match="outcome"):
        _tool(db, allowed=1, status="ok", outcome=Outcome.HELD.value)
    assert db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0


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


def test_the_sql_the_door_fills_a_bare_row_with_is_the_migrations_own():
    """`CASE_SQL` is migration 169's CASE, word for word: a row filled at boot comes out as one backfilled by the migration."""
    import re
    from pathlib import Path

    text = (Path(migrations.__file__).parent / "schema" / "169_tool_outcome.sql").read_text(encoding="utf-8")
    case = re.search(r"SET outcome = (CASE.*?END)\s*WHERE", text, re.S).group(1)
    assert " ".join(case.split()) == " ".join(mod.CASE_SQL.split())


def _bare(conn, *, span, allowed, status, kind="tool_call", tool="web_fetch"):
    """A row an older build wrote after migration 169: no `outcome`."""
    conn.execute("INSERT INTO events (trace_id, span_id, ts, kind, tool, allowed, status) VALUES ('t', ?, 1, ?, ?, ?, ?)", (span, kind, tool, allowed, status))
    conn.commit()


def test_the_boot_fills_every_bare_tool_call_as_the_rule_says_and_touches_nothing_else(db):
    combos = list(itertools.product((None, 0, 1), STATUSES))
    for n, (allowed, status) in enumerate(combos):
        _bare(db, span=f"s{n}", allowed=allowed, status=status)
    _bare(db, span="model", allowed=None, status="error", kind="model_call", tool=None)
    _tool(db, span="named", allowed=0, status="needs_approval")

    assert events_db.fill_missing_outcomes(db) == len(combos)
    rows = {(r["allowed"], r["status"]): r["outcome"] for r in db.execute("SELECT allowed, status, outcome FROM events WHERE kind = 'tool_call' AND span_id != 'named'")}
    assert rows == {(allowed, status): mod.of(allowed, status).value for allowed, status in combos}
    assert db.execute("SELECT outcome FROM events WHERE kind = 'model_call'").fetchone()["outcome"] is None
    assert db.execute("SELECT outcome FROM events WHERE span_id = 'named'").fetchone()["outcome"] == "held"
    assert events_db.fill_missing_outcomes(db) == 0, "a second boot has nothing left to fill"


def test_a_tool_call_with_no_outcome_is_still_seen_by_every_reader_that_keeps_a_run_from_passing_as_clean(db, tmp_path, monkeypatch):
    """Fail closed: a `web_fetch` row an older build left without its word taints what the run writes, the gate's outside-text check and the trace's read-outside set, exactly as a row with one does."""
    from core.agent import gate, toolbox
    from core.memory.domain import lineage
    from core.security import posture
    from core.views.reads import trace

    db.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) VALUES ('t', 'read', 'work', 'cheap', 'x', 1, 'running')")
    _bare(db, span="a", allowed=1, status="ok")
    assert db.execute("SELECT outcome FROM events").fetchone()["outcome"] is None
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    with posture.use(posture.Posture()):
        assert gate.outside_seen(db, "t")
    assert trace.read_outside(db, ["t"]) == {"t"}
    assert lineage.of_run(db, "t", lambda tool, source: toolbox.outside_content(tool)) == lineage.DERIVED


@pytest.mark.parametrize("outcome", [Outcome.REFUSED, Outcome.SENT_BACK, Outcome.HELD, Outcome.PARKED, Outcome.LOADED, Outcome.SKIPPED, Outcome.NOT_RUN])
def test_the_performed_filter_keeps_a_row_with_no_outcome_and_none_of_the_calls_that_did_not_run(db, outcome):
    """`performed` is `PERFORMED` plus the row that says nothing: a call that never reached its tool is not kept by it."""
    db.execute("INSERT INTO events (trace_id, span_id, ts, kind, tool, outcome) VALUES ('t', 'no', 1, 'tool_call', 'x', ?)", (outcome.value,))
    db.execute("INSERT INTO events (trace_id, span_id, ts, kind, tool) VALUES ('t', 'bare', 2, 'tool_call', 'x')")
    db.execute("INSERT INTO events (trace_id, span_id, ts, kind, tool, outcome) VALUES ('t', 'ran', 3, 'tool_call', 'x', 'ran')")
    kept = [r["span_id"] for r in db.execute(f"SELECT span_id FROM events WHERE {mod.performed()} ORDER BY id")]
    assert kept == ["bare", "ran"]
    left = [r["span_id"] for r in db.execute(f"SELECT span_id FROM events WHERE {mod.not_sql(Outcome.LOADED)} ORDER BY id")]
    assert "bare" in left, "a reader that leaves out the loaded calls does not lose the bare row with them"


def test_a_call_that_could_not_start_is_not_said_to_have_been_used(db):
    """A room outage (nobody decided, the status says error) never ran: the turn does not say "used X, 1 failed" of it, and a call that did run and fail still does."""
    from core.agent.loop import presenter

    _tool(db, span="ok", allowed=1, status="ok", tool="web_search")
    _tool(db, span="down", allowed=None, status="error", tool="mcp__files__list")
    _tool(db, span="bad", allowed=1, status="error", tool="web_search")
    (lines,) = presenter.did_by_trace(db, ["t"]).values()
    assert len(lines) == 1 and "×2" in lines[0] and "1 failed" in lines[0], lines

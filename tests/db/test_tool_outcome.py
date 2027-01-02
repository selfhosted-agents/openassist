"""Migration 170: every tool call carries one `outcome`, backfilled from `allowed`, `status` and the failure reason by the rule `core.outcome.of` states, written with the row, and moved with it."""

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
REASONS = (None, "not_run", "room_unavailable", "search_refused")
CASES = [
    # (what became of it, allowed, status, reason, outcome)
    ("refused by the safety check", 0, "denied", None, Outcome.REFUSED),
    ("sent back by the reviewer, so it never ran", 0, "challenged", None, Outcome.SENT_BACK),
    ("refused with no status written", 0, None, None, Outcome.REFUSED),
    ("refused, and the status says it failed", 0, "error", None, Outcome.REFUSED),
    ("refused, and it says it did nothing", 0, "error", "not_run", Outcome.REFUSED),
    ("held on a card for the owner", 0, "needs_approval", None, Outcome.HELD),
    ("parked for the owner's morning", 0, "parked", None, Outcome.PARKED),
    ("ran", 1, "ok", None, Outcome.RAN),
    ("ran and failed on its own", 1, "error", None, Outcome.FAILED),
    ("ran, failed and says why", 1, "error", "http_error", Outcome.FAILED),
    ("the tool said it did nothing", 1, "error", "not_run", Outcome.NOT_RUN),
    ("nobody decided it and the tool said it did nothing", None, "error", "not_run", Outcome.NOT_RUN),
    ("nobody decided it and it failed: it may well have run", None, "error", None, Outcome.FAILED),
    ("nobody decided it and the search engine refused: it ran", None, "error", "search_refused", Outcome.FAILED),
    ("nobody decided it and the broker failed after taking it: it may have run", None, "error", "room_unavailable", Outcome.FAILED),
    ("a reason on a call that did not fail is not a failure", 1, "ok", "not_run", Outcome.RAN),
    ("stepped over because the owner spoke", None, "skipped", "not_run", Outcome.SKIPPED),
    ("a held-back tool only loaded", None, "loaded", None, Outcome.LOADED),
    ("no gate decision recorded", None, "ok", None, Outcome.RAN),
]


@pytest.mark.parametrize(("case", "allowed", "status", "reason", "expected"), CASES, ids=[c[0] for c in CASES])
def test_a_call_comes_to_one_outcome(case, allowed, status, reason, expected):
    assert mod.of(allowed, status, reason) is expected


def test_the_one_reason_that_proves_a_call_never_ran_is_a_recorded_failure_reason():
    from core.runs.record import TOOL_FAILURES

    assert mod.NOT_RUN_REASON in TOOL_FAILURES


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


def _old_row(conn, n, allowed, status, reason, *, kind="tool_call", tool="x"):
    """A `tool_call` row as a build before the column wrote it, and its `tool_outputs` row when it failed for a reason (a row of a call that failed for none has none)."""
    cur = conn.execute("INSERT INTO events (trace_id, span_id, ts, kind, tool, allowed, status) VALUES ('t', ?, ?, ?, ?, ?, ?)", (f"s{n}", n, kind, tool, allowed, status))
    if reason is not None:
        conn.execute("INSERT INTO tool_outputs (event_id, span_id, trace_id, output, reason) VALUES (?, ?, 't', 'said', ?)", (cur.lastrowid, f"s{n}", reason))


def _filed(conn, where="kind = 'tool_call'"):
    """`(allowed, status, reason)` of every row, and the outcome it holds."""
    rows = conn.execute(f"SELECT e.allowed, e.status, o.reason, e.outcome FROM events e LEFT JOIN tool_outputs o ON o.trace_id = e.trace_id AND o.event_id = e.id WHERE {where}").fetchall()
    return {(r["allowed"], r["status"], r["reason"]): r["outcome"] for r in rows}


def test_a_database_from_before_the_column_is_backfilled_by_the_same_rule(tmp_path, monkeypatch):
    """Every `allowed`, `status` and failure reason a row could hold goes through the migration's own SQL, and comes out as `of` says."""
    real = migrations.discover
    monkeypatch.setattr(migrations, "discover", lambda: [m for m in real() if m[0] < 170])
    conn = migrations.connect(tmp_path / "old.db")
    migrations.migrate(conn)
    assert "outcome" not in {r["name"] for r in conn.execute("PRAGMA table_info(events)")}
    combos = list(itertools.product((None, 0, 1), STATUSES, REASONS))
    for n, (allowed, status, reason) in enumerate(combos):
        _old_row(conn, n, allowed, status, reason)
    conn.execute("INSERT INTO events (trace_id, span_id, ts, kind, status) VALUES ('t', 'model', 99, 'model_call', 'error')")
    conn.commit()

    monkeypatch.setattr(migrations, "discover", real)
    assert 170 in migrations.migrate(conn)

    assert _filed(conn) == {key: mod.of(*key).value for key in combos}
    assert conn.execute("SELECT outcome FROM events WHERE kind = 'model_call'").fetchone()["outcome"] is None, "only a tool call has one"


def _tool(conn, *, span="c1", allowed=1, status="ok", tool="mcp__gmail__send", **kw):
    if kw.get("reason") and "says" not in kw:
        kw["says"] = "it said so"
    SqliteEventSink(conn).emit(Event(trace_id="t", span_id=span, kind="tool_call", tool=tool, ts=1, allowed=allowed, status=status, **kw))


@pytest.fixture
def db(tmp_path):
    conn = fresh_db(tmp_path / "o.db")
    yield conn
    conn.close()


def _outcomes(conn):
    return [r["outcome"] for r in conn.execute("SELECT outcome FROM events WHERE kind = 'tool_call' ORDER BY id")]


@pytest.mark.parametrize(("case", "allowed", "status", "reason", "expected"), CASES, ids=[c[0] for c in CASES])
def test_a_call_is_written_with_its_outcome(db, case, allowed, status, reason, expected):
    _tool(db, allowed=allowed, status=status, reason=reason)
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


def test_a_writer_that_calls_an_errored_call_not_run_without_the_tool_saying_so_is_refused(db):
    """The outcome a row is written with is the one its reason proves: `not_run` with no `not_run` reason is a claim nothing backs."""
    with pytest.raises(ValueError, match="outcome"):
        _tool(db, allowed=None, status="error", reason="search_refused", outcome=Outcome.NOT_RUN.value)
    assert db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0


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


def _fold(conn, span, decision="allow"):
    audit._apply(conn, {"trace_id": "t", "span_id": span, "decision": decision, "rule": "r", "tool": "x"}, {"unmatched": 0, "allowed": 0, "denied": 0, "approvals": 0, "executed": 0})


def test_the_audit_fold_keeps_the_word_of_a_tool_that_said_it_did_nothing_and_of_one_that_ran_and_failed(db):
    """The fold moves `allowed` on a row and re-derives the outcome: it reads the failure reason beside them, or a memory tool's "Nothing was read." would turn into a failure and an executed search into a non-call."""
    _tool(db, span="nothing", allowed=None, status="error", tool="memory_read", reason="not_run")
    _tool(db, span="search", allowed=None, status="error", tool="web_search", reason="search_refused")
    for span in ("nothing", "search"):
        _fold(db, span)
    rows = {r["span_id"]: (r["allowed"], r["outcome"]) for r in db.execute("SELECT span_id, allowed, outcome FROM events")}
    assert rows == {"nothing": (1, "not_run"), "search": (1, "failed")}


def test_the_sql_the_door_fills_a_bare_row_with_is_the_migrations_own():
    """`CASE_SQL` is migration 170's CASE, word for word: a row filled at boot comes out as one backfilled by the migration."""
    import re
    from pathlib import Path

    text = (Path(migrations.__file__).parent / "schema" / "170_tool_outcome.sql").read_text(encoding="utf-8")
    case = re.search(r"SET outcome = (CASE.*?END)\s*WHERE", text, re.S).group(1)
    assert " ".join(case.split()) == " ".join(mod.CASE_SQL.split())


def _bare(conn, *, span, allowed, status, kind="tool_call", tool="web_fetch", reason=None):
    """A row an older build wrote after migration 170: no `outcome`, and the failure reason on its `tool_outputs` row when it has one."""
    cur = conn.execute("INSERT INTO events (trace_id, span_id, ts, kind, tool, allowed, status) VALUES ('t', ?, 1, ?, ?, ?, ?)", (span, kind, tool, allowed, status))
    if reason is not None:
        conn.execute("INSERT INTO tool_outputs (event_id, span_id, trace_id, output, reason) VALUES (?, ?, 't', 'said', ?)", (cur.lastrowid, span, reason))
    conn.commit()


def test_the_boot_fills_every_bare_tool_call_as_the_rule_says_and_touches_nothing_else(db):
    combos = list(itertools.product((None, 0, 1), STATUSES, REASONS))
    for n, (allowed, status, reason) in enumerate(combos):
        _bare(db, span=f"s{n}", allowed=allowed, status=status, reason=reason)
    _bare(db, span="model", allowed=None, status="error", kind="model_call", tool=None)
    _tool(db, span="named", allowed=0, status="needs_approval")

    assert events_db.fill_missing_outcomes(db) == len(combos)
    assert _filed(db, "kind = 'tool_call' AND e.span_id != 'named'") == {key: mod.of(*key).value for key in combos}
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


def test_a_call_that_said_it_did_nothing_is_not_said_to_have_been_used(db):
    """A memory tool that answered "Nothing was read." never reached its effect: the turn does not say "used X, 1 failed" of it. A search nobody decided that the engine refused did run, and a call that ran and failed still counts."""
    from core.agent.loop import presenter

    _tool(db, span="ok", allowed=1, status="ok", tool="web_search")
    _tool(db, span="nothing", allowed=1, status="error", tool="memory_read", reason="not_run")
    _tool(db, span="refused", allowed=None, status="error", tool="web_search", reason="search_refused")
    _tool(db, span="bad", allowed=1, status="error", tool="web_search")
    (lines,) = presenter.did_by_trace(db, ["t"]).values()
    assert len(lines) == 1 and "×3" in lines[0] and "2 failed" in lines[0], lines


def test_an_executed_call_that_nobody_decided_and_that_errored_is_a_failure_and_a_performed_call(db):
    """The row `tests/security/test_audit_ingest.py` records: an executed `web_search`, no gate decision, an error. Outside text came of it, so the taint and egress readers must see it; a memory tool that said it did nothing is the contrast."""
    _tool(db, span="search", allowed=None, status="error", tool="web_search", reason="search_refused")
    _tool(db, span="bare", allowed=None, status="error", tool="web_search")
    _tool(db, span="nothing", allowed=1, status="error", tool="memory_read", reason="not_run")
    assert _outcomes(db) == ["failed", "failed", "not_run"]
    kept = [r["span_id"] for r in db.execute(f"SELECT span_id FROM events WHERE {mod.performed()} ORDER BY id")]
    assert kept == ["search", "bare"]


def test_an_executed_search_that_errored_still_taints_what_the_run_writes(db, tmp_path, monkeypatch):
    """The lineage, the gate's outside-text check and the trace's read-outside set all ask `performed`: an error with no proof it did not run is outside text read, never the owner's own words."""
    from core.agent import gate, toolbox
    from core.memory.domain import lineage
    from core.security import posture
    from core.views.reads import trace

    db.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) VALUES ('t', 'read', 'work', 'cheap', 'x', 1, 'running')")
    _tool(db, span="a", allowed=None, status="error", tool="web_search", reason="search_refused")
    assert _outcomes(db) == ["failed"]
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    with posture.use(posture.Posture()):
        assert gate.outside_seen(db, "t")
    assert trace.read_outside(db, ["t"]) == {"t"}
    assert lineage.of_run(db, "t", lambda tool, source: toolbox.outside_content(tool)) == lineage.DERIVED

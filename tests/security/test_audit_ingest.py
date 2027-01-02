"""Folding the gateway's audit into the event log (core/security/audit.py)."""

from __future__ import annotations

import json
import sqlite3

import pytest

from core.db import migrate as migrations
from core.db.events import SqliteEventSink
from core.security.approvals import decide, pending_approvals
from core.security.audit import ingest
from core.types import Caps, Event, now_ms
from tests.doubles import fresh_db


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    (tmp_path / "audit").mkdir()
    conn = fresh_db(tmp_path / "j.db")
    sink = SqliteEventSink(conn)
    sink.start_run("t1", "do a thing", "work", "cheap", "claude_code", Caps(), now_ms())
    for span, tool in [("toolu_a", "Read"), ("toolu_b", "WebFetch"), ("toolu_c", "Write")]:
        sink.emit(Event(trace_id="t1", span_id=span, parent_id="turn-1", kind="tool_call",
                        tool=tool, ns="work", allowed=None))
    return conn, tmp_path / "audit"


def write_audit(directory, *records) -> None:
    path = directory / "gateway-20260806.jsonl"
    with path.open("a") as handle:
        for record in records:
            handle.write(json.dumps(record) + "\n")


def line(span, decision, rule, ns="work", tool="Read") -> dict:
    return {
        "ts_ms": now_ms(), "trace_id": "t1", "span_id": span, "ns": ns, "tool": tool,
        "tool_use_id": span, "decision": decision, "rule": rule, "reason": f"{rule} fired",
    }


def allowed_of(conn, span):
    row = conn.execute("SELECT allowed, status FROM events WHERE span_id = ?", (span,)).fetchone()
    return tuple(row) if row is not None else None


def test_a_tool_call_starts_unpoliced_and_says_so(db):
    """Null is the honest default. a row that claims `allowed = 1` when no gateway ever saw it is a lie the dashboard would repeat."""
    conn, _ = db
    assert allowed_of(conn, "toolu_a") == (None, "ok")


def test_decisions_land_on_the_spans_they_belong_to(db):
    conn, directory = db
    write_audit(directory,
                line("toolu_a", "allow", "allowed"),
                line("toolu_b", "deny", "may-not-leave-box", tool="WebFetch"),
                line("toolu_c", "need_approval", "irreversible-needs-approval", tool="Write"))
    summary = ingest(conn)

    assert summary["allowed"] == 1 and summary["denied"] == 1 and summary["approvals"] == 1
    assert allowed_of(conn, "toolu_a") == (1, "ok")
    assert allowed_of(conn, "toolu_b") == (0, "denied")
    assert allowed_of(conn, "toolu_c") == (0, "needs_approval")


def test_ingest_is_incremental_and_idempotent(db):
    """It runs after every run and on every `openassist approve`."""
    conn, directory = db
    write_audit(directory, line("toolu_a", "allow", "allowed"))
    first = ingest(conn)
    second = ingest(conn)
    assert first["lines"] == 1 and second["lines"] == 0

    write_audit(directory, line("toolu_b", "deny", "tool-not-allowed", tool="WebFetch"))
    third = ingest(conn)
    assert third["lines"] == 1 and third["denied"] == 1


def test_a_torn_final_line_does_not_stop_the_ingest(db):
    """The gateway appends and syncs per decision, but a crash mid-write is still possible."""
    conn, directory = db
    write_audit(directory, line("toolu_a", "allow", "allowed"))
    with (directory / "gateway-20260806.jsonl").open("a") as handle:
        handle.write('{"ts_ms": 1, "span_id": "toolu_b", "dec')  # power cut here
    assert ingest(conn)["allowed"] == 1
    assert allowed_of(conn, "toolu_a") == (1, "ok")


def test_a_decision_with_no_matching_span_is_counted_not_swallowed(db):
    """A gateway decision the event log knows nothing about means the two views of the run disagree."""
    conn, directory = db
    write_audit(directory, line("toolu_ghost", "allow", "allowed"))
    assert ingest(conn)["unmatched"] == 1


def test_an_approval_is_queued_once_and_is_decidable_once(db):
    conn, directory = db
    write_audit(directory, line("toolu_c", "need_approval", "irreversible-needs-approval", tool="Write"))
    ingest(conn)
    ingest(conn)  # a second look must not queue a duplicate

    waiting = pending_approvals(conn)
    assert len(waiting) == 1
    assert waiting[0]["tool"] == "Write" and waiting[0]["rule"].startswith("irreversible")

    assert decide(conn, waiting[0]["id"], "approved", by="test:owner") is True
    assert decide(conn, waiting[0]["id"], "denied", by="test:owner") is False, \
        "a decided approval is final"
    assert pending_approvals(conn) == []


def test_a_nonsense_decision_is_rejected_rather_than_recorded(db):
    conn, _ = db
    with pytest.raises(ValueError):
        decide(conn, 1, "maybe", by="test:owner")


def test_a_decision_with_no_subject_is_refused(db):
    """This has already gone wrong once: `by` used to default to "owner", so every caller that omitted it."""
    conn, _ = db
    for missing in ("", "   "):
        with pytest.raises(ValueError, match="WHO decided"):
            decide(conn, 1, "approved", by=missing)
    with pytest.raises(TypeError):
        decide(conn, 1, "approved")  # keyword-only, and no default to fall back on


def test_one_runs_ingest_does_not_eat_another_runs_decisions(db, monkeypatch):
    """Two chat turns overlap; the first to finish folds in the shared log."""
    conn, directory = db
    sink = SqliteEventSink(conn)
    sink.start_run("t2", "the other turn", "personal", "cheap", "claude_code", Caps(), now_ms())
    sink.emit(Event(trace_id="t2", span_id="toolu_x", parent_id="turn-1", kind="tool_call",
                    tool="Write", ns="personal", allowed=None))

    other = line("toolu_x", "need_approval", "irreversible-needs-approval",
                 ns="personal", tool="Write")
    other["trace_id"] = "t2"
    write_audit(directory, line("toolu_a", "allow", "allowed"), other)

    # Through the product's own call site, not `ingest` directly: the filter that caused
    # this lived in the argument that site passed.
    monkeypatch.setattr("core.security.critic.review_pending", lambda conn, **kw: [])
    from core.agent.loop import run as run_mod

    run_mod.ingest_quietly(conn)

    assert allowed_of(conn, "toolu_a") == (1, "ok")
    assert allowed_of(conn, "toolu_x") == (0, "needs_approval"), \
        "the other run's decision was read and thrown away"
    assert [a["span_id"] for a in pending_approvals(conn)] == ["toolu_x"], \
        "a pause with no approval row is a run waiting on a tap that can never come"


def test_the_ingest_cannot_be_asked_for_one_runs_lines():
    """The contract half of the same defect, and the half that actually holds the line."""
    import inspect

    from core.security import audit as audit_mod

    params = set(inspect.signature(audit_mod.ingest).parameters) - {"conn"}
    assert params == set(), f"ingest grew a filter: {params}"


def test_a_second_pass_still_has_nothing_left_to_do(db, monkeypatch):
    """The other half of the same fix: applying every line must not re-apply any."""
    conn, directory = db
    monkeypatch.setattr("core.security.critic.review_pending", lambda conn, **kw: [])
    write_audit(directory,
                line("toolu_a", "allow", "allowed"),
                line("toolu_c", "need_approval", "irreversible-needs-approval", tool="Write"))
    from core.agent.loop import run as run_mod

    run_mod.ingest_quietly(conn)
    run_mod.ingest_quietly(conn)

    assert ingest(conn)["lines"] == 0
    assert len(pending_approvals(conn)) == 1


def test_a_missing_audit_dir_is_empty_not_an_error(tmp_path, monkeypatch):
    """The gateway may simply not be running yet. That is a state, not a failure."""
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "nope"))
    conn = fresh_db(tmp_path / "j.db")
    assert ingest(conn)["files"] == 0


# ------------------------------------------------------- the fold commits its own work


def _memwrite_lines(directory, audit_id="w1", ns="work", path="a.md"):
    """One `safe_write` pair — intent then commit — as the primitive appends them."""
    target = directory / "memwrite-2026-08-16.jsonl"
    intent = {"phase": "intent", "audit_id": audit_id, "ts_ms": now_ms(), "ns": ns,
              "path": path, "sha256_before": "x", "sha256_after": "y",
              "bytes_before": 10, "bytes_after": 12, "frontmatter_keys_changed": ["tags"],
              "trace_id": "t1", "actor": "job:categorise", "diff_path": "d.diff",
              "diff_sha256": "ds", "created_note": False}
    commit = dict(intent, phase="commit")
    with target.open("a") as handle:
        for record in (intent, commit):
            handle.write(json.dumps(record) + "\n")


def test_the_memory_write_fold_commits_its_own_work(db):
    """It did not, and `ingest_gateway` — its only committing caller."""
    from core.memory.adapters.writes import ingest_memory_writes

    conn, directory = db
    _memwrite_lines(directory)

    summary = ingest_memory_writes(conn)
    assert summary["commits"] == 1

    other = migrations.connect(conn.execute(
        "PRAGMA database_list").fetchone()[2])
    try:
        assert other.execute("SELECT COUNT(*) FROM memory_writes").fetchone()[0] == 1, (
            "the fold inserted a row that another connection cannot see, so it was never "
            "committed and will vanish when this one closes")
    finally:
        other.close()


def test_the_cursor_advance_is_committed_with_the_rows_it_describes(db):
    """The two must land together or the pair is worse than either alone."""
    from core.memory.adapters.writes import ingest_memory_writes

    conn, directory = db
    _memwrite_lines(directory)
    ingest_memory_writes(conn)

    other = migrations.connect(conn.execute("PRAGMA database_list").fetchone()[2])
    try:
        rows = other.execute("SELECT lines_read FROM audit_cursor").fetchone()
        assert rows is not None and int(rows[0]) == 2
    finally:
        other.close()


def test_folding_twice_still_records_one_write(db):
    """Idempotency, now that the first pass actually persists — the property the commit changes the meaning of."""
    from core.memory.adapters.writes import ingest_memory_writes

    conn, directory = db
    _memwrite_lines(directory)
    ingest_memory_writes(conn)
    second = ingest_memory_writes(conn)

    assert second["commits"] == 0
    assert conn.execute("SELECT COUNT(*) FROM memory_writes").fetchone()[0] == 1


def test_a_withdraw_that_raises_never_fails_the_fold(db, monkeypatch):
    """The withdraw is a courtesy, the fold is the guard."""
    from core.security import supersede as supersede_mod

    conn, directory = db
    write_audit(directory,
                line("toolu_a", "allow", "allowed"),
                line("toolu_c", "need_approval", "irreversible-needs-approval", tool="Write"))
    asked: list[str] = []

    def broken(conn, trace_id, **_):
        asked.append(trace_id)
        raise sqlite3.OperationalError("no such column: the withdraw's own bug")

    monkeypatch.setattr(supersede_mod, "withdraw_superseded", broken)

    summary = ingest(conn)

    assert asked == ["t1"], "the withdraw was never reached, so this proves nothing"
    assert summary["withdrawn"] == []
    assert summary["approvals"] == 1 and summary["allowed"] == 1
    assert allowed_of(conn, "toolu_a") == (1, "ok")
    assert [a["span_id"] for a in pending_approvals(conn)] == ["toolu_c"]
    # Committed, and the cursor with it: a fresh pass has nothing left to fold.
    assert ingest(conn)["lines"] == 0


# ------------------------------------------- the end-of-leg fold keeps what the loop knew


def _leg_ends(conn, monkeypatch, trace_id="t1") -> None:
    """The fold every leg ends on (`core/agent/loop/executors.execute_provider`), through its own call site, the critic left out of it."""
    monkeypatch.setattr("core.security.critic.review_pending", lambda conn, **kw: [])
    from core.agent.loop import executors as executors_mod

    executors_mod.ingest_quietly(conn, trace_id)


def _loop_row(conn, trace, span, tool, *, status, allowed, says="", reason=None) -> None:
    SqliteEventSink(conn).emit(Event(trace_id=trace, span_id=span, parent_id="turn-1",
                                     kind="tool_call", tool=tool, ns="work", allowed=allowed,
                                     status=status, says=says, reason=reason))


def _step_of(conn, trace, span, status) -> dict:
    from core.views.reads.trace import steps_of

    return next(step for step in steps_of(conn, trace)["steps"]
                if step.get("span_id") == span and step["status"] == status)


def test_a_failed_calls_error_and_reason_survive_the_end_of_leg_fold(db, monkeypatch):
    """A run with an approved web_search the engine refused."""
    conn, directory = db
    _loop_row(conn, "t1", "toolu_search", "web_search", status="error", allowed=None,
              says="the search engine refused (HTTP 403); nothing was found",
              reason="search_refused")
    write_audit(directory,
                line("toolu_search", "allow", "allowed", tool="web_search"),
                line("toolu_a", "allow", "allowed"))

    _leg_ends(conn, monkeypatch)

    assert allowed_of(conn, "toolu_search") == (1, "error"), (
        "the guard allowing a call says nothing about how it went")
    step = _step_of(conn, "t1", "toolu_search", "error")
    assert step["reason"] == "search_refused"
    assert conn.execute("SELECT outcome FROM events WHERE span_id = 'toolu_search'").fetchone()[0] == "failed", (
        "a search the engine refused did run: nothing says it did not, and a not_run row drops out of what taint and egress count")
    # THE CONTROL: a call that worked is still folded to allowed and `ok`, as before.
    assert allowed_of(conn, "toolu_a") == (1, "ok")


def test_an_approved_pauses_decision_survives_the_end_of_leg_fold(db, monkeypatch):
    """A held call, approved, run on the next leg."""
    conn, directory = db
    sink = SqliteEventSink(conn)
    for trace, verdict in (("t-approved", "approved"), ("t-refused", "denied")):
        sink.start_run(trace, "write the note", "work", "cheap", "provider:custom", Caps(),
                       now_ms())
        span = f"toolu_{verdict}"
        _loop_row(conn, trace, span, "Write", status="needs_approval", allowed=0)
        held = line(span, "need_approval", "irreversible-needs-approval", tool="Write")
        write_audit(directory, dict(held, trace_id=trace))
        _leg_ends(conn, monkeypatch, trace)                       # the first leg parks
        approval = next(a for a in pending_approvals(conn) if a["span_id"] == span)
        assert decide(conn, approval["id"], verdict, by="test:owner") is True
        if verdict == "approved":                                 # the second leg runs it
            _loop_row(conn, trace, span, "Write", status="ok", allowed=1, says="wrote it")
            write_audit(directory, dict(line(span, "allow", "approved-by-owner",
                                             tool="Write"), trace_id=trace))
        else:                                                     # "refused by you"
            _loop_row(conn, trace, span, "Write", status="denied", allowed=0,
                      says="Not run: the person you work for said no to this call.")
        _leg_ends(conn, monkeypatch, trace)
        sink.finish_run(trace, "ok", now_ms(), "done")

    pause = _step_of(conn, "t-approved", "toolu_approved", "needs_approval")
    assert pause["decision"] == "approved" and pause["decided_by"] == "test:owner"
    assert _step_of(conn, "t-approved", "toolu_approved", "ok")["says"] == "wrote it"
    # THE CONTROL: the refused pause kept its decision before this fix, and still does.
    assert _step_of(conn, "t-refused", "toolu_denied", "needs_approval")["decision"] == "denied"

    constrained = dict(conn.execute("SELECT trace_id, constrained FROM runs "
                                    "WHERE trace_id != 't1'").fetchall())
    assert constrained == {"t-approved": 0, "t-refused": 1}, (
        "an approved call is not a constraint; a refused one is")

    # A REPLAYED LOG CHANGES NOTHING: a reset cursor folds every line again, in order, and
    # the pause's `need_approval` must not sink the resumed call it is not about.
    conn.execute("DELETE FROM audit_cursor")
    conn.commit()
    ingest(conn)
    rows = conn.execute("SELECT allowed, status FROM events WHERE span_id = 'toolu_approved' "
                        "ORDER BY id").fetchall()
    assert [tuple(r) for r in rows] == [(0, "needs_approval"), (1, "ok")]


def test_a_call_the_loop_refused_before_its_card_stays_refused(db, monkeypatch):
    """The sentinel held a memory_edit_head, the memory door then refused it before any card, and the model was told "Refused ..."""
    conn, directory = db
    _loop_row(conn, "t1", "toolu_head", "memory_edit_head", status="denied", allowed=0,
              says="Refused: that file is the owner's to write. Nothing was changed.")
    write_audit(directory, line("toolu_head", "need_approval", "irreversible-needs-approval", tool="memory_edit_head"))

    _leg_ends(conn, monkeypatch)

    assert allowed_of(conn, "toolu_head") == (0, "denied")


def test_rows_with_and_without_a_principal_fold_the_same(db):
    """The gateway names who acted on each row (`principal`: `svc:console`, `job:mail`), and a row written before that field, or before authentication, carries none."""
    conn, directory = db
    named = {**line("toolu_a", "allow", "allowed"), "caller": "bearer:console",
             "principal": "svc:console"}
    old = line("toolu_b", "deny", "may-not-leave-box", tool="WebFetch")
    anonymous = {**line("toolu_c", "need_approval", "irreversible-needs-approval", tool="Write"),
                 "caller": "anon"}
    write_audit(directory, named, old, anonymous)
    summary = ingest(conn)

    assert summary["allowed"] == 1 and summary["denied"] == 1 and summary["approvals"] == 1
    assert allowed_of(conn, "toolu_a") == (1, "ok")
    assert allowed_of(conn, "toolu_b") == (0, "denied")
    # Negative control: the principal is not what decides — the same row with a different one
    # lands the same, and a row whose DECISION differs does not.
    write_audit(directory, {**line("toolu_ghost", "allow", "allowed"), "principal": "job:mail"})
    assert ingest(conn)["unmatched"] == 1

"""The panel that answers "what is happening, and what does it want from me?" """

from __future__ import annotations

import json
import logging
import sqlite3

import pytest

from core.views.surfaces import activity as activity
from core.views.surfaces.activity import feed as activity_feed
from core.agent.loop import reap as reap_mod
from core.jobs.scheduler import authored
from core.proposals import proposals as proposals_mod
from core.types import now_ms


@pytest.fixture(autouse=True)
def _a_kind_that_applies(monkeypatch):
    from tests.doubles import an_appliable_kind

    an_appliable_kind(monkeypatch)


def _proposal(db, *, title="a decision", kind="namespace-map", next_step="Ingest 3 notes"):
    return proposals_mod.propose(db, job="test", kind=kind, title=title,
                                 body="body", next_step=next_step)


def _run(db, trace_id, *, status="running", started=None, task="do the thing",
         cap_wall=None, ns="work"):
    db.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, "
        "cap_max_wall_s) VALUES (?,?,?,?,?,?,?,?)",
        (trace_id, task, ns, "cheap", "test", started or now_ms(), status, cap_wall))
    db.commit()


def _event(db, trace_id, *, ts=None):
    db.execute(
        "INSERT INTO events (trace_id, span_id, ts, kind, provider, model, tier, "
        "tokens_in, tokens_out, cache_read, cache_write, cost, "
        "ns, latency_ms, status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (trace_id, f"span-{ts}", ts or now_ms(), "model_call", "test", "m", "cheap",
         1, 1, 0, 0, 0.0, "work", 1, "ok"))
    db.commit()


def test_an_accepted_proposal_that_was_never_applied_is_visible_and_actionable(db):
    """The bug this module exists for, asserted directly."""
    created = _proposal(db, title="Onboard second-brain", next_step="Ingest 394 notes")
    proposals_mod.accept(db, created.id)

    snap = activity.snapshot(db)
    item = next(i for i in snap["items"] if i["id"] == f"proposal:{created.id}")

    assert item["state"] == "unapplied"
    assert item["next"]["label"] == "Ingest 394 notes"
    # UNPREFIXED: the browser client owns the /api/v1 base.
    assert item["next"]["endpoint"] == f"/proposals/{created.id}/apply"
    assert snap["counts"]["unapplied"] == 1
    assert snap["counts"]["needs_you"] >= 1


def test_applying_removes_it_from_the_queue(db):
    """The other half: a queue that never empties is a queue you stop reading."""
    created = _proposal(db)
    proposals_mod.accept(db, created.id)
    assert activity.counts(db)["unapplied"] == 1

    proposals_mod.mark_applied(db, created.id)

    assert activity.counts(db)["unapplied"] == 0
    assert not [i for i in activity.snapshot(db)["items"]
                if i["id"] == f"proposal:{created.id}"]


def test_a_rejected_proposal_never_asks_to_be_applied(db):
    """Rejecting is a decision too, and it decides that nothing happens."""
    created = _proposal(db)
    proposals_mod.reject(db, created.id)

    assert activity.counts(db)["unapplied"] == 0
    assert not [i for i in activity.snapshot(db)["items"]
                if i["kind"] == "proposal"]


def test_things_blocked_on_a_human_sort_above_things_merely_running(db):
    """The order is the product decision."""
    _run(db, "trace-running")
    pending = _proposal(db, title="pending decision")
    accepted = _proposal(db, title="unapplied decision")
    proposals_mod.accept(db, accepted.id)

    states = [i["state"] for i in activity.snapshot(db)["items"]]
    assert states.index("unapplied") < states.index("running")
    assert states.index("running") < states.index("proposed")
    assert pending.id != accepted.id


def test_the_order_is_stable_across_calls(db):
    """Four proposals raised in one millisecond must not reshuffle between refreshes."""
    for n in range(4):
        _proposal(db, title=f"decision {n}")
    first = [i["id"] for i in activity.snapshot(db)["items"]]
    second = [i["id"] for i in activity.snapshot(db)["items"]]
    assert first == second


def test_a_run_that_stopped_reporting_is_stalled_not_running(db):
    """`runs.status` says `running` from the moment a run starts until something writes an end."""
    old = now_ms() - 3_600_000
    _run(db, "trace-dead", started=old)
    _event(db, "trace-dead", ts=old)

    item = next(i for i in activity.snapshot(db)["items"] if i["id"] == "run:trace-dead")
    assert item["state"] == "stalled"
    # The panel no longer suggests the phantom `openassist runs reap` command —
    # the remedy is serve's startup sweep, which is not a dashboard act, and the
    # run page has no trace route, so the stalled item carries no next act at all.
    assert item["next"] is None


def test_a_run_inside_its_own_wall_clock_cap_is_never_called_stalled(db):
    """A job authorised to take half an hour has not misbehaved at minute eleven."""
    started = now_ms() - 1_200_000        # twenty minutes ago
    _run(db, "trace-slow", started=started, cap_wall=3600)
    _event(db, "trace-slow", ts=started)

    item = next(i for i in activity.snapshot(db)["items"] if i["id"] == "run:trace-slow")
    assert item["state"] == "running"


def test_a_fresh_run_with_no_events_yet_is_running(db):
    """A run that started 200ms ago has emitted nothing."""
    _run(db, "trace-new")
    item = next(i for i in activity.snapshot(db)["items"] if i["id"] == "run:trace-new")
    assert item["state"] == "running"


def test_the_reaper_closes_abandoned_runs_and_says_so_honestly(db):
    """`abandoned`, not `failed`."""
    old = now_ms() - 3_600_000
    _run(db, "trace-gone", started=old)
    _event(db, "trace-gone", ts=old)

    assert reap_mod.reap_runs(db) == ["trace-gone"]

    row = db.execute("SELECT status, ended_ts, output FROM runs WHERE trace_id = ?",
                     ("trace-gone",)).fetchone()
    assert row["status"] == "abandoned"
    assert row["ended_ts"] is not None
    assert "closed here and did not finish" in row["output"]


def _session(db, session_id="sess-1", *, ns="work"):
    # See tests/loop/test_unanswered.py::_session — `attribution` is named because the
    # column default is 'owner' and migration 068 refuses it at INSERT.
    db.execute("INSERT INTO sessions (id, ns, created_ms, updated_ms, attribution) "
               "VALUES (?,?,?,?,'unverified')",
               (session_id, ns, now_ms(), now_ms()))
    db.commit()
    return session_id


def test_the_reaper_does_not_throw_away_its_own_explanation(db):
    """`output = COALESCE(output, ?)` kept the OLD text whenever there was any."""
    old = now_ms() - 3_600_000
    _run(db, "trace-paused", started=old)
    _event(db, "trace-paused", ts=old)
    db.execute("UPDATE runs SET output = ? WHERE trace_id = ?",
               ("Paused: this needs your one-tap grant.", "trace-paused"))
    db.commit()

    assert reap_mod.reap_runs(db) == ["trace-paused"]

    output = db.execute("SELECT output FROM runs WHERE trace_id = ?",
                        ("trace-paused",)).fetchone()["output"]
    assert "Paused: this needs your one-tap grant." in output, "nothing a run said is erased"
    assert "closed here and did not finish" in output, "and the reason it died is recorded beside it"


def test_a_reaped_run_explains_itself_in_the_conversation_that_asked(db):
    """The failure behind this: a real question with no reply, forever."""
    session_id = _session(db)
    old = now_ms() - 3_600_000
    _run(db, "trace-orphan", started=old)
    _event(db, "trace-orphan", ts=old)
    db.execute("UPDATE runs SET conversation_id = ? WHERE trace_id = ?",
               (session_id, "trace-orphan"))
    db.execute("INSERT INTO messages (session_id, seq, role, content, created_ms) "
               "VALUES (?,?,?,?,?)",
               (session_id, 0, "user", "whats the plan for the day", now_ms()))
    db.commit()

    reap_mod.reap_runs(db)

    rows = db.execute("SELECT role, content, status FROM messages WHERE session_id = ? "
                      "ORDER BY seq", (session_id,)).fetchall()
    assert [r["role"] for r in rows] == ["user", "assistant"], 'a question whose run died must not stay unanswered'
    assert "never closed" in rows[1]["content"]
    assert rows[1]["status"] == "abandoned", "and it must not read as a normal answer"


def test_a_reaped_run_that_already_answered_does_not_contradict_itself(db):
    """Narrow by construction."""
    session_id = _session(db, "sess-answered")
    old = now_ms() - 3_600_000
    _run(db, "trace-answered", started=old)
    _event(db, "trace-answered", ts=old)
    db.execute("UPDATE runs SET conversation_id = ? WHERE trace_id = ?",
               (session_id, "trace-answered"))
    db.executemany(
        "INSERT INTO messages (session_id, seq, role, content, trace_id, created_ms) "
        "VALUES (?,?,?,?,?,?)",
        [(session_id, 0, "user", "a question", None, now_ms()),
         (session_id, 1, "assistant", "a real answer", "trace-answered", now_ms())])
    db.commit()

    reap_mod.reap_runs(db)

    contents = [r["content"] for r in db.execute(
        "SELECT content FROM messages WHERE session_id = ? ORDER BY seq",
        (session_id,)).fetchall()]
    assert contents == ["a question", "a real answer"], "no second bubble on a finished turn"


def test_a_reaped_job_with_no_conversation_is_not_given_one(db):
    """A scheduled job has no transcript."""
    old = now_ms() - 3_600_000
    _run(db, "trace-job", started=old)
    _event(db, "trace-job", ts=old)

    assert reap_mod.reap_runs(db) == ["trace-job"]
    assert db.execute("SELECT COUNT(*) AS n FROM messages").fetchone()["n"] == 0


def test_the_reaper_leaves_live_runs_alone(db):
    _run(db, "trace-live")
    _event(db, "trace-live")
    assert reap_mod.reap_runs(db) == []
    assert db.execute("SELECT status FROM runs WHERE trace_id = ?",
                      ("trace-live",)).fetchone()["status"] == "running"


def test_a_late_finish_does_not_resurrect_a_reaped_run(db):
    """The reaper closed it `abandoned` with its explanation as the row's final word; a `finish_run` arriving late."""
    from core.db import events as events_mod

    old = now_ms() - 3_600_000
    _run(db, "trace-late", started=old)
    _event(db, "trace-late", ts=old)
    assert reap_mod.reap_runs(db) == ["trace-late"]

    before = db.execute("SELECT status, output FROM runs WHERE trace_id = ?",
                        ("trace-late",)).fetchone()
    assert before["status"] == "abandoned"

    sink = events_mod.SqliteEventSink(db)
    assert sink.finish_run("trace-late", "ok", now_ms(), "done") == (
        before["status"], before["output"])

    row = db.execute("SELECT status, output FROM runs WHERE trace_id = ?",
                     ("trace-late",)).fetchone()
    assert row["status"] == "abandoned"
    assert "closed here and did not finish" in row["output"]


class _ReapedBetweenTheReadAndTheWrite:
    """`finish_run`'s connection, with the reaper landing in the gap the guard used to leave.

    Everything is the real connection's, except that right after `finish_run` has read the
    row's status, a SECOND connection — the reaper's own — writes `abandoned` and commits.
    `reap=False` is the same wrapper with nothing interleaved: the control."""

    def __init__(self, conn, path, *, reap: bool):
        self._conn, self._path, self._reap = conn, path, reap

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def __enter__(self):
        return self._conn.__enter__()

    def __exit__(self, *exc):
        return self._conn.__exit__(*exc)

    def execute(self, sql, *args):
        cursor = self._conn.execute(sql, *args)
        if not (self._reap and sql.lstrip().startswith("SELECT cancel_requested_ms")):
            return cursor
        rows = cursor.fetchall()
        reaper = sqlite3.connect(self._path)
        reaper.execute("UPDATE runs SET status = 'abandoned', output = 'closed by the reaper' "
                       "WHERE trace_id = 'trace-race'")
        reaper.commit()
        reaper.close()
        return _Rows(rows)


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def fetchone(self):
        return self._rows[0] if self._rows else None


@pytest.mark.parametrize("reap", [True, False])
def test_a_finish_racing_the_reaper_does_not_resurrect_the_run(db, tmp_path, caplog, reap):
    """The guard above was check-then-act: it read `running`."""
    import logging

    from core.db import events as events_mod

    _run(db, "trace-race")
    sink = events_mod.SqliteEventSink(
        _ReapedBetweenTheReadAndTheWrite(db, tmp_path / "test.db", reap=reap))
    with caplog.at_level(logging.INFO, logger="core.db.events"):
        said = sink.finish_run("trace-race", "ok", now_ms(), "done")

    row = db.execute("SELECT status, output FROM runs WHERE trace_id = 'trace-race'").fetchone()
    want = ("abandoned", "closed by the reaper") if reap else ("ok", "done")
    assert (row["status"], row["output"]) == want, f'reap={reap}: the row reads {tuple(row)} after the finish'
    assert said == want, f"reap={reap}: finish_run reported {said}, the row says {want}"
    kept = [r for r in caplog.records if "trace-race" in r.getMessage()]
    assert bool(kept) is reap, f"reap={reap}: logged {[r.getMessage() for r in kept]}"


def test_a_crash_row_failure_does_not_stop_the_reaper_closing_other_runs(
        db, monkeypatch, caplog):
    """`reap_runs` runs at `openassist serve` startup — a database error writing one trace's crash row."""
    import logging

    from core.agent.loop import replay as replay_mod

    old = now_ms() - 3_600_000
    _run(db, "trace-bad", started=old)
    _event(db, "trace-bad", ts=old)
    _run(db, "trace-good", started=old)
    _event(db, "trace-good", ts=old)

    real = replay_mod.record_crash_terminal

    def flaky(conn, trace_id):
        if trace_id == "trace-bad":
            raise sqlite3.Error("disk I/O error")
        return real(conn, trace_id)

    monkeypatch.setattr(replay_mod, "record_crash_terminal", flaky)

    with caplog.at_level(logging.ERROR):
        reaped = reap_mod.reap_runs(db)

    assert sorted(reaped) == ["trace-bad", "trace-good"], (
        "one trace's crash-row failure must not stop the sweep from closing the others")
    statuses = {r["trace_id"]: r["status"] for r in db.execute(
        "SELECT trace_id, status FROM runs").fetchall()}
    assert statuses == {"trace-bad": "abandoned", "trace-good": "abandoned"}
    assert any("trace-bad" in rec.message for rec in caplog.records), 'the failure must be logged loudly'


def test_reading_the_panel_never_writes(db):
    """`snapshot()` runs on the dashboard's read-only connection and is polled twice a second."""
    old = now_ms() - 3_600_000
    _run(db, "trace-stale", started=old)
    _event(db, "trace-stale", ts=old)

    snapshot_before = db.execute("SELECT status FROM runs").fetchall()
    activity.snapshot(db)
    activity.counts(db)
    assert [r["status"] for r in db.execute("SELECT status FROM runs").fetchall()] == \
           [r["status"] for r in snapshot_before]


def test_titles_are_truncated_server_side(db):
    """A 40kB pasted prompt is a legitimate `runs.task`, and this payload rides the live stream."""
    _run(db, "trace-long", task="x" * 5000)
    item = next(i for i in activity.snapshot(db)["items"] if i["id"] == "run:trace-long")
    assert len(item["title"]) <= 120
    assert item["title"].endswith("…")


def test_an_open_operation_reports_its_fraction(db):
    from core.agent.loop import progress as progress_mod

    with progress_mod.operation(db, kind="ingest", label="Ingesting notes",
                                narrate=False) as report:
        phase = report.phase("indexing", total=10)
        phase.step("note 4", done=4)

        item = next(i for i in activity.snapshot(db)["items"] if i["kind"] == "operation")
        assert item["state"] == "running"
        assert item["progress"]["fraction"] == pytest.approx(0.4)
        assert item["progress"]["total"] == 10

    # Closing it ends the RUNNING row; what remains is the receipt, not work.
    after = [i for i in activity.snapshot(db)["items"] if i["kind"] == "operation"]
    assert [i["state"] for i in after] == ["done"]


def test_a_broken_source_degrades_rather_than_blanking_the_panel(db, monkeypatch):
    """This panel is the one place a person looks to find out whether the system is stuck."""
    def boom(_conn):
        raise sqlite3.OperationalError("no such table: runs")

    monkeypatch.setattr(activity_feed, "_runs", boom)
    _proposal(db, title="still visible")

    snap = activity.snapshot(db)
    assert [i for i in snap["items"] if i["kind"] == "proposal"]


def test_counts_needs_you_excludes_work_in_flight(db):
    """A badge that ticks up whenever the machine is busy trains you to ignore the badge that means "you are the
    blocker"."""
    before = activity.counts(db)["needs_you"]
    _run(db, "trace-busy")
    counts = activity.counts(db)
    assert counts["running"] == 1
    assert counts["busy"] == 1
    assert counts["needs_you"] == before, (
        f"a running run moved needs_you from {before} to {counts['needs_you']} — work in "
        f"flight is not work the owner is blocking")


def _failed_op(db, *, label="Promoting to the stable instance", detail=None, ended=None):
    now = now_ms()
    db.execute(
        "INSERT INTO operations (kind, label, started_ms, ended_ms, status, done, "
        "updated_ms, detail) VALUES (?,?,?,?,?,?,?,?)",
        ("release", label, now - 1000, ended or now, "failed", 0,
         ended or now, detail))
    db.commit()
    return db.execute("SELECT MAX(id) AS id FROM operations").fetchone()["id"]


def test_a_failed_operation_stays_on_the_panel_and_outranks_everything(db):
    """The three blind Promote clicks, asserted directly."""
    _proposal(db, title="something pending")           # a 'proposed' row to outrank
    _run(db, "trace-live")                             # and a 'running' one
    _failed_op(db, detail='{"error": "ValueError", "detail": "proposal 6 is a release '
                          'proposal, not a promotion"}')

    snap = activity.snapshot(db)
    first = snap["items"][0]
    assert first["state"] == "failed"
    assert first["kind"] == "operation"
    # The actual error, not "see the logs".
    assert "not a promotion" in first["detail"]
    # And the act is a dismissal that must be performed, plus somewhere to look.
    assert first["next"]["method"] == "POST"
    assert first["next"]["endpoint"].endswith("/ack")


def test_acknowledging_a_failure_removes_it_and_only_then(db):
    op_id = _failed_op(db)
    assert [i for i in activity.snapshot(db)["items"] if i["state"] == "failed"]

    db.execute("UPDATE operations SET acked_ms = ? WHERE id = ?", (now_ms(), op_id))
    db.commit()
    assert not [i for i in activity.snapshot(db)["items"] if i["state"] == "failed"]


def test_a_failure_is_news_and_never_something_you_owe(db):
    """A failure is news and never something you owe: that rule is the assertion."""
    before = activity.counts(db)["needs_you"]
    _failed_op(db)
    counts = activity.counts(db)
    assert counts["failed"] == 1, "the failure did not seed — this pin would be vacuous"
    assert counts["needs_you"] == before, "a failure moved the badge that means 'you are the blocker'"
    assert counts["busy"] == 0


def test_an_old_unacked_failure_expires_from_the_panel(db):
    """A week-old failure is stale news; a panel that hoards history stops being read."""
    _failed_op(db, ended=now_ms() - 8 * 24 * 3600 * 1000)
    assert not [i for i in activity.snapshot(db)["items"] if i["state"] == "failed"]
    assert activity.counts(db)["failed"] == 0


def _ok_op(db, *, kind="ingest", label="Ingesting notes", ended=None, message=None,
           detail=None):
    now = now_ms()
    db.execute(
        "INSERT INTO operations (kind, label, started_ms, ended_ms, status, done, "
        "updated_ms, message, detail) VALUES (?,?,?,?,?,?,?,?,?)",
        (kind, label, (ended or now) - 1000, ended or now, "ok", 3, now, message, detail))
    db.commit()


def test_a_successful_operation_becomes_a_receipt_not_a_request(db):
    """Named successor of test_a_successful_operation_never_asks_to_be_dismissed."""
    before = activity.counts(db)["needs_you"]
    _ok_op(db, message="394 notes across 4 namespace(s)")
    items = [i for i in activity.snapshot(db)["items"] if i["kind"] == "operation"]
    assert [i["state"] for i in items] == ["done"]
    assert items[0]["next"] is None
    assert "394 notes" in items[0]["detail"]
    # A DELTA, for the reason `test_a_failure_counts_as_needing_you` gives: the fifth part
    # of the sum is nonzero on this fixture and has nothing to do with this operation.
    assert activity.counts(db)["needs_you"] == before


def test_one_receipt_per_kind_and_stale_receipts_expire(db):
    """One per kind, because a raw feed would bury the single ingest receipt under a week of upgrade rows."""
    now = now_ms()
    _ok_op(db, kind="ingest", label="older ingest", ended=now - 5000)
    _ok_op(db, kind="ingest", label="newest ingest", ended=now - 1000)
    _ok_op(db, kind="upgrade", label="ancient upgrade", ended=now - 73 * 3600 * 1000)
    items = [i for i in activity.snapshot(db)["items"] if i["state"] == "done"]
    assert [i["title"] for i in items] == ["newest ingest — done"]


def test_a_receipt_never_outranks_anything_actionable(db):
    """News sorts under work — even under a mere pending proposal."""
    _ok_op(db)
    _proposal(db, title="still undecided")
    _run(db, "trace-live")
    states = [i["state"] for i in activity.snapshot(db)["items"]]
    assert states.index("running") < states.index("done")
    assert states.index("proposed") < states.index("done")


def test_a_receipt_carries_its_report_when_one_was_written(db):
    _ok_op(db, kind="namespace-map", label="Ingesting notes",
           detail='{"report": "## Ingested\\n394 notes"}')
    _ok_op(db, kind="upgrade", label="Upgrading")
    by_label = {i["title"]: i for i in activity.snapshot(db)["items"]
                if i["state"] == "done"}
    assert by_label["Ingesting notes — done"]["report_id"] is not None
    assert by_label["Upgrading — done"]["report_id"] is None


def test_a_failure_with_nothing_to_say_still_says_something_findable():
    """A turn whose entire visible content was `(error)` still says something findable."""
    from core.agent.loop.run import RunOutcome, transcript_text

    silent = RunOutcome("abc123", "error", "")
    text = transcript_text(silent)
    assert text != "(error)", "the literal string that started this"
    assert "abc123" in text, "an unexplained failure must at least be findable by id"
    assert "error" in text

    # An answer is never touched.
    answered = RunOutcome("abc123", "error", "here is the answer")
    assert transcript_text(answered) == "here is the answer"

    # And an `ok` run with no text is odd, but it is not dressed up as a failure.
    empty_ok = RunOutcome("abc123", "ok", "")
    assert "error" not in transcript_text(empty_ok).lower()


def _failed_operation(db, *, label="a chat turn", detail: str, ended=None,
                      status="failed", kind="chat"):
    """A closed operation row exactly as `core.agent.loop.runbus._close_operation` leaves one."""
    ended = ended if ended is not None else now_ms()
    db.execute(
        "INSERT INTO operations (kind, label, status, started_ms, ended_ms, updated_ms, "
        "detail) VALUES (?,?,?,?,?,?,?)",
        (kind, label, status, ended - 1000, ended, ended, detail))
    db.commit()


def _the_failed_card(db):
    items = activity.snapshot(db)["items"]
    failed = [i for i in items if i["state"] == "failed"]
    assert failed, "the fixture produced no failed card — this test went vacuous"
    return failed[0]


def test_a_capped_turn_says_it_was_capped_and_says_why(db):
    """A capped turn names the cap and what to do about it."""
    said = ("this turn reached OpenAssist's own per-run budget cap of 200000 — a OpenAssist setting, "
            "not a limit of the model. Start a new conversation to reset it")
    _failed_operation(db, detail=json.dumps(
        {"trace_id": "abc", "status": "budget_exceeded", "output": said, "events": 5}))

    card = _the_failed_card(db)
    assert card["detail"] == said, 'the run wrote the sentence and the panel did not print it — this is the defect'
    assert "no error was recorded" not in card["detail"]
    assert "budget cap" in card["title"] or "budget" in card["title"], 'the card calls a capped run something generic'


def test_the_reader_still_understands_the_other_writer(db):
    """`core.agent.loop.progress` writes `{error, detail}` and always did; that contract is not broken."""
    _failed_operation(db, kind="upgrade", label="Upgrading to v0.60.0", detail=json.dumps(
        {"error": "UpgradeRefused", "detail": "the new version did not come back on v0.60.0",
         "output": "a less specific sentence that must not win"}))

    card = _the_failed_card(db)
    assert card["detail"] == "the new version did not come back on v0.60.0"


def test_a_failure_with_no_words_anywhere_still_admits_it(db):
    """The fallback is still reachable, and still honest."""
    _failed_operation(db, detail=json.dumps({"trace_id": "abc", "status": "error"}))
    card = _the_failed_card(db)
    assert card["detail"] == "no error was recorded"
    assert card["title"].endswith("failed")


def test_a_fresh_failure_still_outranks_everything(db):
    """This closes in two halves, and this is the one that must NOT move."""
    _run(db, "live-run", status="running")
    _failed_operation(db, detail=json.dumps({"status": "error", "detail": "five minutes ago"}),
                      ended=now_ms() - 5 * 60 * 1000)

    states = [i["state"] for i in activity.snapshot(db)["items"]]
    assert states[0] == "failed", f'a failure from seconds ago is not at the top: {states[:4]}'


def test_a_stale_failure_stops_burying_live_work(db):
    """An old failure never sits above work that is running now."""
    eight_hours = now_ms() - 8 * 3600 * 1000
    _run(db, "live-run", status="running")
    _failed_operation(db, detail=json.dumps({"status": "budget_exceeded", "output": "capped"}),
                      ended=eight_hours)

    items = activity.snapshot(db)["items"]
    where = {i["state"]: n for n, i in enumerate(items)}
    assert "failed" in where, "the stale failure fell off the panel — it must still be there"
    assert "running" in where, "the fixture lost its live run — this test went vacuous"
    assert where["running"] < where["failed"], 'an eight-hour-old failure is still above a run happening right now'
    assert activity.counts(db)["failed"] >= 1, 'the stale failure stopped counting — it was demoted, not dismissed'


def test_a_detail_line_carries_no_markdown_markup():
    """The field is a LINE, and the surfaces reading it print it as text."""
    from core.views.surfaces.activity import _line
    from core.agent.loop.run import _with_reason

    shipped = _with_reason("budget_exceeded", "", "max_tokens=256125>200000")
    assert shipped.startswith("_("), "the producer's shape changed; this pin is now testing air"

    line = _line(shipped)
    assert "_" not in line, f"emphasis survived into a plain-text line: {line!r}"
    assert line.startswith("(") and "budget cap" in line, 'the flattener ate the sentence instead of its markup'
    # A command name inside the line is information and must survive.
    assert _line("run `openassist doctor` first") == "run `openassist doctor` first"
    # And a word_with_underscores is not emphasis.
    assert _line("max_tokens was reached") == "max_tokens was reached"


def _traced_failure(db, *, kind="chat", label="do the thing", trace_id=None,
                    output="Claude usage limit reached. Your limit will reset at 9:10pm."):
    """A failed operation that carries its trace, which is what a live install writes."""
    db.execute(
        "INSERT INTO operations (kind, label, started_ms, ended_ms, status, updated_ms, "
        "detail, trace_id) VALUES (?,?,?,?,?,?,?,?)",
        (kind, label, now_ms() - 5000, now_ms() - 1000, "failed", now_ms() - 1000,
         json.dumps({"output": output, "error": "failed", "detail": output}), trace_id))
    db.commit()


def _failed(db):
    return [i for i in activity.snapshot(db, limit=20)["items"] if i["state"] == "failed"]


def test_the_answer_a_run_gave_is_never_read_as_a_note_about_why_it_failed(db):
    """The card printed a confident, invented cause, assembled out of the answer's own subject matter."""
    db.execute(
        "INSERT INTO operations (kind, label, started_ms, ended_ms, status, updated_ms, "
        "detail, trace_id) VALUES (?,?,?,?,?,?,?,?)",
        ("chat", "summarise the 429 errors in yesterday's log", now_ms() - 5000,
         now_ms() - 1000, "failed", now_ms() - 1000,
         json.dumps({"status": "budget_exceeded",
                     "output": "I found 14 occurrences of HTTP 429 from the embedding "
                               "endpoint between 02:00 and 04:00."}), None))
    db.commit()

    item = _failed(db)[0]
    detail = (item.get("detail") or "")

    # The premise: the answer really does carry a string the matcher knows.
    assert "429" in json.loads(
        db.execute("SELECT detail FROM operations").fetchone()[0])["output"]

    assert "slow down" not in detail.lower(), "the model's own answer was read as a failure note"
    assert "I found 14 occurrences" in detail, (
        "the answer should stand as itself when there is no note about the failure")


def test_no_failure_sentence_promises_an_act_the_product_does_not_perform(db):
    """Three of these sentences made commitments and all three were false."""
    from core.views.surfaces import plainspeak as plainspeak

    # Each phrase is here because the product shipped it and it was false.
    promises = ("retries on its own", "resumes then", "resumes when",
                "nothing was lost", "asking again is safe")
    said = [sentence for _, sentence in plainspeak.SHAPES]
    assert said, "no shapes at all — this test would pass against an empty module"
    for phrase in promises:
        offenders = [s for s in said if phrase in s.lower()]
        assert not offenders, f'a failure sentence promises {phrase!r}, which nothing in the product does'


def test_a_failure_never_links_to_a_path_that_redirects(db):
    """A failure's link goes where it says, or is not a link."""
    _traced_failure(db, label="a thing that broke")
    item = _failed(db)[0]
    assert item["href"] != "/"
    assert item["next"]["href"] != "/"
    assert item["href"] is None, 'with no run and no conversation behind it there is nowhere to go'


def test_a_failed_chat_lands_in_the_conversation_it_belongs_to(db):
    """`runs.conversation_id` is written when the run is QUEUED, before any work starts."""
    from core.sessions import store as sessions_mod

    session = sessions_mod.create(db, title="Railway plan")
    _run(db, "t-chat", status="failed", task="which track should i lay first")
    db.execute("UPDATE runs SET conversation_id = ? WHERE trace_id = ?", (session.id, "t-chat"))
    db.commit()
    _traced_failure(db, trace_id="t-chat", label="which track should i lay first")

    item = _failed(db)[0]
    assert item["href"] == f"/chat/{session.id}"
    assert item["title"].startswith("Railway plan"), (
        "the failure is still headlined with the prompt when the conversation has a name")


def test_one_conversation_that_broke_four_times_is_one_row_that_says_so(db):
    """Ordinary retrying must not read as a machine that fails at everything."""
    from core.sessions import store as sessions_mod

    session = sessions_mod.create(db, title="Research baseboard joints")
    for n in range(4):
        trace = f"t-retry-{n}"
        _run(db, trace, status="failed", task="research baseboard joints")
        db.execute("UPDATE runs SET conversation_id = ? WHERE trace_id = ?",
                   (session.id, trace))
        db.commit()
        _traced_failure(db, trace_id=trace, label="research baseboard joints")

    other = sessions_mod.create(db, title="Something else entirely")
    _run(db, "t-other", status="failed", task="something else")
    db.execute("UPDATE runs SET conversation_id = ? WHERE trace_id = ?",
               (other.id, "t-other"))
    db.commit()
    _traced_failure(db, trace_id="t-other", label="something else")

    rows = _failed(db)
    assert len(rows) == 2, f'five failures across two conversations drew {len(rows)} rows'

    retried = next(r for r in rows if r["title"].startswith("Research baseboard joints"))
    assert "3 more failures in this conversation" in retried["detail"], (
        f"the row stands for four failures and does not say so: {retried['detail']!r}. A "
        f"count that is only visible as a missing sibling is not visible")
    alone = next(r for r in rows if r["title"].startswith("Something else"))
    assert "more failure" not in alone["detail"], 'an unrelated conversation was folded into the group'

    # `counts["failed"]` is how many failures are unacknowledged; the panel's rows are how many THINGS broke.
    assert activity.counts(db)["failed"] == 5


def test_a_caller_that_named_its_own_work_beats_a_title_derived_from_the_prompt(db):
    """A name the caller gave its own work wins over one derived from the prompt."""
    from core.sessions import store as sessions_mod

    prompt = "Use your Bash tool to run exactly this command, then reply with only its output:"
    session = sessions_mod.create(db)
    db.execute("UPDATE sessions SET title = ?, title_source = 'derived' WHERE id = ?",
               (prompt[:60], session.id))
    _run(db, "t-smoke", status="failed", task=prompt)
    db.execute("UPDATE runs SET conversation_id = ? WHERE trace_id = ?",
               (session.id, "t-smoke"))
    db.commit()
    _traced_failure(db, trace_id="t-smoke", label="release smoke test v0.151.0")

    title = _failed(db)[0]["title"]
    assert "Bash tool" not in title, f'the prompt is still the headline, now sourced from a derived title: {title!r}'
    assert title.startswith("release smoke test"), title


def test_a_name_a_person_typed_still_outranks_a_caller_label(db):
    """The other side of the same order, because a rule with one exercised branch is a rule with an unexercised one."""
    from core.sessions import store as sessions_mod

    session = sessions_mod.create(db, title="The nightly release")
    db.execute("UPDATE sessions SET title_source = 'human' WHERE id = ?", (session.id,))
    _run(db, "t-named", status="failed")
    db.execute("UPDATE runs SET conversation_id = ? WHERE trace_id = ?",
               (session.id, "t-named"))
    db.commit()
    _traced_failure(db, trace_id="t-named", label="release smoke test v0.151.0")

    assert _failed(db)[0]["title"].startswith("The nightly release")


def test_a_failure_with_a_run_but_no_conversation_lands_on_the_run(db):
    """The middle rung of the resolution order, which would otherwise never be exercised."""
    _run(db, "t-solo", status="failed")
    _traced_failure(db, trace_id="t-solo")
    assert _failed(db)[0]["href"] == "/activity/t-solo"


def test_the_failure_explains_itself_in_our_voice_and_keeps_the_evidence(db):
    """Both halves."""
    _traced_failure(db)
    item = _failed(db)[0]
    assert "usage window is full" in item["detail"]
    assert "Claude" not in item["detail"]
    assert "usage limit reached" in (item["raw"] or ""), 'the original was replaced rather than demoted'


def test_an_unrecognised_failure_is_shown_as_itself_with_no_second_copy(db):
    """`raw` is set ONLY when something was translated."""
    _traced_failure(db, output="something nobody has ever classified")
    item = _failed(db)[0]
    assert "something nobody has ever classified" in item["detail"]
    assert item["raw"] is None


def _pending_approval(db, trace_id="t-approve", *, tool="Bash",
                      rule="irreversible-needs-approval", ns="work"):
    _run(db, trace_id, status="needs_approval")
    cur = db.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "input_digest) VALUES (?,?,?,?,?,?,?,?)",
        (trace_id, f"span-{trace_id}", ns, tool, rule, "irreversible", now_ms(),
         "rm -rf ~/scratch"))
    db.commit()
    return int(cur.lastrowid)


def test_the_feed_card_carries_the_full_approvals_contract(db):
    """The feed card and the queue card render the SAME pause."""
    approval_id = _pending_approval(db)

    from core.security.approvals import pending_approvals
    audit_row = pending_approvals(db)[0]
    # Sanity: the row this module reads really does carry non-trivial values for every
    # field being pinned, so a forwarding bug cannot hide behind "both sides are empty".
    assert audit_row["sentence"]
    assert audit_row["sentence_source"]
    assert audit_row["risk"]
    assert audit_row["input_digest"]
    assert audit_row["requested_at"]

    snap = activity.snapshot(db)
    item = next(i for i in snap["items"] if i["id"] == f"approval:{approval_id}")
    assert item["sentence"] == audit_row["sentence"]
    assert item["sentence_source"] == audit_row["sentence_source"]
    assert item["risk"] == audit_row["risk"]
    assert item["input_digest"] == audit_row["input_digest"]
    assert item["preview"] == audit_row["preview"]
    assert item["requested_at"] == audit_row["requested_at"]
    assert "firing" not in item and "firing" not in audit_row, "no card is called trending toward auto-approve"
    # `tool` joined the forwarded set when the driven feed card showed an em dash where
    # the queue shows `Bash` — same rule as the seven above: the card renders the row's
    # own value, never a re-parse of the title string that used to carry it.
    assert item["tool"] == audit_row["tool"] == "Bash"


def test_a_non_approval_item_carries_no_approvals_fields(db):
    """The seven fields are `None` on every other kind — a run, a proposal, an operation."""
    _run(db, "t-plain", status="running")
    _event(db, "t-plain")
    snap = activity.snapshot(db)
    item = next(i for i in snap["items"] if i["id"] == "run:t-plain")
    assert item["sentence"] is None
    assert item["risk"] is None


def test_finished_work_is_news_before_the_panel_has_ever_been_opened(db_conn):
    """The bell could CONFIRM news and not ANNOUNCE it."""
    db_conn.execute(
        "INSERT INTO operations (kind, label, status, started_ms, ended_ms, updated_ms, "
        "message) VALUES ('research', 'a long question', 'ok', ?, ?, ?, 'done')",
        (now_ms() - 60_000, now_ms() - 30_000, now_ms() - 30_000))
    db_conn.commit()

    assert activity.counts(db_conn)["news"] >= 1


def test_finished_work_is_one_receipt_and_one_piece_of_news_per_kind(db_conn):
    """The badge and the panel count the newest finished operation of each kind, not each row: two of one kind and one of another are two."""
    for kind, ago in (("research", 30_000), ("research", 20_000), ("ingest", 10_000)):
        db_conn.execute("INSERT INTO operations (kind, label, status, started_ms, ended_ms, updated_ms, message) VALUES (?, 'x', 'ok', ?, ?, ?, 'done')",
                        (kind, now_ms() - ago - 1000, now_ms() - ago, now_ms() - ago))
    db_conn.commit()
    done = [i for i in activity.snapshot(db_conn)["items"] if i["state"] == "done" and i["kind"] == "operation"]
    assert activity.counts(db_conn)["news"] == 2 and len(done) == 2


def test_news_is_counted_against_the_same_watermark_the_panel_clears(db_conn):
    """The two answers must differ in FRESHNESS, never in meaning."""
    db_conn.execute(
        "INSERT INTO operations (kind, label, status, started_ms, ended_ms, updated_ms, "
        "message) VALUES ('research', 'a long question', 'ok', ?, ?, ?, 'done')",
        (now_ms() - 60_000, now_ms() - 30_000, now_ms() - 30_000))
    db_conn.commit()
    assert activity.counts(db_conn)["news"] >= 1

    db_conn.execute("INSERT INTO ui_prefs (key, json, updated_ms) VALUES (?, ?, ?)",
                 ("bell.seen_ms", json.dumps(now_ms()), now_ms()))
    db_conn.commit()

    assert activity.counts(db_conn)["news"] == 0, (
        "the watermark the panel writes did not clear the count the badge reads")


def test_a_watermark_that_will_not_parse_counts_everything_rather_than_nothing(db_conn):
    """The safe direction, chosen rather than defaulted into."""
    db_conn.execute(
        "INSERT INTO operations (kind, label, status, started_ms, ended_ms, updated_ms, "
        "message) VALUES ('research', 'a long question', 'ok', ?, ?, ?, 'done')",
        (now_ms() - 60_000, now_ms() - 30_000, now_ms() - 30_000))
    db_conn.execute("INSERT INTO ui_prefs (key, json, updated_ms) VALUES (?, ?, ?)",
                 ("bell.seen_ms", json.dumps("not a number"), now_ms()))
    db_conn.commit()

    assert activity.counts(db_conn)["news"] >= 1


def test_the_truncation_says_what_it_hid_by_kind(db):
    """"31 more" was a number with no door."""
    from core.db.events import SqliteEventSink
    from core.views.surfaces import activity as activity_mod
    from core.types import Caps, now_ms

    sink = SqliteEventSink(db)
    for i in range(6):
        sink.start_run(f"t-trunc-{i}", f"task {i}", "work", "cheap", "ollama",
                       Caps(), now_ms() - i)
    db.commit()

    page = activity_mod.snapshot(db, limit=2)
    # SIX ITEMS, TWO SHOWN, FOUR HIDDEN — and all four hidden are runs.
    assert page["truncated"] == 4
    assert page["truncated_kinds"] == {"run": 4}, page["truncated_kinds"]
    assert sum(page["truncated_kinds"].values()) == page["truncated"], 'the breakdown and the count disagree'


def test_a_briefing_file_on_disk_is_not_news(db_conn, tmp_path):
    """Nothing writes a briefing or a read receipt any more."""
    (tmp_path / "briefings").mkdir()
    (tmp_path / "briefings" / "2026-08-06.md").write_text("# the morning page\n")

    news = activity.counts(db_conn)["news"]
    assert news == 0, f"counts()['news'] was {news} with only a briefing file on disk"

    # The control: one finished operation must read exactly one, so the zero above is the
    # file being ignored and not a counter that cannot move.
    _finished_operation(db_conn, ended_ms=now_ms() - 30_000)
    news = activity.counts(db_conn)["news"]
    assert news == 1, f"counts()['news'] was {news} after one finished operation — the counter must read exactly one"


def _finished_operation(conn, *, ended_ms):
    conn.execute(
        "INSERT INTO operations (kind, label, status, started_ms, ended_ms, updated_ms, "
        "message) VALUES ('research', 'a long question', 'ok', ?, ?, ?, 'done')",
        (ended_ms - 30_000, ended_ms, ended_ms))
    conn.commit()


def _policy_with_news_window(tmp_path, monkeypatch, value):
    """Point the policy at a copy of the shipped file whose `agent.news_done_window_secs` is `value`."""
    from core.security import rails
    doc = json.loads(rails.policy_path().read_text())
    doc["agent"].pop("news_done_window_secs", None)
    if value is not None:
        doc["agent"]["news_done_window_secs"] = value
    path = tmp_path / "policy-copy.json"
    path.write_text(json.dumps(doc))
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(path))


def test_the_news_window_is_the_policy_files_number(db_conn, tmp_path, monkeypatch):
    _finished_operation(db_conn, ended_ms=now_ms() - 2 * 3600 * 1000)
    news = activity.counts(db_conn)["news"]
    assert news == 1, f"counts()['news'] was {news} under the shipped policy for a job finished two hours ago"

    _policy_with_news_window(tmp_path, monkeypatch, 3600)
    news = activity.counts(db_conn)["news"]
    assert news == 0, (
        f"counts()['news'] was {news} with agent.news_done_window_secs at 3600 for a job "
        "finished two hours ago — the badge is not reading the policy's window")


@pytest.mark.parametrize("value", [None, 0, -1, "72h", True, 1.5])
def test_a_policy_without_a_good_news_window_refuses_naming_the_key(
        tmp_path, monkeypatch, value):
    from core.security import rails
    from core.views.surfaces.activity.counts import done_window_ms
    _policy_with_news_window(tmp_path, monkeypatch, value)
    with pytest.raises(rails.PolicyKeyError, match=r"agent\.news_done_window_secs"):
        done_window_ms()


def test_the_badge_and_the_panel_count_done_over_one_window():
    from core.views.surfaces.activity.counts import done_window_ms
    from core.views.surfaces.activity.operations import _DONE_WINDOW_MS as panel
    badge = done_window_ms()
    assert badge == panel, (
        f"the badge counts finished work over {badge} ms (agent.news_done_window_secs in "
        f"config/policy.json) and the panel lists it over {panel} ms "
        "(operations._DONE_WINDOW_MS): move the panel's copy to the same key")


def test_a_pending_proposal_row_leads_to_where_it_is_decided(db):
    """A pending proposal row leads to Today's New skills section, where `/proposals` accepts or dismisses it."""
    created = proposals_mod.propose(
        db, job="skill-learn", kind="skill",
        title="A skill for the task you keep repeating: triage the inbox",
        body="Held, not installed: it is not listed or loadable until you accept it.")

    snap = activity.snapshot(db)
    item = next(i for i in snap["items"] if i["id"] == f"proposal:{created.id}")

    assert item["state"] == "proposed"
    assert item["href"] == "/today#new-skills"
    assert item["next"]["href"] == "/today#new-skills"


def test_the_counts_frame_says_how_many_tasks_the_owner_has_and_nothing_when_it_cannot_tell(db, tmp_path, monkeypatch):
    """The rail hides Tasks from an owner with none, so a store that cannot be read must not be counted as none; a shipped job is not the owner's."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    store = authored.path()
    assert activity.counts(db)["tasks"] == 0, "no store yet is no task, whatever jobs ship"
    store.parent.mkdir(parents=True, exist_ok=True)
    store.write_text(json.dumps({"tasks": [{"name": "weekly_roundup", "task": "sum up my week"}]}), encoding="utf-8")
    counts = activity.counts(db)
    assert counts["tasks"] == 1
    assert counts["needs_you"] == counts["busy"] == 0, "a task the owner has is neither a question nor work in flight"
    for broken in ("{not json", '{"tasks": 3}', "7"):
        store.write_text(broken, encoding="utf-8")
        counts = activity.counts(db)
        assert "tasks" not in counts and "approvals" in counts, "the key is left out and the frame stands"


def test_a_count_the_frame_goes_without_is_logged_once_by_kind_while_it_keeps_failing(db, tmp_path, monkeypatch, caplog):
    """`counts` runs twice a second, so a read that fails is said once per kind for as long as it lasts, and again when it fails anew; the message never carries the file's words."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    store = authored.path()
    store.parent.mkdir(parents=True, exist_ok=True)
    store.write_text(json.dumps({"tasks": [{"name": "weekly_roundup", "task": "sum up my week"}]}), encoding="utf-8")

    def said() -> list[str]:
        return [r.getMessage() for r in caplog.records if r.name == "core.views.surfaces.activity.counts"]

    with caplog.at_level(logging.WARNING):
        assert "tasks" in activity.counts(db) and said() == [], "a read that works says nothing"
        store.write_text("{not json: Alice's private plan", encoding="utf-8")
        for _ in range(3):
            assert "tasks" not in activity.counts(db)
        assert len(said()) == 1 and "tasks" in said()[0] and "JSONDecodeError" in said()[0] and "Alice" not in said()[0]
        store.write_text(json.dumps({"tasks": []}), encoding="utf-8")
        activity.counts(db)
        store.write_text("7", encoding="utf-8")
        activity.counts(db)
        assert len(said()) == 2, "it failed again after it read, so it is said again"

        monkeypatch.setattr("core.security.approvals.paused_after_deny_ids", lambda conn: (_ for _ in ()).throw(sqlite3.OperationalError("locked")))
        for _ in range(2):
            assert "approvals" in activity.counts(db)
        assert len([m for m in said() if "OperationalError" in m]) == 1

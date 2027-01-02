"""A task reads `ok` only when its run did the work: every tool refused, or nothing done and nothing said, is `unfinished` (the occurrence says so in a sentence, and is not retried)."""

from __future__ import annotations

import asyncio

import pytest

from core.outcome import of as outcome_of
from core.jobs.scheduler import honest, outcomes, queue as queue_mod
from core.jobs.scheduler.daemon import run_job
from tests.scheduler.test_daemon import FakeOutcome, fake_execute, job  # noqa: F401
from core.agent.loop.bootstrap import SCHEDULER_LOOP


def _calls(db, trace, *rows):
    for n, (status, allowed) in enumerate(rows):
        db.execute("INSERT INTO events (trace_id, ts, kind, tool, allowed, status, outcome) VALUES (?, ?, 'tool_call', 'mcp__filesystem__write_file', ?, ?, ?)", (trace, n + 1, allowed, status, outcome_of(allowed, status).value))
    db.commit()


@pytest.mark.parametrize(("rows", "output", "unfinished"), [
    ([("ok", 1)], "wrote it", False),                                        # a call that worked
    ([("error", 1), ("ok", 1)], "wrote it on the second try", False),        # one worked
    ([("error", 1)], "I could not reach the files", True),                   # the one tool failed
    ([("denied", 0), ("error", 1)], "denied by policy", True),               # every tool refused or failed
    ([("needs_approval", 1)], "waiting for you", False),                     # a call held for a card is a wait, not a failure
    ([("parked", 0)], "one step parked for you", False),                     # so is one the sentinel parked for the morning, as dispatch writes it
    ([], "Here is your summary: nothing new.", False),                       # an answer in words, no tool needed
    ([], "   ", True),                                                       # did nothing, said nothing
    ([("loaded", None)], "Here is what I know without it.", False),          # a held-back tool only loaded ran nothing, so it is no tool tried
    ([("loaded", None), ("error", 1)], "could not reach the files", True),   # the load does not count among the tools tried
    ([("loaded", None)], "   ", True),                                       # a load alone is not doing anything
])
def test_what_the_record_of_a_run_says_of_its_work(db, rows, output, unfinished):
    _calls(db, "t1", *rows)
    said = honest.verdict(db, "t1", output)
    assert (said is not None) is unfinished, said


def test_the_owners_own_no_is_said_as_theirs_and_never_as_the_safety_checks(db):
    db.execute("INSERT INTO events (trace_id, span_id, ts, kind, tool, allowed, status, outcome) VALUES ('t2', 's1', 1, 'tool_call', 'mcp__filesystem__write_file', 0, 'denied', 'refused')")
    db.execute("INSERT INTO approvals (trace_id, span_id, requested_at, decided_at, decision) VALUES ('t2', 's1', 1, 2, 'denied')")
    db.commit()
    said = honest.verdict(db, "t2", "you said no")
    assert said == honest.DECLINED_SAID[0] and outcomes.code_of("unfinished", said) is None


def test_a_run_with_no_trace_is_not_judged(db):
    assert honest.verdict(db, None, "") is None


def test_an_occurrence_whose_every_tool_was_refused_is_unfinished_with_the_plain_sentence_first_and_is_not_retried(db, fake_execute):  # noqa: F811
    calls = fake_execute(FakeOutcome(status="ok", trace_id="t-denied", output="The write was denied by policy, so I could not save the file."))
    _calls(db, "t-denied", ("denied", 0))
    claimed = queue_mod.claim(db, "nightly", 1)
    result = asyncio.run(run_job(db, job(max_attempts=3), 1, job_run_id=claimed, loop=SCHEDULER_LOOP))
    assert result.status == "unfinished" and len(calls) == 1, "not run a second time"
    row = queue_mod.state_of(db, "nightly", 1)
    assert row["status"] == "unfinished"
    assert row["reason"].startswith("The safety check refused the one tool it tried, so the work was not done. The write was denied by policy")
    # THE PAGES SAY "REFUSED" FOR IT, by the console's code (`outcomes.code_of`), and a tool that failed on its own is not a refusal; a model can't make an `ok` read refused.
    assert outcomes.code_of("unfinished", row["reason"]) == outcomes.REFUSED
    assert outcomes.code_of("unfinished", "The one tool it tried failed or was refused, so the work was not done.") is None
    assert outcomes.code_of("ok", row["reason"]) is None


def test_an_occurrence_that_did_its_work_still_reads_ok(db, fake_execute):  # noqa: F811
    fake_execute(FakeOutcome(status="ok", trace_id="t-good", output="saved 3 receipts"))
    _calls(db, "t-good", ("ok", 1))
    claimed = queue_mod.claim(db, "nightly", 1)
    assert asyncio.run(run_job(db, job(), 1, job_run_id=claimed, loop=SCHEDULER_LOOP)).status == "ok"


def test_a_run_resumed_after_a_crash_is_held_to_the_same_ok(db, monkeypatch):
    from core.jobs.scheduler.daemon import recover

    async def fake_resume(conn, trace_id, **kwargs):
        return FakeOutcome(status="ok", trace_id=trace_id, output="I could not reach the files")

    monkeypatch.setattr("core.agent.loop.resume.resume_run", fake_resume)
    monkeypatch.setattr("core.agent.loop.replay.plan_resume", lambda conn, trace_id: type("P", (), {"resumable": True, "reason": "4 messages"})())
    run = queue_mod.claim(db, "nightly", 1)
    db.execute("UPDATE job_runs SET status = 'running', trace_id = 't-dead' WHERE id = ?", (run,))
    db.commit()
    _calls(db, "t-dead", ("error", 1))
    results = asyncio.run(recover(db, loop=SCHEDULER_LOOP))
    assert [r.status for r in results] == ["unfinished"]
    row = queue_mod.state_of(db, "nightly", 1)
    assert row["status"] == "unfinished" and row["reason"].startswith("The one tool it tried failed or was refused, so the work was not done. I could not reach the files")


@pytest.mark.parametrize(("rows", "output", "status"), [([("denied", 0)], "denied by policy", "unfinished"), ([("ok", 1)], "saved", "ok")])
def test_a_run_resumed_after_an_approval_closes_its_occurrence_as_a_fresh_one_would(db, rows, output, status):
    run = queue_mod.claim(db, "nightly", 1)
    db.execute("UPDATE job_runs SET status = 'needs_approval', trace_id = 't-paused' WHERE id = ?", (run,))
    db.commit()
    _calls(db, "t-paused", *rows)
    assert queue_mod.finish_resumed(db, "t-paused", "ok", True, output) is True
    assert queue_mod.state_of(db, "nightly", 1)["status"] == status


def test_the_runs_list_carries_an_unfinished_occurrence_so_the_activity_list_does_not_say_it_ran(db):
    """The run itself ends `ok`; only the occurrence knows it did not do the work. `GET /runs` names it (`occurrence`) for the runs that have one, and for no other."""
    from core.views.reads import runs as runs_reads

    for trace, status in (("t-bad", "unfinished"), ("t-good", "ok")):
        db.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, source, job) VALUES (?, 't', 'work', 'cheap', 'x', 1, 'ok', 'job', 'nightly')", (trace,))
        db.execute("INSERT INTO job_runs (job, scheduled_for, started_ts, status, attempt, trace_id) VALUES ('nightly', ?, 1, ?, 1, ?)", (1 if trace == "t-bad" else 2, status, trace))
    db.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, source) VALUES ('t-chat', 't', 'work', 'cheap', 'x', 1, 'ok', 'chat')")
    got = {r["trace_id"]: r for r in runs_reads.list_runs(db)}
    assert got["t-bad"]["occurrence"] == "unfinished" and got["t-bad"]["status"] == "ok"
    assert "occurrence" not in got["t-good"] and "occurrence" not in got["t-chat"]

"""The daemon: what happens when nobody is watching."""

from __future__ import annotations

import asyncio
import sys
import json
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

from core.agent.loop import run as run_mod
from core.agent.loop.outcome import RunRequest
from core.jobs.scheduler import liveness
from core.jobs.scheduler import queue as queue_mod
from core.jobs.scheduler.daemon import recover, run_job, tick
from core.jobs.scheduler.schedule import Job
from core.agent.loop.bootstrap import SCHEDULER_LOOP

LA = "America/Los_Angeles"
#: The real pipeline, taken before `fake_execute` replaces it.
REAL_EXECUTE = run_mod.execute_task


def job(**kwargs) -> Job:
    base = dict(name="nightly", task="do the thing", every="day", at="07:00", tz=LA)
    return Job(box="console", **{**base, **kwargs})


class FakeOutcome:
    def __init__(self, status="ok", trace_id="trace-1", events=3, output="done"):
        self.status, self.trace_id, self.events, self.output = status, trace_id, events, output

    @property
    def ok(self):
        return self.status.startswith("ok")


@pytest.fixture
def fake_execute(monkeypatch):
    """Replace the run pipeline."""
    calls: list = []

    def install(outcome=None, raises=None):
        async def fake(conn, request, **kwargs):
            calls.append(request)
            if raises is not None:
                raise raises
            return outcome or FakeOutcome()

        monkeypatch.setattr("core.agent.loop.run.execute_task", fake)
        return calls

    return install


def test_a_job_runs_through_the_ordinary_pipeline(db, fake_execute):
    """Not a scheduler-specific execution path."""
    calls = fake_execute()
    job_run = queue_mod.claim(db, "nightly", 1)
    result = asyncio.run(run_job(db, job(), 1, job_run_id=job_run, loop=SCHEDULER_LOOP))

    assert result.status == "ok"
    assert len(calls) == 1
    assert calls[0].text == "do the thing"
    assert calls[0].job == "nightly"           # recorded, so the ledger can tell them apart
    assert queue_mod.state_of(db, "nightly", 1)["trace_id"] == "trace-1"


def test_a_scheduled_run_says_there_is_nobody_to_ask(db, fake_execute):
    """3am is the launch site where this is certainly true."""
    calls = fake_execute(FakeOutcome(status="ok", output="done"))
    job_run = queue_mod.claim(db, "nightly", 1)
    asyncio.run(run_job(db, job(), 1, job_run_id=job_run, loop=SCHEDULER_LOOP))

    assert calls[0].unattended is True
    # And it is NOT the default, so the assertion above is about this launch site rather
    # than about a field that is true everywhere.
    assert RunRequest(text="x", ns="work").unattended is False


def test_a_job_that_comes_back_paused_still_ends_the_occurrence_there(db, fake_execute):
    """The OTHER stop, which is unchanged and must stay so."""
    fake_execute(FakeOutcome(status="needs_approval", output="paused: write_note"))
    job_run = queue_mod.claim(db, "nightly", 1)
    result = asyncio.run(run_job(db, job(), 1, job_run_id=job_run, loop=SCHEDULER_LOOP))

    assert result.status == "needs_approval"
    state = queue_mod.state_of(db, "nightly", 1)
    assert state["status"] == "needs_approval"
    assert "paused" in state["reason"]


def test_a_crashing_job_does_not_take_the_daemon_with_it(db, fake_execute):
    fake_execute(raises=RuntimeError("model exploded"))
    job_run = queue_mod.claim(db, "nightly", 1)
    result = asyncio.run(run_job(db, job(), 1, job_run_id=job_run, loop=SCHEDULER_LOOP))

    assert result.status == "failed"
    assert "model exploded" in queue_mod.state_of(db, "nightly", 1)["reason"]


def test_a_job_without_allow_cloud_is_pinned_to_this_machine_by_the_router(db, monkeypatch):
    """Asserts the route the router actually produced, not the request: a job declaring `allow_cloud: false` must
    reach the executor marked `local_only`, which is what makes admission refuse an off-box endpoint."""
    from tests.doubles import use_scripted_model

    use_scripted_model(monkeypatch, lambda: None)
    seen = {}

    async def capture(task, route, ctx, sink, **kwargs):
        seen["route"] = route
        return "ok", "done", 1

    monkeypatch.setattr("core.agent.loop.run.execute_provider", capture)

    job_run = queue_mod.claim(db, "nightly", 1)
    asyncio.run(run_job(db, job(ns="work", allow_cloud=False), 1, job_run_id=job_run, loop=SCHEDULER_LOOP))

    assert seen["route"].local_only is True
    assert "policy-no-cloud" in seen["route"].rules_fired


def test_a_tick_runs_what_is_due_exactly_once(db, fake_execute):
    fake_execute()
    jobs = [job(at="00:00", catch_up_grace_min=24 * 60)]
    first = asyncio.run(tick(db, jobs, loop=SCHEDULER_LOOP))
    second = asyncio.run(tick(db, jobs, loop=SCHEDULER_LOOP))

    assert [r.status for r in first] == ["ok"]
    assert second == []      # the occurrence already happened; ticking again is a no-op


def test_a_tick_records_a_missed_occurrence_instead_of_running_it(db, fake_execute):
    calls = fake_execute()
    # Grace of one minute, and the occurrence was hours ago: the laptop-was-asleep case.
    results = asyncio.run(tick(db, [job(at="00:00", catch_up_grace_min=1)],
                               now=_this_afternoon(), loop=SCHEDULER_LOOP))
    assert [r.status for r in results] == ["skipped"]
    assert calls == []
    # The reason no longer says "asleep", and that is the correction rather than a weakening: sleep is handled
    # by the wake anchor and never reaches this branch, so a skip here means the loop WAS alive and missed the
    # run anyway.
    assert "the scheduler was awake through it" in results[0].reason
    assert "asleep" not in results[0].reason


def test_the_ticks_own_due_branch_claims_curate_unattended_end_to_end(db, monkeypatch,
                                                                      tmp_path):
    """gh-581, end to end through the path the nightly schedule actually runs."""
    from core.memory.adapters import clock as clock_mod
    from core.memory.adapters import folder
    from core.memory.adapters import store
    from tests.doubles import use_job_model, write_note
    from tests.memory.test_curate import Scripted

    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    day = clock_mod.memory_day()
    write_note(folder.daily_path(day),
              f"# {day}\n- The NAS is called wrenlow — you, chat, {day}")
    answer = {"promote": [{"from": "D1", "claim": "The NAS is called wrenlow.",
                          "quote": "The NAS is called wrenlow"}], "supersede": []}
    use_job_model(monkeypatch, Scripted(answer))

    curate_job = job(name="curate", handler="curate", at="00:00", catch_up_grace_min=24 * 60)
    results = asyncio.run(tick(db, [curate_job], loop=SCHEDULER_LOOP))

    assert [r.status for r in results] == ["ok"]
    assert not store.resolve(folder.MEMORY_FILE).exists(), "the tick's own due branch wrote the head"
    assert "The NAS is called wrenlow." in folder.read(folder.PENDING_FILE)


def _this_afternoon() -> int:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    now = datetime.now(tz=ZoneInfo(LA)).replace(hour=15, minute=0, second=0, microsecond=0)
    return int(now.timestamp() * 1000)


@pytest.mark.parametrize("results,gap", [
    (lambda d: [d.JobResult("nightly", 0, "ok", "trace-1")], []),
    (lambda d: [], [True]),
    (lambda d: [d.JobResult("nightly", 0, "skipped", "trace-1", reason="the scheduler was awake through it")], [True]),
])
def test_the_gap_runs_only_on_a_tick_that_fired_no_real_job(db, monkeypatch, results, gap):
    """`Daemon.serve()`'s gate: the idle flush, watch and index steps run when a tick did no real work."""
    from core.jobs.scheduler import daemon as daemon_mod

    gap_calls: list[bool] = []

    async def fake_tick(conn, jobs=None, *, now=None, log=None, last_beat_ms=None, pulse=None, loop=None):
        return results(daemon_mod)

    async def fake_recover(conn, *, log=None, pulse=None, loop=None):
        return []

    monkeypatch.setattr(daemon_mod, "tick", fake_tick)
    monkeypatch.setattr(daemon_mod.builtin_mod, "flush_idle", lambda conn: gap_calls.append(True))
    monkeypatch.setattr(daemon_mod, "recover", fake_recover)
    monkeypatch.setattr(daemon_mod, "load_jobs", lambda: [])
    asyncio.run(daemon_mod.Daemon(db, tick_s=0.01, loop=SCHEDULER_LOOP).serve(max_ticks=1))
    assert gap_calls == gap


def _serve_one_tick(db, monkeypatch, results):
    """`Daemon.serve()` for one tick with `tick(loop=SCHEDULER_LOOP)` stubbed to report `results`, the idle flush and the watch step spied on."""
    from core.jobs.scheduler import daemon as daemon_mod

    calls: list[str] = []

    async def fake_tick(conn, jobs=None, *, now=None, log=None, last_beat_ms=None, pulse=None, loop=None):
        return results

    def fake_gap(conn):
        calls.append("gap")

    async def fake_recover(conn, *, log=None, pulse=None, loop=None):
        return []

    async def fake_watch(conn, **_kwargs):
        calls.append("watch")
        return []

    monkeypatch.setattr(daemon_mod, "tick", fake_tick)
    monkeypatch.setattr(daemon_mod.builtin_mod, "flush_idle", fake_gap)
    monkeypatch.setattr(daemon_mod, "run_watch_step", fake_watch)
    monkeypatch.setattr(daemon_mod, "recover", fake_recover)
    monkeypatch.setattr(daemon_mod, "load_jobs", lambda: [])
    asyncio.run(daemon_mod.Daemon(db, tick_s=0.01, loop=SCHEDULER_LOOP).serve(max_ticks=1))
    return calls


def test_the_spaces_watch_rules_are_read_on_a_tick_that_found_nothing_due(db, monkeypatch):
    from core.jobs.scheduler import daemon as daemon_mod

    assert _serve_one_tick(db, monkeypatch, []) == ["gap", "watch"]
    assert _serve_one_tick(db, monkeypatch, [daemon_mod.JobResult("nightly", 0, "skipped", reason="slept")]) == ["gap", "watch"]


def test_the_spaces_watch_rules_are_not_read_on_a_tick_that_ran_a_real_job(db, monkeypatch):
    """A read waits behind a job, as the gap does: the clock is serial and a room start can take minutes."""
    from core.jobs.scheduler import daemon as daemon_mod

    assert _serve_one_tick(db, monkeypatch, [daemon_mod.JobResult("nightly", 0, "ok", "trace-1")]) == []


def test_a_watch_step_that_fails_is_logged_and_does_not_end_the_clock(db, monkeypatch):
    from core.jobs.scheduler import daemon as daemon_mod

    def boom(path):
        raise RuntimeError("the broker is down")

    said: list[str] = []
    monkeypatch.setattr(daemon_mod.spacewatch_mod, "run_step", boom)
    assert asyncio.run(daemon_mod.run_watch_step(db, log=said.append)) == []
    assert said == ["  watch failed: RuntimeError: the broker is down"]


def test_a_watch_step_logs_each_rule_it_read_and_what_it_left(db, monkeypatch):
    from core.jobs.scheduler import daemon as daemon_mod
    from core.spaces.app.watch import Ran

    monkeypatch.setattr(daemon_mod.spacewatch_mod, "run_step", lambda path: [Ran("example", "hosts", ""), Ran("example", "disks", "it failed")])
    said: list[str] = []
    assert len(asyncio.run(daemon_mod.run_watch_step(db, log=said.append))) == 2
    assert said == ["  watched example/hosts: kept", "  watched example/disks: failed"], "the rule and whether it worked, never the connector's words"


def test_a_long_watch_pass_neither_blocks_the_loop_nor_stops_the_pulse(db, monkeypatch):
    """A read can hold a pass for minutes (a room start, a call)."""
    import threading

    from core.jobs.scheduler import daemon as daemon_mod

    release, started = threading.Event(), threading.Event()
    beats: list[int] = []

    def slow(path):
        started.set()
        release.wait(5)
        return []

    monkeypatch.setattr(daemon_mod.spacewatch_mod, "run_step", slow)

    async def go():
        ticks = 0

        async def other_work():
            nonlocal ticks
            await asyncio.to_thread(started.wait, 5)
            for _ in range(20):
                await asyncio.sleep(0.01)
                ticks += 1
            release.set()

        helper = asyncio.ensure_future(other_work())
        await daemon_mod.run_watch_step(db, pulse=lambda: beats.append(1), every_s=0.02)
        await helper
        return ticks

    assert asyncio.run(go()) == 20, "the loop kept running while the pass was out"
    assert len(beats) >= 3, "the pulse was written while the pass was out"


def _shipped_policy_at(tmp_path, monkeypatch, *, without: str | None = None):
    """The shipped policy copied to a scratch path this process reads as `config/policy.json`."""
    doc = json.loads((Path(__file__).resolve().parents[2] / "config" / "policy.json").read_text("utf-8"))
    if without:
        del doc["analyst"][without]
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(path))
    return path, doc


def _a_clock_with_nothing_to_run(monkeypatch, ran: list, *, on_tick=None):
    """The daemon's module with `tick` recording the jobs it was handed; recovery and the gap do nothing."""
    from core.jobs.scheduler import daemon as daemon_mod
    from core.jobs.scheduler import schedule as schedule_mod

    async def fake_tick(conn, jobs=None, *, now=None, log=None, last_beat_ms=None, pulse=None, loop=None):
        ran.append([j.name for j in jobs])
        if on_tick:
            on_tick(len(ran))
        return []

    async def fake_recover(conn, *, log=None, pulse=None, loop=None):
        return []

    monkeypatch.setattr(daemon_mod, "tick", fake_tick)
    monkeypatch.setattr(daemon_mod, "recover", fake_recover)
    monkeypatch.setattr(schedule_mod, "connected_slugs", lambda: frozenset())
    return daemon_mod


def test_the_clock_refuses_to_start_on_a_broken_analyst_knob_naming_the_key(db, tmp_path, monkeypatch):
    """The knobs are checked once, as the clock starts: a bad file stops it before a pulse or a tick."""
    from core.jobs.scheduler import liveness
    from core.security import rails as rails_mod

    ran: list = []
    daemon_mod = _a_clock_with_nothing_to_run(monkeypatch, ran)
    _shipped_policy_at(tmp_path, monkeypatch, without="pages_per_night")

    with pytest.raises(rails_mod.PolicyKeyError, match="analyst.pages_per_night"):
        asyncio.run(daemon_mod.Daemon(db, tick_s=0.01, log=lambda _m: None, loop=SCHEDULER_LOOP).serve(max_ticks=1))
    assert ran == [] and liveness.last_beat(db) is None, "it refused as it started, not after a tick"

    _shipped_policy_at(tmp_path, monkeypatch)                        # control: every knob present, it starts
    assert asyncio.run(daemon_mod.Daemon(db, tick_s=0.01, log=lambda _m: None, loop=SCHEDULER_LOOP).serve(max_ticks=1)) == 1
    assert len(ran) == 1 and "analyst" in ran[0]


def test_a_knob_broken_while_the_clock_runs_stops_no_tick(db, tmp_path, monkeypatch):
    """The policy file is re-read on every call, so an edit lands on the next tick with no restart."""
    ran: list = []
    said: list[str] = []
    path, doc = _shipped_policy_at(tmp_path, monkeypatch)

    def the_owner_edits_the_file(tick_number: int) -> None:
        if tick_number == 1:
            del doc["analyst"]["pages_per_night"]
            path.write_text(json.dumps(doc), encoding="utf-8")

    daemon_mod = _a_clock_with_nothing_to_run(monkeypatch, ran, on_tick=the_owner_edits_the_file)
    ticks = asyncio.run(daemon_mod.Daemon(db, tick_s=0.01, log=said.append, loop=SCHEDULER_LOOP).serve(max_ticks=2))

    assert ticks == 2 and len(ran) == 2, f"the tick after the edit did not run: {said}"
    assert "analyst" in ran[1], "the analyst is still on the schedule the next tick is handed"
    assert not [m for m in said if "tick error" in m], said


def test_recovery_resumes_what_a_dead_daemon_left_running(db, monkeypatch):
    """Reuses the resume mechanism already built rather than inventing a scheduler-specific one."""
    resumed: list[str] = []

    async def fake_resume(conn, trace_id, **kwargs):
        resumed.append(trace_id)
        return FakeOutcome(status="ok", trace_id=trace_id)

    monkeypatch.setattr("core.agent.loop.resume.resume_run", fake_resume)
    monkeypatch.setattr(
        "core.agent.loop.replay.plan_resume",
        lambda conn, trace_id: type("P", (), {"resumable": True, "reason": "4 messages"})(),
    )

    job_run = queue_mod.claim(db, "nightly", 1)
    queue_mod.finish(db, job_run, "running", trace_id="trace-dead")
    db.execute("UPDATE job_runs SET status = 'running' WHERE id = ?", (job_run,))
    db.commit()

    results = asyncio.run(recover(db, loop=SCHEDULER_LOOP))
    assert resumed == ["trace-dead"]
    assert [r.status for r in results] == ["ok"]
    assert queue_mod.state_of(db, "nightly", 1)["status"] == "ok"


def test_recover_settles_a_running_row_a_stop_never_reached(db, monkeypatch):
    """`plan_resume` refuses a row that carries an unread stop (status still `running` or `needs_approval`,
    `cancel_requested_ms` set) — the daemon died before it could honour the request."""
    from core.db.events import SqliteEventSink
    from core.runs import cancel as cancel_mod
    from core.types import Caps, now_ms

    resumed: list[str] = []

    async def fake_resume(conn, trace_id, **kwargs):
        resumed.append(trace_id)
        return FakeOutcome(trace_id=trace_id)

    monkeypatch.setattr("core.agent.loop.resume.resume_run", fake_resume)

    sink = SqliteEventSink(db)
    sink.start_run("trace-stopped", "do the thing", "work", "cheap", "ollama", Caps(), now_ms())
    cancel_mod.request(db, "trace-stopped")  # stamps cancel_requested_ms; status stays running

    job_run = queue_mod.claim(db, "nightly", 1)
    db.execute("UPDATE job_runs SET trace_id = 'trace-stopped' WHERE id = ?", (job_run,))
    db.commit()

    results = asyncio.run(recover(db, loop=SCHEDULER_LOOP))

    assert resumed == [], "a run with an unread stop must not be resumed"
    row = db.execute("SELECT status FROM runs WHERE trace_id = 'trace-stopped'").fetchone()
    assert row["status"] == "cancelled", 'left `running`: nobody but a manual reap sweep would ever settle this row'
    assert [r.status for r in results] == ["cancelled"]
    assert results[0].reason == cancel_mod.stopped_underneath_a_dead_process()


def test_recover_finishes_cancelled_a_run_the_boot_sweep_already_closed_cancelled(db, monkeypatch):
    """The boot sweep (`reap_orphans` + `reap_runs`) now closes a stopped-then-crashed run `cancelled`."""
    from core.db.events import SqliteEventSink
    from core.agent.loop import reap as reap_mod
    from core.agent.loop import replay as replay_mod
    from core.runs import cancel as cancel_mod
    from core.types import Caps, now_ms

    SqliteEventSink(db).start_run("trace-swept", "do", "work", "cheap", "ollama", Caps(), now_ms())
    cancel_mod.request(db, "trace-swept")
    past = now_ms() - 3_600_000
    db.execute("INSERT INTO operations (kind, label, started_ms, status, pid, updated_ms, "
               "trace_id, writer) VALUES ('chat', 'x', ?, 'running', 999999999, ?, 'trace-swept', "
               "NULL)", (past, past))
    job_run = queue_mod.claim(db, "nightly", 1)
    db.execute("UPDATE job_runs SET trace_id = 'trace-swept' WHERE id = ?", (job_run,))
    db.commit()
    reap_mod.reap_orphans(db)
    reap_mod.reap_runs(db)
    # a messages checkpoint makes the swept row RESUMABLE; the stop must still win
    replay_mod.checkpoint(db, "trace-swept", "messages", [{"role": "user", "content": "q"}])
    resumed: list[str] = []

    async def spy_resume(conn, trace_id, **kwargs):
        resumed.append(trace_id)
        return FakeOutcome(status="ok", trace_id=trace_id)

    monkeypatch.setattr("core.agent.loop.resume.resume_run", spy_resume)

    results = asyncio.run(recover(db, loop=SCHEDULER_LOOP))
    assert [r.status for r in results] == ["cancelled"]
    assert results[0].reason == cancel_mod.stopped_underneath_a_dead_process()
    assert resumed == [], "a stopped run is never resumed unattended"


def test_the_queue_knows_its_trace_before_the_work_starts(db, monkeypatch):
    """The defect that made recovery impossible in practice."""
    seen = {}

    async def fake(conn, request, **kwargs):
        # Mid-run: this is what a crash would leave behind.
        seen["linked"] = queue_mod.state_of(conn, "nightly", 1)["trace_id"]
        seen["request_trace"] = request.trace_id
        return FakeOutcome(trace_id=request.trace_id)

    monkeypatch.setattr("core.agent.loop.run.execute_task", fake)
    job_run = queue_mod.claim(db, "nightly", 1)
    asyncio.run(run_job(db, job(), 1, job_run_id=job_run, loop=SCHEDULER_LOOP))

    assert seen["linked"], "the queue row had no trace while the job was running"
    assert seen["linked"] == seen["request_trace"]


def test_recovery_finds_a_job_killed_mid_run(db, monkeypatch):
    """The whole point of the link: kill the daemon, and the occurrence still points at a resumable trace."""
    resumed = []

    async def die(conn, request, **kwargs):
        raise KeyboardInterrupt("pretend the daemon was killed")

    async def fake_resume(conn, trace_id, **kwargs):
        resumed.append(trace_id)
        return FakeOutcome(trace_id=trace_id)

    monkeypatch.setattr("core.agent.loop.run.execute_task", die)
    monkeypatch.setattr("core.agent.loop.resume.resume_run", fake_resume)
    monkeypatch.setattr(
        "core.agent.loop.replay.plan_resume",
        lambda conn, trace_id: type("P", (), {"resumable": True, "reason": "6 messages"})(),
    )

    job_run = queue_mod.claim(db, "nightly", 1)
    try:
        asyncio.run(run_job(db, job(), 1, job_run_id=job_run, loop=SCHEDULER_LOOP))
    except KeyboardInterrupt:
        pass  # exactly what a kill -9 leaves: the row still says `running`

    trace = queue_mod.state_of(db, "nightly", 1)["trace_id"]
    assert trace, "a killed job must still be findable"

    asyncio.run(recover(db, loop=SCHEDULER_LOOP))
    assert resumed == [trace]
    assert queue_mod.state_of(db, "nightly", 1)["status"] == "ok"


# `RunRequest` carries `memory` and `memory_k`, and `run_job` passes a job's own.

#: 600 characters, as an owner writes a standing prompt: polite, with the words a rewriter used to strip.
STANDING_PROMPT = (
    "Hey, can you please just summarise the unread mail from my book club every Monday, and actually list anything that has a date "
    "in it, like a meeting, a reading deadline or a venue change. Find articles like this one if the club links any. "
    "Tell me the next novel is basically chosen whenever a message says so, because I want to buy it and not borrow it. Say which "
    "message each date came from, put the earliest date first, and tell me plainly when there is nothing to report, so I know "
    "the check ran and I am not just missing a message. Please do not reply to anyone; only tell me what the mail says, please.")


def test_a_job_can_turn_retrieval_off_and_tune_it(db, fake_execute):
    calls = fake_execute()
    job_run = queue_mod.claim(db, "nightly", 1)
    asyncio.run(run_job(db, job(memory=False, memory_k=3), 1, job_run_id=job_run, loop=SCHEDULER_LOOP))

    assert calls[0].memory is False
    assert calls[0].memory_k == 3


def test_a_job_that_says_nothing_still_gets_the_shipped_defaults(db, fake_execute):
    """The whole schedule says nothing about these two, so this is what every job in `config/schedule.json` gets."""
    calls = fake_execute()
    job_run = queue_mod.claim(db, "nightly", 1)
    asyncio.run(run_job(db, job(), 1, job_run_id=job_run, loop=SCHEDULER_LOOP))

    assert (calls[0].memory, calls[0].memory_k) == (True, 8)


def test_a_scheduled_prompt_reaches_the_model_byte_for_byte(db, fake_execute, monkeypatch):
    """A long standing prompt, sent through the daemon's own request into the real pipeline."""
    from core.inference.model import ChatResult
    from tests.doubles import use_scripted_model

    assert len(STANDING_PROMPT) >= 600
    calls = fake_execute()
    job_run = queue_mod.claim(db, "nightly", 1)
    asyncio.run(run_job(db, job(task=STANDING_PROMPT), 1, job_run_id=job_run, loop=SCHEDULER_LOOP))
    seen: list = []

    class Model:
        provider = "ollama-local"

        def chat(self, messages, *, model, **_):
            seen.append([m for m in messages if isinstance(m, dict) and m.get("role") == "user"])
            return ChatResult(text="Nothing to report.", model=model, provider=self.provider, tokens_in=10, tokens_out=4)

    use_scripted_model(monkeypatch, lambda: Model())
    outcome = asyncio.run(REAL_EXECUTE(db, replace(calls[0], memory=False)))

    assert outcome.status.startswith("ok"), outcome
    assert [m["content"] for m in seen[0]][-1] == STANDING_PROMPT
    row = db.execute("SELECT task, raw_prompt FROM runs WHERE trace_id = ?", (outcome.trace_id,)).fetchone()
    assert (row["task"], row["raw_prompt"]) == (STANDING_PROMPT, STANDING_PROMPT)


def test_a_memory_k_that_is_not_a_number_is_refused_with_a_sentence():
    """`max_attempts`'s own shape and reasoning."""
    from core.jobs.scheduler.job import InvalidJob, Job

    base = {"name": "n", "task": "t", "every": "day", "at": "07:00", "tz": LA, "box": "console"}
    with pytest.raises(InvalidJob, match="whole number"):
        Job.from_dict({**base, "memory_k": "lots"})
    with pytest.raises(InvalidJob, match="`memory: false`"):
        Job.from_dict({**base, "memory_k": -1})


def test_curate_is_never_pushed_to_the_agent_even_when_one_is_configured(db, monkeypatch):
    """`curate` asks its model in the console."""
    import core.jobs.builtin as builtin_mod
    from core.clients import cell as cell_client

    monkeypatch.setattr(cell_client, "configured", lambda: True)

    def _must_not_be_pushed(*a, **k):
        raise AssertionError("curate was pushed to the agent")

    for name in ("post_job", "post_turn", "post_resume", "stream_turn"):
        monkeypatch.setattr(cell_client, name, _must_not_be_pushed)

    ran = []

    def _fake_handler(conn, job, *, job_run_id=None, tapped=False):
        ran.append((job_run_id, tapped))
        return builtin_mod.BuiltinOutcome("ok", "t-local", "curated in process")

    monkeypatch.setattr(builtin_mod, "handler_for",
                        lambda name: _fake_handler if name == "curate" else None)

    job_run = queue_mod.claim(db, "curate", 1)
    result = asyncio.run(run_job(db, job(name="curate", handler="curate"), 1,
                                 job_run_id=job_run, tapped=True, loop=SCHEDULER_LOOP))

    assert ran == [(job_run, True)], "tapped must reach curation's own `attended` gate unchanged"
    assert result.status == "ok"
    assert not hasattr(cell_client, "run_handler_job"), "the push for a handler job is gone"


def test_curate_with_no_model_to_ask_is_blocked_and_says_which(db, tmp_path, monkeypatch):
    """The real handler through the real dispatch, on a day with something to curate."""
    from core.memory.adapters import clock as clock_mod
    from core.memory.adapters import folder
    from tests.doubles import use_job_model, write_note

    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setattr(clock_mod, "memory_day", lambda *a, **k: "2026-09-23")
    write_note(folder.daily_path("2026-09-23"),
               "# 2026-09-23\n- The NAS is called wrenlow — you, chat, 2026-09-23")

    class _Model:
        asked = 0

        def chat(self, messages, **_kw):
            type(self).asked += 1
            return type("R", (), {"text": '{"promote": [], "supersede": []}', "tokens_in": 0,
                                  "tokens_out": 0})()

    use_job_model(monkeypatch, _Model(), down="no chat model is set — pick one in Settings → Models")
    job_run = queue_mod.claim(db, "curate", 1)
    blocked = asyncio.run(run_job(db, job(name="curate", handler="curate"), 1, job_run_id=job_run, loop=SCHEDULER_LOOP))
    assert blocked.status == "blocked"
    assert "no chat model is set" in blocked.reason and _Model.asked == 0

    use_job_model(monkeypatch, _Model())
    job_run = queue_mod.claim(db, "curate", 2)
    ok = asyncio.run(run_job(db, job(name="curate", handler="curate"), 2, job_run_id=job_run, loop=SCHEDULER_LOOP))
    assert ok.status == "ok" and _Model.asked == 1


class _Down:
    def chat(self, messages, **_kw):
        raise RuntimeError("connection refused")


def test_a_curate_whose_model_fails_is_a_failed_occurrence_that_says_why(db, tmp_path, monkeypatch):
    """The nightly occurrence is the row Today's "While you were away" reads: `failed`, with the reason."""
    from core.memory.adapters import clock as clock_mod
    from core.memory.adapters import folder
    from core.views.reads import schedule as schedule_reads
    from tests.doubles import use_job_model, write_note

    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setattr(clock_mod, "memory_day", lambda *a, **k: "2026-09-23")
    write_note(folder.daily_path("2026-09-23"),
               "# 2026-09-23\n- The NAS is called wrenlow — you, chat, 2026-09-23")
    use_job_model(monkeypatch, _Down())
    job_run = queue_mod.claim(db, "curate", 1)
    failed = asyncio.run(run_job(db, job(name="curate", handler="curate"), 1, job_run_id=job_run, loop=SCHEDULER_LOOP))
    assert failed.status == "failed" and "connection refused" in failed.reason
    (row,) = [h for h in schedule_reads.schedule_dict(db)["history"] if h["job"] == "curate"]
    assert row["status"] == "failed" and "the model call did not complete" in row["reason"]


def test_a_flush_that_failed_in_the_gap_is_a_failed_row_in_the_history(db, tmp_path, monkeypatch):
    """The flush is a gap step, not a scheduled occurrence."""
    from core.views.reads import schedule as schedule_reads
    from core.jobs.scheduler import daemon as daemon_mod
    from core.types import now_ms
    from tests.doubles import use_job_model

    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))

    async def quiet_tick(conn, jobs=None, *, now=None, log=None, last_beat_ms=None, pulse=None, loop=None):
        return []

    async def no_recovery(conn, *, log=None, pulse=None, loop=None):
        return []

    monkeypatch.setattr(daemon_mod, "tick", quiet_tick)
    monkeypatch.setattr(daemon_mod, "recover", no_recovery)
    monkeypatch.setattr(daemon_mod, "load_jobs", lambda: [])

    def say(session, text):
        at = now_ms() - 30 * 60_000
        with db:
            db.execute("INSERT INTO sessions (id, created_ms, updated_ms, title, source, attribution, archived) "
                       "VALUES (?, ?, ?, 't', 'api', 'unverified', 0)", (session, at, at))
            db.execute("INSERT INTO messages (session_id, seq, role, content, created_ms) "
                       "VALUES (?, 1, 'user', ?, ?)", (session, text, at))

    def history():
        return [h for h in schedule_reads.schedule_dict(db)["history"] if h["job"] == "flush"]

    say("a", "the club quiz night is on the fourteenth of June at the community hall")
    use_job_model(monkeypatch, _Down())
    asyncio.run(daemon_mod.Daemon(db, tick_s=0.01, log=lambda _m: None, loop=SCHEDULER_LOOP).serve(max_ticks=1))
    (row,) = history()
    assert row["status"] == "failed" and "the model call did not complete" in row["reason"]
    run = db.execute("SELECT status, job FROM runs WHERE trace_id = ?", (row["trace_id"],)).fetchone()
    assert (run["status"], run["job"]) == ("error", "curate")

    from core.jobs import flush as flush_mod
    flush_mod._tried.clear()
    use_job_model(monkeypatch, type("Said", (), {"chat": lambda self, m, **k: type(
        "R", (), {"text": '{"claims": []}', "tokens_in": 1, "tokens_out": 1})()})())
    asyncio.run(daemon_mod.Daemon(db, tick_s=0.01, log=lambda _m: None, loop=SCHEDULER_LOOP).serve(max_ticks=1))
    assert db.execute("SELECT COUNT(*) FROM runs WHERE job = 'curate'").fetchone()[0] == 2, "it ran again"
    assert len(history()) == 1, "a flush that went well is not a failure row"
    flush_mod._tried.clear()


def test_a_pressed_occurrence_and_the_jobs_own_due_skip_are_two_different_rows(db, fake_execute):
    """Reproduces the journey review's finding."""
    from datetime import datetime, timezone

    calls = fake_execute()
    at_time = "00:00"
    now = int(datetime(2026, 1, 2, 6, 0, tzinfo=timezone.utc).timestamp() * 1000)
    the_job = job(name="daily-task", every="day", at=at_time, tz="UTC")

    pressed_run_id = queue_mod.claim(db, the_job.name, now, queued=True, tapped=True)
    asyncio.run(tick(db, [the_job], now=now, last_beat_ms=None, loop=SCHEDULER_LOOP))

    assert len(calls) == 1, "the press itself must have run through the ordinary pipeline"

    pressed = queue_mod.state_of(db, the_job.name, now)
    assert pressed["id"] == pressed_run_id
    assert pressed["status"] == "ok", "the pressed occurrence itself did not settle ok"

    rows = [dict(r) for r in db.execute(
        "SELECT id, status, trace_id FROM job_runs WHERE job = ? ORDER BY id", (the_job.name,))]
    assert len(rows) == 2, rows
    most_recent = max(rows, key=lambda r: r["id"])
    assert most_recent["id"] != pressed_run_id, rows
    assert most_recent["status"] == "skipped" and most_recent["trace_id"] is None, (
        f"the row a 'most recent by id' poll would read is not the press's own: {rows}")


def test_a_poison_row_does_not_strand_the_rows_after_it(db, monkeypatch):
    """The poison row is FIRST in scheduled_for order; the rows after it are still recovered."""
    resumed: list[str] = []

    async def fake_resume(conn, trace_id, **kwargs):
        resumed.append(trace_id)
        return FakeOutcome(status="ok", trace_id=trace_id)

    def fake_plan(conn, trace_id):
        if trace_id == "trace-poison":
            raise RuntimeError("hook slot not registered")
        return type("P", (), {"resumable": True, "reason": "4 messages"})()

    monkeypatch.setattr("core.agent.loop.resume.resume_run", fake_resume)
    monkeypatch.setattr("core.agent.loop.replay.plan_resume", fake_plan)
    for when, trace in ((1, "trace-poison"), (2, "trace-good-a"), (3, "trace-good-b")):
        run_id = queue_mod.claim(db, "nightly", when)
        db.execute("UPDATE job_runs SET status = 'running', trace_id = ? WHERE id = ?",
                   (trace, run_id))
    db.commit()

    results = asyncio.run(recover(db, loop=SCHEDULER_LOOP))

    assert resumed == ["trace-good-a", "trace-good-b"]
    assert [r.status for r in results] == ["failed", "ok", "ok"]
    poisoned = queue_mod.state_of(db, "nightly", 1)
    assert poisoned["status"] == "failed" and "hook slot not registered" in poisoned["reason"]
    assert queue_mod.state_of(db, "nightly", 3)["status"] == "ok"


def test_a_recover_that_raises_does_not_stop_the_clock_starting(db, monkeypatch):
    from core.jobs.scheduler import daemon as daemon_mod

    ticks: list[bool] = []

    async def boom(conn, *, log=None, pulse=None, loop=None):
        raise sqlite3.OperationalError("database is locked")

    async def fake_tick(conn, jobs=None, *, now=None, log=None, last_beat_ms=None, pulse=None, loop=None):
        ticks.append(True)
        return []

    monkeypatch.setattr(daemon_mod, "recover", boom)
    monkeypatch.setattr(daemon_mod, "tick", fake_tick)
    monkeypatch.setattr(daemon_mod, "load_jobs", lambda: [])

    asyncio.run(daemon_mod.Daemon(db, tick_s=0.01, loop=SCHEDULER_LOOP).serve(max_ticks=1))

    assert ticks == [True], "the tick loop never started after a failed startup recover"


def test_a_row_that_cannot_be_settled_is_logged_as_left_running(db, monkeypatch):
    def fake_plan(conn, trace_id):
        raise RuntimeError("poisoned")

    def locked_finish(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr("core.agent.loop.replay.plan_resume", fake_plan)
    run_id = queue_mod.claim(db, "nightly", 1)
    db.execute("UPDATE job_runs SET status = 'running', trace_id = 't' WHERE id = ?", (run_id,))
    db.commit()
    monkeypatch.setattr(queue_mod, "finish", locked_finish)
    lines: list[str] = []

    results = asyncio.run(recover(db, log=lines.append, loop=SCHEDULER_LOOP))

    assert results == []
    assert any("could not settle nightly" in m and "left running" in m for m in lines)
    assert not any("abandoned" in m for m in lines)
    assert queue_mod.state_of(db, "nightly", 1)["status"] == "running"


def _no_waiting(monkeypatch):
    waited: list[float] = []

    async def sleep(seconds):
        if sys._getframe(1).f_globals.get("__name__") == "core.jobs.scheduler.daemon":  # the daemon's own waits, not another poller's
            waited.append(seconds)

    monkeypatch.setattr("core.jobs.scheduler.daemon.asyncio.sleep", sleep)
    return waited


def test_a_run_that_could_not_ask_the_sentinel_is_asked_again_a_few_times_beyond_its_own_attempts_with_growing_waits(db, fake_execute, monkeypatch):
    from core.jobs.scheduler import daemon as daemon_mod
    from core.security.turn import MintUnavailable

    waited = _no_waiting(monkeypatch)
    calls = fake_execute(raises=MintUnavailable("t was not minted a capability (the gateway could not be asked)"))
    claimed = queue_mod.claim(db, "nightly", 1)
    result = asyncio.run(run_job(db, job(max_attempts=1), 1, job_run_id=claimed, loop=SCHEDULER_LOOP))
    assert len(calls) == 1 + len(daemon_mod.MINT_RETRY_WAITS_S), "one attempt, and three more because nothing ran"
    assert waited == list(daemon_mod.MINT_RETRY_WAITS_S)
    assert result.status == "failed" and result.reason == daemon_mod.NOT_REACHED


def test_a_run_that_could_not_ask_the_sentinel_runs_when_it_comes_back(db, monkeypatch):
    from core.security.turn import MintUnavailable

    _no_waiting(monkeypatch)
    answers = [MintUnavailable("down"), FakeOutcome(output="done")]

    async def fake(conn, request, **kwargs):
        got = answers.pop(0)
        if isinstance(got, Exception):
            raise got
        return got

    monkeypatch.setattr("core.agent.loop.run.execute_task", fake)
    claimed = queue_mod.claim(db, "nightly", 1)
    assert asyncio.run(run_job(db, job(max_attempts=1), 1, job_run_id=claimed, loop=SCHEDULER_LOOP)).status == "ok"
    assert queue_mod.state_of(db, "nightly", 1)["attempt"] == 2


def test_a_real_refusal_from_the_sentinel_is_never_asked_again(db, fake_execute, monkeypatch):
    from core.security.turn import MintRefused

    waited = _no_waiting(monkeypatch)
    calls = fake_execute(raises=MintRefused("t was not minted a capability (the policy would not allow it)"))
    claimed = queue_mod.claim(db, "nightly", 1)
    assert asyncio.run(run_job(db, job(max_attempts=1), 1, job_run_id=claimed, loop=SCHEDULER_LOOP)).status == "failed"
    assert len(calls) == 1 and waited == []


def test_begin_turn_tells_a_sentinel_that_is_not_there_from_one_that_said_no(monkeypatch):
    from core.security import turn as turn_mod

    monkeypatch.setenv("OPENASSIST_GATEWAY_TOKEN", "t")
    monkeypatch.setattr(turn_mod, "_post", lambda *a, **k: {})
    with pytest.raises(turn_mod.MintUnavailable):
        turn_mod.begin_turn("t-1")
    monkeypatch.setattr(turn_mod, "_post", lambda *a, **k: {"error": "no"})
    with pytest.raises(turn_mod.MintRefused) as caught:
        turn_mod.begin_turn("t-1")
    assert not isinstance(caught.value, turn_mod.MintUnavailable)


# The pulse is written at the top of the loop, so a clock that runs several jobs in one tick (or one job
# attempted three times) is silent for the sum of them.


def _run_log(monkeypatch, events, *steps):
    """The run pipeline, noting each entry in `events` beside the pulses. A step that is an exception is raised; the last one repeats."""
    entered: list = []

    async def fake(conn, request, **kwargs):
        events.append(f"run {request.job}")
        entered.append(request)
        step = steps[min(len(entered) - 1, len(steps) - 1)]
        if isinstance(step, BaseException):
            raise step
        return step

    monkeypatch.setattr("core.agent.loop.run.execute_task", fake)


def test_a_tick_beats_between_the_occurrences_it_runs_for_being_due(db, monkeypatch):
    events: list[str] = []
    _run_log(monkeypatch, events, FakeOutcome())
    jobs = [job(name=name, at="00:00", catch_up_grace_min=24 * 60) for name in ("a", "b")]

    asyncio.run(tick(db, jobs, pulse=lambda: events.append("pulse"), loop=SCHEDULER_LOOP))

    assert [e.split()[0] for e in events][:3] == ["run", "pulse", "run"], events


def test_a_tick_beats_between_the_occurrences_it_runs_for_being_pressed(db, monkeypatch):
    events: list[str] = []
    _run_log(monkeypatch, events, FakeOutcome())
    jobs = [job(name=name, catch_up_grace_min=1) for name in ("a", "b")]
    now = _this_afternoon()
    for offset, name in enumerate(("a", "b")):
        queue_mod.claim(db, name, now + offset, queued=True, tapped=True)

    asyncio.run(tick(db, jobs, now=now, last_beat_ms=None, pulse=lambda: events.append("pulse"), loop=SCHEDULER_LOOP))

    assert [e.split()[0] for e in events][:3] == ["run", "pulse", "run"], events


def test_a_job_attempted_again_beats_between_its_attempts(db, monkeypatch):
    events: list[str] = []
    _run_log(monkeypatch, events, RuntimeError("the model server was not up"))
    claimed = queue_mod.claim(db, "nightly", 1)

    asyncio.run(run_job(db, job(max_attempts=3), 1, job_run_id=claimed, pulse=lambda: events.append("pulse"), loop=SCHEDULER_LOOP))

    assert events == ["run nightly", "pulse", "run nightly", "pulse", "run nightly"]


def test_a_run_waiting_for_the_sentinel_beats_between_its_asks(db, monkeypatch):
    from core.jobs.scheduler import daemon as daemon_mod
    from core.security.turn import MintUnavailable

    events: list[str] = []
    _no_waiting(monkeypatch)
    _run_log(monkeypatch, events, MintUnavailable("down"))
    claimed = queue_mod.claim(db, "nightly", 1)

    asyncio.run(run_job(db, job(max_attempts=1), 1, job_run_id=claimed, pulse=lambda: events.append("pulse"), loop=SCHEDULER_LOOP))

    asked = 1 + len(daemon_mod.MINT_RETRY_WAITS_S)
    assert events == (["run nightly", "pulse"] * asked)[:-1]


def test_a_job_that_goes_right_the_first_time_beats_nothing_of_its_own(db, fake_execute):
    fake_execute()
    claimed = queue_mod.claim(db, "nightly", 1)
    beats: list[int] = []

    asyncio.run(run_job(db, job(max_attempts=3), 1, job_run_id=claimed, pulse=lambda: beats.append(1), loop=SCHEDULER_LOOP))

    assert beats == []


def test_a_job_that_came_due_while_a_long_one_held_the_loop_still_runs_on_the_next_pass(db, monkeypatch):
    """The beats inside a pass keep the self-watch from reading a busy loop as a stopped one."""
    from datetime import datetime, timezone

    from core.jobs.scheduler import daemon as daemon_mod

    clock = [int(datetime(2026, 1, 2, 7, 0, 10, tzinfo=timezone.utc).timestamp() * 1000)]
    born = clock[0] - 11 * 60_000
    ran: list[str] = []

    async def fake_execute(conn, request, **kwargs):
        ran.append(request.job)
        if request.job == "shipped":
            clock[0] += 12 * 60_000                                       # the shipped job runs until 07:12
        return FakeOutcome()

    async def fake_recover(conn, *, log=None, pulse=None, loop=None):
        return []

    async def no_watch(conn, **kwargs):
        return []

    schedule = [job(name="shipped", at="07:00", tz="UTC", catch_up_grace_min=1200, created_ms=born),
                job(name="owner-task", at="07:05", tz="UTC", catch_up_grace_min=5, created_ms=born)]
    monkeypatch.setattr(daemon_mod, "now_ms", lambda: clock[0])
    monkeypatch.setattr(daemon_mod.liveness, "now_ms", lambda: clock[0])
    monkeypatch.setattr("core.agent.loop.run.execute_task", fake_execute)
    monkeypatch.setattr(daemon_mod, "recover", fake_recover)
    monkeypatch.setattr(daemon_mod, "load_jobs", lambda: [])
    monkeypatch.setattr(daemon_mod, "running_jobs", lambda *a, **k: schedule)
    monkeypatch.setattr(daemon_mod.builtin_mod, "flush_idle", lambda conn: None)
    monkeypatch.setattr(daemon_mod, "run_watch_step", no_watch)
    monkeypatch.setattr(daemon_mod, "run_index_step", lambda conn, **kw: None)

    asyncio.run(daemon_mod.Daemon(db, tick_s=0.01, log=lambda _m: None, loop=SCHEDULER_LOOP).serve(max_ticks=2))

    assert ran == ["shipped", "owner-task"]


def test_the_pulse_the_last_process_left_is_still_the_first_passs_anchor_after_a_recovery_that_beats(db, monkeypatch):
    """The beats a recovery writes replace the stored pulse."""
    from core.jobs.scheduler import daemon as daemon_mod

    left_by_the_last_process = 1_000
    liveness.beat(db, jobs=0, tick_s=20, started_ms=1)
    db.execute("UPDATE scheduler_pulse SET beat_ms = ?, anchor_ms = ? WHERE id = 1", (left_by_the_last_process,) * 2)
    db.commit()
    handed: list = []
    anchors: list = []

    async def fake_recover(conn, *, log=None, pulse=None, loop=None):
        handed.append(pulse)
        pulse()

    async def fake_tick(conn, jobs=None, *, now=None, log=None, last_beat_ms=None, pulse=None, loop=None):
        anchors.append(last_beat_ms)
        return []

    monkeypatch.setattr(daemon_mod, "recover", fake_recover)
    monkeypatch.setattr(daemon_mod, "tick", fake_tick)
    monkeypatch.setattr(daemon_mod, "load_jobs", lambda: [])

    asyncio.run(daemon_mod.Daemon(db, tick_s=0.01, log=lambda _m: None, loop=SCHEDULER_LOOP).serve(max_ticks=1))

    assert callable(handed[0]), "the clock hands recovery its pulse"
    assert liveness.last_beat(db) > left_by_the_last_process, "and the pulse was written"
    assert anchors == [left_by_the_last_process]


def test_a_beat_a_job_left_between_its_occurrences_is_not_the_anchor_a_restart_wakes_from(db, monkeypatch):
    """The process died after a long job: its last beat is from that job's end."""
    from core.jobs.scheduler import daemon as daemon_mod

    liveness.beat(db, jobs=0, tick_s=20, started_ms=1)
    db.execute("UPDATE scheduler_pulse SET beat_ms = ?, anchor_ms = ? WHERE id = 1", (9_000, 1_000))
    db.commit()
    anchors: list = []

    async def fake_tick(conn, jobs=None, *, now=None, log=None, last_beat_ms=None, pulse=None, loop=None):
        anchors.append(last_beat_ms)
        return []

    async def fake_recover(conn, *, log=None, pulse=None, loop=None):
        pulse()

    monkeypatch.setattr(daemon_mod, "recover", fake_recover)
    monkeypatch.setattr(daemon_mod, "tick", fake_tick)
    monkeypatch.setattr(daemon_mod, "load_jobs", lambda: [])

    asyncio.run(daemon_mod.Daemon(db, tick_s=0.01, log=lambda _m: None, loop=SCHEDULER_LOOP).serve(max_ticks=1))

    assert anchors == [1_000]


def test_the_clock_hands_the_tick_a_pulse_that_writes_the_heartbeat_it_writes_at_the_top_of_its_loop(db, monkeypatch):
    from core.jobs.scheduler import daemon as daemon_mod

    handed: list = []
    beats: list[dict] = []

    async def fake_tick(conn, jobs=None, *, now=None, log=None, last_beat_ms=None, pulse=None, loop=None):
        handed.append(pulse)
        return []

    async def fake_recover(conn, *, log=None, pulse=None, loop=None):
        return []

    monkeypatch.setattr(daemon_mod, "tick", fake_tick)
    monkeypatch.setattr(daemon_mod, "recover", fake_recover)
    monkeypatch.setattr(daemon_mod, "load_jobs", lambda: [])
    monkeypatch.setattr(daemon_mod.liveness, "beat", lambda conn, **kw: beats.append(kw))

    asyncio.run(daemon_mod.Daemon(db, tick_s=0.01, log=lambda _m: None, loop=SCHEDULER_LOOP).serve(max_ticks=1))
    written = len(beats)
    handed[0]()

    assert len(beats) == written + 1 and beats[-1] == {**beats[0], "anchor": False}, "the tick's pulse is the loop's own heartbeat, and not its anchor"

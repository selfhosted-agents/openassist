"""A job tapped "Run now" must not run inside the process that took the press."""

from __future__ import annotations

import pytest

from pathlib import Path
from core.agent.loop.bootstrap import SCHEDULER_LOOP

ROOT = Path(__file__).resolve().parent.parent.parent


@pytest.fixture(autouse=True)
def _a_clock_is_watching(monkeypatch):
    """A press is refused where nothing would sweep the row, which is right and is its own test."""
    monkeypatch.setenv("OPENASSIST_SCHEDULER", "1")


def test_nothing_under_the_scheduler_starts_a_process_any_more():
    """The successor to the four argv pins."""
    offenders = []
    for path in (ROOT / "core" / "jobs" / "scheduler").glob("*.py"):
        text = path.read_text(encoding="utf-8")
        for needle in ("subprocess", "threading.Thread", "os.fork"):
            if needle in text:
                offenders.append(f"{path.name}: {needle}")
    assert not offenders, f"{offenders} — the scheduler starts something. A job runs on the clock's own pass now"


def _some_job_name() -> str:
    from core.jobs.scheduler.schedule import running_jobs

    # A job that can be pressed now: a connector job with nothing connected is off the list.
    jobs = running_jobs()
    assert jobs, "the schedule has no jobs, so this test would pass vacuously"
    return jobs[0].name


def test_a_press_leaves_a_queued_row_and_starts_nothing(db_conn, monkeypatch, no_spawn):
    """What a press IS now. The row is the request; the clock is the runner."""
    from core.jobs.scheduler import queue as queue_mod

    monkeypatch.setattr(queue_mod, "_kick_the_clock", lambda: None)
    name = _some_job_name()

    job_run_id, _when = queue_mod.start_now(db_conn, name, tapped=True)

    row = db_conn.execute("SELECT job, status, tapped FROM job_runs WHERE id = ?",
                          (job_run_id,)).fetchone()
    assert row["job"] == name
    assert row["status"] == "queued", (
        f"the press marked the row {row['status']!r} — a row nobody is running that says "
        f"running is a job the sweep will never pick up and the next press will refuse")
    assert row["tapped"] == 1
    assert len(no_spawn) == 0, 'the press started something after all'


def test_a_press_with_no_clock_to_sweep_it_is_refused(db_conn, monkeypatch):
    """The narrowing the row shape introduced, and it is owner-visible."""
    from core.jobs.scheduler import queue as queue_mod

    monkeypatch.setattr(queue_mod, "_kick_the_clock", lambda: None)
    monkeypatch.delenv("OPENASSIST_SCHEDULER", raising=False)
    monkeypatch.setattr(queue_mod, "_a_clock_is_watching", lambda: False)

    with pytest.raises(RuntimeError) as refused:
        queue_mod.start_now(db_conn, _some_job_name(), tapped=True)

    assert "no clock" in str(refused.value), str(refused.value)
    assert db_conn.execute("SELECT COUNT(*) FROM job_runs").fetchone()[0] == 0, 'a refused press still left a row'


def test_the_clock_sweeps_what_was_pressed_before_it_walks_what_is_due(db_conn, monkeypatch):
    """The ORDER, through `tick` rather than by calling the sweep directly."""
    import asyncio

    from core.jobs.scheduler import daemon as daemon_mod, queue as queue_mod
    from core.jobs.scheduler.schedule import load_jobs

    monkeypatch.setattr(queue_mod, "_kick_the_clock", lambda: None)
    name = _some_job_name()
    job_run_id, _when = queue_mod.start_now(db_conn, name, tapped=True)

    ran: list = []

    async def _fake_run(conn, job, _scheduled_for, **kw):
        ran.append(job.name)
        queue_mod.finish(conn, job_run_id, "ok")
        return None

    monkeypatch.setattr(daemon_mod, "run_job", _fake_run)
    asyncio.run(daemon_mod.tick(db_conn, load_jobs(), loop=SCHEDULER_LOOP))

    assert name in ran, f"the tick never swept the pressed row: {ran}"
    assert ran[0] == name, f'the due walk went first and the press queued behind it: {ran}.'
    assert db_conn.execute("SELECT status FROM job_runs WHERE id = ?",
                           (job_run_id,)).fetchone()["status"] != "queued", (
        "the row is still queued after a full tick")


def test_a_model_press_is_recorded_as_a_model_press(db_conn, monkeypatch):
    """`tapped=0` is what an authored task's "asks first" checkbox reads."""
    from core.jobs.scheduler import queue as queue_mod

    monkeypatch.setattr(queue_mod, "_kick_the_clock", lambda: None)
    job_run_id, _when = queue_mod.start_now(db_conn, _some_job_name(), tapped=False)

    assert db_conn.execute("SELECT tapped FROM job_runs WHERE id = ?",
                           (job_run_id,)).fetchone()["tapped"] == 0


def test_the_sweep_runs_what_was_pressed_and_is_told_who_pressed_it(db_conn, monkeypatch):
    """The other half of the handover: the runner reads the answer off the row."""
    import asyncio

    from core.jobs.scheduler import daemon as daemon_mod, queue as queue_mod
    from core.jobs.scheduler.schedule import load_jobs

    monkeypatch.setattr(queue_mod, "_kick_the_clock", lambda: None)
    name = _some_job_name()
    job_run_id, _when = queue_mod.start_now(db_conn, name, tapped=False)

    seen: list = []

    async def fake_run_job(conn, job, scheduled_for, *, job_run_id, on_event=None,
                           log=None, tapped=False, pulse=None, loop=None):
        seen.append((job.name, job_run_id, tapped))
        return None

    monkeypatch.setattr(daemon_mod, "run_job", fake_run_job)
    asyncio.run(daemon_mod._run_what_was_pressed(db_conn, load_jobs(), lambda *_a: None, loop=SCHEDULER_LOOP))

    assert seen == [(name, job_run_id, False)], seen
    assert db_conn.execute("SELECT status FROM job_runs WHERE id = ?",
                           (job_run_id,)).fetchone()["status"] == "running", (
        "the sweep left the row queued, so the next pass runs it again")


def test_a_second_press_is_refused_while_one_is_queued(db_conn, monkeypatch):
    """The refusal used to look for a `running` row."""
    import pytest

    from core.jobs.scheduler import queue as queue_mod

    monkeypatch.setattr(queue_mod, "_kick_the_clock", lambda: None)
    name = _some_job_name()
    queue_mod.start_now(db_conn, name, tapped=True)

    with pytest.raises(RuntimeError, match="queued|running"):
        queue_mod.start_now(db_conn, name, tapped=True)


def test_a_job_that_left_the_schedule_does_not_hold_the_queue(db_conn, monkeypatch):
    """A queued occurrence nobody can run is a Run-now button that stays refused until somebody reads the table."""
    import asyncio

    from core.jobs.scheduler import daemon as daemon_mod, queue as queue_mod

    monkeypatch.setattr(queue_mod, "_kick_the_clock", lambda: None)
    job_run_id, _when = queue_mod.start_now(db_conn, _some_job_name(), tapped=True)

    asyncio.run(daemon_mod._run_what_was_pressed(db_conn, [], lambda *_a: None, loop=SCHEDULER_LOOP))

    assert db_conn.execute("SELECT status FROM job_runs WHERE id = ?",
                           (job_run_id,)).fetchone()["status"] == "failed"

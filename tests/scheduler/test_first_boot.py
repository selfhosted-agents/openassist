"""A fresh install owes nothing from before it existed: the shipped jobs are born at the first boot."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path

from core.agent.loop.bootstrap import SCHEDULER_LOOP
from core.db import migrate as migrations
from core.jobs.scheduler.daemon import tick
from core.jobs.scheduler.schedule import Job, born_at, load_jobs, occurrences_due

SHIPPED = Path(__file__).resolve().parents[2] / "config" / "schedule.json"
#: A Monday, a few seconds into the 10 o'clock minute: Sunday's weekly slot is a day behind it.
FIRST_BOOT = int(datetime(2026, 12, 28, 10, 0, 7, tzinfo=timezone.utc).timestamp() * 1000)
NOW = FIRST_BOOT + 20_000


def booted_at(db, moment: int) -> int:
    db.execute("UPDATE schema_version SET applied_at = ?", (moment,))
    db.commit()
    return migrations.first_applied_ms(db)


def test_the_database_says_when_it_was_first_built(db):
    db.execute("UPDATE schema_version SET applied_at = applied_at + 1000 WHERE version > 1")
    db.execute("UPDATE schema_version SET applied_at = ? WHERE version = 1", (FIRST_BOOT,))
    db.commit()
    assert migrations.first_applied_ms(db) == FIRST_BOOT
    db.execute("DELETE FROM schema_version")
    assert migrations.first_applied_ms(db) is None


def test_a_fresh_install_owes_no_slot_from_before_its_first_boot(db):
    jobs = [job for job in load_jobs(SHIPPED) if job.enabled]
    assert occurrences_due(jobs, NOW, last_beat_ms=None), "control: unborn, the shipped jobs owe slots from before the install"

    born = born_at(jobs, booted_at(db, FIRST_BOOT), not_after=NOW)
    assert occurrences_due(born, NOW, last_beat_ms=None) == []

    results = asyncio.run(tick(db, born, now=NOW, last_beat_ms=None, loop=SCHEDULER_LOOP))
    assert results == [] and db.execute("SELECT COUNT(*) FROM job_runs").fetchone()[0] == 0, "no row for History to show"


def test_a_job_that_already_has_a_birth_keeps_it_and_a_database_with_no_stamp_changes_nothing(db):
    task = Job(box="console", name="mine", task="x", every="day", at="07:00", tz="UTC", created_ms=5)
    shipped = Job(box="console", name="shipped", task="x", every="day", at="07:00", tz="UTC")
    assert [j.created_ms for j in born_at([task, shipped], FIRST_BOOT, not_after=NOW)] == [5, FIRST_BOOT]
    assert born_at([task, shipped], None, not_after=NOW) == [task, shipped]


def test_the_first_slot_after_the_boot_is_still_owed(db):
    job = Job(box="console", name="daily", task="x", every="day", at="11:00", tz="UTC", catch_up_grace_min=60)
    [born] = born_at([job], booted_at(db, FIRST_BOOT), not_after=NOW)
    [due] = occurrences_due([born], FIRST_BOOT + 3_600_000 + 30_000, last_beat_ms=None)
    assert due.scheduled_for == int(datetime(2026, 12, 28, 11, 0, tzinfo=timezone.utc).timestamp() * 1000)


def test_a_first_boot_moved_into_the_future_cannot_silence_a_job_due_after_the_scheduler_started(db):
    """SECURITY: `schema_version` is in the agent-writable state database. A stamp planted in the future is held to the daemon's own
    start, so an occurrence due after the scheduler started still runs."""
    job = Job(box="console", name="daily", task="x", every="day", at="11:00", tz="UTC", catch_up_grace_min=60)
    started = FIRST_BOOT
    [born] = born_at([job], booted_at(db, FIRST_BOOT + 30 * 86_400_000), not_after=started)
    assert born.created_ms == started
    [due] = occurrences_due([born], FIRST_BOOT + 3_600_000 + 30_000, last_beat_ms=None)
    assert due.scheduled_for == int(datetime(2026, 12, 28, 11, 0, tzinfo=timezone.utc).timestamp() * 1000)


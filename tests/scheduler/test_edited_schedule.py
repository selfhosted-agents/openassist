"""A task's schedule changed on its page after it ran today: what the clock does next, and what the page says it will do."""

from __future__ import annotations

import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.api.v1 import owner as owner_route
from core.jobs.scheduler import authored, daemon
from core.jobs.scheduler import schedule as schedule_mod
from core.jobs.scheduler.schedule import load_jobs
from core.settings import tz as tz_mod
from core.tools import overlay as overlay_mod
from core.views import reads
from core.views.reads import schedule as schedule_read
from tests.doubles import fresh_db

LA = "America/Los_Angeles"


def at(iso: str, tz: str = LA) -> int:
    return int(datetime.fromisoformat(iso).replace(tzinfo=ZoneInfo(tz)).timestamp() * 1000)


class Clock:
    """The console and the clock's own pass, both at one moment, over one task that runs every day at 07:00."""

    def __init__(self, tmp_path, monkeypatch) -> None:
        self.patch, self.ran = monkeypatch, []
        monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
        monkeypatch.setenv("OPENASSIST_API_TOKEN", "edit-token")
        self.owner_moves_to(LA)
        self.conn = fresh_db(tmp_path / "openassist.db")
        self.door = TestClient(create_app(tmp_path / "openassist.db"))
        self.door.headers["Authorization"] = "Bearer edit-token"
        self.now("2026-11-10T12:00")
        authored.create(name="brief", task="the morning brief", every="day", at="07:00", tz=tz_mod.OWNER)
        overlay_mod.write_key("schedule", "brief", True, nest="jobs")

        async def fake_run(conn, job, scheduled_for, **_kw):
            self.ran.append(scheduled_for)
            return daemon.JobResult(job.name, scheduled_for, "ok")

        monkeypatch.setattr(daemon, "run_job", fake_run)

    def now(self, iso: str, tz: str = LA) -> None:
        self.ms = at(iso, tz)
        for module in (authored, owner_route, schedule_read, schedule_mod):
            self.patch.setattr(module, "now_ms", lambda: self.ms)

    def owner_moves_to(self, zone: str) -> None:
        self.patch.setattr(tz_mod.job_mod, "owner_zone", lambda: ZoneInfo(zone))

    def edit(self, **fields) -> None:
        answer = self.door.put("/api/v1/schedule/jobs/brief", json=fields)
        assert answer.status_code == 200, answer.text

    def tick(self, iso: str, tz: str = LA) -> list[int]:
        """What one pass at this moment ran."""
        self.now(iso, tz)
        before = len(self.ran)
        jobs = [job for job in load_jobs() if job.name == "brief"]
        asyncio.run(daemon.tick(self.conn, jobs, now=self.ms, last_beat_ms=self.ms - 20_000, loop=None))
        return self.ran[before:]

    def page(self) -> int:
        read = reads.schedule_dict(self.conn)
        assert read["error"] is None
        shown = next(job for job in read["jobs"] if job["name"] == "brief")["next_ms"]
        assert min(row["at_ms"] for row in read["upcoming"] if row["job"] == "brief") == shown
        return shown


@pytest.fixture
def clock(tmp_path, monkeypatch) -> Clock:
    clock = Clock(tmp_path, monkeypatch)
    assert clock.tick("2026-11-16T07:01") == [at("2026-11-16T07:00")]
    return clock


def test_a_time_changed_to_later_today_runs_today_as_the_page_says(clock):
    clock.now("2026-11-16T14:50")
    clock.edit(at="15:00")
    assert clock.page() == at("2026-11-16T15:00")
    assert clock.tick("2026-11-16T15:01") == [at("2026-11-16T15:00")]
    assert clock.tick("2026-11-16T15:02") == [], "once"
    assert clock.tick("2026-11-17T15:01") == [at("2026-11-17T15:00")]


def test_changing_it_back_to_the_time_it_was_made_with_counts_as_a_change(clock):
    clock.now("2026-11-16T08:00")
    clock.edit(at="06:00")
    assert clock.tick("2026-11-17T06:01") == [at("2026-11-17T06:00")]
    clock.now("2026-11-17T06:30")
    clock.edit(at="07:00")
    assert clock.page() == at("2026-11-17T07:00")
    assert clock.tick("2026-11-17T07:01") == [at("2026-11-17T07:00")]


def test_a_time_changed_to_one_already_gone_today_waits_for_tomorrow_as_the_page_says(clock):
    clock.now("2026-11-16T14:50")
    clock.edit(at="14:00")
    assert clock.page() == at("2026-11-17T14:00")
    assert clock.tick("2026-11-16T14:51") == []
    assert clock.tick("2026-11-17T14:01") == [at("2026-11-17T14:00")]


def test_saving_the_schedule_it_already_has_is_not_a_change(clock):
    clock.now("2026-11-17T07:00:30")
    clock.edit(at="07:00")
    assert clock.tick("2026-11-17T07:01") == [at("2026-11-17T07:00")], "the run that was due is still owed"


@pytest.mark.parametrize("fields", [{"every": "weekday"}, {"tz": LA}])
def test_a_change_that_leaves_the_due_run_where_it_was_does_not_drop_it(clock, fields):
    clock.now("2026-11-17T07:00:10")
    clock.edit(**fields)
    assert clock.tick("2026-11-17T07:01") == [at("2026-11-17T07:00")]
    assert clock.page() == at("2026-11-18T07:00")
    assert clock.tick("2026-11-17T07:02") == [], "once"


def test_a_change_made_while_the_clock_was_ahead_does_not_stop_the_task(clock):
    clock.now("2030-01-01T09:00")
    clock.edit(at="08:00")
    clock.now("2026-11-17T07:30")
    assert clock.page() == at("2026-11-17T08:00")
    assert clock.tick("2026-11-17T08:01") == [at("2026-11-17T08:00")]
    clock.edit(at="08:00")
    assert clock.tick("2026-11-18T08:01") == [at("2026-11-18T08:00")]


def test_a_clock_set_back_an_hour_after_a_change_leaves_the_page_and_the_clock_agreed(clock):
    clock.now("2026-11-17T10:00")
    clock.edit(at="09:30")
    clock.now("2026-11-17T09:20")
    assert clock.page() == at("2026-11-17T09:30")
    assert clock.tick("2026-11-17T09:31") == [at("2026-11-17T09:30")]
    assert clock.tick("2026-11-17T10:01") == [], "once"


def test_a_newest_run_years_ahead_ends_the_search_for_the_next(clock):
    """A clock that was years ahead took a slot there: there is no next run to name, and no walk through every day to it."""
    job = next(job for job in load_jobs() if job.name == "brief")
    assert schedule_mod.next_run(job, clock.ms, 10**18) is None
    assert schedule_mod.next_run(job, clock.ms, at("2030-01-01T07:00")) is None


@pytest.mark.parametrize("edited", [False, True])
def test_a_zone_that_moves_still_does_not_run_today_twice_and_the_page_knows(clock, edited):
    """07:00 in Los Angeles ran; in Honolulu 07:00 is still ahead the same day, and it is the run that day already had."""
    if edited:
        clock.now("2026-11-14T12:00")
        clock.edit(at="07:30")
        clock.edit(at="07:00")
    clock.owner_moves_to("Pacific/Honolulu")
    clock.now("2026-11-16T06:30", "Pacific/Honolulu")
    assert clock.page() == at("2026-11-17T07:00", "Pacific/Honolulu")
    assert clock.tick("2026-11-16T07:01", "Pacific/Honolulu") == []
    assert clock.tick("2026-11-17T07:01", "Pacific/Honolulu") == [at("2026-11-17T07:00", "Pacific/Honolulu")]


def test_a_deleted_task_leaves_no_record_of_its_edits(clock):
    clock.edit(at="15:00")
    assert "brief" in overlay_mod.read("schedule")["edited"]
    assert clock.door.delete("/api/v1/schedule/tasks/brief").status_code == 200
    assert "edited" not in overlay_mod.read("schedule")

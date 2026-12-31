"""The nightly pass runs in the owner's night: `curate` ships on the owner's zone, so Today's card (22:00 to 07:00 on the owner's clock) always holds its run."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.jobs.scheduler import job as job_mod
from core.jobs.scheduler.schedule import load_jobs, next_after
from core.settings import tz as tz_mod
from core.tools import overlay as overlay_mod
from core.views.reads import slept
from tests.doubles import fresh_db

#: Zones the shipped UTC run never reached the night of: Pacific, India, Japan, Australia.
FAR = ("America/Los_Angeles", "Asia/Kolkata", "Asia/Tokyo", "Australia/Sydney")
HOUR = 3_600_000


def ms(*parts: int) -> int:
    return int(datetime(*parts, tzinfo=UTC).timestamp() * 1000)


@pytest.fixture
def owner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """An install in `tmp_path`, and a way to move the owner's zone as Settings does."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("OPENASSIST_TZ", raising=False)
    monkeypatch.delenv("OPENASSIST_SCHEDULE_OVERLAY", raising=False)
    tz_mod._TZ_CACHE.clear()

    def move(name: str) -> None:
        monkeypatch.setattr(tz_mod, "owner_zone", lambda: tz_mod.ZoneInfo(name))
        monkeypatch.setattr(job_mod, "owner_zone", lambda: tz_mod.ZoneInfo(name))
    return move


def curate(path: str | None = None) -> job_mod.Job:
    return next(job for job in load_jobs(path) if job.name == "curate")


@pytest.mark.parametrize("zone", FAR)
@pytest.mark.parametrize("now", [ms(2026, 1, 15, 12), ms(2026, 7, 15, 12), ms(2026, 12, 31, 23)])
def test_the_next_run_falls_inside_the_night_the_card_covers(owner, zone, now):
    owner(zone)
    job = curate()
    run = next_after(job, now)
    assert run is not None
    mine = tz_mod.ZoneInfo(zone)
    begin, end = slept.night(mine, run + HOUR)          # the night is the owner's, whatever zone the job says
    assert begin <= run <= end, f"{zone}: the run at {datetime.fromtimestamp(run / 1000, mine)} is outside {begin}..{end}"
    assert datetime.fromtimestamp(run / 1000, mine).strftime("%H:%M") == "03:00"


@pytest.mark.parametrize("zone", FAR)
def test_control_the_old_utc_run_was_outside_the_night_in_those_zones(owner, zone):
    """What the shipped schedule did before: 03:00 UTC is not in the owner's 22:00 to 07:00 there."""
    owner(zone)
    shipped = next(e for e in json.loads(job_mod.schedule_path().read_text())["jobs"] if e["name"] == "curate")
    old = job_mod.Job.from_dict({**shipped, "tz": "UTC"})
    run = next_after(old, ms(2026, 7, 15, 12))
    begin, end = slept.night(tz_mod.ZoneInfo(zone), run + HOUR)
    assert not begin <= run <= end


def test_an_install_on_the_shipped_schedule_follows_the_owners_zone_and_one_the_owner_changed_stays(owner, tmp_path, monkeypatch):
    """The shipped file is read at every load and the overlay holds only what the owner changed, so a row the owner never touched moves with the
    shipped default (nothing was copied into the install), and a cadence the owner saved is theirs. A save of the shipped value drops the overlay."""
    fresh_db(tmp_path / "openassist.db").close()
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "zone-token")
    door = TestClient(create_app(tmp_path / "openassist.db"))
    door.headers["Authorization"] = "Bearer zone-token"

    owner("Asia/Tokyo")
    assert not (tmp_path / "schedule-overrides.json").exists(), "an install nobody changed holds no overlay"
    untouched = curate()
    assert (untouched.at, untouched.tz, untouched.zone_name) == ("03:00", "owner", "Asia/Tokyo")
    assert untouched.when_text == "every day at 03:00 Asia/Tokyo"
    owner("Europe/Berlin")
    assert curate().zone_name == "Europe/Berlin", "the row follows Settings when the zone moves"

    assert door.put("/api/v1/schedule/jobs/curate", json={"at": "04:30", "tz": "UTC"}).status_code == 200
    owner("Asia/Tokyo")
    changed = curate()
    assert (changed.at, changed.tz, changed.zone_name) == ("04:30", "UTC", "UTC"), "a schedule the owner changed stays"

    assert door.put("/api/v1/schedule/jobs/curate", json={"at": "03:00", "tz": "owner"}).status_code == 200
    assert (overlay_mod.read("schedule").get("cadence") or {}).get("curate") is None
    assert curate().zone_name == "Asia/Tokyo"


def test_the_shipped_file_names_the_owners_zone_for_curate_and_no_other_job_moved():
    shipped = {job.name: job for job in load_jobs("config/schedule.json")}
    assert (shipped["curate"].at, shipped["curate"].tz) == ("03:00", job_mod.OWNER_TZ)
    assert {name: job.tz for name, job in shipped.items() if name != "curate"} == {name: "UTC" for name in shipped if name != "curate"}

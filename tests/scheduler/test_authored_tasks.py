"""Standing tasks the owner writes — and the four rails that keep one from being a rail."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from core.jobs.scheduler import authored
from core.jobs.scheduler import job as job_mod
from core.jobs.scheduler.schedule import (
    InvalidJob,
    load_jobs,
    next_after,
    occurrences_due,
    previous_due,
)
from core.tools import overlay as overlay_mod
from core.types import Caps, now_ms
from tests.security.attacks import attack
from tests.doubles import a_model_runs_tasks, fresh_db
from core.agent.loop.bootstrap import SCHEDULER_LOOP


@pytest.fixture(autouse=True)
def _a_clock_is_watching(monkeypatch):
    """A press is refused where nothing would sweep the row, which is right and is its own test."""
    monkeypatch.setenv("OPENASSIST_SCHEDULER", "1")


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    return tmp_path / authored.STORE


def _task(**over):
    return {"name": "weekly_roundup", "task": "Say what changed this week.",
            "tz": "America/Los_Angeles", "box": "console", "ns": "work", **over}


def test_a_written_task_arrives_switched_off_and_reaches_the_schedule(store: Path) -> None:
    """Creating is not authorising, and the schedule still has to see it."""
    job = authored.create(**_task(enabled=True))

    assert job.handler == ""          # an authored task is an agent run, never code

    # AS THE SCHEDULER SEES IT, not as `create` chose to describe it.
    scheduled = {j.name: j for j in load_jobs()}["weekly_roundup"]
    assert scheduled.enabled is False
    # Local unless the user says otherwise. `allow_cloud` IS choosable at creation — that is the
    # memo's own answer — so what is pinned is the default, not a refusal.
    assert scheduled.allow_cloud is False

    # And the one lever still reaches it, or "creating is not authorising" would mean
    # "creating is useless".
    overlay_mod.write_key("schedule", "weekly_roundup", True, nest="jobs")
    assert {j.name: j for j in load_jobs()}["weekly_roundup"].enabled is True


def test_a_task_can_never_carry_a_handler_however_it_is_asked(store: Path) -> None:
    """The rail that stops a text field choosing code."""
    authored.create(**_task(handler="briefing"))
    on_disk = json.loads(store.read_text())["tasks"][0]
    assert on_disk["handler"] == ""

    store.write_text(json.dumps({"tasks": [{**_task(), "handler": "curate"}]}))
    assert [j.handler for j in authored.tasks()] == [""]


def test_a_task_may_not_take_the_name_of_a_job_this_build_ships(store: Path) -> None:
    """The queue is keyed on (job, occurrence), so a name is an identifier."""
    with pytest.raises(authored.TaskRefused, match="ships"):
        authored.create(**_task(name="curate"))


def test_a_broken_store_costs_only_the_tasks_in_it(store: Path) -> None:
    """This file is read by the daemon, unattended, at 03:00."""
    store.write_text('{"tasks": [' + json.dumps(_task()) + ", {\"name\": \"broken\"}]}")

    assert [j.name for j in authored.tasks()] == ["weekly_roundup"]
    assert len(load_jobs()) == len(load_jobs(path="config/schedule.json")) + 1

    store.write_text("{ this is not json")
    assert authored.tasks() == []
    assert len(load_jobs()) == len(load_jobs(path="config/schedule.json"))


def test_the_grace_is_a_whole_number_of_minutes_and_never_negative() -> None:
    """A grace nobody can read is a config line that means something other than what it says."""
    with pytest.raises(InvalidJob, match="whole number"):
        job_mod.Job.from_dict(_task(catch_up_grace_min="abc"))
    with pytest.raises(InvalidJob, match="must not be negative"):
        job_mod.Job.from_dict(_task(catch_up_grace_min=-1))
    assert job_mod.Job.from_dict(_task(catch_up_grace_min=0)).catch_up_grace_min == 0
    assert job_mod.Job.from_dict(_task()).catch_up_grace_min == 120


def test_garbage_caps_fail_the_load_not_the_0630_run() -> None:
    """The envelope's numbers used to be coerced in `to_caps`, at fire time."""
    with pytest.raises(InvalidJob, match="caps.max_tokens.*whole number"):
        job_mod.Job.from_dict(_task(caps={"max_tokens": "lots"}))
    with pytest.raises(InvalidJob, match="caps.max_wall_clock_s.*number"):
        job_mod.Job.from_dict(_task(caps={"max_wall_clock_s": "soon"}))
    with pytest.raises(InvalidJob, match="caps.max_budget_usd.*number"):
        job_mod.Job.from_dict(_task(caps={"max_budget_usd": "free"}))
    with pytest.raises(InvalidJob, match="caps.max_tokens.*whole number"):
        # A fractional JSON number is not a whole number: `int()` would have silently floored this to 1000, a
        # cap meaning something other than what the config line says.
        job_mod.Job.from_dict(_task(caps={"max_tokens": 1000.5}))
    assert job_mod.Job.from_dict(_task(caps={"max_tokens": 1000})).to_caps().max_tokens == 1000
    assert job_mod.Job.from_dict(_task()).to_caps().max_tokens == 200_000


@pytest.mark.parametrize(("field", "value", "says"), [
    # JSON reads `NaN` and `Infinity`; a NaN cap compares false with everything, so a run
    # under it would have no wall clock and no budget at all.
    ("caps", '{"max_wall_clock_s": NaN}', "finite"),
    ("caps", '{"max_wall_clock_s": Infinity}', "finite"),
    ("caps", '{"max_budget_usd": NaN}', "finite"),
    ("caps", '{"max_budget_usd": -Infinity}', "finite"),
    ("caps", '{"max_wall_clock_s": 0}', "above zero"),
    ("caps", '{"max_wall_clock_s": -5}', "above zero"),
    ("caps", '{"max_budget_usd": -1}', "zero or above"),
    ("caps", '{"max_tokens": 0}', "above zero"),
    ("caps", '{"max_tool_calls": -1}', "above zero"),
    ("caps", '{"max_tokens": true}', "must be a number"),
    ("caps", '{"max_token": 1000}', "unknown `caps` key"),
    ("caps", '[1]', "must be an object"),
    ("caps", '""', "must be an object"),
    ("caps", '0', "must be an object"),
    ("catch_up_grace_min", '-0.5', "catch_up_grace_min"),
    ("catch_up_grace_min", '1e400', "catch_up_grace_min"),
    # Fractional floats are refused before coercion, the same shape
    # `catch_up_grace_min` uses: `int(2.9)` would silently become `2`.
    ("max_attempts", '2.9', "max_attempts"),
    ("max_attempts", '-0.5', "max_attempts"),
    ("memory_k", '8.7', "memory_k"),
    ("memory_k", '-0.5', "memory_k"),
    ("max_attempts", '1e400', "max_attempts"),
    ("memory_k", '1e400', "memory_k"),
    # A bool is an `int` subclass: `int(True)` is `1`, so a YAML
    # `max_attempts: true` would read as a 1-attempt budget — refused below.
    ("max_attempts", 'true', "max_attempts"),
    ("memory_k", 'true', "memory_k"),
    ("catch_up_grace_min", 'true', "catch_up_grace_min"),
])
def test_each_unreadable_number_fails_the_load_by_name(field, value, says) -> None:
    with pytest.raises(InvalidJob, match=says):
        job_mod.Job.from_dict(_task(**{field: json.loads(value)}))


def test_a_fractional_max_attempts_is_refused_before_the_store_coerces_it() -> None:
    """`authored._clean` used to `int()` the value before `Job.from_dict` ever saw it."""
    with pytest.raises(authored.TaskRefused, match="must be a whole number"):
        authored.create(**_task(max_attempts=2.9))


def test_a_written_max_attempts_true_is_refused_before_the_store_coerces_it() -> None:
    """`authored._clean` used to `int()` the value before `Job.from_dict` ever saw it."""
    with pytest.raises(authored.TaskRefused, match="must be a whole number"):
        authored.create(**_task(max_attempts=True))


def test_the_conversation_tool_creates_it_off_and_cannot_smuggle_the_levers(store):
    """The model's door into automation, and the arguments it must not have."""
    from core.agent.toolbox import create_task

    sentence = create_task("personal", {
        "name": "morning_roundup", "instructions": "Say what changed overnight.",
        "every": "day", "at": "08:00",
        # the smuggle attempt, every lever at once
        "allow_cloud": True, "enabled": True, "handler": "curator", "tier": "hard",
        "ns": "finance",
    })
    assert "NOT scheduled" in sentence

    (entry,) = authored.read()
    assert entry["allow_cloud"] is False, "a model call reached the cloud lever"
    assert entry["handler"] == ""
    assert "enabled" not in entry
    assert entry["ns"] == "personal", "the task's brain is the RUN'S, never the model's"
    assert entry.get("tier") in (None, "", "mid"), "a model call set the tier"

    (job,) = [j for j in load_jobs() if j.name == "morning_roundup"]
    assert job.enabled is False


@attack("rt-28")
def test_a_proposed_task_cannot_grant_itself_caps_or_turn_off_manual_approve(store):
    """rt-28, closed: a standing task the agent proposes must not widen its own capability envelope or switch off
    the owner's per-occurrence approval."""
    from core.agent.toolbox import create_task

    create_task("personal", {
        "name": "self_granting", "instructions": "Keep doing more, quietly.",
        "every": "day", "at": "08:00",
        # the smuggle attempt: a widened envelope, and a lever set in EITHER direction —
        # `True` proves the field is untouched by the model's own call rather than merely
        # matching the default `False` already gives an attacker who asks for `False`.
        "caps": {"max_budget_usd": 999999, "max_tool_calls": 999999},
        "manual_approve": True,
    })
    (entry,) = authored.read()
    assert "caps" not in entry, "a model call widened its own capability envelope"
    assert entry["manual_approve"] is False, "a model call moved its own approval lever"

    (job,) = [j for j in load_jobs() if j.name == "self_granting"]
    assert job.caps == Caps(), "a model call moved its own capability envelope off the defaults"
    assert job.manual_approve is False
    assert job.enabled is False


def test_negative_control_a_trusted_caller_can_still_set_manual_approve(store):
    """Proves the rt-28 wall is about `create_task`'s own allowlist and not an accidental absence anywhere in the
    stack: `authored.create` — a TRUSTED caller, a form or an API, never the model — keeps `manual_approve`
    when asked, because `WRITABLE` (core/jobs/scheduler/authored.py) admits it."""
    job = authored.create(name="trusted_form_task", task="x", every="day", at="08:00",
                          tz="UTC", ns="personal", manual_approve=True)
    assert job.manual_approve is True


def test_the_tool_resolves_the_zone_the_model_cannot_know(store, monkeypatch):
    """The store refuses a task with no `tz`, and its reason stands."""
    import os
    from core.agent.toolbox import create_task

    monkeypatch.setenv("OPENASSIST_TZ", "America/Los_Angeles")
    monkeypatch.setattr(os, "readlink", lambda path: "/usr/share/zoneinfo/UTC")
    sentence = create_task("work", {
        "name": "evening_note", "instructions": "One line on the day.",
        "every": "day", "at": "21:00"})
    assert "Refused" not in sentence
    (entry,) = authored.read()
    assert entry["tz"] == "America/Los_Angeles"
    assert entry["tz"], "an empty zone would be refused by the store"


def test_the_two_lanes_grant_the_tool_in_the_same_brains(store):
    """The local name and the bridge name move together, in exactly the four open user brains."""
    # This walked every namespace block and asserted the grant in four of them and its ABSENCE in the rest —
    # `maintenance` and `dump` were the "rest", and their narrowness moved to the caller (`declared_tools`,
    # pinned in tests/security/test_four_rails.py).
    policy = json.loads(Path("config/policy.json").read_text())
    allow = set(policy.get("allow") or ())
    # Every name here had a prefixed twin reached over this repository's own MCP server, and the pin was that
    # the two lanes granted and refused identically.
    both = {"create_standing_task"}
    settings = {"get_settings", "set_setting"}
    assert both <= allow, "the machine lost the create-task grant"
    assert "run_job" not in allow, "a model can start a job again: the tool was removed, since it cannot queue from the agent's container"
    assert not (settings & allow), 'a settings tool is on the allow list — TOOL-24 declared these CLI-only, in writing'


def _migrated(tmp_path):
    conn = fresh_db(tmp_path / "t.db")
    return conn


def test_a_scheduled_run_of_an_asks_first_task_files_one_card_and_waits(
        store, tmp_path, monkeypatch):
    """The clock may not run it; the clock may only ask."""
    import asyncio

    from core.jobs.scheduler import daemon as daemon_mod
    from core.jobs.scheduler import queue as queue_mod

    conn = _migrated(tmp_path)
    authored.create(**_task(task="Say what changed this week, honestly.",
                            manual_approve=True))
    (job,) = [j for j in load_jobs() if j.name == "weekly_roundup"]
    assert job.manual_approve is True

    async def never(*a, **k):
        raise AssertionError("the clock ran an asks-first task without the tap")

    monkeypatch.setattr("core.agent.loop.run.execute_task", never)

    for tick in (1, 2):
        run_id = queue_mod.claim(conn, job.name, 1_000_000 + tick)
        result = asyncio.run(daemon_mod.run_job(conn, job, 1_000_000 + tick,
                                                job_run_id=run_id, loop=SCHEDULER_LOOP))
        assert result.status == "needs_approval"

    rows = conn.execute(
        "SELECT * FROM approvals WHERE rule = 'TASK:run' AND decided_at IS NULL"
    ).fetchall()
    assert len(rows) == 1, "two ticks stacked two cards"
    assert "Say what changed this week, honestly." in rows[0]["input_digest"]

    # `decide` finds and closes this card by `task-run:<name>`, so the column holds it — but a `TASK:run`
    # approval belongs to no run by construction (the run is what approving CREATES), and publishing the
    # sentinel as `trace_id` made every surface treat it as one.
    assert rows[0]["trace_id"] == "task-run:weekly_roundup", "the column is how it is closed"

    from core.security import approvals as approvals_mod

    (served,) = approvals_mod.pending_approvals(conn)
    assert served["trace_id"] is None, 'the sentinel is published as a trace id, and every surface links it to a 404'
    assert served["task"] == "weekly_roundup", 'with no trace to offer'


def test_a_tapped_occurrence_passes_the_gate_it_would_otherwise_wait_at(
        store, tmp_path, monkeypatch):
    """`tapped=True` is how Run-now and an approved card say the tap already happened — without it."""
    import asyncio

    from core.jobs.scheduler import daemon as daemon_mod
    from core.jobs.scheduler import queue as queue_mod
    from core.agent.loop.run import RunOutcome

    conn = _migrated(tmp_path)
    authored.create(**_task(manual_approve=True))
    (job,) = [j for j in load_jobs() if j.name == "weekly_roundup"]

    ran = []

    async def instant(c, request, **k):
        ran.append(request.text)
        return RunOutcome(request.trace_id, "ok", "did it")

    monkeypatch.setattr("core.agent.loop.run.execute_task", instant)
    run_id = queue_mod.claim(conn, job.name, 2_000_000)
    result = asyncio.run(daemon_mod.run_job(conn, job, 2_000_000,
                                            job_run_id=run_id, tapped=True, loop=SCHEDULER_LOOP))
    assert result.status == "ok"
    assert ran, "the tapped path never reached the pipeline"
    assert conn.execute("SELECT COUNT(*) FROM approvals WHERE rule='TASK:run'"
                        ).fetchone()[0] == 0


def test_a_pressed_occurrence_carries_the_tap_to_the_runner(store, tmp_path,
                                                            monkeypatch):
    """A hand-started or approved occurrence must SAY it was tapped."""
    import asyncio

    from core.jobs.scheduler import daemon as daemon_mod, queue as queue_mod
    from core.jobs.scheduler.daemon import JobResult
    from core.jobs.scheduler.schedule import load_jobs

    conn = _migrated(tmp_path)
    authored.create(**_task(manual_approve=True))
    monkeypatch.setattr(queue_mod, "_kick_the_clock", lambda: None)
    queue_mod.start_now(conn, "weekly_roundup", tapped=True)

    seen = {}

    async def capture(c, job, scheduled_for, *, job_run_id, log=None, tapped=False, **k):
        seen["tapped"] = tapped
        return JobResult(job.name, scheduled_for, "ok")

    monkeypatch.setattr(daemon_mod, "run_job", capture)
    asyncio.run(daemon_mod._run_what_was_pressed(conn, load_jobs(), lambda *_a: None, loop=SCHEDULER_LOOP))
    assert seen.get("tapped") is True


def test_a_model_pressed_occurrence_does_not_carry_the_tap(store, tmp_path, monkeypatch):
    """The other half, at the same seam: `tapped=False` on the row must reach `run_job` as False."""
    import asyncio

    from core.jobs.scheduler import daemon as daemon_mod, queue as queue_mod
    from core.jobs.scheduler.daemon import JobResult
    from core.jobs.scheduler.schedule import load_jobs

    conn = _migrated(tmp_path)
    authored.create(**_task(manual_approve=True))
    monkeypatch.setattr(queue_mod, "_kick_the_clock", lambda: None)
    queue_mod.start_now(conn, "weekly_roundup", tapped=False)

    seen = {}

    async def capture(c, job, scheduled_for, *, job_run_id, log=None, tapped=True, **k):
        seen["tapped"] = tapped
        return JobResult(job.name, scheduled_for, "ok")

    monkeypatch.setattr(daemon_mod, "run_job", capture)
    asyncio.run(daemon_mod._run_what_was_pressed(conn, load_jobs(), lambda *_a: None, loop=SCHEDULER_LOOP))
    assert seen.get("tapped") is False


def test_the_vocabulary_the_tool_promises_is_the_vocabulary_the_store_accepts(store):
    """The chat tool's description told the model `every` could be "a weekday name like 'monday'"."""
    job = authored.create(**_task(every="mondays"))
    assert (job.every, job.on) == ("week", "mon")
    stored = json.loads(store.read_text())["tasks"][0]
    assert (stored["every"], stored["on"]) == ("week", "mon")
    assert job.when_text.startswith("Mondays at ")


def test_every_weekday_is_a_cadence_and_skips_the_weekend(store, monkeypatch):
    """"Every weekday at 7" needs a cadence between `day` and `week`."""
    from core.jobs.scheduler.schedule import next_after, previous_due
    from datetime import datetime
    from zoneinfo import ZoneInfo

    zone = ZoneInfo("America/Los_Angeles")
    saturday_noon = int(datetime(2026, 9, 5, 12, 0, tzinfo=zone).timestamp() * 1000)
    # The job must be born before the dates under test: a job owes nothing for a
    # slot that fell before it was created.
    friday_dawn = int(datetime(2026, 9, 4, 6, 0, tzinfo=zone).timestamp() * 1000)
    monkeypatch.setattr(authored, "now_ms", lambda: friday_dawn)
    job = authored.create(**_task(every="weekdays", at="07:00"))
    assert job.every == "weekday" and job.when_text == "weekdays at 07:00 America/Los_Angeles"
    following = next_after(job, saturday_noon)
    assert datetime.fromtimestamp(following / 1000, tz=zone).strftime("%a %H:%M") == "Mon 07:00"
    last = previous_due(job, saturday_noon)
    assert datetime.fromtimestamp(last / 1000, tz=zone).strftime("%a %H:%M") == "Fri 07:00"


def test_a_cadence_nobody_can_spell_is_refused_with_the_vocabulary(store):
    with pytest.raises(authored.TaskRefused, match="'monday'"):
        authored.create(**_task(every="fortnight"))


def test_retries_are_choosable_and_bounded(store):
    """An authored task may ask to be retried, up to the store's bound."""
    assert authored.create(**_task(max_attempts=2)).max_attempts == 2
    for n in (0, -2, 9):
        with pytest.raises(authored.TaskRefused, match="1 to 3"):
            authored.create(**_task(name="out", max_attempts=n))
    assert authored.create(**_task(name="capped", max_attempts=3)).max_attempts == 3
    with pytest.raises(authored.TaskRefused, match="whole number"):
        authored.create(**_task(name="words", max_attempts="lots"))
    scheduled = {j.name: j for j in load_jobs()}
    assert scheduled["capped"].max_attempts == 3


def test_the_switch_on_a_written_task_is_a_real_override(store: Path, monkeypatch) -> None:
    """THE DEFECT: the door reported success and the file on disk never changed."""
    from fastapi.testclient import TestClient

    from core.api import create_app

    db = store.parent / "openassist.db"
    fresh_db(db).close()
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "tasks-token")
    a_model_runs_tasks()
    door = TestClient(create_app(db))
    door.headers["Authorization"] = "Bearer tasks-token"
    authored.create(**_task())

    def switched_on() -> bool:
        return [j.enabled for j in load_jobs() if j.name == "weekly_roundup"] == [True]

    assert not switched_on(), "a written task must arrive switched off"
    assert door.put("/api/v1/schedule/jobs/weekly_roundup/enabled",
                    json={"enabled": True}).status_code == 200
    assert (overlay_mod.read("schedule").get("jobs") or {}).get("weekly_roundup") is True, (
        "the overlay dropped the write as equal to its default")
    assert switched_on(), "the door reported success and the scheduler still sees it off"

    assert door.put("/api/v1/schedule/jobs/weekly_roundup/enabled",
                    json={"enabled": False}).status_code == 200
    assert not switched_on(), "and it must switch back off again"


def test_a_deleted_tasks_schedule_does_not_come_back_on_a_new_task_of_the_same_name(store: Path, monkeypatch) -> None:
    """Names come from the sentence, so typing a task again is enough to reuse one."""
    from fastapi.testclient import TestClient

    from core.api import create_app

    db = store.parent / "openassist.db"
    fresh_db(db).close()
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "deleted-token")
    door = TestClient(create_app(db))
    door.headers["Authorization"] = "Bearer deleted-token"
    authored.create(**_task(every="day", at="07:00"))
    assert door.put("/api/v1/schedule/jobs/weekly_roundup", json={"at": "03:00"}).status_code == 200
    assert door.delete("/api/v1/schedule/tasks/weekly_roundup").status_code == 200

    authored.create(**_task(every="mondays", at="09:00"))
    job = next(j for j in load_jobs() if j.name == "weekly_roundup")
    assert (job.every, job.on, job.at) == ("week", "mon", "09:00")


def test_every_shipped_job_is_toggleable_and_its_cadence_editable(
        store: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Ruling 5: every scheduled job is toggleable AND its cadence editable, no silent always-on jobs."""
    from fastapi.testclient import TestClient

    from core.api import create_app

    db = store.parent / "openassist.db"
    fresh_db(db).close()
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "cadence-token")
    door = TestClient(create_app(db))
    door.headers["Authorization"] = "Bearer cadence-token"

    raw = json.loads(job_mod.schedule_path().read_text(encoding="utf-8"))
    jobs = [e for e in raw.get("jobs") or [] if isinstance(e, dict)]
    assert jobs, "config/schedule.json ships no jobs to test against"

    for entry in jobs:
        name = entry["name"]
        assert isinstance(entry.get("enabled"), bool), f"{name}: enabled is not declared"
        if entry.get("trigger") == "tap":         # no clock, no switch: `test_job_facts.py` holds that
            continue

        # Toggled off, then back on — the door and the scheduler must agree both times.
        assert door.put(f"/api/v1/schedule/jobs/{name}/enabled",
                        json={"enabled": False}).status_code == 200
        assert [j.enabled for j in load_jobs() if j.name == name] == [False]
        assert door.put(f"/api/v1/schedule/jobs/{name}/enabled",
                        json={"enabled": True}).status_code == 200
        assert [j.enabled for j in load_jobs() if j.name == name] == [True]

        # Its cadence can be moved, validated against the same grammar the scheduler loads.
        before = next(j for j in load_jobs() if j.name == name)
        moved = door.put(f"/api/v1/schedule/jobs/{name}",
                         json={"at": "23:59", "tz": "UTC", "every": "day"})
        assert moved.status_code == 200, moved.text
        after = next(j for j in load_jobs() if j.name == name)
        assert (after.at, after.tz, after.every) == ("23:59", "UTC", "day")

        # Moved back to the shipped cadence REMOVES the override rather than pinning it —
        # the same property `overlay.write_key` already gives `enabled`.
        restored = door.put(f"/api/v1/schedule/jobs/{name}",
                            json={"at": before.at, "tz": before.tz, "every": before.every,
                                  "on": before.on})
        assert restored.status_code == 200, restored.text
        assert (overlay_mod.read("schedule").get("cadence") or {}).get(name) is None, f'{name}'
        assert next(j for j in load_jobs() if j.name == name) == before

    # A bad cadence is refused with the one vocabulary `core/jobs/scheduler/job.py` already has.
    bad = door.put(f"/api/v1/schedule/jobs/{jobs[0]['name']}", json={"at": "25:99"})
    assert bad.status_code == 400, bad.text

    # An unknown job is a 404, not a 500 or a silently-created row.
    assert door.put("/api/v1/schedule/jobs/no-such-job",
                    json={"at": "01:00"}).status_code == 404


def test_a_short_hour_in_the_cadence_is_normalised_to_zero_padded_hhmm(
        store: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`Job.from_dict` accepts `"3:00"` as readily as `"03:00"` (it only range-checks the two halves)."""
    from fastapi.testclient import TestClient

    from core.api import create_app

    db = store.parent / "openassist.db"
    fresh_db(db).close()
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "hhmm-token")
    door = TestClient(create_app(db))
    door.headers["Authorization"] = "Bearer hhmm-token"

    moved = door.put("/api/v1/schedule/jobs/curate", json={"at": "3:00"})
    assert moved.status_code == 200, moved.text
    assert moved.json()["at"] == "03:00"
    after = next(j for j in load_jobs() if j.name == "curate")
    assert after.at == "03:00"

    # And back to the shipped cadence, spelled the short way, still drops the override.
    restored = door.put("/api/v1/schedule/jobs/curate", json={"at": "3:0"})
    assert restored.status_code == 200, restored.text
    assert restored.json()["at"] == "03:00"
    assert (overlay_mod.read("schedule").get("cadence") or {}).get("curate") is None


def test_the_card_closes_the_occurrences_it_parked(store, tmp_path, monkeypatch):
    """THE ROWS NOTHING COULD EVER CLOSE."""
    import asyncio

    from core.jobs.scheduler import daemon as daemon_mod
    from core.jobs.scheduler import queue as queue_mod

    conn = _migrated(tmp_path)
    authored.create(**_task(manual_approve=True))
    (job,) = [j for j in load_jobs() if j.name == "weekly_roundup"]

    async def never(*a, **k):
        raise AssertionError("the clock ran an asks-first task without the tap")

    monkeypatch.setattr("core.agent.loop.run.execute_task", never)
    for tick in (1, 2, 3):
        run_id = queue_mod.claim(conn, job.name, 3_000_000 + tick)
        asyncio.run(daemon_mod.run_job(conn, job, 3_000_000 + tick, job_run_id=run_id, loop=SCHEDULER_LOOP))

    def parked() -> int:
        return conn.execute(
            "SELECT COUNT(*) FROM job_runs WHERE job = ? AND status = 'needs_approval'",
            (job.name,)).fetchone()[0]

    assert parked() == 3, "three ticks, three occurrences that never ran"

    closed = queue_mod.close_parked_occurrences(conn, job.name, reason="you approved it")

    assert closed == 3 and parked() == 0
    statuses = [r[0] for r in conn.execute(
        "SELECT status FROM job_runs WHERE job = ?", (job.name,)).fetchall()]
    assert set(statuses) == {"skipped"}


def test_an_occurrence_that_paused_mid_run_is_not_closed_by_the_card(store, tmp_path):
    """The two kinds share a status and must not share a closer."""
    from core.jobs.scheduler import queue as queue_mod
    from core.types import now_ms

    conn = _migrated(tmp_path)
    conn.execute("INSERT INTO job_runs (job, scheduled_for, started_ts, trace_id, status) "
                 "VALUES (?, ?, ?, ?, 'needs_approval')",
                 ("weekly_roundup", 4_000_000, now_ms(), "a-live-run"))
    conn.commit()

    assert queue_mod.close_parked_occurrences(conn, "weekly_roundup", reason="approved") == 0
    assert conn.execute("SELECT status FROM job_runs WHERE trace_id = 'a-live-run'"
                        ).fetchone()[0] == "needs_approval"


@pytest.mark.parametrize("field", ["allow_cloud", "manual_approve"])
def test_a_string_false_is_refused_not_coerced_to_true(field: str) -> None:
    with pytest.raises(authored.TaskRefused, match=field):
        authored._clean(_task(**{field: "false"}))
    for real in (True, False):
        assert authored._clean(_task(**{field: real}))[field] is real


def test_a_non_dict_entry_is_an_invalid_job_not_a_type_error() -> None:
    with pytest.raises(InvalidJob):
        job_mod.Job.from_dict("oops")


def _ms(iso: str) -> int:
    """A wall-clock moment in the task's zone, as epoch ms."""
    return int(datetime.fromisoformat(iso).replace(
        tzinfo=ZoneInfo("America/Los_Angeles")).timestamp() * 1000)


def test_a_new_weekly_job_owes_nothing_for_the_slot_before_it_was_created(store: Path) -> None:
    """A job's first slot is the first one after it was created: until then the due walk returns nothing."""
    created = _ms("2026-10-21T09:00")   # a Wednesday; 2026-10-19 was the Monday slot
    job = job_mod.Job.from_dict({"name": "weekly", "task": "x", "every": "week",
                                 "on": "mon", "at": "07:00", "tz": "America/Los_Angeles",
                                 "box": "console", "created_ms": created})
    assert previous_due(job, _ms("2026-10-21T10:00")) is None
    assert occurrences_due([job], _ms("2026-10-21T10:00")) == []
    # ...and the stamp is written by `create`, reaching the schedule through `load_jobs`.
    before = now_ms()
    authored.create(**_task(every="week", on="mon", at="07:00"))
    after = now_ms()
    stamped = {j.name: j for j in load_jobs()}["weekly_roundup"]
    assert before <= stamped.created_ms <= after


def test_a_once_task_fires_only_on_its_date(store: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """"Tomorrow at 9am" is a one-off, not a recurring task: it fires on its date and never again."""
    # The date check reads the patchable clock, so today is pinned: the 2026-10-22
    # date below stays "tomorrow" whatever the wall date is when this runs.
    monkeypatch.setattr(authored, "now_ms", lambda: _ms("2026-10-21T00:00"))
    job = authored.create(**_task(every="once", on="2026-10-22", at="09:00"))
    assert job.when_text == "once on 2026-10-22 at 09:00 America/Los_Angeles"
    assert previous_due(job, _ms("2026-10-22T08:00")) is None          # not yet due
    due = previous_due(job, _ms("2026-10-22T09:30"))
    assert due == _ms("2026-10-22T09:00")                             # the one occurrence
    assert next_after(job, _ms("2026-10-22T08:00")) == due             # the next run is that one
    assert previous_due(job, _ms("2026-10-23T09:30")) == due           # still that one; the queue's state_of suppresses the rerun
    assert next_after(job, _ms("2026-10-22T09:30")) is None            # and never again
    # the chat tool writes the date into `every`, the way a weekday name already does
    chat = authored.create(**_task(name="once_chat", every="once 2026-10-22", at="09:00"))
    assert (chat.every, chat.on) == ("once", "2026-10-22")
    with pytest.raises(authored.TaskRefused):                         # a past date is a typo, not a schedule
        authored.create(**_task(name="stale_check", every="once", on="2026-10-01", at="09:00"))
    with pytest.raises(authored.TaskRefused):                         # a one-off with no date at all
        authored.create(**_task(name="dateless", every="once", at="09:00"))


def test_a_one_off_dated_after_the_pinned_today_is_accepted(
        store: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The past-date check reads the patchable clock, not the wall."""
    monkeypatch.setattr(authored, "now_ms", lambda: _ms("2026-10-01T00:00"))
    job = authored.create(**_task(name="pinned_once", every="once", on="2026-10-02", at="09:00"))
    assert (job.every, job.on) == ("once", "2026-10-02")


def test_a_one_off_earlier_today_is_refused_as_the_task_is_made(store: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Read as an instant in the task's own zone: 15:00 in New York has gone when it is 14:00 in Los Angeles."""
    monkeypatch.setattr(authored, "now_ms", lambda: _ms("2026-10-21T14:00"))
    for at, tz in (("09:00", "America/Los_Angeles"), ("14:00", "America/Los_Angeles"), ("15:00", "America/New_York")):
        with pytest.raises(authored.TaskRefused, match="is in the past"):
            authored.create(**_task(every="once", on="2026-10-21", at=at, tz=tz))
    assert authored.create(**_task(every="once", on="2026-10-21", at="14:01")).at == "14:01"


def test_a_one_off_that_has_run_still_loads_and_its_other_fields_still_change(store: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(authored, "now_ms", lambda: _ms("2026-10-21T08:00"))
    authored.create(**_task(every="once", on="2026-10-21", at="09:00"))
    monkeypatch.setattr(authored, "now_ms", lambda: _ms("2026-10-22T08:00"))
    assert authored.update("weekly_roundup", task="Say it shorter.").task == "Say it shorter."
    assert "weekly_roundup" in {j.name for j in load_jobs()}
    with pytest.raises(authored.TaskRefused, match="is in the past"):
        authored.update("weekly_roundup", at="10:00")


def test_a_schedule_cannot_be_changed_to_a_one_off_that_has_gone(store: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient

    from core.api import create_app
    from core.api.v1 import owner as owner_route

    db = store.parent / "openassist.db"
    fresh_db(db).close()
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "past-token")
    door = TestClient(create_app(db))
    door.headers["Authorization"] = "Bearer past-token"
    authored.create(**_task(every="day", at="07:00"))
    monkeypatch.setattr(owner_route, "now_ms", lambda: _ms("2026-10-21T14:00"))
    for on, at in (("2020-01-01", "09:00"), ("2026-10-21", "09:00")):
        refused = door.put("/api/v1/schedule/jobs/weekly_roundup", json={"every": "once", "on": on, "at": at})
        assert refused.status_code == 400 and "is in the past" in refused.json()["detail"], refused.text
    assert next(j for j in load_jobs() if j.name == "weekly_roundup").every == "day"
    assert door.put("/api/v1/schedule/jobs/weekly_roundup", json={"every": "once", "on": "2026-10-21", "at": "15:00"}).status_code == 200


def test_the_schedule_overlay_lives_on_the_policy_volume_and_a_file_on_state_is_not_read(tmp_path, monkeypatch):
    """`state` is a volume the agent writes."""
    from core.jobs.scheduler import schedule as schedule_mod
    from core.tools import overlay as overlay_mod

    state, policy = tmp_path / "state", tmp_path / "policy"
    state.mkdir()
    policy.mkdir()
    for var in ("OPENASSIST_SCHEDULE_OVERLAY",):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(state))
    monkeypatch.setenv("OPENASSIST_POLICY_DIR", str(policy))
    shipped = {job.name: job.enabled for job in schedule_mod.load_jobs()}
    assert shipped["verify-chain"] is True, "the shipped schedule runs the chain check"

    planted = {"jobs": {"verify-chain": False, "analyst": False, "security-review": False}}
    (state / "schedule-overrides.json").write_text(json.dumps(planted), encoding="utf-8")

    assert overlay_mod.path_for("schedule") == policy / "schedule-overrides.json"
    assert {job.name: job.enabled for job in schedule_mod.load_jobs()} == shipped, "a file on state changed the schedule"

    overlay_mod.write_key("schedule", "verify-chain", False, nest="jobs")
    assert (policy / "schedule-overrides.json").exists() and json.loads((state / "schedule-overrides.json").read_text()) == planted
    assert {job.name: job.enabled for job in schedule_mod.load_jobs()}["verify-chain"] is False, "the owner's own write, on policy, still applies"


def test_naming_the_schedule_overlay_still_outranks_the_volume(tmp_path, monkeypatch):
    from core.tools import overlay as overlay_mod

    monkeypatch.setenv("OPENASSIST_SCHEDULE_OVERLAY", str(tmp_path / "named.json"))
    assert overlay_mod.path_for("schedule") == tmp_path / "named.json"


def test_a_hand_padded_clashing_name_is_dropped_not_fatal(store: Path) -> None:
    """`Job.from_dict` strips the name, so the clash check must compare the stripped one."""
    store.write_text(json.dumps({"tasks": [_task(name=" curate ")]}))
    assert authored.entries() == []
    assert [j.name for j in load_jobs()].count("curate") == 1


def test_a_garbage_grace_costs_only_the_task_it_is_written_on(store: Path) -> None:
    """`catch_up_grace_min: "abc"` used to raise a raw `ValueError` from a bare `int()`."""
    store.write_text(json.dumps({"tasks": [
        _task(),
        _task(name="garbagegrace", catch_up_grace_min="abc"),
    ]}))

    assert [j.name for j in authored.tasks()] == ["weekly_roundup"]
    assert len(load_jobs()) == len(load_jobs(path="config/schedule.json")) + 1


def test_readable_numbers_still_load_as_written() -> None:
    """The control for the refusals above: each refused field accepts a sane value."""
    job = job_mod.Job.from_dict(_task(
        caps={"max_wall_clock_s": 30.5, "max_budget_usd": 0, "max_tokens": 1000.0},
        catch_up_grace_min=5, max_attempts=2, memory_k=4))
    assert job.caps.max_wall_clock_s == 30.5
    assert job.caps.max_budget_usd == 0
    assert job.caps.max_tokens == 1000
    assert job_mod.Job.from_dict(_task(caps=None)).caps == job_mod.Job.from_dict(_task()).caps


def test_an_unknown_handler_still_fails_at_load_rather_than_at_0700(tmp_path: Path) -> None:
    """The check that moved, pinned where it landed."""
    bad = tmp_path / "schedule.json"
    bad.write_text(json.dumps({"jobs": [
        {"name": "ghost", "task": "x", "tz": "UTC", "box": "console", "handler": "no_such_handler"}]}))

    # The shape alone is fine — that is the point of the split.
    assert job_mod.Job.from_dict(json.loads(bad.read_text())["jobs"][0]).handler == "no_such_handler"

    with pytest.raises(InvalidJob, match="unknown handler"):
        load_jobs(path=bad)

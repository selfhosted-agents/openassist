"""What `GET /schedule` says about each job comes from the card (shipped) or the task (the owner's), in one shape (`core/jobs/manifest.py`)."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.inference import modelcache
from core.jobs import manifest as manifest_mod
from core.jobs.scheduler import schedule as schedule_mod
from core.tools import overlay as overlay_mod
from tests.doubles import a_model_runs_tasks, fresh_db

CLOUD = "anthropic/claude-haiku-5"


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    modelcache.remember("ollama-local", ["qwen3.8"])
    modelcache.remember("anthropic", ["claude-haiku-5"])
    fresh_db(tmp_path / "openassist.db").close()
    return TestClient(create_app(tmp_path / "openassist.db"))


def _read(api) -> dict:
    return api.get("/api/v1/schedule").json()


def _jobs(api) -> dict[str, dict]:
    return {job["name"]: job for job in _read(api)["jobs"]}


def test_a_shipped_job_is_served_as_its_card_says(api):
    served = _jobs(api)
    assert set(served) == set(manifest_mod.CARDS)
    for name, card in manifest_mod.CARDS.items():
        job = served[name]
        assert (job["title"], job["summary"], job["group"], job["icon"]) == (card.title, card.summary, card.group, card.icon)
        assert job["touches"] == {"reads": card.reads, "writes": card.writes, "sends": [manifest_mod.SENDS[k] for k in card.sends]}
        assert (job["asks_model"], job["how"], job["produces"]) == (card.asks_model, card.how, card.produces)
        assert "writes" not in job, "the long account is `how`; `touches.writes` is the chip"
    assert _read(api)["groups"] == [{"key": key, "label": label} for key, label in manifest_mod.GROUPS]


def test_a_shipped_job_that_asks_no_model_says_none_and_one_that_asks_follows_the_jobs_model(api):
    overlay_mod.write_key("routing", "chain", ["ollama-local/qwen3.8"], nest="models")
    served = _jobs(api)
    assert served["verify-chain"]["model_use"] == "none"
    assert served["topics"]["model_use"] == "here", "a model on this machine answers the jobs"
    overlay_mod.write_key("routing", "background", [CLOUD], nest="models")
    served = _jobs(api)
    assert served["topics"]["model_use"] == "cloud" and served["analyst"]["model_use"] == "cloud"
    assert served["verify-chain"]["model_use"] == "none"
    # A cloud model is sent what the job reads, so "Sends" says so over what its card lists, and is empty for a job that asks no model.
    assert served["topics"]["touches"]["sends"] == [manifest_mod.CLOUD_SEND]
    assert served["analyst"]["touches"]["sends"] == [manifest_mod.SENDS[k] for k in manifest_mod.CARDS["analyst"].sends] + [manifest_mod.CLOUD_SEND]
    assert manifest_mod.CLOUD_SEND not in served["verify-chain"]["touches"]["sends"]


@pytest.fixture
def bare(tmp_path, monkeypatch):
    """An install with no model set up at all."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    fresh_db(tmp_path / "openassist.db").close()
    return TestClient(create_app(tmp_path / "openassist.db"))


def test_a_job_that_asks_a_model_where_none_is_set_up_says_so_and_not_on_this_machine(bare):
    """`here` says the model answers on this machine: with no model there is none to say it of."""
    from core.inference import taskmodel

    assert taskmodel.background_reach() == "unset"
    made = bare.post("/api/v1/schedule/tasks", json={"name": "weekly_roundup", "task": "Say what changed this week.", "tz": "UTC"})
    assert made.status_code == 201, made.text
    bare.post("/api/v1/schedule/tasks", json={"name": "stand_up", "task": "Stand up", "kind": "reminder", "tz": "UTC"})
    served = _jobs(bare)
    assert served["topics"]["model_use"] == "unset" and served["verify-chain"]["model_use"] == "none"
    assert served["weekly_roundup"]["model_use"] == "unset" and served["weekly_roundup"]["no_model"] == taskmodel.NO_MODEL
    assert served["stand_up"]["model_use"] == "none", "a reminder asks no model"
    assert manifest_mod.CLOUD_SEND not in served["weekly_roundup"]["touches"]["sends"] + served["topics"]["touches"]["sends"]
    modelcache.remember("ollama-local", ["qwen3.8"])
    overlay_mod.write_key("routing", "chain", ["ollama-local/qwen3.8"], nest="models")
    served = _jobs(bare)
    assert served["weekly_roundup"]["model_use"] == "here" and served["topics"]["model_use"] == "here"


def test_a_task_the_owner_wrote_sends_what_it_reads_only_when_a_cloud_model_runs_it(api):
    a_model_runs_tasks()
    api.post("/api/v1/schedule/tasks", json={"name": "weekly_roundup", "task": "Say what changed this week.", "tz": "UTC"})
    assert _jobs(api)["weekly_roundup"]["touches"]["sends"] == [], "on the chat chain, held to this machine"
    assert api.put("/api/v1/schedule/tasks/weekly_roundup/model", json={"model": CLOUD}).status_code == 200
    job = _jobs(api)["weekly_roundup"]
    assert (job["model_use"], job["touches"]["sends"]) == ("cloud", [manifest_mod.CLOUD_SEND])
    assert api.put("/api/v1/schedule/tasks/weekly_roundup/model", json={"model": "ollama-local/qwen3.8"}).status_code == 200
    assert _jobs(api)["weekly_roundup"]["touches"]["sends"] == []


def test_a_task_the_owner_wrote_is_served_in_the_same_shape(api):
    a_model_runs_tasks()
    made = api.post("/api/v1/schedule/tasks", json={"name": "weekly_roundup", "task": "Say what changed this week.\nKeep it short.", "tz": "UTC"})
    assert made.status_code == 201, made.text
    job = _jobs(api)["weekly_roundup"]
    assert (job["title"], job["summary"], job["group"], job["icon"]) == ("Weekly roundup", "Say what changed this week.", "", "spark")
    assert job["touches"]["sends"] == [] and job["touches"]["reads"] and job["touches"]["writes"]
    assert (job["asks_model"], job["model_use"], job["how"], job["trigger"]) == (True, "here", "", "schedule")


def test_a_long_first_line_is_cut_at_a_word(api):
    a_model_runs_tasks()
    api.post("/api/v1/schedule/tasks", json={"name": "long_one", "task": "Read the new mail every morning and say which of it needs an answer today", "tz": "UTC"})
    summary = _jobs(api)["long_one"]["summary"]
    assert summary.endswith("…") and len(summary) <= 61 and " " not in summary[-2:]


def test_a_reminder_asks_no_model(api):
    made = api.post("/api/v1/schedule/tasks", json={"name": "stand_up", "task": "Stand up", "kind": "reminder", "tz": "UTC"})
    assert made.status_code == 201, made.text
    job = _jobs(api)["stand_up"]
    assert (job["asks_model"], job["model_use"], job["icon"]) == (False, "none", "bell")


def test_a_job_is_named_as_the_page_says_it(api):
    from core.views.reads.schedule import title_of

    assert title_of("curate") == "Tidy memory" and title_of("morning_brief") == "Morning brief" and title_of("write_the_file_2") == "Write the file (2)"


# ---------------------------------------------------------------------------- a job that runs only when tapped


def test_a_test_alert_has_no_clock_and_no_switch(api):
    job = _jobs(api)["ntfy-test"]
    assert (job["trigger"], job["when"], job["enabled"], job["next_ms"]) == ("tap", "on tap", False, None)
    assert (job["every"], job["at"], job["on"]) == ("", "", ""), "no default clock is drawn for a job that has none"
    refused = api.put("/api/v1/schedule/jobs/ntfy-test/enabled", json={"enabled": True})
    assert refused.status_code == 409 and refused.json()["error"] == "tap_only", refused.text
    assert api.put("/api/v1/schedule/jobs/ntfy-test/enabled", json={"enabled": False}).status_code == 200
    moved = api.put("/api/v1/schedule/jobs/ntfy-test", json={"at": "04:45"})
    assert moved.status_code == 409 and moved.json()["error"] == "tap_only", moved.text
    assert all(entry["job"] != "ntfy-test" for entry in _read(api)["upcoming"])


def test_a_tap_job_stays_off_though_the_overlay_says_on(api):
    overlay_mod.write_key("schedule", "ntfy-test", True, default=False, nest="jobs")
    [job] = [j for j in schedule_mod.load_jobs() if j.name == "ntfy-test"]
    assert job.trigger == "tap" and job.enabled is False


def test_every_other_shipped_job_runs_on_a_clock(api):
    assert {name for name, job in _jobs(api).items() if job["trigger"] == "tap"} == {"ntfy-test"}


def test_a_trigger_is_a_schedule_or_a_tap(tmp_path):
    entry = {"name": "x", "task": "t", "tz": "UTC", "box": "console"}
    assert schedule_mod.Job.from_dict({**entry, "trigger": "tap"}).trigger == "tap"
    assert schedule_mod.Job.from_dict(entry).trigger == "schedule"
    with pytest.raises(schedule_mod.InvalidJob, match="trigger"):
        schedule_mod.Job.from_dict({**entry, "trigger": "sometimes"})


# ---------------------------------------------------------------------------- the schedule file carries no prose about a job


def test_the_shipped_schedule_is_cadence_and_rails_only(tmp_path):
    """A shipped job's words live in its card, once: the file holds when and how it runs."""
    raw = json.loads(schedule_mod.schedule_path().read_text(encoding="utf-8"))
    for entry in raw["jobs"]:
        assert not {"task", "$comment"} & set(entry), f"{entry['name']}: prose in the schedule file"


def test_a_shipped_job_is_given_its_summary_as_its_task(tmp_path):
    job = next(j for j in schedule_mod.load_jobs() if j.name == "curate")
    assert job.task == manifest_mod.card_for("curate").summary


def test_an_entry_with_a_handler_and_no_task_loads_but_a_task_entry_needs_its_words(tmp_path):
    path = tmp_path / "s.json"
    base = {"name": "topics", "handler": "topics", "tz": "UTC", "box": "console"}
    path.write_text(json.dumps({"jobs": [base]}))
    assert [j.task for j in schedule_mod.load_jobs(path)] == [manifest_mod.card_for("topics").summary]
    path.write_text(json.dumps({"jobs": [{"name": "mine", "tz": "UTC", "box": "console"}]}))
    with pytest.raises(schedule_mod.InvalidJob, match="task"):
        schedule_mod.load_jobs(path)


def test_a_sentence_read_on_the_sheet_comes_back_with_the_title_the_list_will_show(api):
    body = {"sentence": "every Friday at 17:00, list PRs I still owe a review", "tz": "UTC"}
    got = api.post("/api/v1/schedule/tasks/understand", json=body).json()
    from core.views.reads.schedule import title_of

    assert got["title"] == title_of(got["fields"]["name"]) and got["title"][0].isupper()

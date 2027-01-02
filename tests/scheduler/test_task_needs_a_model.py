"""A task no model is able to run is not switched on (#217): the schedule says why, the switch and the card's tap refuse, and a model picked when the task is made is what lets it on."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.inference import chosen as chosen_mod
from core.inference import modelcache, rows as rows_mod, taskmodel
from core.security import taskterms
from core.tools import overlay as overlay_mod
from tests.doubles import fresh_db

LOCAL = "ollama-local/qwen3.8"
CLOUD = "anthropic/claude-haiku-5"


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_SCHEDULER", "1")
    modelcache.remember("ollama-local", ["qwen3.8"])
    modelcache.remember("anthropic", ["claude-haiku-5"])
    fresh_db(tmp_path / "openassist.db").close()
    return TestClient(create_app(tmp_path / "openassist.db"))


def _chain(*models: str) -> None:
    overlay_mod.write_key("routing", "chain", list(models), nest="models")


def _make(api, name="weekly_roundup", **over):
    made = api.post("/api/v1/schedule/tasks", json={"name": name, "task": "Say what changed this week.", "tz": "UTC", **over})
    assert made.status_code == 201, made.text


def _row(api, name="weekly_roundup"):
    return next(j for j in api.get("/api/v1/schedule").json()["jobs"] if j["name"] == name)


def _on(api, name="weekly_roundup"):
    return api.put(f"/api/v1/schedule/jobs/{name}/enabled", json={"enabled": True, "budget_usd": 0.5})


def test_with_no_model_set_up_nothing_can_run_a_task():
    assert taskmodel.why_not({}) == taskmodel.NO_MODEL


def test_a_task_held_to_this_machine_needs_a_model_on_it_and_a_cloud_pick_is_the_way_out(api):
    """Only a cloud model is set up: the chain cannot run a task held here, and the owner's pick of a cloud model is their leave to spend."""
    _chain(CLOUD)
    assert taskmodel.why_not({}) == taskmodel.HELD_HERE
    assert taskmodel.why_not({"model": CLOUD, "allow_cloud": True}) == ""
    assert taskmodel.why_not({"model": CLOUD, "allow_cloud": False}) == taskmodel.HELD_HERE


def test_a_model_on_this_machine_is_enough_for_a_task_held_there(api):
    _chain(LOCAL)
    assert taskmodel.why_not({}) == ""
    assert taskmodel.why_not({"model": LOCAL}) == ""
    _chain(LOCAL, CLOUD)
    assert taskmodel.why_not({}) == "", "the member asked first is on this machine"


def test_a_reminder_and_a_script_ask_no_model():
    assert taskmodel.why_not({"kind": "reminder"}) == "" and taskmodel.why_not({"kind": "script"}) == ""


def test_the_schedule_says_why_an_authored_task_cannot_be_switched_on_and_is_quiet_for_the_rest(api):
    _make(api)
    _make(api, name="remind_me", kind="reminder")
    assert _row(api)["no_model"] == taskmodel.NO_MODEL
    assert _row(api, "remind_me")["no_model"] == ""
    assert _row(api, "curate")["no_model"] == "", "a job the product ships is not the owner's to switch on by a model"
    _chain(LOCAL)
    assert _row(api)["no_model"] == ""


def test_the_switch_refuses_a_task_no_model_can_run_and_it_stays_off_and_off_is_never_refused(api):
    _make(api)
    refused = _on(api)
    assert refused.status_code == 409
    assert refused.json() == {"error": "no_model", "detail": taskmodel.NO_MODEL}
    assert _row(api)["enabled"] is False
    _chain(LOCAL)
    assert _on(api).status_code == 200 and _row(api)["enabled"] is True
    overlay_mod.write_key("routing", "chain", [], nest="models")
    assert api.put("/api/v1/schedule/jobs/weekly_roundup/enabled", json={"enabled": False}).status_code == 200
    assert _row(api)["enabled"] is False


def test_a_cloud_only_install_switches_a_task_on_once_a_cloud_model_is_picked_for_it(api):
    _chain(CLOUD)
    _make(api)
    assert _on(api).status_code == 409
    assert api.put("/api/v1/schedule/tasks/weekly_roundup/model", json={"model": CLOUD}).json()["allow_cloud"] is True
    assert _row(api)["no_model"] == "" and _on(api).status_code == 200


def test_a_model_picked_when_the_task_is_made_is_stored_with_the_leave_to_spend_it_carries(api):
    _chain(CLOUD)
    _make(api, model=CLOUD)
    assert (_row(api)["model"], _row(api)["allow_cloud"], _row(api)["no_model"]) == (CLOUD, True, "")
    _make(api, name="stays_home", model=LOCAL)
    assert (_row(api, "stays_home")["model"], _row(api, "stays_home")["allow_cloud"]) == (LOCAL, False)
    assert _on(api).status_code == 200


def test_a_cloud_model_named_with_no_leave_in_the_body_still_carries_it_and_a_local_one_cannot_smuggle_it(api):
    """The body's own `allow_cloud` does not outrank the pick: the model decides the bill."""
    _make(api, model=LOCAL, allow_cloud=True)
    assert _row(api)["allow_cloud"] is False
    _make(api, name="cloudy", model=CLOUD, allow_cloud=False)
    assert _row(api, "cloudy")["allow_cloud"] is True


def test_a_model_no_provider_lists_is_refused_when_the_task_is_made_and_nothing_is_written(api):
    refused = api.post("/api/v1/schedule/tasks", json={"name": "typo", "task": "t", "tz": "UTC", "model": "ollama-local/not-listed"})
    assert refused.status_code == 400 and refused.json()["error"] == "bad_value"
    assert all(j["name"] != "typo" for j in api.get("/api/v1/schedule").json()["jobs"])


def test_the_sentence_sheet_is_told_when_the_chain_cannot_run_a_task_so_it_asks_for_a_model(api):
    body = {"sentence": "every Friday at 17:00, list my open tasks", "tz": "UTC"}
    assert api.post("/api/v1/schedule/tasks/understand", json=body).json()["no_model"] == taskmodel.NO_MODEL
    _chain(LOCAL)
    assert api.post("/api/v1/schedule/tasks/understand", json=body).json()["no_model"] == ""


def test_a_body_without_a_model_cannot_bring_its_own_leave_to_spend(api):
    """With no model named, the task runs on the chain held to this machine: `allow_cloud` in the body is not the owner's pick, so it is not stored."""
    _make(api, allow_cloud=True)
    assert _row(api)["allow_cloud"] is False and _row(api)["model"] == ""
    _make(api, name="empty_pick", model="", allow_cloud=True)
    assert _row(api, "empty_pick")["allow_cloud"] is False


def _card(api) -> dict:
    (card,) = [c for c in api.get("/api/v1/approvals").json() if c["rule"] == "TASK:create"]
    return card


def _tap(api, card: dict):
    return api.post(f"/api/v1/approvals/{card['id']}/decide", json={"decision": "approve", "content_sha256": card["content_sha256"]})


def test_the_cards_tap_refuses_a_task_no_model_can_run_and_it_stays_off(api):
    """The tap is the other way on: a card filed for a task with no model, tapped while none is set up, says why and switches nothing on, and no terms are written."""
    _make(api)
    card = _card(api)
    tapped = _tap(api, card)
    assert tapped.status_code == 200 and tapped.json()["status"] == "failed", tapped.json()
    assert taskmodel.NO_MODEL in tapped.json()["output"] and "stays off" in tapped.json()["output"]
    assert _row(api)["enabled"] is False and taskterms.read() == {}


def test_the_cards_tap_switches_the_same_task_on_once_a_model_can_run_it(api):
    _make(api)
    card = _card(api)
    _chain(LOCAL)
    assert _tap(api, card).json()["status"] == "enabled"
    assert _row(api)["enabled"] is True and "weekly_roundup" in taskterms.read()


def test_a_task_saved_with_an_empty_kind_gets_the_pick_as_an_unsent_kind_does(api):
    """An agent task's kind is empty, so sending `kind: ""` is the same as sending none: the cloud pick still carries its leave, and an unlisted name is still refused."""
    _make(api, model=CLOUD, kind="")
    assert (_row(api)["allow_cloud"], _row(api)["no_model"]) == (True, "")
    refused = api.post("/api/v1/schedule/tasks", json={"name": "typo", "task": "t", "tz": "UTC", "model": "ollama-local/not-listed", "kind": ""})
    assert refused.status_code == 400 and refused.json()["error"] == "bad_value"


@pytest.fixture
def told(monkeypatch):
    """What the vault is told the owner chose: `(pairs, source)` for each call."""
    heard: list[tuple[list, str]] = []
    monkeypatch.setattr(chosen_mod, "owner_chose", lambda pairs, *, source, **_: heard.append(([p for p in pairs if p], source)) or True)
    return heard


def test_the_model_a_task_was_made_with_is_the_owners_choice_once_they_switch_it_on_and_not_before(api, told):
    _make(api, model=LOCAL)
    assert told == [], "saving writes the task off and is no choice"
    assert _on(api).status_code == 200
    assert told == [([("ollama-local", "qwen3.8")], "task")]


def test_the_cards_tap_tells_the_vault_the_tasks_model_is_the_owners_choice_too(api, told):
    _make(api, model=LOCAL)
    assert told == []
    assert _tap(api, _card(api)).json()["status"] == "enabled"
    assert told == [([("ollama-local", "qwen3.8")], "task")]


def test_a_task_on_the_chat_chain_names_no_model_to_tell(api, told):
    _chain(LOCAL)
    _make(api)
    assert _on(api).status_code == 200
    assert told == [([], "task")]


def test_a_model_its_provider_no_longer_lists_runs_nothing_and_says_so_whatever_leave_it_has(api):
    modelcache.remember("anthropic", [])
    assert taskmodel.why_not({"model": CLOUD, "allow_cloud": True}) == taskmodel.NOT_LISTED
    assert taskmodel.why_not({"model": "gone/model", "allow_cloud": True}) == taskmodel.NOT_LISTED


def test_a_model_the_endpoint_says_it_cannot_serve_counts_for_nothing(api, monkeypatch):
    real = rows_mod.provider_rows
    monkeypatch.setattr(taskmodel.rows_mod, "provider_rows", lambda **kw: {k: {**v, "available": False} if k == LOCAL else v for k, v in real(**kw).items()})
    assert taskmodel.why_not({"model": LOCAL}) == taskmodel.NOT_LISTED
    assert taskmodel.why_not({"model": CLOUD, "allow_cloud": True}) == ""


def test_where_a_model_runs_is_its_endpoint_and_not_its_catalog_group(api, monkeypatch):
    """A local provider whose endpoint is another machine's is not on this one, and a custom endpoint on this machine is."""
    modelcache.remember("custom", ["mine"])
    elsewhere = {"ollama-local": None, "custom": ("http://127.0.0.1:9", {})}
    monkeypatch.setattr(taskmodel.rows_mod, "place_of", lambda slug: elsewhere.get(slug))
    assert taskmodel.why_not({"model": LOCAL}) == taskmodel.HELD_HERE, "an Ollama at someone else's address is not on this machine"
    assert taskmodel.why_not({"model": "custom/mine"}) == "", "a custom endpoint on this machine is"
    assert taskmodel.pick("custom/mine")["allow_cloud"] is True, "what a task may spend goes by the row's group, as the Models label does not move it"
    overlay_mod.write_key("routing", "background", ["custom/mine"], nest="models")
    assert taskmodel.background_reach() == "here"
    overlay_mod.write_key("routing", "background", [LOCAL], nest="models")
    assert taskmodel.background_reach() == "cloud"

"""The first-run grace (rt-31, `core/security/firstrun.py`)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.inference import modelcache
from core.security import firstrun
from tests.api.test_account import (ORIGIN, PASSWORD, _no_bearer, _no_state_outlives_a_test, door, widgets)  # noqa: F401
from tests.security.attacks import attack

CHAT = {"values": {"models.chain": ["ollama-local/qwen3.8"]}}


@pytest.fixture
def overlays(tmp_path, monkeypatch):
    """The overlay files a settings write lands in, and a provider that lists the model the steps choose."""
    from core.settings import store as settings_mod

    for env, name in (("OPENASSIST_ROUTING_OVERLAY", "routing.json"), ("OPENASSIST_SCHEDULE_OVERLAY", "schedule.json"),
                      ("OPENASSIST_POLICY_OVERLAY", "policy-overlay.json")):
        monkeypatch.setenv(env, str(tmp_path / name))
    monkeypatch.setattr(settings_mod, "_tell_the_guard", lambda: "")
    modelcache.remember("ollama-local", ["qwen3.8"])
    yield
    modelcache.forget("ollama-local")


def _first_run(door) -> TestClient:
    """The first account made from the page, as the first-run form makes it: no bearer, this door's origin."""
    made = _no_bearer(door, "POST", "/api/v1/setup", headers=ORIGIN, json={"username": "robin", "password": PASSWORD})
    assert made.status_code == 200, made.text
    browser = TestClient(door.app, cookies=made.cookies)
    browser.headers.pop("Authorization", None)
    return browser


def _put(browser, body):
    return _no_bearer(browser, "PUT", "/api/v1/settings", headers=ORIGIN, json=body)


def _asks(answer) -> bool:
    return answer.status_code == 403 and answer.json().get("error") == "presence_required"


@attack("rt-31")
def test_the_session_that_made_the_first_account_saves_the_chat_model_and_enrols_without_the_password(door, db_conn, overlays):
    browser = _first_run(door)
    saved = _put(browser, CHAT)
    assert saved.status_code == 200, saved.text
    enrol = _no_bearer(browser, "POST", "/api/v1/providers/anthropic/enrol", headers=ORIGIN, json={"key": "-".join(["typed", "in", "a", "test"])})
    assert not _asks(enrol), enrol.text
    row = db_conn.execute("SELECT began_ms, ends_ms, uses, last_used FROM first_run_grace").fetchone()
    assert row[1] - row[0] == firstrun.GRACE_MS == 30 * 60 * 1000
    assert row[2] == 2 and row[3] == "POST /api/v1/providers/{slug}/enrol"


@attack("rt-31")
@pytest.mark.parametrize("off_list", ["tool_allow", "task_on", "connect_start", "token", "other_setting", "model_and_other_setting"])
def test_the_grace_covers_nothing_off_its_list(door, db_conn, overlays, widgets, off_list):
    widgets()
    browser = _first_run(door)
    if off_list == "task_on":
        made = _no_bearer(browser, "POST", "/api/v1/schedule/tasks", headers=ORIGIN, json={
            "name": "weekly_list", "task": "List what I still owe.", "every": "week", "on": "fri", "at": "17:00",
            "tz": "America/Los_Angeles", "ns": "work"})
        assert made.status_code == 201, made.text
    method, path, body = {
        "tool_allow": ("PUT", "/api/v1/plugins/widgets/tools/create_issue", {"posture": "allow", "confirm": True}),
        "task_on": ("PUT", "/api/v1/schedule/jobs/weekly_list/enabled", {"enabled": True}),
        "connect_start": ("POST", "/api/v1/connect/google/start", None),
        "token": ("POST", "/api/v1/tokens", {"name": "t"}),
        "other_setting": ("PUT", "/api/v1/settings", {"values": {"caps.metered_budget_usd_per_day": 99}}),
        "model_and_other_setting": ("PUT", "/api/v1/settings", {"values": {**CHAT["values"], "ntfy.topic": "somewhere-new"}}),
    }[off_list]
    refused = _no_bearer(browser, method, path, headers=ORIGIN, **({"json": body} if body is not None else {}))
    assert _asks(refused), (off_list, refused.text)


@attack("rt-31")
def test_an_ordinary_sign_in_gets_no_grace(door, db_conn, overlays):
    _first_run(door)
    signed = door.post("/api/v1/login", json={"username": "robin", "password": PASSWORD})
    browser = TestClient(door.app, cookies=signed.cookies)
    browser.headers.pop("Authorization", None)
    assert _asks(_put(browser, CHAT))


@attack("rt-31")
def test_a_second_account_creation_and_a_bearer_create_get_none(door, db_conn, overlays):
    # THE BEARER'S CREATE (the command line) has no page to walk: it grants nothing, and no later create can.
    assert door.post("/api/v1/setup", json={"username": "robin", "password": PASSWORD}).status_code == 200
    assert db_conn.execute("SELECT COUNT(*) FROM first_run_grace").fetchone()[0] == 0
    again = _no_bearer(door, "POST", "/api/v1/setup", headers=ORIGIN, json={"username": "other", "password": PASSWORD})
    assert again.status_code == 409
    assert db_conn.execute("SELECT COUNT(*) FROM first_run_grace").fetchone()[0] == 0
    # ONE ROW EVER: a grant after one was ever made is refused, whatever session asks.
    assert firstrun.grant(db_conn, "first", now_ms=1) and not firstrun.grant(db_conn, "second", now_ms=2)
    assert not firstrun.holds(db_conn, "second", now_ms=3)


@attack("rt-31")
def test_the_grace_ends_with_the_steps_and_un_finishing_them_does_not_reopen_it(door, db_conn, overlays):
    browser = _first_run(door)
    copied = TestClient(door.app, cookies=browser.cookies)
    copied.headers.pop("Authorization", None)
    assert _put(browser, {"values": {"setup.state": "done"}}).status_code == 200
    assert _asks(_put(browser, CHAT))
    assert _put(copied, {"values": {"setup.state": "new"}}).status_code == 200
    assert _asks(_put(copied, CHAT)), "a copied cookie of an install whose steps are done gets nothing"


@attack("rt-31")
def test_the_grace_ends_at_thirty_minutes_and_at_sign_out(door, db_conn, overlays):
    browser = _first_run(door)
    db_conn.execute("UPDATE first_run_grace SET ends_ms = began_ms")
    db_conn.commit()
    assert _asks(_put(browser, CHAT))
    db_conn.execute("UPDATE first_run_grace SET ends_ms = began_ms + ?", (firstrun.GRACE_MS,))
    db_conn.commit()
    assert _no_bearer(browser, "POST", "/api/v1/logout", headers=ORIGIN).status_code == 200
    assert db_conn.execute("SELECT ended_ms FROM first_run_grace").fetchone()[0] is not None


def test_a_password_still_works_after_the_grace_and_the_wizard_save_goes_through(door, db_conn, overlays):
    browser = _first_run(door)
    assert _put(browser, {"values": {"setup.state": "done"}}).status_code == 200
    late = _put(browser, {**CHAT, "presence_password": PASSWORD})
    assert late.status_code == 200, late.text


@attack("rt-31")
def test_a_mode_card_decided_during_the_grace_still_asks(door, db_conn, overlays):
    """A card is never on the grace's list."""
    from tests.api.test_account import IRREVERSIBLE, _allow, _held_call

    browser = _first_run(door)
    card = _held_call(db_conn, rule="MODE:ask", command="rm -rf build", trace_id="trace-grace-mode", tool="bash", verdict=IRREVERSIBLE)
    assert _asks(_allow(browser, card))
    assert _put(browser, CHAT).status_code == 200, "the grace itself still holds"


def test_each_proof_is_logged_at_a_level_an_unconfigured_server_writes(door, db_conn, overlays, caplog):
    """Nothing configures logging in the door, so only what reaches `logging.lastResort` (WARNING) is written: the audit line must too."""
    import logging

    browser = _first_run(door)
    with caplog.at_level(logging.DEBUG, logger="core.api.v1.account"):
        assert _put(browser, CHAT).status_code == 200
    proved = [r for r in caplog.records if r.getMessage().startswith("presence proved by first run")]
    assert proved and all(r.levelno >= logging.lastResort.level for r in proved)


@attack("rt-31")
def test_a_marker_written_by_any_writer_ends_the_grace_for_good(door, db_conn, overlays):
    """`setup.state` set done by a direct store write (the command line), then back to new: the grace does not come back."""
    from core.settings import store as settings_mod

    browser = _first_run(door)
    settings_mod.set_values(db_conn, {"setup.state": "done"}, source="cli")
    settings_mod.set_values(db_conn, {"setup.state": "new"}, source="cli")
    db_conn.commit()
    assert _asks(_put(browser, CHAT))
    assert db_conn.execute("SELECT ended_ms FROM first_run_grace").fetchone()[0] is not None


@attack("rt-31")
def test_the_grace_enrols_a_first_key_and_never_replaces_one(door, db_conn, overlays):
    browser = _first_run(door)
    typed = "-".join(["typed", "in", "a", "test"])
    first = _no_bearer(browser, "POST", "/api/v1/providers/anthropic/enrol", headers=ORIGIN, json={"key": typed})
    assert first.status_code == 200 and first.json()["key_stored"], first.text
    again = _no_bearer(browser, "POST", "/api/v1/providers/anthropic/enrol", headers=ORIGIN, json={"key": typed + "-2"})
    assert _asks(again), again.text


def test_a_new_model_address_asks_for_the_password_in_the_grace_too_so_the_vaults_proxy_hears_of_it_in_the_same_request(door, db_conn, overlays):
    """The vault checks the password itself before its proxy carries a new host, so a save without one left the owner to find Settings › Models."""
    browser = _first_run(door)
    body = {"base_url": "https://models.example/v1"}
    asked = _no_bearer(browser, "POST", "/api/v1/providers/custom/enrol", headers=ORIGIN, json=body)
    assert _asks(asked), asked.text
    assert db_conn.execute("SELECT COUNT(*) FROM approvals").fetchone()[0] == 0, "nothing is filed before the password"
    saved = _no_bearer(browser, "POST", "/api/v1/providers/custom/enrol", headers=ORIGIN, json={**body, "presence_password": PASSWORD})
    assert saved.status_code == 200, saved.text
    assert saved.json()["approval"] and "takes your account password" not in saved.json().get("note", "")


@attack("rt-31")
def test_dropping_the_marker_after_a_direct_done_does_not_bring_the_grace_back(door, db_conn, overlays):
    """The reviewer's probe: `setup.state` done by a direct store write, nobody looks."""
    from core.settings import store as settings_mod

    browser = _first_run(door)
    settings_mod.set_values(db_conn, {"setup.state": "done"}, source="cli")
    db_conn.commit()
    assert _no_bearer(browser, "DELETE", "/api/v1/settings/setup.state", headers=ORIGIN).status_code == 200
    assert _asks(_put(browser, CHAT))


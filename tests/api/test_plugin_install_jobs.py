"""`POST /plugins/install` and `GET /plugins/install/{job}`."""

from __future__ import annotations

import importlib
import json
import time

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.plugins.app.installs import Installs
from core.plugins.domain import installcard
from tests.doubles import fresh_db
from tests.plugins import widgets
from tests.plugins.test_install_room import World, entry_raw, with_account

routes = importlib.import_module("core.api.v1.plugins_install")
TOKEN = "the-owners-bearer-not-a-real-secret"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def world(tmp_path) -> World:
    return World(tmp_path)


@pytest.fixture
def api(tmp_path, monkeypatch, world):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    (tmp_path / "audit").mkdir()
    db = tmp_path / "openassist.db"
    fresh_db(db).close()
    real = routes.collaborators
    monkeypatch.setattr(routes, "collaborators", lambda path: {
        **real(path), "load": lambda: world.listed, "rooms": world, "tickets": world, "profile": lambda: world.profile,
        "today": lambda: world.today, "registry": world, "known": lambda: world.known, "admitted": lambda: world.admitted})
    client = TestClient(create_app(db))
    client.headers.update(AUTH)
    return client


def add(api, source="checked:widgets"):
    return api.post("/api/v1/plugins/install", json={"source": source})


def settled(api, job: str) -> dict:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        got = api.get(f"/api/v1/plugins/install/{job}").json()
        if got["state"] != "installing":
            return got
        time.sleep(0.02)
    raise AssertionError("the install did not settle")


def test_an_install_ends_in_a_card_the_approvals_queue_shows_whole(api, world):
    job = add(api).json()["job"]
    got = settled(api, job)
    assert got["state"] == "needs_accept" and got["step"] == "card" and isinstance(got["card_id"], int) and "error" not in got

    (card,) = [a for a in api.get("/api/v1/approvals").json() if a["id"] == got["card_id"]]
    plugin = card["preview"]["plugin"]
    done = world.run()
    assert plugin == installcard.build(done.entry, done.origin, done.spec, done.tools, done.effects, done.assessment)
    assert card["preview"]["card_text"] == installcard.text(plugin) and card["rule"] == "PLUGIN:install"
    assert card["preview"]["action"] == "Install connector widgets 1.0" and card["risk"] == "leaves-box"
    detail = api.get(f"/api/v1/approvals/{got['card_id']}").json()
    assert detail["preview"]["plugin"] == plugin


def test_the_card_is_bound_to_what_the_owner_saw(api):
    """The tap's echo is taken over the whole card, so a card changed between the read and the tap decides nothing."""
    got = settled(api, add(api).json()["job"])
    shown = api.get(f"/api/v1/approvals/{got['card_id']}").json()
    assert shown["content_sha256"] and shown["preview_verified"] is True
    reply = api.post(f"/api/v1/approvals/{got['card_id']}/decide", json={"decision": "approve", "content_sha256": "0" * 64})
    assert reply.status_code == 409 and reply.json()["error"] == "changed"
    assert [a["id"] for a in api.get("/api/v1/approvals").json()] == [got["card_id"]]


def test_a_second_add_of_the_same_plugin_while_it_waits_is_the_same_job_and_a_second_card_is_not_filed(api, world):
    first = add(api).json()["job"]
    settled(api, first)
    assert add(api).json()["job"] == first and [e[0] for e in world.events].count("start") == 1
    assert len([a for a in api.get("/api/v1/approvals").json() if a["rule"] == "PLUGIN:install"]) == 1


def test_an_install_that_fails_says_the_steps_own_sentence_and_files_no_card_and_a_retry_is_a_new_job(api, world):
    world.refuse = "pull"
    first = add(api).json()["job"]
    got = settled(api, first)
    assert got["state"] == "failed" and got["step"] == "pulling" and got["error"].startswith("The image could not be fetched")
    assert "card_id" not in got and api.get("/api/v1/approvals").json() == []
    world.refuse = ""
    second = add(api).json()["job"]
    assert second != first and settled(api, second)["state"] == "needs_accept"


def test_an_error_nobody_expected_is_a_sentence_that_repeats_none_of_its_text(api, world, monkeypatch):
    def boom(*_args, **_kwargs):
        raise RuntimeError("secret-looking detail sk-ant-not-real")

    monkeypatch.setattr(world, "start", boom)
    got = settled(api, add(api).json()["job"])
    assert got["state"] == "failed" and "sk-ant" not in got["error"] and "log" in got["error"]


def test_a_launch_that_needs_an_account_with_no_oauth_secret_files_no_card_over_the_routes(tmp_path, monkeypatch, api, world):
    other = World(tmp_path, with_account(entry_raw(), oauth=False))
    monkeypatch.setattr(world, "listed", other.listed)
    got = settled(api, add(api).json()["job"])
    assert got["state"] == "failed" and "only an oauth secret can fill" in got["error"]
    assert api.get("/api/v1/approvals").json() == []


def test_a_source_that_is_neither_a_checked_name_nor_a_registry_name_fails_the_job_and_runs_nothing(api, world):
    got = settled(api, add(api, "https://example.com/p.tgz").json()["job"])
    assert got["state"] == "failed" and "checked list" in got["error"] and "registry" in got["error"] and world.events == []
    assert settled(api, add(api, "registry:not a name").json()["job"])["state"] == "failed" and world.events == []


def test_a_registry_name_nobody_has_a_record_of_fails_the_job_at_the_first_step_with_the_registrys_words(api, world):
    got = settled(api, add(api, "registry:io.example/widgets").json()["job"])
    assert got["state"] == "failed" and got["step"] == "resolving" and got["error"] == "Nothing by that name."
    assert world.events == [("record", "io.example/widgets")] and api.get("/api/v1/approvals").json() == []


@pytest.mark.parametrize("body", [{}, {"source": ""}, {"source": "   "}, {"source": 7}, {"source": "x" * 541}, {"source": ["checked:widgets"]}])
def test_a_request_without_a_source_is_a_400(api, body):
    assert api.post("/api/v1/plugins/install", json=body).status_code == 400


def test_an_unknown_job_is_a_404_and_nothing_is_open_without_the_owners_bearer(api):
    assert api.get("/api/v1/plugins/install/" + "0" * 32).status_code == 404
    bare = TestClient(api.app)
    bare.headers["Authorization"] = ""
    assert bare.post("/api/v1/plugins/install", json={"source": "checked:widgets"}).status_code == 401
    assert bare.get("/api/v1/plugins/install/" + "0" * 32).status_code == 401


def test_the_card_of_an_unreadable_row_can_only_be_denied(api):
    """A `PLUGIN:install` row whose digest is not a card, or names another install than its trace, shows nothing and decides nothing."""
    from contextlib import closing

    from core.db import migrate as migrations
    from core.security import approvals as approvals_store

    got = settled(api, add(api).json()["job"])
    with closing(migrations.connect(api.app.state.openassist_db)) as conn:
        conn.execute("UPDATE approvals SET trace_id = 'plugin-install:another' WHERE id = ?", (got["card_id"],))
        conn.commit()
        assert approvals_store.card_view(conn, got["card_id"])["verified"] is False
        conn.execute("UPDATE approvals SET trace_id = ?, input_digest = 'not a card' WHERE id = ?", ("plugin-install:" + got["card_id"].__str__(), got["card_id"]))
        conn.commit()
        assert approvals_store.card_view(conn, got["card_id"])["verified"] is False


def cards(api) -> list[dict]:
    return [a for a in api.get("/api/v1/approvals").json() if a["rule"] == "PLUGIN:install"]


def test_a_denied_card_is_not_handed_back_and_the_next_add_files_a_fresh_one(api, world):
    first = settled(api, add(api).json()["job"])
    assert api.post(f"/api/v1/approvals/{first['card_id']}/decide", json={"decision": "deny"}).status_code == 200
    assert cards(api) == []
    again = add(api).json()["job"]
    second = settled(api, again)
    assert second["state"] == "needs_accept" and second["card_id"] != first["card_id"]
    assert [c["id"] for c in cards(api)] == [second["card_id"]] and [e[0] for e in world.events].count("start") == 2


def test_an_expired_card_is_not_handed_back_either(api, world):
    from contextlib import closing

    from core.db import migrate as migrations

    first = settled(api, add(api).json()["job"])
    with closing(migrations.connect(api.app.state.openassist_db)) as conn:
        conn.execute("UPDATE approvals SET decided_at = 1, decision = 'expired' WHERE id = ?", (first["card_id"],))
        conn.commit()
    assert settled(api, add(api).json()["job"])["card_id"] != first["card_id"]


def test_an_install_the_console_forgot_leaves_one_pending_card_when_the_plugin_is_added_again(api, world):
    first = settled(api, add(api).json()["job"])
    api.app.state.plugin_installs = Installs()                       # a restart: the job is gone and its card stays
    second = settled(api, add(api).json()["job"])
    assert second["card_id"] != first["card_id"]
    assert [c["id"] for c in cards(api)] == [second["card_id"]]
    from contextlib import closing

    from core.db import migrate as migrations

    with closing(migrations.connect(api.app.state.openassist_db)) as conn:
        gone = conn.execute("SELECT decision, decided_via, decided_by FROM approvals WHERE id = ?", (first["card_id"],)).fetchone()
    assert tuple(gone) == ("expired", "withdrawn", "system")


def test_a_new_card_withdraws_the_pending_cards_of_that_plugin_and_no_other(api, world, tmp_path):
    from contextlib import closing

    from core.db import migrate as migrations
    from core.security import audit as audit_mod

    other = {"name": "gadgets", "version": "1", "spec_digest": "ab" * 32, "tools": [], "hosts": []}
    with closing(migrations.connect(api.app.state.openassist_db)) as conn:
        kept = audit_mod.file_plugin_install(conn, trace="plugin-install:other", job="other", plugin=other, by="job:plugin-install")
    mine = settled(api, add(api).json()["job"])
    assert {c["id"] for c in cards(api)} == {kept, mine["card_id"]}


def test_the_approvals_headline_for_an_entry_checked_at_a_digest_names_the_digest_and_never_zero(tmp_path, monkeypatch, api, world):
    raw = entry_raw()
    raw.pop("version")
    raw["digest"] = widgets.DIGEST
    monkeypatch.setattr(world, "listed", World(tmp_path, raw).listed)
    got = settled(api, add(api).json()["job"])
    detail = api.get(f"/api/v1/approvals/{got['card_id']}").json()
    short = "sha256:" + widgets.DIGEST.removeprefix("sha256:")[:12]
    assert detail["preview"]["action"] == f"Install connector widgets (checked at {short})"
    assert detail["preview"]["plugin"]["version"] == short and detail["preview"]["card_text"].startswith(f"Install widgets (checked at {short})?")


def test_a_package_source_from_a_caller_without_the_owners_bearer_starts_nothing_and_the_broker_is_never_asked(api, world):
    """A fetch starts only from a source the owner typed or after a tap: the install route is the owner's."""
    source = "package:https://downloads.example.org/a.tgz#sha256=" + "0" * 64
    for headers in ({"Authorization": ""}, {"Authorization": "Bearer not-the-owners-bearer"}, {"Authorization": "Basic bm9uZTpub25l"}):
        other = TestClient(api.app, headers=headers)
        assert other.post("/api/v1/plugins/install", json={"source": source}).status_code == 401
    assert world.events == []
    assert api.post("/api/v1/plugins/install", json={"source": source}).status_code == 200, "control: the owner's bearer opens the route"


def test_the_job_says_when_the_plugin_s_tools_alone_would_fill_the_default_local_model_and_the_card_is_the_same_either_way(api, world, monkeypatch):
    """A read of the job, never part of the sealed card, so the card the owner taps is the one it would have been without the line."""
    said = {"model": "qwen2.5:7b-instruct", "window": 16_384, "tools": 14_800}
    job = add(api).json()["job"]
    quiet = settled(api, job)
    assert "fit" not in quiet

    monkeypatch.setattr(routes, "fit_of", lambda result: said)
    loud = api.get(f"/api/v1/plugins/install/{job}").json()
    assert loud["fit"] == said and {k: v for k, v in loud.items() if k not in ("fit", "now_ms")} == {k: v for k, v in quiet.items() if k != "now_ms"}

    card = api.get(f"/api/v1/approvals/{quiet['card_id']}").json()
    assert "fit" not in json.dumps(card["preview"]["plugin"]), "the sealed card carries no window"


def test_a_job_that_is_not_waiting_for_a_tap_is_never_asked_for_a_fit(api, monkeypatch):
    asked = []
    monkeypatch.setattr(routes, "fit_of", lambda result: asked.append(result))
    job = add(api, "checked:no-such-plugin").json()["job"]
    got = settled(api, job)
    assert got["state"] == "failed" and "fit" not in got and asked == []


def test_an_install_cancelled_while_its_image_is_pulled_stops_before_any_room_or_card_and_one_at_its_card_step_cannot_be(api, world, monkeypatch):
    """Cancel is safe until the card step: the pull under way finishes, then the job stops."""
    import threading

    held, let_go, pull = threading.Event(), threading.Event(), world.pull

    def slow(image):
        held.set()
        let_go.wait(10)
        return pull(image)

    monkeypatch.setattr(world, "pull", slow)
    job = add(api).json()["job"]
    assert held.wait(10)
    running = api.get(f"/api/v1/plugins/install/{job}").json()
    assert (running["state"], running["step"], running["kind"], running["name"], running["title"], running["cancellable"]) == (
        "installing", "pulling", "install", "widgets", "Widgets", True)
    assert running["image"]["kind"] and running["started_ms"] <= running["step_ms"]
    cancelled = api.post(f"/api/v1/plugins/install/{job}/cancel")
    assert cancelled.status_code == 200 and cancelled.json()["state"] == "cancelled" and "cancellable" not in cancelled.json()
    # Its job is still in the pull: a second install of the source now would run beside it, so it is refused until the first has stopped.
    early = add(api)
    assert early.status_code == 409 and early.json()["error"] == "still_stopping"
    let_go.set()
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and not any(e[0] == "pull" for e in world.events):
        time.sleep(0.02)
    while api.app.state.plugin_installs.get(job).running and time.monotonic() < deadline:   # the step after the pull is where the job stops
        time.sleep(0.02)
    assert api.get(f"/api/v1/plugins/install/{job}").json()["state"] == "cancelled"
    assert not [e for e in world.events if e[0] in ("start", "mint")] and cards(api) == []

    done = settled(api, add(api).json()["job"])
    assert done["state"] == "needs_accept" and "cancellable" not in done
    refused = api.post(f"/api/v1/plugins/install/{add(api).json()['job']}/cancel")
    assert refused.status_code == 409 and refused.json()["error"] == "not_cancellable"
    assert api.post("/api/v1/plugins/install/" + "0" * 32 + "/cancel").status_code == 404

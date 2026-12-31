"""A space of the checked list installs through the plugins' one door (`docs/specs/spaces.md`)."""

from __future__ import annotations

import contextlib
import importlib
import json
import time

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.db import migrate as migrations
from core.plugins.adapters import policystore
from core.security import audit as audit_mod
from core.spaces.domain.manifest import parse_entry
from tests.doubles import fresh_db
from tests.plugins import widgets
from tests.plugins.test_install_room import World
from tests.plugins.test_registry_resolve import QUIET, recorded
from tests.spaces.test_manifest import HOMELAB, MINIMAL
from tests.api.test_plugins_install import Connect, Sentinel, Vault

install_routes = importlib.import_module("core.api.v1.plugins_install")
accept_routes = importlib.import_module("core.api.v1.plugins_accept")
space_routes = importlib.import_module("core.api.v1.spaces")
TOKEN = "the-owners-bearer-not-a-real-secret"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def world(tmp_path) -> World:
    return World(tmp_path)


@pytest.fixture
def events() -> list[str]:
    return []


@pytest.fixture
def sentinel(events) -> Sentinel:
    return Sentinel(events)


@pytest.fixture
def vault() -> Vault:
    return Vault()


@pytest.fixture
def connect(events) -> Connect:
    return Connect(events)


@pytest.fixture
def spaces():
    """The checked list's spaces: Homelab as the LLD writes it, and one with nothing to draw."""
    return {entry.name: entry for entry in (parse_entry({"name": "homelab", "space": HOMELAB}), parse_entry({"name": "notes", "space": MINIMAL}))}


@pytest.fixture
def api(tmp_path, monkeypatch, world, sentinel, vault, connect, spaces):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    (tmp_path / "audit").mkdir()
    db = tmp_path / "openassist.db"
    fresh_db(db).close()
    monkeypatch.setattr(space_routes.checked, "load", lambda: spaces)
    installing, accepting = install_routes.collaborators, accept_routes.collaborators
    monkeypatch.setattr(install_routes, "collaborators", lambda path: {
        **installing(path), "load": lambda: world.listed, "rooms": world, "tickets": world, "staging": world, "vault": vault,
        "profile": lambda: world.profile, "today": lambda: world.today, "registry": world, "known": lambda: world.known})
    monkeypatch.setattr(accept_routes, "collaborators", lambda path, redirect_uri="": {
        **accepting(path, redirect_uri), "load": lambda: world.listed, "sentinel": sentinel, "vault": vault, "connect": connect,
        "profile": lambda: world.profile, "today": lambda: world.today})
    client = TestClient(create_app(db))
    client.headers.update(AUTH)
    return client


def settle(api, source: str) -> dict:
    job = api.post("/api/v1/plugins/install", json={"source": source}).json()["job"]
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        got = api.get(f"/api/v1/plugins/install/{job}").json()
        if got["state"] != "installing":
            return got
        time.sleep(0.02)
    raise AssertionError("the install did not settle")


def card_of(api, source="checked:homelab") -> int:
    got = settle(api, source)
    assert got["state"] == "needs_accept", got
    return got["card_id"]


def tap(api, card_id: int, decision: str = "approve"):
    shown = api.get(f"/api/v1/approvals/{card_id}").json()["content_sha256"]
    return api.post(f"/api/v1/approvals/{card_id}/decide", json={"decision": decision, "content_sha256": shown})


def rewrite(api, card_id: int, change) -> None:
    """The approvals row as the agent's side could leave it: its card edited in place, the job untouched."""
    with contextlib.closing(migrations.connect(api.app.state.openassist_db)) as conn:
        job, plugin = audit_mod.plugin_install_from(conn.execute("SELECT input_digest FROM approvals WHERE id = ?", (card_id,)).fetchone()[0])
        change(plugin)
        conn.execute("UPDATE approvals SET input_digest = ? WHERE id = ?", (json.dumps({"job": job, "plugin": plugin}, sort_keys=True), card_id))
        conn.commit()


def listed(api) -> list[dict]:
    return api.get("/api/v1/spaces").json()


def nothing_ran(world, sentinel, vault, connect) -> None:
    assert world.events == [] and sentinel.asked == [] and vault.asked == [] and connect.started == []


def test_a_checked_space_files_a_card_at_low_with_no_room_no_ticket_and_no_image(api, world, vault):
    got = settle(api, "checked:homelab")
    assert got["state"] == "needs_accept" and got["step"] == "card" and "error" not in got
    shown = api.get(f"/api/v1/approvals/{got['card_id']}").json()
    plugin = shown["preview"]["plugin"]
    assert (plugin["name"], plugin["tier"], plugin["source"], plugin["tools"], plugin["hosts"], plugin["secrets"]) == (
        "homelab", "low", "checked:homelab", [], [], [])
    assert plugin["space"]["blocks"][0]["id"] == "hosts" and plugin["space"]["plugins"] == ["checked:proxmox", "registry:io.github.grafana/mcp-grafana"]
    assert shown["rule"] == "PLUGIN:install" and shown["preview"]["action"] == "Install space homelab"
    assert shown["preview"]["card_text"].startswith("Install the space homelab? From the checked list, low tier")
    assert world.events == [] and vault.asked == [], "no image pulled, no room, no ticket, no staged source, no vault asked"


def test_the_tap_writes_the_space_and_loads_connects_and_installs_nothing_else(api, world, sentinel, vault, connect):
    card_id = card_of(api)
    reply = tap(api, card_id)
    assert reply.status_code == 200 and reply.json()["status"] == "installed" and reply.json()["connect"] == []
    assert reply.json()["output"] == "It runs no code and installed no connector.", "the card's page says the space is made: this says what that does not, once, with no slug"
    (row,) = listed(api)
    assert (row["name"], row["title"], row["source"], row["memory"]) == ("homelab", "Homelab", "checked:homelab", {"area": "homelab", "sealed": False})
    assert policystore.files().names() == (), "no connector was written"
    nothing_ran(world, sentinel, vault, connect)
    assert api.get(f"/api/v1/approvals/{card_id}").json()["decision"] == "approved"


def test_not_now_writes_no_space(api, world, sentinel, vault, connect):
    card_id = card_of(api)
    assert tap(api, card_id, "deny").status_code == 200
    assert listed(api) == []
    nothing_ran(world, sentinel, vault, connect)


def test_removing_the_space_removes_it_and_says_the_memory_area_stays_and_opens_to_every_chat(api):
    tap(api, card_of(api))
    done = api.delete("/api/v1/spaces/homelab")
    assert done.status_code == 200
    assert done.json() == {"removed": True, "name": "homelab", "goes": [{"kind": "space", "name": "homelab", "says": "The space Homelab."}],
                           "stays": [{"kind": "memory", "says": "Its notes in the homelab memory area, which any chat can read once the space is gone."}]}
    assert listed(api) == []
    again = api.delete("/api/v1/spaces/homelab")
    assert again.status_code == 404 and again.json()["error"] == "no_such_space"


def test_removing_a_space_that_was_never_installed_is_a_404_and_leaves_the_others(api):
    tap(api, card_of(api, "checked:notes"))
    assert api.delete("/api/v1/spaces/homelab").status_code == 404
    assert [row["name"] for row in listed(api)] == ["notes"]


def test_the_removal_is_the_owners_alone(api):
    assert api.delete("/api/v1/spaces/homelab", headers={"Authorization": ""}).status_code == 401


def test_a_space_that_is_installed_cannot_be_added_again_and_the_job_says_why(api):
    tap(api, card_of(api))
    got = settle(api, "checked:homelab")
    assert got["state"] == "failed" and "already installed" in got["error"] and "card_id" not in got
    assert len(listed(api)) == 1


def test_a_name_an_installed_plugin_holds_is_a_clash_the_install_refuses(api):
    widgets.install(policystore.files(), name="homelab")
    got = settle(api, "checked:homelab")
    assert got["state"] == "failed" and "name of an installed connector" in got["error"]
    assert listed(api) == []


def test_a_plugin_installed_while_the_card_waited_makes_the_tap_write_nothing(api, sentinel):
    card_id = card_of(api)
    widgets.install(policystore.files(), name="homelab")
    reply = tap(api, card_id).json()
    assert reply["status"] == "failed" and "name of an installed connector" in reply["output"]
    assert listed(api) == [] and sentinel.asked == []


def test_a_card_edited_in_the_queue_is_not_the_card_the_console_built_and_writes_nothing(api):
    card_id = card_of(api)
    rewrite(api, card_id, lambda plugin: plugin["space"]["watch"][0].update(tool="delete_vm"))
    reply = tap(api, card_id).json()
    assert reply["status"] == "failed" and "not the card this console built" in reply["output"]
    assert listed(api) == []


def test_a_list_that_changed_after_the_card_was_filed_writes_nothing(api, spaces):
    card_id = card_of(api)
    spaces["homelab"] = parse_entry({"name": "homelab", "space": {**HOMELAB, "asks": ["Is the NAS up?"]}})
    reply = tap(api, card_id).json()
    assert reply["status"] == "failed" and "checked list changed" in reply["output"]
    assert listed(api) == []


def test_a_second_tap_on_the_same_card_installs_once(api):
    card_id = card_of(api)
    assert tap(api, card_id).json()["status"] == "installed"
    again = tap(api, card_id)
    assert again.status_code != 200 or again.json()["status"] != "installed"
    assert len(listed(api)) == 1


def test_a_registry_server_cannot_take_a_checked_spaces_name(api, world, spaces):
    world.records, world.bins = {QUIET: recorded(QUIET)}, {"adeu": "dist/index.js"}
    spaces["adeu"] = parse_entry({"name": "adeu", "space": {**MINIMAL, "name": "adeu"}})
    got = settle(api, "registry:ai.adeu/adeu")
    assert got["state"] == "failed" and "connector or a space on the checked list" in got["error"]
    assert policystore.files().names() == ()


def test_a_plugin_source_still_takes_the_plugin_route_beside_spaces(api, world):
    got = settle(api, "checked:widgets")
    assert got["state"] == "needs_accept" and "start" in world.kinds()


def test_an_unreadable_list_of_spaces_fails_the_job_in_a_sentence_and_never_installs(api, monkeypatch):
    from core.spaces.ports import StoreError

    def broken():
        raise StoreError("the checked spaces could not be read (ValueError)")

    monkeypatch.setattr(space_routes.checked, "load", broken)
    got = settle(api, "checked:homelab")
    assert got["state"] == "failed" and "could not be read" in got["error"] and listed(api) == []

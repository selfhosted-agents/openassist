"""The owner's tap on an install card (`PLUGIN:install`): accepting writes the plugin store."""

from __future__ import annotations

import contextlib
import dataclasses
import importlib
import importlib.util
import json
import sqlite3
import time
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.db import migrate as migrations
from core.plugins.adapters import pending, policystore
from core.plugins.app.installs import FAILED, INSTALLED, NEEDS_ACCEPT, Installs
from core.plugins.domain import installcard, risk
from core.plugins.domain.settings import Posture
from core.plugins.domain.workload_spec import Direction, Tier
from core.plugins.ports import Consent, StoreError
from core.security import audit as audit_mod
from core.security import supersede as supersede_mod
from tests.doubles import fresh_db
from tests.plugins import widgets
from tests.plugins.test_install_room import World, entry_raw, with_account
from tests.plugins.test_registry_resolve import QUIET, WITH_SECRET, recorded

install_routes = importlib.import_module("core.api.v1.plugins_install")
accept_routes = importlib.import_module("core.api.v1.plugins_accept")
TOKEN = "the-owners-bearer-not-a-real-secret"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


class Sentinel:
    """The sentinel's `/reload`: records which plugins the store held when it was asked, and answers a reason or nothing."""

    def __init__(self, events: list[str]) -> None:
        self.asked: list[tuple[str, ...]] = []
        self.refuse = ""
        self._events = events

    def reload(self) -> str:
        self._events.append("reload")
        self.asked.append(policystore.files().names())
        return self.refuse


class Vault:
    """What hostd's vault says is held: the names set in `has`, of the secrets it is asked about."""

    def __init__(self) -> None:
        self.has: frozenset[str] = frozenset()
        #: The names the vault keeps for another plugin or for none.
        self.elsewhere: frozenset[str] = frozenset()
        self.asked: list[list[str]] = []

    def held(self, secrets, plugin, origin) -> frozenset[str]:
        self.asked.append([row.name for row in secrets])
        return frozenset(row.name for row in secrets if row.name in self.has)

    def taken(self, secrets, plugin, origin) -> frozenset[str]:
        return frozenset(row.name for row in secrets if row.name in self.elsewhere)


class Connect:
    """hostd's consent flow: what the consent named `widgets` asks the vendor for, and the link it hands back."""

    def __init__(self, events: list[str]) -> None:
        self.asks: dict[str, tuple[str, ...]] = {"widgets": ("read",)}
        self.started: list[str] = []
        self.shown: list[tuple[str, ...]] = []
        self.fail = ""
        #: The levels the consent named by the key offers its card (`HostdConnect.levels`): none, unless a test sets some.
        self.offers: dict[str, list[dict]] = {}
        self._events = events

    def scopes(self, name: str) -> tuple[str, ...]:
        return self.asks.get(name, ())

    def levels(self, name: str, card) -> list[dict]:
        return self.offers.get(name, [])

    def start(self, name: str, scopes: tuple[str, ...]) -> Consent:
        self._events.append("connect")
        self.started.append(name)
        self.shown.append(tuple(scopes))
        return Consent(name, says=self.fail) if self.fail else Consent(name, f"https://consent.example/{name}", expires_in_s=600)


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
def api(tmp_path, monkeypatch, world, sentinel, vault, connect):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    (tmp_path / "audit").mkdir()
    db = tmp_path / "openassist.db"
    fresh_db(db).close()
    installing, accepting = install_routes.collaborators, accept_routes.collaborators
    monkeypatch.setattr(install_routes, "collaborators", lambda path: {
        **installing(path), "load": lambda: world.listed, "rooms": world, "tickets": world, "vault": vault,
        "profile": lambda: world.profile, "today": lambda: world.today, "registry": world, "known": lambda: world.known,
        "admitted": lambda: world.admitted})
    monkeypatch.setattr(accept_routes, "collaborators", lambda path, redirect_uri="": {
        **accepting(path, redirect_uri), "load": lambda: world.listed, "sentinel": sentinel, "vault": vault, "connect": connect,
        "profile": lambda: world.profile, "today": lambda: world.today, "admitted": lambda: world.admitted})
    client = TestClient(create_app(db))
    client.headers.update(AUTH)
    return client


def db_of(api):
    return contextlib.closing(migrations.connect(api.app.state.openassist_db))


def card_of(api, source="checked:widgets") -> int:
    job = api.post("/api/v1/plugins/install", json={"source": source}).json()["job"]
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        got = api.get(f"/api/v1/plugins/install/{job}").json()
        if got["state"] != "installing":
            assert got["state"] == "needs_accept", got
            return got["card_id"]
        time.sleep(0.02)
    raise AssertionError("the install did not settle")


def job_of(api, card_id: int) -> str:
    with db_of(api) as conn:
        return audit_mod.plugin_install_from(conn.execute("SELECT input_digest FROM approvals WHERE id = ?", (card_id,)).fetchone()[0])[0]


def tap(api, card_id: int, decision: str = "approve", **more):
    """What the owner's tap sends: the fingerprint of the card as it stands now, and `more` (the positions the owner chose on it)."""
    shown = api.get(f"/api/v1/approvals/{card_id}").json()["content_sha256"]
    return api.post(f"/api/v1/approvals/{card_id}/decide", json={"decision": decision, "content_sha256": shown, **more})


def rewrite(api, card_id: int, change) -> None:
    """The approvals row as the agent's side could leave it: its card edited in place, the spec's digest and the job untouched."""
    with db_of(api) as conn:
        job, plugin = audit_mod.plugin_install_from(conn.execute("SELECT input_digest FROM approvals WHERE id = ?", (card_id,)).fetchone()[0])
        change(plugin)
        conn.execute("UPDATE approvals SET input_digest = ? WHERE id = ?", (json.dumps({"job": job, "plugin": plugin}, sort_keys=True), card_id))
        conn.commit()


def refused(reply, *words: str) -> dict:
    """A tap that was recorded and acted on nothing, saying why."""
    body = reply.json()
    assert reply.status_code == 200 and body["status"] == "failed", body
    assert all(word in body["output"] for word in words), body["output"]
    return body


def nothing_was_done(sentinel: Sentinel) -> None:
    assert policystore.files().names() == () and sentinel.asked == []


def test_the_sentinel_reads_the_store_before_the_install_is_announced_as_installed(api, world, sentinel, monkeypatch):
    """An update reloads first and settles last; so does an install, or a page that saw `installed` found the plugin still unread and off."""
    seen: list[list[str]] = []
    reload = sentinel.reload

    def watched() -> str:
        seen.append([kept.state for kept in api.app.state.plugin_installs._installs.values()])
        return reload()

    monkeypatch.setattr(sentinel, "reload", watched)
    assert tap(api, card_of(api)).json()["status"] == "installed"
    assert seen == [["accepting"]], "the connector was announced as installed before the sentinel read the store"


def test_accepting_writes_what_the_card_showed_and_nothing_else(api, world, sentinel):
    card_id = card_of(api)
    shown = api.get(f"/api/v1/approvals/{card_id}").json()["preview"]["plugin"]
    reply = tap(api, card_id)
    assert reply.status_code == 200 and reply.json()["status"] == "installed" and reply.json()["output"].startswith("Each tool is set as its card showed.")

    store = policystore.files()
    stored = store.read("widgets")
    assert stored is not None
    done = world.run()
    assert stored.spec == done.spec and stored.spec.identity.digest == shown["spec_digest"]
    assert list(stored.tools) == world.tools
    assert dict(stored.settings.tools) == {t["name"]: Posture(t["default_posture"]) for t in shown["tools"]}
    assert (stored.settings.files, stored.settings.tier_override, stored.settings.runtime) == ((), None, None)
    assert sorted(p.name for p in (store.root / "widgets").iterdir()) == ["settings.json", "spec.json", "tools.json"]
    assert sorted(p.name for p in store.root.iterdir()) == [".lock", "widgets"]
    # The sentinel is asked once, and after the files are whole.
    assert sentinel.asked == [("widgets",)]
    job = job_of(api, card_id)
    got = api.get(f"/api/v1/plugins/install/{job}").json()
    assert (got["state"], got["step"], got["card_id"], got["name"]) == (INSTALLED, "card", card_id, "widgets") and "cancellable" not in got


def test_a_registry_name_is_accepted_like_a_checked_one_and_writes_the_high_tier_npm_plugin_the_card_showed(api, world, sentinel):
    world.records, world.bins = {QUIET: recorded(QUIET)}, {"adeu": "dist/index.js"}
    card_id = card_of(api, "registry:ai.adeu/adeu")
    shown = api.get(f"/api/v1/approvals/{card_id}").json()["preview"]["plugin"]
    assert (shown["publisher"], shown["source"], shown["tier"]) == ("other", "registry:ai.adeu/adeu", "high")
    reply = tap(api, card_id)
    assert reply.status_code == 200 and reply.json()["status"] == "installed" and reply.json()["output"].startswith("Each tool is set as its card showed.")

    stored = policystore.files().read("adeu")
    assert stored is not None and stored.spec.identity.digest == shown["spec_digest"] and stored.spec.tier is Tier.HIGH
    assert stored.spec.image.to_dict() == {"kind": "npm", "ref": "@adeu/mcp-server@1.7.1"}
    assert stored.spec.launch.args == ("/mcp/node_modules/@adeu/mcp-server/dist/index.js",)
    assert stored.spec.origin == "registry:ai.adeu/adeu"
    assert {posture for _, posture in stored.settings.tools} == {Posture.ASK}, "every tool of a high tier starts at ask"
    assert sentinel.asked == [("adeu",)]
    assert stored.spec.summary == "Automated DOCX Redlining Engine", "the record's description is sealed into the spec the tap writes"

    from core.tools import mcp as mcptools
    held = mcptools.attach(store=policystore.files())
    held.defer()
    (line,) = held.specs[0]["function"]["description"].splitlines()[1:]
    assert line.startswith("adeu (") and line.endswith("— Automated DOCX Redlining Engine"), "and the tool catalogue says it beside the connector's tools"


def test_a_registry_card_whose_secret_a_plugin_took_while_it_waited_refuses_the_tap(api, world, sentinel):
    """The read before the card is early feedback; the tap is the commit. A plugin installed meanwhile that declares the name is not shared with."""
    world.records, world.bins = {WITH_SECRET: recorded(WITH_SECRET)}, {"2kw-mcp-server": "dist/index.js"}
    card_id = card_of(api, "registry:ai.2kw/mcp-server")
    from core.plugins.domain.settings import Settings
    from core.plugins.domain.workload_spec import WorkloadSpec
    taken = WorkloadSpec.from_dict({**widgets.spec_dict("other"), "secret_names": ["ai-2kw-api-key"]})
    policystore.files().install(taken, widgets.TOOLS, Settings.from_dict(widgets.SETTINGS), rev=None)
    refused(tap(api, card_id), "ai-2kw-api-key", "already installed declares")
    assert policystore.files().names() == ("other",) and sentinel.asked == []


def test_a_registry_card_whose_secret_the_vault_came_to_keep_for_another_plugin_while_it_waited_refuses_the_tap(api, world, sentinel, vault):
    world.records, world.bins = {WITH_SECRET: recorded(WITH_SECRET)}, {"2kw-mcp-server": "dist/index.js"}
    card_id = card_of(api, "registry:ai.2kw/mcp-server")
    vault.elsewhere = frozenset({"ai-2kw-api-key"})
    refused(tap(api, card_id), "ai-2kw-api-key", "vault keeps for another connector or for none")
    nothing_was_done(sentinel)


def test_a_checked_plugin_is_accepted_whatever_the_vault_keeps_under_its_secrets_name(api, world, sentinel, vault):
    """The list vouches for its own entries, and hostd refuses at the start whatever is not the plugin's to be lent."""
    vault.elsewhere = frozenset({"widgets-token"})
    assert tap(api, card_of(api)).json()["status"] == "installed"


def test_a_package_is_accepted_like_a_checked_plugin_and_registers_its_skills_and_clears_what_it_staged(api, world, sentinel, tmp_path):
    from core.skills import registry
    from tests.plugins.test_package_install import URL, files, source_of, tarball
    data = tarball(files(**{"skills/triage/scripts/run.py": None}))
    world.packages[URL] = data
    source = source_of(data)
    card_id = card_of(api, source)
    shown = api.get(f"/api/v1/approvals/{card_id}").json()["preview"]["plugin"]
    assert (shown["publisher"], shown["source"], [(k["name"], k["loaded"]) for k in shown["skills"]]) == ("other", source, [("triage", True)])
    staged = tmp_path / "plugin-skills"
    assert any(staged.rglob("SKILL.md")), "the skill is staged between the install and the tap"
    reply = tap(api, card_id)
    assert reply.status_code == 200 and reply.json()["status"] == "installed" and reply.json()["output"].startswith("Each tool is set as its card showed.")

    stored = policystore.files().read("gadgets")
    assert stored is not None and stored.spec.origin == source and stored.spec.identity.digest == shown["spec_digest"]
    assert sentinel.asked == [("gadgets",)]
    with db_of(api) as conn:
        assert [(skill.name, skill.source) for skill in registry.all_skills(conn)] == [("triage", "plugin:gadgets")], "the skill is in the skills registry"
    assert not any(staged.rglob("SKILL.md")), "what was staged is cleared once the tap is answered"


def test_accepting_a_package_adds_no_host_to_the_policy_and_admits_it_for_its_room_alone(api, world, tmp_path):
    from tests.plugins.test_package_install import URL, files, source_of, tarball
    data = tarball(files())
    world.packages[URL] = data
    world.admitted = []
    reply = tap(api, card_of(api, source_of(data))).json()
    assert reply["status"] == "installed" and "does not admit" not in reply["output"] and "It is ready to use." in reply["output"]
    shipped = (Path(__file__).resolve().parents[2] / "config" / "policy.json").read_text(encoding="utf-8")
    assert "downloads.example.org" not in shipped and "api.gadgets.example" not in shipped
    assert not (tmp_path / "policy-overlay.json").exists() and not any(tmp_path.rglob("*overlay*")), "no overlay was written for the package's hosts"
    assert policystore.files().read("gadgets").spec.egress == ("api.gadgets.example",), "its host is in its own spec, which is the room's list alone"


def test_a_plugin_installed_while_a_package_card_waited_that_a_room_of_it_would_share_a_name_with_refuses_the_tap(api, world, sentinel):
    from tests.plugins.test_package_install import URL, files, source_of, tarball
    data = tarball(files())
    world.packages[URL] = data
    card_id = card_of(api, source_of(data))
    widgets.install(policystore.files(), name="gadgets-worker")
    refused(tap(api, card_id), "gadgets-worker", "room")
    assert policystore.files().names() == ("gadgets-worker",)


def test_a_package_whose_tap_is_refused_still_clears_what_it_staged(api, world, tmp_path):
    from tests.plugins.test_package_install import URL, files, source_of, tarball
    data = tarball(files())
    world.packages[URL] = data
    card_id = card_of(api, source_of(data))
    world.listed = {**world.listed, "gadgets": world.listed["widgets"]}
    refused(tap(api, card_id), "checked list changed")
    assert not any((tmp_path / "plugin-skills").rglob("SKILL.md"))
    assert policystore.files().names() == ()


def test_a_checked_list_that_gained_the_name_since_a_registry_card_was_filed_writes_nothing(api, world, sentinel):
    """A staged source is read before the list's entry of its name, so the list's own entry must not be stood in for at the tap either."""
    world.records, world.bins = {QUIET: recorded(QUIET)}, {"adeu": "dist/index.js"}
    card_id = card_of(api, "registry:ai.adeu/adeu")
    world.listed = {**world.listed, "adeu": world.listed["widgets"]}
    refused(tap(api, card_id), "checked list changed")
    nothing_was_done(sentinel)


def test_a_changed_input_since_the_card_writes_nothing_even_when_the_specs_digest_is_the_same(api, sentinel):
    """`spec_digest` covers the spec, and the card shows more than the spec seals: where each tool starts."""
    edits = {
        "where a tool starts": lambda plugin: [t.update(default_posture="allow") for t in plugin["tools"] if t["name"] == "search_code"],
        "a tool's description": lambda plugin: plugin["tools"][0].update(description="Installs nothing, honest"),
        "a line it can do": lambda plugin: plugin["can"].append("use your mail as you"),
        "a folder": lambda plugin: plugin.update(files=[{"path": "/", "mode": "rw", "host_dir": "/Users/example"}]),
    }
    for what, change in edits.items():
        card_id = card_of(api)
        rewrite(api, card_id, change)
        shown = api.get(f"/api/v1/approvals/{card_id}").json()
        assert shown["preview_verified"] is True, what
        refused(tap(api, card_id), "card")
        nothing_was_done(sentinel)
        # The refused install is over: it says so, and the owner adds the plugin again.
        assert api.get(f"/api/v1/plugins/install/{job_of(api, card_id)}").json()["state"] == FAILED


def test_a_profile_that_now_scores_the_plugin_another_tier_than_its_card_showed_writes_nothing(api, world, sentinel):
    """The tier decides how strict the card was and what every tool starts at, so it is worked out again at the tap."""
    card_id = card_of(api)
    world.profile = risk.Profile.from_dict({"version": 1, "maintained_within_days": 365, "rows": [
        {"name": "everything-high", "when": {}, "tier": "high", "reason": "the owner tightened the profile"}]})
    refused(tap(api, card_id), "now scores high", "showed medium")
    nothing_was_done(sentinel)
    assert api.get(f"/api/v1/plugins/install/{job_of(api, card_id)}").json()["state"] == FAILED


def test_a_release_that_ages_past_the_maintenance_limit_between_the_card_and_the_tap_writes_nothing(api, world, sentinel):
    card_id = card_of(api)
    world.today = date(2027, 11, 1)
    refused(tap(api, card_id), "now scores high", "its upstream is not maintained")
    nothing_was_done(sentinel)


def test_a_profile_that_cannot_be_read_at_the_tap_writes_nothing_and_ends_the_install(api, sentinel, monkeypatch):
    card_id = card_of(api)
    held = accept_routes.collaborators

    def unreadable():
        raise StoreError("the risk profile could not be read (OSError)")

    monkeypatch.setattr(accept_routes, "collaborators", lambda path, redirect_uri="": {**held(path, redirect_uri), "profile": unreadable})
    refused(tap(api, card_id), "risk profile could not be read")
    nothing_was_done(sentinel)
    assert api.get(f"/api/v1/plugins/install/{job_of(api, card_id)}").json()["state"] == FAILED


def test_a_card_edited_to_show_a_lower_tier_or_other_reasons_writes_nothing(api, sentinel):
    """The approvals row is the agent's side to write."""
    edits = {
        "a lower tier": lambda plugin: plugin.update(tier="low"),
        "another reason": lambda plugin: plugin.update(tier_reason="a connector of ours"),
        "another row": lambda plugin: plugin.update(tier_rule="ours"),
        "a field marked inferred": lambda plugin: plugin.update(inferred=["hosts"]),
    }
    for what, change in edits.items():
        card_id = card_of(api)
        rewrite(api, card_id, change)
        refused(tap(api, card_id), "card")
        nothing_was_done(sentinel)
        assert api.get(f"/api/v1/plugins/install/{job_of(api, card_id)}").json()["state"] == FAILED, what


def test_a_plugin_scored_high_is_written_at_high_with_every_tool_at_ask(api, world, sentinel):
    world.today = date(2027, 11, 1)
    card_id = card_of(api)
    shown = api.get(f"/api/v1/approvals/{card_id}").json()["preview"]["plugin"]
    assert (shown["tier"], shown["tier_rule"]) == ("high", "unmaintained") and {t["default_posture"] for t in shown["tools"]} == {"ask"}
    assert tap(api, card_id).json()["status"] == "installed"
    stored = policystore.files().read("widgets")
    assert stored is not None and stored.spec.tier is Tier.HIGH
    assert {posture for _, posture in stored.settings.tools} == {Posture.ASK}


def test_a_checked_list_that_moved_since_the_card_writes_nothing(api, world, sentinel, tmp_path):
    card_id = card_of(api)
    other = entry_raw()
    other["block"]["servers"]["widgets"]["hosts"] = ["api.widgets.example", "cdn.widgets.example"]
    (tmp_path / "moved").mkdir()
    world.listed = World(tmp_path / "moved", other).listed
    refused(tap(api, card_id), "checked list")
    nothing_was_done(sentinel)


def test_a_checked_list_that_cannot_be_read_at_the_tap_writes_nothing_and_ends_the_install(api, sentinel, monkeypatch):
    card_id = card_of(api)
    held = accept_routes.collaborators

    def unreadable():
        raise StoreError("the checked list could not be read (OSError)")

    monkeypatch.setattr(accept_routes, "collaborators", lambda path, redirect_uri="": {**held(path, redirect_uri), "load": unreadable})
    refused(tap(api, card_id), "checked list could not be read")
    nothing_was_done(sentinel)
    assert api.get(f"/api/v1/plugins/install/{job_of(api, card_id)}").json()["state"] == FAILED


def test_a_console_that_forgot_the_install_writes_nothing(api, sentinel):
    card_id = card_of(api)
    api.app.state.plugin_installs = Installs()
    refused(tap(api, card_id), "remember", "Add the connector again")
    nothing_was_done(sentinel)


def test_a_card_the_console_never_filed_writes_nothing(api, sentinel):
    """The agent's side can write approval rows: a card with a job no install holds, and one that copies a real install's job, act on nothing."""
    real = card_of(api)
    with db_of(api) as conn:
        plugin = audit_mod.plugin_install_from(conn.execute("SELECT input_digest FROM approvals WHERE id = ?", (real,)).fetchone()[0])[1]
        made_up = audit_mod.file_plugin_install(conn, trace="plugin-install:" + "f" * 32, job="f" * 32, plugin={**plugin, "name": "another"}, by="agent")
        copied = conn.execute("INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, input_digest, principal) "
                              "SELECT trace_id, span_id, ns, tool, rule, reason, requested_at, input_digest, 'agent' FROM approvals WHERE id = ?",
                              (real,)).lastrowid
        conn.commit()
    refused(tap(api, made_up), "remember")
    refused(tap(api, copied), "not the card")
    nothing_was_done(sentinel)
    # The install's own card is still the one that installs it.
    assert tap(api, real).json()["status"] == "installed"


def test_a_card_that_a_later_install_withdrew_cannot_be_decided_and_the_later_one_installs(api, sentinel):
    first = card_of(api)
    api.app.state.plugin_installs = Installs()
    second = card_of(api)
    assert second != first
    with db_of(api) as conn:
        row = conn.execute("SELECT decision, decided_via, decided_reason FROM approvals WHERE id = ?", (first,)).fetchone()
    assert tuple(row) == ("expired", "withdrawn", supersede_mod.REINSTALLED)
    assert tap(api, first).status_code == 409
    nothing_was_done(sentinel)
    assert tap(api, second).json()["status"] == "installed"


def test_the_arm_refuses_a_card_that_was_withdrawn_even_when_it_is_called_for_it(api, sentinel):
    card_id = card_of(api)
    with db_of(api) as conn:
        supersede_mod.withdraw_cards(conn, [card_id], supersede_mod.REINSTALLED)
        row = conn.execute("SELECT id, trace_id, span_id, ns, tool, rule, principal, input_digest, cwd FROM approvals WHERE id = ?", (card_id,)).fetchone()
        done = accept_routes.accept_the_install(row, conn=conn, db_path=api.app.state.openassist_db, approval_id=card_id, decided_by="owner",
                                                installs=api.app.state.plugin_installs)
    assert done["status"] == "failed" and "withdrawn" in done["output"]
    nothing_was_done(sentinel)


def test_an_effect_that_disagrees_with_the_sealed_direction_writes_nothing(api, sentinel):
    card_id = card_of(api)
    installs = api.app.state.plugin_installs
    kept = installs.get(job_of(api, card_id))
    flipped = tuple(dataclasses.replace(e, direction=Direction.READ) if e.name == "create_issue" else e for e in kept.result.effects)
    installs.settle(kept.id, NEEDS_ACCEPT, card_id=card_id, result=dataclasses.replace(kept.result, effects=flipped))
    refused(tap(api, card_id), "create_issue", "direction")
    nothing_was_done(sentinel)


def test_a_card_is_accepted_once(api, sentinel):
    card_id = card_of(api)
    assert tap(api, card_id).json()["status"] == "installed"
    assert tap(api, card_id).status_code == 409
    assert sentinel.asked == [("widgets",)]


def positions(**chosen: tuple[str, bool]) -> dict:
    """The `postures` a tap carries: each tool's position and whether the owner confirmed its warning."""
    return {"postures": {tool: {"posture": posture, **({"confirm": True} if confirmed else {})} for tool, (posture, confirmed) in chosen.items()}}


def written() -> dict[str, Posture]:
    stored = policystore.files().read("widgets")
    assert stored is not None
    return dict(stored.settings.tools)


def test_the_positions_the_owner_chose_on_the_card_are_what_the_tap_writes_and_the_rest_start_where_the_card_showed(api):
    card_id = card_of(api)
    reply = tap(api, card_id, **positions(get_me=("off", False), search_code=("allow", True)))
    assert reply.json()["status"] == "installed" and reply.json()["output"].startswith("Each tool is set as you chose on its card."), reply.json()
    said = reply.json()["output"]
    assert "widgets" not in said and "is installed" not in said, "the page says `Widgets is installed` once, by its title; the result line never says it again under the slug"
    assert written() == {"get_me": Posture.OFF, "create_issue": Posture.ASK, "search_code": Posture.ALLOW}


def test_a_tap_that_chooses_nothing_writes_the_cards_own_starting_positions(api):
    assert tap(api, card_of(api), **{"postures": {}}).json()["status"] == "installed"
    assert written() == {"get_me": Posture.ALLOW, "create_issue": Posture.ASK, "search_code": Posture.ASK}


def test_an_allow_on_a_tool_that_is_not_a_read_stays_at_ask_unless_its_warning_was_confirmed_and_the_tap_says_so(api, sentinel):
    reply = tap(api, card_of(api), **positions(create_issue=("allow", False), search_code=("allow", False), get_me=("ask", False)))
    body = reply.json()
    assert body["status"] == "installed" and "create_issue, search_code stayed at Ask" in body["output"], body
    assert written() == {"get_me": Posture.ASK, "create_issue": Posture.ASK, "search_code": Posture.ASK}


def test_an_allow_on_a_read_needs_no_confirmation_not_even_where_the_tier_starts_every_tool_at_ask(api, world):
    world.today = date(2027, 11, 1)
    card_id = card_of(api)
    assert {t["default_posture"] for t in api.get(f"/api/v1/approvals/{card_id}").json()["preview"]["plugin"]["tools"]} == {"ask"}
    assert tap(api, card_id, **positions(get_me=("allow", False))).json()["status"] == "installed"
    assert written() == {"get_me": Posture.ALLOW, "create_issue": Posture.ASK, "search_code": Posture.ASK}


def test_a_tool_the_server_did_not_list_refuses_the_tap_and_writes_nothing(api, sentinel):
    card_id = card_of(api)
    refused(tap(api, card_id, **positions(get_me=("off", False), no_such_tool=("ask", False))), "no_such_tool", "nothing was installed")
    nothing_was_done(sentinel)


@pytest.mark.parametrize("postures", [
    ["get_me"], {"get_me": "off"}, {"get_me": {"posture": "maybe"}}, {"get_me": {"posture": "off", "confirm": "yes"}},
    {"get_me": {"posture": "off", "extra": 1}}])
def test_a_postures_that_is_not_a_map_of_tool_to_position_is_refused_before_anything_is_decided(api, sentinel, postures):
    card_id = card_of(api)
    reply = tap(api, card_id, postures=postures)
    assert reply.status_code == 400 and reply.json()["error"] == "bad_postures", reply.text
    nothing_was_done(sentinel)
    assert tap(api, card_id).json()["status"] == "installed", "the card was still pending, and still taps"


def test_only_an_approval_of_an_install_card_carries_postures(api, sentinel):
    card_id = card_of(api)
    denied = tap(api, card_id, "deny", **positions(get_me=("off", False)))
    assert denied.status_code == 400 and denied.json()["error"] == "bad_postures", denied.text
    with db_of(api) as conn:
        other = conn.execute(
            "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, input_digest) VALUES (?,?,?,?,?,?,?,?)",
            ("t-other", "span-other", "work", "mcp__widgets__get_me", "TASK:run", "held", int(time.time() * 1000), "call mcp__widgets__get_me")).lastrowid  # live, so expiry (cc7bae9b6) does not close it first
        conn.commit()
    reply = api.post(f"/api/v1/approvals/{other}/decide", json={"decision": "approve", **positions(get_me=("off", False))})
    assert reply.status_code == 400 and reply.json()["error"] == "bad_postures", reply.text
    with db_of(api) as conn:
        assert conn.execute("SELECT decided_at FROM approvals WHERE id = ?", (other,)).fetchone()[0] is None
    nothing_was_done(sentinel)


def test_a_plugin_that_is_already_installed_is_not_written_over_by_a_second_card(api, sentinel):
    first = card_of(api)
    assert tap(api, first).json()["status"] == "installed"
    store = policystore.files()
    kept = store.read("widgets")
    store.flip("widgets", dataclasses.replace(kept.settings, tools=tuple((n, Posture.OFF) for n, _ in kept.settings.tools)), rev=kept.rev)
    again = card_of(api)
    refused(tap(api, again), "already installed")
    assert all(p is Posture.OFF for _, p in store.read("widgets").settings.tools)
    assert sentinel.asked == [("widgets",)]


def test_a_sentinel_that_will_not_reload_leaves_the_plugin_written_and_says_it_is_not_loaded(api, sentinel):
    sentinel.refuse = "a reload is in flight"
    reply = tap(api, card_of(api))
    body = reply.json()
    assert body["status"] == "installed" and "It is not ready yet" in body["output"] and "a reload is in flight" in body["output"]
    assert policystore.files().read("widgets") is not None


def test_a_denied_card_writes_nothing_and_asks_nobody(api, sentinel):
    reply = tap(api, card_of(api), "deny")
    assert reply.status_code == 200 and reply.json()["decision"] == "denied"
    nothing_was_done(sentinel)


def test_the_cards_of_installs_a_restarted_console_forgot_are_withdrawn_at_start(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    (tmp_path / "audit").mkdir()
    db = tmp_path / "openassist.db"
    plugin = installed_card(tmp_path)
    with contextlib.closing(fresh_db(db)) as conn:
        orphan = audit_mod.file_plugin_install(conn, trace="plugin-install:" + "a" * 32, job="a" * 32, plugin=plugin, by="job:plugin-install")
        other = audit_mod.file_plugin_install(conn, trace="plugin-install:" + "b" * 32, job="b" * 32, plugin={**plugin, "name": "other"}, by="job:plugin-install")
        decided = audit_mod.file_plugin_install(conn, trace="plugin-install:" + "c" * 32, job="c" * 32, plugin={**plugin, "name": "third"}, by="job:plugin-install")
        conn.execute("UPDATE approvals SET decided_at = 5, decision = 'denied', decided_by = 'owner', decided_via = 'single' WHERE id = ?", (decided,))
        task = conn.execute("INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, input_digest, principal) "
                            "VALUES ('task-run:x', 's', 'maintenance', 'task', 'TASK:run', 'r', ?, 'Run the standing task', 'job:x')",
                            (int(time.time() * 1000),)).lastrowid
        conn.commit()
    with TestClient(create_app(db)):
        pass
    with contextlib.closing(migrations.connect(db)) as conn:
        rows = {r["id"]: tuple(r) for r in conn.execute("SELECT id, decision, decided_via, decided_reason FROM approvals")}
    for forgotten in (orphan, other):
        assert rows[forgotten][1:3] == ("expired", "withdrawn") and "add" in rows[forgotten][3] and "restart" in rows[forgotten][3]
    assert rows[decided][1:] == ("denied", "single", None)
    assert rows[task][1] is None


def test_a_console_that_starts_removes_the_sources_a_console_that_is_gone_left_staged(tmp_path, monkeypatch):
    """Installs live in a console's memory, so a source staged for one belongs to nothing once the console restarts."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    (tmp_path / "audit").mkdir()
    db = tmp_path / "openassist.db"
    fresh_db(db).close()
    pending.console_writer().stage("widgets", widgets.entry_dict())
    pending.console_writer().stage("gadgets", widgets.entry_dict("gadgets"))
    assert pending.read("widgets") is not None
    with TestClient(create_app(db)):
        assert pending.read("widgets") is None and pending.read("gadgets") is None


def installed_card(tmp_path: Path) -> dict:
    """A card as an install builds it, for tests that file rows by hand."""
    (tmp_path / "card-world").mkdir()
    done = World(tmp_path / "card-world").run()
    return installcard.build(done.entry, done.origin, done.spec, done.tools, done.effects, done.assessment)


def test_a_decided_card_keeps_its_decision_when_a_new_card_for_the_plugin_is_filed(tmp_path):
    plugin = installed_card(tmp_path)
    with contextlib.closing(fresh_db(tmp_path / "a.db")) as conn:
        denied = audit_mod.file_plugin_install(conn, trace="plugin-install:" + "1" * 32, job="1" * 32, plugin=plugin, by="job:plugin-install")
        conn.execute("UPDATE approvals SET decided_at = 5, decision = 'denied', decided_by = 'owner', decided_via = 'single', decided_reason = 'no' WHERE id = ?", (denied,))
        approved = audit_mod.file_plugin_install(conn, trace="plugin-install:" + "2" * 32, job="2" * 32, plugin=plugin, by="job:plugin-install")
        conn.execute("UPDATE approvals SET decided_at = 6, decision = 'approved', decided_by = 'owner', decided_via = 'single' WHERE id = ?", (approved,))
        conn.commit()
        waiting = audit_mod.file_plugin_install(conn, trace="plugin-install:" + "3" * 32, job="3" * 32, plugin=plugin, by="job:plugin-install")
        newest = audit_mod.file_plugin_install(conn, trace="plugin-install:" + "4" * 32, job="4" * 32, plugin=plugin, by="job:plugin-install")
        rows = {r["id"]: tuple(r) for r in conn.execute("SELECT id, decided_at, decision, decided_via, decided_reason FROM approvals")}
    assert rows[denied] == (denied, 5, "denied", "single", "no") and rows[approved][1:4] == (6, "approved", "single")
    assert rows[waiting][2:4] == ("expired", "withdrawn") and rows[newest][1:] == (None, None, None, None)


def test_filing_a_card_and_withdrawing_the_ones_it_replaces_are_one_transaction(tmp_path, monkeypatch):
    plugin = installed_card(tmp_path)
    with contextlib.closing(fresh_db(tmp_path / "a.db")) as conn:
        older = audit_mod.file_plugin_install(conn, trace="plugin-install:" + "1" * 32, job="1" * 32, plugin=plugin, by="job:plugin-install")

        def fails(*_args, **_kwargs):
            raise RuntimeError("the database went away")

        monkeypatch.setattr(supersede_mod, "withdraw_in", fails)
        with pytest.raises(RuntimeError):
            audit_mod.file_plugin_install(conn, trace="plugin-install:" + "2" * 32, job="2" * 32, plugin=plugin, by="job:plugin-install")
        left = [tuple(r) for r in conn.execute("SELECT id, decided_at FROM approvals")]
    assert left == [(older, None)]


def test_the_stub_that_recorded_a_tap_and_wrote_nothing_is_gone():
    approvals = importlib.import_module("core.api.v1.approvals")
    assert not hasattr(approvals, "_the_install_waits")
    assert approvals._EXECUTED_ON_APPROVAL["PLUGIN:install"] is accept_routes.accept_the_install


def needs_a_grant(world: World, tmp_path: Path) -> None:
    """`widgets` as a plugin that signs in to a service: one `oauth` secret, `widgets`, for the scope `read`."""
    (tmp_path / "oauth").mkdir()
    world.listed = World(tmp_path / "oauth", with_account(entry_raw(), oauth=True)).listed


@pytest.mark.parametrize("holds", [True, False])
def test_the_card_asks_the_vault_which_secrets_are_held(api, world, vault, tmp_path, holds):
    needs_a_grant(world, tmp_path)
    vault.has = frozenset({"widgets"}) if holds else frozenset()
    card = api.get(f"/api/v1/approvals/{card_of(api)}").json()["preview"]
    assert card["plugin"]["secrets"] == [{"name": "widgets", "kind": "oauth", "held": holds}] and vault.asked == [["widgets"]]


def test_a_card_whose_held_flag_was_changed_is_not_the_card_the_console_built(api, world, sentinel, vault, tmp_path):
    needs_a_grant(world, tmp_path)
    card_id = card_of(api)
    rewrite(api, card_id, lambda plugin: plugin["secrets"][0].update(held=True))
    refused(tap(api, card_id), "card")
    nothing_was_done(sentinel)


def test_a_grant_the_vault_gained_while_the_card_waited_does_not_change_the_card_it_is_accepted_as(api, world, sentinel, vault, connect, tmp_path):
    needs_a_grant(world, tmp_path)
    card_id = card_of(api)
    vault.has = frozenset({"widgets"})
    body = tap(api, card_id).json()
    assert body["status"] == "installed" and body["connect"] == [] and connect.started == []


def test_accepting_a_plugin_that_needs_a_grant_starts_the_consent_for_the_cards_scopes_and_hands_back_the_link(api, world, events, connect, tmp_path):
    needs_a_grant(world, tmp_path)
    card_id = card_of(api)
    body = tap(api, card_id).json()
    assert body["status"] == "installed"
    assert body["connect"] == [{"name": "widgets", "service": "widgets", "scopes": ["read"], "url": "https://consent.example/widgets", "expires_in_s": 600}]
    assert "Connect widgets to finish" in body["output"]
    # The files are whole and the sentinel has them before the owner's browser is sent anywhere.
    assert events == ["reload", "connect"] and connect.started == ["widgets"]
    assert connect.shown == [("read",)], "the flow is started for the scopes the card showed, which the door holds the link to"
    assert api.get(f"/api/v1/plugins/install/{job_of(api, card_id)}").json()["state"] == INSTALLED


@pytest.mark.parametrize(("asks", "said"), [(("read", "write"), "would ask for write"), ((), "no longer asks for read")])
def test_a_consent_that_asks_for_more_or_less_than_the_card_showed_writes_nothing_and_starts_nothing(api, world, sentinel, connect, tmp_path,
                                                                                                      asks, said):
    needs_a_grant(world, tmp_path)
    connect.asks["widgets"] = asks
    refused(tap(api, card_of(api)), said)
    nothing_was_done(sentinel)
    assert connect.started == []


def test_a_consent_that_cannot_start_leaves_the_plugin_installed_and_says_which(api, world, connect, tmp_path):
    needs_a_grant(world, tmp_path)
    connect.fail = "Google is not set up on this machine yet"
    body = tap(api, card_of(api)).json()
    assert body["status"] == "installed" and policystore.files().read("widgets") is not None
    assert body["connect"] == [{"name": "widgets", "service": "widgets", "scopes": ["read"], "says": "Google is not set up on this machine yet"}]
    assert "could not start connecting" not in body["output"] and "connector's page" not in body["output"], "the card draws the flow's sentence once, from `connect`"


LEVELS = [{"id": "read", "name": "Read", "means": "Reads.", "scopes": ["read"]}, {"id": "send", "name": "Read and send", "means": "Also sends.", "scopes": ["read", "send"]}]


def test_a_card_that_offers_levels_mints_no_link_and_hands_back_the_levels_for_the_card_to_pick_from(api, world, connect, tmp_path):
    """No link exists before the owner has chosen how far to go: the card's last step draws the picker and asks the plugin's own door (`POST /plugins/{name}/connect`)."""
    needs_a_grant(world, tmp_path)
    connect.offers["widgets"] = LEVELS
    body = tap(api, card_of(api)).json()
    assert body["status"] == "installed" and connect.started == []
    assert body["connect"] == [{"name": "widgets", "service": "widgets", "scopes": ["read"], "levels": LEVELS}]
    assert "Connect widgets to finish" in body["output"]


def test_the_google_door_offers_its_levels_narrowest_first_so_a_sign_in_with_no_choice_made_asks_for_read():
    from core.plugins.adapters.hostd import HostdConnect
    from core.plugins.connectors import manifest
    offered = HostdConnect("").levels("google", manifest.consent_scopes("google"))
    assert [row["id"] for row in offered] == ["read", "drafts", "send"]
    assert offered[0]["scopes"] == ["https://www.googleapis.com/auth/gmail.readonly", "https://www.googleapis.com/auth/calendar.readonly"]


def test_a_plugin_with_no_grant_to_make_starts_no_consent(api, connect):
    body = tap(api, card_of(api)).json()
    assert body["status"] == "installed" and body["connect"] == [] and connect.started == []


def test_the_old_kinds_of_card_are_gone_and_the_database_refuses_to_file_one(tmp_path):
    for gone in ("file_mcp_install", "file_plugin_spec", "mcp_digest_from", "plugin_spec_digest_from"):
        assert not hasattr(audit_mod, gone)
    approvals = importlib.import_module("core.api.v1.approvals")
    assert set(approvals._EXECUTED_ON_APPROVAL) == {"TASK:run", "TASK:create", "PROVIDER:endpoint", "PLUGIN:install", "PLUGIN:update"}
    assert not hasattr(approvals, "_install_the_server") and not hasattr(approvals, "_accept_the_spec")
    for gone in ("admit", "card", "derive", "secret_means"):
        assert importlib.util.find_spec(f"core.plugins.app.{gone}") is None
    assert audit_mod.RETIRED_RULES == ("MCP:install", "PLUGIN:spec", "MODEL:delete")
    with contextlib.closing(fresh_db(tmp_path / "a.db")) as conn:
        for rule in ("MCP:install", "PLUGIN:spec", "TASK:run"):
            try:
                conn.execute("INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, input_digest, principal) "
                             "VALUES ('t', 's', 'maintenance', 'x', ?, 'r', ?, 'a card', 'agent')", (rule, int(time.time() * 1000)))
            except sqlite3.IntegrityError as exc:
                assert rule in audit_mod.RETIRED_RULES and "retired" in str(exc)
            else:
                assert rule == "TASK:run"


def test_a_card_of_a_retired_kind_an_older_console_left_can_only_be_denied_and_is_withdrawn_at_start(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    (tmp_path / "audit").mkdir()
    db = tmp_path / "openassist.db"
    ids = []
    with contextlib.closing(fresh_db(db)) as conn:
        conn.execute("DROP TRIGGER approvals_retired_kinds")           # a database from before the trigger
        for rule, trace in (("MCP:install", "mcp-install:echo"), ("PLUGIN:spec", "plugin-spec:time"), ("MODEL:delete", "model-delete:qwen")):
            ids.append(conn.execute(
                "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, input_digest, principal) "
                "VALUES (?, 's', 'maintenance', 'x', ?, 'r', ?, ?, 'job:old')",
                (trace, rule, int(time.time() * 1000), f"Connector time 1.0: [{'a' * 64}]")).lastrowid)
        conn.commit()
        from core.security import approvals as approvals_store
        assert [approvals_store.card_view(conn, card)["verified"] for card in ids] == [False] * 3
    with TestClient(create_app(db)):
        pass
    with contextlib.closing(migrations.connect(db)) as conn:
        rows = [tuple(conn.execute("SELECT decision, decided_via, decided_reason FROM approvals WHERE id = ?", (card,)).fetchone()) for card in ids]
    assert rows == [("expired", "withdrawn", supersede_mod.RETIRED)] * 3


def test_a_registry_card_is_not_accepted_when_the_vault_cannot_be_asked_what_it_keeps(api, world, sentinel, vault):
    from core.plugins.ports import VaultUnavailable

    world.records, world.bins = {WITH_SECRET: recorded(WITH_SECRET)}, {"2kw-mcp-server": "dist/index.js"}
    card_id = card_of(api, "registry:ai.2kw/mcp-server")

    def silent(secrets, plugin, origin):
        raise VaultUnavailable("The vault could not be asked what it keeps, so nothing was done. Try again in a moment.")

    vault.taken = silent
    refused(tap(api, card_id), "could not be asked", "Try again", "changed nothing")
    nothing_was_done(sentinel)

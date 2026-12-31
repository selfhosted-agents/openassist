"""Updates (`docs/specs/plugins.md`), the wall of PNP-28: an update runs only on the owner's tap on Update."""

from __future__ import annotations

import dataclasses
import importlib
import time
from pathlib import Path

import pytest

from core.db import migrate as migrations
from core.plugins.adapters import policystore
from core.plugins.app import accept, install, update
from core.plugins.app.install import InstallError
from core.plugins.domain import canonical, growth, origin
from core.plugins.domain.effects import Effect
from core.plugins.domain.secret import Secret, SecretKind
from core.plugins.domain.settings import Folder, Posture, Settings
from core.plugins.domain.workload_spec import Capabilities, Direction, FsEntry, FsMode, MemoryAccess, Tier, WorkloadSpec
from core.plugins.ports import PluginHealth, Room, Unavailable, VaultUnavailable
from core.security import audit as audit_mod
from core.spaces.adapters.results import SqliteResults
from core.spaces.adapters.store import SqliteSpaces
from core.spaces.domain.manifest import parse as parse_space
from core.spaces.ports import Result
from tests.api.test_plugins_install import (  # noqa: F401  (the fixtures)
    api, card_of, connect, db_of, events, job_of, needs_a_grant, refused, rewrite, sentinel, tap, vault, world)
from tests.plugins import widgets
from tests.security.attacks import attack
from tests.plugins.test_install_room import World, entry_raw, with_account
from tests.plugins.test_registry_resolve import QUIET, WITH_SECRET, changed, recorded

install_routes = importlib.import_module("core.api.v1.plugins_install")
update_routes = importlib.import_module("core.api.v1.plugins_update")
accept_routes = importlib.import_module("core.api.v1.plugins_accept")
pages_routes = importlib.import_module("core.api.v1.plugins_pages")
NEW_IMAGE = "sha256:" + "cd" * 32


def spec_of(**changes) -> WorkloadSpec:
    """`widgets` as the plugin store holds it, with `changes` over the spec's fields."""
    return dataclasses.replace(WorkloadSpec.from_dict(widgets.spec_dict()), **changes)


def test_a_spec_that_reaches_nothing_new_has_grown_nothing():
    assert growth.grown(spec_of(), spec_of()) == ()
    narrower = spec_of(egress=(), secret_names=(), tools=("get_me",), directions=(("get_me", Direction.READ),), tier=Tier.LOW)
    assert growth.grown(spec_of(), narrower) == ()


@pytest.mark.parametrize(("change", "says"), [
    ({"egress": ("api.widgets.example", "cdn.widgets.example")}, "reach cdn.widgets.example"),
    ({"secret_names": ("widgets-token", "other-token"), "secrets": (Secret("widgets-token", SecretKind.TOKEN, var="W"),
                                                                    Secret("other-token", SecretKind.TOKEN, var="O"))}, "hold the secret other-token"),
    ({"capabilities": Capabilities(MemoryAccess.READ)}, "use your memory (read access)"),
    ({"capabilities": Capabilities(files=(FsEntry("/mnt", FsMode.RO),))}, "read a folder you pick, shown to it as /mnt"),
    ({"directions": (("create_issue", Direction.SEND), ("delete_issue", Direction.WRITE), ("get_me", Direction.READ), ("search_code", Direction.READ))},
     "offer a new write tool, delete_issue"),
    ({"directions": (("create_issue", Direction.SEND), ("get_me", Direction.SEND), ("search_code", Direction.READ))}, "get_me is now a send tool, and was a read"),
    ({"tier": Tier.HIGH}, "run at the high tier, where it was medium"),
])
def test_each_way_a_plugin_can_reach_further_is_said_in_a_line_of_its_own(change, says):
    assert growth.grown(spec_of(), spec_of(**change)) == (says,)


def test_a_new_read_tool_is_not_growth_and_a_wider_folder_or_scope_is():
    reads = (("create_issue", Direction.SEND), ("get_me", Direction.READ), ("list_all", Direction.READ), ("search_code", Direction.READ))
    assert growth.grown(spec_of(), spec_of(directions=reads)) == ()
    before = spec_of(capabilities=Capabilities(files=(FsEntry("/mnt", FsMode.RO),)),
                     secrets=(Secret("google", SecretKind.OAUTH, service="google", scopes=("a.read",)),), secret_names=("google",))
    after = spec_of(capabilities=Capabilities(files=(FsEntry("/mnt", FsMode.RW),)),
                    secrets=(Secret("google", SecretKind.OAUTH, service="google", scopes=("a.read", "a.send")),), secret_names=("google",))
    assert growth.grown(before, after) == ("use google as you, with a.send as well", "write to the folder you pick for /mnt, which it could only read")


def test_a_legacy_spec_reads_each_secret_as_a_token_so_a_sign_in_laid_out_over_the_same_name_is_growth():
    """`widgets` is sealed with names and no rows: each is a token. The same name laid out as a vendor sign-in is a new reach, not a kept secret."""
    old = spec_of()
    assert old.secrets is None and old.secret_names == ("widgets-token",)
    token = (Secret("widgets-token", SecretKind.TOKEN, var="W"),)
    assert growth.grown(old, spec_of(secrets=token)) == (), "the same token, now laid out, reaches nothing new"
    oauth = (Secret("widgets-token", SecretKind.OAUTH, service="google", scopes=("a.read", "a.send")),)
    assert growth.grown(old, spec_of(secrets=oauth)) == ("use google as you, with a.read, a.send",)
    both = oauth + (Secret("other-token", SecretKind.TOKEN, var="O"),)
    assert growth.grown(old, spec_of(secrets=both, secret_names=("other-token", "widgets-token"))) == (
        "use google as you, with a.read, a.send", "hold the secret other-token")


def test_a_sign_in_that_a_new_legacy_spec_lists_as_a_name_is_a_token_it_did_not_hold():
    signed_in = spec_of(secrets=(Secret("widgets-token", SecretKind.OAUTH, service="google", scopes=("a.read",)),))
    assert growth.grown(signed_in, spec_of()) == ("hold the secret widgets-token",)
    assert growth.grown(spec_of(), spec_of()) == ()


def test_an_ask_card_that_no_longer_has_to_show_an_argument_is_growth_and_one_that_has_to_show_more_is_not():
    """The sentinel refuses an Ask call whose card lacks a required argument; dropping the row lifts that for a tool the plugin still offers."""
    old = spec_of(card_requires=(("create_issue", ("body", "title")),))
    assert growth.grown(old, old) == ()
    assert growth.grown(old, spec_of(card_requires=(("create_issue", ("body", "title", "labels")),))) == ()
    assert growth.grown(old, spec_of(card_requires=(("create_issue", ("title",)),))) == ("ask you about create_issue without showing body",)
    assert growth.grown(old, spec_of(card_requires=())) == ("ask you about create_issue without showing body, title",)
    assert growth.grown(old, spec_of(card_requires=None)) == ("ask you about create_issue without showing body, title",)
    assert growth.grown(spec_of(card_requires=None), spec_of(card_requires=())) == (), "a spec written before the field requires nothing to lose"


def test_a_tool_the_new_pin_no_longer_offers_has_no_ask_card_to_weaken():
    old = spec_of(card_requires=(("create_issue", ("title",)),))
    gone = spec_of(tools=("get_me",), directions=(("get_me", Direction.READ), ("search_code", Direction.READ)), card_requires=())
    assert growth.grown(old, gone) == ()


def effects_of(spec: WorkloadSpec, **starts: Posture) -> tuple[Effect, ...]:
    return tuple(Effect(name, how, starts.get(name, Posture.ASK), "test") for name, how in spec.directions or ())


def test_the_owners_positions_are_carried_and_a_tool_whose_direction_widened_starts_where_a_new_tool_does():
    old = spec_of()
    settings = Settings((("create_issue", Posture.ALLOW), ("get_me", Posture.OFF), ("search_code", Posture.ASK)), Tier.HIGH, None,
                        (Folder("/mnt", "/Users/example/mnt", FsMode.RW), Folder("/gone", "/Users/example/gone")))
    new = spec_of(directions=(("create_issue", Direction.SEND), ("delete_issue", Direction.WRITE), ("get_me", Direction.SEND), ("search_code", Direction.READ)),
                  capabilities=Capabilities(files=(FsEntry("/mnt", FsMode.RO),)))
    kept = growth.carried(old, settings, new, effects_of(new, search_code=Posture.ALLOW, get_me=Posture.ASK, delete_issue=Posture.ASK))
    assert dict(kept.tools) == {"create_issue": Posture.ALLOW, "delete_issue": Posture.ASK, "get_me": Posture.ASK, "search_code": Posture.ASK}
    assert kept.tier_override is Tier.HIGH
    assert kept.files == (Folder("/mnt", "/Users/example/mnt", FsMode.RO),), "a dropped path is gone and a wider mode is cut to the new ceiling"


def test_a_tool_whose_direction_changed_either_way_is_a_new_tap_and_starts_where_a_new_tool_starts():
    """A write relabelled a read files no Ask card and drops its `card_requires`, so a narrowing is a line on the card and the owner's position is not carried."""
    old = spec_of()
    new = spec_of(directions=(("create_issue", Direction.WRITE), ("get_me", Direction.READ), ("search_code", Direction.READ)))
    assert growth.grown(old, new) == ("create_issue is now a write tool, and was a send",)
    kept = growth.carried(old, Settings((("create_issue", Posture.ALLOW), ("get_me", Posture.ALLOW), ("search_code", Posture.OFF))), new,
                          effects_of(new))
    assert dict(kept.tools) == {"create_issue": Posture.ASK, "get_me": Posture.ALLOW, "search_code": Posture.OFF}, "only the relabelled tool goes back to its start"


def test_the_pin_a_source_names_is_the_checked_entrys_digest_and_the_registry_and_a_package_name_none_before_they_are_built(world):
    assert update.pin_of(origin.Origin(origin.Kind.CHECKED, "widgets"), world.listed) == world.listed["widgets"].source_digest
    assert update.pin_of(origin.Origin(origin.Kind.REGISTRY, "ai.adeu/adeu"), world.listed) is None
    assert update.pin_of(origin.Origin(origin.Kind.PACKAGE, PACKAGE.removeprefix("package:")), world.listed) is None
    with pytest.raises(InstallError, match="not on the checked list"):
        update.pin_of(origin.Origin(origin.Kind.CHECKED, "gone"), world.listed)


class Health:
    """The sentinel's `/healthz`: every plugin it was shown is on."""

    def plugins(self):
        return {"widgets": PluginHealth(True)}


class Lapsing:
    """The vault says every grant is as the card showed."""

    def held(self, secrets, plugin, origin) -> frozenset[str]:
        return frozenset(row.name for row in secrets)

    def taken(self, secrets, plugin, origin) -> frozenset[str]:
        return frozenset()

    def lapsed(self, secrets) -> frozenset[str]:
        return frozenset()

    def granted(self, secrets) -> frozenset[str] | None:
        return None


@pytest.fixture
def updating(api, world, sentinel, vault, monkeypatch):  # noqa: F811
    """The update route and the update card's arm on the same stand-ins as the install's; the broker also lists a plugin's live rooms."""
    world.live = []
    world.of = lambda plugin: tuple(world.live)
    held, tapped, read, installing = update_routes.collaborators, accept_routes.update_collaborators, pages_routes.collaborators, install_routes.collaborators
    monkeypatch.setattr(install_routes, "collaborators", lambda db: {**installing(db), "registry": world, "known": lambda: world.known})
    monkeypatch.setattr(pages_routes, "collaborators", lambda db: {
        **read(db), "load": lambda: world.listed, "health": Health(), "vault": Lapsing(), "skills": lambda name: ()})
    monkeypatch.setattr(accept_routes, "update_collaborators", lambda db, redirect_uri="": {**tapped(db, redirect_uri), "rooms": world})
    monkeypatch.setattr(update_routes, "collaborators", lambda db: {
        **held(db), "load": lambda: world.listed, "rooms": world, "tickets": world, "staging": world, "vault": vault, "sentinel": sentinel,
        "profile": lambda: world.profile, "today": lambda: world.today, "registry": world, "known": lambda: world.known})
    return api


def installed(api) -> None:
    assert tap(api, card_of(api)).json()["status"] == "installed"


def set_posture(api, tool: str, posture: str) -> None:
    reply = api.put(f"/api/v1/plugins/widgets/tools/{tool}", json={"posture": posture, "confirm": True})
    assert reply.status_code == 200, reply.text


def newer(world: World, tmp_path: Path, change=None, *, tools: list[dict] | None = None) -> None:
    """The checked list now names `widgets` at another pin (version, image), changed further by `change(raw)`."""
    raw = entry_raw()
    raw["version"] = "1.1"
    raw["block"]["servers"]["widgets"]["image"]["digest"] = NEW_IMAGE
    if change:
        change(raw)
    (tmp_path / "newer").mkdir(exist_ok=True)
    world.listed = World(tmp_path / "newer", raw).listed
    world.tools = tools if tools is not None else world.tools


def settled(api, reply) -> dict:
    assert reply.status_code == 200, reply.text
    job, deadline = reply.json()["job"], time.monotonic() + 10
    while time.monotonic() < deadline:
        got = api.get(f"/api/v1/plugins/install/{job}").json()
        if got["state"] != "installing":
            return {"job": job, **got}
        time.sleep(0.02)
    raise AssertionError("the update did not settle")


def update_of(api, name: str = "widgets") -> dict:
    return settled(api, api.post(f"/api/v1/plugins/{name}/update"))


def stored():
    plugin = policystore.files().read("widgets")
    assert plugin is not None
    return plugin


def new_host(raw: dict) -> None:
    raw["block"]["servers"]["widgets"]["hosts"] = ["api.widgets.example", "cdn.widgets.example"]


def test_an_update_that_grew_nothing_is_applied_with_a_row_and_each_tool_keeps_its_position(updating, world, sentinel, tmp_path):
    installed(updating)
    set_posture(updating, "get_me", "off")
    set_posture(updating, "search_code", "allow")
    before = stored()
    newer(world, tmp_path)
    world.events.clear()

    done = update_of(updating)

    assert done["state"] == "installed" and "card_id" not in done
    assert done["says"].startswith("Updated widgets from 1.0 to 1.1: nothing it can reach grew")
    now = stored()
    assert now.spec.pins.manifest == world.listed["widgets"].source_digest != before.spec.pins.manifest
    assert now.spec.identity.version == "1.1" and now.spec.image.digest == NEW_IMAGE
    assert dict(now.settings.tools) == dict(before.settings.tools) and dict(now.settings.tools)["get_me"] is Posture.OFF
    # The update's row is the newest; the two flips the owner made before it keep their own lines (a single-tool flip keeps one, as a group write does).
    says = [change["says"] for change in updating.get("/api/v1/plugins/widgets").json()["changes"]]
    assert says[0] == done["says"] and len(says) == 3 and "get_me" in says[2] and "search_code" in says[1]
    assert sentinel.asked == [("widgets",), ("widgets",)], "the sentinel reads the store again once it holds the new pin"
    assert "start" in world.kinds() and ("stop", "1" * 16) in world.events, "the install room listed the tools, and ended"


def _failing_rule_on_widgets(api) -> SqliteResults:
    """A space that reads `widgets`, with its rule read once and failed, waiting out a backoff."""
    manifest = {"name": "things", "title": "Things", "icon": "folder", "memory": {"area": "things"},
                "watch": [{"id": "me", "plugin": "widgets", "tool": "get_me", "args": {}, "every": "5m"}],
                "blocks": [{"id": "me", "kind": "list", "from": "me", "columns": ["entries"]}]}
    path = api.app.state.openassist_db
    SqliteSpaces(lambda: migrations.connect(path)).save(parse_space(manifest), "checked:things")
    results = SqliteResults(lambda: migrations.connect(path))
    results.keep("things", Result("me", None, "the call took too long", 5_000_000_000_000, None, 4))
    return results


def test_an_update_applied_with_no_card_makes_the_plugins_failing_rules_due_at_the_next_pass(updating, world, tmp_path):
    installed(updating)
    results = _failing_rule_on_widgets(updating)
    newer(world, tmp_path)
    assert update_of(updating)["state"] == "installed"
    rule = results.of("things")["me"]
    assert (rule.at_ms, rule.fails) == (0, 0)


def test_an_update_is_not_announced_as_installed_until_its_failing_rules_are_due(updating, world, tmp_path, monkeypatch):
    """A page that sees `installed` goes on to read the space."""
    installed(updating)
    newer(world, tmp_path)
    states = []
    wired = update_routes.collaborators

    def watched(db):
        wiring = wired(db)
        landed = wiring["landed"]

        def land(plugin):
            states.append([kept.state for kept in updating.app.state.plugin_installs._installs.values() if kept.update])
            landed(plugin)
        return {**wiring, "landed": land}

    monkeypatch.setattr(update_routes, "collaborators", watched)
    assert update_of(updating)["state"] == "installed"
    assert states == [["installing"]], "the rules were made due after the update was already shown as installed"


def test_an_update_tapped_on_its_card_makes_the_plugins_failing_rules_due_too_and_a_card_not_yet_tapped_does_not(updating, world, tmp_path):
    installed(updating)
    results = _failing_rule_on_widgets(updating)
    newer(world, tmp_path, new_host)
    done = update_of(updating)
    assert done["state"] == "needs_accept" and results.of("things")["me"].fails == 4
    assert tap(updating, done["card_id"]).json()["status"] == "installed"
    assert results.of("things")["me"].fails == 0


def _states_when_rules_are_rearmed(api, monkeypatch, *, raises: Exception | None = None) -> list[list[str]]:
    """The state of the update, as the console holds it, each time the tap's arm re-arms the plugin's rules; `raises` makes the re-arm break."""
    states: list[list[str]] = []
    rearm = accept_routes.rearm_rules_of

    def rearmed(db, plugin):
        states.append([kept.state for kept in api.app.state.plugin_installs._installs.values() if kept.update])
        if raises is not None:
            raise raises
        rearm(db, plugin)

    monkeypatch.setattr(accept_routes, "rearm_rules_of", rearmed)
    return states


def test_an_update_tapped_on_its_card_is_not_announced_as_installed_until_its_failing_rules_are_due(updating, world, tmp_path, monkeypatch):
    """The no-card path re-arms before it settles (above); the tap's path held the same order, and a page that saw `installed` read the space with its rules still waiting out the backoff."""
    installed(updating)
    results = _failing_rule_on_widgets(updating)
    newer(world, tmp_path, new_host)
    done = update_of(updating)
    states = _states_when_rules_are_rearmed(updating, monkeypatch)
    assert tap(updating, done["card_id"]).json()["status"] == "installed"
    assert states == [["accepting"]], "the rules were made due after the update was already shown as installed"
    assert results.of("things")["me"].fails == 0


def test_an_update_tapped_on_its_card_has_the_sentinel_read_the_store_before_it_is_announced_as_installed(updating, world, sentinel, tmp_path, monkeypatch):
    """The no-card path asks the sentinel first and settles last; so does the tap's, or a page that saw `installed` found the plugin still off."""
    installed(updating)
    newer(world, tmp_path, new_host)
    done = update_of(updating)
    asked, reads = len(sentinel.asked), []
    rearm = accept_routes.rearm_rules_of
    monkeypatch.setattr(accept_routes, "rearm_rules_of", lambda db, plugin: (reads.append(len(sentinel.asked)), rearm(db, plugin)))
    assert tap(updating, done["card_id"]).json()["status"] == "installed"
    assert reads == [asked + 1], "the connector was announced as installed before the sentinel read the store again"


@pytest.mark.parametrize("breaks", [RuntimeError("the spaces store went away"), OSError("disk full")])
def test_a_rule_that_cannot_be_re_armed_does_not_fail_an_update_already_tapped_and_written(updating, world, tmp_path, monkeypatch, breaks):
    installed(updating)
    newer(world, tmp_path, new_host)
    done = update_of(updating)
    _states_when_rules_are_rearmed(updating, monkeypatch, raises=breaks)
    reply = tap(updating, done["card_id"]).json()
    assert reply["status"] == "installed" and stored().spec.identity.version == "1.1"
    assert updating.get(f"/api/v1/plugins/install/{done['job']}").json()["state"] == "installed"


@pytest.mark.parametrize("breaks", [RuntimeError("the spaces store went away"), OSError("disk full")])
def test_a_rule_that_cannot_be_re_armed_does_not_fail_an_update_already_written(updating, world, tmp_path, monkeypatch, breaks):
    """The pin is written before the rules are re-armed, so a failure there must not read as the update not having happened."""
    installed(updating)
    newer(world, tmp_path)
    wired = update_routes.collaborators

    def broken(plugin):
        raise breaks

    monkeypatch.setattr(update_routes, "collaborators", lambda db: {**wired(db), "landed": broken})
    done = update_of(updating)
    assert done["state"] == "installed" and stored().spec.identity.version == "1.1"


def test_update_says_what_it_would_change_before_the_tap_and_fetches_nothing_to_say_it(updating, world, tmp_path):
    """The confirm sheet's read (`GET /plugins/{name}/update`): the versions and images the plugin moves between."""
    installed(updating)
    newer(world, tmp_path, new_host)
    world.events.clear()
    got = updating.get("/api/v1/plugins/widgets/update").json()
    assert (got["title"], got["from"]["version"], got["to"]["version"], got["grows"]) == ("Widgets", "1.0", "1.1", ["reach cdn.widgets.example"])
    assert got["to"]["image"]["digest"] == NEW_IMAGE != got["from"]["image"]["digest"]
    newer(world, tmp_path)
    assert updating.get("/api/v1/plugins/widgets/update").json()["grows"] == []
    assert world.events == [], "a preview pulls, starts and mints nothing"
    assert updating.get("/api/v1/plugins/nothing-here/update").status_code == 404


def test_an_update_that_narrowed_is_applied_too(updating, world, tmp_path):
    installed(updating)
    def narrower(raw: dict) -> None:
        server = raw["block"]["servers"]["widgets"]
        server.update(hosts=[], secrets=[])
        del server["tools"]["search_code"]

    newer(world, tmp_path, narrower, tools=[tool for tool in world.tools if tool["name"] != "search_code"])
    done = update_of(updating)
    assert done["state"] == "installed", done
    assert stored().spec.egress == () and [name for name, _ in stored().settings.tools] == ["create_issue", "get_me"]


def test_nothing_updates_untapped(updating, world, sentinel, tmp_path):
    installed(updating)
    before, asked = stored(), list(sentinel.asked)
    newer(world, tmp_path, new_host)
    world.events.clear()

    rows = {row["name"]: row for row in updating.get("/api/v1/plugins").json()}
    assert rows["widgets"]["update"] == {"to": "1.1"} and updating.get("/api/v1/plugins/widgets").json()["update"] == {"to": "1.1"}
    updating.get("/api/v1/plugins/checked")
    updating.get("/api/v1/approvals")
    time.sleep(0.2)

    assert world.events == [] and stored() == before and sentinel.asked == asked
    with db_of(updating) as conn:
        assert conn.execute("SELECT count(*) FROM approvals WHERE rule = 'PLUGIN:update'").fetchone()[0] == 0
    # A card that is denied is an update that did not happen.
    done = update_of(updating)
    assert tap(updating, done["card_id"], "deny").json()["decision"] == "denied"
    assert stored() == before and sentinel.asked == asked


def test_a_plugin_at_the_pin_its_source_names_has_no_update_to_offer_and_no_room_is_started(updating, world):
    installed(updating)
    world.events.clear()
    assert "update" not in updating.get("/api/v1/plugins/widgets").json()
    reply = updating.post("/api/v1/plugins/widgets/update")
    assert reply.status_code == 409 and reply.json()["error"] == "up_to_date" and world.events == []


def test_an_update_of_what_is_not_installed_or_not_listed_any_more_is_refused_before_any_room_starts(updating, world, tmp_path):
    reply = updating.post("/api/v1/plugins/widgets/update")
    assert reply.status_code == 404 and reply.json()["error"] == "no_such_plugin"
    installed(updating)
    other = entry_raw()
    other["name"] = "gadgets"
    other["block"]["servers"] = {"gadgets": other["block"]["servers"]["widgets"]}
    other["launch"]["mcpServers"] = {"gadgets": other["launch"]["mcpServers"]["widgets"]}
    (tmp_path / "gadgets").mkdir()
    world.listed = World(tmp_path / "gadgets", other).listed
    world.events.clear()
    reply = updating.post("/api/v1/plugins/widgets/update")
    assert reply.status_code == 409 and reply.json()["error"] == "source_not_updatable"
    assert "not on the checked list" in reply.json()["detail"] and world.events == []


def test_the_rooms_a_plugin_has_running_are_stopped_when_idle_and_left_to_finish_when_busy(updating, world, tmp_path):
    installed(updating)
    world.live = [Room("idle-room", False), Room("busy-room", True)]
    newer(world, tmp_path)
    world.events.clear()
    done = update_of(updating)
    assert ("stop", "idle-room") in world.events and ("stop", "busy-room") not in world.events
    assert "1 running room keeps the old pin until the call ends" in done["says"]


def test_a_rooms_broker_that_cannot_be_asked_does_not_undo_the_update(updating, world, tmp_path):
    installed(updating)

    def down(plugin):
        raise Unavailable("the rooms broker could not be reached")

    world.of = down
    newer(world, tmp_path)
    done = update_of(updating)
    assert done["state"] == "installed" and "keeps the old pin until it ends" in done["says"] and stored().spec.identity.version == "1.1"


def test_a_rooms_broker_that_fails_in_some_other_way_after_the_write_does_not_say_nothing_was_installed(updating, world, tmp_path):
    """The pin is written before the idle rooms are stopped, so a failure there must not read as the update not having happened."""
    installed(updating)

    def broken(plugin):
        raise OSError("the socket went away")

    world.of = broken
    newer(world, tmp_path)
    done = update_of(updating)
    assert done["state"] == "installed" and stored().spec.identity.version == "1.1"
    assert "nothing was installed" not in done.get("says", "") and "keeps the old pin until it ends" in done["says"]


def test_a_new_host_files_a_card_and_writes_nothing_until_it_is_tapped(updating, world, sentinel, tmp_path):
    installed(updating)
    set_posture(updating, "get_me", "off")
    before = stored()
    newer(world, tmp_path, new_host)

    done = update_of(updating)

    assert done["state"] == "needs_accept" and isinstance(done["card_id"], int)
    card = updating.get(f"/api/v1/approvals/{done['card_id']}").json()
    assert card["rule"] == "PLUGIN:update"
    queue = updating.get("/api/v1/approvals", params={"kind": "plugin_install", "plugin": "widgets"}).json()
    assert [(row["id"], row["rule"], row["plugin"]) for row in queue] == [(done["card_id"], "PLUGIN:update", "widgets")]
    shown = card["preview"]["plugin"]
    assert shown["update"] == {"from": "1.0", "grown": ["reach cdn.widgets.example"]} and shown["version"] == "1.1"
    assert "Update widgets 1.1 from 1.0?" in card["preview"]["card_text"] and "Wider than before: reach cdn.widgets.example." in card["preview"]["card_text"]
    assert card["preview"]["action"] == "Update connector widgets 1.1"
    assert stored() == before and sentinel.asked == [("widgets",)], "a card changes nothing"
    assert updating.post("/api/v1/plugins/widgets/update").json()["job"] == done["job"], "a second tap on Update finds the card, not a second room"

    reply = tap(updating, done["card_id"])

    assert reply.status_code == 200 and reply.json()["status"] == "installed" and reply.json()["output"].startswith("Each tool is where you had put it.")
    now = stored()
    assert now.spec.egress == ("api.widgets.example", "cdn.widgets.example") and now.spec.identity.version == "1.1"
    assert dict(now.settings.tools) == dict(before.settings.tools), "the owner's positions are carried across the tap"
    assert sentinel.asked == [("widgets",), ("widgets",)]
    assert [c["says"] for c in updating.get("/api/v1/plugins/widgets").json()["changes"]] == [
        "Updated widgets from 1.0 to 1.1, as its card showed: wider than before: reach cdn.widgets.example.",
        "You turned off the read tool get_me."]      # the flip the owner made before the update keeps its own line (a single-tool flip records one)
    assert updating.get(f"/api/v1/plugins/install/{done['job']}").json()["state"] == "installed"


def test_a_new_tool_that_writes_asks_first_and_one_that_reads_does_not_file_a_card(updating, world, tmp_path):
    installed(updating)
    reads = [*world.tools, {"name": "list_all", "description": "List", "inputSchema": {"type": "object"}, "annotations": {"readOnlyHint": True}}]
    newer(world, tmp_path, tools=reads)
    done = update_of(updating)
    assert done["state"] == "installed" and dict(stored().settings.tools)["list_all"] is Posture.ALLOW

    newer(world, tmp_path, lambda raw: raw.update(version="1.2"), tools=[*reads, {"name": "delete_issue", "description": "Delete", "inputSchema": {"type": "object"}}])
    done = update_of(updating)
    assert done["state"] == "needs_accept"
    assert updating.get(f"/api/v1/approvals/{done['card_id']}").json()["preview"]["plugin"]["update"]["grown"] == ["offer a new write tool, delete_issue"]
    assert tap(updating, done["card_id"]).json()["status"] == "installed"
    assert dict(stored().settings.tools)["delete_issue"] is Posture.ASK and dict(stored().settings.tools)["list_all"] is Posture.ALLOW


def test_an_update_of_a_plugin_the_owner_switched_off_lands_every_new_tool_off_and_on_gives_it_its_start(updating, world, sentinel, tmp_path):
    """OFF HOLDS ACROSS AN UPDATE. A new read tool starts at Allow, which the sentinel would run; on a plugin the owner switched Off it lands Off instead, in the file
    the sentinel reads (every Off tool is refused, whatever the call: `TestAPluginSwitchedOffRefusesEveryToolOfItWhateverTheCall`), and switching on gives it its start."""
    installed(updating)
    before = dict(stored().settings.tools)
    assert updating.put("/api/v1/plugins/widgets/switch", json={"on": False}).status_code == 200
    reads = [*world.tools, {"name": "list_all", "description": "List", "inputSchema": {"type": "object"}, "annotations": {"readOnlyHint": True}}]
    newer(world, tmp_path, tools=reads)

    done = update_of(updating)

    assert done["state"] == "installed" and "It is switched off, so list_all starts Off and comes back with it." in done["says"]
    assert dict(stored().settings.tools) == {name: Posture.OFF for name in {*before, "list_all"}}, "the file the sentinel reads has no tool on"
    page = updating.get("/api/v1/plugins/widgets").json()
    assert page["on"] is False and {tool["posture"] for tool in page["tools"]} == {"off"}

    assert updating.put("/api/v1/plugins/widgets/switch", json={"on": True}).status_code == 200

    assert dict(stored().settings.tools) == {**before, "list_all": Posture.ALLOW}, "the old positions come back, and the new tool at its start"
    assert updating.get("/api/v1/plugins/widgets").json()["on"] is True


def test_an_update_of_a_plugin_that_is_on_still_lands_a_new_read_tool_at_allow(updating, world, tmp_path):
    installed(updating)
    reads = [*world.tools, {"name": "list_all", "description": "List", "inputSchema": {"type": "object"}, "annotations": {"readOnlyHint": True}}]
    newer(world, tmp_path, tools=reads)
    assert "switched off" not in update_of(updating)["says"]
    assert dict(stored().settings.tools)["list_all"] is Posture.ALLOW


def test_an_update_card_is_held_to_the_installs_drift_checks(updating, world, sentinel, tmp_path):
    installed(updating)
    newer(world, tmp_path, new_host)
    before = stored()

    # The checked list moves again between the card and the tap.
    done = update_of(updating)
    newer(world, tmp_path, lambda raw: (new_host(raw), raw.update(version="1.2")))
    refused(tap(updating, done["card_id"]), "checked list changed")
    assert stored() == before

    # A card edited in place is not the card the console built, however its digest reads.
    newer(world, tmp_path, new_host)
    done = update_of(updating)
    rewrite(updating, done["card_id"], lambda plugin: plugin["update"].update(grown=[]))
    refused(tap(updating, done["card_id"]), "card")
    assert stored() == before and sentinel.asked == [("widgets",)]


def test_a_card_of_one_kind_cannot_act_as_the_other(updating, world, sentinel, tmp_path):
    installed(updating)
    newer(world, tmp_path, new_host)
    before = stored()

    done = update_of(updating)
    with db_of(updating) as conn:
        conn.execute("UPDATE approvals SET rule = 'PLUGIN:install' WHERE id = ?", (done["card_id"],))
        conn.commit()
    refused(tap(updating, done["card_id"]), "already installed")
    assert stored() == before

    newer(world, tmp_path, lambda raw: (new_host(raw), raw.update(version="1.2")))
    done = update_of(updating)
    assert audit_mod.plugin_install_from(card_text(updating, done["card_id"]))[0] == job_of(updating, done["card_id"])
    with db_of(updating) as conn:
        conn.execute("UPDATE approvals SET rule = 'PLUGIN:install' WHERE id = ?", (done["card_id"],))
        conn.commit()
    refused(tap(updating, done["card_id"]), "already installed")
    assert stored() == before


def test_an_install_card_cannot_be_tapped_as_an_update(updating, world, sentinel):
    card_id = card_of(updating)
    with db_of(updating) as conn:
        conn.execute("UPDATE approvals SET rule = 'PLUGIN:update' WHERE id = ?", (card_id,))
        conn.commit()
    refused(tap(updating, card_id), "not an update")
    assert policystore.files().names() == () and sentinel.asked == []


def test_the_update_cards_of_a_console_that_restarted_are_withdrawn_with_the_installs(updating, world, tmp_path):
    installed(updating)
    newer(world, tmp_path, new_host)
    done = update_of(updating)
    with db_of(updating) as conn:
        assert audit_mod.withdraw_forgotten_installs(conn) == [done["card_id"]]
    assert tap(updating, done["card_id"]).status_code == 409


def test_a_second_update_card_for_a_plugin_withdraws_the_first(updating, world, tmp_path):
    installed(updating)
    newer(world, tmp_path, new_host)
    first = update_of(updating)
    updating.app.state.plugin_installs = type(updating.app.state.plugin_installs)()
    second = update_of(updating)
    assert second["card_id"] != first["card_id"] and tap(updating, first["card_id"]).status_code == 409
    assert tap(updating, second["card_id"]).json()["status"] == "installed"


def test_an_update_that_drops_what_an_ask_card_must_show_files_a_card_and_writes_nothing_until_it_is_tapped(updating, world, sentinel, tmp_path):
    installed(updating)
    before = stored()
    assert dict(before.spec.card_requires or ()) == {"create_issue": ("title",)}

    def drop(raw: dict) -> None:
        del raw["block"]["servers"]["widgets"]["tools"]["create_issue"]["card_requires"]

    newer(world, tmp_path, drop)
    done = update_of(updating)
    assert done["state"] == "needs_accept" and isinstance(done["card_id"], int)
    card = updating.get(f"/api/v1/approvals/{done['card_id']}").json()
    assert card["preview"]["plugin"]["update"]["grown"] == ["ask you about create_issue without showing title"]
    assert stored() == before and sentinel.asked == [("widgets",)], "a card changes nothing"
    assert tap(updating, done["card_id"]).json()["status"] == "installed"
    assert dict(stored().spec.card_requires or ()) == {}


def proposed(world: World, name: str = "widgets", source: str = "checked:widgets") -> install.Installed:
    return update.run(name, source, store=policystore.files(), listed=world.listed, job="j" * 32, step=lambda _: None, **world.wiring())


def test_an_update_is_not_written_over_a_plugin_that_is_not_the_one_it_was_measured_against(updating, world, tmp_path):
    installed(updating)
    newer(world, tmp_path)
    done = proposed(world)
    before = stored()
    elsewhere = dataclasses.replace(done, update=dataclasses.replace(done.update, base="0" * 64))
    with pytest.raises(InstallError, match="not the connector this update was made for"):
        accept.apply_update(elsewhere, store=policystore.files(), rooms=world, changes=update_routes.collaborators(updating.app.state.openassist_db)["changes"])
    assert stored() == before
    # The settings the owner changed while the update was being made are the ones carried, not the ones of the day it began.
    set_posture(updating, "get_me", "off")
    accept.apply_update(done, store=policystore.files(), rooms=world, changes=update_routes.collaborators(updating.app.state.openassist_db)["changes"])
    assert dict(stored().settings.tools)["get_me"] is Posture.OFF and stored().spec.identity.version == "1.1"


def test_the_spec_an_update_writes_is_the_one_an_install_of_the_same_pin_would(updating, world, tmp_path):
    """An update is no second way to make a spec: the plugin it leaves is the one a fresh install of the new pin writes."""
    installed(updating)
    newer(world, tmp_path)
    assert update_of(updating)["state"] == "installed"
    assert stored().spec == world.run().spec


def test_a_spec_that_grew_is_refused_by_the_write_itself_and_so_is_one_that_is_no_update(updating, world, tmp_path):
    installed(updating)
    newer(world, tmp_path, new_host)
    done = proposed(world)
    assert done.update.grown == ("reach cdn.widgets.example",)
    before = stored()
    changes = update_routes.collaborators(updating.app.state.openassist_db)["changes"]
    with pytest.raises(InstallError, match="only your tap on its card writes"):
        accept.apply_update(done, store=policystore.files(), rooms=world, changes=changes)
    with pytest.raises(InstallError, match="not an update"):
        accept.apply_update(dataclasses.replace(done, update=None), store=policystore.files(), rooms=world, changes=changes)
    assert stored() == before


def card_text(api, card_id: int) -> str:
    with db_of(api) as conn:
        return conn.execute("SELECT input_digest FROM approvals WHERE id = ?", (card_id,)).fetchone()[0]


def test_an_update_that_grows_a_scope_asks_for_the_consent_again_for_the_scopes_its_card_showed(updating, world, connect, vault, tmp_path):
    needs_a_grant(world, tmp_path)
    vault.has = frozenset({"widgets"})
    installed(updating)
    assert connect.started == []

    def wider(raw: dict) -> None:
        with_account(raw, oauth=True)["block"]["servers"]["widgets"]["secrets"][0]["scopes"] = ["read", "write"]

    newer(world, tmp_path, wider)
    connect.asks["widgets"] = ("read", "write")
    done = update_of(updating)
    assert done["state"] == "needs_accept"
    shown = updating.get(f"/api/v1/approvals/{done['card_id']}").json()["preview"]["plugin"]
    assert shown["update"]["grown"] == ["use widgets as you, with write as well"]

    vault.has = frozenset()                    # the grant held is the narrower one, which the vault no longer calls held
    body = tap(updating, done["card_id"]).json()

    assert body["status"] == "installed" and connect.started == ["widgets"] and connect.shown == [("read", "write")]
    assert [flow["url"] for flow in body["connect"]] == ["https://consent.example/widgets"] and "Connect widgets to finish" in body["output"]
    assert stored().spec.secrets[0].scopes == ("read", "write")


def test_an_update_that_lays_a_token_out_as_a_sign_in_files_a_card_and_writes_nothing_until_it_is_tapped(updating, world, tmp_path):
    installed(updating)
    before = stored()
    assert before.spec.secrets[0].kind is SecretKind.TOKEN

    def sign_in(raw: dict) -> None:
        with_account(raw, oauth=True)["block"]["servers"]["widgets"]["secrets"][0]["name"] = "widgets-token"

    newer(world, tmp_path, sign_in)
    done = update_of(updating)
    assert done["state"] == "needs_accept" and isinstance(done["card_id"], int)
    shown = updating.get(f"/api/v1/approvals/{done['card_id']}").json()["preview"]["plugin"]
    assert shown["update"]["grown"] == ["use widgets as you, with read"]
    assert stored() == before, "a card changes nothing"


def test_a_consent_that_does_not_ask_for_the_scopes_the_update_card_showed_writes_nothing(updating, world, connect, tmp_path):
    needs_a_grant(world, tmp_path)
    installed(updating)
    before, started = stored(), list(connect.started)
    newer(world, tmp_path, lambda raw: with_account(raw, oauth=True)["block"]["servers"]["widgets"]["secrets"][0].update(scopes=["read", "write"]))
    done = update_of(updating)
    refused(tap(updating, done["card_id"]), "no longer asks for write")
    assert stored() == before and connect.started == started


def sealed_from(origin_text: str) -> None:
    """`widgets` as the store would hold it had it been added from another source: its spec records `origin_text`."""
    plugin = stored()
    spec = canonical.seal(dataclasses.replace(plugin.spec, origin=origin_text))
    policystore.files().install(spec, plugin.tools, plugin.settings, rev=plugin.rev)


def test_an_install_of_a_checked_entry_records_the_list_as_its_origin(updating):
    installed(updating)
    assert stored().spec.origin == "checked:widgets"


def test_a_registry_plugin_is_neither_offered_the_checked_entry_of_its_name_nor_given_it(updating, world, tmp_path):
    """A name is no proof of a source: the spec records where the plugin came from."""
    installed(updating)
    sealed_from("registry:ai.example/widgets")
    before = stored()
    newer(world, tmp_path)
    world.events.clear()
    assert "update" not in updating.get("/api/v1/plugins/widgets").json()
    assert all("update" not in row for row in updating.get("/api/v1/plugins").json())
    done = update_of(updating)
    assert done["state"] == "failed" and "Nothing by that name" in done["error"]
    assert [event[0] for event in world.events] == ["record"] and stored() == before


PACKAGE = "package:https://downloads.example.org/widgets-1.0.tgz#sha256=" + "0f" * 32


def test_a_package_is_neither_offered_the_checked_entry_of_its_name_nor_updated_and_nothing_is_fetched(updating, world, tmp_path):
    """A package is pinned by the sha256 its owner typed: another package is another source."""
    installed(updating)
    sealed_from(PACKAGE)
    newer(world, tmp_path)
    world.events.clear()
    assert "update" not in updating.get("/api/v1/plugins/widgets").json()
    assert all("update" not in row for row in updating.get("/api/v1/plugins").json())
    reply = updating.post("/api/v1/plugins/widgets/update")
    assert reply.status_code == 409 and reply.json()["error"] == "up_to_date"
    assert "which pins it" in reply.json()["detail"] and "another one is another source" in reply.json()["detail"]
    assert world.events == [], "no package, image, room or registry was asked for"


def test_a_source_this_console_cannot_read_again_is_told_what_the_sources_are():
    with pytest.raises(InstallError, match="checked:<name>, registry:<name>, package:<https url>#sha256=<hex> or line:<text>"):
        install.run("nothing", listed={}, rooms=None, tickets=None, staging=None, profile=None, today=None, job="j" * 32)    # type: ignore[arg-type]


def test_a_plugin_that_became_another_while_the_update_was_made_is_not_updated(updating, world, tmp_path):
    installed(updating)
    newer(world, tmp_path)
    sealed_from("registry:ai.example/widgets")
    with pytest.raises(InstallError, match="no longer the connector of checked:widgets"):
        proposed(world)


def register(api, world: World, name: str = QUIET) -> None:
    world.records = {name: recorded(name)}
    world.bins = {"adeu": "dist/index.js"}
    card = settled(api, api.post("/api/v1/plugins/install", json={"source": f"registry:{name}"}))
    assert tap(api, card["card_id"]).json()["status"] == "installed"


def registry_newer(world: World, version: str = "1.7.2") -> None:
    def edit(server: dict) -> None:
        server["version"] = version
        server["packages"][0]["version"] = version

    world.records = {QUIET: changed(QUIET, edit)}


def test_a_registry_plugin_is_updated_from_the_record_the_registry_names_now_and_is_never_offered_one(updating, world):
    register(updating, world)
    spec = policystore.files().read("adeu").spec
    assert spec.origin == f"registry:{QUIET}" and "update" not in updating.get("/api/v1/plugins/adeu").json()
    registry_newer(world)
    world.events.clear()

    done = update_of(updating, "adeu")

    assert done["state"] == "installed" and done["says"].startswith("Updated adeu from 1.7.1 to 1.7.2: nothing it can reach grew")
    now = policystore.files().read("adeu").spec
    assert now.origin == f"registry:{QUIET}" and now.image.ref == "@adeu/mcp-server@1.7.2" and now.pins.manifest != spec.pins.manifest
    assert world.kinds()[:2] == ["record", "pull"], "the record is read through the edge and the package built, as an install does"


def test_a_registry_plugin_whose_record_has_not_moved_is_at_its_pin_and_nothing_is_written(updating, world):
    register(updating, world)
    before = policystore.files().read("adeu")
    done = update_of(updating, "adeu")
    assert done["state"] == "installed" and done["says"] == "adeu is already at the pin its source names."
    assert policystore.files().read("adeu") == before and updating.get("/api/v1/plugins/adeu").json()["changes"] == []


def test_a_registry_plugin_that_the_checked_list_has_since_taken_the_name_of_is_not_updated(updating, world, tmp_path):
    register(updating, world)
    registry_newer(world)
    other = entry_raw()
    other["name"] = "adeu"
    other["block"]["servers"] = {"adeu": other["block"]["servers"]["widgets"]}
    other["launch"]["mcpServers"] = {"adeu": other["launch"]["mcpServers"]["widgets"]}
    (tmp_path / "taken").mkdir()
    world.listed = World(tmp_path / "taken", other).listed
    done = update_of(updating, "adeu")
    assert done["state"] == "failed" and "checked list" in done["error"]


def test_an_update_card_tapped_before_the_update_waits_ends_it_and_says_to_tap_update_again(updating, world, tmp_path, monkeypatch):
    """The decision is recorded before the accept claims the update."""
    installed(updating)
    newer(world, tmp_path, new_host)
    before = stored()
    real = audit_mod.file_plugin_install

    def filed_then_tapped(conn, **kwargs):
        card = real(conn, **kwargs)
        try:
            updating.app.state.plugin_installs.claim(kwargs["job"], card)
        except InstallError as exc:
            said.append(str(exc))
        return card

    said: list[str] = []
    monkeypatch.setattr(audit_mod, "file_plugin_install", filed_then_tapped)
    done = update_of(updating)
    assert done["state"] == "failed"
    assert done["error"].endswith("so nothing was updated. Tap Update again.") and "Add the connector" not in done["error"]
    assert said and said[0].startswith("This update was not ready for a tap yet") and said[0].endswith("Tap Update again.")
    assert stored() == before
    monkeypatch.setattr(audit_mod, "file_plugin_install", real)
    assert update_of(updating)["state"] == "needs_accept", "and tapping Update again files a card that waits"


ADEU_KEY = "adeu-api-key"


def registry_with_a_secret(world: World, version: str = "1.7.2") -> None:
    """The registry now names adeu at a newer pin whose package reads a secret variable, which inference makes the token `adeu-api-key`."""
    def edit(server: dict) -> None:
        server["version"] = version
        server["packages"][0]["version"] = version
        server["packages"][0]["environmentVariables"] = [{"name": "ADEU_API_KEY", "isSecret": True, "isRequired": True}]

    world.records = {QUIET: changed(QUIET, edit)}


def another_plugin_declaring(name: str) -> None:
    taken = WorkloadSpec.from_dict({**widgets.spec_dict("other"), "secret_names": [name]})
    policystore.files().install(taken, widgets.TOOLS, Settings.from_dict(widgets.SETTINGS), rev=None)


@attack("rt-57")
def test_a_registry_update_that_adds_a_secret_another_plugin_declares_is_refused_and_writes_nothing(updating, world, sentinel):
    register(updating, world)
    another_plugin_declaring(ADEU_KEY)
    registry_with_a_secret(world)
    before = policystore.files().read("adeu")

    done = update_of(updating, "adeu")

    assert done["state"] == "failed" and ADEU_KEY in done["error"] and "checked list or a connector already installed declares" in done["error"]
    assert policystore.files().read("adeu") == before, "the refused update wrote"
    control = update_of(updating, "adeu")
    assert control["state"] == "failed", "and asking again is refused again"


@attack("rt-57")
@pytest.mark.parametrize("kept", [frozenset({ADEU_KEY})])
def test_a_registry_update_that_adds_a_secret_the_vault_keeps_for_another_plugin_or_for_none_is_refused(updating, world, vault, kept):
    register(updating, world)
    registry_with_a_secret(world)
    vault.elsewhere = kept
    before = policystore.files().read("adeu")

    done = update_of(updating, "adeu")

    assert done["state"] == "failed" and ADEU_KEY in done["error"] and "vault already keeps for another connector or for none" in done["error"]
    assert policystore.files().read("adeu") == before
    vault.elsewhere = frozenset()
    assert update_of(updating, "adeu")["state"] == "needs_accept", "the control: with the vault clear, a new secret is growth and files its card"


@attack("rt-57")
def test_a_registry_update_is_refused_when_the_vault_cannot_be_asked_what_it_keeps(updating, world, vault):
    register(updating, world)
    registry_with_a_secret(world)

    def silent(secrets, plugin, origin):
        raise VaultUnavailable("The vault could not be asked what it keeps, so nothing was done. Try again in a moment.")

    vault.taken = silent
    done = update_of(updating, "adeu")
    assert done["state"] == "failed" and "could not be asked" in done["error"] and "Try again" in done["error"]
    assert policystore.files().read("adeu").spec.secret_names == ()


def test_a_secret_the_plugin_already_holds_is_not_asked_of_the_vault_again_at_an_update(updating, world, vault, tmp_path):
    """A token typed before entries named a plugin is kept for none until the plugin starts; that must not stop its own update."""
    world.records = {WITH_SECRET: recorded(WITH_SECRET)}
    world.bins = {"2kw-mcp-server": "dist/index.js"}
    card = settled(updating, updating.post("/api/v1/plugins/install", json={"source": f"registry:{WITH_SECRET}"}))
    assert tap(updating, card["card_id"]).json()["status"] == "installed"
    held = policystore.files().read("2kw-mcp-server").spec
    assert held.secret_names == ("ai-2kw-api-key",)

    def edit(server: dict) -> None:
        server["version"] = "8.0.4"
        server["packages"][0]["version"] = "8.0.4"

    world.records = {WITH_SECRET: changed(WITH_SECRET, edit)}
    vault.elsewhere = frozenset({"ai-2kw-api-key"})
    done = update_of(updating, "2kw-mcp-server")
    assert done["state"] in ("installed", "needs_accept"), done
    assert "keeps for another connector" not in done.get("error", "")


@attack("rt-57")
def test_an_update_card_tapped_after_another_plugin_took_the_secret_name_writes_nothing(updating, world, sentinel):
    register(updating, world)
    registry_with_a_secret(world)
    card = update_of(updating, "adeu")
    assert card["state"] == "needs_accept", "a new secret is growth: a card, and nothing written until the tap"
    before = policystore.files().read("adeu")
    another_plugin_declaring(ADEU_KEY)

    refused(tap(updating, card["card_id"]), ADEU_KEY, "already installed declares")

    assert policystore.files().read("adeu") == before


@attack("rt-57")
def test_an_update_card_tapped_after_the_vault_came_to_keep_the_name_for_another_plugin_writes_nothing(updating, world, vault):
    register(updating, world)
    registry_with_a_secret(world)
    card = update_of(updating, "adeu")
    before = policystore.files().read("adeu")
    vault.elsewhere = frozenset({ADEU_KEY})

    refused(tap(updating, card["card_id"]), ADEU_KEY, "vault keeps for another connector or for none")

    assert policystore.files().read("adeu") == before


def test_a_checked_plugins_update_is_not_held_to_the_rule_the_list_vouches_for_its_names(updating, world, vault, tmp_path):
    installed(updating)
    newer(world, tmp_path)
    vault.elsewhere = frozenset({"widgets-token"})
    assert update_of(updating)["state"] == "installed"


@attack("rt-57")
def test_a_registry_update_that_adds_a_secret_a_card_waiting_for_its_tap_would_hold_is_refused(updating, world):
    register(updating, world)

    def waiting_variable(server: dict) -> None:
        server["packages"][0]["environmentVariables"] = [{"name": "ADEU_API_KEY", "isSecret": True, "isRequired": True}]

    world.records = {WITH_SECRET: changed(WITH_SECRET, waiting_variable), QUIET: world.records[QUIET]}
    world.bins = {"2kw-mcp-server": "dist/index.js"}
    waiting = settled(updating, updating.post("/api/v1/plugins/install", json={"source": f"registry:{WITH_SECRET}"}))
    assert waiting["state"] == "needs_accept", waiting.get("error")
    registry_with_a_secret(world)
    world.records[WITH_SECRET] = changed(WITH_SECRET, waiting_variable)
    world.bins = {"adeu": "dist/index.js"}

    done = update_of(updating, "adeu")

    assert done["state"] == "failed" and ADEU_KEY in done["error"] and "already installed declares" in done["error"]

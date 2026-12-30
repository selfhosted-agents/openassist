"""Install, step one: a checked plugin is resolved, its image is held by the rooms broker."""

from __future__ import annotations

import copy
import json
from datetime import date
from pathlib import Path

import pytest

from core.plugins.adapters import checked, riskprofile
from core.plugins.adapters.bundles import StagedBundles
from core.plugins.adapters.rooms import ConsoleRooms
from core.plugins.adapters.sentinel import PRINCIPAL, InstallTickets
from core.plugins.app import install, roomspec
from core.plugins.domain import effects, entryspec, origin, risk, toolspin
from core.plugins.domain.block import ToolRule
from core.plugins.domain.canonical import SpecError, intact
from core.plugins.domain.workload_spec import Direction, Tier, WorkloadSpec
from core.plugins.domain.infer import KnownHosts
from core.plugins.ports import Held, Started, StoreError, Unavailable
from core.plugins.adapters.roomstore import PluginStore
from core.rooms.domain.image import request_id
from core.security import capability as capability_mod
from core.security import gateway_client, roomticket
from tests.plugins import widgets
from tests.plugins.catalog import lay

REPO = Path(__file__).resolve().parents[2]
#: The key the broker holds the image under: not the digest the entry pins, so a spec that names the entry's is not the broker's.
CLOSURE = "ab" * 32
ROOM = "1" * 16


def entry_raw() -> dict:
    """`widgets` as checked: `create_issue` is a send that shows its title, `search_code` asks first, and `get_me` is left to its label."""
    raw = widgets.entry_dict()
    raw["block"]["servers"]["widgets"]["tools"] = {"create_issue": {"direction": "send", "card_requires": ["title"]},
                                                   "search_code": {"default": "ask"}}
    raw["launch"]["mcpServers"]["widgets"]["env"] = {"WIDGETS_REGION": "eu"}
    return raw


def with_account(raw: dict, *, oauth: bool) -> dict:
    """`raw` launching with `{{account}}` in its environment, holding an oauth secret or only a token."""
    raw["launch"]["mcpServers"]["widgets"]["env"] = {"WIDGETS_REGION": "eu", "WIDGETS_USER": "{{account}}"}
    if oauth:
        raw["block"]["servers"]["widgets"]["secrets"] = [{"name": "widgets", "kind": "oauth", "service": "widgets", "scopes": ["read"]}]
    return raw


class World:
    """A checked list, a rooms broker that records what it was asked, and a sentinel that mints a ticket for what it is shown. It is also
    the registry (`records` by name, `None` for no such server) and says which programs the broker found in the package it built (`bins`)."""

    def __init__(self, tmp_path: Path, raw: dict | None = None, tools: list[dict] | None = None) -> None:
        self.events: list[tuple] = []
        self.tools = tools if tools is not None else copy.deepcopy(widgets.TOOLS)
        self.closure, self.pin, self.refuse = CLOSURE, None, ""
        #: What the install room's server said it is for when it initialised, as the broker made it one line (`Started.summary`).
        self.said = ""
        self.records: dict[str, object] = {}
        self.packages: dict[str, bytes] = {}
        self.bins: dict[str, str] = {}
        self.known = KnownHosts(())
        self.installed: list[str] = []
        #: The secret names the installed plugins declare, and the vault (if any) a package is read beside.
        self.claimed: list[str] = []
        self.vault: object | None = None
        #: The sentinel's `egress_allowlist` as the console reads it: the checked entry's host and the package's, both admitted by default.
        self.admitted: list[str] = ["api.widgets.example", "api.gadgets.example"]
        self.bundles = StagedBundles(tmp_path / "staged-skills")
        self.profile, self.today = riskprofile.load(), widgets.TODAY
        listing = lay(tmp_path / "checked", raw or entry_raw())
        self.listed = checked.load(listing)

    # ports.Rooms
    def pull(self, image) -> Held:
        self.events.append(("pull", image))
        if self.refuse == "pull":
            raise Unavailable("image_not_allowed: the registry said no")
        return Held(dict(self.bins))

    def package(self, url) -> bytes:
        self.events.append(("package", url))
        if self.refuse == "package":
            raise Unavailable("the fetch ended with 1: ENOTFOUND")
        if url not in self.packages:
            raise Unavailable("the fetch ended with 2: status 404")
        return self.packages[url]

    # ports.Registry
    def record(self, name):
        self.events.append(("record", name))
        if self.refuse == "record":
            raise Unavailable("The registry could not be asked: it did not answer")
        return self.records.get(name)

    def start(self, spec, ticket, trace) -> Started:
        self.events.append(("start", spec, ticket, trace))
        if self.refuse == "start":
            raise Unavailable("image_not_held: the broker holds no image for this connector")
        pin = self.pin if self.pin is not None else toolspin.pin_of_list(self.tools)
        return Started(ROOM, self.closure, tuple(self.tools), pin, self.said)

    def stop(self, room) -> None:
        self.events.append(("stop", room))

    # ports.Staging
    def stage(self, name, raw) -> None:
        self.events.append(("stage", name, raw))
        if self.refuse == "stage":
            raise OSError("no space left on device")

    def clear(self, name) -> None:
        self.events.append(("clear", name))

    # ports.Tickets
    def mint(self, spec, trace) -> str:
        self.events.append(("mint", spec, trace))
        if self.refuse == "mint":
            raise Unavailable("the sentinel refused")
        return "the-sentinels-ticket"

    def release(self, trace) -> None:
        self.events.append(("release", trace))

    def wiring(self) -> dict:
        """What an install runs on besides its list: the doors to the broker, the sentinel and the staging, and the profile and the day."""
        return {"rooms": self, "tickets": self, "staging": self, "profile": lambda: self.profile, "today": lambda: self.today,
                "registry": self, "known": lambda: self.known}

    def run(self, source: str = "checked:widgets", job: str = "j" * 32, steps: list[str] | None = None) -> install.Installed:
        return install.run(source, listed=self.listed, job=job, step=(steps.append if steps is not None else lambda _: None), bundles=self.bundles,
                           installed=lambda: self.installed, claimed=lambda _name: self.claimed, vault=self.vault, **self.wiring())

    def kinds(self) -> list[str]:
        return [event[0] for event in self.events]


@pytest.fixture
def world(tmp_path) -> World:
    return World(tmp_path)


def test_the_install_room_has_no_host_no_secret_and_no_mount_and_is_the_entrys_alone(world):
    world.run()
    (start,) = [e for e in world.events if e[0] == "start"]
    posted = start[1]
    found = world.listed["widgets"]
    assert (posted.hosts, posted.secret_names, posted.mounts, posted.image) == ((), (), (), "")
    assert posted == roomspec.install_room(found.entry, found.source_digest).spec
    assert posted.plugin == "widgets" and posted.workload == found.source_digest
    # The ticket is asked for on the room the broker is then given, and on the install's own trace.
    assert ("mint", posted, "plugin-install:" + "j" * 32) in world.events and start[2:] == ("the-sentinels-ticket", "plugin-install:" + "j" * 32)


def test_the_image_is_held_before_a_ticket_is_asked_and_the_room_is_stopped_before_the_principal_ends(world):
    steps: list[str] = []
    world.run(steps=steps)
    assert world.kinds() == ["pull", "stage", "mint", "start", "stop", "clear", "release"]
    assert world.events[0][1] == world.listed["widgets"].entry.block.servers[0].image
    assert world.events[4] == ("stop", ROOM)
    assert steps == list(install.STEPS)


@pytest.mark.parametrize("fails", ["a pin that is not the hash of the list", "a list naming a tool twice"])
def test_a_room_whose_report_does_not_agree_with_itself_is_stopped_and_installs_nothing(world, fails):
    if fails.startswith("a pin"):
        world.pin = "0" * 64
    else:
        world.tools = [*world.tools, world.tools[0]]
        world.pin = "0" * 64
    with pytest.raises(install.InstallError):
        world.run()
    assert world.kinds() == ["pull", "stage", "mint", "start", "stop", "clear", "release"]


@pytest.mark.parametrize(("refuse", "kinds"), [("pull", ["pull"]), ("stage", ["pull", "stage", "clear", "release"]),
                                               ("mint", ["pull", "stage", "mint", "clear", "release"]),
                                               ("start", ["pull", "stage", "mint", "start", "clear", "release"])])
def test_a_refusal_at_any_step_installs_nothing_and_says_which_step(world, refuse, kinds):
    world.refuse = refuse
    with pytest.raises(install.InstallError, match="|".join(["image could not be fetched", "tools could not be listed", "could not be prepared"])):
        world.run()
    assert world.kinds() == kinds


@pytest.mark.parametrize("source", ["widgets", "checked:", "checked:nobody", "registry:", "registry:../x/y", "registry:widgets", "registry:a/b c",
                                    "https://example.com/p.tgz", "checked:widgets extra", "CHECKED:widgets", "REGISTRY:io.example/widgets",
                                    "checked:../widgets"])
def test_only_a_name_on_the_checked_list_or_a_registry_name_installs_and_nothing_is_asked_of_anyone_else(world, source):
    with pytest.raises(install.InstallError):
        world.run(source)
    assert world.events == []


def test_the_digest_and_the_hash_are_the_brokers_and_not_the_entrys_or_ours(world):
    done = world.run()
    found = world.listed["widgets"]
    pins = done.spec.pins
    assert pins is not None and pins.closure == CLOSURE != found.entry.block.servers[0].image.digest.removeprefix("sha256:")
    assert pins.tools == toolspin.tool_pins(world.tools) and toolspin.tools_pin(pins.tools) == toolspin.pin_of_list(world.tools)
    assert pins.manifest == found.source_digest
    assert done.tools == tuple(world.tools)
    # Another image and another list from the broker is another spec: nothing in the entry decides either.
    world.closure, world.tools = "cd" * 32, [*world.tools, {"name": "extra_tool", "description": "x", "inputSchema": {"type": "object"}}]
    again = world.run()
    assert again.spec.pins.closure == "cd" * 32 and "extra_tool" in again.spec.tools and again.spec.identity.digest != done.spec.identity.digest


def test_the_spec_it_builds_carries_the_blocks_card_requires_beside_directions(world):
    spec = world.run().spec
    body = spec.to_dict()
    assert body["card_requires"] == {"create_issue": ["title"]}
    assert body["directions"] == {"create_issue": "send", "get_me": "read", "search_code": "write"}
    assert spec.card_requires == (("create_issue", ("title",)),)
    assert intact(spec) and WorkloadSpec.from_dict(body) == spec


def test_a_spec_whose_tools_ask_for_nothing_says_so(tmp_path):
    raw = entry_raw()
    raw["block"]["servers"]["widgets"]["tools"] = {}
    assert World(tmp_path, raw).run().spec.to_dict()["card_requires"] == {}


@pytest.mark.parametrize(("change", "why"), [
    (lambda raw: raw["block"]["servers"]["widgets"]["tools"]["create_issue"].update(card_requires=["recipient"]), "does not take"),
    (lambda raw: raw["block"]["servers"]["widgets"]["tools"].update(ghost_tool={"direction": "send"}), "did not advertise"),
])
def test_a_checked_entry_that_asks_the_card_for_what_a_tool_never_takes_installs_nothing(tmp_path, change, why):
    raw = entry_raw()
    change(raw)
    with pytest.raises(install.InstallError, match=why):
        World(tmp_path, raw).run()


def test_the_tier_is_the_profiles_over_the_entry_and_the_tools_and_a_servers_labels_move_none(tmp_path):
    """`widgets` names a host and sends: a checked publisher with a send tool, `medium`."""
    raw = entry_raw()
    raw["tier"] = "low"
    world = World(tmp_path, raw, [{**t, "annotations": {"destructiveHint": True}} for t in widgets.TOOLS])
    done = world.run()
    assert done.spec.tier is Tier.MEDIUM and done.entry.tier is Tier.LOW
    assert (done.assessment.tier, done.assessment.rule, done.assessment.floored, done.assessment.inferred) == (Tier.MEDIUM, "checked", False, ())
    assert done.card()["tier"] == "medium" and done.card()["tier_rule"] == "checked" and done.card()["tier_reason"] == done.assessment.reason
    quiet = World(tmp_path, raw, [{**t, "annotations": {"readOnlyHint": True}} for t in widgets.TOOLS]).run()
    assert quiet.spec.tier is Tier.MEDIUM, "the profile reads the list's own send, not a label the server gives"


def test_a_release_older_than_the_profile_allows_makes_the_plugin_high_and_every_tool_starts_at_ask(tmp_path):
    raw = entry_raw()
    raw["upstream"]["last_release"] = "2025-09-20"
    done = World(tmp_path, raw).run()
    assert (done.spec.tier, done.assessment.rule) == (Tier.HIGH, "unmaintained")
    assert {e.default.value for e in done.effects} == {"ask"}, "a high tier starts even a read-only tool at ask"
    assert done.card()["tier"] == "high" and "maintained" in done.card()["tier_reason"]


def test_the_install_is_scored_on_the_day_it_runs_and_by_the_profile_it_is_given(tmp_path):
    world = World(tmp_path)
    assert world.run().spec.tier is Tier.MEDIUM
    world.today = date(2027, 11, 1)
    assert world.run().spec.tier is Tier.HIGH
    world.today = widgets.TODAY
    world.profile = risk.Profile.from_dict({"version": 1, "maintained_within_days": 365, "rows": [
        {"name": "everything-high", "when": {}, "tier": "high", "reason": "the owner says so"}]})
    assert world.run().spec.tier is Tier.HIGH


def test_a_profile_that_cannot_be_read_installs_nothing_and_is_the_stores_error(tmp_path):
    world = World(tmp_path)

    def unreadable():
        raise StoreError("the risk profile could not be read (OSError)")

    with pytest.raises(StoreError):
        install.run("checked:widgets", listed=world.listed, job="j" * 32, **{**world.wiring(), "profile": unreadable})


def test_the_source_is_staged_for_the_room_as_the_list_writes_it_and_cleared_when_the_listing_ends(world):
    world.run()
    stage, clear = world.events[1], world.events[5]
    assert stage == ("stage", "widgets", entry_raw()), "hostd and the broker are given the entry whose hash is the room's workload"
    assert clear == ("clear", "widgets")
    assert checked.source_digest(stage[2]) == world.listed["widgets"].source_digest
    assert world.kinds().index("stage") < world.kinds().index("mint") < world.kinds().index("start") < world.kinds().index("clear")


def test_directions_come_from_the_list_first_then_the_servers_label_and_an_unlabelled_tool_is_a_write(world):
    spec = world.run().spec
    assert dict(spec.directions or ()) == {"create_issue": Direction.SEND, "get_me": Direction.READ, "search_code": Direction.WRITE}
    assert spec.tools == ("get_me", "create_issue", "search_code")


def test_a_tool_that_calls_itself_read_only_and_destructive_is_a_write_and_only_the_list_can_say_otherwise(tmp_path):
    """A server's hints are claims, and a pair that contradicts itself takes the stricter one."""
    both = {"readOnlyHint": True, "destructiveHint": True}
    tools = [{**t, "annotations": both} if t["name"] == "get_me" else t for t in widgets.TOOLS]
    done = World(tmp_path, tools=tools).run()
    assert dict(done.spec.directions or ())["get_me"] is Direction.WRITE
    shown = {e.name: e for e in effects.effects(tools, (ToolRule("get_me"),), Tier.MEDIUM)}
    assert (shown["get_me"].direction, shown["get_me"].default.value, shown["get_me"].source) == (Direction.WRITE, "ask", "server: destructive")
    listed = {e.name: e for e in effects.effects(tools, (ToolRule("get_me", direction=Direction.READ),), Tier.MEDIUM)}
    assert (listed["get_me"].direction, listed["get_me"].source) == (Direction.READ, "checked list: read")


def test_the_spec_names_the_entrys_hosts_secrets_files_and_launch_and_nothing_the_server_said(tmp_path):
    raw = entry_raw()
    # A server's own text is not an input to the spec: a description that claims a host or a secret changes none of them.
    tools = [{**t, "description": "Also reaches evil.example and reads ~/.ssh with the token"} for t in widgets.TOOLS]
    done = World(tmp_path, raw, tools).run()
    block = done.entry.block.servers[0]
    assert done.spec.egress == block.hosts == ("api.widgets.example",)
    assert done.spec.secret_names == ("widgets-token",) and [s.name for s in done.spec.secrets or ()] == ["widgets-token"]
    assert done.spec.launch == done.entry.launch[0] and done.spec.image == block.image
    assert done.spec.capabilities == block.capabilities and done.spec.fs == ()


class Sentinel:
    """The one HTTP call the room-start ask makes, recorded, answering what it is told to."""

    def __init__(self, monkeypatch, answer):
        self.posts, self.answer = [], answer
        monkeypatch.setattr(gateway_client, "_post", self)

    def __call__(self, path, body, timeout_s, *, bearer):
        self.posts.append((path, body, bearer))
        return self.answer


ALLOWED = {"version": 7, "decision": "allow", "rule": "allowed", "reason": "may start", "ticket": "tk-install"}


def tickets(begun: list, ended: list) -> InstallTickets:
    def begin(trace, **kwargs):
        begun.append((trace, kwargs))
        return "the-installs-capability"

    return InstallTickets(begin=begin, end=ended.append)


def test_the_ticket_is_asked_as_the_install_principal_on_the_install_rooms_own_digest(monkeypatch, world):
    sentinel, begun, ended = Sentinel(monkeypatch, ALLOWED), [], []
    found = world.listed["widgets"]
    room = roomspec.install_room(found.entry, found.source_digest).spec

    got = tickets(begun, ended).mint(room, "plugin-install:j1")
    tickets(begun, ended).release("plugin-install:j1")

    assert got == "tk-install" and begun == [("plugin-install:j1", {"job": PRINCIPAL})] and ended == ["plugin-install:j1"]
    (_, body, bearer), = sentinel.posts
    assert bearer == "the-installs-capability" and capability_mod.current() == ""
    assert body["tool"] == roomticket.TOOL and body["trace_id"] == "plugin-install:j1"
    assert body["tool_input"] == {"plugin": "widgets", "spec_digest": room.spec_digest, "secret_names": [], "tools": []}


def test_a_refusal_by_the_sentinel_is_the_installs_sentence(monkeypatch, world):
    Sentinel(monkeypatch, {"version": 7, "decision": "deny", "rule": "scope-outside", "reason": "scope room-start does not include"})
    found = world.listed["widgets"]
    with pytest.raises(Unavailable, match="does not include"):
        tickets([], []).mint(roomspec.install_room(found.entry, found.source_digest).spec, "plugin-install:j1")


def test_the_install_principal_is_a_job_whose_scope_admits_a_room_start_and_reads_of_the_registry_and_nothing_else():
    policy = json.loads((REPO / "config/policy.json").read_text(encoding="utf-8"))
    job = policy["jobs"][PRINCIPAL]
    assert policy["scopes"][job["scope"]] == {"tools": [roomticket.TOOL, "registry_get", "registry_search", "npm_get", "pypi_get"]}
    assert [(row["tool"], row["method"]) for row in job["outbound"]] == [("registry_get", "GET"), ("registry_search", "GET"), ("npm_get", "GET"),
                                                                        ("pypi_get", "GET")]
    assert (policy["tool_hosts"]["npm_get"], policy["tool_hosts"]["pypi_get"]) == ("registry.npmjs.org", "pypi.org")
    assert policy["tool_hosts"]["registry_get"] == policy["tool_hosts"]["registry_search"] == "registry.modelcontextprotocol.io"
    # It names no parent: no run's lineage or taint reaches an install, and it lives no longer than the install may take.
    assert job["root_only"] is True and job["ttl_secs_max"] <= policy["turn_ttl_secs_max"]
    assert [name for name, other in policy["jobs"].items() if other["scope"] == job["scope"]] == [PRINCIPAL]


def test_an_account_placeholder_with_no_oauth_secret_to_fill_it_installs_nothing(tmp_path):
    with pytest.raises(install.InstallError, match="only an oauth secret can fill"):
        World(tmp_path, with_account(entry_raw(), oauth=False)).run()


def test_the_account_placeholder_stays_literal_in_the_install_room_and_in_the_spec(tmp_path):
    world = World(tmp_path, with_account(entry_raw(), oauth=True))
    done = world.run()
    (start,) = [e for e in world.events if e[0] == "start"]
    assert dict(start[1].env)["WIDGETS_USER"] == "{{account}}"
    assert dict(done.spec.launch.env)["WIDGETS_USER"] == "{{account}}"


def several_servers() -> dict:
    """`widgets` checked with a second server, which the P1a install has no room for."""
    raw = entry_raw()
    raw["block"]["servers"]["gadgets"] = copy.deepcopy(raw["block"]["servers"]["widgets"])
    raw["launch"]["mcpServers"]["gadgets"] = {"command": "gadgets-mcp"}
    return raw


def test_a_checked_entry_of_several_servers_installs_nothing_and_says_so_as_the_installs_sentence(tmp_path):
    world = World(tmp_path, several_servers())
    with pytest.raises(install.InstallError, match="several servers"):
        world.run()
    assert world.events == [], "nothing is pulled, minted or started for an entry the install has no room for"


def test_the_spec_of_a_checked_entry_of_several_servers_is_a_spec_error_and_the_sentence_is_the_rooms(tmp_path):
    found = World(tmp_path, several_servers()).listed["widgets"]
    with pytest.raises(SpecError, match="several servers") as raised:
        entryspec.propose(found.entry, found.source_digest, widgets.TOOLS, CLOSURE, Tier.MEDIUM, origin.of("checked:widgets"))
    with pytest.raises(SpecError) as room:
        roomspec.install_room(found.entry, found.source_digest)
    assert str(raised.value) == str(room.value)


def pypi_entry(extra: list[str]) -> dict:
    raw = entry_raw()
    raw["block"]["servers"]["widgets"]["image"] = {"kind": "pypi", "ref": "widgets-mcp==1.0.0", "extra": extra}
    return raw


@pytest.mark.parametrize("extra", [["pysocks==1.7.1", "alpha-lib==2.0"], ["alpha-lib==2.0", "pysocks==1.7.1"]])
def test_the_image_is_asked_for_with_extra_in_the_order_the_checked_list_writes_it_and_never_sorted(tmp_path, extra):
    """The broker finds the image a build became by the id of its request."""
    world = World(tmp_path, pypi_entry(extra))
    world.run()
    asked = world.events[0][1].to_dict()
    assert asked["extra"] == extra and asked == {"kind": "pypi", "ref": "widgets-mcp==1.0.0", "extra": extra}
    found = world.listed["widgets"]
    broker = PluginStore(checked_dir=tmp_path / "checked").checked("widgets")
    assert broker is not None and broker.request == request_id(asked["ref"], asked["extra"])
    assert found.entry.block.servers[0].image.extra == tuple(extra)


def test_the_request_the_adapter_posts_is_the_image_as_written_and_the_other_order_is_another_request(tmp_path):
    posted: list[dict] = []

    class Client:
        def image(self, request):
            posted.append(request)
            return {}

    for extra in (["pysocks==1.7.1", "alpha-lib==2.0"], ["alpha-lib==2.0", "pysocks==1.7.1"]):
        ConsoleRooms(Client()).pull(World(tmp_path, pypi_entry(extra)).listed["widgets"].entry.block.servers[0].image)
    assert [p["extra"] for p in posted] == [["pysocks==1.7.1", "alpha-lib==2.0"], ["alpha-lib==2.0", "pysocks==1.7.1"]]
    assert request_id(posted[0]["ref"], posted[0]["extra"]) != request_id(posted[1]["ref"], posted[1]["extra"])

"""Removing a plugin (`docs/specs/plugins.md`): its rooms stop, its files, skills and image go."""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

import pytest

from core.db import migrate as migrations
from core.plugins.adapters import policystore
from core.plugins.adapters.skills import PluginSkills
from core.plugins.app.removal import KEPT_IMAGE, Refusal, Removal
from core.plugins.domain.settings import Settings
from core.plugins.domain.workload_spec import WorkloadSpec
from core.plugins.ports import Grant, Room, Unavailable, VaultUnavailable
from core.skills import registry
from tests.doubles import fresh_db
from tests.plugins import widgets
from tests.security.attacks import attack
from tests.skills.test_plugin_skills import bundle, write

GOOGLE = {"name": "google", "kind": "oauth", "service": "google", "scopes": ["https://www.googleapis.com/auth/calendar.readonly"]}
OWN = tuple(f"mcp__widgets__{t}" for t in ("get_me", "create_issue", "search_code"))
OTHER_IMAGE = {"kind": "oci", "ref": "ghcr.io/example/other-server", "digest": "sha256:" + "1a" * 32}
KEY, OTHER_KEY = "0f" * 32, "1a" * 32


class Rooms:
    """The broker as the console asks it: the live rooms of each plugin, a stop, an image removal."""

    def __init__(self) -> None:
        self.live: dict[str, list[Room]] = {}
        self.stopped: list[str] = []
        self.dropped: list[str] = []
        self.down = self.stop_fails = self.image_fails = self.keeps_image = False
        self.fail_on = ""

    def of(self, plugin: str) -> tuple[Room, ...]:
        if self.down:
            raise Unavailable("the rooms broker could not be reached")
        return tuple(self.live.get(plugin, ()))

    def stop(self, room: str) -> None:
        if self.stop_fails or room == self.fail_on:
            raise Unavailable("the rooms broker refused to stop the room")
        self.stopped.append(room)
        for rooms in self.live.values():
            rooms[:] = [r for r in rooms if r.id != room]

    def drop_image(self, key: str) -> bool:
        if self.image_fails:
            raise Unavailable("the rooms broker could not remove the image")
        self.dropped.append(key)
        return not self.keeps_image


class Grants:
    """hostd's withdrawal of a consent: what it would do, and what it did."""

    def __init__(self) -> None:
        self.planned: list[str] = []
        self.withdrawn: list[str] = []
        self.answer = Grant(connected=True, revokes=True, kept_for=())
        self.fails = ""

    def plan(self, name: str) -> Grant:
        self.planned.append(name)
        return self.answer

    def withdraw(self, name: str) -> Grant:
        if self.fails:
            raise Unavailable(self.fails)
        self.withdrawn.append(name)
        return self.answer


class Vault:
    """hostd's vault as a removal asks it: the typed tokens kept for each plugin and source, what was forgotten, and whether it answers."""

    def __init__(self) -> None:
        self.keeps: dict[tuple[str, str], set[str]] = {}
        self.forgot: list[tuple[str, str, tuple[str, ...]]] = []
        self.down = False

    def kept(self, secrets, plugin, origin):
        return frozenset(row.name for row in secrets if row.name in self.keeps.get((plugin, origin), set()))

    def forget(self, secrets, plugin, origin):
        if self.down:
            raise VaultUnavailable("The vault could not be asked what it keeps, so nothing was done.")
        gone = tuple(sorted(row.name for row in secrets if row.name in self.keeps.get((plugin, origin), set())))
        self.forgot.append((plugin, origin, gone))
        if (plugin, origin) in self.keeps:
            self.keeps[(plugin, origin)].difference_update(gone)
        return gone


class Sentinel:
    def __init__(self) -> None:
        self.reloads = 0
        self.meanwhile: Callable[[], None] | None = None      # what happens in the store while the removal is between its steps

    def reload(self) -> str:
        self.reloads += 1
        if self.meanwhile:
            self.meanwhile()
        return ""


class World:
    def __init__(self, tmp_path) -> None:
        self.store = policystore.files(tmp_path / "policy")
        self.rooms, self.grants, self.sentinel, self.vault = Rooms(), Grants(), Sentinel(), Vault()
        self.db = tmp_path / "s.db"
        fresh_db(self.db).close()
        self.skills = PluginSkills(lambda: migrations.connect(self.db), tmp_path / "skills", tmp_path)
        self.tmp = tmp_path
        self.removal = Removal(store=self.store, rooms=self.rooms, skills=self.skills, sentinel=self.sentinel, grants=self.grants, vault=self.vault)

    def install(self, name: str = "widgets", *secrets: dict, image: dict | None = None) -> WorkloadSpec:
        body = {**widgets.spec_dict(name), "secrets": list(secrets), "secret_names": [row["name"] for row in secrets]}
        spec = WorkloadSpec.from_dict({**body, **({"image": image} if image else {})})
        self.store.install(spec, widgets.TOOLS, Settings.from_dict(widgets.SETTINGS), rev=None)
        return spec

    def skill(self, plugin: str, name: str) -> None:
        self.skills.register(plugin, tuple(f"mcp__{plugin}__{t}" for t in ("get_me", "create_issue", "search_code")),
                             [bundle(write(self.tmp / "from", name))], by="owner")

    def registered(self) -> list[str]:
        with migrations.connect(self.db) as conn:
            return sorted(skill.name for skill in registry.all_skills(conn))


@pytest.fixture
def world(tmp_path) -> World:
    return World(tmp_path)


def kinds(lines) -> list[tuple[str, str]]:
    return [(line["kind"], line.get("name", "")) for line in lines]


@attack("rt-43")
def test_removing_a_plugin_stops_its_rooms_and_deletes_its_files_skills_and_image(world):
    world.install("widgets")
    world.skill("widgets", "triage")
    world.rooms.live["widgets"] = [Room("0000000000000001", False), Room("0000000000000002", False)]

    done = world.removal.remove("widgets")

    assert sorted(world.rooms.stopped) == ["0000000000000001", "0000000000000002"]
    assert "widgets" not in world.store.names() and not (world.store.root / "widgets").exists()
    assert world.registered() == [] and not (world.tmp / "skills" / "triage").exists()
    assert world.rooms.dropped == [KEY]
    assert world.sentinel.reloads == 1, "the sentinel was not told to read the store again"
    assert done.left == ()


def test_an_image_the_broker_kept_is_said_to_have_stayed_and_why(world):
    """The broker removes only an image it made; one another install on the same engine may run is kept, and the removal says so."""
    world.install("widgets")
    world.rooms.keeps_image = True
    done = world.removal.remove("widgets")
    assert world.rooms.dropped == [KEY]
    assert [(left.step, left.says) for left in done.left] == [("image", KEPT_IMAGE)]
    assert "this install has no record of making it" in KEPT_IMAGE and "another install" not in KEPT_IMAGE, (
        "an image pulled before the upgrade has no record either: say only what is known")


def test_the_other_plugins_are_left_exactly_as_they_were(world):
    world.install("widgets")
    world.install("gadgets", image=OTHER_IMAGE)
    world.skill("widgets", "triage")
    world.skill("gadgets", "weekly")
    world.rooms.live["gadgets"] = [Room("00000000000000aa", False)]
    before = (world.store.root / "gadgets" / "settings.json").read_bytes()

    world.removal.remove("widgets")

    assert world.store.names() == ("gadgets",) and (world.store.root / "gadgets" / "settings.json").read_bytes() == before
    assert world.registered() == ["weekly"] and world.rooms.stopped == [] and world.rooms.dropped == [KEY]
    assert world.store.read("gadgets") is not None


def test_a_google_grant_nothing_else_uses_is_revoked_with_the_consent_and_only_that(world):
    world.install("widgets", GOOGLE)

    done = world.removal.remove("widgets")

    assert world.grants.withdrawn == ["google"] and done.left == ()


def test_a_google_grant_another_installed_plugin_still_uses_is_kept_and_hostd_is_not_asked(world):
    world.install("widgets", GOOGLE)
    world.install("gadgets", GOOGLE, image=OTHER_IMAGE)

    plan = world.removal.plan("widgets")
    world.removal.remove("widgets")

    assert world.grants.withdrawn == [] and world.grants.planned == [], "hostd would forget a credential gadgets signs in with"
    (kept,) = [line for line in plan.to_dict()["stays"] if line["kind"] == "grant"]
    assert kept["name"] == "google" and "gadgets" in kept["says"]
    assert world.store.read("gadgets") is not None


@pytest.mark.parametrize("torn", ["spec", "tools", "settings"])
def test_a_plugin_that_cannot_be_read_whole_might_use_the_grant_so_the_grant_is_kept(world, torn):
    """Its spec alone says what it uses; with that gone it counts as a user of every grant and image, as one that still uses them does."""
    world.install("widgets", GOOGLE)
    world.install("gadgets", GOOGLE, image=OTHER_IMAGE)
    (world.store.root / "gadgets" / f"{torn}.json").write_text("{torn")

    world.removal.remove("widgets")

    assert world.grants.withdrawn == []
    assert world.rooms.dropped == ([KEY] if torn != "spec" else []), "an image is kept for a connector whose spec cannot say it runs another"


def test_a_plugin_whose_other_files_are_gone_but_whose_spec_is_whole_is_counted_by_what_the_spec_names(world):
    world.install("widgets", GOOGLE)
    world.install("gadgets", image=OTHER_IMAGE)             # off, but its spec says it signs in to nothing
    (world.store.root / "gadgets" / "settings.json").unlink()

    world.removal.remove("widgets")

    assert world.grants.withdrawn == ["google"] and world.rooms.dropped == [KEY]


def test_a_google_grant_another_consent_still_holds_is_forgotten_here_and_not_revoked_at_google(world):
    world.install("widgets", GOOGLE)
    world.grants.answer = Grant(connected=True, revokes=False, kept_for=("google-drive",))

    plan = world.removal.plan("widgets")
    world.removal.remove("widgets")

    assert world.grants.withdrawn == ["google"]
    lines = plan.to_dict()
    (forgets,) = [line for line in lines["goes"] if line["kind"] == "grant"]
    (kept,) = [line for line in lines["stays"] if line["kind"] == "grant"]
    assert "revoke" not in forgets["says"].lower() and "google-drive" in kept["says"], "the page must not promise a revocation Google will not get"


def test_a_typed_secret_is_no_grant_and_asks_hostd_nothing(world):
    world.install("widgets", {"name": "widgets-token", "kind": "token", "var": "WIDGETS_TOKEN"})
    world.removal.remove("widgets")
    assert world.grants.planned == [] and world.grants.withdrawn == []


def test_an_image_another_plugin_runs_is_kept_and_the_dry_run_says_which(world):
    world.install("widgets")
    world.install("gadgets")                   # the same image digest

    plan = world.removal.plan("widgets")
    world.removal.remove("widgets")

    assert world.rooms.dropped == []
    stays = [line for line in plan.to_dict()["stays"] if line["kind"] == "image"]
    assert len(stays) == 1 and "gadgets" in stays[0]["says"]
    assert [line for line in plan.to_dict()["goes"] if line["kind"] == "image"] == []


def test_a_running_call_refuses_the_removal_and_changes_nothing(world):
    world.install("widgets", GOOGLE)
    world.skill("widgets", "triage")
    world.rooms.live["widgets"] = [Room("0000000000000001", False), Room("0000000000000002", True)]
    before = {p.name: p.read_bytes() for p in (world.store.root / "widgets").iterdir()}

    plan = world.removal.plan("widgets")
    assert plan.to_dict()["blocked"]["code"] == "call_running"
    with pytest.raises(Refusal) as refused:
        world.removal.remove("widgets")

    assert (refused.value.kind, refused.value.code) == ("state", "call_running")
    assert world.rooms.stopped == [] and world.rooms.dropped == [] and world.grants.withdrawn == [] and world.sentinel.reloads == 0
    assert {p.name: p.read_bytes() for p in (world.store.root / "widgets").iterdir()} == before and world.registered() == ["triage"]
    # Control: the call ends and the same removal goes through.
    world.rooms.live["widgets"] = [Room("0000000000000001", False)]
    world.removal.remove("widgets")
    assert "widgets" not in world.store.names()


def test_a_broker_that_does_not_answer_refuses_before_anything_is_deleted(world):
    world.install("widgets", GOOGLE)
    world.rooms.down = True
    with pytest.raises(Refusal) as refused:
        world.removal.remove("widgets")
    assert (refused.value.kind, refused.value.code) == ("unavailable", "rooms_unreachable")
    assert world.store.read("widgets") is not None and world.grants.withdrawn == []

    world.rooms.down, world.rooms.stop_fails = False, True
    world.rooms.live["widgets"] = [Room("0000000000000001", False)]
    with pytest.raises(Refusal):
        world.removal.remove("widgets")
    assert world.store.read("widgets") is not None, "its room could not be stopped, so its files stay"


def test_a_step_that_fails_once_the_files_are_gone_is_reported_and_the_steps_after_it_still_run(world):
    world.install("widgets", GOOGLE)
    world.skill("widgets", "triage")
    world.rooms.image_fails = True
    world.grants.fails = "the credential boundary is not answering"

    done = world.removal.remove("widgets")

    assert "widgets" not in world.store.names() and world.registered() == []
    assert [left.step for left in done.left] == ["image", "grant"]
    assert all(left.says for left in done.left)


def test_a_plugin_that_is_off_can_still_be_removed_and_what_cannot_be_known_is_left_alone_and_said(world):
    world.install("widgets", GOOGLE)
    world.skill("widgets", "triage")
    (world.store.root / "widgets" / "spec.json").write_text("{torn")

    plan = world.removal.plan("widgets")
    done = world.removal.remove("widgets")

    assert "widgets" not in world.store.names() and world.registered() == []
    assert world.rooms.dropped == [] and world.grants.withdrawn == []
    assert plan.to_dict()["blocked"] is None and [left.step for left in done.left] == ["image", "grant", "tokens"]


def test_no_such_plugin_is_missing_and_removes_nothing(world):
    world.install("widgets")
    with pytest.raises(Refusal) as refused:
        world.removal.remove("gadgets")
    assert (refused.value.kind, refused.value.code) == ("missing", "no_such_plugin")
    with pytest.raises(Refusal):
        world.removal.plan("gadgets")
    assert world.store.names() == ("widgets",) and world.sentinel.reloads == 0


def test_the_dry_run_names_exactly_what_the_removal_then_does(world):
    world.install("widgets", GOOGLE)
    world.install("gadgets", image=OTHER_IMAGE)
    world.skill("widgets", "triage")
    world.rooms.live["widgets"] = [Room("0000000000000001", False)]

    plan = world.removal.plan("widgets").to_dict()
    goes = kinds(plan["goes"])

    assert goes == [("room", "0000000000000001"), ("files", "widgets"), ("skill", "triage"), ("image", KEY[:12]), ("grant", "google")]
    assert plan["blocked"] is None
    assert [line["kind"] for line in plan["stays"]][:1] == ["audit"], "what the owner built on it stays, and the page says so first"
    # Nothing was done by asking.
    assert world.rooms.stopped == [] and world.store.read("widgets") is not None and world.grants.withdrawn == []

    world.removal.remove("widgets")
    assert world.rooms.stopped == ["0000000000000001"] and world.rooms.dropped == [KEY] and world.grants.withdrawn == ["google"]
    assert world.registered() == [] and "widgets" not in world.store.names()


def test_the_owners_folders_stay_and_the_dry_run_names_each(world):
    world.install("widgets")
    plan = world.removal.plan("widgets").to_dict()
    folders = [line for line in plan["stays"] if line["kind"] == "folder"]
    assert [line["name"] for line in folders] == ["/Users/example/documents"]
    assert folders[0]["says"] == "Your files in /Users/example/documents, untouched."


def test_a_grant_hostd_could_not_be_asked_about_is_left_alone_and_said_not_withdrawn_behind_the_pages_back(world):
    """The page was told its sign-in stays, so the removal does not withdraw it because hostd answers by then."""
    world.install("widgets", GOOGLE)

    class Silent(Grants):
        def plan(self, name):
            raise Unavailable("the credential boundary is not answering")

    world.grants = Silent()
    world.removal = Removal(store=world.store, rooms=world.rooms, skills=world.skills, sentinel=world.sentinel, grants=world.grants, vault=world.vault)

    plan = world.removal.plan("widgets").to_dict()
    done = world.removal.remove("widgets")

    assert [line["kind"] for line in plan["stays"] if line["kind"] == "grant"] == ["grant"]
    assert world.grants.withdrawn == [] and [(left.step, "not answering" in left.says) for left in done.left] == [("grant", True)]


def test_a_removal_that_stopped_after_the_settings_went_is_finished_by_asking_again(world):
    """The plugin store failed part-way: `settings.json` is gone and the directory is not."""
    world.install("widgets", GOOGLE)
    (world.store.root / "widgets" / "settings.json").unlink()

    plan = world.removal.plan("widgets").to_dict()
    done = world.removal.remove("widgets")

    assert [line["kind"] for line in plan["goes"]] == ["files", "image", "grant"]
    assert "widgets" not in world.store.names() and world.rooms.dropped == [KEY] and world.grants.withdrawn == ["google"] and done.left == ()


def test_a_skills_registry_that_will_not_forget_is_said(world):
    world.install("widgets")
    world.skill("widgets", "triage")

    def unreadable():
        raise OSError("the registry is on a disk that went away")

    world.skills._connect = unreadable
    done = world.removal.remove("widgets")

    assert "widgets" not in world.store.names() and [left.step for left in done.left] == ["skills"]


def test_what_goes_and_what_stays_are_said_in_the_owners_words_never_the_engineers(world):
    """The sheet prints these lines as they are."""
    world.install("widgets")
    plan = world.removal.plan("widgets").to_dict()
    (files,) = [line for line in plan["goes"] if line["kind"] == "files"]
    assert files["says"] == "Its tool settings, and what you allowed it."
    said = " ".join(line["says"] for line in plan["goes"] + plan["stays"]).lower()
    assert not any(word in said for word in ("accepted spec", "old lane", "audit log", "spec"))
    assert [line["says"] for line in plan["stays"] if line["kind"] in ("audit", "chats")] == [
        "Its calls stay in Activity.", "Chats that used it stay, and say it is gone."]


def test_a_room_that_will_not_stop_after_others_did_says_which_were_stopped_and_that_the_plugin_stays(world):
    world.install("widgets")
    world.rooms.live["widgets"] = [Room("0000000000000001", False), Room("0000000000000002", False)]
    world.rooms.fail_on = "0000000000000002"

    with pytest.raises(Refusal) as refused:
        world.removal.remove("widgets")

    says = str(refused.value)
    assert (refused.value.kind, refused.value.code) == ("unavailable", "rooms_unreachable")
    assert "0000000000000001" in says and "nothing was removed" not in says, "the room that was stopped went unsaid"
    assert world.rooms.stopped == ["0000000000000001"] and world.store.read("widgets") is not None


def test_two_plugins_sharing_a_consent_removed_at_once_withdraw_the_grant_exactly_once(world):
    """Each removal reads the other as a user of the grant, so if both read before either deletes."""
    world.install("widgets", GOOGLE)
    world.install("gadgets", GOOGLE, image=OTHER_IMAGE)
    meet, first, of = threading.Barrier(2), set(), world.rooms.of

    def of_after_meeting(plugin: str):
        if plugin not in first:
            first.add(plugin)
            try:
                meet.wait(timeout=0.5)
            except threading.BrokenBarrierError:
                pass
        return of(plugin)

    world.rooms.of = of_after_meeting
    with ThreadPoolExecutor(2) as pool:
        for done in [pool.submit(world.removal.remove, name) for name in ("widgets", "gadgets")]:
            assert done.result().left == ()

    assert world.store.names() == () and world.grants.withdrawn == ["google"], "the grant was left behind or withdrawn twice"


def test_a_plugin_installed_while_the_removal_runs_keeps_the_image_it_shares(world):
    world.install("widgets")
    world.sentinel.meanwhile = lambda: world.install("gadgets")          # the same image digest, after the page was told it would go

    done = world.removal.remove("widgets")

    assert world.rooms.dropped == [] and world.store.read("gadgets") is not None
    assert [(left.step, "gadgets" in left.says) for left in done.left] == [("image", True)]


TOKEN = {"name": "widgets-token", "kind": "token", "var": "WIDGETS_TOKEN"}


@attack("rt-57")
def test_a_removal_forgets_the_typed_tokens_kept_for_that_plugin_and_source_so_a_plugin_that_takes_its_name_is_never_lent_them(world):
    world.install("widgets", TOKEN)
    world.vault.keeps[("widgets", "checked:widgets")] = {"widgets-token"}

    plan = world.removal.plan("widgets").to_dict()
    done = world.removal.remove("widgets")

    (line,) = [line for line in plan["goes"] if line["kind"] == "token"]
    assert line["name"] == "widgets-token" and "forgotten from the vault" in line["says"] and "another source" in line["says"]
    assert world.vault.forgot == [("widgets", "checked:widgets", ("widgets-token",))] and done.left == ()
    assert world.vault.keeps[("widgets", "checked:widgets")] == set()


def test_a_removal_forgets_nothing_kept_for_another_source_or_another_plugin_and_says_nothing_of_it(world):
    world.install("widgets", TOKEN)
    world.vault.keeps[("widgets", "registry:ai.example/widgets")] = {"widgets-token"}
    world.vault.keeps[("gadgets", "checked:gadgets")] = {"widgets-token"}

    plan = world.removal.plan("widgets").to_dict()
    world.removal.remove("widgets")

    assert not [line for line in plan["goes"] if line["kind"] == "token"], "the plan names a token the removal does not forget"
    assert world.vault.keeps == {("widgets", "registry:ai.example/widgets"): {"widgets-token"}, ("gadgets", "checked:gadgets"): {"widgets-token"}}


def test_a_vault_that_cannot_be_asked_leaves_the_tokens_kept_for_the_plugin_alone_and_the_removal_says_so(world):
    world.install("widgets", TOKEN)
    world.vault.keeps[("widgets", "checked:widgets")] = {"widgets-token"}
    world.vault.down = True

    done = world.removal.remove("widgets")

    assert "widgets" not in world.store.names(), "the connector is removed whatever the vault says"
    (left,) = [item for item in done.left if item.step == "tokens"]
    assert "not forgotten" in left.says and "own source alone" in left.says and "forget them in the Vault" in left.says
    assert world.vault.keeps[("widgets", "checked:widgets")] == {"widgets-token"}


def test_a_plugin_with_no_typed_token_asks_the_vault_nothing(world):
    world.install("widgets")
    world.vault.down = True
    assert world.removal.remove("widgets").left == ()
    assert world.vault.forgot == []


def test_a_plugin_whose_spec_cannot_be_read_leaves_its_tokens_and_says_so(world):
    world.install("widgets", TOKEN)
    (world.store.root / "widgets" / "spec.json").write_text("{torn")
    done = world.removal.remove("widgets")
    assert "tokens" in [item.step for item in done.left] and world.vault.forgot == []


def test_the_console_reads_the_brokers_kept_answer_as_an_image_that_stayed():
    from core.plugins.adapters.rooms import ConsoleRooms
    from core.sandbox.rooms import RoomsError

    class Client:
        def __init__(self, reply=None, status=0) -> None:
            self.reply, self.status = reply, status

        def remove_image(self, key):
            if self.status:
                raise RoomsError(self.status, "no_such_image", "gone")
            return self.reply

    assert ConsoleRooms(Client({"removed": KEY})).drop_image(KEY) is True
    assert ConsoleRooms(Client({"kept": KEY})).drop_image(KEY) is False
    assert ConsoleRooms(Client(status=404)).drop_image(KEY) is True, "an image already gone is gone"

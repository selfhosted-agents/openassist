"""A plugin's On/Off switch (`core.plugins.app.switch.switch_off`, `switch_on`): Off writes every tool `off` and keeps where each stood, On puts them back."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.plugins.adapters import policystore
from core.plugins.app import postures, switch
from core.plugins.domain.settings import Posture, Settings
from core.plugins.domain.workload_spec import WorkloadSpec
from tests.plugins import widgets

ALLOWED, ASKED, OFF = Posture.ALLOW, Posture.ASK, Posture.OFF
#: What the sentinel reads of a settings file (`Settings.from_dict`, and the seals): the switch adds no key to it.
SENTINEL_KEYS = {"tools", "tier_override", "runtime", "files", "seals"}


class Lines:
    """The plugin's activity log, kept in a list."""

    def __init__(self) -> None:
        self.said: list[str] = []

    def record(self, plugin: str, says: str) -> None:
        self.said.append(says)

    def recent(self, plugin: str, limit: int) -> tuple:
        return ()


@pytest.fixture
def store(tmp_path):
    found = policystore.files(tmp_path / "policy")
    widgets.install(found)
    return found


@pytest.fixture
def lines():
    return Lines()


def at(store, name: str = "widgets") -> dict[str, Posture]:
    held = store.read(name)
    assert held is not None
    return dict(held.settings.tools)


def settings_body(store, name: str = "widgets") -> dict:
    return json.loads((store.root / name / "settings.json").read_text())["body"]


def test_off_writes_every_tool_off_and_names_the_ones_that_moved(store, lines):
    assert at(store) == {"get_me": ALLOWED, "create_issue": ASKED, "search_code": OFF}

    moved = switch.switch_off(store, lines, "widgets")

    assert moved == {"get_me": OFF, "create_issue": OFF}
    assert at(store) == {"get_me": OFF, "create_issue": OFF, "search_code": OFF}
    assert lines.said == ["You switched it off: 2 tools that were on are Off now."]


def test_the_settings_file_keeps_exactly_the_keys_the_sentinel_reads_and_the_copy_is_beside_the_store(store, lines):
    before = set(settings_body(store))
    switch.switch_off(store, lines, "widgets")

    assert set(settings_body(store)) == before == SENTINEL_KEYS
    assert sorted(p.name for p in (store.root / "widgets").iterdir()) == ["settings.json", "spec.json", "tools.json"]
    kept = store.root.parent / "switched-off" / "widgets.json"
    assert kept.is_file(), "the console's own copy, in the policy volume and outside what the sentinel reads as a connector"
    assert store.names() == ("widgets",), "the copy is not a connector"
    assert store.kept_postures("widgets") == {"get_me": ALLOWED, "create_issue": ASKED, "search_code": OFF}


def test_off_then_on_restores_each_tool_to_where_it_stood_an_allow_an_ask_and_an_off(store, lines):
    switch.switch_off(store, lines, "widgets")

    back = switch.switch_on(store, lines, "widgets")

    assert back == {"get_me": ALLOWED, "create_issue": ASKED}
    assert at(store) == {"get_me": ALLOWED, "create_issue": ASKED, "search_code": OFF}, "search_code was Off before and stays Off"
    assert store.kept_postures("widgets") is None, "the copy is spent once it is put back"
    assert lines.said[-1] == "You switched it on: 2 tools back where they stood."


def test_on_asks_the_password_for_what_it_puts_back_and_for_nothing_when_nothing_is_to_come_back(store, lines):
    assert switch.restored_by_on(store, "widgets") == {}, "a connector that is on has nothing to put back"
    switch.switch_off(store, lines, "widgets")

    assert switch.restored_by_on(store, "widgets") == {"get_me": ALLOWED, "create_issue": ASKED}
    assert at(store) == {"get_me": OFF, "create_issue": OFF, "search_code": OFF}, "asking what On would do writes nothing"


def test_off_twice_changes_nothing_the_second_time_and_the_copy_stays_the_first_ones(store, lines):
    switch.switch_off(store, lines, "widgets")
    held = store.read("widgets").rev

    assert switch.switch_off(store, lines, "widgets") == {}

    assert store.read("widgets").rev == held and len(lines.said) == 1
    assert store.kept_postures("widgets") == {"get_me": ALLOWED, "create_issue": ASKED, "search_code": OFF}


def test_on_for_a_plugin_that_is_on_moves_nothing_and_leaves_a_tool_the_owner_turned_off_off(store, lines):
    assert switch.switch_on(store, lines, "widgets") == {}
    assert at(store)["search_code"] is OFF and lines.said == []


def test_on_with_no_copy_puts_every_off_tool_back_at_ask_and_never_at_allow(store, lines):
    for tool in ("get_me", "create_issue"):
        postures.set_posture(store, lambda: {}, "widgets", tool, OFF, confirm=False, changes=lines)
    assert store.kept_postures("widgets") is None, "turned off by hand, not by the switch"

    back = switch.switch_on(store, lines, "widgets")

    assert back == {"get_me": ASKED, "create_issue": ASKED, "search_code": ASKED}
    assert lines.said[-1] == "You switched it on: 3 tools back on, at Ask."


def test_a_copy_that_is_torn_or_hand_edited_is_no_copy(store, lines):
    switch.switch_off(store, lines, "widgets")
    kept = store.root.parent / "switched-off" / "widgets.json"
    kept.write_text(kept.read_text().replace("allow", "ask"))        # off its hash
    assert store.kept_postures("widgets") is None

    assert switch.switch_on(store, lines, "widgets") == {"get_me": ASKED, "create_issue": ASKED, "search_code": ASKED}


def without(tool: str) -> tuple[WorkloadSpec, list[dict]]:
    """`widgets` as an update that dropped `tool` from its server writes it: no direction, pin or tool for it."""
    raw = widgets.spec_dict()
    keep = [name for name in raw["directions"] if name != tool]
    spec = {**raw, "tools": [name for name in raw["tools"] if name != tool], "directions": {name: raw["directions"][name] for name in keep},
            "card_requires": {}, "irreversible": [], "pins": {**raw["pins"], "tools": [p for p in raw["pins"]["tools"] if p["name"] != tool]}}
    return WorkloadSpec.from_dict(spec), [t for t in widgets.tools_of("1.0") if t["name"] != tool]


def test_a_tool_an_update_removed_is_dropped_and_the_rest_come_back(store, lines):
    switch.switch_off(store, lines, "widgets")
    spec, tools = without("create_issue")
    held = store.read("widgets")
    store.install(spec, tools, Settings.from_dict({**widgets.SETTINGS, "tools": {"get_me": "off", "search_code": "off"}}), rev=held.rev)
    assert set(at(store)) == {"get_me", "search_code"}

    assert switch.restored_by_on(store, "widgets") == {"get_me": ALLOWED}
    assert switch.switch_on(store, lines, "widgets") == {"get_me": ALLOWED}

    assert at(store) == {"get_me": ALLOWED, "search_code": OFF}
    assert store.kept_postures("widgets") is None


def test_an_allow_the_entry_no_longer_lets_be_one_comes_back_at_ask_and_a_tool_held_off_stays_off(store, lines):
    switch.switch_off(store, lines, "widgets")
    held = store.read("widgets")
    spec = WorkloadSpec.from_dict({**widgets.spec_dict(), "ask_only": ["get_me"], "off_only": ["create_issue"]})
    store.install(spec, widgets.tools_of("1.0"), Settings.from_dict({**widgets.SETTINGS, "tools": {"get_me": "off", "create_issue": "off", "search_code": "off"}}),
                  rev=held.rev)

    assert switch.switch_on(store, lines, "widgets") == {"get_me": ASKED}
    assert at(store) == {"get_me": ASKED, "create_issue": OFF, "search_code": OFF}


def test_a_tool_the_copy_never_knew_keeps_the_position_it_has(store, lines):
    """A tool an update added while the plugin was off starts where the update put it: the switch restores what it kept and no more."""
    switch.switch_off(store, lines, "widgets")
    store.keep_postures("widgets", {"get_me": ALLOWED})            # a copy that does not name create_issue or search_code

    assert switch.switch_on(store, lines, "widgets") == {"get_me": ALLOWED}
    assert at(store) == {"get_me": ALLOWED, "create_issue": OFF, "search_code": OFF}


def test_removing_the_plugin_takes_its_copy_with_it(store, lines):
    switch.switch_off(store, lines, "widgets")

    store.remove("widgets")

    assert store.kept_postures("widgets") is None
    assert not (store.root.parent / "switched-off" / "widgets.json").exists()


def test_off_that_cannot_keep_where_each_tool_stood_switches_nothing_off(store, lines, monkeypatch):
    def broken(name, held):
        raise OSError("read-only file system")

    monkeypatch.setattr(store, "keep_postures", broken)

    with pytest.raises(postures.Refusal) as refused:
        switch.switch_off(store, lines, "widgets")

    assert refused.value.code == "not_kept"
    assert at(store) == {"get_me": ALLOWED, "create_issue": ASKED, "search_code": OFF}


def test_a_plugin_that_is_not_installed_or_is_off_for_its_files_is_refused(store, lines, tmp_path):
    with pytest.raises(postures.Refusal) as missing:
        switch.switch_off(store, lines, "ghost")
    assert (missing.value.kind, missing.value.code) == ("missing", "no_such_plugin")

    Path(store.root / "widgets" / "settings.json").write_text("{torn")
    with pytest.raises(postures.Refusal) as torn:
        switch.switch_on(store, lines, "widgets")
    assert torn.value.code == "plugin_off"


class _Client:
    """The rooms broker's client with one answer: a stop or a Try now that raises, or says."""

    def __init__(self, error: Exception | None = None, lifted: bool = True) -> None:
        self.error, self.lifted, self.stopped, self.tried = error, lifted, [], []

    def stop(self, room: str) -> None:
        if self.error is not None:
            raise self.error
        self.stopped.append(room)

    def try_now(self, plugin: str) -> bool:
        if self.error is not None:
            raise self.error
        self.tried.append(plugin)
        return self.lifted


def test_the_console_stops_a_room_that_ended_on_its_own_and_says_when_the_broker_cannot_be_asked():
    from core.plugins.adapters.rooms import ConsoleRooms
    from core.plugins.ports import Unavailable
    from core.sandbox.rooms import RoomsError

    ConsoleRooms(_Client(RoomsError(404, "no_such_room", "gone"))).stop("a" * 16)       # a room gone between the list and the stop is stopped
    for error in (RoomsError(403, "caller_not_granted", "no"), OSError("refused")):
        with pytest.raises(Unavailable):
            ConsoleRooms(_Client(error)).stop("a" * 16)


def test_the_console_asks_the_broker_to_try_now_and_says_when_it_cannot():
    from core.plugins.adapters.rooms import ConsoleRooms
    from core.plugins.ports import Unavailable
    from core.sandbox.rooms import RoomsError

    client = _Client(lifted=False)
    assert ConsoleRooms(client).try_now("widgets") is False and client.tried == ["widgets"]
    for error in (RoomsError(403, "caller_not_granted", "no"), OSError("refused")):
        with pytest.raises(Unavailable):
            ConsoleRooms(_Client(error)).try_now("widgets")


def test_a_stack_names_a_broker_by_the_variable_the_client_reads(monkeypatch):
    from core.plugins.adapters.rooms import ConsoleRooms
    from core.sandbox.rooms import URL_ENV

    monkeypatch.delenv(URL_ENV, raising=False)
    assert ConsoleRooms(_Client()).configured() is False
    monkeypatch.setenv(URL_ENV, "http://rooms.test")
    assert ConsoleRooms(_Client()).configured() is True


def test_every_try_that_conflicts_leaves_no_copy_behind(store, lines, monkeypatch):
    """Nothing was switched off, so the copy made for it is not one to put back (a later update would hold a plugin the owner never switched Off)."""
    monkeypatch.setattr(switch, "_landed", lambda *args, **kwargs: False)

    with pytest.raises(postures.Refusal):
        switch.switch_off(store, lines, "widgets")

    assert store.kept_postures("widgets") is None and at(store) == {"get_me": ALLOWED, "create_issue": ASKED, "search_code": OFF}


def carried(**tools: Posture) -> Settings:
    return Settings.from_dict({**widgets.SETTINGS, "tools": {name: posture.value for name, posture in tools.items()}})


def test_an_update_of_a_plugin_that_is_not_switched_off_lands_what_it_carried(store, lines):
    now = store.read("widgets").settings
    arrived = carried(get_me=ALLOWED, create_issue=ASKED, search_code=OFF, list_all=ALLOWED)

    assert switch.held_off(store, "widgets", now, arrived) == (arrived, None)


def test_an_update_of_a_plugin_switched_off_lands_each_new_tool_off_and_keeps_its_start_for_on(store, lines):
    switch.switch_off(store, lines, "widgets")
    now = store.read("widgets").settings
    arrived = carried(get_me=OFF, create_issue=OFF, search_code=OFF, list_all=ALLOWED, delete_issue=ASKED)

    landed, copy = switch.held_off(store, "widgets", now, arrived)

    assert dict(landed.tools) == {"get_me": OFF, "create_issue": OFF, "search_code": OFF, "list_all": OFF, "delete_issue": OFF}
    assert copy == {"get_me": ALLOWED, "create_issue": ASKED, "search_code": OFF, "list_all": ALLOWED, "delete_issue": ASKED}


def test_an_update_of_a_plugin_switched_off_holds_a_tool_whose_direction_changed_and_drops_one_it_removed(store, lines):
    """A relabelled tool starts where a new one does (`growth.carried`), which would turn the owner's Off into an Ask; the copy says what On gives it."""
    switch.switch_off(store, lines, "widgets")
    now = store.read("widgets").settings
    arrived = carried(get_me=OFF, create_issue=ASKED)       # `search_code` is gone; `create_issue` is relabelled and would start at Ask

    landed, copy = switch.held_off(store, "widgets", now, arrived)

    assert dict(landed.tools) == {"get_me": OFF, "create_issue": OFF}
    assert copy == {"get_me": ALLOWED, "create_issue": ASKED}, "the removed tool is dropped from the copy"


def test_a_plugin_the_owner_turned_a_tool_back_on_in_by_hand_is_not_switched_off_for_an_update(store, lines):
    """The copy lingers, but the page reads On: the update's new tools start where they would for any plugin that is on."""
    switch.switch_off(store, lines, "widgets")
    postures.set_posture(store, lambda: {}, "widgets", "get_me", ASKED, confirm=False, changes=lines)
    now = store.read("widgets").settings
    arrived = carried(get_me=ASKED, create_issue=OFF, search_code=OFF, list_all=ALLOWED)

    assert switch.held_off(store, "widgets", now, arrived) == (arrived, None)

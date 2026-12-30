"""Whether a plugin's tool may be read on a clock (`core.plugins.adapters.reads.standing`)."""

from __future__ import annotations

import copy

import pytest

from core.plugins.adapters.reads import standing
from tests.plugins import widgets
from tests.plugins.store_room import world  # noqa: F401  (the fixture)

ASK = {**widgets.SETTINGS, "tools": {"get_me": "ask", "create_issue": "ask", "search_code": "off"}, "files": []}


@pytest.fixture
def widgets_in_store(world):  # noqa: F811
    world.install()
    return world


def stands(world, tool: str = "get_me"):  # noqa: F811
    return standing(world.store, "widgets", tool)


def test_a_read_at_allow_stands(widgets_in_store):
    assert stands(widgets_in_store).on


@pytest.mark.parametrize(("tool", "says"), [
    ("create_issue", "create_issue is not a read (can carry content out through its connector's host)"),
    ("search_code", "search_code is not one of the tools of widgets that you accepted"),
    ("delete_everything", "delete_everything is not one of the tools of widgets that you accepted"),
], ids=["a-send", "a-tool-the-spec-does-not-name", "a-tool-it-does-not-have"])
def test_a_tool_that_is_not_a_read_at_allow_is_off_and_says_why(widgets_in_store, tool, says):
    now = stands(widgets_in_store, tool)
    assert not now.on and says in now.says


def test_a_read_the_owner_turned_off_is_off_and_says_so(world):  # noqa: F811
    world.install(settings={**widgets.SETTINGS, "tools": {"get_me": "off", "create_issue": "ask", "search_code": "off"}, "files": []})
    now = stands(world)
    assert not now.on and "get_me is set to Off, and a watch rule only runs a read that is set to Allow" in now.says


def test_a_read_set_to_ask_is_off_because_nobody_is_there_to_tap(world):  # noqa: F811
    world.install(settings=ASK)
    now = stands(world)
    assert not now.on and "set to Ask" in now.says and "Set it to Allow on the widgets page" in now.says


def test_a_send_the_owner_set_to_allow_is_still_not_a_read(world):  # noqa: F811
    """The position is the owner's yes to the tool in a chat; a clock runs a read and nothing else, whatever the position."""
    world.install(settings={**widgets.SETTINGS, "tools": {"get_me": "allow", "create_issue": "allow", "search_code": "off"}, "files": []})
    now = stands(world, "create_issue")
    assert not now.on and "not a read" in now.says


def test_a_tool_the_spec_seals_as_a_send_or_a_write_is_not_a_read(world):  # noqa: F811
    world.install(directions={"get_me": "send", "create_issue": "write", "search_code": "read"})
    assert "can carry content out" in stands(world).says
    assert "changes something" in stands(world, "create_issue").says


def test_a_read_the_server_labels_destructive_is_off_though_sealed_as_a_read(world):  # noqa: F811
    """`postures.warning` makes the owner confirm an Allow on it; a clock cannot confirm anything."""
    spec, settings = world.write()
    tools = copy.deepcopy(widgets.TOOLS)
    tools[0]["annotations"] = {"readOnlyHint": True, "destructiveHint": True}
    world.store.install(spec, tools, settings, rev=world.store.read("widgets").rev)
    now = stands(world)
    assert not now.on and "labels get_me destructive" in now.says


def test_a_plugin_that_is_not_installed_or_not_whole_is_off(world):  # noqa: F811
    assert "not installed, or its files are not whole" in stands(world).says
    world.install()
    (world.root / "policy" / "plugins" / "widgets" / "settings.json").write_text("{torn", encoding="utf-8")
    assert not stands(world).on


def test_a_name_that_is_no_plugin_directory_is_off_and_reads_nothing_outside_the_store(world):  # noqa: F811
    world.install()
    for name in ("../widgets", "", "widgets/../widgets", "a" * 400):
        assert not standing(world.store, name, "get_me").on, name


def test_a_plugin_whose_spec_makes_no_room_is_off(world):  # noqa: F811
    world.install()
    spec = world.root / "policy" / "plugins" / "widgets" / "spec.json"
    spec.write_text(spec.read_text(encoding="utf-8").replace("Reads who you are", "Reads who you were"), encoding="utf-8")
    assert not stands(world).on


def test_standing_is_read_at_each_asking_and_not_kept_from_install(world):  # noqa: F811
    world.install()
    assert stands(world).on
    world.install(settings=ASK)
    assert not stands(world).on, "the owner took the read back"


def test_a_store_that_cannot_be_read_is_off_and_not_an_error():
    class Broken:
        def read(self, name):
            raise OSError("disk I/O error")

    now = standing(Broken(), "widgets", "get_me")  # type: ignore[arg-type]
    assert not now.on and "could not be read" in now.says

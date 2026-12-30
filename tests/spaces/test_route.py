"""The space-only install route (`docs/specs/spaces.md`): the card a checked space makes."""

from __future__ import annotations

import json

import pytest

from core.db import migrate as migrations
from core.plugins.domain import installcard
from core.plugins.ports import SpaceRefused, StoreError
from core.spaces.adapters import checked
from core.spaces.adapters.store import SqliteSpaces
from core.spaces.app.draft import RESERVED
from core.spaces.app.route import SpaceInstalls
from core.spaces.domain.manifest import parse, parse_entry
from core.spaces.ports import StoreError as SpacesStoreError
from tests.doubles import fresh_db
from tests.spaces.test_manifest import HOMELAB, MINIMAL


@pytest.fixture
def store(tmp_path):
    path = tmp_path / "openassist.db"
    fresh_db(path).close()
    return SqliteSpaces(lambda: migrations.connect(path))


class Plugins(list):
    """The names of the installed plugins."""


@pytest.fixture
def plugins():
    return Plugins()


@pytest.fixture
def listed():
    return {entry.name: entry for entry in (parse_entry({"name": "homelab", "space": HOMELAB}), parse_entry({"name": "notes", "space": MINIMAL}))}


@pytest.fixture
def route(listed, store, plugins):
    return SpaceInstalls(lambda: listed, store, lambda: plugins)


def test_the_names_are_the_checked_spaces(route):
    assert sorted(route.names()) == ["homelab", "notes"]


def test_the_card_is_the_plugin_cards_shape_at_a_fixed_low_tier_with_nothing_a_plugin_has(route):
    card = route.card("homelab")
    assert (card["name"], card["source"], card["publisher"], card["tier"]) == ("homelab", "checked:homelab", "checked", "low")
    assert card["tier_reason"] == "a space brings no host, secret, folder or code of its own, so nothing is scored"
    assert [card[k] for k in ("hosts", "services", "secrets", "files", "tools", "skills", "inferred")] == [[]] * 7
    assert card["image"] == {"kind": "none", "ref": ""} and len(card["spec_digest"]) == 64
    assert card["space"] == parse(HOMELAB).to_dict()


def test_the_cards_can_and_cant_are_a_template_over_the_manifests_fields(route):
    card = route.card("homelab")
    assert card["can"] == [
        "keep its notes in an area of memory of its own", "show 1 widget on its page",
        "check 1 read of your installed connectors on a schedule; only tools marked as reads and set to Allow run",
        "suggest 2 connectors; each asks you on its own card before it installs", "offer 1 quick question"]
    assert card["cant"] == ["install or change a connector", "call a connector tool other than one marked as a read and set to Allow",
                            "hold a password or key, or reach the internet on its own", "run code"]
    assert route.card("notes")["can"] == ["keep its notes in an area of memory of its own"]


def test_the_card_files_and_prints_as_a_plugin_card_does_naming_the_space(route):
    card = route.card("homelab")
    plain = installcard.text(card)
    assert plain.startswith("Install the space homelab? From the checked list, low tier") and "Tools, with where each starts" not in plain
    assert 'Space "Homelab", notes in the homelab memory area:' in plain
    assert "  block hosts (table) reads hosts: node, status, cpu, mem (also on Today)" in plain
    assert "  watch hosts: proxmox list_nodes {} every 15m" in plain and "  suggests checked:proxmox" in plain
    assert '  quick ask "Did every backup finish?"' in plain
    assert plain.endswith(f"[{card['spec_digest']}]") and installcard.noun(card) == "space"


def test_the_digest_is_over_the_manifest_so_another_manifest_is_another_card(route, listed):
    first = route.card("homelab")["spec_digest"]
    listed["homelab"] = parse_entry({"name": "homelab", "space": {**HOMELAB, "title": "Garage"}})
    assert route.card("homelab")["spec_digest"] != first


def test_a_name_that_is_not_a_checked_space_has_no_card(route):
    with pytest.raises(SpaceRefused, match="not a space of the checked list"):
        route.card("garage")


def test_keeping_writes_the_space_under_its_source_and_nothing_else(route, store):
    route.keep("homelab", route.card("homelab"))
    (kept,) = store.installed()
    assert kept.space == parse(HOMELAB) and kept.source == "checked:homelab"


def test_a_name_an_installed_space_holds_is_refused_at_the_card_and_at_the_keep(route, store):
    store.save(parse(HOMELAB), "checked:homelab")
    with pytest.raises(SpaceRefused, match="already installed"):
        route.card("homelab")
    with pytest.raises(SpaceRefused, match="already installed"):
        route.keep("homelab", {"name": "homelab"})
    assert len(store.installed()) == 1


@pytest.mark.parametrize("name", sorted(RESERVED))
def test_a_reserved_name_is_no_space_of_the_checked_list_at_the_card_or_the_keep(store, plugins, name):
    """`summary`, `new`, `templates` and `presets` are the addresses of routes and pages beside a space's own: a list entry under one would install a space no page opens."""
    named = {name: parse_entry({"name": name, "space": {**HOMELAB, "name": name}})}
    route = SpaceInstalls(lambda: named, store, lambda: plugins)
    with pytest.raises(SpaceRefused, match="name of a page"):
        route.card(name)
    with pytest.raises(SpaceRefused, match="name of a page"):
        route.keep(name, {"name": name})
    assert store.installed() == ()


def test_the_list_the_build_ships_names_no_reserved_space():
    assert not set(checked.load()) & RESERVED


def test_a_name_an_installed_plugin_holds_is_refused_even_when_it_came_after_the_card(route, store, plugins):
    shown = route.card("homelab")
    plugins.append("homelab")
    with pytest.raises(SpaceRefused, match="name of an installed connector"):
        route.keep("homelab", shown)
    assert store.installed() == ()


def test_a_card_the_list_no_longer_makes_is_not_kept(route, store, listed):
    shown = route.card("homelab")
    listed["homelab"] = parse_entry({"name": "homelab", "space": {**HOMELAB, "asks": ["Is the NAS up?"]}})
    with pytest.raises(SpaceRefused, match="checked list changed"):
        route.keep("homelab", shown)
    assert store.installed() == ()


@pytest.mark.parametrize("edit", [lambda c: c.update(tier="high"), lambda c: c["space"].update(title="Other"), lambda c: c["space"]["watch"][0].update(tool="delete_vm")],
                         ids=["tier", "title", "a-watch-rule"])
def test_a_card_edited_after_it_was_shown_is_not_the_card_and_keeps_nothing(route, store, edit):
    shown = json.loads(json.dumps(route.card("homelab")))
    edit(shown)
    with pytest.raises(SpaceRefused, match="checked list changed"):
        route.keep("homelab", shown)
    assert store.installed() == ()


def test_a_list_that_cannot_be_read_is_the_plugins_store_error_and_never_no_spaces(store, plugins):
    def broken():
        raise SpacesStoreError("the checked spaces could not be read (ValueError)")

    with pytest.raises(StoreError, match="could not be read"):
        SpaceInstalls(broken, store, lambda: plugins).names()


def test_an_installed_list_that_cannot_be_read_refuses_the_install_rather_than_assume_none(listed, plugins):
    class Broken:
        def installed(self):
            raise SpacesStoreError("the spaces could not be read (OperationalError)")

    with pytest.raises(SpaceRefused, match="could not be read"):
        SpaceInstalls(lambda: listed, Broken(), lambda: plugins).card("homelab")  # type: ignore[arg-type]


def test_the_card_has_the_plugin_cards_keys_and_the_space_beside_them(route, tmp_path):
    """`installcard.text`, the approvals card and the page read the plugin card's fields; a field added to `build` and not here breaks them for spaces only."""
    from tests.plugins.test_install_room import World

    plugin_card = World(tmp_path).run().card()
    assert set(route.card("homelab")) == set(plugin_card) - {"update"} | {"space"}


def test_a_space_is_plain_only_with_no_widget_no_plugin_and_no_clock():
    """Plain is made with no card, so it holds to showing, running and installing nothing: any widget at all takes the card."""
    from core.spaces.app.route import plain
    bare = parse({"name": "bare", "title": "Bare", "icon": "folder", "hue": "c1", "memory": {"area": "bare"}})
    assert plain(bare)
    with_block = parse({**bare.to_dict(), "blocks": [{"id": "chats", "feed": "chats", "kind": "list", "columns": ["title"], "title": "Recent chats", "today": False}]})
    assert not plain(with_block)
    assert not plain(parse({**bare.to_dict(), "plugins": ["checked:filesystem"]}))


def test_a_files_only_space_is_not_plain_so_its_files_grant_reaches_the_card():
    """`files` is a grant (`GRANTS`, a line of `can`) the file index acts on, so a space that sets only it is shown on the card first."""
    from core.spaces.app.route import plain
    bare = parse({"name": "bare", "title": "Bare", "icon": "folder", "hue": "c1", "memory": {"area": "bare"}})
    assert not plain(parse({**bare.to_dict(), "files": "filesystem"}))

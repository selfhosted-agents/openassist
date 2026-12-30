"""The checked list's spaces (`docs/specs/spaces.md`): an entry is a space the build vouches for, parsed closed."""

from __future__ import annotations

import copy
import json

import pytest

from core.plugins.adapters import checked as plugin_list
from core.spaces.adapters import checked
from core.spaces.domain.manifest import parse, parse_entry
from core.spaces.ports import StoreError
from tests.plugins.catalog import lay
from tests.spaces.test_manifest import HOMELAB, MINIMAL

ENTRY = {"name": "homelab", "space": HOMELAB}


def listing(tmp_path, spaces=None, plugins=None, **more):
    """A catalog directory: each plugin its own file, the spaces in `_spaces.json`, and each of `more` as a `_<name>.json` list."""
    directory = lay(tmp_path / "checked", *(plugins or []), spaces=spaces)
    for name, value in more.items():
        (directory / f"_{name}.json").write_text(json.dumps(value), encoding="utf-8")
    return directory


def test_an_entry_is_the_space_under_its_own_name():
    entry = parse_entry(ENTRY)
    assert entry.name == "homelab" and entry.space == parse(HOMELAB)


def test_an_entry_named_otherwise_than_its_space_is_refused_and_the_refusal_names_no_value():
    with pytest.raises(ValueError, match=r"entry\.name: is not the name of its space") as why:
        parse_entry({"name": "garage", "space": HOMELAB})
    assert "garage" not in str(why.value) and "homelab" not in str(why.value)


@pytest.mark.parametrize("raw", [{"name": "homelab"}, {"space": HOMELAB}, {**ENTRY, "tier": "low"}, {**ENTRY, "launch": []}, [], "homelab"],
                         ids=["no-space", "no-name", "tier", "launch", "list", "string"])
def test_an_entry_is_exactly_a_name_and_a_space(raw):
    with pytest.raises(ValueError):
        parse_entry(raw)


def test_a_space_inside_an_entry_is_parsed_as_closed_as_a_manifest_is():
    bad = copy.deepcopy(HOMELAB) | {"servers": {}}
    with pytest.raises(ValueError, match="unknown"):
        parse_entry({"name": "homelab", "space": bad})


def test_a_list_with_no_spaces_has_none_and_one_with_spaces_lists_them_by_name(tmp_path):
    assert checked.load(listing(tmp_path)) == {}
    found = checked.load(listing(tmp_path, [ENTRY, {"name": "notes", "space": MINIMAL}]))
    assert sorted(found) == ["homelab", "notes"] and found["notes"].space == parse(MINIMAL)


def test_the_plugins_reader_leaves_spaces_alone_and_still_refuses_any_other_key(tmp_path):
    assert plugin_list.load(listing(tmp_path, [ENTRY])) == {}
    with pytest.raises(plugin_list.StoreError, match="unknown"):
        plugin_list.load(listing(tmp_path, [ENTRY], extras=[]))


@pytest.mark.parametrize("spaces, why", [
    ([ENTRY, ENTRY], "each space is listed once"),
    ({"homelab": HOMELAB}, "spaces is a list"),
    ([{"name": "x", "space": HOMELAB}], "entry.name"),
])
def test_a_list_that_is_not_whole_is_a_store_error_and_never_an_empty_list(tmp_path, spaces, why):
    with pytest.raises(StoreError, match=why):
        checked.load(listing(tmp_path, spaces))


def test_a_name_a_plugin_of_the_list_also_holds_refuses_the_whole_list(tmp_path):
    with pytest.raises(StoreError, match="homelab is both a connector and a space"):
        checked.load(listing(tmp_path, [ENTRY], plugins=[{"name": "homelab"}]))


def test_a_file_that_is_missing_or_not_json_is_a_store_error_without_the_text_of_the_file(tmp_path):
    with pytest.raises(StoreError, match="FileNotFoundError"):
        checked.load(tmp_path / "none")
    directory = listing(tmp_path)
    (directory / "_spaces.json").write_text("{not json sk-ant-not-real", encoding="utf-8")
    with pytest.raises(StoreError) as why:
        checked.load(directory)
    assert "sk-ant" not in str(why.value)


def test_the_list_this_build_ships_reads_whole_and_names_no_plugin_twice():
    found = checked.load()
    assert set(found).isdisjoint(plugin_list.load())


@pytest.mark.parametrize("plugins", [[{"name": ["homelab"]}], [{"name": {"a": 1}}], [{"name": 7}], [{}], ["homelab"], {"homelab": 1}, "homelab"],
                         ids=["list-name", "dict-name", "number-name", "no-name", "string-row", "dict-plugins", "string-plugins"])
def test_plugins_that_are_not_named_rows_are_a_store_error_and_never_a_crash(tmp_path, plugins):
    with pytest.raises(StoreError, match="checked list"):
        checked.load(listing(tmp_path, [ENTRY], plugins=plugins))


def test_a_checked_entry_whose_watch_argument_hides_a_character_is_a_store_error_naming_no_value(tmp_path):
    rule = {**HOMELAB["watch"][0], "args": {"path": "/mnt/ok\u202edwssap"}}
    with pytest.raises(StoreError, match=r"watch\.args: a string holds a character that does not print") as refused:
        checked.load(listing(tmp_path, [{"name": "homelab", "space": {**HOMELAB, "watch": [rule]}}]))
    assert "\u202e" not in str(refused.value) and "dwssap" not in str(refused.value)

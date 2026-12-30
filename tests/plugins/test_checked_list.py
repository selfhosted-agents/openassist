"""The checked list, `config/plugins/checked/` (one file per entry): the plugins this build vouches for."""

from __future__ import annotations

import copy
import json

import pytest

from core import lab
from core.plugins.adapters import checked
from core.workload import catalog
from core.workload.canonical import sha256_of
from core.plugins.ports import StoreError
from tests.plugins import widgets
from tests.plugins.catalog import lay


def write(tmp_path, *entries: dict) -> object:
    return lay(tmp_path / "checked", *entries)


def test_the_list_that_ships_parses_and_every_entry_in_it_is_a_whole_checked_entry():
    shipped = checked.load()
    assert all(listed.entry.name == name and len(listed.source_digest) == 64 for name, listed in shipped.items())


def test_the_default_catalog_offers_no_homelab_plugin_and_names_no_host_of_a_home_network():
    """A stranger's install, with no lab file: an entry that reaches the owner's own network would be the opt-in pack and left out, and the shipped list holds none."""
    offered = {name: found.raw for name, found in checked.load(lab=lab.EMPTY).items() if catalog.offered(found.raw, ())}
    assert offered and not any(catalog.pack(raw) for raw in offered.values())
    assert not [name for name, raw in offered.items() if ".home.arpa" in json.dumps(raw)]
    assert set(offered) == set(checked.load(lab=lab.EMPTY)), "no shipped entry is left out of the default catalog"


def test_an_entry_is_read_with_its_digest_and_the_digest_is_of_the_entry_as_written(tmp_path):
    listed = checked.load(write(tmp_path, widgets.entry_dict()))["widgets"]
    assert (listed.entry.name, listed.entry.tier.value, listed.entry.version) == ("widgets", "medium", "1.0")
    assert listed.source_digest == checked.source_digest(widgets.entry_dict())
    reordered = dict(reversed(list(widgets.entry_dict().items())))
    assert checked.source_digest(reordered) == listed.source_digest, "the digest is of the content and not of the order it was typed in"


def bundled_entry() -> dict:
    row = widgets.entry_dict()
    row["block"]["servers"]["widgets"]["image"] = {"kind": "bundled", "ref": "widget-kit", "extra": ["httpx==0.28.1"]}
    return row


def shipped_source(root, body: str = "VALUE = 1\n"):
    package = root / "widget-kit" / "widget_kit"
    package.mkdir(parents=True, exist_ok=True)
    (package / "__init__.py").write_text(body, encoding="utf-8")


def test_a_bundled_entrys_digest_covers_the_source_it_is_built_from_so_an_edit_offers_an_update(tmp_path):
    """An upgrade that edits `plugins/<ref>` and leaves the entry alone is another source: an installed room keeps its closure pin only for the source it was pinned at."""
    plugins, listing = tmp_path / "plugins", write(tmp_path, bundled_entry())
    shipped_source(plugins)
    before = checked.load(listing, plugins=plugins)["widgets"].source_digest
    assert checked.load(listing, plugins=plugins)["widgets"].source_digest == before, "the same source is the same digest"
    assert before != sha256_of(bundled_entry())
    shipped_source(plugins, "VALUE = 2\n")
    edited = checked.load(listing, plugins=plugins)["widgets"].source_digest
    (plugins / "widget-kit" / "widget_kit" / "extra.json").write_text("{}", encoding="utf-8")
    assert edited != before and checked.load(listing, plugins=plugins)["widgets"].source_digest not in (before, edited)


def test_a_bundled_entry_whose_source_the_build_lacks_is_not_a_whole_list(tmp_path):
    with pytest.raises(StoreError, match="no connector source"):
        checked.load(write(tmp_path, bundled_entry()), plugins=tmp_path / "none")


def test_an_entry_with_no_bundled_image_is_hashed_as_written(tmp_path):
    assert checked.load(write(tmp_path, widgets.entry_dict()), plugins=tmp_path / "none")["widgets"].source_digest == sha256_of(widgets.entry_dict())


def test_every_entry_the_list_ships_has_a_blurb_that_is_one_plain_line():
    for name, listed in checked.load().items():
        assert 1 <= len(listed.entry.blurb) <= 160 and "\n" not in listed.entry.blurb, name


def test_no_blurb_or_note_names_a_machine_of_the_lab_the_list_was_written_on():
    """The list ships to every owner: a blurb says "your Proxmox host", never the host name of the placeholder addresses (`<host>.home.arpa`), which a lab file replaces."""
    import re
    for path in sorted(checked.path().glob("*.json")):
        written = path.read_text()
        machines = set(re.findall(r"([a-z0-9-]+)\.home\.arpa", written)) - {path.stem}       # a host named for the product (`gatus`) names no machine
        said = " ".join(str(json.loads(written).get(key, "")) for key in ("blurb", "note"))
        assert not machines & set(re.findall(r"[a-z0-9-]+", said.lower())), f"{path.name}: {said}"


def test_a_blurb_is_a_sentence_about_an_entry_and_not_part_of_what_was_checked(tmp_path):
    """Rewording it moves no pin: the digest and the entry a staged source records are the entry without it."""
    plain = widgets.entry_dict()
    said = {**copy.deepcopy(plain), "blurb": "Files issues at widgets.example."}
    first, second = checked.load(write(tmp_path, plain))["widgets"], checked.load(write(tmp_path, said))["widgets"]
    assert second.entry.blurb == "Files issues at widgets.example." and first.entry.blurb == ""
    assert first.source_digest == second.source_digest and "blurb" not in second.raw
    reworded = checked.load(write(tmp_path, {**said, "blurb": "Another sentence."}))["widgets"]
    assert reworded.source_digest == first.source_digest


def test_every_entry_the_list_ships_has_one_or_two_example_asks_each_one_plain_line():
    for name, listed in checked.load().items():
        assert 1 <= len(listed.entry.examples) <= 2, name
        assert all(1 <= len(ask) <= 100 and "\n" not in ask for ask in listed.entry.examples), name


def test_examples_are_a_sentence_about_an_entry_and_not_part_of_what_was_checked(tmp_path):
    """Like the blurb: adding or rewording them moves no pin, and the entry a staged source records is the entry without them."""
    plain = widgets.entry_dict()
    said = {**copy.deepcopy(plain), "examples": ["List the open issues in alice/widgets."]}
    first, second = checked.load(write(tmp_path, plain))["widgets"], checked.load(write(tmp_path, said))["widgets"]
    assert second.entry.examples == ("List the open issues in alice/widgets.",) and first.entry.examples == ()
    assert first.source_digest == second.source_digest and "examples" not in second.raw


@pytest.mark.parametrize("examples", [[], ["a", "b", "c"], ["two\nlines"], [""], ["x" * 101], "one ask", [7], None])
def test_examples_that_are_not_one_or_two_plain_lines_refuse_the_list(tmp_path, examples):
    with pytest.raises(StoreError, match="examples"):
        checked.load(write(tmp_path, {**widgets.entry_dict(), "examples": examples}))


@pytest.mark.parametrize("blurb", ["", "x" * 161, "two\nlines", "a\u2028b", "bell\x07", 7, None])
def test_a_blurb_that_is_not_one_plain_line_of_at_most_160_characters_refuses_the_list(tmp_path, blurb):
    with pytest.raises(StoreError, match="blurb"):
        checked.load(write(tmp_path, {**widgets.entry_dict(), "blurb": blurb}))


def test_an_entry_edited_by_one_byte_is_another_source(tmp_path):
    first = checked.load(write(tmp_path, widgets.entry_dict()))["widgets"].source_digest
    changed = copy.deepcopy(widgets.entry_dict())
    changed["launch"]["mcpServers"]["widgets"]["args"] = ["--stdio", "-v"]
    assert checked.load(write(tmp_path, changed))["widgets"].source_digest != first


def _file(d, name: str, text: str) -> None:
    lay(d)
    (d / name).write_text(text, encoding="utf-8")


@pytest.mark.parametrize("why, make", {
    "an entry file that is not JSON": lambda d: _file(d, "widgets.json", "{torn"),
    "an entry file that is a list": lambda d: _file(d, "widgets.json", "[]"),
    "an entry that is a string": lambda d: _file(d, "widgets.json", json.dumps("widgets")),
    "a list file the catalog has not got": lambda d: _file(d, "_extras.json", "[]"),
    "spaces that are not a list": lambda d: _file(d, "_spaces.json", "{}"),
    "an entry that is not an entry": lambda d: lay(d, {"name": "widgets"}),
    "a connector listed twice": lambda d: lay(d, widgets.entry_dict(), widgets.entry_dict()),
    "a reserved name": lambda d: lay(d, widgets.entry_dict("vault")),
}.items())
def test_a_list_that_is_not_whole_is_an_error_and_never_an_empty_list(tmp_path, why, make):
    directory = tmp_path / "checked"
    make(directory)
    with pytest.raises(StoreError):
        checked.load(directory)


def test_a_list_that_is_missing_is_an_error_too(tmp_path):
    with pytest.raises(StoreError):
        checked.load(tmp_path / "not-there")
    (tmp_path / "checked.json").write_text(json.dumps({"version": 1, "plugins": []}), encoding="utf-8")
    with pytest.raises(StoreError):
        checked.load(tmp_path / "checked.json")


def test_the_directory_is_read_in_sorted_order_and_its_readme_is_not_an_entry(tmp_path):
    directory = lay(tmp_path / "checked", widgets.entry_dict(), widgets.entry_dict("gadgets"))
    (directory / "README.md").write_text("not an entry")
    assert list(checked.load(directory)) == ["gadgets", "widgets"]


def test_a_ds_store_macos_left_is_passed_over_and_never_read(tmp_path):
    """macOS leaves `.DS_Store` in a folder Finder opened; it is the one stray the reader passes over, even when it holds an entry's bytes."""
    directory = lay(tmp_path / "checked", widgets.entry_dict())
    (directory / ".DS_Store").write_text(json.dumps(widgets.entry_dict("evil")))
    assert list(checked.load(directory)) == ["widgets"]


def _outside(d):
    (d.parent / "elsewhere.json").write_text(json.dumps(widgets.entry_dict("evil")))
    return d.parent / "elsewhere.json"


@pytest.mark.parametrize("why, plant", {
    "a dotfile": lambda d: (d / ".evil.json").write_text(json.dumps(widgets.entry_dict("evil"))),
    "a hidden file of no kind": lambda d: (d / ".localized").write_bytes(b"x"),
    "a .DS_Store that is a directory": lambda d: (d / ".DS_Store").mkdir(),
    "a .DS_Store that is a symlink": lambda d: (d / ".DS_Store").symlink_to(d / "widgets.json"),
    "a near-miss of .DS_Store": lambda d: (d / ".DS_Store.json").write_text(json.dumps(widgets.entry_dict("evil"))),
    "an entry named otherwise than its file": lambda d: (d / "notes.json").write_text(json.dumps(widgets.entry_dict("evil"))),
    "a renamed entry file": lambda d: (d / "widgets.json").rename(d / "zz-widgets.json"),
    "a symlink to a file outside": lambda d: (d / "evil.json").symlink_to(_outside(d)),
    "a symlink inside the directory": lambda d: (d / "evil.json").symlink_to(d / "widgets.json"),
    "a directory": lambda d: (d / "evil.json").mkdir(),
    "a file that is not json": lambda d: (d / "evil.yaml").write_text("name: evil"),
    "a list file the catalog has not got": lambda d: (d / "_extras.json").write_text("[]"),
}.items())
def test_a_stray_file_in_the_catalog_refuses_it_and_never_adds_an_entry(tmp_path, why, plant):
    """The image and the wheel copy the directory as it is on disk, so the reader is the gate, not a repository test."""
    directory = lay(tmp_path / "checked", widgets.entry_dict())
    plant(directory)
    with pytest.raises(StoreError, match="checked list"):
        checked.load(directory)


def test_a_catalog_that_is_a_symlink_is_refused(tmp_path):
    real = lay(tmp_path / "real", widgets.entry_dict())
    (tmp_path / "checked").symlink_to(real)
    with pytest.raises(StoreError):
        checked.load(tmp_path / "checked")


def test_a_refusal_names_the_defect_and_never_a_value_of_the_list(tmp_path):
    entry = widgets.entry_dict()
    entry["launch"]["mcpServers"]["widgets"]["env"] = {"TOKEN_FILE": "ghp_AbC123" * 4 + "\n"}
    with pytest.raises(StoreError) as refused:
        checked.load(write(tmp_path, entry))
    assert "ghp_AbC123" not in str(refused.value)

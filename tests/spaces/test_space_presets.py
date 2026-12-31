"""A first-run preset (`domain/presets.py`, `adapters/presets.py`, `app/presets.py`): parsed closed."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from core.settings import store as settings_mod
from core.spaces.adapters import presets as shipped_presets
from core.spaces.adapters import templates as shipped
from core.spaces.app import presets as presetting
from core.spaces.domain.manifest import parse
from core.spaces.domain.presets import parse_preset
from core.spaces.ports import Draft, Installed, StoreError

PRESET = {"id": "lab", "name": "Lab", "icon": "server", "blurb": "Servers.", "spaces": ["homelab", "documents"], "picks": ["checked:filesystem"], "order": 2}


def test_a_preset_parses_to_what_it_says():
    p = parse_preset(PRESET)
    assert (p.id, p.name, p.icon, p.spaces, p.picks, p.order) == ("lab", "Lab", "server", ("homelab", "documents"), ("checked:filesystem",), 2)


@pytest.mark.parametrize("path,value", [
    ("colour", "red"), ("id", "Lab"), ("icon", "../x"), ("blurb", "x" * 141), ("order", 0), ("order", 100), ("order", True), ("spaces", "homelab"),
    ("spaces", ["homelab", "homelab"]), ("spaces", ["a", "b", "c", "d", "e"]), ("picks", ["registry:io.github.grafana/mcp-grafana"]), ("picks", ["filesystem"]),
    ("picks", ["checked:a", "checked:a"]), ("spaces", ["Not A Name"])])
def test_a_preset_with_an_unknown_key_or_a_value_out_of_its_set_is_refused(path, value):
    raw = copy.deepcopy(PRESET)
    raw[path] = value
    with pytest.raises(ValueError):
        parse_preset(raw)


def test_a_refusal_names_the_field_and_never_the_value():
    raw = {**PRESET, "icon": "sk-live-1234567890!"}
    with pytest.raises(ValueError) as caught:
        parse_preset(raw)
    assert "preset.icon" in str(caught.value) and "sk-live" not in str(caught.value)


def test_the_four_shipped_presets_load_in_the_prototypes_order_and_name_templates_there_are():
    made = shipped_presets.load(shipped.load())
    assert list(made) == ["documents", "work", "personal", "custom"]
    assert made["custom"].spaces == () and made["custom"].picks == ()
    assert made["work"].spaces == ("work", "documents")


def test_personal_ticks_nothing_for_the_owner_and_the_connector_it_would_have_ticked_says_what_it_needs():
    """Personal's widgets wait on a Google account the owner may not have: setup does not pre-tick it, and the row says what it needs when they do."""
    made = shipped_presets.load(shipped.load())
    assert made["personal"].picks == ()
    google = json.loads((Path(__file__).parents[2] / "config" / "plugins" / "checked" / "google-workspace.json").read_text())
    assert "Needs a Google account" in google["blurb"] and "workspace-mcp" not in google["blurb"]


def test_the_settings_choices_are_the_shipped_ids_and_nothing_else():
    ids = tuple(shipped_presets.load(shipped.load()))
    assert settings_mod.registry()["setup.preset"].choices == ("", *ids)


def test_a_preset_that_names_a_template_there_is_not_is_a_store_error_naming_the_file(tmp_path):
    (tmp_path / "lab.json").write_text(json.dumps({**PRESET, "spaces": ["nowhere"]}))
    with pytest.raises(StoreError, match="lab.json.*names a space template there is not"):
        shipped_presets.load(shipped.load(), tmp_path)


def test_a_file_not_named_as_its_id_is_or_not_json_is_a_store_error(tmp_path):
    (tmp_path / "other.json").write_text(json.dumps(PRESET))
    with pytest.raises(StoreError, match="other.json is not named as its id is"):
        shipped_presets.load(shipped.load(), tmp_path)
    (tmp_path / "other.json").unlink()
    (tmp_path / "lab.json").write_text("{")
    with pytest.raises(StoreError, match="lab.json is not whole"):
        shipped_presets.load(shipped.load(), tmp_path)


class _Presets:
    def all(self):
        return shipped_presets.load(shipped.load())


class _Templates:
    def all(self):
        return shipped.load()


class _Store:
    def __init__(self, *held):
        self.held = held

    def installed(self):
        return tuple(Installed(parse({**shipped.load()[t].space.to_dict(), "template": shipped.load()[t].name}), f"checked:{t}", 1) for t in self.held)


class _Drafts:
    def __init__(self):
        self.rows: dict[str, Draft] = {}

    def live(self, since_ms):
        return tuple(d for d in self.rows.values() if d.at_ms >= since_ms)

    def keep(self, draft):
        self.rows[draft.name] = draft

    def drop(self, name):
        self.rows.pop(name, None)

    def purge(self, before_ms):
        self.rows = {k: d for k, d in self.rows.items() if d.at_ms >= before_ms}


def test_the_listing_names_each_presets_spaces_by_the_title_a_new_one_has_and_marks_the_ones_held():
    rows = {r["id"]: r for r in presetting.listing(_Presets(), _Templates(), _Store("documents"))}
    assert [s["title"] for s in rows["work"]["spaces"]] == ["Work", "My Mac"]
    assert rows["work"]["layout"] == "Today + Work, My Mac"
    assert [(s["template"], s["held"]) for s in rows["work"]["spaces"]] == [("work", False), ("documents", True)]
    assert rows["custom"]["layout"] == "Today, nothing connected" and rows["custom"]["spaces"] == []


def test_choosing_asks_for_each_space_not_held_and_not_asked_for_and_installs_nothing():
    drafts = _Drafts()
    todo = presetting.choose("work", _Presets(), _Templates(), drafts, _Store("documents"), (), {}, 1_000, 0)
    assert [(t["template"], t["name"], t["source"]) for t in todo] == [("work", "work", "checked:work")]
    assert sorted(drafts.rows) == ["work"]


def test_choosing_the_same_preset_again_reuses_the_drafts_and_asks_for_nothing_new():
    drafts = _Drafts()
    first = presetting.choose("work", _Presets(), _Templates(), drafts, _Store(), (), {}, 1_000, 0)
    again = presetting.choose("work", _Presets(), _Templates(), drafts, _Store(), (), {}, 2_000, 0)
    assert again == first and sorted(drafts.rows) == ["my-mac", "work"]


def test_choosing_the_empty_preset_asks_for_nothing_and_an_unknown_one_is_refused():
    drafts = _Drafts()
    assert presetting.choose("custom", _Presets(), _Templates(), drafts, _Store(), (), {}, 1, 0) == [] and drafts.rows == {}
    with pytest.raises(ValueError, match="not one of the presets there are"):
        presetting.choose("nope", _Presets(), _Templates(), drafts, _Store(), (), {}, 1, 0)

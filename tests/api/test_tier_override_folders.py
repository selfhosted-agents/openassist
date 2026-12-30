"""A high tier's folders are read-only."""

from __future__ import annotations

import dataclasses

import pytest

from core.plugins.adapters import changes as changes_mod
from core.plugins.adapters import policystore
from core.plugins.domain.workload_spec import Tier
from core.plugins.ports import ConflictError, StoreError
from tests.api.test_plugin_files import save, settings_bytes, stored
from tests.api.test_tier_override import lose_the_first_race
from tests.api.test_plugin_files_high_tier import api_at
from tests.plugins.store_room import world  # noqa: F401  (the fixture)

PUT = "/api/v1/plugins/widgets/settings"
DATA = {"path": "/data", "host_dir": "/srv/docs"}


def says(api) -> list[str]:
    return [change["says"] for change in api.get("/api/v1/plugins/widgets").json()["changes"]]


def modes(world) -> list[str]:  # noqa: F811
    return [f.mode.value if f.mode else "" for f in stored(world).settings.files]


@pytest.fixture
def high(world, monkeypatch):  # noqa: F811
    return api_at(world, monkeypatch, "high")


def test_the_plugin_page_cannot_widen_a_high_tiers_folder_and_the_override_that_lifts_it_is_the_owners_alone(high, world):  # noqa: F811
    assert save(high, {**DATA, "mode": "rw"}).status_code == 400 and says(high) == []
    assert high.put(PUT, json={"tier_override": "medium"}).status_code == 200
    assert save(high, {**DATA, "mode": "rw"}).status_code == 200
    assert modes(world) == ["rw"] and {f["path"]: f["mode"] for f in high.get("/api/v1/plugins/widgets").json()["files"]}["/data"] == "rw"


def test_lowering_a_high_tier_widens_no_folder_by_itself_and_a_widening_under_the_override_is_named_in_the_activity(high, world):  # noqa: F811
    save(high, DATA)
    assert modes(world) == ["ro"]
    high.put(PUT, json={"tier_override": "medium"})
    assert modes(world) == ["ro"], "the folder stays read-only until the owner gives it more"
    assert "gave" not in " ".join(says(high))
    save(high, {**DATA, "mode": "rw"})
    widened, lowered = says(high)
    assert "/data" in widened and "read-write" in widened and "high" in widened and "medium" in widened and "Privacy and asking › Advanced" in widened
    assert "lowered" in lowered


def test_a_folder_made_read_write_on_a_plugin_computed_medium_is_no_override_and_is_not_logged(world, monkeypatch):  # noqa: F811
    medium = api_at(world, monkeypatch, "medium")
    assert save(medium, {**DATA, "mode": "rw"}).status_code == 200 and says(medium) == []


def test_taking_the_override_back_writes_the_folders_read_only_in_the_same_rename_and_the_plugin_stays_on(high, world):  # noqa: F811
    high.put(PUT, json={"tier_override": "medium"})
    save(high, {**DATA, "mode": "rw"})
    assert modes(world) == ["rw"]
    assert high.put(PUT, json={"tier_override": None}).status_code == 200
    assert modes(world) == ["ro"] and world.store.read("widgets") is not None, "read-only, and not a connector that is off"
    assert high.get("/api/v1/plugins/widgets").json()["state"] == "installed"
    assert "now read-only" in says(high)[0]


def test_raising_a_tier_to_high_writes_a_read_write_folder_read_only_and_says_so(world, monkeypatch):  # noqa: F811
    medium = api_at(world, monkeypatch, "medium")
    save(medium, {**DATA, "mode": "rw"})
    assert modes(world) == ["rw"]
    assert medium.put(PUT, json={"tier_override": "high"}).status_code == 200
    assert modes(world) == ["ro"] and world.store.read("widgets") is not None
    (line,) = says(medium)
    assert "raised" in line and "now read-only" in line
    assert save(medium, {**DATA, "mode": "rw"}).status_code == 400, "the tier in force is high, whatever it was computed at"


def test_a_folder_with_no_mode_on_a_plugin_the_owner_raised_to_high_is_saved_read_only(world, monkeypatch):  # noqa: F811
    low = api_at(world, monkeypatch, "low")
    low.put(PUT, json={"tier_override": "high"})
    assert save(low, DATA).status_code == 200 and modes(world) == ["ro"]


def test_a_widening_whose_line_cannot_be_kept_is_not_written(high, world, monkeypatch):  # noqa: F811
    high.put(PUT, json={"tier_override": "medium"})
    before = settings_bytes(world)

    def broken(self, plugin, says):
        raise StoreError("database is locked")

    monkeypatch.setattr(changes_mod.PluginChanges, "record", broken)
    reply = save(high, {**DATA, "mode": "rw"})
    assert reply.status_code == 409 and reply.json()["error"] == "activity_unwritten"
    assert settings_bytes(world) == before and modes(world) == []


def test_a_widening_whose_rename_fails_after_its_line_says_it_was_not_saved(high, world, monkeypatch):  # noqa: F811
    high.put(PUT, json={"tier_override": "medium"})

    def gone(self, name, settings, *, rev):
        raise LookupError(name)

    monkeypatch.setattr(policystore.PolicyStore, "flip", gone)
    assert save(high, {**DATA, "mode": "rw"}).status_code == 409
    unsaved, widened, _ = says(high)
    assert "not saved" in unsaved and "read-write" in widened


def test_a_widening_that_keeps_losing_the_race_says_it_was_not_saved(high, world, monkeypatch):  # noqa: F811
    high.put(PUT, json={"tier_override": "medium"})

    def raced(self, name, settings, *, rev):
        raise ConflictError("moved")

    monkeypatch.setattr(policystore.PolicyStore, "flip", raced)
    assert save(high, {**DATA, "mode": "rw"}).json()["error"] == "conflict"
    assert ["not saved" in line for line in says(high)[:2]] == [True, False] and "read-write" in says(high)[1]


def test_a_retry_after_a_racing_override_names_the_widening_the_first_try_did_not_see(high, world, monkeypatch):  # noqa: F811
    lose_the_first_race(monkeypatch, lambda settings: dataclasses.replace(settings, tier_override=Tier.MEDIUM))
    assert save(high, {**DATA, "mode": "rw"}).status_code == 200
    assert modes(world) == ["rw"]
    (widened,) = says(high)
    assert "read-write" in widened and "high" in widened and "medium" in widened, "the folder landed read-write, so its line exists"

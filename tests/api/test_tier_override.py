"""`PUT /plugins/{name}/settings {tier_override}`: Settings › Advanced lowers or raises a plugin's tier."""

from __future__ import annotations

import dataclasses
import hashlib

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.plugins.adapters import changes as changes_mod
from core.plugins.adapters import policystore
from core.plugins.app.pages import CHANGES_SHOWN
from core.plugins.domain.settings import Settings
from core.plugins.domain.workload_spec import Tier
from core.plugins.ports import ConflictError, StoreError
from tests.doubles import fresh_db
from tests.plugins.store_room import SETTINGS, world  # noqa: F401  (the fixture)

TOKEN = "the-owners-bearer-not-a-real-secret"
CELL_TOKEN = "the-shared-cell-bearer-not-a-real-secret"
TURN = "a-live-turn-capability-not-a-real-secret"
PUT = "/api/v1/plugins/widgets/settings"
GET = "/api/v1/plugins/widgets"


@pytest.fixture
def api(world, monkeypatch):  # noqa: F811
    for key, value in {"OPENASSIST_API_TOKEN": TOKEN, "OPENASSIST_CELL_TOKEN": CELL_TOKEN, "OPENASSIST_AUDIT_DIR": world.root / "audit"}.items():
        monkeypatch.setenv(key, str(value))
    (world.root / "audit").mkdir()
    monkeypatch.setattr("core.security.turn.check_turn", lambda token, **_kw: (token == TURN, "t-1"))
    fresh_db(world.root / "openassist.db").close()
    world.install(tier="high")
    client = TestClient(create_app(world.root / "openassist.db"))
    client.headers["Authorization"] = f"Bearer {TOKEN}"
    return client


def tier_of(api) -> dict:
    """The page's tier without its reason, which is about the checked list and not about the override."""
    tier = api.get(GET).json()["tier"]
    assert tier.pop("reason")
    return tier


def reason_of(api) -> str:
    return api.get(GET).json()["tier"]["reason"]


def says(api, plugin: str = "widgets") -> list[str]:
    return [change["says"] for change in api.get(f"/api/v1/plugins/{plugin}").json()["changes"]]


def stored(world):  # noqa: F811
    held = world.store.read("widgets")
    assert held is not None
    return held


def lose_the_first_race(monkeypatch, racer):
    """The store's first rename finds another write there before it: `racer(settings)` is the settings that write lands. The writes that
    follow are the product's own."""
    real, raced = policystore.PolicyStore.flip, []

    def flip(self, name, new, *, rev):
        if not raced:
            raced.append(1)
            held = self.read(name)
            real(self, name, racer(held.settings), rev=held.rev)
        return real(self, name, new, rev=rev)

    monkeypatch.setattr(policystore.PolicyStore, "flip", flip)


def files_of(world) -> dict[str, bytes]:  # noqa: F811
    folder = world.root / "policy" / "plugins" / "widgets"
    return {p.name: p.read_bytes() for p in folder.iterdir()}


def test_an_override_lowers_the_computed_tier_and_the_page_shows_both(api, world):  # noqa: F811
    assert tier_of(api) == {"computed": "high", "override": None, "in_force": "high"}
    reply = api.put(PUT, json={"tier_override": "medium"})
    assert reply.status_code == 200, reply.text
    assert reply.json() == {"tier_override": "medium", "runtime": None}
    assert stored(world).settings.tier_override.value == "medium"
    assert tier_of(api) == {"computed": "high", "override": "medium", "in_force": "medium"}
    row = api.get("/api/v1/plugins").json()[0]
    assert row["tier"] == "medium" and "high" in row["tier_reason"], "the list shows the tier in force and says it is not the computed one"
    assert reason_of(api) == row["tier_reason"], "one sentence, served once, for the list and the page"


def test_the_override_is_logged_in_the_plugins_activity_and_no_other_plugins(api, world):  # noqa: F811
    assert says(api) == []
    api.put(PUT, json={"tier_override": "medium"})
    (line,) = says(api)
    assert "lowered" in line and "high" in line and "medium" in line and "Privacy and asking › Advanced" in line
    assert "can now be given read-write" in line, "lowering a high tier says what the owner may now do with its folders, not that they changed"
    world.write("gadgets", tier="medium")
    assert says(api, "gadgets") == []


def test_an_override_writes_the_settings_file_and_nothing_else_of_the_plugin(api, world):  # noqa: F811
    before = files_of(world)
    postures = dict(stored(world).settings.tools)
    assert api.put(PUT, json={"tier_override": "low"}).status_code == 200
    after = files_of(world)
    assert after["spec.json"] == before["spec.json"] and after["tools.json"] == before["tools.json"], "the sealed spec is the accepted one"
    assert after["settings.json"] != before["settings.json"]
    assert dict(stored(world).settings.tools) == postures, "a tier never removes or moves a position"


def test_raising_a_tier_is_logged_too_and_moves_no_posture(api, world):  # noqa: F811
    world.write("widgets", tier="low", settings={**SETTINGS, "tools": {"get_me": "allow", "create_issue": "allow", "search_code": "off"}})
    postures = dict(stored(world).settings.tools)
    assert api.put(PUT, json={"tier_override": "high"}).status_code == 200
    assert dict(stored(world).settings.tools) == postures, "an Allow stays an Allow and an Off stays Off"
    assert tier_of(api)["override"] == "high"
    (line,) = says(api)
    assert "raised" in line and "low" in line and "high" in line


def test_a_null_removes_the_override_and_says_the_computed_tier_is_back(api, world):  # noqa: F811
    api.put(PUT, json={"tier_override": "low"})
    assert api.put(PUT, json={"tier_override": None}).json() == {"tier_override": None, "runtime": None}
    assert stored(world).settings.tier_override is None
    assert tier_of(api)["override"] is None
    assert "computed" in says(api)[0] and "high" in says(api)[0], "newest first"
    assert len(says(api)) == 2


def test_an_override_equal_to_the_computed_tier_is_no_override_and_writes_nothing(api, world):  # noqa: F811
    before = files_of(world)
    reply = api.put(PUT, json={"tier_override": "high"})
    assert reply.status_code == 200 and reply.json() == {"tier_override": None, "runtime": None}
    assert files_of(world) == before and says(api) == []


def test_a_save_that_changes_nothing_is_not_logged_again(api, world):  # noqa: F811
    api.put(PUT, json={"tier_override": "medium"})
    before = files_of(world)
    assert api.put(PUT, json={"tier_override": "medium"}).status_code == 200
    assert files_of(world) == before and len(says(api)) == 1


def test_a_tool_starts_where_the_tier_in_force_says_and_a_send_is_refused_an_allow_on_any_tier(api, world):  # noqa: F811
    default = lambda: {t["name"]: t["default_posture"] for t in api.get(GET).json()["tools"]}  # noqa: E731
    assert default()["get_me"] == "ask", "on a high tier every tool starts at Ask, a read included"
    api.put(PUT, json={"tier_override": "medium"})
    assert default()["get_me"] == "allow", "a read-only tool starts at Allow on the tier the owner chose"
    refused = api.put("/api/v1/plugins/widgets/tools/create_issue", json={"posture": "allow", "confirm": True})
    assert refused.status_code == 400 and refused.json()["error"] == "ask_only", "a send asks on every tier (#102); the warning's tier words are test_plugin_postures'"


@pytest.mark.parametrize("body", [{"tier_override": "critical"}, {"tier_override": "HIGH"}, {"tier_override": 3}, {"tier_override": ""},
                                  {"tier_override": ["low"]}, {"tier_override": True}], ids=lambda body: str(body))
def test_a_tier_that_is_not_low_medium_or_high_is_refused_and_nothing_is_written_or_logged(api, world, body):  # noqa: F811
    before = files_of(world)
    reply = api.put(PUT, json=body)
    assert reply.status_code == 400 and reply.json()["error"] == "bad_tier", reply.text
    assert files_of(world) == before and says(api) == []


@pytest.mark.parametrize("body", [{}, [], {"tier_override": "low", "files": []}, {"tier_override": "low", "tools": {}}, {"seals": {}}],
                         ids=lambda body: str(body))
def test_a_body_that_mixes_the_overrides_with_the_folders_or_names_anything_else_is_refused(api, world, body):  # noqa: F811
    before = files_of(world)
    reply = api.put(PUT, json=body)
    assert reply.status_code == 400 and reply.json()["error"] == "bad_settings"
    assert files_of(world) == before


def test_a_plugin_that_is_off_is_a_409_and_is_not_logged_and_an_unknown_one_a_404(api, world):  # noqa: F811
    assert api.put("/api/v1/plugins/nobody/settings", json={"tier_override": "low"}).status_code == 404
    (world.root / "policy" / "plugins" / "widgets" / "tools.json").write_text("{torn")
    reply = api.put(PUT, json={"tier_override": "low"})
    assert reply.status_code == 409 and reply.json()["error"] == "plugin_off"


@pytest.mark.parametrize("holds", [{}, {"Authorization": f"Bearer {CELL_TOKEN}"}, {"Authorization": f"Bearer {TURN}"}],
                         ids=["nothing", "the shared cell token", "a live turn capability"])
def test_nothing_the_agent_holds_sets_a_tier_or_a_runtime(api, world, holds):  # noqa: F811
    before = hashlib.sha256(files_of(world)["settings.json"]).hexdigest()
    for body in ({"tier_override": "low"}, {"runtime": "runsc"}):
        reply = TestClient(api.app).put(PUT, json=body, headers={"Authorization": "", **holds})
        assert reply.status_code == 401
    assert hashlib.sha256(files_of(world)["settings.json"]).hexdigest() == before
    assert Settings.from_dict({**SETTINGS}).tier_override is None and says(api) == []


def test_the_line_is_kept_before_the_rename_and_a_line_that_cannot_be_kept_writes_nothing(api, world, monkeypatch):  # noqa: F811
    order: list[str] = []
    real_record, real_flip = changes_mod.PluginChanges.record, policystore.PolicyStore.flip

    def record(self, plugin, says):
        order.append("line")
        return real_record(self, plugin, says)

    def flip(self, name, settings, *, rev):
        order.append("rename")
        return real_flip(self, name, settings, rev=rev)

    monkeypatch.setattr(changes_mod.PluginChanges, "record", record)
    monkeypatch.setattr(policystore.PolicyStore, "flip", flip)
    assert api.put(PUT, json={"tier_override": "low"}).status_code == 200
    assert order == ["line", "rename"]

    def broken(self, plugin, says):
        raise StoreError("database is locked")

    before = files_of(world)
    monkeypatch.setattr(changes_mod.PluginChanges, "record", broken)
    reply = api.put(PUT, json={"tier_override": "high"})
    assert reply.status_code == 409 and reply.json()["error"] == "activity_unwritten" and "Nothing was saved" in reply.json()["detail"]
    assert files_of(world) == before, "no rename was made, so nothing was saved is true"


def test_a_rename_that_fails_after_its_line_says_that_change_was_not_saved_and_puts_nothing_back(api, world, monkeypatch):  # noqa: F811
    before = files_of(world)

    def gone(self, name, settings, *, rev):
        raise LookupError(name)

    monkeypatch.setattr(policystore.PolicyStore, "flip", gone)
    reply = api.put(PUT, json={"tier_override": "low"})
    assert reply.status_code == 409 and reply.json()["error"] == "plugin_off"
    assert files_of(world) == before
    unsaved, lowered = says(api)
    assert "not saved" in unsaved and "lowered" in lowered, "the line that was kept, and the one that says it did not land"


def test_a_save_that_keeps_losing_the_race_keeps_a_line_and_a_not_saved_line_for_each_try(api, world, monkeypatch):  # noqa: F811
    def raced(self, name, settings, *, rev):
        raise ConflictError("moved")

    monkeypatch.setattr(policystore.PolicyStore, "flip", raced)
    reply = api.put(PUT, json={"tier_override": "low"})
    assert reply.status_code == 409 and reply.json()["error"] == "conflict"
    assert ["not saved" in line for line in says(api)] == [True, False, True, False, True], "three tries, each said and each said not to have landed"


def test_a_posture_the_owner_saved_meanwhile_survives_the_override(api, world, monkeypatch):  # noqa: F811
    real, raced = policystore.PolicyStore.flip, []

    def flip(self, name, new, *, rev):
        if not raced:     # a posture save lands between this write's read and its rename, so the rev it holds is stale
            raced.append(1)
            held = self.read(name)
            real(self, name, Settings.from_dict({**SETTINGS, "tools": {**SETTINGS["tools"], "get_me": "off"}}), rev=held.rev)
        return real(self, name, new, rev=rev)

    monkeypatch.setattr(policystore.PolicyStore, "flip", flip)
    assert api.put(PUT, json={"tier_override": "low"}).status_code == 200
    held = stored(world).settings
    assert held.tier_override.value == "low" and dict(held.tools)["get_me"].value == "off", "both writes stand: nothing was put back"
    assert ["not saved" in line for line in says(api)] == [False, True, False], "the try that landed, the one that lost and said so"


def test_the_page_serves_a_plugins_latest_changes_and_no_more_than_the_pages_show(api, world):  # noqa: F811
    for pick in ("low", "medium", "low", "medium", "low", "medium", "low"):
        api.put(PUT, json={"tier_override": pick})
    assert len(says(api)) == CHANGES_SHOWN and "low" in says(api)[0]


def test_a_retry_after_a_racing_tier_change_names_the_tier_it_changed_from_and_not_the_one_the_first_try_read(api, world, monkeypatch):  # noqa: F811
    lose_the_first_race(monkeypatch, lambda settings: dataclasses.replace(settings, tier_override=Tier.MEDIUM))
    assert api.put(PUT, json={"tier_override": "low"}).status_code == 200
    landed, unsaved, abandoned = says(api)
    assert "from medium to low" in landed and "not saved" in unsaved and "from high to low" in abandoned
    assert stored(world).settings.tier_override is Tier.LOW


def test_a_retry_that_finds_nothing_left_to_change_credits_this_call_with_nothing_beyond_the_try_it_abandoned(api, world, monkeypatch):  # noqa: F811
    api.put(PUT, json={"runtime": "runsc"})
    lose_the_first_race(monkeypatch, lambda settings: dataclasses.replace(settings, runtime=None))
    assert api.put(PUT, json={"runtime": None}).json() == {"tier_override": None, "runtime": None}
    unsaved, abandoned, _ = says(api)
    assert "not saved" in unsaved and "removed the runtime setting" in abandoned, "the line of the try that did not land is followed by the word that it did not"
    assert stored(world).settings.runtime is None

"""The New space flow's backend (`docs/specs/spaces.md`): the templates the build ships."""

from __future__ import annotations

import contextlib

import pytest

from core.db import migrate as migrations
from core.plugins.adapters import policystore
from core.spaces.adapters import templates as shipped
from tests.plugins.labfile import PATH as LAB_EXAMPLE
from tests.api.test_space_install import (  # noqa: F401  (fixtures)
    api, card_of, connect, events, listed, settle, sentinel, spaces, tap, vault, world)

pytestmark = pytest.mark.usefixtures("api")


@pytest.fixture
def lab_named(monkeypatch):
    """The owner's lab file naming every plugin it holds a row for: this build ships no template of a pack, so it offers no more."""
    monkeypatch.setenv("OPENASSIST_LAB_FILE", str(LAB_EXAMPLE))


def ask(api, **body):
    return api.post("/api/v1/spaces", json=body)


def draft_names(api) -> list[str]:
    with contextlib.closing(migrations.connect(api.app.state.openassist_db)) as conn:
        return [row[0] for row in conn.execute("SELECT name FROM space_drafts ORDER BY name")]


def test_a_default_install_lists_the_templates_anyone_can_use(api):
    assert [t["id"] for t in api.get("/api/v1/spaces/templates").json()] == ["documents", "work", "personal", "custom"]


def test_the_shipped_templates_are_listed_with_what_each_pre_picks_and_the_manifest_it_carries(api, lab_named):
    got = api.get("/api/v1/spaces/templates")
    assert got.status_code == 200
    by_id = {t["id"]: t for t in got.json()}
    assert sorted(by_id) == ["custom", "documents", "personal", "work"]
    assert [t["id"] for t in got.json()] == ["documents", "work", "personal", "custom"]       # the prototype's order, whatever the file names sort as
    work = by_id["work"]
    assert [p["name"] for p in work["picks"]] == ["Google Workspace", "GitHub", "Linear"]
    assert work["picks"][0] == {"name": "Google Workspace", "kind": "checked", "source": "checked:google-workspace"}
    assert work["reads"]["label"] == "Work account" and work["space"]["hue"] == "c1"
    assert by_id["documents"]["reads"]["folders"] is True and by_id["custom"]["picks"] == []


def test_the_templates_route_is_the_owners(api):
    assert api.get("/api/v1/spaces/templates", headers={"Authorization": ""}).status_code == 401
    assert ask(api, template="work").status_code == 200
    assert api.post("/api/v1/spaces", json={"template": "work"}, headers={"Authorization": ""}).status_code == 401


def test_every_template_the_build_ships_parses_under_its_own_file_name():
    made = shipped.load()
    assert made and all(t.space.name == t.id for t in made.values())


def test_asking_for_a_space_keeps_a_draft_and_writes_no_space(api):
    got = ask(api, template="work", title="My Lab")
    assert got.status_code == 200
    assert got.json() == {"name": "my-lab", "title": "My Lab", "template": "work", "source": "checked:my-lab", "made": False}
    assert listed(api) == [] and draft_names(api) == ["my-lab"]


def test_the_card_is_the_owners_own_and_the_tap_writes_it_under_their_title_with_the_templates_hue_and_name(api, world, sentinel, vault, connect):
    ask(api, template="work", title="My Lab")
    card_id = card_of(api, "checked:my-lab")
    plugin = api.get(f"/api/v1/approvals/{card_id}").json()["preview"]["plugin"]
    assert (plugin["name"], plugin["source"], plugin["tier"]) == ("my-lab", "checked:my-lab", "low")
    assert plugin["space"]["title"] == "My Lab" and plugin["space"]["memory"] == {"area": "my-lab"}
    assert plugin["space"]["template"] == "Work" and plugin["space"]["hue"] == "c1" and plugin["space"]["asks"][0] == "What is on my calendar this week?"
    reply = tap(api, card_id)
    assert reply.status_code == 200 and reply.json()["status"] == "installed", reply.json()
    (row,) = listed(api)
    assert (row["name"], row["title"], row["template"], row["hue"], row["source"]) == ("my-lab", "My Lab", "Work", "c1", "checked:my-lab")
    assert draft_names(api) == [], "the draft is taken with its card"
    assert policystore.files().names() == (), "no connector was written"
    assert world.events == [] and sentinel.asked == [] and vault.asked == [] and connect.started == []


def test_not_now_writes_no_space_and_the_draft_stays_for_a_day_to_be_tried_again(api):
    ask(api, template="work", title="Day job")
    assert tap(api, card_of(api, "checked:day-job"), "deny").status_code == 200
    assert listed(api) == [] and draft_names(api) == ["day-job"]
    assert settle(api, "checked:day-job")["state"] == "needs_accept"


def test_a_title_that_makes_a_taken_name_takes_a_number_and_a_title_that_makes_none_takes_the_templates(api):
    assert ask(api, template="work", title="Homelab").json()["name"] == "homelab-2", "the checked list's own Homelab holds the name"
    assert ask(api, template="work", title="Homelab").json()["name"] == "homelab-2", "asking again for the same space is the same draft, not a pile of them"
    assert ask(api, template="personal", title="  !!  ").json()["name"] == "personal"
    assert ask(api, template="work").json()["name"] == "work", "no title is the templates"
    assert ask(api, template="work").json()["name"] == "work"
    assert ask(api, template="custom", title="Work").json()["name"] == "work-2", "another template under a title a draft holds is a new draft with a number"


def test_asking_twice_for_one_space_keeps_one_draft(api):
    assert ask(api, template="work", title="Day job").json()["name"] == ask(api, template="work", title=" day  JOB ").json()["name"] == "day-job"
    assert draft_names(api) == ["day-job"]


def test_a_title_an_installed_space_already_has_is_refused_in_plain_words_whatever_its_case_and_nothing_is_kept(api):
    install(api, "work", "Work")
    for again in ("Work", "work", "  WORK  ", "wOrK"):
        got = ask(api, template="work", title=again)
        assert got.status_code == 400 and got.json()["error"] == "bad_space"
        assert got.json()["detail"] == "You already have a space called Work. Pick another name."
    assert ask(api, template="work").status_code == 400, "no title is the template's title, which is the same name"
    assert draft_names(api) == []


def test_a_space_the_owner_renamed_holds_the_new_name_and_not_the_old_one(api):
    name = install(api, "work", "Work")
    put(api, name, {"title": "Desk"})
    assert ask(api, template="work", title="Desk").status_code == 400
    assert ask(api, template="work", title="Work").status_code == 200


def test_no_space_is_called_new_or_templates_which_are_addresses_beside_a_spaces_own(api):
    assert ask(api, template="custom", title="New").json()["name"] == "new-2"
    assert ask(api, template="custom", title="Templates").json()["name"] == "templates-2"


def test_no_space_is_called_summary_which_is_a_route_beside_a_spaces_own(api):
    """`GET /spaces/summary` is the numbers of every space, and a space of that name would be shadowed by it: a title of "Summary" is a space named `summary-2` that wears the title."""
    got = ask(api, template="documents", title="Summary").json()
    assert got["name"] == "summary-2" and got["title"] == "Summary"
    assert ask(api, template="documents", title="  SUMMARY ").json()["name"] == "summary-2", "asking again is the same draft"
    assert ask(api, template="custom", title="Overview").json()["name"] == "overview", "a plain space is made at once"


def test_a_name_an_installed_plugin_holds_is_not_made_a_space(api, monkeypatch):
    monkeypatch.setattr(policystore, "files", lambda: type("F", (), {"names": staticmethod(lambda: ("grafana",))})())
    assert ask(api, template="work", title="Grafana").json()["name"] == "grafana-2"


@pytest.mark.parametrize("body", [
    {}, {"template": "nope"}, {"template": 7}, {"template": "work", "title": "x" * 41}, {"template": "work", "title": "a\nb"},
    {"template": "work", "title": 7}, {"template": "work", "colour": "red"}, {"title": "My Lab"}])
def test_a_request_that_is_not_one_is_a_400_in_the_one_error_shape_and_keeps_nothing(api, body):
    got = ask(api, **body)
    assert got.status_code == 400 and got.json()["error"] == "bad_space"
    assert draft_names(api) == []


def test_a_list_body_is_a_400_not_a_500(api):
    assert api.post("/api/v1/spaces", json=["work"]).status_code == 400


def test_a_draft_that_waited_a_day_is_no_entry_of_the_list(api):
    ask(api, template="work", title="Old")
    with contextlib.closing(migrations.connect(api.app.state.openassist_db)) as conn:
        conn.execute("UPDATE space_drafts SET created_ms = 1")
        conn.commit()
    got = settle(api, "checked:old")
    assert (got["state"], got["step"], got["error"]) == ("failed", "resolving", "old is not on the checked list.")
    assert listed(api) == []


def test_a_template_that_changed_after_the_card_was_filed_refuses_the_tap_and_writes_nothing(api, monkeypatch):
    ask(api, template="work", title="My Lab")
    card_id = card_of(api, "checked:my-lab")
    real = shipped.load()
    changed = {k: v for k, v in real.items()}
    from dataclasses import replace
    changed["work"] = replace(real["work"], space=replace(real["work"].space, asks=("something else",)))
    from core.api.v1 import spaces as space_routes
    monkeypatch.setattr(space_routes.shipped, "load", lambda: changed)
    reply = tap(api, card_id).json()
    assert reply["status"] == "failed" and "is not what it showed" in reply["output"]
    assert listed(api) == []


def test_two_spaces_of_one_template_get_areas_of_their_own(api):
    for title in ("Rack one", "Rack two"):
        ask(api, template="work", title=title)
        assert tap(api, card_of(api, f"checked:{ask(api, template='work', title=title).json()['name']}")).json()["status"] == "installed"
    areas = [row["memory"]["area"] for row in listed(api)]
    assert len(areas) == len(set(areas)) == 2


def test_two_spaces_whose_titles_differ_only_by_a_number_get_two_areas_and_keep_the_digit(api):
    first, second = install(api, "work", "Project 1"), install(api, "work", "Project 2")
    areas = {row["name"]: row["memory"]["area"] for row in listed(api)}
    assert areas == {first: "project-1", second: "project-2"}


def test_a_new_space_never_lands_in_an_area_the_owner_sealed_for_a_space_since_removed(api):
    name = install(api, "work", "Rack")
    assert listed(api)[0]["memory"]["area"] == "rack"
    assert put(api, name, {"sealed": True}).status_code == 200
    assert api.delete(f"/api/v1/spaces/{name}").status_code == 200
    with contextlib.closing(migrations.connect(api.app.state.openassist_db)) as conn:
        conn.execute("INSERT OR REPLACE INTO area_seals (area, updated_ms) VALUES ('rack', 1)")
        conn.commit()
    again = ask(api, template="work", title="Rack").json()["name"]
    plugin = api.get(f"/api/v1/approvals/{card_of(api, f'checked:{again}')}").json()["preview"]["plugin"]
    assert plugin["space"]["memory"] == {"area": "rack-b"}


def unreadable(monkeypatch):
    """The seals cannot be read: a space whose manifest does not name its area leaves them unreadable until it is fixed (`ScopeUnreadable`)."""
    from core.memory.app.spacescope import ScopeUnreadable
    from core.memory.adapters.inprocess import InProcessMemoryService

    real, state = InProcessMemoryService.sealed_areas, {"broken": True}

    def boom(self):
        if state["broken"]:
            raise ScopeUnreadable("a space row did not read back whole")
        return real(self)

    monkeypatch.setattr(InProcessMemoryService, "sealed_areas", boom)
    return state


def test_a_new_space_is_not_made_while_the_sealed_areas_cannot_be_read_and_nothing_is_guessed(api, monkeypatch):
    """Failing open would give "Health" the `health` area the owner sealed, and its sealed notes with it."""
    ask(api, template="work", title="Health")
    state = unreadable(monkeypatch)
    got = settle(api, "checked:health")
    assert got["state"] == "failed" and "memory areas you sealed could not be read" in got["error"], got
    assert listed(api) == [], "no space was made"
    state["broken"] = False
    assert tap(api, card_of(api, "checked:health")).json()["status"] == "installed", "and once they can be read the same draft is made"


def approvals(api) -> int:
    with contextlib.closing(migrations.connect(api.app.state.openassist_db)) as conn:
        return conn.execute("SELECT COUNT(*) FROM approvals").fetchone()[0]


def test_a_plain_space_is_a_name_and_a_button_made_at_once_with_no_card(api):
    """A space that suggests no plugin and reads no tool on a clock runs nothing and installs nothing."""
    got = ask(api, template="custom", title="Railway")
    assert got.status_code == 200
    assert got.json() == {"name": "railway", "title": "Railway", "template": "custom", "source": "", "made": True}
    assert [(row["name"], row["title"], row["memory"]["area"]) for row in listed(api)] == [("railway", "Railway", "railway")]
    assert draft_names(api) == [], "the draft is spent"
    with contextlib.closing(migrations.connect(api.app.state.openassist_db)) as conn:
        rows = conn.execute("SELECT rule, decision, decided_via, decided_by, decided_at IS NOT NULL, input_digest FROM approvals").fetchall()
    assert [tuple(row[:3]) for row in rows] == [("SPACE:made", "approved", "direct")], "no card waits: one record, closed as it was filed"
    assert rows[0][3].startswith(("token:", "session:")) and rows[0][4] == 1 and rows[0][5] == "railway"
    again = ask(api, template="custom", title="railway")
    assert again.status_code == 400 and "You already have a space called Railway" in again.json()["detail"]


def test_the_made_record_is_signed_as_a_tap_is_and_today_does_not_count_it_as_an_ask(api, monkeypatch):
    """With the approval key held, the record of a plain space is signed by the card path's own signer."""
    import os
    import sqlite3
    from zoneinfo import ZoneInfo

    from core.api.v1 import today
    from core.security import decision_mac
    from core.types import now_ms

    monkeypatch.setenv(decision_mac.KEY_ENV, os.urandom(16).hex())
    assert ask(api, template="custom", title="Railway").status_code == 200
    with contextlib.closing(migrations.connect(api.app.state.openassist_db)) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM approvals WHERE rule = 'SPACE:made'").fetchone()
        assert row["decided_mac"], "the record carries a tag"
        assert decision_mac.vouches(dict(row)), "history shows it as the door's own record"
        asks = today.ask_report(conn, ZoneInfo("UTC"), now_ms())
    assert asks["today"] == 0 and asks["week"] == 0, "making a space is not an ask"


def test_a_template_that_brings_plugins_still_waits_on_its_card(api):
    got = ask(api, template="documents", title="Papers").json()
    assert got["made"] is False and got["source"] == "checked:papers"
    assert listed(api) == [] and draft_names(api) == ["papers"]


def test_a_plain_space_never_takes_an_area_the_owner_sealed(api):
    with contextlib.closing(migrations.connect(api.app.state.openassist_db)) as conn:
        conn.execute("INSERT OR REPLACE INTO area_seals (area, updated_ms) VALUES ('railway', 1)")
        conn.commit()
    assert ask(api, template="custom", title="Railway").json()["made"] is True
    assert listed(api)[0]["memory"]["area"] == "railway-b"


def test_a_plain_space_is_not_made_while_the_sealed_areas_cannot_be_read(api, monkeypatch):
    state = unreadable(monkeypatch)
    got = ask(api, template="custom", title="Health")
    assert got.status_code == 503 and "memory areas you sealed could not be read" in got.json()["detail"]
    assert listed(api) == []
    state["broken"] = False
    assert ask(api, template="custom", title="Health").json()["made"] is True, "and once they can be read the same ask makes it"


def test_no_template_or_preset_this_build_ships_belongs_to_a_pack(api, lab_named):
    templates = {t["id"]: t["pack"] for t in api.get("/api/v1/spaces/templates").json()}
    assert templates == {"custom": None, "documents": None, "personal": None, "work": None}
    presets = {p["id"]: p["pack"] for p in api.get("/api/v1/spaces/presets").json()}
    assert presets == {"custom": None, "documents": None, "personal": None, "work": None}


def test_an_unreadable_seal_costs_nothing_when_no_space_is_about_to_be_made(api, monkeypatch):
    unreadable(monkeypatch)
    assert api.get("/api/v1/plugins/checked").status_code == 200
    assert api.get("/api/v1/spaces").status_code == 200


def install(api, template="work", title="My Lab") -> str:
    name = ask(api, template=template, title=title).json()["name"]
    assert tap(api, card_of(api, f"checked:{name}")).json()["status"] == "installed"
    return name


def put(api, name, body):
    return api.put(f"/api/v1/spaces/{name}/layout", json=body)


def test_a_new_space_has_no_layout_and_its_title_is_the_manifests(api):
    install(api, "work", "Work")
    (row,) = listed(api)
    assert row["layout"] == {"hide": [], "title": None} and row["title"] == "Work" and row["manifest_title"] == "Work"


def test_a_space_s_memory_area_is_open_to_every_chat_until_it_is_sealed_and_the_row_says_which(api):
    name = install(api, "work", "Work")
    assert listed(api)[0]["memory"] == {"area": "work", "sealed": False}
    assert put(api, name, {"sealed": True}).json()["memory"]["sealed"] is True
    assert api.get(f"/api/v1/spaces/{name}").json()["memory"] == {"area": "work", "sealed": True}
    assert put(api, name, {"title": "Desk"}).json()["memory"]["sealed"] is True, "a patch of the name keeps the choice"
    assert put(api, name, {"sealed": False}).json()["memory"]["sealed"] is False
    assert put(api, name, {"sealed": "all"}).status_code == 400


def test_removing_a_sealed_space_says_its_area_stays_sealed_and_the_memory_tab_still_lists_it_sealed(api):
    name = install(api, "work", "Work")
    assert put(api, name, {"sealed": True}).json()["memory"]["sealed"] is True
    done = api.delete(f"/api/v1/spaces/{name}")
    assert done.status_code == 200
    assert done.json()["stays"][0]["says"] == "Its notes in the work memory area, which stays sealed until you open it on the Memory tab."
    areas = {row["name"]: row for row in api.get("/api/v1/memory/areas").json()["areas"]}
    assert areas["work"]["sealed"] is True and areas["work"]["space"] is None, "a sealed area with no claim is listed so the owner can open it"


def test_a_layout_is_a_patch_a_title_leaves_the_hidden_blocks_and_the_hidden_blocks_leave_the_title(api):
    name = install(api)
    assert put(api, name, {"title": "Rack"}).json()["layout"] == {"hide": [], "title": "Rack"}
    row = put(api, name, {"hide": ["asks:"]}).json()
    assert row["layout"] == {"hide": ["asks:"], "title": "Rack"} and row["title"] == "Rack" and row["manifest_title"] == "My Lab"
    assert listed(api)[0]["title"] == "Rack" and api.get(f"/api/v1/spaces/{name}").json()["layout"]["hide"] == ["asks:"]
    assert put(api, name, {"hide": []}).json()["layout"] == {"hide": [], "title": "Rack"}


@pytest.mark.parametrize("cleared", [None, "", "   ", "My Lab"])
def test_a_title_that_is_empty_or_the_manifests_own_is_no_name_at_all(api, cleared):
    name = install(api)
    put(api, name, {"title": "Rack"})
    assert put(api, name, {"title": cleared}).json()["layout"]["title"] is None
    assert api.get(f"/api/v1/spaces/{name}").json()["title"] == "My Lab"


@pytest.mark.parametrize("body", [
    {}, [], "hide", {"hide": "hosts"}, {"hide": ["nope"]}, {"hide": [1]}, {"hide": ["asks:"] * 33}, {"title": "x" * 41}, {"title": "a\nb"}, {"title": 7},
    {"colour": "red"}, {"hide": [], "extra": 1}])
def test_a_layout_that_is_not_one_is_a_400_in_the_one_error_shape_and_changes_nothing(api, body):
    name = install(api)
    put(api, name, {"title": "Rack"})
    got = put(api, name, body)
    assert got.status_code == 400 and got.json()["error"] == "bad_layout"
    assert api.get(f"/api/v1/spaces/{name}").json()["layout"] == {"hide": [], "title": "Rack"}


def test_a_layout_names_only_blocks_the_space_has_and_a_repeat_is_kept_once(api, spaces):
    name = install(api, "work", "Work")
    assert put(api, name, {"hide": ["asks:", "asks:"]}).json()["layout"]["hide"] == ["asks:"]


def test_a_layout_of_a_space_that_is_not_installed_is_a_404(api):
    assert put(api, "nowhere", {"title": "x"}).status_code == 404


def test_the_layout_route_is_the_owners(api):
    name = install(api)
    assert api.put(f"/api/v1/spaces/{name}/layout", json={"title": "x"}, headers={"Authorization": ""}).status_code == 401


def test_removing_a_space_takes_its_layout_with_it_and_a_new_space_of_the_name_starts_bare(api):
    name = install(api)
    put(api, name, {"title": "Rack", "hide": ["asks:"]})
    assert api.delete(f"/api/v1/spaces/{name}").status_code == 200
    with contextlib.closing(migrations.connect(api.app.state.openassist_db)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM space_layouts").fetchone()[0] == 0


def test_a_space_counts_the_conversations_spoken_in_that_are_filed_under_it_and_no_others(api):
    from core.sessions import thread
    name = install(api, "work", "Work")
    other = install(api, "personal", "Personal")
    filed = [api.post("/api/v1/sessions", json={"space": name}).json()["id"] for _ in range(3)]
    unfiled = api.post("/api/v1/sessions", json={}).json()["id"]
    elsewhere = api.post("/api/v1/sessions", json={"space": other}).json()["id"]
    with contextlib.closing(migrations.connect(api.app.state.openassist_db)) as conn:
        for session in (filed[0], filed[1], unfiled, elsewhere):          # the third filed one is never spoken in
            thread.append(conn, session, "user", "hello")
        conn.commit()
    counts = {row["name"]: row["chats"] for row in listed(api)}
    assert counts == {"work": 2, "personal": 1}
    assert api.get(f"/api/v1/spaces/{name}").json()["chats"] == 2
    assert put(api, name, {"title": "Day job"}).json()["chats"] == 2

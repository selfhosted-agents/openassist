"""`PUT /plugins/{name}/tools {direction, posture}`: the owner turns a whole direction of a plugin's tools Off."""

from __future__ import annotations

import ast
import copy
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.plugins.adapters import changes, policystore
from core.plugins.domain.block import Listed, parse_entry
from core.plugins.domain.settings import Settings
from core.plugins.domain.workload_spec import WorkloadSpec
from core.plugins.ports import ConflictError, StoreError
from core.settings import selfmanage
from tests.api.test_plugin_postures import CELL_TOKEN, SENDS, TURN, api, folder, postures, put, snapshot, world  # noqa: F401
from tests.plugins import widgets

REPO = Path(__file__).resolve().parents[2]
#: A plugin with four reads, two writes and two sends, on the medium tier: reads start at Allow, the rest at Ask.
EIGHT = {
    "tools": [{"name": n, "description": n, "inputSchema": {"type": "object"}, **({"annotations": {"readOnlyHint": True}} if n.startswith("r") else {})}
              for n in ("r1", "r2", "r3", "r4", "w1", "w2", "s1", "s2")],
    "directions": {"r1": "read", "r2": "read", "r3": "read", "r4": "read", "w1": "write", "w2": "write", "s1": "send", "s2": "send"},
    "settings": {"r1": "allow", "r2": "allow", "r3": "ask", "r4": "off", "w1": "ask", "w2": "allow", "s1": "ask", "s2": "off"},
}


def eight(world, tools=None, **change):
    pins = [{"name": t["name"], "sha256": f"{i:02x}" * 32} for i, t in enumerate(sorted(EIGHT["tools"], key=lambda t: t["name"]), start=1)]
    spec = {**widgets.spec_dict(), "tools": sorted(EIGHT["directions"]), "directions": EIGHT["directions"], "card_requires": {},
            "irreversible": [], "pins": {**widgets.spec_dict()["pins"], "tools": pins}, **change}
    store = policystore.files()
    held = store.read("widgets")
    store.install(WorkloadSpec.from_dict(spec), tools or EIGHT["tools"], Settings.from_dict({**widgets.SETTINGS, "tools": EIGHT["settings"]}),
                  rev=held.rev if held else None)


def group(api, direction, posture, plugin: str = "widgets"):
    return api.put(f"/api/v1/plugins/{plugin}/tools", json={"direction": direction, "posture": posture})


@pytest.fixture
def eights(api, world):  # noqa: F811
    eight(world)
    return api


def test_turn_all_off_turns_the_directions_tools_off_and_says_which_moved(eights):
    reply = group(eights, "send", "off")
    assert reply.status_code == 200 and reply.json() == {"direction": "send", "tools": {"s1": "off"}}, reply.text
    assert postures() == {**EIGHT["settings"], "s1": "off"}


def test_each_direction_moves_its_own_tools_and_no_other(eights):
    assert group(eights, "read", "off").json()["tools"] == {"r1": "off", "r2": "off", "r3": "off"}
    assert group(eights, "write", "off").json()["tools"] == {"w1": "off", "w2": "off"}
    assert postures() == {**dict.fromkeys(("r1", "r2", "r3", "r4", "w1", "w2"), "off"), "s1": "ask", "s2": "off"}


def test_a_direction_that_is_all_off_already_writes_nothing_and_says_so(eights):
    assert group(eights, "send", "off").json()["tools"] == {"s1": "off"}
    before = snapshot()
    reply = group(eights, "send", "off")
    assert reply.status_code == 200 and reply.json()["tools"] == {} and snapshot() == before, "not even the file's time moved"


def test_default_puts_only_the_tools_that_are_off_back_on_at_ask(eights):
    assert group(eights, "read", "off").status_code == 200
    reply = group(eights, "read", "default")
    assert reply.json() == {"direction": "read", "tools": {"r1": "ask", "r2": "ask", "r3": "ask", "r4": "ask"}}, reply.text
    held = postures()
    assert held["w1"] == "ask" and held["w2"] == "allow" and held["s2"] == "off", "the other directions are not touched"


def test_default_leaves_a_tool_the_owner_holds_at_ask_or_allow_where_it_is(eights):
    reply = group(eights, "read", "default")
    assert reply.json()["tools"] == {"r4": "ask"}, "r4 was Off and comes back on at Ask: the Allow it starts at takes its own tap"
    held = postures()
    assert held["r3"] == "ask" and held["r1"] == "allow" and held["r2"] == "allow", "what the owner holds is not touched"


def test_reset_after_turn_all_off_never_raises_a_read_past_the_ask_the_owner_set(eights):
    """The owner set a read to Ask (r3) and chose Off for another on the install card (r4)."""
    assert postures()["r3"] == "ask" and postures()["r4"] == "off"
    assert group(eights, "read", "off").status_code == 200
    assert group(eights, "read", "default").status_code == 200
    held = postures()
    assert [held[t] for t in ("r1", "r2", "r3", "r4")] == ["ask"] * 4
    assert put(eights, "r1", "allow").json() == {"posture": "allow"}, "an Allow still takes its own tap, which is one plain tap for a read"


def test_a_write_and_a_send_start_at_ask_so_default_never_allows_one(eights):
    assert group(eights, "write", "off").status_code == 200 and group(eights, "send", "off").status_code == 200
    assert group(eights, "write", "default").json()["tools"] == {"w1": "ask", "w2": "ask"}
    assert group(eights, "send", "default").json()["tools"] == {"s1": "ask", "s2": "ask"}


def test_a_read_the_server_calls_destructive_comes_back_at_ask_because_its_allow_needs_the_second_word(api, world):
    labelled = copy.deepcopy(EIGHT["tools"])
    labelled[0]["annotations"] = {"readOnlyHint": True, "destructiveHint": True}
    eight(world, labelled)
    assert group(api, "read", "off").status_code == 200
    assert group(api, "read", "default").json()["tools"] == {"r1": "ask", "r2": "ask", "r3": "ask", "r4": "ask"}
    assert postures()["r1"] == "ask"


def test_high_tier_starts_every_tool_at_ask_so_a_read_is_not_lifted_to_allow(api, world):
    eight(world, tier="high")
    assert group(api, "read", "off").status_code == 200
    assert group(api, "read", "default").json()["tools"] == {"r1": "ask", "r2": "ask", "r3": "ask", "r4": "ask"}


def test_the_checked_list_is_not_asked_and_a_digest_it_stopped_vouching_for_lifts_nothing_to_allow(api, world):
    """The read it tightened to Ask (r2) would have started at Allow once the list stopped vouching for the digest: Reset never reads the list."""
    raw = world.listed
    entry = copy.deepcopy(widgets.entry_dict())
    entry["block"]["servers"]["widgets"]["tools"] = {"r2": {"default": "ask"}}
    eight(world)
    assert group(api, "read", "off").status_code == 200
    for listing in (lambda: {"widgets": Listed(parse_entry(entry), "0" * 64, entry)}, lambda: (_ for _ in ()).throw(RuntimeError("the list is unreadable"))):
        world.listed = listing
        assert group(api, "read", "default").json()["tools"] == dict.fromkeys(("r1", "r2", "r3", "r4"), "ask")
        assert group(api, "read", "off").status_code == 200
    world.listed = raw


def test_a_group_by_what_its_tools_do_moves_the_tools_the_page_draws_under_it_whatever_their_direction(api, world):  # noqa: F811
    """The plugin's page groups its tools as reads, changes, sends and commands (`effects.does`)."""
    names = {"get_status": "read", "run_command": "send", "put_file": "send", "send_message": "write"}
    pins = [{"name": n, "sha256": f"{i:02x}" * 32} for i, n in enumerate(sorted(names), start=1)]
    spec = {**widgets.spec_dict(), "tools": sorted(names), "directions": names, "card_requires": {}, "irreversible": [],
            "pins": {**widgets.spec_dict()["pins"], "tools": pins}}
    store = policystore.files()
    held = store.read("widgets")
    store.install(WorkloadSpec.from_dict(spec), [{"name": n, "description": n, "inputSchema": {"type": "object"}} for n in names],
                  Settings.from_dict({**widgets.SETTINGS, "tools": dict.fromkeys(names, "ask")}), rev=held.rev if held else None)
    reply = api.put("/api/v1/plugins/widgets/tools", json={"does": "run", "posture": "off"})
    assert reply.status_code == 200 and reply.json() == {"does": "run", "tools": {"run_command": "off"}}, reply.text
    assert api.put("/api/v1/plugins/widgets/tools", json={"does": "send", "posture": "off"}).json()["tools"] == {"put_file": "off", "send_message": "off"}
    assert postures() == {"get_status": "ask", "run_command": "off", "put_file": "off", "send_message": "off"}


@pytest.mark.parametrize("posture", ["allow", "ask", "ALLOW", "", None, 1, ["off"], {"off": 1}])
def test_the_route_has_no_word_for_allow_or_ask_and_writes_nothing(eights, posture):
    before = snapshot()
    reply = group(eights, "send", posture)
    assert reply.status_code == 400 and reply.json()["error"] == "bad_posture" and snapshot() == before


@pytest.mark.parametrize("direction", [None, "", "reads", "READ", "all", 1, ["read"]])
def test_a_direction_that_is_not_one_of_the_three_is_refused_and_writes_nothing(eights, direction):
    before = snapshot()
    reply = group(eights, direction, "off")
    assert reply.status_code == 400 and reply.json()["error"] == "bad_direction" and snapshot() == before


def test_a_body_that_is_not_an_object_is_refused(eights):
    before = snapshot()
    reply = eights.put("/api/v1/plugins/widgets/tools", json=["send", "off"])
    assert reply.status_code == 400 and snapshot() == before


def test_a_group_write_leaves_the_spec_the_tool_list_and_the_folders_alone(eights):
    before = snapshot()
    assert group(eights, "send", "off").status_code == 200
    after = snapshot()
    assert after["spec.json"] == before["spec.json"] and after["tools.json"] == before["tools.json"]
    held = policystore.files().read("widgets")
    assert [folder.host_dir for folder in held.settings.files] == ["/Users/example/documents"]


def test_what_a_group_can_write_is_what_unconfirmed_single_writes_could(eights):
    """Whatever the group route does, every tool ends at a position `PUT .../tools/{tool}` gives without a `confirm`: the proof it cannot widen."""
    for direction in ("read", "write", "send"):
        for posture in ("off", "default", "off", "default"):
            assert group(eights, direction, posture).status_code == 200
            for tool, now in postures().items():
                if now == "allow":
                    assert put(eights, tool, "allow").json() == {"posture": "allow"}, f"{tool} is at Allow and its Allow would have been warned about"


def test_no_such_plugin_and_a_direction_the_plugin_has_no_tools_in_are_404(api, world):
    world.install(directions=SENDS)                      # the fixture's own directions: a read and a send, no write
    assert group(api, "send", "off", plugin="nothing").status_code == 404
    reply = group(api, "write", "off")
    assert reply.status_code == 404 and reply.json()["error"] == "no_such_tools" and postures()["get_me"] == "allow"


def test_a_plugin_that_is_off_cannot_be_written_to(eights):
    (folder() / "tools.json").write_text("[]")
    before = snapshot()
    reply = group(eights, "send", "off")
    assert reply.status_code == 409 and reply.json()["error"] == "plugin_off" and snapshot() == before


def test_a_write_that_loses_the_race_three_times_is_a_conflict_and_leaves_the_file_alone(eights, monkeypatch):
    def flip(self, name, settings, *, rev):
        raise ConflictError("moved")

    monkeypatch.setattr(policystore.PolicyStore, "flip", flip)
    before = snapshot()
    reply = group(eights, "send", "off")
    assert reply.status_code == 409 and reply.json()["error"] == "conflict" and snapshot() == before


def test_a_group_write_keeps_one_line_in_the_plugins_activity_before_the_rename(eights):
    assert group(eights, "read", "off").status_code == 200
    assert group(eights, "read", "default").status_code == 200
    says = [c["says"] for c in eights.get("/api/v1/plugins/widgets").json()["changes"]]
    assert says[:2] == ["You put 4 read tools that were off back on, at Ask.", "You turned off 3 read tools."]
    assert group(eights, "read", "default").json()["tools"] == {}
    assert [c["says"] for c in eights.get("/api/v1/plugins/widgets").json()["changes"]][:2] == says[:2], "a write that moved nothing says nothing"


def test_a_group_write_that_cannot_keep_its_line_writes_nothing(eights, monkeypatch):
    def record(self, plugin, says):
        raise StoreError("full")

    monkeypatch.setattr(changes.PluginChanges, "record", record)
    before = snapshot()
    reply = group(eights, "send", "off")
    assert reply.status_code == 409 and reply.json()["error"] == "activity_unwritten" and snapshot() == before


@pytest.mark.parametrize("holds", [{}, {"Authorization": f"Bearer {CELL_TOKEN}"}, {"Authorization": f"Bearer {TURN}"}],
                         ids=["nothing", "the shared cell token", "a live turn capability"])
def test_nothing_the_agent_holds_turns_a_direction_off_or_back(eights, holds):
    before = snapshot()
    for posture in ("off", "default"):
        reply = TestClient(eights.app).put("/api/v1/plugins/widgets/tools", json={"direction": "send", "posture": posture},
                                           headers={"Authorization": "", **holds})
        assert reply.status_code == 401 and snapshot() == before


def test_the_route_is_in_the_walk_that_sends_every_mutating_route_the_agents_credentials(eights):
    from tests.api.test_the_agents_hop_writes_nothing import mutating_routes
    assert ("PUT", "/api/v1/plugins/x/tools", "/api/v1/plugins/{name}/tools") in mutating_routes(eights.app)


def test_no_code_the_agent_runs_in_reaches_the_postures_writer():
    """The agent's loop, its tools and its subagents never import the owner's writer, so a tool cannot call it in process either."""
    found = []
    for package in ("agent", "loop", "tools", "subagents", "context", "turn"):
        for path in (REPO / "core" / package).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""] if isinstance(node, ast.ImportFrom) else []
                if any(n.startswith(("core.plugins.app.postures", "core.api.v1.plugins_settings")) for n in names):
                    found.append(str(path.relative_to(REPO)))
    assert found == []


def test_no_setting_an_agent_may_write_names_a_plugins_tools(tmp_path):
    """A model's settings write is `selfmanage`'s, and the plugin store is not a settings row: no lever, changeable or denied, is about it."""
    from tests.doubles import fresh_db
    conn = fresh_db(tmp_path / "s.db")
    rows = selfmanage.read_settings(conn, group="")
    assert rows and not [r["key"] for r in rows if any(w in r["key"] for w in ("plugin", "posture", "tool"))]
    assert all(not r["changeable"] for r in rows if r["key"].startswith("ask."))

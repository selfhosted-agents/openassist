"""`PUT /plugins/{name}/tools/{tool} {posture, confirm?}`: the owner's Allow, Ask or Off for one tool of one plugin."""

from __future__ import annotations

import copy
import dataclasses
import importlib
import json
import os
import shutil
import socket
import subprocess
import time
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.plugins.adapters import changes, policystore
from core.plugins.domain.block import Listed
from core.plugins.domain.block import parse_entry
from core.plugins.domain.settings import Posture, Settings
from core.plugins.domain.workload_spec import WorkloadSpec
from core.plugins.ports import ConflictError, StoreError
from core.rooms.domain.ticket import wire_name
from core.security import gateway_client
from tests.doubles import fresh_db
from tests.plugins import widgets

pages_routes = importlib.import_module("core.api.v1.plugins_pages")
TOKEN = "the-owners-bearer-not-a-real-secret"
CELL_TOKEN = "the-shared-cell-bearer-not-a-real-secret"
TURN = "a-live-turn-capability-not-a-real-secret"
MANIFEST = widgets.spec_dict()["pins"]["manifest"]
REPO = Path(__file__).resolve().parents[2]


#: The fixture's `create_issue` as a write: a send can never be set to Allow (#102), so the Allow, warning and confirm flows here run on a write; the
#: tests about a send install `SENDS`, the fixture's own directions.
WRITES = {"get_me": "read", "create_issue": "write", "search_code": "read"}
SENDS = widgets.spec_dict()["directions"]


class World:
    def __init__(self) -> None:
        self.digest = MANIFEST

    def listed(self) -> dict[str, Listed]:
        raw = copy.deepcopy(widgets.entry_dict())
        entry = parse_entry(raw)
        return {entry.name: Listed(entry, self.digest, raw)}

    def install(self, tools=None, **change) -> None:
        spec = WorkloadSpec.from_dict({**widgets.spec_dict(), "directions": WRITES, **change})
        store = policystore.files()
        held = store.read("widgets")
        store.install(spec, tools or widgets.TOOLS, Settings.from_dict(widgets.SETTINGS), rev=held.rev if held else None)


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
def api(tmp_path, monkeypatch, world):
    for key, value in {"OPENASSIST_DATA_DIR": tmp_path, "OPENASSIST_POLICY_DIR": tmp_path / "policy", "OPENASSIST_API_TOKEN": TOKEN,
                       "OPENASSIST_CELL_TOKEN": CELL_TOKEN, "OPENASSIST_AUDIT_DIR": tmp_path / "audit"}.items():
        monkeypatch.setenv(key, str(value))
    (tmp_path / "audit").mkdir()
    monkeypatch.setattr("core.security.turn.check_turn", lambda token, **_kw: (token == TURN, "t-1"))
    fresh_db(tmp_path / "openassist.db").close()
    real = pages_routes.collaborators
    monkeypatch.setattr(pages_routes, "collaborators", lambda path: {**real(path), "load": world.listed})
    world.install()
    client = TestClient(create_app(tmp_path / "openassist.db"))
    client.headers["Authorization"] = f"Bearer {TOKEN}"
    return client


def put(api, tool: str, posture, plugin: str = "widgets", **more):
    return api.put(f"/api/v1/plugins/{plugin}/tools/{tool}", json={"posture": posture, **more})


def folder() -> Path:
    return policystore.files().root / "widgets"


def snapshot() -> dict[str, tuple[bytes, int]]:
    return {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in sorted(folder().iterdir())}


def postures() -> dict[str, str]:
    held = policystore.files().read("widgets")
    assert held is not None
    return {tool: posture.value for tool, posture in held.settings.tools}


def test_a_tool_is_set_to_each_of_the_three_positions_and_the_page_reads_it_back(api):
    assert postures() == {"create_issue": "ask", "get_me": "allow", "search_code": "off"}
    for tool, posture in (("search_code", "allow"), ("get_me", "ask"), ("get_me", "off"), ("create_issue", "off"), ("create_issue", "ask")):
        reply = put(api, tool, posture)
        assert reply.status_code == 200 and reply.json() == {"posture": posture}, (tool, posture, reply.text)
        assert postures()[tool] == posture
        page = api.get("/api/v1/plugins/widgets").json()
        assert next(t for t in page["tools"] if t["name"] == tool)["posture"] == posture


def test_a_flip_rewrites_the_settings_file_and_leaves_the_spec_the_tool_list_and_the_other_tools_alone(api):
    before, others = snapshot(), postures()
    assert put(api, "get_me", "ask").status_code == 200
    after = snapshot()
    assert after["spec.json"] == before["spec.json"] and after["tools.json"] == before["tools.json"]
    assert after["settings.json"][0] != before["settings.json"][0]
    assert postures() == {**others, "get_me": "ask"}


def test_a_flip_to_the_position_a_tool_is_already_at_writes_nothing(api):
    before = snapshot()
    assert put(api, "get_me", "allow").json() == {"posture": "allow"}
    assert snapshot() == before, "not even the file's time moved"


def test_a_tool_put_back_to_where_it_starts_leaves_the_file_the_install_wrote_and_the_page_calls_it_default(api):
    """Reset on a tool is one more flip: nothing marks a position as the owner's."""
    before = snapshot()["settings.json"][0]
    tools = {t["name"]: t for t in api.get("/api/v1/plugins/widgets").json()["tools"]}
    assert tools["get_me"]["posture"] == tools["get_me"]["default_posture"] == "allow"
    assert put(api, "get_me", "ask").status_code == 200
    moved = {t["name"]: t for t in api.get("/api/v1/plugins/widgets").json()["tools"]}["get_me"]
    assert moved["posture"] != moved["default_posture"]
    assert put(api, "get_me", moved["default_posture"]).json() == {"posture": "allow"}
    back = {t["name"]: t for t in api.get("/api/v1/plugins/widgets").json()["tools"]}["get_me"]
    assert back["posture"] == back["default_posture"]
    assert snapshot()["settings.json"][0] == before


def activity(api) -> list[str]:
    return [c["says"] for c in api.get("/api/v1/plugins/widgets").json()["changes"]]


def test_a_flip_keeps_one_line_in_the_plugins_activity_in_the_words_a_group_write_uses(api):
    """An owner's Allow on a send tool is the change the activity is for: the single-tool route kept no line, the group route did."""
    assert activity(api) == []
    assert put(api, "get_me", "off").status_code == 200
    assert put(api, "create_issue", "allow", confirm=True).status_code == 200
    assert put(api, "create_issue", "ask").status_code == 200
    assert activity(api) == ["You set the write tool create_issue to Ask.", "You set the write tool create_issue to Allow.", "You turned off the read tool get_me."]


def test_a_flip_that_wrote_nothing_keeps_no_line(api):
    assert put(api, "get_me", "allow").status_code == 200, "already there"
    assert put(api, "create_issue", "allow").json()["warning"], "held back for its confirm"
    assert put(api, "nothing", "off").status_code == 404
    assert activity(api) == []


def test_a_flip_whose_line_cannot_be_kept_writes_nothing(api, monkeypatch):
    def record(self, plugin, says):
        raise StoreError("full")

    monkeypatch.setattr(changes.PluginChanges, "record", record)
    before = snapshot()
    reply = put(api, "get_me", "off")
    assert reply.status_code == 409 and reply.json()["error"] == "activity_unwritten" and snapshot() == before


def test_a_flip_that_loses_every_race_says_its_change_was_not_saved(api, monkeypatch):
    def flip(self, name, new, *, rev):
        raise ConflictError("moved")

    monkeypatch.setattr(policystore.PolicyStore, "flip", flip)
    assert put(api, "get_me", "off").status_code == 409
    assert "That change was not saved: the connector's settings moved or the connector went off." in activity(api)


REASON = "medium: a write tool, from a checked publisher"


def test_an_allow_on_a_send_tool_without_confirm_writes_nothing_and_answers_the_reason(api):
    before = snapshot()
    for more in ({}, {"confirm": False}):
        reply = put(api, "create_issue", "allow", **more)
        assert reply.status_code == 200 and reply.json() == {"posture": "ask", "warning": {"reason": REASON}}, reply.text
    assert snapshot() == before and postures()["create_issue"] == "ask"


def test_the_same_request_with_confirm_writes_the_allow_and_warns_no_more(api):
    reply = put(api, "create_issue", "allow", confirm=True)
    assert reply.status_code == 200 and reply.json() == {"posture": "allow"}
    assert postures()["create_issue"] == "allow"


def test_a_tool_that_is_off_is_warned_about_on_its_way_to_allow_too(api, world):
    assert put(api, "create_issue", "off").status_code == 200
    assert put(api, "create_issue", "allow").json()["warning"]["reason"] == REASON and postures()["create_issue"] == "off"


@pytest.mark.parametrize("posture", ["ask", "off"])
def test_ask_and_off_are_never_warned_about_and_never_need_confirm(api, posture):
    assert put(api, "create_issue", posture).json() == {"posture": posture}


def test_a_write_tool_and_a_tool_the_server_calls_destructive_need_the_confirm_as_a_send_does(api, world):
    labelled = copy.deepcopy(widgets.TOOLS)
    labelled[0]["annotations"] = {"readOnlyHint": True, "destructiveHint": True}
    world.install(labelled, directions={"get_me": "read", "create_issue": "send", "search_code": "write"})
    assert put(api, "search_code", "allow").json()["warning"]["reason"] == "medium: a write tool, from a checked publisher"
    assert put(api, "get_me", "ask").status_code == 200
    assert put(api, "get_me", "allow").json()["warning"]["reason"] == "medium: a destructive tool, from a checked publisher"
    assert postures()["search_code"] == "off" and postures()["get_me"] == "ask"
    assert put(api, "search_code", "allow", confirm=True).json() == {"posture": "allow"}


def test_a_tool_the_spec_holds_at_ask_for_good_is_refused_an_allow_confirmed_or_not_and_can_still_be_turned_off(api, world):
    world.install(ask_only=["create_issue"])
    for confirm in (False, True):
        reply = put(api, "create_issue", "allow", confirm=confirm)
        assert reply.status_code == 400 and reply.json()["error"] == "ask_only" and postures()["create_issue"] == "ask"
    assert put(api, "create_issue", "off").json() == {"posture": "off"}
    assert put(api, "create_issue", "allow").json()["error"] == "ask_only"


def test_a_send_to_people_is_refused_an_allow_confirmed_or_not_says_why_and_the_page_draws_it_asking_for_good(api, world):
    """#102: a connector from the checked list holds every send tool at Ask for good, so no setting reaches Allow."""
    world.install(ask_only=["create_issue"], directions=SENDS)
    for confirm in (False, True):
        reply = put(api, "create_issue", "allow", confirm=confirm)
        assert reply.status_code == 400 and reply.json()["error"] == "ask_only" and postures()["create_issue"] == "ask"
        assert "sends to people" in reply.json()["detail"] and "Ask or Off" in reply.json()["detail"]
    tools = {tool["name"]: tool for tool in api.get("/api/v1/plugins/widgets").json()["tools"]}
    assert tools["create_issue"]["ask_only"] is True and tools["create_issue"]["direction"] == "send"
    assert "ask_only" not in tools["get_me"] and "ask_only" not in tools["search_code"]
    assert put(api, "create_issue", "off").json() == {"posture": "off"} and put(api, "create_issue", "ask").json() == {"posture": "ask"}


def test_a_tool_the_spec_holds_off_for_good_is_refused_every_position_but_off_and_no_group_turns_it_back_on(api, world):
    """A browser's `browser_evaluate` could read the password field the room filled and hand it back encoded."""
    from core.plugins.app import postures as postures_mod

    world.install(off_only=["search_code"])
    for posture, confirm in (("ask", False), ("allow", False), ("allow", True)):
        reply = put(api, "search_code", posture, confirm=confirm)
        assert reply.status_code == 400 and reply.json()["error"] == "off_only" and postures()["search_code"] == "off"
    assert put(api, "search_code", "off").json() == {"posture": "off"}
    held = policystore.files().read("widgets")
    how = dict(held.spec.directions)["search_code"]
    assert "search_code" not in postures_mod.set_group(policystore.files(), postures_mod.UNRECORDED, "widgets", how, "default")
    assert postures()["search_code"] == "off"
    tools = {t["name"]: t for t in api.get("/api/v1/plugins/widgets").json()["tools"]}
    assert tools["search_code"].get("off_only") is True and "off_only" not in tools["create_issue"], "the page draws no switch for a tool held off"


def test_a_read_tool_is_allowed_without_a_word(api):
    assert put(api, "search_code", "allow").json() == {"posture": "allow"}


@pytest.mark.parametrize(("change", "reason"), [
    ({"tier": "low"}, "low: a write tool, from a checked publisher"),
    ({"tier": "high"}, "high: a write tool, from a checked publisher"),
])
def test_the_warning_carries_the_tier_it_is_on(api, world, change, reason):
    world.install(**change)
    assert put(api, "create_issue", "allow").json()["warning"] == {"reason": reason}


def test_a_plugin_the_checked_list_no_longer_vouches_for_says_so_in_the_reason(api, world):
    world.digest = "00" * 32
    assert put(api, "create_issue", "allow").json()["warning"]["reason"] == (
        "medium: a write tool, from a publisher the checked list no longer vouches for")


def test_a_plugin_from_the_registry_says_where_it_is_from_and_not_that_the_list_stopped_vouching(api, world):
    world.install(origin="registry:io.example/widgets-server")
    assert put(api, "create_issue", "allow").json()["warning"]["reason"] == "medium: a write tool, from the MCP registry, where nothing was reviewed"


def test_a_plugin_from_a_package_says_where_it_is_from(api, world):
    world.install(origin="package:https://downloads.example.org/widgets-1.0.tgz#sha256=" + "0f" * 32)
    assert put(api, "create_issue", "allow").json()["warning"]["reason"] == "medium: a write tool, from a package, where nothing was reviewed"


@pytest.mark.parametrize(("body", "error"), [
    ({"posture": "maybe"}, "bad_posture"), ({"posture": "ALLOW"}, "bad_posture"), ({"posture": None}, "bad_posture"), ({}, "bad_posture"),
    ({"posture": 1}, "bad_posture"), ({"posture": "ask", "confirm": "yes"}, "bad_confirm"), ({"posture": "ask", "confirm": 1}, "bad_confirm"),
])
def test_a_body_that_is_not_a_position_and_a_boolean_is_refused_and_writes_nothing(api, body, error):
    before = snapshot()
    reply = api.put("/api/v1/plugins/widgets/tools/get_me", json=body)
    assert reply.status_code == 400 and reply.json()["error"] == error and snapshot() == before


def unreadable_list(world):
    def unreadable():
        raise StoreError("the checked list could not be read (missing)")

    world.listed = unreadable


def test_an_unreadable_checked_list_is_a_503_for_the_warning_that_needs_it_and_never_a_reason_that_says_it_no_longer_vouches(api, world):
    unreadable_list(world)
    before = snapshot()
    reply = put(api, "create_issue", "allow")
    assert reply.status_code == 503 and reply.json()["error"] == "checked_list_unreadable" and snapshot() == before


@pytest.mark.parametrize(("tool", "posture"), [("create_issue", "ask"), ("create_issue", "off"), ("get_me", "ask"), ("get_me", "off"),
                                                ("search_code", "ask")])
def test_narrowing_a_tool_never_waits_on_the_checked_list(api, world, tool, posture):
    """Withdrawing reach must not fail because a file the console only reads for the words of a warning cannot be read."""
    unreadable_list(world)
    reply = put(api, tool, posture)
    assert reply.status_code == 200 and reply.json() == {"posture": posture} and postures()[tool] == posture


def test_an_allow_that_needs_no_warning_or_is_confirmed_needs_no_list_to_word_one(api, world):
    unreadable_list(world)
    assert put(api, "search_code", "allow").json() == {"posture": "allow"}, "a read has no warning"
    assert put(api, "create_issue", "allow", confirm=True).json() == {"posture": "allow"}


def test_no_such_plugin_and_no_such_tool_are_404s(api):
    assert put(api, "get_me", "ask", plugin="nobody").status_code == 404
    reply = put(api, "no_such_tool", "ask")
    assert reply.status_code == 404 and reply.json()["error"] == "no_such_tool"


def test_a_plugin_that_is_off_is_a_409_and_a_flip_does_not_bring_it_back(api):
    (folder() / "spec.json").write_text("{torn")
    reply = put(api, "get_me", "ask")
    assert reply.status_code == 409 and reply.json()["error"] == "plugin_off"
    assert (folder() / "spec.json").read_text() == "{torn"


def test_a_flip_that_lost_a_race_is_made_again_on_what_the_other_write_left(api, monkeypatch):
    real, raced = policystore.PolicyStore.flip, []

    def flip(self, name, new, *, rev):
        if not raced:
            raced.append(1)
            real(self, name, Settings.from_dict({**widgets.SETTINGS, "tools": {**widgets.SETTINGS["tools"], "search_code": "ask"}}), rev=rev)
        return real(self, name, new, rev=rev)

    monkeypatch.setattr(policystore.PolicyStore, "flip", flip)
    assert put(api, "get_me", "off").status_code == 200
    assert postures() == {"create_issue": "ask", "get_me": "off", "search_code": "ask"}, "the flip landed and the other write stayed"


def test_a_flip_that_keeps_losing_the_race_says_so_and_writes_nothing(api, monkeypatch):
    def flip(self, name, new, *, rev):
        raise ConflictError("moved")

    monkeypatch.setattr(policystore.PolicyStore, "flip", flip)
    before = snapshot()
    reply = put(api, "get_me", "off")
    assert reply.status_code == 409 and reply.json()["error"] == "conflict" and snapshot() == before


@pytest.mark.parametrize("holds", [{}, {"Authorization": f"Bearer {CELL_TOKEN}"}, {"Authorization": f"Bearer {TURN}"}],
                         ids=["nothing", "the shared cell token", "a live turn capability"])
def test_nothing_the_agent_holds_flips_a_tool(api, holds):
    before = snapshot()
    reply = TestClient(api.app).put("/api/v1/plugins/widgets/tools/create_issue", json={"posture": "allow", "confirm": True},
                                    headers={"Authorization": "", **holds})
    assert reply.status_code == 401 and snapshot() == before


@pytest.fixture
def sentinel(tmp_path, monkeypatch, gateway_binary, api):
    """The real Go gateway on a policy that admits the plugin's host, reading the plugin store the API writes."""
    policy = json.loads((REPO / "config" / "policy.json").read_text(encoding="utf-8"))
    policy["egress_allowlist"] = [*policy["egress_allowlist"], "api.widgets.example"]
    (tmp_path / "gateway").mkdir()
    (tmp_path / "gateway" / "policy.json").write_text(json.dumps(policy), encoding="utf-8")
    shutil.copytree(REPO / "config" / "connectors", tmp_path / "gateway" / "connectors")    # the policy's connectors sit beside it
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    bearer = "the-gateway-bearer-not-a-real-secret"
    env = {**os.environ, "OPENASSIST_GATEWAY_TOKEN": bearer, "OPENASSIST_DATA_DIR": str(tmp_path), "OPENASSIST_POLICY_DIR": str(tmp_path / "policy"),
           "OPENASSIST_BRAINS_DIR": str(tmp_path / "brains")}
    env.pop("OPENASSIST_POLICY_OVERLAY", None)
    process = subprocess.Popen([str(gateway_binary), "-addr", f"127.0.0.1:{port}", "-policy", str(tmp_path / "gateway" / "policy.json"),
                                "-audit-dir", str(tmp_path / "audit")], env=env, cwd=REPO, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 30
        while True:
            assert process.poll() is None, f"the gateway exited {process.returncode} at start"
            try:
                urllib.request.urlopen(f"{url}/healthz", timeout=1)
                break
            except OSError:
                assert time.monotonic() < deadline, "the gateway never answered /healthz"
                time.sleep(0.05)
        monkeypatch.setenv("OPENASSIST_GATEWAY_URL", url)
        monkeypatch.setenv("OPENASSIST_GATEWAY_TOKEN", bearer)
        yield url
    finally:
        process.terminate()
        process.wait(timeout=10)


def decided(tool: str, **arguments) -> str:
    got = gateway_client.authorize(trace_id="flip-1", span_id=f"{tool}-{time.monotonic_ns()}", ns="memory", tool=wire_name("widgets", tool),
                                   tool_input=arguments)
    return got.decision + "/" + got.rule


@pytest.mark.slow
def test_a_flip_is_live_for_the_sentinel_with_no_reload_and_no_restart(api, sentinel):
    """The console's own writer and the Go loader, end to end: the sentinel loaded the plugin once, at its start."""
    assert decided("get_me") == "allow/allowed"
    assert put(api, "get_me", "off").status_code == 200
    assert decided("get_me") == "deny/plugin-tool-off"
    assert put(api, "get_me", "ask").status_code == 200
    assert decided("get_me").startswith("need_approval/")
    for posture in ("allow", "off", "ask", "off", "allow"):      # the same length, in a row, within a filesystem tick
        assert put(api, "get_me", posture).status_code == 200
        assert decided("get_me") == {"allow": "allow/allowed", "off": "deny/plugin-tool-off", "ask": "need_approval/irreversible-needs-approval"}[posture]


@pytest.mark.slow
def test_an_allow_that_asked_to_be_confirmed_changes_nothing_for_the_sentinel(api, sentinel, world):
    """On a write: a send to people has no Allow to confirm (#102)."""
    world.install(directions={"get_me": "read", "create_issue": "write", "search_code": "read"})
    gateway_client.reload()
    first = decided("create_issue", title="Hello")
    assert first.startswith("need_approval/")
    assert put(api, "create_issue", "allow").json()["warning"]
    assert decided("create_issue", title="Hello") == first, "nothing was written, so the position is the one it was"
    assert put(api, "create_issue", "allow", confirm=True).status_code == 200
    assert decided("create_issue", title="Hello") == "allow/allowed"


@pytest.mark.slow
def test_a_send_an_older_console_left_at_allow_is_never_allowed_by_the_sentinel_before_or_after_the_start_up_step_and_asks_after_it(api, sentinel, world):
    """The ordering of `core.plugins.app.sendsask` against the sentinel, end to end: its settings are refused (never read as Allow) until the console moves them."""
    from core.plugins.app import sendsask

    world.install(directions=SENDS)
    store = policystore.files()
    held = store.read("widgets")
    assert held is not None and held.spec.ask_only is None
    allowed = tuple(sorted({**dict(held.settings.tools), "create_issue": Posture.ALLOW}.items()))
    store.install(held.spec, held.tools, dataclasses.replace(held.settings, tools=allowed), rev=held.rev)
    gateway_client.reload()
    assert not decided("create_issue", title="Hello").startswith("allow/"), "a sentinel that reads first refuses an Allow on a send"
    lines: list[str] = []
    assert sendsask.migrate(store, SimpleNamespace(record=lambda plugin, says: lines.append(says)), lambda _: None) == ("widgets",)
    assert lines == ["create_issue now always asks: it sends to people"]
    assert not decided("create_issue", title="Hello").startswith("allow/"), "a sentinel that loaded the old spec holds the connector off until its reload"
    gateway_client.reload()
    assert decided("create_issue", title="Hello").startswith("need_approval/")
    assert decided("get_me") == "allow/allowed", "every other position is kept"


@pytest.mark.slow
def test_a_tool_narrowed_while_the_checked_list_is_unreadable_is_live_for_the_sentinel(api, sentinel, world):
    unreadable_list(world)
    assert decided("get_me") == "allow/allowed"
    assert put(api, "get_me", "off").json() == {"posture": "off"}
    assert decided("get_me") == "deny/plugin-tool-off"
    assert put(api, "get_me", "ask").json() == {"posture": "ask"}
    assert decided("get_me") == "need_approval/irreversible-needs-approval"

"""`PUT /plugins/{name}/settings {files}`: the owner's folder and mode for each path a plugin declared."""

from __future__ import annotations

import hashlib
import json

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.plugins.adapters import policystore
from core.plugins.domain import toolspin
from core.plugins.domain.settings import Settings
from core.plugins.ports import ConflictError
from core.plugins.adapters.roomstore import PluginStore
from core.workload.spec import Refused
from tests.doubles import fresh_db
from tests.plugins import widgets
from tests.plugins.store_room import SETTINGS, VALUES, world  # noqa: F401  (the fixture)
from tests.rooms.conftest import TICKET, TRACE, clock, fake_bridge, fake_docker, journal, make_broker, policy, vault  # noqa: F401

pages_routes = __import__("importlib").import_module("core.api.v1.plugins_pages")
TOKEN = "the-owners-bearer-not-a-real-secret"
CELL_TOKEN = "the-shared-cell-bearer-not-a-real-secret"
TURN = "a-live-turn-capability-not-a-real-secret"
FILES = {"memory": "none", "files": [{"path": "/data", "mode": "rw"}, {"path": "/notes", "mode": "ro"}]}
#: `widgets` holds a typed token, which has no account, so its launch asks for none.
NO_ACCOUNT = {"mcpServers": {"widgets": {**widgets.LAUNCH["mcpServers"]["widgets"], "env": {"WIDGETS_REGION": "eu"}}}}
WITH_FILES = {"capabilities": FILES, "launch": NO_ACCOUNT}
PUT = "/api/v1/plugins/widgets/settings"


def settings(*rows):
    return {**SETTINGS, "files": list(rows)}


@pytest.fixture
def api(world, monkeypatch):  # noqa: F811
    for key, value in {"OPENASSIST_API_TOKEN": TOKEN, "OPENASSIST_CELL_TOKEN": CELL_TOKEN,
                       "OPENASSIST_AUDIT_DIR": world.root / "audit"}.items():
        monkeypatch.setenv(key, str(value))
    (world.root / "audit").mkdir()
    monkeypatch.setattr("core.security.turn.check_turn", lambda token, **_kw: (token == TURN, "t-1"))
    fresh_db(world.root / "openassist.db").close()
    world.install(**WITH_FILES, settings=settings())
    client = TestClient(create_app(world.root / "openassist.db"))
    client.headers["Authorization"] = f"Bearer {TOKEN}"
    return client


def save(api, *rows, **more):
    return api.put(PUT, json={"files": list(rows), **more})


def stored(world):  # noqa: F811
    held = world.store.read("widgets")
    assert held is not None
    return held


def settings_bytes(world) -> bytes:  # noqa: F811
    return (world.root / "policy" / "plugins" / "widgets" / "settings.json").read_bytes()


def test_a_folder_and_a_mode_are_saved_for_each_path_the_plugin_declared_and_the_page_reads_them_back(api, world):  # noqa: F811
    reply = save(api, {"path": "/data", "host_dir": "/srv/docs", "mode": "ro"}, {"path": "/notes", "host_dir": "/srv/notes"})
    assert reply.status_code == 200, reply.text
    assert reply.json() == {"files": [{"path": "/data", "mode": "ro", "ceiling": "rw", "host_dir": "/srv/docs"},
                                      {"path": "/notes", "mode": "ro", "ceiling": "ro", "host_dir": "/srv/notes"}]}
    held = stored(world)
    assert [(f.path, f.host_dir, f.mode and f.mode.value) for f in held.settings.files] == [("/data", "/srv/docs", "ro"), ("/notes", "/srv/notes", None)]
    assert api.get("/api/v1/plugins/widgets").json()["files"] == reply.json()["files"]


def test_saving_a_folder_changes_that_file_and_nothing_else_of_the_plugin(api, world):  # noqa: F811
    before = {p.name: p.read_bytes() for p in (world.root / "policy" / "plugins" / "widgets").iterdir()}
    postures = dict(stored(world).settings.tools)
    assert save(api, {"path": "/data", "host_dir": "/srv/docs"}).status_code == 200
    after = {p.name: p.read_bytes() for p in (world.root / "policy" / "plugins" / "widgets").iterdir()}
    assert after["spec.json"] == before["spec.json"] and after["tools.json"] == before["tools.json"]
    assert after["settings.json"] != before["settings.json"] and dict(stored(world).settings.tools) == postures


def test_a_later_save_replaces_the_list_and_an_empty_list_clears_it(api, world):  # noqa: F811
    save(api, {"path": "/data", "host_dir": "/srv/docs"}, {"path": "/notes", "host_dir": "/srv/notes"})
    assert save(api, {"path": "/data", "host_dir": "/srv/other"}).json()["files"][0]["host_dir"] == "/srv/other"
    assert [f.path for f in stored(world).settings.files] == ["/data"]
    assert save(api).status_code == 200 and stored(world).settings.files == ()


def test_a_folder_given_rearms_the_plugins_watches_and_one_taken_back_does_not(api, world, monkeypatch):  # noqa: F811
    """A rule that failed for want of the folder (`ENOENT` on its path) is read at the next pass once the folder is given, not after its backoff."""
    from core.api.v1 import plugins_settings

    rearmed: list[str] = []
    monkeypatch.setattr(plugins_settings, "rearm_rules_of", lambda db, plugin: rearmed.append(plugin))
    assert save(api, {"path": "/data", "host_dir": "/srv/docs"}).status_code == 200
    assert rearmed == ["widgets"]
    assert save(api).status_code == 200                              # taking it back mends nothing
    assert rearmed == ["widgets"]


def refused(api, world, rows, *, status=400, error):  # noqa: F811
    before = settings_bytes(world)
    reply = save(api, *rows)
    assert reply.status_code == status and reply.json()["error"] == error, reply.text
    assert settings_bytes(world) == before, "a refused save writes nothing"
    return reply.json()["detail"]


def test_a_mode_wider_than_the_plugin_declared_is_refused_with_the_reason_and_nothing_is_written(api, world):  # noqa: F811
    why = refused(api, world, [{"path": "/notes", "host_dir": "/srv/notes", "mode": "rw"}], error="wider_than_declared")
    assert "/notes" in why and "read-only" in why
    assert save(api, {"path": "/notes", "host_dir": "/srv/notes", "mode": "ro"}).status_code == 200
    assert save(api, {"path": "/data", "host_dir": "/srv/docs", "mode": "rw"}).status_code == 200, "the declared mode itself is the ceiling, not over it"


def test_a_path_the_plugin_did_not_declare_is_refused(api, world):  # noqa: F811
    refused(api, world, [{"path": "/elsewhere", "host_dir": "/srv/docs"}], error="unknown_path")


@pytest.mark.parametrize("row", [
    {"path": "/data", "host_dir": "srv/docs"}, {"path": "/data", "host_dir": ""}, {"path": "/data", "host_dir": "/srv/../etc"},
    {"path": "/data", "host_dir": "/srv/./docs"}, {"path": "/data", "host_dir": 7}, {"path": "/data"}, {"path": "/data", "host_dir": "/srv/docs", "mode": "wx"},
    {"path": "/data", "host_dir": "/srv/docs", "extra": 1}, "/srv/docs", 7,
], ids=lambda row: str(row))
def test_a_row_that_is_not_a_path_and_an_absolute_folder_is_refused(api, world, row):  # noqa: F811
    refused(api, world, [row], error="bad_files")


@pytest.mark.parametrize("host_dir", ["/srv/a\x00b", "/srv/a\nb", "/srv/a\x1bb", "/srv/a\x7fb", "/srv/" + "a" * 4092, "/" + "a" * 4096],
                         ids=["nul", "newline", "escape", "delete", "just over the cap", "far over the cap"])
def test_a_folder_the_broker_cannot_hand_to_the_engine_is_refused_where_it_is_typed(api, world, host_dir):
    refused(api, world, [{"path": "/data", "host_dir": host_dir}, {"path": "/notes", "host_dir": "/srv/notes"}], error="bad_files")


def test_a_lone_surrogate_in_a_folder_is_refused_and_a_path_of_the_longest_length_and_of_any_script_is_saved(api, world):  # noqa: F811
    before = settings_bytes(world)
    reply = api.put(PUT, content='{"files": [{"path": "/data", "host_dir": "/srv/\\ud800"}]}', headers={"Content-Type": "application/json"})
    assert reply.status_code == 400 and reply.json()["error"] == "bad_files" and settings_bytes(world) == before
    longest = "/" + "a" * 4095
    assert save(api, {"path": "/data", "host_dir": longest}, {"path": "/notes", "host_dir": "/srv/\u65e5\u672c\u8a9e caf\u00e9"}).status_code == 200
    assert [f.host_dir for f in stored(world).settings.files] == [longest, "/srv/\u65e5\u672c\u8a9e caf\u00e9"]


def test_two_rows_for_one_path_are_refused(api, world):  # noqa: F811
    refused(api, world, [{"path": "/data", "host_dir": "/srv/a"}, {"path": "/data", "host_dir": "/srv/b"}], error="bad_files")


@pytest.mark.parametrize("body", [{}, {"files": "x"}, {"files": {"path": "/data"}}, {"files": [], "tier_override": "low"}, {"files": [], "runtime": "runc"}, []],
                         ids=lambda body: str(body))
def test_a_body_that_is_not_a_list_of_files_alone_or_the_overrides_alone_is_refused(api, world, body):  # noqa: F811
    before = settings_bytes(world)
    reply = api.put(PUT, json=body)
    assert reply.status_code == 400 and settings_bytes(world) == before


def test_no_plugin_by_that_name_is_a_404_and_one_that_is_off_is_a_409_that_writes_nothing(api, world):  # noqa: F811
    assert api.put("/api/v1/plugins/nobody/settings", json={"files": []}).status_code == 404
    (world.root / "policy" / "plugins" / "widgets" / "tools.json").write_text("{torn")
    reply = save(api, {"path": "/data", "host_dir": "/srv/docs"})
    assert reply.status_code == 409 and reply.json()["error"] == "plugin_off"
    assert (world.root / "policy" / "plugins" / "widgets" / "tools.json").read_text() == "{torn", "a save does not repair a connector"


def test_a_save_that_lost_a_race_to_another_write_is_made_again_on_what_that_left(api, world, monkeypatch):  # noqa: F811
    real, raised = policystore.PolicyStore.flip, []

    def raced(self, name, new, *, rev):
        if not raised:      # another write lands between this save's read and its write, so its rev is stale
            raised.append(1)
            real(self, name, Settings.from_dict({**SETTINGS, "tools": {**SETTINGS["tools"], "get_me": "off"}}), rev=rev)
        return real(self, name, new, rev=rev)

    monkeypatch.setattr(policystore.PolicyStore, "flip", raced)
    assert save(api, {"path": "/data", "host_dir": "/srv/docs"}).status_code == 200
    held = stored(world)
    assert [f.host_dir for f in held.settings.files] == ["/srv/docs"] and dict(held.settings.tools)["get_me"].value == "off", (
        "the save landed and the write it raced with was not undone")


def test_a_save_that_keeps_losing_the_race_says_so_and_writes_nothing_of_its_own(api, world, monkeypatch):  # noqa: F811
    def always(self, name, new, *, rev):
        raise ConflictError("moved")

    monkeypatch.setattr(policystore.PolicyStore, "flip", always)
    reply = save(api, {"path": "/data", "host_dir": "/srv/docs"})
    assert reply.status_code == 409 and reply.json()["error"] == "conflict" and stored(world).settings.files == ()


@pytest.fixture
def stood(world, fake_docker, journal, clock, policy, vault, fake_bridge):  # noqa: F811
    vault.values = {**vault.values, **VALUES}
    fake_docker.holding.add(f"openassist-image:{widgets.DIGEST.removeprefix('sha256:')}")
    return make_broker(fake_docker, journal, clock, policy, vault, bridge=fake_bridge, plugins=PluginStore())


def start(stood, world, fake_bridge):  # noqa: F811
    """A start as the agent posts it: the plugin's room with no folder, on the ticket for the spec as it was accepted."""
    held = stored(world)
    fake_bridge.pin = toolspin.tools_pin(held.spec.pins.tools)
    from core.plugins.app import roomspec
    request = roomspec.stored_room(held.spec, held.tools, held.settings).spec.as_request()
    return stood.start(request, TICKET, TRACE)


def binds(fake_docker, room):  # noqa: F811
    box = fake_docker.live[f"oa-room-{room}"]
    return sorted((m["Source"], m["Target"], m["ReadOnly"]) for m in box.kwargs["mounts"] if m["Type"] == "bind")


def test_a_saved_folder_is_in_the_next_starts_mounts_with_no_new_ticket_and_no_re_accept(api, world, stood, fake_docker, fake_bridge):  # noqa: F811
    save(api, {"path": "/data", "host_dir": "/srv/docs", "mode": "ro"}, {"path": "/notes", "host_dir": "/srv/notes"})
    assert binds(fake_docker, start(stood, world, fake_bridge)) == [("/srv/docs", "/data", True), ("/srv/notes", "/notes", True)]
    save(api, {"path": "/data", "host_dir": "/srv/other"}, {"path": "/notes", "host_dir": "/srv/notes"})
    assert binds(fake_docker, start(stood, world, fake_bridge)) == [("/srv/notes", "/notes", True), ("/srv/other", "/data", False)], (
        "the next start reads the file again: the same request, the same ticket")


def test_a_folder_the_route_saves_and_the_broker_refuses_is_refused_at_the_start_by_rule_and_a_better_one_mounts(  # noqa: F811
        api, world, stood, fake_docker, fake_bridge, vault):
    for folder, code in (("/var/lib/docker", "mount_reserved"), ("/", "mount_root"), ("/proc/1/root", "mount_system")):
        rows = [{"path": "/data", "host_dir": folder}, {"path": "/notes", "host_dir": "/srv/notes"}]
        # The console refuses the disk and the system's trees before the save (`foldercheck`), so those two are left as a hand could leave them: the start is the wall that still holds.
        if folder in ("/var/lib/docker",):
            assert save(api, *rows).status_code == 200, folder
        else:
            assert save(api, *rows).status_code == 400, folder
            by_hand(world, "widgets", rows)
        vault.asked.clear()
        with pytest.raises(Refused) as caught:
            start(stood, world, fake_bridge)
        assert caught.value.code == code, (folder, caught.value)
        assert vault.asked == [] and fake_docker.created == [], "nothing was asked and nothing was made"
    save(api, {"path": "/data", "host_dir": "/srv/docs"}, {"path": "/notes", "host_dir": "/srv/notes"})
    assert start(stood, world, fake_bridge)


def test_a_declared_path_the_save_left_without_a_folder_starts_nothing(api, world, stood, fake_bridge):  # noqa: F811
    save(api, {"path": "/data", "host_dir": "/srv/docs"})
    with pytest.raises(Refused) as caught:
        start(stood, world, fake_bridge)
    assert caught.value.code == "mount_unset"


@pytest.mark.parametrize("holds", [{}, {"Authorization": f"Bearer {CELL_TOKEN}"}, {"Authorization": f"Bearer {TURN}"}],
                         ids=["nothing", "the shared cell token", "a live turn capability"])
def test_nothing_the_agent_holds_writes_a_folder(api, world, holds):  # noqa: F811
    before = hashlib.sha256(settings_bytes(world)).hexdigest()
    reply = TestClient(api.app).put(PUT, json={"files": [{"path": "/data", "host_dir": "/etc"}]}, headers={"Authorization": "", **holds})
    assert reply.status_code == 401
    assert hashlib.sha256(settings_bytes(world)).hexdigest() == before


def craft(world, name, host_dir):  # noqa: F811
    """`name`'s settings as a hand could leave them: sealed, so the store takes it for the console's, with `host_dir` for its one folder."""
    path = world.root / "policy" / "plugins" / name / "settings.json"
    body = json.loads(path.read_text(encoding="utf-8"))["body"]
    path.write_text(policystore.seal({**body, "files": [{"path": "/data", "host_dir": host_dir}]})[0], encoding="utf-8")


def by_hand(world, name, rows):  # noqa: F811
    """`name`'s folders as a hand could leave them, around the route."""
    path = world.root / "policy" / "plugins" / name / "settings.json"
    body = json.loads(path.read_text(encoding="utf-8"))["body"]
    path.write_text(policystore.seal({**body, "files": rows})[0], encoding="utf-8")


@pytest.mark.parametrize("host_dir", ["/srv/\ud800", "/srv/a\x00b", "/" + "a" * 5000], ids=["surrogate", "nul", "too long"])
def test_one_plugins_folder_that_is_not_text_the_broker_can_use_breaks_that_plugins_room_and_no_other(  # noqa: F811
        api, world, stood, fake_docker, fake_bridge, host_dir):
    """The broker resolves every plugin's folders at every start for the nesting rule."""
    world.install("gadgets", **WITH_FILES, settings=settings({"path": "/data", "host_dir": "/srv/theirs"}))
    craft(world, "gadgets", host_dir)
    assert world.store.read("gadgets") is None
    save(api, {"path": "/data", "host_dir": "/srv/docs"}, {"path": "/notes", "host_dir": "/srv/notes"})
    assert binds(fake_docker, start(stood, world, fake_bridge)) == [("/srv/docs", "/data", False), ("/srv/notes", "/notes", True)]
    listed = {row["name"]: row for row in api.get("/api/v1/plugins").json()}
    assert (listed["gadgets"]["state"], listed["gadgets"]["code"]) == ("off", "files_not_whole") and listed["widgets"]["state"] != "off"

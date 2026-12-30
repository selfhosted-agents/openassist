"""`POST /plugins/{name}/folders {host_dir, mode?}` and `DELETE /plugins/{name}/folders?path=`."""

from __future__ import annotations

import hashlib
import importlib

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.plugins.adapters import policystore
from core.plugins.app import roomspec
from core.plugins.ports import FolderList, FolderRefused, Unavailable
from core.plugins.domain import toolspin
from core.plugins.adapters.roomstore import PluginStore
from core.workload.spec import Refused
from core.workload.slots import MANY_MAX
from tests.api.test_plugin_files import CELL_TOKEN, NO_ACCOUNT, TOKEN, TURN, settings, settings_bytes, stored
from tests.doubles import fresh_db
from tests.security.attacks import attack
from tests.plugins import widgets
from tests.plugins.store_room import VALUES, world  # noqa: F401  (the fixture)
from tests.rooms.conftest import TICKET, TRACE, clock, fake_bridge, fake_docker, journal, make_broker, policy, vault  # noqa: F401

slot_routes = importlib.import_module("core.api.v1.plugins_slot")
FOLDERS = "/api/v1/plugins/widgets/folders"


class Looking:
    """What the rooms broker answers when the add route asks whether a folder is there: a list of it by default, or whatever `says` is (an exception is raised)."""

    def __init__(self) -> None:
        self.says: object = None
        self.asked: list[str] = []

    def list(self, path):
        self.asked.append(path)
        if isinstance(self.says, Exception):
            raise self.says
        return self.says or FolderList(path, "/home", (), False, True, False)
SLOT = {"memory": "none", "files": [{"path": "/mnt", "mode": "rw", "many": True}]}
WITH_SLOT = {"capabilities": SLOT, "launch": NO_ACCOUNT}


def client(world, monkeypatch, **install):  # noqa: F811
    for key, value in {"OPENASSIST_API_TOKEN": TOKEN, "OPENASSIST_CELL_TOKEN": CELL_TOKEN, "OPENASSIST_AUDIT_DIR": world.root / "audit"}.items():
        monkeypatch.setenv(key, str(value))
    (world.root / "audit").mkdir()
    monkeypatch.setattr("core.security.turn.check_turn", lambda token, **_kw: (token == TURN, "t-1"))
    fresh_db(world.root / "openassist.db").close()
    world.install(**install)
    made = TestClient(create_app(world.root / "openassist.db"))
    made.headers["Authorization"] = f"Bearer {TOKEN}"
    made.looking = Looking()                                           # the broker's list of a folder, which the add route asks before it saves
    monkeypatch.setattr(slot_routes, "BrokerFolders", lambda: made.looking)
    return made


@pytest.fixture
def api(world, monkeypatch):  # noqa: F811
    return client(world, monkeypatch, **WITH_SLOT, settings=settings())


def add(api, host_dir, **more):
    return api.post(FOLDERS, json={"host_dir": host_dir, **more})


def rows(world):  # noqa: F811
    return [(f.path, f.host_dir, f.mode and f.mode.value) for f in stored(world).settings.files]


def test_a_folder_added_at_the_slot_rearms_the_plugins_watches(api, world, monkeypatch):  # noqa: F811
    """A rule that failed for want of the folder is read at the next pass once it is added, not after its backoff; a refused add rearms nothing."""
    rearmed: list[str] = []
    monkeypatch.setattr(slot_routes, "rearm_rules_of", lambda db, plugin: rearmed.append(plugin))
    assert add(api, "relative/path").status_code == 400
    assert rearmed == []
    assert add(api, "/home/example/Documents").status_code == 200
    assert rearmed == ["widgets"]


def test_a_folder_is_added_at_the_slot_under_a_name_from_its_last_part_and_the_page_lists_it_with_the_slot(api, world):  # noqa: F811
    reply = add(api, "/home/example/Documents")
    assert reply.status_code == 200, reply.text
    assert reply.json() == {"files": [{"path": "/mnt", "mode": "rw", "ceiling": "rw", "host_dir": None, "many": True, "max": MANY_MAX},
                                      {"path": "/mnt/documents", "mode": "rw", "ceiling": "rw", "host_dir": "/home/example/Documents", "slot": "/mnt"}]}
    assert rows(world) == [("/mnt/documents", "/home/example/Documents", None)]
    assert api.get("/api/v1/plugins/widgets").json()["files"] == reply.json()["files"]


def test_a_second_folder_is_kept_beside_the_first_and_a_name_that_is_taken_takes_a_suffix(api, world):  # noqa: F811
    add(api, "/home/example/docs", mode="ro")
    add(api, "/home/other/docs")
    add(api, "/home/third/Docs")
    assert rows(world) == [("/mnt/docs", "/home/example/docs", "ro"), ("/mnt/docs-2", "/home/other/docs", None), ("/mnt/docs-3", "/home/third/Docs", None)]


def test_adding_changes_the_settings_file_and_nothing_else_of_the_plugin(api, world):  # noqa: F811
    folder = world.root / "policy" / "plugins" / "widgets"
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    postures = dict(stored(world).settings.tools)
    assert add(api, "/home/example/docs").status_code == 200
    after = {p.name: p.read_bytes() for p in folder.iterdir()}
    assert after["spec.json"] == before["spec.json"] and after["tools.json"] == before["tools.json"]
    assert after["settings.json"] != before["settings.json"] and dict(stored(world).settings.tools) == postures


def test_a_folder_already_added_is_a_409_and_writes_nothing(api, world):  # noqa: F811
    add(api, "/home/example/docs")
    before = settings_bytes(world)
    reply = add(api, "/home/example/docs")
    assert reply.status_code == 409 and reply.json()["error"] == "already_added" and "/home/example/docs" in reply.json()["detail"]
    assert settings_bytes(world) == before


def test_a_full_slot_is_a_409_that_says_so_and_a_folder_taken_back_makes_room(api, world):  # noqa: F811
    for n in range(MANY_MAX):
        assert add(api, f"/home/example/f{n}").status_code == 200
    before = settings_bytes(world)
    reply = add(api, "/home/example/ninth")
    assert reply.status_code == 409 and reply.json()["error"] == "slot_full", reply.text
    assert f"at most {MANY_MAX}" in reply.json()["detail"] and settings_bytes(world) == before
    assert api.delete(FOLDERS, params={"path": "/mnt/f0"}).status_code == 200
    assert add(api, "/home/example/ninth").status_code == 200


def test_a_plugin_that_declares_no_slot_is_a_409_that_says_to_update_it_and_writes_nothing(world, monkeypatch):  # noqa: F811
    api = client(world, monkeypatch, capabilities={"memory": "none", "files": [{"path": "/data", "mode": "rw"}]}, launch=NO_ACCOUNT,
                 settings=settings({"path": "/data", "host_dir": "/srv/docs"}))
    before = settings_bytes(world)
    reply = add(api, "/home/example/more")
    assert reply.status_code == 409 and reply.json()["error"] == "no_folder_slot", reply.text
    assert "Update it" in reply.json()["detail"] and "more than one" in reply.json()["detail"]
    assert api.delete(FOLDERS, params={"path": "/data"}).status_code == 409
    assert settings_bytes(world) == before


def test_a_plugin_with_no_file_at_all_is_told_the_same(world, monkeypatch):  # noqa: F811
    api = client(world, monkeypatch, settings=settings())
    reply = add(api, "/home/example/more")
    assert reply.status_code == 409 and reply.json()["error"] == "no_folder_slot"


def test_a_mode_wider_than_the_slots_ceiling_is_a_400_and_a_mode_that_is_not_a_mode_is_too(world, monkeypatch):  # noqa: F811
    api = client(world, monkeypatch, capabilities={"memory": "none", "files": [{"path": "/mnt", "mode": "ro", "many": True}]}, launch=NO_ACCOUNT,
                 settings=settings())
    reply = add(api, "/home/example/docs", mode="rw")
    assert reply.status_code == 400 and reply.json()["error"] == "wider_than_declared"
    assert add(api, "/home/example/docs", mode="wide").json()["error"] == "bad_mode"
    assert add(api, "/home/example/docs", mode="ro").status_code == 200
    assert rows(world) == [("/mnt/docs", "/home/example/docs", "ro")]


def test_on_a_high_tier_a_read_write_folder_is_refused_with_the_tiers_sentence_and_an_absent_mode_is_saved_read_only(world, monkeypatch):  # noqa: F811
    api = client(world, monkeypatch, **WITH_SLOT, tier="high", settings=settings())
    reply = add(api, "/home/example/docs", mode="rw")
    assert reply.status_code == 400 and reply.json() == {
        "error": "folder_refused", "detail": "/mnt/docs cannot be read-write: widgets is on the high tier, whose folders are read-only."}
    assert add(api, "/home/example/docs").status_code == 200
    assert rows(world) == [("/mnt/docs", "/home/example/docs", "ro")]


@pytest.mark.parametrize("host_dir", ["srv/docs", "", "/srv/../etc", "/srv/./docs", 7, None, ["/srv/docs"], "/srv/a\x00b", "/srv/a\nb"], ids=lambda value: repr(value))
def test_a_folder_that_is_not_an_absolute_path_the_broker_could_hand_the_engine_is_a_400_and_writes_nothing(api, world, host_dir):  # noqa: F811
    before = settings_bytes(world)
    reply = add(api, host_dir)
    assert reply.status_code == 400 and reply.json()["error"] == "bad_files", reply.text
    assert settings_bytes(world) == before


@pytest.mark.parametrize("body", [None, [], "/srv/docs", {}, {"mode": "ro"}, {"host_dir": "/srv/docs", "path": "/mnt/x"}, {"host_dir": "/srv/docs", "extra": 1}],
                         ids=lambda value: repr(value))
def test_a_body_that_is_not_a_folder_and_a_mode_alone_is_a_400(api, world, body):  # noqa: F811
    before = settings_bytes(world)
    reply = api.post(FOLDERS, json=body)
    assert reply.status_code == 400 and reply.json()["error"] == "bad_folder"
    assert settings_bytes(world) == before


def test_the_settings_route_is_no_way_round_the_slot(api, world):  # noqa: F811
    """Whoever writes the rows, a row at the slot itself or one that is not directly under it is refused, and the cap holds."""
    put = "/api/v1/plugins/widgets/settings"
    for path, error in (("/mnt", "slot_itself"), ("/mnt/a/b", "slot_name"), ("/mnt/Docs", "slot_name"), ("/elsewhere", "unknown_path")):
        reply = api.put(put, json={"files": [{"path": path, "host_dir": "/srv/docs"}]})
        assert reply.status_code == 400 and reply.json()["error"] == error, (path, reply.text)
    over = [{"path": f"/mnt/f{n}", "host_dir": f"/srv/f{n}"} for n in range(MANY_MAX + 1)]
    reply = api.put(put, json={"files": over})
    assert reply.status_code == 409 and reply.json()["error"] == "slot_full"
    assert rows(world) == []


def test_no_plugin_by_that_name_is_a_404_and_one_that_is_off_is_a_409_that_writes_nothing(api, world):  # noqa: F811
    assert api.post("/api/v1/plugins/nobody/folders", json={"host_dir": "/srv/docs"}).status_code == 404
    assert api.delete("/api/v1/plugins/nobody/folders", params={"path": "/mnt/x"}).status_code == 404
    (world.root / "policy" / "plugins" / "widgets" / "tools.json").write_text("{torn")
    reply = add(api, "/srv/docs")
    assert reply.status_code == 409 and reply.json()["error"] == "plugin_off"


def test_an_add_that_lost_a_race_to_another_add_is_made_again_on_what_that_left_and_keeps_both(api, world, monkeypatch):  # noqa: F811
    real, raced = policystore.PolicyStore.flip, []

    def other_tab(self, name, new, *, rev):
        if not raced:       # another tab adds a folder between this add's read and its write
            raced.append(1)
            held = self.read(name)
            real(self, name, held.settings.with_files([{"path": "/mnt/theirs", "host_dir": "/srv/theirs"}]), rev=held.rev)
        return real(self, name, new, rev=rev)

    monkeypatch.setattr(policystore.PolicyStore, "flip", other_tab)
    assert add(api, "/srv/mine").status_code == 200
    assert rows(world) == [("/mnt/mine", "/srv/mine", None), ("/mnt/theirs", "/srv/theirs", None)]


def test_a_folder_is_taken_back_by_its_room_path_and_the_others_stay(api, world):  # noqa: F811
    add(api, "/home/example/a")
    add(api, "/home/example/b", mode="ro")
    reply = api.delete(FOLDERS, params={"path": "/mnt/a"})
    assert reply.status_code == 200
    assert [f["path"] for f in reply.json()["files"]] == ["/mnt", "/mnt/b"]
    assert rows(world) == [("/mnt/b", "/home/example/b", "ro")]


@pytest.mark.parametrize("path", ["/mnt/gone", "/mnt", "/mnt/b/c", "/etc", ""], ids=lambda value: repr(value))
def test_a_path_that_is_not_a_folder_of_the_slot_is_a_404_and_writes_nothing(api, world, path):  # noqa: F811
    add(api, "/home/example/b")
    before = settings_bytes(world)
    reply = api.delete(FOLDERS, params={"path": path})
    assert reply.status_code == 404 and reply.json()["error"] == "no_such_folder"
    assert settings_bytes(world) == before


def test_a_delete_with_no_path_is_refused(api):
    assert api.delete(FOLDERS).status_code in (400, 422)


@pytest.fixture
def stood(world, fake_docker, journal, clock, policy, vault, fake_bridge):  # noqa: F811
    vault.values = {**vault.values, **VALUES}
    fake_docker.holding.add(f"openassist-image:{widgets.DIGEST.removeprefix('sha256:')}")
    return make_broker(fake_docker, journal, clock, policy, vault, bridge=fake_bridge, plugins=PluginStore())


def start(stood, world, fake_bridge):  # noqa: F811
    held = stored(world)
    fake_bridge.pin = toolspin.tools_pin(held.spec.pins.tools)
    return stood.start(roomspec.stored_room(held.spec, held.tools, held.settings).spec.as_request(), TICKET, TRACE)


def binds(fake_docker, room):  # noqa: F811
    return sorted((m["Source"], m["Target"], m["ReadOnly"]) for m in fake_docker.live[f"oa-room-{room}"].kwargs["mounts"] if m["Type"] == "bind")


def test_the_folders_added_are_the_next_starts_mounts_at_the_slot_and_a_slot_with_none_starts_with_none(api, world, stood, fake_docker, fake_bridge):  # noqa: F811
    assert binds(fake_docker, start(stood, world, fake_bridge)) == [], "none until the owner adds one, and that is not a refusal"
    add(api, "/srv/docs")
    add(api, "/srv/notes", mode="ro")
    assert binds(fake_docker, start(stood, world, fake_bridge)) == [("/srv/docs", "/mnt/docs", False), ("/srv/notes", "/mnt/notes", True)]
    api.delete(FOLDERS, params={"path": "/mnt/docs"})
    assert binds(fake_docker, start(stood, world, fake_bridge)) == [("/srv/notes", "/mnt/notes", True)]


def test_a_folder_the_route_saves_and_the_broker_refuses_is_refused_at_the_start_in_its_own_sentence(api, world, stood, fake_docker, fake_bridge, vault):  # noqa: F811
    for host_dir, code in (("/var/lib/docker", "mount_reserved"), ("/var/lib/containerd/x", "mount_reserved"), ("/home/alice/.ssh", "mount_home_private")):
        assert add(api, host_dir).status_code == 200, host_dir
        vault.asked.clear()
        with pytest.raises(Refused) as caught:
            start(stood, world, fake_bridge)
        assert caught.value.code == code, (host_dir, caught.value)
        assert vault.asked == [] and fake_docker.created == [], "nothing was asked and nothing was made"
        api.delete(FOLDERS, params={"path": stored(world).settings.files[0].path})


@pytest.mark.parametrize("holds", [{}, {"Authorization": f"Bearer {CELL_TOKEN}"}, {"Authorization": f"Bearer {TURN}"}],
                         ids=["nothing", "the shared cell token", "a live turn capability"])
def test_nothing_the_agent_holds_adds_or_takes_back_a_folder(api, world, holds):  # noqa: F811
    add(api, "/srv/docs")
    before = hashlib.sha256(settings_bytes(world)).hexdigest()
    bare = TestClient(api.app)
    assert bare.post(FOLDERS, json={"host_dir": "/etc"}, headers={"Authorization": "", **holds}).status_code == 401
    assert bare.delete(FOLDERS, params={"path": "/mnt/docs"}, headers={"Authorization": "", **holds}).status_code == 401
    assert hashlib.sha256(settings_bytes(world)).hexdigest() == before


@pytest.mark.parametrize("host_dir,says", [
    ("/etc", "/etc is at or under /etc, where the system keeps its own files, so no connector is given it."),
    ("/usr/local", "/usr/local is at or under /usr, where the system keeps its own files, so no connector is given it."),
    ("/", "That is the whole disk. Pick a folder inside it: a connector is not given everything."),
    ("/home/alice", "/home/alice is a whole home folder, with private files in it. Pick a folder inside it, such as Documents."),
    ("docs/a", "docs/a is not a full path. Start it with /, as in /home/you/Documents.")])
def test_a_system_folder_a_whole_home_or_a_relative_path_is_refused_in_plain_words_and_nothing_is_saved_or_asked_of_the_broker(api, world, host_dir, says):  # noqa: F811
    before = settings_bytes(world)
    reply = add(api, host_dir)
    assert reply.status_code == 400 and reply.json() == {"error": "bad_files", "detail": says}, reply.text
    assert settings_bytes(world) == before and api.looking.asked == []


def test_a_folder_that_is_not_there_is_refused_before_the_save_and_a_folder_that_is_there_is_saved(api, world):  # noqa: F811
    before = settings_bytes(world)
    api.looking.says = FolderRefused("mount_unreadable", "'/srv/gone' could not be read, so no folder of it is offered")
    reply = add(api, "/srv/gone")
    assert reply.status_code == 400 and reply.json() == {"error": "not_found", "detail": "/srv/gone is not a folder on this computer, or it cannot be read."}
    assert settings_bytes(world) == before
    api.looking.says = None
    assert add(api, "/srv//docs/").status_code == 200 and api.looking.asked[-1] == "/srv/docs"
    assert rows(world) == [("/mnt/docs", "/srv/docs", None)], "saved in its plain form"


def test_a_folder_the_broker_refuses_by_its_own_rule_is_its_sentence_and_nothing_is_saved(api, world):  # noqa: F811
    before = settings_bytes(world)
    api.looking.says = FolderRefused("mount_home_private", "/home/alice/.ssh is a place programs keep their own state")
    reply = add(api, "/home/alice/.ssh")
    assert reply.status_code == 400 and reply.json() == {"error": "mount_home_private", "detail": "/home/alice/.ssh is a place programs keep their own state"}
    assert settings_bytes(world) == before


def test_a_broker_that_cannot_be_asked_does_not_stop_the_save_the_start_judges_the_folder_again(api, world):  # noqa: F811
    api.looking.says = Unavailable("the rooms broker could not be reached")
    assert add(api, "/srv/docs").status_code == 200
    assert rows(world) == [("/mnt/docs", "/srv/docs", None)]


@attack("rt-31")
def test_a_copied_cookie_cannot_widen_a_slot_folder_by_leaving_its_mode_out(api, world, monkeypatch):  # noqa: F811
    """A folder in the slot given read-only, sent back with its mode left out, takes the slot's read-write."""
    from core.api.v1 import _base

    assert add(api, "/srv/docs", mode="ro").status_code == 200
    held = stored(world).settings.file_rows()
    widened = [{key: value for key, value in row.items() if key != "mode"} for row in held]
    monkeypatch.setattr(_base, "proved_session", lambda request: "sid" if request.cookies.get("oa-test") == "c" else "")
    browser = TestClient(api.app)
    browser.cookies.set("oa-test", "c")
    refused = browser.put("/api/v1/plugins/widgets/settings", json={"files": widened},
                          headers={"Authorization": "", "Origin": "http://testserver"})
    assert refused.status_code == 403 and refused.json()["error"] == "presence_required", refused.text
    assert stored(world).settings.file_rows() == held
    # Sending the rows back as they are takes nothing new: no password.
    kept = browser.put("/api/v1/plugins/widgets/settings", json={"files": held},
                       headers={"Authorization": "", "Origin": "http://testserver"})
    assert kept.status_code == 200, kept.text


def test_the_password_prompt_names_only_the_folder_a_save_adds_not_one_already_held(api, world, monkeypatch):  # noqa: F811
    from core.api.v1 import _base

    assert add(api, "/srv/docs", mode="ro").status_code == 200
    held = stored(world).settings.file_rows()
    monkeypatch.setattr(_base, "proved_session", lambda request: "sid" if request.cookies.get("oa-test") == "c" else "")
    browser = TestClient(api.app)
    browser.cookies.set("oa-test", "c")
    asked = browser.put("/api/v1/plugins/widgets/settings", json={"files": [*held, {"path": "/mnt/notes", "host_dir": "/srv/notes", "mode": "ro"}]},
                        headers={"Authorization": "", "Origin": "http://testserver"})
    assert asked.status_code == 403, asked.text
    assert asked.json()["detail"] == "Add the folder /srv/notes for Widgets, read-only"


@attack("rt-31")
def test_the_chats_allow_changes_button_asks_for_the_password_on_a_sheet_that_names_that_folder(api, world, monkeypatch):  # noqa: F811
    """The payload the chat's "Allow changes in <folder>" sends (`folderPayload` in `SystemNotice.tsx`)."""
    from core.api.v1 import _base

    assert add(api, "/home/user/docs").status_code == 200
    assert add(api, "/home/user/notes", mode="ro").status_code == 200
    held = stored(world).settings.file_rows()
    sent = [{"path": row["path"], "host_dir": row["host_dir"]} for row in held]          # the chat's button: every row at the slot's ceiling, `rw`
    assert [row["host_dir"] for row in sent] == ["/home/user/docs", "/home/user/notes"], "the folder already read-write comes first, as before"
    monkeypatch.setattr(_base, "proved_session", lambda request: "sid" if request.cookies.get("oa-test") == "c" else "")
    browser = TestClient(api.app)
    browser.cookies.set("oa-test", "c")
    asked = browser.put("/api/v1/plugins/widgets/settings", json={"files": sent}, headers={"Authorization": "", "Origin": "http://testserver"})
    assert asked.status_code == 403 and asked.json()["error"] == "presence_required", asked.text
    assert asked.json()["detail"] == "Let Widgets change files in /home/user/notes"
    assert stored(world).settings.file_rows() == held

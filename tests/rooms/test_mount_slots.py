"""A folder slot, as the broker reads it: a declared path that takes several of the owner's folders, each at `<slot>/<name>`."""

from __future__ import annotations

import pytest

from core.plugins.adapters import policystore
from core.plugins.adapters.roomstore import PluginStore
from core.rooms.domain import mounts as rules
from core.rooms.domain.mounts import SYSTEM_PLACES, Grant, join, mounts
from core.workload.spec import Refused, Mount
from core.workload.slots import MANY_MAX, clean, folder_name
from tests.plugins.store_room import world  # noqa: F401  (the fixture)
from tests.rooms.conftest import (  # noqa: F401  (the fixtures)
    TICKET, TRACE, clock, fake_bridge, fake_docker, journal, make_broker, policy, start, vault)
from tests.rooms.test_mount_roots import NO_ACCOUNT, RESERVED, binds, go, settings, stood  # noqa: F401
from tests.security.attacks import attack

SLOT = ("/mnt", "rw", True)
SLOT_FILES = {"memory": "none", "files": [{"path": "/mnt", "mode": "rw", "many": True}]}
WITH_SLOT = {"capabilities": SLOT_FILES, "launch": NO_ACCOUNT}


def row(name: str, host: str, mode: str = "") -> tuple[str, str, str]:
    return f"/mnt/{name}", host, mode


def folders(*rows: tuple[str, str, str], declared=(SLOT,), others=None, reserved=RESERVED, **more):
    return mounts("widgets", join(list(declared), list(rows)), others or {}, reserved, **more)


def refused(code: str, *rows: tuple[str, str, str], **more) -> Refused:
    with pytest.raises(Refused) as caught:
        folders(*rows, **more)
    assert caught.value.code == code, caught.value
    return caught.value


@pytest.fixture
def scratch(monkeypatch):
    """pytest's scratch directories are under `/tmp` on Linux, a place no room is given: a test that needs a real directory lifts that one place."""
    monkeypatch.setattr(rules, "SYSTEM_PLACES", tuple(place for place in SYSTEM_PLACES if place != "/tmp"))


@pytest.mark.parametrize("name", ["docs", "a", "my-notes_v2.1", "0", "a" * 64, "-", ".hidden", "..."])
def test_a_clean_name_is_lower_case_letters_digits_dot_underscore_and_dash_from_one_to_sixty_four(name):
    assert clean(name) and folder_name("/mnt", f"/mnt/{name}") == name


@pytest.mark.parametrize("name", ["", ".", "..", "Docs", "a b", "a/b", "a" * 65, "é", "a\n", "a:b", "a\x00"])
def test_anything_else_is_not_a_name(name):
    assert not clean(name) and folder_name("/mnt", f"/mnt/{name}") is None


@pytest.mark.parametrize("path", ["/mnt", "/mnt/", "/mnt//docs", "/mnt/a/b", "/other/docs", "/mntdocs", "/mnt2/docs", "mnt/docs", "/mnt/docs/"])
def test_only_a_name_directly_under_the_slot_is_a_folder_of_it(path):
    assert folder_name("/mnt", path) is None


def test_a_slot_with_no_folder_is_no_grant_and_no_mount_and_no_refusal():
    assert join([SLOT], []) == ()
    assert folders() == ()


def test_two_folders_are_two_mounts_at_the_slot_and_their_names_each_in_the_mode_set_under_the_ceiling():
    assert folders(row("docs", "/srv/docs"), row("notes", "/srv/notes", "ro")) == (Mount("/srv/docs", "/mnt/docs", "rw"), Mount("/srv/notes", "/mnt/notes", "ro"))
    assert join([SLOT], [row("docs", "/srv/docs", "ro")]) == (Grant("/mnt/docs", "rw", "/srv/docs", "ro", "/mnt"),)


def test_a_single_path_beside_a_slot_is_joined_as_ever_and_a_single_path_with_no_row_is_still_unset():
    declared = (SLOT, ("/notes", "ro", False))
    assert folders(row("docs", "/srv/docs"), ("/notes", "/srv/notes", ""), declared=declared) == (
        Mount("/srv/docs", "/mnt/docs", "rw"), Mount("/srv/notes", "/notes", "ro"))
    refused("mount_unset", row("docs", "/srv/docs"), declared=declared)


def test_where_no_slot_is_declared_a_row_for_no_declared_path_is_passed_over_as_it_always_was():
    assert folders(("/data", "/srv/docs", ""), ("/stray", "/srv/x", ""), declared=(("/data", "rw", False),)) == (Mount("/srv/docs", "/data", "rw"),)


@pytest.mark.parametrize("path", ["/mnt", "/mnt/", "/mnt//docs", "/mnt/a/b", "/mnt/Docs", "/mnt/a b", "/mnt/" + "a" * 65, "/mnt/.."])
def test_a_row_at_the_slot_itself_or_not_one_clean_name_directly_under_it_is_refused(path):
    said = refused("mount_slot", (path, "/srv/docs", ""))
    assert path in str(said) and "/mnt" in str(said)


def test_a_slot_holding_more_than_the_cap_is_refused_and_one_at_the_cap_is_given():
    rows = [row(f"f{n}", f"/srv/f{n}") for n in range(MANY_MAX)]
    assert len(folders(*rows)) == MANY_MAX
    said = refused("mount_slot", *rows, row("more", "/srv/more"))
    assert str(MANY_MAX + 1) in str(said) and str(MANY_MAX) in str(said)


def test_two_folders_at_one_place_are_refused():
    refused("mount_slot", row("docs", "/srv/a"), row("docs", "/srv/b"))


def test_a_row_no_declared_path_or_slot_answers_to_is_refused_where_the_plugin_declares_a_slot():
    said = refused("mount_slot", row("docs", "/srv/docs"), ("/elsewhere/docs", "/srv/x", ""))
    assert "/elsewhere/docs" in str(said) and "declared" in str(said)
    refused("mount_slot", ("/mntdocs", "/srv/x", ""))
    refused("mount_slot", ("/mnt2/docs", "/srv/x", ""))


def test_the_check_is_the_brokers_own_whatever_the_grants_say_of_themselves():
    """`mounts` is given grants and not the console's word: a grant that claims a slot is held to it, and one with no ceiling is a row nothing declared."""
    with pytest.raises(Refused) as caught:
        mounts("widgets", [Grant("/mnt/docs/deeper", "rw", "/srv/docs", "", "/mnt")], {}, RESERVED)
    assert caught.value.code == "mount_slot"
    with pytest.raises(Refused) as caught:
        mounts("widgets", [Grant("/elsewhere", "", "/srv/docs")], {}, RESERVED)
    assert caught.value.code == "mount_slot"


@pytest.mark.parametrize(("src", "code"), [
    ("/", "mount_root"), ("/srv//docs", "mount_root"), ("/srv/docs/", "mount_root"), ("/srv/./docs", "mount_root"), ("relative/dir", "mount_root"),
    ("/etc", "mount_system"), ("/etc/ssl", "mount_system"), ("/proc/1/root", "mount_system"), ("/tmp/x", "mount_system"), ("/root/x", "mount_system"),
    ("/var/lib/docker/volumes", "mount_reserved"), ("/var/run/docker.sock", "mount_system"), ("/var", "mount_reserved"), ("/data/workspace", "mount_reserved"),
    ("/var/lib/containerd", "mount_reserved"),
    ("/home/alice/.ssh", "mount_home_private"), ("/home/alice/.config/x", "mount_home_private"), ("/home/alice", "mount_home_private"),
    ("/home", "mount_home_private"),
], ids=lambda value: str(value))
@attack("rt-44")
def test_a_slot_folder_meets_the_source_rules_a_single_folder_does(src, code):
    refused(code, row("docs", src))


def test_a_slot_folder_in_a_hidden_folder_below_a_plain_one_is_the_owners_to_give():
    assert folders(row("git", "/home/alice/code/x/.git")) == (Mount("/home/alice/code/x/.git", "/mnt/git", "rw"),)


def test_on_docker_desktop_a_slot_folder_is_given_only_strictly_inside_the_owners_home_and_not_in_library_or_a_hidden_folder():
    home = ("/Users/alice",)
    assert folders(row("docs", "/Users/alice/Documents"), within=home) == (Mount("/Users/alice/Documents", "/mnt/docs", "rw"),)
    for src, code in [("/Volumes/Backup/x", "mount_outside_home"), ("/Users/alice", "mount_outside_home"), ("/Users/bob/x", "mount_outside_home"),
                      ("/Users/alice/.ssh", "mount_home_private"), ("/Users/alice/Library/Mail", "mount_home_private")]:
        refused(code, row("docs", src), within=home)
    refused("mount_reserved", row("docs", "/Users/alice/Library/Containers/com.docker.docker/Data/x"),
            within=home, reserved=("/Users/alice/Library/Containers/com.docker.docker/Data",))


def test_two_folders_of_one_slot_may_not_nest_and_one_folder_under_two_names_is_one_folder():
    refused("mount_nested", row("a", "/srv/docs"), row("b", "/srv/docs/inner"))
    refused("mount_nested", row("a", "/srv/docs/inner"), row("b", "/srv/docs"))
    assert len(folders(row("a", "/srv/docs"), row("b", "/srv/docs"))) == 2


def test_a_slot_folder_may_not_hold_or_sit_under_another_plugins_folder():
    refused("mount_nested", row("a", "/srv/docs"), others={"gadgets": ("/srv/docs/inner",)})
    refused("mount_nested", row("a", "/srv/docs/inner"), others={"gadgets": ("/srv/docs",)})
    assert folders(row("a", "/srv/mine"), others={"gadgets": ("/srv/docs",)})


def test_a_slot_folder_may_tighten_the_slots_mode_and_never_widen_it():
    ro = (("/mnt", "ro", True),)
    assert folders(row("docs", "/srv/docs", "ro"), declared=ro) == (Mount("/srv/docs", "/mnt/docs", "ro"),)
    assert folders(row("docs", "/srv/docs"), declared=ro) == (Mount("/srv/docs", "/mnt/docs", "ro"),), "no mode set: the widest the connector declared"
    refused("mount_mode_wider", row("docs", "/srv/docs", "rw"), declared=ro)


@pytest.mark.parametrize(("slot", "refuse"), [("/run/secrets", True), ("/gate", True), ("/tmp/creds/token", True), ("/run", False), ("/tmp/creds", False)])
def test_a_slot_folder_may_not_stand_at_above_or_below_where_a_secret_is_laid_out_or_the_gate_is(slot, refuse):
    secret_paths = ("/run/secrets", "/gate", "/tmp/creds/token")
    if not refuse:
        assert folders((f"{slot}/docs", "/srv/docs", ""), declared=((slot, "rw", True),), secret_paths=secret_paths)
        return
    said = refused("mount_destination", (f"{slot}/docs", "/srv/docs", ""), declared=((slot, "rw", True),), secret_paths=secret_paths)
    assert f"{slot}/docs" in str(said)


def slot_grants(fake_plugins, *srcs):
    fake_plugins.grants["time"] = tuple(Grant(f"/mnt/f{n}", "rw", src, "", "/mnt") for n, src in enumerate(srcs))


def test_a_room_is_given_each_folder_of_its_slot_at_its_name_and_the_row_records_them(broker, fake_plugins, fake_docker, journal):
    slot_grants(fake_plugins, "/srv/docs", "/srv/notes")
    room = start(broker)
    assert binds(fake_docker.live[f"oa-room-{room}"]) == [("/srv/docs", "/mnt/f0", False), ("/srv/notes", "/mnt/f1", False)]
    assert journal.get(room).mounts == ("/srv/docs:/mnt/f0:rw", "/srv/notes:/mnt/f1:rw")


def test_a_room_whose_slot_holds_no_folder_starts_with_no_mount(broker, fake_plugins, fake_docker, journal):
    fake_plugins.grants["time"] = ()
    room = start(broker)
    assert binds(fake_docker.live[f"oa-room-{room}"]) == [] and journal.get(room).mounts == ()


@attack("rt-44")
def test_a_slot_folder_that_is_a_link_on_the_host_starts_nothing(broker, fake_plugins, fake_docker, vault, journal):
    """The link look covers every folder of the room, a slot's included: the engine binds wherever the link points."""
    slot_grants(fake_plugins, "/srv/docs", "/srv/docs2/link")
    fake_docker.links.add("/srv/docs2/link")
    with pytest.raises(Refused) as caught:
        start(broker)
    assert caught.value.code == "mount_link" and "/srv/docs2/link" in str(caught.value)
    assert vault.asked == [] and journal.live() == []
    fake_docker.links.clear()
    assert start(broker), "control: the same folders as real ones start"


def rewrite_settings(world, rows, name="widgets"):  # noqa: F811
    """A settings file the console's writer would not have written: the rows replaced in the sealed file, which stays whole."""
    folder = world.root / "policy" / "plugins" / name
    body, _ = policystore.unseal(folder / "settings.json")
    (folder / "settings.json").write_text(policystore.seal({**body, "files": rows})[0], encoding="utf-8")


def test_a_slot_with_no_folder_starts_and_the_room_has_no_mount(stood, world, fake_bridge, fake_docker):  # noqa: F811
    _, room = go(stood, world, fake_bridge, **WITH_SLOT, settings=settings())
    assert binds(fake_docker.live[f"oa-room-{room}"]) == []


def test_two_folders_of_the_slot_are_two_mounts_at_the_slot_and_each_folders_name(stood, world, fake_docker, fake_bridge):  # noqa: F811
    _, room = go(stood, world, fake_bridge, **WITH_SLOT, settings=settings(
        {"path": "/mnt/notes", "host_dir": "/srv/notes", "mode": "ro"}, {"path": "/mnt/docs", "host_dir": "/srv/docs"}))
    assert binds(fake_docker.live[f"oa-room-{room}"]) == [("/srv/docs", "/mnt/docs", False), ("/srv/notes", "/mnt/notes", True)]


def test_a_settings_file_the_console_did_not_write_is_refused_by_the_broker_with_a_code_and_nothing_is_asked(  # noqa: F811
        stood, world, fake_bridge, fake_docker, vault):
    installed, _ = go(stood, world, fake_bridge, **WITH_SLOT, settings=settings({"path": "/mnt/docs", "host_dir": "/srv/docs"}))
    request = installed.spec.as_request()
    asked = len(vault.asked)
    bad = [[{"path": "/mnt", "host_dir": "/srv/docs"}], [{"path": "/mnt/a/b", "host_dir": "/srv/docs"}], [{"path": "/mnt/Docs", "host_dir": "/srv/docs"}],
           [{"path": "/elsewhere", "host_dir": "/srv/docs"}], [{"path": "/mnt/docs", "host_dir": "/srv/a"}, {"path": "/mnt/docs", "host_dir": "/srv/b"}],
           [{"path": f"/mnt/f{n}", "host_dir": f"/srv/f{n}"} for n in range(MANY_MAX + 1)]]
    for rows in bad:
        rewrite_settings(world, rows)
        assert world.store.read("widgets") is not None, "a connector does not go off for a row the broker refuses: the broker is given the chance"
        created = len(fake_docker.created)
        with pytest.raises(Refused) as caught:
            stood.start(request, TICKET, TRACE)
        assert caught.value.code == "mount_slot", rows
        assert len(fake_docker.created) == created and len(vault.asked) == asked, "refused before the engine or the vault is asked"
    rewrite_settings(world, [{"path": "/mnt/docs", "host_dir": "/srv/docs"}])
    assert stood.start(request, TICKET, TRACE), "control: the rows the console writes start"


def test_the_source_rules_bite_a_slot_folder_the_console_saved_and_the_next_start_reads_them_again(stood, world, fake_docker, fake_bridge):  # noqa: F811
    installed, _ = go(stood, world, fake_bridge, **WITH_SLOT, settings=settings({"path": "/mnt/docs", "host_dir": "/srv/docs"}))
    request = installed.spec.as_request()
    for host, code in [("/etc/ssl", "mount_system"), ("/var/lib/docker/volumes", "mount_reserved"), ("/home/alice/.ssh", "mount_home_private")]:
        world.write(**WITH_SLOT, settings=settings({"path": "/mnt/docs", "host_dir": host}))
        with pytest.raises(Refused) as caught:
            stood.start(request, TICKET, TRACE)
        assert caught.value.code == code, host


def test_a_slot_folder_of_one_plugin_holds_another_plugin_off_it_at_the_next_start(stood, world, fake_bridge):  # noqa: F811
    world.install("gadgets", **WITH_SLOT, settings=settings({"path": "/mnt/docs", "host_dir": "/srv/docs/inner"}))
    assert PluginStore().folders()["gadgets"] == ("/srv/docs/inner",)
    with pytest.raises(Refused) as caught:
        go(stood, world, fake_bridge, **WITH_SLOT, settings=settings({"path": "/mnt/docs", "host_dir": "/srv/docs"}))
    assert caught.value.code == "mount_nested"
    _, room = go(stood, world, fake_bridge, **WITH_SLOT, settings=settings({"path": "/mnt/docs", "host_dir": "/srv/mine"}))
    assert room


def test_the_folders_other_plugins_are_held_off_are_the_ones_a_slot_answers_for_and_nothing_a_plugin_did_not_declare(world):  # noqa: F811
    world.install("gadgets", **WITH_SLOT, settings=settings({"path": "/mnt/a", "host_dir": "/srv/a"}, {"path": "/mnt/b", "host_dir": "/srv/b"}))
    assert sorted(PluginStore().folders()["gadgets"]) == ["/srv/a", "/srv/b"]
    rewrite_settings(world, [{"path": "/mnt/a", "host_dir": "/srv/a"}, {"path": "/stray", "host_dir": "/srv/stray"}], "gadgets")
    assert PluginStore().folders()["gadgets"] == ("/srv/a",)

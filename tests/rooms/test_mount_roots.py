"""The folders a room is given: its plugin's declared files joined to the owner's settings, checked at every start."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from core import runtime
from core.plugins.adapters import policystore
from core.plugins.domain import toolspin
from core.plugins.domain.settings import Settings
from core.plugins.domain.workload_spec import FsMode
from core.plugins.adapters.roomstore import PluginStore
from core.rooms.domain import mounts as rules
from core.rooms.domain.mounts import SYSTEM_PLACES, Grant, mounts
from core.workload.spec import Refused, MODES, READ_ONLY, READ_WRITE, Mount, parse
from tests.plugins import widgets
from tests.plugins.store_room import SETTINGS, VALUES, world  # noqa: F401  (the fixture)
from tests.rooms.conftest import TICKET, TRACE, WORKSPACE, binds, derived, make_broker, start
from tests.security.attacks import attack

SOCKET = "/var/run/docker.sock"
RESERVED = (SOCKET, "/var/lib/docker", "/var/lib/docker/volumes/openassist_state/_data", "/data")
OPEN = Grant("/data", "rw", "/srv/docs")


def folders(*grants: Grant, others=None, reserved=RESERVED, **more):
    return mounts("widgets", grants, others or {}, reserved, **more)


def lifted(places, *scratch_dirs):
    """`places` less every one that holds a scratch directory, as written or as it resolves: pytest's base is under `/tmp`, or under `/dev/shm` where a runner keeps its temp dir in memory."""
    held = {str(Path(d)) for d in scratch_dirs} | {os.path.realpath(d) for d in scratch_dirs}
    return tuple(place for place in places if not any(path == place or path.startswith(place + "/") for path in held))


@pytest.fixture
def scratch(monkeypatch, tmp_path):
    """A test that needs a real directory under `tmp_path` lifts the system places that hold it: pytest's base is a place no room is given."""
    monkeypatch.setattr(rules, "SYSTEM_PLACES", lifted(SYSTEM_PLACES, tmp_path))


def test_the_scratch_fixture_lifts_the_place_that_holds_pytests_base_whichever_it_is(tmp_path, scratch):
    assert lifted(SYSTEM_PLACES, "/tmp/pytest-of-ci/pytest-0/t") == tuple(p for p in SYSTEM_PLACES if p != "/tmp")
    assert lifted(SYSTEM_PLACES, "/dev/shm/oa-check-x/pytest-0/t") == tuple(p for p in SYSTEM_PLACES if p != "/dev"), "a TMPDIR in memory"
    assert lifted(SYSTEM_PLACES, "/var/run/user/1000/t") == tuple(p for p in SYSTEM_PLACES if p not in {"/var/run", os.path.realpath("/var/run")}), \
        "as written and as it resolves: /var/run is /run on Linux"
    assert lifted(SYSTEM_PLACES, "/srv/ci/tmp", "/home/ci/tmpfiles") == SYSTEM_PLACES, "a name that only starts like a place holds nothing"
    assert folders(Grant("/data", "rw", str(tmp_path)), reserved=ENGINE_ONLY), "wherever pytest's base is, a folder under it is no system place"


def refused(code, *grants: Grant, **more):
    with pytest.raises(Refused) as caught:
        folders(*grants, **more)
    assert caught.value.code == code, caught.value
    return caught.value


def test_a_declared_path_with_a_folder_is_a_mount_of_that_folder_at_that_path_in_the_mode_the_owner_set_under_the_ceiling():
    assert folders(OPEN) == (Mount("/srv/docs", "/data", "rw"),), "no mode set: the widest the connector declared"
    assert folders(Grant("/data", "rw", "/srv/docs", "ro")) == (Mount("/srv/docs", "/data", "ro"),)
    assert folders(Grant("/data", "ro", "/srv/docs", "ro"), Grant("/in", "ro", "/srv/in")) == (
        Mount("/srv/docs", "/data", "ro"), Mount("/srv/in", "/in", "ro")), "sorted by the path in the room"
    assert folders() == ()
    assert folders(OPEN, Grant("/again", "rw", "/srv/docs")) == (Mount("/srv/docs", "/again", "rw"), Mount("/srv/docs", "/data", "rw")), \
        "one folder at two paths is two mounts"


def test_a_declared_path_with_no_folder_chosen_starts_nothing():
    refused("mount_unset", Grant("/data", "rw"))


@pytest.mark.parametrize("src", ["/", "relative/dir", "", "/srv//docs", "/srv/docs/", "/srv/./docs", "/srv/a/../docs"])
def test_a_folder_that_is_not_an_absolute_normalised_path_other_than_root_is_refused(src):
    refused("mount_unset" if not src else "mount_root", Grant("/data", "rw", src))


@pytest.mark.parametrize("src", ["/var", "/var/lib/docker", "/var/lib/docker/volumes",
                                 "/var/lib/docker/volumes/openassist_state/_data", "/var/lib/docker/volumes/openassist_state/_data/vault",
                                 "/data", "/data/workspace", "/var/lib"], ids=lambda src: src)
@attack("rt-44")
def test_a_folder_that_is_holds_or_sits_under_the_engines_socket_its_data_root_a_volume_or_the_data_directory_is_refused(src):
    """A room could otherwise be given the vault's volume, or the socket, as a folder."""
    refused("mount_reserved", Grant("/data", "rw", src))
    assert folders(Grant("/data", "rw", "/var/runner"), Grant("/in", "rw", "/srv/docs")), "control: neither holds one"


@pytest.mark.parametrize("src", ["/srv/engine/docker.sock", "/srv/engine", "/srv"], ids=lambda src: src)
def test_a_folder_that_is_holds_or_sits_under_a_socket_the_engine_listens_on_is_refused_wherever_it_is(src):
    refused("mount_reserved", Grant("/data", "rw", src), reserved=ENGINE_ONLY)


def test_a_folder_that_resolves_to_a_reserved_place_is_refused_whatever_it_is_called(tmp_path, scratch):
    run = tmp_path / "run"
    run.mkdir()
    (run / "docker.sock").touch()
    (tmp_path / "link").symlink_to(run)
    refused("mount_reserved", Grant("/data", "rw", str(tmp_path / "link")), reserved=(str(run / "docker.sock"),))
    assert folders(Grant("/data", "rw", str(tmp_path / "other")), reserved=(str(run / "docker.sock"),))


#: A socket the system places have nothing to do with, so that only the system rule can refuse the folders below.
ENGINE_ONLY = ("/srv/engine/docker.sock",)


@pytest.mark.parametrize(("src", "place"), [
    ("/proc", "/proc"), ("/proc/2/root", "/proc"), ("/proc/self/root", "/proc"), ("/proc/self/root/var/lib/docker", "/proc"),
    ("/proc/2/root/var/lib/docker", "/proc"), ("//proc", "/proc"), ("///proc/2/root", "/proc"), ("/proc/../proc/2/root", "/proc"),
    ("/srv/../proc/2/root", "/proc"), ("/proc/self/root/..", "/proc"), ("/sys", "/sys"), ("/sys/kernel/debug", "/sys"),
    ("/dev", "/dev"), ("/dev/sda", "/dev"), ("/etc", "/etc"), ("/etc/ssh", "/etc"), ("/home/me/../../etc", "/etc"),
    ("/boot", "/boot"), ("/boot/efi", "/boot"), ("/run", "/run"), ("/run/docker.sock", "/run"), ("/run/user/1000", "/run"),
    ("/var/run", "/var/run"), ("/var/run/docker.sock", "/var/run"), ("/var/run/user/1000", "/var/run"), ("/var/run/containerd", "/var/run"),
    ("/var/lock", "/var/lock"), ("/var/lock/x", "/var/lock"),
    ("/tmp", "/tmp"), ("/tmp/x", "/tmp"), ("/tmp/ssh-agent/agent.1", "/tmp"), ("//tmp", "/tmp"), ("/srv/../tmp/x", "/tmp"), ("/TMP/x", "/tmp"),
    ("/root", "/root"), ("/root/code", "/root"), ("/root/.ssh", "/root"), ("/home/../root/x", "/root"), ("/Root", "/root"),
], ids=lambda value: value)
@attack("rt-44")
def test_a_folder_at_or_under_a_kernel_or_system_place_is_refused_however_it_is_spelt(src, place):
    """`/proc/<pid>/root` is a host process's whole filesystem, and the engine, which resolves it, runs in the host's namespace."""
    said = refused("mount_system", Grant("/data", "rw", src), reserved=ENGINE_ONLY)
    assert f"{place} is" in str(said) or f"{place}," in str(said), "the refusal names the place it met"


@pytest.mark.parametrize("src", ["/var/lib/containerd", "/var/lib/containerd/io.containerd.snapshotter.v1.overlayfs", "/var/lib",
                                 "/var", "/var/lib/containerd/../containerd", "//var/lib/containerd", "/VAR/lib/Containerd/x"], ids=lambda src: src)
@attack("rt-44")
def test_a_folder_that_holds_or_sits_under_containerds_state_is_refused_like_the_engines_data_root(src):
    """containerd keeps the image layers and their snapshots on a Linux host, and the engine does not say where."""
    refused("mount_reserved", Grant("/data", "rw", src), reserved=ENGINE_ONLY)
    for other in ("/var/lib/containerdata", "/srv/containerd", "/var/lib2", "/mnt/var/lib/containerd"):
        assert folders(Grant("/data", "rw", other), reserved=ENGINE_ONLY), other


def test_the_rooms_modes_are_the_plugin_stores():
    assert (READ_ONLY, READ_WRITE) == (FsMode.RO.value, FsMode.RW.value) and MODES == (READ_ONLY, READ_WRITE)


def test_two_spellings_of_one_name_are_one_folder():
    """A macOS disk does not tell `Café` spelt with one code point from the same spelt with two, nor `CAFÉ` from either."""
    nfc, nfd = "/srv/Caf\u00e9", "/srv/Cafe\u0301"
    assert nfc != nfd
    for other in (nfd, nfd.upper(), nfc.upper()):
        refused("mount_nested", Grant("/data", "rw", nfc), others={"gadgets": (other,)})


def test_a_folder_must_be_strictly_inside_every_folder_the_engine_allows():
    home = ("/Users/me",)
    assert folders(Grant("/data", "rw", "/Users/me/Documents"), within=home, reserved=ENGINE_ONLY)
    for src in ("/Users/me", "/Users", "/Users/you", "/Volumes/Macintosh HD", "/Users/you/x", "/"):
        said = refused("mount_outside_home" if src != "/" else "mount_root", Grant("/data", "rw", src), within=home, reserved=ENGINE_ONLY)
        assert "/Users/me" in str(said) or src == "/"
    refused("mount_outside_home", Grant("/data", "rw", "/Users/me/Documents"), within=("/Users/me", "/Users/you"), reserved=ENGINE_ONLY)
    refused("mount_outside_home", Grant("/data", "rw", "/srv/me2/x"), within=("/srv/me",), reserved=ENGINE_ONLY)


HOME = ("/Users/me",)


@pytest.mark.parametrize("src", [
    "/Users/me/.docker", "/Users/me/.docker/cli-plugins", "/Users/me/.ssh", "/Users/me/.ssh/id", "/Users/me/.config", "/Users/me/.config/gh",
    "/Users/me/.local", "/Users/me/.local/share/x", "/Users/me/.anything", "/Users/ME/.SSH", "/Users/me/.Trash", "/Users/me/Library/Mail",
    "/Users/me/library/Keychains", "/Users/me/Library/Application Support/x", "/Users/me/code/../.git", "/Users/me/./.docker",
], ids=lambda src: src)
@attack("rt-44")
def test_inside_a_home_a_hidden_top_level_folder_or_library_and_what_is_under_them_is_refused(src):
    """A room given `~/.docker` can replace a CLI plugin the owner runs, and `~/.ssh`, `~/.config` and `~/Library` hold the owner's keys and the apps' data."""
    said = refused("mount_home_private", Grant("/data", "rw", src), within=HOME, reserved=ENGINE_ONLY)
    assert "hidden folder" in str(said) and "~/.ssh" in str(said) and "~/Library" in str(said), "the sentence says what is kept out"


def test_inside_a_home_a_hidden_folder_below_a_folder_that_is_not_hidden_is_the_owners_to_give():
    for src in ("/Users/me/code/x/.git", "/Users/me/Documents/.notes", "/Users/me/code/.config", "/Users/me/Documents/Library", "/Users/me/Library2",
                "/Users/me/dot.ssh", "/Users/me/Documents/.hidden/more", "/Users/me/Documents"):
        assert folders(Grant("/data", "rw", src), within=HOME, reserved=ENGINE_ONLY) == (Mount(src, "/data", "rw"),), src


@pytest.mark.parametrize("src", [
    "/home/me/.ssh", "/home/me/.ssh/id", "/home/alice/.config/gh", "/home/me/.local/share", "/home/me/.docker", "/home/me/.docker/cli-plugins",
    "/home/me/.git", "/HOME/me/.SSH", "/home/me/.anything", "/home/me/code/../.config",
], ids=lambda src: src)
@attack("rt-44")
def test_where_the_engine_names_no_home_a_hidden_folder_of_any_home_dot_home_user_is_refused(src):
    """The broker, in a container, knows no reliable home on Linux, so the rule is on the places a Linux home is."""
    refused("mount_home_private", Grant("/data", "rw", src), reserved=ENGINE_ONLY)


@pytest.mark.parametrize("src", ["/home", "/home/me", "/HOME/Me", "/home/mé"])
def test_where_the_engine_names_no_home_a_folder_that_is_a_home_or_holds_one_is_refused_because_it_holds_the_private_places(src):
    """`/home/<user>` holds `~/.ssh`, `~/.config` and `~/.docker`, so a home, or a folder that holds one, is refused."""
    said = refused("mount_home_private", Grant("/data", "rw", src), reserved=ENGINE_ONLY)
    assert "home" in str(said) and "~/.ssh" in str(said)
    refused("mount_home_private", Grant("/data", "ro", src), reserved=ENGINE_ONLY)


def test_the_folder_picker_may_walk_through_a_home_it_never_offers_and_nothing_else_is_relaxed():
    for src in ("/home", "/home/me"):
        assert mounts("this folder", [Grant("/browse", "ro", src)], {}, ENGINE_ONLY, listing=True) == (Mount(src, "/browse", "ro"),), src
    for src, code in (("/home/me/.ssh", "mount_home_private"), ("/etc", "mount_system"), ("/", "mount_root")):
        with pytest.raises(Refused) as caught:
            mounts("this folder", [Grant("/browse", "ro", src)], {}, ENGINE_ONLY, listing=True)
        assert caught.value.code == code, src


def test_on_docker_desktop_the_home_and_what_holds_it_are_refused_by_the_rule_that_a_folder_is_strictly_inside_the_home():
    for src in ("/Users/me", "/Users", "/"):
        with pytest.raises(Refused) as caught:
            folders(Grant("/data", "rw", src), within=("/Users/me",), reserved=ENGINE_ONLY)
        assert caught.value.code in ("mount_outside_home", "mount_root"), src
    assert folders(Grant("/data", "rw", "/Users/me/code"), within=("/Users/me",), reserved=ENGINE_ONLY)


def test_where_the_engine_names_no_home_the_rest_of_a_home_and_hidden_folders_elsewhere_are_the_owners_to_give():
    for src in ("/home/me/code/x/.git", "/home/me/Documents", "/home/me/Library", "/home/me/Library/Mail", "/home/me/code", "/srv/docs/.git",
                "/srv/.hidden", "/mnt/disk/.config", "/home/me/dot.ssh", "/home/me/Documents/.notes"):
        assert folders(Grant("/data", "rw", src), reserved=ENGINE_ONLY) == (Mount(src, "/data", "rw"),), src


@attack("rt-44")
def test_a_folder_a_link_points_into_a_hidden_folder_of_the_home_is_refused_where_the_broker_can_resolve_it(tmp_path, scratch):
    home = tmp_path / "me"
    (home / ".ssh").mkdir(parents=True)
    (home / "code").mkdir()
    (home / "code" / "keys").symlink_to(home / ".ssh")
    refused("mount_home_private", Grant("/data", "rw", str(home / "code" / "keys")), within=(str(home),), reserved=ENGINE_ONLY)
    assert folders(Grant("/data", "rw", str(home / "code")), within=(str(home),), reserved=ENGINE_ONLY)


def test_a_folder_that_only_shares_the_start_of_a_system_places_name_is_the_owners_to_give():
    assert SYSTEM_PLACES == ("/proc", "/sys", "/dev", "/etc", "/boot", "/run", "/var/run", "/var/lock", "/tmp", "/root"), \
        "the rule is data in one place"
    for src in ("/home/me/Documents", "/Users/me/Documents", "/srv/docs", "/procure", "/etcetera", "/developer", "/running", "/sysadmin",
                "/bootcamp", "/mnt/dev", "/home/me/etc", "/var/running", "/var/locksmith", "/usr", "/usr/local/share", "/home/me/code",
                "/tmpfiles", "/rooted", "/home/me/tmp", "/home/me/root", "/var/tmp", "/srv/tmp"):
        assert folders(Grant("/data", "rw", src), reserved=ENGINE_ONLY) == (Mount(src, "/data", "rw"),), src


@pytest.mark.parametrize("others", [("/srv/docs/",), ("/srv//docs",), ("/srv/./docs",), ("/srv/x/../docs",), ("/srv/x/..",), ("//srv/docs",)])
@attack("rt-44")
def test_another_plugins_folder_is_compared_by_its_path_components_once_collapsed(others):
    """The store writes the owner's folder as typed; `/srv/docs/` and `/srv//docs` are the folder `/srv/docs`."""
    refused("mount_nested", OPEN, others={"gadgets": others})


@pytest.mark.parametrize("others", [{"gadgets": ("/srv/docs",)}, {"gadgets": ("/srv",)}, {"gadgets": ("/srv/docs/sub",)}])
@attack("rt-44")
def test_a_folder_the_same_as_holding_or_under_another_plugins_is_refused(others):
    """A room given the outer folder can plant a link in it, and the inner folder names the link."""
    refused("mount_nested", OPEN, others=others)
    assert folders(OPEN, others={"gadgets": ("/srv/docs2", "/srv/other")}), "control: a prefix of the name is not a parent"


def test_two_folders_of_one_plugin_may_not_nest_though_one_folder_at_two_paths_is_fine():
    refused("mount_nested", Grant("/a", "rw", "/srv/a"), Grant("/b", "rw", "/srv/a/b"))


def test_one_folder_at_two_paths_of_one_plugin_is_one_folder_whatever_its_spelling():
    """A macOS disk does not tell a composed letter from a decomposed one, nor (on Desktop) `Docs` from `docs`."""
    nfc, nfd = "/srv/Caf\u00e9", "/srv/Cafe\u0301"
    assert nfc != nfd
    assert folders(Grant("/a", "rw", nfc), Grant("/b", "ro", nfd)) == (Mount(nfc, "/a", "rw"), Mount(nfd, "/b", "ro"))
    assert folders(Grant("/a", "rw", nfd), Grant("/b", "rw", nfc.upper()))
    again = folders(Grant("/a", "rw", "/Users/me/Docs"), Grant("/b", "ro", "/Users/ME/docs"), within=("/Users/me",), reserved=ENGINE_ONLY)
    assert again == (Mount("/Users/me/Docs", "/a", "rw"), Mount("/Users/ME/docs", "/b", "ro"))
    refused("mount_nested", Grant("/a", "rw", nfc), Grant("/b", "rw", nfd + "/sub"))


@pytest.mark.parametrize(("ceiling", "mode"), [("ro", "rw")])
def test_a_mode_wider_than_the_one_the_plugin_declared_is_refused(ceiling, mode):
    refused("mount_mode_wider", Grant("/data", ceiling, "/srv/docs", mode))
    assert folders(Grant("/data", "ro", "/srv/docs", "ro")) and folders(Grant("/data", "rw", "/srv/docs", "rw"))


@pytest.mark.parametrize("path", ["/run/secrets", "/run/secrets/token", "/run", "/", "/run/secrets/", "//run/secrets", "/run//secrets/token"])
def test_a_destination_at_above_or_below_where_a_secret_is_laid_out_is_refused(path):
    """A folder bound there would cover the token."""
    refused("mount_destination", Grant(path, "rw", "/srv/docs"))
    assert folders(Grant("/run/other", "rw", "/srv/docs")) and folders(Grant("/data", "rw", "/srv/docs"))
    refused("mount_destination", Grant("/tmp/creds/x", "rw", "/srv/docs"), secret_paths=("/tmp/creds",))


def test_a_room_is_given_its_plugins_folders_and_the_row_records_them(broker, fake_plugins, fake_docker, journal):
    fake_plugins.grants["time"] = (Grant("/w", "rw", WORKSPACE), Grant("/in", "rw", "/srv/in", "ro"))
    room = start(broker)
    assert binds(fake_docker.live[f"oa-room-{room}"]) == [("/srv/in", "/in", True), (WORKSPACE, "/w", False)]
    assert journal.get(room).mounts == ("/srv/in:/in:ro", f"{WORKSPACE}:/w:rw")


@attack("rt-44")
def test_a_start_that_names_a_mount_is_refused_before_anything_is_asked(broker, fake_plugins, fake_docker, journal, vault):
    """rt-44's mount leg: a mount in the posted room is never the room that was ticketed, and the digest does not carry it, so the refusal is the broker's own."""
    fake_plugins.grants["time"] = (Grant("/w", "rw", WORKSPACE),)
    for named in ([{"src": "/etc", "dst": "/e"}], [{"src": WORKSPACE, "dst": "/w", "mode": "rw"}], [{"src": SOCKET, "dst": "/s"}]):
        with pytest.raises(Refused) as caught:
            start(broker, mounts=named)
        assert caught.value.code == "mounts_named"
    assert fake_docker.created == [] and vault.asked == [] and journal.live() == []
    assert start(broker), "control: the same room without the mount starts"


def test_the_digest_of_a_room_is_one_with_a_folder_and_without_one():
    bare, with_folder = derived(), derived(mounts=[{"src": WORKSPACE, "dst": "/w", "mode": "rw"}])
    assert parse(bare).digest() == parse(with_folder).digest() and parse(bare).mounts == () != parse(with_folder).mounts


@attack("rt-44")
def test_an_install_room_gets_no_folder_whatever_its_plugin_declares_and_a_workload_that_is_not_the_specs_digest_none_at_all(
        broker, fake_plugins, fake_docker, journal, vault):
    vault.tools = ()                          # hostd offers an install room no tool
    from core.rooms.ports import Checked

    fake_plugins.grants["time"] = (Grant("/w", "rw", WORKSPACE),)
    fake_plugins.listing["time"] = Checked("ee" * 32, ("true",), {}, key="ab" * 32)
    room = start(broker, workload="ee" * 32, command=["true"])
    assert fake_docker.live[f"oa-room-{room}"].kwargs["mounts"] == [] and journal.get(room).mounts == ()
    with pytest.raises(Refused) as foreign:
        start(broker, workload="dd" * 32)
    assert foreign.value.code == "not_accepted"


def test_the_data_directory_is_reserved_for_a_broker_on_the_host_and_is_no_host_path_for_one_in_a_container(
        broker, fake_plugins, tmp_path, monkeypatch, scratch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path / "data"))
    fake_plugins.grants["time"] = (Grant("/w", "rw", str(tmp_path / "data" / "docs")),)
    monkeypatch.setattr(runtime, "in_container", lambda: False)
    with pytest.raises(Refused) as caught:
        start(broker)
    assert caught.value.code == "mount_reserved"
    monkeypatch.setattr(runtime, "in_container", lambda: True)
    assert start(broker), "in a container `/data` is a volume the engine lists, and a host folder under a path of that name is the owner's"


@attack("rt-44")
def test_a_folder_the_owner_chose_through_proc_starts_nothing_and_nothing_is_asked(broker, fake_plugins, fake_docker, vault, journal):
    fake_plugins.grants["time"] = (Grant("/w", "rw", "/srv/docs"),)
    assert start(broker), "control: a folder of the owner's starts"
    for src in ("/proc/2/root", "/proc/self/root/var/lib/docker", "//proc", "/etc"):
        fake_plugins.grants["time"] = (Grant("/w", "rw", src),)
        before = (len(fake_docker.created), len(vault.asked))
        with pytest.raises(Refused) as caught:
            start(broker)
        assert caught.value.code == "mount_system"
        assert (len(fake_docker.created), len(vault.asked)) == before, "refused before the engine or hostd is asked"


DESKTOP = "unix:///Users/me/Library/Containers/com.docker.docker/Data/docker-cli.sock"


@pytest.fixture
def in_a_container(monkeypatch):
    """The broker of a compose stack, which is where Desktop's engine is reached: its `/data` is a volume, not a path of the host."""
    monkeypatch.setattr(runtime, "in_container", lambda: True)


def on_desktop(fake_docker, address=DESKTOP):
    """What `docker info` says on Docker Desktop: its system, and a label naming the engine's socket on the host."""
    fake_docker.system = "Docker Desktop"
    fake_docker.labels = [f"com.docker.desktop.address={address}"] if address else []


def folder(fake_plugins, src):
    fake_plugins.grants["time"] = (Grant("/w", "rw", src),)


@pytest.mark.parametrize("src", [
    "/Users/me/Library", "/Users/me/Library/Containers", "/Users/me/Library/Containers/com.docker.docker",
    "/Users/me/Library/Containers/com.docker.docker/Data", "/Users/me/Library/Containers/com.docker.docker/Data/vms/0/data",
    "/Users/ME/library", "/Users/Me/library/containers/COM.DOCKER.DOCKER/data",
], ids=lambda src: src)
@pytest.mark.usefixtures("in_a_container")
@attack("rt-44")
def test_on_docker_desktop_a_folder_that_holds_or_sits_under_the_directory_of_the_engines_disk_is_refused(
        broker, fake_plugins, fake_docker, journal, src):
    """The engine's volumes are one file (`Data/vms/0/data/Docker.raw`) on the owner's disk, and Desktop's file sharing ignores the owners of files inside a folder it is given."""
    on_desktop(fake_docker)
    folder(fake_plugins, src)
    with pytest.raises(Refused) as caught:
        start(broker)
    assert caught.value.code == "mount_reserved"
    assert fake_docker.created == [] and journal.live() == []


@pytest.mark.usefixtures("in_a_container")
def test_on_docker_desktop_the_owners_other_folders_mount_unless_the_engines_disk_sits_under_them(broker, fake_plugins, fake_docker):
    on_desktop(fake_docker)
    for src in ("/Users/me/Documents", "/Users/me/Desktop/notes", "/Users/me/Library2", "/Users/me/code/x", "/Users/ME/Documents",
                "/Users/me/code/x/.git", "/Users/me/Documents/.notes"):
        folder(fake_plugins, src)
        room = start(broker)
        assert binds(fake_docker.live[f"oa-room-{room}"]) == [(src, "/w", False)], src
        broker.stop(room)
    on_desktop(fake_docker, MOVED)
    folder(fake_plugins, "/Volumes/External/Users/me/Library")
    with pytest.raises(Refused) as caught:
        start(broker)
    assert caught.value.code == "mount_reserved", "wherever the owner's home is, the folder that holds the engine's disk is refused"


@pytest.mark.parametrize("src", [
    "/Users/me", "/Users", "/users/ME", "/USERS", "/Volumes/Macintosh HD", "/Volumes/Macintosh HD/Users/me", "/Volumes/Macintosh HD/Users/me/Documents", "/Volumes/Renamed/Users/me",
    "/Volumes/Macintosh HD/Users/me/Library/Containers/com.docker.docker/Data/vms/0/data", "/Volumes/data", "/private/tmp",
    "/private/var/folders/x", "/Users/you/x", "/Users/someone", "/Users/you/Documents", "/home/me", "/srv/docs", "/Applications",
], ids=lambda src: src)
@pytest.mark.usefixtures("in_a_container")
@attack("rt-44")
def test_on_docker_desktop_a_folder_is_given_only_strictly_inside_the_owners_home(broker, fake_plugins, fake_docker, journal, src):
    """Every Mac carries `/Volumes/<startup disk> -> /`, which Desktop shares and follows and the broker in its container cannot see, so a deny list cannot name every spelling."""
    on_desktop(fake_docker)
    folder(fake_plugins, src)
    with pytest.raises(Refused) as caught:
        start(broker)
    assert caught.value.code == "mount_outside_home"
    assert "inside your home folder" in str(caught.value) and "/Users/me" in str(caught.value), "the sentence says what is allowed"
    assert str(caught.value).endswith("Choose a folder inside your home folder."), "the sentence ends with what to do, not with the fact that this one is not"
    assert fake_docker.created == [] and journal.live() == []


MOVED = "unix:///Volumes/External/Users/me/Library/Containers/com.docker.docker/Data/docker-cli.sock"
STARTUP = "unix:///Volumes/Macintosh HD/Users/me/Library/Containers/com.docker.docker/Data/docker-cli.sock"


@pytest.mark.parametrize(("address", "home", "outside"), [
    (MOVED, "/Volumes/External/Users/me",
     ["/Volumes/External", "/Volumes/External/Users", "/Volumes/External/Users/you/Documents", "/Volumes/External/Documents", "/Users/me/Documents"]),
    (STARTUP, "/Volumes/Macintosh HD/Users/me",
     ["/Volumes/Macintosh HD", "/Volumes/Macintosh HD/Applications", "/Volumes/Macintosh HD/Users/you/Documents", "/Volumes/Macintosh HD/tmp/x",
      "/Volumes/Macintosh HD/Users", "/Users/me/Documents"]),
], ids=("a home moved to another disk", "a home spelt through the startup disk"))
@pytest.mark.usefixtures("in_a_container")
@attack("rt-44")
def test_on_docker_desktop_the_home_is_what_comes_before_the_known_suffix_of_the_label_and_not_its_first_two_components(
        broker, fake_plugins, fake_docker, journal, address, home, outside):
    """A home moved to an external disk, or a label spelt through `/Volumes/<startup disk>`, is not the disk."""
    on_desktop(fake_docker, address)
    for src in outside:
        folder(fake_plugins, src)
        with pytest.raises(Refused) as caught:
            start(broker)
        assert caught.value.code == "mount_outside_home", src
        assert f"({home})" in str(caught.value), "the sentence names the home"
    assert fake_docker.created == [] and journal.live() == []
    for src, code in ((f"{home}/Library", "mount_reserved"), (f"{home}/.ssh", "mount_home_private"), (f"{home}/Library/Mail", "mount_home_private")):
        folder(fake_plugins, src)
        with pytest.raises(Refused) as inside:
            start(broker)
        assert inside.value.code == code, src
    folder(fake_plugins, f"{home}/Documents")
    room = start(broker)
    assert binds(fake_docker.live[f"oa-room-{room}"]) == [(f"{home}/Documents", "/w", False)]


@pytest.mark.parametrize("src", ["/Users/me/.docker", "/Users/me/.docker/cli-plugins", "/Users/me/.ssh", "/Users/me/.config", "/Users/me/.local",
                                 "/Users/me/.openassist/data", "/Users/ME/.Config", "/Users/me/Library/Mail", "/Users/me/Library/Keychains"],
                         ids=lambda src: src)
@pytest.mark.usefixtures("in_a_container")
@attack("rt-44")
def test_on_docker_desktop_a_hidden_folder_of_the_home_and_library_are_refused_whatever_they_hold(broker, fake_plugins, fake_docker, journal, src):
    on_desktop(fake_docker)
    folder(fake_plugins, src)
    with pytest.raises(Refused) as caught:
        start(broker)
    assert caught.value.code == "mount_home_private"
    assert "hidden folder" in str(caught.value) and repr(src) in str(caught.value), "the sentence names the folder and the rule"
    assert fake_docker.created == [] and journal.live() == []


@pytest.mark.parametrize("src", ["/home/me/.ssh", "/home/me/.config/gh", "/home/me/.local/share", "/home/me/.docker/cli-plugins"], ids=lambda src: src)
@attack("rt-44")
def test_on_a_linux_engine_a_hidden_folder_of_a_home_is_refused_and_one_below_a_plain_folder_mounts(broker, fake_plugins, fake_docker, journal, src):
    folder(fake_plugins, src)
    with pytest.raises(Refused) as caught:
        start(broker)
    assert caught.value.code == "mount_home_private"
    assert fake_docker.created == [] and journal.live() == []
    folder(fake_plugins, "/home/me/code/x/.git")
    room = start(broker)
    assert binds(fake_docker.live[f"oa-room-{room}"]) == [("/home/me/code/x/.git", "/w", False)]


@pytest.mark.parametrize("src", ["/tmp", "/tmp/x", "/root", "/root/work", "/var/lib/containerd", "/var/lib"], ids=lambda src: src)
@attack("rt-44")
def test_on_a_linux_engine_the_places_of_tmp_root_and_containerd_are_refused_before_anything_is_asked(
        broker, fake_plugins, fake_docker, vault, journal, src):
    fake_docker.root = "/mnt/data/docker"
    folder(fake_plugins, src)
    with pytest.raises(Refused) as caught:
        start(broker)
    assert caught.value.code == ("mount_reserved" if "containerd" in src or src == "/var/lib" else "mount_system")
    assert fake_docker.created == [] and vault.asked == [] and journal.live() == []


@pytest.mark.usefixtures("in_a_container")
def test_on_docker_desktop_the_system_places_are_refused_before_the_home_is_asked_about(broker, fake_plugins, fake_docker):
    on_desktop(fake_docker)
    for src in ("/tmp", "/tmp/x", "/etc"):
        folder(fake_plugins, src)
        with pytest.raises(Refused) as caught:
            start(broker)
        assert caught.value.code == "mount_system", src


@pytest.mark.usefixtures("in_a_container")
@attack("rt-44")
def test_on_docker_desktop_every_label_naming_a_socket_is_read_and_one_that_is_unusable_fails_closed(broker, fake_plugins, fake_docker):
    """A label a user put in `daemon.json` ahead of Desktop's own hides nothing: each is read."""
    on_desktop(fake_docker)
    fake_docker.labels = ["com.docker.desktop.address=unix:///Users/you/Library/Containers/com.docker.docker/Data/docker-cli.sock",
                          *fake_docker.labels]
    for src in ("/Users/me/Documents", "/Users/you/Documents"):
        folder(fake_plugins, src)
        with pytest.raises(Refused) as caught:
            start(broker)
        assert caught.value.code == "mount_outside_home", "a folder is inside every home the labels name, and no folder is inside two"
    fake_docker.labels = ["com.docker.desktop.address=unix:///Users/me/elsewhere/Data/docker-cli.sock", *fake_docker.labels[1:]]
    folder(fake_plugins, "/Users/me/Documents")
    with pytest.raises(Refused) as elsewhere:
        start(broker)
    assert elsewhere.value.code == "mount_engine_unknown", "a label of a shape Desktop does not write, put ahead of its own, hides nothing"
    on_desktop(fake_docker)
    assert start(broker), "control: Desktop's own label alone"
    fake_docker.labels = ["com.docker.desktop.address=tcp://x", *fake_docker.labels]
    with pytest.raises(Refused) as unusable:
        start(broker)
    assert unusable.value.code == "mount_engine_unknown"


@pytest.mark.parametrize("address", ["", "tcp://127.0.0.1:2375", "unix://relative/docker-cli.sock", "unix:///", "unix:///docker-cli.sock", "not a url",
                                     "unix://", "unix:///Users/me.sock", "unix:///Users/me/../x/Data/docker-cli.sock",
                                     "unix:///opt/docker/Data/docker-cli.sock", "unix:///Users/me/elsewhere/Data/docker-cli.sock",
                                     "unix:///Users/me/Library/Containers/com.docker.docker/docker-cli.sock",
                                     "unix:///Users/me/Library/Containers/com.docker.docker/Data",
                                     "unix:///Users/me/Library/Containers/com.docker.docker/Data/vms/0/docker-cli.sock",
                                     "unix:///Library/Containers/com.docker.docker/Data/docker-cli.sock",
                                     "unix:///srv/Library/Containers/com.docker.docker/Data/docker-cli.sock",
                                     "unix:///home/me/.docker/desktop/docker-cli.sock",
                                     "unix:///Volumes/Macintosh HD/Library/Containers/com.docker.docker/Data/docker-cli.sock",
                                     "unix:///Volumes/External/Library/Containers/com.docker.docker/Data/docker-cli.sock",
                                     "unix:///Users/me/Documents/Library/Containers/com.docker.docker/Data/docker-cli.sock"],
                         ids=lambda value: value or "no label")
@pytest.mark.usefixtures("in_a_container")
@attack("rt-44")
def test_on_docker_desktop_a_start_with_folders_fails_closed_where_the_engines_directory_is_not_known(
        broker, fake_plugins, fake_docker, journal, address):
    on_desktop(fake_docker, address)
    folder(fake_plugins, "/Users/me/Documents")
    with pytest.raises(Refused) as caught:
        start(broker)
    assert caught.value.code == "mount_engine_unknown"
    assert "Docker Desktop" in str(caught.value) and "cannot" in str(caught.value), "the sentence says why"
    assert fake_docker.created == [] and journal.live() == []
    fake_plugins.grants["time"] = ()
    assert start(broker), "a room with no folder asks nothing of the engine's directory and starts"


def test_an_engine_that_is_not_docker_desktop_needs_no_label(broker, fake_plugins, fake_docker):
    folder(fake_plugins, "/Users/me/Documents")
    assert fake_docker.labels == [] and start(broker)


@pytest.mark.parametrize(("root", "src"), [
    ("/var/lib/docker", "/var"), ("/var/lib/docker", "/var/lib"), ("/var/lib/docker", "/var/lib/docker/overlay2"),
    ("/mnt/data/docker", "/mnt"), ("/mnt/data/docker", "/mnt/data"), ("/mnt/data/docker", "/mnt/data/docker"),
], ids=lambda value: value)
@attack("rt-44")
def test_where_the_engine_keeps_its_data_a_folder_that_holds_it_is_refused_as_well_as_one_inside_it(broker, fake_plugins, fake_docker, root, src):
    fake_docker.root = root
    folder(fake_plugins, src)
    with pytest.raises(Refused) as caught:
        start(broker)
    assert caught.value.code == "mount_reserved"
    folder(fake_plugins, "/mnt/other")
    assert start(broker), "control: a sibling of the engine's data is the owner's"


def test_every_start_asks_for_the_places_and_the_folders_again(broker, fake_plugins, fake_docker):
    fake_plugins.grants["time"] = (Grant("/w", "rw", "/srv/docs"),)
    assert start(broker)
    fake_plugins.grants["time"] = (Grant("/w", "rw", "/var/lib/docker/volumes"),)
    with pytest.raises(Refused) as caught:
        start(broker)
    assert caught.value.code == "mount_reserved"
    fake_plugins.grants["time"] = (Grant("/w", "rw", "/srv/docs"),)
    fake_docker.root = "/srv"
    with pytest.raises(Refused) as moved:
        start(broker)
    assert moved.value.code == "mount_reserved", "the engine's data root is asked for at each start"
    fake_docker.root = "/var/lib/docker"
    fake_docker.volumes.named["openassist_state"] = "/srv/docs"
    with pytest.raises(Refused) as volume:
        start(broker)
    assert volume.value.code == "mount_reserved", "and so is each named volume's mountpoint"


def test_a_folder_the_same_as_another_plugins_in_the_store_refuses_the_next_start(broker, fake_plugins):
    fake_plugins.grants["time"] = (Grant("/w", "rw", "/srv/docs"),)
    fake_plugins.others["gadgets"] = ("/srv/elsewhere",)
    assert start(broker)
    fake_plugins.others["gadgets"] = ("/srv/docs/inner",)
    with pytest.raises(Refused) as caught:
        start(broker)
    assert caught.value.code == "mount_nested"


FILES = {"memory": "none", "files": [{"path": "/data", "mode": "rw"}]}
#: `widgets` holds a typed token, which has no account, so its launch asks for none (`layout.render` refuses a launch that does).
NO_ACCOUNT = {"mcpServers": {"widgets": {**widgets.LAUNCH["mcpServers"]["widgets"], "env": {"WIDGETS_REGION": "eu"}}}}
WITH_FILES = {"capabilities": FILES, "launch": NO_ACCOUNT}


def settings(*rows, tools=None):
    return {**SETTINGS, **({"tools": tools} if tools else {}), "files": list(rows)}


@pytest.fixture
def stood(world, fake_docker, journal, clock, policy, vault, fake_bridge):  # noqa: F811
    vault.values = {**vault.values, **VALUES}
    fake_docker.holding.add(f"openassist-image:{widgets.DIGEST.removeprefix('sha256:')}")
    return make_broker(fake_docker, journal, clock, policy, vault, bridge=fake_bridge, plugins=PluginStore())


def go(stood, world, fake_bridge, **change):  # noqa: F811
    installed = world.install(**change)
    fake_bridge.pin = toolspin.tools_pin(policystore.files().read("widgets").spec.pins.tools)
    return installed, stood.start(installed.spec.as_request(), TICKET, TRACE)


def test_a_declared_file_is_joined_to_the_settings_row_of_its_path_and_a_row_for_no_declared_path_mounts_nothing(
        stood, world, fake_docker, fake_bridge):  # noqa: F811
    _, room = go(stood, world, fake_bridge, **WITH_FILES,
                 settings=settings({"path": "/data", "host_dir": "/srv/docs", "mode": "ro"}, {"path": "/other", "host_dir": "/srv/x"}))
    assert binds(fake_docker.live[f"oa-room-{room}"]) == [("/srv/docs", "/data", True)]


def test_a_changed_settings_file_is_read_again_at_every_start(stood, world, fake_docker, fake_bridge):  # noqa: F811
    installed, _ = go(stood, world, fake_bridge, **WITH_FILES, settings=settings({"path": "/data", "host_dir": "/srv/docs"}))
    world.write(**WITH_FILES, settings=settings({"path": "/data", "host_dir": "/var/lib/docker/volumes"}))
    fake_bridge.pin = toolspin.tools_pin(policystore.files().read("widgets").spec.pins.tools)
    request = installed.spec.as_request()
    with pytest.raises(Refused) as caught:
        stood.start(request, TICKET, TRACE)
    assert caught.value.code == "mount_reserved"
    world.write(**WITH_FILES, settings=settings({"path": "/data", "host_dir": "/srv/other"}))
    room = stood.start(request, TICKET, TRACE)
    assert binds(fake_docker.live[f"oa-room-{room}"]) == [("/srv/other", "/data", False)], "no new ticket and no re-accept"


def test_a_declared_path_with_no_row_in_the_settings_starts_nothing(stood, world, fake_bridge, fake_docker, vault):  # noqa: F811
    with pytest.raises(Refused) as caught:
        go(stood, world, fake_bridge, **WITH_FILES, settings=settings())
    assert caught.value.code == "mount_unset" and fake_docker.created == [] and vault.asked == []


def test_a_mode_wider_than_the_specs_is_refused_by_the_store_at_write_and_read_and_by_the_broker_at_start(
        stood, world, fake_bridge, tmp_path):  # noqa: F811
    ro = {"memory": "none", "files": [{"path": "/data", "mode": "ro"}]}
    wide = settings({"path": "/data", "host_dir": "/srv/docs", "mode": "rw"})
    with pytest.raises(ValueError, match="read-only"):
        world.write(capabilities=ro, settings=wide)
    installed, _ = go(stood, world, fake_bridge, capabilities=ro, launch=NO_ACCOUNT, settings=settings({"path": "/data", "host_dir": "/srv/docs"}))
    with pytest.raises(ValueError, match="read-only"):
        held = world.store.read("widgets")
        world.store.flip("widgets", Settings.from_dict(wide), rev=held.rev)
    narrow = world.store.read("widgets")
    assert narrow is not None and narrow.settings.files[0].mode is None


def test_nested_folders_of_two_installed_plugins_refuse_at_the_next_start(stood, world, fake_bridge):  # noqa: F811
    world.install("gadgets", **WITH_FILES, settings=settings({"path": "/data", "host_dir": "/srv/docs/inner"}))
    with pytest.raises(Refused) as caught:
        go(stood, world, fake_bridge, **WITH_FILES, settings=settings({"path": "/data", "host_dir": "/srv/docs"}))
    assert caught.value.code == "mount_nested"
    world.write(**WITH_FILES, settings=settings({"path": "/data", "host_dir": "/srv/mine"}))
    assert stood.start(world.install(**WITH_FILES, settings=settings({"path": "/data", "host_dir": "/srv/mine"})).spec.as_request(),
                       TICKET, TRACE)


def test_a_plugin_that_is_off_has_no_folders_to_hold_anyone_off(stood, world, fake_bridge):  # noqa: F811
    world.install("gadgets", **WITH_FILES, settings=settings({"path": "/data", "host_dir": "/srv/docs"}))
    (world.root / "policy" / "plugins" / "gadgets" / "spec.json").write_text("{torn")
    _, room = go(stood, world, fake_bridge, **WITH_FILES, settings=settings({"path": "/data", "host_dir": "/srv/docs"}))
    assert room


@pytest.mark.parametrize(("path", "refused"), [("/tmp/creds", True), ("/tmp", True), ("/tmp/creds/token", True), ("/tmp/creds/token/x", True),
                                         ("/tmp/creds/other", False), ("/tmp/work", False)],
                         ids=lambda value: str(value))
def test_a_declared_path_over_the_file_a_secret_is_laid_out_in_starts_nothing(stood, world, fake_bridge, path, refused):  # noqa: F811
    """A folder bound over `/tmp/creds` would cover the token file the room's server reads, so the spec's own layout is what a destination is held off."""
    layout = [{"name": "widgets-token", "kind": "token", "path": "/tmp/creds/token", "template": "raw"}]
    change = dict(secrets=layout, capabilities={"memory": "none", "files": [{"path": path, "mode": "rw"}]}, launch=NO_ACCOUNT,
                  settings=settings({"path": path, "host_dir": "/srv/docs"}))
    if not refused:
        _, room = go(stood, world, fake_bridge, **change)
        assert room
        return
    with pytest.raises(Refused) as caught:
        go(stood, world, fake_bridge, **change)
    assert caught.value.code == "mount_destination"


@pytest.mark.parametrize(("path", "refused"), [("/gate", True), ("/gate/", True), ("//gate", True), ("/gate/busybox", True), ("/gate/x/y", True),
                                         ("/", True), ("/gates", False), ("/gat", False), ("/data/gate", False)],
                         ids=lambda value: str(value))
def test_a_declared_path_at_above_or_below_the_gate_starts_nothing_and_says_it_is_the_gate_s(stood, world, fake_bridge, fake_docker, path,  # noqa: F811
                                                                                          refused):
    """A folder at, above or below `/gate` would cover the busybox of a shell-less image's gate, so the broker refuses it before the engine."""
    change = dict(capabilities={"memory": "none", "files": [{"path": path, "mode": "rw"}]}, launch=NO_ACCOUNT,
                  settings=settings({"path": path, "host_dir": "/srv/docs"}))
    if not refused:
        _, room = go(stood, world, fake_bridge, **change)
        assert room
        return
    with pytest.raises(Refused) as caught:
        go(stood, world, fake_bridge, **change)
    assert caught.value.code == "mount_destination" and "its gate" in str(caught.value), str(caught.value)
    assert fake_docker.created == []

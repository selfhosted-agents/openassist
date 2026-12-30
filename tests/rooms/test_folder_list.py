"""The folder picker lists folder names, and only where a plugin may be given a folder (`domain/folders.py`, `app/browse.py`, `GET /v1/folders`)."""

from __future__ import annotations

import os
import subprocess

import pytest

from core.rooms.domain import folders
from core.rooms.domain.mounts import Grant, mounts
from core.rooms.domain.policy import Policy
from core.workload.spec import Refused, Mount, RoomSpec
from tests.rooms.conftest import GATE_IMAGE

LABEL = "com.docker.desktop.address=unix:///Users/me/Library/Containers/com.docker.docker/Data/docker-cli.sock"


def check_own(spec, image=GATE_IMAGE):
    Policy(gate_image="busybox:other@sha256:" + "9" * 64).check_own(spec, image)


def says(*names: str, code: int = 0):
    return lambda box: (code, b"".join(n.encode() + b"\0" for n in names), b"")


def listed(fake_docker):
    """The one-shots that listed a folder: the broker's busybox running the listing script."""
    return [box for box in fake_docker.created if box.kwargs["command"] == list(folders.COMMAND)]


def test_the_listing_is_one_directory_bound_read_only_and_the_broker_admits_that_spec_and_no_other():
    spec = folders.listing(GATE_IMAGE, "/home/me/docs")
    assert spec.mounts == (Mount("/home/me/docs", "/browse", "ro"),) and spec.network is None and spec.hosts == () and not spec.privileged
    check_own(spec)
    assert folders.is_listing(spec, GATE_IMAGE)
    for other in (RoomSpec(image=GATE_IMAGE, command=("sh", "-c", "ls /"), mounts=spec.mounts),
                  RoomSpec(image=GATE_IMAGE, command=folders.COMMAND, mounts=(Mount("/home/me", "/browse", "rw"),)),
                  RoomSpec(image=GATE_IMAGE, command=folders.COMMAND, mounts=(Mount("/home/me", "/elsewhere", "ro"),)),
                  RoomSpec(image=GATE_IMAGE, command=folders.COMMAND, mounts=(Mount("/", "/browse", "ro"),)),
                  RoomSpec(image=GATE_IMAGE, command=folders.COMMAND, mounts=(Mount("/home/me/../you", "/browse", "ro"),)),
                  RoomSpec(image=GATE_IMAGE, command=folders.COMMAND, mounts=(Mount("a-volume", "/browse", "ro"),)),
                  RoomSpec(image=GATE_IMAGE, command=folders.COMMAND, mounts=(*spec.mounts, Mount("/etc", "/more", "ro"))),
                  RoomSpec(image=GATE_IMAGE, command=folders.COMMAND, mounts=spec.mounts, hosts=("example.org",))):
        assert not folders.is_listing(other, GATE_IMAGE)
        with pytest.raises(Refused):
            check_own(other)
    assert not folders.is_listing(spec, ""), "a broker given no busybox admits no listing"
    assert not folders.is_listing(spec, "busybox:other@sha256:" + "9" * 64), "and only its own image"


def test_a_name_a_page_could_be_confused_by_is_dropped_and_the_rest_come_sorted_ignoring_case():
    said = b"".join(n.encode("utf-8", "surrogatepass") + b"\0" for n in
                    ["b", "A", "a", ".hidden", "..", ".", "", "x/y", "line\nbreak", "bell\x07", "flip‮exe", "zero​width", "Ünï", "with space"]) \
        + b"\xff\xfe\0"
    found, cut = folders.names(said)
    assert found == ("A", "a", "b", "with space", "Ünï") and cut is False


def test_a_name_the_log_cut_in_half_is_not_offered_and_the_cut_is_said():
    printed = b"".join(f"d{n:05}".encode() + b"\0" for n in range(folders.MAX_OUT_BYTES // 7 + 1))[:folders.MAX_OUT_BYTES]
    found, cut = folders.names(printed)
    assert cut is True and found[-1] == "d%05d" % (len(found) - 1) and all(len(n) == 6 for n in found)
    assert folders.names(b"a\0b") == (("a",), False), "a name with no NUL after it was cut, so it is not a folder's name"


def test_a_list_longer_than_the_cap_is_cut_and_says_so():
    found, cut = folders.names(b"".join(f"d{n:04}".encode() + b"\0" for n in range(folders.MAX_FOLDERS + 5)))
    assert len(found) == folders.MAX_FOLDERS and found[0] == "d0000" and cut is True


def test_the_script_prints_the_names_of_folders_only_never_a_file_a_link_or_a_hidden_folder(tmp_path):
    for name in ("a", "B", "with space", ".hidden", "nl\nname"):
        (tmp_path / name).mkdir()
    (tmp_path / "f.txt").write_text("x")
    os.symlink(tmp_path / "a", tmp_path / "link-to-folder")
    os.symlink(tmp_path / "f.txt", tmp_path / "link-to-file")
    script = folders.SCRIPT.replace(folders.BROWSE_DIR, str(tmp_path))
    ran = subprocess.run(["sh", "-c", script], capture_output=True, check=False)
    assert ran.returncode == 0
    assert sorted(ran.stdout.split(b"\0")[:-1]) == sorted([b"B", b"a", b"nl\nname", b"with space"]), "the link to a folder is not offered, nor is a file"
    assert folders.names(ran.stdout)[0] == ("a", "B", "with space"), "and the name with a newline in it is dropped by the reader"
    empty = tmp_path / "empty"
    empty.mkdir()
    assert subprocess.run(["sh", "-c", folders.SCRIPT.replace(folders.BROWSE_DIR, str(empty))], capture_output=True, check=False).stdout == b""
    gone = folders.SCRIPT.replace(folders.BROWSE_DIR, str(tmp_path / "nowhere"))
    assert subprocess.run(["sh", "-c", gone], capture_output=True, check=False).returncode == 2, "a directory it cannot open is not an empty one"


def test_with_no_path_the_picker_starts_at_home_on_linux_and_lists_only_what_the_one_shot_printed(broker, fake_docker):
    fake_docker.run = says("alice", "bob")
    found = broker.folders()
    assert (found.path, found.root, found.folders, found.truncated) == ("/home", "/home", ("alice", "bob"), False)
    assert (found.pickable, found.home) == (False, False), "the start is walked and never given, and on Linux it is not a home"
    (box,) = listed(fake_docker)
    assert [(m["Source"], m["Target"], m["ReadOnly"]) for m in box.kwargs["mounts"]] == [("/home", "/browse", True)]
    assert box.kwargs["image"] == GATE_IMAGE and box.kwargs["network_mode"] == "none" and box.kwargs["read_only"] is True
    assert box.kwargs["user"] == "65520:65520" and box.kwargs["cap_drop"] == ["ALL"] and box.kwargs["privileged"] is False
    assert [b for b in fake_docker.created if b.kwargs["command"][3:4] == ["probe"]] == [], "the start is the root: nothing to look through"


def test_on_linux_a_home_is_walked_into_and_never_offered_as_a_pick_because_it_holds_ssh_config_and_docker(broker, fake_docker):
    """The start `/home` lists the homes so the owner can walk into their own."""
    fake_docker.run = says("Documents", "code")
    home = broker.folders("/home/me")
    assert (home.path, home.folders, home.pickable) == ("/home/me", ("code", "Documents"), False)
    fake_docker.run = says("src")
    inside = broker.folders("/home/me/code")
    assert (inside.folders, inside.pickable) == (("src",), True)
    with pytest.raises(Refused) as caught:
        mounts("widgets", [Grant("/data", "rw", "/home/me")], {}, ())
    assert caught.value.code == "mount_home_private"
    with pytest.raises(Refused) as caught:
        broker.folders("/home/me/.ssh")
    assert caught.value.code == "mount_home_private", "a hidden folder of a home is not walked into either"


def test_a_folder_below_the_start_is_looked_at_for_a_link_first_and_then_listed(broker, fake_docker):
    fake_docker.run = says("src", "notes")
    found = broker.folders("/home/me/code")
    assert (found.path, found.root, found.folders) == ("/home/me/code", "/home", ("notes", "src"))
    assert (found.pickable, found.home) == (True, False)
    probes = [b for b in fake_docker.created if b.kwargs["command"][3:4] == ["probe"]]
    assert len(probes) == 1 and len(listed(fake_docker)) == 1
    assert fake_docker.events.index(f"container.remove {probes[0].name}") < fake_docker.events.index(f"container.create {listed(fake_docker)[0].name}")


@pytest.mark.parametrize("path, code", [("/etc", "mount_system"), ("/etc/ssl", "mount_system"), ("/proc/1/root", "mount_system"), ("/tmp", "mount_system"),
                                        ("/root", "mount_system"), ("/home/me/.ssh", "mount_home_private"), ("/home/me/.config/x", "mount_home_private"),
                                        ("/", "mount_root"), ("/home/", "mount_root"), ("relative", "mount_root"), ("/home/me/../you", "mount_root"),
                                        ("/home/me/a\0b", "mount_root"), ("/home/me/a\nb", "mount_root")])
def test_a_directory_no_plugin_may_be_given_is_not_listed_and_nothing_runs(broker, fake_docker, path, code):
    fake_docker.run = says("secret")
    with pytest.raises(Refused) as caught:
        broker.folders(path)
    assert caught.value.code == code and not str(caught.value).startswith("this folder"), "the sentence is the rule's, said of the folder"
    assert fake_docker.created == [], "refused by its spelling, before the engine is asked anything"


def test_a_folder_that_is_a_link_or_goes_through_one_is_not_listed(broker, fake_docker):
    fake_docker.run = says("passwd")
    fake_docker.links.add("/home/me/docs")
    for path in ("/home/me/docs", "/home/me/docs/deeper"):
        with pytest.raises(Refused) as caught:
            broker.folders(path)
        assert caught.value.code == "mount_link" and "give the real folder" in str(caught.value) and not str(caught.value).startswith("this folder")
    assert listed(fake_docker) == []


def test_a_folder_that_is_not_there_is_not_listed(broker, fake_docker):
    fake_docker.missing.add("/home/me/gone")
    with pytest.raises(Refused) as caught:
        broker.folders("/home/me/gone")
    assert caught.value.code == "mount_missing"


@pytest.mark.parametrize("how", ["exit", "hang", "refused_start"])
def test_a_listing_that_fails_is_an_error_and_never_an_empty_list(broker, fake_docker, how):
    if how == "hang":
        fake_docker.run = None
    elif how == "refused_start":
        fake_docker.refuse_start = True
    else:
        fake_docker.run = says(code=2)
    with pytest.raises(Refused) as caught:
        broker.folders()
    assert caught.value.code in ("mount_unreadable", "mount_unchecked")


def test_a_busybox_that_is_not_held_is_pulled_once_and_the_listing_asked_again_even_at_the_start_where_no_look_came_first(broker, fake_docker):
    """On a fresh engine the picker's default view is a listing with no link look before it, so the listing pulls the image itself."""
    from docker.errors import ImageNotFound

    gone = [True]

    def create():
        if gone:
            gone.clear()
            raise ImageNotFound("no such image")

    fake_docker.while_creating = create
    fake_docker.run = says("alice")
    assert broker.folders().folders == ("alice",)
    assert fake_docker.pulled == [GATE_IMAGE], "the digest in bases.json, pulled because the listing could not start"
    broker.folders()
    assert fake_docker.pulled == [GATE_IMAGE], "held now: not pulled again"


def test_a_busybox_that_cannot_be_had_is_an_error_in_words_and_never_an_empty_list(broker, fake_docker):
    from docker.errors import ImageNotFound

    fake_docker.pull_error = "denied"

    def create():
        raise ImageNotFound("no such image")

    fake_docker.while_creating = create
    with pytest.raises(Refused) as caught:
        broker.folders()
    assert caught.value.code == "mount_unchecked" and "could not look" in str(caught.value)


def test_a_broker_given_no_busybox_lists_nothing(fake_docker, journal, clock, policy, vault):
    from tests.rooms.conftest import make_broker
    broker = make_broker(fake_docker, journal, clock, policy, vault, probe_image="")
    with pytest.raises(Refused) as caught:
        broker.folders()
    assert caught.value.code == "mount_unchecked" and fake_docker.created == []


def test_on_docker_desktop_the_picker_starts_at_the_owners_home_and_offers_neither_library_nor_a_hidden_folder(broker, fake_docker):
    fake_docker.labels = [LABEL]
    fake_docker.run = says("Documents", "Library", "code", "Desktop")
    found = broker.folders()
    assert (found.path, found.root) == ("/Users/me", "/Users/me")
    assert (found.pickable, found.home) == (False, True), "the home is the start: walked, never given"
    assert found.folders == ("code", "Desktop", "Documents"), "`~/Library` holds the engine's disk, and a connector is not given it"
    (box,) = listed(fake_docker)
    assert [m["Source"] for m in box.kwargs["mounts"]] == ["/Users/me"]


@pytest.mark.parametrize("path, code", [("/Users/me/Library", "mount_reserved"), ("/Users/me/Library/Mail", "mount_home_private"), ("/Users/you", "mount_outside_home"),
                                        ("/Volumes", "mount_outside_home"), ("/Users", "mount_outside_home"), ("/Users/me/.ssh", "mount_home_private")])
def test_on_docker_desktop_a_directory_outside_the_home_or_in_its_private_places_is_not_listed(broker, fake_docker, path, code):
    fake_docker.labels = [LABEL]
    with pytest.raises(Refused) as caught:
        broker.folders(path)
    assert caught.value.code == code
    assert fake_docker.created == []


@pytest.mark.parametrize("path", ["/home/me/docker-data", "/home/me/docker-data/overlay2", "/home/me"])
def test_the_engines_own_places_and_the_folders_that_hold_them_are_not_listed(broker, fake_docker, path):
    fake_docker.root = "/home/me/docker-data"
    fake_docker.run = says("overlay2", "volumes")
    with pytest.raises(Refused) as caught:
        broker.folders(path)
    assert caught.value.code == "mount_reserved" and fake_docker.created == []
    assert broker.folders("/home/you").folders == ("overlay2", "volumes"), "control: a folder that holds none of them is listed"


def test_a_folder_the_look_cannot_enter_says_who_looks_and_the_narrow_fix(broker, fake_docker):
    """Ubuntu 24.04 makes a home folder 0750: the look's user is neither its owner nor in its group."""
    from core.rooms.adapters.recipe import ROOM_USER

    assert ROOM_USER == f"{folders.LOOKS_AS}:{folders.LOOKS_AS}", "the sentence names the user the look really runs as"
    fake_docker.run = says(code=2)
    with pytest.raises(Refused) as caught:
        broker.folders()
    said = str(caught.value)
    assert caught.value.code == "mount_unreadable" and "On Linux: connectors look as user 65520" in said
    assert "sudo setfacl -m u:65520:rx /home" in said and "sudo apt install acl" in said and "(mode 0700) stay closed" in said
    assert "every account" in said and len(said) <= 600, "ApiError cuts a message at SAID_MAX (600) characters"


def test_on_docker_desktop_a_folder_that_cannot_be_read_names_file_sharing_and_privacy_not_unix_groups(broker, fake_docker):
    """Docker Desktop's file share ignores the uid: the cause there is a folder not shared with Docker, or macOS privacy, and setfacl is not a Mac command."""
    fake_docker.labels = [LABEL]
    fake_docker.run = says(code=2)
    with pytest.raises(Refused) as caught:
        broker.folders()
    said = str(caught.value)
    assert said.startswith("'/Users/me' could not be read, so no folder of it is offered.")
    assert "File sharing" in said and "Privacy & Security" in said
    assert "setfacl" not in said and "65520" not in said and "On Linux" not in said


@pytest.mark.parametrize("system", ["OrbStack", "orbstack"])
def test_on_orbstack_a_folder_that_cannot_be_read_gets_the_mac_advice_not_the_linux_one(broker, fake_docker, system):
    """OrbStack on a Mac names no home (no Desktop label), but its file share ignores the uid as Desktop's does."""
    fake_docker.system = system
    fake_docker.run = says(code=2)
    with pytest.raises(Refused) as caught:
        broker.folders()
    said = str(caught.value)
    assert caught.value.code == "mount_unreadable" and "Privacy & Security" in said
    assert "setfacl" not in said and "65520" not in said and "On Linux" not in said

"""A room whose image has no /bin/sh starts its server behind the gate of the `roomgate` volume (`docs/specs/plugins.md`)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
from dataclasses import replace

import pytest

from core.rooms.adapters import engine as engine_mod
from core.rooms.adapters.engine import DockerEngine
from core.rooms.adapters.journal import SqliteJournal
from core.rooms.app.broker import Broker
from core.rooms.domain import gate, roomgate
from core.workload import layout
from core.rooms.domain.image import parse_bases
from core.rooms.domain.policy import PINNED_IMAGE, Policy
from core.workload.spec import Refused, SECRETS_DIR, Mount, RoomSpec
from core.rooms.ports import EngineError
from tests.rooms.conftest import GATE_IMAGE, NEXT_GATE_IMAGE, OCI, OWNER, PLUGIN, PYPI, REPO, lock_room_says, start, wiring
from tests.rooms.fakes import KEY, stat
from tests.rooms.test_secret_files import PAT_START, TOKEN, started, tar_of

#: `roomgate-` and the first twelve hex of the digest the busybox is pinned by (`conftest.GATE_IMAGE`).
VOLUME = "roomgate-" + "6" * 12
SERVER_DIGEST = "sha256:" + "5" * 64
SERVER = {"kind": "oci", "ref": "example/server", "digest": SERVER_DIGEST}
SERVER_REF = f"example/server@{SERVER_DIGEST}"
SERVER_KEY = "5" * 64
ENTRYPOINT = ["/server/github-mcp-server"]
PAT = [layout.Place("pat", "token", var="API_TOKEN")]
OK = (0, b"", b"")
DIRECTORY = 1 << 31


def ok(_box):
    return OK


@pytest.fixture
def server(images, fake_docker, fake_plugins):
    """A shell-less image as the console's pull leaves it, and the plugin that runs it."""
    fake_docker.files[SERVER_REF] = {}
    fake_docker.configs[SERVER_REF] = {"Entrypoint": ENTRYPOINT, "Cmd": ["stdio"]}
    fake_docker.run = ok
    fake_plugins.keys[PLUGIN] = SERVER_KEY
    return images.create(SERVER)


def the_fill(fake_docker):
    return [box for box in fake_docker.created if box.kwargs["image"] == GATE_IMAGE]


def test_a_shell_less_image_starts_behind_the_busybox_of_the_gate_volume_and_its_entrypoint_comes_after_the_gate(
        broker, vault, fake_docker, server):
    box = started(broker, vault, fake_docker, PAT_START, places=PAT, pat=TOKEN)

    mounts = {m["Target"]: m for m in box.kwargs["mounts"]}
    assert set(mounts) == {SECRETS_DIR, roomgate.GATE_DIR}
    held = mounts[roomgate.GATE_DIR]
    assert (held["Type"], held["Source"], held["ReadOnly"]) == ("volume", VOLUME, True), "the gate is read-only to every room"
    assert held["VolumeOptions"]["NoCopy"] is True, "an image's own /gate is never copied into the volume"
    assert box.kwargs["entrypoint"] == [roomgate.BUSYBOX, "sh", "-c", gate.BUSYBOX_GATE, "--"]
    assert box.kwargs["command"] == [*ENTRYPOINT, "serve"], "the image's Entrypoint, then the spec's command (which replaces its Cmd)"
    made = tar_of(box.archive)
    assert list(made) == ["pat", engine_mod.EXPORTS, engine_mod.READY] and made["pat"][3] == TOKEN, "the files are the renderer's, as ever"
    assert TOKEN not in json.dumps(box.kwargs, default=str)


def test_a_shell_less_image_whose_only_file_is_the_pinned_certificate_starts_behind_the_gate_too(broker, fake_docker, server):
    """A room with a CA to trust and no secret still has a file for the gate to wait on: the trust file is added before the gate is decided, so the entrypoint is the busybox's."""
    from tests.rooms.test_lan_ca import SURE

    room = start(broker, lan=[SURE])
    box = fake_docker.live[f"oa-room-{room}"]
    assert box.kwargs["entrypoint"] == [roomgate.BUSYBOX, "sh", "-c", gate.BUSYBOX_GATE, "--"]
    assert {m["Target"] for m in box.kwargs["mounts"]} >= {roomgate.GATE_DIR}


def test_the_image_s_cmd_follows_its_entrypoint_unless_the_spec_names_a_command(fake_docker, server):
    engine = DockerEngine(client=fake_docker, owner=OWNER, gate_image=GATE_IMAGE)
    delivery = replace(layout.render(PAT, {"pat": TOKEN}, {}), busybox=True)

    engine.start("0000000000000009", RoomSpec(image=server.image, command=()), delivery)
    engine.start("000000000000000a", RoomSpec(image=server.image, command=("other",)), delivery)

    assert [box.kwargs["command"] for box in fake_docker.created[-2:]] == [[*ENTRYPOINT, "stdio"], [*ENTRYPOINT, "other"]]


@pytest.mark.parametrize(("entrypoint", "cmd", "given", "argv"), [
    (["/e"], ["c"], [], ["/e", "c"]), (["/e"], ["c"], ["x"], ["/e", "x"]), ([], ["c"], [], ["c"]), ([], ["c"], ["x"], ["x"]),
    (["/e", "-a"], [], ["x"], ["/e", "-a", "x"]), (["/e"], [], [], ["/e"])])
def test_what_runs_after_the_gate_is_what_the_engine_would_have_run_without_it(entrypoint, cmd, given, argv):
    assert gate.command({"Entrypoint": entrypoint, "Cmd": cmd}, tuple(given)) == argv
    assert gate.command({}, tuple(given)) == given, "an image that says nothing is run as the spec says"


def test_a_room_with_a_shell_keeps_its_own_shell_and_gets_no_gate_volume(images, broker, vault, fake_docker, fake_plugins):
    fake_docker.configs[f"{OCI['ref']}@{OCI['digest']}"] = {"Entrypoint": ["/app/run"]}
    fake_docker.run = ok
    made = images.create(OCI)
    fake_plugins.keys[PLUGIN] = made.digest.removeprefix("sha256:")

    box = started(broker, vault, fake_docker, PAT_START, places=PAT, pat=TOKEN)

    assert box.kwargs["entrypoint"] == [gate.SHELL, "-c", gate.GATE, "--"]
    assert box.kwargs["command"] == ["/app/run", "serve"], "the same rule: the image's Entrypoint comes after the gate, whichever runs it"
    assert [m["Target"] for m in box.kwargs["mounts"]] == [SECRETS_DIR]
    assert VOLUME not in json.dumps(box.kwargs, default=str)
    assert the_fill(fake_docker) == [] and GATE_IMAGE not in fake_docker.pulled, "nothing needed the gate, so nothing filled it"


def test_a_shell_less_room_that_holds_no_secret_file_runs_the_images_own_entrypoint_with_no_gate(broker, fake_docker, server):
    room = start(broker)

    box = fake_docker.live[f"oa-room-{room}"]
    assert "entrypoint" not in box.kwargs and box.kwargs["command"] == ["true"], "the engine joins the image's Entrypoint to it itself"
    assert [m["Target"] for m in box.kwargs["mounts"]] == [] and VOLUME not in json.dumps(box.kwargs, default=str)


def test_an_image_the_broker_never_looked_in_is_run_by_its_own_shell_as_before(broker, vault, fake_docker, journal):
    box = started(broker, vault, fake_docker, PAT_START, places=PAT, pat=TOKEN)

    assert journal.has_shell(KEY) is None
    assert box.kwargs["entrypoint"][:2] == [gate.SHELL, "-c"] and roomgate.GATE_DIR not in {m["Target"] for m in box.kwargs["mounts"]}


def test_a_stop_leaves_the_gate_volume_and_removes_the_rooms_own(broker, vault, fake_docker, server):
    vault.layout, vault.values["pat"] = tuple(PAT), TOKEN
    room = broker.start(PAT_START, "ticket", "turn-1")
    assert len(fake_docker.volumes) == 1

    broker.stop(room)

    assert fake_docker.volumes == set() and fake_docker.live == {}, "the gate is a named volume: it is the engine's, not the room's"


def test_an_image_is_shell_less_when_the_broker_finds_no_executable_bin_sh_in_it_whatever_its_labels_say(images, fake_docker, journal):
    fake_docker.files[SERVER_REF] = {}
    fake_docker.configs[SERVER_REF] = {"Labels": {"shell": "true", "io.openassist.shell": "/bin/sh", "org.opencontainers.image.title": "bash"}}
    fake_docker.run = ok

    images.create(SERVER)

    assert journal.has_shell(SERVER_KEY) is False


def test_an_image_has_a_shell_when_the_broker_finds_one_whatever_its_labels_say(images, fake_docker, journal):
    fake_docker.configs[f"{OCI['ref']}@{OCI['digest']}"] = {"Labels": {"shell": "false", "distroless": "true", "io.openassist.shell": "none"}}

    images.create(OCI)

    assert journal.has_shell(OCI["digest"].removeprefix("sha256:")) is True


def test_the_probe_is_a_container_that_is_made_and_never_started_and_it_is_gone_after(images, fake_docker):
    fake_docker.files[SERVER_REF] = {}
    fake_docker.run = ok
    images.create(SERVER)

    probe = fake_docker.created[0]
    assert probe.kwargs["network_mode"] == "none" and f"container.stat {probe.name} /bin/sh" in fake_docker.events
    assert f"container.start {probe.name}" not in fake_docker.events, "no code of the image runs to find out whether it has a shell"
    assert probe.name not in fake_docker.live and probe.name in fake_docker.removed_with_volumes, "an image's own VOLUME is not left behind"


@pytest.mark.parametrize(("files", "has"), [
    ({"/bin/sh": stat()}, True),
    ({"/bin/sh": stat(link="/bin/busybox"), "/bin/busybox": stat()}, True),
    ({"/bin/sh": stat(link="/usr/bin/dash"), "/usr/bin/dash": stat()}, True),
    ({"/bin/sh": stat(link="/bin/a"), "/bin/a": stat(link="/bin/b"), "/bin/b": stat()}, True),
    ({"/bin/sh": stat(link="dash"), "/bin/dash": stat()}, True),
    ({"/bin/sh": stat(link="../usr/bin/dash"), "/usr/bin/dash": stat()}, True),
    ({"/bin/sh": stat(link="./dash"), "/bin/dash": stat()}, True),
    ({"/bin/sh": stat(link="a"), "/bin/a": stat(link="../usr/bin/dash"), "/usr/bin/dash": stat()}, True),
    ({"/bin/sh": stat(link="dash")}, False),
    ({"/bin/sh": stat(link="a"), "/bin/a": stat(link="sh")}, False),
    ({"/bin/sh": stat(link="sh")}, False),
    ({"/bin/sh": stat(link="/bin/busybox")}, False),
    ({"/bin/sh": stat(0o644)}, False),
    ({"/bin/sh": stat(DIRECTORY | 0o755)}, False),
    ({"/bin/sh": stat(link="/bin/a"), "/bin/a": stat(link="/bin/sh")}, False),
    ({"/bin/sh": stat(link="/bin/busybox"), "/bin/busybox": stat(DIRECTORY | 0o755)}, False),
    ({"/usr/bin/sh": stat()}, False),
    ({}, False)])
def test_an_image_has_a_shell_only_if_bin_sh_is_an_executable_file_once_its_links_are_followed(fake_docker, files, has):
    fake_docker.files[SERVER_REF] = files
    image = fake_docker.images.pull(SERVER_REF)

    assert DockerEngine(client=fake_docker, owner=OWNER).has_shell(image.id) is has
    assert fake_docker.live == {}


def asked_for(files, stat_of_nothing=None):
    """`shell_in` over a dict of stats: whether it found a shell, and every path it asked the image about, in order."""
    asked = []

    def stat_of(path):
        asked.append(path)
        return files.get(path, stat_of_nothing)

    return gate.shell_in(stat_of), asked


def test_a_relative_link_is_read_from_the_directory_the_link_is_in_and_never_from_the_root():
    found, asked = asked_for({"/bin/sh": stat(link="dash"), "/bin/dash": stat()})
    assert found and asked == ["/bin/sh", "/bin/dash"], "Debian's /bin/sh -> dash is /bin/dash, not /dash"
    found, asked = asked_for({"/bin/sh": stat(link="../usr/bin/dash"), "/usr/bin/dash": stat()})
    assert found and asked == ["/bin/sh", "/usr/bin/dash"], "and the dots are taken out before the engine is asked"
    found, asked = asked_for({"/usr/bin/dash": stat(), "/bin/sh": stat(link="/usr/bin/./../bin/dash")})
    assert found and asked == ["/bin/sh", "/usr/bin/dash"], "an absolute target is cleaned the same way"


@pytest.mark.parametrize("target", ["../../../../usr/bin/dash", "/../../usr/bin/dash", "../../..", "/.."])
def test_a_link_that_climbs_above_the_root_stays_inside_the_image(target):
    """At the root `..` is the root, as the kernel reads it: no path the engine is asked about is outside the image or holds a dot-dot."""
    found, asked = asked_for({"/bin/sh": stat(link=target), "/usr/bin/dash": stat()})

    assert found is target.endswith("usr/bin/dash")
    assert all(path.startswith("/") and ".." not in path.split("/") and "." not in path.split("/") for path in asked), asked
    assert asked[1] in ("/usr/bin/dash", "/")


def test_a_loop_of_links_is_followed_a_bounded_number_of_times_and_is_no_shell():
    loop = {"/bin/sh": stat(link="a"), "/bin/a": stat(link="b"), "/bin/b": stat(link="a")}

    found, asked = asked_for(loop)

    assert not found and len(asked) <= gate.MAX_LINKS + 1
    chain = {f"/l/{n}": stat(link=f"{n + 1}") for n in range(gate.MAX_LINKS + 3)} | {"/bin/sh": stat(link="/l/0")}
    found, asked = asked_for(chain)
    assert not found and len(asked) == gate.MAX_LINKS + 1, "a chain longer than the bound is refused, not followed to its end"


def test_an_engine_that_cannot_answer_is_an_error_and_not_a_no(fake_docker):
    fake_docker.failing.add("container.create anonymous-0")
    image = fake_docker.images.pull(SERVER_REF)

    with pytest.raises(EngineError):
        DockerEngine(client=fake_docker, owner=OWNER).has_shell(image.id)


def test_what_the_broker_found_is_kept_in_its_own_journal_for_every_kind_and_forgotten_with_the_image(images, fake_docker, journal, tmp_path):
    fake_docker.files[SERVER_REF] = {}
    fake_docker.run = ok
    images.create(SERVER)
    images.create(OCI)

    assert SqliteJournal(tmp_path / "rooms").has_shell(SERVER_KEY) is False, "the row outlives the broker that wrote it"
    assert journal.has_shell(OCI["digest"].removeprefix("sha256:")) is True and journal.has_shell("f" * 64) is None

    images.remove(SERVER_KEY)

    assert journal.has_shell(SERVER_KEY) is None and journal.has_shell(OCI["digest"].removeprefix("sha256:")) is True


def test_a_built_image_is_looked_in_too(images, fake_docker, journal):
    fake_docker.run = lock_room_says()

    made = images.create(PYPI)

    assert journal.has_shell(made.tree) is True and the_fill(fake_docker) == []


def test_pulling_a_shell_less_image_fills_the_gate_volume_with_the_pinned_busybox_through_the_one_shot_door(images, fake_docker, journal):
    fake_docker.files[SERVER_REF] = {}
    fake_docker.run = ok

    images.create(SERVER)

    assert GATE_IMAGE in fake_docker.pulled, "the busybox is local before the one-shot starts, by its digest"
    (fill,) = the_fill(fake_docker)
    assert fill.kwargs["command"] == list(roomgate.FILL_COMMAND)
    (mount,) = fill.kwargs["mounts"]
    assert (mount["Type"], mount["Source"], mount["Target"], mount["ReadOnly"]) == ("volume", VOLUME, roomgate.FILL_DIR, False)
    assert "tmpfs" not in fill.kwargs, "the volume stands where the room's /tmp would be: its root takes the image's /tmp mode, so uid 65520 may write it"
    assert fill.kwargs["network_mode"] == "none" and fill.kwargs["user"] == "65520:65520" and fill.kwargs["read_only"] is True
    row = journal.get("0000000000000001")
    assert (row.plugin, row.image, row.mounts, row.hosts) == ("", GATE_IMAGE, (f"{VOLUME}:{roomgate.FILL_DIR}:rw",), ())
    assert row.stopped is not None and row.exit_code == 0 and journal.live() == [], "an audited room of the broker's own, removed after"
    assert fill.name not in fake_docker.live


def test_the_gate_volume_is_writable_by_the_fill_and_mounted_read_only_by_every_room(broker, vault, fake_docker, server):
    started(broker, vault, fake_docker, PAT_START, places=PAT, pat=TOKEN)

    seen = [(box.name, m["ReadOnly"]) for box in fake_docker.created for m in box.kwargs.get("mounts", ()) if m.get("Source") == VOLUME]

    assert [read_only for _, read_only in seen] == [False, True], "the fill, then the room: no other room mounts it"


def test_a_failed_fill_fails_the_create_and_a_second_create_fills_it(images, fake_docker, journal):
    fake_docker.files[SERVER_REF] = {}
    fake_docker.run = lambda box: (1, b"", b"cp: write error: No space left on device")

    with pytest.raises(EngineError, match="exited 1.*No space left"):
        images.create(SERVER)

    assert journal.live() == [] and the_fill(fake_docker)[0].name not in fake_docker.live, "the one-shot is removed whatever it said"
    fake_docker.run = ok
    images.create(SERVER)
    assert len(the_fill(fake_docker)) == 2


def test_only_the_fill_may_mount_a_volume_in_a_room_of_the_brokers_own():
    policy = Policy(gate_image=GATE_IMAGE)
    fill = roomgate.fill(GATE_IMAGE)
    policy.check_own(fill)

    for change in ({"command": ("sh", "-c", "cat /tmp/x")}, {"hosts": ("example.org",)}, {"env": {"A": "1"}},
                   {"mounts": (Mount(VOLUME, roomgate.GATE_DIR, "rw"),)}, {"mounts": (Mount(VOLUME, roomgate.FILL_DIR, "ro"),)},
                   {"mounts": (Mount("somevolume", roomgate.FILL_DIR, "rw"),)}, {"mounts": (*fill.mounts, Mount("/srv/x", "/x", "ro"))},
                   {"mounts": (Mount("/srv/declared", "/data"),)}):
        with pytest.raises(Refused) as refused:
            policy.check_own(RoomSpec(**{**fill.__dict__, **change}))
        assert refused.value.code == "own_has_mounts", change


#: Pinned by digest, as a one-shot with egress must be, and not the busybox `bases.json` names.
OTHER_PINNED = "example/other@sha256:" + "8" * 64


@pytest.mark.parametrize("spec", [
    replace(roomgate.fill(GATE_IMAGE), image=OTHER_PINNED), roomgate.fill(NEXT_GATE_IMAGE), roomgate.fill(OTHER_PINNED),
    replace(roomgate.fill(GATE_IMAGE), image=GATE_IMAGE.replace("1.37.0-musl", "1.37.0-glibc"))], ids=["gate-volume", "next-pin", "next-volume", "tag"])
def test_the_fill_is_the_busybox_bases_json_names_at_its_pin_and_no_other_pinned_image_may_mount_the_gate_volume(spec, broker, fake_docker):
    with pytest.raises(Refused) as refused:
        broker.run_once(spec, 5.0, 100)

    assert refused.value.code == "own_has_mounts" and fake_docker.created == []
    assert not roomgate.is_fill(spec, GATE_IMAGE) and roomgate.is_fill(roomgate.fill(GATE_IMAGE), GATE_IMAGE)


def test_a_broker_that_was_given_no_gate_image_fills_nothing():
    for policy in (Policy(), Policy(gate_image="")):
        with pytest.raises(Refused) as refused:
            policy.check_own(roomgate.fill(GATE_IMAGE))
        assert refused.value.code == "own_has_mounts"
    assert not roomgate.is_fill(roomgate.fill(GATE_IMAGE), "")


def test_the_fill_is_pinned_by_digest_like_every_one_shot_with_a_pull():
    assert PINNED_IMAGE.fullmatch(roomgate.fill(GATE_IMAGE).image)
    with pytest.raises(Refused) as refused:
        Policy(gate_image=GATE_IMAGE).check_own(RoomSpec(image="busybox:1.37.0-musl", command=("true",)))
    assert refused.value.code == "own_image_unpinned"


def test_the_gate_volume_is_named_for_the_digest_of_the_pin_so_another_pin_is_another_volume():
    assert roomgate.volume(GATE_IMAGE) == VOLUME == "roomgate-666666666666"
    assert roomgate.volume(NEXT_GATE_IMAGE) == "roomgate-777777777777" != roomgate.volume(GATE_IMAGE)
    assert roomgate.volume("busybox@sha256:" + "6" * 64) == VOLUME, "the digest is the pin: the tag beside it decides nothing"
    for unpinned in ("busybox:1.37.0-musl", "", "busybox@sha256:abc", "busybox@sha256:" + "G" * 64):
        with pytest.raises(ValueError, match="pinned"):
            roomgate.volume(unpinned)


def test_the_fill_makes_the_volume_with_a_label_naming_the_pin_before_it_mounts_it(server, fake_docker):
    assert set(fake_docker.volumes.named) == {VOLUME}
    assert fake_docker.volumes.labels[VOLUME] == {roomgate.GATE_LABEL: GATE_IMAGE}, "what it was filled from, whole"
    (fill,) = the_fill(fake_docker)
    assert fake_docker.events.index(f"volume.create {VOLUME}") < fake_docker.events.index(f"container.create {fill.name}")


def test_a_second_fill_of_the_volume_leaves_it_and_its_label_as_they_are(server, images, fake_docker):
    images.create(SERVER)

    assert len(the_fill(fake_docker)) == 2 and set(fake_docker.volumes.named) == {VOLUME}
    assert fake_docker.volumes.labels[VOLUME] == {roomgate.GATE_LABEL: GATE_IMAGE}


def started_on_the_gate(engine, fake_docker, server, room="000000000000000b"):
    delivery = replace(layout.render(PAT, {"pat": TOKEN}, {}), busybox=True)
    engine.start(room, RoomSpec(image=server.image, command=()), delivery)
    return fake_docker.created[-1]


def test_after_a_pin_bump_a_room_never_runs_the_old_binary_and_starts_once_the_new_volume_is_filled(
        server, fake_docker, journal, vault):
    bumped = DockerEngine(client=fake_docker, owner=OWNER, gate_image=NEXT_GATE_IMAGE)
    before = len(fake_docker.created)

    with pytest.raises(EngineError, match="pull the connector's image again"):
        started_on_the_gate(bumped, fake_docker, server)

    assert len(fake_docker.created) == before and "roomgate-777777777777" not in fake_docker.volumes.named, "nothing made the new volume empty"
    fake_docker.run = ok
    Broker(bumped, journal, Policy(gate_image=NEXT_GATE_IMAGE), vault, **wiring()).run_once(roomgate.fill(NEXT_GATE_IMAGE), 5.0, 100)
    box = started_on_the_gate(bumped, fake_docker, server)
    held = [m for m in box.kwargs["mounts"] if m["Target"] == roomgate.GATE_DIR]
    assert [(m["Source"], m["ReadOnly"]) for m in held] == [("roomgate-777777777777", True)]
    assert VOLUME in fake_docker.volumes.named and VOLUME not in json.dumps(box.kwargs, default=str), "the old volume is left, and unused"


@pytest.mark.parametrize("kind", ["none", "other-pin", "other-key"])
def test_a_volume_of_the_gates_name_that_this_pin_did_not_fill_is_not_the_gate(kind, fake_docker, server):
    fake_docker.volumes.labels[VOLUME] = {"none": {}, "other-pin": {roomgate.GATE_LABEL: NEXT_GATE_IMAGE}, "other-key": {"other": GATE_IMAGE}}[kind]
    before = len(fake_docker.created)

    with pytest.raises(EngineError, match="pull the connector's image again"):
        started_on_the_gate(DockerEngine(client=fake_docker, owner=OWNER, gate_image=GATE_IMAGE), fake_docker, server)

    assert len(fake_docker.created) == before


def test_an_engine_given_no_gate_image_starts_no_room_behind_the_gate(fake_docker, server):
    with pytest.raises(EngineError, match="gate"):
        started_on_the_gate(DockerEngine(client=fake_docker, owner=OWNER), fake_docker, server)


ROOM = "000000000000000c"


@pytest.mark.parametrize("source", ["somevolume", "roomgate", "roomgate-777777777777", "roomgate-6", "", "relative/path", "./x", "x/"])
def test_a_mount_whose_source_is_no_path_is_refused_unless_it_is_the_gates_own_volume(source, fake_docker):
    engine = DockerEngine(client=fake_docker, owner=OWNER, gate_image=GATE_IMAGE)

    with pytest.raises(EngineError, match="source"):
        engine.start(ROOM, RoomSpec(image=GATE_IMAGE, command=("true",), mounts=(Mount(source, "/w", "rw"),)))

    assert fake_docker.created == [] and fake_docker.volumes.named == {} and fake_docker.live == {}


def test_the_gates_own_volume_and_a_path_are_the_only_sources_the_engine_mounts(fake_docker):
    engine = DockerEngine(client=fake_docker, owner=OWNER, gate_image=GATE_IMAGE)

    engine.start(ROOM, roomgate.fill(GATE_IMAGE))
    engine.start("000000000000000d", RoomSpec(image=GATE_IMAGE, command=("true",), mounts=(Mount("/srv/docs", "/data", "ro"),)))

    fill, folder = fake_docker.created
    assert [(m["Type"], m["Source"], m["Target"]) for m in fill.kwargs["mounts"]] == [("volume", VOLUME, roomgate.FILL_DIR)]
    assert [(m["Type"], m["Source"], m["ReadOnly"]) for m in folder.kwargs["mounts"]] == [("bind", "/srv/docs", True)]
    with pytest.raises(EngineError, match="source"):
        DockerEngine(client=fake_docker, owner=OWNER).start("000000000000000e", roomgate.fill(GATE_IMAGE))


def test_the_probe_asks_for_a_stat_and_never_reads_an_archive_so_a_link_to_the_root_streams_nothing(fake_docker):
    root = {"/bin/sh": stat(link="/"), "/": stat(DIRECTORY | 0o755)}
    fake_docker.files[SERVER_REF] = root
    image = fake_docker.images.pull(SERVER_REF)

    assert DockerEngine(client=fake_docker, owner=OWNER).has_shell(image.id) is False

    probe = fake_docker.created[0].name
    assert [e for e in fake_docker.events if e.startswith("container.stat")] == [f"container.stat {probe} /bin/sh", f"container.stat {probe} /"]
    assert not any(e.startswith("container.get_archive") for e in fake_docker.events) and fake_docker.streamed == 0
    assert probe not in fake_docker.live


def test_an_answer_with_no_stat_in_it_is_an_engine_error_and_not_a_no(fake_docker, monkeypatch):
    fake_docker.files[SERVER_REF] = {"/bin/sh": stat()}
    image = fake_docker.images.pull(SERVER_REF)
    monkeypatch.setattr(fake_docker.api, "head", lambda url, params, timeout=None: type("Reply", (), {"status_code": 200, "headers": {}})())

    with pytest.raises(EngineError, match="did not read the image"):
        DockerEngine(client=fake_docker, owner=OWNER).has_shell(image.id)

    assert fake_docker.live == {}


@pytest.mark.parametrize(("mode", "has"), [
    (0o755, True), (0o751, True), (0o555, True), (0o001, True), (0o701, True),
    (0o750, False), (0o710, False), (0o700, False), (0o110, False), (0o100, False), (0o644, False), (0o000, False)])
def test_a_shell_is_a_file_the_room_s_uid_can_execute_and_that_uid_owns_nothing_in_the_image(mode, has):
    """The gate runs as uid 65520, which no image file belongs to, so the one execute bit that counts is the last."""
    found, _ = asked_for({"/bin/sh": stat(mode)})

    assert found is has


def test_a_chain_of_exactly_the_bound_of_links_resolves_and_one_more_does_not():
    def chain(links):
        """`/bin/sh` and then `links - 1` more, each a link to the next, the last to a file."""
        names = ["/bin/sh", *(f"/l/{n}" for n in range(links - 1))]
        return {name: stat(link=target) for name, target in zip(names, [*names[1:], "/bin/dash"])} | {"/bin/dash": stat()}

    found, asked = asked_for(chain(gate.MAX_LINKS))
    assert found and len(asked) == gate.MAX_LINKS + 1, "the shell is the last of the stats: bound links, then the file"
    found, asked = asked_for(chain(gate.MAX_LINKS + 1))
    assert not found and len(asked) == gate.MAX_LINKS + 1, "one link more is a loop as far as the bound goes, and is not followed to its end"


def test_two_fills_that_overlap_both_succeed_and_leave_one_whole_executable_binary(tmp_path):
    """The command run for real by `/bin/sh` in a directory standing for the volume, with a `cp` that lets a second fill run to its end after the first one has copied (a broker."""
    source, volume, shims = tmp_path / "busybox-source", tmp_path / "volume", tmp_path / "shims"
    volume.mkdir()
    shims.mkdir()
    source.write_bytes(b"\x7fELF" + b"busybox" * 600)
    source.chmod(0o755)
    (shims / "cp").write_text(f'#!/bin/sh\n{shutil.which("cp")} "$@" || exit 1\n'
                              f'if [ ! -e {tmp_path}/second ]; then : > {tmp_path}/second; /bin/sh -c "$SECOND" || exit 1; fi\n')
    (shims / "cp").chmod(0o755)
    text = roomgate.FILL_COMMAND[2].replace(roomgate.FILL_DIR, str(volume)).replace("/bin/busybox", str(source))   # the volume first: a path may hold /tmp
    env = {"PATH": f"{shims}:{os.environ['PATH']}", "SECOND": text}

    first = subprocess.run(["/bin/sh", "-c", text], capture_output=True, text=True, timeout=30, env=env, check=False)

    assert first.returncode == 0, first.stderr
    assert (tmp_path / "second").exists(), "the second fill ran between the first one's copy and its rename"
    assert (volume / "busybox").read_bytes() == source.read_bytes() and (volume / "busybox").stat().st_mode & 0o111 == 0o111
    assert os.listdir(volume) == ["busybox"], "and no temporary file is left in the volume"


def shipped():
    return json.loads((REPO / "config" / "plugins" / "bases.json").read_text())


def test_the_shipped_gate_base_is_a_static_busybox_pinned_by_digest():
    bases = parse_bases(shipped())

    assert PINNED_IMAGE.fullmatch(bases.gate.image) and bases.gate.image.startswith("busybox:") and "-musl@" in bases.gate.image, \
        "a static (musl) busybox runs in an image with no libc"


#: The gate as it ran in an image's own shell before there was a second one.
SHELL_GATE = ('n=0; until [ -e /run/secrets/.ready ]; do n=$((n+1)); [ "$n" -gt 600 ] && exit 111; sleep 0.05; done; '
              'if [ -e /run/secrets/.exports ]; then while read -r k p; do v=$(cat "$p") || exit 112; export "$k=$v"; done '
              '< /run/secrets/.exports; fi; exec "$@"')


def test_one_script_runs_under_either_shell_and_only_the_two_applets_it_calls_are_spelled_differently():
    assert gate.GATE == SHELL_GATE, "the script an image's own shell runs is unchanged"
    assert gate.BUSYBOX_GATE == SHELL_GATE.replace("sleep 0.05", f"{roomgate.BUSYBOX} sleep 0.05").replace("$(cat ", f"$({roomgate.BUSYBOX} cat ")
    assert gate.entrypoint(False) == [gate.SHELL, "-c", gate.GATE, "--"]
    assert gate.entrypoint(True) == [roomgate.BUSYBOX, "sh", "-c", gate.BUSYBOX_GATE, "--"]


def run_the_gate(tmp_path, *command, late: bool = False):
    """The busybox gate under `/bin/sh` with NO PATH, the busybox a script that logs the applet it is asked for and runs the system's."""
    secrets, calls = tmp_path / "secrets", tmp_path / "calls"
    secrets.mkdir()
    stand_in = tmp_path / "busybox"
    stand_in.write_text(f'#!/bin/sh\napplet=$1; shift\necho "$applet" >> {calls}\ncase $applet in\n'
                        f'  sleep) exec {shutil.which("sleep")} "$@" ;;\n  cat) exec {shutil.which("cat")} "$@" ;;\n  *) exit 99 ;;\nesac\n')
    stand_in.chmod(0o755)

    def lay_out():
        (secrets / "pat").write_text(TOKEN)
        (secrets / engine_mod.EXPORTS).write_text(f"API_TOKEN {secrets}/pat\n")
        (secrets / engine_mod.READY).write_text("")

    script = gate.BUSYBOX_GATE.replace(roomgate.BUSYBOX, str(stand_in)).replace(SECRETS_DIR, str(secrets))
    if late:
        threading.Timer(0.4, lay_out).start()
    else:
        lay_out()
    done = subprocess.run(["/bin/sh", "-c", script, "--", *command], capture_output=True, text=True, timeout=20, env={"PATH": ""}, check=False)
    return done, calls.read_text().split() if calls.exists() else []


def test_the_busybox_gate_needs_no_path_waits_for_the_marker_and_hands_the_server_its_variable(tmp_path):
    env = shutil.which("env") or "/usr/bin/env"
    done, applets = run_the_gate(tmp_path, env, late=True)

    seen = dict(line.split("=", 1) for line in done.stdout.splitlines() if "=" in line)
    assert done.returncode == 0 and seen["API_TOKEN"] == TOKEN, done.stderr
    assert applets.count("cat") == 1 and set(applets) == {"sleep", "cat"}, \
        "every applet is the busybox's, by its path: the room has no PATH to find one on"


def test_the_busybox_gate_still_refuses_to_start_a_server_whose_variable_it_could_not_read(tmp_path):
    secrets = tmp_path / "secrets"
    secrets.mkdir()
    (secrets / engine_mod.EXPORTS).write_text(f"GONE {secrets}/missing\n")
    (secrets / engine_mod.READY).write_text("")
    stand_in = tmp_path / "busybox"
    stand_in.write_text(f'#!/bin/sh\nshift\nexec {shutil.which("cat")} "$@"\n')
    stand_in.chmod(0o755)
    script = gate.BUSYBOX_GATE.replace(roomgate.BUSYBOX, str(stand_in)).replace(SECRETS_DIR, str(secrets))

    done = subprocess.run(["/bin/sh", "-c", script, "--", "/bin/echo", "ran"], capture_output=True, text=True, timeout=20,
                          env={"PATH": os.environ["PATH"]}, check=False)

    assert done.returncode == 112 and "ran" not in done.stdout


def test_a_room_never_makes_the_gate_volume_by_mounting_it(broker, vault, fake_docker, server, journal):
    """A mount of a volume that is gone would make it again, empty and root's, and the fill (uid 65520) could never write it."""
    fake_docker.volumes.named.pop(VOLUME)
    vault.layout, vault.values["pat"] = tuple(PAT), TOKEN
    before = len(fake_docker.created)

    with pytest.raises(EngineError, match="pull the connector's image again"):
        broker.start(PAT_START, "ticket", "turn-1")

    assert len(fake_docker.created) == before and VOLUME not in fake_docker.volumes.named and journal.live() == []


def test_a_gate_that_cannot_run_names_the_gate_volume_and_never_a_value(broker, vault, fake_docker, server):
    fake_docker.refuse_start = True
    fake_docker.start_error = f"cannot start {TOKEN}"
    vault.layout, vault.values["pat"] = tuple(PAT), TOKEN

    with pytest.raises(EngineError) as failed:
        broker.start(PAT_START, "ticket", "turn-1")

    assert VOLUME in str(failed.value) and TOKEN not in str(failed.value) and "cannot start" not in str(failed.value)

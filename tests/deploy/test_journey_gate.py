"""The gate walls of the journey against a fake engine: the Debian wall goes red when its premise, the shell record or the gate mount is wrong."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from core.rooms.domain import roomgate

REPO = Path(__file__).resolve().parents[2]
BASES = json.loads((REPO / "config" / "plugins" / "bases.json").read_text(encoding="utf-8"))
ROOM = "0f1e2d3c4b5a6978"
WALL = "assert_a_debian_images_relative_shell_link_is_followed"


def test_the_journey_spells_the_gate_volume_and_its_label_as_the_broker_does(journey):
    pin = BASES["gate"]["image"]
    assert journey.GATE_PIN == pin
    assert journey.GATE_VOLUME == roomgate.volume(pin) and journey.GATE_VOLUME != "roomgate"
    assert journey.GATE_LABEL == roomgate.GATE_LABEL


def test_the_debian_image_of_the_wall_is_the_one_every_pypi_room_image_is_built_on(journey):
    build = BASES["pypi"]["build"]
    assert build.startswith("python:") and "-slim@" in build, "a Debian slim image, which has no busybox and a /bin/sh that is a link"
    assert journey.GATE_DEBIAN == {"kind": "oci", "ref": "python", "digest": "sha256:" + build.rpartition("@sha256:")[2]}


def _stack(journey, monkeypatch, *, shell=True, link="dash\n", mounts=None, path="/bin/sh", volume_label=None):
    said: dict[str, tuple[bool, str]] = {}
    ran: list[tuple] = []
    seen = [{"Destination": "/run/secrets", "Name": "anonymous"}] if mounts is None else mounts
    monkeypatch.setattr(journey, "say", lambda label, ok, detail="": said.__setitem__(label, (ok, detail)))
    monkeypatch.setattr(journey.secrets, "token_urlsafe", lambda _n: "canary")
    monkeypatch.setattr(journey, "new_room_id", lambda: ROOM)

    def compose(*args, stdin_text=None, **_kw):
        if args[0] == "config":
            return subprocess.CompletedProcess(args, 0, "agent\nrooms\n", "")
        ask = json.loads(stdin_text or "{}")
        ran.append(("rooms", ask))
        return subprocess.CompletedProcess(args, 0, json.dumps({} if ask.get("remove") else {"room": ROOM, "key": "k" * 64, "shell": shell}), "")

    def docker(*args, **_kw):
        ran.append(args)
        if args[0] == "run":
            return subprocess.CompletedProcess(args, 0, link, "")
        if args[0] == "inspect":
            return subprocess.CompletedProcess(args, 0, json.dumps([{"Path": path, "Args": ["-c", "gate"], "Mounts": seen}]), "")
        if args[0] == "exec":
            return subprocess.CompletedProcess(args, 0, journey._sha("JOURNEY_PAT=canary\n") + "  -\n", "")
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(journey, "compose", compose)
    monkeypatch.setattr(journey, "_docker", docker)
    return said, ran


def test_a_debian_image_whose_shell_is_a_relative_link_is_recorded_as_having_one_and_its_room_gets_no_gate_volume(journey, monkeypatch):
    said, ran = _stack(journey, monkeypatch)
    getattr(journey, WALL)()
    assert len(said) >= 6 and all(ok for ok, _ in said.values()), said
    (read,) = [call for call in ran if call[0] == "run"]
    assert "readlink" in read
    assert read[-2:] == (f"python@{journey.GATE_DEBIAN['digest']}", "/bin/sh"), "the premise is read from the image itself, not assumed"
    asked = [call[1] for call in ran if call[0] == "rooms" and not call[1].get("remove")]
    assert asked and asked[0]["image"] == journey.GATE_DEBIAN, "the broker is asked for the same image by digest"


@pytest.mark.parametrize(("change", "red"), [
    ({"shell": False}, "the broker found the image has a shell and kept that in its own journal"),
    ({"mounts": [{"Destination": "/gate", "Name": "roomgate-" + "6" * 12}]}, "the room is not given the gate volume"),
    ({"mounts": [{"Destination": "/gate", "Name": "anything"}]}, "the room is not given the gate volume"),
    ({"link": ""}, "the image's /bin/sh is a relative link"),
    ({"link": "/usr/bin/dash\n"}, "the image's /bin/sh is a relative link"),
    ({"path": "/gate/busybox"}, "the image's own shell runs the gate")])
def test_the_wall_turns_red_for_a_shell_not_found_a_gate_mounted_or_an_image_that_is_not_what_it_says(journey, monkeypatch, change, red):
    said, _ = _stack(journey, monkeypatch, **change)
    getattr(journey, WALL)()
    assert [label for label, (ok, _) in said.items() if not ok] == [red], said


def test_without_the_rooms_service_the_wall_says_why_it_did_not_run(journey, monkeypatch, capsys):
    said, _ = _stack(journey, monkeypatch)
    monkeypatch.setattr(journey, "compose", lambda *args, **_kw: subprocess.CompletedProcess(args, 0, "agent\nvault\n", ""))
    getattr(journey, WALL)()
    assert said == {} and "skip" in capsys.readouterr().out

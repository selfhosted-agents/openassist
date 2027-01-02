"""The room egress wall against a fake engine: it skips by name without `rooms` and goes red on any reach its spec does not name."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from tests.deploy.test_network_reach import _loader

REPO = Path(__file__).resolve().parents[2]
REFUSED = "Tunnel connection failed: 407 Request rejected by proxy"
HELD = {"raw": "OSError", "dns": False, "host": "gaierror", "subnet": "172.29.0.0/16", "host_reach": [], "listed": "tunnelled",
        "unlisted": REFUSED, "public_ip": REFUSED, "private": REFUSED, "metadata": REFUSED}
BOX = "oa-room-r1"


def _stack(journey, monkeypatch, *, services="agent\nrooms\n", started=None, probe=HELD, leftovers=""):
    said: dict[str, tuple[bool, str]] = {}
    asked: list[str] = []
    monkeypatch.setattr(journey, "say", lambda label, ok, detail="": said.__setitem__(label, (ok, detail)))
    monkeypatch.setattr(journey, "compose", lambda *a, **k: subprocess.CompletedProcess(a, 0, services, ""))
    monkeypatch.setattr(journey, "secrets", SimpleNamespace(token_hex=lambda _n: "r1"))     # the host chooses the room id

    def in_rooms(python, **_kw):
        asked.append("start" if "if True:" in python else "stop")
        return json.dumps(started or {"room": "r1"})

    def docker(*args, **_kw):
        if args[0] == "exec" and args[1] != BOX:
            return subprocess.CompletedProcess(args, 0, "up\n", "")
        if args[:2] == ("network", "inspect") and "IPAM" in args[3]:
            return subprocess.CompletedProcess(args, 0, "172.29.0.0/16\n", "")
        out = {"inspect": f"{BOX} \n", "network": f"true {BOX}-proxy {BOX} \n" if args[1] == "inspect" else leftovers,
               "exec": json.dumps(probe), "ps": leftovers, "run": "abc\n", "rm": ""}[args[0]]
        return subprocess.CompletedProcess(args, 0, out, "")

    monkeypatch.setattr(journey, "in_rooms", in_rooms)
    monkeypatch.setattr(journey, "_docker", docker)
    return said, asked


def test_without_the_rooms_service_the_wall_says_why_it_did_not_run(journey, monkeypatch, capsys):
    said, asked = _stack(journey, monkeypatch, services="agent\nvault\n")
    journey.assert_a_room_reaches_only_its_specs_hosts()
    assert said == {} and asked == [] and "skip" in capsys.readouterr().out


def test_an_engine_that_cannot_start_the_room_turns_the_wall_red_and_measures_nothing_else(journey, monkeypatch):
    said, asked = _stack(journey, monkeypatch, started={"error": "permission denied: /var/run/docker.sock"})
    journey.assert_a_room_reaches_only_its_specs_hosts()
    assert [ok for ok, _ in said.values()] == [False] and asked == ["start"]


def test_a_room_that_reaches_only_its_hosts_passes_every_check_and_is_stopped(journey, monkeypatch):
    said, asked = _stack(journey, monkeypatch)
    journey.assert_a_room_reaches_only_its_specs_hosts()
    assert len(said) == 12 and all(ok for ok, _ in said.values()), said
    assert asked == ["start", "stop"]


@pytest.mark.parametrize(("leak", "label"), [
    ({"raw": "connected"}, "a raw dial from the room to an address has no route"),
    ({"dns": True}, "the room cannot resolve a name off this machine"),
    ({"host": "connected"}, "the room cannot reach the host machine"),
    ({"host_reach": ["172.29.0.1"]}, "no address on the room's own subnet reaches a service on the engine host"),
    ({"subnet": "169.254.0.0/16"}, "no address on the room's own subnet reaches a service on the engine host"),
    ({"listed": REFUSED}, "the room's listed host is not refused"),
    ({"unlisted": "tunnelled"}, "an unlisted host, by name or by public address"),
    ({"public_ip": "tunnelled"}, "an unlisted host, by name or by public address"),
    ({"private": "tunnelled"}, "a private address is refused by the smokescreen"),
    ({"metadata": "tunnelled"}, "a private address is refused by the smokescreen"),
])
def test_a_room_that_reaches_what_its_spec_does_not_name_fails_the_wall(journey, monkeypatch, leak, label):
    said, _ = _stack(journey, monkeypatch, probe={**HELD, **leak})
    journey.assert_a_room_reaches_only_its_specs_hosts()
    failed = [name for name, (ok, _) in said.items() if not ok]
    assert len(failed) == 1 and failed[0].startswith(label)


def test_a_stop_that_leaves_the_proxy_or_the_network_behind_fails_the_wall(journey, monkeypatch):
    said, _ = _stack(journey, monkeypatch, leftovers="abc123\n")
    journey.assert_a_room_reaches_only_its_specs_hosts()
    assert [name for name, (ok, _) in said.items() if not ok] == ["a stop removes the room, its smokescreen and its network"]


def test_neither_the_journey_override_nor_the_product_file_names_a_plugins_image_to_the_broker(journey):
    override = yaml.load((REPO / "deploy" / "journey.override.yml").read_text(encoding="utf-8"), Loader=_loader())
    product = yaml.safe_load((REPO / "docker-compose.yml").read_text(encoding="utf-8"))
    for stack in (override, product):
        assert "OPENASSIST_ROOMS_IMAGES" not in (stack["services"].get("rooms", {}).get("environment") or {})

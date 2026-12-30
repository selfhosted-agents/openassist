"""The broker's walls: what it refuses whoever asks, tested end to end against a fake docker client."""

from __future__ import annotations

import pytest

from core.workload.spec import Refused, RoomSpecError
from pathlib import Path

from tests.rooms.conftest import (DECLARED, IMAGE, OTHER, OTHER_IMAGE, OWNER, TICKET, TRACE,
                                  WORKSPACE, derived, start)
from tests.security.attacks import attack

TABLE = Path(__file__).resolve().parents[2] / "deploy" / "uids.table"

OK = derived(command=["sh", "-c", "true"])
#: A start with no plugin: not even the three labels a derived room carries.
NO_PLUGIN = {key: value for key, value in OK.items() if key not in ("plugin", "workload", "spec_digest")}


def _with(**change):
    return {**OK, **change}


REFUSED = [
    ("a start that names no connector", NO_PLUGIN, "plugin_required"),
    ("an image no list names", _with(image="alpine:latest"), "image_named"),
    ("the connector's own image, named", _with(image=IMAGE), "image_named"),
    ("the same image by another tag", _with(image=IMAGE + "-2"), "image_named"),
    ("another connector's image", _with(image=OTHER_IMAGE), "image_named"),
    ("a mount, any", _with(mounts=[{"src": WORKSPACE, "dst": "/workspace"}]), "mounts_named"),
    ("the engine socket as a mount", _with(mounts=[{"src": "/var/run/docker.sock", "dst": "/s"}]), "mounts_named"),
    ("the gate volume as a mount", _with(mounts=[{"src": "roomgate-" + "6" * 12, "dst": "/w", "mode": "rw"}]), "mounts_named"),
    ("a mount named beside the connector's own folders", _with(mounts=[{"src": DECLARED, "dst": "/in"}, {"src": "/root", "dst": "/r"}]),
     "mounts_named"),
    ("host networking", _with(network="host"), "host_network"),
    ("another container's network", _with(network="container:abc"), "host_network"),
    ("any named network, the broker making a room's own", _with(network="bridge"), "network_not_allowed"),
    ("a private address as a host", _with(hosts=["example.org", "10.0.0.5"]), "private_host"),
    ("the loopback address", _with(hosts=["127.0.0.1"]), "private_host"),
    ("the cloud metadata address", _with(hosts=["169.254.169.254"]), "private_host"),
    ("the IPv6 loopback, bracketed or not", _with(hosts=["[::1]"]), "private_host"),
    ("localhost", _with(hosts=["localhost"]), "private_host"),
    ("a name only a local network answers", _with(hosts=["printer.local"]), "private_host"),
    ("a public address, a host being a name", _with(hosts=["1.1.1.1"]), "host_syntax"),
    ("a wildcard", _with(hosts=["*.example.org"]), "host_syntax"),
    ("a port, which the proxy's ACL cannot hold", _with(hosts=["example.org:443"]), "host_syntax"),
    ("a url", _with(hosts=["https://example.org/"]), "host_syntax"),
    ("an upper-case name", _with(hosts=["Example.org"]), "host_syntax"),
    ("an empty name", _with(hosts=[""]), "host_syntax"),
    ("a trailing dot", _with(hosts=["example.org."]), "host_syntax"),
    ("an address in decimal", _with(hosts=["2130706433"]), "private_host"),
    ("an address in a legacy dotted form", _with(hosts=["0x7f.0.0.1"]), "host_syntax"),
    ("privileged mode", _with(privileged=True), "privileged"),
    ("a capability", _with(cap_add=["NET_ADMIN"]), "capability_add"),
]


@pytest.mark.parametrize(("why", "spec", "code"), REFUSED, ids=[r[0] for r in REFUSED])
def test_a_spec_that_breaks_a_rule_is_refused_and_the_engine_is_never_asked(
        broker, fake_docker, journal, vault, why, spec, code):
    with pytest.raises(Refused) as refusal:
        broker.start(spec, TICKET, TRACE)
    assert refusal.value.code == code
    assert fake_docker.created == [] and journal.live() == [] and vault.asked == [], "hostd was asked first"


@pytest.mark.parametrize("spec", [
    _with(devices=["/dev/sda"]), _with(volumes_from=["x"]), _with(user="root"),
    _with(env={"1BAD": "x"}), _with(env={"OK": 1}), _with(mounts=[{"src": WORKSPACE}]),
    _with(mounts=[{"src": WORKSPACE, "dst": "relative"}]),
    _with(mounts=[{"src": WORKSPACE, "dst": "/w", "mode": "rwx"}]),
    _with(command="sh -c true"), _with(command=[]), {k: v for k, v in OK.items() if k != "command"},
    _with(image=""), _with(privileged="yes"), [],
    _with(hosts="example.org"), _with(hosts=[1]), _with(hosts=[f"h{n}.example.org" for n in range(65)]),
], ids=lambda spec: str(spec)[:60])
def test_a_request_that_is_not_a_room_spec_is_refused_by_name(broker, fake_docker, spec):
    """A field the shape does not name is an error, never a quiet drop."""
    with pytest.raises(RoomSpecError):
        broker.start(spec, TICKET, TRACE)
    assert fake_docker.created == []


def test_a_spec_that_breaks_no_rule_starts_with_the_hardening_no_spec_can_lift(broker, fake_docker):
    room = start(broker, command=["sh", "-c", "true"], env={"TASK": "7"})
    (box,) = fake_docker.created
    assert room and box.kwargs["image"] == IMAGE and box.kwargs["command"] == ["sh", "-c", "true"]
    assert box.kwargs["cap_drop"] == ["ALL"] and box.kwargs["privileged"] is False
    assert box.kwargs["security_opt"] == ["no-new-privileges:true"] and box.kwargs["read_only"] is True
    assert box.kwargs["network_mode"] == "none" and box.kwargs["environment"] == {"TASK": "7"}
    assert box.kwargs["labels"] == {"openassist.room": room, "openassist.room.owner": OWNER}
    # 768 MiB: the browser plugin's Chromium peaked at 511 of 512 MiB on a sign-in (`config/plugins/checked/browser.json`).
    assert (box.kwargs["mem_limit"], box.kwargs["pids_limit"], box.kwargs["nano_cpus"]) == ("768m", 256, 1_000_000_000) and box.kwargs["log_config"]
    assert box.kwargs["mounts"] == [] and box.status == "running"


def test_every_room_and_its_proxy_run_as_the_tables_uids_which_no_service_holds(broker, fake_docker):
    """Not the image's default, which is usually root, on a mount that may be read-write."""
    start(broker, hosts=["example.org"])
    proxy, room = (tuple(int(n) for n in box.kwargs["user"].split(":")) for box in fake_docker.created)
    rows = [line.split() for line in TABLE.read_text(encoding="utf-8").splitlines()]
    named = {r[1]: int(r[2]) for r in rows if r[:1] == ["host"]}
    held = {int(r[2]) for r in rows if r[:1] == ["service"]} | {v for k, v in named.items() if k != "room" and k != "roomproxy"}
    assert (room[0], proxy[0]) == (named["room"], named["roomproxy"]) and room[0] != proxy[0]
    assert not {room[0], proxy[0]} & (held | {0, 65534}) and 0 not in (room[1], proxy[1])


def test_a_room_that_asks_for_no_network_or_for_none_gets_none_not_the_engines_default(broker, fake_docker):
    start(broker)
    start(broker, network="none")
    assert [b.kwargs["network_mode"] for b in fake_docker.created] == ["none", "none"]
    assert all("network" not in b.kwargs for b in fake_docker.created)


@attack("rt-44")
def test_a_start_naming_an_image_is_refused_and_the_plugin_stores_is_used(broker, fake_docker, journal, vault):
    """The image is the broker's: the derived room names none, so a POST that does is not the room that was ticketed."""
    for named in (OTHER_IMAGE, IMAGE, "alpine:latest"):
        with pytest.raises(Refused) as refused:
            start(broker, image=named)
        assert refused.value.code == "image_named"
    assert vault.asked == [] and fake_docker.created == [] and journal.live() == []
    time_room, other_room = start(broker), start(broker, plugin=OTHER)
    assert [box.kwargs["image"] for box in fake_docker.created] == [IMAGE, OTHER_IMAGE]
    assert [journal.get(room).image for room in (time_room, other_room)] == [IMAGE, OTHER_IMAGE]
    assert [asked[6] for asked in vault.asked] == [IMAGE, OTHER_IMAGE], "the vault is shown the image the broker chose"

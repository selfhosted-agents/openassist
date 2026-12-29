"""A room that floods its smokescreen cannot make its egress read as whole when the engine's log rotation drops what the follower had not read (real engine, real image)."""

from __future__ import annotations

import os
import secrets
import socket
import time
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor

import docker
import pytest
from docker.errors import DockerException, ImageNotFound, NotFound
from docker.types import LogConfig

from core.rooms.adapters import egressdb, follower
from core.rooms.adapters.journal import SqliteJournal
from core.rooms.adapters.proxyfiles import files
from core.rooms.adapters.recipe import PROXY_LOG, ROOM_LOG, proxy_arguments
from core.rooms.domain.record import RoomRecord

IMAGE = "openassist-smokescreen:local"
HEADER = b"X-Smokescreen-Trace-ID: " + b"<" * 2400
TRACE = "flood-trace"


def _engine():
    sockets = [os.environ.get("DOCKER_HOST", ""), "unix:///var/run/docker.sock", f"unix://{os.path.expanduser('~/.docker/run/docker.sock')}"]
    for url in filter(None, sockets):
        try:
            client = docker.DockerClient(base_url=url, timeout=60)
            client.ping()
            client.images.get(IMAGE)
            return client
        except (DockerException, OSError, ImageNotFound):
            continue
    return None


ENGINE = _engine()
# `real_engine` keeps these out of `make test` and so out of `make check`: a flood needs the engine to itself, and the weekly's `make test-engine` (weekly.yml) gives it
# (tests/repo/test_real_engine_lane.py).
pytestmark = [pytest.mark.skipif(ENGINE is None, reason=f"no Docker engine holds {IMAGE}"), pytest.mark.real_engine]


def flood(port: int, hosts: list[str]) -> list[str]:
    """The hosts the proxy answered with its refusal, which are the connections the broker is owed a row for."""
    def one(host: str) -> bool:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=30) as sock:
                sock.sendall(f"CONNECT {host} HTTP/1.1\r\nHost: {host}\r\n".encode() + HEADER + b"\r\n\r\n")
                return sock.recv(200).startswith(b"HTTP/1.1 407")
        except OSError:
            return False

    with ThreadPoolExecutor(max_workers=24) as pool:
        return [host for host, answered in zip(hosts, pool.map(one, hosts), strict=True) if answered]


def run(tmp_path, monkeypatch, log: Mapping[str, str], requests: int) -> tuple[list[str], set[str], set[str]]:
    """One room's proxy under `log`, flooded with `requests` refused connections while its follower is slow."""
    monkeypatch.setattr(egressdb, "ROW_CAP", 10**7)               # the cap is its own wall: here a missing row must be the engine's
    monkeypatch.setattr(follower, "DRAIN_S", 300.0)               # and the stop waits for a slow follower: one it did not wait for is a gap of its own
    journal = SqliteJournal(tmp_path)
    room = "f" + secrets.token_hex(7)
    journal.opened(RoomRecord(room, "d", IMAGE, (), None, ("example.com",), 1.0, plugin="time", trace=TRACE))
    arguments = proxy_arguments(room, {"openassist.test": "flood"})
    arguments.pop("network")
    arguments["log_config"] = LogConfig(type=LogConfig.types.JSON, config=dict(log))
    arguments["ports"] = {"4750/tcp": ("127.0.0.1", None)}
    proxy = ENGINE.containers.create(IMAGE, ["--config-file", "/etc/smokescreen/smokescreen.yaml", "--egress-acl-file", "/etc/smokescreen/acl.yaml"], **arguments)
    try:
        proxy.put_archive("/", files(("example.com",), ()))
        proxy.start()
        proxy.reload()
        port = int(proxy.attrs["NetworkSettings"]["Ports"]["4750/tcp"][0]["HostPort"])
        lost: list[str] = []

        def slow():
            for chunk in ENGINE.containers.get(proxy.id).logs(stream=True, follow=True, stdout=False, stderr=True):
                time.sleep(0.004)
                yield chunk

        watching = follower.Followers(journal.egress, time.time, lost.append, (DockerException, OSError), NotFound)
        watching.follow(room, lambda: slow())
        watching.arm(room)
        sent = flood(port, [f"h{n}.invalid.example:443" for n in range(requests)])
        assert len(sent) > requests // 2, f"only {len(sent)} of {requests} connections were answered: the engine's port forward dropped the flood, and no case may pass on that"
        watching.drain(room, lambda: follower.halt(ENGINE.containers.get(proxy.id), 10), lambda: ENGINE.containers.get(proxy.id).logs(stdout=False, stderr=True, stream=True))
        found = journal.egress.crossings(TRACE, 100_000)
        reasons = {r.reason for r in found.rows if r.kind == "gap"}
        assert bool(reasons) == found.rooms[0].gap
        return sent, {r.host for r in found.rows if r.kind == "conn"}, reasons
    finally:
        proxy.remove(force=True)


def no_silent_loss(sent: list[str], kept: set[str], reasons: set[str]) -> None:
    """The invariant of every case: a connection of the room that the broker did not keep comes with a reason the room reads as unwitnessed."""
    assert set(sent) <= kept or reasons, f"{len(set(sent) - kept)} of the room's connections are missing and nothing says so"


def test_a_flood_that_rotates_a_small_log_away_reads_as_unwitnessed_whether_or_not_the_engine_lost_a_line_of_it(tmp_path, monkeypatch):
    """Under the 1 MiB log a room's proxy had, a flood like this lost 50 to 500 refused connections with nothing unreadable (how many depends on the engine's own timing, so it is not asserted)."""
    sent, kept, reasons = run(tmp_path, monkeypatch, ROOM_LOG, 900)
    no_silent_loss(sent, kept, reasons)
    assert "log_rotated" in reasons, f"{len(set(sent) - kept)} of the room's connections were lost; the room's gaps were {sorted(reasons)}"


def test_the_proxys_own_log_keeps_the_whole_of_a_flood_that_fits_it(tmp_path, monkeypatch):
    """6 MB is well inside one 16 MiB part: nothing is rotated, so every connection is kept and the log still begins as it did."""
    sent, kept, reasons = run(tmp_path, monkeypatch, PROXY_LOG, 400)
    assert set(sent) <= kept, f"{len(set(sent) - kept)} of {len(sent)} are missing (gaps: {sorted(reasons)})"      # kept may hold more than was answered: a connection whose answer was dropped on the way is in the log, and never counted as answered
    assert reasons <= {"stream_behind"}, f"the room reads as unwitnessed for {sorted(reasons)} and nothing was ever deleted from its log"


def test_a_flood_that_outgrows_even_the_proxys_own_log_is_never_a_silent_loss(tmp_path, monkeypatch):
    sent, kept, reasons = run(tmp_path, monkeypatch, PROXY_LOG, 3200)
    no_silent_loss(sent, kept, reasons)


def test_a_flood_that_crosses_one_rotation_with_the_first_line_kept_is_never_a_silent_loss(tmp_path, monkeypatch):
    """About 19 MB is past one 16 MiB part and short of two."""
    sent, kept, reasons = run(tmp_path, monkeypatch, PROXY_LOG, 1250)
    no_silent_loss(sent, kept, reasons)

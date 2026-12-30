"""The plugin walls of the journey against a faked broker container and engine: every check fails once, alone, and the rest stay green."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import socket
import subprocess
import subprocess as sp
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.rooms.adapters import recipe as recipe_mod
from core.rooms.adapters.http import shown
from core.rooms.domain import ticket as ticket_mod
from core.rooms.domain.crossing import Call, Crossing, Crossings, Watched
from core.workload.spec import Refused, parse
from tests.deploy import journey_view
from tests.security.attacks import attack

REPO = Path(__file__).resolve().parents[2]
CANARY = "journey-canary-token-not-real-0123456789abcdef"
ACCOUNT = "owner@example.test"
BOX = "oa-room-r1"
REFUSED = "Tunnel connection failed: 407 Request rejected by proxy"
MARKER, WORDS = "journey-r1.txt", "words-r1"
FILESYSTEM_WALL = "assert_the_filesystem_plugin_lists_the_chosen_directory_with_no_network"
TOKEN_WALL = "assert_a_plugin_room_holds_its_token_as_a_file_and_nowhere_else"
HOSTS_WALL = "assert_the_google_room_is_let_through_to_its_two_hosts"
EGRESS_WALL = "assert_a_plugin_rooms_egress_is_kept_on_the_call_that_made_it"
GITHUB_GATE_WALL = "assert_the_github_plugin_starts_behind_the_gate_from_a_typed_token"
GITHUB_HOSTS_WALL = "assert_the_github_plugin_is_let_through_to_api_github_com"
BROWSER_WALL = "assert_the_browser_fills_its_saved_password_and_nothing_carries_it"
WALLS = (FILESYSTEM_WALL, TOKEN_WALL, HOSTS_WALL, GITHUB_GATE_WALL, GITHUB_HOSTS_WALL)
GITHUB_CANARY = "github_pat_" + CANARY
GITHUB_FILE = "/run/secrets/github-token"
GATE_VOLUME_OF_THE_PIN = "roomgate-f6a95d611e0a"


@pytest.fixture()
def journey(tmp_path):
    mod = journey_view.load()
    mod.JOURNEY_HOME = tmp_path
    return mod


def text(words: str, **more) -> dict:
    return {"content": [{"type": "text", "text": words}], **more}


def failed(said: dict) -> list[str]:
    return [name for name, (ok, _) in said.items() if not ok]


def google_scopes(journey) -> list[str]:
    return journey._shipped("google-workspace")["block"]["servers"]["google-workspace"]["secrets"][0]["scopes"]


def token_probe(journey, **change) -> dict:
    """What the probe in the Google room reports for a room that holds its token as it should."""
    held = {"mode": "0o400", "uid": 65520, "fs": "tmpfs", "files": [f"/tmp/creds/{ACCOUNT}.json"], "procs": [],
            "keys": ["client_id", "client_secret", "expiry", "refresh_token", "scopes", "token"],
            "token": hashlib.sha256(CANARY.encode()).hexdigest(), "refresh": None, "client": ["not-an-oauth-client"] * 2,
            "scopes": google_scopes(journey), "server": ["HOME", "PATH", "USER_GOOGLE_EMAIL", "WORKSPACE_MCP_CREDENTIALS_DIR"]}
    return {**held, **change}


def hosts_probe(journey, **change) -> dict:
    hosts = journey._shipped("google-workspace")["block"]["servers"]["google-workspace"]["hosts"]
    held = {"raw": "OSError", "dns": False, "via": {**{h: "tunnelled" for h in hosts}, **{h: REFUSED for h in journey._REFUSED_HOSTS}}}
    return {**held, **change}


def github_world(**change) -> dict:
    """The GitHub room as it should be: the engine's account of it, what the busybox probes print, and a process beside the server."""
    held = {"mode": "400", "uid": "65520", "fs": "tmpfs", "sum": hashlib.sha256(GITHUB_CANARY.encode()).hexdigest(), "files": GITHUB_FILE + " ",
            "procs": " 8/environ", "server": "8",
            "variable": hashlib.sha256(f"GITHUB_PERSONAL_ACCESS_TOKEN={GITHUB_CANARY}\n".encode()).hexdigest() + "  -\n",
            "env": "HOME=/\nPATH=/usr/bin\n", "write": (1, "sh: can't create /gate/planted: Read-only file system\n"), "shell": 127,
            "room": json.dumps([{"Path": "/gate/busybox", "Args": ["sh", "-c", "gate", "--", "/server/github-mcp-server", "stdio"],
                                 "Mounts": [{"Destination": "/run/secrets", "Name": "vol-a", "RW": True},
                                            {"Destination": "/gate", "Name": GATE_VOLUME_OF_THE_PIN, "RW": False}]}]),
            "raw": "none", "named": "none",
            "via": {"api.github.com": "HTTP/1.0 200 OK", **{h: "HTTP/1.1 407 Request rejected by proxy" for h in (
                "github.com", "gist.github.com", "raw.githubusercontent.com", "uploads.github.com", "api.githubcopilot.com", "example.org",
                "1.1.1.1", "10.0.0.1")}},
            "volumes": f"vol-a {GATE_VOLUME_OF_THE_PIN} \n"}
    return {**held, **change}


def github_exec(world: dict, args: tuple) -> subprocess.CompletedProcess:
    """`docker exec <box> /gate/busybox ...`, as the room answers it: the probe scripts by what they do, and the commands the wall runs."""
    command = args[3:]
    if command[:2] == ("sh", "-c"):
        script = command[2]
        if "stat -c" in script:
            out = "".join(f"{key}={world[key]}\n" for key in ("mode", "uid", "fs", "sum", "files", "procs", "server"))
        elif "CONNECT" in script:
            out = f"raw={world['raw']}\nnamed={world['named']}\n" + "".join(f"via {host} {line}\n" for host, line in world["via"].items())
        elif "/gate/planted" in script:
            return subprocess.CompletedProcess(args, world["write"][0], "", world["write"][1])
        else:
            out = world["variable"]
        return subprocess.CompletedProcess(args, 0, out, "")
    return subprocess.CompletedProcess(args, 0, world["env"], "")


def row(want: dict, **change) -> dict:
    """One row as `GET /v1/egress` serialises it: by default a tunnel to Gmail on the call's span that carried bytes."""
    held = {"room": want["room"], "conn": "c1", "kind": "conn", "host": "gmail.googleapis.com:443", "allow": True, "reason": "host matched allowed domain in rule",
            "opened_ms": 5, "closed_ms": 60, "bytes_in": 5857, "bytes_out": 1961, "error": "", "call": Call(want["span"], "search_gmail_messages", 1, 90, want["trace"])}
    return shown(Crossings(rows=(Crossing(**{**held, **change}),)))["rows"][0]


def deny(want: dict, **change) -> dict:
    """The refused dial of the OAuth refresh door, which the entry does not list, with nothing across."""
    return row(want, **{"conn": "c2", "host": "oauth2.googleapis.com:443", "allow": False, "reason": "default rule policy used", "bytes_in": 0, "bytes_out": 0, **change})


def healthy_witness(want: dict) -> dict:
    held = shown(Crossings((Watched(want["room"], "google-workspace", 0, False),)))
    return {**held, "rows": [row(want), deny(want)], "answers": [{"tool": "search_gmail_messages", "refused": None}], "dial": {"exit": 0, "said": REFUSED},
            "window": {**held, "rows": [row(want), deny(want)]}}


def _stack(journey, monkeypatch, *, services="agent\nrooms\n", broker=None, probe=None, inspected="{}", logs="", leftovers="", kept="",
           shown=None, named=None, interfaces="lo", proxies="", network=None, github=None, drivers="none\njson-file\n"):
    """The broker's container and the engine as a healthy world answers them; `broker` maps an op to what the container prints for it."""
    world = github_world(**(github or {}))
    said: dict[str, tuple[bool, str]] = {}
    asked: list[dict] = []
    folders: list[str] = []
    want_github = [False]
    monkeypatch.setattr(journey.secrets, "token_urlsafe", lambda _n: CANARY)
    monkeypatch.setattr(journey.secrets, "token_hex", lambda _n: "r1")             # the host chooses the room id, the marker and the words
    monkeypatch.setattr(journey, "say", lambda label, ok, detail="": said.__setitem__(label, (ok, detail)))
    tools = {name: dict(hints) for name, hints in journey._tool_list("filesystem").items()}
    google = {name: dict(hints) for name, hints in journey._tool_list("google-workspace").items()}
    answers = {"image": {"key": "ab" * 32}, "stop": {"room": "r1"}}

    def compose(*args, stdin_text=None, **_kw):
        if args[0] == "config":
            return subprocess.CompletedProcess(args, 0, services, "")
        if args[0] == "logs":
            return subprocess.CompletedProcess(args, 0, logs, "")
        want = json.loads(stdin_text)
        asked.append(want)
        if want["op"] == "start":
            folders.append(want.get("folder", ""))
            want_github[0] = want["plugin"] == "github"
            reply = {"room": want["room"]}
        elif want["op"] == "witnessed":
            reply = healthy_witness(want)
        elif want["op"] == "session":
            if want["plugin"] == "filesystem":
                reply = {"tools": tools, "answers": [text(f"[FILE] {MARKER}"), text(WORDS), text("Access denied", isError=True),
                                                     text("EROFS", isError=True)][:len(want["calls"])]}
            elif want["plugin"] == "github":
                reply = {"tools": {name: dict(hints) for name, hints in journey._tool_list("github").items()}, "answers": []}
            else:
                reply = {"tools": google, "answers": []}
        else:
            reply = answers[want["op"]]
        override = (broker or {}).get(want["op"])
        if override is not None:
            reply = override(want) if callable(override) else override
        return subprocess.CompletedProcess(args, 0, json.dumps(reply), "")

    def docker(*args, **_kw):
        if args[0] == "exec" and args[2:3] == ("/gate/busybox",):
            return github_exec(world, args)
        if args[:2] == ("exec", BOX) and args[2:3] == ("/bin/sh",):
            return subprocess.CompletedProcess(args, world["shell"], "", "")
        if args == ("inspect", BOX) and want_github[0]:
            return subprocess.CompletedProcess(args, 0, world["room"], "")
        if args[0] == "exec" and args[2:4] == ("cat", "/proc/net/dev"):
            out = "Inter-|   Receive\n face |bytes\n" + "".join(f"  {name}: 0 0\n" for name in interfaces.split())
        elif args[0] == "exec":
            script = args[-1]
            out = json.dumps((probe or token_probe(journey)) if "/tmp/creds" in script else (probe or hosts_probe(journey)))
        elif args[:2] == ("inspect", "-f") and "Mounts}}{{.Name" in args[2]:
            out = world["volumes"] if want_github[0] else "vol-a vol-b \n"
        elif args[:2] == ("inspect", "-f") and "LogConfig" in args[2]:
            out = drivers if args[3:] == (BOX, f"{BOX}-proxy") else ""
        elif args[:2] == ("inspect", "-f") and "NetworkMode" in args[2]:
            folder = folders[-1] if folders and folders[-1] else None
            out = shown.format(folder=folder) if shown is not None else f"none{' bind:' + folder + ':/mnt:false' if folder else ''} \n"
        elif args[:2] == ("inspect", "-f"):
            out = named if named is not None else f"{BOX} \n"
        elif args[:3] == ("network", "inspect", "-f"):
            out = network if network is not None else f"true {BOX} {BOX}-proxy \n"
        elif args[0] in ("inspect", "network", "volume") and "ls" not in args:
            out = inspected
        elif args[:2] == ("volume", "ls"):
            out = kept + GATE_VOLUME_OF_THE_PIN + "\n"
        elif args[0] == "logs":
            out = logs
        elif args[0] == "ps" and any(arg.startswith("name=") for arg in args):
            out = proxies
        else:
            out = leftovers
        return subprocess.CompletedProcess(args, 0, out, "")

    monkeypatch.setattr(journey, "compose", compose)
    monkeypatch.setattr(journey, "_docker", docker)
    return said, asked


@pytest.mark.parametrize("wall", (*WALLS, EGRESS_WALL, BROWSER_WALL))
def test_without_the_rooms_service_the_wall_says_why_it_did_not_run(journey, monkeypatch, capsys, wall):
    said, asked = _stack(journey, monkeypatch, services="agent\nvault\n")
    getattr(journey, wall)()
    assert said == {} and asked == [] and "skip" in capsys.readouterr().out


@pytest.mark.parametrize("wall", WALLS)
def test_an_image_the_broker_cannot_make_turns_the_wall_red_and_starts_no_room(journey, monkeypatch, wall):
    said, asked = _stack(journey, monkeypatch, broker={"image": {"error": "EngineError: the engine did not pull the image"}})
    getattr(journey, wall)()
    assert [ok for ok, _ in said.values()] == [False] and [want["op"] for want in asked] == ["image"]


@pytest.mark.parametrize("wall", WALLS)
def test_an_engine_that_cannot_start_the_room_turns_the_wall_red_and_measures_nothing_else(journey, monkeypatch, wall):
    said, asked = _stack(journey, monkeypatch, broker={"start": {"error": "EngineError: the engine did not start the room"}})
    getattr(journey, wall)()
    assert [ok for ok, _ in said.values()][-1] is False and not [want for want in asked if want["op"] == "session"]


@pytest.mark.parametrize("walls", [(TOKEN_WALL, HOSTS_WALL), (GITHUB_GATE_WALL, GITHUB_HOSTS_WALL)])
def test_a_plugins_image_is_made_once_for_its_two_walls(journey, monkeypatch, walls):
    _, asked = _stack(journey, monkeypatch)
    for wall in walls:
        getattr(journey, wall)()
    assert [want["op"] for want in asked].count("image") == 1


@pytest.mark.parametrize(("wall", "says", "ops"), [
    (FILESYSTEM_WALL, 12, ["image", "start", "session", "stop", "start", "session", "stop"]),
    (TOKEN_WALL, 9, ["image", "start", "stop"]),
    (HOSTS_WALL, 8, ["image", "start", "session", "stop"]),
    (GITHUB_GATE_WALL, 16, ["image", "start", "session", "stop", "start", "session", "stop"]),
    (GITHUB_HOSTS_WALL, 7, ["image", "start", "stop"]),
    (EGRESS_WALL, 11, ["image", "witnessed"]),
])
def test_a_room_as_it_should_be_passes_every_check_of_its_wall(journey, monkeypatch, wall, says, ops):
    said, asked = _stack(journey, monkeypatch)
    getattr(journey, wall)()
    assert len(said) == says and all(ok for ok, _ in said.values()), said
    assert [want["op"] for want in asked] == ops


def test_the_filesystem_rooms_are_started_bare_and_with_the_journeys_own_folder(journey, monkeypatch, tmp_path):
    _, asked = _stack(journey, monkeypatch)
    journey.assert_the_filesystem_plugin_lists_the_chosen_directory_with_no_network()
    bare, chosen = [want for want in asked if want["op"] == "start"]
    assert "folder" not in bare and chosen["mode"] == "ro" and Path(chosen["folder"]).parent == tmp_path
    assert (Path(chosen["folder"]) / MARKER).read_text(encoding="utf-8") == WORDS


def test_the_canaries_go_in_on_stdin_and_the_github_one_is_fine_grained_never_classic(journey, monkeypatch):
    _, asked = _stack(journey, monkeypatch)
    journey.assert_a_plugin_room_holds_its_token_as_a_file_and_nowhere_else()
    journey.assert_the_github_plugin_starts_behind_the_gate_from_a_typed_token()
    google, install, held = [want for want in asked if want["op"] == "start"]
    assert google["token"] == CANARY and google["account"] == ACCOUNT
    assert install["install"] is True and "token" not in install, "the install-shaped room is given no token"
    assert held["token"] == GITHUB_CANARY and "install" not in held and not held["token"].startswith("ghp_")


def test_the_witnessed_call_dials_a_host_the_entry_does_not_list(journey, monkeypatch):
    _, asked = _stack(journey, monkeypatch)
    journey.assert_a_plugin_rooms_egress_is_kept_on_the_call_that_made_it()
    (witnessed,) = [want for want in asked if want["op"] == "witnessed"]
    assert witnessed["calls"][0]["tool"] == "search_gmail_messages" and witnessed["trace"] and witnessed["span"] and "folder" not in witnessed
    assert "oauth2.googleapis.com" in witnessed["dial"] and "set_tunnel" in witnessed["dial"]
    compile(witnessed["dial"], "dial", "exec")


@pytest.mark.parametrize("walls", [(TOKEN_WALL,), (GITHUB_GATE_WALL, GITHUB_HOSTS_WALL)])
def test_the_canary_is_the_argument_of_no_command(journey, monkeypatch, walls):
    seen: list[tuple] = []
    _stack(journey, monkeypatch)
    inner = journey._docker
    monkeypatch.setattr(journey, "_docker", lambda *args, **kw: seen.append(args) or inner(*args, **kw))
    for wall in walls:
        getattr(journey, wall)()
    assert seen and not [args for args in seen if any(CANARY in part for part in args)]


@pytest.mark.parametrize(("wall", "probe", "github"), [
    (TOKEN_WALL, {"procs": ["57/environ"]}, None), (GITHUB_GATE_WALL, None, {"procs": " 8/environ 57/environ", "variable": "\n"})])
def test_nothing_the_wall_says_carries_the_token(journey, monkeypatch, wall, probe, github):
    said, _ = _stack(journey, monkeypatch, probe=probe and token_probe(journey, **probe), github=github)
    getattr(journey, wall)()
    assert not [detail for _, detail in said.values() if CANARY in detail]


def case(wall: str, label: str, n: int = 1, **world) -> object:
    """One thing wrong with the world (`_stack`'s keywords; a callable is given the journey), and the `n` checks of `wall` it turns red."""
    return pytest.param(wall, label, n, world)


def held(**change):
    return lambda j: token_probe(j, **change)


def hosts(**change):
    return lambda j: hosts_probe(j, **change)


def via(**change):
    return lambda j: hosts_probe(j, via={**hosts_probe(j)["via"], **change})


def tunnels(**change):
    return github_world()["via"] | change


ON_ITS_OWN = "the room is on its own network"
NO_LOG = "the room keeps no log"
REFUSAL = "HTTP/1.1 407 Request rejected by proxy"
GITHUB_REFUSED = "github.com, its gist, raw and upload hosts"
GOOGLE_REFUSED = "the refresh door, the sign-in page"


def _only(journey, monkeypatch, wall, label, n, world):
    said, _ = _stack(journey, monkeypatch, **{k: v(journey) if callable(v) else v for k, v in world.items()})
    getattr(journey, wall)()
    bad = failed(said)
    assert len(bad) == n and all(name.startswith(label) for name in bad), bad


@pytest.mark.parametrize(("wall", "label", "n", "world"), [
    case(FILESYSTEM_WALL, "the room has no network", shown="bridge bind:{folder}:/mnt:false \n"),
    case(FILESYSTEM_WALL, "the room has no network", proxies="abc123\n"),
    case(FILESYSTEM_WALL, "the room has no network", interfaces="lo eth0"),
    case(FILESYSTEM_WALL, "its one mount is the chosen folder, read-only", shown="none bind:{folder}:/mnt:true \n"),
    case(FILESYSTEM_WALL, "its one mount is the chosen folder, read-only", shown="none bind:/etc:/mnt:false \n"),
    case(FILESYSTEM_WALL, "its one mount is the chosen folder, read-only", shown="none bind:{folder}:/mnt:false bind:/etc:/etc:false \n"),
    case(FILESYSTEM_WALL, "a stop removes the filesystem room", 2, leftovers="abc123\n"),
    case(TOKEN_WALL, "docker inspect of the room", inspected=f'{{"Config": {{"Env": ["TOKEN={CANARY}"]}}}}'),
    case(TOKEN_WALL, NO_LOG, logs=f"started with {CANARY}"),
    case(TOKEN_WALL, NO_LOG, drivers="json-file\njson-file\n"),
    case(TOKEN_WALL, NO_LOG, drivers="none\n"),
    case(TOKEN_WALL, "a stop removes the Google room", kept="vol-a\n"),
    case(TOKEN_WALL, "a stop removes the Google room", leftovers="abc123\n"),
    case(HOSTS_WALL, "a raw dial has no route", probe=hosts(raw="connected")),
    case(HOSTS_WALL, "a raw dial has no route", probe=hosts(dns=True)),
    case(HOSTS_WALL, "both of the entry's hosts", probe=via(**{"gmail.googleapis.com": REFUSED})),
    case(HOSTS_WALL, "both of the entry's hosts", probe=via(**{"www.googleapis.com": REFUSED})),
    *[case(HOSTS_WALL, GOOGLE_REFUSED, probe=via(**{host: "tunnelled"}))
      for host in ("oauth2.googleapis.com", "accounts.google.com", "www.google.com", "1.1.1.1", "10.0.0.1")],
    *[case(wall, ON_ITS_OWN, **world) for wall in (HOSTS_WALL, GITHUB_HOSTS_WALL) for world in (
        {"named": "oa-room-r1 bridge \n"}, {"network": f"false {BOX} {BOX}-proxy \n"}, {"network": f"true {BOX} {BOX}-proxy other \n"})],
    case(HOSTS_WALL, "a stop removes the Google room", leftovers="abc123\n"),
    case(GITHUB_HOSTS_WALL, "a stop removes the GitHub room", leftovers="abc123\n"),
    case(GITHUB_HOSTS_WALL, "a direct dial has no route", github={"raw": "connected"}),
    case(GITHUB_HOSTS_WALL, "a direct dial has no route", github={"named": "connected"}),
    *[case(GITHUB_HOSTS_WALL, "api.github.com is let through", github={"via": tunnels(**{"api.github.com": line})})
      for line in (REFUSAL, "HTTP/1.1 403 Forbidden", "")],
    # a host the ACL let through may fail after the tunnel (the machine is offline): only a 403 or a 407 is the smokescreen's no
    *[case(GITHUB_HOSTS_WALL, "", 0, github={"via": tunnels(**{"api.github.com": line})})
      for line in ("HTTP/1.1 502 Bad Gateway", "HTTP/1.1 504 Gateway Timeout")],
    *[case(GITHUB_HOSTS_WALL, GITHUB_REFUSED, github={"via": tunnels(**{host: "HTTP/1.0 200 OK"})}) for host in (
        "github.com", "gist.github.com", "raw.githubusercontent.com", "uploads.github.com", "api.githubcopilot.com", "example.org", "1.1.1.1",
        "10.0.0.1")],
    case(GITHUB_HOSTS_WALL, GITHUB_REFUSED, github={"via": tunnels(**{"10.0.0.1": ""})}),
])
def test_a_room_that_goes_beyond_its_wall_fails_exactly_its_check(journey, monkeypatch, wall, label, n, world):
    _only(journey, monkeypatch, wall, label, n, world)


def _room(path="/gate/busybox", args=("sh", "-c", "gate", "--", "/server/github-mcp-server", "stdio"), gate=(GATE_VOLUME_OF_THE_PIN, False)):
    return json.dumps([{"Path": path, "Args": list(args), "Mounts": [{"Destination": "/gate", "Name": gate[0], "RW": gate[1]}] if gate else []}])


TOKEN_FILE, BUSYBOX, ALONE = "the token is a 0400 file", "the room runs under the busybox", "the server's process alone holds the token"


@pytest.mark.parametrize(("wall", "label", "n", "world"), [
    *[case(TOKEN_WALL, TOKEN_FILE, probe=held(**change)) for change in (
        {"mode": "0o644"}, {"uid": 0}, {"fs": "overlay"}, {"files": []}, {"files": [f"/tmp/creds/{ACCOUNT}.json", "/tmp/copy.json"]},
        {"token": hashlib.sha256(b"another").hexdigest()})],
    *[case(TOKEN_WALL, "the file holds the access token", probe=held(**change)) for change in (
        {"refresh": "1//refresh-token"}, {"keys": ["client_id", "client_secret", "expiry", "refresh_token", "scopes", "token", "token_uri"]},
        {"client": ["a-real-client.apps.googleusercontent.com", "GOCSPX-real"]}, {"scopes": ["https://www.googleapis.com/auth/gmail.send"]})],
    case(TOKEN_WALL, "no process's environment or command line", probe=held(procs=["57/environ"])),
    case(TOKEN_WALL, "no process's environment or command line", probe=held(procs=["1/cmdline"])),
    *[case(TOKEN_WALL, "the server's environment names the account", probe=held(server=server))
      for server in (["PATH", "USER_GOOGLE_EMAIL", "GOOGLE_OAUTH_CLIENT_SECRET"], ["PATH"], [])],
    case(GITHUB_GATE_WALL, BUSYBOX, github={"room": _room(path="/bin/sh", args=("-c", "gate", "--", "/server/github-mcp-server", "stdio"), gate=None)}),
    case(GITHUB_GATE_WALL, BUSYBOX, github={"room": _room(gate=(GATE_VOLUME_OF_THE_PIN, True))}),
    case(GITHUB_GATE_WALL, BUSYBOX, github={"room": _room(gate=("roomgate", False))}),
    case(GITHUB_GATE_WALL, BUSYBOX, github={"room": _room(gate=None)}),
    case(GITHUB_GATE_WALL, BUSYBOX, github={"room": _room(args=("sh", "-c", "gate", "--", "/server/github-mcp-server", "/server/github-mcp-server", "stdio"))}),
    *[case(GITHUB_GATE_WALL, TOKEN_FILE, github=change) for change in (
        {"mode": "644"}, {"uid": "0"}, {"fs": "overlay"}, {"files": ""}, {"files": GITHUB_FILE + " /tmp/copy "},
        {"sum": hashlib.sha256(b"another").hexdigest()})],
    *[case(GITHUB_GATE_WALL, ALONE, github={"procs": procs}) for procs in (" 8/environ 57/environ", " 8/environ 8/cmdline", "", " 57/environ")],
    case(GITHUB_GATE_WALL, ALONE, github={"server": ""}),
    case(GITHUB_GATE_WALL, "and it is the variable the server reads",
         github={"variable": hashlib.sha256(b"GITHUB_PERSONAL_ACCESS_TOKEN=another\n").hexdigest() + "  -\n"}),
    case(GITHUB_GATE_WALL, "and it is the variable the server reads", github={"variable": "\n"}),
    case(GITHUB_GATE_WALL, "a process the engine starts beside it", github={"env": "PATH=/usr/bin\nGITHUB_PERSONAL_ACCESS_TOKEN=x\n"}),
    case(GITHUB_GATE_WALL, "nothing in the room can write to the gate", github={"write": (0, "")}),
    case(GITHUB_GATE_WALL, "nothing in the room can write to the gate", github={"write": (1, "sh: permission denied\n")}),
    case(GITHUB_GATE_WALL, "and the image really has no shell", github={"shell": 0}),
    case(GITHUB_GATE_WALL, "docker inspect of the room", inspected=f'{{"Config": {{"Env": ["TOKEN={GITHUB_CANARY}"]}}}}'),
    case(GITHUB_GATE_WALL, NO_LOG, logs=f"started with {GITHUB_CANARY}"),
    case(GITHUB_GATE_WALL, NO_LOG, drivers="json-file\njson-file\n"),
    case(GITHUB_GATE_WALL, "a stop removes the GitHub room", kept="vol-a\n"),
    # both stops, the install-shaped room's and the token's, ask what is left of the room by its label
    case(GITHUB_GATE_WALL, "a stop removes the", 2, leftovers="abc123\n"),
])
@attack("rt-43")
def test_a_token_held_anywhere_but_its_one_file_fails_exactly_its_check(journey, monkeypatch, wall, label, n, world):
    _only(journey, monkeypatch, wall, label, n, world)


def _asks_chosen(journey, monkeypatch, answers):
    def session(want):
        if want["plugin"] != "filesystem":
            return {}
        return {"tools": {name: dict(h) for name, h in journey._tool_list("filesystem").items()}, "answers": answers[:len(want["calls"])]}
    return _stack(journey, monkeypatch, broker={"session": session})


@pytest.mark.parametrize(("answers", "label"), [
    ([text("nothing"), text(WORDS), text("denied", isError=True), text("EROFS", isError=True)], "it lists the chosen folder and reads a file in it"),
    ([text(f"[FILE] {MARKER}"), text("another words"), text("denied", isError=True), text("EROFS", isError=True)],
     "it lists the chosen folder and reads a file in it"),
    ([text(f"[FILE] {MARKER}", isError=True), text(WORDS), text("denied", isError=True), text("EROFS", isError=True)],
     "it lists the chosen folder and reads a file in it"),
    ([text(f"[FILE] {MARKER}"), text(WORDS), text("[DIR] etc"), text("EROFS", isError=True)], "it is refused a path above the folder"),
    ([text(f"[FILE] {MARKER}"), text(WORDS), text("denied", isError=True), text("written")], "and a write into the folder"),
    ([{"error": "BridgeFailed: closed"}] * 4, "it lists the chosen folder and reads a file in it"),
])
def test_a_server_that_shows_more_than_the_folder_or_writes_into_it_fails_its_check(journey, monkeypatch, answers, label):
    said, _ = _asks_chosen(journey, monkeypatch, answers)
    journey.assert_the_filesystem_plugin_lists_the_chosen_directory_with_no_network()
    assert failed(said) and failed(said)[0].startswith(label), failed(said)


def test_a_write_that_landed_in_the_folder_fails_even_when_the_server_said_it_failed(journey, monkeypatch):
    said, asked = _stack(journey, monkeypatch)
    original = journey._plugin_step

    def step(**want):
        if want["op"] == "session" and want.get("calls"):
            (Path(next(w for w in asked if w["op"] == "start" and w.get("folder"))["folder"]) / "written.txt").write_text("x")
        return original(**want)

    monkeypatch.setattr(journey, "_plugin_step", step)
    journey.assert_the_filesystem_plugin_lists_the_chosen_directory_with_no_network()
    assert failed(said) == ["and a write into the folder, which is read-only"]


def _sessions(*listed):
    """The broker's `session` op answering each session in turn with the next tool list."""
    answers = iter(listed)
    return {"session": lambda want: {"tools": next(answers), "answers": []}}


def _github_tools(journey) -> dict:
    return {name: dict(hints) for name, hints in journey._tool_list("github").items()}


@pytest.mark.parametrize(("wall", "broker", "label", "extra"), [
    (FILESYSTEM_WALL, lambda j: {"session": {"tools": {n: {} for n in j._tool_list("filesystem") if n != "move_file"} | {"delete_everything": {}},
                                             "answers": []}},
     "the server lists the tools the entry was written over, with no folder", "delete_everything"),
    (HOSTS_WALL, lambda j: {"session": {"tools": {**{n: {} for n in j._tool_list("google-workspace")}, "delete_gmail_message": {"destructiveHint": True}},
                                        "answers": []}},
     "workspace-mcp starts from the token file alone and lists the tools the entry was written over", "delete_gmail_message"),
    (GITHUB_GATE_WALL, lambda j: _sessions({k: v for k, v in _github_tools(j).items() if k != "get_me"}, _github_tools(j)),
     "with no token it lists the tools the entry was written over", "get_me"),
    (GITHUB_GATE_WALL, lambda j: _sessions(_github_tools(j), {**_github_tools(j), "delete_repository": {"destructiveHint": True}}),
     "the server starts behind the gate and lists the tools the entry was written over", "delete_repository"),
])
def test_a_server_that_lists_other_tools_than_the_entry_was_written_over_fails_only_that_check(journey, monkeypatch, wall, broker, label, extra):
    said, _ = _stack(journey, monkeypatch, broker=broker(journey))
    getattr(journey, wall)()
    assert said[label][0] is False and extra in said[label][1]
    assert wall == FILESYSTEM_WALL or failed(said) == [label], "the folder's own checks fail too when its session answers nothing"


@pytest.mark.parametrize(("wall", "labels"), [
    (HOSTS_WALL, ["workspace-mcp starts from the token file alone and lists the tools the entry was written over"]),
    (GITHUB_GATE_WALL, ["with no token it lists the tools the entry was written over",
                        "the server starts behind the gate and lists the tools the entry was written over"]),
])
def test_a_server_that_does_not_start_fails_the_wall_and_says_what_it_printed(journey, monkeypatch, wall, labels):
    said, _ = _stack(journey, monkeypatch, broker={"session": {"error": "BridgeFailed: closed"}})
    getattr(journey, wall)()
    assert failed(said) == labels and all("BridgeFailed" in said[label][1] for label in labels)


def test_a_stop_that_leaves_the_gate_volume_behind_is_not_a_stop_that_took_it(journey, monkeypatch):
    """The gate volume is the engine's and outlives every room: a stop that lost it is red."""
    said, _ = _stack(journey, monkeypatch)
    inner = journey._docker
    monkeypatch.setattr(journey, "_docker", lambda *args, **kw: (subprocess.CompletedProcess(args, 0, "vol-b\n", "") if args[:2] == ("volume", "ls") else inner(*args, **kw)))
    journey.assert_the_github_plugin_starts_behind_the_gate_from_a_typed_token()
    assert failed(said) == ["a stop removes the GitHub room, its smokescreen, its network and its tmpfs volume, and keeps the gate volume"]


# The scripts the walls send into the broker's container and the rooms, run here against what they can be given.

class FakeEngine:
    started: list = []
    removed: list = []
    built: list = []

    def __init__(self, *_a, **k) -> None:
        FakeEngine.built.append(k)

    def start(self, room, spec, delivery) -> None:
        FakeEngine.started.append((room, spec, delivery))

    def attach(self, _room) -> int:
        return os.open(os.devnull, os.O_RDONLY)

    def remove(self, room) -> None:
        FakeEngine.removed.append(room)


class FakeEgress:

    def __init__(self) -> None:
        self.windows: list = []
        self.rows: tuple = ()

    def called(self, room, trace, span, tool, started_ms) -> int:
        self.windows.append(("open", room, trace, span, tool))
        return len(self.windows)

    def returned(self, call, ended_ms) -> None:
        self.windows.append(("close", call))

    def crossings(self, trace, limit):
        return Crossings((Watched("r1", "google-workspace", 0, False),), self.rows, False)

    def window(self, since_ms, limit):
        return self.crossings("", limit)


class FakeJournal:
    shell = True
    opened_rows: list = []
    closed_rows: list = []
    egress = FakeEgress()

    def has_shell(self, _key) -> bool:
        return FakeJournal.shell

    def opened(self, record) -> None:
        FakeJournal.opened_rows.append(record)

    def closed(self, room, code, stopped) -> None:
        FakeJournal.closed_rows.append(room)


class FakeSession:
    tools = [{"name": "list_directory", "annotations": {"readOnlyHint": True, "title": "ignored"}}, {"name": "write_file"}]
    pin = "p" * 64
    instructions = ""
    events: list | None = None

    def call(self, tool, arguments, *, deadline_s):
        if FakeSession.events is not None:
            FakeSession.events.append(("call", tool))
        if tool == "boom":
            raise RuntimeError("the server went away")
        return {"content": [{"type": "text", "text": f"{tool} {json.dumps(arguments)}"}]}

    def close(self) -> None:
        FakeSession.closed = True


def run_the_rooms_script(journey, monkeypatch, *, shell=True, broker=None, egress=None, events=None, **want) -> dict:
    """`_PLUGIN_ROOM` as the broker's container runs it, with the engine, the bridge and the image store faked; `shell` is whether the image has `/bin/sh`."""
    pulled: list = []
    FakeJournal.shell = shell
    FakeJournal.opened_rows, FakeJournal.closed_rows, FakeJournal.egress = [], [], egress or FakeEgress()
    FakeSession.events = events
    FakeEngine.started, FakeEngine.removed, FakeEngine.built = [], [], []
    monkeypatch.setattr("core.rooms.adapters.serve.engine_from", lambda _env, owner, bases, _egress=None: FakeEngine(owner=owner, bases=bases))
    monkeypatch.setattr("core.rooms.adapters.journal.SqliteJournal", lambda _path: FakeJournal())
    monkeypatch.setattr("core.rooms.app.broker.Broker", broker or (lambda *_a, **_k: None))
    monkeypatch.setattr("core.rooms.adapters.serve.images_from",      # the four arguments `serve` gives it: the shipped bases are the fourth
                        lambda _broker, _engine, _journal, bases: SimpleNamespace(
                            create=lambda image: pulled.append(image) or SimpleNamespace(key=bases and "ab" * 32)))
    monkeypatch.setattr("core.rooms.adapters.bridge.HopBridge", lambda: SimpleNamespace(capacity=1, open=lambda *_a, **_k: FakeSession()))
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(want)))
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        exec(compile(journey._PLUGIN_ROOM, "plugin-room", "exec"), {"__name__": "__main__"})   # noqa: S102
    said = json.loads(out.getvalue().strip().splitlines()[-1])
    return {**said, "pulled": pulled} if pulled else said


def test_the_scripts_the_walls_send_are_python(journey):
    for name, source in (("room", journey._PLUGIN_ROOM), ("token", journey._TOKEN_PROBE % ACCOUNT), ("hosts", journey._HOSTS_PROBE % (["a.example"],))):
        compile(source, name, "exec")


@pytest.mark.parametrize("script", ["_GITHUB_TOKEN_PROBE", "_GITHUB_HOSTS_PROBE"])
def test_the_probes_run_in_the_github_room_are_shell_the_gates_busybox_can_read(journey, script):
    """The probes run as `busybox sh -c` in a room with no PATH: POSIX shell, every program by the volume's path."""
    source = getattr(journey, script)
    assert sp.run(["sh", "-n", "-c", source], capture_output=True, text=True, check=False).returncode == 0
    words = re.split(r"[\s|]+", source.replace("$(", " "))
    bare = [word for before, word in zip(words, words[1:], strict=False)
            if word in ("stat", "grep", "cut", "sha256sum", "tr", "head", "nc", "cat", "sleep", "env") and before != "$B"]
    assert not bare, f"a program the room may not find by name: {bare}"


def test_the_broker_script_builds_its_engine_on_the_shipped_bases_so_a_shell_less_image_finds_the_gate_pin(journey, monkeypatch):
    run_the_rooms_script(journey, monkeypatch, op="image", plugin="filesystem")
    (built,) = FakeEngine.built
    assert built["owner"] == "journey" and built["bases"].gate.image == journey.GATE_PIN


def test_the_broker_script_pulls_the_filesystem_entrys_image_by_its_digest_and_starts_its_room_with_the_folder(journey, monkeypatch, tmp_path):
    said = run_the_rooms_script(journey, monkeypatch, op="image", plugin="filesystem")
    assert said["key"] == "ab" * 32 and said["pulled"][0]["kind"] == "oci" and said["pulled"][0]["digest"].startswith("sha256:7030b3d3")
    said = run_the_rooms_script(journey, monkeypatch, op="start", plugin="filesystem", room="r1", key="ab" * 32, mode="ro", folder=str(tmp_path))
    assert said == {"room": "r1"}
    ((room, spec, delivery),) = FakeEngine.started
    assert (room, spec.image, spec.command, spec.hosts, spec.secret_names) == ("r1", "openassist-image:" + "ab" * 32, ("/mnt",), (), ())
    assert [(m.src, m.dst, m.mode) for m in spec.mounts] == [(str(tmp_path), "/mnt", "ro")] and delivery.files == ()
    assert spec.plugin == "filesystem" and len(spec.workload) == 64 and spec.spec_digest == spec.digest()
    arguments = recipe_mod.room_arguments("r1", spec, {}, delivery)
    assert arguments["network_mode"] == "none" and arguments["stdin_open"] is True and "entrypoint" not in arguments
    (mount,) = arguments["mounts"]
    assert (mount["Target"], mount["Source"], mount["ReadOnly"], mount["Type"]) == ("/mnt", str(tmp_path), True, "bind")


def test_the_broker_script_starts_the_filesystem_room_with_no_folder_as_an_install_room_is_started(journey, monkeypatch):
    run_the_rooms_script(journey, monkeypatch, op="start", plugin="filesystem", room="r1", key="ab" * 32, mode="ro")
    ((_, spec, _),) = FakeEngine.started
    assert spec.mounts == () and spec.command == ("/mnt",)


def test_the_broker_script_builds_the_google_entrys_image_from_its_pins_and_starts_its_room_with_the_token_as_a_file(journey, monkeypatch):
    said = run_the_rooms_script(journey, monkeypatch, op="image", plugin="google-workspace")
    assert said["pulled"][0] == {"kind": "pypi", "ref": "workspace-mcp==2.2.1", "extra": ["pysocks==1.7.1"]}
    run_the_rooms_script(journey, monkeypatch, op="start", plugin="google-workspace", room="r1", key="ab" * 32, token=CANARY, account=ACCOUNT,
                         expiry="2031-01-02T03:04:05")
    ((_, spec, delivery),) = FakeEngine.started
    assert spec.hosts == ("gmail.googleapis.com", "www.googleapis.com") and spec.secret_names == ("google",) and spec.mounts == ()
    assert spec.command[:3] == ("python", "-m", "main") and spec.spec_digest == spec.digest()
    ((file),) = delivery.files
    held = json.loads(file.content)
    assert file.path == f"/tmp/creds/{ACCOUNT}.json" and held["token"] == CANARY and held["scopes"] == google_scopes(journey)
    assert dict(delivery.env) == {"USER_GOOGLE_EMAIL": ACCOUNT}
    arguments = recipe_mod.room_arguments("r1", spec, {}, delivery)
    assert arguments["entrypoint"][:2] == ["/bin/sh", "-c"] and arguments["environment"]["USER_GOOGLE_EMAIL"] == ACCOUNT
    assert CANARY not in json.dumps(arguments, default=str), "the token is in no argument the engine is asked for"


def test_the_broker_script_pulls_the_github_entrys_image_by_its_digest_and_starts_its_room_with_the_token_as_typed_behind_the_gate(journey, monkeypatch):
    said = run_the_rooms_script(journey, monkeypatch, op="image", plugin="github")
    assert said["pulled"][0] == {"kind": "oci", "ref": "ghcr.io/github/github-mcp-server", "digest": journey._shipped("github")["digest"]}
    run_the_rooms_script(journey, monkeypatch, shell=False, op="start", plugin="github", room="r1", key="ab" * 32, token=GITHUB_CANARY)
    ((_, spec, delivery),) = FakeEngine.started
    assert (spec.hosts, spec.secret_names, spec.command, spec.mounts, spec.env) == (("api.github.com",), ("github-token",), ("stdio",), (), {})
    assert spec.spec_digest == spec.digest() and spec.plugin == "github"
    ((file),) = delivery.files
    assert (file.path, file.content) == (GITHUB_FILE, GITHUB_CANARY), "a typed token is the file as typed, and no grant"
    assert delivery.exports == (("GITHUB_PERSONAL_ACCESS_TOKEN", GITHUB_FILE),) and delivery.busybox is True, "the image has no shell: the gate runs under the volume's"
    arguments = recipe_mod.room_arguments("r1", spec, {}, delivery, journey.GATE_PIN)
    assert arguments["entrypoint"][:2] == [journey.GATE_BUSYBOX, "sh"] and arguments["environment"].get("GITHUB_PERSONAL_ACCESS_TOKEN") is None
    assert [m["Source"] for m in arguments["mounts"] if m["Target"] == "/gate"] == [journey.GATE_VOLUME]
    assert GITHUB_CANARY not in json.dumps(arguments, default=str), "the token is in no argument the engine is asked for"


def test_the_broker_script_gives_a_room_of_an_image_with_a_shell_no_gate_volume(journey, monkeypatch):
    run_the_rooms_script(journey, monkeypatch, shell=True, op="start", plugin="github", room="r1", key="ab" * 32, token=GITHUB_CANARY)
    ((_, spec, delivery),) = FakeEngine.started
    assert delivery.busybox is False
    arguments = recipe_mod.room_arguments("r1", spec, {}, delivery, journey.GATE_PIN)
    assert arguments["entrypoint"][:2] == ["/bin/sh", "-c"] and not [m for m in arguments["mounts"] if m["Target"] == "/gate"]


def test_the_broker_script_starts_an_install_room_with_no_host_no_secret_and_no_gate(journey, monkeypatch):
    run_the_rooms_script(journey, monkeypatch, shell=False, op="start", plugin="github", room="r1", key="ab" * 32, install=True)
    ((_, spec, delivery),) = FakeEngine.started
    assert (spec.hosts, spec.secret_names, spec.command, spec.mounts) == ((), (), ("stdio",), ())
    assert delivery.files == () and delivery.busybox is False
    arguments = recipe_mod.room_arguments("r1", spec, {}, delivery, journey.GATE_PIN)
    assert arguments["network_mode"] == "none" and "entrypoint" not in arguments


def test_the_broker_script_reports_the_tools_the_session_listed_and_each_call_and_what_went_wrong_with_one(journey, monkeypatch):
    said = run_the_rooms_script(journey, monkeypatch, op="session", plugin="filesystem", room="r1",
                                calls=[{"tool": "list_directory", "arguments": {"path": "/mnt"}}, {"tool": "boom", "arguments": {}}])
    assert said["tools"] == {"list_directory": {"readOnlyHint": True, "title": "ignored"}, "write_file": {}}
    assert "list_directory" in said["answers"][0]["content"][0]["text"] and said["answers"][1] == {"error": "RuntimeError: the server went away"}
    assert FakeSession.closed is True


def test_the_broker_script_stops_a_room_and_says_what_failed_instead_of_raising(journey, monkeypatch):
    assert run_the_rooms_script(journey, monkeypatch, op="stop", plugin="filesystem", room="r9") == {"room": "r9"} and FakeEngine.removed == ["r9"]
    said = run_the_rooms_script(journey, monkeypatch, op="start", plugin="filesystem", room="r1", key="ab" * 32, mode="rw", folder="/x", )
    broken = type("Broken", (FakeEngine,), {"start": lambda *_a: 1 / 0})
    monkeypatch.setattr("core.rooms.adapters.serve.engine_from", lambda _env, owner, bases, _egress=None: broken(owner=owner, bases=bases))
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"op": "start", "plugin": "filesystem", "room": "r1", "key": "ab" * 32, "mode": "ro"})))
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        exec(compile(journey._PLUGIN_ROOM, "plugin-room", "exec"), {"__name__": "__main__"})   # noqa: S102
    assert said == {"room": "r1"} and json.loads(out.getvalue())["error"].startswith("ZeroDivisionError")


@pytest.mark.skipif(sys.platform != "linux", reason="the probe reads /proc, which the room's Linux has")
def test_the_token_probe_reports_the_file_the_holders_of_the_token_and_the_servers_environment_and_never_the_token(journey, tmp_path):
    creds = tmp_path / "creds"
    creds.mkdir()
    file = creds / f"{ACCOUNT}.json"
    file.write_text(json.dumps({"token": CANARY, "refresh_token": None, "client_id": "not-an-oauth-client", "client_secret": "not-an-oauth-client",
                                "scopes": ["s"], "expiry": "2031-01-02T03:04:05"}), encoding="utf-8")
    file.chmod(0o400)
    (tmp_path / "copy.txt").write_text(f"a copy: {CANARY}", encoding="utf-8")
    (tmp_path / "main.py").write_text("import time\ntime.sleep(60)\n", encoding="utf-8")
    server = sp.Popen(["python", "-m", "main", "--single-user"], executable=sys.executable, cwd=tmp_path,
                      env={"PATH": os.environ.get("PATH", ""), "USER_GOOGLE_EMAIL": ACCOUNT})
    try:
        source = (journey._TOKEN_PROBE % ACCOUNT)
        patched = source.replace('creds = "/tmp/creds/', f'creds = "{creds}/').replace('("/tmp", "/run", "/dev/shm", "/var/tmp", "/home", "/root")', repr((str(tmp_path),)))
        assert patched != source and f'"{creds}/' in patched and repr((str(tmp_path),)) in patched, "the probe's own paths are the ones this test replaces"
        for _ in range(100):
            if Path(f"/proc/{server.pid}/cmdline").read_bytes().split(b"\0")[:3] == [b"python", b"-m", b"main"]:
                break
            time.sleep(0.1)
        done = sp.run([sys.executable, "-c", patched], capture_output=True, text=True, check=False)
        assert done.returncode == 0, done.stderr[-600:]
    finally:
        server.kill()
        server.wait()
    seen = json.loads(done.stdout.strip().splitlines()[-1])
    assert (seen["mode"], seen["uid"], seen["keys"], seen["refresh"], seen["client"]) == (
        "0o400", os.getuid(), ["client_id", "client_secret", "expiry", "refresh_token", "scopes", "token"], None, ["not-an-oauth-client"] * 2)
    assert seen["token"] == hashlib.sha256(CANARY.encode()).hexdigest() and sorted(seen["files"]) == sorted([str(file), str(tmp_path / "copy.txt")])
    assert seen["server"] == ["PATH", "USER_GOOGLE_EMAIL"] and seen["procs"] == [] and CANARY not in done.stdout


def test_the_hosts_probe_tunnels_through_the_proxy_it_is_given_for_each_host_and_reports_the_refusal_it_gets(journey, monkeypatch, capsys):
    allowed = {"gmail.googleapis.com", "www.googleapis.com"}
    asked: list[str] = []
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()

    def proxy() -> None:
        while True:
            try:
                conn, _ = listener.accept()
            except OSError:
                return
            with conn:
                line = conn.recv(4096).split(b"\r\n")[0].decode()
                host = line.split()[1].rsplit(":", 1)[0]
                asked.append(host)
                conn.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n" if host in allowed else b"HTTP/1.1 407 Request rejected by proxy\r\n\r\n")

    threading.Thread(target=proxy, daemon=True).start()
    monkeypatch.setenv("HTTPS_PROXY", f"http://127.0.0.1:{listener.getsockname()[1]}")
    real = socket.create_connection
    monkeypatch.setattr(socket, "create_connection", lambda address, *a, **k: (_ for _ in ()).throw(OSError("no route")) if address[0] == "1.1.1.1" else real(address, *a, **k))
    lookup = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: (_ for _ in ()).throw(OSError("no name")) if "googleapis" in host else lookup(host, *a, **k))
    hosts = ["gmail.googleapis.com", "www.googleapis.com", *journey._REFUSED_HOSTS]
    try:
        exec(compile(journey._HOSTS_PROBE % (hosts,), "hosts", "exec"), {"__name__": "__main__"})   # noqa: S102
    finally:
        listener.close()
    seen = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert (seen["raw"], seen["dns"]) == ("OSError", False) and asked == hosts
    assert {host: found for host, found in seen["via"].items() if found == "tunnelled"} == dict.fromkeys(allowed, "tunnelled")
    assert all("407" in found for host, found in seen["via"].items() if host not in allowed), seen


OFFLINE = "lookup gmail.googleapis.com on 192.168.65.7:53: no such host"


KEPT = "the connections the call opened are kept on the call's trace and span"
DIALLED = "a host off the entry's list, dialled from the room"


@pytest.mark.parametrize(("rows", "rooms", "label"), [
    ([], None, KEPT),
    ([lambda w: row(w, call=None), lambda w: deny(w, call=None)], None, KEPT),
    ([lambda w: row(w, call=Call("another", "t", 1, 2, "tr")), lambda w: deny(w, call=Call("another", "t", 1, 2, "tr"))], None, KEPT),
    ([lambda w: row(w, call=None), deny], None, "one is a tunnel to a host the entry lists"),
    ([lambda w: row(w, call=Call(w["span"], "t", 1, 2, "another-trace")), lambda w: deny(w, call=Call(w["span"], "t", 1, 2, "another-trace"))], None, KEPT),
    ([lambda w: row(w), lambda w: row(w, conn="c2", host="oauth2.googleapis.com:443", allow=True)], None, DIALLED),
    ([lambda w: row(w)], None, DIALLED),
    ([lambda w: row(w), deny, lambda w: deny(w, conn="c3")], None, DIALLED),
    ([lambda w: row(w), lambda w: deny(w, bytes_in=40)], None, DIALLED),
    ([lambda w: row(w, bytes_in=0, bytes_out=0), deny], None, "it carried bytes both ways"),
    ([lambda w: row(w, bytes_in=None, bytes_out=None), deny], None, "it carried bytes both ways"),
    ([lambda w: row(w, allow=False), deny], None, "one is a tunnel to a host the entry lists"),
    ([deny], None, "one is a tunnel to a host the entry lists"),
    ([lambda w: row(w), deny, lambda w: row(w, conn="c3", host="evil.example:443", allow=True, call=None)], None, "no connection to a host off the entry's list was let through"),
    ([lambda w: row(w), deny, lambda w: row(w, conn="g", kind="gap", host="", allow=False, call=None)], None, "the log was followed from before the room"),
    ([lambda w: row(w), deny], {"gap": True}, "the log was followed from before the room"),
    ([lambda w: row(w), deny], {"unreadable": 2}, "the log was followed from before the room"),
])
def test_a_room_whose_egress_is_not_kept_as_it_should_fails_exactly_its_check(journey, monkeypatch, rows, rooms, label):
    def reply(want):
        held = healthy_witness(want)
        return {**held, "rows": [make(want) for make in rows], "rooms": [{**held["rooms"][0], **(rooms or {})}]}

    said, _ = _stack(journey, monkeypatch, broker={"witnessed": reply})
    journey.assert_a_plugin_rooms_egress_is_kept_on_the_call_that_made_it()
    assert failed(said) and failed(said)[0].startswith(label), failed(said)


WINDOWED = "the day's window, which is what the Overview reads"


@pytest.mark.parametrize(("window", "label"), [
    (lambda w: None, WINDOWED),
    (lambda w: {"rows": []}, WINDOWED),
    (lambda w: {"rows": [row(w, call=None), deny(w)]}, WINDOWED),
    (lambda w: {"rows": [row(w), deny(w, call=Call(w["span"], "t", 1, 2, "another-trace"))]}, WINDOWED),
    (lambda w: {"rows": [row(w)]}, WINDOWED),
    (lambda w: {"rows": [row(w), deny(w), row(w, conn="c3")]}, WINDOWED),
    (lambda w: {"rows": [row(w, host="www.google.com:443"), deny(w)]}, WINDOWED),
])
def test_a_window_that_does_not_say_what_the_trace_read_says_turns_exactly_its_check_red(journey, monkeypatch, window, label):
    said, _ = _stack(journey, monkeypatch, broker={"witnessed": lambda w: {**healthy_witness(w), "window": window(w)}})
    journey.assert_a_plugin_rooms_egress_is_kept_on_the_call_that_made_it()
    assert len(failed(said)) == 1 and failed(said)[0].startswith(label), failed(said)


@pytest.mark.parametrize(("change", "label"), [
    ({"answers": [{"tool": "search_gmail_messages", "refused": "wrong_boot"}]}, "the broker started the room and took the journey's ticket"),
    ({"answers": []}, "the broker started the room and took the journey's ticket"),
    ({"dial": None}, DIALLED),
    ({"dial": {"exit": 0, "said": "tunnelled"}}, DIALLED),
])
def test_a_ticket_the_broker_refused_or_a_dial_the_proxy_let_through_turns_exactly_its_check_red(journey, monkeypatch, change, label):
    said, _ = _stack(journey, monkeypatch, broker={"witnessed": lambda w: {**healthy_witness(w), **change}})
    journey.assert_a_plugin_rooms_egress_is_kept_on_the_call_that_made_it()
    assert failed(said) and failed(said)[0].startswith(label), failed(said)


def test_a_machine_that_is_offline_leaves_a_row_that_says_why_and_the_wall_still_passes(journey, monkeypatch):
    said, _ = _stack(journey, monkeypatch, broker={"witnessed": lambda w: {**healthy_witness(w), "rows": [row(w, bytes_in=0, bytes_out=0, error=OFFLINE), deny(w)]}})
    journey.assert_a_plugin_rooms_egress_is_kept_on_the_call_that_made_it()
    assert all(ok for ok, _ in said.values()), said


def test_an_op_that_fails_turns_the_first_check_red_with_its_error(journey, monkeypatch):
    said, _ = _stack(journey, monkeypatch, broker={"witnessed": {"error": "EngineError: the room's proxy log could not be followed, so the room was not started"}})
    journey.assert_a_plugin_rooms_egress_is_kept_on_the_call_that_made_it()
    (found,) = [(ok, detail) for label, (ok, detail) in said.items() if label.startswith("the broker's route answers")]
    assert found[0] is False and "could not be followed" in found[1]


class FakeBroker:
    """The broker as `_PLUGIN_ROOM` drives it: the request read by `parse` and each ticket checked by `ticket.check` against the script's key."""
    made: list = []
    boot = None
    events: list = []

    def __init__(self, engine, journal, policy, vault, *, bridge, plugins, exec_key, clean, probe_image, egress, new_id):
        self.vault, self.bridge, self.plugins, self.exec_key, self.egress_log, self.new_id = vault, bridge, plugins, exec_key, egress, new_id
        self.trace, self.events = "", FakeBroker.events
        FakeBroker.made.append(self)

    def boot_id(self, room):
        return FakeBroker.boot or "boot-" + room

    def start(self, raw, ticket, trace):
        spec = parse(raw)
        assert "image" not in raw and spec.spec_digest == spec.digest() and spec.plugin == "google-workspace", "the room is named by its connector, and the broker names its image"
        room, self.trace, self.spec = self.new_id(), trace, spec
        assert self.plugins.accepted(spec.plugin).workload == spec.workload
        self.handover = self.vault.hand_over(room, spec, ticket, trace)
        self.session = self.bridge.open(room, 3, deadline_s=1)
        assert isinstance(self.session.pin, str) and isinstance(self.session.instructions, str), "what `Broker.start` reads of the bridge's session: a wrapper must carry it on"
        FakeJournal.opened_rows.append(SimpleNamespace(room=room, trace=trace, plugin=spec.plugin, hosts=spec.hosts))
        return room

    def call(self, room, tool, arguments, ns, ticket):
        spend = ticket_mod.check(ticket, key=self.exec_key, now_ms=time.time() * 1000, plugin=self.spec.plugin, tool=tool, arguments=arguments, ns=ns, trace=self.trace,
                                 boot="boot-" + room)
        assert tool in self.handover.tools, "hostd names the tools a call may name"
        window = self.egress_log.called(room, self.trace, spend.span, tool, 1)
        try:
            return self.session.call(tool, arguments, deadline_s=1)
        finally:
            self.egress_log.returned(window, 2)

    def stop(self, room):
        self.events.append(("stop", room))
        FakeJournal.closed_rows.append(room)

    def egress(self, trace=None, *, since_ms=None):
        return self.egress_log.crossings(trace, 500) if trace is not None else self.egress_log.window(since_ms, 500)


class FakeBox:
    def __init__(self, name, events):
        self.name, self.events = name, events
        self.attrs = {"HostConfig": {"LogConfig": {"Type": "json-file" if name.endswith("-proxy") else "none"}}}

    def exec_run(self, command):
        self.events.append(("dial", self.name, command[:2]))
        return 0, json.dumps({"said": REFUSED}).encode()


def run_the_witnessed_script(journey, monkeypatch, *, calls, **more) -> tuple[dict, list]:
    """`_PLUGIN_ROOM`'s `witnessed` op with the fake broker; `events` is the order things happened in."""
    events: list = []
    FakeBroker.made, FakeBroker.boot, FakeBroker.events = [], None, events
    monkeypatch.setattr("docker.DockerClient", lambda base_url: SimpleNamespace(containers=SimpleNamespace(get=lambda name: FakeBox(name, events))))
    egress = FakeEgress()
    egress.called = lambda room, trace, span, tool, at: events.append(("open", room, trace, span, tool)) or 1
    egress.returned = lambda call, at: events.append(("close", call))
    monkeypatch.setattr(FakeEngine, "remove", lambda self, room: None)
    ask = {"op": "witnessed", "plugin": "google-workspace", "room": "r1", "key": "ab" * 32, "token": CANARY, "account": ACCOUNT, "expiry": "2031-01-02T03:04:05",
           "trace": "t" * 32, "span": "s" * 16, "dial": "print('dial')", **more}
    FakeEngine.removed = []
    said = run_the_rooms_script(journey, monkeypatch, broker=FakeBroker, egress=egress, events=events, **ask, calls=calls)
    return said, events


def test_the_broker_script_starts_the_room_and_calls_it_on_a_ticket_it_signs_dials_inside_the_calls_window_and_reads_the_trace_back_from_the_route(journey, monkeypatch):
    said, events = run_the_witnessed_script(journey, monkeypatch, calls=[{"tool": "search_gmail_messages", "arguments": {"query": "x"}}, {"tool": "boom", "arguments": {}}])
    assert events == [("open", "r1", "t" * 32, "s" * 16, "search_gmail_messages"), ("dial", "oa-room-r1", ["python", "-c"]), ("call", "search_gmail_messages"), ("close", 1),
                      ("open", "r1", "t" * 32, "s" * 16, "boom"), ("call", "boom"), ("close", 1), ("stop", "r1")], (
        "the dial is made once, inside the first call's window and before the server is asked, a call that raises is still a window with the next made, and the room is stopped after the last closed")
    assert said["answers"] == [{"tool": "search_gmail_messages", "refused": None}, {"tool": "boom", "refused": None, "error": "RuntimeError"}]
    assert said["dial"] == {"exit": 0, "said": json.dumps({"said": REFUSED})}
    (broker,) = FakeBroker.made
    assert broker.exec_key is not None and broker.vault.hand_over("r1", broker.spec, "t", "x").secrets, "the broker is handed the journey's own key, and the canary stands for hostd's answer"
    (opened,) = FakeJournal.opened_rows
    assert (opened.room, opened.trace, opened.plugin, opened.hosts) == ("r1", "t" * 32, "google-workspace", ("gmail.googleapis.com", "www.googleapis.com"))
    assert FakeJournal.closed_rows == ["r1"] and said["rooms"][0]["room"] == "r1" and said["rows"] == [] and said["truncated"] is False


def test_the_script_prints_what_the_consoles_route_answers_which_is_the_shape_the_wall_reads(journey, monkeypatch):
    rows = (Crossing("r1", "c1", "conn", "gmail.googleapis.com:443", True, "", 5, 9, 1, 2, "", Call("s" * 16, "search_gmail_messages", 1, 90, "t" * 32)),)
    monkeypatch.setattr(FakeEgress, "crossings", lambda self, trace, limit: Crossings((), rows, False))
    said, _ = run_the_witnessed_script(journey, monkeypatch, calls=[])
    assert said["rows"] == [shown(Crossings(rows=rows))["rows"][0]] and said["rows"][0]["allowed"] is True and "allow" not in said["rows"][0]
    assert said["rows"][0]["call"]["trace"] == "t" * 32 and said["answers"] == [] and said["dial"] is None


def test_a_ticket_the_broker_would_not_take_is_said_as_the_claim_it_refused_and_the_call_never_ran(journey, monkeypatch):
    def refuse_the_boot(*_a, **_k):
        FakeBroker.boot = "another-boot"

    monkeypatch.setattr(FakeBroker, "start", lambda self, raw, ticket, trace, _real=FakeBroker.start: (refuse_the_boot(), _real(self, raw, ticket, trace))[1])
    said, events = run_the_witnessed_script(journey, monkeypatch, calls=[{"tool": "search_gmail_messages", "arguments": {}}])
    assert said["answers"] == [{"tool": "search_gmail_messages", "refused": "wrong_boot"}] and ("call", "search_gmail_messages") not in events


def test_a_start_the_broker_refuses_prints_the_error_and_calls_nothing(journey, monkeypatch):
    def refuses(self, raw, ticket, trace):
        raise Refused("image_not_held", "the broker holds no image for this connector")

    monkeypatch.setattr(FakeBroker, "start", refuses)
    said, events = run_the_witnessed_script(journey, monkeypatch, calls=[{"tool": "search_gmail_messages", "arguments": {}}])
    assert said["error"].startswith("Refused") and "no image" in said["error"] and events == []


def test_the_gate_script_hands_the_broker_a_session_with_everything_a_start_reads_of_one(journey, monkeypatch):
    """`_GATE_ROOM`'s own bridge hands `Broker.start` a session with the `pin` and `instructions` it reads."""
    seen: list = []

    class Starts:
        def __init__(self, engine, journal, policy, vault, *, bridge, plugins, exec_key, clean, new_id):
            self.vault, self.bridge, self.new_id = vault, bridge, new_id

        def start(self, raw, ticket, trace):
            room = self.new_id()
            self.vault.hand_over(room, parse(raw), ticket, trace)
            session = self.bridge.open(room, 3, deadline_s=1)
            seen.append((session.pin, session.instructions))
            return room

    monkeypatch.setattr("core.rooms.app.broker.Broker", Starts)
    monkeypatch.setattr("core.rooms.adapters.serve.engine_from", lambda *_a, **_k: FakeEngine())
    monkeypatch.setattr("core.rooms.adapters.serve.images_from", lambda *_a: SimpleNamespace(create=lambda image: SimpleNamespace(image="openassist-image:" + "ab" * 32)))
    ask = {"ids": ["r1", "r2"], "image": {"kind": "oci", "ref": "x", "digest": "sha256:" + "e" * 64}, "command": ["/pause"], "canary": CANARY, "variable": "JOURNEY_PAT", "remove": ""}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(ask)))
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        exec(compile(journey._GATE_ROOM, "gate-room", "exec"), {"__name__": "__main__"})   # noqa: S102
    said = json.loads(out.getvalue().strip().splitlines()[-1])
    assert said.get("room") == "r1" and "error" not in said, said
    assert seen == [("pin", "")]


def browser_witness(want: dict, **change) -> dict:
    """The browser leg's `witnessed` answer in a healthy world: the typed snapshot shows the username with three spellings struck."""
    held = shown(Crossings((Watched(want["room"], "browser", 0, False),)))
    answers = [{"tool": c["tool"], "refused": None, "leaked": [], "struck": 0, "marker": False} for c in want["calls"]]
    answers[5].update(struck=3, marker=True)
    rows = [row(want, host="the-internet.herokuapp.com:443"), row(want, conn="c2", host="example.com:443", allow=False, bytes_in=0, bytes_out=0)]
    return {**held, "rows": rows, "answers": answers, "dial": None, "window": {**held, "rows": rows}, "kept": {"drivers": ["none", "json-file"], "logs": [], "journal": []}, **change}


def browser_said(journey, monkeypatch, change=None, **stack) -> dict:
    said, _ = _stack(journey, monkeypatch, broker={"witnessed": lambda w: (change or (lambda w, held: held))(w, browser_witness(w))}, **stack)
    journey.assert_the_browser_fills_its_saved_password_and_nothing_carries_it()
    return said


def test_the_browser_leg_asks_for_the_entrys_room_with_a_canary_every_encoding_moves_and_types_it_by_its_name(journey, monkeypatch):
    said, asked = _stack(journey, monkeypatch, broker={"witnessed": browser_witness})
    journey.assert_the_browser_fills_its_saved_password_and_nothing_carries_it()
    assert said and all(ok for ok, _ in said.values()), said
    assert [want["op"] for want in asked] == ["image", "witnessed"]
    (ask,) = [want for want in asked if want["op"] == "witnessed"]
    assert ask["plugin"] == "browser" and "dial" not in ask and ask["keep"] == journey._BROWSER_MARKER
    spelled = ask["spellings"]
    assert all(c in ask["token"] for c in '&+%"< !') and spelled["literal"] == ask["token"]
    assert len({spelled[name] for name in ("literal", "json", "url", "uri-component", "form", "html", "base64")}) == 7, "each encoding moves the canary"
    typed = [c["arguments"] for c in ask["calls"] if c["tool"] == "browser_type"]
    assert typed == [{"target": "{{ref:Username}}", "text": journey._BROWSER_MARKER}, {"target": "{{ref:Password}}", "text": "SITE_PASSWORD"}]
    assert ask["calls"][0]["arguments"]["url"] == "https://the-internet.herokuapp.com/login" and ask["calls"][-2]["arguments"]["url"] == journey._BROWSER_REDIRECT
    assert ask["token"] not in json.dumps(ask["calls"]), "the calls name the password, never its value"


@pytest.mark.parametrize(("change", "stack", "label"), [
    (lambda w, h: {**h, "answers": [{**h["answers"][0], "refused": "wrong_boot"}, *h["answers"][1:]]}, {}, "the broker started the browser's room"),
    (lambda w, h: {**h, "answers": [{**a, "error": "Unavailable"} for a in h["answers"]]}, {}, "the broker started the browser's room"),
    (lambda w, h: {**h, "answers": [{**a, "marker": False} for a in h["answers"]]}, {}, "the page printed the username"),
    (lambda w, h: {**h, "answers": [{**a, "leaked": ["base64"]} if i == 5 else a for i, a in enumerate(h["answers"])]}, {}, "the page printed the saved password"),
    (lambda w, h: {**h, "answers": [{**a, "struck": 0} for a in h["answers"]]}, {}, "the page printed the saved password"),
    (lambda w, h: {**h, "kept": {**h["kept"], "logs": ["literal"]}}, {}, "the room keeps no log"),
    (lambda w, h: {**h, "kept": {**h["kept"], "drivers": ["json-file", "json-file"]}}, {}, "the room keeps no log"),
    (lambda w, h: {**h, "kept": {}}, {}, "the room keeps no log"),
    (None, {"logs": "agent | Pw%26%20r1%2B%25%22%3Cx%21\n"}, "no service of the stack logged"),
    (lambda w, h: {**h, "rows": [h["rows"][1]]}, {}, "the entry's own site"),
    (lambda w, h: {**h, "rows": [h["rows"][0], row(w, conn="c2", host="example.com:443")]}, {}, "a page that sends the browser"),
    (lambda w, h: {**h, "rows": [h["rows"][0]]}, {}, "a page that sends the browser"),
    (lambda w, h: {**h, "rows": [*h["rows"], row(w, conn="c3", host="evil.example:443")]}, {}, "a page that sends the browser"),
    (None, {"leftovers": "abc\n"}, "and the room"),
])
def test_a_browser_leg_that_leaks_or_is_let_off_its_list_fails_exactly_its_check(journey, monkeypatch, change, stack, label):
    said = browser_said(journey, monkeypatch, change, **stack)
    assert len(failed(said)) == 1 and failed(said)[0].startswith(label), failed(said)


def test_the_browser_wall_says_nothing_that_carries_the_password(journey, monkeypatch, capsys):
    said = browser_said(journey, monkeypatch, lambda w, h: {**h, "kept": {**h["kept"], "logs": ["url"]}})
    canary = 'Pw& r1+%"<x!'
    assert not [form for form in journey._spellings(canary).values() if form in json.dumps(said) + capsys.readouterr().out]


def test_the_broker_script_fills_a_ref_from_the_latest_snapshot_and_says_which_spellings_an_answer_holds_never_the_text(journey, monkeypatch):
    canary = 'Pw& r1+%"<x!'
    spellings = journey._spellings(canary)
    asked: list = []

    def answer(self, tool, arguments, *, deadline_s):
        asked.append((tool, arguments))
        if tool == "snap":
            return {"content": [{"type": "text", "text": f'- textbox "Username" [ref=e3]\n- textbox "Password" [ref=e7]\nuser=marker-1 url={spellings["url"]}'}]}
        return {"content": [{"type": "text", "text": "typed"}]}

    monkeypatch.setattr(FakeSession, "call", answer)
    monkeypatch.setattr(FakeBox, "logs", lambda self: b"a quiet log", raising=False)
    said, _ = run_the_witnessed_script(journey, monkeypatch, calls=[{"tool": "snap", "arguments": {}}, {"tool": "type", "arguments": {"target": "{{ref:Password}}", "text": "N"}}],
                                       token=canary, spellings=spellings, keep="marker-1", dial="")
    assert asked == [("snap", {}), ("type", {"target": "e7", "text": "N"})], "the ref is the snapshot's, and the ticket was signed over the filled arguments"
    first = said["answers"][0]
    assert "url" in first["leaked"] and all(spellings[name] in spellings["url"] for name in first["leaked"]) and (first["struck"], first["marker"]) == (0, True)
    assert said["answers"][1]["leaked"] == [] and said["kept"] == {"drivers": ["none", "json-file"], "logs": [], "journal": []} and said["dial"] is None
    assert not [form for form in spellings.values() if form in json.dumps(said)]

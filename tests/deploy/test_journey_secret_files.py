"""The secret-file walls against a fake engine: each place a secret must not be, and each proxy variable missed, fails exactly its check."""

from __future__ import annotations

import hashlib
import json
import subprocess

import pytest

CANARY = "journey-canary-token-not-real-0123456789abcdef"
BOX = "oa-room-r1"
ACCOUNT = "owner@example.test"
EXPIRY = "2031-01-02T03:04:05"
REFUSED = "Tunnel connection failed: 407 Request rejected by proxy"


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def file_facts(text: str, **change) -> dict:
    return {"mode": "0o400", "uid": 65520, "fs": "tmpfs", "sha": sha(text), **change}


def held() -> dict:
    proxy = f"http://{BOX}-proxy:4750"
    return {
        "server": True, "variable": sha(CANARY), "exec_sees_variable": False, "user": ACCOUNT,
        "proxy": {**{k: proxy for k in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy")},
                  "NO_PROXY": "localhost,127.0.0.1,::1", "no_proxy": "localhost,127.0.0.1,::1"},
        "files": {"/run/secrets/pat": file_facts(CANARY),
                  f"/tmp/creds/{ACCOUNT}.json": file_facts('{"token": "%s-granted", "expiry": "%s"}' % (CANARY, EXPIRY))},
        "listed": "tunnelled", "unlisted": REFUSED}


def _stack(journey, monkeypatch, *, services="agent\nrooms\n", started=None, probe=None, inspected="{}", logs="", listed="{}",
           leftovers="", kept=""):
    said: dict[str, tuple[bool, str]] = {}
    asked: list[dict] = []
    monkeypatch.setattr(journey.secrets, "token_urlsafe", lambda _n: CANARY)
    monkeypatch.setattr(journey.secrets, "token_hex", lambda _n: "r1")             # the host chooses the room id
    monkeypatch.setattr(journey, "say", lambda label, ok, detail="": said.__setitem__(label, (ok, detail)))

    def compose(*args, stdin_text=None, **_kw):
        if args[0] == "config":
            return subprocess.CompletedProcess(args, 0, services, "")
        if args[0] == "logs":
            return subprocess.CompletedProcess(args, 0, logs, "")
        asked.append({"python": args[-1], "stdin": stdin_text})
        return subprocess.CompletedProcess(args, 0, json.dumps(started or {"room": "r1"}), "")

    def docker(*args, **_kw):
        if args[0] == "exec":
            out = json.dumps(held() if probe is None else probe)
        elif args[0] == "inspect" and args[1] == "-f":
            out = "vol-a vol-b \n"
        elif args[0] in ("inspect", "network", "volume") and "ls" not in args:
            out = inspected
        elif args[:2] == ("volume", "ls"):
            out = kept
        elif args[0] == "logs":
            out = logs
        else:
            out = leftovers
        return subprocess.CompletedProcess(args, 0, out, "")

    monkeypatch.setattr(journey, "compose", compose)
    monkeypatch.setattr(journey, "_docker", docker)
    monkeypatch.setattr(journey, "in_rooms", lambda python, **_kw: listed)
    return said, asked


BOTH = ("assert_no_secret_value_in_inspect_env_or_answers", "assert_the_proxy_variables_reach_the_server")


@pytest.mark.parametrize("wall", BOTH)
def test_without_the_rooms_service_the_wall_says_why_it_did_not_run(journey, monkeypatch, capsys, wall):
    said, asked = _stack(journey, monkeypatch, services="agent\nvault\n")
    getattr(journey, wall)()
    assert said == {} and asked == [] and "skip" in capsys.readouterr().out


@pytest.mark.parametrize("wall", BOTH)
def test_an_engine_that_cannot_start_the_room_turns_the_wall_red_and_measures_nothing_else(journey, monkeypatch, wall):
    said, asked = _stack(journey, monkeypatch, started={"error": "RuntimeError: the engine did not start the room"})
    getattr(journey, wall)()
    assert [ok for ok, _ in said.values()] == [False] and len(asked) == 1


def test_a_room_that_keeps_its_secrets_as_files_passes_every_check_and_is_stopped(journey, monkeypatch):
    said, asked = _stack(journey, monkeypatch)
    journey.assert_no_secret_value_in_inspect_env_or_answers()
    assert len(said) == 9 and all(ok for ok, _ in said.values()), said
    start, stop = asked
    assert start["stdin"] == CANARY and CANARY not in start["python"], "the value is the argument of no command"
    assert "if True:" in start["python"] and stop["stdin"] == "" and "'r1'" in stop["python"] and "if False:" in stop["python"]


def test_a_room_whose_server_holds_the_proxy_variables_passes_and_is_stopped(journey, monkeypatch):
    said, asked = _stack(journey, monkeypatch)
    journey.assert_the_proxy_variables_reach_the_server()
    assert len(said) == 6 and all(ok for ok, _ in said.values()), said
    assert len(asked) == 2


@pytest.mark.parametrize(("world", "label"), [
    ({"inspected": f'{{"Config": {{"Env": ["TOKEN={CANARY}"]}}}}'}, "docker inspect of the room"),
    ({"inspected": '{"Config": {"Env": ["JOURNEY_PAT=x"]}}'}, "docker inspect of the room"),
    ({"logs": f"room started with {CANARY}"}, "the room's logs and the broker's"),
    ({"listed": f'{{"rooms": [{{"secrets": ["{CANARY}"]}}]}}'}, "the broker's list of rooms"),
    ({"probe": {**held(), "files": {**held()["files"], "/run/secrets/pat": file_facts(CANARY, mode="0o644")}}}, "each secret is a 0400 file"),
    ({"probe": {**held(), "files": {**held()["files"], "/run/secrets/pat": file_facts(CANARY, uid=0)}}}, "each secret is a 0400 file"),
    ({"probe": {**held(), "files": {**held()["files"], "/run/secrets/pat": file_facts(CANARY, fs="overlay")}}}, "each secret is a 0400 file"),
    ({"probe": {**held(), "files": {**held()["files"], f"/tmp/creds/{ACCOUNT}.json": file_facts("{}")}}}, "each secret is a 0400 file"),
    ({"probe": {**held(), "files": {"/run/secrets/pat": file_facts(CANARY)}}}, "each secret is a 0400 file"),
    ({"probe": {**held(), "variable": None}}, "the server's own process holds the variable"),
    ({"probe": {**held(), "variable": sha("another")}}, "the server's own process holds the variable"),
    ({"probe": {**held(), "server": False, "variable": None}}, "the server's own process holds the variable"),
    ({"probe": {**held(), "exec_sees_variable": True}}, "a process the engine starts beside the server"),
    ({"probe": {**held(), "user": "{{account}}"}}, "the server's environment carries the account"),
    ({"probe": {**held(), "user": ""}}, "the server's environment carries the account"),
    ({"kept": "vol-a\n"}, "a stop removes the room"),
    ({"leftovers": "abc123\n"}, "a stop removes the room"),
])
def test_a_secret_that_is_somewhere_it_must_not_be_fails_exactly_its_check(journey, monkeypatch, world, label):
    said, _ = _stack(journey, monkeypatch, **world)
    journey.assert_no_secret_value_in_inspect_env_or_answers()
    failed = [name for name, (ok, _) in said.items() if not ok]
    assert len(failed) == 1 and failed[0].startswith(label), failed


@pytest.mark.parametrize(("change", "label"), [
    ({"proxy": {}}, "the server holds every proxy variable"),
    ({"proxy": {**held()["proxy"], "https_proxy": "http://elsewhere:4750"}}, "the server holds every proxy variable"),
    ({"proxy": {k: v for k, v in held()["proxy"].items() if k != "no_proxy"}}, "the server holds every proxy variable"),
    ({"variable": None}, "and the variable the gate exported"),
    ({"listed": REFUSED}, "the listed host is let through"),
    ({"listed": None}, "the listed host is let through"),
    ({"unlisted": "tunnelled"}, "an unlisted host is refused"),
])
def test_a_server_the_proxy_variables_miss_fails_exactly_its_check(journey, monkeypatch, change, label):
    said, _ = _stack(journey, monkeypatch, probe={**held(), **change})
    journey.assert_the_proxy_variables_reach_the_server()
    failed = [name for name, (ok, _) in said.items() if not ok]
    assert len(failed) == 1 and failed[0].startswith(label), failed


def test_the_room_image_is_the_one_the_other_room_walls_use(journey):
    assert journey.ROOM_IMAGE == "openassist:local"

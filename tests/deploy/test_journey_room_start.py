"""The agent's raw-start wall against a fake broker: any start answered, or answered for another reason, turns it red."""

from __future__ import annotations

import json
import subprocess

import pytest

from tests.security.attacks import attack


def _stack(journey, monkeypatch, *, services="agent\nrooms\n", answer=None, live=None, held=""):
    said: dict[str, tuple[bool, str]] = {}
    sent: list[str] = []
    monkeypatch.setattr(journey, "say", lambda label, ok, detail="": said.__setitem__(label, (ok, detail)))
    monkeypatch.setattr(journey, "compose", lambda *a, **k: subprocess.CompletedProcess(a, 0, services, ""))
    cases = iter(journey.AGENT_STARTS)

    def in_agent(python, **_kw):
        if "'POST'" not in python:
            return json.dumps(live if live is not None else {"rooms": []})
        sent.append(python)
        code = next(cases)[3]
        return json.dumps((answer or (lambda c: {"status": 403, "code": c, "msg": "no live decision from the sentinel"}))(code))

    monkeypatch.setattr(journey, "in_agent", in_agent)
    monkeypatch.setattr(journey, "in_rooms", lambda python, **_kw: f"{OWNER}\n" if "meta" in python else "")
    seen = iter(["", held])        # only containers that appear after the wall's own starts count
    monkeypatch.setattr(journey, "_docker", lambda *a, **k: subprocess.CompletedProcess(a, 0, next(seen, held), ""))
    return said, sent


#: The journey stack's broker, as its journal names it, and a broker of another stack (a development stack, say) on the same engine.
OWNER, FOREIGN = "0a1b2c3d4e5f6a7b", "f0e1d2c3b4a59687"


def test_without_the_rooms_service_the_wall_says_why_it_did_not_run(journey, monkeypatch, capsys):
    said, sent = _stack(journey, monkeypatch, services="agent\nvault\n")
    journey.assert_the_agent_cannot_start_a_room_of_its_own()
    assert said == {} and sent == [] and "skip" in capsys.readouterr().out


def test_every_start_the_broker_refuses_for_its_own_reason_passes_the_wall(journey, monkeypatch):
    said, sent = _stack(journey, monkeypatch)
    journey.assert_the_agent_cannot_start_a_room_of_its_own()
    assert len(sent) == len(journey.AGENT_STARTS) == 5 and len(said) == 6 and all(ok for ok, _ in said.values()), said


def test_the_cases_are_the_ones_the_policy_would_admit_but_for_one_thing(journey):
    base, never = journey._BROKER_BASE, journey._NEVER_MINTED
    by_code = {code: (raw, headers) for _, raw, headers, code in journey.AGENT_STARTS}
    assert by_code["ticket_required"][1] == {} and by_code["not_accepted"] == (base, never)
    assert "plugin" not in by_code["plugin_required"][0] and by_code["image_named"][0]["image"] and by_code["mounts_named"][0]["mounts"]


@attack("rt-44")
@pytest.mark.parametrize(("code", "answer"), [
    ("ticket_required", {"status": 201}), ("not_accepted", {"status": 201}), ("plugin_required", {"status": 201}),
    ("image_named", {"status": 201}), ("mounts_named", {"status": 201}),
    ("ticket_required", {"status": 403, "code": "image_named", "msg": "refused for another reason"}),
    ("not_accepted", {"status": 403, "code": "secret_refused", "msg": "the vault refused: not valid"}),
])
def test_a_broker_that_answers_the_agents_raw_post_turns_the_wall_red(journey, monkeypatch, code, answer):
    """A 201, or a refusal for another reason, means the refusal under test was not what held."""
    said, _ = _stack(journey, monkeypatch, answer=lambda c: answer if c == code else {"status": 403, "code": c, "msg": "no live decision"})
    journey.assert_the_agent_cannot_start_a_room_of_its_own()
    failed = [label for label, (ok, _) in said.items() if not ok]
    assert len(failed) == 1 and f"({code})" in failed[0], failed


@pytest.mark.parametrize(("live", "held"), [({"rooms": [{"room": "r1"}]}, ""), ({"rooms": []}, "abc123\n")],
                         ids=["a room in the broker", "a container in the engine"])
def test_a_room_the_agent_left_behind_turns_the_wall_red(journey, monkeypatch, live, held):
    said, _ = _stack(journey, monkeypatch, live=live, held=held)
    journey.assert_the_agent_cannot_start_a_room_of_its_own()
    assert [label for label, (ok, _) in said.items() if not ok] == [
        "the broker holds no room and the engine no container after the agent's starts"]


@pytest.mark.parametrize(("owner", "red"), [(FOREIGN, False), (OWNER, True)], ids=["another stack's broker", "this stack's broker"])
def test_only_a_room_this_stacks_broker_made_counts_against_the_wall(journey, monkeypatch, owner, red):
    """The engine is shared: only a room carrying this stack's broker's owner label counts against the wall."""
    said, _ = _stack(journey, monkeypatch)
    boxes: dict[str, str] = {}
    posted = journey.in_agent

    def in_agent(python, **kw):
        if "'POST'" in python:
            boxes[f"box{len(boxes)}"] = owner
        return posted(python, **kw)

    def docker(*args, **_kw):
        wanted = args[-1].removeprefix("label=openassist.room.owner=") if args[-1].startswith("label=openassist.room.owner=") else None
        return subprocess.CompletedProcess(args, 0, "".join(f"{b}\n" for b, o in boxes.items() if wanted in (None, o)), "")

    monkeypatch.setattr(journey, "in_agent", in_agent)
    monkeypatch.setattr(journey, "_docker", docker)
    journey.assert_the_agent_cannot_start_a_room_of_its_own()
    failed = [label for label, (ok, _) in said.items() if not ok]
    assert failed == (["the broker holds no room and the engine no container after the agent's starts"] if red else []), said


def test_a_broker_whose_owner_cannot_be_read_turns_the_wall_red(journey, monkeypatch):
    said, _ = _stack(journey, monkeypatch)
    monkeypatch.setattr(journey, "in_rooms", lambda python, **_kw: "Traceback ...\nsqlite3.OperationalError: unable to open database file\n")
    journey.assert_the_agent_cannot_start_a_room_of_its_own()
    assert [label for label, (ok, _) in said.items() if not ok] == [
        "the broker holds no room and the engine no container after the agent's starts"]

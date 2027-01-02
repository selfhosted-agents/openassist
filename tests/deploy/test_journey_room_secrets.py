"""The room-secret wall: it skips by name without `rooms`, and goes red when the vault answers anyone but the broker or an unminted ticket."""

from __future__ import annotations

import json
import subprocess

import pytest

GRANTED = {"status": 403, "said": '{"detail":"service-not-granted: the agent is not granted this route"}'}
SPENT = {"status": 403, "said": '{"detail":{"error":"no live decision from the sentinel authorises this start (x)"}}'}


def _stack(journey, monkeypatch, *, services="agent\nrooms\n", agent=GRANTED, console=GRANTED, broker=SPENT):
    said: dict[str, tuple[bool, str]] = {}
    monkeypatch.setattr(journey, "say", lambda label, ok, detail="": said.__setitem__(label, (ok, detail)))

    def compose(*args, **_kw):
        out = services if args[0] == "config" else json.dumps(broker)
        return subprocess.CompletedProcess(args, 0, out, "")

    monkeypatch.setattr(journey, "compose", compose)
    monkeypatch.setattr(journey, "in_agent", lambda python, **_kw: json.dumps(agent))
    monkeypatch.setattr(journey, "in_console", lambda python, **_kw: json.dumps(console))
    return said


def test_without_the_rooms_service_the_wall_says_why_it_did_not_run(journey, monkeypatch, capsys):
    said = _stack(journey, monkeypatch, services="agent\nvault\n")
    journey.assert_a_rooms_secrets_leave_the_vault_for_the_broker_alone()
    assert said == {} and "skip" in capsys.readouterr().out


def test_the_refusals_pass_and_the_live_hand_off_is_a_named_skip(journey, monkeypatch, capsys):
    said = _stack(journey, monkeypatch)
    journey.assert_a_rooms_secrets_leave_the_vault_for_the_broker_alone()
    assert len(said) == 3 and all(ok for ok, _ in said.values()), said
    assert "accepted spec" in capsys.readouterr().out


@pytest.mark.parametrize("who", ["agent", "console", "broker"])
def test_a_caller_that_is_not_the_broker_or_a_ticket_nobody_minted_answered_turns_the_wall_red(journey, monkeypatch, who):
    said = _stack(journey, monkeypatch, **{who: {"status": 200}})
    journey.assert_a_rooms_secrets_leave_the_vault_for_the_broker_alone()
    assert not all(ok for ok, _ in said.values())


def test_the_ask_the_wall_posts_is_one_the_route_reads_so_it_is_refused_for_its_ticket_and_not_its_shape(journey):
    import re

    from hostd.routes import roomsecrets

    body = eval(re.search(r"^body = (\{.*\})$", journey._ROOM_SECRET_ASK, re.M).group(1), {"__builtins__": {}})  # noqa: S307 - our own constant
    asked = roomsecrets._asked("0123456789abcdef", body)
    assert (asked.plugin, asked.trace, asked.names) == ("time", "journey-trace", ["a"])

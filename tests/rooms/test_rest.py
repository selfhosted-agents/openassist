"""A plugin whose room keeps failing to start rests, and a refused start says until when (`core/rooms/app/rests.py`).

Time is the test's: the broker's clock is the one the fixtures move, so a rest of an hour takes no hour.
"""

from __future__ import annotations

import math
import time

import pytest
from fastapi.testclient import TestClient

from core.rooms.adapters.http import create_app
from core.rooms.app.rests import FAILS_BEFORE_REST, FIRST_REST_S, LONGEST_REST_S, Rests, rest_for
from core.rooms.domain.grants import Grants
from core.workload.spec import Refused
from core.rooms.ports import EngineError
from core.rooms.app.broker import Unavailable
from tests.rooms.conftest import OTHER, PLUGIN, TICKET, TRACE, derived, make_broker, start
from tests.rooms.tickets import NS, claims_for, sign
from tests.security.attacks import attack

MINUTE = 60.0
ROUTE = "/v1/plugins/{}/refusal"
REST = "/v1/plugins/{}/rest"


@pytest.fixture(autouse=True)
def utc(monkeypatch):
    """The sentence names a time of day on the broker's own clock; pinned so the words are the same wherever the suite runs."""
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def fail(broker, fake_docker):
    """One start whose engine will not start the container: a start that failed after hostd handed the room over."""
    fake_docker.refuse_start = True
    with pytest.raises(EngineError):
        start(broker)


def refused(broker) -> Refused:
    with pytest.raises(Refused) as caught:
        start(broker)
    return caught.value


def rest_n_times(broker, fake_docker, n: int) -> None:
    """`n` failed starts in a row."""
    for _ in range(n):
        fail(broker, fake_docker)


def console(broker, images):
    return TestClient(create_app(broker, images, Grants()), client=("console", 50000))


def agent(broker, images):
    return TestClient(create_app(broker, images, Grants()), client=("agent", 50000))


def the_time(epoch: float) -> str:
    """What the sentence says of `epoch`: the minute the rest is over by, as the broker's clock reads it."""
    return time.strftime("%H:%M", time.gmtime(math.ceil(epoch / 60) * 60))


def test_the_rest_is_five_minutes_doubling_to_an_hour_and_none_before_the_third_failure():
    assert [rest_for(n) / MINUTE for n in range(0, 12)] == [0, 0, 0, 5, 10, 20, 40, 60, 60, 60, 60, 60]
    assert (FAILS_BEFORE_REST, FIRST_REST_S, LONGEST_REST_S) == (3, 300.0, 3600.0)


def test_two_failed_starts_rest_nothing_and_the_third_rests_the_plugin_for_five_minutes(broker, fake_docker, clock):
    rest_n_times(broker, fake_docker, 2)
    assert broker.rest_of(PLUGIN) is None

    fail(broker, fake_docker)

    rest = broker.rest_of(PLUGIN)
    assert rest is not None and (rest.since, rest.until, rest.failures) == (clock.now, clock.now + 5 * MINUTE, 3)


def test_the_next_start_is_refused_with_the_time_it_rests_until_and_asks_nothing_of_the_engine(broker, fake_docker, clock, vault):
    rest_n_times(broker, fake_docker, 3)
    asked, created = list(vault.asked), len(fake_docker.created)
    until = clock.now + 5 * MINUTE

    said = refused(broker)

    assert said.code == "resting"
    assert str(said) == f"Time keeps failing to start; it rests until {the_time(until)}. Try now on its page."
    assert str(said) == "Time keeps failing to start; it rests until 13:52. Try now on its page."
    assert vault.asked == asked and len(fake_docker.created) == created, "no ticket was spent and no engine was asked"
    assert broker.last_refusal(PLUGIN) is None, "a rest is the broker's memory, not a refusal of the request"


def test_a_start_after_the_rest_is_tried_and_a_failure_then_rests_twice_as_long(broker, fake_docker, clock):
    rest_n_times(broker, fake_docker, 3)
    clock.now += 5 * MINUTE - 1
    assert refused(broker).code == "resting", "a second short of the end is still the rest"
    clock.now += 1
    assert broker.rest_of(PLUGIN) is None

    fail(broker, fake_docker)

    rest = broker.rest_of(PLUGIN)
    assert rest is not None and (rest.until - clock.now, rest.failures) == (10 * MINUTE, 4)


def test_the_rests_double_to_an_hour_and_stay_there(broker, fake_docker, clock):
    seen = []
    for n in range(1, 10):
        fail(broker, fake_docker)
        rest = broker.rest_of(PLUGIN)
        if rest is not None:
            seen.append((rest.until - clock.now) / MINUTE)
            clock.now = rest.until
    assert seen == [5, 10, 20, 40, 60, 60, 60]


def test_a_good_start_begins_the_count_again(broker, fake_docker, clock):
    rest_n_times(broker, fake_docker, 2)
    fake_docker.refuse_start = False
    assert start(broker), "a start between the failures works"
    fake_docker.refuse_start = True

    rest_n_times(broker, fake_docker, 2)

    assert broker.rest_of(PLUGIN) is None, "two and two are not three in a row"
    fail(broker, fake_docker)
    assert broker.rest_of(PLUGIN) is not None


def test_a_good_start_after_a_rest_ends_the_doubling(broker, fake_docker, clock):
    rest_n_times(broker, fake_docker, 3)
    clock.now += 5 * MINUTE
    fail(broker, fake_docker)
    assert broker.rest_of(PLUGIN).until - clock.now == 10 * MINUTE
    clock.now += 10 * MINUTE
    fake_docker.refuse_start = False
    assert start(broker)
    fake_docker.refuse_start = True

    rest_n_times(broker, fake_docker, 3)

    assert broker.rest_of(PLUGIN).until - clock.now == 5 * MINUTE, "the first rest again, not the third"


def test_a_failure_of_the_bridge_after_the_room_started_counts_as_a_failed_start(broker, fake_bridge, fake_docker, clock):
    fake_bridge.refuse = "closed"
    for _ in range(3):
        with pytest.raises(Unavailable):
            start(broker)

    assert broker.rest_of(PLUGIN) is not None
    assert fake_docker.live == {}, "each failed start removed its room"


def test_a_room_the_bridge_had_no_place_for_is_not_the_plugins_failure(broker, fake_bridge):
    fake_bridge.refuse = "busy"
    for _ in range(FAILS_BEFORE_REST + 2):
        with pytest.raises(Unavailable) as caught:
            start(broker)
        assert caught.value.code == "busy"

    assert broker.rest_of(PLUGIN) is None


def test_a_refusal_before_hostd_handed_the_room_over_is_not_the_plugins_failure(broker, vault, fake_plugins):
    vault.refuse = "the sentinel's ticket is not one hostd minted"
    for _ in range(FAILS_BEFORE_REST + 2):
        with pytest.raises(Refused) as caught:
            start(broker)
        assert caught.value.code == "secret_refused"
    for change in ({"ticket": ""}, {"workload": "dd" * 32}, {"network": "host"}):
        with pytest.raises(Refused):
            start(broker, **change)

    assert broker.rest_of(PLUGIN) is None


def test_a_room_that_dies_in_the_middle_of_a_call_never_counts(broker, fake_bridge, clock):
    """Nothing can tell a call that half ran from one that never did, so a room that dies mid-call is never started again for it, and never rests the plugin."""
    for n in range(FAILS_BEFORE_REST + 2):
        room = broker.start(derived(), TICKET, TRACE)
        fake_bridge.fail = "closed"
        arguments: dict = {"n": n}
        signed = sign(claims_for(PLUGIN, "get_current_time", arguments, boot=broker.boot_id(room), now=clock.now, trace=TRACE))
        with pytest.raises(Unavailable):
            broker.call(room, "get_current_time", arguments, NS, signed)
        fake_bridge.fail = ""
        assert broker.get(room)[1] == "stopped", "the call's death stopped the room, as it always did"

    assert broker.rest_of(PLUGIN) is None
    assert start(broker), "and the next start is tried"


def test_a_rest_is_one_plugins_and_another_starts(broker, fake_docker):
    rest_n_times(broker, fake_docker, 3)
    fake_docker.refuse_start = False

    assert start(broker, plugin=OTHER)
    assert broker.rest_of(OTHER) is None and broker.rest_of(PLUGIN) is not None


def kept(broker, chat="c-1", trace=TRACE, **change):
    return broker.start(derived(keep=True, **change), TICKET, trace, chat=chat)


def test_a_kept_room_that_is_live_is_joined_while_its_plugin_rests_for_failures_of_another_chats_starts(broker, fake_docker):
    """A rest is about starting a room, and joining a live kept room starts nothing."""
    room = kept(broker, chat="c-1")
    fake_docker.refuse_start = True
    for _ in range(FAILS_BEFORE_REST):
        with pytest.raises(EngineError):
            kept(broker, chat="c-2")
    assert broker.rest_of(PLUGIN) is not None

    assert kept(broker, chat="c-1", trace="turn-2") == room, "the room that is running is still the chat's"
    with pytest.raises(Refused) as caught:
        kept(broker, chat="c-2", trace="turn-2")
    assert caught.value.code == "resting"


def test_the_rest_is_read_by_the_console_in_epoch_seconds_beside_the_refusal(broker, fake_docker, images, clock):
    asked = console(broker, images)
    assert asked.get(ROUTE.format(PLUGIN)).json() == {"refusal": None}, "a connector that rests not has no rest to read"
    rest_n_times(broker, fake_docker, 3)

    body = asked.get(ROUTE.format(PLUGIN)).json()

    until = clock.now + 5 * MINUTE
    assert body["refusal"] is None
    assert body["rest"] == {"since": math.floor(clock.now), "until": math.ceil(until), "failures": 3,
                            "sentence": f"Time keeps failing to start; it rests until {the_time(until)}. Try now on its page."}
    assert all(type(body["rest"][key]) is int for key in ("since", "until")), "whole seconds on the wire, never a float or milliseconds"
    assert asked.get(ROUTE.format(OTHER)).json() == {"refusal": None}


def test_a_rest_that_is_over_is_not_read(broker, fake_docker, images, clock):
    rest_n_times(broker, fake_docker, 3)
    clock.now += 5 * MINUTE

    assert console(broker, images).get(ROUTE.format(PLUGIN)).json() == {"refusal": None}


def test_try_now_ends_the_rest_and_the_next_start_is_tried(broker, fake_docker, images, clock):
    rest_n_times(broker, fake_docker, 3)
    assert refused(broker).code == "resting"
    fake_docker.refuse_start = False

    lifted = console(broker, images).delete(REST.format(PLUGIN))

    assert (lifted.status_code, lifted.json()) == (200, {"lifted": True})
    assert broker.rest_of(PLUGIN) is None
    assert start(broker), "the connector starts again at once"


def test_try_now_begins_the_count_again_and_not_only_the_wait(broker, fake_docker, images):
    rest_n_times(broker, fake_docker, 3)
    console(broker, images).delete(REST.format(PLUGIN))

    rest_n_times(broker, fake_docker, 2)

    assert broker.rest_of(PLUGIN) is None, "a connector the owner said to try again is not one failure from a longer rest"


def test_try_now_for_a_plugin_that_is_not_resting_lifts_nothing(broker, images):
    assert console(broker, images).delete(REST.format(PLUGIN)).json() == {"lifted": False}


def test_a_broker_that_restarts_forgets_every_rest(fake_docker, journal, clock, policy, vault, fake_bridge, fake_plugins, broker):
    rest_n_times(broker, fake_docker, 3)
    assert broker.rest_of(PLUGIN) is not None
    fake_docker.refuse_start = False

    reborn = make_broker(fake_docker, journal, clock, policy, vault, first_id=100, bridge=fake_bridge, plugins=fake_plugins)

    assert reborn.rest_of(PLUGIN) is None
    assert start(reborn)


@attack("rt-54")
def test_the_agents_room_stop_does_not_clear_a_rest(broker, fake_docker, images):
    """The agent may stop a room, through the same route a plugin's turn ends with; a rest is not what that stop is about."""
    room = start(broker)
    rest_n_times(broker, fake_docker, 3)
    rested = broker.rest_of(PLUGIN)
    assert rested is not None

    stopped = agent(broker, images).delete(f"/v1/rooms/{room}")

    assert stopped.status_code == 200
    assert broker.rest_of(PLUGIN) == rested, "the room is gone and the rest stands"
    fake_docker.refuse_start = False
    assert refused(broker).code == "resting"


@attack("rt-54")
def test_the_agents_hop_is_refused_the_rest_route_and_the_rest_stands(broker, fake_docker, images):
    rest_n_times(broker, fake_docker, 3)
    rested = broker.rest_of(PLUGIN)

    for caller in ("agent", "rooms", "vault", "testclient"):
        reply = TestClient(create_app(broker, images, Grants()), client=(caller, 50000)).delete(REST.format(PLUGIN))
        assert reply.status_code == 403 and reply.json()["error"]["code"] == "caller_not_granted", caller

    assert broker.rest_of(PLUGIN) == rested
    fake_docker.refuse_start = False
    assert refused(broker).code == "resting"


@attack("rt-54")
def test_the_agent_cannot_read_a_rest_and_the_console_can(broker, fake_docker, images):
    rest_n_times(broker, fake_docker, 3)

    reply = agent(broker, images).get(ROUTE.format(PLUGIN))

    assert reply.status_code == 403 and "rests until" not in reply.text
    assert "rests until" in console(broker, images).get(ROUTE.format(PLUGIN)).text, "control: the console reads it"


@attack("rt-54")
def test_a_start_the_agent_can_post_cannot_bring_a_rest_on_a_plugin_it_has_no_ticket_for(broker, images, vault):
    """A start with no ticket, or a ticket hostd refuses, fails before the handover: it is no word about the plugin."""
    posting = agent(broker, images)
    vault.refuse = "this ticket is not one the sentinel minted"
    for headers in ({}, {"X-Room-Ticket": "forged", "X-Room-Trace": TRACE}):
        for _ in range(FAILS_BEFORE_REST + 2):
            assert posting.post("/v1/rooms", json=derived(), headers=headers).status_code == 403

    assert broker.rest_of(PLUGIN) is None
    vault.refuse = ""
    assert start(broker)


def test_the_rests_hold_one_count_a_plugin_and_forget_a_plugin_that_starts(clock):
    rests = Rests(clock)
    for _ in range(3):
        rests.failed("a")
    rests.failed("b")
    assert rests.of("a") is not None and rests.of("b") is None

    rests.started("a")

    assert rests.of("a") is None
    assert rests.lift("a") is False, "nothing left of a good start"
    assert rests.lift("b") is True, "b had one failure on its count"

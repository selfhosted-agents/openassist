"""The console's read of why the broker last refused a plugin's start: the broker's route behind `BrokerRefusals`."""

from __future__ import annotations

import pytest

from core.plugins.adapters.refusals import BrokerRefusals
from core.plugins.ports import StartRefusal
from core.sandbox.rooms import RoomsBroker

KEPT = {"at": 1_787_000_000.25, "code": "mount_system", "sentence": "time: '/etc/docs' is at or under /etc"}


def reading(status: int, body: dict, asked: list | None = None) -> BrokerRefusals:
    def transport(method, path, payload, headers):
        if asked is not None:
            asked.append((method, path))
        return status, body

    return BrokerRefusals(RoomsBroker(transport))


def test_what_the_broker_kept_comes_back_with_its_time_in_milliseconds():
    asked: list = []
    assert reading(200, {"refusal": KEPT}, asked).last("time") == StartRefusal(1_787_000_000_250, "mount_system", KEPT["sentence"])
    assert asked == [("GET", "/v1/plugins/time/refusal")], "it asks for the connector it was given"


def test_a_plugin_the_broker_kept_nothing_for_has_none():
    assert reading(200, {"refusal": None}).last("time") is None


@pytest.mark.parametrize("status", [400, 403, 404, 502])
def test_a_broker_that_refuses_or_fails_the_read_is_no_refusal(status):
    assert reading(status, {"error": {"code": "caller_not_granted", "msg": "no"}}).last("time") is None


def test_a_broker_that_cannot_be_reached_is_no_refusal():
    def down(*call):
        raise OSError("connection refused")

    assert BrokerRefusals(RoomsBroker(down)).last("time") is None


@pytest.mark.parametrize("body", [{}, {"refusal": "mount_system"}, {"refusal": []}, {"refusal": {**KEPT, "at": "soon"}},
                                  {"refusal": {**KEPT, "at": True}}, {"refusal": {**KEPT, "code": 3}}, {"refusal": {**KEPT, "sentence": None}},
                                  {"refusal": {"at": KEPT["at"], "code": "x"}}, {"refusal": {**KEPT, "code": ""}}])
def test_an_answer_that_is_not_the_shape_of_a_refusal_is_no_refusal(body):
    assert reading(200, body).last("time") is None


REST = {"since": 1_787_000_000, "until": 1_787_000_300, "failures": 3, "sentence": "Time keeps failing to start; it rests until 14:05. Try now on its page."}


def test_a_rest_comes_back_as_a_refusal_that_carries_the_second_it_ends():
    asked: list = []

    found = reading(200, {"refusal": None, "rest": REST}, asked).last("time")

    assert found == StartRefusal(1_787_000_000_000, "resting", REST["sentence"], 1_787_000_300)
    assert asked == [("GET", "/v1/plugins/time/refusal")], "one ask answers both"


def test_a_rest_is_the_one_a_page_draws_when_the_broker_also_kept_a_refusal():
    found = reading(200, {"refusal": KEPT, "rest": REST}).last("time")

    assert found is not None and found.code == "resting"


@pytest.mark.parametrize("rest", [None, "soon", [], {}, {**REST, "until": 1_787_000_300.5}, {**REST, "until": True}, {**REST, "since": "now"},
                                  {**REST, "sentence": ""}, {"since": REST["since"], "until": REST["until"]}])
def test_a_rest_that_is_not_the_shape_of_one_is_none_and_the_refusal_beside_it_is_still_read(rest):
    found = reading(200, {"refusal": KEPT, "rest": rest}).last("time")

    assert found == StartRefusal(1_787_000_000_250, "mount_system", KEPT["sentence"])

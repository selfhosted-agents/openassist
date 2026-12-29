"""How long hostd waits on a provider for the next byte: its own default, and longer when the agent says a call needs it.

A model on this machine reads a long prompt before it says a word: 25,000 cold tokens at about 190 a second is over two minutes with nothing on the wire, and hostd's fixed 120-second read
cut such a call off while Ollama went on reading it (the summary pass of a long local chat, as measured). The agent names the wait it will honour in `X-OA-Wait-S`
(`core.inference.sdk`); hostd gives the provider that long, never less than its default and never more than its ceiling, and refuses a header that is not a number.
"""

from __future__ import annotations

import httpx
import pytest

from core.config import wire
from hostd.routes import forward
from tests.hostd.test_forward_openai import call, client, provider  # noqa: F401 -- fixtures and the caller

# Forwarding, not choosing: the vault holds an install that turned refusing unchosen models off (rt-75 has its own tests).
pytestmark = pytest.mark.usefixtures("refusing_off")

CLIENT_DEFAULT = 5.0                # what the fixture's stand-in client is built with


@pytest.fixture(autouse=True)
def _the_ceiling_has_not_been_said():
    forward._CEILING_SAID.clear()
    yield
    forward._CEILING_SAID.clear()


def test_the_ceiling_is_the_one_the_agent_stops_at():
    """One number, read by both sides: an agent that waited longer than hostd would be cut by hostd without a word."""
    assert forward.MAX_WAIT_S == wire.FIRST_WORD_WAIT_CEILING_S


def _read_timeout(provider) -> float:
    return provider.seen[-1].extensions["timeout"]["read"]


def test_a_call_that_names_no_wait_keeps_the_clients_own_timeout(client, provider):
    assert call(client).status_code == 200
    assert _read_timeout(provider) == CLIENT_DEFAULT


@pytest.mark.parametrize("asked, given", [("300", 300.0), ("120.5", 120.5), ("100000", forward.MAX_WAIT_S)])
def test_a_longer_wait_is_given_to_the_provider_up_to_the_ceiling(client, provider, asked, given):
    assert call(client, **{forward.WAIT_HEADER: asked}).status_code == 200
    assert _read_timeout(provider) == given


def _forwards(caplog) -> list:
    """The forward route's own lines: the chosen-models count (`hostd.chosen`) speaks for every call it does not find chosen."""
    return [record for record in caplog.records if record.name == forward.__name__]


def test_a_wait_past_the_ceiling_is_held_to_it_and_said_in_the_log_once(client, provider, caplog):
    """An older agent asks past the ceiling on every call: the first is said, with the number, and the rest are held to it without a line each."""
    with caplog.at_level("WARNING", logger=forward.__name__):
        assert call(client, **{forward.WAIT_HEADER: "100000"}).status_code == 200
    assert [record.getMessage() for record in caplog.records if "held to 900 s" in record.getMessage()] and len(_forwards(caplog)) == 1
    caplog.clear()
    with caplog.at_level("WARNING", logger=forward.__name__):
        for _ in range(3):
            assert call(client, **{forward.WAIT_HEADER: "100000"}).status_code == 200
            assert _read_timeout(provider) == forward.MAX_WAIT_S, "and each is still held to the ceiling"
    assert not _forwards(caplog)


def test_a_wait_at_the_ceiling_is_not_said(client, provider, caplog):
    with caplog.at_level("WARNING", logger=forward.__name__):
        assert call(client, **{forward.WAIT_HEADER: "900"}).status_code == 200
    assert not _forwards(caplog)


@pytest.mark.parametrize("asked", ["1", "60", "120"])
def test_a_wait_no_longer_than_the_default_changes_nothing(client, provider, asked):
    """An agent cannot make hostd give up on a provider sooner than its default: that is the client's own deadline to keep."""
    assert call(client, **{forward.WAIT_HEADER: asked}).status_code == 200
    assert _read_timeout(provider) == CLIENT_DEFAULT


@pytest.mark.parametrize("asked", ["soon", "0", "-5", "nan", "inf", ""])
def test_a_wait_that_is_not_a_positive_number_is_refused_before_anything_is_sent(client, provider, asked):
    answer = call(client, **{forward.WAIT_HEADER: asked})
    assert answer.status_code == 400 and forward.WAIT_HEADER in answer.text
    assert provider.seen == []


def test_the_wait_header_is_not_passed_to_the_provider(client, provider):
    call(client, **{forward.WAIT_HEADER: "300"})
    assert forward.WAIT_HEADER.lower() not in {name.lower() for name in provider.seen[0].headers}
    assert isinstance(provider.seen[0], httpx.Request)

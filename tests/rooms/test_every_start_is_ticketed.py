"""Every room start is ticketed and names its plugin, whatever the room holds, and the broker remembers whose turn it was for."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.rooms.adapters.http import create_app
from core.rooms.domain.grants import Grants
from core.rooms.adapters.journal import SqliteJournal
from core.workload.spec import Refused
from core.sandbox.rooms import RoomsBroker
from core.security import capability as capability_mod
from core.security import roomticket
from tests.plugins import widgets
from tests.plugins.store_room import world  # noqa: F401  (the fixture)
from tests.plugins.test_room_ticket import ALLOWED, Sentinel
from tests.rooms.conftest import GMAIL_ROOT, IMAGE, OTHER, PLUGIN, TICKET, TOOLS, TRACE, derived, start
from tests.security.attacks import attack

HEADERS = {"X-Room-Ticket": TICKET, "X-Room-Trace": TRACE}


@pytest.fixture
def client(broker, images):
    return TestClient(create_app(broker, images, Grants()), client=("agent", 50000))


def _nothing_was_asked(fake_docker, vault, journal) -> bool:
    return fake_docker.created == [] and vault.asked == [] and journal.live() == []


@attack("rt-44")
@pytest.mark.parametrize("held", [{}, {"secret_names": ["a"]}, {"hosts": ["example.org"]}],
                         ids=["a room that holds nothing", "a room that names a secret", "a room with a host"])
@pytest.mark.parametrize("headers", [{}, {"X-Room-Ticket": TICKET}, {"X-Room-Trace": TRACE}, {"X-Room-Ticket": "", "X-Room-Trace": TRACE}],
                         ids=["no ticket", "no trace", "a trace and no ticket", "an empty ticket"])
def test_the_agents_raw_post_without_a_ticket_is_refused(client, fake_docker, vault, journal, held, headers):
    """A room the policy would admit, whose digest is right, from a caller with no ticket for the turn it is in."""
    reply = client.post("/v1/rooms", json=derived(**held), headers=headers)
    assert (reply.status_code, reply.json()["error"]["code"]) == (403, "ticket_required")
    assert _nothing_was_asked(fake_docker, vault, journal), "the refusal came after something was started or asked"
    ok = client.post("/v1/rooms", json=derived(**held), headers=HEADERS)               # control: the same room on its ticket
    assert ok.status_code == 201 and len(fake_docker.created) >= 1


@attack("rt-44")
def test_a_start_naming_no_secret_needs_the_sentinels_ticket(broker, fake_docker, vault, journal):
    """The install room (E13) holds no host, no secret and no mount."""
    bare = {"hosts": [], "secret_names": []}
    with pytest.raises(Refused) as refused:
        start(broker, ticket="", **bare)
    assert refused.value.code == "ticket_required" and _nothing_was_asked(fake_docker, vault, journal)
    room = start(broker, **bare)
    assert [asked[3] for asked in vault.asked] == [()] and [box.name for box in fake_docker.created] == [f"oa-room-{room}"]


@attack("rt-44")
def test_a_start_naming_no_plugin_is_refused(client, broker, fake_docker, vault, journal):
    """The shape a caller used to post: an image and a command."""
    for bare in ({"command": ["true"]}, {"command": ["true"], "image": IMAGE}):
        reply = client.post("/v1/rooms", json=bare, headers=HEADERS)
        assert (reply.status_code, reply.json()["error"]["code"]) == (403, "plugin_required")
    assert _nothing_was_asked(fake_docker, vault, journal)
    assert start(broker), "control: the same ticket starts the connector's room"


@attack("rt-44")
def test_the_broker_stores_the_trace_for_each_room(broker, journal, vault, tmp_path):
    """E10 compares a plugin ticket's trace with the room's, so the broker keeps the one the start's ticket was minted for."""
    one, two = start(broker, trace="turn-a"), start(broker, trace="turn-b", plugin=OTHER)
    assert [(journal.get(room).plugin, journal.get(room).trace) for room in (one, two)] == [(PLUGIN, "turn-a"), (OTHER, "turn-b")]
    assert [broker.get(room)[0].trace for room in (one, two)] == ["turn-a", "turn-b"]
    assert [asked[5] for asked in vault.asked] == ["turn-a", "turn-b"], "hostd was shown another trace than the room's"
    assert SqliteJournal(tmp_path / "rooms").get(two).trace == "turn-b", "the trace is in the audit file, not a memory"
    broker.stop(one)
    assert journal.get(one).trace == "turn-a", "a stop keeps the row's trace"
    vault.refuse = "no live decision"
    with pytest.raises(Refused):
        start(broker, trace="turn-c")
    assert journal.get("0000000000000003").trace == "turn-c", "a refused start leaves its trace on its closed row"


def test_the_broker_keeps_the_tools_hostd_named_for_the_room_until_it_stops(broker, vault):
    room, other = start(broker), start(broker, plugin=OTHER)
    assert broker.offered(room) == TOOLS
    vault.tools = ("only_this",)
    third = start(broker)
    assert (broker.offered(room), broker.offered(third), broker.offered("f" * 16)) == (TOOLS, ("only_this",), ())
    broker.stop(room)
    assert broker.offered(room) == () and broker.offered(other) == TOOLS


def test_a_derived_room_starts_through_the_driver_and_posts_no_image(monkeypatch, broker, images, fake_docker, vault,
                                                                     journal, fake_plugins, world):  # noqa: F811
    """E7's room, as it was derived."""
    Sentinel(monkeypatch, ALLOWED)
    with capability_mod.use("the-turns-capability"):
        ticket, why = roomticket.room_ticket(world.install(PLUGIN, launch=widgets.LAUNCH_WITHOUT_ACCOUNT), trace_id=TRACE, span_id="s")
    assert ticket is not None, why
    vault.values["widgets-token"] = "fixture-access-token-not-real"
    fake_plugins.workload = ticket.spec.workload
    api, posted = TestClient(create_app(broker, images, Grants()), client=("agent", 50000)), []

    def transport(method, path, body, headers):
        posted.append((body, headers))
        reply = api.request(method, path, json=body, headers=headers)
        return reply.status_code, reply.json()

    room = RoomsBroker(transport).start(ticket.spec, ticket.ticket, TRACE)

    ((body, headers),) = posted
    assert "image" not in body and body["plugin"] == PLUGIN and body["spec_digest"] == ticket.digest
    assert headers == {"X-Room-Ticket": ticket.ticket, "X-Room-Trace": TRACE}
    box = fake_docker.live[f"oa-room-{room}"]
    assert box.kwargs["image"] == IMAGE and box.kwargs["command"] == list(ticket.spec.command)
    assert vault.asked[0][1:3] == (PLUGIN, ticket.digest) and journal.get(room).trace == TRACE
    assert GMAIL_ROOT not in str(box.kwargs.get("mounts")), "the derived room mounts nothing"

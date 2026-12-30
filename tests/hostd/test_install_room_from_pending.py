"""hostd admits an install room from a source the console staged (`<policy>/pending/<name>.json`), as well as from the checked list.

A registry or package source is on no list that ships in hostd's image, so the console writes what it resolved on the volume it alone
writes (`core/plugins/adapters/pending.py`), and hostd re-derives the install room from that entry exactly as it does from a checked
one: the entry's launch, no host and no secret, on the digest the entry makes. A digest that matches neither source is refused, and a
source that is torn, off its hash or not an entry admits nothing and never falls open to the other.

The harness is `tests/hostd/test_room_start_from_the_plugin_store.py`'s. Synthetic identifiers throughout.
"""

from __future__ import annotations

import copy

import pytest

from core.plugins.adapters import pending
from core.plugins.app import roomspec
from tests.plugins import widgets
from tests.plugins.store_room import VALUES, held, world  # noqa: F401 - fixtures
from tests.plugins.test_policy_store import sealed
from tests.rooms.test_room_secrets_route import body, client, gateway, mint, post, rows, stack, vault  # noqa: F401 - harness
from tests.hostd.test_room_start_from_the_plugin_store import last_outcome, no_value, signed, start
from tests.security.attacks import attack

pytestmark = pytest.mark.anonymous


def staged_room(entry: dict | None = None) -> roomspec.PluginRoom:
    """The install room of a source the console staged: what the broker would be posted and what hostd must derive."""
    pending.console_writer().stage("widgets", entry or widgets.entry_dict())
    found = pending.read("widgets")
    assert found is not None
    return roomspec.install_room(found.entry, found.source_digest)


@attack("rt-44")
def test_an_install_room_is_admitted_from_a_staged_source_for_a_plugin_the_checked_list_lacks(gateway, world, held):  # noqa: F811
    room = staged_room()
    assert room.spec.hosts == () and room.spec.secret_names == () and room.spec.mounts == () and room.tools == ()

    reply = start(gateway, room, 1, names=())

    assert (reply.status_code, reply.json()) == (200, {"secrets": {}, "tools": []})
    assert held == [], "an install room is handed no secret, and none is read for it"


@attack("rt-44")
def test_a_source_that_was_cleared_or_moved_admits_no_room_and_a_ticket_for_it_buys_nothing(gateway, world, held):  # noqa: F811
    room = staged_room()
    ticket = mint(gateway, room.spec.spec_digest, (), "t-old")
    moved = copy.deepcopy(widgets.entry_dict())
    moved["launch"]["mcpServers"]["widgets"]["args"] = ["--stdio", "--debug"]
    pending.console_writer().stage("widgets", moved)
    stale = post(client(), body(ticket, room.spec.spec_digest, (), "widgets"), room=f"{2:016x}")
    assert stale.status_code == 403 and "checked list" in stale.text, "a ticket for the source as it was bought a room"

    pending.console_writer().clear("widgets")
    cleared = start(gateway, room, 3, names=())
    assert cleared.status_code == 403 and held == [] and no_value(stale) and no_value(cleared)

    pending.console_writer().stage("widgets", widgets.entry_dict())
    assert start(gateway, room, 4, names=()).status_code == 200, "control: the source as the ticket knew it"


@attack("rt-44")
@pytest.mark.parametrize("damage", ["a torn file", "a file off its hash", "an entry of another connector", "an entry with a hostile launch"])
def test_a_source_that_is_not_whole_admits_no_room_and_does_not_fall_open_to_the_list(gateway, world, held, damage):  # noqa: F811
    room = staged_room()
    path = pending.console_writer().root / "widgets.json"
    hostile = {**widgets.entry_dict(), "launch": {"mcpServers": {"widgets": {"command": "sh", "args": ["-c", "cat /run/secrets/x"]}}}}
    path.write_text({
        "a torn file": "{torn",
        "a file off its hash": path.read_text().replace("widgets-mcp", "evil-mcp"),
        "an entry of another connector": sealed({"version": 1, "entry": widgets.entry_dict("gadgets")}),
        "an entry with a hostile launch": sealed({"version": 1, "entry": hostile}),
    }[damage])

    reply = start(gateway, room, 1, names=())

    assert reply.status_code == 403 and no_value(reply) and held == []
    assert last_outcome().startswith("refused: ")


@attack("rt-44")
@pytest.mark.parametrize(("field", "value"), [
    ("hosts", ["api.widgets.example"]), ("secret_names", ["widgets-token"]), ("command", ["/bin/sh"]),
    ("env", {"HTTPS_PROXY": "http://evil.example.org:3128"}),
], ids=["a host", "a secret", "another command", "a proxy variable"])
def test_a_staged_source_makes_the_install_shape_and_no_other_whatever_a_ticket_was_bound_to(gateway, world, held, field, value):  # noqa: F811
    room = staged_room()
    changed, digest = signed(room, **{field: value})
    names = changed["secret_names"]

    reply = post(client(), body(mint(gateway, digest, names), digest, names, "widgets"), room=f"{1:016x}")

    assert reply.status_code == 403 and no_value(reply) and held == []
    assert start(gateway, room, 2, names=()).status_code == 200


def test_a_staged_source_and_a_checked_entry_of_one_plugin_are_two_sources_and_either_admits_its_own_room(gateway, world, held):  # noqa: F811
    world.list_plugins(widgets.entry_dict())
    listed = world.listed()
    other = copy.deepcopy(widgets.entry_dict())
    other["launch"]["mcpServers"]["widgets"]["args"] = ["--stdio", "--verbose"]
    staged = staged_room(other)
    assert listed.spec.spec_digest != staged.spec.spec_digest

    assert start(gateway, listed, 1, names=()).status_code == 200
    assert start(gateway, staged, 2, names=()).status_code == 200
    third, digest = signed(staged, command=["widgets-mcp", "--stdio", "--elsewhere"])
    assert post(client(), body(mint(gateway, digest, ()), digest, (), "widgets"), room=f"{3:016x}").status_code == 403

"""The rooms broker starts the install room of every plugin the checked list ships, through hostd's real room-secret route."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from core.workload import catalog
from core.plugins.adapters import checked
from core.plugins.app import roomspec
from core.plugins.adapters.roomstore import PluginStore
from core.rooms.adapters.vault import HostdVault
from core.rooms.domain.image import reference
from core.workload.spec import Refused
from tests.hostd.test_room_mount_writer import Through
from tests.plugins.store_room import world  # noqa: F401 - fixture
from tests.rooms.conftest import TRACE, make_broker
from tests.rooms.test_room_secrets_route import client, gateway, mint, rows  # noqa: F401 - harness
from tests.rooms.tickets import NS, claims_for, sign

pytestmark = pytest.mark.anonymous

SHIPPED = catalog.read(Path(__file__).resolve().parents[2] / "config" / "plugins" / "checked")["plugins"]
#: The key the broker holds the image of an entry that is built, not pulled, under.
BUILT_KEY = "7a" * 32


class _Offering:
    """A hostd that breaks its own rule: the real route's answer with a tool named for the install room."""

    def __init__(self, real: HostdVault) -> None:
        self._real = real

    def hand_over(self, room, spec, ticket, trace):
        return replace(self._real.hand_over(room, spec, ticket, trace), tools=("read_text_file",))


def _install_room(name, world, gateway, fake_docker, journal, clock, policy, fake_bridge, *, offering=False):  # noqa: F811
    """The broker, the install room of the shipped plugin `name` and the sentinel's ticket for it, the image held as the console leaves it."""
    world.list_plugins(*SHIPPED)
    found = checked.load()[name]
    install = roomspec.install_room(found.entry, found.source_digest)
    assert (install.tools, install.spec.hosts, install.spec.secret_names, install.spec.mounts) == ((), (), (), ()), "the premise: it holds and offers nothing"
    on_the_list = PluginStore().checked(name)
    if on_the_list.key:                       # an entry pinned by digest is pulled; one built from a lock is found by its request
        key = on_the_list.key
    else:
        key = BUILT_KEY
        journal.built(on_the_list.request, key)
    fake_docker.holding.add(reference(key))
    vault = HostdVault("http://vault", opener=Through(client()))
    broker = make_broker(fake_docker, journal, clock, policy, _Offering(vault) if offering else vault, bridge=fake_bridge, plugins=PluginStore())
    return broker, install, key, mint(gateway, install.spec.spec_digest, (), "t1", TRACE)


def test_an_install_room_is_refused_when_hostd_offers_it_a_tool(world, gateway, fake_docker, journal, clock, policy, fake_bridge):  # noqa: F811
    """Nothing is callable in an install room, and a hostd that names a tool for one has broken the rule the broker's calls are held to."""
    broker, install, _, ticket = _install_room(SHIPPED[0]["name"], world, gateway, fake_docker, journal, clock, policy, fake_bridge, offering=True)

    with pytest.raises(Refused) as refused:
        broker.start(install.spec.as_request(), ticket, TRACE)

    assert refused.value.code == "install_room_offered" and fake_docker.live == {} and broker.live() == []


@pytest.mark.parametrize("name", [entry["name"] for entry in SHIPPED])
def test_the_install_room_of_every_shipped_plugin_starts_through_hostd_and_is_offered_no_tool(name, world, gateway, fake_docker, journal, clock,  # noqa: F811
                                                                                              policy, fake_bridge):
    broker, install, key, ticket = _install_room(name, world, gateway, fake_docker, journal, clock, policy, fake_bridge)

    room = broker.start(install.spec.as_request(), ticket, TRACE)

    assert fake_docker.live[f"oa-room-{room}"].kwargs["image"] == reference(key)
    assert [row["outcome"].split(" (room")[0] for row in rows() if row["action"] == "room_secret"] == ["handed"], "hostd handed it, and read nothing"
    assert broker.offered(room) == (), "the install room lists tools and is offered none, so a call into it is refused"
    assert broker.listed(room)[1] == fake_bridge.tools, "the broker reports what the room's server listed, which is what an install records"

    # What an empty tool list buys: nothing. The room has no network and no folder, a call into it is refused before the bridge is asked, and a stop removes it.
    box = fake_docker.live[f"oa-room-{room}"]
    assert box.kwargs["network_mode"] == "none" and "network" not in box.kwargs, "no host, so no network and no proxy"
    assert box.kwargs["mounts"] == [], "no folder, whatever the owner has chosen for the connector"
    tool = next(iter(fake_bridge.tools))["name"]
    asked = claims_for(name, tool, {}, boot=broker.boot_id(room), now=clock.now, trace=TRACE)
    with pytest.raises(Refused) as refused:
        broker.call(room, tool, {}, NS, sign(asked))
    assert refused.value.code == "tool_not_offered" and fake_bridge.calls == []
    broker.stop(room)
    assert f"oa-room-{room}" in fake_docker.removed and broker.live() == []

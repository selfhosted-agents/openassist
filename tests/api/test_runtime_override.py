"""`PUT /plugins/{name}/settings {runtime}`."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.plugins.app import roomspec
from core.plugins.domain import toolspin
from core.plugins.adapters.roomstore import PluginStore
from core.workload.spec import Refused
from tests.doubles import fresh_db
from tests.plugins import widgets
from tests.plugins.store_room import world  # noqa: F401  (the fixture)
from tests.rooms.conftest import TICKET, TRACE, clock, fake_bridge, fake_docker, journal, make_broker, policy, vault  # noqa: F401

pages_routes = __import__("importlib").import_module("core.api.v1.plugins_pages")
TOKEN = "the-owners-bearer-not-a-real-secret"
#: `widgets` holds a typed token, which has no account, so its launch asks for none.
NO_ACCOUNT = {"mcpServers": {"widgets": {**widgets.LAUNCH["mcpServers"]["widgets"], "env": {"WIDGETS_REGION": "eu"}}}}
PUT = "/api/v1/plugins/widgets/settings"
GET = "/api/v1/plugins/widgets"


@pytest.fixture
def api(world, monkeypatch):  # noqa: F811
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(world.root / "audit"))
    (world.root / "audit").mkdir()
    fresh_db(world.root / "openassist.db").close()
    world.install(launch=NO_ACCOUNT)
    real = pages_routes.collaborators
    monkeypatch.setattr(pages_routes, "collaborators", lambda path: {**real(path), "runtimes": lambda: world.engine})
    world.engine = ("runc",)
    client = TestClient(create_app(world.root / "openassist.db"))
    client.headers["Authorization"] = f"Bearer {TOKEN}"
    return client


def stored(world):  # noqa: F811
    held = world.store.read("widgets")
    assert held is not None
    return held


def room(world):  # noqa: F811
    """The room the store makes for `widgets` as it stands: what the console posts and what hostd re-derives."""
    held = stored(world)
    return roomspec.stored_room(held.spec, held.tools, held.settings)


def test_a_runtime_from_the_vocabulary_is_saved_and_the_room_asks_for_it(api, world):  # noqa: F811
    assert room(world).spec.runtime == "runc"
    before = room(world).spec.digest()
    for name in ("runsc", "kata"):
        reply = api.put(PUT, json={"runtime": name})
        assert reply.status_code == 200 and reply.json() == {"tier_override": None, "runtime": name}, reply.text
        assert stored(world).settings.runtime.value == name
        assert room(world).spec.runtime == name
        assert room(world).spec.digest() != before, "the runtime is in the digest the ticket is on: a ticket buys one runtime"


def test_the_page_says_what_was_picked_which_the_engine_lists_and_which_the_room_will_run_under(api, world):  # noqa: F811
    assert api.get(GET).json()["runtime"] == {"wanted": "runc", "effective": "runc", "listed": ["runc"]}
    world.engine = ("runc", "runsc")
    api.put(PUT, json={"runtime": "runsc"})
    assert api.get(GET).json()["runtime"] == {"wanted": "runsc", "effective": "runsc", "listed": ["runc", "runsc"]}
    world.engine = ("runc",)
    assert api.get(GET).json()["runtime"] == {"wanted": "runsc", "effective": None, "listed": ["runc"]}, "nothing runs under a runtime the engine lacks"
    world.engine = None
    assert api.get(GET).json()["runtime"] == {"wanted": "runsc", "effective": None, "listed": None}, "an engine that cannot be asked lists nothing"


def test_a_null_or_the_installs_own_runtime_is_no_pick_and_the_activity_says_what_happened(api, world):  # noqa: F811
    api.put(PUT, json={"runtime": "kata"})
    assert api.put(PUT, json={"runtime": None}).json() == {"tier_override": None, "runtime": None}
    assert stored(world).settings.runtime is None and room(world).spec.runtime == "runc"
    lines = [change["says"] for change in api.get(GET).json()["changes"]]
    assert len(lines) == 2 and "kata" in lines[1] and "Privacy and asking › Advanced" in lines[1]
    assert "runc" in lines[0], "newest first: back to the runtime the install was accepted under"
    assert api.put(PUT, json={"runtime": "runc"}).json()["runtime"] is None, "the install's own runtime is stored as no pick"
    assert len(api.get(GET).json()["changes"]) == 2


@pytest.mark.parametrize("value", ["", "RUNC", "runc ", "nvidia", "io.containerd.runc.v2", "kata-runtime", 3, True, ["runc"]], ids=repr)
def test_a_runtime_outside_the_vocabulary_is_refused_and_nothing_is_written_or_logged(api, world, value):  # noqa: F811
    before = (world.root / "policy" / "plugins" / "widgets" / "settings.json").read_bytes()
    reply = api.put(PUT, json={"runtime": value})
    assert reply.status_code == 400 and reply.json()["error"] == "bad_runtime", reply.text
    assert (world.root / "policy" / "plugins" / "widgets" / "settings.json").read_bytes() == before
    assert api.get(GET).json()["changes"] == []


def lines(api) -> list[str]:
    return [change["says"] for change in api.get(GET).json()["changes"]]


def test_a_runtime_weaker_than_the_one_a_high_plugin_asked_for_says_it_weakens_its_isolation(api, world):  # noqa: F811
    world.write("widgets", tier="high", launch=NO_ACCOUNT)
    for pick in ("kata", "runsc", None):
        assert api.put(PUT, json={"runtime": pick}).status_code == 200
    cleared, down, up = lines(api)
    assert "weakens its isolation" in down and "kata" in down, "kata to runsc"
    assert "weakens its isolation" in cleared and "runsc" in cleared, "runsc to the install's runc, which is the weakest"
    assert "weakens" not in up, "runc to kata is stronger"


def test_a_runtime_change_on_a_plugin_not_computed_high_does_not_claim_a_weakening(api, world):  # noqa: F811
    for pick in ("kata", "runc"):
        api.put(PUT, json={"runtime": pick})
    assert all("weakens" not in line for line in lines(api)), "a medium connector was never asked for more than runc"


def test_both_overrides_in_one_request_are_one_write_and_each_has_its_line(api, world):  # noqa: F811
    assert api.put(PUT, json={"tier_override": "low", "runtime": "runsc"}).json() == {"tier_override": "low", "runtime": "runsc"}
    held = stored(world).settings
    assert (held.tier_override.value, held.runtime.value) == ("low", "runsc")
    assert len(api.get(GET).json()["changes"]) == 2


def test_hostd_derives_the_room_with_the_runtime_the_owner_picked_so_a_ticket_for_another_runtime_buys_nothing(api, world):  # noqa: F811
    from hostd.routes import roomsecrets
    runc = room(world).spec.spec_digest
    api.put(PUT, json={"runtime": "runsc"})
    runsc = room(world).spec.spec_digest
    assert runc != runsc

    def ask(digest: str):
        return roomsecrets._derived(roomsecrets._Ask("0" * 16, "widgets", "t1", digest, ["widgets-token"], "ticket"))

    derived, _ = ask(runsc)
    assert derived is not None and derived.spec.runtime == "runsc"
    refused, why = ask(runc)
    assert refused is None and "differ" in why, "a start still asking for the runtime the owner took back is not the room the store makes"


@pytest.fixture
def stood(world, fake_docker, journal, clock, policy, vault, fake_bridge):  # noqa: F811
    vault.values = {**vault.values, "widgets-token": "typed-value-of-the-token-not-real"}
    fake_docker.holding.add(f"openassist-image:{widgets.DIGEST.removeprefix('sha256:')}")
    return make_broker(fake_docker, journal, clock, policy, vault, bridge=fake_bridge, plugins=PluginStore())


def start(stood, world, fake_bridge):  # noqa: F811
    fake_bridge.pin = toolspin.tools_pin(stored(world).spec.pins.tools)
    return stood.start(room(world).spec.as_request(), TICKET, TRACE)


def test_an_unlisted_runtime_refuses_the_start_before_anything_is_made_or_asked_and_a_listed_one_starts(  # noqa: F811
        api, world, stood, fake_docker, fake_bridge, vault):
    api.put(PUT, json={"runtime": "runsc"})
    vault.asked.clear()
    with pytest.raises(Refused) as caught:
        start(stood, world, fake_bridge)
    assert caught.value.code == "runtime_not_listed" and "runsc" in str(caught.value) and "runc" in str(caught.value)
    assert vault.asked == [] and fake_docker.created == [], "no secret was asked for and no container was made"
    fake_docker.runtimes = {"runc": {"path": "runc"}, "runsc": {"path": "runsc"}}
    started = start(stood, world, fake_bridge)
    assert fake_docker.live[f"oa-room-{started}"].kwargs["runtime"] == "runsc"
    api.put(PUT, json={"runtime": None})
    fake_docker.runtimes = {"runc": {"path": "runc"}}
    assert start(stood, world, fake_bridge), "the pick removed, the room runs under the install's runtime again"

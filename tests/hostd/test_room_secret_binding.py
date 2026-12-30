"""A typed secret is kept for the plugin that stored it, and hostd lends it to that plugin's room alone.

hostd used to hand a room-mount entry out by its name, so two plugins that named `github-token` shared one token and a registry plugin that named
another's secret was given it. The entry now records the plugin it was typed for (`plugin`, sealed in the entry and copied to its listed metadata),
`POST /plugins/{name}/secrets` passes it, and `roomsecrets._lent` refuses a room whose plugin is not the one. An entry from before has none: the one
plugin of the store that declares the name adopts it at its first hand-out, and with two (or none) declaring it nothing is lent until the owner types it
again on the page of the plugin it is for.

Driven through the product's route and encrypted store, over `tests/rooms/test_room_secrets_route.py`'s gateway stand-in.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from core.plugins.app import roomspec
from core.security import vault as vault_mod
from hostd.secrets import ROOM_SECRET_MOUNT
from hostd.server import create_app
from tests.plugins import widgets
from tests.plugins.store_room import world  # noqa: F401 - fixture
from tests.rooms.test_room_secrets_route import FULL, body, client, gateway, mint, post, rows  # noqa: F401 - harness
from tests.security.attacks import attack

pytestmark = pytest.mark.anonymous

VALUE = "typed-for-the-first-plugin-not-a-real-secret"
NEWER = "typed-again-for-the-second-plugin-not-real"


def install(world, plugin: str, names=("a",)) -> str:  # noqa: F811
    """`plugin` installed as the console writes it, declaring `names`: the digest of the room its spec makes, which a start's ticket is on."""
    spec, settings = world.write(plugin, secret_names=list(names))
    return roomspec.stored_room(spec, widgets.TOOLS, settings).spec.spec_digest


_tickets = iter(range(1, 10_000))


def ask(gateway, digest: str, plugin: str, names=("a",)):  # noqa: F811
    """A room start for `plugin` on a ticket of its own, in a room of its own."""
    n = next(_tickets)
    return post(client(), body(mint(gateway, digest, names, f"t{n}"), digest, names, plugin), room=f"{n:016x}")


def full() -> TestClient:
    return TestClient(create_app(token=FULL), raise_server_exceptions=False)


def auth() -> dict:
    return {"Authorization": f"Bearer {FULL}"}


def type_in(name: str = "a", value: str = VALUE, plugin: str | None = None, origin: str | None = None):
    """What the plugin's own page sends: the plugin and the source its sealed spec records (`checked:<name>` for a spec that records none)."""
    return full().post("/v1/vault", headers=auth(), json={"kind": "secret", "name": name, "secret": value,
                                                          **({"plugin": plugin, "origin": origin or f"checked:{plugin}"} if plugin else {})})


def entry(name: str = "a") -> dict | None:
    return vault_mod.LocalEncryptedStore().get(ROOM_SECRET_MOUNT, name)


def listed(name: str = "a") -> dict:
    return next(e for e in full().get("/v1/vault", headers=auth()).json()["entries"] if e["id"] == f"secret:{name}")


@attack("rt-57")
def test_a_secret_typed_for_one_plugin_is_not_lent_to_another_that_names_it(gateway, world):  # noqa: F811
    time_digest, clock_digest = install(world, "time"), install(world, "clock")
    assert type_in(plugin="time").status_code == 200

    refused = ask(gateway, clock_digest, "clock")
    assert refused.status_code == 403 and VALUE not in refused.text
    assert "time" in refused.text, "the refusal does not say whose it is"
    assert "refused" in rows()[-1]["outcome"] and VALUE not in json.dumps(rows())

    lent = ask(gateway, time_digest, "time")
    assert (lent.status_code, lent.json()["secrets"]) == (200, {"a": VALUE}), "the control: its own connector is lent it"


def test_the_binding_is_listed_beside_the_entry_and_never_with_a_value(gateway, world):  # noqa: F811
    install(world, "time")
    assert type_in(plugin="time").status_code == 200
    row = listed()
    assert (row["plugin"], row["origin"]) == ("time", "checked:time") and row["scoped_to"] == ["room:a"] and VALUE not in json.dumps(row)
    assert type_in("b").status_code == 200
    assert "plugin" not in listed("b"), "an entry typed for no connector names none"


@attack("rt-57")
def test_an_entry_from_before_goes_to_the_one_plugin_that_declares_it_and_is_then_its_own(gateway, world):  # noqa: F811
    time_digest = install(world, "time")
    vault_mod.LocalEncryptedStore().put(ROOM_SECRET_MOUNT, "a", {"value": VALUE})

    assert ask(gateway, time_digest, "time").json()["secrets"] == {"a": VALUE}
    assert (entry()["plugin"], entry()["origin"]) == ("time", "checked:time") and listed()["plugin"] == "time" and listed()["origin"] == "checked:time"

    clock_digest = install(world, "clock")
    assert ask(gateway, clock_digest, "clock").status_code == 403, "a connector installed after took the first one's token"
    assert ask(gateway, time_digest, "time").status_code == 200


@attack("rt-57")
def test_an_entry_from_before_that_two_plugins_declare_is_lent_to_neither(gateway, world):  # noqa: F811
    time_digest, clock_digest = install(world, "time"), install(world, "clock")
    vault_mod.LocalEncryptedStore().put(ROOM_SECRET_MOUNT, "a", {"value": VALUE})

    for digest, plugin in ((time_digest, "time"), (clock_digest, "clock")):
        refused = ask(gateway, digest, plugin)
        assert refused.status_code == 403 and VALUE not in refused.text
        assert "type it again" in refused.text
    assert "plugin" not in entry(), "an ambiguous entry was given to whoever asked first"

    assert type_in(plugin="clock").status_code == 200, "the owner typing it on a connector's page settles it"
    assert ask(gateway, clock_digest, "clock").json()["secrets"] == {"a": VALUE}
    assert ask(gateway, time_digest, "time").status_code == 403


def test_typing_for_a_plugin_over_another_ones_entry_is_refused_and_over_a_forgotten_one_is_not(gateway, world):  # noqa: F811
    install(world, "time"), install(world, "clock")
    assert type_in(plugin="time").status_code == 200
    taken = type_in(value=NEWER, plugin="clock")
    assert taken.status_code == 409 and "time" in taken.text and NEWER not in taken.text
    assert entry()["value"] == VALUE and entry()["plugin"] == "time", "the refused write changed the entry"

    assert full().delete("/v1/vault/secret/a", headers=auth()).status_code == 200
    assert type_in(value=NEWER, plugin="clock").status_code == 200, "a forgotten entry is nobody's"
    assert entry() == {"value": NEWER, "plugin": "clock", "origin": "checked:clock"}


def test_typing_for_a_plugin_over_an_entry_for_none_ties_it_to_that_plugin(gateway, world):  # noqa: F811
    install(world, "time")
    assert type_in().status_code == 200 and "plugin" not in (entry() or {})
    assert type_in(value=NEWER, plugin="time").status_code == 200
    assert entry() == {"value": NEWER, "plugin": "time", "origin": "checked:time"}


def test_replacing_a_value_without_a_plugin_keeps_the_plugin_it_was_for(gateway, world):  # noqa: F811
    install(world, "time")
    assert type_in(plugin="time").status_code == 200
    again = full().put("/v1/vault/secret/a", headers=auth(), json={"value": NEWER})
    assert again.status_code == 200
    assert entry() == {"value": NEWER, "plugin": "time", "origin": "checked:time"} and listed()["plugin"] == "time"


@attack("rt-57")
def test_a_label_changed_on_disk_moves_nothing_because_the_sealed_binding_is_the_one_read(gateway, world):  # noqa: F811
    time_digest, clock_digest = install(world, "time"), install(world, "clock")
    assert type_in(plugin="time").status_code == 200
    path = vault_mod.vault_root() / "openassist.roomsecret" / "a.json"
    record = json.loads(path.read_text())
    record["metadata"]["plugin"] = "clock"
    path.write_text(json.dumps(record))
    assert ask(gateway, clock_digest, "clock").status_code == 403
    assert ask(gateway, time_digest, "time").status_code == 200


@pytest.mark.parametrize("plugin", ["Bad Name", "a" * 80, "../x", "x|y"])
def test_a_plugin_that_cannot_be_a_plugins_name_is_refused(gateway, world, plugin):  # noqa: F811
    assert type_in(plugin=plugin).status_code == 400
    assert entry() is None


@pytest.mark.parametrize("origin", ["", "somewhere", "package:", "checked:Bad Name", "x" * 400])
def test_a_source_that_is_no_origin_is_refused(gateway, world, origin):  # noqa: F811
    assert type_in(plugin="time", origin=origin or "none").status_code == 400
    assert entry() is None


def plain_post(**fields):
    """What the Vault page sends for a token typed 'For' a plugin: the plugin's name and no source."""
    return full().post("/v1/vault", headers=auth(), json={"kind": "secret", "name": "a", "secret": VALUE, **fields})


def test_a_plugin_named_with_no_source_is_kept_for_the_source_its_sealed_spec_records(gateway, world):  # noqa: F811
    """The Vault page only has the plugin's name, so hostd reads the source from the spec it sealed, as `_lent` does at a start."""
    digest = install(world, "time")
    assert plain_post(plugin="time").status_code == 200
    assert entry() == {"value": VALUE, "plugin": "time", "origin": "checked:time"} and listed()["origin"] == "checked:time"
    assert ask(gateway, digest, "time").json()["secrets"] == {"a": VALUE}, "the connector it was typed for is lent it"

    world.write("clock", secret_names=["a"], origin="registry:ai.example/clock")
    assert full().put("/v1/vault/secret/b", headers=auth(), json={"value": NEWER, "plugin": "clock"}).status_code == 200
    assert entry("b")["origin"] == "registry:ai.example/clock", "a replace takes the source the same way"


def test_a_plugin_named_with_no_source_that_is_not_installed_is_refused_and_stores_nothing(gateway, world):  # noqa: F811
    refused = plain_post(plugin="time")
    assert refused.status_code == 400 and refused.json()["detail"] == "time is not installed, so the token was not stored."
    assert VALUE not in refused.text
    assert entry() is None
    assert plain_post(plugin="Bad Name").status_code == 400 and plain_post(plugin="../x").status_code == 400


@attack("rt-57")
def test_a_plugin_of_the_same_name_from_another_source_is_not_lent_the_old_token(gateway, world):  # noqa: F811
    """A removed plugin's token must not go to whoever takes its name: the binding is the name AND the source its spec records."""
    digest = install(world, "time")
    assert type_in(plugin="time").status_code == 200
    assert ask(gateway, digest, "time").json()["secrets"] == {"a": VALUE}, "the control: the connector it was typed for"

    spec, settings = world.write("time", secret_names=["a"], origin="registry:ai.example/time")
    another = roomspec.stored_room(spec, widgets.TOOLS, settings).spec.spec_digest
    refused = ask(gateway, another, "time")
    assert refused.status_code == 403 and VALUE not in refused.text
    assert "checked:time" in refused.text and "registry:ai.example/time" in refused.text, "the refusal does not say whose it is and who asked"
    assert entry()["origin"] == "checked:time", "the refusal changed the entry"


def test_typing_for_the_same_name_from_another_source_over_a_kept_entry_is_refused(gateway, world):  # noqa: F811
    install(world, "time")
    assert type_in(plugin="time").status_code == 200
    taken = type_in(value=NEWER, plugin="time", origin="registry:ai.example/time")
    assert taken.status_code == 409 and "checked:time" in taken.text and NEWER not in taken.text
    assert entry()["value"] == VALUE


@attack("rt-57")
def test_a_removal_forgets_only_the_entry_kept_for_exactly_that_plugin_and_source(gateway, world):  # noqa: F811
    install(world, "time"), install(world, "clock")
    assert type_in(plugin="time").status_code == 200
    gone = "/v1/vault/secret/a?plugin={}&origin={}"
    for plugin, origin in (("clock", "checked:clock"), ("time", "registry:ai.example/time"), ("time", "")):
        left = full().delete(gone.format(plugin, origin), headers=auth())
        assert left.status_code == 200 and left.json()["forgotten"] is False, (plugin, origin)
        assert entry()["value"] == VALUE, f"an entry kept for time was forgotten on behalf of {plugin} ({origin})"
    forgot = full().delete(gone.format("time", "checked:time"), headers=auth())
    assert forgot.status_code == 200 and forgot.json()["forgotten"] is True and entry() is None
    assert full().delete(gone.format("time", "checked:time"), headers=auth()).json()["forgotten"] is False, "forgetting is idempotent"
    # A plain forget (the Vault page's) still takes any entry, and a name nothing holds is not an error.
    assert type_in("b").status_code == 200 and full().delete("/v1/vault/secret/b", headers=auth()).json()["forgotten"] is True


def test_a_removals_forget_of_a_name_with_surrounding_spaces_is_not_forgotten_and_not_an_error_and_touches_no_neighbour(gateway, world):  # noqa: F811
    """The Vault page's own Forget refuses such a name (400); a removal asks about every secret its spec declares and expects `forgotten` either way."""
    install(world, "time")
    assert type_in(plugin="time").status_code == 200
    for name in ("%20a", "a%20"):
        left = full().delete(f"/v1/vault/secret/{name}?plugin=time&origin=checked:time", headers=auth())
        assert left.status_code == 200 and left.json()["forgotten"] is False, name
        assert full().delete(f"/v1/vault/secret/{name}", headers=auth()).status_code == 400, "control: the Vault page's Forget refuses it"
    assert entry()["value"] == VALUE


def test_a_provider_key_is_not_tied_to_a_plugin(gateway, world):  # noqa: F811
    refused = full().post("/v1/vault", headers=auth(), json={"kind": "api_key", "name": "custom", "secret": VALUE, "plugin": "time"})
    assert refused.status_code == 400
    assert vault_mod.LocalEncryptedStore().get("providers", "custom") is None

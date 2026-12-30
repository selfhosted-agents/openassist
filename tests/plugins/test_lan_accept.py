"""The LAN exception (`docs/specs/plugins.md`)."""

from __future__ import annotations

import pytest

from core.plugins.adapters import policystore
from core.plugins.app import accept
from core.plugins.app.installs import NEEDS_ACCEPT, Installs
from core.plugins.app.install import InstallError
from core.plugins.app.removal import Plan
from core.plugins.domain import installcard
from tests.plugins.test_install_room import World
from tests.plugins.test_lan_spec import PVE, entry_with, http


class Quiet:
    def reload(self) -> str:
        return ""

    def held(self, secrets, plugin, origin) -> frozenset[str]:
        return frozenset()

    def taken(self, secrets, plugin, origin) -> frozenset[str]:
        return frozenset()


class Kept:
    """The plugin's activity as `PluginChanges` keeps it: `record` and `recent`."""

    def __init__(self) -> None:
        self.lines: list[tuple[str, str]] = []

    def record(self, plugin: str, says: str) -> None:
        self.lines.append((plugin, says))

    def recent(self, plugin: str, limit: int):
        return ()


def args_for(tmp_path, raw: dict) -> dict:
    """An install waiting for its tap, and the arguments accept is given for it."""
    (tmp_path / "world").mkdir()
    world = World(tmp_path / "world", raw)
    done = world.run()
    installs = Installs()
    kept, _ = installs.begin("checked:widgets", lambda _: False)
    installs.settle(kept.id, NEEDS_ACCEPT, card_id=9, result=done)
    card = installcard.build(done.entry, done.origin, done.spec, done.tools, done.effects, done.assessment)
    return dict(job=kept.id, card_id=9, shown=card, installs=installs, load=lambda: world.listed, profile=lambda: world.profile, today=lambda: world.today,
                skills=NoSkills(), by="owner", store=policystore.PolicyStore(tmp_path / "store"), sentinel=Quiet(), vault=Quiet(), connect=Quiet())


class NoSkills:
    def register(self, name, tools, bundles, *, by):
        return ()

    def forget(self, name) -> None:
        return None


def test_the_tap_writes_one_line_per_entry_naming_the_host_the_address_and_the_port(tmp_path):
    kept = Kept()
    accept.accept(**args_for(tmp_path, entry_with(secrets=False, lan=(PVE, http(host="ha.local", address="fd00::7", port=8123)))),
                  changes=kept)
    assert [plugin for plugin, _ in kept.lines] == ["widgets", "widgets"]
    says = [line for _, line in kept.lines]
    assert says[0] == "Allowed ha.local at [fd00::7]:8123 (http) on your network for this connector's room alone, unencrypted across your network."
    assert says[1] == "Allowed node1.home.arpa at 10.123.0.10:8006 (https) on your network for this connector's room alone."


def test_a_plugin_with_no_entry_writes_no_line(tmp_path):
    kept = Kept()
    accept.accept(**args_for(tmp_path, entry_with(lan=())), changes=kept)
    assert kept.lines == []


def test_an_install_that_fails_writes_no_line(tmp_path):
    kept = Kept()
    args = args_for(tmp_path, entry_with(secrets=False))

    def refuses(*_a, **_k):
        raise policystore.ConflictError("widgets: the connector changed since it was read")

    args["store"].install = refuses
    with pytest.raises(InstallError, match="changed"):
        accept.accept(**args, changes=kept)
    assert kept.lines == []


def test_an_activity_that_cannot_be_kept_does_not_undo_the_install(tmp_path):
    class Broken(Kept):
        def record(self, plugin: str, says: str) -> None:
            from core.plugins.ports import StoreError
            raise StoreError("the activity could not be written")

    args = args_for(tmp_path, entry_with(secrets=False))
    done = accept.accept(**args, changes=Broken())
    assert done.name == "widgets" and args["store"].names() == ("widgets",)


def test_removing_the_plugin_names_the_exception_among_what_goes(tmp_path):
    args = args_for(tmp_path, entry_with(secrets=False))
    accept.accept(**args)
    held = args["store"].read("widgets")
    plan = Plan("widgets", (), (), None, (), (), (), True, lan=tuple(row.line for row in held.spec.lan))
    goes = plan.to_dict()["goes"]
    assert {"kind": "lan", "name": "node1.home.arpa", "says": "Its place on your network: node1.home.arpa at 10.123.0.10:8006 (https), the rule that let its room reach it, and the certificate it was given."} in goes
    bare = Plan("widgets", (), (), None, (), (), (), True)
    assert not [line for line in bare.to_dict()["goes"] if line["kind"] == "lan"]


def test_the_dry_run_and_the_removal_name_the_exception_and_leave_nothing_of_it_in_the_store(tmp_path):
    from tests.plugins.test_uninstall import World as Removing
    from core.plugins.domain.workload_spec import WorkloadSpec
    from core.plugins.domain.settings import Settings
    from tests.plugins import widgets

    world = Removing(tmp_path)
    body = {**widgets.spec_dict(), "secret_names": [], "secrets": [], "lan": [PVE]}
    world.store.install(WorkloadSpec.from_dict(body), widgets.TOOLS, Settings.from_dict(widgets.SETTINGS), rev=None)
    plan = world.removal.plan("widgets").to_dict()
    assert [(line["kind"], line.get("name", "")) for line in plan["goes"] if line["kind"] == "lan"] == [("lan", "node1.home.arpa")]
    world.removal.remove("widgets")
    assert world.store.read("widgets") is None and not (world.store.root / "widgets").exists(), "the spec that held the entry is gone with the connector"


def test_the_taps_collaborators_keep_the_activity_in_the_consoles_own_database(tmp_path):
    """`accept_the_install` hands `accept` what `collaborators` builds: the line a tap writes lands in `plugin_changes`, where the plugin's page reads it."""
    from core.api.v1.plugins_accept import collaborators, update_collaborators
    from tests.doubles import fresh_db

    db = tmp_path / "s.db"
    fresh_db(db).close()
    for wired in (collaborators(db), update_collaborators(db)):
        wired["changes"].record("widgets", "Allowed node1.home.arpa at 10.123.0.10:8006 (https) on your network for this connector's room alone.")
    assert [change.says for change in collaborators(db)["changes"].recent("widgets", 5)] == ["Allowed node1.home.arpa at 10.123.0.10:8006 (https) on your network for this connector's room alone."] * 2

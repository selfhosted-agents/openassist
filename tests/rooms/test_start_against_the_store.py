"""A start is admitted against the plugin store, and the image it runs is named from there and from nowhere else."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from core.plugins.adapters import policystore
from core.plugins.domain import toolspin
from core.plugins.domain.workload_spec import WorkloadSpec
from core.plugins.adapters.roomstore import PluginStore
from core.rooms.domain.grants import Grants, agree
from core.rooms.domain.image import KIND_LABEL, LOCK_LABEL, reference, request_id
from core.workload.spec import Refused, Mount
from core.util import hops
from tests.plugins import widgets
from tests.plugins.store_room import SETTINGS, VALUES, world  # noqa: F401  (the fixture)
from tests.rooms.conftest import TICKET, TRACE, WORKSPACE, make_broker
from tests.rooms.fakes import FakeImage

REPO = Path(__file__).resolve().parents[2]
OCI_KEY = widgets.DIGEST.removeprefix("sha256:")
CLOSURE_KEY = "cd" * 32
BUILT_KEY = "7a" * 32
PYPI = {"kind": "pypi", "ref": "widgets-mcp==1.0.0", "extra": ["pysocks==1.7.1"]}
#: `widgets` holds a typed token, which has no account, so its launch does not ask for one (a room that holds secrets and has no grant to
#: give `{{account}}` does not start: `layout.render`).
NO_ACCOUNT = {"mcpServers": {"widgets": {**widgets.LAUNCH["mcpServers"]["widgets"], "env": {"WIDGETS_REGION": "eu"}}}}


@pytest.fixture
def stood(world, fake_docker, journal, clock, policy, vault, fake_bridge):  # noqa: F811
    """A broker that reads the real plugin store and checked list of `world`, over the fakes for the engine, hostd and the bridge."""
    vault.values = {**vault.values, **VALUES}
    broker = make_broker(fake_docker, journal, clock, policy, vault, bridge=fake_bridge, plugins=PluginStore())
    return broker


def room_of(raw, **change):
    """The room as core posts it: what the plugin store (or the list) derived, signed with the digest of what was changed."""
    spec = replace(raw.spec, **change)
    return replace(spec, spec_digest=spec.digest()).as_request()


def hold(fake_docker, key):
    fake_docker.holding.add(reference(key))


def pinned(fake_bridge, plugin):
    """The bridge's list is the one the spec was accepted with."""
    fake_bridge.pin = toolspin.tools_pin(policystore.files().read(plugin).spec.pins.tools)


def listed(world, **image):  # noqa: F811
    entry = widgets.entry_dict()
    entry["block"]["servers"]["widgets"]["image"] = image or entry["block"]["servers"]["widgets"]["image"]
    world.list_plugins(entry)
    return world.listed("widgets")


def test_an_installed_plugins_room_runs_the_image_its_spec_names_and_nothing_posted_names_one(stood, world, fake_docker, fake_bridge,
                                                                                               journal):  # noqa: F811
    installed = world.install(launch=NO_ACCOUNT)
    hold(fake_docker, OCI_KEY)
    pinned(fake_bridge, "widgets")
    room = stood.start(installed.spec.as_request(), TICKET, TRACE)
    assert fake_docker.live[f"oa-room-{room}"].kwargs["image"] == reference(OCI_KEY) == journal.get(room).image
    with pytest.raises(Refused) as named:
        stood.start({**installed.spec.as_request(), "image": reference(OCI_KEY)}, TICKET, TRACE)
    assert named.value.code == "image_named"


def test_a_built_plugins_room_runs_its_closure_and_an_oci_plugins_closure_pin_names_no_image(stood, world, fake_docker, fake_bridge,  # noqa: F811
                                                                                              journal):
    installed = world.install(image={"kind": "pypi", "ref": "widgets-mcp==1.0.0"}, launch=NO_ACCOUNT)
    pinned(fake_bridge, "widgets")
    hold(fake_docker, OCI_KEY)
    with pytest.raises(Refused) as refused:
        stood.start(installed.spec.as_request(), TICKET, TRACE)
    assert refused.value.code == "image_not_held", "the oci digest is not what a pypi spec runs"
    hold(fake_docker, CLOSURE_KEY)
    room = stood.start(installed.spec.as_request(), TICKET, TRACE)
    assert journal.get(room).image == reference(CLOSURE_KEY)


def test_a_spec_that_does_not_hash_to_its_own_digest_or_is_off_is_no_plugin(stood, world, fake_docker, fake_bridge):  # noqa: F811
    hold(fake_docker, OCI_KEY)
    sealed = world.install(launch=NO_ACCOUNT)
    pinned(fake_bridge, "widgets")
    unsealed = WorkloadSpec.from_dict(widgets.spec_dict())          # an edit by hand: its digest is not the hash of the rest
    held = world.store.read("widgets")
    world.store.install(unsealed, widgets.TOOLS, held.settings, rev=held.rev)
    with pytest.raises(Refused) as edited:
        stood.start(room_of(sealed, workload=unsealed.identity.digest), TICKET, TRACE)
    assert edited.value.code == "not_accepted"
    world.install(launch=NO_ACCOUNT)                                                 # control: the sealed one starts
    assert stood.start(sealed.spec.as_request(), TICKET, TRACE)
    (world.root / "policy" / "plugins" / "widgets" / "spec.json").write_text("{torn")
    with pytest.raises(Refused) as off:
        stood.start(sealed.spec.as_request(), TICKET, TRACE)
    assert off.value.code == "not_accepted", "a connector whose files are torn is off and starts nothing"


def test_an_install_room_runs_the_checked_entrys_image_with_its_launch_and_no_host_secret_or_mount(stood, world, fake_docker,  # noqa: F811
                                                                                                    journal, vault):
    vault.tools = ()                          # hostd offers an install room no tool
    install = listed(world)
    hold(fake_docker, OCI_KEY)
    room = stood.start(install.spec.as_request(), TICKET, TRACE)
    box = fake_docker.live[f"oa-room-{room}"]
    assert box.kwargs["image"] == reference(OCI_KEY) == journal.get(room).image
    assert box.kwargs["command"] == [widgets.LAUNCH["mcpServers"]["widgets"]["command"], "--stdio"]
    assert install.spec.hosts == () and install.spec.secret_names == () and install.spec.mounts == ()
    assert vault.asked[0][3] == (), "no secret name reached hostd"


@pytest.mark.parametrize("change", [
    {"hosts": ("api.widgets.example",)}, {"secret_names": ("widgets-token",)}, {"command": ("sh", "-c", "true")},
    {"env": {"WIDGETS_REGION": "us"}}, {"command": ("widgets-mcp", "--stdio", "--more")}
], ids=["a host", "a secret", "another command", "another environment", "another argument"])
def test_an_install_room_that_is_not_the_entrys_is_refused_whatever_else_it_says(stood, world, fake_docker, vault, journal, change):  # noqa: F811
    install = listed(world)
    hold(fake_docker, OCI_KEY)
    with pytest.raises(Refused) as refused:
        stood.start(room_of(install, **change), TICKET, TRACE)
    assert refused.value.code == "not_accepted"
    assert fake_docker.created == [] and vault.asked == [] and journal.live() == []


def test_an_install_room_that_names_a_mount_is_refused_by_the_policy_and_gets_none_from_the_store(  # noqa: F811
        stood, world, fake_docker, vault, journal):
    """No policy admits a start's mount (`mounts_named`), and an install room has no spec to join folders to: a posted mount is refused before anything is asked."""
    install = listed(world)
    hold(fake_docker, OCI_KEY)
    with pytest.raises(Refused) as refused:
        stood.start(room_of(install, mounts=(Mount(WORKSPACE, "/workspace", "ro"),)), TICKET, TRACE)
    assert refused.value.code == "mounts_named"
    assert fake_docker.created == [] and vault.asked == [] and journal.live() == []


def test_a_workload_neither_the_store_nor_the_list_names_starts_nothing(stood, world, fake_docker, fake_bridge, vault, journal):  # noqa: F811
    installed = world.install(launch=NO_ACCOUNT)
    install = listed(world)
    hold(fake_docker, OCI_KEY)
    pinned(fake_bridge, "widgets")
    for other in ("ee" * 32, "ab" * 32):
        with pytest.raises(Refused) as refused:
            stood.start(room_of(installed, workload=other), TICKET, TRACE)
        assert refused.value.code == "not_accepted"
    with pytest.raises(Refused) as ghost:
        stood.start(room_of(install, plugin="ghost"), TICKET, TRACE)
    assert ghost.value.code == "not_accepted"
    assert fake_docker.created == [] and vault.asked == [] and journal.live() == []


def test_an_image_the_broker_does_not_hold_is_image_not_held_and_nothing_is_asked(stood, world, fake_docker, fake_bridge, vault,  # noqa: F811
                                                                                   journal):
    installed, install = world.install(launch=NO_ACCOUNT), listed(world)
    pinned(fake_bridge, "widgets")
    for raw in (installed.spec.as_request(), install.spec.as_request()):
        with pytest.raises(Refused) as refused:
            stood.start(raw, TICKET, TRACE)
        assert refused.value.code == "image_not_held"
    assert fake_docker.created == [] and vault.asked == [] and journal.live() == []


def test_a_pypi_install_room_runs_the_image_the_broker_recorded_at_build_and_never_one_a_label_names(  # noqa: F811
        stood, world, fake_docker, journal, vault):
    vault.tools = ()                          # hostd offers an install room no tool
    install = listed(world, **PYPI)
    decoy = FakeImage("sha256:" + "5" * 64, [reference("77" * 32)])
    decoy.attrs["Config"] = {"Labels": {KIND_LABEL: "pypi", LOCK_LABEL: "9" * 64, "openassist.image.ref": PYPI["ref"]}}
    fake_docker.images.held.append(decoy)
    with pytest.raises(Refused) as unrecorded:
        stood.start(install.spec.as_request(), TICKET, TRACE)
    assert unrecorded.value.code == "image_not_held", "a held image labelled for the ref is a publisher's claim, not the broker's row"
    asked = request_id(PYPI["ref"], PYPI["extra"])
    journal.built(asked, BUILT_KEY)
    with pytest.raises(Refused) as lost:
        stood.start(install.spec.as_request(), TICKET, TRACE)
    assert lost.value.code == "image_not_held", "the row names an image the broker no longer holds"
    hold(fake_docker, BUILT_KEY)
    room = stood.start(install.spec.as_request(), TICKET, TRACE)
    assert journal.get(room).image == reference(BUILT_KEY)
    journal.built(asked, "11" * 32)
    with pytest.raises(Refused):
        stood.start(install.spec.as_request(), TICKET, TRACE)


def test_another_requests_build_is_not_this_entrys(stood, world, fake_docker, journal):  # noqa: F811
    install = listed(world, **PYPI)
    journal.built(request_id(PYPI["ref"], ()), BUILT_KEY)
    journal.built(request_id("widgets-mcp==1.0.1", PYPI["extra"]), BUILT_KEY)
    hold(fake_docker, BUILT_KEY)
    with pytest.raises(Refused) as refused:
        stood.start(install.spec.as_request(), TICKET, TRACE)
    assert refused.value.code == "image_not_held"


def test_the_route_grants_stay_in_rooms_domain_grants_and_nothing_about_the_broker_is_in_the_policy():
    """`ParseServices` in the Go sentinel admits `sentinel` and `vault` only, so a `services.rooms` block would stop it loading."""
    policy = json.loads((REPO / "config" / "policy.json").read_text(encoding="utf-8"))
    assert "rooms" not in policy["services"]
    table = hops.load(str(REPO / "deploy" / "uids.table"))
    agree(Grants(), table.callers_of("rooms"))

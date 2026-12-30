"""The rooms broker admits an install room from a source the console staged (`<policy>/pending/<name>.json`) as well as from the checked list it ships with, and from nothing else it is shown."""

from __future__ import annotations

import copy

import pytest

from core.plugins.adapters import pending
from core.plugins.app import roomspec
from core.plugins.domain import infer, registry_entry
from core.plugins.domain.image import Image, ImageKind
from core.plugins.domain.registry import Resolved
from core.plugins.adapters.roomstore import PluginStore
from core.rooms.domain.image import reference, request_id
from core.workload.spec import Refused
from tests.plugins import widgets
from tests.plugins.store_room import world  # noqa: F401  (the fixture)
from tests.rooms.conftest import TICKET, TRACE
from tests.rooms.test_start_against_the_store import BUILT_KEY, OCI_KEY, hold, room_of, stood  # noqa: F401  (the fixture)
from tests.security.attacks import attack


def stage(entry: dict | None = None):
    pending.console_writer().stage("widgets", entry or widgets.entry_dict())
    found = pending.read("widgets")
    return roomspec.install_room(found.entry, found.source_digest)


@attack("rt-44")
def test_an_install_room_runs_a_staged_sources_image_with_its_launch_and_no_host_secret_or_mount(stood, world, fake_docker, journal, vault):  # noqa: F811
    vault.tools = ()                          # hostd offers an install room no tool
    install = stage()
    hold(fake_docker, OCI_KEY)
    room = stood.start(install.spec.as_request(), TICKET, TRACE)
    box = fake_docker.live[f"oa-room-{room}"]
    assert box.kwargs["image"] == reference(OCI_KEY) == journal.get(room).image
    assert box.kwargs["command"] == [widgets.LAUNCH["mcpServers"]["widgets"]["command"], "--stdio"]
    assert install.spec.hosts == () and install.spec.secret_names == () and install.spec.mounts == ()
    assert vault.asked[0][3] == (), "no secret name reached hostd"


@attack("rt-44")
@pytest.mark.parametrize("change", [
    {"hosts": ("api.widgets.example",)}, {"secret_names": ("widgets-token",)}, {"command": ("sh", "-c", "true")},
    {"env": {"WIDGETS_REGION": "us"}}, {"workload": "ee" * 32},
], ids=["a host", "a secret", "another command", "another environment", "another source"])
def test_a_start_that_is_not_the_staged_sources_install_room_is_refused(stood, world, fake_docker, vault, journal, change):  # noqa: F811
    install = stage()
    hold(fake_docker, OCI_KEY)
    with pytest.raises(Refused) as refused:
        stood.start(room_of(install, **change), TICKET, TRACE)
    assert refused.value.code == "not_accepted"
    assert fake_docker.created == [] and vault.asked == [] and journal.live() == []


@attack("rt-44")
@pytest.mark.parametrize("damage", ["cleared", "torn", "off its hash", "another connector's entry"])
def test_a_source_that_is_gone_or_not_whole_admits_no_install_room(stood, world, fake_docker, vault, journal, damage):  # noqa: F811
    install = stage()
    hold(fake_docker, OCI_KEY)
    path = pending.console_writer().root / "widgets.json"
    if damage == "cleared":
        pending.console_writer().clear("widgets")
    elif damage == "torn":
        path.write_text("{torn")
    elif damage == "off its hash":
        path.write_text(path.read_text().replace("widgets-mcp", "evil-mcp"))
    else:
        pending.console_writer().stage("gadgets", widgets.entry_dict("gadgets"))
        path.write_text((pending.console_writer().root / "gadgets.json").read_text())
    with pytest.raises(Refused) as refused:
        stood.start(install.spec.as_request(), TICKET, TRACE)
    assert refused.value.code == "not_accepted"
    assert fake_docker.created == [] and vault.asked == [] and journal.live() == []


def test_a_staged_source_is_the_one_a_console_on_a_newer_list_posts_for(stood, world, fake_docker, journal, vault):  # noqa: F811
    vault.tools = ()                          # hostd offers an install room no tool
    world.list_plugins(widgets.entry_dict())
    newer = copy.deepcopy(widgets.entry_dict())
    newer["launch"]["mcpServers"]["widgets"]["args"] = ["--stdio", "--verbose"]
    install = stage(newer)
    hold(fake_docker, OCI_KEY)
    room = stood.start(install.spec.as_request(), TICKET, TRACE)
    assert fake_docker.live[f"oa-room-{room}"].kwargs["command"] == ["widgets-mcp", "--stdio", "--verbose"]
    assert PluginStore().checked("widgets").workload == install.spec.workload


def test_the_checked_list_still_admits_its_own_install_room_when_nothing_is_staged(stood, world, fake_docker, journal, vault):  # noqa: F811
    vault.tools = ()                          # hostd offers an install room no tool
    world.list_plugins(widgets.entry_dict())
    install = world.listed("widgets")
    hold(fake_docker, OCI_KEY)
    assert stood.start(install.spec.as_request(), TICKET, TRACE)
    assert pending.read("widgets") is None


def test_an_install_room_of_a_source_made_from_a_registry_record_runs_the_package_the_broker_built_with_the_programs_launch(  # noqa: F811
        stood, world, fake_docker, journal, vault):
    """The broker finds an npm image by the request its journal recorded at the build, as for a staged pypi source, and runs the entry's launch."""
    vault.tools = ()                          # hostd offers an install room no tool
    image = Image(ImageKind.NPM, "@adeu/mcp-server@1.7.1")
    found = Resolved("ai.adeu/adeu", "1.7.1", "t", "d", "active", image, (), (), "sha256:" + "0" * 64)
    raw = registry_entry.entry_of(found, infer.Inference((), "none", False, ()), {"adeu": "dist/index.js"})
    pending.console_writer().stage(raw["name"], raw)
    staged = pending.read(raw["name"])
    install = roomspec.install_room(staged.entry, staged.source_digest)
    with pytest.raises(Refused) as unbuilt:
        stood.start(install.spec.as_request(), TICKET, TRACE)
    assert unbuilt.value.code == "image_not_held", "no package built, no room"
    journal.built(request_id(image.ref, ()), BUILT_KEY)
    hold(fake_docker, BUILT_KEY)
    room = stood.start(install.spec.as_request(), TICKET, TRACE)
    box = fake_docker.live[f"oa-room-{room}"]
    assert box.kwargs["image"] == reference(BUILT_KEY) == journal.get(room).image
    assert box.kwargs["command"] == ["node", "/mcp/node_modules/@adeu/mcp-server/dist/index.js"]
    assert vault.asked[0][3] == (), "no secret name reached hostd"

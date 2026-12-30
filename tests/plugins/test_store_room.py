"""The room a plugin of the store makes, and the install room a checked entry makes (`roomspec.stored_room`,
`install_room`)."""

from __future__ import annotations

import copy

import pytest

from core.plugins.adapters import checked
from core.plugins.app import roomspec
from core.plugins.domain.canonical import seal, SpecError
from core.plugins.domain.block import Listed, parse_entry
from core.plugins.domain.settings import Settings
from core.plugins.domain.workload_spec import WorkloadSpec
from tests.plugins import widgets
from tests.plugins.store_room import SETTINGS
from tests.plugins.catalog import lay


def made(**change) -> roomspec.PluginRoom:
    spec = seal(WorkloadSpec.from_dict({**widgets.spec_dict(), **change}))
    return roomspec.stored_room(spec, widgets.TOOLS, Settings.from_dict(SETTINGS))


def test_the_room_is_the_specs_launch_hosts_and_secret_names_delivered_as_files_and_nothing_else():
    room = made()
    assert room.spec.command == ("widgets-mcp", "--stdio") and dict(room.spec.env) == {"WIDGETS_REGION": "eu", "WIDGETS_USER": "{{account}}"}
    assert (room.spec.hosts, room.spec.secret_names) == (("api.widgets.example",), ("widgets-token",))
    assert room.spec.mounts == () and room.spec.image == "" and room.spec.network is None
    assert room.spec.plugin == "widgets" and room.spec.workload == seal(WorkloadSpec.from_dict(widgets.spec_dict())).identity.digest
    assert room.spec.spec_digest == room.spec.digest() and room.tools == ("get_me", "create_issue")


def test_a_block_whose_server_says_session_chat_seals_a_spec_whose_room_is_kept_and_no_other_value_parses():
    from tests.plugins.test_block import with_server
    from core.plugins.domain import block
    assert block.parse(with_server(session="chat")).servers[0].session == "chat" and block.parse(with_server()).servers[0].session == ""
    with pytest.raises(ValueError, match="session"):
        block.parse(with_server(session="turn"))
    kept = made(session="chat")
    assert kept.spec.keep and not made().spec.keep and kept.spec.spec_digest != made().spec.spec_digest
    assert WorkloadSpec.from_dict(seal(WorkloadSpec.from_dict({**widgets.spec_dict(), "session": "chat"})).to_dict()).session == "chat"
    assert "session" not in seal(WorkloadSpec.from_dict(widgets.spec_dict())).to_dict(), "every other spec keeps its digest"


def test_the_same_spec_is_the_same_room_and_a_different_launch_is_another():
    assert made().spec.spec_digest == made().spec.spec_digest
    other = {"mcpServers": {"widgets": {**widgets.LAUNCH["mcpServers"]["widgets"], "env": {"WIDGETS_REGION": "us"}}}}
    assert made(launch=other).spec.spec_digest != made().spec.spec_digest


@pytest.mark.parametrize("why, change, said", [
    ("a spec with no launch", {"launch": None}, "not a connector's"),
    ("a spec with no image", {"image": None}, "not a connector's"),
    ("a spec with no pins", {"pins": None}, "not a connector's"),
    ("a spec that is not for a room", {"isolation": "runner"}, "not for a room"),
    ("a spec that declares the old lane's files", {"fs": [{"path": "/d", "mode": "ro"}]}, "no room is given"),
    ("a tool its server never advertised", {"tools": ["get_me", "nope"]}, "did not advertise"),
])
def test_a_spec_that_is_not_a_plugins_room_makes_none(why, change, said):
    raw = {**widgets.spec_dict(), **change}
    spec = seal(WorkloadSpec.from_dict({k: v for k, v in raw.items() if v is not None}))
    with pytest.raises(SpecError, match=said):
        roomspec.stored_room(spec, widgets.TOOLS, Settings.from_dict(SETTINGS))


def test_a_spec_whose_digest_is_not_its_own_makes_none():
    unsealed = WorkloadSpec.from_dict(widgets.spec_dict())
    with pytest.raises(SpecError, match="own digest"):
        roomspec.stored_room(unsealed, widgets.TOOLS, Settings.from_dict(SETTINGS))


def test_a_spec_that_declares_files_makes_a_room_that_posts_no_mount():
    """The broker joins the declared files to the owner's settings at the start; the room posted is the same with and without them."""
    with_files = made(capabilities={"memory": "none", "files": [{"path": "/data", "mode": "rw"}]})
    assert with_files.spec.mounts == () and with_files.spec.image == ""


def listed(tmp_path, entry: dict | None = None) -> Listed:

    path = lay(tmp_path / "checked", entry or widgets.entry_dict())
    return checked.load(path)["widgets"]


def test_the_install_room_is_the_entrys_launch_with_no_host_no_secret_no_mount_and_no_tool(tmp_path):
    found = listed(tmp_path)
    room = roomspec.install_room(found.entry, found.source_digest)
    assert (room.spec.hosts, room.spec.secret_names, room.spec.mounts, room.tools) == ((), (), (), ())
    assert room.spec.command == ("widgets-mcp", "--stdio") and room.spec.workload == found.source_digest
    assert room.spec.plugin == "widgets" and room.spec.spec_digest == room.spec.digest()


def test_an_entry_that_names_hosts_and_secrets_still_makes_an_install_room_that_has_none(tmp_path):
    found = listed(tmp_path)
    assert found.entry.block.servers[0].hosts and found.entry.block.servers[0].secrets
    assert roomspec.install_room(found.entry, found.source_digest).spec.hosts == ()


def test_the_install_room_of_one_source_is_not_the_install_room_of_another(tmp_path):
    first = listed(tmp_path)
    changed = copy.deepcopy(widgets.entry_dict())
    changed["launch"]["mcpServers"]["widgets"]["args"] = ["--stdio", "-v"]
    second = listed(tmp_path, changed)
    assert roomspec.install_room(first.entry, first.source_digest).spec.spec_digest != roomspec.install_room(second.entry, second.source_digest).spec.spec_digest


def test_a_plugin_of_several_servers_has_no_install_room_yet():
    entry = widgets.entry_dict()
    entry["block"]["servers"]["gadgets"] = entry["block"]["servers"]["widgets"]
    entry["launch"]["mcpServers"]["gadgets"] = {"command": "gadgets-mcp"}
    with pytest.raises(SpecError, match="several servers"):
        roomspec.install_room(parse_entry(entry), "0" * 64)

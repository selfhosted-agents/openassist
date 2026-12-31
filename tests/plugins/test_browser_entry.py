"""The `browser` entry of the checked list."""

from __future__ import annotations

import json

from core.plugins.adapters import checked
from core.plugins.adapters.roomstore import PluginStore
from core.plugins.app import roomspec
from core.plugins.domain import entryspec, origin
from core.plugins.domain.effects import Effect
from core.plugins.domain.image import ImageKind
from core.plugins.domain.secret import SecretKind
from core.plugins.domain.settings import Posture, Settings
from core.plugins.domain.workload_spec import Direction, Tier
from core.workload import layout
from tests.plugins.shipped_store import CLOSURE, tools_of
from tests.security.attacks import attack

LIST = "playwright-mcp-0.0.85"
#: The index of `mcr.microsoft.com/playwright/mcp` at the pinned digest: `@playwright/mcp` 0.0.85 on Playwright 1.66.0-alpha-2026-11-09, amd64 and arm64 under it.
DIGEST = "sha256:8ca417ff2a3660b770d7dd4a293bd179d0f3c29d0d5fb5bc43d3be617b1566a2"
CONFIG = "/run/secrets/browser.json"
#: The tools that read what the page holds, or put a file of the room in it: `browser_evaluate` reads a
#: password field and can return it encoded, `browser_network_request` returns the sign-in's POST body.
PAGE_READERS = ("browser_console_messages", "browser_drop", "browser_evaluate", "browser_file_upload", "browser_find", "browser_network_request",
                "browser_network_requests", "browser_run_code_unsafe", "browser_wait_for")
FILLS = {"browser_fill_form": ("fields",), "browser_type": ("target", "text")}
#: The tools that change the page: with snapshots off (`snapshot.mode`) none shows the page after, so each one's note says to read it.
ACTIONS = ("browser_click", "browser_drag", "browser_fill_form", "browser_handle_dialog", "browser_hover", "browser_navigate", "browser_navigate_back",
           "browser_press_key", "browser_select_option", "browser_type")
READS = ("browser_close", "browser_emulate_media", "browser_navigate", "browser_navigate_back", "browser_resize",
         "browser_snapshot", "browser_tabs", "browser_take_screenshot")


def listed():
    return checked.load()["browser"]


def proposed() -> tuple[object, dict[str, Effect]]:
    found = listed()
    spec, shown = entryspec.propose(found.entry, found.source_digest, tools_of(LIST), CLOSURE, found.entry.tier, origin.of("checked:browser"))
    return spec, {effect.name: effect for effect in shown}


def test_it_is_the_publishers_image_at_one_digest_reaching_the_one_practice_site_with_one_typed_secret():
    found = listed()
    (server,) = found.entry.block.servers
    assert (server.image.kind, server.image.ref, server.image.digest, found.entry.digest) == (ImageKind.OCI, "mcr.microsoft.com/playwright/mcp", DIGEST, DIGEST)
    assert server.hosts == ("the-internet.herokuapp.com",), "phase 1 browses only the sites the entry names"
    assert server.session == "chat", "an approved click lands on the page its card showed, and the next turn reads it (docs/specs/browser.md)"
    assert (server.capabilities.to_dict(), server.lan) == ({"memory": "none", "files": []}, ())
    (row,) = server.secrets
    assert (row.name, row.kind, row.var, row.path) == ("browser-site-password", SecretKind.TOKEN, "", CONFIG), "a file the server reads, never a variable"
    assert row.optional, "reading pages needs no site password: the card does not wait for it and the room starts without it"
    assert "the-internet.herokuapp.com" in row.label and "not your OpenAssist password" in row.help, "the card says whose password it is"
    assert found.entry.tier is Tier.MEDIUM
    notes = dict(found.entry.notes)
    assert all("SITE_PASSWORD" in notes[tool] for tool in FILLS) and "SITE_PASSWORD" not in found.entry.blurb, "the model's note says the name it types; the owner's line does not"


def test_the_first_example_ask_and_the_line_both_say_the_one_site_it_reaches_is_a_demo():
    """The only host the entry reaches is a practice site: an owner who asks it to open it, or reads the line, is told so, and is not left to find out."""
    found = listed()
    (host,) = found.entry.block.servers[0].hosts
    assert host in found.entry.examples[0] and "demo site" in found.entry.examples[0]
    assert "demo site" in found.entry.blurb and len(found.entry.blurb) <= 160


def test_the_notes_neither_move_the_digest():
    found = listed()
    raw = json.loads((checked.path() / "browser.json").read_text())
    assert found.source_digest == checked.source_digest(checked._checked({**raw, "notes": {"browser_click": "Another note."}, "blurb": "Another line."}))


def test_the_secret_file_is_the_servers_config_with_the_password_under_its_name_and_page_tools_off():
    """The vault's value goes into the config file as JSON string content, so a password with quotes and markup cannot add a key."""
    (server,) = listed().entry.block.servers
    canary = 'Cn&ry+9%x"<zQ7 \\ end'
    (file,) = layout.render([server.secrets[0].place()], {"browser-site-password": canary}, {}).files
    config = json.loads(file.content)
    assert file.path == CONFIG and config == {"secrets": {"SITE_PASSWORD": canary}, "webmcp": False, "codegen": "none", "imageResponses": "omit",
                                              "snapshot": {"mode": "none"}}, "an action files no snapshot the model could only meet as a dead link"


def test_with_no_site_password_saved_the_room_still_gets_its_config_with_an_empty_password():
    """hostd hands an optional token nobody typed as empty; the server skips an empty secret when it redacts and types the name as text."""
    (server,) = listed().entry.block.servers
    (file,) = layout.render([server.secrets[0].place()], {"browser-site-password": ""}, {}).files
    assert file.path == CONFIG and json.loads(file.content)["secrets"] == {"SITE_PASSWORD": ""}


def test_the_launch_turns_off_page_tools_and_images_and_points_the_server_at_its_config_by_a_variable():
    (launch,) = listed().entry.launch
    assert launch.command == "--isolated", "the image's entrypoint is the server; the gate puts this after it"
    assert launch.args == ("--no-webmcp", "--image-responses", "omit", "--codegen", "none", "--output-dir", "/tmp/out"), "what it saves lands on the room's tmpfs"
    assert dict(launch.env) == {"HOME": "/tmp", "PLAYWRIGHT_MCP_CONFIG": CONFIG}, "the room's uid has no home of its own; /tmp is its tmpfs"


def test_the_install_room_leaves_out_the_variable_that_names_the_secret_file_and_the_sealed_room_keeps_it():
    """An install room is handed no secret: a server told to read its config there would stop before listing its tools."""
    found = listed()
    install = roomspec.install_room(found.entry, found.source_digest).spec
    assert (install.env, install.hosts, install.secret_names) == ({"HOME": "/tmp"}, (), ())
    held = PluginStore(checked_dir=checked.path()).checked("browser")
    assert held is not None and (held.command, dict(held.env)) == (install.command, install.env), "the broker admits the console's install room"
    spec, shown = proposed()
    settings = Settings.from_dict({"tools": {e.name: e.default.value for e in shown.values()}, "tier_override": None, "runtime": None, "files": []})
    room = roomspec.stored_room(spec, tools_of(LIST), settings).spec
    assert (room.env, room.hosts, room.secret_names) == ({"HOME": "/tmp", "PLAYWRIGHT_MCP_CONFIG": CONFIG}, ("the-internet.herokuapp.com",), ("browser-site-password",))


@attack("rt-26")
def test_reads_start_at_allow_clicks_ask_and_a_fill_asks_for_good_naming_what_it_types():
    _, shown = proposed()
    assert set(shown) == {t["name"] for t in tools_of(LIST)} and len(shown) == 25
    assert {n for n, e in shown.items() if e.default is Posture.ALLOW} == set(READS)
    for name, arguments in FILLS.items():
        assert (shown[name].direction, shown[name].default, shown[name].ask_only) == (Direction.SEND, Posture.ASK, True), name
    spec, _ = proposed()
    assert {tool: args for tool, args in spec.card_requires or ()} == FILLS


@attack("rt-26")
def test_every_tool_that_reads_the_page_raw_starts_off_and_is_held_there():
    spec, shown = proposed()
    assert {n for n, e in shown.items() if e.default is Posture.OFF} == {n for n, e in shown.items() if e.off_only} == set(PAGE_READERS)
    assert spec.off_only == PAGE_READERS and not set(PAGE_READERS) & set(spec.ask_only or ())


def test_each_note_rides_only_the_tools_it_is_for_and_the_catalogue_line_is_the_owners(tmp_path):
    """The sign-in line rides the two tools that type; the snapshot line rides each action, since with snapshots off an action shows no page. A note rides
    the tool's own description, never the catalogue, which cuts a summary and is not drawn for a run whose plugins fit."""
    from core.plugins.adapters.policystore import PolicyStore
    from core.tools import mcp
    from tests.plugins import shipped_store

    shipped_store.write(tmp_path)
    found = listed()
    notes = dict(found.entry.notes)
    held = mcp.attach(store=PolicyStore(tmp_path))
    said = {held._by_tool[wire][1]: spec["function"]["description"] for wire, spec in held._specs.items() if held._by_tool[wire][0].plugin == "browser"}
    assert {tool for tool, note in notes.items() if "SITE_PASSWORD" in note} == set(FILLS)
    assert {tool for tool, note in notes.items() if "browser_snapshot" in note} == set(ACTIONS)
    assert said and set(notes) <= set(said)
    for tool, text in said.items():
        assert text.endswith(notes[tool]) if tool in notes else not any(note in text for note in notes.values()), tool
    assert mcp._blurbs({"browser"}) == {"browser": found.entry.blurb}, "the catalogue's line is the owner's alone"

def test_a_navigate_loads_the_snapshot_and_the_click_with_it_and_each_is_followed_by_the_snapshot_at_allow(tmp_path):
    """One call where the browser turn spent three."""
    from core.plugins.adapters.policystore import PolicyStore
    from core.tools import mcp
    from tests.plugins import shipped_store

    shipped_store.write(tmp_path)
    held = mcp.attach(store=PolicyStore(tmp_path))
    held.defer()
    wire = "mcp__browser__browser_{}".format
    assert held.heal(wire("navigate"), {"url": "https://the-internet.herokuapp.com/"}) == "", "its arguments fit: it runs as it loads"
    shown = [spec["function"]["name"] for spec in held.specs]
    assert shown[-3:] == [wire("navigate"), wire("snapshot"), wire("click")]
    # navigate_back too: with no page after it the model clicked a ref from the page before.
    assert {held.then_of(wire(tool)) for tool in ("navigate", "click", "navigate_back")} == {wire("snapshot")} and held.then_of(wire("hover")) == ""
    held._unasked.discard(wire("snapshot"))
    assert held.then_of(wire("click")) == "", "a snapshot the owner set to Ask is not taken unasked"


def test_what_follows_a_tool_must_be_a_read_the_block_names():
    import pytest

    from core.plugins.domain.block import parse_entry

    raw = json.loads((checked.path() / "browser.json").read_text())
    for then, why in (({"browser_navigate": "browser_click"}, "seals it a read"), ({"browser_navigate": "browser_nope"}, "does not name")):
        with pytest.raises(ValueError, match=why):
            parse_entry({**raw, "then": then})
    assert checked.source_digest(checked._checked({**raw, "then": {}})) != listed().source_digest, "what runs unasked is checked: Browser is accepted again"

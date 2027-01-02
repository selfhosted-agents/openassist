"""The plugins the checked list ships, `filesystem`, `google-workspace` and `github` (`docs/specs/plugins.md`)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from core.plugins.adapters import checked, riskprofile
from core.plugins.app import roomspec
from core.plugins.domain import entryspec, installcard, origin, risk
from core.plugins.domain.effects import CHANGE, READ, RUN, SEND, Effect, does
from core.plugins.domain.image import ImageKind
from core.plugins.domain.secret import SecretKind
from core.plugins.domain.settings import Posture, Settings
from core.plugins.domain.workload_spec import Direction, Tier, WorkloadSpec
from core.rooms.domain import gate
from core.workload import layout
from tests.plugins.labfile import EXAMPLE
from tests.plugins.shipped_store import CLOSURE, VECTORS, tools_of, write
from tests.security.attacks import attack

#: The digest of the index `mcp/filesystem:1.0.2` is on Docker Hub (2025-09-09), the newest the repository has; its server is
#: `@modelcontextprotocol/server-filesystem` 0.6.3, which is past GHSA-hc55-p739-j48w (`<= 0.6.2`, and `>= 2025.1.14, < 2025.7.1`).
FILESYSTEM_DIGEST = "sha256:7030b3d30ca1e662313e3e72cf60fbcd3fb16a337cfda12b59a167686eaa4dae"
READS = ("read_file", "read_text_file", "read_media_file", "read_multiple_files", "list_directory", "list_directory_with_sizes",
         "directory_tree", "search_files", "get_file_info", "list_allowed_directories")
WRITERS = ("write_file", "edit_file", "create_directory", "move_file")
#: The digest of the index `ghcr.io/github/github-mcp-server:v2.1.0` is on GHCR (2026-11-03): the index's own bytes hash to it, and the
#: amd64 and arm64 images under it carry `org.opencontainers.image.revision` 4bcdcdf8d7be, the commit the release tag points at. It is
#: Debian 12 distroless, so it holds no `/bin/sh`: its secret is exported by the gate under the busybox of the gate volume.
GITHUB_DIGEST = "sha256:f6056fc10bfffcc8c81a6417a2e9ca12808647e8dd6049642a4feaadee0e0f8a"
GITHUB_LIST = "github-mcp-server-2.1.0"
#: What reaches other people on GitHub, or acts on theirs: the words or the code a call puts where they read it, a commit that removes
#: a file, a repository that is public unless told otherwise, and work handed to Copilot with the owner's instructions. The list declares
#: them `send`, so that the owner's confirm stands in front of an Allow and the risk rows score the plugin a medium.
GITHUB_SENDS = ("add_comment_to_pending_review", "add_issue_comment", "add_reply_to_pull_request_comment", "assign_copilot_to_issue",
                "create_or_update_file", "create_pull_request", "create_repository", "delete_file", "issue_write", "merge_pull_request",
                "pull_request_review_write", "push_files", "update_issue_comment", "update_pull_request")
#: The writes the list leaves to the server's hint, whose cards lead with the repository they act on.
GITHUB_REPO_WRITES = ("create_branch", "fork_repository", "request_copilot_review", "sub_issue_write", "update_pull_request_branch")
GOOGLE_READS = ("search_gmail_messages", "get_gmail_message_content", "get_gmail_messages_content_batch", "get_gmail_attachment_content",
                "get_gmail_thread_content", "get_gmail_threads_content_batch", "list_gmail_labels", "list_calendars", "get_events", "query_freebusy")


def proposed(name: str, vector: str) -> tuple[WorkloadSpec, dict[str, Effect]]:
    listed = checked.load(lab=EXAMPLE)[name]
    spec, shown = entryspec.propose(listed.entry, listed.source_digest, tools_of(vector), CLOSURE, listed.entry.tier, origin.of(f"checked:{listed.entry.name}"))
    return spec, {effect.name: effect for effect in shown}


def starts(shown: dict[str, Effect], posture: Posture) -> set[str]:
    return {name for name, effect in shown.items() if effect.default is posture}


def test_the_list_that_ships_names_the_plugins_anyone_can_run():
    assert sorted(checked.load()) == ["browser", "documents", "filesystem", "github", "google-workspace", "obsidian"]


def test_every_entry_says_where_it_is_made_and_when_it_last_shipped_and_not_in_the_future():
    for name, listed in checked.load().items():
        assert listed.entry.upstream is not None, name
        assert listed.entry.upstream.last_release <= date.today(), f"{name}: a release dated after today is not one"
        assert not listed.entry.upstream.archived, name


def test_filesystem_is_docker_hubs_image_pinned_at_one_digest_and_asks_for_no_network_secret_or_memory():
    listed = checked.load()["filesystem"]
    (server,) = listed.entry.block.servers
    assert (server.image.kind, server.image.ref, server.image.digest) == (ImageKind.OCI, "mcp/filesystem", FILESYSTEM_DIGEST)
    assert listed.entry.digest == FILESYSTEM_DIGEST and not listed.entry.version, "an image is checked at its digest"
    assert (server.hosts, server.secrets, server.services) == ((), (), ())
    assert server.capabilities.to_dict() == {"memory": "none", "files": [{"path": "/mnt", "mode": "rw", "many": True}]}, \
        "a slot: the owner's folders stand under /mnt, none until one is added"
    assert listed.entry.tier is Tier.LOW


def test_the_servers_directory_is_a_place_the_image_has_so_that_its_install_room_starts_with_no_folder():
    """`node /app/dist/index.js <dir>` exits at once if `<dir>` is not there."""
    listed = checked.load()["filesystem"]
    install = roomspec.install_room(listed.entry, listed.source_digest).spec
    assert (install.command, install.hosts, install.secret_names, install.mounts) == (("/mnt",), (), (), ())
    (server,) = listed.entry.block.servers
    assert [row.path for row in server.capabilities.files] == ["/mnt"], "the folders are mounted under what the server was told to serve"


@attack("rt-41")
def test_its_ten_read_tools_start_at_allow_and_its_four_writers_ask():
    spec, shown = proposed("filesystem", "mcp-filesystem-1.0.2")
    assert len(shown) == 14 and starts(shown, Posture.ALLOW) == set(READS) and starts(shown, Posture.ASK) == set(WRITERS)
    assert {name: effect.source for name, effect in shown.items() if name in READS} == {name: "checked list: read" for name in READS}
    assert {effect.direction for name, effect in shown.items() if name in READS} == {Direction.READ}
    assert {(shown[name].direction, shown[name].source) for name in WRITERS} == {(Direction.WRITE, "checked list: write")}
    assert dict(spec.directions) == {name: effect.direction for name, effect in shown.items()}
    assert not (spec.card_requires or ()), "a filesystem call names its path and the card shows every argument"


def test_the_deprecated_alias_starts_at_allow_like_its_twin_and_the_card_says_the_list_declared_it():
    """`read_file` runs the handler `read_text_file` does (`case "read_file": case "read_text_file":`)."""
    _, shown = proposed("filesystem", "mcp-filesystem-1.0.2")
    assert (shown["read_file"].default, shown["read_file"].direction, shown["read_file"].source) == (
        Posture.ALLOW, Direction.READ, "checked list: read")


def test_the_image_declares_no_annotation_so_every_read_is_the_lists_word():
    assert not [t["name"] for t in tools_of("mcp-filesystem-1.0.2") if "annotations" in t]


def test_the_filesystem_card_names_the_folder_as_the_server_serves_it():
    listed = checked.load()["filesystem"]
    assessment = risk.assess_entry(listed.entry, tools_of("mcp-filesystem-1.0.2"), riskprofile.load(), date(2026, 10, 31))
    spec, shown = entryspec.propose(listed.entry, listed.source_digest, tools_of("mcp-filesystem-1.0.2"), CLOSURE, assessment.tier, origin.of(f"checked:{listed.entry.name}"))
    card = installcard.build(listed.entry, origin.of("checked:filesystem"), spec, tools_of("mcp-filesystem-1.0.2"), shown, assessment)
    assert card["files"] == [{"path": "/mnt", "mode": "rw", "host_dir": None, "many": True}]
    assert "read and write every file in each folder you add, up to 8 folders (none until you add one), shown to it under /mnt" in card["can"]
    assert "touch your files outside the folders you add" in card["cant"]
    assert (card["hosts"], card["secrets"], card["tier"]) == ([], [], "low")
    assert card["version"] == "sha256:7030b3d30ca1"


def test_google_workspace_is_the_wheel_pinned_to_one_version_with_the_socks_package_the_proxy_needs():
    listed = checked.load()["google-workspace"]
    (server,) = listed.entry.block.servers
    assert (server.image.kind, server.image.ref, server.image.extra) == (ImageKind.PYPI, "workspace-mcp==2.2.1", ("pysocks==1.7.1",))
    assert (listed.entry.version, listed.entry.tier) == ("2.2.1", Tier.MEDIUM)
    assert server.hosts == ("gmail.googleapis.com", "www.googleapis.com"), "oauth2.googleapis.com is the refresh door and stays shut"


@attack("rt-41")
def test_google_workspace_reads_start_at_allow_and_a_draft_and_a_send_at_ask():
    """An attachment fetch is a read: workspace-mcp saves it in the room's own home for an hour, which the owner does not keep."""
    spec, shown = proposed("google-workspace", "workspace-mcp-2.2.1")
    assert len(shown) == 12 and starts(shown, Posture.ALLOW) == set(GOOGLE_READS)
    assert {shown[name].source for name in GOOGLE_READS} == {"checked list: read"}
    assert starts(shown, Posture.ASK) == set(shown) - set(GOOGLE_READS)
    assert {name for name, effect in shown.items() if effect.direction is Direction.SEND} == {"send_gmail_message"}, "a draft is a write, not a send (#102)"
    assert {shown[name].source for name in ("draft_gmail_message", "send_gmail_message")} == {"checked list: write", "checked list: send"}
    assert starts(shown, Posture.ASK) == {"draft_gmail_message", "send_gmail_message"}
    assert dict(spec.directions) == {name: effect.direction for name, effect in shown.items()}


@attack("rt-41")
def test_a_draft_and_a_send_name_their_recipient_subject_and_body_so_the_card_shows_what_would_go_out():
    """`card_requires` is asked of every Ask call, and a call without one is refused before a card."""
    spec, _ = proposed("google-workspace", "workspace-mcp-2.2.1")
    asked = ("to", "subject", "body")
    assert spec.card_requires == (("draft_gmail_message", asked), ("send_gmail_message", asked))
    for name in ("draft_gmail_message", "send_gmail_message"):
        tool = next(tool for tool in tools_of("workspace-mcp-2.2.1") if tool["name"] == name)
        assert set(asked) <= set(tool["inputSchema"]["properties"]), f'{name}'


@attack("rt-43")
def test_the_oauth_row_has_scopes_and_the_room_is_given_the_access_token_and_no_client():
    listed = checked.load()["google-workspace"]
    (server,) = listed.entry.block.servers
    (row,) = server.secrets
    assert (row.name, row.kind, row.service) == ("google", SecretKind.OAUTH, "google") and row.scopes, "an empty scope list asks for nothing"
    account = "owner@example.test"
    grant = json.dumps({"access_token": "ya29.synthetic", "scopes": list(row.scopes), "account": account,
                        "expiry": "2031-01-02T03:04:05Z"})
    launch = next(item for item in listed.entry.launch if item.server == server.name)
    delivery = layout.render([row.place()], {"google": grant}, dict(launch.env))
    (file,) = delivery.files
    held = json.loads(file.content)
    assert file.path == "/tmp/creds/" + account + ".json" and delivery.exports == ()
    assert held["token"] == "ya29.synthetic" and held["scopes"] == list(row.scopes) and held["expiry"] == "2031-01-02T03:04:05Z"
    assert held["refresh_token"] is None and "token_uri" not in held, "a refresh would go to a host the room cannot reach"
    assert (held["client_id"], held["client_secret"]) == (layout.NOT_A_CLIENT, layout.NOT_A_CLIENT)
    assert dict(delivery.env) == {"USER_GOOGLE_EMAIL": account}
    assert delivery.account == account, "the broker writes the account back as the placeholder before it holds the list to the pin"


@attack("rt-43")
def test_the_launch_sets_no_oauth_client_and_keeps_the_servers_writes_on_the_roomss_tmpfs():
    listed = checked.load()["google-workspace"]
    (launch,) = listed.entry.launch
    assert dict(launch.env) == {"USER_GOOGLE_EMAIL": "{{account}}", "WORKSPACE_MCP_CREDENTIALS_DIR": "/tmp/creds", "WORKSPACE_MCP_DISABLED_TOOLS": "start_google_auth"}
    assert not [name for name, _ in launch.env if "CLIENT" in name or "SECRET" in name]
    assert (launch.command, launch.args[:2]) == ("python", ("-m", "main")), "the closure is on PYTHONPATH; no script of ours is run"
    assert launch.args[2:] == ("--single-user", "--permissions", "gmail:readonly+drafts+send", "calendar:readonly", "--transport", "stdio")


def test_the_room_the_stored_spec_makes_has_the_two_hosts_the_secret_and_the_launch_and_no_folder():
    listed = checked.load()["google-workspace"]
    spec, shown = entryspec.propose(listed.entry, listed.source_digest, tools_of("workspace-mcp-2.2.1"), CLOSURE, listed.entry.tier, origin.of(f"checked:{listed.entry.name}"))
    settings = Settings.from_dict({"tools": {name: effect.default.value for name, effect in ((e.name, e) for e in shown)}, "tier_override": None,
                                   "runtime": None, "files": []})
    room = roomspec.stored_room(spec, tools_of("workspace-mcp-2.2.1"), settings).spec
    assert room.hosts == ("gmail.googleapis.com", "www.googleapis.com") and room.secret_names == ("google",)
    assert room.command[:3] == ("python", "-m", "main") and room.mounts == ()
    assert dict(room.env) == {"USER_GOOGLE_EMAIL": "{{account}}", "WORKSPACE_MCP_CREDENTIALS_DIR": "/tmp/creds", "WORKSPACE_MCP_DISABLED_TOOLS": "start_google_auth"}
    install = roomspec.install_room(listed.entry, listed.source_digest).spec
    assert (install.hosts, install.secret_names) == ((), ()) and install.command == room.command


@pytest.mark.parametrize("name", ["filesystem", "google-workspace", "github"])
def test_no_tool_the_entry_names_is_missing_from_the_list_its_server_sends(name):
    """`propose` refuses a rule for a tool the server did not advertise; this names the cause for the person who bumps a pin."""
    listed = checked.load()[name]
    (server,) = listed.entry.block.servers
    advertised = {t["name"] for t in tools_of({"filesystem": "mcp-filesystem-1.0.2", "google-workspace": "workspace-mcp-2.2.1",
                                               "github": GITHUB_LIST}[name])}
    assert {rule.name for rule in server.tools} <= advertised


def test_every_shipped_tool_is_grouped_by_its_direction_and_a_name_raises_only_one_held_off():
    """A plugin's page groups its tools as reads, changes, sends and commands (`effects.does`)."""
    sealed = {Direction.READ: READ, Direction.WRITE: CHANGE, Direction.SEND: SEND}
    raised = {(name, tool): does(tool, effect.direction) for name, vector in VECTORS.items() for tool, effect in proposed(name, vector)[1].items()
              if does(tool, effect.direction) != sealed[effect.direction]}
    assert raised == {("browser", "browser_console_messages"): SEND}, "its name reads as a send; the list holds it Off for good, so only its group is wrong"
    assert does("run_command", Direction.WRITE) == RUN and does("delete_file", Direction.WRITE) == CHANGE, "the verb rule itself still raises a command"


def test_github_is_the_publishers_image_pinned_at_one_digest_with_its_one_host_a_typed_token_and_no_folder_or_memory():
    listed = checked.load()["github"]
    (server,) = listed.entry.block.servers
    assert (server.image.kind, server.image.ref, server.image.digest) == (ImageKind.OCI, "ghcr.io/github/github-mcp-server", GITHUB_DIGEST)
    assert listed.entry.digest == GITHUB_DIGEST and not listed.entry.version, "an image is checked at its digest"
    assert server.hosts == ("api.github.com",), "its tools call the REST and GraphQL API there; raw.githubusercontent.com serves only its repo:// resources"
    assert (server.services, server.capabilities.to_dict()) == ((), {"memory": "none", "files": []})
    assert (listed.entry.tier, listed.entry.upstream.repository) == (Tier.MEDIUM, "github/github-mcp-server")
    (row,) = server.secrets
    assert (row.name, row.kind, row.var, row.path, row.template) == ("github-token", SecretKind.TOKEN, "GITHUB_PERSONAL_ACCESS_TOKEN", "", "")


@attack("rt-43")
def test_the_token_is_one_0400_file_the_gate_exports_as_the_servers_variable_and_is_in_no_environment():
    """The row has a `var` and no `path`: the file is `/run/secrets/<name>`, holding the token as typed."""
    listed = checked.load()["github"]
    (server,) = listed.entry.block.servers
    (launch,) = listed.entry.launch
    typed = "github_pat_" + "11AB" * 8
    delivery = layout.render([server.secrets[0].place()], {"github-token": typed}, dict(launch.env))
    (file,) = delivery.files
    assert (file.path, file.content) == ("/run/secrets/github-token", typed)
    assert delivery.exports == (("GITHUB_PERSONAL_ACCESS_TOKEN", "/run/secrets/github-token"),) and delivery.env == ()
    assert dict(launch.env) == {}, "the token is not in the room's environment, and nothing else of it is set"


def test_the_launch_is_the_servers_argument_alone_because_the_gate_puts_it_after_the_images_entrypoint():
    """The image's Entrypoint is the server and its Cmd is `stdio`."""
    listed = checked.load()["github"]
    (launch,) = listed.entry.launch
    assert (launch.command, launch.args, dict(launch.env)) == ("stdio", (), {})
    install = roomspec.install_room(listed.entry, listed.source_digest).spec
    assert (install.command, install.hosts, install.secret_names, install.mounts) == (("stdio",), (), (), ())
    config = {"Entrypoint": ["/server/github-mcp-server"], "Cmd": ["stdio"]}
    assert gate.command(config, install.command) == ["/server/github-mcp-server", "stdio"]


def test_the_room_the_stored_spec_makes_has_the_one_host_the_one_secret_and_the_launch_and_no_folder():
    listed = checked.load()["github"]
    spec, shown = entryspec.propose(listed.entry, listed.source_digest, tools_of(GITHUB_LIST), CLOSURE, listed.entry.tier, origin.of(f"checked:{listed.entry.name}"))
    settings = Settings.from_dict({"tools": {effect.name: effect.default.value for effect in shown}, "tier_override": None, "runtime": None, "files": []})
    room = roomspec.stored_room(spec, tools_of(GITHUB_LIST), settings).spec
    assert (room.hosts, room.secret_names, room.command, room.mounts) == (("api.github.com",), ("github-token",), ("stdio",), ())


def test_every_tool_the_server_lists_carries_the_hint_its_default_is_read_from():
    """Defaults here are the server's word: a read-only hint starts at Allow and everything else at Ask."""
    tools = tools_of(GITHUB_LIST)
    assert all(isinstance(tool.get("annotations", {}).get("readOnlyHint"), bool) for tool in tools)


@attack("rt-41")
def test_its_reads_start_at_allow_its_writes_at_ask_and_none_at_off():
    spec, shown = proposed("github", GITHUB_LIST)
    labelled = {tool["name"]: tool["annotations"] for tool in tools_of(GITHUB_LIST)}
    reads = {name for name, hints in labelled.items() if hints["readOnlyHint"]}
    assert len(shown) == len(labelled) == 46 and reads >= {"get_me", "get_file_contents", "issue_read", "pull_request_read", "search_code"}
    assert starts(shown, Posture.ALLOW) == reads and starts(shown, Posture.ASK) == set(shown) - reads and not starts(shown, Posture.OFF)
    assert {shown[name].source for name in reads} == {"server: read-only"}
    assert {name for name, effect in shown.items() if effect.direction is Direction.SEND} == set(GITHUB_SENDS)
    assert {shown[name].source for name in GITHUB_SENDS} == {"checked list: send"}
    assert labelled["delete_file"]["destructiveHint"] is True, "the server calls it destructive; the list calls it a send, and it still starts at Ask"
    assert (shown["delete_file"].direction, shown["delete_file"].default, shown["delete_file"].source) == (Direction.SEND, Posture.ASK, "checked list: send")
    assert (shown["create_branch"].direction, shown["create_branch"].default, shown["create_branch"].source) == (Direction.WRITE, Posture.ASK, "server: unlabelled")
    assert dict(spec.directions) == {name: effect.direction for name, effect in shown.items()}


@attack("rt-41")
def test_a_call_names_where_it_goes_so_the_card_leads_with_the_repository_or_the_new_repositorys_name_and_visibility():
    """`card_requires` is asked of every Ask call, and a call without one is refused before a card."""
    spec, _ = proposed("github", GITHUB_LIST)
    wanted = {name: ("owner", "repo") for name in (*GITHUB_SENDS, *GITHUB_REPO_WRITES) if name != "create_repository"}
    assert dict(spec.card_requires) == {**wanted, "create_repository": ("name", "private")}
    by_name = {tool["name"]: tool["inputSchema"] for tool in tools_of(GITHUB_LIST)}
    for name, asked in dict(spec.card_requires).items():
        assert set(asked) <= set(by_name[name]["properties"]), name
        if name != "create_repository":
            assert set(asked) <= set(by_name[name]["required"]), f"{name}: a name the tool does not require would refuse a call that is whole"
    assert "organization" in by_name["create_repository"]["properties"] and "organization" not in by_name["create_repository"]["required"]
    assert by_name["create_repository"]["required"] == ["name"] and "private" not in by_name["create_repository"]["required"]


GOLDEN = Path(__file__).resolve().parents[2] / "gateway" / "internal" / "policy" / "testdata" / "shipped"


def test_the_store_the_sentinel_loads_for_the_shipped_entries_is_what_the_consoles_writer_writes(tmp_path):
    write(tmp_path)
    for name in VECTORS:
        for file in ("spec", "tools", "settings"):
            written, golden = tmp_path / name / f"{file}.json", GOLDEN / name / f"{file}.json"
            assert written.read_bytes() == golden.read_bytes(), (
                f"{golden} is not what PolicyStore.install writes for the shipped {name} (tests/plugins/shipped_store.py): write it again "
                f"with `uv run python -m tests.plugins.shipped_store gateway/internal/policy/testdata/shipped`, and commit the result")

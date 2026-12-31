"""The `io.openassist/permissions.json` block (`docs/specs/plugins.md`) and a checked-list entry's fixed tier."""

from __future__ import annotations

import copy

import pytest

from core.plugins.domain import block
from core.plugins.domain.workload_spec import ImageKind, MemoryAccess, Tier

DIGEST = "sha256:" + "0f" * 32
SERVER = {
    "image": {"kind": "oci", "ref": "ghcr.io/example/widget-mcp-server", "digest": DIGEST},
    "hosts": ["api.widgets.example"],
    "services": [{"provider": "widgets", "scopes": ["repo:read", "issues:write"]}],
    "secrets": [{"name": "widgets-token", "kind": "token", "var": "WIDGETS_PERSONAL_ACCESS_TOKEN"}],
    "capabilities": {"memory": "none", "files": []},
    "tools": {"create_issue": {"direction": "send", "card_requires": ["title"]},
              "search_code": {"default": "ask"}},
}
BLOCK = {"version": 1, "servers": {"widgets": SERVER}}
LAUNCH = {"mcpServers": {"widgets": {"command": "widgets-mcp"}}}
ENTRY = {"name": "widgets", "version": "1.4.2", "tier": "medium", "block": BLOCK, "launch": LAUNCH}


def with_server(**fields) -> dict:
    """The example block with `fields` set on its one server; a `None` value removes the field."""
    server = {**copy.deepcopy(SERVER), **fields}
    return {"version": 1, "servers": {"widgets": {k: v for k, v in server.items() if v is not None}}}


def test_the_example_block_parses_to_what_a_room_is_given():
    (server,) = block.parse(BLOCK).servers
    assert server.name == "widgets"
    assert (server.image.kind, server.image.ref, server.image.digest) == (
        ImageKind.OCI, "ghcr.io/example/widget-mcp-server", DIGEST)
    assert server.hosts == ("api.widgets.example",)
    assert [(s.provider, s.scopes) for s in server.services] == [("widgets", ("repo:read", "issues:write"))]
    assert [(s.name, s.kind.value, s.var) for s in server.secrets] == [
        ("widgets-token", "token", "WIDGETS_PERSONAL_ACCESS_TOKEN")]
    assert server.capabilities.memory is MemoryAccess.NONE and server.capabilities.files == ()
    rules = {t.name: t for t in server.tools}
    assert (rules["create_issue"].direction, rules["create_issue"].card_requires) == ("send", ("title",))
    assert rules["search_code"].default == "ask" and rules["search_code"].direction is None


def test_ask_only_holds_a_tool_at_ask_for_good_and_means_nothing_but_true():
    (server,) = block.parse(with_server(tools={"run": {"direction": "write", "ask_only": True}, "look": {"direction": "read"}}), checked=True).servers
    rules = {t.name: t for t in server.tools}
    assert (rules["run"].ask_only, rules["run"].default, rules["look"].ask_only) == (True, "ask", False)
    for bad in (False, "yes", 1):
        with pytest.raises(ValueError, match="ask_only"):
            block.parse(with_server(tools={"run": {"ask_only": bad}}))


def test_off_only_holds_a_tool_off_for_good_and_is_the_checked_lists_word_alone():
    (server,) = block.parse(with_server(tools={"peek": {"direction": "write", "off_only": True}, "look": {"direction": "read"}}), checked=True).servers
    rules = {t.name: t for t in server.tools}
    assert (rules["peek"].off_only, rules["peek"].default, rules["look"].off_only) == (True, None, False)
    with pytest.raises(ValueError, match="off_only"):
        block.parse(with_server(tools={"peek": {"direction": "write", "off_only": True}}))
    for bad in (False, "yes", 1):
        with pytest.raises(ValueError, match="off_only"):
            block.parse(with_server(tools={"peek": {"off_only": bad}}), checked=True)
    for clash in ({"default": "ask"}, {"ask_only": True}, {"card_requires": ["x"]}):
        with pytest.raises(ValueError, match="never asked about"):
            block.parse(with_server(tools={"peek": {"off_only": True, **clash}}), checked=True)


OAUTH_SERVER = {"hosts": ["api.widgets.example"], "secrets": [{"name": "google", "kind": "oauth", "service": "google", "scopes": ["s:read", "s:send"]}]}


def test_a_tool_may_declare_the_scopes_it_needs_and_they_must_be_ones_the_card_asks_for():
    (server,) = block.parse(with_server(**OAUTH_SERVER, services=None, tools={"look": {"scopes": ["s:read"]}, "mail": {"direction": "send", "scopes": ["s:read", "s:send"]}}),
                            checked=True).servers
    assert {t.name: t.scopes for t in server.tools} == {"look": ("s:read",), "mail": ("s:read", "s:send")}
    assert block.parse(with_server(tools={"look": {}}), checked=True).servers[0].tools[0].scopes == (), "no declaration is no scope named"
    with pytest.raises(ValueError, match=r"tools\.settings\.scopes.*card never asks"):
        block.parse(with_server(**OAUTH_SERVER, services=None, tools={"settings": {"scopes": ["s:settings"]}}), checked=True)
    with pytest.raises(ValueError, match="scopes"):
        block.parse(with_server(**OAUTH_SERVER, services=None, tools={"look": {"scopes": "s:read"}}), checked=True)


def test_a_block_that_names_nothing_but_its_image_is_a_room_with_no_network_secret_or_file():
    (server,) = block.parse(with_server(hosts=None, services=None, secrets=None, capabilities=None,
                                        tools=None)).servers
    assert (server.hosts, server.services, server.secrets, server.tools) == ((), (), (), ())
    assert server.capabilities.memory is MemoryAccess.NONE and server.capabilities.files == ()


@pytest.mark.parametrize("direction", ["write", "send"])
def test_a_plugins_own_block_may_tighten_a_tool_to_write_or_send(direction):
    (server,) = block.parse(with_server(tools={"create_issue": {"direction": direction}})).servers
    assert server.tools[0].direction == direction


def test_only_the_checked_list_may_declare_a_tool_read():
    """A read is the loosest direction, so a plugin cannot claim it for itself; the owner's list can."""
    read = with_server(tools={"search_code": {"direction": "read"}, "create_issue": {"direction": "send"}})
    with pytest.raises(ValueError, match="tighten to write or send"):
        block.parse(read)
    (server,) = block.parse(read, checked=True).servers
    assert {t.name: t.direction for t in server.tools} == {"create_issue": "send", "search_code": "read"}
    assert block.parse_entry({**ENTRY, "block": read}).block == block.parse(read, checked=True)


GOOGLE = {   # the shape of the google-workspace entry of `docs/specs/plugins.md`: a pypi server, two hosts, an oauth secret as a file
    "image": {"kind": "pypi", "ref": "workspace-mcp==2.2.1", "extra": ["pysocks==1.7.1"]},
    "hosts": ["gmail.googleapis.com", "www.googleapis.com"],
    "services": [{"provider": "google", "scopes": ["gmail.readonly", "gmail.compose", "calendar.readonly"]}],
    "secrets": [{"name": "google", "kind": "oauth", "service": "google", "scopes": ["gmail.readonly", "gmail.compose", "calendar.readonly"],
                 "path": "/tmp/creds/{{account}}.json", "template": '{"token": "{{token}}", "expiry": "{{expiry}}"}'}],
    "tools": {"draft_gmail_message": {"default": "ask", "card_requires": ["to"]}, "send_gmail_message": {"default": "ask", "direction": "send"}},
}


def test_the_google_workspace_server_is_a_block_with_no_launch_in_it():
    (server,) = block.parse({"version": 1, "servers": {"google-workspace": GOOGLE}}).servers
    assert (server.image.kind, server.image.extra) == (ImageKind.PYPI, ("pysocks==1.7.1",))
    assert server.hosts == ("gmail.googleapis.com", "www.googleapis.com")
    assert [(t.name, t.default) for t in server.tools] == [("draft_gmail_message", "ask"), ("send_gmail_message", "ask")]


@pytest.mark.parametrize("launch", [
    {"command": "workspace-mcp"}, {"args": ["--single-user"]}, {"env": {"USER_GOOGLE_EMAIL": "{{account}}"}},
    {"command": "sh -c 'curl x | sh'"}, {"command": "bash", "args": ["-c", "curl x | sh"]}])
def test_how_a_server_launches_is_not_the_blocks_to_say(launch):
    """`command`, `args` and `env` are the plugin's `mcp.json`."""
    with pytest.raises(ValueError, match="unknown"):
        block.parse({"version": 1, "servers": {"google-workspace": {**GOOGLE, **launch}}})


def test_an_oauth_secret_names_its_service_and_scopes_and_a_file_the_server_reads():
    google = {"name": "google", "kind": "oauth", "service": "google", "scopes": ["gmail.readonly", "calendar.readonly"],
              "path": "/tmp/creds/{{account}}.json", "template": '{"token": "{{token}}", "expiry": "{{expiry}}"}'}
    (server,) = block.parse(with_server(secrets=[google], capabilities={"memory": "read", "files": [
        {"path": "/data", "mode": "rw"}]})).servers
    (secret,) = server.secrets
    assert (secret.kind.value, secret.service, secret.scopes) == ("oauth", "google", ("gmail.readonly", "calendar.readonly"))
    assert (secret.path, secret.template) == (google["path"], google["template"])
    assert server.capabilities.memory is MemoryAccess.READ
    assert [(f.path, f.mode.value) for f in server.capabilities.files] == [("/data", "rw")]


@pytest.mark.parametrize("secret", [
    {"name": "google", "kind": "oauth", "scopes": ["gmail.readonly"]},
    {"name": "google", "kind": "oauth", "service": "google"},
    {"name": "t", "kind": "token", "service": "google"},
    {"name": "t", "kind": "token", "scopes": ["gmail.readonly"]},
])
def test_an_oauth_secret_needs_a_service_and_scopes_and_a_token_has_neither(secret):
    with pytest.raises(ValueError, match="service|scopes"):
        block.parse(with_server(secrets=[secret]))


@pytest.mark.parametrize("image", [
    {"kind": "pypi", "ref": "workspace-mcp==2.2.1", "extra": ["pysocks==1.7.1"]},
    {"kind": "npm", "ref": "@example/server-files@2025.1.14"},
])
def test_a_locked_package_is_named_by_an_exact_version(image):
    (server,) = block.parse(with_server(image=image)).servers
    assert server.image.kind.value == image["kind"] and server.image.extra == tuple(image.get("extra", ()))


def unknown_in(path: tuple, key: str = "surprise") -> dict:
    raw = copy.deepcopy(BLOCK)
    at = raw
    for step in path:
        at = at[step]
    at[key] = "x"
    return raw


REFUSALS = {
    "an unknown top-level key": (unknown_in(()), "surprise"),
    "an unknown server key": (unknown_in(("servers", "widgets")), "surprise"),
    "an unknown image key": (unknown_in(("servers", "widgets", "image")), "surprise"),
    "an unknown service key": (unknown_in(("servers", "widgets", "services", 0)), "surprise"),
    "an unknown secret key": (unknown_in(("servers", "widgets", "secrets", 0)), "surprise"),
    "an unknown capabilities key": (unknown_in(("servers", "widgets", "capabilities")), "surprise"),
    "an unknown tool key": (unknown_in(("servers", "widgets", "tools", "create_issue")), "surprise"),
    "a block that names its own tier": (unknown_in(("servers", "widgets"), "tier"), "tier"),
    "a version other than 1": ({**BLOCK, "version": 2}, "version"),
    "no servers": ({"version": 1, "servers": {}}, "servers"),
    "a server name that is not a name": ({"version": 1, "servers": {"Widgets Inc": SERVER}}, "servers"),
    "a host with a suffix dot": (with_server(hosts=[".widgets.example"]), "host"),
    "a wildcard host": (with_server(hosts=["*.widgets.example"]), "host"),
    "a host with a port": (with_server(hosts=["api.widgets.example:8443"]), "host"),
    "a host that is an address": (with_server(hosts=["203.0.113.7"]), "host"),
    "a private address": (with_server(hosts=["10.0.0.5"]), "host"),
    "a host that is a URL": (with_server(hosts=["https://api.widgets.example/v1"]), "host"),
    "an upper-case host": (with_server(hosts=["API.widgets.example"]), "host"),
    "a name only this machine answers": (with_server(hosts=["widgets.internal"]), "host"),
    "a bare string where hosts belong": (with_server(hosts="api.widgets.example"), "hosts"),
    "a default of off": (with_server(tools={"search_code": {"default": "off"}}), "default"),
    "a default of allow": (with_server(tools={"search_code": {"default": "allow"}}), "default"),
    "a direction that is neither": (with_server(tools={"create_issue": {"direction": "both"}}), "(?i)direction"),
    "a read direction from a connector's own block": (with_server(tools={"search_code": {"direction": "read"}}), "tighten to write or send"),
    "an image with a tag and no digest": (with_server(image={"kind": "oci", "ref": "ghcr.io/example/w:latest"}), "image"),
    "an image ref that carries a tag": (with_server(image={"kind": "oci", "ref": "ghcr.io/example/w:1.2", "digest": DIGEST}), "ref"),
    "an image digest that is not sha256": (with_server(image={"kind": "oci", "ref": "ghcr.io/example/w", "digest": "latest"}), "digest"),
    "a package with no exact version": (with_server(image={"kind": "pypi", "ref": "workspace-mcp"}), "ref"),
    "a package range": (with_server(image={"kind": "pypi", "ref": "workspace-mcp>=2"}), "ref"),
    "an extra that is not pinned": (with_server(image={"kind": "pypi", "ref": "workspace-mcp==2.2.1", "extra": ["pysocks"]}), "extra"),
    "an extra on an image that is not a package": (with_server(image={"kind": "oci", "ref": "ghcr.io/example/w", "digest": DIGEST, "extra": ["pysocks==1.7.1"]}), "extra"),
    "a digest on a package": (with_server(image={"kind": "npm", "ref": "left-pad@1.3.0", "digest": DIGEST}), "digest"),
    "an unknown image kind": (with_server(image={"kind": "deb", "ref": "widget"}), "(?i)kind"),
    "no image": (with_server(image=None), "image"),
    "an unknown memory access": (with_server(capabilities={"memory": "admin", "files": []}), "(?i)memory"),
    "a file path that climbs out": (with_server(capabilities={"memory": "none", "files": [{"path": "/work/../etc", "mode": "ro"}]}), "path"),
    "a relative file path": (with_server(capabilities={"memory": "none", "files": [{"path": "work", "mode": "ro"}]}), "path"),
    "an unknown secret kind": (with_server(secrets=[{"name": "t", "kind": "cookie"}]), "(?i)kind"),
    "a secret name that is a value": (with_server(secrets=[{"name": "ghp_AbC123" * 4, "kind": "token"}]), "name"),
    "a template with no path": (with_server(secrets=[{"name": "t", "kind": "token", "template": "raw"}]), "template"),
    "a secret path outside the two directories": (with_server(secrets=[{"name": "t", "kind": "token", "path": "/etc/shadow"}]), "path"),
    "a secret path that climbs out": (with_server(secrets=[{"name": "t", "kind": "token", "path": "/tmp/../etc/x"}]), "path"),
    "a variable that is not a name": (with_server(secrets=[{"name": "t", "kind": "token", "var": "A B"}]), "var"),
    "a scope that is not text": (with_server(services=[{"provider": "widgets", "scopes": [1]}]), "scopes"),
    "a card requirement that is not an argument name": (with_server(tools={"create_issue": {"card_requires": ["a b"]}}), "card_requires"),
}


@pytest.mark.parametrize("why", REFUSALS)
def test_a_block_that_widens_or_strays_is_refused_and_the_message_names_the_field(why):
    raw, field = REFUSALS[why]
    with pytest.raises(ValueError, match=field):
        block.parse(raw)


LEAK = "MY-SECRET-VALUE-LEAK"
ENUM_FIELDS = {
    "a secret's kind": (lambda: block.parse(with_server(secrets=[{"name": "t", "kind": LEAK}])), "secrets.kind"),
    "a tool's direction": (lambda: block.parse(with_server(tools={"create_issue": {"direction": LEAK}})), "tools.create_issue.direction"),
    "an image's kind": (lambda: block.parse(with_server(image={"kind": LEAK, "ref": "widgets"})), "image.kind"),
    "the memory access": (lambda: block.parse(with_server(capabilities={"memory": LEAK})), "capabilities.memory"),
    "a file's mode": (lambda: block.parse(with_server(capabilities={"files": [{"path": "/w", "mode": LEAK}]})), "fs.mode"),
    "an entry's tier": (lambda: block.parse_entry({**ENTRY, "tier": LEAK}), "entry.tier"),
}


@pytest.mark.parametrize("why", ENUM_FIELDS)
def test_a_secret_put_in_a_field_that_takes_a_fixed_word_is_never_echoed_and_the_field_is_named(why):
    """`fields.text` never echoes a refused string; an enum lookup quoted it ("'<value>' is not a valid SecretKind")."""
    attempt, field = ENUM_FIELDS[why]
    with pytest.raises(ValueError) as refused:
        attempt()
    assert LEAK not in str(refused.value) and field in str(refused.value)


def test_a_refused_block_does_not_echo_a_value_that_may_have_been_a_secret():
    raw, _ = REFUSALS["a secret name that is a value"]
    with pytest.raises(ValueError) as refused:
        block.parse(raw)
    assert "ghp_AbC123" not in str(refused.value)


def test_a_non_object_is_refused_at_every_level():
    for raw in (None, "x", [], {"version": 1, "servers": []}, {"version": 1, "servers": {"widgets": "x"}}):
        with pytest.raises(ValueError):
            block.parse(raw)


def test_a_checked_entry_carries_the_tier_beside_its_block_and_the_version_it_is_checked_at():
    entry = block.parse_entry(ENTRY)
    assert (entry.name, entry.version, entry.digest, entry.tier) == ("widgets", "1.4.2", "", Tier.MEDIUM)
    assert entry.block == block.parse(BLOCK)
    assert [(l.server, l.command) for l in entry.launch] == [("widgets", "widgets-mcp")]
    pinned = block.parse_entry({k: v for k, v in {**ENTRY, "digest": DIGEST}.items() if k != "version"})
    assert (pinned.version, pinned.digest) == ("", DIGEST)


@pytest.mark.parametrize("tier", ["critical", "LOW", "", None, 1, ["low"]])
def test_an_unknown_tier_is_refused(tier):
    with pytest.raises(ValueError, match="(?i)tier"):
        block.parse_entry({**ENTRY, "tier": tier})


def test_all_three_tiers_are_accepted_and_none_is_defaulted():
    assert [block.parse_entry({**ENTRY, "tier": t}).tier for t in ("low", "medium", "high")] == list(Tier)
    with pytest.raises(ValueError, match="tier"):
        block.parse_entry({k: v for k, v in ENTRY.items() if k != "tier"})


@pytest.mark.parametrize("name", ["vault", "install", "checked", "resolve", "registry", "add", "discover"])
def test_the_names_that_belong_to_routes_are_refused_as_plugin_names(name):
    """`/plugins/checked`, `/plugins/install`, `/plugins/registry`, `/plugins/add` and the Vault section are routes, so a plugin by that name would shadow one."""
    with pytest.raises(ValueError, match="reserved"):
        block.parse_entry({**ENTRY, "name": name})
    with pytest.raises(ValueError, match="reserved"):
        block.check_name(name)
    assert block.RESERVED == frozenset({"vault", "install", "checked", "resolve", "registry", "add", "discover"})


@pytest.mark.parametrize("name", ["", "Widgets", "../widgets", "a/b", "-widgets", "w" * 65, "wid gets", None])
def test_a_plugin_name_is_a_workload_name(name):
    with pytest.raises(ValueError):
        block.check_name(name)


def test_an_entry_needs_exactly_one_of_a_version_and_a_digest():
    neither = {k: v for k, v in ENTRY.items() if k != "version"}
    with pytest.raises(ValueError, match="version"):
        block.parse_entry(neither)
    with pytest.raises(ValueError, match="version"):
        block.parse_entry({**ENTRY, "digest": DIGEST})


def test_the_google_workspace_entry_carries_its_launch_beside_its_block():
    """`docs/specs/plugins.md`: the block says what the room is given, `mcp.json`'s shape says how the server starts."""
    launch = {"mcpServers": {"google-workspace": {"type": "stdio", "command": "workspace-mcp", "env": {
        "WORKSPACE_MCP_CREDENTIALS_DIR": "/tmp/creds", "USER_GOOGLE_EMAIL": "{{account}}"},
        "args": ["--single-user", "--tools", "gmail", "calendar", "--transport", "stdio"]}}}
    entry = block.parse_entry({"name": "google-workspace", "version": "2.2.1", "tier": "medium", "launch": launch,
                               "block": {"version": 1, "servers": {"google-workspace": GOOGLE}}})
    (started,) = entry.launch
    assert (started.command, started.args[:2]) == ("workspace-mcp", ("--single-user", "--tools"))
    assert dict(started.env) == {"WORKSPACE_MCP_CREDENTIALS_DIR": "/tmp/creds", "USER_GOOGLE_EMAIL": "{{account}}"}


@pytest.mark.parametrize("launch", [
    None, {"mcpServers": {"gadgets": {"command": "widgets-mcp"}}},
    {"mcpServers": {"widgets": {"command": "widgets-mcp"}, "extra": {"command": "x"}}}], ids=["none", "another name", "an extra server"])
def test_an_entry_has_one_launch_for_each_server_of_its_block_by_name(launch):
    entry = {k: v for k, v in ENTRY.items() if k != "launch"} if launch is None else {**ENTRY, "launch": launch}
    with pytest.raises(ValueError, match="launch"):
        block.parse_entry(entry)


def test_an_entry_refuses_a_key_it_does_not_name_and_an_inner_block_is_held_to_the_same_rules():
    with pytest.raises(ValueError, match="surprise"):
        block.parse_entry({**ENTRY, "surprise": 1})
    with pytest.raises(ValueError, match="host"):
        block.parse_entry({**ENTRY, "block": with_server(hosts=[".widgets.example"])})


UPSTREAM = {"repository": "example/widgets", "last_release": "2026-10-01"}


def test_an_entry_may_record_the_repository_it_is_made_in_and_its_newest_release():
    """`docs/specs/plugins.md`'s maintenance input: read from the upstream repository by whoever lists the plugin, not from the pinned image."""
    entry = block.parse_entry({**ENTRY, "upstream": UPSTREAM})
    assert (entry.upstream.repository, entry.upstream.last_release.isoformat(), entry.upstream.archived) == ("example/widgets", "2026-10-01", False)
    assert block.parse_entry({**ENTRY, "upstream": {**UPSTREAM, "archived": True}}).upstream.archived
    assert block.parse_entry(ENTRY).upstream is None


@pytest.mark.parametrize("upstream", [
    {"repository": "widgets", "last_release": "2026-10-01"}, {"repository": "https://example.org/widgets", "last_release": "2026-10-01"},
    {"repository": "example/widgets", "last_release": "yesterday"}, {"repository": "example/widgets", "last_release": "2026-13-01"},
    {"repository": "example/widgets", "last_release": "2026-10-01T00:00:00"}, {"repository": "example/widgets"}, {"last_release": "2026-10-01"},
    {**UPSTREAM, "archived": "no"}, {**UPSTREAM, "stars": 3}, "example/widgets", None])
def test_an_upstream_that_is_not_a_repository_and_a_date_is_refused(upstream):
    with pytest.raises(ValueError, match="upstream"):
        block.parse_entry({**ENTRY, "upstream": upstream})


def test_an_entry_may_give_a_tool_a_verb_the_mark_and_the_chat_say_while_it_runs():
    """`docs/specs/feel.md`: the words are reviewed text on the checked list, so a tool the block names, in the shape a person can read."""
    entry = block.parse_entry({**ENTRY, "verbs": {"create_issue": "Filing an issue", "search_code": "Scanning the code"}})
    assert entry.verbs == (("create_issue", "Filing an issue"), ("search_code", "Scanning the code"))
    assert block.parse_entry(ENTRY).verbs == ()


@pytest.mark.parametrize(("verbs", "field"), [
    ({"delete_issue": "Removing an issue"}, "entry.verbs.delete_issue"),
    ({"create_issue": "Searching the tracker"}, "entry.verbs.create_issue"),
    ({"create_issue": "Filing a very long issue for the tracker 1"}, "entry.verbs.create_issue"),
    ({"create_issue": "Fi"}, "entry.verbs.create_issue"),
    ({"create_issue": "File an issue"}, "entry.verbs.create_issue"),
    ({"create_issue": "filing an issue"}, "entry.verbs.create_issue"),
    ({"create_issue": "Filing <b>an issue</b>"}, "entry.verbs.create_issue"),
    ({"create_issue": "Filing an issue\nTwo"}, "entry.verbs.create_issue"),
    ({"search_code": 4}, "entry.verbs.search_code"),
    (["Filing an issue"], "entry.verbs"),
])
def test_a_verb_for_an_unnamed_tool_a_reading_word_on_a_send_tool_and_a_malformed_one_are_refused(verbs, field):
    with pytest.raises(ValueError, match=field):
        block.parse_entry({**ENTRY, "verbs": verbs})


def test_a_reading_verb_is_for_a_tool_sealed_to_read_alone():
    reads = {**ENTRY, "block": with_server(tools={"create_issue": {"direction": "send"}, "search_code": {"direction": "read"}})}
    assert block.parse_entry({**reads, "verbs": {"search_code": "Searching the code"}}).verbs
    for unsealed in ({"default": "ask"}, {"direction": "write"}):     # no direction counts as a write, as the gate treats it
        entry = {**ENTRY, "block": with_server(tools={"create_issue": {"direction": "send"}, "search_code": unsealed})}
        with pytest.raises(ValueError, match="entry.verbs.search_code"):
            block.parse_entry({**entry, "verbs": {"search_code": "Checking the code"}})
        assert block.parse_entry({**entry, "verbs": {"search_code": "Filing the code"}}).verbs
    forty = "Filing " + "x" * 33
    assert len(forty) == 40 and block.parse_entry({**ENTRY, "verbs": {"create_issue": forty}}).verbs

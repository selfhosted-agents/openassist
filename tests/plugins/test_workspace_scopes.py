"""The scopes each Google Workspace tool needs are workspace-mcp's own, adopted from its source and not typed."""

from __future__ import annotations

import functools
import importlib.util
import json
import os
import textwrap
from pathlib import Path

import pytest

from core.plugins.adapters import checked
from core.plugins.domain.secret import SecretKind
from tests.plugins.shipped_store import tools_of

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
VECTOR = json.loads((HERE / "tool_lists" / "workspace-mcp-2.2.1-scopes.json").read_text(encoding="utf-8"))
UPSTREAM = {tool: scopes for service in VECTOR["tools"].values() for tool, scopes in service.items()}


@functools.cache
def reader():
    spec = importlib.util.spec_from_file_location("plugin_scopes_under_test", REPO / "tools" / "plugin_scopes.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def entry():
    listed = checked.load()["google-workspace"].entry
    (server,) = listed.block.servers
    (launch,) = listed.launch
    (row,) = [secret for secret in server.secrets if secret.kind is SecretKind.OAUTH]
    return server, launch, row


def served_under(launch) -> list[str]:
    """What upstream's own rule leaves registered for the launch's `--permissions` (a tool stays when every scope it needs is in the levels' scopes) and `WORKSPACE_MCP_DISABLED_TOOLS`."""
    given = launch.args[launch.args.index("--permissions") + 1:]
    tokens = [word for word in given[:given.index("--transport")]]
    allowed: set[str] = set()
    for token in tokens:
        service, joined = token.split(":", 1)
        by_level = dict(VECTOR["levels"][service])
        allowed |= {scope for level in joined.split("+") for scope in by_level[level]}
    off = set(dict(launch.env)["WORKSPACE_MCP_DISABLED_TOOLS"].split(","))
    return [tool for tool, scopes in UPSTREAM.items() if set(scopes) <= allowed and tool not in off]


def test_the_vector_is_read_from_the_pinned_wheel():
    assert "d25bd06e78b363794d72a950050676fe639d31f3f3fc49f14b721aea6e511389" in VECTOR["from"] and "2.2.1" in VECTOR["from"]


def test_every_tool_the_entry_declares_names_the_scopes_upstream_gives_it_and_only_those():
    server, _, _ = entry()
    declared = {rule.name: rule.scopes for rule in server.tools}
    assert declared and all(scopes == tuple(UPSTREAM[tool]) for tool, scopes in declared.items() if scopes), "a tool's scopes are workspace-mcp's own, in its order"
    assert all(scopes for scopes in declared.values()), "a tool of this connector that names no scope would be offered whatever the grant holds"


def test_the_launch_registers_the_tools_the_card_can_serve_and_the_recorded_list_is_exactly_them():
    server, launch, row = entry()
    registered = served_under(launch)
    assert sorted(registered) == sorted(tool["name"] for tool in tools_of("workspace-mcp-2.2.1")), "the recorded tool list is what upstream's rule registers for this launch"
    assert {rule.name for rule in server.tools} == set(registered), "a tool the launch registers is a tool the entry gives its scopes, and the reverse"
    assert all(set(UPSTREAM[tool]) <= set(row.scopes) for tool in registered)


def test_the_permissions_the_launch_names_grant_exactly_the_scopes_the_card_asks_for():
    _, launch, row = entry()
    given = launch.args[launch.args.index("--permissions") + 1:launch.args.index("--transport")]
    scopes: set[str] = set()
    for token in given:
        service, joined = token.split(":", 1)
        by_level = dict(VECTOR["levels"][service])
        scopes |= {scope for level in joined.split("+") for scope in by_level[level]}
    assert scopes == set(row.scopes), "a level is more or less than the card shows"
    assert "--tools" not in launch.args, "upstream refuses --permissions with --tools"


def test_start_google_auth_and_list_gmail_filters_are_not_in_the_room():
    server, launch, row = entry()
    assert "start_google_auth" in dict(launch.env)["WORKSPACE_MCP_DISABLED_TOOLS"].split(","), "the room's own consent flow is hostd's, never the server's"
    assert "list_gmail_filters" not in {rule.name for rule in server.tools} | set(served_under(launch))
    assert set(UPSTREAM["list_gmail_filters"]) - set(row.scopes), "it needs a scope the card never asks for"


SOURCE = {
    "auth/scopes.py": '''
        READ = "https://example.test/auth/mail.read"
        SEND = "https://example.test/auth/mail.send"
        MORE = (
            "https://example.test/auth/mail.more"
        )
    ''',
    "auth/service_decorator.py": '''
        from auth.scopes import READ, SEND
        SCOPE_GROUPS = {"mail_read": READ, "mail_send": SEND}
    ''',
    "auth/permissions.py": '''
        from auth.scopes import READ, SEND
        from typing import Dict, List, Tuple
        SERVICE_PERMISSION_LEVELS: Dict[str, List[Tuple[str, List[str]]]] = {
            "mail": [("readonly", [READ]), ("send", [SEND])],
        }
    ''',
    "main.py": '''
        SERVICE_MODULES = {"mail": "mail.mail_tools"}
    ''',
    "mail/mail_tools.py": '''
        @server.tool()
        @require_google_service("mail", "mail_read")
        async def look(service): ...

        @server.tool()
        @handle_errors("send")
        @require_google_service("mail", ["mail_read", SEND])
        async def send(service): ...

        @require_google_service("mail", "mail_read")
        async def helper(service): ...
    ''',
}


def tree(tmp_path: Path, **change: str) -> Path:
    for member, text in {**SOURCE, **change}.items():
        path = tmp_path / member
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text), encoding="utf-8")
    return tmp_path


def test_the_reader_resolves_a_group_a_constant_and_a_list_and_reads_a_levels_own_scopes(tmp_path):
    found = reader().read(tree(tmp_path), ("mail",))
    assert found["tools"]["mail"] == {"look": ["https://example.test/auth/mail.read"],
                                      "send": ["https://example.test/auth/mail.read", "https://example.test/auth/mail.send"]}, "a tool is a function under server.tool()"
    assert found["levels"]["mail"] == [["readonly", ["https://example.test/auth/mail.read"]], ["send", ["https://example.test/auth/mail.send"]]]


@pytest.mark.parametrize(("change", "said"), [
    ({"mail/mail_tools.py": '@server.tool()\n@require_google_service("mail", "mail_nope_" + x)\nasync def look(service): ...\n'}, "not a string"),
    ({"mail/mail_tools.py": '@server.tool()\n@require_multiple_services([])\nasync def look(service): ...\n'}, "require_multiple_services"),
    ({"mail/mail_tools.py": '@server.tool()\n@require_google_service("mail")\nasync def look(service): ...\n'}, "without its scopes"),
    ({"auth/permissions.py": "X = 1\n"}, "SERVICE_PERMISSION_LEVELS"),
])
def test_a_shape_the_reader_has_no_rule_for_is_an_error_and_not_a_guess(tmp_path, change, said):
    with pytest.raises(reader().Unreadable, match=said):
        reader().read(tree(tmp_path, **change), ("mail",))


def test_a_decorator_called_as_an_attribute_is_read_like_a_bare_one(tmp_path):
    attribute = '@server.tool()\n@auth.require_google_service("mail", ["mail_read", SEND])\nasync def look(service): ...\n'
    found = reader().read(tree(tmp_path, **{"mail/mail_tools.py": attribute}), ("mail",))
    assert found["tools"]["mail"] == {"look": ["https://example.test/auth/mail.read", "https://example.test/auth/mail.send"]}


def test_a_tool_with_no_scope_decorator_is_an_error_unless_it_is_named_as_one_that_needs_none(tmp_path):
    """Recording it as needing nothing would be a guess, and a tool that needs nothing is offered whatever the grant holds."""
    bare = "\n".join(['@server.tool()', '@require_google_service("mail", "mail_read")', 'async def look(service): ...', '',
                      '@server.tool()', 'async def start(): ...', ''])
    source = tree(tmp_path, **{"mail/mail_tools.py": bare})
    with pytest.raises(reader().Unreadable, match=r"mail\.mail_tools\.start: a tool with no require_google_service"):
        reader().read(source, ("mail",))
    found = reader().read(source, ("mail",), frozenset({"start"}))
    assert found["tools"]["mail"] == {"look": ["https://example.test/auth/mail.read"], "start": []}
    unrelated = reader().read(source, ("mail",), frozenset({"start", "nothing_like_it"}))
    assert unrelated == found, "naming a tool the module lacks changes nothing"


def test_a_service_the_source_does_not_have_is_an_error(tmp_path):
    with pytest.raises(reader().Unreadable, match="not a service"):
        reader().read(tree(tmp_path), ("calendar",))


@pytest.mark.skipif(not os.environ.get("WORKSPACE_MCP_WHEEL"), reason="the wheel is read at lock time: WORKSPACE_MCP_WHEEL names it")
def test_the_vector_is_what_the_wheel_says_today():
    """At lock time: `WORKSPACE_MCP_WHEEL=<the pinned wheel> pytest tests/plugins/test_workspace_scopes.py`."""
    again = reader().read(Path(os.environ["WORKSPACE_MCP_WHEEL"]))
    assert again == {key: VECTOR[key] for key in ("levels", "tools")}

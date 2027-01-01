"""A tool that sends to people can only be Ask or Off (#102): the spec holds it at Ask for good, nothing sets it to Allow, and installs from before are moved."""

from __future__ import annotations

import copy
import json

import pytest

from core.plugins.adapters import policystore
from core.plugins.app import postures, sendsask
from core.plugins.domain import effects, entryspec, origin
from core.plugins.domain.block import ToolRule, parse_entry
from core.plugins.domain.canonical import intact, seal
from core.plugins.domain.settings import Posture, Settings
from core.plugins.domain.workload_spec import Direction, Tier, WorkloadSpec
from tests.plugins import widgets
from tests.plugins.test_shipped_entries import GITHUB_LIST, GITHUB_SENDS, proposed

ALLOWED, ASKED, OFF = Posture.ALLOW, Posture.ASK, Posture.OFF
PASTED = "line:npx -y @example/widgets-mcp"
#: A package's tools: one named for a send with no label, a label-only read, and a draft, which is not a send.
PACKAGE = widgets.TOOLS + [
    {"name": "send_message", "description": "Send a message", "inputSchema": {"type": "object"}},
    {"name": "list_messages", "description": "List messages", "inputSchema": {"type": "object"}, "annotations": {"readOnlyHint": True}},
    {"name": "draft_message", "description": "Keep a draft", "inputSchema": {"type": "object"}},
]


def test_the_checked_lists_send_tools_are_held_at_ask_in_the_spec_and_a_draft_is_not_one():
    spec, shown = proposed("github", GITHUB_LIST)
    assert spec.ask_only == GITHUB_SENDS and all(shown[tool].ask_only for tool in GITHUB_SENDS)
    spec, shown = proposed("google-workspace", "workspace-mcp-2.2.1")
    assert spec.ask_only == ("send_gmail_message",) and not shown["draft_gmail_message"].ask_only, "a draft is a write; drafting stays automatic"
    for name, vector in (("filesystem", "mcp-filesystem-1.0.2"), ("obsidian", "mcpvault-0.18.3-read-only"), ("documents", "markitdown-mcp-0.0.1a8")):
        assert proposed(name, vector)[0].ask_only is None, f"{name} sends to nobody"


def test_a_list_tool_that_was_held_at_ask_before_stays_in_the_set_and_a_tool_held_off_never_joins_it():
    spec, _ = proposed("browser", "playwright-mcp-0.0.85")
    assert spec.ask_only == ("browser_fill_form", "browser_type")
    assert not set(spec.ask_only) & set(spec.off_only or ())


def test_a_package_tool_named_for_a_send_is_held_at_ask_though_it_declares_no_direction():
    entry = parse_entry({**copy.deepcopy(widgets.entry_dict()), "launch": copy.deepcopy(widgets.LAUNCH_WITHOUT_ACCOUNT)})
    spec, shown = entryspec.propose(entry, "ab" * 32, PACKAGE, "cd" * 32, Tier.MEDIUM, origin.of(PASTED))
    by = {effect.name: effect for effect in shown}
    assert by["send_message"].direction is Direction.WRITE and by["send_message"].ask_only, "the name's verb says it sends"
    assert spec.ask_only == ("create_issue", "send_message")
    assert not by["draft_message"].ask_only and not by["list_messages"].ask_only and not by["get_me"].ask_only


def test_a_send_is_held_at_ask_in_the_effects_and_an_allow_over_it_is_never_written_even_when_confirmed():
    found = effects.effects([{"name": "post_comment"}, {"name": "look", "annotations": {"readOnlyHint": True}}], (ToolRule("look", direction=Direction.READ),),
                            Tier.MEDIUM, "package block")
    by = {effect.name: effect for effect in found}
    assert by["post_comment"].ask_only and not by["look"].ask_only
    written, held = effects.chosen(found, [{"name": "post_comment"}, {"name": "look"}], {"post_comment": (ALLOWED, True)})
    assert dict(written)["post_comment"] is ASKED and held == ("post_comment",)


def test_a_tool_the_list_holds_off_is_not_also_held_at_ask():
    (found,) = effects.effects([{"name": "send_message"}], (ToolRule("send_message", direction=Direction.SEND, off_only=True),), Tier.MEDIUM, "checked list")
    assert found.off_only and not found.ask_only


@pytest.mark.parametrize("name,how,expected", [
    ("create_issue", Direction.SEND, True), ("post_message", Direction.WRITE, True), ("send_gmail_message", Direction.WRITE, True),
    ("draft_gmail_message", Direction.WRITE, False), ("get_me", Direction.READ, False), ("send_anything", Direction.READ, False),
    ("update_record", Direction.WRITE, False), ("create_message", Direction.WRITE, True), ("add_comment", Direction.WRITE, True),
    ("update_post", Direction.WRITE, True), ("dm_user", Direction.WRITE, True), ("text_user", Direction.WRITE, True), ("create_sms", Direction.WRITE, True),
    ("dispatch_alert", Direction.WRITE, True), ("deliver_report", Direction.WRITE, True), ("get_sms", Direction.WRITE, False),
    ("replace_text", Direction.WRITE, False), ("create_message", Direction.READ, False)])
def test_what_sends_is_a_send_direction_or_a_name_that_says_so_and_never_a_read(name, how, expected):
    assert effects.sends(name, how) is expected


class Lines:
    """The connector's activity log, kept in a list."""

    def __init__(self) -> None:
        self.said: list[str] = []

    def record(self, plugin: str, says: str) -> None:
        self.said.append(says)

    def recent(self, plugin: str, limit: int) -> tuple:
        return ()


@pytest.fixture
def store(tmp_path):
    return policystore.files(tmp_path / "policy")


def _install(store, create_issue: str, origin: str | None = None, search_code: str = "off", renamed: str | None = None) -> None:
    """`widgets` as an install from before holds it: no `ask_only`, `create_issue` (a send) at `create_issue`; `renamed` is what `search_code` is called."""
    raw, tools = widgets.spec_dict(), copy.deepcopy(widgets.TOOLS)
    positions = {"get_me": "allow", "create_issue": create_issue, "search_code": search_code}
    if renamed:
        raw = json.loads(json.dumps(raw).replace("search_code", renamed))
        tools = json.loads(json.dumps(tools).replace("search_code", renamed))
        positions = {renamed if tool == "search_code" else tool: posture for tool, posture in positions.items()}
        raw["directions"][renamed] = "write"
    spec = WorkloadSpec.from_dict({**raw, **({"origin": origin} if origin else {})})
    store.install(seal(spec), tools, Settings.from_dict({**widgets.SETTINGS, "tools": positions}), rev=None)


def test_an_install_from_before_has_its_send_held_at_ask_in_the_spec_and_its_allow_turned_to_ask_with_one_line(store):
    _install(store, "allow")
    before = store.read("widgets")
    assert before.spec.ask_only is None and dict(before.settings.tools)["create_issue"] is ALLOWED
    said, lines = [], Lines()
    assert sendsask.migrate(store, lines, said.append) == ("widgets",)
    after = store.read("widgets")
    assert after.spec.ask_only == ("create_issue",) and intact(after.spec) and after.spec.identity.digest != before.spec.identity.digest, "re-sealed"
    assert dict(after.settings.tools) == {"get_me": ALLOWED, "create_issue": ASKED, "search_code": OFF}, "every other position kept"
    assert after.tools == before.tools and after.settings.files == before.settings.files
    assert lines.said == ["create_issue now always asks: it sends to people"] == [sendsask.line("create_issue")]
    assert len(said) == 1 and "create_issue" in said[0]
    body = json.loads((store.root / "widgets" / "settings.json").read_text())["body"]
    assert body["tools"]["create_issue"] == "ask", "what the sentinel reads"


def test_the_migration_is_a_no_op_the_second_time(store):
    _install(store, "allow")
    lines, said = Lines(), []
    assert sendsask.migrate(store, lines, said.append) == ("widgets",)
    names = ("spec.json", "tools.json", "settings.json")
    kept = {name: (store.root / "widgets" / name).read_bytes() for name in names}
    rev, spoke = store.read("widgets").rev, (list(lines.said), list(said))
    assert sendsask.migrate(store, lines, said.append) == ()
    assert {name: (store.root / "widgets" / name).read_bytes() for name in names} == kept and store.read("widgets").rev == rev
    assert (lines.said, said) == spoke, "no second line"


def test_a_send_already_at_ask_has_its_spec_fixed_with_a_line_and_its_position_kept(store):
    _install(store, "ask")
    lines = Lines()
    assert sendsask.migrate(store, lines, lambda _: None) == ("widgets",)
    held = store.read("widgets")
    assert held.spec.ask_only == ("create_issue",) and dict(held.settings.tools)["create_issue"] is ASKED and lines.said == [sendsask.line("create_issue")]


def test_a_send_that_is_off_stays_off_and_a_name_inferred_send_from_outside_the_list_is_held_too(store):
    _install(store, "off", origin=PASTED, search_code="allow", renamed="post_comment")
    lines = Lines()
    assert sendsask.migrate(store, lines, lambda _: None) == ("widgets",)
    held = store.read("widgets")
    assert held.spec.ask_only == ("create_issue", "post_comment"), "a send held Off is held too, for the day it is turned on; the other's direction is a write, its name says it sends"
    assert dict(held.settings.tools) == {"get_me": ALLOWED, "create_issue": OFF, "post_comment": ASKED}
    assert lines.said == [sendsask.line("create_issue"), sendsask.line("post_comment")] and held.spec.origin == PASTED


def test_an_allow_on_a_send_behind_a_change_word_returns_to_ask_at_the_start(store):
    _install(store, "ask", origin=PASTED, search_code="allow", renamed="add_comment")
    lines = Lines()
    with pytest.raises(postures.Refusal) as refused:
        postures.set_posture(store, dict, "widgets", "add_comment", ALLOWED, confirm=True)
    assert refused.value.code == "ask_only", "refused before the start-up step too"
    assert sendsask.migrate(store, lines, lambda _: None) == ("widgets",)
    held = store.read("widgets")
    assert "add_comment" in held.spec.ask_only and dict(held.settings.tools) == {"get_me": ALLOWED, "create_issue": ASKED, "add_comment": ASKED}
    assert sendsask.line("add_comment") in lines.said


def test_a_connector_with_no_send_is_not_touched(store):
    raw = widgets.spec_dict()
    raw["directions"] = {"get_me": "read", "create_issue": "write", "search_code": "read"}
    store.install(WorkloadSpec.from_dict(raw), widgets.TOOLS, Settings.from_dict(widgets.SETTINGS), rev=None)
    rev = store.read("widgets").rev
    assert sendsask.migrate(store, Lines(), lambda _: None) == () and store.read("widgets").rev == rev


def test_set_posture_refuses_allow_on_a_send_after_the_migration_and_still_takes_ask_and_off(store):
    _install(store, "allow")
    sendsask.migrate(store, Lines(), lambda _: None)
    for confirm in (False, True):
        with pytest.raises(postures.Refusal) as refused:
            postures.set_posture(store, dict, "widgets", "create_issue", ALLOWED, confirm=confirm)
        assert refused.value.code == "ask_only" and "sends to people" in str(refused.value)
    assert dict(store.read("widgets").settings.tools)["create_issue"] is ASKED
    assert postures.set_posture(store, dict, "widgets", "create_issue", OFF, confirm=False).posture is OFF
    assert postures.set_posture(store, dict, "widgets", "create_issue", ASKED, confirm=False).posture is ASKED
    with pytest.raises(postures.Refusal):
        postures.set_posture(store, dict, "widgets", "create_issue", ALLOWED, confirm=True)


def test_an_unreadable_store_holds_a_connector_tool_at_ask(monkeypatch):
    """When the console cannot read a connector's accepted spec, its card offers this call alone: the narrow side, not the wide one."""
    from core.plugins.adapters import policystore
    from core.security import approval_kind

    def broken():
        raise OSError("the store will not open")

    monkeypatch.setattr(policystore, "files", broken)
    assert approval_kind.held_at_ask("mcp__mail__send_message") is True
    assert approval_kind.held_at_ask("bash") is False, "a tool that is not a connector's is never held by this rule"


def test_set_posture_refuses_allow_on_an_unmoved_send_even_when_allow_is_already_its_position(store):
    """Before the start-up step moves it (or if that step failed), a send is still refused an Allow, and an Allow already on it is not answered as done."""
    _install(store, "allow")
    assert store.read("widgets").spec.ask_only in (None, ())
    with pytest.raises(postures.Refusal) as refused:
        postures.set_posture(store, dict, "widgets", "create_issue", ALLOWED, confirm=True)
    assert refused.value.code == "ask_only" and "sends to people" in str(refused.value)


def test_a_card_is_once_only_for_an_unmoved_send_and_for_a_connector_with_no_whole_install(monkeypatch, store):
    from core.security import approval_kind

    _install(store, "ask")
    monkeypatch.setattr(policystore, "files", lambda: store)
    assert approval_kind.held_at_ask("mcp__widgets__create_issue") is True, "a send with no ask_only yet is held by what it is"
    assert approval_kind.held_at_ask("mcp__widgets__get_me") is False, "a read is not held"
    assert approval_kind.held_at_ask("mcp__nobody__send_message") is True, "no whole install vouches for a wider scope"


def test_the_checked_google_drafts_tool_from_before_0_3_becomes_a_write_and_keeps_its_allow(store):
    raw, tools = widgets.spec_dict(), copy.deepcopy(widgets.TOOLS)
    raw = json.loads(json.dumps(raw).replace("search_code", "draft_gmail_message").replace('"widgets"', '"google-workspace"'))
    tools = json.loads(json.dumps(tools).replace("search_code", "draft_gmail_message"))
    raw["directions"]["draft_gmail_message"] = "send"
    spec = WorkloadSpec.from_dict({**raw, "origin": "checked:google-workspace"})
    positions = {"get_me": "allow", "create_issue": "ask", "draft_gmail_message": "allow"}
    store.install(seal(spec), tools, Settings.from_dict({**widgets.SETTINGS, "tools": positions}), rev=None)
    lines = Lines()
    assert sendsask.migrate(store, lines, lambda _: None) == ("google-workspace",)
    held = store.read("google-workspace")
    assert dict(held.spec.directions)["draft_gmail_message"] is Direction.WRITE and intact(held.spec)
    assert held.spec.ask_only == ("create_issue",)
    assert dict(held.settings.tools)["draft_gmail_message"] is ALLOWED, "an owner's Allow on drafting stays"
    assert "draft_gmail_message is a write now: drafting never sends" in lines.said
    assert sendsask.migrate(store, Lines(), lambda _: None) == (), "idempotent"


def test_a_draft_tool_of_any_other_origin_keeps_the_direction_it_was_sealed(store):
    raw, tools = widgets.spec_dict(), copy.deepcopy(widgets.TOOLS)
    raw = json.loads(json.dumps(raw).replace("search_code", "draft_gmail_message"))
    tools = json.loads(json.dumps(tools).replace("search_code", "draft_gmail_message"))
    raw["directions"]["draft_gmail_message"] = "send"
    store.install(seal(WorkloadSpec.from_dict({**raw, "origin": PASTED})), tools, Settings.from_dict({**widgets.SETTINGS, "tools": {"get_me": "allow", "create_issue": "ask", "draft_gmail_message": "ask"}}), rev=None)
    sendsask.migrate(store, Lines(), lambda _: None)
    held = store.read("widgets")
    assert dict(held.spec.directions)["draft_gmail_message"] is Direction.SEND and "draft_gmail_message" in held.spec.ask_only

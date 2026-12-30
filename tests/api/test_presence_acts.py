"""The password sheet names the act and its object."""

from __future__ import annotations

import json

import pytest

from core.plugins.ports import FolderRefused
from tests.api.test_account import (ORIGIN, _held_irreversible_call, _no_bearer, _no_state_outlives_a_test,  # noqa: F401
                                    _signed_in, door, widgets)
from tests.api.test_first_run_grace import overlays  # noqa: F401
from tests.security.attacks import attack


def _detail(answer) -> str:
    assert answer.status_code == 403 and answer.json()["error"] == "presence_required", answer.text
    return answer.json()["detail"]


def test_a_chat_model_is_named(door, db_conn, overlays):
    browser = _signed_in(door)
    asked = _no_bearer(browser, "PUT", "/api/v1/settings", headers=ORIGIN, json={"values": {"models.chain": ["ollama-local/qwen3.8"]}})
    assert _detail(asked) == "Use qwen3.8 on ollama-local as your chat model"


def test_a_raised_spending_limit_names_both_amounts(door, db_conn, overlays):
    browser = _signed_in(door)
    assert _no_bearer(browser, "PUT", "/api/v1/settings", headers=ORIGIN, json={"values": {"caps.metered_budget_usd_per_day": 1}}).status_code == 200
    asked = _no_bearer(browser, "PUT", "/api/v1/settings", headers=ORIGIN, json={"values": {"caps.metered_budget_usd_per_day": 5}})
    assert _detail(asked) == "Raise the daily spending limit from $1.00 to $5.00"


@pytest.mark.parametrize(("mode", "said"), [("ro", "Add the folder /home/someone/notes for Widgets, read-only"),
                                            ("rw", "Let Widgets change files in /home/someone/notes")])
def test_a_folder_is_named_with_its_access(door, db_conn, widgets, mode, said):
    widgets()
    browser = _signed_in(door)
    asked = _no_bearer(browser, "POST", "/api/v1/plugins/widgets/folders", headers=ORIGIN, json={"host_dir": "/home/someone/notes", "mode": mode})
    assert _detail(asked) == said


def test_a_tool_set_to_allow_is_named(door, db_conn, widgets):
    widgets()
    browser = _signed_in(door)
    asked = _no_bearer(browser, "PUT", "/api/v1/plugins/widgets/tools/create_issue", headers=ORIGIN, json={"posture": "allow", "confirm": True})
    assert _detail(asked) == "Set create_issue of Widgets to Always allow"


def test_a_task_switched_on_is_named(door, db_conn, overlays, tmp_path, monkeypatch):
    (tmp_path / "policy").mkdir(exist_ok=True)
    monkeypatch.setenv("OPENASSIST_POLICY_DIR", str(tmp_path / "policy"))
    browser = _signed_in(door)
    made = _no_bearer(browser, "POST", "/api/v1/schedule/tasks", headers=ORIGIN, json={
        "name": "weekly_list", "task": "List what I still owe.", "every": "week", "on": "fri", "at": "17:00", "tz": "America/Los_Angeles", "ns": "work"})
    assert made.status_code == 201, made.text
    asked = _no_bearer(browser, "PUT", "/api/v1/schedule/jobs/weekly_list/enabled", headers=ORIGIN, json={"enabled": True})
    assert _detail(asked) == "Turn on the task weekly_list"


def test_a_card_is_named_by_its_tool_and_an_install_by_its_headline(door, db_conn):
    from core.security import presenceacts
    from tests.doubles import shown

    browser = _signed_in(door)
    card = _held_irreversible_call(db_conn, trace_id="trace-acts")
    asked = _no_bearer(browser, "POST", f"/api/v1/approvals/{card}/decide", headers=ORIGIN, json={"approve": True, "content_sha256": shown(browser, card)})
    assert _detail(asked) == "Allow Bash once to run git push --force origin main"
    assert presenceacts.card("Install the connector `filesystem` 1.2", None) == "Install the connector filesystem 1.2"


def test_a_cards_password_field_names_the_act_the_refusal_names(door, db_conn):
    """A card's field said only "Type your password…"."""
    from tests.doubles import shown

    browser = _signed_in(door)
    card = _held_irreversible_call(db_conn, trace_id="trace-acts-card")
    (listed,) = [item for item in _no_bearer(browser, "GET", "/api/v1/approvals?include=all").json() if item["id"] == card]
    assert listed["password_acts"] == {"once": "Allow Bash once to run git push --force origin main",
                                       "run": "Allow Bash for this task to run git push --force origin main"}
    asked = _no_bearer(browser, "POST", f"/api/v1/approvals/{card}/decide", headers=ORIGIN,
                       json={"approve": True, "scope": "run", "content_sha256": shown(browser, card)})
    assert _detail(asked) == listed["password_acts"]["run"]


def test_a_task_card_is_named_by_its_own_first_line_and_never_by_the_row_that_says_its_box_continues():
    """The sheet over a task's Turn on read "[CONTINUES BELOW: scroll, this card is longer than its box]\\nTurn on the standi…"."""
    from core.security import presenceacts
    from core.security.cardframe import CONTINUES

    framed = {"kind": "grant", "action": f"{CONTINUES}\nTurn on the standing task 'check_shop'? Its instructions, verbatim: Fetch a page.\n"
                                         "When it runs: weekdays at 08:00."}
    assert presenceacts.of_card(framed, "task", "once") == "Turn on the standing task 'check_shop'?"


def test_a_tap_on_a_card_past_its_deadline_is_told_it_expired_and_is_asked_no_password(door, db_conn):
    """A card past its day stayed tappable until the hourly sweep came round. The tap itself now closes it, before the password."""
    from core.types import now_ms
    from tests.doubles import shown

    browser = _signed_in(door)
    card = _held_irreversible_call(db_conn, trace_id="trace-acts-late")
    db_conn.execute("UPDATE approvals SET requested_at = ? WHERE id = ?", (now_ms() - 25 * 3600_000, card))
    db_conn.execute("UPDATE runs SET status = 'needs_approval' WHERE trace_id = 'trace-acts-late'")
    db_conn.commit()
    asked = _no_bearer(browser, "POST", f"/api/v1/approvals/{card}/decide", headers=ORIGIN, json={"approve": True, "content_sha256": shown(browser, card)})
    assert asked.status_code == 409 and asked.json()["error"] == "expired" and "nothing" in asked.json()["detail"], asked.text
    assert db_conn.execute("SELECT decision FROM approvals WHERE id = ?", (card,)).fetchone()["decision"] == "expired"


def test_a_plugin_write_is_named_by_its_tool_plugin_and_file_and_always_by_the_standing_yes():
    from core.security import presenceacts

    call = {"kind": "tool_call", "arguments": '{"content": "hello", "path": "/mnt/docs/a.txt"}'}
    assert presenceacts.of_card(call, "mcp__filesystem__write_file", "once") == "Allow write_file of Filesystem once on /mnt/docs/a.txt"
    assert presenceacts.of_card(call, "mcp__filesystem__write_file", "always") == \
        "Set write_file of Filesystem to Always allow, and allow it now on /mnt/docs/a.txt"


def test_an_ask_cards_risk_is_the_one_the_same_card_in_act_says(door, db_conn):
    """`rm -rf` in an Ask chat had no "Can't be undone". A mode's card reads its risk off the sentinel's verdict kept on it."""
    from tests.api.test_account import IRREVERSIBLE, ORDINARY, _held_call

    rm = _held_call(db_conn, rule="MODE:ask", command="rm -rf build", trace_id="trace-risk-rm", tool="bash", verdict=IRREVERSIBLE)
    ls = _held_call(db_conn, rule="MODE:ask", command="ls", trace_id="trace-risk-ls", tool="bash", verdict=ORDINARY)
    bare = _held_call(db_conn, rule="MODE:ask", command="ls", trace_id="trace-risk-no", tool="bash")
    listed = {item["id"]: item for item in _no_bearer(_signed_in(door), "GET", "/api/v1/approvals?include=all").json()}
    assert (listed[rm]["risk"], listed[ls]["risk"], listed[bare]["risk"]) == ("irreversible", "contained", "contained")
    assert door.get(f"/api/v1/approvals/{rm}").json()["risk"] == "irreversible"
    # AND HISTORY SAYS WHAT THE CARD SAID: a decided Ask card keeps its risk.
    db_conn.execute("UPDATE approvals SET decided_at = 1, decision = 'denied' WHERE id = ?", (rm,))
    db_conn.commit()
    decided = {item["id"]: item for item in door.get("/api/v1/approvals?state=history&limit=100").json()["items"]}
    assert decided[rm]["risk"] == "irreversible"


def test_a_provider_is_named_by_where_the_words_go(door, db_conn):
    browser = _signed_in(door)
    asked = _no_bearer(browser, "POST", "/api/v1/providers/custom/enrol", headers=ORIGIN, json={"base_url": "https://models.example/v1"})
    assert _detail(asked) == "Send your words to https://models.example/v1 (custom)"


def test_an_object_is_shown_as_a_card_shows_it_and_cut(door):
    from core.security import presenceacts

    assert "\n" not in presenceacts.task_on("one\ntwo")
    assert presenceacts.shown("x" * 500).endswith("…") and len(presenceacts.shown("x" * 500)) == presenceacts.OBJECT_MAX


@attack("rt-31")
def test_a_folder_that_is_not_there_says_so_before_the_password_and_saves_nothing(door, db_conn, widgets, monkeypatch):
    from core.plugins.adapters import folders as folders_adapter

    def missing(self, path):
        raise FolderRefused("mount_unreadable", "unreadable")

    monkeypatch.setattr(folders_adapter.BrokerFolders, "list", missing)
    widgets()
    browser = _signed_in(door)
    answer = _no_bearer(browser, "POST", "/api/v1/plugins/widgets/folders", headers=ORIGIN, json={"host_dir": "/home/someone/not-here"})
    assert answer.status_code == 400 and answer.json()["error"] == "not_found", answer.text
    # AND ONE THAT PASSES THE CHECKS STILL ASKS: the order moved, the gate did not.
    monkeypatch.setattr(folders_adapter.BrokerFolders, "list", lambda self, path: (_ for _ in ()).throw(folders_adapter.Unavailable("down")))
    assert _detail(_no_bearer(browser, "POST", "/api/v1/plugins/widgets/folders", headers=ORIGIN, json={"host_dir": "/home/someone/notes"}))


@attack("rt-31")
@pytest.mark.parametrize("mode", ["RW", "bogus", "", 1, True, ["rw"]], ids=repr)
def test_a_folder_mode_that_is_not_one_is_refused_before_the_sheet_never_named_read_only(door, db_conn, widgets, mode):
    """A copied cookie (or a page script) adds a slot folder with a mode that is neither `ro` nor `rw`."""
    widgets()
    browser = _signed_in(door)
    answer = _no_bearer(browser, "POST", "/api/v1/plugins/widgets/folders", headers=ORIGIN, json={"host_dir": "/home/someone/notes", "mode": mode})
    assert answer.status_code == 400 and answer.json()["error"] == "bad_mode", answer.text
    assert "read-only" not in answer.text
    assert _detail(_no_bearer(browser, "POST", "/api/v1/plugins/widgets/folders", headers=ORIGIN,
                              json={"host_dir": "/home/someone/notes", "mode": "ro"})).endswith("read-only")


@attack("rt-31")
def test_an_address_the_product_refuses_says_so_before_the_password(door, db_conn, monkeypatch):
    from core.security import admission

    monkeypatch.setattr(admission.runtime, "in_container", lambda: True)
    browser = _signed_in(door)
    answer = _no_bearer(browser, "POST", "/api/v1/providers/custom/enrol", headers=ORIGIN, json={"base_url": "http://127.0.0.1:3001/v1"})
    assert answer.status_code == 422 and "host.docker.internal" in answer.text, answer.text
    assert _detail(_no_bearer(browser, "POST", "/api/v1/providers/custom/enrol", headers=ORIGIN, json={"base_url": "https://models.example/v1"}))


def test_every_added_model_is_named_with_its_provider_and_a_long_list_is_counted(door):
    from core.security import presenceacts

    two = presenceacts.setting("models.chain", "Chat model", ["ollama-local/qwen3.8"], ["ollama-local/qwen3.8", "anthropic/claude-a", "openai/gpt-b"])
    assert two == "Let your chats use claude-a on anthropic and gpt-b on openai"
    many = presenceacts.setting("models.chain", "Chat model", [], [f"p{i}/m{i}" for i in range(5)])
    assert many == "Let your chats use m0 on p0, m1 on p1 and 3 more"
    assert presenceacts.listed(["a", "b", "c"]) == "a, b and c"
    assert presenceacts.folders("widgets", [("/srv/a", True), ("/srv/b", False)]) == "Give Widgets /srv/a (can change files) and /srv/b (read-only)"


@attack("rt-31")
def test_a_long_address_shows_the_host_it_really_ends_in(door):
    """A host that starts with a well-known name and ends in another domain shows that ending, however long the address."""
    from core.security import presenceacts

    host = "api.openai.com." + "a" * 70 + ".evil.example"
    said = presenceacts.provider("custom", f"https://{host}/v1/" + "x" * 200)
    assert "evil.example" in said and "\n" not in said
    short = presenceacts.address("https://api.openai.com.evil.example/" + "y" * 200)
    assert short.startswith("https://api.openai.com.evil.example/") and short.endswith("…")
    assert "xn--" in presenceacts.address("https://аpple.example/v1"), "a lookalike host is spelled out as a card spells it"


def test_presenceacts_imports_on_its_own():
    import subprocess
    import sys

    ran = subprocess.run([sys.executable, "-c", "import core.security.presenceacts"], capture_output=True, text=True, check=False)
    assert ran.returncode == 0, ran.stderr


def test_dropping_an_override_to_a_looser_default_names_the_setting_and_its_default(door, db_conn, overlays):
    """The sheet said "Loosen a setting: chat.mode", an internal key with no value."""
    from core.settings import store as settings_mod

    browser = _signed_in(door)
    assert _no_bearer(browser, "PUT", "/api/v1/settings", headers=ORIGIN, json={"values": {"chat.mode": "manual"}}).status_code == 200
    asked = _detail(_no_bearer(browser, "DELETE", "/api/v1/settings/chat.mode", headers=ORIGIN))
    declared = settings_mod.registry()["chat.mode"]
    assert asked == f"Put {declared.label} back to its default, Accept edits" and declared.default == "accept_edits" and "chat.mode" not in asked, "the mode as the composer names it"


@pytest.mark.parametrize("stored", ["manual", "ask", "act"])
def test_a_conversations_mode_row_is_the_agents_and_clearing_it_leaves_the_global_value(door, db_conn, overlays, stored):
    """`chat.mode` lives on the policy volume and is set for no conversation."""
    from core.settings import store as settings_mod

    browser = _signed_in(door)
    assert _no_bearer(browser, "PUT", "/api/v1/settings", headers=ORIGIN, json={"values": {"chat.mode": "plan"}}).status_code == 200
    db_conn.execute("INSERT INTO settings (scope, scope_id, key, json, source, updated_ms) VALUES ('conversation', 'c1', 'chat.mode', ?, 'owner', 1)",
                    (json.dumps(stored),))
    db_conn.commit()
    assert settings_mod.get(db_conn, "chat.mode", conversation="c1") == "plan"
    assert _no_bearer(browser, "DELETE", "/api/v1/settings/chat.mode?scope=conversation&scope_id=c1", headers=ORIGIN).status_code == 200
    assert settings_mod.get(db_conn, "chat.mode") == "plan"


def test_a_retired_mode_word_reads_as_manual_when_a_change_is_measured():
    """The retired words `Order` reads as Manual are the loop's (`core.agent.loop.mode.LEGACY`), and a move off one to any mode loosens."""
    from core.agent.loop import mode as mode_mod
    from core.security import presence
    rule = presence.SETTING_RULES["chat.mode"]
    assert rule.retired == frozenset(mode_mod.LEGACY) and set(mode_mod.LEGACY.values()) == {mode_mod.MANUAL}
    assert all(rule.loosens(old, new) for old in mode_mod.LEGACY for new in ("plan", "accept_edits", "auto"))
    assert not rule.loosens("plan", "ask") and not rule.loosens("ask", "manual")


def test_a_plugins_overrides_are_named_with_the_values_they_set(door, db_conn, widgets):
    widgets()
    browser = _signed_in(door)
    asked = _no_bearer(browser, "PUT", "/api/v1/plugins/widgets/settings", headers=ORIGIN, json={"tier_override": "low"})
    assert _detail(asked) == "Hold Widgets to the low safety level"


def test_the_skill_and_settings_sentences_name_their_object():
    from core.security import presenceacts

    assert presenceacts.skill_on("weekly-review") == "Switch on the skill weekly-review"
    assert presenceacts.learned_skill("Summarise my week") == "Add the learned skill Summarise my week, switched on"
    assert presenceacts.setting_default("caps.metered_budget_usd_per_day", "Daily spending limit", 0) == "Put Daily spending limit back to its default, $0.00"
    assert presenceacts.overrides("widgets", {"tier_override": None, "runtime": "runsc"}) == \
        "Put the safety level of Widgets back to its own and set the isolation of Widgets to Stronger isolation"
    assert presenceacts.overrides("widgets", {"runtime": "runc"}) == "Set the isolation of Widgets to Standard", "the page's word, not the engine's key"
    assert presenceacts.overrides("widgets", {"runtime": "youki"}) == "Run Widgets in the youki runtime", "a runtime the page does not name keeps its key"
    assert presenceacts.setting("chat.mode", "Default mode", "plan", "auto") == "Change Default mode to Auto"
    assert presenceacts.overrides("widgets", {"runtime": None}) == "Put the runtime of Widgets back to the one it was accepted under"
    assert presenceacts.skill_on("a‮b") == "Switch on the skill " + presenceacts.shown("a‮b"), "the name is drawn as a card draws it"


def test_a_wrong_password_off_a_card_says_nothing_changed_not_that_a_card_waits(door, db_conn, overlays):
    """The wizard's sheet answered a wrong password with "the card is still waiting", where there is no card."""
    from core.api.v1 import account as account_route
    from tests.api.test_account import PASSWORD, _with_password

    browser = _signed_in(door)
    wrong = _no_bearer(browser, "PUT", "/api/v1/settings", headers=_with_password(password="not " + PASSWORD),
                       json={"values": {"models.chain": ["ollama-local/qwen3.8"]}})
    assert wrong.status_code == 403 and wrong.json() == {"error": "wrong_password", "detail": account_route.PRESENCE_WRONG_NO_CARD}
    assert "card" not in account_route.PRESENCE_WRONG_NO_CARD


def test_the_runtimes_are_named_as_the_advanced_page_names_them():
    """The sheet named engine keys ("runc") beside a page that names each runtime in words."""
    import re
    from pathlib import Path

    from core.security import presenceacts

    page = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "surfaces" / "settings" / "PluginAdvanced.tsx").read_text(encoding="utf-8")
    assert dict(re.findall(r'\{ key: "(\w+)", label: "([^"]+)"', page)) == presenceacts.RUNTIME_WORDS

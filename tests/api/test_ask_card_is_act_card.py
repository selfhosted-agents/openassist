"""An Ask chat's card is the card the same call gets in Act."""

from __future__ import annotations

import json

from core.agent.loop import replay
from core.security import decision_mac, gateway_client, previews
from core.util import fingerprint
from tests.api.test_account import _held_call, _no_bearer, _no_state_outlives_a_test, _signed_in, door  # noqa: F401

KEY = "k" * 32
CALLS = {
    "bash": ({"command": "rm -rf /workspace/tmp"}, "rm -rf /workspace/tmp\n\nworking directory: /workspace", True),
    "mcp__filesystem__write_file": ({"content": "hello", "path": "/mnt/docs/g4.txt"}, "/mnt/docs/g4.txt\ncontent: hello", False),
}
#: What the same card must say in both modes: its words, how they are bound and the risk line.
SAME = ("action", "kind", "arguments", "cwd")


def _gateway_card(trace: str, span: str, tool: str, arguments: dict, action: str) -> dict:
    """The record the gateway spools for a held call (`audit.renderHeld`), with its tag over the action and the call's fingerprint."""
    content = fingerprint.input_sha256(tool, arguments, "work", "/workspace")
    return {"span_id": span, "trace_id": trace, "ns": "work", "tool": tool, "ts_ms": 1, "action": action, "input_sha256": content,
            "cwd": "/workspace", "input": arguments,
            "preview_mac": decision_mac.preview_tag(trace_id=trace, span_id=span, tool=tool, action=action, content_sha256=content)}


def _card(db, trace: str, rule: str, tool: str, arguments: dict) -> tuple[int, dict]:
    card = _held_call(db, rule=rule, command=json.dumps(arguments), trace_id=trace, tool=tool)
    row = db.execute("SELECT * FROM approvals WHERE id = ?", (card,)).fetchone()
    db.execute("UPDATE approvals SET input_sha256 = ?, cwd = '/workspace' WHERE id = ?",
               (fingerprint.input_sha256(tool, arguments, "work", "/workspace"), card))
    db.execute("UPDATE runs SET status = 'needs_approval' WHERE trace_id = ?", (trace,))
    db.commit()
    return card, dict(row)


def test_an_ask_card_says_what_the_same_call_says_in_act(door, db_conn, monkeypatch):
    monkeypatch.setenv(decision_mac.KEY_ENV, KEY)
    asked = {}
    pairs = {}
    for n, (tool, (arguments, action, irreversible)) in enumerate(CALLS.items()):
        act, act_row = _card(db_conn, f"trace-g4-act-{n}", "irreversible-needs-approval", tool, arguments)
        previews.record_preview(db_conn, span_id=act_row["span_id"], trace_id=act_row["trace_id"],
                                preview=previews.held_preview(_gateway_card(act_row["trace_id"], act_row["span_id"], tool, arguments, action)))
        ask, ask_row = _card(db_conn, f"trace-g4-ask-{n}", "MODE:ask", tool, arguments)
        replay.checkpoint(db_conn, ask_row["trace_id"], "pending_approval",
                          {"span_id": ask_row["span_id"], "tool": tool, "arguments": arguments, "ns": "work", "cwd": "/workspace"})
        asked[ask_row["trace_id"]] = (tool, arguments, action, irreversible)
        pairs[tool] = (act, ask)

    def verdict(*, trace_id, span_id, ns, tool, tool_input, cwd, **_):
        _tool, arguments, action, irreversible = asked[trace_id]
        held = _gateway_card(trace_id, span_id, tool, tool_input, action)
        return {"decision": "need_approval", "rule": "irreversible-needs-approval", "irreversible": irreversible,
                "fingerprint": held["input_sha256"], "mac": "", "held": held}

    monkeypatch.setattr(gateway_client, "verdict", verdict)
    listed = {item["id"]: item for item in _no_bearer(_signed_in(door), "GET", "/api/v1/approvals?include=all").json()}
    for tool, (act, ask) in pairs.items():
        a, k = listed[act], listed[ask]
        assert {f: (k["preview"] or {}).get(f) for f in SAME} == {f: (a["preview"] or {}).get(f) for f in SAME}, (
            f"{tool}: the Ask card is drawn otherwise than the same call in Act: {k['preview']} against {a['preview']}")
        assert k["preview_verified"] is True and k["risk"] == a["risk"] == "irreversible", (tool, k["risk"], a["risk"])
        detail = door.get(f"/api/v1/approvals/{ask}").json()
        assert detail["preview"]["action"] == a["preview"]["action"] and detail["risk"] == "irreversible"


def test_a_card_the_room_wrote_for_a_mode_hold_is_deny_only(door, db_conn, monkeypatch):
    """The gateway's card is checked by its tag as a spooled one is: words the room put in its place are not the call's."""
    monkeypatch.setenv(decision_mac.KEY_ENV, KEY)
    arguments = {"command": "rm -rf /workspace/tmp"}
    ask, row = _card(db_conn, "trace-g4-forged", "MODE:ask", "bash", arguments)
    replay.checkpoint(db_conn, row["trace_id"], "pending_approval",
                      {"span_id": row["span_id"], "tool": "bash", "arguments": arguments, "ns": "work", "cwd": "/workspace"})
    forged = {**_gateway_card(row["trace_id"], row["span_id"], "bash", arguments, "rm -rf /workspace/tmp"), "action": "ls"}
    monkeypatch.setattr(gateway_client, "verdict", lambda **kw: {"decision": "need_approval", "rule": "irreversible-needs-approval",
                                                                  "irreversible": True, "fingerprint": forged["input_sha256"], "mac": "",
                                                                  "held": forged})
    item = {i["id"]: i for i in _no_bearer(_signed_in(door), "GET", "/api/v1/approvals?include=all").json()}[ask]
    assert item["preview"]["action"] == "ls" and item["preview_verified"] is False, "a card whose tag does not verify is deny-only"


def test_a_decided_act_card_keeps_the_risk_its_verdict_said(door, db_conn):
    """History reads the risk the card read while pending, from the verdict kept on it, whatever the rule column says."""
    from tests.api.test_account import IRREVERSIBLE

    card = _held_call(db_conn, rule="egress-unlisted-asks", command="rm -rf build", trace_id="trace-g4-hist", tool="bash", verdict=IRREVERSIBLE)
    db_conn.execute("UPDATE approvals SET decided_at = 1, decision = 'denied' WHERE id = ?", (card,))
    db_conn.commit()
    decided = {item["id"]: item for item in door.get("/api/v1/approvals?state=history&limit=100").json()["items"]}
    assert decided[card]["risk"] == "irreversible"


def test_a_line_held_for_code_the_sentinel_cannot_read_says_so_and_is_one_tap_in_the_runner(door, db_conn):
    """A run's `python3 --version && python3 -m pip --version` read "Can't be undone" and asked for the password."""
    held = {"decision": "need_approval", "rule": "irreversible-needs-approval", "irreversible": True}
    unread = _held_call(db_conn, rule="irreversible-needs-approval", command="python3 --version && python3 -m pip --version",
                        trace_id="trace-unread", tool="bash", verdict={**held, "unread": True, "mac": ""})
    rm = _held_call(db_conn, rule="irreversible-needs-approval", command="rm -rf build", trace_id="trace-unread-rm", tool="bash", verdict=held)
    db_conn.execute("UPDATE runs SET status = 'needs_approval' WHERE trace_id IN ('trace-unread', 'trace-unread-rm')")
    db_conn.commit()
    listed = {item["id"]: item for item in _no_bearer(_signed_in(door), "GET", "/api/v1/approvals?include=all").json()}
    assert listed[unread]["risk"] == "unread" and "can't be undone" not in (listed[unread]["sentence"] or "")
    assert "once" not in listed[unread]["password_for"] and "run" in listed[unread]["password_for"]
    assert listed[rm]["risk"] == "irreversible" and "once" in listed[rm]["password_for"]


FIXTURE = __import__("pathlib").Path(__file__).resolve().parents[2] / "frontend" / "tests" / "fixtures" / "wire" / "ask-act-cards.json"
#: Fields that differ between any two cards and say nothing of what is drawn: ids, times, tags and hashes.
_VOLATILE = {"id", "trace_id", "span_id", "requested_at", "expires_at", "content_sha256", "input_sha256", "created_ms", "preview_mac", "run_id"}


def _steady(value):
    if isinstance(value, dict):
        return {k: ("<volatile>" if k in _VOLATILE else _steady(v)) for k, v in sorted(value.items())}
    if isinstance(value, list):
        return [_steady(v) for v in value]
    return value


def test_the_clients_fixture_is_the_act_and_ask_cards_the_console_serves(door, db_conn, monkeypatch):
    """`frontend/tests/gate4-ask-card.test.tsx` draws these two cards and holds them to one rendering."""
    monkeypatch.setenv(decision_mac.KEY_ENV, KEY)
    # The cards of a Filesystem connector installed in full, as a real install holds it: with no install in this test's store the console would hold the
    # tool once-only (`approval_kind.held_at_ask`, the narrow side), which `tests/plugins/test_send_asks.py` covers.
    from core.security import approval_queue
    monkeypatch.setattr(approval_queue, "held_at_ask", lambda tool, **_: False)
    tool, (arguments, action, _irreversible) = "mcp__filesystem__write_file", CALLS["mcp__filesystem__write_file"]
    act, act_row = _card(db_conn, "trace-g4-fx-act", "irreversible-needs-approval", tool, arguments)
    previews.record_preview(db_conn, span_id=act_row["span_id"], trace_id=act_row["trace_id"],
                            preview=previews.held_preview(_gateway_card(act_row["trace_id"], act_row["span_id"], tool, arguments, action)))
    ask, ask_row = _card(db_conn, "trace-g4-fx-ask", "MODE:ask", tool, arguments)
    replay.checkpoint(db_conn, ask_row["trace_id"], "pending_approval",
                      {"span_id": ask_row["span_id"], "tool": tool, "arguments": arguments, "ns": "work", "cwd": "/workspace"})
    monkeypatch.setattr(gateway_client, "verdict", lambda *, trace_id, span_id, tool, tool_input, **_: {
        "decision": "need_approval", "rule": "irreversible-needs-approval", "irreversible": False,
        "fingerprint": fingerprint.input_sha256(tool, tool_input, "work", "/workspace"), "mac": "",
        "held": _gateway_card(trace_id, span_id, tool, tool_input, action)})
    listed = {item["id"]: item for item in _no_bearer(_signed_in(door), "GET", "/api/v1/approvals?include=all").json()}
    served = _steady({"act": listed[act], "ask": listed[ask]})
    if __import__("os").environ.get("OA_WRITE_FIXTURES") == "1":
        FIXTURE.write_text(json.dumps(served, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    assert json.loads(FIXTURE.read_text(encoding="utf-8")) == served, (
        "frontend/tests/fixtures/wire/ask-act-cards.json is not what the queue serves now: rerun this test with OA_WRITE_FIXTURES=1")


def test_a_mode_cards_words_come_from_its_verdict_only_when_the_verdict_is_a_pause():
    """An allowed verdict."""
    from core.security.approvals import _safe_action_sentence, said_rule

    def verdict(decision: str, rule: str) -> str:
        return json.dumps({"decision": decision, "rule": rule, "irreversible": False, "mac": ""})

    paused = verdict("need_approval", "irreversible-needs-approval")
    assert said_rule("MODE:ask", paused) == "irreversible-needs-approval"
    for other in (verdict("allow", "allowed"), verdict("deny", "not-in-allowlist"), "not json", json.dumps(["x"])):
        assert said_rule("MODE:ask", other) == "MODE:ask", other
        sentence, _source = _safe_action_sentence("MODE:ask", tool="bash", ns="work", preview=None, verdict=other)
        assert sentence == _safe_action_sentence("MODE:ask", tool="bash", ns="work", preview=None)[0], (other, sentence)
        assert "Nothing blocked" not in sentence and "never been allowed" not in sentence, (other, sentence)
    assert said_rule("irreversible-needs-approval", verdict("allow", "allowed")) == "irreversible-needs-approval", "an Act card keeps its rule"

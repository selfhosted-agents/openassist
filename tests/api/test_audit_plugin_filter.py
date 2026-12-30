"""`GET /audit?plugin=<name>`: the gateway's record narrowed to one plugin's tools."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.api.v1.ledger import _audit_lines, plugin_activity
from core.rooms.domain.ticket import plugin_of, wire_name
from tests.doubles import fresh_db

TOKEN = "audit-plugin-test-token"
TODAY, YESTERDAY = "20260820", "20260819"


def write(directory, name, records):
    (directory / name).write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")


def call(tool, decision="allow", ts_ms=1, trace="t"):
    return {"trace_id": trace, "tool": tool, "ns": "work", "rule": "allowed", "decision": decision, "ts_ms": ts_ms}


@pytest.fixture()
def log(tmp_path):
    write(tmp_path, f"gateway-{TODAY}.jsonl", [
        call(wire_name("widgets", "get_me"), ts_ms=100, trace="a"),
        call(wire_name("widgets", "create_issue"), "need_approval", ts_ms=200, trace="b"),
        call(wire_name("widgets-extra", "get_me"), ts_ms=300, trace="c"),
        call(wire_name("gadgets", "get_me"), "deny", ts_ms=400, trace="d"),
        call("Bash", ts_ms=500, trace="e"),
        call("mcp__widgets", ts_ms=600, trace="f"),
    ])
    write(tmp_path, f"gateway-{YESTERDAY}.jsonl", [call(wire_name("widgets", "get_me"), ts_ms=50, trace="g")])
    return tmp_path


def test_the_wire_name_has_one_inverse_and_a_name_that_only_starts_alike_is_another_plugin():
    assert plugin_of(wire_name("widgets", "get_me")) == "widgets"
    assert plugin_of(wire_name("widgets", "a__b")) == "widgets", "a tool's own double underscore does not move the connector"
    assert plugin_of(wire_name("widgets-extra", "get_me")) == "widgets-extra"
    assert [plugin_of(t) for t in ("Bash", "mcp__widgets", "mcp____x", "", "xmcp__widgets__t")] == [None] * 5


def test_the_plugin_narrows_the_population_before_the_count(log):
    got = _audit_lines(log, 100, plugin="widgets")
    assert got["total"] == 3, "three rows name a tool of widgets across the two days; the filter narrows the count, not just the draw"
    assert {r["trace_id"] for r in got["lines"]} == {"a", "b", "g"}
    assert got["counts"]["allow"] == 2 and got["counts"]["need_approval"] == 1


def test_a_plugin_whose_name_starts_another_is_not_matched(log):
    assert {r["trace_id"] for r in _audit_lines(log, 100, plugin="widgets-extra")["lines"]} == {"c"}
    assert _audit_lines(log, 100, plugin="widget")["total"] == 0


def test_the_plugin_composes_with_the_other_chips(log):
    got = _audit_lines(log, 100, plugin="widgets", decision="need_approval")
    assert got["total"] == 1 and got["lines"][0]["tool"] == wire_name("widgets", "create_issue")
    assert _audit_lines(log, 100, plugin="widgets", day="2026-08-19")["total"] == 1
    assert _audit_lines(log, 100, plugin="widgets", tool=wire_name("widgets", "get_me"))["total"] == 2


def test_no_plugin_is_no_filter(log):
    assert _audit_lines(log, 100)["total"] == 7


@pytest.fixture()
def client(tmp_path, monkeypatch, log):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(log))
    fresh_db(tmp_path / "openassist.db").close()
    made = TestClient(create_app(tmp_path / "openassist.db"))
    made.headers["Authorization"] = f"Bearer {TOKEN}"
    return made


def test_the_route_reads_the_plugin_query(client):
    body = client.get("/api/v1/audit", params={"plugin": "widgets", "limit": 2}).json()
    assert body["total"] == 3 and len(body["lines"]) == 2 and body["truncated"] is True
    assert [line["trace_id"] for line in body["lines"]] == ["b", "a"], "newest first within the newest file"


@pytest.mark.parametrize("plugin", ["Widgets", "wid gets", "a/b", "x" * 65, "-widgets", "widgets__x"])
def test_a_plugin_that_is_not_a_plugin_name_is_a_400_before_anything_is_read(client, plugin):
    reply = client.get("/api/v1/audit", params={"plugin": plugin})
    assert reply.status_code == 400 and reply.json()["error"] == "bad_plugin"


def test_a_plugin_with_no_calls_answers_an_honest_zero(client):
    body = client.get("/api/v1/audit", params={"plugin": "nobody"}).json()
    assert body["total"] == 0 and body["lines"] == []


def test_the_activity_of_every_plugin_is_one_read_of_the_window(log):
    got = plugin_activity(log, {"widgets", "gadgets", "nobody"}, today="2026-08-20")
    assert got == {"widgets": (1, 100), "gadgets": (1, 400)}, "calls counted in today's file only"
    assert plugin_activity(log, {"widgets"}, today="2026-08-21") == {"widgets": (0, 100)}


def test_a_plugin_seen_with_no_usable_time_is_read_on_until_every_plugin_has_one(tmp_path):
    """Seen is not timed: a row can have no usable `ts_ms`, and the walk ends when every plugin has a time, not when every one has a row."""
    write(tmp_path, f"gateway-{TODAY}.jsonl", [
        {"tool": wire_name("widgets", "get_me"), "decision": "allow", "ts_ms": "soon"},
        call(wire_name("gadgets", "get_me"), ts_ms=700),
    ])
    write(tmp_path, f"gateway-{YESTERDAY}.jsonl", [call(wire_name("widgets", "get_me"), ts_ms=50)])
    write(tmp_path, "gateway-20260818.jsonl", [call(wire_name("widgets", "get_me"), ts_ms=10)])
    got = plugin_activity(tmp_path, {"widgets", "gadgets"}, today="2026-08-20")
    assert got == {"widgets": (1, 50), "gadgets": (1, 700)}, "today's row of widgets has no time"


def test_the_walk_still_ends_once_every_plugin_has_a_time(tmp_path):
    """A plugin timed in the newest file is not read for again: an older file's later-looking time would show if the walk went on."""
    write(tmp_path, f"gateway-{TODAY}.jsonl", [call(wire_name("widgets", "get_me"), ts_ms=100)])
    write(tmp_path, f"gateway-{YESTERDAY}.jsonl", [call(wire_name("widgets", "get_me"), ts_ms=999)])
    assert plugin_activity(tmp_path, {"widgets"}, today="2026-08-20") == {"widgets": (1, 100)}


def test_the_activity_of_a_missing_log_is_nothing(tmp_path):
    assert plugin_activity(tmp_path / "absent", {"widgets"}, today="2026-08-20") == {}


def test_a_call_held_on_a_card_and_then_tapped_is_one_call(tmp_path):
    """The gateway writes a `need_approval` row when it holds a call and another when the tapped call is spent."""
    write(tmp_path, f"gateway-{TODAY}.jsonl", [
        call(wire_name("widgets", "create_issue"), "need_approval", ts_ms=10, trace="a"),
        {**call(wire_name("widgets", "create_issue"), "allow", ts_ms=20, trace="a"), "rule": "approved", "approval_id": "7"},
        call(wire_name("widgets", "get_me"), ts_ms=30, trace="b"),
        call(wire_name("widgets", "create_issue"), "need_approval", ts_ms=40, trace="c"),     # still waiting: not yet a call
    ])
    assert plugin_activity(tmp_path, {"widgets"}, today="2026-08-20") == {"widgets": (2, 30)}


def test_a_line_that_is_not_a_gateway_row_costs_the_reader_nothing(tmp_path):
    """The reader skips what it cannot parse."""
    tool = wire_name("widgets", "get_me")
    (tmp_path / f"gateway-{TODAY}.jsonl").write_text("\n".join([
        "[1, 2]", '"text"', "null", "7", "{not json", json.dumps({"tool": 7, "ts_ms": 1}),
        json.dumps({"tool": tool, "ts_ms": "soon", "decision": "allow"}), json.dumps({"tool": tool, "ts_ms": None}),
        json.dumps({"tool": tool, "ts_ms": True}), json.dumps({"tool": tool, "ts_ms": 5, "decision": "allow"}), ""]), encoding="utf-8")
    assert plugin_activity(tmp_path, {"widgets"}, today="2026-08-20") == {"widgets": (4, 5)}
    assert _audit_lines(tmp_path, 100, plugin="widgets")["total"] == 4
    assert _audit_lines(tmp_path, 100)["total"] == 5, "the reader of the whole record skips them too"
    only_bad = tmp_path / "bad"
    only_bad.mkdir()
    (only_bad / f"gateway-{TODAY}.jsonl").write_text(json.dumps({"tool": tool, "ts_ms": "soon"}) + "\n", encoding="utf-8")
    assert plugin_activity(only_bad, {"widgets"}, today="2026-08-20") == {"widgets": (1, None)}, "no usable time is no time, not the epoch"

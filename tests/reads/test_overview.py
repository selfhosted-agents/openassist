"""`core/views/reads/overview.py`: what the Overview draws, from rows the real writers made."""

from __future__ import annotations

import sqlite3
import time

import pytest

from core.db.events import SqliteEventSink
from core.views.reads import overview
from core.outcome import Outcome
from core.views.reads.overview import SPAN_CAP, WINDOW_MS, verdict_of
from core.settings.budget import start_of_today_ms
from core.types import Caps, Event
from tests.doubles import fresh_db

NOW = 1_800_000_000_000
MIN = 60_000


@pytest.fixture(autouse=True)
def _a_local_day_that_is_utc(monkeypatch):
    """`today` counts from LOCAL midnight, and `NOW` is 08:00 UTC: the day the rows are placed against is the test's own."""
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.fixture()
def conn(tmp_path):
    c = fresh_db(tmp_path / "openassist.db")
    yield c
    c.close()


def _run(conn, trace, *, started=NOW - 5 * MIN, status="ok", parent=None, title=None, prompt="what is on my calendar"):
    sink = SqliteEventSink(conn)
    sink.start_run(trace, prompt, "work", "cheap", "provider:custom", Caps(), started, model="anthropic/claude-sonnet", raw_prompt=prompt)
    if status != "running":
        sink.finish_run(trace, status, started + 4 * MIN, "done")
    if parent or title:
        with conn:
            conn.execute("UPDATE runs SET parent_trace_id = ?, title = ?, depth = ? WHERE trace_id = ?", (parent, title, 1 if parent else 0, trace))


def _span(conn, trace, span, *, kind="tool_call", ts=NOW - 4 * MIN, **kw):
    SqliteEventSink(conn).emit(Event(trace_id=trace, span_id=span, kind=kind, ts=ts, **kw))


def _read(conn, **kw):
    return overview.live(conn, now=NOW, **kw)


def test_a_quiet_machine_reads_as_zeros_and_empty_lists_so_the_page_can_say_what_will_appear(conn):
    got = _read(conn)
    assert got["spans"] == [] and got["runs"] == [] and got["needs"] == [] and got["hosts"] == [] and got["flying"] == []
    assert got["cursor"] == 0 and got["rooms_read"] is True and got["window_ms"] == WINDOW_MS
    assert got["span_cap"] == SPAN_CAP and got["audit_partial"] is False
    assert got["facts"] == {"runs": 0, "model_calls": 0, "tool_calls": 0, "allowed": 0, "held": 0, "approved": 0, "denied": 0, "tokens_in": 0,
                            "tokens_out": 0, "cache_read": 0, "cache_write": 0, "cache_pct": None, "hosts": 0, "last_run_ts": None, "reached": [], "reached_partial": True, "today": {"runs": 0, "refused": 0}, "today_runs": []}
    assert got["egress_read"] is False and got["forwards_read"] is False and got["unwitnessed"] == [] and got["between_calls"] == [] and got["next_job"] is None
    assert got["wall_marks"] == {"sentinel": [], "smokescreen": []}
    assert got["skips"] == [] and got["decided"] == [] and got["spend"] == {"spent": 0.0, "hint_ceiling": None, "since": start_of_today_ms(NOW)}
    assert got["tree_partial"] is False


def test_a_verdict_is_what_the_sentinel_did_with_a_tool_call_and_a_model_call_is_never_held():
    assert verdict_of("model_call", None) == "allowed"
    assert [verdict_of("tool_call", o) for o in [Outcome.RAN, None, Outcome.FAILED, Outcome.REFUSED, Outcome.SENT_BACK, Outcome.HELD, Outcome.PARKED, Outcome.SKIPPED]] == [
        "allowed", "allowed", "allowed", "denied", "denied", "held", "held", "allowed"]


def test_the_window_holds_the_last_hour_oldest_first_and_each_call_joins_its_audit_line_by_span(conn):
    _run(conn, "t1")
    _span(conn, "t1", "m1", kind="model_call", provider="anthropic", model="claude-sonnet", tokens_in=300, tokens_out=40, cache_read=700,
          latency_ms=900, ts=NOW - 4 * MIN)
    _span(conn, "t1", "c1", tool="mcp__google-workspace__list_events", ts=NOW - 3 * MIN)
    _span(conn, "t1", "c2", tool="web_fetch", ts=NOW - 2 * MIN)
    _span(conn, "t1", "old", tool="bash", ts=NOW - WINDOW_MS - MIN)
    audit = [{"trace_id": "t1", "span_id": "c1", "decision": "allow", "rule": "plugin-read", "host": "", "ts_ms": NOW - 3 * MIN},
             {"trace_id": "t1", "span_id": "c1", "decision": "executed", "host": "www.googleapis.com", "ts_ms": NOW - 3 * MIN + 5},
             {"trace_id": "t1", "tool_use_id": "c2", "decision": "allow", "rule": "web-fetch", "host": "example.org", "ts_ms": NOW - 2 * MIN}]

    got = _read(conn, audit=audit)

    assert [s["span_id"] for s in got["spans"]] == ["m1", "c1", "c2"]
    model, plugin, web = got["spans"]
    assert (model["provider"], model["origin"], model["tokens_in"], model["cache_read"], model["verdict"]) == ("anthropic", None, 300, 700, "allowed")
    assert (plugin["origin"], plugin["host"], plugin["rule"]) == ("google-workspace", "www.googleapis.com", "plugin-read")
    assert (web["origin"], web["host"]) == ("edge", "example.org")
    assert got["cursor"] == max(s["id"] for s in got["spans"]) + 1 and got["cursor"] >= web["id"]


def test_a_refusal_carries_the_rule_that_refused_it_and_a_held_call_its_pause_not_the_later_allow(conn):
    _run(conn, "t1")
    _span(conn, "t1", "no", tool="bash", allowed=0, status="denied")
    _span(conn, "t1", "ask", tool="mcp__gmail__create_draft", allowed=1, status="needs_approval")
    _span(conn, "t1", "ask", tool="mcp__gmail__create_draft", allowed=1, status="ok", ts=NOW - MIN)
    audit = [{"trace_id": "t1", "span_id": "no", "decision": "deny", "rule": "containment", "host": "evil.example"},
             {"trace_id": "t1", "span_id": "ask", "decision": "need_approval", "rule": "plugin-ask", "ts_ms": 1},
             {"trace_id": "t1", "span_id": "ask", "decision": "allow", "rule": "owner-approved", "host": "gmail.googleapis.com", "ts_ms": 2}]

    no, held, then = _read(conn, audit=audit)["spans"]

    assert (no["verdict"], no["rule"], no["host"]) == ("denied", "containment", "evil.example")
    assert (held["verdict"], held["rule"], held["host"]) == ("held", "plugin-ask", None)
    assert (then["verdict"], then["rule"], then["host"]) == ("allowed", "owner-approved", "gmail.googleapis.com")


def test_a_row_that_is_no_call_is_not_a_span(conn):
    _run(conn, "t1")
    _span(conn, "t1", "real", kind="model_call", provider="anthropic", model="x")
    for status in ("resumed", "needs_approval", "cancelled"):
        _span(conn, "t1", f"mark-{status}", kind="model_call", provider="anthropic", model="x", status=status)
    assert [s["span_id"] for s in _read(conn)["spans"]] == ["real"]


def test_a_call_that_only_loaded_a_held_back_tool_is_no_call_the_sentinel_saw(conn):
    """The loop answers a call to a tool it holds back by loading it (`Attached.heal`): nothing ran and nothing was decided, so it is no span and no count."""
    _run(conn, "t1")
    _span(conn, "t1", "loaded", tool="mcp__google-workspace__send_gmail_message", allowed=None, status="loaded")
    _span(conn, "t1", "real", tool="mcp__google-workspace__send_gmail_message", allowed=1, status="ok")
    got = _read(conn)
    assert [s["span_id"] for s in got["spans"]] == ["real"]
    assert (got["facts"]["tool_calls"], got["facts"]["allowed"], got["facts"]["held"], got["facts"]["denied"]) == (1, 1, 0, 0)


def test_a_loaded_row_is_neither_a_nobody_policed_call_nor_the_answer_that_pairs_with_a_hold(conn):
    _run(conn, "t1")
    _span(conn, "t1", "quiet", tool="bash", allowed=None)
    _span(conn, "t1", "loaded", tool="mcp__gmail__send", allowed=None, status="loaded")
    _span(conn, "t1", "ask", tool="mcp__gmail__create_draft", allowed=0, status="needs_approval")
    _span(conn, "t1", "ask", tool="mcp__gmail__create_draft", allowed=None, status="loaded")
    audit = [{"trace_id": "t1", "span_id": "loaded", "decision": "deny", "rule": "x"}]

    facts = _read(conn, audit=audit)["facts"]

    assert (facts["tool_calls"], facts["allowed"], facts["held"], facts["approved"], facts["denied"]) == (2, 1, 1, 0, 0)


def test_since_returns_only_what_came_after_the_cursor_and_the_cursor_moves_to_the_newest(conn):
    _run(conn, "t1")
    for n in range(4):
        _span(conn, "t1", f"s{n}", tool="bash")
    first = _read(conn)
    held = first["spans"][1]["id"]

    after = _read(conn, since=held)

    assert [s["span_id"] for s in after["spans"]] == ["s2", "s3"] and after["since"] == held
    assert after["cursor"] == first["cursor"]
    assert _read(conn, since=first["cursor"])["spans"] == []


def test_at_most_a_cap_of_spans_come_back_and_they_are_the_newest(conn):
    _run(conn, "t1")
    for n in range(SPAN_CAP + 7):
        _span(conn, "t1", f"s{n}", tool="bash")
    spans = _read(conn)["spans"]
    assert len(spans) == SPAN_CAP and spans[-1]["span_id"] == f"s{SPAN_CAP + 6}" and spans[0]["span_id"] == "s7"


def test_a_trace_replay_of_a_long_run_keeps_its_newest_spans_as_the_live_read_does(conn):
    _run(conn, "long")
    for n in range(SPAN_CAP + 5):
        _span(conn, "long", f"s{n}", tool="bash")
    spans = _read(conn, trace="long")["spans"]
    assert len(spans) == SPAN_CAP and spans[0]["span_id"] == "s5" and spans[-1]["span_id"] == f"s{SPAN_CAP + 4}"


def test_a_replay_cut_at_the_cap_on_runs_says_so_and_one_within_it_does_not(conn, monkeypatch):
    _run(conn, "main", started=NOW - 3 * WINDOW_MS)
    for n in range(3):
        _run(conn, f"child{n}", started=NOW - 3 * WINDOW_MS + (n + 1) * MIN, parent="main")
        _span(conn, f"child{n}", "s", tool="bash", ts=NOW - 3 * WINDOW_MS + (n + 1) * MIN)
    assert _read(conn, trace="main")["tree_partial"] is False

    monkeypatch.setattr(overview, "TREE_CAP", 3)
    assert _read(conn, trace="main")["tree_partial"] is True, "four runs, a cap of three"
    monkeypatch.setattr(overview, "TREE_CAP", 4)
    assert _read(conn, trace="main")["tree_partial"] is False, "exactly the cap is not a cut"
    assert _read(conn)["tree_partial"] is False, "the live read asks for no tree"


def test_a_trace_replays_that_runs_own_spans_whatever_their_age_and_its_run_alone(conn):
    _run(conn, "old", started=NOW - 3 * WINDOW_MS)
    _span(conn, "old", "a", tool="bash", ts=NOW - 3 * WINDOW_MS + MIN)
    _span(conn, "old", "b", kind="model_call", provider="anthropic", model="m", ts=NOW - 3 * WINDOW_MS + 2 * MIN)
    _run(conn, "new")
    _span(conn, "new", "c", tool="bash")

    got = _read(conn, trace="old")

    assert [s["span_id"] for s in got["spans"]] == ["a", "b"] and [r["trace_id"] for r in got["runs"]] == ["old"] and got["trace"] == "old"


def test_a_trace_replay_takes_the_runs_readers_and_sub_agents_at_any_depth_and_nobody_elses(conn):
    _run(conn, "main", started=NOW - 3 * WINDOW_MS)
    _run(conn, "reader", started=NOW - 3 * WINDOW_MS + MIN, parent="main", title="Read the mail")
    _run(conn, "grandchild", started=NOW - 3 * WINDOW_MS + 2 * MIN, parent="reader")
    _run(conn, "stranger", started=NOW - 3 * WINDOW_MS)
    for trace, span, at in (("main", "m", 1), ("reader", "r", 2), ("grandchild", "g", 3), ("stranger", "x", 4)):
        _span(conn, trace, span, tool="bash", ts=NOW - 3 * WINDOW_MS + at * MIN)
    with conn:
        conn.execute("UPDATE runs SET parent_trace_id = 'grandchild' WHERE trace_id = 'main'")   # a loop in the rows must not hang the read

    got = _read(conn, trace="main")

    assert [s["span_id"] for s in got["spans"]] == ["m", "r", "g"]
    assert {r["trace_id"] for r in got["runs"]} == {"main", "reader", "grandchild"}
    assert {r["trace_id"]: r["parent_trace_id"] for r in got["runs"]}["reader"] == "main"


def test_runs_are_the_hours_runs_plus_any_still_going_with_sub_agents_linked_to_their_parent(conn):
    _run(conn, "going", started=NOW - 3 * WINDOW_MS, status="running", prompt="a long job")
    _run(conn, "parked", started=NOW - 2 * WINDOW_MS, status="needs_approval")
    _run(conn, "gone", started=NOW - 2 * WINDOW_MS, status="ok")
    _run(conn, "main")
    _run(conn, "child", started=NOW - 4 * MIN, parent="main", title="Research the thing")
    _run(conn, "failed", started=NOW - 3 * MIN, status="error")

    runs = {r["trace_id"]: r for r in _read(conn)["runs"]}

    assert set(runs) == {"going", "parked", "main", "child", "failed"}
    assert (runs["going"]["state"], runs["going"]["live"]) == ("running", True)
    assert (runs["parked"]["state"], runs["parked"]["live"]) == ("waiting", True)
    assert (runs["main"]["state"], runs["main"]["live"], runs["failed"]["state"]) == ("ok", False, "failed")
    assert (runs["child"]["parent_trace_id"], runs["child"]["title"], runs["child"]["depth"]) == ("main", "Research the thing", 1)
    assert runs["main"]["title"] == "what is on my calendar"


def test_a_run_waiting_on_the_owner_is_never_cut_by_the_cap_however_busy_the_hour_was(conn, monkeypatch):
    """The cap came after the OR, so with more runs in the hour than the cap, a run parked on the owner."""
    monkeypatch.setattr(overview, "RUN_CAP", 3)
    _run(conn, "held-old", started=NOW - 3 * WINDOW_MS, status="needs_approval")
    _run(conn, "held-in-hour", started=NOW - 55 * MIN, status="needs_spec")
    for i in range(6):
        _run(conn, f"busy{i}", started=NOW - (30 - i) * MIN)

    runs = {r["trace_id"]: r for r in _read(conn)["runs"]}

    assert {"held-old", "held-in-hour"} <= set(runs)
    assert [runs[t]["state"] for t in ("held-old", "held-in-hour")] == ["waiting", "waiting"]
    assert sum(1 for t in runs if t.startswith("busy")) == 3, "the cap still holds for the runs that are only recent"


def test_a_run_a_span_names_is_listed_even_when_it_began_before_the_window(conn):
    _run(conn, "long", started=NOW - 5 * WINDOW_MS, status="ok")
    _span(conn, "long", "x", tool="bash", ts=NOW - MIN)
    assert [r["trace_id"] for r in _read(conn)["runs"]] == ["long"]


def test_the_days_facts_count_calls_by_verdict_and_say_how_much_input_the_cache_served(conn):
    _run(conn, "t1")
    _span(conn, "t1", "m1", kind="model_call", provider="anthropic", model="m", tokens_in=100, tokens_out=50, cache_read=300, cache_write=100,
          ts=NOW - 20 * 60 * MIN)
    _span(conn, "t1", "t-ok", tool="bash")
    _span(conn, "t1", "t-no", tool="bash", allowed=0, status="denied")
    _span(conn, "t1", "t-ask", tool="bash", status="needs_approval")
    _span(conn, "t1", "too-old", tool="bash", ts=NOW - 25 * 60 * MIN)
    _run(conn, "child", parent="t1")
    audit = [{"span_id": "t-ok", "decision": "allow", "host": "a.example", "ts_ms": 5, "tool": "web_fetch"},
             {"span_id": "t-ok", "decision": "executed", "host": "a.example", "ts_ms": 6, "tool": "web_fetch"},
             {"span_id": "x", "decision": "allow", "host": "b.example", "ts_ms": 7, "tool": "mcp__gmail__search"},
             {"span_id": "y", "decision": "deny", "host": "evil.example", "ts_ms": 8, "tool": "web_fetch"},
             {"span_id": "z", "decision": "allow", "host": "", "ts_ms": 9, "tool": "bash"}]

    got = _read(conn, audit=audit)

    assert got["facts"] == {"runs": 1, "model_calls": 1, "tool_calls": 3, "allowed": 1, "held": 1, "approved": 0, "denied": 1, "tokens_in": 100,
                            "tokens_out": 50, "cache_read": 300, "cache_write": 100, "cache_pct": 60, "hosts": 2, "last_run_ts": NOW - 5 * MIN, "reached": [], "reached_partial": True, "today": {"runs": 1, "refused": 1},
                            "today_runs": [{"trace_id": "t1", "title": "what is on my calendar", "state": "ok", "started_ts": NOW - 5 * MIN, "ended_ts": NOW - MIN}]}
    assert [(h["host"], h["calls"], h["via"]) for h in got["hosts"]] == [("a.example", 1, ["edge"]), ("b.example", 1, ["gmail"])]


def test_the_days_runs_are_listed_behind_the_count_the_page_says_as_earlier_runs_and_a_reader_is_none_of_them(conn):
    midnight = start_of_today_ms(NOW)
    _run(conn, "old", started=midnight - 3 * MIN)                      # yesterday evening: the 24 hours reach it, the day does not
    _run(conn, "early", started=midnight + 5 * MIN, title="Morning brief")
    _run(conn, "held", started=midnight + 20 * MIN, status="needs_spec")
    _run(conn, "reader", started=midnight + 21 * MIN, parent="held")
    got = _read(conn)["facts"]
    assert got["today"]["runs"] == 2
    assert [(r["trace_id"], r["title"], r["state"]) for r in got["today_runs"]] == [("held", "what is on my calendar", "waiting"), ("early", "Morning brief", "ok")]
    assert [r["started_ts"] for r in got["today_runs"]] == [midnight + 20 * MIN, midnight + 5 * MIN]


def test_the_days_runs_are_cut_at_the_cap_and_the_count_still_says_how_many_there_were(conn, monkeypatch):
    monkeypatch.setattr(overview, "RUN_CAP", 3)
    midnight = start_of_today_ms(NOW)
    for i in range(5):
        _run(conn, f"r{i}", started=midnight + (i + 1) * MIN)
    got = _read(conn)["facts"]
    assert got["today"]["runs"] == 5
    assert [r["trace_id"] for r in got["today_runs"]] == ["r4", "r3", "r2"]


def test_a_host_a_span_names_is_listed_past_the_cut(conn):
    _run(conn, "t1")
    _span(conn, "t1", "rare", tool="web_fetch")
    audit = [{"span_id": f"s{n}", "decision": "allow", "host": f"h{n:02}.example", "ts_ms": n, "tool": "web_fetch"} for n in range(30)
             for _ in range(2)] + [{"trace_id": "t1", "span_id": "rare", "decision": "allow", "host": "zz-rare.example", "ts_ms": 1, "tool": "web_fetch"}]
    got = _read(conn, audit=audit)
    names = [h["host"] for h in got["hosts"]]
    assert len(names) == overview.HOST_CAP + 1 and "zz-rare.example" in names and got["facts"]["hosts"] == 31


def test_providers_are_the_chain_in_order_then_any_other_that_answered(conn):
    _run(conn, "t1")
    _span(conn, "t1", "m1", kind="model_call", provider="anthropic", model="m")
    _span(conn, "t1", "m2", kind="model_call", provider="anthropic", model="m")
    _span(conn, "t1", "m3", kind="model_call", provider="ollama-local", model="q")

    rows = _read(conn, chain=["ollama-local", "openai", "ollama-local"])["providers"]

    assert [(r["slug"], r["in_chain"], r["calls"]) for r in rows] == [("ollama-local", True, 1), ("openai", True, 0), ("anthropic", False, 2)]
    assert all(r["name"] for r in rows)


def test_plugins_are_the_installed_ones_then_any_a_call_named_and_live_means_the_broker_lists_a_room(conn):
    _run(conn, "t1")
    _span(conn, "t1", "c1", tool="mcp__removed__thing")
    installed = [{"name": "gmail", "title": "Gmail", "hosts": ["gmail.googleapis.com"], "secrets": ["token"], "lan": []},
                 {"name": "files", "title": "Files", "hosts": [], "secrets": [], "lan": []}]
    rooms = [{"plugin": "gmail", "room": "r1", "started": NOW / 1000 - 90, "busy": True, "hosts": ["gmail.googleapis.com", "oauth2.googleapis.com"], "trace": "t1"}]

    got = _read(conn, installed=installed, rooms=rooms)["plugins"]

    assert [(p["name"], p["installed"], p["live"]) for p in got] == [("gmail", True, True), ("files", True, False), ("removed", False, False)]
    assert (got[0]["busy"], got[0]["up_s"], got[0]["hosts"], got[0]["trace"]) == (True, 90, ["gmail.googleapis.com", "oauth2.googleapis.com"], "t1")
    assert (got[1]["hosts"], got[1]["up_s"], got[1]["trace"]) == ([], None, None)
    assert (got[0]["secrets"], got[2]["secrets"], got[2]["lan"]) == (["token"], [], [])


def test_a_room_lists_the_names_of_its_secrets_and_the_lan_hosts_it_is_pinned_to_and_never_a_value(conn):
    """A live room says what it holds itself; a stopped plugin says what its accepted spec would hand it. Only names, and for a LAN host its name, address and pin."""
    lan = [{"host": "node1.home.arpa", "address": "10.123.0.5", "port": 8006, "scheme": "https", "tls": "ca", "pin": "sha256:" + "ab" * 32}]
    installed = [{"name": "proxmox", "title": "Proxmox", "hosts": [], "secrets": ["token-id", "token-secret"], "lan": lan},
                 {"name": "mail", "title": "Mail", "hosts": [], "secrets": ["from-spec"], "lan": []}]
    rooms = [{"plugin": "mail", "room": "r", "started": NOW / 1000, "busy": False, "hosts": [], "trace": None, "secrets": ["from-the-room"]}]

    proxmox, mail = _read(conn, installed=installed, rooms=rooms)["plugins"]

    assert (proxmox["secrets"], proxmox["lan"]) == (["token-id", "token-secret"], lan)
    assert mail["secrets"] == ["from-the-room"]


def test_a_broker_nobody_could_ask_is_said_so_and_no_plugin_reads_live(conn):
    got = _read(conn, installed=[{"name": "gmail", "title": "Gmail", "hosts": []}], rooms=None)
    assert got["rooms_read"] is False and got["plugins"][0]["live"] is False


def test_pending_cards_come_as_the_few_fields_a_strip_draws_and_only_live_runs_are_flying(conn):
    _run(conn, "going", status="running")
    _run(conn, "done")
    card = {"id": 7, "trace_id": "going", "span_id": "s", "tool": "mcp__gmail__create_draft", "plugin": "gmail", "rule": "plugin-ask", "kind": "plugin_tool",
            "sentence": "Create a draft", "plain": "", "requested_at": NOW - MIN, "run_title": None, "parent_trace_id": None,
            "preview": {"action": "a private body"}, "input_digest": "secret-ish"}
    flying = [{"trace_id": "going", "last": "routed", "model": "anthropic/claude", "tool": "mcp__gmail__search", "plugin": "gmail", "tool_span": "c9",
               "tool_ts": NOW - 2_000, "left_out": "x"},
              {"trace_id": "done", "last": "delta", "model": None}, {"trace_id": "elsewhere", "last": "routed", "model": None}]

    got = _read(conn, cards=[card], flying=flying)

    assert got["needs"] == [{k: card[k] for k in ("id", "trace_id", "span_id", "tool", "plugin", "rule", "kind", "sentence", "plain", "requested_at",
                                                   "run_title", "parent_trace_id")}]
    assert got["flying"] == [{"trace_id": "going", "last": "routed", "model": "anthropic/claude", "tool": "mcp__gmail__search", "plugin": "gmail",
                              "tool_span": "c9", "tool_ts": NOW - 2_000}]


def test_a_tool_call_whose_row_says_nothing_takes_its_verdict_from_the_gateways_line(conn):
    """`allowed` NULL is what an unpoliced lane would write: the audit line is then the only account, and a refusal there is not shown as Allowed."""
    _run(conn, "t1")
    for span in ("quiet", "no", "ask", "approved"):
        _span(conn, "t1", span, tool="bash", allowed=None)
    audit = [{"trace_id": "t1", "span_id": "no", "decision": "deny", "rule": "containment"},
             {"trace_id": "t1", "span_id": "ask", "decision": "need_approval", "rule": "plugin-ask"},
             {"trace_id": "t1", "span_id": "approved", "decision": "need_approval", "rule": "plugin-ask"},
             {"trace_id": "t1", "span_id": "approved", "decision": "allow", "rule": "owner-approved"}]

    got = {s["span_id"]: s["verdict"] for s in _read(conn, audit=audit)["spans"]}

    assert got == {"quiet": "allowed", "no": "denied", "ask": "held", "approved": "allowed"}


def test_a_call_the_gateway_did_not_perform_is_no_host_reached_and_a_call_counts_once_however_many_lines_name_its_host(conn):
    audit = [{"trace_id": "t", "span_id": "a", "decision": "allow", "host": "up.example", "ts_ms": 1, "tool": "web_fetch"},
             {"trace_id": "t", "span_id": "a", "decision": "executed", "host": "up.example", "ts_ms": 2, "tool": "web_fetch"},
             {"trace_id": "t", "span_id": "b", "decision": "allow", "host": "refused-dial.example", "ts_ms": 3, "tool": "web_fetch"},
             {"trace_id": "t", "span_id": "b", "decision": "not_run", "host": "refused-dial.example", "ts_ms": 4, "tool": "web_fetch"},
             {"trace_id": "t", "span_id": "c", "decision": "executed", "host": "outcome-only.example", "ts_ms": 5, "tool": "web_fetch"}]

    got = _read(conn, audit=audit)

    assert [(h["host"], h["calls"]) for h in got["hosts"]] == [("outcome-only.example", 1), ("up.example", 1)]
    assert got["facts"]["hosts"] == 2


def test_the_read_says_when_the_gateways_lines_were_cut(conn):
    assert _read(conn, audit_partial=True)["audit_partial"] is True


def test_a_model_call_carries_what_it_cost_and_a_tool_call_none(conn):
    _run(conn, "t1")
    _span(conn, "t1", "m1", kind="model_call", provider="anthropic", model="m", cost=0.0123)
    _span(conn, "t1", "m2", kind="model_call", provider="ollama-local", model="q", cost=0.0)
    _span(conn, "t1", "c1", tool="bash")
    assert [s["cost"] for s in _read(conn)["spans"]] == [0.0123, 0.0, None]


def test_a_member_the_chain_passed_over_is_a_skip_beside_the_spans_and_never_among_them(conn):
    _run(conn, "t1")
    _span(conn, "t1", "m1", kind="model_call", provider="anthropic", model="m")
    _span(conn, "t1", "k1", kind="model_skip", provider="openai", model="gpt", status="skipped", latency_ms=0, ts=NOW - 3 * MIN,
          input_summary='{"model": "gpt", "status": "cooling", "reason": "rate limited, cooling for 40 s", "unavailable_until": 1}')
    _span(conn, "t1", "k2", kind="model_skip", provider="groq", model="llama", status="failed", latency_ms=1200, ts=NOW - 2 * MIN, input_summary="not json")
    _span(conn, "t1", "k-old", kind="model_skip", provider="openai", model="gpt", status="skipped", ts=NOW - WINDOW_MS - MIN)

    got = _read(conn)

    assert [s["span_id"] for s in got["spans"]] == ["m1"]
    first, second = got["skips"]
    assert (first["span_id"], first["provider"], first["model"], first["status"], first["reason"]) == ("k1", "openai", "gpt", "skipped", "rate limited, cooling for 40 s")
    assert (second["span_id"], second["status"], second["reason"], second["latency_ms"]) == ("k2", "failed", None, 1200)
    assert {"id", "trace_id", "ts"} <= set(first)
    assert [s["span_id"] for s in _read(conn, since=got["skips"][0]["id"])["skips"]] == ["k2"]
    assert [s["span_id"] for s in _read(conn, trace="t1")["skips"]] == ["k1", "k2", "k-old"]


def _approval(conn, trace, span, *, asked, decided=None, decision=None, tool="mcp__gmail__create_draft", rule="plugin-ask", via="single"):
    with conn:
        conn.execute("INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, decided_at, decision, decided_via) VALUES (?, ?, 'work', ?, ?, 'r', ?, ?, ?, ?)",
                     (trace, span, tool, rule, asked, decided, decision, via))


def test_an_approval_decided_in_the_hour_says_what_was_decided_and_how_long_the_owner_took(conn):
    _run(conn, "t1")
    _approval(conn, "t1", "a", asked=NOW - 10 * MIN, decided=NOW - 10 * MIN + 4_700, decision="approved")
    _approval(conn, "t1", "b", asked=NOW - 9 * MIN, decided=NOW - 8 * MIN, decision="denied", tool="bash", rule="irreversible")
    _approval(conn, "t1", "pending", asked=NOW - MIN)
    _approval(conn, "t1", "expired", asked=NOW - 30 * MIN, decided=NOW - 5 * MIN, decision="expired", via="expired")
    _approval(conn, "t1", "long-ago", asked=NOW - 3 * WINDOW_MS, decided=NOW - 3 * WINDOW_MS + 1_000, decision="approved")

    got = _read(conn)["decided"]

    assert [(d["span_id"], d["decision"], d["wait_ms"], d["origin"]) for d in got] == [("b", "denied", 60_000, "built-in"), ("a", "approved", 4_700, "gmail")]
    assert (got[1]["requested_at"], got[1]["decided_at"], got[1]["tool"], got[1]["rule"]) == (NOW - 10 * MIN, NOW - 10 * MIN + 4_700, "mcp__gmail__create_draft", "plugin-ask")


def test_a_trace_replay_lists_the_approvals_of_the_run_and_its_children_whatever_their_age(conn):
    _run(conn, "main", started=NOW - 3 * WINDOW_MS)
    _run(conn, "child", started=NOW - 3 * WINDOW_MS, parent="main")
    _run(conn, "other", started=NOW - 3 * WINDOW_MS)
    _approval(conn, "main", "a", asked=NOW - 3 * WINDOW_MS, decided=NOW - 3 * WINDOW_MS + 2_000, decision="approved")
    _approval(conn, "child", "b", asked=NOW - 3 * WINDOW_MS, decided=NOW - 3 * WINDOW_MS + 3_000, decision="denied")
    _approval(conn, "other", "c", asked=NOW - 3 * WINDOW_MS, decided=NOW - 3 * WINDOW_MS + 1_000, decision="approved")
    assert sorted(d["span_id"] for d in _read(conn, trace="main")["decided"]) == ["a", "b"]


def test_a_span_says_what_the_gateway_gave_as_its_reason_when_it_decided_how_long_it_took_whether_a_ticket_went_out_and_who_performed_it(conn):
    _run(conn, "t1")
    _span(conn, "t1", "sh", tool="bash")
    _span(conn, "t1", "web", tool="web_fetch")
    _span(conn, "t1", "dead", tool="web_fetch")
    _span(conn, "t1", "refused", tool="bash")
    _span(conn, "t1", "no", tool="web_fetch", allowed=0, status="denied")
    audit = [{"trace_id": "t1", "span_id": "sh", "decision": "allow", "rule": "allowed", "reason": "inside the workspace", "ts_ms": NOW - 4 * MIN, "latency_us": 2_100, "ticket": True},
             {"trace_id": "t1", "span_id": "sh", "decision": "executed", "rule": "runner-exec", "reason": "the command ran", "ts_ms": NOW - 4 * MIN + 900, "latency_us": 99},
             {"trace_id": "t1", "span_id": "web", "decision": "allow", "rule": "allowed", "reason": "on the list", "ts_ms": NOW - 3 * MIN, "latency_us": 800},
             {"trace_id": "t1", "span_id": "web", "decision": "executed", "rule": "broker-fetched", "ts_ms": NOW - 3 * MIN + 300},
             {"trace_id": "t1", "span_id": "dead", "decision": "allow", "rule": "allowed", "ts_ms": NOW - 2 * MIN, "latency_us": 700},
             {"trace_id": "t1", "span_id": "dead", "decision": "not_run", "rule": "broker-dispatch-failed", "reason": "no route to host", "ts_ms": NOW - 2 * MIN + 5},
             {"trace_id": "t1", "span_id": "refused", "decision": "allow", "rule": "allowed", "ts_ms": NOW - MIN, "ticket": True},
             {"trace_id": "t1", "span_id": "refused", "decision": "executed", "rule": "runner-refused-unsigned", "reason": "expired", "ts_ms": NOW - MIN + 5},
             {"trace_id": "t1", "span_id": "no", "decision": "deny", "rule": "egress-not-allowlisted", "reason": "that host is not on the list", "ts_ms": NOW - 30_000, "latency_us": 400}]

    sh, web, dead, refused, no = _read(conn, audit=audit)["spans"]

    assert (sh["reason"], sh["sentinel_at"], sh["sentinel_us"], sh["ticket"], sh["outcome"], sh["not_run"]) == ("inside the workspace", NOW - 4 * MIN, 2_100, True, "runner-exec", None)
    assert (web["reason"], web["sentinel_us"], web["ticket"], web["outcome"]) == ("on the list", 800, False, "broker-fetched"), "an allow line with no ticket says none went out"
    assert (dead["outcome"], dead["sentinel_at"]) == (None, NOW - 2 * MIN), "a fetch that failed did not reach, so it names no outcome"
    assert dead["not_run"] == "no route to host", "and why it was not run is said, not dropped"
    assert (refused["ticket"], refused["outcome"]) == (True, None), "the runner refusing the ticket is no outcome either"
    assert (no["reason"], no["rule"], no["sentinel_at"], no["sentinel_us"], no["ticket"], no["outcome"]) == (
        "that host is not on the list", "egress-not-allowlisted", NOW - 30_000, 400, False, None)


def test_a_span_with_no_gateway_line_has_none_of_it_and_does_not_say_no_ticket_went_out(conn):
    _run(conn, "t1")
    _span(conn, "t1", "quiet", tool="bash")
    _span(conn, "t1", "outcome-only", tool="web_fetch")
    quiet, only = _read(conn, audit=[{"trace_id": "t1", "span_id": "outcome-only", "decision": "executed", "rule": "broker-fetched", "ts_ms": NOW - MIN}])["spans"]
    assert [quiet[k] for k in ("reason", "sentinel_at", "sentinel_us", "outcome", "not_run", "ticket")] == [None] * 6
    assert (only["outcome"], only["ticket"]) == ("broker-fetched", None), "no allow line was joined, so whether a ticket went out is not known"


def test_verdicts_are_read_only_for_the_calls_asked_about_and_not_for_the_whole_days_lines():
    lines = [{"trace_id": "t", "span_id": "a", "decision": "allow", "rule": "allowed", "ts_ms": 1},
             {"trace_id": "t", "span_id": "b", "decision": "deny", "rule": "x", "ts_ms": 2},
             {"trace_id": "u", "tool_use_id": "a", "decision": "allow", "rule": "y", "ts_ms": 3}]
    assert set(overview._audited(lines, {("t", "a")})) == {("t", "a", "allow")}
    assert overview._audited(lines, set()) == {}


def test_a_call_held_and_then_approved_counts_once_and_is_said_to_have_been_approved(conn):
    _run(conn, "t1")
    _span(conn, "t1", "ask", tool="mcp__gmail__create_draft", allowed=0, status="needs_approval", ts=NOW - 5 * MIN)
    _span(conn, "t1", "ask", tool="mcp__gmail__create_draft", allowed=1, status="ok", ts=NOW - 4 * MIN)
    _span(conn, "t1", "waiting", tool="bash", allowed=0, status="needs_approval")
    _span(conn, "t1", "declined", tool="bash", allowed=0, status="needs_approval", ts=NOW - 5 * MIN)
    _span(conn, "t1", "declined", tool="bash", allowed=0, status="denied", ts=NOW - 4 * MIN)
    _span(conn, "t1", "plain", tool="bash", allowed=1, status="ok")

    facts = _read(conn)["facts"]

    assert (facts["tool_calls"], facts["allowed"], facts["held"], facts["approved"], facts["denied"]) == (4, 2, 1, 1, 1)
    assert facts["allowed"] + facts["held"] + facts["denied"] == facts["tool_calls"]


def test_a_call_nobody_policed_is_counted_by_the_gateways_line_in_the_days_facts_as_in_the_spans(conn):
    _run(conn, "t1")
    for span in ("quiet", "no", "ask", "approved"):
        _span(conn, "t1", span, tool="bash", allowed=None)
    audit = [{"trace_id": "t1", "span_id": "no", "decision": "deny", "rule": "containment"},
             {"trace_id": "t1", "span_id": "ask", "decision": "need_approval", "rule": "plugin-ask"},
             {"trace_id": "t1", "span_id": "approved", "decision": "need_approval", "rule": "plugin-ask"},
             {"trace_id": "t1", "span_id": "approved", "decision": "allow", "rule": "owner-approved"}]

    facts = _read(conn, audit=audit)["facts"]

    assert (facts["tool_calls"], facts["allowed"], facts["held"], facts["denied"]) == (4, 2, 1, 1)


def test_the_days_spend_is_what_the_ledger_priced_since_local_midnight_beside_the_console_setting_it_was_handed_as_a_hint(conn):
    _run(conn, "t1")
    midnight = start_of_today_ms(NOW)
    _span(conn, "t1", "before", kind="model_call", provider="anthropic", model="m", cost=9.0, ts=midnight - 1)
    _span(conn, "t1", "a", kind="model_call", provider="anthropic", model="m", cost=0.25, ts=midnight)
    _span(conn, "t1", "b", kind="model_call", provider="anthropic", model="m", cost=0.5, ts=midnight)
    _span(conn, "t1", "free", kind="model_call", provider="ollama-local", model="q", cost=0.0, ts=midnight)

    assert _read(conn, hint_ceiling=3.0)["spend"] == {"spent": 0.75, "hint_ceiling": 3.0, "since": midnight}


def test_a_ledger_that_cannot_be_read_leaves_the_spend_unknown_and_does_not_fail_the_read(conn, monkeypatch):
    def broken(*_):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(overview, "spent_today", broken)
    assert _read(conn, hint_ceiling=3.0)["spend"] == {"spent": None, "hint_ceiling": 3.0, "since": start_of_today_ms(NOW)}


def test_a_call_held_answered_and_held_again_is_approved_by_the_answer_that_followed_its_first_hold(conn):
    _run(conn, "t1")
    _span(conn, "t1", "ask", tool="bash", allowed=0, status="needs_approval", ts=NOW - 6 * MIN)
    _span(conn, "t1", "ask", tool="bash", allowed=1, status="ok", ts=NOW - 5 * MIN)
    _span(conn, "t1", "ask", tool="bash", allowed=0, status="needs_approval", ts=NOW - 4 * MIN)

    facts = _read(conn)["facts"]

    assert (facts["tool_calls"], facts["allowed"], facts["held"], facts["approved"], facts["denied"]) == (2, 1, 1, 1, 0)


def test_a_call_held_and_approved_twice_is_two_approvals_of_one_call_each(conn):
    _run(conn, "t1")
    for at, status, allowed in ((7, "needs_approval", 0), (6, "ok", 1), (5, "needs_approval", 0), (4, "ok", 1)):
        _span(conn, "t1", "ask", tool="bash", allowed=allowed, status=status, ts=NOW - at * MIN)

    facts = _read(conn)["facts"]

    assert (facts["tool_calls"], facts["allowed"], facts["held"], facts["approved"], facts["denied"]) == (2, 2, 0, 2, 0)
    assert facts["approved"] <= facts["allowed"], "`approved` is how many of `allowed` were first held"


def test_the_facts_ask_the_database_once_however_many_calls_were_held(conn):
    def queries_for(spans: int) -> int:
        trace = f"t{spans}"
        _run(conn, trace)
        for n in range(spans):
            _span(conn, trace, f"a{n}", tool="bash", allowed=0, status="needs_approval", ts=NOW - 6 * MIN)
            _span(conn, trace, f"a{n}", tool="bash", allowed=1, status="ok", ts=NOW - 5 * MIN)
        seen: list[str] = []
        conn.set_trace_callback(seen.append)
        overview._facts(conn, NOW, 0, [], {})
        conn.set_trace_callback(None)
        return len(seen)

    assert queries_for(1) == queries_for(6)

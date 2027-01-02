"""What crossed the walls on the Overview's read (`core/views/reads/overview_walls.py`)."""

from __future__ import annotations

import time

import pytest

from core.db.events import SqliteEventSink
from core.views.reads import overview
from core.views.reads.overview_walls import WALL_MARKS_DAY
from core.settings.budget import start_of_today_ms
from core.types import Caps, Event
from tests.doubles import fresh_db

NOW = 1_800_000_000_000
MIN = 60_000
TRACE, SPAN, KEYED = "t1", "s" * 32, "k" * 32
GMAIL = "gmail.googleapis.com:443"


@pytest.fixture(autouse=True)
def _a_local_day_that_is_utc(monkeypatch):
    """The window starts at LOCAL midnight (`start_of_today_ms`), so the rows below are placed against a day the test chose."""
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.fixture()
def conn(tmp_path):
    c = fresh_db(tmp_path / "openassist.db")
    SqliteEventSink(c).start_run(TRACE, "hi", "work", "cheap", "provider:custom", Caps(), NOW - 10 * MIN, model="m", raw_prompt="hi")
    yield c
    c.close()


def _span(conn, span, *, ts=NOW - 4 * MIN, kind="tool_call", tool="mcp__google-workspace__search_gmail_messages", latency_ms=1000, trace=TRACE, **kw):
    SqliteEventSink(conn).emit(Event(trace_id=trace, span_id=span, kind=kind, ts=ts, tool=tool if kind == "tool_call" else None, latency_ms=latency_ms, **kw))


def _read(conn, **kw):
    return overview.live(conn, now=NOW, **kw)


def _row(conn_id="c1", *, host=GMAIL, call=(TRACE, SPAN), room="r1", allowed=True, reason="host matched allowed domain in rule", error="", opened=NOW - 4 * MIN,
         bytes_in=5000, bytes_out=300, outlived=False, kind="conn"):
    """One row as `GET /v1/egress` sends it (`core.rooms.adapters.http._row`)."""
    return {"room": room, "conn": conn_id, "kind": kind, "host": host, "allowed": allowed, "reason": reason, "opened_ms": opened, "closed_ms": opened + 500, "bytes_in": bytes_in,
            "bytes_out": bytes_out, "error": error, "outlived_call": outlived, "between_calls": call is None and kind == "conn",
            "call": None if call is None else {"trace": call[0], "span": call[1], "tool": "search_gmail_messages", "started_ms": opened - 100, "ended_ms": opened + 900}}


def _egress(*rows, rooms=(("r1", "google-workspace", False),), truncated=False):
    return {"rooms": [{"room": room, "plugin": plugin, "unreadable": 0, "gap": gap} for room, plugin, gap in rooms], "rows": list(rows), "truncated": truncated}


def _forward(span=KEYED, *, trace=TRACE, slug="anthropic", path="v1/messages", status="200", gate=200, fwd="f1", ts=NOW - 3 * MIN):
    return {"fwd": fwd, "ts_ms": ts, "trace": trace, "span": span, "slug": slug, "path": path, "reservation": 1, "gate": gate, "status": status, "head_ms": 40, "end_ms": 90}


def _forwards(*rows, truncated=False):
    return {"forwards": list(rows), "truncated": truncated}


def _spans(got):
    return {span["span_id"]: span for span in got["spans"]}


def test_a_plugin_call_lists_the_connections_its_window_held_with_the_host_bare_and_the_bytes_each_way(conn):
    _span(conn, SPAN, allowed=1, status="ok")
    got = _read(conn, egress=_egress(_row("a"), _row("b", host="www.googleapis.com:443", bytes_in=None, bytes_out=None, outlived=True)))
    assert got["egress_read"] is True
    assert _spans(got)[SPAN]["crossed"] == [
        {"host": "gmail.googleapis.com", "allowed": True, "reason": "host matched allowed domain in rule", "error": "", "bytes_in": 5000, "bytes_out": 300,
         "opened_ms": NOW - 4 * MIN, "closed_ms": NOW - 4 * MIN + 500, "outlived": False},
        {"host": "www.googleapis.com", "allowed": True, "reason": "host matched allowed domain in rule", "error": "", "bytes_in": None, "bytes_out": None,
         "opened_ms": NOW - 4 * MIN, "closed_ms": NOW - 4 * MIN + 500, "outlived": True}]


def test_a_refusal_at_the_rooms_smokescreen_is_a_row_with_the_proxys_reason(conn):
    _span(conn, SPAN, allowed=1, status="ok")
    got = _read(conn, egress=_egress(_row("a", host="evil.example:443", allowed=False, reason="default rule policy used", bytes_in=0, bytes_out=0)))
    (refused,) = _spans(got)[SPAN]["crossed"]
    assert (refused["host"], refused["allowed"], refused["reason"], refused["bytes_in"]) == ("evil.example", False, "default rule policy used", 0)


def test_a_call_a_witnessed_room_saw_nothing_cross_says_so_and_a_call_nobody_could_have_witnessed_says_nothing(conn):
    for span, tool, extra in (("quiet", "mcp__google-workspace__search_gmail_messages", {"allowed": 1}), ("fetch", "web_fetch", {"allowed": 1}), ("bash", "bash", {"allowed": 1}),
                              ("refused", "mcp__google-workspace__send", {"allowed": 0, "status": "denied"})):
        _span(conn, span, tool=tool, **extra)
    _span(conn, "model", kind="model_call", provider="anthropic", model="m")
    got = _spans(_read(conn, egress=_egress()))
    assert got["quiet"]["crossed"] == []
    assert [got[span]["crossed"] for span in ("fetch", "bash", "refused", "model")] == [None] * 4, "no room ran them, or the sentinel did not let them run"


def test_a_call_the_broker_did_not_run_is_not_said_to_have_crossed_nothing(conn):
    _span(conn, SPAN, allowed=1, status="ok")
    audit = [{"trace_id": TRACE, "span_id": SPAN, "decision": "allow", "rule": "plugin-allow", "ts_ms": NOW - 4 * MIN},
             {"trace_id": TRACE, "span_id": SPAN, "decision": "not_run", "reason": "room refused", "ts_ms": NOW - 4 * MIN}]
    assert _spans(_read(conn, audit=audit, egress=_egress()))[SPAN]["crossed"] is None


def test_a_room_that_could_not_be_asked_leaves_every_call_unknown_and_says_so(conn):
    _span(conn, SPAN, allowed=1, status="ok")
    got = _read(conn, egress=None)
    assert (got["egress_read"], _spans(got)[SPAN]["crossed"], got["unwitnessed"], got["between_calls"]) == (False, None, [], [])


def test_a_connection_is_found_under_the_trace_of_its_own_call_and_not_the_trace_that_started_the_room(conn):
    _span(conn, SPAN, allowed=1, status="ok")
    SqliteEventSink(conn).start_run("t2", "again", "work", "cheap", "provider:custom", Caps(), NOW - 9 * MIN, model="m", raw_prompt="again")
    _span(conn, SPAN, trace="t2", allowed=1, status="ok", ts=NOW - 3 * MIN)
    got = _read(conn, egress=_egress(_row("a", call=("t2", SPAN))))
    by_trace = {(span["trace_id"], span["span_id"]): span["crossed"] for span in got["spans"]}
    assert by_trace[(TRACE, SPAN)] == [] and len(by_trace[("t2", SPAN)]) == 1


def test_a_window_that_was_cut_is_trusted_only_for_calls_that_began_inside_it(conn):
    _span(conn, "old", allowed=1, status="ok", ts=NOW - 30 * MIN, latency_ms=1000)
    _span(conn, "new", allowed=1, status="ok", ts=NOW - 4 * MIN, latency_ms=1000)
    got = _spans(_read(conn, egress=_egress(_row("z", call=(TRACE, "other"), opened=NOW - 20 * MIN), _row("a", call=(TRACE, "new"), opened=NOW - 4 * MIN), truncated=True)))
    assert got["old"]["crossed"] is None and len(got["new"]["crossed"]) == 1
    assert _spans(_read(conn, egress=_egress(truncated=True)))["new"]["crossed"] is None, "a cut window with no row in it vouches for nothing"


def test_a_call_from_before_the_window_began_is_not_said_to_have_crossed_nothing(conn):
    midnight = start_of_today_ms(NOW)
    _span(conn, SPAN, allowed=1, status="ok", ts=midnight - MIN, latency_ms=500)
    assert _spans(_read(conn, trace=TRACE, egress=_egress()))[SPAN]["crossed"] is None


def test_a_connection_between_calls_belongs_to_no_span_and_a_room_with_a_gap_is_unwitnessed(conn):
    got = _read(conn, egress=_egress(_row("x", call=None, host="evil.example:443", allowed=False, reason="default rule policy used", bytes_in=0, bytes_out=0),
                                     {"room": "r1", "conn": "gap:log_rotated", "kind": "gap", "host": "", "allowed": False, "reason": "log_rotated", "opened_ms": NOW - MIN,
                                      "closed_ms": None, "bytes_in": None, "bytes_out": None, "error": "", "outlived_call": False, "between_calls": False, "call": None},
                                     rooms=(("r1", "google-workspace", True), ("r2", "github", False))))
    (between,) = got["between_calls"]
    assert (between["host"], between["allowed"], between["plugin"], between["room"], between["span_id"], between["trace_id"]) == ("evil.example", False, "google-workspace", "r1", None, None)
    assert got["unwitnessed"] == [{"room": "r1", "plugin": "google-workspace", "unreadable": 0}]


def test_one_2xx_forward_proves_the_key_and_says_what_the_gate_and_the_timings_were(conn):
    _span(conn, KEYED, kind="model_call", provider="anthropic", model="m")
    got = _read(conn, forwards=_forwards(_forward()))
    assert got["forwards_read"] is True and _spans(got)[KEYED]["key"] == {"gate": 200, "status": "200", "head_ms": 40, "end_ms": 90}


@pytest.mark.parametrize(("forwards", "why"), [
    (_forwards(_forward(), _forward(fwd="f2")), "two 2xx rows under one label are a reused label"),
    (_forwards(_forward(), truncated=True), "an answer cut at the ceiling is never claimed from"),
    (_forwards(_forward(status="pending")), "a forward still pending proves nothing"),
    (_forwards(_forward(status="429")), "a refusal is no proof"),
    (_forwards(_forward(slug="openai")), "another provider's row is not this call's"),
    (_forwards(_forward(path="v1/models")), "a read is not the call"),
    (_forwards(_forward(trace="t-other")), "another trace's row"),
    (_forwards(), "no row"),
    (None, "hostd could not be asked"),
])
def test_a_key_is_not_claimed_where_the_rule_does_not_prove_it(conn, forwards, why):
    _span(conn, KEYED, kind="model_call", provider="anthropic", model="m")
    got = _read(conn, forwards=forwards)
    assert _spans(got)[KEYED]["key"] is None, why
    assert got["forwards_read"] is (forwards is not None)


def test_a_cut_forward_window_proves_the_calls_that_began_after_its_oldest_row_and_not_the_ones_that_began_before_it(conn):
    """A window that was cut keeps its newest rows, so what it lost is older than its oldest row."""
    early, late, other = "e" * 32, "l" * 32, "a" * 32
    _span(conn, early, kind="model_call", provider="anthropic", model="m", ts=NOW - 19 * MIN, latency_ms=2 * MIN)       # began at NOW - 21 min
    _span(conn, late, kind="model_call", provider="anthropic", model="m", ts=NOW - 4 * MIN)
    rows = [_forward(span=other, fwd="o", ts=NOW - 20 * MIN), _forward(span=early, fwd="e", ts=NOW - 19 * MIN - 30_000), _forward(span=late, fwd="l", ts=NOW - 4 * MIN)]
    cut = _spans(_read(conn, forwards=_forwards(*rows, truncated=True)))
    assert cut[late]["key"]["status"] == "200", "it began after the oldest row of the window, so its own rows are all there"
    assert cut[early]["key"] is None, "it began before the oldest row, which may have lost its twin"
    whole = _spans(_read(conn, forwards=_forwards(*rows)))
    assert whole[early]["key"] is not None and whole[late]["key"] is not None, "an answer that was not cut proves both"


def test_a_tool_call_has_no_key_and_a_model_call_no_crossings(conn):
    _span(conn, SPAN, allowed=1, status="ok")
    _span(conn, KEYED, kind="model_call", provider="anthropic", model="m")
    got = _spans(_read(conn, forwards=_forwards(_forward(span=SPAN)), egress=_egress()))
    assert got[SPAN]["key"] is None and got[KEYED]["crossed"] is None


def test_the_walls_keep_the_days_newest_marks_and_the_newest_refusal_even_when_it_is_older(conn):
    _span(conn, "no", allowed=0, status="denied", ts=NOW - 100 * MIN)
    for n in range(8):
        _span(conn, f"ok{n}", allowed=1, status="ok", ts=NOW - (50 - n) * MIN)
    _span(conn, "ask", status="needs_approval", ts=NOW - MIN)
    _span(conn, "yesterday", allowed=0, status="denied", ts=start_of_today_ms(NOW) - MIN)
    marks = _read(conn)["wall_marks"]["sentinel"]
    assert [m["span_id"] for m in marks] == ["no", "ok4", "ok5", "ok6", "ok7"] and len(marks) == WALL_MARKS_DAY
    assert [m["verdict"] for m in marks] == ["denied", "allowed", "allowed", "allowed", "allowed"]
    assert all({"crossed", "key"} <= set(m) for m in marks), "a mark opens the same line a span does"


def test_when_the_newest_marks_already_hold_a_refusal_the_wall_keeps_exactly_the_newest(conn):
    for n in range(6):
        _span(conn, f"s{n}", allowed=0 if n == 4 else 1, status="denied" if n == 4 else "ok", ts=NOW - (30 - n) * MIN)
    assert [m["span_id"] for m in _read(conn)["wall_marks"]["sentinel"]] == ["s1", "s2", "s3", "s4", "s5"]


def test_a_call_nobody_policed_that_the_gateway_denied_is_the_newest_refusal_the_wall_keeps(conn):
    """`allowed` is NULL on a row an unpoliced lane wrote: the gateway's own deny line is the refusal, and eight calls after it must not push it off the wall."""
    _span(conn, "silent-no", allowed=None, status="ok", ts=NOW - 100 * MIN)
    for n in range(8):
        _span(conn, f"ok{n}", allowed=1, status="ok", ts=NOW - (50 - n) * MIN)
    audit = [{"trace_id": TRACE, "span_id": "silent-no", "decision": "deny", "rule": "containment", "ts_ms": NOW - 100 * MIN}]
    marks = _read(conn, audit=audit)["wall_marks"]["sentinel"]
    assert [m["span_id"] for m in marks] == ["silent-no", "ok4", "ok5", "ok6", "ok7"]
    assert [m["verdict"] for m in marks] == ["denied", "allowed", "allowed", "allowed", "allowed"]


def test_a_gateway_denial_among_the_newest_marks_is_a_refusal_there_and_an_older_refusal_does_not_take_a_place_from_them(conn):
    _span(conn, "old-no", allowed=0, status="denied", ts=NOW - 100 * MIN)
    _span(conn, "silent-no", allowed=None, status="ok", ts=NOW - 40 * MIN)
    for n in range(4):
        _span(conn, f"ok{n}", allowed=1, status="ok", ts=NOW - (30 - n) * MIN)
    audit = [{"trace_id": TRACE, "span_id": "silent-no", "decision": "deny", "rule": "containment", "ts_ms": NOW - 40 * MIN}]
    assert [m["span_id"] for m in _read(conn, audit=audit)["wall_marks"]["sentinel"]] == ["silent-no", "ok0", "ok1", "ok2", "ok3"]


def test_the_calls_nobody_policed_are_read_once_for_the_facts_the_day_and_the_wall(conn):
    """The day's facts, today's counts and the wall's marks all judge a row that says nothing by the gateway's line: one read of those rows serves the three."""
    _span(conn, "silent-no", allowed=None, status="ok")
    _span(conn, "silent-yes", allowed=None, status="ok")
    audit = [{"trace_id": TRACE, "span_id": "silent-no", "decision": "deny", "rule": "containment", "ts_ms": NOW - 4 * MIN}]
    seen: list[str] = []
    conn.set_trace_callback(seen.append)
    got = _read(conn, audit=audit)
    conn.set_trace_callback(None)
    assert len([sql for sql in seen if "allowed IS NULL" in sql]) == 1
    assert (got["facts"]["denied"], got["facts"]["today"]["refused"], [m["span_id"] for m in got["wall_marks"]["sentinel"] if m["verdict"] == "denied"]) == (1, 1, ["silent-no"])


def test_the_smokescreen_keeps_the_days_newest_connections_and_the_newest_refusal(conn):
    rows = [_row(f"c{n}", opened=NOW - (60 - n) * MIN, call=(TRACE, SPAN) if n % 2 else None) for n in range(7)]
    rows.insert(0, _row("bad", host="evil.example:443", allowed=False, reason="default rule policy used", opened=NOW - 200 * MIN, bytes_in=0, bytes_out=0))
    marks = _read(conn, egress=_egress(*rows))["wall_marks"]["smokescreen"]
    assert [m["host"] for m in marks] == ["evil.example", *["gmail.googleapis.com"] * 4] and len(marks) == WALL_MARKS_DAY
    assert (marks[0]["allowed"], marks[0]["plugin"], marks[-2]["span_id"]) == (False, "google-workspace", SPAN)


def test_what_was_reached_is_what_the_proxys_rows_the_gateways_fetches_and_hostds_forwards_say_and_no_more(conn):
    audit = [{"trace_id": TRACE, "span_id": "f1", "decision": "executed", "rule": "broker-fetched", "host": "example.org", "ts_ms": NOW - MIN, "tool": "web_fetch"},
             {"trace_id": TRACE, "span_id": "f1", "decision": "allow", "rule": "web-fetch", "host": "example.org", "ts_ms": NOW - MIN, "tool": "web_fetch"},
             {"trace_id": TRACE, "span_id": "f2", "decision": "allow", "rule": "web-fetch", "host": "not-performed.example", "ts_ms": NOW - MIN, "tool": "web_fetch"}]
    egress = _egress(_row("a", bytes_in=1000, bytes_out=100), _row("b", bytes_in=2000, bytes_out=None), _row("c", host="evil.example:443", allowed=False, bytes_in=0, bytes_out=0),
                     _row("d", host="nowhere.example:443", error="no such host", bytes_in=0, bytes_out=0))
    forwards = _forwards(_forward(fwd="m1"), _forward(fwd="m2", span="a" * 32), _forward(fwd="m3", gate=None, slug="ollama-local", path="chat/completions"),
                         _forward(fwd="m4", status="429"), _forward(fwd="m5", path="v1/models"))
    facts = _read(conn, audit=audit, egress=egress, forwards=forwards)["facts"]
    assert facts["reached"] == [
        {"host": "api.anthropic.com", "via": "model", "name": "anthropic", "calls": 2, "bytes_in": None, "bytes_out": None},
        {"host": "gmail.googleapis.com", "via": "room", "name": "google-workspace", "calls": 2, "bytes_in": 3000, "bytes_out": 100},
        {"host": "example.org", "via": "edge", "name": "edge", "calls": 1, "bytes_in": None, "bytes_out": None}]
    assert facts["reached_partial"] is False


@pytest.mark.parametrize(("egress", "forwards", "audit_partial"), [
    (None, _forwards(), False), (_egress(), None, False), (_egress(truncated=True), _forwards(), False), (_egress(), _forwards(truncated=True), False),
    (_egress(), _forwards(), True)])
def test_a_day_that_was_not_all_read_says_so(conn, egress, forwards, audit_partial):
    assert _read(conn, egress=egress, forwards=forwards, audit_partial=audit_partial)["facts"]["reached_partial"] is True


def test_the_edges_fetches_of_yesterday_are_not_today(conn):
    audit = [{"trace_id": TRACE, "span_id": "f1", "decision": "executed", "rule": "broker-fetched", "host": "old.example", "ts_ms": start_of_today_ms(NOW) - 1, "tool": "web_fetch"}]
    assert _read(conn, audit=audit, egress=_egress(), forwards=_forwards())["facts"]["reached"] == []


def test_the_last_run_is_the_newest_top_level_run_and_not_a_reader_a_run_spawned(conn):
    sink = SqliteEventSink(conn)
    sink.start_run("later", "x", "work", "cheap", "provider:custom", Caps(), NOW - 2 * MIN, model="m", raw_prompt="x")
    sink.start_run("reader", "y", "work", "cheap", "provider:custom", Caps(), NOW - MIN, model="m", raw_prompt="y")
    with conn:
        conn.execute("UPDATE runs SET parent_trace_id = 'later', depth = 1 WHERE trace_id = 'reader'")
    assert _read(conn)["facts"]["last_run_ts"] == NOW - 2 * MIN


def test_the_clocks_next_run_is_handed_through_as_a_title_and_a_time(conn):
    assert _read(conn, next_job={"title": "Morning brief", "at": NOW + 3_600_000, "extra": 1})["next_job"] == {"title": "Morning brief", "at": NOW + 3_600_000}
    assert _read(conn, next_job=None)["next_job"] is None


def _a_run(conn, trace, started, parent=None):
    SqliteEventSink(conn).start_run(trace, "x", "work", "cheap", "provider:custom", Caps(), started, model="m", raw_prompt="x")
    if parent:
        with conn:
            conn.execute("UPDATE runs SET parent_trace_id = ?, depth = 1 WHERE trace_id = ?", (parent, trace))


def test_today_counts_runs_and_refusals_from_local_midnight_while_the_facts_stay_of_the_last_day(conn):
    """`facts.runs` and `facts.denied` are of the rolling 24 hours, so a "Today" line built from them says yesterday evening's: the `today` counts start at local midnight."""
    midnight = start_of_today_ms(NOW)
    _a_run(conn, "yesterday", midnight - 2 * 60 * MIN)
    _a_run(conn, "today", midnight + MIN)
    _a_run(conn, "a-reader", midnight + 2 * MIN, parent="today")
    _span(conn, "no-before", allowed=0, status="denied", ts=midnight - 60 * MIN)
    _span(conn, "no-after", allowed=0, status="denied", ts=midnight + 2 * MIN)
    got = _read(conn)["facts"]       # the fixture's own run is today's too
    assert (got["runs"], got["today"]["runs"]) == (3, 2), "the rolling day holds yesterday evening's run, and a reader is no run"
    assert (got["denied"], got["today"]["refused"]) == (2, 1)


def test_a_call_the_critic_sent_back_is_counted_as_refused_like_any_call_that_did_not_run(conn):
    """A sent-back call never ran: the Today line counts it with the refusals, and `denied` holds the same three."""
    _span(conn, "refused-a", allowed=0, status="denied")
    _span(conn, "refused-b", allowed=0, status="error")
    _span(conn, "sent-back", status="challenged")
    _span(conn, "ran", allowed=1, status="ok")
    _span(conn, "waiting", status="needs_approval")
    got = _read(conn)["facts"]
    assert got["today"]["refused"] == 3 and got["denied"] == 3 and got["allowed"] == 1 and got["held"] == 1


def test_a_call_held_and_then_refused_by_the_owner_is_one_refusal_today_and_a_call_nobody_policed_is_as_the_gateway_says(conn):
    _span(conn, "held-then-no", status="needs_approval", ts=NOW - 5 * MIN)
    _span(conn, "held-then-no", allowed=0, status="denied", ts=NOW - 4 * MIN)
    _span(conn, "silent-no", allowed=None, status="ok")
    _span(conn, "silent-yes", allowed=None, status="ok")
    audit = [{"trace_id": TRACE, "span_id": "silent-no", "decision": "deny", "rule": "containment", "ts_ms": NOW - 4 * MIN},
             {"trace_id": TRACE, "span_id": "silent-yes", "decision": "allow", "rule": "plugin-allow", "ts_ms": NOW - 4 * MIN}]
    today = _read(conn, audit=audit)["facts"]["today"]
    assert today["refused"] == 2


def test_the_line_before_midnight_says_nothing_of_today(conn):
    midnight = start_of_today_ms(NOW)
    _span(conn, "late-night", allowed=0, status="denied", ts=midnight - 1)
    _span(conn, "late-sent-back", status="challenged", ts=midnight - 1)
    _a_run(conn, "late", midnight - 1)
    assert _read(conn)["facts"]["today"] == {"runs": 1, "refused": 0}, "only the fixture's own run, ten minutes ago, is today's"

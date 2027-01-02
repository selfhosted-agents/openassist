"""`GET /events` for Activity's Refused reading: a refused tool call carries the words it was refused with (`says`, off `tool_outputs.output`), `plugin` keeps one connector's calls before the page is cut,
and `refused` keeps the calls the chat calls "Refused": the `outcome`s `core.outcome.REFUSALS` names."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.db.events import SqliteEventSink
from core.runs import toolrefused
from core.types import Event, now_ms
from tests.doubles import fresh_db

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

TOLD = "Denied by policy [confinement]: create_standing_task cannot run with the name '!!!'. Give it a name and call again — no approval was asked."


@pytest.fixture
def client(tmp_path):
    path = tmp_path / "ev.db"
    conn = fresh_db(path)
    sink = SqliteEventSink(conn)
    t = now_ms()
    sink.emit(Event(trace_id="t1", span_id="call_1", kind="tool_call", tool="create_standing_task", ns="work", ts=t, allowed=0, status="denied", says=TOLD))
    sink.emit(Event(trace_id="t2", span_id="call_1", kind="tool_call", tool="create_standing_task", ns="work", ts=t + 1, allowed=1, status="ok", says="Task made."))
    sink.emit(Event(trace_id="t3", span_id="w1", kind="tool_call", tool="mcp__filesystem__write_file", ns="work", ts=t + 2, allowed=0, status="denied", says="Refused: the connector's room did not start."))
    sink.emit(Event(trace_id="t3", span_id="w2", kind="tool_call", tool="mcp__file_system__read_file", ns="work", ts=t + 3, allowed=0, status="denied", says="another connector"))
    sink.emit(Event(trace_id="t3", span_id="w3", kind="tool_call", tool="mcp__fileXsystem__read_file", ns="work", ts=t + 4, allowed=0, status="denied", says="a lookalike"))
    for n in range(5):                                                   # newer denied calls of other connectors, which fill a small page
        sink.emit(Event(trace_id="t4", span_id=f"g{n}", kind="tool_call", tool="mcp__gmail__send", ns="work", ts=t + 10 + n, allowed=0, status="denied", says=f"gmail {n}"))
    conn.close()
    return TestClient(create_app(path))


def _read(client, query: str) -> dict:
    return client.get(f"/api/v1/events?{query}").json()


def test_a_denied_call_carries_the_words_it_was_refused_with_and_the_fields_activity_reads(client):
    page = _read(client, "kind=tool_call&status=denied&limit=200")
    event = next(e for e in page["events"] if e["trace_id"] == "t1")
    assert event["says"] == TOLD
    assert {"ts", "trace_id", "span_id", "tool", "ns", "says"} <= set(event) and page["total"] == len(page["events"]) == 9


def test_a_call_that_ran_carries_no_says(client):
    page = _read(client, "kind=tool_call&limit=200")
    ran = next(e for e in page["events"] if e["trace_id"] == "t2")
    assert "says" not in ran


def test_a_refusal_is_cut_at_the_cap_not_sent_whole(tmp_path):
    from core.views.reads import charts

    conn = fresh_db(tmp_path / "long.db")
    SqliteEventSink(conn).emit(Event(trace_id="t", span_id="s", kind="tool_call", tool="x", ns="work", ts=now_ms(), allowed=0, status="denied", says="word " * 1000))
    page = charts.events_page(conn, {"status": "denied"}, since_ms=None, limit=10)
    assert len(page["events"][0]["says"]) == charts.REFUSAL_CHARS


def test_one_connectors_calls_are_picked_before_the_page_is_cut(client):
    page = _read(client, "kind=tool_call&status=denied&plugin=filesystem&limit=2")
    assert [e["tool"] for e in page["events"]] == ["mcp__filesystem__write_file"] and page["total"] == 1
    assert page["events"][0]["says"] == "Refused: the connector's room did not start."


def test_a_connector_name_is_matched_whole_with_no_wildcards(client):
    """`file_system` is another connector and `fileXsystem` a lookalike: an underscore in the name is an underscore, not any character; `%` matches nothing."""
    assert [e["tool"] for e in _read(client, "plugin=file_system")["events"]] == ["mcp__file_system__read_file"]
    assert _read(client, "plugin=%25")["events"] == []
    assert _read(client, "plugin=file")["events"] == [], "a prefix of a name is not the connector"


def test_the_window_can_start_where_the_gateways_record_does(client):
    everything = _read(client, "kind=tool_call&status=denied&limit=200")
    newest = max(e["ts"] for e in everything["events"])
    page = _read(client, f"kind=tool_call&status=denied&since_ms={newest}&limit=200")
    assert page["total"] == len(page["events"]) == 1


#: What each stored call came to, and whether the chat calls it "Refused".
ROWS = [
    {"case": "refused by the safety check", "status": "denied", "allowed": 0, "refused": True},
    {"case": "sent back by the reviewer, so it never ran", "status": "challenged", "allowed": 0, "refused": True},
    {"case": "refused with no status written", "status": None, "allowed": 0, "refused": True},
    {"case": "held on a card for the owner", "status": "needs_approval", "allowed": 0, "refused": False},
    {"case": "parked for the owner's morning", "status": "parked", "allowed": 0, "refused": False},
    {"case": "ran", "status": "ok", "allowed": 1, "refused": False},
    {"case": "ran and failed on its own", "status": "error", "allowed": 1, "refused": False},
    {"case": "stepped over because the owner spoke", "status": "skipped", "allowed": None, "refused": False},
    {"case": "a held-back tool only loaded", "status": "loaded", "allowed": None, "refused": False},
    {"case": "no gate decision recorded", "status": "ok", "allowed": None, "refused": False},
]


def test_the_refused_reading_lists_what_the_chat_calls_refused_and_nothing_else(tmp_path):
    conn = fresh_db(tmp_path / "rule.db")
    sink = SqliteEventSink(conn)
    for n, row in enumerate(ROWS):
        sink.emit(Event(trace_id="t", span_id=f"s{n}", kind="tool_call", tool="mcp__gmail__send", ns="work", ts=now_ms() + n, allowed=row["allowed"], status=row["status"],
                        says=f"Not run [rule]: {row['case']}." if row["refused"] else ""))
    sink.emit(Event(trace_id="t", span_id="m", kind="model_call", ns="work", ts=now_ms() + 99, allowed=0, status="refused"))
    conn.close()
    page = TestClient(create_app(tmp_path / "rule.db")).get("/api/v1/events?refused=true&limit=200").json()
    assert sorted(e["span_id"] for e in page["events"]) == sorted(f"s{n}" for n, row in enumerate(ROWS) if row["refused"]) and page["total"] == len(page["events"])
    assert all(e.get("says") for e in page["events"]), "every refused call carries the words it was refused with, whatever its status"
    assert all(e["outcome"] in ("refused", "sent_back") for e in page["events"])


@pytest.mark.parametrize(("said", "why"), [
    ("Denied by policy [may-not-leave-box]: health may not leave the box", "health may not leave the box"),
    ("Refused [helper-never-asks]: this would ask [irreversible]: it is irreversible. Not available in Heavy.", "this would ask: it is irreversible. Not available in Heavy."),
    ("Not run. A reviewer challenged this call: it does not match what you asked. Revise your approach.", "A reviewer challenged this call: it does not match what you asked. Revise your approach."),
    ("   ", ""), (None, ""),
])
def test_the_reason_a_row_gives_is_the_words_the_model_was_given_without_a_rule_id(said, why):
    assert toolrefused.why(said) == why and "[" not in toolrefused.why(said)


def test_a_reason_is_cut_at_the_cap():
    assert len(toolrefused.why("Denied by policy [r]: " + "word " * 500)) <= toolrefused.WHY_CHARS

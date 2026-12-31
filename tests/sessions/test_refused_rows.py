"""A turn whose calls were all refused, all failed, or a mix leaves rows the chat can say so from: each refused call gives its reason, live and reopened alike, and a wait gives none.

The line "None of the steps ran: 5 refused, 1 failed" is the browser's, counted from these rows (`frontend/tests/none-of-the-steps-ran.test.tsx`); what it counts is `allowed`, `status` and `why`."""

from __future__ import annotations

import pytest

from core.agent.loop import frames
from core.db.events import SqliteEventSink
from core.sessions import transcript
from core.types import Event, now_ms
from tests.doubles import fresh_db

TOLD = "Denied by policy [may-not-leave-box]: health may not leave the box"
CHALLENGED = "Not run. A reviewer challenged this call: it does not match what you asked. Revise your approach."
PARKED = "Parked for the person you work for; it has not happened."


def _call(n: int, status: str, allowed: int | None, says: str = "") -> Event:
    return Event(trace_id="t", span_id=f"c{n}", kind="tool_call", tool="mcp__browser__browser_navigate", ns="work", ts=now_ms() + n, allowed=allowed, status=status, says=says)


TURNS = {
    "all refused": [_call(n, "denied", 0, TOLD) for n in range(5)],
    "all failed": [_call(n, "error", 1, "Error: net::ERR_NAME_NOT_RESOLVED") for n in range(3)],
    "mixed": [*[_call(n, "denied", 0, TOLD) for n in range(5)], _call(5, "error", 1, "Error: timeout")],
    "refused, then a wait and a sent-back call": [_call(0, "denied", 0, TOLD), _call(1, "needs_approval", 0), _call(2, "parked", 0, PARKED), _call(3, "challenged", 0, CHALLENGED)],
}


@pytest.fixture(params=sorted(TURNS))
def turn(request, tmp_path):
    conn = fresh_db(tmp_path / "rows.db")
    sink = SqliteEventSink(conn)
    for event in TURNS[request.param]:
        sink.emit(event)
    return TURNS[request.param], transcript.work_by_trace(conn, ["t"])["t"]


def test_every_row_keeps_what_the_line_counts(turn):
    events, work = turn
    assert [(line["status"], line["allowed"]) for line in work] == [(e.status, e.allowed) for e in events]


def test_a_refused_call_gives_its_reason_and_nothing_else_does(turn):
    events, work = turn
    for event, line in zip(events, work):
        refused = event.allowed == 0 and event.status not in ("needs_approval", "parked")
        assert ("why" in line) is refused, (event.status, line)
        assert "[" not in line.get("why", ""), "a rule id is for the log, never for the owner"


def test_the_reason_is_the_same_live_and_reopened(turn):
    events, work = turn
    for event, line in zip(events, work):
        assert frames.span_frame(event).get("why") == line.get("why")


def test_the_reasons_read_as_plain_words(tmp_path):
    conn = fresh_db(tmp_path / "words.db")
    sink = SqliteEventSink(conn)
    for event in TURNS["refused, then a wait and a sent-back call"]:
        sink.emit(event)
    work = transcript.work_by_trace(conn, ["t"])["t"]
    assert [line.get("why") for line in work] == [
        "health may not leave the box", None, None, "A reviewer challenged this call: it does not match what you asked. Revise your approach."]

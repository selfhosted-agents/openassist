"""`POST /api/v1/operations/{id}/ack`: the Dismiss a failed operation's card offers, and the one conversation's failures it clears with it."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.types import now_ms
from core.views.surfaces import activity
from tests.doubles import fresh_db

TOKEN = "operations-ack-test-token"
API = "/api/v1"


@pytest.fixture()
def wired(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    conn = fresh_db(tmp_path / "openassist.db")
    client = TestClient(create_app(tmp_path / "openassist.db"))
    client.headers.update({"Authorization": f"Bearer {TOKEN}"})
    yield client, conn
    conn.close()


def _operation(conn, *, status="failed", trace=None, ended=True) -> int:
    now = now_ms()
    conn.execute(
        "INSERT INTO operations (kind, label, started_ms, ended_ms, status, done, updated_ms, trace_id) VALUES (?,?,?,?,?,?,?,?)",
        ("release", "Alice's weekly backup", now - 1000, now if ended else None, status, 0, now, trace))
    conn.commit()
    return conn.execute("SELECT MAX(id) AS id FROM operations").fetchone()["id"]


def _conversation(conn, session: str, *traces: str) -> None:
    """A conversation and the runs that belong to it: the link `_failed` groups failures by."""
    now = now_ms()
    conn.execute("INSERT INTO sessions (id, created_ms, updated_ms, title, attribution) VALUES (?,?,?,?,?)",
                 (session, now, now, "Alice's trip", "unverified"))
    for trace in traces:
        conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, conversation_id) VALUES (?,?,?,?,?,?,?,?)",
                     (trace, "plan the trip", "work", "cheap", "test", now, "error", session))
    conn.commit()


def _failed_cards(conn) -> list[str]:
    return [item["id"] for item in activity.snapshot(conn)["items"] if item["state"] == "failed"]


def _acked(conn, op_id: int):
    return conn.execute("SELECT acked_ms FROM operations WHERE id = ?", (op_id,)).fetchone()["acked_ms"]


def test_the_dismiss_the_feed_offers_answers_and_takes_the_card_off(wired):
    """The route is the one the card itself names, so a card can never offer a Dismiss nothing answers."""
    client, conn = wired
    op = _operation(conn)
    card = next(item for item in activity.snapshot(conn)["items"] if item["id"] == f"operation:{op}")
    assert card["next"]["method"] == "POST"

    done = client.post(API + card["next"]["endpoint"])

    assert done.status_code == 200, done.text
    assert done.json() == {"acknowledged": [op]}
    assert _failed_cards(conn) == []
    assert activity.counts(conn)["failed"] == 0


def test_one_conversations_failures_are_dismissed_together(wired):
    """The card says "and 1 more failure, dismissed with this one": the route keeps that promise and touches no other conversation."""
    client, conn = wired
    _conversation(conn, "trip", "t-1", "t-2")
    _conversation(conn, "taxes", "t-3")
    older, newer, other = _operation(conn, trace="t-1"), _operation(conn, trace="t-2"), _operation(conn, trace="t-3")

    assert client.post(f"{API}/operations/{newer}/ack").json() == {"acknowledged": [newer, older]}

    assert _acked(conn, older) is not None and _acked(conn, newer) is not None
    assert _acked(conn, other) is None
    assert _failed_cards(conn) == [f"operation:{other}"]


def test_dismissing_twice_changes_nothing_the_second_time(wired):
    client, conn = wired
    op = _operation(conn)
    client.post(f"{API}/operations/{op}/ack")
    first = _acked(conn, op)

    again = client.post(f"{API}/operations/{op}/ack")

    assert again.status_code == 200 and again.json() == {"acknowledged": []}
    assert _acked(conn, op) == first


@pytest.mark.parametrize("status, ended", [("ok", True), ("running", False)])
def test_only_a_failed_operation_can_be_dismissed(wired, status, ended):
    client, conn = wired
    op = _operation(conn, status=status, ended=ended)
    assert client.post(f"{API}/operations/{op}/ack").status_code == 404
    assert _acked(conn, op) is None


def test_an_operation_that_does_not_exist_is_a_404_in_plain_words(wired):
    client, _ = wired
    gone = client.post(f"{API}/operations/999/ack")
    assert gone.status_code == 404
    assert gone.json() == {"error": "no_such_operation", "detail": "No failed operation by that id."}


def test_a_repeat_dismissal_leaves_a_failure_that_came_after_it(wired):
    """The card dismissed held A; B failed later in the same conversation, so a repeat of A's dismissal must not clear it."""
    client, conn = wired
    _conversation(conn, "s-later", "t-a", "t-b")
    a = _operation(conn, trace="t-a")
    assert client.post(f"{API}/operations/{a}/ack").json() == {"acknowledged": [a]}
    b = _operation(conn, trace="t-b")
    assert client.post(f"{API}/operations/{a}/ack").json() == {"acknowledged": []}
    assert _acked(conn, b) is None


def test_two_dismissals_of_one_failure_mark_it_once(wired):
    """The write is conditional, so a second stamp of the same rows reports nothing and keeps the first time."""
    from core.runs import ack
    _, conn = wired
    op = _operation(conn)
    assert ack.stamp(conn, [op]) == [op]
    first = _acked(conn, op)
    assert ack.stamp(conn, [op]) == [] and _acked(conn, op) == first

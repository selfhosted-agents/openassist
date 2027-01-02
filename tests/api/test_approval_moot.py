"""Approving something whose run already ended."""

from __future__ import annotations

from core.types import now_ms
from tests.doubles import shown


def _finished_run_with_a_held_call(conn, trace_id="trace-over"):
    """A run that ended `ok` after the gateway blocked one of its tool calls."""
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, ended_ts, status) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (trace_id, "do a thing", "work", "cheap", "test", now_ms() - 5000, now_ms(), "ok"))
    cur = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "input_digest) VALUES (?,?,?,?,?,?,?,?)",
        (trace_id, "span-1", "work", "Bash", "irreversible", "rm is irreversible",
         now_ms() - 4000, "$ rm -rf /tmp/x"))
    conn.commit()
    return int(cur.lastrowid)


def test_approving_a_run_that_already_ended_answers_instead_of_erroring(wired):
    """The 500 this file exists for. A human clicking approve deserves a sentence."""
    client, conn = wired
    approval_id = _finished_run_with_a_held_call(conn)

    response = client.post(f"/api/v1/approvals/{approval_id}/decide", json={"content_sha256": shown(client, approval_id), "approve": True})

    assert response.status_code == 200
    body = response.json()
    assert body["resumed"] is False
    assert body["status"] == "moot"
    assert "nothing left to resume" in body["output"]


def test_the_decision_is_still_recorded(wired):
    """A human said yes."""
    client, conn = wired
    approval_id = _finished_run_with_a_held_call(conn)
    client.post(f"/api/v1/approvals/{approval_id}/decide", json={"content_sha256": shown(client, approval_id), "approve": True})

    row = conn.execute("SELECT decision, decided_at, decided_by FROM approvals WHERE id = ?",
                       (approval_id,)).fetchone()
    assert row["decision"] == "approved"
    assert row["decided_at"] is not None
    assert row["decided_by"]


def test_denying_a_finished_run_is_also_clean(wired):
    client, conn = wired
    approval_id = _finished_run_with_a_held_call(conn)

    response = client.post(f"/api/v1/approvals/{approval_id}/decide", json={"approve": False})
    assert response.status_code == 200
    assert response.json()["decision"] == "denied"


def test_it_cannot_be_decided_twice(wired):
    """A decided approval is not re-decidable, or the audit trail means nothing."""
    client, conn = wired
    approval_id = _finished_run_with_a_held_call(conn)
    client.post(f"/api/v1/approvals/{approval_id}/decide", json={"content_sha256": shown(client, approval_id), "approve": True})

    again = client.post(f"/api/v1/approvals/{approval_id}/decide", json={"content_sha256": shown(client, approval_id), "approve": True})
    assert again.status_code == 409


def test_such_an_approval_is_history_not_a_question(wired):
    """It must not sit in the queue crying wolf."""
    client, conn = wired
    _finished_run_with_a_held_call(conn)

    actionable = client.get("/api/v1/approvals").json()
    assert actionable == []

    everything = client.get("/api/v1/approvals?include=all").json()
    assert len(everything) == 1
    assert everything[0]["actionable"] is False

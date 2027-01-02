"""An approval row records who decided: no default `owner`, and the CLI decides through the authenticated door."""

from __future__ import annotations

import inspect

import pytest

from core.security.approvals import decide
from core.types import now_ms
from tests.doubles import shown
from tests.security.conftest import TOKEN


def _held_call(conn, trace_id="trace-who") -> int:
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES (?,?,?,?,?,?,?)",
        (trace_id, "push it", "work", "hard", "claude_code", now_ms(), "ok"))
    cur = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "input_digest) VALUES (?,?,?,?,?,?,?,?)",
        (trace_id, "toolu_x", "work", "Bash", "irreversible-needs-approval",
         "irreversible", now_ms(), "git push origin main"))
    conn.commit()
    return int(cur.lastrowid)


def test_a_decision_records_the_credential_that_made_it(wired):
    """Not "owner" — the token actually presented, and where it came from."""
    client, conn = wired
    approval_id = _held_call(conn)

    response = client.post(f"/api/v1/approvals/{approval_id}/decide",
                           json={"content_sha256": shown(client, approval_id), "approve": True},
                           headers={"Authorization": f"Bearer {TOKEN}"})
    assert response.status_code == 200

    row = conn.execute("SELECT decision, decided_by FROM approvals WHERE id = ?",
                       (approval_id,)).fetchone()
    assert row["decision"] == "approved"
    assert row["decided_by"] != "owner", (
        "'owner' was the silent default that made every row look personally decided")
    assert row["decided_by"].startswith("token:"), row["decided_by"]
    # A fingerprint, never the token itself: this column is read by anything that can read
    # the database, and a credential in an audit row is a credential in a backup.
    assert TOKEN not in row["decided_by"]


def test_rotating_the_token_changes_the_recorded_subject(wired, monkeypatch):
    """The point of a fingerprint. Decisions made under a credential that has since been replaced must be distinguishable from decisions made under the current one."""
    client, conn = wired
    first = _held_call(conn, "trace-a")
    second = _held_call(conn, "trace-b")

    client.post(f"/api/v1/approvals/{first}/decide", json={"content_sha256": shown(client, first), "approve": True},
                headers={"Authorization": f"Bearer {TOKEN}"})

    rotated = "a-different-token-entirely"
    monkeypatch.setenv("OPENASSIST_API_TOKEN", rotated)
    client.post(f"/api/v1/approvals/{second}/decide", json={"content_sha256": shown(client, second), "approve": True},
                headers={"Authorization": f"Bearer {rotated}"})

    subjects = [r["decided_by"] for r in conn.execute(
        "SELECT decided_by FROM approvals WHERE id IN (?,?) ORDER BY id", (first, second))]
    assert subjects[0] != subjects[1], "two different credentials recorded as the same subject"


@pytest.mark.anonymous
def test_an_unauthenticated_caller_cannot_decide(wired):
    """The endpoint is the lock. Without this the CLI's move to HTTP would be theatre."""
    client, conn = wired
    approval_id = _held_call(conn)

    # The echo is well formed and irrelevant: the lock is refused before anything is read.
    echo = "0" * 64
    assert client.post(f"/api/v1/approvals/{approval_id}/decide",
                       json={"content_sha256": echo, "approve": True}).status_code == 401
    assert client.post(f"/api/v1/approvals/{approval_id}/decide",
                       json={"content_sha256": echo, "approve": True},
                       headers={"Authorization": "Bearer wrong"}).status_code == 401

    row = conn.execute("SELECT decided_at FROM approvals WHERE id = ?",
                       (approval_id,)).fetchone()
    assert row["decided_at"] is None, "a rejected request still decided the approval"


def test_the_terminal_no_longer_writes_the_decision_itself(wired):
    """The defect, pinned structurally because the alternative is asserting on a shell."""
    from core import cli as cli_mod

    source = inspect.getsource(cli_mod._cmd_approve)
    assert "_decide_over_http" in source
    # The decide half must not reach the database on its own any more.
    decide_half = source.split('decision = "denied" if args.deny else "approved"')[1]
    assert "decide(" not in decide_half, (
        "the terminal is writing the decision itself again")
    assert "grants_mod.create" not in decide_half, (
        "minting a grant in the CLI is the second implementation that drifted this way")

    over_http = inspect.getsource(cli_mod._decide_over_http)
    assert "Authorization" in over_http and "api_token()" in over_http
    # Fail closed: no silent fallback to writing the row when the server is down, which
    # would restore the hole under a different name.
    assert "migrations.connect" not in over_http


def test_decide_refuses_an_unattributed_decision(wired):
    """The library-level half, so a future caller cannot reintroduce the default."""
    _, conn = wired
    approval_id = _held_call(conn)

    with pytest.raises(TypeError):
        decide(conn, approval_id, "approved")  # keyword-only, no default
    with pytest.raises(ValueError, match="WHO decided"):
        decide(conn, approval_id, "approved", by="")

    assert conn.execute("SELECT decided_at FROM approvals WHERE id = ?",
                        (approval_id,)).fetchone()["decided_at"] is None

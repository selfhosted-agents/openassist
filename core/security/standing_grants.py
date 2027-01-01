"""The Approvals page's standing grants: the run and task grants the gateway mints on "Allow for
this task", listed and revoked where they live (`GET /grants`, `POST /grants/revoke`).

The gateway is the store: a grant is written there only when a tagged `run` tap is spent
(`gateway/internal/policy/rungrants.go`); core never writes one, so "the next call asks again" is
true by construction. The `grants` table (migration 018) is a different store. Console-only routes
use the standing bearer, never a turn's capability. A revoke is audited as an already-closed
approvals row (`decided_via = 'revoked'`, untapped, no tag).
"""
from __future__ import annotations

import json
import sqlite3

from core.security import decision_mac, gateway_client, hoststore, posture as posture_mod
from core.security import sentinel_wire as wire
from core.sessions import clean as clean_mod
from core.types import now_ms

#: The rule a revoke's audit row is filed under, and the via that closes it.
REVOKE_RULE = "GRANT:revoke"
REVOKE_VIA = "revoked"
#: The rule Start clean's audit row is filed under: the owner releasing a conversation's posture
#: closes it the way a revoke closes a grant (same via), and Today's ask report leaves it out.
START_CLEAN_RULE = clean_mod.RULE


class GrantsUnavailable(Exception):
    """The gateway could not be asked, or answered something that is not an answer."""


def _call(method: str, path: str, body: dict | None, timeout_s: float) -> tuple[int, dict]:
    """(status, decoded JSON object) for one console-only gateway route. A non-200 whose body is
    JSON is an answer (a 404 is "no such grant"); anything else raises GrantsUnavailable. Over
    `gateway_client._call`, the one round trip to the sentinel."""
    try:
        status, raw = gateway_client._call(path, body, timeout_s, method=method,
                                               bearer=gateway_client._standing_bearer())
    except gateway_client._GatewayError as exc:
        raise GrantsUnavailable(
            f"the gateway could not be asked at {hoststore.redacted(gateway_client.gateway_url())} "
            f"({type(exc.__cause__).__name__})") from exc
    try:
        answer = json.loads((raw or b"").decode())
    except Exception as exc:                                              # noqa: BLE001
        raise GrantsUnavailable(f"the gateway answered HTTP {status} with no JSON") from exc
    if not isinstance(answer, dict):
        raise GrantsUnavailable("the gateway answered something other than an object")
    return status, answer


def list_grants(timeout_s: float = 5.0) -> list[dict]:
    """Every grant the gateway holds, oldest first, as it lists them."""
    status, answer = _call("GET", "/grants", None, timeout_s)
    if status != 200:
        raise GrantsUnavailable(str(answer.get("error") or f"the gateway answered HTTP {status}"))
    return [g for g in answer.get("grants") or [] if isinstance(g, dict)]


def given_and_last_used(conn: sqlite3.Connection, grants: list[dict]) -> list[dict]:
    """The grants as the page lists them: `given_by` is the decider recorded on the approval the
    gateway kept on each grant (`approval_id`, the approvals row id), None when the ledger holds
    no such row; `last_used` is the gateway's time of the latest call a grant covered (unix ms),
    None for one nothing has repeated; `approval_id` is the card whose tap wrote it (an int), None when the ledger holds no such row: a
    decided card's "allowed for this chat" opens its own grants by it. The gateway wrote the id, never the room."""
    ids = sorted({int(g["approval_id"]) for g in grants if str(g.get("approval_id") or "").isdigit()})
    # No ids, no query: an empty IN list is an SQLite extension, not standard SQL.
    deciders = {row[0]: row[1] for row in conn.execute(
        f"SELECT id, decided_by FROM approvals WHERE id IN ({','.join('?' * len(ids))})",
        ids)} if ids else {}
    listed = []
    for grant in grants:
        approval = str(grant.get("approval_id") or "")
        kept = {k: v for k, v in grant.items() if k not in ("approval_id", "last_used")}
        kept["given_by"] = (deciders.get(int(approval)) or None) if approval.isdigit() else None
        kept["approval_id"] = int(approval) if approval.isdigit() and int(approval) in deciders else None
        kept["last_used"] = grant.get("last_used") or None
        listed.append(kept)
    return listed


def revoke_grant(grant_id: str, timeout_s: float = 5.0) -> bool:
    """Drop one grant. True when the gateway dropped it, False when it holds no live grant with
    that id (its 404); any other answer raises GrantsUnavailable."""
    status, answer = _call("POST", "/grants/revoke", wire.encode(wire.RevokeRequest(id=grant_id)), timeout_s)
    if status == 200 and answer.get("revoked") is True:
        return True
    if status == 404:
        return False
    raise GrantsUnavailable(str(answer.get("error") or f"the gateway answered HTTP {status}"))


def record_revoke(conn: sqlite3.Connection, *, grant_id: str, grant: dict | None,
                  by: str) -> int:
    """The audit row for one revoke: closed as it is filed, `decided_by` the credential that
    revoked it, the grant's id and words on it. `by` is required, as `decide()` requires it."""
    grant = grant or {}
    what = str(grant.get("what") or "")
    return _record_owner_closure(
        conn, trace_id=f"grant:{grant_id}", span_id=grant_id, tool=str(grant.get("tool") or ""),
        rule=REVOKE_RULE, reason="you revoked a standing grant", digest=what, by=by,
        why=f"revoked {what or 'grant ' + grant_id}; the next call asks again")


def record_start_clean(conn: sqlite3.Connection, *, session_id: str, by: str) -> int:
    """The audit row for one Start clean: it lowers what the memory rule reads for every later turn
    of the conversation and begins the model's context after the newest message (`core.sessions.clean`),
    so who released it and when is on the record. The ledger's own release row is compacted away at the
    next start."""
    return _record_owner_closure(
        conn, trace_id=posture_mod.session_key(session_id), span_id=clean_mod.span_for(conn, session_id), tool="",
        rule=START_CLEAN_RULE,
        reason="you started this conversation clean", digest=session_id, by=by,
        why="released what this conversation had read; its next turn begins clean")


def withdraw_start_clean(conn: sqlite3.Connection, audit_id: int) -> None:
    """Take back the row `record_start_clean` filed, when the sentinel then did not release the conversation: the row is the model's floor and
    the record of a release, and a release that did not happen is not recorded as one."""
    conn.execute("DELETE FROM approvals WHERE id = ? AND rule = ?", (audit_id, START_CLEAN_RULE))
    conn.commit()


#: The record of a space made with no card (`core/spaces/app/route.plain`): who made it and when, closed as it is filed.
SPACE_MADE_RULE, DIRECT_VIA = "SPACE:made", "direct"


def record_space_made(conn: sqlite3.Connection, *, name: str, title: str, by: str) -> int:
    """One approvals row, closed `approved` as it is filed (`decided_via` `direct`): a space that shows, runs and installs nothing was made by the
    owner's own button, so nothing was asked, and who pressed it is on the record as the card path's tap would be. `by` is required."""
    if not by or not str(by).strip():
        raise ValueError("a space made with no card records who made it")
    at = now_ms()
    cur = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "input_digest, decided_at, decision, decided_by, decided_via, decided_reason) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'approved', ?, ?, ?)",
        (f"space-made:{name}", "", "", "", SPACE_MADE_RULE, f"you made the space {title}", at, name, at, by, DIRECT_VIA,
         "it shows, runs and installs nothing, so no card was asked"))
    approval_id = int(cur.lastrowid or 0)
    # Signed as a tap is (`approval_decide.decide`), over no content: no call stands behind it, so history shows it verified, not forged.
    mac = decision_mac.tag(approval_id=approval_id, trace_id=f"space-made:{name}", span_id="", tool="",
                           decision="approved", decided_at=at, content_sha256="")
    conn.execute("UPDATE approvals SET decided_mac = ? WHERE id = ?", (mac, approval_id))
    conn.commit()
    return approval_id


def _record_owner_closure(conn: sqlite3.Connection, *, trace_id: str, span_id: str, tool: str,
                          rule: str, reason: str, digest: str, by: str, why: str) -> int:
    """One approvals row, closed as it is filed (`denied`, `decided_via` `revoked`): the owner took
    something away, so nothing was asked and nothing is authorised. `by` is required, as
    `decide()` requires it."""
    if not by or not str(by).strip():
        raise ValueError("an owner's release records who made it")
    at = now_ms()
    cur = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "input_digest, decided_at, decision, decided_by, decided_via, decided_reason) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'denied', ?, ?, ?)",
        (trace_id, span_id, "", tool, rule, reason, at, digest, at, by, REVOKE_VIA, why))
    conn.commit()
    return int(cur.lastrowid or 0)

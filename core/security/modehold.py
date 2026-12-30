"""The approval row a mode files when it holds a call: `MODE:ask` or `MODE:plan`; and the one a chat files for another space's plugin, `SPACE:elsewhere`
(`core.agent.spacehold`).

Written by CORE, like the cloud ask (`audit.file_cloud_ask`) and for the same reason:
no policy engine decided this, the conversation's mode did, so the gateway has no line to
ingest. It sits beside `audit.py` rather than in it because that module is at its recorded
size. Idempotent on (trace_id, span_id): a resumed loop re-arriving at the same span must not
stack a second question.
"""
from __future__ import annotations

import sqlite3

from core.security import cardwake
from core.types import now_ms

__all__ = ["file_mode_hold"]


def file_mode_hold(conn: sqlite3.Connection, *, rule: str, reason: str, trace_id: str,
                   span_id: str, ns: str, tool: str, input_digest: str, input_sha256: str,
                   cwd: str = "") -> int:
    """File the held call as a pending approval and return its id (the existing one if any)."""
    exists = conn.execute(
        "SELECT id FROM approvals WHERE trace_id = ? AND span_id = ?",
        (trace_id, span_id)).fetchone()
    if exists:
        return int(exists[0])
    cur = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at,"
        " input_digest, input_sha256, cwd, principal) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (trace_id, span_id, ns, tool, rule, reason, now_ms(), input_digest, input_sha256, cwd,
         "owner:interactive"))
    conn.commit()
    cardwake.filed()
    return int(cur.lastrowid or 0)

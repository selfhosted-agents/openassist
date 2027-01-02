"""The `approvals` rows the routes read, on the caller's connection (a decision reads inside its own write)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable

from core import outcome as outcome_mod

#: What a decision judges and an executor acts on; omitting `input_digest` or `cwd` breaks the endpoint and amendment arms.
_DECIDED = ("id, trace_id, span_id, ns, tool, rule, reason, principal, input_digest, input_sha256, cwd, "
            "decided_at, sentinel_verdict")


def card(conn: sqlite3.Connection, approval_id: int) -> sqlite3.Row | None:
    """The whole row."""
    return conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()


def decided_card(conn: sqlite3.Connection, approval_id: int) -> sqlite3.Row | None:
    """The columns a decision judges and an executor acts on."""
    return conn.execute(f"SELECT {_DECIDED} FROM approvals WHERE id = ?", (approval_id,)).fetchone()


def card_state(conn: sqlite3.Connection, approval_id: int) -> sqlite3.Row | None:
    """`decided_at`, `decision` and `decided_reason`, or None for no such card."""
    return conn.execute("SELECT decided_at, decision, decided_reason FROM approvals WHERE id = ?",
                        (approval_id,)).fetchone()


def decided_fields(conn: sqlite3.Connection, approval_id: int) -> dict:
    """`span_id, decided_at, decided_via, scope` off the row `decide()` stamped, or `{}`."""
    row = conn.execute("SELECT span_id, decided_at, decided_via, scope FROM approvals WHERE id = ?",
                       (approval_id,)).fetchone()
    return dict(row) if row is not None else {}


def waiting_ids(conn: sqlite3.Connection, rule: str, trace_id: str) -> list[int]:
    """The undecided cards of one rule filed under one trace id."""
    return [row["id"] for row in conn.execute(
        "SELECT id FROM approvals WHERE decided_at IS NULL AND rule = ? AND trace_id = ?", (rule, trace_id))]


def waiting_plugin_tools(conn: sqlite3.Connection) -> list[str]:
    """The tool of every undecided card on a plugin's tool (`mcp__…`), one entry per card."""
    return [row["tool"] or "" for row in conn.execute(
        "SELECT tool FROM approvals WHERE decided_at IS NULL AND substr(tool, 1, 5) = 'mcp__'")]


def plugin_tool_outcomes(conn: sqlite3.Connection) -> dict[str, dict[str, int]]:
    """When each plugin's tools last ran `ok` and last ended in `error`: `{plugin: {"ok": ms, "error": ms}}`. The plugin is the wire name's
    part before its next `__` (`core.rooms.domain.ticket.plugin_of`)."""
    out: dict[str, dict[str, int]] = {}
    for row in conn.execute("SELECT tool, outcome, MAX(ts) AS at FROM events WHERE kind = 'tool_call' AND substr(tool, 1, 5) = 'mcp__'"
                            f" AND {outcome_mod.sql((outcome_mod.Outcome.RAN, *outcome_mod.FAILURES))} GROUP BY tool, outcome"):
        mine, word = out.setdefault(row["tool"][5:].partition("__")[0], {}), "ok" if row["outcome"] == outcome_mod.Outcome.RAN else "error"
        mine[word] = max(mine.get(word, 0), int(row["at"] or 0))
    return out


def asks_since(conn: sqlite3.Connection, since_ms: int, not_rules: Iterable[str]) -> list:
    """`(trace_id, requested_at, conversation_id, task, title)` of the cards filed since `since_ms`, `not_rules` left out."""
    skipped = tuple(not_rules)
    return conn.execute(
        "SELECT a.trace_id, a.requested_at, r.conversation_id, r.task, s.title"
        " FROM approvals a"
        " LEFT JOIN runs r ON r.trace_id = a.trace_id"
        " LEFT JOIN sessions s ON s.id = r.conversation_id"
        f" WHERE a.requested_at >= ? AND a.rule NOT IN ({','.join('?' * len(skipped))})",
        (since_ms, *skipped)).fetchall()

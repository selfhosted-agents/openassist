"""Folding `write_audit`'s append-only memwrite log onto `memory_writes`, and reading it back.

`safe_write` appends a durable line and `core` owns the single SQLite write, so "what has the product
changed in my brain" is one query. Reached through `InProcessMemoryService.ingest_memory_writes`, not an
import from `core.security.audit`, so no load-order cycle forms.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence

from core.security import audit as audit_mod
from core.types import now_ms
from core.util.fingerprint import sha256_hex

__all__ = ["ingest_memory_writes", "memory_writes", "memory_write_detail",
           "abandoned_intents", "ABANDONED_AFTER_MS",
           "MalformedAuditLine", "OPS"]


#: The closed `op` vocabulary (migration 069), asserted by the insert below; extend it only here.
OPS = ("write", "create", "delete", "move", "restore")


class MalformedAuditLine(Exception):
    """An audit line with a field no `int()` holds or an unknown `op`: skipped like a torn line."""


def _audit_int(value, *, default: int) -> int:
    """One numeric audit field: missing is `default`, garbage raises `MalformedAuditLine`."""
    try:
        return int(value or default)
    except (TypeError, ValueError, OverflowError) as exc:
        # `OverflowError` is `int(float("inf"))`: `json.loads` accepts the `Infinity` literal.
        raise MalformedAuditLine(f"audit field is not an int: {value!r}") from exc

# The fields describing the write; `intent` and `commit` carry the same values, so one row holds both.
_MEMWRITE_FIELDS = (
    "ns", "path", "trace_id", "actor", "approval_id", "grant_id", "grant_sha256",
    "artifact_sha256", "sha256_before", "sha256_after", "bytes_before", "bytes_after",
    "diff_path", "diff_sha256",
    # Migration 069's act and its optional columns; `op` is derived for older records.
    "op", "path_before", "path_after", "reverts_audit_id", "quarantine_path",
)


def ingest_memory_writes(conn: sqlite3.Connection) -> dict:
    """Fold `write_audit`'s JSONL onto `memory_writes`, one row per write.

    `intent` inserts the row and `commit` stamps it, so a crash shows as `committed_ms IS NULL`. A commit
    whose intent was never read still lands. It commits its own work, so a direct caller's rows never
    appear later under someone else's transaction.
    """
    directory = audit_mod.memwrite_dir()
    summary = {"files": 0, "lines": 0, "intents": 0, "commits": 0, "orphan_commits": 0,
               "malformed": 0, "abandoned": 0}
    if not directory.is_dir():
        return summary

    for path in sorted(directory.glob("memwrite-*.jsonl")):
        summary["files"] += 1
        row = conn.execute(
            "SELECT lines_read FROM audit_cursor WHERE file = ?", (str(path),)).fetchone()
        already = int(row[0]) if row else 0

        seen = 0
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue

        for index, line in enumerate(lines):
            seen = index + 1
            if index < already or not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue  # a torn final line on a crash is not a reason to stop
            try:
                _apply_memwrite(conn, record, str(path), summary)
            except MalformedAuditLine:
                # A line lying in an int field is counted and skipped; one bad line must not wedge the trail.
                summary["malformed"] += 1
                continue

        summary["lines"] += max(seen - already, 0)
        audit_mod._advance(conn, path, seen)
    summary["abandoned"] = abandoned_intents(conn)
    conn.commit()
    return summary


def forget_cursors(conn: sqlite3.Connection, days: Sequence[str]) -> None:
    """Drop the fold cursor of each day file `write_audit.prune` removed (`days` are their names): a cursor for a file that is gone would stay for ever."""
    directory = audit_mod.memwrite_dir()
    conn.executemany("DELETE FROM audit_cursor WHERE file = ?", [(str(directory / name),) for name in days])
    conn.commit()


#: How long an intent may sit uncommitted before it reads as abandoned (minutes would call a slow disk lost).
ABANDONED_AFTER_MS = 60 * 60 * 1000


def abandoned_intents(conn: sqlite3.Connection, *, now: int | None = None) -> int:
    """How many writes announced an intent and never committed.

    Counted, never closed: the notes are rewritten without a gate on the condition that every write leaves
    a true record, and a forged commit would say a file changed when nothing knows.
    """
    cutoff = (now if now is not None else now_ms()) - ABANDONED_AFTER_MS
    row = conn.execute(
        "SELECT COUNT(*) FROM memory_writes WHERE committed_ms IS NULL AND intent_ms < ?",
        (cutoff,)).fetchone()
    return int(row[0] or 0)


def _apply_memwrite(conn: sqlite3.Connection, record: dict, audit_path: str,
                    summary: dict) -> None:
    audit_id = record.get("audit_id")
    phase = record.get("phase")
    if not audit_id or phase not in ("intent", "commit"):
        return
    ts = _audit_int(record.get("ts_ms"), default=now_ms())
    # A commit re-emits the intent's record; its int fields are validated before any mutation.
    _audit_int(record.get("bytes_before"), default=0)
    _audit_int(record.get("bytes_after"), default=0)

    if phase == "intent":
        _insert_memwrite(conn, record, audit_id, audit_path, intent_ms=ts, committed_ms=None)
        # Counted after the insert, so a malformed line is not in both `intents` and `malformed`.
        summary["intents"] += 1
        return

    # `committed_ms IS NULL` keeps a replayed commit from ever moving the commit time.
    cursor = conn.execute(
        "UPDATE memory_writes SET committed_ms = ? WHERE audit_id = ? AND committed_ms IS NULL",
        (ts, audit_id))
    if cursor.rowcount == 0:
        existing = conn.execute(
            "SELECT 1 FROM memory_writes WHERE audit_id = ?", (audit_id,)).fetchone()
        if existing:
            return  # already committed; a second pass over the same line
        # `intent_ms=ts` approximates the unseen intent; NULL would leave the write unordered.
        _insert_memwrite(conn, record, audit_id, audit_path, intent_ms=ts, committed_ms=ts)
        summary["orphan_commits"] += 1
    # Counted AFTER the update/insert (the orphan path can raise out of `_insert_memwrite`).
    summary["commits"] += 1


def _insert_memwrite(conn: sqlite3.Connection, record: dict, audit_id: str, audit_path: str,
                     *, intent_ms: int, committed_ms: int | None) -> None:
    values = {k: record.get(k) for k in _MEMWRITE_FIELDS}
    # `None` stays NULL: "the record did not say" is not "nothing changed".
    keys = record.get("frontmatter_keys_changed")
    op = values["op"] or ("create" if record.get("created_note") else "write")
    # The vocabulary is closed and Python asserts it: an invented verb is a torn line.
    if op not in OPS:
        raise MalformedAuditLine(f"op is outside the vocabulary: {op!r}")
    # `ON CONFLICT(audit_id)`, not `OR IGNORE`: a replay is skipped, a NOT NULL violation still raises.
    try:
        conn.execute(
            "INSERT INTO memory_writes ("
            "audit_id, ns, path, created_note, sha256_before, sha256_after, bytes_before, "
            "bytes_after, frontmatter_keys_changed, trace_id, actor, approval_id, grant_id, "
            "grant_sha256, artifact_sha256, diff_path, diff_sha256, audit_path, intent_ms, "
            "committed_ms, op, path_before, path_after, reverts_audit_id, quarantine_path) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(audit_id) DO NOTHING",
            (
                audit_id, values["ns"], values["path"], 1 if record.get("created_note") else 0,
                values["sha256_before"], values["sha256_after"],
                _audit_int(values["bytes_before"], default=0),
                _audit_int(values["bytes_after"], default=0),
                json.dumps(keys) if keys is not None else None,
                values["trace_id"], values["actor"], values["approval_id"], values["grant_id"],
                values["grant_sha256"], values["artifact_sha256"],
                values["diff_path"], values["diff_sha256"], audit_path, intent_ms, committed_ms,
                op, values["path_before"], values["path_after"],
                values["reverts_audit_id"], values["quarantine_path"],
            ),
        )
    except sqlite3.IntegrityError as exc:
        raise MalformedAuditLine(f"memory_writes refused the record: {exc}") from exc


MEMWRITE_COLUMNS = (
    "audit_id", "ns", "path", "created_note", "op", "path_before", "path_after",
    "reverts_audit_id", "quarantine_path", "sha256_before", "sha256_after",
    "bytes_before", "bytes_after", "frontmatter_keys_changed", "trace_id", "actor",
    "approval_id", "grant_id", "grant_sha256", "artifact_sha256", "diff_path",
    "diff_sha256", "audit_path", "intent_ms", "committed_ms",
)


def memory_writes(conn: sqlite3.Connection, *,
                  path: str | None = None, trace_id: str | None = None,
                  actor: str | None = None, limit: int = 50) -> list[dict]:
    """Every recorded write to the owner's brain, newest first, filtered by note, run or actor."""
    where, params = [], []
    if path:
        where.append("path = ?")
        params.append(path)
    if trace_id:
        where.append("trace_id = ?")
        params.append(trace_id)
    if actor:
        where.append("actor = ?")
        params.append(actor)
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    params.append(max(1, min(int(limit), 1000)))
    # The note's current title rides along: a path can be an unreadable pasted first line.
    columns = ", ".join(f"w.{c}" for c in MEMWRITE_COLUMNS)
    rows = conn.execute(
        f"SELECT {columns}, n.title AS note_title FROM memory_writes w "
        f"LEFT JOIN notes n ON n.path = w.path"
        f"{clause.replace(' WHERE ', ' WHERE w.').replace(' AND ', ' AND w.')} "
        f"ORDER BY w.intent_ms DESC, w.rowid DESC LIMIT ?", params).fetchall()
    return [_memwrite_dict(r) for r in rows]


def _memwrite_dict(row) -> dict:
    item = {c: row[c] for c in MEMWRITE_COLUMNS}
    item["created_note"] = bool(item["created_note"])
    if item["frontmatter_keys_changed"]:
        try:
            item["frontmatter_keys_changed"] = json.loads(item["frontmatter_keys_changed"])
        except json.JSONDecodeError:
            pass
    # `safe_write` announced a write and never came back: named on the row.
    item["committed"] = item["committed_ms"] is not None
    # Only the list query joins the title; `.keys()` tells a missing column from a null title.
    if "note_title" in row.keys():
        item["note_title"] = row["note_title"]
    return item


def memory_write_detail(conn: sqlite3.Connection, audit_id: str) -> dict | None:
    """One write with its retained diff.

    The sidecar is read with `newline=""` (a CRLF note's diff holds real `\\r` bytes). `diff_sha256` is
    checked, not trusted: a mismatch is reported as `diff_intact: False` beside the text.
    """
    row = conn.execute(
        f"SELECT {', '.join(MEMWRITE_COLUMNS)} FROM memory_writes WHERE audit_id = ?",
        (audit_id,)).fetchone()
    if row is None:
        return None
    item = _memwrite_dict(row)
    item["diff"] = None
    item["diff_intact"] = None
    item["diff_missing_reason"] = None
    try:
        with open(item["diff_path"], "r", encoding="utf-8", newline="") as handle:
            diff = handle.read()
    except OSError as exc:
        item["diff_missing_reason"] = f"{type(exc).__name__}: the retained diff is not readable"
        return item
    item["diff"] = diff
    item["diff_intact"] = (
        sha256_hex(diff) == (item["diff_sha256"] or "")
    )
    return item

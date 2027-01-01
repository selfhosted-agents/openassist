"""What memory was handed and what changed in it: the reads behind `/memory/changes` and `/memory/turns`."""

from __future__ import annotations

import sqlite3

from core.memory import ports as memory_errors
from core.memory import ports as memory_types
from core.memory import factory as memory_factory


def same_sha(current: str | None, after: str | None) -> bool:
    """Both shas known and equal: two unknowns (a corrupt decision row, a note this process cannot
    read) must never agree into a button `revert` is guaranteed to refuse."""
    return current is not None and after is not None and current == after


#: How many ids one `IN (...)` clause carries: comfortably under SQLite's variable limit even for a
#: trace with a long list of decisions.
_REVERT_CHUNK = 500


def _chunked(items: list[str], size: int) -> list[list[str]]:
    return [items[i:i + size] for i in range(0, len(items), size)]


def reverted_of(conn, audit_ids: list[str]) -> dict[str, bool]:
    """Whether each of `audit_ids`' effects is presently undone, walking every chain at once. An
    audit id is reverted by AT MOST ONE later write, so "reverted" is the parity of its chain."""
    ids = list(dict.fromkeys(audit_ids))
    reverted = {a: False for a in ids}
    current = {a: a for a in ids}
    seen = {a: {a} for a in ids}
    active = list(ids)
    while active:
        lookup: dict[str, str] = {}
        currents = [current[a] for a in active]
        for chunk in _chunked(currents, _REVERT_CHUNK):
            placeholders = ",".join("?" * len(chunk))
            rows = conn.execute(
                "SELECT reverts_audit_id, audit_id FROM memory_writes WHERE "
                f"committed_ms IS NOT NULL AND reverts_audit_id IN ({placeholders}) "
                "ORDER BY rowid", chunk).fetchall()
            # The FIRST committed reverter per link, by rowid (what a `LIMIT 1` on the partial index
            # `idx_memory_writes_reverts` returns); a per-chain `seen` set stops a cycle.
            for reverts_id, audit_id in rows:
                lookup.setdefault(reverts_id, audit_id)
        next_active = []
        for a in active:
            nxt = lookup.get(current[a])
            if nxt is None or nxt in seen[a]:
                continue
            seen[a].add(nxt)
            current[a] = nxt
            reverted[a] = not reverted[a]
            next_active.append(a)
        active = next_active
    return reverted


def decisions_of(conn, trace_id: str) -> list[dict]:
    """A run's per-claim decisions from `memory_decisions`, never packed into `runs.output`, which
    is read as prose elsewhere. `revertible`: the file still has the sha this write left."""
    rows = conn.execute(
        "SELECT d.claim, d.decision, d.audit_id, w.path AS write_path, "
        "w.sha256_after AS write_sha_after "
        "FROM memory_decisions d LEFT JOIN memory_writes w ON w.audit_id = d.audit_id "
        "WHERE d.trace_id = ? ORDER BY d.seq", (trace_id,)).fetchall()
    memory = memory_factory.service(conn)
    current_sha: dict[str, str | None] = {}
    live_ids = [r["audit_id"] for r in rows if r["audit_id"] and r["write_path"]]
    undone = reverted_of(conn, live_ids) if live_ids else {}
    out = []
    for r in rows:
        audit_id = r["audit_id"] or ""
        path = r["write_path"]
        revertible = False
        reverted = False
        if audit_id and path:
            if path not in current_sha:
                try:
                    current_sha[path] = memory.read_for_write(path)[0]
                except (memory_errors.OutsideFolder, memory_errors.NotUTF8):
                    # Unreadable (outside the folder, or not strictly UTF-8): its sha is unknown,
                    # never a 500 that takes down the whole /memory/changes screen for one corrupt
                    # file.
                    current_sha[path] = None
            revertible = same_sha(current_sha[path], r["write_sha_after"])
            reverted = undone[audit_id]
        item = {"claim": r["claim"], "decision": r["decision"], "audit_id": audit_id,
                "revertible": revertible, "reverted": reverted}
        if path:
            item["path"] = path
        out.append(item)
    return out


#: The note the system keeps of the other notes (a registry line per note): written on every change and never a claim, so no row of Changes.
_REGISTRY = "INDEX.md"
#: The far end of a window with no end.
_EVER = 2**62


def _trace_writes(conn, traces: list[str]) -> dict[str, list]:
    """The committed writes of each trace, oldest first, that are not undo acts and not a connector's
    synced words: what a row of the Changes tab is made of."""
    out: dict[str, list] = {t: [] for t in traces}
    for chunk in _chunked(traces, _REVERT_CHUNK):
        marks = ",".join("?" * len(chunk))
        for r in conn.execute(
                "SELECT audit_id, trace_id, path, actor, sha256_after, committed_ms FROM memory_writes "
                f"WHERE committed_ms IS NOT NULL AND reverts_audit_id IS NULL AND trace_id IN ({marks}) "
                "AND path NOT LIKE 'sources/%' AND path != ? ORDER BY committed_ms, rowid", (*chunk, _REGISTRY)):
            out[r["trace_id"]].append(r)
    return out


def _change(conn, memory: memory_types.MemoryService, writes: list, reverted_of: dict[str, bool],
            current_sha: dict[str, str | None]) -> dict:
    """What a trace's writes did, in claims: `added`, `removed`, the `by`, and whether one tap undoes
    the lot. A trace is `revertible` when no later write has touched a note it wrote and none of its
    writes is already undone."""
    edit, persona = memory_types.ChangeEdit(), False
    for w in writes:
        detail = memory.memory_write_detail(w["audit_id"]) or {}
        if w["path"] == memory_types.PERSONA_FILE:
            persona = True
        else:
            edit += memory_types.parse_change(detail.get("diff"), pending=w["path"] == memory_types.PENDING_FILE)
    by = memory_types.change_by(writes[0]["actor"]) if writes else "system"
    newest: dict[str, object] = {}
    for w in writes:
        newest[w["path"]] = w
    for path in newest:
        if path not in current_sha:
            try:
                current_sha[path] = memory.read_for_write(path)[0]
            except (memory_errors.OutsideFolder, memory_errors.NotUTF8):
                current_sha[path] = None
    reverted = bool(writes) and all(reverted_of.get(w["audit_id"], False) for w in writes)
    revertible = (bool(writes) and not reverted and not any(reverted_of.get(w["audit_id"]) for w in writes)
                  and all(same_sha(current_sha[path], w["sha256_after"]) for path, w in newest.items()))
    return {"by": by, "edit": edit, "persona": persona, "reverted": reverted, "revertible": revertible, "notes": tuple(newest)}


def memory_changes(conn: sqlite3.Connection, memory: memory_types.MemoryService, *, job: str, limit: int,
                   between: tuple[int, int] = (0, _EVER)) -> list[dict]:
    """The feed, newest first: the runs of `job` that changed or held something, then every other trace's committed writes.
    `between` keeps a run that ended inside it and a trace with any write inside it, so a window is not crowded out by newer rows; each row still holds all of its writes."""
    since, until = between
    # A RUN THAT FINISHED AND KEPT NOTHING IS NOT A CHANGE (one "Looked over memory and kept nothing new" row per chat turn, five in eight minutes, while
    # the summary below counts none of them). A run that did not finish still has its row, since the owner may need to act on it, and so has a run that
    # held something back (`held-for-space` writes no file and no audit id, only a decision row; a head change held for the owner is `pending-head`): "so the owner sees what waited".
    runs = conn.execute(
        "SELECT trace_id, started_ts, ended_ts, status, output, source, raw_prompt FROM runs WHERE job = ? "
        "AND (COALESCE(status, '') NOT LIKE 'ok%' OR EXISTS (SELECT 1 FROM memory_writes w WHERE w.trace_id = runs.trace_id "
        "AND w.committed_ms IS NOT NULL AND w.path NOT LIKE 'sources/%') "
        "OR EXISTS (SELECT 1 FROM memory_decisions d WHERE d.trace_id = runs.trace_id AND d.decision IN ('held-for-space', 'pending-head'))) "
        "AND COALESCE(ended_ts, started_ts) BETWEEN ? AND ? "
        "ORDER BY started_ts DESC LIMIT ?", (job, since, until, limit)).fetchall()
    others = [r["trace_id"] for r in conn.execute(
        "SELECT trace_id, MAX(committed_ms) AS at FROM memory_writes WHERE committed_ms BETWEEN ? AND ? "
        "AND reverts_audit_id IS NULL AND path NOT LIKE 'sources/%' AND path != ? AND trace_id NOT IN "
        "(SELECT trace_id FROM runs WHERE job = ?) GROUP BY trace_id ORDER BY at DESC LIMIT ?",
        (since, until, _REGISTRY, job, limit))]
    traces = [r["trace_id"] for r in runs] + others
    writes = _trace_writes(conn, traces)
    undone = reverted_of(conn, [w["audit_id"] for ws in writes.values() for w in ws])
    current_sha: dict[str, str | None] = {}
    out = []
    for r in runs:
        done = _change(conn, memory, writes[r["trace_id"]], undone, current_sha)
        wrote = bool(writes[r["trace_id"]])
        edit = done["edit"]
        said = (memory_types.change_sentence("curator", edit, persona=done["persona"])
                if (edit.added or edit.removed or edit.held) else
                memory_types.run_sentence(r["status"] or "", wrote=wrote, output=r["output"] or ""))
        out.append({"when": r["ended_ts"] or r["started_ts"], "what": said, "run": r["trace_id"],
                    "status": r["status"], "decisions": decisions_of(conn, r["trace_id"]),
                    # A run the owner started by hand (`memory_types.BY_HAND_SOURCE`) is theirs, one made after a chat went quiet is "after your chat", and the rest is the clock's overnight tidy-up.
                    "by": memory_types.change_run_by(r["source"], r["raw_prompt"]), "added": [t for t, _ in edit.added],
                    "removed": [t for t, _ in edit.removed],
                    "revertible": done["revertible"], "reverted": done["reverted"]})
    for trace in others:
        ws = writes[trace]
        if not ws:
            continue
        done = _change(conn, memory, ws, undone, current_sha)
        edit = done["edit"]
        out.append({"when": max(w["committed_ms"] for w in ws),
                    "what": memory_types.change_sentence(done["by"], edit, persona=done["persona"], notes=done["notes"]),
                    "run": trace, "status": "ok", "decisions": [], "by": done["by"],
                    "added": [t for t, _ in edit.added], "removed": [t for t, _ in edit.removed],
                    "forgot": [t for t, why in edit.removed if why == memory_types.fate.FORGOT_IN_CHAT],
                    "revertible": done["revertible"], "reverted": done["reverted"]})
    out.sort(key=lambda row: row["when"] or 0, reverse=True)
    return out[:limit]


def memory_changes_since(conn: sqlite3.Connection, since: int) -> int:
    """How many traces the feed lists whose newest write is at or after `since`, counted by the database."""
    return conn.execute(
        "SELECT COUNT(*) FROM (SELECT trace_id FROM memory_writes WHERE committed_ms IS NOT NULL AND reverts_audit_id IS NULL "
        "AND path NOT LIKE 'sources/%' AND trace_id IS NOT NULL GROUP BY trace_id HAVING MAX(committed_ms) >= ?)",
        (since,)).fetchone()[0]


def turn_number(conn: sqlite3.Connection, conversation: str | None, started: int) -> int | None:
    """The turn's number in its conversation: the owner's own turns that began by `started`."""
    if not conversation:
        return None
    return conn.execute(
        "SELECT COUNT(*) FROM runs WHERE conversation_id = ? AND parent_trace_id IS NULL "
        "AND job IS NULL AND started_ts <= ?", (conversation, started)).fetchone()[0] or None


def memory_turn_rows(conn: sqlite3.Connection, *, after: int, run: str, limit: int) -> list[sqlite3.Row]:
    """The newest top-level runs handed memory before the cursor `(after, run)`. `INDEXED BY` keeps it a walk of
    `idx_runs_started`, not a sort of every such run (`tests/api/test_list_routes_paged.py` reads the plan)."""
    return conn.execute(
        "SELECT trace_id, started_ts, conversation_id, memory_used FROM runs INDEXED BY idx_runs_started "
        "WHERE memory_used IS NOT NULL AND memory_used NOT IN ('', '[]') AND parent_trace_id IS NULL "
        "AND started_ts <= ? AND (started_ts, trace_id) < (?, ?) ORDER BY started_ts DESC, trace_id DESC LIMIT ?",
        (after, after, run, limit)).fetchall()


def memory_turn_row(conn: sqlite3.Connection, run: str) -> sqlite3.Row | None:
    """What one run was handed from memory and the posture it began in, or None for no such run."""
    return conn.execute("SELECT trace_id, started_ts, conversation_id, memory_used, posture_memory, "
                        "posture_internet FROM runs WHERE trace_id = ?", (run,)).fetchone()

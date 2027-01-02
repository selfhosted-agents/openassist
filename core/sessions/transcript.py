"""What a stored turn carries besides its text: what it reasoned, and what it did.

Both belong to the run, not the message, and are attached at read time by `sessions.messages_of`, never
joined onto the row, so nothing drifts from the ledger. Takes a connection and trace ids and returns dicts,
so `sessions` imports it without a cycle.
"""

from __future__ import annotations

import json
import sqlite3

# The ledger's own thinking vocabulary; `metered` never imports back, so no cycle.
from core.compaction.adapters import loop as compaction_loop
from core.compaction.domain.record import receipt_facts
from core.config import fence
from core.db.tool_input import parsed_hosts
from core.runs import cancel as cancel_mod
from core.runs import notices as notices_mod
from core import outcome as outcome_mod
from core.runs import toolrefused
from core.runs.record import exit_of, parsed_tool_input
from core.security import metered as metered_mod
from core.tools import folders as folders_mod
from core.types import SENT_STATUS
from core.util import stayed

__all__ = ["reasoning_by_trace", "work_by_trace", "reach_of_children", "unfinished_children"]

#: What a turn's receipt reads of its background tasks' calls: the endpoint, the hosts a plugin call could
#: reach, whether it ran, and cost (`work_by_trace`'s keys). The tokens ride with the cost: an unpriced call
#: counts only if it moved tokens (`core/cost/pricestate.py`).
_REACH_KEYS = ("kind", "tool", "provider", "model", "local", "allowed", "status", "outcome", "hosts", "span_id", "cost", "tokens_in", "cache_read", "tokens_out")


def reasoning_by_trace(conn: sqlite3.Connection,
                       traces: list[str]) -> dict[str, list[str]]:
    """What each run reasoned, in arrival order, keyed by trace, in one query.

    Ordered by `id` (arrival; `core/db/events._emit_thinking`), never by `span_id`, a random uuid4.
    """
    if not traces:
        return {}
    marks = ",".join("?" * len(traces))
    out: dict[str, list[str]] = {}
    for row in conn.execute(
            f"SELECT trace_id, text FROM thinking WHERE trace_id IN ({marks}) "
            f"ORDER BY id", traces).fetchall():
        if (row["text"] or "").strip():
            out.setdefault(row["trace_id"], []).append(row["text"])
    return out


def work_by_trace(conn: sqlite3.Connection, traces: list[str]) -> dict[str, list[dict]]:
    """What each run did, in order (`ts`, then `id`), keyed by trace.

    The shape is `core/agent/loop/runbus.span_frame`'s, so the browser composes a reloaded line as it does a live
    one. `span_id` and `parent_id` let it nest as `reads.run_tree` does, an orphan promoted to a root.

    `input_summary` is carried from migration 075: the summariser's capped, redacted line. SECURITY: the raw
    `Event.tool_input` is never persisted. Before 075 it is `None`, distinct from `""` (the summariser found
    nothing), so the key is omitted when null and the client says the record starts later.
    """
    out = _work(conn, traces)
    spawners = [t for t, lines in out.items() if any(line["tool"] == "spawn" for line in lines)]
    reach, unfinished = reach_of_children(conn, spawners), unfinished_children(conn, spawners)
    for trace, lines in out.items():
        for line in lines:
            # NOT ON THE CARD THE SPAWN PAUSED ON: that row is the pause, and the call that ran is the one that started a task.
            if line["tool"] == "spawn" and line["outcome"] != outcome_mod.Outcome.HELD:
                if (trace, line["span_id"]) in reach:
                    line["reach"] = reach[(trace, line["span_id"])]
                # THIS READ KNOWS HOW MANY OF THE TASKS ARE NOT OVER, even none: a spawn row with no such count is one the page has only watched.
                line["unfinished"] = unfinished.get((trace, line["span_id"]), 0)
    return out


def reach_of_children(conn: sqlite3.Connection, parents: list[str]) -> dict[tuple[str, str], list[dict]]:
    """Where the background tasks a turn started went, keyed by `(parent trace, spawn call's span)`: their
    calls as `work_by_trace` writes them, cut to `_REACH_KEYS`. SECURITY: a receipt is complete only if it
    counts what its tasks reached, or it could say "Stayed" over a call that left. Before migration 092 there
    are no tasks."""
    if not parents:
        return {}
    marks = ",".join("?" * len(parents))
    try:
        children = conn.execute(
            f"SELECT trace_id, parent_trace_id, parent_span_id FROM runs WHERE parent_trace_id IN ({marks}) "
            f"ORDER BY rowid", parents).fetchall()
    except sqlite3.OperationalError as exc:
        if "no such column" not in str(exc):
            raise
        return {}
    lines = _work(conn, [row["trace_id"] for row in children])
    out: dict[tuple[str, str], list[dict]] = {}
    for row in children:
        # A TASK THAT HAS MADE NO CALL YET (queued, or only just started) is still a task the spawn started: its key is there, with nothing in it.
        out.setdefault((row["parent_trace_id"], row["parent_span_id"]), [])
        for line in lines.get(row["trace_id"], []):
            # A MEMBER THE CHAIN SENT THE PROMPT TO AND THAT FAILED is a call that left, though the task's answer came from another (`SENT_STATUS`).
            if line["kind"] in ("model_call", "tool_call") or (line["kind"] == "model_skip" and line["status"] == SENT_STATUS):
                out.setdefault((row["parent_trace_id"], row["parent_span_id"]), []).append(
                    {**{key: line[key] for key in _REACH_KEYS if key in line},
                     **({"timings": {stayed.SENT_KEY: False}} if line.get("timings", {}).get(stayed.SENT_KEY) is False else {})})
    return out


def unfinished_children(conn: sqlite3.Connection, parents: list[str]) -> dict[tuple[str, str], int]:
    """How many tasks each spawn call started are not over (`UNSETTLED` or `PARKED`), keyed as
    `reach_of_children`. While non-zero the page calls the receipt `partial`. No task, no key."""
    if not parents:
        return {}
    marks = ",".join("?" * len(parents))
    live = (*cancel_mod.UNSETTLED, *cancel_mod.PARKED)
    try:
        rows = conn.execute(
            f"SELECT parent_trace_id, parent_span_id, COUNT(*) AS n FROM runs WHERE parent_trace_id IN ({marks}) "
            f"AND status IN ({','.join('?' * len(live))}) GROUP BY parent_trace_id, parent_span_id", [*parents, *live]).fetchall()
    except sqlite3.OperationalError as exc:
        if "no such column" not in str(exc):
            raise
        return {}
    return {(row["parent_trace_id"], row["parent_span_id"]): int(row["n"]) for row in rows}


#: The parts `tokens_by_section` files (`core/agent/context/sections.py`), in the receipt's order.
SECTIONS = ("persona", "memory", "system", "history", "results", "schemas")


def _timing_facts(raw: str | None, counted: int = 0) -> dict[str, int | bool | dict[str, int] | None]:
    """What a reloaded receipt reads of a call's `timings` TEXT: `ttft_ms`, `context_window`, `context_size`, `context_tokens`
    (each only as a real number), `usage_reported: false` and `context_assumed: true` when exactly so, `thought_tokens` (a count or None). An
    older call gets the size its trigger read (`compaction_loop.size_read`). The room writes this column, so a
    text that is not an object gives nothing."""
    try:
        found = json.loads(raw or "{}")
    except ValueError:
        return {}
    if not isinstance(found, dict):
        return {}
    facts: dict[str, int | bool | dict[str, int] | None] = {key: found[key] for key, least in (("ttft_ms", 0), ("context_window", 1), ("context_size", 1))
                                    if isinstance(found.get(key), int) and not isinstance(found[key], bool) and found[key] >= least}
    if "context_size" not in facts and "context_window" in facts and (size := compaction_loop.size_read(counted, raw)) is not None:
        facts["context_size"] = size
    # THE RECEIPT'S "What was sent": the call's prompt by section (`core/agent/context/sections.py`), whole or not at all.
    parts = found.get("context_tokens")
    if isinstance(parts, dict) and set(parts) == set(SECTIONS) and all(isinstance(n, int) and not isinstance(n, bool) and n >= 0 for n in parts.values()):
        facts["context_tokens"] = {key: parts[key] for key in SECTIONS}
    if found.get("usage_reported") is False:
        facts["usage_reported"] = False
    # THINKING INSIDE THE OUTPUT: a count, or None for a provider that gave none (the receipt's "not reported").
    if "thought_tokens" in found and (found["thought_tokens"] is None or (type(found["thought_tokens"]) is int and found["thought_tokens"] >= 0)):
        facts["thought_tokens"] = found["thought_tokens"]
    if found.get("context_assumed") is True:
        facts["context_assumed"] = True
    # THE ROW THAT CLOSED A TURN WHOSE PROMPT NEVER LEFT (`core/util/stayed.py`): without it the receipt names a cloud model that was never reached under Left.
    if found.get(stayed.SENT_KEY) is False:
        facts[stayed.SENT_KEY] = False
    return facts


def _passes(conn: sqlite3.Connection, traces: list[str]) -> dict[str, dict]:
    """The facts of the pass each model call made room for, keyed by the call's span (`compaction_records`, `receipt_facts`): an unreadable record is none."""
    out: dict[str, dict] = {}
    try:
        rows = conn.execute(f"SELECT span_id, record FROM compaction_records WHERE trace_id IN ({','.join('?' * len(traces))})", traces).fetchall()
    except sqlite3.OperationalError as exc:                                  # a store from before migration 091
        if "no such table" not in str(exc):
            raise
        return out
    for row in rows:
        try:
            record = json.loads(row["record"])
        except ValueError:
            continue
        if isinstance(record, dict) and (facts := receipt_facts(record)):
            out[row["span_id"]] = facts
    return out


def _notices(conn: sqlite3.Connection, traces: list[str]) -> dict[int, dict]:
    """The platform's notice of each failed plugin call of these runs, keyed by event row, built as
    `core.views.reads.trace` builds it: the reason and, for a write refused on a read-only folder, its folder
    (`core.tools.folders.refused_folder`), so a reloaded chat keeps the "Allow changes in <folder>" offer."""
    marks = ",".join("?" * len(traces))
    reasons = {r["event_id"]: r["reason"] for r in conn.execute(
        f"SELECT event_id, reason FROM tool_outputs WHERE reason IS NOT NULL AND trace_id IN ({marks})", traces).fetchall()
        if r["reason"] in notices_mod.REASONS}
    if not reasons:
        return {}
    keys = ",".join("?" * len(reasons))
    tools = {r["id"]: r["tool"] or "" for r in conn.execute(f"SELECT id, tool FROM events WHERE id IN ({keys})", list(reasons)).fetchall()}
    inputs = dict(conn.execute(f"SELECT event_id, input FROM tool_inputs WHERE event_id IN ({keys})", list(reasons)).fetchall())
    out: dict[int, dict] = {}
    for event_id, reason in reasons.items():
        folder = folders_mod.noticed(tools.get(event_id, ""), reason, parsed_tool_input(inputs.get(event_id)))
        if notice := notices_mod.notice_of(tools.get(event_id, ""), reason, folder):
            out[event_id] = notice
    return out


def _work(conn: sqlite3.Connection, traces: list[str]) -> dict[str, list[dict]]:
    """`work_by_trace` without the tasks' reach: the lines of these runs alone."""
    if not traces:
        return {}
    marks = ",".join("?" * len(traces))
    out: dict[str, list[dict]] = {}
    # The hosts a plugin call's room could reach (migration 122), keyed as `steps_of` keys them.
    hosts = {r["event_id"]: parsed_hosts(r["hosts"]) for r in conn.execute(
        f"SELECT event_id, hosts FROM tool_outputs WHERE hosts IS NOT NULL AND trace_id IN ({marks})",
        traces).fetchall()}
    passes = _passes(conn, traces)
    notices = _notices(conn, traces)
    # A page that held instructions for an assistant (`fence.ignored`), a shell call's exit code (recorded, 167, or its `exit N`
    # line on an older row) and how long a tool ran, so a reloaded answer draws what the live one did.
    ignored: set[int] = set()
    exits: dict[int, int] = {}
    ran_ms: dict[int, int] = {}
    for r in conn.execute(f"SELECT o.event_id, e.tool, o.exit_code, o.ran_ms, CASE WHEN e.tool = 'bash' THEN substr(o.output, 1, 24) "
                          f"WHEN e.tool = 'web_fetch' THEN o.output END AS output "
                          f"FROM tool_outputs o JOIN events e ON e.id = o.event_id WHERE (e.tool IN ('web_fetch', 'bash') OR o.ran_ms IS NOT NULL) "
                          f"AND o.trace_id IN ({marks})", traces).fetchall():
        if r["ran_ms"] is not None:
            ran_ms[r["event_id"]] = r["ran_ms"]
        if r["tool"] == "web_fetch" and fence.ignored(r["output"] or ""):
            ignored.add(r["event_id"])
        elif (code := exit_of(r["tool"], r["output"], r["exit_code"])) is not None:
            exits[r["event_id"]] = code
    # WHY EACH REFUSED CALL DID NOT RUN (`toolrefused.why`), read from the words the model was given, as a live span's `why` is.
    refusals = {r["event_id"]: reason for r in conn.execute(
        f"SELECT o.event_id, substr(o.output, 1, {toolrefused.WHY_CHARS * 2}) AS says FROM tool_outputs o JOIN events e ON e.id = o.event_id "
        f"WHERE e.kind = 'tool_call' AND {outcome_mod.sql(outcome_mod.REFUSALS, 'e')} AND o.trace_id IN ({marks})", traces).fetchall() if (reason := toolrefused.why(r["says"]))}
    for row in conn.execute(
            f"SELECT id, trace_id, span_id, parent_id, kind, tool, model, provider, tokens_in, "
            f"tokens_out, cache_read, cost, latency_ms, allowed, status, outcome, ts, overhead, purpose, "
            f"input_summary, on_machine, timings "
            f"FROM events WHERE trace_id IN ({marks}) ORDER BY ts, id", traces).fetchall():
        line = {"kind": row["kind"], "tool": row["tool"], "model": row["model"],
                # Which endpoint answered, as `span_frame` sends it; the egress claim reads it.
                "provider": row["provider"],
                # The tree shape, as `reads.run_tree` nests it.
                "span_id": row["span_id"], "parent_id": row["parent_id"],
                "tokens_in": row["tokens_in"], "tokens_out": row["tokens_out"],
                "cache_read": row["cache_read"], "cost": row["cost"],
                "latency_ms": row["latency_ms"], "allowed": row["allowed"],
                # A held call is `needs_approval`, a refused one `denied`: a card is not counted as a refusal.
                "status": row["status"], "ts": row["ts"]}
        if row["kind"] == "tool_call":
            line["outcome"] = row["outcome"]
        # Whether it ran on this machine (migration 136), as `span_frame` sends it; absent if unknown. Not the
        # slug.
        if row["on_machine"] is not None:
            line["local"] = bool(row["on_machine"])
        # The `timings` figures a reloaded receipt reads ("First word", "Context"), and the pass it made room
        # for.
        if row["kind"] == "model_call" and (timings := _timing_facts(row["timings"], int(row["tokens_in"] or 0) + int(row["cache_read"] or 0))):
            line["timings"] = timings
        if row["kind"] == "model_call" and row["span_id"] in passes:
            line["compaction"] = passes[row["span_id"]]
        # Omitted when null, as `span_frame` omits it: `None` reaches the client as an absent key beside a
        # `pre_075` marker; `""` as an absent key alone.
        if row["input_summary"] is not None:
            if row["input_summary"]:
                line["input_summary"] = row["input_summary"]
        else:
            line["summary_unkept"] = True
        # Whose work it was (migration 051), so a pinned-local compile is not drawn as the answer's model.
        # Omitted rather than sent false, as `span_frame` does.
        if row["overhead"]:
            line["overhead"] = True
            line["purpose"] = row["purpose"]
            line["says"] = metered_mod.says_for(row["purpose"])
        if hosts.get(row["id"]) is not None:
            line["hosts"] = hosts[row["id"]]
        if row["id"] in notices:
            line["notice"] = notices[row["id"]]
        if row["id"] in ignored:
            line["ignored"] = True
        if row["id"] in refusals:
            line["why"] = refusals[row["id"]]
        if row["id"] in exits:
            line["exit"] = exits[row["id"]]
        if row["id"] in ran_ms:
            line["ran_ms"] = ran_ms[row["id"]]
        out.setdefault(row["trace_id"], []).append(line)
    return out

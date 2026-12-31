"""The ledger read — what a window cost, served from `core/views/eval/ledger.py`'s compute.

Nothing in this package opens a transaction or mutates a row.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import asdict

from core.cost import metering
from core.runs import toolrefused
from core.views.eval import ledger as ledger_mod
from core.views.reads import occurrence_cost, taskcost, toolwhere, usage


def ledger_dict(conn: sqlite3.Connection, since_ms: int, until_ms: int) -> dict:
    led = ledger_mod.compute(conn, since_ms, until_ms)
    data = asdict(led)
    data.update(
        window_days=led.window_days,
        total_input=led.total_input,
        cache_efficiency=led.cache_efficiency,
        # Served rather than divided in the browser, so the page and the CLI cannot answer
        # "how much of this was our own thinking" differently.
        overhead_share=led.overhead_share,
        narrative=led.narrative(),
        # What it cost to FINISH things, yesterday — the number beside the month's total
        # that a person can actually feel. Per completed task; the definition is the
        # module's docstring, because the denominator is the whole decision.
        tasks_yesterday=taskcost.yesterday(conn),
        by_task=occurrence_cost.by_job(conn, since_ms, until_ms),
        # WHO SPENT IT AND WHICH PLUGIN FILLED THE CONTEXT: the two breakdowns beside by-model (`core/views/reads/usage.py`).
        by_agent=usage.by_agent(conn, since_ms, until_ms),
        by_plugin=usage.by_plugin(conn, since_ms, until_ms),
        # HOW OLD THE PRICES ARE, served beside the figures they produced. With one cost
        # column every number on every cost screen is tokens times a price out of
        # `core/cost/pricebook.json`, so a stale book is not a rounding error — it is every
        # figure being wrong in the same direction at once, and that direction flatters us
        # (published prices come down more often than they go up). This module's own header
        # records a price sitting at a cancelled rate for a week while the reconciliation
        # test stayed green, because the book and the CLI agreed and both were wrong.
        pricebook_age_days=metering.pricebook_age_days(),
        pricebook_stale=metering.pricebook_is_stale(),
    )
    return data


#: The `events` columns the ledger's rows may be filtered on by equality.
EVENT_FILTERS = ("tool", "ns", "kind", "trace_id", "status", "model")
#: How much of a refused call's words a row carries: the sentence the chat was told, not the whole stored output.
REFUSAL_CHARS = 600


def _of_plugin(plugin: str) -> str:
    """The `LIKE` pattern (`ESCAPE '\\'`) for one connector's tools, `mcp__<plugin>__<tool>`: the underscores and any `%` in the name are themselves, not wildcards."""
    return re.sub(r"([\\%_])", r"\\\1", f"mcp__{plugin}__") + "%"


def _says_of_refusals(conn: sqlite3.Connection, events: list[dict]) -> None:
    """Add `says` (the words the call was refused with, `tool_outputs.output`, cut at `REFUSAL_CHARS`) to the refused tool calls of one page, in place: what Activity's Refused reading tells the owner."""
    denied = [e for e in events if e.get("kind") == "tool_call" and toolrefused.is_refused(e.get("allowed"), e.get("status")) and e.get("trace_id") is not None]
    if not denied:
        return
    marks = ",".join("(?,?)" for _ in denied)
    params = [REFUSAL_CHARS, *(value for e in denied for value in (e["trace_id"], e["id"]))]
    said = {(r["trace_id"], r["event_id"]): r["says"] for r in conn.execute(
        f"SELECT trace_id, event_id, substr(output, 1, ?) AS says FROM tool_outputs WHERE (trace_id, event_id) IN (VALUES {marks})", params)}
    for e in denied:
        if (e["trace_id"], e["id"]) in said:
            e["says"] = said[(e["trace_id"], e["id"])]


def events_page(conn: sqlite3.Connection, filters: dict, *, since_ms: int | None, limit: int) -> dict:
    """The ledger's rows newest first, with the count and the sums over every row the filters match.
    `filters` maps an `EVENT_FILTERS` column to its value; an empty value filters nothing. `plugin` keeps the calls of one connector's tools, `refused` the tool calls the
    chat calls "Refused" (`toolrefused.sql`: `allowed = 0`, whatever the status, but no wait). A refused tool call carries `says`, its refusal in words."""
    clauses, params = [], []
    for column in EVENT_FILTERS:
        if filters.get(column):
            clauses.append(f"{column} = ?")
            params.append(filters[column])
    if filters.get("plugin"):
        clauses.append("tool LIKE ? ESCAPE '\\'")
        params.append(_of_plugin(filters["plugin"]))
    if filters.get("refused"):
        clauses.append(toolrefused.sql())
    if since_ms:
        clauses.append("ts >= ?")
        params.append(int(since_ms))
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    total = conn.execute(f"SELECT COUNT(*) AS n FROM events {where}", params).fetchone()["n"]
    rows = conn.execute(f"SELECT * FROM events {where} ORDER BY id DESC LIMIT ?", (*params, limit)).fetchall()
    totals = conn.execute(
        "SELECT COALESCE(SUM(cost),0) AS cost, COALESCE(SUM(tokens_in),0) AS tokens_in, "
        f"COALESCE(SUM(tokens_out),0) AS tokens_out, COALESCE(SUM(cache_read),0) AS cache_read FROM events {where}",
        params).fetchone()
    events = [dict(r) for r in rows]
    toolwhere.where_for_events(conn, events)
    _says_of_refusals(conn, events)
    return {"total": total, "limit": limit, "totals": dict(totals), "events": events}


def day_costs(conn: sqlite3.Connection, marks: list[int]) -> list[dict]:
    """What each `[start, next start)` window of `marks` cost: the owner's own work, `GET /ledger`'s `cost`."""
    out = []
    for start, end in zip(marks, marks[1:]):
        row = conn.execute("SELECT COALESCE(SUM(CASE WHEN COALESCE(overhead, 0) = 0 THEN cost END), 0.0) FROM events "
                           "WHERE ts >= ? AND ts < ?", (start, end)).fetchone()
        out.append({"start_ms": start, "end_ms": end, "cost": float(row[0] or 0.0)})
    return out

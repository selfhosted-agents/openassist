"""Who spent it and which plugin cost tokens: the Usage page's two breakdowns beside the ledger's by-model one.

`by_agent`: the window's model calls grouped by who made them. A turn the owner started is `Chat`; a scheduled run is the job or task by name; a helper a turn
started is `Helpers`; the control plane's own calls carry the purpose they were made for (`critic`, `compaction`, ...) and are named by it. Calls that answered
only: a row with no tokens is bookkeeping (a run's closing row), not a call anyone paid for.

`by_plugin`: the window's plugin tool calls, per plugin: how many, how many failed or were refused, and the tokens their results put back in front of the model
(estimated at four characters to a token, the loop's own rule). A plugin's calls are free to make and still cost the tokens its answers fill the context with, which is
what this column is for. A cost is NOT split by plugin: nothing records which plugin a model call's tokens were for, so no figure here pretends to.

`typical_first_word_ms`: how long each model usually takes to say its first word, the median of the `timings.ttft_ms` its latest calls recorded
(`core/inference/sdk.py`). A model nobody has watched stream has none, and the picker says nothing for it rather than a guess.

Nothing in this package opens a transaction or mutates a row.
"""

from __future__ import annotations

import sqlite3
import statistics

from core import outcome as outcome_mod
from core.cost import pricestate
from core.rooms.domain.ticket import plugin_of
from core.types import now_ms

__all__ = ["by_agent", "by_plugin", "typical_first_word_ms", "CHARS_PER_TOKEN", "SPEED_CALLS", "SPEED_DAYS"]

#: How much of the ledger a model's typical speed is read from: its latest calls that recorded a first word, none older than this many days. A recent
#: answer says more about a model than last quarter's, and the read stays one bounded scan of the hot table.
SPEED_CALLS, SPEED_DAYS = 50, 30

#: The rule the loop uses to turn a result's length into tokens (`core.compaction.domain.units`): an estimate, said as one.
CHARS_PER_TOKEN = 4

#: What a call read, cached or not: a column that was never written is NULL, and a sum with a NULL in it is NULL, so each is coalesced.
_READ = "(COALESCE(e.tokens_in, 0) + COALESCE(e.cache_read, 0) + COALESCE(e.cache_write, 0))"
_WHO = ("CASE WHEN COALESCE(e.purpose, '') <> '' THEN 'purpose:' || e.purpose "
        "WHEN r.job IS NOT NULL THEN 'job:' || r.job "
        "WHEN r.source = 'subagent' THEN 'helpers' "
        "ELSE 'chat' END")


def _label(who: str) -> str:
    kind, _, name = who.partition(":")
    if kind in ("job", "purpose"):
        return name.replace("_", " ").replace("-", " ").capitalize()
    return {"chat": "Chat", "helpers": "Helpers"}.get(who, who)


_ANSWERED = ("e.ts >= ? AND e.ts <= ? AND e.kind = 'model_call' "
             "AND COALESCE(e.tokens_in, 0) + COALESCE(e.tokens_out, 0) + COALESCE(e.cache_read, 0) > 0")


def by_agent(conn: sqlite3.Connection, since_ms: int, until_ms: int) -> list[dict]:
    """`[{agent, label, calls, tokens, cost, price, cache_efficiency, thought}]`, biggest spender first. `cost` counts overhead too: this is where it is told apart.
    `price` is what that cost may say (`core/cost/pricestate.py`): an agent on an endpoint declared free of charge is `unpriced`, never a $0.
    `thought` is the thinking its calls reported inside their output (`timings.thought_tokens`), None when none reported a count."""
    rows = conn.execute(
        f"SELECT {_WHO} AS who, COUNT(*) AS calls, "
        f"COALESCE(SUM({_READ} + COALESCE(e.tokens_out, 0)), 0) AS tokens, COALESCE(SUM(e.cost), 0.0) AS cost, "
        f"COALESCE(SUM(e.cache_read), 0) AS cached, COALESCE(SUM({_READ}), 0) AS read, "
        "SUM(CASE WHEN json_valid(e.timings) AND json_type(e.timings, '$.thought_tokens') = 'integer' THEN json_extract(e.timings, '$.thought_tokens') END) AS thought "
        f"FROM events e LEFT JOIN runs r ON r.trace_id = e.trace_id WHERE {_ANSWERED} "
        "GROUP BY who ORDER BY cost DESC, tokens DESC, who", (since_ms, until_ms)).fetchall()
    prices = pricestate.read(conn, _ANSWERED, (since_ms, until_ms), key=_WHO, join="LEFT JOIN runs r ON r.trace_id = e.trace_id")
    return [{"agent": r["who"], "label": _label(r["who"]), "calls": int(r["calls"]), "tokens": int(r["tokens"]), "cost": float(r["cost"]),
             "price": prices.get(str(r["who"]), {}).get("price", "priced"),
             "cache_efficiency": (r["cached"] / r["read"]) if r["read"] else None,
             "thought": None if r["thought"] is None else int(r["thought"])} for r in rows]


def by_plugin(conn: sqlite3.Connection, since_ms: int, until_ms: int) -> list[dict]:
    """`[{plugin, calls, failed, refused, tokens_back}]`, the one that put the most back first. `tokens_back` is an estimate (`CHARS_PER_TOKEN`). A call that only loaded its
    tool (`Outcome.LOADED`) ran nothing and is no call here. A wait (`outcome.WAITS`) is not one either: the answer to it is a row of its own,
    and counts then."""
    rows = conn.execute(
        f"SELECT e.tool AS tool, COUNT(*) AS calls, COALESCE(SUM({outcome_mod.sql(outcome_mod.FAILURES, 'e')}), 0) AS failed, "
        f"COALESCE(SUM({outcome_mod.sql(outcome_mod.REFUSALS, 'e')}), 0) AS refused, "
        "COALESCE(SUM(LENGTH(o.output)), 0) AS chars "
        "FROM events e LEFT JOIN tool_outputs o ON o.event_id = e.id "
        f"WHERE e.ts >= ? AND e.ts <= ? AND e.kind = 'tool_call' AND {outcome_mod.not_sql((outcome_mod.Outcome.LOADED, *outcome_mod.WAITS), 'e')} "
        "AND e.tool LIKE 'mcp\\_\\_%' ESCAPE '\\' GROUP BY e.tool",
        (since_ms, until_ms)).fetchall()
    out: dict[str, dict] = {}
    for r in rows:
        name = plugin_of(r["tool"] or "")
        if name is None:
            continue
        got = out.setdefault(name, {"plugin": name, "calls": 0, "failed": 0, "refused": 0, "chars": 0})
        got["calls"] += int(r["calls"])
        got["failed"] += int(r["failed"])
        got["refused"] += int(r["refused"])
        got["chars"] += int(r["chars"])
    return sorted(({"plugin": g["plugin"], "calls": g["calls"], "failed": g["failed"], "refused": g["refused"],
                    "tokens_back": g["chars"] // CHARS_PER_TOKEN} for g in out.values()),
                  key=lambda g: (-g["tokens_back"], -g["calls"], g["plugin"]))


def typical_first_word_ms(conn: sqlite3.Connection) -> dict[str, int]:
    """`{"<provider>/<model>": ms}`: the median first-word time of each model's latest `SPEED_CALLS` calls (the last `SPEED_DAYS` days) that recorded one. A model with
    none is absent. `timings` is written by the room, which is untrusted, so a text that is not JSON, or a value that is not a positive number, is skipped."""
    since = now_ms() - SPEED_DAYS * 86_400_000
    rows = conn.execute(
        "WITH t AS (SELECT provider, model, ts, id, CASE WHEN json_valid(timings) THEN json_extract(timings, '$.ttft_ms') END AS ms "
        "FROM events WHERE kind = 'model_call' AND ts >= ? AND provider IS NOT NULL AND model IS NOT NULL AND timings IS NOT NULL), "
        "r AS (SELECT provider, model, ms, ROW_NUMBER() OVER (PARTITION BY provider, model ORDER BY ts DESC, id DESC) AS n "
        "FROM t WHERE typeof(ms) IN ('integer', 'real') AND ms > 0) "
        "SELECT provider, model, ms FROM r WHERE n <= ?", (since, SPEED_CALLS)).fetchall()
    seen: dict[str, list[float]] = {}
    for row in rows:
        seen.setdefault(f"{row['provider']}/{row['model']}", []).append(float(row["ms"]))
    return {name: round(statistics.median(ms)) for name, ms in seen.items()}

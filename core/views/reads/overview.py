"""The Overview's one read: what the machine did in the last hour, as marks a page can draw.

A SPAN IS ONE `events` ROW (a model call or a tool call), and the cursor is `MAX(events.id)`: a page asks for what came after the id it
holds and draws one particle for each. The gateway's own audit lines say where a call went (`host`), by which rule and why, when the sentinel decided and
how long it took, whether a ticket went out and who performed the call; they are joined by span id and handed IN, as are the pending cards, the live topics, the
rooms the broker lists, the plugins installed and the console's daily-cap setting, because the route layer owns those readers and this module owns the query. Nothing here
writes, and a read the route could not make arrives as `None`.

The window is the last `WINDOW_MS` (sixty minutes) and at most `SPAN_CAP` spans; `facts` span a day. A `trace` asks for one run's own spans and those of its readers
and sub-agents (`runs.parent_trace_id`, at any depth), whatever their age: the flight recorder's replay. A member the chain passed over is a `skips` row, never a
span; the approvals decided in the window are `decided`, with the wait each took; `spend` is today's cost from the ledger beside `hint_ceiling`, the console's own daily cap (hostd enforces a separate one that this does not read).

What crossed the walls arrives as two windows from local midnight, handed in like the rest (`egress`: the rooms broker's rows, `forwards`: hostd's), `None` where one could not be asked, and is joined by
`overview_walls.Walls`: a tool call's `crossed`, a model call's `key`, the rooms with an unseen stretch (`unwitnessed`), the connections no call owns (`between_calls`), what was `reached` and the day's newest
`wall_marks` on each wall. `next_job` is the clock's next run, handed in. Each of these says "not known" as `None` or `false`, never as an empty answer.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from core.inference import refusal as refusal_mod
from core.views.reads.overview_walls import WALL_MARKS_DAY, Walls, latest
from core.rooms.domain.ticket import plugin_of
from core.db.run_stop import HELD_PLAN
from core.runs.cancel import PARKED, UNSETTLED
from core.types import LOADED, WAITS
from core.runs.states import run_state
from core.security.rulewords import plain_rule
from core.settings.budget import spent_today, start_of_today_ms

__all__ = ["live", "verdict_of", "DAY_MS", "WINDOW_MS", "SPAN_CAP"]

WINDOW_MS = 60 * 60 * 1000
DAY_MS = 24 * WINDOW_MS
SPAN_CAP = 500
RUN_CAP = 40
#: The most approvals `decided` lists, and the most runs a replay takes in (a run, its readers, its sub-agents).
DECIDED_CAP = 50
TREE_CAP = 200
#: Hosts listed when no span names them: the busiest of the day. A host a span names is always listed.
HOST_CAP = 12
TITLE_CUT = 80

#: A `model_call` row that is no call: the resume stamp, and the markers a run leaves when it pauses or ends before another call
#: (`core.agent.events._terminal`). The map draws only what reached a provider.
_MARKS = ("resumed", "needs_approval", "cancelled", "budget_exceeded", "refused")


def _in(*words: str) -> str:
    """`'a', 'b'` for an SQL `IN (...)`: these are this module's own constants, never a request's words."""
    return ", ".join(f"'{word}'" for word in words)


#: A `tool_call` row that is no call either: a held-back plugin tool the loop only loaded (`core.runs.record.LOADED`), which the sentinel was never asked about.
_CALLS = (f"kind IN ('model_call', 'tool_call') AND NOT (kind = 'model_call' AND status IN ({_in(*_MARKS)})) "
          f"AND NOT (kind = 'tool_call' AND status = '{LOADED}')")
_SKIPS = "kind = 'model_skip'"
_HELD = WAITS
#: `challenged`: the loop's critic sent the call back to the model, so it never ran: it bounces like a refusal.
_REFUSED = ("denied", "challenged")
_DECISIONS = {"allow": "allow", "executed": "allow", "deny": "deny", "need_approval": "need_approval"}
_BY_VERDICT = {"allowed": "allow", "denied": "deny", "held": "need_approval"}
_SPAN = ("id, trace_id, span_id, parent_id, ts, kind, provider, model, tool, tokens_in, tokens_out, cache_read, cache_write, "
         "allowed, status, latency_ms, purpose, cost, on_machine")
_SKIP = "id, trace_id, span_id, ts, provider, model, status, latency_ms, input_summary"
#: An `executed` line the runner wrote to refuse a ticket: the call did not run, so it is no outcome.
_NOT_AN_OUTCOME = ("runner-refused-unsigned",)
_SKIP_REASON_CUT = 200
_RUN = "trace_id, task, raw_prompt, title, status, started_ts, ended_ts, model, source, parent_trace_id, parent_span_id, depth, conversation_id"


def verdict_of(kind: str, allowed: int | None, status: str | None) -> str:
    """What the sentinel did with a call: a model call is never held or refused by it, a tool call is `held` on a card, `denied` when refused
    (or sent back by the critic) and `allowed` otherwise, a call nobody policed (`allowed` NULL) included."""
    if kind != "tool_call":
        return "allowed"
    if status in _HELD:
        return "held"
    return "denied" if status in _REFUSED or allowed == 0 else "allowed"


def _key(line: Mapping[str, Any]) -> tuple[str, str] | None:
    span = line.get("span_id") or line.get("tool_use_id")
    return (str(line.get("trace_id") or ""), str(span)) if span else None


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _audited(lines: Sequence[Mapping[str, Any]], wanted: Collection[tuple[str, str]]) -> dict[tuple[str, str, str], dict[str, Any]]:
    """`{(trace, span, decision): what the gateway said}` over the lines of the calls in `wanted` alone (the day's lines are twenty thousand, the page's spans
    five hundred), oldest first so a later line only fills what an earlier left empty. A mark holds the rule and the reason, the host, when the sentinel decided
    (`sentinel_at`) and how long it took (`sentinel_us`), whether a ticket went out (`None` until a decision line is joined: no line is not "no ticket") and, from the
    `executed` outcome that follows an allow, WHO PERFORMED the call (the performer's rule id, `runner-exec` or `broker-fetched`: not how it ended, a timeout and an exit 1
    read the same): no outcome for a call the gateway did not perform or whose ticket the runner refused. A `not_run` line is no verdict, and says why the allowed call was not
    run (`not_run`). A line with no span, or whose decision is a fact about another (`park-closed`), is no verdict."""
    found: dict[tuple[str, str, str], dict[str, Any]] = {}
    mine = (line for line in lines if (key := _key(line)) is not None and key in wanted)
    for line in sorted(mine, key=lambda row: _int(row.get("ts_ms")) or 0):
        decision, key = line.get("decision"), _key(line)
        group = "allow" if decision == "not_run" else _DECISIONS.get(str(decision))
        if group is None or key is None or line.get("rule") == "park-closed":
            continue
        mark = found.setdefault((*key, group), {"rule": None, "host": None, "reason": None, "sentinel_at": None, "sentinel_us": None, "ticket": None, "outcome": None, "not_run": None})
        if decision == "executed":
            if line.get("rule") not in _NOT_AN_OUTCOME:
                mark["outcome"] = mark["outcome"] or line.get("rule") or None
        elif decision == "not_run":
            mark["not_run"] = mark["not_run"] or line.get("reason") or line.get("rule") or None
        else:
            mark["rule"] = mark["rule"] or line.get("rule") or None
            mark["reason"] = mark["reason"] or line.get("reason") or None
            mark["sentinel_at"] = mark["sentinel_at"] if mark["sentinel_at"] is not None else _int(line.get("ts_ms"))
            mark["sentinel_us"] = mark["sentinel_us"] if mark["sentinel_us"] is not None else _int(line.get("latency_us"))
            mark["ticket"] = bool(mark["ticket"]) or line.get("ticket") is True
        mark["host"] = mark["host"] or str(line.get("host") or "").strip() or None
    return found


def _origin(tool: str | None) -> str:
    """Which door a call went out of: its plugin's room, the edge for the two web tools, else the built-in tools."""
    return plugin_of(tool or "") or ("edge" if tool in ("web_fetch", "web_search") else "built-in")


def _verdict(row: sqlite3.Row, audit: Mapping[tuple[str, str, str], Mapping[str, Any]]) -> str:
    """`verdict_of`, and for a tool call whose row says nothing (`allowed` NULL, as an unpoliced lane would write it) the gateway's own line for the span: a
    refusal there is a refusal here, and a hold with no allow after it is a hold."""
    verdict = verdict_of(row["kind"], row["allowed"], row["status"])
    if row["kind"] != "tool_call" or row["allowed"] is not None or verdict != "allowed":
        return verdict
    key = (row["trace_id"] or "", row["span_id"] or "")
    if (*key, "deny") in audit:
        return "denied"
    return "held" if (*key, "need_approval") in audit and (*key, "allow") not in audit else verdict


def _span(row: sqlite3.Row, audit: Mapping[tuple[str, str, str], Mapping[str, Any]]) -> dict[str, Any]:
    verdict = _verdict(row, audit)
    seen = audit.get((row["trace_id"] or "", row["span_id"] or "", _BY_VERDICT[verdict])) or {}
    rule = seen.get("rule")
    return {
        "id": row["id"], "trace_id": row["trace_id"], "span_id": row["span_id"], "parent_id": row["parent_id"], "ts": row["ts"],
        "kind": row["kind"], "provider": row["provider"], "model": row["model"], "tool": row["tool"],
        "origin": _origin(row["tool"]) if row["kind"] == "tool_call" else None,
        "tokens_in": row["tokens_in"] or 0, "tokens_out": row["tokens_out"] or 0,
        "cache_read": row["cache_read"] or 0, "cache_write": row["cache_write"] or 0,
        "latency_ms": row["latency_ms"] or 0, "status": row["status"], "verdict": verdict, "purpose": row["purpose"],
        "rule": rule, "host": seen.get("host"),
        "plain": (plain_rule(rule, tool=row["tool"], ns=None) or None) if rule and verdict != "allowed" else None,
        "cost": row["cost"] if row["kind"] == "model_call" else None,
        # WHICH ZERO A FREE CALL'S COST IS (`core/cost/pricestate.py`): it stayed on this machine (true), left for an endpoint declared free of charge
        # (false: not priced), or nobody recorded where it ran (null). Never the provider's name.
        "on_machine": None if row["kind"] != "model_call" or row["on_machine"] is None else bool(row["on_machine"]),
        "reason": seen.get("reason"), "sentinel_at": seen.get("sentinel_at"), "sentinel_us": seen.get("sentinel_us"),
        "ticket": seen.get("ticket"), "outcome": seen.get("outcome"), "not_run": seen.get("not_run"),
    }


def _tree(conn: sqlite3.Connection, trace: str) -> tuple[list[str], bool]:
    """The run `trace` names and every run under it through `runs.parent_trace_id` (its readers and sub-agents, and theirs), the run itself first, cut at `TREE_CAP`:
    the second answer says the tree was longer. A loop in the rows ends."""
    rows = conn.execute("WITH RECURSIVE tree(t) AS (SELECT ? UNION SELECT r.trace_id FROM runs r JOIN tree ON r.parent_trace_id = tree.t) SELECT t FROM tree LIMIT ?",
                        (trace, TREE_CAP + 1)).fetchall()
    return [row[0] for row in rows[:TREE_CAP]], len(rows) > TREE_CAP


def _spans(conn: sqlite3.Connection, *, now: int, top: int, since: int | None, traces: Sequence[str] | None,
           where: str = _CALLS, columns: str = _SPAN) -> list[sqlite3.Row]:
    """The newest `SPAN_CAP` rows matching `where`, oldest first: of the last hour after `since`, or, for a replay, of the runs in `traces` whatever their age (a replay
    longer than the cap keeps its newest). `top` is the cursor read just before: a row written after it is the next read's."""
    if traces is not None:
        rows = conn.execute(f"SELECT {columns} FROM events WHERE trace_id IN ({', '.join('?' * len(traces))}) AND id <= ? AND {where} ORDER BY id DESC LIMIT ?",
                            (*traces, top, SPAN_CAP)).fetchall()
    else:
        rows = conn.execute(f"SELECT {columns} FROM events WHERE ts >= ? AND id > ? AND id <= ? AND {where} ORDER BY id DESC LIMIT ?",
                            (now - WINDOW_MS, since or 0, top, SPAN_CAP)).fetchall()
    return rows[::-1]


def _skip(row: sqlite3.Row) -> dict[str, Any]:
    """A member the chain went past or failed on: `skipped` it was never asked, `failed` it was sent the prompt. The reason is the chain's own words, in the row's JSON."""
    try:
        said = json.loads(row["input_summary"] or "")
    except ValueError:
        said = None
    reason = said.get("reason") if isinstance(said, dict) else None
    return {"id": row["id"], "trace_id": row["trace_id"], "span_id": row["span_id"], "ts": row["ts"], "provider": row["provider"], "model": row["model"],
            "status": row["status"], "reason": reason[:_SKIP_REASON_CUT] if isinstance(reason, str) and reason else None, "latency_ms": row["latency_ms"] or 0}


def _decided(conn: sqlite3.Connection, now: int, traces: Sequence[str] | None) -> list[dict[str, Any]]:
    """The approvals the owner answered, newest first: in the last hour, or, for a replay, those of the runs in `traces`. A card that expired or was withdrawn was
    answered by nobody and is not here. `wait_ms` is from the card filed to the tap."""
    columns = "SELECT id, trace_id, span_id, tool, rule, requested_at, decided_at, decision FROM approvals WHERE decision IN ('approved', 'denied') AND decided_at IS NOT NULL AND "
    if traces is not None:
        rows = conn.execute(f"{columns}trace_id IN ({', '.join('?' * len(traces))}) ORDER BY decided_at DESC LIMIT ?", (*traces, DECIDED_CAP)).fetchall()
    else:
        rows = conn.execute(f"{columns}decided_at >= ? ORDER BY decided_at DESC LIMIT ?", (now - WINDOW_MS, DECIDED_CAP)).fetchall()
    return [{"id": row["id"], "trace_id": row["trace_id"], "span_id": row["span_id"], "tool": row["tool"], "origin": _origin(row["tool"]), "rule": row["rule"],
             "requested_at": row["requested_at"], "decided_at": row["decided_at"], "decision": row["decision"],
             "wait_ms": max(0, row["decided_at"] - row["requested_at"]) if row["requested_at"] is not None else None} for row in rows]


def _title(row: sqlite3.Row, conversation: str | None = None) -> str:
    text = " ".join(str(conversation or row["title"] or row["raw_prompt"] or row["task"] or "").split())
    return text if len(text) <= TITLE_CUT else f"{text[:TITLE_CUT - 1]}…"


def _state(status: str) -> str:
    """The word a run's status reads as: going is `running` (a run waiting to start included), parked on the owner is `waiting`, the rest as `run_state` says."""
    return "running" if status in UNSETTLED else run_state(status)


def _runs(conn: sqlite3.Connection, *, now: int, traces: Sequence[str] | None, named: set[str]) -> list[dict[str, Any]]:
    """Runs begun in the window, every run still going, and those a span names, newest first; for a replay, the runs of `traces`."""
    if traces is not None:
        rows = conn.execute(f"SELECT {_RUN} FROM runs WHERE trace_id IN ({', '.join('?' * len(traces))})", tuple(traces)).fetchall()
    else:
        # THE CAP IS ON THE RUNS THAT ARE ONLY RECENT OR GOING. A run parked on the owner is never cut: a busy hour must not lose "1 run waiting on you".
        rows = conn.execute(f"SELECT {_RUN} FROM runs WHERE started_ts >= ? OR status IN ({_in(*UNSETTLED)}) ORDER BY started_ts DESC LIMIT ?",
                            (now - WINDOW_MS, RUN_CAP)).fetchall()
        rows += conn.execute(f"SELECT {_RUN} FROM runs WHERE status IN ({_in(*PARKED)})").fetchall()
        rows += conn.execute(f"SELECT {_RUN} FROM runs WHERE trace_id IN ({', '.join('?' * len(named))})",
                             sorted(named)).fetchall() if named else []
    named = _conversation_titles(conn, {row["conversation_id"] for row in rows if row["conversation_id"] and not row["parent_trace_id"]})
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        status = row["status"] or ""
        # A CHAT'S RUN IS NAMED AS THE CHAT IS (the rail's and Today's word for it), not by the question that started its first turn: a renamed conversation was two things on two
        # pages. A reader or sub-agent keeps its own words, since it is not the conversation.
        title = named.get(row["conversation_id"]) if not row["parent_trace_id"] else None
        out.setdefault(row["trace_id"], {
            "trace_id": row["trace_id"], "title": _title(row, title), "status": status, "model": row["model"], "source": row["source"],
            "state": _state(status), "live": status in (*UNSETTLED, *PARKED),
            "started_ts": row["started_ts"], "ended_ts": row["ended_ts"], "depth": row["depth"] or 0,
            "parent_trace_id": row["parent_trace_id"], "parent_span_id": row["parent_span_id"],
            # A RUN HELD ON ITS PLAN has no card: the shell's one number counts it as a plan (`core.views.reads.waiting`), so the page does not say it a second time as "a run waiting".
            **({"waits_on": "plan"} if status == HELD_PLAN else {})})
    return sorted(out.values(), key=lambda run: -run["started_ts"])


def _conversation_titles(conn: sqlite3.Connection, ids: set[str]) -> dict[str, str]:
    """The title of each conversation in `ids` that has one."""
    if not ids:
        return {}
    marks = ", ".join("?" * len(ids))
    return {row["id"]: row["title"] for row in conn.execute(f"SELECT id, title FROM sessions WHERE id IN ({marks}) AND title != ''", sorted(ids))}


def _silent(conn: sqlite3.Connection, since: int) -> list[sqlite3.Row]:
    """The tool calls since `since` whose row says nothing (`allowed` NULL, as an unpoliced lane writes it), newest first, read once for the whole answer: the day's facts, today's counts and the walls'
    marks all judge these by the gateway's own line, so each takes them from here and not from a read of its own."""
    return conn.execute(f"SELECT {_SPAN} FROM events WHERE ts >= ? AND kind = 'tool_call' AND allowed IS NULL AND COALESCE(status, '') != '{LOADED}' ORDER BY id DESC", (since,)).fetchall()


def _unsaid(silent: Sequence[sqlite3.Row], since: int) -> list[sqlite3.Row]:
    """Of `silent`, the calls since `since` that are not held or refused by their own status: the ones a count must ask the gateway about."""
    return [call for call in silent if call["ts"] >= since and (call["status"] or "") not in (*_HELD, *_REFUSED)]


def _facts(conn: sqlite3.Connection, now: int, hosts: int, silent: Sequence[sqlite3.Row], marks: Mapping[tuple[str, str, str], Mapping[str, Any]]) -> dict[str, Any]:
    """The last day. A tool call counts once, however many rows it left: a call held and then answered is its answer's row alone, and `approved` says how many of
    `allowed` were first held. So `allowed`, `held` and `denied` add up to `tool_calls`. A call whose row says nothing (`allowed` NULL: `silent`) is counted as `_verdict` reads it over `marks`."""
    held, refused = _in(*_HELD), _in(*_REFUSED)
    row = conn.execute(
        "SELECT COALESCE(SUM(kind = 'model_call'), 0) AS model_calls, COALESCE(SUM(kind = 'tool_call'), 0) AS tool_calls, "
        f"COALESCE(SUM(kind = 'tool_call' AND status IN ({held})), 0) AS held, "
        f"COALESCE(SUM(kind = 'tool_call' AND status NOT IN ({held}) AND (status IN ({refused}) OR allowed = 0)), 0) AS denied, "
        "COALESCE(SUM(tokens_in), 0) AS tokens_in, COALESCE(SUM(tokens_out), 0) AS tokens_out, "
        "COALESCE(SUM(cache_read), 0) AS cache_read, COALESCE(SUM(cache_write), 0) AS cache_write "
        f"FROM events WHERE ts >= ? AND {_CALLS}", (now - DAY_MS,)).fetchone()
    runs = conn.execute("SELECT COUNT(*) FROM runs WHERE started_ts >= ? AND parent_trace_id IS NULL", (now - DAY_MS,)).fetchone()[0]
    last_run = conn.execute("SELECT MAX(started_ts) FROM runs WHERE parent_trace_id IS NULL").fetchone()[0]
    calls, waiting, denied = row["tool_calls"], row["held"], row["denied"]
    paired = approved = 0
    if waiting:
        # One read of every row of the spans held in the day, oldest first: a hold is answered by the FIRST row after it, and each allowed answer is one approval,
        # so a call held, approved, held again and approved again is two.
        rows = conn.execute(f"SELECT trace_id, span_id, ts, allowed, status FROM events WHERE kind = 'tool_call' AND COALESCE(status, '') != '{LOADED}' AND (trace_id, span_id) IN "
                            f"(SELECT trace_id, span_id FROM events WHERE ts >= ? AND kind = 'tool_call' AND status IN ({held})) ORDER BY id", (now - DAY_MS,)).fetchall()
        by_span: dict[tuple[str, str], list[sqlite3.Row]] = {}
        for call in rows:
            by_span.setdefault((call["trace_id"], call["span_id"]), []).append(call)
        for history in by_span.values():
            for ask, after in zip(history, history[1:]):
                if ask["status"] in _HELD and ask["ts"] >= now - DAY_MS:
                    paired += 1
                    if verdict_of("tool_call", after["allowed"], after["status"]) == "allowed":
                        approved += 1
    calls, waiting = calls - paired, waiting - paired
    said = _unsaid(silent, now - DAY_MS)
    verdicts = [_verdict(call, marks) for call in said]
    waiting, denied = waiting + verdicts.count("held"), denied + verdicts.count("denied")
    total_in = row["tokens_in"] + row["cache_read"] + row["cache_write"]
    return {"runs": runs, "model_calls": row["model_calls"], "tool_calls": calls, "allowed": calls - waiting - denied, "held": waiting, "approved": approved,
            "denied": denied, "tokens_in": row["tokens_in"], "tokens_out": row["tokens_out"], "cache_read": row["cache_read"], "cache_write": row["cache_write"],
            "cache_pct": round(100 * row["cache_read"] / total_in) if total_in else None, "hosts": hosts, "last_run_ts": last_run}


def _today(conn: sqlite3.Connection, now: int, silent: Sequence[sqlite3.Row], marks: Mapping[tuple[str, str, str], Mapping[str, Any]]) -> dict[str, int]:
    """The same counts a "Today" line says, from local midnight and not the rolling day `_facts` reads (its `runs` and `denied` are of the last 24 hours, and `denied` holds the calls the critic sent back):
    the runs a person or the clock started, the tool calls the sentinel or the owner refused, and the ones the critic sent back to the model, which were never refused and never ran. A call counts as
    `_facts` counts it (an answered hold is its answer's row; one nobody policed is as the gateway's own line says)."""
    since, held = start_of_today_ms(now), _in(*_HELD)
    row = conn.execute(
        "SELECT COALESCE(SUM(kind = 'tool_call' AND COALESCE(status, '') = 'challenged'), 0) AS sent_back, "
        f"COALESCE(SUM(kind = 'tool_call' AND COALESCE(status, '') NOT IN ({held}, 'challenged') AND (status = 'denied' OR allowed = 0)), 0) AS refused "
        f"FROM events WHERE ts >= ? AND {_CALLS}", (since,)).fetchone()
    refused = row["refused"] + [_verdict(call, marks) for call in _unsaid(silent, since)].count("denied")
    runs = conn.execute("SELECT COUNT(*) FROM runs WHERE started_ts >= ? AND parent_trace_id IS NULL", (since,)).fetchone()[0]
    return {"runs": runs, "refused": refused, "sent_back": row["sent_back"]}


def _day_runs(conn: sqlite3.Connection, since: int) -> list[dict[str, Any]]:
    """The top-level runs begun since `since` (local midnight), newest first and cut at `RUN_CAP`: the rows behind "earlier · n runs", which `_today` only counts. A run a person or the clock
    started, never a reader or sub-agent, so the list and the count are of the same runs."""
    rows = conn.execute(f"SELECT {_RUN} FROM runs WHERE started_ts >= ? AND parent_trace_id IS NULL ORDER BY started_ts DESC LIMIT ?", (since, RUN_CAP)).fetchall()
    return [{"trace_id": row["trace_id"], "title": _title(row), "state": _state(row["status"] or ""), "started_ts": row["started_ts"], "ended_ts": row["ended_ts"]} for row in rows]


def _hosts(lines: Sequence[Mapping[str, Any]], named: set[str]) -> tuple[list[dict[str, Any]], int]:
    """The hosts the gateway let a call go to in the day, busiest first and cut at `HOST_CAP` but for those a span names, and how many there are.

    A call is counted once however many of its lines name its host (its allow and its outcome), and a call the gateway did not perform (`not_run`: the broker refused the
    dial) is not counted: an allow is a decision, never a connection, so these are the hosts it let a call reach for, not proof that one arrived."""
    unperformed = {(line.get("trace_id"), line.get("span_id") or line.get("tool_use_id")) for line in lines if line.get("decision") == "not_run"}
    reached: dict[str, dict[str, Any]] = {}
    for i, line in enumerate(lines):
        host = str(line.get("host") or "").strip()
        if not host or _DECISIONS.get(str(line.get("decision"))) != "allow":
            continue
        span = line.get("span_id") or line.get("tool_use_id")
        if (line.get("trace_id"), span) in unperformed:
            continue
        row = reached.setdefault(host, {"host": host, "calls": set(), "last_ms": 0, "via": []})
        row["calls"].add((line.get("trace_id"), span) if span else (None, i))
        at = line.get("ts_ms")
        row["last_ms"] = max(row["last_ms"], at) if isinstance(at, int) and not isinstance(at, bool) else row["last_ms"]
        via = _origin(str(line.get("tool") or ""))
        if via not in row["via"]:
            row["via"].append(via)
    counted = [{**row, "calls": len(row["calls"])} for row in reached.values()]
    ranked = sorted(counted, key=lambda row: (-row["calls"], row["host"]))
    keep = [row for i, row in enumerate(ranked) if i < HOST_CAP or row["host"] in named]
    return keep, len(ranked)


def _providers(conn: sqlite3.Connection, now: int, chain: Sequence[str]) -> list[dict[str, Any]]:
    """The chat chain's providers in order, then any other that answered in the day."""
    calls = dict(conn.execute("SELECT provider, COUNT(*) FROM events WHERE ts >= ? AND provider IS NOT NULL AND kind = 'model_call' "
                              f"AND status NOT IN ({_in(*_MARKS)}) GROUP BY provider", (now - DAY_MS,)))
    slugs = [*dict.fromkeys(chain), *sorted(set(calls) - set(chain))]
    return [{"slug": slug, "name": refusal_mod.provider_word(slug), "in_chain": slug in chain, "calls": calls.get(slug, 0)} for slug in slugs]


def _plugins(conn: sqlite3.Connection, now: int, installed: Sequence[Mapping[str, Any]], rooms: Sequence[Mapping[str, Any]] | None) -> list[dict[str, Any]]:
    """Each installed plugin, then any other a call named in the day (one since removed). A plugin is `live` when the broker lists a room for it. `secrets` are the
    NAMES of what the room holds (a live room's own list, else its accepted spec's) and `lan` the hosts of the owner's network it is pinned to: never a value."""
    named = {plugin_of(tool or "") for (tool,) in conn.execute("SELECT DISTINCT tool FROM events WHERE ts >= ? AND tool LIKE 'mcp\\_\\_%' ESCAPE '\\'", (now - DAY_MS,))}
    held = {row["name"]: row for row in installed}
    open_rooms = {str(room.get("plugin")): room for room in rooms or ()}
    out = []
    for name in [*held, *sorted(named - set(held) - {None})]:
        room, row = open_rooms.get(name), held.get(name)
        hosts = room.get("hosts") if room else row["hosts"] if row else []
        secrets = room["secrets"] if room and isinstance(room.get("secrets"), list) else row.get("secrets") if row else []
        out.append({"name": name, "title": row["title"] if row else name, "installed": row is not None, "live": room is not None,
                    "busy": bool(room and room.get("busy")), "up_s": max(0, int(now / 1000 - room["started"])) if room and isinstance(room.get("started"), (int, float)) else None,
                    "hosts": [str(h) for h in hosts or ()], "secrets": [str(n) for n in secrets or ()], "lan": list(row.get("lan") or ()) if row else [],
                    "trace": (room or {}).get("trace") or None})
    return out


def _spent(conn: sqlite3.Connection, now: int) -> float | None:
    """Today's cost from the ledger, `None` when it cannot be read: the rest of the page does not fail with it."""
    try:
        return round(spent_today(conn, now), 6)
    except sqlite3.Error:
        return None


_FLYING = ("trace_id", "last", "model", "tool", "plugin", "tool_span", "tool_ts")


def _sentinel_rows(conn: sqlite3.Connection, since: int, silent: Sequence[sqlite3.Row], marks: Mapping[tuple[str, str, str], Mapping[str, Any]]) -> list[sqlite3.Row]:
    """The tool calls the sentinel settled since `since`, for the walls' marks when nothing is live: the newest `WALL_MARKS_DAY`, and the newest refusal there is whatever its age, oldest first. A call
    still held is no mark (its answer is the row that follows). A refusal is one the row says (`denied`, `challenged`, `allowed` 0) or, for a row that says nothing (`silent`), the gateway's own deny line
    in `marks`."""
    where = f"FROM events WHERE ts >= ? AND kind = 'tool_call' AND {_CALLS} AND COALESCE(status, '') NOT IN ({_in(*_HELD)})"
    rows = {row["id"]: row for row in conn.execute(f"SELECT {_SPAN} {where} ORDER BY id DESC LIMIT ?", (since, WALL_MARKS_DAY))}
    rows |= {row["id"]: row for row in conn.execute(f"SELECT {_SPAN} {where} AND (status IN ({_in(*_REFUSED)}) OR allowed = 0) ORDER BY id DESC LIMIT 1", (since,))}
    denied = next((call for call in silent if call["ts"] >= since and (call["status"] or "") not in _HELD and _verdict(call, marks) == "denied"), None)
    if denied is not None:
        rows.setdefault(denied["id"], denied)
    return sorted(rows.values(), key=lambda row: row["id"])


def _walled(span: dict[str, Any], walls: Walls) -> dict[str, Any]:
    """`span` with what crossed the walls for it: `crossed` for a plugin's tool call, `key` for a model call (`overview_walls`)."""
    return {**span, "crossed": walls.crossed(span), "key": walls.key(span)}


def _needs(cards: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    keys = ("id", "trace_id", "span_id", "tool", "plugin", "rule", "kind", "sentence", "plain", "requested_at", "run_title", "parent_trace_id")
    return [{key: card.get(key) for key in keys} for card in cards]


def live(conn: sqlite3.Connection, *, now: int, since: int | None = None, trace: str | None = None,
         audit: Sequence[Mapping[str, Any]] = (), audit_partial: bool = False, cards: Sequence[Mapping[str, Any]] = (), flying: Sequence[Mapping[str, Any]] = (),
         rooms: Sequence[Mapping[str, Any]] | None = (), installed: Sequence[Mapping[str, Any]] = (), chain: Sequence[str] = (),
         hint_ceiling: float | None = None, egress: Mapping[str, Any] | None = None, forwards: Mapping[str, Any] | None = None,
         next_job: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The page's whole state. `audit` is the gateway's lines of the day, `cards` the pending approvals, `flying` the bus's live topics,
    `rooms` the broker's list (`None`: it could not be asked), `installed` the plugins as `{name, title, hosts, secrets, lan}`, `chain` the chat chain's
    provider slugs and `hint_ceiling` the console's own daily cap in USD, which it checks before each metered call (`0.0` where nothing may be spent: `core.settings.budget.hint`; `None`: not readable; hostd enforces a separate cap from its environment that this does not read). `audit_partial` says the gateway's lines were cut at the reader's cap, so the hosts and the
    hour's verdicts are of the newest. `since` is the id the page already holds; `trace` asks for that run's newest spans alone, and its readers' and sub-agents' (the
    two are not asked together: the route refuses it). `egress` and `forwards` are the rooms broker's and hostd's windows from local midnight (`None`: not answered) and `next_job` the
    clock's next run as `{title, at}` (`None`: nothing will fire)."""
    top = conn.execute("SELECT COALESCE(MAX(id), 0) FROM events").fetchone()[0]
    traces, tree_partial = (None, False) if trace is None else _tree(conn, trace)
    rows = _spans(conn, now=now, top=top, since=since, traces=traces)
    midnight = start_of_today_ms(now)
    walls = Walls(egress, forwards, since=midnight)
    silent = _silent(conn, min(midnight, now - DAY_MS))
    wanted = {(row["trace_id"] or "", row["span_id"] or "") for row in (*rows, *silent)}
    marks = _audited(audit, wanted)
    marked = _sentinel_rows(conn, midnight, silent, marks)
    marks |= _audited(audit, {(row["trace_id"] or "", row["span_id"] or "") for row in marked} - wanted)
    spans = [_walled(_span(row, marks), walls) for row in rows]
    runs = _runs(conn, now=now, traces=traces, named={span["trace_id"] for span in spans if span["trace_id"]})
    running = {run["trace_id"] for run in runs if run["live"]}
    hosts, reached = _hosts(audit, {span["host"] for span in spans if span["host"]})
    arrived, arrived_partial = walls.reached(audit, audit_partial=audit_partial)
    return {
        "now": now, "cursor": top, "since": since, "trace": trace, "window_ms": WINDOW_MS, "span_cap": SPAN_CAP, "audit_partial": audit_partial, "tree_partial": tree_partial,
        "runs": runs, "spans": spans, "needs": _needs(cards), "facts": {**_facts(conn, now, reached, silent, marks), "today": _today(conn, now, silent, marks), "today_runs": _day_runs(conn, midnight), "reached": arrived, "reached_partial": arrived_partial},
        "skips": [_skip(row) for row in _spans(conn, now=now, top=top, since=since, traces=traces, where=_SKIPS, columns=_SKIP)],
        "decided": _decided(conn, now, traces),
        "spend": {"spent": _spent(conn, now), "hint_ceiling": hint_ceiling, "since": midnight},
        "providers": _providers(conn, now, chain), "plugins": _plugins(conn, now, installed, rooms), "hosts": hosts,
        "flying": [{key: row.get(key) for key in _FLYING} for row in flying if row.get("trace_id") in running], "rooms_read": rooms is not None,
        "egress_read": walls.egress_read, "forwards_read": walls.forwards_read, "unwitnessed": walls.unwitnessed(), "between_calls": walls.between_calls(),
        "wall_marks": {"sentinel": [_walled(_span(row, marks), walls) for row in latest(marked, refused=lambda row: _verdict(row, marks) == "denied", at=lambda row: row["id"])],
                       "smokescreen": walls.smokescreen_marks()},
        "next_job": {"title": next_job["title"], "at": next_job["at"]} if next_job else None,
    }

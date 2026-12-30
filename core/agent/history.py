"""What this assistant did on recent days, from its own record, for "what did you do yesterday?".

`describe()` (`history_read`) counts the chat runs, tool calls by tool and outcome, and cards decided. A
read: two dates within `MAX_DAYS`, nothing written.

Its answer is the product's own words by construction, so it is not an outside source: every value is a
count, date, time, zone, a word from this module, or a built-in tool name (`_KNOWN`). Other tool names are
counted, never echoed; no title, prompt, answer, argument or task name is read. Adding one makes this an
outside read on both lists.

The sealed-space wall holds: walled chats and their tasks are left out, and when the wall cannot be read
no space's chat is read. A run counts only when positively placed (`_readable`); tasks and overhead are not read.
"""

from __future__ import annotations

import sqlite3
from collections import Counter
from datetime import date, datetime, time, timedelta

from core.memory import door as door_mod
from core.runs.states import run_state
from core.settings import tz as tz_mod
from core.tools import catalog as catalog_mod
from core.tools import registry as registry_mod

__all__ = ["MAX_DAYS", "MAX_CHARS", "MAX_DEPTH", "OLDER", "describe"]

#: How far back a call may read, in days; a range past it is cut and the answer says what was left out (`OLDER`).
MAX_DAYS = 7
#: Where the answer sends the model for a day this read cannot reach: the day notes, which `memory_search` reads by date.
OLDER = "For older days, try memory_search with since and until."
#: The most characters the answer carries; past it the lines stop and say they were cut.
MAX_CHARS = 4000

_ENDED = {"ok": "ran", "failed": "failed", "refused": "refused", "waiting": "waited for you", "cancelled": "stopped", "running": "still going", "unknown": "unrecorded"}
#: A call's recorded status, in words. `allowed = 0` with no status here is a refusal; any other status is a failure.
_CALL = {"ok": "ran", "needs_approval": "asked you", "parked": "waited for you", "loaded": "loaded", "skipped": "not run", "not_run": "not run", "denied": "refused"}
_DECIDED = {"approved": "allowed", "denied": "declined", "expired": "expired", "withdrawn": "withdrawn"}


def _known() -> frozenset[str]:
    """The built-in tools' names, the only tool names this read may say. Read at call time: the toolbox registers them on import."""
    return frozenset(name for name in registry_mod.names() | frozenset(catalog_mod.WORDS) if not name.startswith("mcp__"))


def _said(tool: object, known: frozenset[str]) -> str:
    name = str(tool or "")
    return name if name in known else "a connector's tool" if name.startswith("mcp__") else "a name that is no tool"


def _call_outcome(status: str | None, allowed: int | None) -> str:
    if status in _CALL:
        return _CALL[status]
    return "refused" if allowed == 0 else "failed"


def _counted(counter: Counter) -> str:
    return ", ".join(f"{n} {word}" for word, n in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0])))


def _day(text: object, today: date) -> date | None:
    word = str(text or "").strip().lower()
    if word in ("", "today"):
        return today
    if word == "yesterday":
        return today - timedelta(days=1)
    try:
        return date.fromisoformat(word)
    except ValueError:
        return None


def _span(first: date, last: date, verbs: tuple[str, str] = ("is", "are")) -> str:
    """`first` to `last` as the subject of a sentence, with its verb: "2030-01-10 is", "2030-01-01 to 2030-01-10 are"."""
    return f"{first.isoformat()} {verbs[0]}" if first == last else f"{first.isoformat()} to {last.isoformat()} {verbs[1]}"


def _walled(conn: sqlite3.Connection, trace_id: str) -> set[str]:
    """The conversations this turn may not count: sealed spaces' chats, all spaced chats if unknown, all chats if the record fails."""
    try:
        if not trace_id:
            raise sqlite3.DatabaseError("the turn is not known")
        spaces, areas = door_mod.sealed_chats(conn, trace_id)
        marks, area_marks = ",".join("?" * len(spaces)), ",".join("?" * len(areas))
        shut = {r[0] for r in conn.execute(f"SELECT id FROM sessions WHERE space IN ({marks})", spaces)} if spaces else set()
        if areas:
            shut |= {r[0] for r in conn.execute(f"SELECT session_id FROM removed_space_chats WHERE area IN ({area_marks})", areas)}
        # The console's own record seals too, whatever the rows say now.
        return shut | (door_mod.sealed_chat_ids(spaces, areas) if spaces or areas else frozenset())
    except sqlite3.Error:
        try:
            filed = door_mod.filed_chats()
        except sqlite3.Error:
            # The record does not read: a sealed chat the agent moved to no space is in no row and no record, so no chat is counted.
            return {r[0] for r in conn.execute("SELECT id FROM sessions")}
        return ({r[0] for r in conn.execute("SELECT id FROM sessions WHERE space IS NOT NULL AND space != ''")}
                | {r[0] for r in conn.execute("SELECT session_id FROM removed_space_chats")} | filed)


#: The most parents a background task is walked up; a chain past it, or a cycle, is not counted.
MAX_DEPTH = 64


def _rows(conn: sqlite3.Connection, table: str, column: str, keys: set[str], select: str) -> list[sqlite3.Row]:
    found, batch = [], sorted(keys)
    for at in range(0, len(batch), 500):
        part = batch[at:at + 500]
        found += conn.execute(f"SELECT {select} FROM {table} WHERE {column} IN ({','.join('?' * len(part))})", part).fetchall()
    return found


def _readable(conn: sqlite3.Connection, traces: set[str], walled: set[str]) -> set[str]:
    """Which of `traces` this read counts: only runs positively readable by the caller.

    A run counts when it exists, is no overhead or task run, and belongs to a visible chat, or is a task
    whose parent counts (to `MAX_DEPTH`). Tasks are not read: a task's name can be remade, so its history
    cannot be tied to its maker. A card counts only with its run."""
    runs: dict[str, sqlite3.Row] = {}
    ask = set(traces)
    for _ in range(MAX_DEPTH + 1):
        if not ask:
            break
        found = _rows(conn, "runs", "trace_id", ask, "trace_id, parent_trace_id, conversation_id, source, job")
        runs.update({r["trace_id"]: r for r in found})
        ask = {r["parent_trace_id"] for r in found if r["parent_trace_id"] and r["parent_trace_id"] not in runs}
    chats = {r["id"]: bool(r["overhead"]) for r in _rows(conn, "sessions", "id", {r["conversation_id"] for r in runs.values() if r["conversation_id"]}, "id, overhead")}

    def counted(trace: str) -> bool:
        visited: set[str] = set()
        node = trace
        for _ in range(MAX_DEPTH + 1):
            row = runs.get(node)
            if row is None or node in visited or row["source"] == "overhead" or row["job"]:
                return False
            visited.add(node)
            if row["conversation_id"]:
                return chats.get(row["conversation_id"]) is False and row["conversation_id"] not in walled
            if not row["parent_trace_id"]:
                return False
            node = row["parent_trace_id"]
        return False

    return {trace for trace in traces if counted(trace)}


def _one_day(conn: sqlite3.Connection, day: date, zone, walled: set[str], known: frozenset[str]) -> list[str]:
    start = int(datetime.combine(day, time.min, zone).timestamp() * 1000)
    end = int(datetime.combine(day + timedelta(days=1), time.min, zone).timestamp() * 1000)
    runs = conn.execute("SELECT trace_id, status, job, parent_trace_id, conversation_id FROM runs WHERE started_ts >= ? AND started_ts < ?", (start, end)).fetchall()
    calls = conn.execute("SELECT trace_id, tool, status, allowed FROM events WHERE kind = 'tool_call' AND ts >= ? AND ts < ?", (start, end)).fetchall()
    cards = conn.execute("SELECT trace_id, tool, rule, decision, decided_at FROM approvals WHERE decided_at >= ? AND decided_at < ? ORDER BY decided_at", (start, end)).fetchall()
    readable = _readable(conn, {str(r["trace_id"] or "") for r in (*runs, *calls, *cards)}, walled)
    runs, calls, cards = ([r for r in rows if r["trace_id"] in readable] for rows in (runs, calls, cards))
    lines = [f"{day.isoformat()} ({day.strftime('%A')}):"]
    if not runs and not calls and not cards:
        return [*lines, "  nothing recorded"]
    chats = [r for r in runs if not r["job"] and not r["parent_trace_id"]]
    for label, rows in (("chat turns", chats), ("background tasks", [r for r in runs if r["parent_trace_id"]])):
        if rows:
            lines.append(f"  {label}: {len(rows)} ({_counted(Counter(_ENDED.get(run_state(r['status']), 'unrecorded') for r in rows))})")
    if chats:
        lines.append(f"  chats: {len({r['conversation_id'] for r in chats if r['conversation_id']})}")
    if calls:
        by_tool: dict[str, Counter] = {}
        for c in calls:
            by_tool.setdefault(_said(c["tool"], known), Counter())[_call_outcome(c["status"], c["allowed"])] += 1
        said = [f"{tool} {sum(n.values())} ({_counted(n)})" for tool, n in sorted(by_tool.items(), key=lambda kv: -sum(kv[1].values()))]
        lines.append(f"  tool calls: {len(calls)}: " + "; ".join(said))
    if cards:
        clock = lambda ms: datetime.fromtimestamp(ms / 1000, zone).strftime("%H:%M")  # noqa: E731
        lines.append(f"  cards you decided: {len(cards)}: " + "; ".join(
            f"{c['tool'] if c['tool'] in known else 'a card'} {_DECIDED.get(str(c['decision']), 'decided')} at {clock(c['decided_at'])}" for c in cards))
    return lines


def describe(conn: sqlite3.Connection, arguments: dict, trace_id: str = "") -> str:
    """The record of `since` to `until` (inclusive owner days) as labelled facts, for turn `trace_id`.

    Ranges are cut to `MAX_DAYS`, saying what was left out. A missing end is open (`since` alone runs to
    today); reversed ends are read between them, said so."""
    zone = tz_mod.owner_zone()
    today = datetime.now(zone).date()
    oldest = today - timedelta(days=MAX_DAYS - 1)
    given = {end: str(arguments.get(end) or "").strip() for end in ("since", "until")}
    since, until = (_day(given[end], today) if given[end] else None for end in ("since", "until"))
    if (given["since"] and since is None) or (given["until"] and until is None):
        return "Dates are YYYY-MM-DD, today or yesterday. Nothing was read."
    if since is None:
        since = today if until is None else min(until, oldest)
    if until is None:
        until = max(since, today)
    if min(since, until) > today:
        return f"That day has not come yet: today is {today.isoformat()}. Nothing was read."
    swapped = since > until
    since, until = min(since, until), max(since, until)
    if until < oldest:
        return f"Nothing was read: {_span(since, until)} past the {MAX_DAYS}-day limit of this tool, which reads from {oldest.isoformat()}. {OLDER}"
    left_out = [f"{_span(since, oldest - timedelta(days=1))} past the {MAX_DAYS}-day limit of this tool. {OLDER}"] if since < oldest else []
    if until > today:
        left_out.append(f"{_span(today + timedelta(days=1), until, ('has', 'have'))} not come yet.")
    since, until = max(since, oldest), min(until, today)
    walled, known = _walled(conn, trace_id), _known()
    lines = [f"What this assistant did, {since.isoformat()} to {until.isoformat()}, in {getattr(zone, 'key', 'UTC')}. Counts from its own record; no words of any chat."]
    if swapped:
        lines.append("Note: since was after until, so the days between them were read.")
    lines += [f"Left out: {why}" for why in left_out]
    for offset in range((until - since).days + 1):
        lines.extend(_one_day(conn, since + timedelta(days=offset), zone, walled, known))
    text = "\n".join(lines)
    return text if len(text) <= MAX_CHARS else text[:MAX_CHARS].rsplit("\n", 1)[0] + "\n(cut here: ask for fewer days)"

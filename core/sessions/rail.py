"""What the Chats pane needs beyond a conversation's row: its last line, pinning, its space, its forks, the
background tasks it started and the nights of the standing tasks it made.

Nothing here writes a message into a conversation, so `updated_ms` stays where it was.
"""

from __future__ import annotations

import re
import sqlite3

from datetime import datetime
from zoneinfo import ZoneInfoNotFoundError

from core import outcome as outcome_mod
from core.runs import cancel as cancel_mod
from core.runs import inflight as inflight_mod
from core.runs import markup
from core.runs import spacepin
from core.jobs.scheduler import authored as authored_mod
from core.sessions import clean as clean_mod
from core.sessions import filings as filings_mod
from core.sessions import images as images_mod
from core.sessions import moderecord as moderecord_mod
from core.sessions import store as sessions_mod
from core.settings import tz as tz_mod
from core.types import like_literal, new_id, now_ms
from core.util import parkfiles

__all__ = ["SNIPPET_CHARS", "TASKS_PER_ROW", "RUNS_PER_TASK", "MATCH_BEFORE", "MATCH_AFTER", "snippet_of", "snippets_of", "matches_of", "pin", "set_space", "space_of_run", "fork", "children", "tasks_of",
           "task_runs_of", "chat_of", "made_in_words"]

#: Longest line the list shows under a conversation's name.
SNIPPET_CHARS = 140
#: An underscore is markup (`_italic_`, `__bold__`) only at the edge of a word: inside one it is part of a name, and `friday_print_order_reminder` keeps it.
_MARKUP = re.compile(r"[*`#>]+|(?<![A-Za-z0-9])_+|_+(?![A-Za-z0-9])|\[Source \d+\]|\[\d+\]")


def snippet_of(text: str | None) -> str | None:
    """The last line of an answer as plain words: the model's own markup (`core.runs.markup`), markdown marks and citation marks go,
    whitespace is one space, and a line over `SNIPPET_CHARS` is cut with an ellipsis. None for no words at all."""
    lines = [line for line in (markup.for_display(text) or "").splitlines() if _MARKUP.sub("", line).strip()]
    if not lines:
        return None
    words = " ".join(_MARKUP.sub("", lines[-1]).split())
    return words if len(words) <= SNIPPET_CHARS else words[:SNIPPET_CHARS - 1].rstrip() + "…"


def snippets_of(conn: sqlite3.Connection, ids: list[str]) -> dict[str, str]:
    """`{session id: snippet}` for the conversations whose last settled answer has words, in one query for the page. A
    failed or paused answer is not a snippet: the row says nothing rather than quoting an error."""
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    rows = conn.execute(
        "SELECT m.session_id, m.content FROM messages m WHERE m.id IN ("
        f"SELECT MAX(id) FROM messages WHERE session_id IN ({marks}) AND role = 'assistant' "
        "AND kind IS NULL AND (status IS NULL OR status = 'ok') GROUP BY session_id)", ids).fetchall()
    out = {}
    for row in rows:
        words = snippet_of(row["content"])
        if words:
            out[row["session_id"]] = words
    return out


#: How much of a message the words a search found are quoted with: so much before the match and so much after it.
MATCH_BEFORE = 30
MATCH_AFTER = 70


def matches_of(conn: sqlite3.Connection, ids: list[str], query: str) -> dict[str, str]:
    """`{session id: snippet}` for conversations whose newest plain-words message (`user`/`assistant`, no
    kind) holds `query`, case aside: the match as written, cut to a line with an ellipsis (`snippet_of`). One
    found by its title alone has none and shows its last line."""
    needle = query.strip()
    if not ids or not needle:
        return {}
    marks = ",".join("?" * len(ids))
    rows = conn.execute(
        "SELECT m.session_id, m.role, m.content FROM messages m WHERE m.id IN ("
        f"SELECT MAX(id) FROM messages WHERE session_id IN ({marks}) AND role IN ('user', 'assistant') AND kind IS NULL AND content LIKE ? ESCAPE '\\' GROUP BY session_id)",
        [*ids, "%" + like_literal(needle) + "%"]).fetchall()
    out = {}
    for row in rows:
        said = markup.for_display(row["content"]) if row["role"] == "assistant" else row["content"]
        text = " ".join(_MARKUP.sub("", said or "").split())
        at = text.casefold().find(needle.casefold())
        if at < 0:                                   # the match stood in a mark the plain words drop: no quote beats a wrong one
            continue
        start, end = max(0, at - MATCH_BEFORE), min(len(text), at + len(needle) + MATCH_AFTER)
        out[row["session_id"]] = ("…" if start else "") + text[start:end].strip() + ("…" if end < len(text) else "")
    return out


def pin(conn: sqlite3.Connection, session_id: str, pinned: bool) -> bool:
    """Pin a conversation (keeping the time of the first pin) or unpin it. False when there is no such conversation."""
    with conn:
        if pinned:
            changed = conn.execute("UPDATE sessions SET pinned_at = COALESCE(pinned_at, ?) WHERE id = ?",
                                   (now_ms(), session_id))
        else:
            changed = conn.execute("UPDATE sessions SET pinned_at = NULL WHERE id = ?", (session_id,))
    return changed.rowcount > 0


def set_space(conn: sqlite3.Connection, session_id: str, space: str | None) -> bool:
    """File a conversation under an installed space, or under none with None. False when there is no such conversation;
    `LookupError` when the space is not installed. What the conversation may read of memory changes with it: a conversation filed under a space reads that space's own memory area, and one filed under none (or another) reads none of it (`core.memory.app.spacescope`). No file, grant or approval moves."""
    if space is not None and conn.execute("SELECT 1 FROM spaces WHERE name = ?", (space,)).fetchone() is None:
        raise LookupError(space)
    if conn.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone() is None:
        return False
    # The console's record first (`filings`), where the agent cannot write; if it fails, the row does not
    # change.
    filings_mod.file(conn, session_id, space)
    with conn:
        return conn.execute("UPDATE sessions SET space = ? WHERE id = ?", (space, session_id)).rowcount > 0


def space_of_run(conn: sqlite3.Connection, trace_id: str | None) -> str | None:
    """The space the run's conversation is filed under (`set_space`), or None for a run in none, one with no conversation and an empty trace id."""
    if not trace_id:
        return None
    held, space = spacepin.pinned(trace_id)
    if held:
        return space                                                   # a run the console pinned (`core.runs.spacepin`)
    row = conn.execute("SELECT r.conversation_id, s.space FROM runs r LEFT JOIN sessions s ON s.id = r.conversation_id WHERE r.trace_id = ?", (trace_id,)).fetchone()
    if row is None:
        return None
    known, filed = filings_mod.space_of(row[0])                       # the console's word, not the row
    if known:
        return filed
    return str(row[1]) if row[1] else None


def _path_to(conn: sqlite3.Connection, session_id: str, message_id: int) -> list[sqlite3.Row]:
    """The messages from the root to `message_id`, oldest first, walking `parent_id`; empty when it is not in this conversation.
    A parent cycle ends the walk rather than looping."""
    rows, seen = [], set()
    at = conn.execute("SELECT * FROM messages WHERE id = ? AND session_id = ?", (message_id, session_id)).fetchone()
    while at is not None and at["id"] not in seen:
        seen.add(at["id"])
        rows.append(at)
        at = (conn.execute("SELECT * FROM messages WHERE id = ? AND session_id = ?",
                           (at["parent_id"], session_id)).fetchone() if at["parent_id"] else None)
    return rows[::-1]


def fork(conn: sqlite3.Connection, session_id: str, message_id: int, *, new_session_id: str | None = None):
    """A new conversation holding `session_id`'s path up to and including `message_id`, or None if either is
    missing.

    Other branches are not copied. Each message keeps its `trace_id`; the fork keeps the parent's namespace,
    tier, mode, model and Start clean line (`clean.carry`) and takes no grant. The caller has told the
    sentinel the fork starts under the parent's posture and passes that id as `new_session_id`."""
    parent = sessions_mod.get(conn, session_id)
    path = _path_to(conn, session_id, message_id)
    if parent is None or not path:
        return None
    fresh = sessions_mod.create(conn, title=f"Fork of {parent.title}"[:80] if parent.title else "Fork",
                                ns=parent.ns, tier=parent.tier, source=parent.source, mode=parent.mode,
                                session_id=new_session_id or new_id())
    moderecord_mod.record(fresh.id, parent.mode)                 # the parent's recorded mode, so the fork's turns and its Mode control keep it
    moved: dict[int, int] = {}
    with conn:
        conn.execute("UPDATE sessions SET model = ?, forked_from = ?, forked_at_message = ? WHERE id = ?",
                     (parent.model, session_id, message_id, fresh.id))
    # Start clean travels with the fork. The line is filed before the copy (copies take `seq` 0, 1, 2 in path
    # order), so a crash in between leaves a fork with fewer messages, which hides nothing it should not.
    line = clean_mod.floor(conn, session_id)
    hidden = [i for i, row in enumerate(path) if row["seq"] <= line]
    if hidden:
        clean_mod.carry(conn, session_id, fresh.id, hidden[-1])
    for row in path:
        copy = sessions_mod.append(
            conn, fresh.id, row["role"], row["content"], trace_id=row["trace_id"], status=row["status"],
            parent_id=moved.get(row["parent_id"]) if row["parent_id"] else None, kind=row["kind"],
            compaction_boundary_id=moved.get(row["compaction_boundary_id"]) if row["compaction_boundary_id"] else None)
        moved[row["id"]] = copy.id
        if row["role"] == "user":
            images_mod.keep(conn, fresh.id, copy.id, images_mod.of_message(conn, row["id"]))      # a forked question keeps its images
    return sessions_mod.get(conn, fresh.id)


#: The most background tasks a list row carries, and how long an ended one stays; the Watch page holds the
#: rest.
TASKS_PER_ROW = 4
TASKS_LINGER_MS = 24 * 3_600_000

_TASK_COLUMNS = ("r.trace_id, r.title, r.status, r.parent_trace_id, r.started_ts, r.ended_ts, r.model, p.conversation_id AS sid, "
                 "COALESCE((SELECT SUM(e.cost) FROM events e WHERE e.trace_id = r.trace_id), 0.0) AS cost")
#: A task is a run whose parent is a run of the conversation.
_TASK_FROM = "FROM runs r JOIN runs p ON p.trace_id = r.parent_trace_id"


def _task(row: sqlite3.Row) -> dict:
    return {"trace_id": row["trace_id"], "title": row["title"] or "", "status": row["status"],
            "parent_trace_id": row["parent_trace_id"], "waiting": row["status"] in cancel_mod.PARKED,
            "started": row["started_ts"], "ended": row["ended_ts"], "model": row["model"] or None,
            "cost": float(row["cost"] or 0.0)}


def tasks_of(conn: sqlite3.Connection, ids: list[str], *, now: int | None = None) -> dict[str, list[dict]]:
    """`{session id: [task, ...]}` for one list page, in one query: background tasks still going, waiting on
    the owner or ended within a day, newest `TASKS_PER_ROW`, oldest first. None, no key."""
    if not ids:
        return {}
    since = (now if now is not None else now_ms()) - TASKS_LINGER_MS
    marks = ",".join("?" * len(ids))
    rows = conn.execute(
        f"SELECT {_TASK_COLUMNS} {_TASK_FROM} WHERE p.conversation_id IN ({marks}) "
        "AND (r.status IN ('queued', 'running', 'needs_approval', 'needs_spec') OR COALESCE(r.ended_ts, r.started_ts) >= ?) "
        "ORDER BY r.started_ts, r.rowid", [*ids, since]).fetchall()
    out: dict[str, list[dict]] = {}
    for row in rows:
        out.setdefault(row["sid"], []).append(_task(row))
    return {sid: found[-TASKS_PER_ROW:] for sid, found in out.items()}


# ---- the standing tasks a conversation made, and their nights

#: A scheduled task's occurrence is named this (`core.jobs.scheduler.daemon`); a run of a task made in a chat is one of these whose `job` is that task.
TASK_LEG = "task-leg:"
#: How many of a task's runs the Watch page lists (the newest), beside any run that still has a card waiting.
RUNS_PER_TASK = 5


def chat_of(conn: sqlite3.Connection, trace_id: str) -> tuple[str, str]:
    """`(session id, title)` of this turn's conversation, or `("", "")` for none (a task occurrence, a job, a
    read). SECURITY: asked of the turn the gateway named, never of anything the caller said; the result is
    display only."""
    if not trace_id:
        return "", ""
    row = conn.execute("SELECT s.id, s.title FROM runs r JOIN sessions s ON s.id = r.conversation_id WHERE r.trace_id = ?", (trace_id,)).fetchone()
    return (row["id"], row["title"] or "") if row else ("", "")


def made_in_words(title: str, tz: str = "") -> str:
    """The words under a task that say where and when it was made: "Backup retention fix · Nov 4", cut to what the store keeps."""
    try:
        when = datetime.fromtimestamp(now_ms() / 1000, tz_mod.zone_of(tz))
    except (ZoneInfoNotFoundError, ValueError, OSError):
        when = datetime.fromtimestamp(now_ms() / 1000)
    words = f"{(title or 'a chat').strip()} · {when.strftime('%b')} {when.day}"
    longest = authored_mod.ABOUT["made_in"][0]
    return words if len(words) <= longest else words[:longest - 1].rstrip() + "…"


def _made_in(ids: list[str]) -> dict[str, list[str]]:
    """`{session id: [task name, ...]}` for the conversations asked about, from the authored store (the console's file). The id on an entry is a
    display link that was stamped when the task was filed, and what is done with it here is to look for that task's runs under that chat."""
    wanted = set(ids)
    out: dict[str, list[str]] = {}
    for entry in authored_mod.entries():
        sid, name = str(entry.get("made_in_session") or ""), str(entry.get("name") or "")
        if sid in wanted and name and authored_mod.SESSION_ID.match(sid):
            out.setdefault(sid, []).append(name)
    return out


def _run(row: sqlite3.Row, open_parks: dict[str, int], logged: dict[str, int]) -> dict:
    """One occurrence of a task made in a conversation. `parked.open` is how many cards the sentinel's own files hold open for this run; `total` is
    that or what the run's log says it parked, whichever is more (the log is the agent's and can only raise a count of what is past)."""
    waiting = open_parks.get(row["trace_id"], 0)
    return {"trace_id": row["trace_id"], "task": row["job"], "status": row["status"], "started": row["started_ts"], "ended": row["ended_ts"],
            "cost": float(row["cost"] or 0.0), "waiting": waiting > 0 or row["status"] in cancel_mod.PARKED,
            "parked": {"open": waiting, "total": max(waiting, logged.get(row["trace_id"], 0))}}


def task_runs_of(conn: sqlite3.Connection, ids: list[str], *, now: int | None = None, all_of_them: bool = False) -> dict[str, list[dict]]:
    """`{session id: [run, ...]}`: nights of the standing tasks these conversations made, oldest first; none,
    no key. A list row (`all_of_them` false) gets a task's newest run while going, waiting or ended within a
    day, newest `TASKS_PER_ROW`; the Watch page gets each task's newest `RUNS_PER_TASK` and every waiting run.
    Only a `task-leg:…` run whose `job` is a task made here counts."""
    made = _made_in(ids)
    if not made:
        return {}
    names = sorted({name for names in made.values() for name in names})
    marks = ",".join("?" * len(names))
    rows = conn.execute(
        "SELECT r.trace_id, r.job, r.status, r.started_ts, r.ended_ts, "
        "COALESCE((SELECT SUM(e.cost) FROM events e WHERE e.trace_id = r.trace_id), 0.0) AS cost "
        f"FROM runs r WHERE r.job IN ({marks}) AND r.trace_id LIKE ? ORDER BY r.started_ts DESC, r.rowid DESC",
        [*names, TASK_LEG + "%"]).fetchall()
    if not rows:
        return {}
    open_parks: dict[str, int] = {}
    for park in parkfiles.read_all().parks:
        open_parks[park.trace_id] = open_parks.get(park.trace_id, 0) + 1
    traces = [r["trace_id"] for r in rows]
    logged = {r["trace_id"]: int(r["n"]) for r in conn.execute(
        f"SELECT trace_id, COUNT(*) AS n FROM events WHERE kind = 'tool_call' AND {outcome_mod.sql(outcome_mod.Outcome.PARKED)} AND trace_id IN "
        f"({','.join('?' * len(traces))}) GROUP BY trace_id", traces).fetchall()}
    since = (now if now is not None else now_ms()) - TASKS_LINGER_MS
    newest: dict[str, int] = {}
    out: dict[str, list[dict]] = {}
    for row in rows:                                         # newest first, so the first of a task is its newest
        kept = newest.get(row["job"], 0)
        waiting = open_parks.get(row["trace_id"], 0) > 0 or row["status"] in cancel_mod.PARKED
        if all_of_them:
            wanted = waiting or kept < RUNS_PER_TASK
        else:
            live = row["status"] in ("queued", "running", "needs_approval", "needs_spec")
            wanted = (kept == 0 and (live or waiting or (row["ended_ts"] or row["started_ts"] or 0) >= since)) or waiting
        newest[row["job"]] = kept + 1
        if not wanted:
            continue
        for sid, names in made.items():
            if row["job"] in names:
                out.setdefault(sid, []).append(_run(row, open_parks, logged))
    for sid, found in out.items():
        found.sort(key=lambda r: (r["started"] or 0, r["trace_id"]))
        out[sid] = found if all_of_them else found[-TASKS_PER_ROW:]
    return out


def children(conn: sqlite3.Connection, session_id: str) -> dict:
    """What a conversation started, for the Watch page and fork lists: its forks (last line, state) and all
    its background tasks (`runs.parent_trace_id`) with state and cost; a task's title is its own."""
    fork_rows = conn.execute(
        "SELECT id, title, forked_at_message, updated_ms FROM sessions WHERE forked_from = ? ORDER BY created_ms, id",
        (session_id,)).fetchall()
    ids = [r["id"] for r in fork_rows]
    doing = inflight_mod.live_by_session(conn, ids)
    said = snippets_of(conn, ids)
    forks = [{"id": r["id"], "title": r["title"] or "", "forked_at_message": r["forked_at_message"],
              "updated_ms": r["updated_ms"], "snippet": said.get(r["id"]), "live": doing.get(r["id"])}
             for r in fork_rows]
    tasks = [_task(r) for r in conn.execute(
        f"SELECT {_TASK_COLUMNS} {_TASK_FROM} WHERE p.conversation_id = ? "
        "ORDER BY r.started_ts, r.rowid", (session_id,)).fetchall()]
    return {"forks": forks, "tasks": tasks, "task_runs": task_runs_of(conn, [session_id], all_of_them=True).get(session_id, [])}

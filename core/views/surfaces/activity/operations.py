"""Runs, jobs and operations: what is in flight, what finished, and what broke.

`_failed` is the source this panel exists for — see its own docstring — and it is why
`core.views.surfaces.plainspeak` is imported here rather than anywhere else: the READ path is the
only place a stored failure may be translated into a sentence with a subject.
"""

from __future__ import annotations

import contextlib
import json
import sqlite3

from core.agent.loop.reap import STALL_FLOOR_S
from core.runs import notices as notices_mod
from core.views.surfaces import plainspeak as plainspeak
from core.types import now_ms

from .model import Item, Next, FAILED_WINDOW_MS, _line, _title

__all__ = ["unacked_siblings"]

# How many failure ROWS the panel shows, and how far back the grouping looks to build them.
# They are two numbers because grouping needs to see what it is collapsing: with one number
# a conversation that failed twenty times would fill the panel by itself, and with the scan
# set to the row count it would report "and 2 more" while eighteen sat outside the window.
_FAILED_ROWS = 20
_GROUP_SCAN = 200

# A receipt outlives its operation by three days: long enough that a morning Apply is
# still visible at the evening review, short enough the panel does not hoard history.
_DONE_WINDOW_MS = 72 * 3600 * 1000


# The verdicts worth spelling out on a red card, in the words the owner should read rather
# than the enum's. Anything not listed keeps the generic word — a card that invents a
# friendly phrase for a status nobody has thought about is worse than one that says `failed`.
_VERDICT_WORD = {
    "budget_exceeded": "stopped at its budget cap",
    "error": "failed",
    "refused": "refused",
    "cancelled": "cancelled",
}


def _verdict_word(verdict: str) -> str:
    return _VERDICT_WORD.get((verdict or "").strip(), "failed")


def _what_went_wrong(row: sqlite3.Row) -> tuple[str, str, bool, str]:
    """`(sentence, raw, recognised, verdict)` for one failed operation row.

    LIFTED OUT OF `_failed` when the grouping went in, and the seam is real rather than a
    complexity dodge: this answers *what does this row say happened*, and `_failed` answers
    *which rows does the panel show and how do they group*. Two questions, and only this one
    has to know the shape of the stored note.

    `detail` holds the error as JSON when the operation wrapper caught one. Surface the
    actual message — "see the logs" is the sentence this panel exists to delete.

    `output` is the third key and it is not a nicety. `core.agent.loop.runbus` now stamps
    `error`/`detail` on every ending that is not ok, but it did not before, and the rows
    already written are the ones being looked at: three capped chat turns whose explanation
    sat under `output` for eight hours while this panel printed its fallback. Reading
    `output` too heals them where they lie, with no migration and no rewrite of history.
    Keep it even once every writer agrees — it costs one `or` and it is the only thing
    standing between an old row and the sentence this panel exists for.

    WHICH KEY IT CAME FROM DECIDES WHETHER IT MAY BE TRANSLATED, so this is a loop over
    named keys rather than a chain of `or`. `detail` and `error` are notes ABOUT a failure
    and are what the shapes were measured on; `output` is the model's own ANSWER, kept as a
    third source only because old rows put the explanation there. Handing an answer to a
    matcher prints a cause invented from the answer's subject.

    THE READ PATH, AND ONLY THE READ PATH. Translating at write time was tried and refused
    by a test that was right: what gets stored is what a person debugging reads, and a
    translation written to disk destroys the exception class permanently. So the rows on
    screen are healed where they lie and the raw text survives in `raw` rather than being
    replaced.
    """

    why, verdict, note_key = "", "", ""
    try:
        parsed = json.loads(row["detail"] or "")
        for key in ("detail", "error", "output"):
            if parsed.get(key):
                why, note_key = parsed[key], key
                break
        verdict = parsed.get("status") or parsed.get("error") or ""
    except (ValueError, AttributeError):
        why, note_key = (row["detail"] or "").strip(), "detail"
    raw = why
    if note_key == "output":
        # The answer speaks for itself. Before plainspeak existed this is exactly what the
        # panel showed, so declining to translate it is not a regression — it is the absence
        # of one.
        return why, raw, False, verdict
    said, recognised = plainspeak.failure_sentence(why)
    return said, raw, recognised, verdict


def _failed(conn: sqlite3.Connection) -> list[Item]:
    """Failures nobody has acknowledged. The source this panel exists for.

    A failed operation has an `ended_ms`, so `_operations` (open rows only) drops it the
    instant it fails — which is how the owner clicked Promote three times against a
    dispatch bug and saw nothing, three times. A failure now stays here, above everything,
    until a human dismisses it. The dismissal is `acked_ms`, written by the one endpoint
    whose whole job is to prove a person saw the red card (`POST /operations/{id}/ack`).

    ONE ROW PER CONVERSATION. A failed operation is titled with the
    conversation it belongs to (`_headline`), and a conversation you retried three times
    put three rows on the panel carrying the same six words, which is how a week of
    ordinary retrying comes to read as a machine that fails at everything. So the newest failure of a
    conversation stands for it and says how many are behind it, and dismissing it dismisses
    them — a panel that makes you press the same button three times for one broken thing is
    a panel that trains you to stop pressing it.

    The reach is `_GROUP_SCAN` rows and the yield is capped at `_FAILED_ROWS` groups: the
    grouping has to see the duplicates before it can collapse them, so scanning only as far
    as the old limit would have reported "and 2 more" for a conversation that had twenty.
    """
    rows = conn.execute(
        "SELECT * FROM operations WHERE status = 'failed' AND acked_ms IS NULL "
        "AND ended_ms > ? ORDER BY ended_ms DESC LIMIT ?",
        (now_ms() - FAILED_WINDOW_MS, _GROUP_SCAN),
    ).fetchall()
    out: list[Item] = []
    #: group key -> where its one row sits in `out`, and how many failures it hides.
    spoken_for: dict[str, int] = {}
    behind: dict[str, int] = {}
    for row in rows:
        # THE KEY IS THE CONVERSATION, and an operation without one is its own group rather
        # than being lumped with every other orphan: two unrelated ingests that both failed
        # are two pieces of news, and `""` as a shared key would collapse them into one.
        session, _, _ = _conversation_of(
            conn, row["trace_id"] if "trace_id" in row.keys() else None)
        group = session or f"operation:{row['id']}"
        if group in spoken_for:
            behind[group] = behind.get(group, 0) + 1
            continue
        if len(out) >= _FAILED_ROWS:
            continue
        spoken_for[group] = len(out)
        if offer := _offer_of(conn, row):
            out.append(offer)
            continue
        why, raw, recognised, verdict = _what_went_wrong(row)
        out.append(Item(
            kind="operation", id=f"operation:{row['id']}", state="failed",
            # The heading says what actually happened when the row knows. `_OPERATION_STATUS`
            # collapses every verdict it does not recognise to `failed`, so a run that was
            # CAPPED — stopped by a OpenAssist setting, having done real work — reads identically
            # to one that crashed. They are different news and the owner acts on them
            # differently: one is "raise the cap or start a new conversation", the other is
            # "something is broken". `failed` stays the word when nothing better is recorded.
            title=_title(_headline(conn, row) + f" — {_verdict_word(verdict)}"),
            detail=_line(why) or (row["message"] or "no error was recorded"),
            raw=_line(raw) if recognised and raw else None,
            trace_id=row["trace_id"], since_ms=int(row["ended_ms"]),
            href=_where_an_operation_lives(conn, row),
            next=Next(label="Dismiss", method="POST",
                      # Unprefixed for the same reason as the apply endpoint above —
                      # the client owns the /api/v1 base.
                      endpoint=f"/operations/{row['id']}/ack",
                      href=_where_an_operation_lives(conn, row)),
        ))
    # SAID ON THE ROW, NOT COUNTED IN A BADGE. The number belongs beside the sentence it
    # qualifies — "this conversation broke four times" is the finding, and a person reading
    # one line should not have to notice that three siblings are missing from a list.
    for group, more in behind.items():
        item = out[spoken_for[group]]
        item.detail = _line(
            f"{item.detail} · and {more} more failure{'' if more == 1 else 's'} "
            f"in this conversation, dismissed with this one")
    return out


def _offer_of(conn: sqlite3.Connection, row: sqlite3.Row) -> Item | None:
    """An owner notice that offers a step (`notices.tell_owner`'s `act`): its title as written, the step as the main button (a link the
    owner follows; nothing is done from the bell) and Dismiss beside it. None for any other row."""
    if row["kind"] != notices_mod.OWNER_NOTICE:
        return None
    try:
        note = json.loads(row["detail"] or "")
        act = note.get("act")
    except (ValueError, TypeError, AttributeError):
        return None
    if not (isinstance(act, str) and act):
        return None
    href = _where_an_operation_lives(conn, row)
    return Item(kind="operation", id=f"operation:{row['id']}", state="failed", title=_title(row["label"]), detail=_line(note.get("detail")),
                since_ms=int(row["ended_ms"]), href=href, next=Next(label=act, href=href),
                secondary=Next(label="Dismiss", method="POST", endpoint=f"/operations/{row['id']}/ack"))


def _conversation_of(conn: sqlite3.Connection,
                     trace_id: str | None) -> tuple[str, str, str]:
    """`(session_id, title, title_source)`, or three empty strings.

    `runs.conversation_id` is written when the run is QUEUED, before any work starts, which
    is what makes this join safe on a run that failed immediately — the material to name and
    to link a failure has been there the whole time and nothing read it.

    `title_source` comes back with the title because a name's PROVENANCE decides whether it
    outranks anything: a title somebody typed is authoritative, and a title this product
    derived from the first message is just the message again.
    """
    if not trace_id:
        return "", "", ""
    with contextlib.suppress(sqlite3.Error):
        row = conn.execute(
            "SELECT s.id AS sid, s.title AS title, s.title_source AS src FROM runs r "
            "JOIN sessions s ON s.id = r.conversation_id WHERE r.trace_id = ?",
            (trace_id,)).fetchone()
        if row and row["sid"]:
            return str(row["sid"]), str(row["title"] or ""), str(row["src"] or "")
    return "", "", ""


def unacked_siblings(conn: sqlite3.Connection, trace_id: str | None,
                     operation_id: int) -> list[int]:
    """Every OTHER unacknowledged failure of the conversation this operation belongs to.

    PUBLIC, AND IT LIVES HERE RATHER THAN BESIDE THE ENDPOINT, because the grouping rule
    should have exactly one owner. `_failed` above decides that a conversation gets one row
    and that the row says how many failures stand behind it; the ack endpoint has to clear
    precisely that set or the row reappears with a smaller number. Two files answering
    "which failures are the same piece of news" is two answers, and the drift would show up
    as a panel that half-clears.

    Resolved through `runs.conversation_id` rather than stored on the operation, for the
    same reason `_conversation_of` reads it: that is where the link lives, and a second copy
    is one more thing to keep in step. It is written when a run is QUEUED, so it is present
    on exactly the runs that failed before doing any work — the ones this panel is full of.

    Returns `[]` for an operation with no trace or no conversation, and that is the whole
    behaviour for such a row: it stands alone in the panel and it dismisses alone.
    """
    if not trace_id:
        return []
    rows = conn.execute(
        "SELECT o.id AS id FROM operations o JOIN runs r ON r.trace_id = o.trace_id "
        "WHERE o.status = 'failed' AND o.acked_ms IS NULL AND o.id != ? "
        "  AND r.conversation_id IS NOT NULL AND r.conversation_id = "
        "      (SELECT conversation_id FROM runs WHERE trace_id = ?)",
        (operation_id, trace_id)).fetchall()
    return [int(r["id"]) for r in rows]


def _headline(conn: sqlite3.Connection, row: sqlite3.Row) -> str:
    """What to call a failed operation, best name first.

    `operations.label` is the first 120 characters of the PROMPT — every chat turn and every
    OpenAI-face turn passes it that way — so a failed release smoke test headlined the
    owner's control centre with `Use your Bash tool to run exactly this command, then reply
    with only its output:`, which is an instruction addressed to a model presented as a
    description of what went wrong.

    The conversation's own name is the honest answer when one exists, because that is what
    the owner calls this piece of work. The label stays as the fallback: for an ingest or a
    reindex it is already a human sentence somebody chose.

    BUT A DERIVED TITLE IS THE PROMPT AGAIN. The same evening this precedence landed, a
    sibling change let a machine caller name its own work — and lost to a title derived
    from the very prompt it was added to replace, because the OpenAI face creates a session
    with no title and one gets derived from the first message.

    So provenance decides. A title a person typed, or a model chose, is a name and wins. A
    derived title is the first message wearing a title's clothes, and loses to any label a
    caller supplied on purpose.
    """
    _, title, source = _conversation_of(
        conn, row["trace_id"] if "trace_id" in row.keys() else None)
    label = row["label"] or ""
    if source in ("human", "model") and title:
        return title
    return label or title


def _where_an_operation_lives(conn: sqlite3.Connection, row: sqlite3.Row) -> str | None:
    """Where a human should look to see this operation — or `None`, which is an answer.

    There is no per-operation page, and inventing a URL for one was the bug: these hrefs
    used to read `#/home/operations/<id>` — a hash route from the surface that ADR-006
    replaced, pointing at a detail view that never existed on either surface. Under
    `BrowserRouter` a hash goes nowhere, so "See why it failed" silently reloaded the home
    page and the owner learned nothing.

    IT THEN DID IT AGAIN, differently, and this signature is the fix. The fallback was `/`,
    which was the dashboard when that line was written. Later the front door became a
    conversation and `/` began redirecting to `/chat`, whose index route opens a FRESH
    session — so every click on a failed item threw away the thing it named and opened a
    blank chat. A constant that encodes what a route MEANS is a second copy of the route
    table, and this one went stale within hours of the redirect landing.

    So it resolves rather than assumes, most specific first, and **never returns a path that
    redirects**: the conversation this run belongs to, then the run itself, then the
    dashboard. `/dashboard` is a real mounted route, not `/`.

    ALL THREE FALLBACKS CHANGED SPELLING in the change that moved the IA and none of them
    changed meaning — `/runs/<trace>` is `/activity/<trace>`, `/control` is `/dashboard` —
    which is exactly the edit this docstring warns about being skipped. Every href in this
    module has to name a route the shell mounts.

    AND THE LAST FALLBACK WENT TOO: NO DESTINATION, NO LINK. `/dashboard` was
    the third answer this function has given to "where does an operation with no trace
    live", after a hash route and after `/`, and the docstring above records both of the
    earlier ones being wrong. Three spellings of one guess is the function telling you the
    guess is the defect. A row with no trace has nowhere to go — the dashboard does not
    contain it, ranks it by age, and drops it out of a twelve-item window — so it now
    returns `None` and the card draws no `open`. A control that goes somewhere unrelated is
    worse than an absent one: it spends a tap and teaches you the product is lying.
    """
    kind = row["kind"] if "kind" in row.keys() else None
    if kind in ("upgrade", "release"):
        return "/machine/build"
    if kind == notices_mod.OWNER_NOTICE:
        with contextlib.suppress(ValueError, TypeError, AttributeError):
            return json.loads(row["detail"] or "").get("where") or None
        return None
    trace = row["trace_id"] if "trace_id" in row.keys() else None
    session, _, _ = _conversation_of(conn, trace)
    if session:
        return f"/chat/{session}"
    if trace:
        return f"/activity/{trace}"
    return None


def _operations(conn: sqlite3.Connection) -> list[Item]:
    rows = conn.execute(
        "SELECT * FROM operations WHERE ended_ms IS NULL ORDER BY started_ms DESC"
    ).fetchall()
    out = []
    for row in rows:
        total = row["total"]
        done = int(row["done"] or 0)
        out.append(Item(
            kind="operation", id=f"operation:{row['id']}", state="running",
            title=_title(row["label"]),
            detail=" · ".join(x for x in (row["phase"], row["message"]) if x),
            trace_id=row["trace_id"], since_ms=int(row["started_ms"]),
            href=_where_an_operation_lives(conn, row),
            progress={"done": done, "total": total, "phase": row["phase"],
                      "fraction": (done / total) if total else None},
        ))
    return out


def _runs(conn: sqlite3.Connection) -> list[Item]:
    """Live runs, with `stalled` derived rather than stored.

    The newest event's timestamp is the only honest liveness signal available: a run row
    says `running` from the moment it starts until something writes an end, and if the
    process died there is nothing left to write that end. Comparing against the run's own
    cap means a job authorised to take half an hour is not accused at minute eleven.
    """
    now = now_ms()
    rows = conn.execute(
        "SELECT trace_id, task, ns, tier, adapter, model, started_ts, job, source, "
        "       cap_max_wall_s, "
        "       (SELECT MAX(ts) FROM events e WHERE e.trace_id = r.trace_id) AS last_event "
        "FROM runs r WHERE status = 'running' ORDER BY started_ts DESC LIMIT 50"
    ).fetchall()

    out = []
    for row in rows:
        cap = float(row["cap_max_wall_s"] or 0)
        limit_ms = int(max(cap, STALL_FLOOR_S) * 1000)
        heartbeat = int(row["last_event"] or row["started_ts"])
        stalled = (now - heartbeat) > limit_ms
        where = row["job"] or row["source"] or row["adapter"]
        out.append(Item(
            kind="run", id=f"run:{row['trace_id']}",
            state="stalled" if stalled else "running",
            title=_title(row["task"]),
            detail=(f"no activity for {(now - heartbeat) // 1000}s — the process may be gone"
                    if stalled else f"{where} · {row['model'] or row['tier']}"),
            ns=row["ns"], trace_id=row["trace_id"], since_ms=int(row["started_ts"]),
            href=f"/activity/{row['trace_id']}",
            # No `next`: the remedy is serve's startup sweep, which is not a
            # dashboard act — a `command` would name a CLI that does not exist,
            # and the run page a link would target has no trace route (the
            # Activity router's wildcard redirects to /activity). The detail
            # line already says the process may be gone.
            next=None,
        ))
    return out


def _done(conn: sqlite3.Connection) -> list[Item]:
    """Receipts: the latest ok operation of each kind, kept visible for three days.

    The apply flow's remaining defect class. The owner tapped Apply, the row left the
    queue, and nothing anywhere said what had happened — a panel that only shows
    problems reads as "nothing happened" precisely when everything worked. So success
    leaves a receipt: one per kind, because a raw feed would bury the single ingest
    receipt under a week of upgrade rows.

    A receipt is news, not work: `done` sorts dead last, is never counted in
    `needs_you`, and carries no `next`. `report_id` points at the operation whose
    detail holds the human-readable report, when one was written.
    """

    # THE NEWEST OF EACH KIND IN ONE GROUPED SCAN, never a correlated MAX per finished row: that is slow on the live feed's poll path while anything runs.
    # The window is inside the group, which keeps the same rows (a kind's newest is inside the window exactly when any of its rows is) and leaves the older ones out of the scan.
    rows = conn.execute(
        "SELECT o.* FROM operations o JOIN (SELECT kind, MAX(ended_ms) AS last FROM operations "
        "                                   WHERE status = 'ok' AND ended_ms > ? GROUP BY kind) n "
        "ON o.kind = n.kind AND o.ended_ms = n.last AND o.status = 'ok' "
        "ORDER BY o.ended_ms DESC LIMIT 10",
        (now_ms() - _DONE_WINDOW_MS,),
    ).fetchall()
    out = []
    for row in rows:
        has_report = False
        try:
            parsed = json.loads(row["detail"] or "")
            has_report = isinstance(parsed, dict) and bool(parsed.get("report"))
        except (ValueError, TypeError):
            pass
        out.append(Item(
            kind="operation", id=f"operation:{row['id']}", state="done",
            title=_title(f"{row['label']} — done"),
            detail=row["message"] or "",
            trace_id=row["trace_id"], since_ms=int(row["ended_ms"]),
            href=_where_an_operation_lives(conn, row),
            report_id=int(row["id"]) if has_report else None,
        ))
    return out


def _jobs(conn: sqlite3.Connection) -> list[Item]:
    rows = conn.execute(
        "SELECT id, job, scheduled_for, started_ts, status, attempt, trace_id "
        "FROM job_runs WHERE status IN ('queued', 'running') "
        "ORDER BY scheduled_for LIMIT 50"
    ).fetchall()
    out = []
    for row in rows:
        running = row["status"] == "running"
        out.append(Item(
            kind="job", id=f"job:{row['id']}",
            state="running" if running else "queued",
            title=_title(f"{row['job']} (scheduled job)"),
            detail=f"attempt {row['attempt']}" if row["attempt"] > 1 else "",
            trace_id=row["trace_id"],
            since_ms=int(row["started_ts"] or row["scheduled_for"]),
            href=(f"/activity/{row['trace_id']}" if row["trace_id"] else "/tasks"),
        ))
    return out

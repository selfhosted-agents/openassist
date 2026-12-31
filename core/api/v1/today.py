"""The ask report Today's asks block reads: how many approval cards were raised
today and this week, and the errands they came from.

One read over the approvals store the Approvals surface reads — an ask is a row
there, counted by `requested_at` whether or not it was ever decided, and no
second record is kept for the counting. The owner's own records filed there (a
grant revoke, Start clean, a space made with no card) are not asks (`NOT_ASKS`). The day and the week are the owner's:
the caller names an IANA zone, the day starts at its midnight and the week at
its Monday. The shape is pinned by `tests/api/test_today_asks.py`.
"""
from __future__ import annotations

import contextlib
import sqlite3
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import Body, HTTPException, Request

from core.api.v1 import digest_acts
from core.api.v1._base import _conn, _writable, guarded, router
from core.views import reads
from core.views.reads import digest as digest_mod
from core.views.reads import slept as slept_mod
from core.settings import tz as tz_mod
from core.security.standing_grants import REVOKE_RULE, SPACE_MADE_RULE, START_CLEAN_RULE
from core.types import now_ms

#: A `TASK:run` card belongs to no run — the run is what approving creates — so its
#: `trace_id` carries the automation's name under this prefix (`approval_queue.py`).
TASK_RUN_PREFIX = "task-run:"
#: The owner's own records, filed closed in the approvals table: nothing was held, so none is an ask.
NOT_ASKS = (REVOKE_RULE, START_CLEAN_RULE, SPACE_MADE_RULE)


def _starts(zone: ZoneInfo, now: int) -> tuple[int, int]:
    """(today's start, this week's Monday start) in `zone`, as epoch ms."""
    today = datetime.fromtimestamp(now / 1000, tz=zone).date()
    day = datetime.combine(today, time.min, tzinfo=zone)
    week = day - timedelta(days=today.weekday())
    return int(day.timestamp() * 1000), int(week.timestamp() * 1000)


def ask_report(conn: sqlite3.Connection, zone: ZoneInfo, now: int) -> dict:
    """The report: today's count, the week's, and the week's errands, newest first.

    An errand is the session a card's run belongs to, or the task it names. A card
    whose run row has not folded in yet still counts in the totals; it joins an
    errand once its run lands.
    """
    day_start, week_start = _starts(zone, now)
    rows = reads.asks_since(conn, week_start, NOT_ASKS)
    errands: dict[tuple[str, str], dict] = {}
    for trace_id, requested_at, conversation_id, task, title in rows:
        if conversation_id:
            key, errand_title = ("session", conversation_id), title or ""
        elif trace_id.startswith(TASK_RUN_PREFIX):
            name = trace_id.removeprefix(TASK_RUN_PREFIX)
            key, errand_title = ("task", name), name
        elif task:
            key, errand_title = ("task", task), task
        else:
            continue
        errand = errands.setdefault(key, {"id": key[1], "title": errand_title,
                                           "kind": key[0], "asks": 0, "latest": 0})
        errand["asks"] += 1
        errand["latest"] = max(errand["latest"], requested_at)
    ordered = sorted(errands.values(), key=lambda e: e["latest"], reverse=True)
    today = sum(1 for row in rows if row[1] >= day_start)
    return {"today": today, "week": len(rows),
            "errands": [{k: e[k] for k in ("id", "title", "kind", "asks")} for e in ordered]}


def _zone(tz: str) -> ZoneInfo:
    """The zone a request names; `owner` (the default) is the owner's Settings zone (`core.settings.tz`)."""
    try:
        return tz_mod.zone_of(tz)
    except (ZoneInfoNotFoundError, ValueError):
        raise HTTPException(status_code=400, detail={
            "error": "unprocessable", "detail": f"unknown timezone {tz!r}"}) from None


@router.get("/today/asks")
def today_asks(request: Request, tz: str = tz_mod.OWNER) -> dict:
    return ask_report(_conn(request), _zone(tz), now_ms())


@router.get("/today/slept")
def today_slept(request: Request, tz: str = tz_mod.OWNER, since: int | None = None) -> dict:
    """The night "While you slept" covers (the owner's local 22:00 to 07:00, the most recent that has begun) and the newest run of each task the clock made in it. A run the owner started by hand
    is not listed (`core/views/reads/slept.py`). The page picks the tasks that deliver to Today from these and reads each run.

    WITH `since` (epoch ms: when this browser last had Today open), `runs` is instead every task's newest run that ended since then, by the clock or by hand, day or night
    (`slept.unseen`), each saying whether it was `overnight`; the night's window is still named, for the analyst's card."""
    zone, now = _zone(tz), now_ms()
    begin, end = slept_mod.night(zone, now)
    with contextlib.closing(_conn(request)) as conn:
        if since is not None:
            return {"from_ms": begin, "to_ms": end, "since_ms": max(since, now - slept_mod.UNSEEN_FLOOR_MS), "runs": slept_mod.unseen(conn, zone, since, now)}
        return {"from_ms": begin, "to_ms": end, "runs": slept_mod.runs(conn, begin, end)}


@router.get("/today/digest")
def today_digest(request: Request, tz: str = tz_mod.OWNER) -> dict:
    """What memory changed in the night (`slept.night`), as at most five lines the owner can undo, with `more`, how many changes wait for a yes (`held`) and the week's `agreement`; no lines is a quiet night
    (`core/views/reads/digest.py`). It opens a connection that may write because the agreement folds the write log first."""
    with contextlib.closing(_writable(request)) as conn:
        return digest_mod.of_night(conn, _zone(tz), now_ms()).public()


@guarded.post("/today/digest/act")
def today_digest_act(request: Request, body: dict = Body(...)) -> dict:
    """`{line, act}`, `act` being `undo` or `wrong`: `{line, trace_id}`, the line as it now stands and the trace that reverts the act (null when a second press wrote nothing), and for `wrong` `remains`. A line the night
    does not have is a 404; a claim changed since, or a line another act settled the other way, is a 409 `changed`, a full `MEMORY.md` a 409 `no_room` (`core/api/v1/digest_acts.py`). The night is the owner's
    own: the caller does not pick the zone it is read in."""
    line, kind = body.get("line"), body.get("act")
    if not isinstance(line, str) or not isinstance(kind, str) or kind not in digest_acts.WORDS:
        raise HTTPException(400, {"error": "bad_value", "detail": "body: {\"line\": \"<id>\", \"act\": \"undo\" | \"wrong\"}"})
    return digest_acts.act(request, _zone(tz_mod.OWNER), now_ms(), line, kind)

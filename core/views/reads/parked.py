"""What the night parked, and what it refused, READ FROM THE SENTINEL'S FILES AND LEDGER (docs/specs/park-resume.md, "What is stored where").

Today's "While you slept", Tasks' Parked section and a run's "Finished · 1 step parked for you" line all read this. **THE FILES, NOT THE ROWS**: the
agent writes every column of every approval row and every event, so a card or a count built from them would be a count the agent chooses. A card
here exists because `/audit/parked/<id>.json` does (the sentinel's, `core.util.parkfiles`), its words are the file's, and the approval row only
supplies the id the owner's tap goes to and what the owner has since decided. A row the agent invented is not counted, and one it deleted does not
make the card go away (`core.security.parks.sync` files it again).

**WHAT THE NIGHT REFUSED** comes from the sentinel's own audit lines (`gateway-*.jsonl`, which the agent cannot write), for task principals: the
parks its bounds turned away (`park-refused`) and the searches and page reads that carried private data and were refused with nobody to ask
(`private-data`), so a model that stays silent about them cannot hide them. An owner ruling: such a read is refused and reported, never parked.

Read-only. `/audit` is the console's read-only mount; nothing here writes, asks the sentinel anything or runs anything.
"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

from core import outcome as outcome_mod
from core.plugins.adapters import policystore
from core.plugins.domain.settings import Posture
from core.security import audit as audit_mod
from core.security import decision_mac, parks as parks_mod
from core.security.gateway_client import TASK_LEG_PREFIX
from core.util import parkfiles

__all__ = ["PARKED_CONTRACT", "parked_read", "run_parks", "refusals", "open_counts", "WINDOW_MS", "RECENT_MS"]

#: The shape of `GET /parked`. Adding a field never bumps it; removing one or changing what one means does (docs/specs/6-interface.md).
PARKED_CONTRACT = 1

#: How far back the night's refusals are counted when the caller names no window: a day.
WINDOW_MS = 24 * 3600 * 1000
#: How long a decided card stays among the recent ones: the lifetime of a park, so a weekend's cards are still there on Monday.
RECENT_MS = 72 * 3600 * 1000
#: Refusals listed by name; the counts are of all.
ITEMS_MAX = 20
_RECENT_ROWS = 100


def _off_now(plugin: str, tool: str) -> bool:
    """The owner has turned this tool off since the park (or the plugin is gone): the tap would be refused by the sentinel, and the card says so."""
    try:
        held = policystore.files().read(plugin)
    except (OSError, ValueError):
        return True
    if held is None:
        return True
    return dict(held.settings.tools).get(tool) is Posture.OFF


def _pending_ids(conn: sqlite3.Connection) -> dict[tuple[str, str, str], int]:
    """The newest undecided approval row for each (trace, span, fingerprint): what the owner's tap goes to."""
    found: dict[tuple[str, str, str], int] = {}
    for row in conn.execute("SELECT id, trace_id, span_id, input_sha256 FROM approvals WHERE decided_at IS NULL AND trace_id LIKE ? ORDER BY id",
                            (f"{TASK_LEG_PREFIX}%",)):
        found[(row["trace_id"], row["span_id"], row["input_sha256"])] = int(row["id"])
    return found


def _last_report(conn: sqlite3.Connection, park: parkfiles.Park) -> str | None:
    """What the agent said the last time this step was tried and did not run ('Did not run: …'), from a decision the door's own key vouches for."""
    verified = {int(r["id"]) for r in decision_mac.decided_rows(conn, park.trace_id) if r["verified"] and r["span_id"] == park.span_id}
    if not verified:
        return None
    row = conn.execute(
        f"SELECT decided_reason FROM approvals WHERE id IN ({','.join('?' * len(verified))}) AND decision = 'approved' AND decided_reason LIKE ? "
        "ORDER BY id DESC LIMIT 1", (*sorted(verified), f"{parks_mod.DID_NOT_RUN}%")).fetchone()
    return str(row["decided_reason"])[: parks_mod.REPORT_MAX] if row else None


def _cards(conn: sqlite3.Connection, found: parkfiles.Parks, now: int) -> list[dict[str, Any]]:
    ids = _pending_ids(conn)
    out = []
    for park in found.parks:
        # AN ALLOWED CARD IS NOT A CARD TO TAP: its step is being carried out and `recent` lists it as running, so it is not drawn a second time as parked.
        if ids.get((park.trace_id, park.span_id, park.input_sha256)) is None and parks_mod.approved_open(conn, park):
            continue
        out.append({
            "id": park.id, "approval_id": ids.get((park.trace_id, park.span_id, park.input_sha256)),
            "task": park.task, "run_trace": park.trace_id, "plugin": park.plugin, "tool": park.bare_tool, "wire_tool": park.tool,
            "action": park.action, "cwd": park.cwd, "why": park.reason, "rule": park.rule,
            "sources": list(park.sources), "read_something": park.read_anything(),
            "parked_ms": park.ts_ms, "expires_ms": park.expires_ms, "age_ms": max(now - park.ts_ms, 0),
            "state": "waiting", "off_now": _off_now(park.plugin, park.bare_tool), "runnable": park.input is not None,
            "report": _last_report(conn, park),
            # The owner denied this card and its close has not landed at the sentinel: nothing will run, and the card goes when the close does.
            "closing": ids.get((park.trace_id, park.span_id, park.input_sha256)) is None and parks_mod.denied_open(conn, park),
        })
    return out


def _outcome_state(row: sqlite3.Row) -> str:
    said = str(row["decided_reason"] or "")
    if row["decided_via"] in decision_mac.UNTAPPED:
        return "left"
    if row["decision"] == "denied":
        return "denied"
    if said.startswith(parks_mod.ALLOWED_FAILED):
        return "failed"
    if said.startswith("Allowed"):
        return "allowed"
    if said.startswith(parks_mod.DID_NOT_RUN):
        return "tried"
    return "running"


def _recent(conn: sqlite3.Connection, now: int) -> list[dict[str, Any]]:
    """The cards decided or closed in the last `RECENT_MS`, newest first: allowed (with the agent's report), denied, tried and not run, or left (it
    lapsed or its task was stopped). Only decisions the door's own key vouches for; a row the agent wrote is no decision."""
    rows = conn.execute(
        "SELECT id, trace_id, span_id, tool, ns, decision, decided_at, decided_via, decided_reason, input_digest FROM approvals "
        "WHERE trace_id LIKE ? AND tool LIKE 'mcp\\_\\_%' ESCAPE '\\' AND decided_at IS NOT NULL AND decided_at >= ? ORDER BY decided_at DESC, id DESC LIMIT ?",
        (f"{TASK_LEG_PREFIX}%", now - RECENT_MS, _RECENT_ROWS)).fetchall()
    verified: set[int] = set()
    for trace in {r["trace_id"] for r in rows}:
        verified |= {int(r["id"]) for r in decision_mac.decided_rows(conn, trace) if r["verified"]}
    out = []
    for row in rows:
        if int(row["id"]) not in verified:
            continue
        plugin, _, tool = str(row["tool"])[len("mcp__"):].partition("__")
        out.append({"approval_id": int(row["id"]), "run_trace": row["trace_id"], "plugin": plugin, "tool": tool, "state": _outcome_state(row),
                    "decided_ms": row["decided_at"], "says": str(row["decided_reason"] or "")[: parks_mod.REPORT_MAX],
                    "action": " ".join(str(row["input_digest"] or "").split())[:240]})
    return out


# ----------------------------------------------------------------------------------------------------------------------------------
# what the night refused


def _refusal_kind(record: dict) -> str | None:
    rule = str(record.get("rule") or "")
    if rule == "park-refused":
        return "bounds"
    if rule == "private-data":
        return "private"
    if "nobody to ask" in str(record.get("reason") or ""):
        return "other"
    return None


def refusals(*, since_ms: int, trace_id: str | None = None, directory: Path | None = None) -> dict[str, Any]:
    """What task principals were refused in the sentinel's audit log since `since_ms`, counted by kind (`bounds`, `private`, `other`) and listed by
    name, newest first, for one run when `trace_id` is given. A file the sentinel's day name puts wholly before the window is not read; a line that
    names no task, or whose time is outside the window, is not counted. Never raises: a log that cannot be read counts nothing and says so."""
    directory = directory or audit_mod.audit_dir()
    counts = {"bounds": 0, "private": 0, "other": 0}
    items: list[dict[str, Any]] = []
    unreadable = ""
    first_day = time.strftime("%Y%m%d", time.gmtime(since_ms / 1000))
    try:
        files = sorted((p for p in directory.glob("gateway-*.jsonl") if p.stem.removeprefix("gateway-").replace("-", "") >= first_day), reverse=True)
    except OSError as exc:
        return {"since_ms": since_ms, **counts, "count": 0, "items": [], "unreadable": f"{type(exc).__name__}"}
    for path in files:
        try:
            with path.open(encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    if "task:" not in line or '"deny"' not in line:
                        continue                                          # most of the log: skipped without parsing
                    try:
                        record = json.loads(line)
                    except ValueError:
                        continue
                    at = record.get("ts_ms")
                    kind = _refusal_kind(record)
                    if (kind is None or not isinstance(at, int) or isinstance(at, bool) or at < since_ms
                            or not str(record.get("principal") or "").startswith("task:")
                            or (trace_id is not None and record.get("trace_id") != trace_id)):
                        continue
                    counts[kind] += 1
                    items.append({"ts_ms": at, "task": str(record["principal"]).removeprefix("task:"), "tool": record.get("tool") or "",
                                  "rule": record.get("rule") or "", "kind": kind, "run_trace": record.get("trace_id") or "",
                                  "span_id": record.get("span_id") or "", "why": str(record.get("reason") or "")[:300]})
        except OSError as exc:
            unreadable = type(exc).__name__
    items.sort(key=lambda i: i["ts_ms"], reverse=True)
    return {"since_ms": since_ms, **counts, "count": sum(counts.values()), "items": items[:ITEMS_MAX],
            **({"unreadable": unreadable} if unreadable else {})}


# ----------------------------------------------------------------------------------------------------------------------------------
# the read


def parked_read(conn: sqlite3.Connection, *, now_ms: int | None = None, since_ms: int | None = None) -> dict[str, Any]:
    """`GET /parked`: the open cards, grouped by the reader (each names its `task`), the recently decided, and what the night refused.
    `readable` is false when `/audit` could not be listed: no cards are shown then and Today says the read failed; nothing runs on a guess."""
    now = int(time.time() * 1000) if now_ms is None else now_ms
    found = parkfiles.read_all(now_ms=now)
    since = now - WINDOW_MS if since_ms is None else since_ms
    base = {"version": PARKED_CONTRACT, "refused": refusals(since_ms=since), "recent": _recent(conn, now)}
    if found.unreadable:
        return {**base, "readable": False, "says": "The folder the sentinel keeps the night's steps in could not be read, so none are shown.",
                "cards": [], "waiting": 0}
    cards = _cards(conn, found, now)
    return {**base, "readable": True, "says": "", "cards": cards, "waiting": len(cards)}


# ----------------------------------------------------------------------------------------------------------------------------------
# a run's line


def open_counts() -> dict[str, int]:
    """Open parks per run, from the files, for a list of runs."""
    counts: dict[str, int] = {}
    for park in parkfiles.read_all().parks:
        counts[park.trace_id] = counts.get(park.trace_id, 0) + 1
    return counts


def run_parks(conn: sqlite3.Connection, trace_id: str, status: str, *, open_count: int | None = None) -> dict[str, Any]:
    """The run's parks: `open` (the files'), `total` (the steps the run's own log says it parked, which the agent wrote and so only ever raises a
    count of what is already past), and `line`, the words under a finished run: "Finished · 1 step parked for you" while a card waits, and
    "Finished · 1 card parked" in history once it was dealt with. Empty for a run that is not a task's, or has not finished ok."""
    nothing = {"open": 0, "total": 0, "line": ""}
    if not trace_id.startswith(TASK_LEG_PREFIX):
        return nothing
    waiting = open_counts().get(trace_id, 0) if open_count is None else open_count
    logged = conn.execute(f"SELECT COUNT(*) FROM events WHERE trace_id = ? AND kind = 'tool_call' AND {outcome_mod.sql(outcome_mod.Outcome.PARKED)}", (trace_id,)).fetchone()[0]
    # A CARD FILED FOR THE RUN IS A STEP IT PARKED TOO: the audit fold rewrites the parked call's event as the sentinel's `denied` row, so the events alone
    # count none once it has folded, and the run page would then say it parked nothing.
    filed = conn.execute("SELECT COUNT(DISTINCT span_id) FROM approvals WHERE trace_id = ? AND tool LIKE 'mcp\\_\\_%' ESCAPE '\\'", (trace_id,)).fetchone()[0]
    total = max(int(logged or 0), int(filed or 0), waiting)
    line = ""
    if str(status or "").startswith("ok") and total:
        line = (f"Finished · {waiting} step{'s' if waiting != 1 else ''} parked for you" if waiting
                else f"Finished · {total} card{'s' if total != 1 else ''} parked")
    return {"open": waiting, "total": total, "line": line}


def says(conn: sqlite3.Connection, trace_id: str, status: str | None, output: str | None, *, open_count: int | None = None) -> str | None:
    """What a task's run says of itself (`runs.output`, an occurrence's `reason`), with the record's word where the model's would be a claim the record contradicts.

    A run that parked a step ENDS `ok`, and its last words are the model's, who was told the call was parked and still wrote "the file has been created". The
    sentinel's files and the filed cards are what is known, so while a step waits the line says that it waits and has not run, and once it was decided, that it was
    parked and decided. The model's own account is not printed beside it: nothing here can tell which of its sentences the record contradicts. A run that parked
    nothing, one that did not end ok, and a run that is not a task's keep what they said. A run still going with a step waiting says so too: it has not run it, and
    "It ran and said nothing" under a card that waits for the owner is the record contradicted."""
    running = str(status or "") == "running"
    if not trace_id or not trace_id.startswith(TASK_LEG_PREFIX) or not (running or str(status or "").startswith("ok")):
        return output
    parked = run_parks(conn, trace_id, str(status), open_count=open_count)
    if not parked["total"] or (running and not parked["open"]):
        return output
    if parked["open"]:
        n = parked["open"]
        return f"{n} step{'s' if n != 1 else ''} parked for you. {'It has' if n == 1 else 'They have'} not run."
    n = parked["total"]
    return f"{n} step{'s' if n != 1 else ''} parked for you, since decided. The card says how {'it' if n == 1 else 'each'} ended."

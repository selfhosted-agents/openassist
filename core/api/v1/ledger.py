
from __future__ import annotations

import contextlib
import csv
import io
import json
import math
import re
from collections.abc import Collection, Iterator
from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException, Query, Request
from fastapi.responses import Response

from core.views import reads
from core.types import now_ms
from core.api.v1._base import _conn, router
from core.views.eval import ledger as ledger_mod
from core.workload.spec import NAME
from core.rooms.domain.ticket import plugin_of
from core.security import audit as audit_mod
from core.security.rulewords import plain_rule


@router.get("/ledger")
def ledger(request: Request, days: float = Query(0)) -> dict:
    # `?days=nan` parses as a float, and `int()` of NaN or inf raises: a 500 on a malformed query.
    # Reject non-finite values in the one error shape.
    if not math.isfinite(days):
        raise HTTPException(400, {"error": "bad_days",
                                  "detail": "days must be a finite number of days"})

    until = now_ms()
    since = ledger_mod.month_start_ms(until) if days <= 0 else until - int(days * 86_400_000)
    with contextlib.closing(_conn(request)) as c:
        return reads.ledger_dict(c, since, until)


#: Day boundaries one read takes: a fortnight and then some. The route is for a chart, not a report.
LEDGER_DAYS_MAX = 31


@router.get("/ledger/days")
def ledger_days(request: Request, bounds: str | None = Query(None, min_length=1, max_length=600)) -> dict:
    """What each day cost: `bounds` is the unix ms of consecutive day starts (the owner's midnights, which the server cannot know), and
    every pair is one day, `[start, next start)`. `cost` is the owner's own work, the figure `GET /ledger` calls `cost`, so a day here
    and a window there agree. At least two bounds, strictly rising, at most `LEDGER_DAYS_MAX` days. Left out, it is the fortnight as
    fourteen trailing 24-hour windows ending now, which is the whole answer for a caller that has no midnights to name."""
    if bounds is None:
        end = now_ms()
        bounds = ",".join(str(end - n * 86_400_000) for n in range(14, -1, -1))
    try:
        marks = [int(part) for part in bounds.split(",")]
    except ValueError:
        raise HTTPException(400, {"error": "bad_bounds", "detail": "bounds must be whole numbers of milliseconds, comma separated"}) from None
    if len(marks) < 2 or len(marks) > LEDGER_DAYS_MAX + 1 or any(b <= a for a, b in zip(marks, marks[1:])) or marks[0] < 0:
        raise HTTPException(400, {"error": "bad_bounds",
                                  "detail": f"bounds must rise, and name from 1 to {LEDGER_DAYS_MAX} days"})
    with contextlib.closing(_conn(request)) as c:
        return {"days": reads.day_costs(c, marks)}


@router.get("/audit")
def audit_log(request: Request, trace_id: str | None = None, day: str | None = None,
              tool: str | None = None, ns: str | None = None, rule: str | None = None,
              decision: str | None = None, plugin: str | None = None,
              since: int | None = Query(None, ge=0), until: int | None = Query(None, ge=0),
              limit: int = Query(200, ge=1, le=1000)) -> dict:
    """The gateway's own append-only record, as the gateway wrote it: read from the JSONL, not
    `events`, where a decision whose span never arrived goes `unmatched` and is then invisible.

    `since` and `until` (unix ms) bound the rows by their own `ts_ms`, across however many daily files
    that takes: the owner's day is a local one and the files are named by the UTC day, so `day` alone
    cannot answer "today" for anyone off UTC. A row with no `ts_ms` is outside any window."""

    # VALIDATE THE REQUEST BEFORE LOOKING AT THE WORLD: a malformed `?day=` must not answer 200
    # because the audit directory happens to be missing (`test_errors_have_one_shape`).
    if day and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        raise HTTPException(400, {"error": "bad_day", "detail": "day must be YYYY-MM-DD"})

    if plugin and not re.fullmatch(NAME, plugin):
        raise HTTPException(400, {"error": "bad_plugin", "detail": "plugin must be a connector's name"})

    directory = audit_mod.audit_dir()
    if not directory.is_dir():
        # `counts` and `total` ride along at zero, not absent: zero is a claim, missing is an
        # admission that nobody looked.
        return {"lines": [], "files": [], "total": 0,
                "counts": {"allow": 0, "deny": 0, "need_approval": 0, "hosts": 0,
                           "search": _search_summary(_NO_SEARCH)},
                "note": "no gateway audit log on this instance"}

    def _stamp_known(lines: list[dict], files: list[str], total: int) -> dict:
        """Per line, whether core ever recorded the trace the gateway attributed it to: a decision
        whose span never arrived is the audit's FINDING, rendered as one, not as a link to a 404."""
        wanted = {t for t in (line.get("trace_id") for line in lines) if t}
        known: set[str] = set()
        if wanted:
            # `runs`, not `events`: `runs` is what `GET /runs/{trace_id}` resolves against, and a
            # run that produced no spans is in `runs` only, so asking `events` would mark a working
            # link dead.
            with contextlib.closing(_conn(request)) as c:
                known = reads.known_traces(c, wanted)
        for line in lines:
            line["known"] = bool(line.get("trace_id")) and line["trace_id"] in known
        return {"lines": lines, "files": files, "total": total}

    read = _audit_lines(directory, limit, trace_id=trace_id, day=day,
                        tool=tool, ns=ns, rule=rule, decision=decision, plugin=plugin,
                        since_ms=since, until_ms=until)
    return {**read, **_stamp_known(read["lines"], read["files"], read["total"])}


#: What the audit's CSV carries, and no more: when, which tool, which plugin, whose namespace, how the gateway decided, by what rule,
#: where it went and the trace. The arguments (`input_digest`, `path`, the private match) are what a person may not want in a file
#: that leaves the machine, so none of them is a column.
CSV_COLUMNS = ("time", "tool", "plugin", "ns", "decision", "rule", "host", "trace_id")
#: Rows one export holds; the log itself is not shortened by it.
CSV_ROWS = 5000


def _csv_cell(value: object) -> str:
    """One cell, safe to open in a spreadsheet: a text that starts with `=`, `+`, `-`, `@`, a tab or a return is a formula to
    Excel and Sheets, and a tool name, host or rule that a plugin or a model chose could be one. A quote in front makes it text."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


@router.get("/audit/export.csv")
def audit_export(request: Request, trace_id: str | None = None, day: str | None = None,
                 tool: str | None = None, ns: str | None = None, rule: str | None = None,
                 decision: str | None = None, plugin: str | None = None,
                 since: int | None = Query(None, ge=0), until: int | None = Query(None, ge=0)) -> Response:
    """The gateway's record as a CSV, newest first, under the same filters as `GET /audit` (`CSV_COLUMNS` and nothing else)."""
    if day and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        raise HTTPException(400, {"error": "bad_day", "detail": "day must be YYYY-MM-DD"})
    if plugin and not re.fullmatch(NAME, plugin):
        raise HTTPException(400, {"error": "bad_plugin", "detail": "plugin must be a connector's name"})
    directory = audit_mod.audit_dir()
    lines = [] if not directory.is_dir() else _audit_lines(
        directory, CSV_ROWS, trace_id=trace_id, day=day, tool=tool, ns=ns, rule=rule, decision=decision,
        plugin=plugin, since_ms=since, until_ms=until)["lines"]
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(CSV_COLUMNS)
    for line in lines:
        at = line.get("ts_ms")
        stamp = (datetime.fromtimestamp(at / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                 if isinstance(at, (int, float)) and not isinstance(at, bool) else "")
        tool_name = str(line.get("tool") or "")
        writer.writerow([_csv_cell(v) for v in (stamp, tool_name, plugin_of(tool_name) or "", line.get("ns"),
                                                  line.get("decision"), line.get("rule"), line.get("host"), line.get("trace_id"))])
    name = f"audit-{datetime.now(timezone.utc).strftime('%Y%m%d')}.csv"
    return Response(out.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


#: How many daily files the audit read spans: `total` counts only what these files hold, and `files`
#: on the wire says which.
AUDIT_FILE_WINDOW = 14


def _utc_day(ms: int) -> str:
    """The `YYYYMMDD` the gateway names a file by for a moment, as `plugin_activity` reads its names."""
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y%m%d")


def _audit_lines(directory, limit: int, *, trace_id: str | None = None,
                 day: str | None = None, tool: str | None = None, ns: str | None = None,
                 rule: str | None = None, decision: str | None = None, plugin: str | None = None,
                 since_ms: int | None = None, until_ms: int | None = None) -> dict:
    """Read the gateway's JSONL record: a window of `limit` lines and the REAL total, counted by
    reading past the window. Module-level so a test can drive what production runs."""
    files = sorted(directory.glob("gateway-*.jsonl"), reverse=True)
    if day:
        # The caller sends an ISO day (`2030-01-15`) and the gateway has named files
        # `gateway-20300115.jsonl`, so the dashes are stripped from both sides: matching the ISO
        # spelling as it stands would find nothing and answer a valid day with an empty 200, which
        # reads as "nothing happened".
        wanted = day.replace("-", "")
        files = [p for p in files if wanted in p.stem.replace("-", "")]
    if since_ms is not None:
        # A file older than the window's first UTC day holds nothing in it; the rows inside the rest are cut by `ts_ms` below.
        first = _utc_day(since_ms)
        files = [p for p in files if p.stem.removeprefix("gateway-").replace("-", "") >= first]

    # THE WINDOW IS THE POPULATION: `files` names the newest `AUDIT_FILE_WINDOW`, the ones `total`
    # counts.
    files = files[:AUDIT_FILE_WINDOW]

    # The filters (`trace_id`, `tool`, `ns`, `rule`, `decision`, `plugin`) apply INSIDE this loop,
    # before `total` is counted: a filter applied after counting would leave `total` describing the
    # unfiltered window while the chips claim a narrower one. An exact match, not a substring: chips
    # hold values the client has seen (for `decision`, the closed set the gateway writes). `plugin`
    # is the owner of the wire name `mcp__<plugin>__<tool>`, not a prefix of the text.
    wanted = [(k, v) for k, v in (("trace_id", trace_id), ("tool", tool), ("ns", ns),
                                  ("rule", rule), ("decision", decision)) if v]

    def _in_window(record: dict) -> bool:
        if since_ms is None and until_ms is None:
            return True
        at = record.get("ts_ms")
        if not isinstance(at, (int, float)) or isinstance(at, bool):
            return False
        return (since_ms is None or at >= since_ms) and (until_ms is None or at < until_ms)

    def _matches(record: dict) -> bool:
        # A FACT ROW IS NOT A REFUSAL: asked for the `deny` rows, the log answers with what the rules refused, and not with the record that the
        # owner closed a parked card (below), which is what an Allow on one writes too.
        if decision == "deny" and record.get("rule") in FACT_RULES and rule not in FACT_RULES:
            return False
        return all(record.get(k) == v for k, v in wanted) and _in_window(record) and (
            not plugin or plugin_of(str(record.get("tool") or "")) == plugin)

    out: list[dict] = []
    total = 0
    # THE LOOP ALREADY VISITS EVERY LINE, so the tallies cost no second walk. `hosts` is the honest
    # number this page owes its reader: only a network tool carries a destination, so most of a log
    # about what left the machine does not know where anything went.
    counts: dict[str, int] = {"allow": 0, "deny": 0, "need_approval": 0, "hosts": 0}
    search_counts = dict(_NO_SEARCH)
    for path in files:
        for record in _records(path, "mcp__" if plugin else ""):
            if not _matches(record):
                continue
            total += 1
            _tally(counts, record)
            if record.get("tool") == "web_search":
                rule = record.get("rule")
                if rule == "broker-searched":
                    _tally_search(search_counts, record)
                elif rule == "broker-dispatch-failed":
                    # THE TRANSPORT NEVER COMPLETED, so this row has no `outcome`: it is counted by
                    # its RULE, straight into `dispatch_failed` and into `total` (a search that
                    # produced nothing), and `rate`'s numerator does not move for it.
                    search_counts["dispatch_failed"] += 1
            if len(out) < limit:
                # THE OWNER READS THIS ROW, not the gateway's rule id. A row's plain sentence is the one
                # `core.security.approvals` speaks on a held card, and `plain_rule` degrades to "" for a rule
                # with no sentence, so a bare code never leaks. A row whose rule has none (an ordinary allow)
                # carries no `plain` key rather than an empty one a client would have to special-case.
                plain = plain_rule(record.get("rule"), tool=record.get("tool"), ns=record.get("ns"))
                if plain:
                    record = {**record, "plain": plain}
                out.append(record)
    counts["search"] = _search_summary(search_counts)
    # `total` AND `limit`, so a client can say "200 of 1,000" without dividing the window by itself.
    return {"lines": out, "files": [p.name for p in files], "total": total,
            "limit": limit, "truncated": total > len(out), "counts": counts}


def plugin_activity(directory: Path, names: Collection[str], today: str) -> dict[str, tuple[int, int | None]]:
    """For each of `names` the gateway's rows name a tool of: `(calls in today's file, the time of the newest call in the window)`. `today`
    is an ISO day, a UTC one, since that is how the gateway names its files. A plugin with no row is absent. A call is counted once: the
    `need_approval` row of a call held on a card is the card waiting (the approvals queue counts it) and the call's own row is the one
    written when it runs or is refused. A row with no usable time counts and sets no time. One read of the window for all of them, newest
    file first, ended once every plugin asked about has a time."""
    if not directory.is_dir():
        return {}
    wanted = today.replace("-", "")
    calls: dict[str, int] = {}
    newest: dict[str, int] = {}
    seen: set[str] = set()
    for path in sorted(directory.glob("gateway-*.jsonl"), reverse=True)[:AUDIT_FILE_WINDOW]:
        day = path.stem.removeprefix("gateway-").replace("-", "")
        for record in _records(path, "mcp__"):
            plugin = plugin_of(str(record.get("tool") or ""))
            if plugin not in names or record.get("decision") == "need_approval":
                continue
            seen.add(plugin)
            calls[plugin] = calls.get(plugin, 0) + (day == wanted)
            at = record.get("ts_ms")
            if isinstance(at, int) and not isinstance(at, bool):
                newest[plugin] = max(newest.get(plugin, at), at)
        # A plugin is done when it has a time, not when it has a row: a row can carry none.
        if day <= wanted and all(name in newest for name in names):
            break
    return {plugin: (calls.get(plugin, 0), newest.get(plugin)) for plugin in seen}


def _records(path: Path, needle: str = "") -> Iterator[dict]:
    """Every JSON object in one gateway file, newest line first; a line that is not one is skipped. With a `needle`, only the lines
    that hold that text, which spares parsing the rest (a plugin's rows all hold `mcp__`). Its own generator so `_audit_lines` stays
    under the complexity ceiling."""
    try:
        lines = audit_mod.audit_lines(path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return
    for line in reversed(lines):
        if not line.strip() or needle not in line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(record, dict):
            yield record


#: Rules whose rows the gateway writes as FACTS about a decision somebody else made, in the `deny` shape because the log has no fourth word. `park-closed`
#: is the sentinel's note that a parked call's file is gone (`/parks/close`): written for the owner's Allow, the owner's Deny, the clock and a stop alike.
#: Counted under `closed`, never `deny`, and not listed as a refusal.
FACT_RULES = frozenset({"park-closed"})


def _tally(counts: dict[str, int], record: dict) -> None:
    """One record's contribution to the sidebar's figures. A decision value not seen before adds
    its own key, so no bucket disagrees with `total`."""
    word = "closed" if record.get("rule") in FACT_RULES else str(record.get("decision") or "")
    counts[word] = counts.get(word, 0) + 1
    if str(record.get("host") or "").strip():
        counts["hosts"] += 1


#: The outcome ids a `broker-searched` row can carry (`gateway/internal/broker.Outcome*`), zeroed so
#: `counts.search` is always this whole shape. `dispatch_failed` is not one of them: the
#: `broker-dispatch-failed` rule fills it directly in `_audit_lines`, so the membership check in
#: `_tally_search` never matches it.
_SEARCH_OUTCOMES = ("ok", "anomaly", "empty", "refused", "dispatch_failed")
_NO_SEARCH: dict[str, int] = dict.fromkeys((*_SEARCH_OUTCOMES, "unknown"), 0)


def _tally_search(counts: dict[str, int], record: dict) -> None:
    """One `web_search`/`broker-searched` row's contribution to `counts.search`. An `outcome` that
    is missing or unknown is `unknown`, which `_search_summary` leaves out of `total`."""
    outcome = record.get("outcome")
    counts[outcome if outcome in _SEARCH_OUTCOMES else "unknown"] += 1


def _search_summary(counts: dict[str, int]) -> dict:
    """`counts.search`: the outcomes, `unknown` (not in `total`) and `rate` = `(anomaly + empty)
    / total`, `0.0` when empty. The tripwire is named in `gateway/internal/broker/search.go`."""
    total = sum(counts[k] for k in _SEARCH_OUTCOMES)
    rate = round((counts["anomaly"] + counts["empty"]) / total, 3) if total else 0.0
    return {**counts, "total": total, "rate": rate}

"""The nightly analyst: fixed rules over the day's logs (Phase A), one model ask (Phase B), criticals paged.

Runs as `job:analyst` (`config/policy.json`: scope `analyst-read`, `jobs.analyst`: one audit read and one
outbound post). `analyst_rules` maps rows to tiers, `analyst_b` asks the model, this module reads the rows,
stores both and sends Phase A's pages. Record: `docs/specs/analyst.md`.
It reads the sentinel's decisions (`core.security.audit_read` asks the sentinel first, so a refusal is a
failed run, not an empty day), the audit chain, the vault trail, `events`, `job_runs`, `approvals` and
`memory_writes`, and writes only `analyst_runs`, `analyst_findings` and `analyst_heartbeat` (110, 112):
`tests/jobs/test_analyst_no_write.py` runs it under an SQLite authorizer that refuses any other table.
A page is a rule's critical only: at most `analyst.pages_per_night` per `analyst.window_hours` (the rest
`capped`), a repeat for the same rows is `repeat`, and its words pass `analyst_rules._safe`.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from core.jobs import analyst_b, analyst_config, analyst_rules
from core.jobs import ntfy as ntfy_mod
from core.runs import toolrefused
from core.security import audit as audit_mod
from core.security import audit_read as audit_read_mod
from core.security import rails as rails_mod
from core.security import vault_audit as vault_audit_mod
from core.types import WAITS
from core.types import now_ms as clock_ms

__all__ = ["JOB", "LOGS", "gather", "run"]

JOB = "analyst"
LOGS = ("decisions", "vault_audit", "events", "job_runs", "approvals")
_NAME_BOUND = "verify_chain_name_chars_max"
_ALERT_BOUND = "verify_chain_alert_secs_max"
_ID_UNSAFE = re.compile(r"[^A-Za-z0-9_.:/@-]")


def _days(since_ms: int, now: int) -> list[str]:
    first = datetime.fromtimestamp(since_ms / 1000, tz=timezone.utc).date()
    last = datetime.fromtimestamp(now / 1000, tz=timezone.utc).date()
    return [(first + timedelta(days=n)).isoformat() for n in range((last - first).days + 1)]


def _newest(rows: list, cap: int, log: str, truncated: dict) -> list:
    if len(rows) > cap:
        truncated[log] = (cap, len(rows))
    return rows[-cap:]


def _decisions(day: analyst_rules.Day, trace_id: str, read: Callable) -> None:
    rows: list[dict] = []
    for the_day in _days(day.since_ms, day.now_ms):
        got = read(audit_read_mod.STREAMS[0], the_day, trace_id=trace_id)
        stamp = the_day.replace("-", "")
        rows += [{**r, "id": f"decisions:{stamp}:{r['line']}"} for r in got["rows"]
                 if int(r.get("ts_ms") or 0) >= day.since_ms]
    day.decisions = _newest(rows, day.knobs.digest_rows_max, "decisions", day.truncated)


def _vault(day: analyst_rules.Day, vault: Callable) -> None:
    trail = vault(day.knobs.digest_rows_max)
    day.vault_present = vault_audit_mod.audit_path().exists()
    rows = []
    for row in trail:
        if "break_at" in row:
            day.vault_break = int(row["break_at"])
            continue
        try:
            at = int(datetime.strptime(str(row.get("ts")), "%Y-%m-%dT%H:%M:%SZ")
                     .replace(tzinfo=timezone.utc).timestamp() * 1000)
        except ValueError:
            continue
        if at >= day.since_ms:
            ident = _ID_UNSAFE.sub("_", f"{row.get('ts')}:{row.get('mount')}/{row.get('path')}")
            rows.append({**row, "id": f"vault:{ident}"[:160]})
    day.vault = _newest(rows, day.knobs.digest_rows_max, "vault_audit", day.truncated)


def _tables(conn: sqlite3.Connection, day: analyst_rules.Day, jobs: list, live: set[str]) -> None:
    since, cap = day.since_ms, day.knobs.digest_rows_max
    # `rows` is what was read; `calls` leaves a wait out, since its answer is a row of its own (`core.types.WAITS`).
    spent = conn.execute(f"SELECT COUNT(*), COALESCE(SUM(COALESCE(status, '') NOT IN ({', '.join('?' * len(WAITS))})), 0), "
                         f"COALESCE(SUM({toolrefused.sql()}), 0), MIN(id), MAX(id) FROM events WHERE ts >= ?", (*WAITS, since)).fetchone()
    day.events = {"rows": spent[0], "calls": spent[1], "refused": spent[2], "first": spent[3], "last": spent[4]}
    runs = conn.execute(
        "SELECT id, job, scheduled_for, started_ts, status, tapped FROM job_runs "
        "WHERE COALESCE(started_ts, scheduled_for) >= ? ORDER BY id DESC LIMIT ?", (since, cap)).fetchall()
    day.job_runs = [{**dict(r), "id": f"job_runs:{r['id']}"} for r in reversed(runs)]
    marks = conn.execute("SELECT id, critic_verdict, decision FROM approvals "
                         "WHERE requested_at >= ? OR decided_at >= ? ORDER BY id DESC LIMIT ?",
                         (since, since, cap)).fetchall()
    day.approvals = [{**dict(r), "id": f"approvals:{r['id']}"} for r in reversed(marks)]
    day.jobs = {j.name: {"grace_min": j.catch_up_grace_min, "connector": j.connector, "live": j.name in live}
                for j in jobs}
    for name in (n for n, j in day.jobs.items() if j["connector"]):
        row = conn.execute(
            "SELECT MIN(scheduled_for), MAX(id), MAX(CASE WHEN status = 'ok' THEN finished_ts END) "
            "FROM job_runs WHERE job = ?", (name,)).fetchone()
        if row[1] is not None:
            day.sync[name] = {"first": row[0], "id": row[1], "last_ok": row[2]}


def gather(conn: sqlite3.Connection, trace_id: str, *, now: int, knobs: analyst_config.Knobs,
           policy: dict, jobs: list, live: set[str], read: Callable | None = None,
           verify: Callable | None = None, vault: Callable | None = None) -> analyst_rules.Day:
    """The rows of the last `knobs.window_hours`, as `Day`. `Refused` from the audit read propagates."""
    day = analyst_rules.Day(now_ms=now, since_ms=now - knobs.window_hours * 3_600_000, knobs=knobs, policy=policy)
    _decisions(day, trace_id, read or audit_read_mod.audit_read)
    cap = rails_mod.agent_required_positive_int(_NAME_BOUND)
    day.audit_breaks = [str(b)[:cap] for b in (verify or audit_mod.verify_chain)(conn)]
    _vault(day, vault or vault_audit_mod.audit_trail)
    _tables(conn, day, jobs, live)
    return day


def rows_read(day: analyst_rules.Day) -> dict[str, int]:
    """Rows read per log, in `LOGS` order: what the card's 'Rows read' counts."""
    got = {"decisions": len(day.decisions), "vault_audit": len(day.vault), "events": day.events.get("rows", 0),
           "job_runs": len(day.job_runs), "approvals": len(day.approvals)}
    return {log: got[log] for log in LOGS}


def _page_text(found: analyst_rules.Finding) -> str:
    shown = ", ".join(found.evidence[:3]) + (f" and {len(found.evidence) - 3} more" if len(found.evidence) > 3 else "")
    return f"{found.what}\nRows: {shown}\n{found.suggested_action}\nOpen Agents > The analyst."


def _already_paged(conn: sqlite3.Connection, found: analyst_rules.Finding, since: int) -> bool:
    return conn.execute("SELECT 1 FROM analyst_findings WHERE rule = ? AND evidence = ? AND page = 'sent' "
                        "AND created_ms >= ?", (found.rule, json.dumps(sorted(found.evidence)), since)
                        ).fetchone() is not None


def _page(conn: sqlite3.Connection, found: list[analyst_rules.Finding], rowids: list[int], *,
          now: int, knobs, send, trace_id: str, timeout_s: float) -> dict[int, str]:
    """What happened to each critical's page, by its index in `found`. Highest priority first, then in order.

    Each critical's row is written and committed as its outcome is decided, so a death mid-page leaves the
    sent pages `sent` and the next run's cap and repeat check count honestly."""
    since = now - knobs.window_hours * 3_600_000
    sent = conn.execute("SELECT COUNT(*) FROM analyst_findings WHERE page = 'sent' AND created_ms >= ?",
                        (since,)).fetchone()[0]
    out: dict[int, str] = {}
    where, trouble = None, ""
    try:
        where = ntfy_mod.target(conn)
    except ntfy_mod.BadTarget as exc:
        trouble = f"failed: {exc}"
    crit = sorted((i for i, f in enumerate(found) if f.tier == "critical" and f.source == "A"),
                  key=lambda i: (-analyst_rules.PAGE_PRIORITY.get(found[i].rule, 4), i))
    for i in crit:
        f = found[i]
        if _already_paged(conn, f, since):
            out[i] = "repeat"
        elif sent >= knobs.pages_per_night:
            out[i] = "capped"
        elif trouble:
            out[i] = trouble
        elif where is None:
            out[i] = "unset"
        else:
            try:
                (send or ntfy_mod.post)(where[0], where[1], _page_text(f), trace_id=trace_id,
                                        timeout_s=timeout_s,
                                        priority=analyst_rules.PAGE_PRIORITY.get(f.rule, 4),
                                        title="OpenAssist analyst: critical")
                out[i], sent = "sent", sent + 1
            except Exception as exc:                                          # noqa: BLE001
                out[i] = f"failed: {type(exc).__name__}: {exc}"[:240]
        with conn:                                                            # committed now, not at run end
            conn.execute("UPDATE analyst_findings SET page = ? WHERE id = ?", (out[i], rowids[i]))
    return out


def run(conn: sqlite3.Connection, trace_id: str, *, now: int | None = None,
        send: Callable | None = None, read: Callable | None = None, verify: Callable | None = None,
        vault: Callable | None = None, jobs: list | None = None, policy: dict | None = None,
        connected: frozenset[str] | None = None, asker=None) -> str:
    """One run: read the window, apply the rules, ask the model, store the findings, page Phase A's criticals.

    `send`, `read`, `verify`, `vault` and `connected` are a test's seams; `asker` `None` means Phase A only.
    A run that raises is recorded `failed` and the exception propagates."""
    from core.jobs.scheduler import schedule as schedule_mod                       # noqa: PLC0415

    at = clock_ms() if now is None else now
    with conn:
        run_id = conn.execute("INSERT INTO analyst_runs (trace_id, started_ms) VALUES (?, ?)",
                              (trace_id, at)).lastrowid
    try:
        doc = rails_mod.effective()[0] if policy is None else policy
        knobs = analyst_config.load(doc)
        # The page timeout is read once at run start, so a file that drops it fails this run loudly rather
        # than folding into per-row "failed" pages under an "ok" run.
        alert_timeout_s = float(rails_mod.agent_required_positive_int(_ALERT_BOUND))
        jobs = schedule_mod.load_jobs() if jobs is None else jobs
        live = {j.name for j in schedule_mod.running_jobs(jobs, connected=connected) if j.enabled}
        day = gather(conn, trace_id, now=at, knobs=knobs, policy=doc, jobs=jobs, live=live, read=read,
                     verify=verify, vault=vault)
        found = analyst_rules.apply(day)
        phase = analyst_b.find(analyst_b.digests(day, conn, knobs), found, asker,
                                rows_max=knobs.model_rows_max)
        found += phase.kept
        counts = rows_read(day)
        with conn:                                                            # findings first, all NULL-paged ...
            rowids = [conn.execute(
                "INSERT INTO analyst_findings (run_id, rule, what, evidence, tier, suggested_action, source, "
                "page, created_ms) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?)",
                (run_id, f.rule, f.what, json.dumps(sorted(f.evidence)), f.tier, f.suggested_action, f.source,
                 at)).lastrowid for f in found]
        pages = _page(conn, found, rowids, now=at, knobs=knobs, send=send, trace_id=trace_id,
                      timeout_s=alert_timeout_s)
        sent = sum(1 for p in pages.values() if p == "sent")
        with conn:                                                            # ... so a death mid-page counts honestly
            conn.execute("UPDATE analyst_runs SET state = 'ok', finished_ms = ?, rows_read = ?, pages_sent = ?, "
                         "model = ?, phase_b = ?, b_kept = ?, b_lowered = ? WHERE id = ?",
                         (clock_ms() if now is None else at, json.dumps(counts), sent, getattr(asker, "model", None),
                          phase.state, len(phase.kept), phase.lowered, run_id))
            conn.execute("INSERT INTO analyst_heartbeat (id, beat_ms, run_id) VALUES (1, ?, ?) ON CONFLICT(id) "
                         "DO UPDATE SET beat_ms = excluded.beat_ms, run_id = excluded.run_id", (at, run_id))
    except Exception as exc:
        with conn:
            conn.execute("UPDATE analyst_runs SET state = 'failed', finished_ms = ?, error = ? WHERE id = ?",
                         (clock_ms(), f"{type(exc).__name__}: {exc}"[:240], run_id))
        raise
    crit = sum(1 for f in found if f.tier == "critical")
    model = (f"the model kept {len(phase.kept)} and lowered {phase.lowered}" if phase.state == "ok"
             else "Phase A only")
    return (f"{len(found)} finding(s), {crit} critical, {sent} page(s) sent; "
            f"{sum(counts.values())} rows read from {len(LOGS)} logs; {model}")

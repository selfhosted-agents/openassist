"""The durable queue: one row per scheduled occurrence.

`UNIQUE (job, scheduled_for)` carries the correctness argument: the tick recomputes what is due every
few seconds, and `claim()` either wins the row or finds it taken, so a tick is idempotent. A slept-through
occurrence gets a `skipped` row with a reason rather than silence.
"""

from __future__ import annotations

import sqlite3

from core.types import now_ms
import os
from core import profile, runtime
from core.runs import notices
from core.jobs.scheduler import honest
from core.security import jobledger

__all__ = ["BUDGET_SLACK_S", "budget_s", "claim", "finish", "finish_running", "record_failed", "record_ok", "record_skip", "state_of", "recent", "running_rows",
           "pending_count", "start_now"]

#: What an occurrence is given beyond its attempts' own wall clocks: the sentinel's asks (`daemon.MINT_RETRY_WAITS_S`) and the row's writes.
BUDGET_SLACK_S = 600.0


def budget_s(attempt_s: float, attempts: int) -> float:
    """The longest an occurrence may take: its attempts, each `attempt_s` long (`Job.attempt_s`), and the slack. Past it a row is stale by construction
    (`refuse_if_live`), and past it with no beat the loop is wedged (`selfwatch.wedged_after_s`)."""
    return attempt_s * max(1, attempts) + BUDGET_SLACK_S


#: `blocked` is a builtin job that could not get a local model: settled like a skip, never retried.
TERMINAL = ("ok", "failed", "skipped", "deferred", "needs_approval", "cancelled", "blocked")


def refuse_if_live(conn: sqlite3.Connection, job) -> None:
    """The one-at-a-time name guard, shared by every human caller.

    Run-now mints its occurrence from the clock, so the unique constraint cannot see a second press; a job
    already running is refused by name, with the row it would have raced. The clock's tick is not refused:
    it claims by (job, scheduled_for), and a press overlapping a tick is duplicate work, not a crash.

    A `running` row whose process died, or a `queued` one nobody sweeps, is stale past the job's wall-clock
    budget: fail it and carry on.
    """
    live = conn.execute(
        "SELECT id, started_ts, status FROM job_runs WHERE job = ? "
        "AND status IN ('queued', 'running') "
        "ORDER BY started_ts DESC LIMIT 1", (job.name,)).fetchone()
    if live is None:
        return
    # Different reasons: the Automation screen shows this, and a queued row never had a process holding it.
    budget_ms = int(budget_s(job.attempt_s(), job.max_attempts) * 1000)
    age_ms = now_ms() - int(live["started_ts"] or 0)
    if age_ms > budget_ms:
        waited = age_ms // 60_000
        finish(conn, int(live["id"]), "failed",
               reason=(f"stale: queued {waited} min ago and no clock ever picked it "
                       f"up — the process that runs jobs is not answering")
               if live["status"] == "queued" else
               (f"stale: still marked running {waited} min after its wall-clock "
                f"budget — the process that held it is gone"))
        return
    raise RuntimeError(
        f"{job.name} is {live['status']} now (occurrence {live['id']}) — a "
        f"second start would race it over the same notes; wait for it to finish")


def start_now(conn: sqlite3.Connection, name: str, *,
             tapped: bool) -> tuple[int, int]:
    """Run one scheduled job NOW, once: the single implementation of "run it now".

    A manual run is its own occurrence, stamped now, so it never consumes a scheduled slot. `tapped` has no
    default: the human callers (Run-now in `core/api/v1/owner.py`, an approved card in
    `core/api/v1/approvals.py`, notes re-curate in `core/api/v1/notes.py`) pass `True`; a model caller must
    pass `False`. SECURITY: the press is recorded in the console's ledger (`core.security.jobledger`), never
    trusted from the agent-writable row.

    No child, no thread: the row is claimed `queued` here and the clock sweeps it. The connection is the
    caller's. Raises `LookupError` for an unknown job and `RuntimeError` when already claimed.
    """
    from core.jobs.scheduler.schedule import running_jobs
    from core.types import now_ms as _now

    # The running schedule: a connector job whose connector is not connected cannot be pressed.
    jobs = running_jobs()
    job = next((j for j in jobs if j.name == name), None)
    if job is None:
        known = ", ".join(sorted(j.name for j in jobs))
        raise LookupError(f"no job named {name!r} in the schedule. These exist: {known}")

    # One at a time: the shared guard refuses a second press the same way for every caller.
    refuse_if_live(conn, job)
    scheduled_for = _now()
    # Nobody to sweep it is a refusal, not a queue: without a clock the press would answer `started: true`
    # and nothing would happen.
    if not _a_clock_is_watching():
        raise RuntimeError(
            "there is no clock running against this database, so a queued job would "
            "never be picked up — set OPENASSIST_SCHEDULER on this instance")

    job_run_id = claim(conn, job.name, scheduled_for, queued=True, tapped=tapped,
                        exclusive=True)
    if job_run_id is None:
        raise RuntimeError(f"{job.name} is already running — a second start would race it")

    # No child: the row IS the request, and the clock sweeps queued rows at the top of its tick.
    _kick_the_clock()
    return job_run_id, scheduled_for


def _a_clock_is_watching() -> bool:
    """Is there a process that will sweep a queued row? The clock is the console's, so this instance's own
    setting is the whole answer. Read from the raw environment, not `profile.active()`, which publishes
    into `os.environ` and is wrong for something callable from anywhere."""

    return os.environ.get("OPENASSIST_SCHEDULER", "").strip().lower() in profile._TRUE


def _kick_the_clock() -> None:
    """Ask the clock to wake up now rather than at its next tick. Best effort.

    The clock is a child process of this one (`core.cli.childprocs`), so `runtime.kick_scheduler_child()`
    signals the `Popen` handle this process holds, never a bare pid. A no-op when this process started no
    scheduler: the row waits for the sweep.
    """
    runtime.kick_scheduler_child()


def claim(conn: sqlite3.Connection, job: str, scheduled_for: int, *,
          queued: bool = False, tapped: bool = False,
          exclusive: bool = False) -> int | None:
    """Take ownership of one occurrence, or return None if it is already taken.

    The INSERT is the lock: of two racing claims exactly one succeeds. `exclusive` (run-now) also yields
    None while the job has a queued/running row, checked in the INSERT's own WHERE. `queued` claims without
    starting (a press; the sweep runs it), and `tapped` rides on the row across that handover.
    """
    # SECURITY: the row is a reference, not a proof: the agent can write this table. What the console did is
    # in its ledger (`core.security.jobledger`): a single-use press for a queued row, a claim for the clock's.
    if queued:
        try:
            jobledger.press(job, scheduled_for, tapped)
        except OSError as err:
            raise RuntimeError(f"the console could not record the press, so {job} was not queued: {err}") from err
    try:
        with conn:
            cursor = conn.execute(
                "INSERT INTO job_runs (job, scheduled_for, started_ts, status, attempt, "
                "tapped) SELECT ?, ?, ?, ?, 1, ? WHERE ? = 0 OR NOT EXISTS (SELECT 1 "
                "FROM job_runs WHERE job = ? AND status IN ('queued', 'running'))",
                (job, scheduled_for, now_ms(), "queued" if queued else "running",
                 1 if tapped else 0, 1 if exclusive else 0, job),
            )
        taken = int(cursor.lastrowid) if cursor.rowcount else None
    except sqlite3.IntegrityError:
        taken = None
    if taken is None and queued:
        jobledger.unpress(job, scheduled_for)
    elif taken is not None and not queued and not jobledger.claim(job, scheduled_for, taken):
        # A row the ledger has no claim for is one the next tick deletes and runs again, so an occurrence whose claim could not be written is not taken.
        drop_unclaimed(conn, taken)
        return None
    return taken


def attach_trace(conn: sqlite3.Connection, job_run_id: int, trace_id: str) -> None:
    """Link the occurrence to its run BEFORE the work starts, so a crash mid-job leaves a `trace_id` that
    recovery can resume from."""
    with conn:
        conn.execute("UPDATE job_runs SET trace_id = ? WHERE id = ?", (trace_id, job_run_id))


def retry(conn: sqlite3.Connection, job_run_id: int, max_attempts: int) -> bool:
    """Re-open a failed occurrence for another attempt, if it has any left. Called by `daemon.run_job`.

    The count lives in the row: a retry cap held in the process the failure restarts reads zero every time.
    `attempt` is incremented in the transaction that reopens the row.
    """
    row = conn.execute(
        "SELECT attempt, status FROM job_runs WHERE id = ?", (job_run_id,)
    ).fetchone()
    if row is None or row["status"] != "failed" or int(row["attempt"]) >= max_attempts:
        return False
    with conn:
        conn.execute(
            "UPDATE job_runs SET status = 'running', attempt = attempt + 1, "
            "started_ts = ?, finished_ts = NULL WHERE id = ?",
            (now_ms(), job_run_id),
        )
    return True


def _told(conn: sqlite3.Connection, where: str, value) -> None:
    """A failed occurrence is told to the owner (`notices.tell_owner`), once per job per day: a built-in job delivers to no Today card."""
    for row in conn.execute(f"SELECT job, reason, trace_id FROM job_runs WHERE {where} AND status = 'failed'", (value,)).fetchall():
        notices.tell_owner(conn, f"job:{row['job']}", f"{row['job']} (scheduled job)", row["reason"] or "it failed and said nothing more",
                           where=f"/activity/{row['trace_id']}" if row["trace_id"] else "/tasks")


def finish(conn: sqlite3.Connection, job_run_id: int, status: str, *,
           trace_id: str | None = None, reason: str | None = None) -> None:
    with conn:
        conn.execute(
            "UPDATE job_runs SET status = ?, finished_ts = ?, "
            "trace_id = COALESCE(?, trace_id), reason = ? WHERE id = ?",
            (status, now_ms(), trace_id, reason, job_run_id),
        )
        _told(conn, "id = ?", job_run_id)


def finish_running(conn: sqlite3.Connection, job_run_id: int, status: str, *, trace_id: str | None = None, reason: str | None = None) -> bool:
    """`finish`, only for an occurrence still `running`: the ending of one the daemon did not run itself (`daemon._the_occurrence_ended`), which may be told twice
    and must not write over a row someone settled in between (a press that failed it as stale, a second report). True when this call closed it."""
    with conn:
        closed = conn.execute(
            "UPDATE job_runs SET status = ?, finished_ts = ?, trace_id = COALESCE(?, trace_id), reason = ? WHERE id = ? AND status = 'running'",
            (status, now_ms(), trace_id, reason, job_run_id))
        if closed.rowcount:
            _told(conn, "id = ?", job_run_id)
    return closed.rowcount > 0


def finish_resumed(conn: sqlite3.Connection, trace_id: str, outcome_status: str, ok: bool,
                   reason: str | None, *, commit: bool = True) -> bool:
    """Close the occurrence a RESUMED run belonged to. True when a row was closed.

    A job paused at an irreversible action ends `needs_approval`; when the owner approves and `resume_run`
    finishes the run, this writes the run's outcome back to `job_runs`. A run that paused again leaves the
    row as it is. A stop reads `cancelled`, never `failed` (the one status the daemon retries).

    `commit=False` writes inside the caller's open transaction (`approvals.close_paused_run`) and commits
    nothing: sqlite3 has no nested transaction.
    """
    if outcome_status == "needs_approval":
        return False
    if outcome_status == "cancelled":
        status = "cancelled"
    elif outcome_status in ("refused", "error"):
        status = "failed"
    else:
        status = "ok" if ok else "failed"
        if status == "ok" and (said := honest.unfinished(conn, trace_id, reason)):    # the same `ok` as a run that was never paused (`honest`)
            status, reason = honest.UNFINISHED, said
    close = ("UPDATE job_runs SET status = ?, finished_ts = ?, reason = ? "
             "WHERE trace_id = ? AND status = 'needs_approval'",
             (status, now_ms(), (reason or outcome_status)[:500], trace_id))
    if not commit:
        closed = conn.execute(*close).rowcount > 0
        if closed:
            _told(conn, "trace_id = ?", trace_id)
        return closed
    with conn:
        cursor = conn.execute(*close)
        if cursor.rowcount:
            _told(conn, "trace_id = ?", trace_id)
    return cursor.rowcount > 0


def close_parked_occurrences(conn: sqlite3.Connection, job: str, *, reason: str) -> int:
    """Close the occurrences a TASK:run card parked. Returns how many.

    A manual-approve task files one card, but each daily occurrence finishes `needs_approval` with no trace,
    so `finish_resumed` can never match them. Closed as `skipped`: approving the card starts a NEW
    occurrence, so these did not run. Matched by name and absent trace together: a paused occurrence has a
    trace and belongs to `finish_resumed`.
    """
    with conn:
        cursor = conn.execute(
            "UPDATE job_runs SET status = 'skipped', finished_ts = ?, reason = ? "
            "WHERE job = ? AND status = 'needs_approval' AND trace_id IS NULL",
            (now_ms(), reason[:500], job))
    return int(cursor.rowcount or 0)


def record_skip(conn: sqlite3.Connection, job: str, scheduled_for: int, reason: str,
                status: str = "skipped") -> int | None:
    """Write down that an occurrence did not run, and why, so the history can say so."""
    try:
        with conn:
            cursor = conn.execute(
                "INSERT INTO job_runs (job, scheduled_for, started_ts, finished_ts, "
                "status, attempt, reason) VALUES (?, ?, ?, ?, ?, 0, ?)",
                (job, scheduled_for, now_ms(), now_ms(), status, reason),
            )
        taken = int(cursor.lastrowid)
        if not jobledger.claim(job, scheduled_for, taken):   # the clock's own record of the occurrence and its row, so the tick does not read the row as one the agent wrote
            drop_unclaimed(conn, taken)
            return None
        return taken
    except sqlite3.IntegrityError:
        return None


def record_failed(conn: sqlite3.Connection, job: str, reason: str, *, trace_id: str) -> int | None:
    """A failed run the clock never claimed (the gap step's flush), written as the occurrence it was:
    Today's "While you were away" counts from `job_runs`, not `runs`."""
    at = now_ms()
    try:
        with conn:
            cursor = conn.execute(
                "INSERT INTO job_runs (job, scheduled_for, started_ts, finished_ts, trace_id, "
                "status, attempt, reason) VALUES (?, ?, ?, ?, ?, 'failed', 1, ?)",
                (job, at, at, at, trace_id, reason))
            _told(conn, "id = ?", cursor.lastrowid)
        return int(cursor.lastrowid)
    except sqlite3.IntegrityError:
        return None


def record_ok(conn: sqlite3.Connection, job: str, reason: str, *, trace_id: str) -> int | None:
    """A run the clock never claimed that worked, written as the occurrence it was: what ends a `record_failed` row's reading as the job's last word (the memory-search check
    reads the newest row). Stamped after the job's newest row, so it is always the one read."""
    newest = conn.execute("SELECT MAX(scheduled_for) FROM job_runs WHERE job = ?", (job,)).fetchone()[0] or 0
    at = max(now_ms(), int(newest) + 1)
    try:
        with conn:
            cursor = conn.execute(
                "INSERT INTO job_runs (job, scheduled_for, started_ts, finished_ts, trace_id, "
                "status, attempt, reason) VALUES (?, ?, ?, ?, ?, 'ok', 1, ?)",
                (job, at, at, at, trace_id, reason))
        return int(cursor.lastrowid)
    except sqlite3.IntegrityError:
        return None


def state_of(conn: sqlite3.Connection, job: str, scheduled_for: int) -> dict | None:
    row = conn.execute(
        "SELECT id, job, scheduled_for, status, attempt, trace_id, reason "
        "FROM job_runs WHERE job = ? AND scheduled_for = ?",
        (job, scheduled_for),
    ).fetchone()
    return dict(row) if row else None


def running_rows(conn: sqlite3.Connection) -> list[dict]:
    """Occurrences still marked running — which, at daemon start, means the previous
    daemon died holding them."""
    rows = conn.execute(
        "SELECT id, job, scheduled_for, started_ts, status, attempt, trace_id, reason "
        "FROM job_runs WHERE status = 'running' ORDER BY scheduled_for"
    ).fetchall()
    return [dict(r) for r in rows]


def recent(conn: sqlite3.Connection, limit: int = 20, job: str | None = None) -> list[dict]:
    sql = ("SELECT id, job, scheduled_for, started_ts, finished_ts, status, attempt, "
           "trace_id, reason FROM job_runs ")
    params: list = []
    if job:
        sql += "WHERE job = ? "
        params.append(job)
    sql += "ORDER BY scheduled_for DESC, id DESC LIMIT ?"
    params.append(max(1, limit))
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def last_outcome(conn: sqlite3.Connection, job: str) -> dict | None:
    rows = recent(conn, limit=1, job=job)
    return rows[0] if rows else None


def pending_count(conn: sqlite3.Connection) -> int:
    row = conn.execute(
        "SELECT COUNT(*) FROM job_runs WHERE status IN ('queued', 'running')"
    ).fetchone()
    return int(row[0])


def since(conn: sqlite3.Connection, since_ms: int) -> list[dict]:
    """Everything the scheduler did in a period — the briefing's raw material."""
    rows = conn.execute(
        "SELECT id, job, scheduled_for, started_ts, finished_ts, status, attempt, "
        "trace_id, reason FROM job_runs WHERE scheduled_for >= ? ORDER BY scheduled_for",
        (since_ms,),
    ).fetchall()
    return [dict(r) for r in rows]


def queued(conn: sqlite3.Connection) -> list[dict]:
    """Occurrences somebody pressed and nobody has run yet, oldest first.

    SECURITY: `vouched` says the console's ledger holds an unspent press (`core.security.jobledger`); the
    sweep drops a row not vouched for, and `tapped` is the press's bit, never the agent-writable row's."""
    rows = conn.execute(
        "SELECT id, job, scheduled_for FROM job_runs WHERE status = 'queued' "
        "ORDER BY scheduled_for ASC, id ASC").fetchall()
    out = []
    for row in rows:
        found = dict(row)
        tapped = jobledger.pressed(found["job"], found["scheduled_for"])
        found["tapped"], found["vouched"] = bool(tapped), tapped is not None
        out.append(found)
    return out


def drop_unclaimed(conn: sqlite3.Connection, job_run_id: int) -> None:
    """Delete a row the clock never claimed (`jobledger.claimed` is False for it): something else wrote it, and it does not stand for its occurrence."""
    with conn:
        conn.execute("DELETE FROM job_runs WHERE id = ?", (job_run_id,))


def mark_running(conn: sqlite3.Connection, job_run_id: int) -> None:
    """Take a queued occurrence off the queue and onto the clock's plate."""
    with conn:
        conn.execute(
            "UPDATE job_runs SET status = 'running', started_ts = ? "
            "WHERE id = ? AND status = 'queued'", (now_ms(), job_run_id))

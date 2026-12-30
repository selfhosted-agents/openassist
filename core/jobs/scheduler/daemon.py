"""The daemon: the thing that makes OpenAssist act without being asked.

It runs in the console (`openassist serve`, `core.cli.childprocs`' "scheduler" child) or on a bare host,
never in the room. The clock decides what is due; the room runs the occurrence, pushed over
`core.cell.api`'s `/job` under a capability this process mints. SECURITY: everything goes through
`core.agent.loop.run.execute_task`; a job with its own path would skip the router, the caps and the gateway.

- Serial, never concurrent: one job at a time.
- The pause parks when nobody is awake: the sentinel parks a plugin tool's Ask for the owner and the run
  finishes `ok` (docs/specs/park-resume.md); anything else that would ask is refused. It cannot self-approve.
- It starts nothing a human would not: a `manual_approve` job files its card and waits for the tap.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import signal
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from core.clients import cell as cell_client
from core.db import migrate as migrations
from core.jobs import builtin as builtin_mod
from core.jobs import fileindex as fileindex_mod
from core.jobs import spacewatch as spacewatch_mod
from core.security import audit as audit_mod
from core.security import jobledger
from core.security import turn as turn_mod
from core.security import gateway_client
from core.security.gateway_client import TASK_LEG_PREFIX
from core.jobs.scheduler import liveness
from core.jobs.scheduler import queue as queue_mod
from core.jobs.scheduler import reminder as reminder_mod
from core.jobs.scheduler import script as script_mod
from core.jobs.scheduler.schedule import Job, born_at, load_jobs, occurrences_due, ran_already, refuse_broken_knobs, running_jobs

#: "the caller said nothing", told apart from an explicit `None` ("no anchor exists"): say nothing and the
#: stored pulse is read, say `None` and the grace stands alone.
_UNSET = -1
from core.types import Caps, new_id, now_ms
from core.proposals import proposals as proposals_mod
from core.jobs.scheduler import honest as honest_mod
from core.jobs.scheduler.outcomes import NOT_REACHED, NOT_STARTED, PAST_ITS_BUDGET, STILL_RUNNING, STOPPED  # the sentences, and the codes the Tasks list reads them as, are `outcomes`
from core.jobs.scheduler.loopport import Loop
from core.runs import cancel as cancel_mod

__all__ = ["Daemon", "Loop", "run_job", "tick", "recover", "run_watch_step", "run_index_step"]

DEFAULT_TICK_S = 20.0

#: How long the first pass waits for what a run reaches (`core.jobs.scheduler.ready`), asked this often. Past it
#: the pass runs anyway: a stack that never comes up must not keep the in-process jobs from running.
READY_PATIENCE_S = 180.0
READY_POLL_S = 2.0

#: How long a run waits before asking again when the sentinel could not be asked (`turn_mod.MintUnavailable`:
#: nothing ran, so it is safe), whatever the job's `max_attempts`. A real refusal is never asked again.
MINT_RETRY_WAITS_S = (10.0, 30.0, 90.0)



@dataclass
class JobResult:
    job: str
    scheduled_for: int
    status: str
    trace_id: str | None = None
    reason: str = ""
    # Whether a second attempt could go differently: a FAULT can (a model server not up, a feed timeout); a
    # REFUSAL cannot, since re-running re-makes the same decision. Only the retry loop reads this.
    retryable: bool = True
    #: The run stopped because the sentinel could not be asked (`MintUnavailable`): nothing ran, and it is retried a few times beyond the job's own attempts.
    transient: bool = False


#: The one occurrence status a second attempt is offered for. `deferred` means the owner's share is thin,
#: `needs_approval` is parked at a tap (a re-run would ask a sleeping human twice), and `skipped` and
#: `cancelled` were never attempted.
RETRYABLE_STATUS = "failed"


async def _first_of(stop: asyncio.Event, kicked: asyncio.Event, *, timeout: float) -> None:
    """Wait for either event, or the timeout. Clears the kick on the way out."""
    waiters = [asyncio.ensure_future(stop.wait()), asyncio.ensure_future(kicked.wait())]
    try:
        await asyncio.wait(waiters, timeout=timeout,
                           return_when=asyncio.FIRST_COMPLETED)
    finally:
        for waiter in waiters:
            waiter.cancel()
        kicked.clear()


async def _run_what_was_pressed(conn, jobs, say, pulse: Callable[[], object] | None = None, *, loop: Loop) -> list[JobResult]:
    """Run the occurrences somebody queued by hand, oldest first, with a `pulse` after each."""

    done: list[JobResult] = []
    for row in queue_mod.queued(conn):
        if not row["vouched"]:
            # A queued row the console did not write: the agent can write this table. Not run, whoever it says tapped it.
            queue_mod.finish(conn, int(row["id"]), "failed", reason="this occurrence was not queued by the console, so it was not run")
            say(f"  dropped {row['job']}: queued by something other than the console")
            continue
        job = next((j for j in jobs if j.name == row["job"]), None)
        if job is None:
            # `jobs` is the RUNNING schedule, which omits a job whose connector dropped. Ask the full
            # schedule: gated is not gone, and nothing was attempted.
            known = next((j for j in load_jobs() if j.name == row["job"]), None)
            if known is not None and known.connector:
                reason = f"its connector ({known.connector}) is not connected; not run"
                queue_mod.finish(conn, int(row["id"]), "skipped", reason=reason)
                say(f"  skipped {row['job']}: {reason}")
            else:
                queue_mod.finish(conn, int(row["id"]), "failed",
                                 reason="this job is no longer in the schedule")
                say(f"  dropped {row['job']}: queued, then the job left the schedule")
            continue
        # THE PRESS IS SPENT HERE, once: a row the agent put back to `queued` has no press left, and one it inserted never had one.
        tapped = jobledger.spend(row["job"], int(row["scheduled_for"]), run=int(row["id"]))
        if tapped is None:
            queue_mod.finish(conn, int(row["id"]), "failed", reason="this occurrence had no press left, so it was not run")
            say(f"  dropped {row['job']}: no press left for it")
            continue
        queue_mod.mark_running(conn, int(row["id"]))
        say(f"  running {job.name} (pressed)")
        done.append(await run_job(conn, job, int(row["scheduled_for"]),
                                  job_run_id=int(row["id"]), log=say,
                                  tapped=tapped, pulse=pulse, loop=loop))
        if pulse is not None:
            pulse()
    return done


async def run_job(conn: sqlite3.Connection, job: Job, scheduled_for: int, *,
                  job_run_id: int, on_event=None, log=None,
                  tapped: bool = False, pulse: Callable[[], object] | None = None, loop: Loop) -> JobResult:
    """Execute one occurrence through the run pipeline, up to `max_attempts` times. `loop` is the pipeline
    (`core.agent.loop.bootstrap.SCHEDULER_LOOP`), handed in because the loop sits above this package.

    The retry is the daemon's. Two bounds keep it from becoming a crashloop: the counter is durable
    (`job_runs.attempt`, incremented in `queue.retry`'s own transaction, never in process memory), and
    every attempt is capped by `job.to_caps()`. Builtin passes are driven by what is still pending, so a
    retry picks up what is left; acts that must never happen twice pause and end `needs_approval`, which
    `RETRYABLE_STATUS` excludes. Raising a job above one attempt is a reviewed diff in `config/schedule.json`.
    `pulse` (`Daemon._pulse`, which does not raise) is called between attempts so the self-watch
    (`selfwatch.py`) does not read a long retry as a loop that did not come back. `recover` does not join
    in: a row a dead daemon left resumes from its checkpoint or is failed.
    """

    say = log or (lambda _msg: None)

    # Everything below runs marked unattended for this job, retries included. SECURITY: `proposals.accept()`
    # refuses while it is set, so a job can never authorise its own proposal.
    with proposals_mod.unattended(job.name):
        while True:
            result = await _run_job_inner(conn, job, scheduled_for, job_run_id=job_run_id,
                                          on_event=on_event, log=log, tapped=tapped, loop=loop)
            if result.status != RETRYABLE_STATUS or not result.retryable:
                return result
            if not queue_mod.retry(conn, job_run_id, job.max_attempts + (len(MINT_RETRY_WAITS_S) if result.transient else 0)):
                # Out of attempts: `_run_job_inner` already finished the row `failed` with this reason.
                return result
            if result.transient:
                # NOTHING RAN, so a pause costs nothing and the sentinel may be up by then (a stack still starting): the wait grows with the attempt this row is on.
                done = int((queue_mod.state_of(conn, job.name, scheduled_for) or {}).get("attempt", 2)) - 1
                await asyncio.sleep(MINT_RETRY_WAITS_S[min(max(done - 1, 0), len(MINT_RETRY_WAITS_S) - 1)])
            state = queue_mod.state_of(conn, job.name, scheduled_for) or {}
            say(f"  retrying {job.name} (attempt {state.get('attempt', '?')} of "
                f"{job.max_attempts}): {result.reason}")
            if pulse is not None:
                pulse()


async def _run_job_inner(conn: sqlite3.Connection, job: Job, scheduled_for: int, *,
                         job_run_id: int, on_event=None, log=None,
                         tapped: bool = False, loop: Loop) -> JobResult:
    from core.jobs.builtin import handler_for

    say = log or (lambda _msg: None)

    # A reminder runs no agent, so no gate below has anything to guard: its words are the run's output.
    # Ahead of the manual gate; it reaches no model, capability or sentinel (`core.jobs.scheduler.reminder`).
    if job.kind == "reminder":
        trace_id = reminder_mod.deliver(conn, job)
        queue_mod.attach_trace(conn, job_run_id, trace_id)
        queue_mod.finish(conn, job_run_id, "ok", trace_id=trace_id)
        say(f"  ok {job.name}  reminder  trace={trace_id}")
        return JobResult(job.name, scheduled_for, "ok", trace_id)
    # A script runs in the runner with no model (`core.jobs.scheduler.script`). Never retried: part of it may have run.
    if job.kind == "script":
        status, trace_id, reason = script_mod.run(conn, job, job_run_id)
        if status == "failed" and trace_id:
            reason += script_mod.after_failure(conn, job, job_run_id)
        queue_mod.finish(conn, job_run_id, status, trace_id=trace_id, reason=reason)
        say(f"  {status} {job.name}  script  trace={trace_id}")
        return JobResult(job.name, scheduled_for, status, trace_id, reason, retryable=False)

    # THE MANUAL GATE, first: the clock files ONE card (deduped on the pending row) with the task's
    # instructions verbatim, and approving it runs the task. `tapped` says the tap already happened, or the
    # approve path would re-enter the gate forever. `queue.start_now`'s human callers pass `tapped=True`; a
    # model caller must pass `tapped=False`, so it never inherits a human's bypass.
    if job.manual_approve and not tapped:
        audit_mod.file_task_run(conn, job=job)
        reason = "waiting for your tap — the card is in Approvals"
        queue_mod.finish(conn, job_run_id, "needs_approval", reason=reason)
        return JobResult(job.name, scheduled_for, "needs_approval", reason=reason)

    # What bounds a job is its caps, the manual gate above and, on a metered provider, the daily budget
    # `core/security/admission` enforces. `deferred` stays a queue status for rows that carry it.

    handler = handler_for(job.handler)
    if handler is not None:
        try:
            # The occurrence's own id goes down with it, so a job reporting on the schedule does not report
            # itself as unfinished. Every handler runs in this process; `curate` and the analyst ask the
            # background role's model (`core.jobs.asker`) and are `blocked` without one.
            # `tapped` goes down too: `run_curate_job` reads it.
            built = handler(conn, job, job_run_id=job_run_id, tapped=tapped)
            # A builtin may be async (the research sweep awaits `execute_task`). Awaited here: a handler
            # wrapping itself in `asyncio.run` would nest an event loop and raise.
            if inspect.isawaitable(built):
                built = await built
        except Exception as exc:
            # A refused mint is a sentence for the Runs column (the class and the trace id are for the log): nothing ran, and the next time it is due it runs.
            say(f"  failed {job.name}: {type(exc).__name__}: {exc}")
            reason = (NOT_REACHED if isinstance(exc, turn_mod.MintUnavailable) else NOT_STARTED if isinstance(exc, turn_mod.MintRefused)
                      else f"{type(exc).__name__}: {exc}")
            queue_mod.finish(conn, job_run_id, "failed", reason=reason)
            return JobResult(job.name, scheduled_for, "failed", reason=reason, transient=isinstance(exc, turn_mod.MintUnavailable))
        queue_mod.finish(conn, job_run_id, built.status, trace_id=built.trace_id,
                         reason=built.detail or None)
        say(f"  {built.status} {job.name}  trace={built.trace_id}  {built.detail}")
        return JobResult(job.name, scheduled_for, built.status, built.trace_id, built.detail)

    # Allocated before the run, so the queue row points at the trace and a crash mid-job is recoverable.
    # SECURITY: a task's occurrence is named `task-leg:<id>` (docs/specs/park-resume.md): the sentinel mints a
    # task's capability only for a trace so named, and honours a tap only for a call it parked.
    trace_id = f"{TASK_LEG_PREFIX}{new_id()}"
    queue_mod.attach_trace(conn, job_run_id, trace_id)

    try:
        # Keyword fields rather than a `RunRequest`: `core.jobs.scheduler` may not import the loop's type
        # (`loopport.Loop`).
        outcome = await loop.execute_task(
            conn,
            on_event=on_event,
            text=job.task,
            ns=job.ns,
            tier=job.tier,
            provider=job.pick,
            caps=job.to_caps(),
            job=job.name,
            # The launch site for every clock-driven run. A pause here would ask an empty room, so the
            # gateway refuses instead and the run goes on. The job's own asks-first checkbox is a different
            # stop: it files a card and ends `needs_approval` before any run exists.
            unattended=True,
            trace_id=trace_id,
            # The router's own rule (`policy-no-cloud`) does the pinning; choosing a namespace and tier does
            # not (`cheap` maps to a cloud model).
            allow_cloud=job.allow_cloud,
            memory=job.memory,
            memory_k=job.memory_k,
        )
    except Exception as exc:  # a broken job must not take the daemon with it
        reason = (NOT_REACHED if isinstance(exc, turn_mod.MintUnavailable) else NOT_STARTED if isinstance(exc, turn_mod.MintRefused)
                  else f"{type(exc).__name__}: {exc}")
        say(f"  failed {job.name}: {type(exc).__name__}: {exc}")
        _file_what_the_run_parked(conn, say)
        queue_mod.finish(conn, job_run_id, "failed", reason=reason)
        return JobResult(job.name, scheduled_for, "failed", reason=reason, transient=isinstance(exc, turn_mod.MintUnavailable))
    _file_what_the_run_parked(conn, say)

    # `cancelled` is the owner's stop: neither a fault nor a run again (`RETRYABLE_STATUS` is `failed` alone).
    status = {
        "needs_approval": "needs_approval",
        "cancelled": "cancelled",
        "refused": "failed",
        "error": "failed",
    }.get(outcome.status, "ok" if outcome.ok else "failed")

    # One meaning for `reason`: what happened, not only what went wrong. A successful run's own output is
    # the receipt, as on the builtin path; a blank reads as the job having done nothing.
    reason = STOPPED if status == "cancelled" else (outcome.output or outcome.status)[:500]
    # `ok` MEANS IT DID THE WORK, NOT ONLY THAT IT FINISHED (`core.jobs.scheduler.honest`): a run whose every tool failed, or that did and said nothing, is `unfinished`.
    if status == "ok" and (said := honest_mod.unfinished(conn, outcome.trace_id, outcome.output)):
        status, reason = honest_mod.UNFINISHED, said
    queue_mod.finish(conn, job_run_id, status, trace_id=outcome.trace_id, reason=reason or None)
    say(f"  {status} {job.name}  trace={outcome.trace_id}  events={outcome.events}")
    # `abandoned` is the room's process gone mid-run: a re-run may repeat what already happened, so it ends
    # `failed` and the owner decides. `refused` collapses to `failed` for the queue, but unlike an `error`
    # it is not worth another attempt.
    return JobResult(job.name, scheduled_for, status, outcome.trace_id, reason,
                     retryable=outcome.status not in ("refused", "abandoned"))


def _file_what_the_run_parked(conn: sqlite3.Connection, say) -> None:
    """When a task's run is over, every call it parked gets its card before anyone opens Today.

    Cards come from the folds the agent asks for during the run (`/courier/ingest`); a refused or missing fold
    would leave a park cardless until the next chat turn. `sync` is the fold's own step (it reads the
    sentinel's files, which only this side can). Never raises: the next fold files it."""
    from core.security import parks as parks_mod         # lazy: `parks` reaches `core.tools`, which reaches this package

    try:
        parks_mod.sync(conn)
    except Exception as exc:                                              # noqa: BLE001
        say(f"  the parked cards were not filed this pass: {type(exc).__name__}: {exc}")


async def tick(conn: sqlite3.Connection, jobs: list[Job] | None = None, *,
               now: int | None = None, log=None,
               last_beat_ms: int | None = _UNSET,
               pulse: Callable[[], object] | None = None, loop: Loop) -> list[JobResult]:
    """One pass: run what is due, record what was missed. Idempotent by construction.

    `last_beat_ms` is the heartbeat from BEFORE this pass: it lets a job that came due while the machine
    slept run on the first wake. The daemon passes what `beat()` handed back; omitted, the stored pulse is
    read; `None` means no anchor, the grace alone.

    `pulse` is called after each occurrence this pass runs, so the pre-tick heartbeat does not age with it.
    """
    say = log or (lambda _msg: None)
    jobs = running_jobs() if jobs is None else jobs
    moment = now if now is not None else now_ms()
    if last_beat_ms is _UNSET:
        try:
            last_beat_ms = liveness.last_beat(conn)
        except Exception:                                                  # noqa: BLE001
            # No anchor means the grace alone, not a reason to stop scheduling.
            last_beat_ms = None
    results: list[JobResult] = []

    # Presses first: a Run-now claims its occurrence `queued` and the clock runs it here, before the due walk
    # because somebody is waiting, and serially (`start_now` refuses the race by name).
    results.extend(await _run_what_was_pressed(conn, jobs, say, pulse, loop=loop))

    claims = jobledger.read_claims()
    for due in occurrences_due(jobs, moment, last_beat_ms=last_beat_ms):
        if claims is not None and ran_already(due.job, due.scheduled_for, claims.newest(due.job.name)):
            continue  # its zone moved after today's run: this slot is today's again, already taken (`schedule.ran_already`)
        existing = queue_mod.state_of(conn, due.job.name, due.scheduled_for)
        if existing is None and jobledger.claimed(due.job.name, due.scheduled_for) is True:
            continue  # the clock took this occurrence and its row is gone (deleted by something else): the occurrence happened, and does not run again
        if existing is not None:
            if jobledger.claimed(due.job.name, due.scheduled_for) is not False:
                continue  # this occurrence already happened, or is happening
            # SECURITY: the clock does not trust a row it never claimed (`job_runs` is agent-writable, and a
            # planted row would silence a job). Replaced, and the occurrence runs.
            queue_mod.drop_unclaimed(conn, int(existing["id"]))
            say(f"  {due.job.name}: a row for this occurrence was not the clock's; replaced")

        if due.first_since_wake:
            say(f"  {due.job.name}: {due.late_min:.0f} min late, but the scheduler was not "
                f"alive when it came due — running it on this first pass since")

        if not due.within_grace:
            # Genuinely missed while the loop was alive: one recorded skip, never a burst of catch-ups.
            queue_mod.record_skip(conn, due.job.name, due.scheduled_for, due.skip_reason)
            say(f"  skipped {due.job.name}: {due.skip_reason}")
            results.append(JobResult(due.job.name, due.scheduled_for, "skipped",
                                     reason=due.skip_reason))
            continue

        # `tapped=False` named, not left to a default: the clock's own tick.
        job_run_id = queue_mod.claim(conn, due.job.name, due.scheduled_for, tapped=False)
        if job_run_id is None:
            continue  # lost the race to another tick or a manual --now
        say(f"  running {due.job.name} (due {due.late_min:.0f} min ago)")
        results.append(await run_job(conn, due.job, due.scheduled_for,
                                     job_run_id=job_run_id, log=log, tapped=False, pulse=pulse, loop=loop))
        if pulse is not None:
            pulse()
    return results


def _what_the_room_made_of_it(conn: sqlite3.Connection, trace_id: str) -> tuple[str, str]:
    """`(queue status, reason)` for an occurrence the console lost while the room ran it.

    A run the room already settled keeps its own ending, read as `run_job` reads it (nothing resumes here),
    so a finished job is not reported "run it again". A run still going, or with no row, is the restart's."""
    ended = conn.execute("SELECT status, output FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
    if ended is not None and ended["status"] not in cancel_mod.UNSETTLED:
        said = (ended["output"] or ended["status"])[:500]
        if ended["status"] in cancel_mod.PARKED:
            return "needs_approval", said
        if ended["status"].startswith("ok"):
            unfinished = honest_mod.unfinished(conn, trace_id, ended["output"])
            return (honest_mod.UNFINISHED, unfinished) if unfinished else ("ok", said)
        if ended["status"] == cancel_mod.STATUS:
            return "cancelled", STOPPED
        return "failed", said
    return "failed", "stopped by a restart, so it did not finish; run it again if you still want it"


#: The cap on following: a room that keeps saying it holds a run is followed only for the occurrence's own
#: budget (`queue.budget_s`). Each followed occurrence's timer lives here until it or the budget ends.
_WATCHES: dict[int, threading.Timer] = {}
_WATCHES_LOCK = threading.Lock()


def _budget_left_s(row, now: int | None = None) -> float:
    """Seconds the occurrence `row` has left of its own budget, from its job's caps (a job no longer in the schedule is held to the default ones). A start in the future is
    no later than now: the agent writes this table, and a date it chose does not buy time."""
    now = now_ms() if now is None else now
    try:
        job = next((j for j in load_jobs() if j.name == row["job"]), None)
    except Exception:                                                 # noqa: BLE001 -- a schedule that will not load leaves the default caps
        job = None
    budget = queue_mod.budget_s(job.attempt_s(), job.max_attempts) if job is not None else queue_mod.budget_s(Caps().max_wall_clock_s, 1)
    started = min(int(row.get("started_ts") or 0), now)
    return budget - (now - started) / 1000


def _stop_following(job_run_id: int) -> None:
    with _WATCHES_LOCK:
        timer = _WATCHES.pop(job_run_id, None)
    if timer is not None:
        timer.cancel()


def stop_watching_budgets() -> None:
    """Cancel every budget timer: a test that has finished with its own."""
    for job_run_id in list(_WATCHES):
        _stop_following(job_run_id)


def _watch_the_budget(job_run_id: int, job: str, trace_id: str, left_s: float, say) -> None:
    """At the end of the occurrence's budget, fail it if it is still `running` (only then: `queue.finish_running`), whatever the room says. The run is the agent's and is
    left to it; the occurrence stops being waited for, and the task's session ends with it as it does when the run does."""

    def over() -> None:
        with _WATCHES_LOCK:
            _WATCHES.pop(job_run_id, None)
        try:
            with contextlib.closing(migrations.connect(migrations.db_path())) as conn:
                closed = queue_mod.finish_running(conn, job_run_id, "failed", trace_id=trace_id, reason=PAST_ITS_BUDGET)
            if closed:
                with contextlib.suppress(Exception):
                    gateway_client.release_grants([f"session:task:{job}:{trace_id}"])
                say(f"  failed {job}  trace={trace_id}  (past its budget, still followed)")
        except Exception as exc:                                      # noqa: BLE001
            say(f"  could not end {job} at its budget: {type(exc).__name__}: {exc}")

    timer = threading.Timer(max(left_s, 0.0), over)
    timer.daemon = True
    timer.name = f"occurrence-budget-{job_run_id}"
    with _WATCHES_LOCK:
        _WATCHES[job_run_id] = timer
    timer.start()


def _the_occurrence_ended(job_run_id: int, job: str, say):
    """The `finish` of an occurrence the clock took back from the agent at boot, as `_run_job_inner` would.

    The room's own row is the ending (`_what_the_room_made_of_it`); a row still going writes nothing. Told
    twice, it settles once: only a `running` row is closed. No retry: the work ran."""

    def finish(conn: sqlite3.Connection, outcome) -> dict:
        trace_id = outcome.trace_id
        ended = conn.execute("SELECT status FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
        if ended is not None and ended["status"] in cancel_mod.UNSETTLED:
            return {}
        status, reason = _what_the_room_made_of_it(conn, trace_id)
        _stop_following(job_run_id)
        if not queue_mod.finish_running(conn, job_run_id, status, trace_id=trace_id, reason=reason):
            return {}
        if status == "needs_approval":
            _file_what_the_run_parked(conn, say)
        with contextlib.suppress(Exception):
            gateway_client.release_grants([f"session:task:{job}:{trace_id}"])        # the task's own session ends with its run (`relay.launch_job_in_the_room`)
        say(f"  {status} {job}  trace={trace_id}  (followed after a restart)")
        return {}

    return finish


async def _recover_row(conn, row, say, *, loop: Loop) -> JobResult:
    """Settle ONE row the dead daemon held; raises on a poison row (the sweep isolates)."""
    trace_id = row.get("trace_id")
    if not trace_id:
        reason = "died before its run started; nothing to resume"
        queue_mod.finish(conn, row["id"], "failed", reason=reason)
        say(f"  abandoned {row['job']}: {reason}")
        return JobResult(row["job"], row["scheduled_for"], "failed", reason=reason)

    # An unread stop comes before any resume plan: a row carrying `cancel_requested_ms` (unsettled, parked,
    # or closed `cancelled` by `core.agent.loop.reap`) was stopped by its owner, and `claim_resume` would clear the
    # stop. Read straight off `runs`.
    live = conn.execute(
        "SELECT status, cancel_requested_ms, cancel_requested_by FROM runs "
        "WHERE trace_id = ?", (trace_id,)).fetchone()
    if live is not None and live["cancel_requested_ms"] and live["status"] in (
            *cancel_mod.UNSETTLED, *cancel_mod.PARKED, cancel_mod.STATUS):
        if live["status"] in cancel_mod.PARKED:
            # Nothing in flight: the closer a deny or expiry uses ends it, cards and all.
            cancel_mod.request(conn, trace_id, by=live["cancel_requested_by"] or "owner")
        else:       # UNSETTLED, or already `cancelled` by the boot sweep (a CAS no-op)
            cancel_mod.settle_orphaned_stop(conn, trace_id)
        reason = cancel_mod.stopped_underneath_a_dead_process()
        queue_mod.finish(conn, row["id"], "cancelled", trace_id=trace_id, reason=reason)
        say(f"  cancelled {row['job']}: {reason}")
        return JobResult(row["job"], row["scheduled_for"], "cancelled", trace_id, reason)

    # SECURITY: in a room deployment nothing is resumed at boot. The `running` row, its run and checkpoint
    # are on the agent-writable state volume, so resuming would run what the agent wrote with the console's
    # bearers. The occurrence is failed with a plain reason; the host lane keeps its resume.
    if cell_client.configured():
        # A run the agent is still running is not a stopped one. The agent is asked whether it holds the run
        # (`cell_client.holds`; a forged row is not held), and if so the occurrence stays `running` and this
        # process follows it to its end (`_the_occurrence_ended`).
        running = conn.execute("SELECT status FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
        if running is not None and running["status"] in cancel_mod.UNSETTLED and await cell_client.holds(trace_id):
            # The room's word is not a clock: follow only what is left of the occurrence's budget, ending one
            # already past it here (`_watch_the_budget`).
            left_s = _budget_left_s(row)
            if left_s <= 0:
                queue_mod.finish(conn, row["id"], "failed", trace_id=trace_id, reason=PAST_ITS_BUDGET)
                say(f"  abandoned {row['job']}: {PAST_ITS_BUDGET}")
                return JobResult(row["job"], row["scheduled_for"], "failed", trace_id, PAST_ITS_BUDGET)
            if loop.follow_run(trace_id, _the_occurrence_ended(int(row["id"]), row["job"], say)):
                say(f"  following {row['job']}: the agent is still running it")
                _watch_the_budget(int(row["id"]), row["job"], trace_id, left_s, say)
            return JobResult(row["job"], row["scheduled_for"], "running", trace_id, STILL_RUNNING)
        status, reason = _what_the_room_made_of_it(conn, trace_id)
        queue_mod.finish(conn, row["id"], status, trace_id=trace_id, reason=reason)
        if status == "needs_approval":
            _file_what_the_run_parked(conn, say)
        say(f"  {'abandoned' if status == 'failed' else status} {row['job']}: {reason}")
        return JobResult(row["job"], row["scheduled_for"], status, trace_id, reason)

    plan = loop.plan_resume(conn, trace_id)
    if not plan.resumable:
        queue_mod.finish(conn, row["id"], "failed", trace_id=trace_id, reason=plan.reason)
        say(f"  abandoned {row['job']}: {plan.reason}")
        return JobResult(row["job"], row["scheduled_for"], "failed",
                             trace_id, plan.reason)

    say(f"  resuming {row['job']} from checkpoint ({plan.reason})")
    # `from_crash`: the one resume that may claim a `running` run, since its process was this daemon's
    # dead predecessor.
    outcome = await loop.resume_run(conn, trace_id, from_crash=True)
    status = "ok" if outcome.ok else (
        "needs_approval" if outcome.status == "needs_approval" else "failed"
    )
    reason = None if status == "ok" else outcome.status
    if status == "ok" and (said := honest_mod.unfinished(conn, trace_id, outcome.output)):    # a resumed run is held to the same `ok` as a fresh one
        status, reason = honest_mod.UNFINISHED, said
    queue_mod.finish(conn, row["id"], status, trace_id=trace_id, reason=reason)
    return JobResult(row["job"], row["scheduled_for"], status, trace_id, reason or "")


async def recover(conn: sqlite3.Connection, *, log=None, pulse: Callable[[], object] | None = None,
                  loop: Loop) -> list[JobResult]:
    """Deal with occurrences the previous daemon died holding, through the existing resume (`plan_resume`).

    A row with no checkpoint is failed, never re-run from the top: that is how a half-finished action
    happens twice. `pulse` is called before each row so a long recovery does not read as a dead loop.
    """

    say = log or (lambda _msg: None)
    out: list[JobResult] = []

    for row in queue_mod.running_rows(conn):
        if pulse is not None:
            pulse()
        try:
            out.append(await _recover_row(conn, row, say, loop=loop))
        except Exception as exc:  # one poison row must not strand the rows after it
            reason = f"recovery failed: {type(exc).__name__}: {exc}"
            try:
                queue_mod.finish(conn, row["id"], "failed", reason=reason)
            except Exception as finish_exc:  # the settle failed too: say so, leave the row
                say(f"  could not settle {row['job']}: {type(finish_exc).__name__}: "
                    f"{finish_exc}; left running ({reason})")
                continue
            say(f"  abandoned {row['job']}: {reason}")
            out.append(JobResult(row["job"], row["scheduled_for"], "failed", reason=reason))
    return out


async def run_watch_step(conn: sqlite3.Connection, *, log=None, pulse: Callable[[], None] | None = None,
                         every_s: float = DEFAULT_TICK_S) -> list[spacewatch_mod.Ran]:
    """Read the spaces' watch rules that are due (`core.jobs.spacewatch`), only when `tick()` ran no real job.

    A thin caller: what a read is and whether its tool may run are decided elsewhere. A failure is logged
    and costs only its own rule. The pass runs on a thread because a read can take minutes; `pulse` is
    called every `every_s` meanwhile. Still serial: nothing else runs until it is over."""
    say = log or (lambda _msg: None)
    try:
        work = asyncio.ensure_future(asyncio.to_thread(spacewatch_mod.run_step, spacewatch_mod.file_of(conn)))
        while not (await asyncio.wait({work}, timeout=every_s))[0]:
            if pulse is not None:
                pulse()
        ran = work.result()
    except Exception as exc:                                          # noqa: BLE001
        say(f"  watch failed: {type(exc).__name__}: {exc}")
        return []
    for item in ran:
        # THE RULE AND WHETHER IT WORKED, NEVER ITS WORDS: `says` is a plugin's text, kept in the table for the owner and not copied to a log.
        say(f"  watched {item.space}/{item.rule}: {'failed' if item.says else 'kept'}")
    return ran


def run_index_step(conn: sqlite3.Connection, *, log=None) -> str | None:
    """The next unit of indexing the folders of the spaces that read them (`core.jobs.fileindex`), called only when `tick()` ran no real job, as the watch step is. A failure is
    logged and the daemon goes on: the index is derived, and the unit comes round again on the next pass."""
    say = log or (lambda _msg: None)
    try:
        said = fileindex_mod.run_step(conn)
    except Exception as exc:                                          # noqa: BLE001
        say(f"  file index error: {type(exc).__name__}: {exc}")
        return None
    if said:
        say(f"  file index: {said}")
    return said


class Daemon:
    """The loop. Kept small on purpose — everything it calls is separately testable."""

    def __init__(self, conn: sqlite3.Connection, *, loop: Loop, tick_s: float = DEFAULT_TICK_S, log=None,
                 ready: Callable[[], str | None] | None = None):
        self.conn = conn
        #: The run pipeline every occurrence goes through (`core.agent.loop.bootstrap.SCHEDULER_LOOP`).
        self.loop = loop
        self.tick_s = tick_s
        #: What the first pass waits on: names what a run reaches that does not answer yet, or None when all do (`core.jobs.scheduler.ready.waiting_on`). None here waits for nothing.
        self.ready = ready
        self.log = log or (lambda msg: print(msg, flush=True))
        self._stop = asyncio.Event()
        # The clock owns its kick: an `asyncio.Event` binds to the first loop that awaits it, so a module
        # global breaks on the second `asyncio.run`. `serve()` wires `SIGUSR1` to it (`_kick_the_clock`).
        self.kicked = asyncio.Event()
        #: When the loop last came round, outside a tick (`_pulse` with `anchor`): what the next tick's catch-up is measured from.
        self._anchor_ms: int | None = None

    def stop(self) -> None:
        self._stop.set()

    def _pulse(self, jobs: int, started_ms: int, *, anchor: bool = True) -> int | None:
        """Write the heartbeat and return the one it replaced. Loud, not fatal: a failed heartbeat must not
        stop the jobs it watches.

        `anchor=False` is a beat from inside a tick: it keeps the self-watch (`selfwatch.py`) from reading a
        busy loop as stopped, but is not what the next catch-up is measured from (`_anchor_ms`)."""
        try:
            previous = liveness.beat(self.conn, jobs=jobs, tick_s=self.tick_s, started_ms=started_ms, anchor=anchor)
        except Exception as exc:                                              # noqa: BLE001
            self.log(f"  pulse error: {type(exc).__name__}: {exc}")
            return None
        if anchor:
            self._anchor_ms = now_ms()
        return previous

    def _record_tick(self, error: str | None) -> None:
        """Say how the tick went where the console reads it (`liveness.record_tick`). Loud and not fatal, as the pulse is."""
        try:
            liveness.record_tick(self.conn, error)
        except Exception as exc:                                              # noqa: BLE001
            self.log(f"  tick record error: {type(exc).__name__}: {exc}")

    async def serve(self, *, max_ticks: int | None = None) -> int:
        # A press wakes this process by signal: the clock is a child of `core.cli.childprocs` and
        # `queue._kick_the_clock` only has its pid. `add_signal_handler` is Unix-only and wants the running
        # loop, so a platform or re-entry that cannot take it is suppressed (best effort).
        with contextlib.suppress(NotImplementedError, ValueError, RuntimeError):
            asyncio.get_running_loop().add_signal_handler(signal.SIGUSR1, self.kicked.set)
        jobs = load_jobs()
        refuse_broken_knobs(jobs)           # a bad knob refuses to start; the loop below never re-checks it
        self.log(f"scheduler: {len(jobs)} job(s), tick {self.tick_s:.0f}s")
        for job in jobs:
            self.log(f"  {'on ' if job.enabled else 'off'} {job.name:<16} "
                     f"{job.when_text}"
                     f"{' [cloud allowed]' if job.allow_cloud else ''}")

        started_ms = now_ms()
        # When the last process's loop last came round, read before this one's first beat overwrites it:
        # the anchor of the first pass that runs.
        try:
            woke_from: int | None = liveness.last_anchor(self.conn)
        except Exception:                                                     # noqa: BLE001
            woke_from = None
        try:
            await recover(self.conn, log=self.log, pulse=lambda: self._pulse(len(jobs), started_ms, anchor=False), loop=self.loop)
        except Exception as exc:  # a failed sweep must not stop the clock starting
            self.log(f"  recover error: {type(exc).__name__}: {exc}")

        ticks = 0
        give_up_at = time.monotonic() + READY_PATIENCE_S if self.ready else None
        said_waiting = False
        while not self._stop.is_set():
            # BEFORE the tick: a stale pulse then means the loop did not come back round, which is the state
            # a liveness signal exists to catch.
            anchored = self._anchor_ms
            # A beat while the first pass waits keeps the anchor, so a clock crash-looping in its wait does
            # not lose what came due while the stack was down.
            self._pulse(len(jobs), started_ms, anchor=give_up_at is None)
            # The first pass waits for what a run reaches, beating meanwhile: what came due while the stack
            # was down is still due when it answers (`woke_from` is the anchor).
            if give_up_at is not None:
                waiting_on = await asyncio.to_thread(self.ready)
                if waiting_on and time.monotonic() < give_up_at:
                    if not said_waiting:
                        self.log(f"  waiting for {waiting_on} before the first run")
                        said_waiting = True
                    await _first_of(self._stop, self.kicked, timeout=READY_POLL_S)
                    continue
                if waiting_on:
                    self.log(f"  {waiting_on} still does not answer after {READY_PATIENCE_S:.0f} s: running anyway")
                give_up_at = None
                self._pulse(len(jobs), started_ms)                            # the beat that goes on to run a tick
            due_results: list[JobResult] = []
            try:
                due_results = await tick(self.conn, born_at(running_jobs(), migrations.first_applied_ms(self.conn), not_after=started_ms), log=self.log,
                                         last_beat_ms=woke_from if ticks == 0 else anchored,
                                         pulse=lambda: self._pulse(len(jobs), started_ms, anchor=False), loop=self.loop)
                self._record_tick(None)
            except Exception as exc:  # one bad tick must not end the daemon
                self.log(f"  tick error: {type(exc).__name__}: {exc}")
                self._record_tick(f"{type(exc).__name__}: {exc}")
            # The gap runs only when `due_results` held no real work: the daemon is serial, so a gap step
            # must never be why a real occurrence waited. A recorded skip spends no wall-clock.
            if not any(r.status != "skipped" for r in due_results):
                try:
                    flushed = builtin_mod.flush_idle(self.conn)
                    if flushed is not None and flushed.status == "failed":
                        queue_mod.record_failed(self.conn, "flush", flushed.detail,
                                                trace_id=flushed.trace_id)
                except Exception as exc:            # a stuck flush must not end the daemon
                    self.log(f"  gap error: {type(exc).__name__}: {exc}")
                await run_watch_step(self.conn, log=self.log, every_s=self.tick_s,
                                     pulse=lambda: self._pulse(len(jobs), started_ms, anchor=False))
                run_index_step(self.conn, log=self.log)
            ticks += 1
            if max_ticks is not None and ticks >= max_ticks:
                break
            # Either signal wakes it (a press sets `kicked`). `asyncio.wait` returns on a timeout.
            await _first_of(self._stop, self.kicked, timeout=self.tick_s)
        return ticks

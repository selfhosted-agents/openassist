
from __future__ import annotations

import argparse
import os
import sys

from core.db import migrate as migrations
from core.types import now_ms
from core.cli._base import (  # noqa: F401
    _stamp, await_sync
)
from core.jobs.scheduler import queue as queue_mod
from core import profile as profile_mod
from core.clients import cell as cell_client
from core.jobs.scheduler import ready as ready_mod
from core.jobs.scheduler import selfwatch
from core.jobs.scheduler.daemon import Daemon
from core.agent.loop.bootstrap import SCHEDULER_LOOP
from core.runtime import RUN_SHELL_ENV



def _cmd_schedule(args: argparse.Namespace) -> int:
    """The clock, and what it has done."""
    from core.jobs.scheduler.schedule import InvalidJob, load_jobs, next_after, schedule_path

    conn = migrations.connect()
    migrations.migrate(conn)

    try:
        jobs = load_jobs()
    except InvalidJob as exc:
        # Loud at load, never at 07:00. A scheduler that discovers a broken definition
        # at fire time has already failed.
        print(f"invalid schedule: {exc}", file=sys.stderr)
        return 2

    if args.action == "list":
        if not jobs:
            print(f"no jobs defined in {schedule_path()}")
            return 0
        print(f"  {'JOB':<16} {'WHEN':<28} {'NEXT':<20} LAST")
        for job in jobs:
            nxt = next_after(job, now_ms())
            when = f"{job.every} at {job.at} {job.tz}"
            last = queue_mod.last_outcome(conn, job.name)
            tail = f"{last['status']}" if last else "never run"
            if last and last.get("reason"):
                tail += f" — {last['reason'][:40]}"
            print(f"  {job.name:<16} {when:<28} {_stamp(nxt):<20} "
                  f"{tail}{'' if job.enabled else '   [disabled]'}")
        return 0

    if args.action == "status":
        rows = queue_mod.recent(conn, limit=args.limit)
        if not rows:
            print("the scheduler has not run anything yet")
        for row in rows:
            print(f"  {_stamp(row['scheduled_for']):<20} {row['job']:<16} {row['status']:<14} "
                  f"{(row['reason'] or '')[:60]}")
        return 0

    if args.action == "run":
        from core.jobs.scheduler.schedule import running_jobs

        job = next((j for j in jobs if j.name == args.job), None)
        if job is None:
            print(f"no job named {args.job!r}", file=sys.stderr)
            return 2
        # THE RUNNING SCHEDULE, the same one the clock and Run now read: a job whose
        # connector is not connected fetches nothing, so it is refused rather than run.
        if job.name not in {j.name for j in running_jobs(jobs)}:
            print(f"{job.name} fetches for the {job.connector} account, which is not "
                  f"connected — connect it first", file=sys.stderr)
            return 2
        from core.jobs.scheduler.daemon import run_job

        # A manual run is its own occurrence, stamped now, so it can never collide with
        # the scheduled one — you asking for a briefing at 14:00 must not consume
        # tomorrow's 07:00 slot.
        scheduled_for = now_ms()
        # THE SAME ONE-AT-A-TIME the Run-now button gets: this is a human caller, so a
        # second start while the first is still live is refused by name, not raced.
        try:
            queue_mod.refuse_if_live(conn, job)
        except RuntimeError as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return 2
        job_run_id = queue_mod.claim(conn, job.name, scheduled_for, exclusive=True)
        if job_run_id is None:
            print(f"refused: {job.name} is already running", file=sys.stderr)
            return 2
        # A tap when a human typed this, the same as the Run-now button — a
        # `manual_approve` job runs instead of filing a card for its own presser. NOT when a
        # run's own shell did (`RUN_SHELL_ENV`): the gateway lets the room's `bash` type this
        # line with no card, and a run starting a job that asks first must ask, as its
        # `run_job` tool does.

        typed_by_run = os.environ.get(RUN_SHELL_ENV, "")
        if typed_by_run:
            print(f"typed by run {typed_by_run}'s own shell, not by you, so this is not a "
                  f"tap: a job that asks first files its card instead of running",
                  file=sys.stderr)
        result = await_sync(run_job(conn, job, scheduled_for, job_run_id=job_run_id,
                                    tapped=not typed_by_run,
                                    log=lambda m: print(m, file=sys.stderr), loop=SCHEDULER_LOOP))
        print(f"{result.job}: {result.status}"
              + (f" — {result.reason}" if result.reason else ""))
        return 0 if result.status == "ok" else 1

    if args.action == "daemon":

        # The guard lives here rather than in Daemon.serve() so tests keep driving the
        # daemon directly: what must be singular is the long-lived clock a human starts,
        # not the class.
        profile_mod.require_scheduler()
        # A DEPLOYMENT WITH A ROOM starts the console first, so the clock's first pass waits for the sentinel, hostd and the agent to answer (`core.jobs.scheduler.ready`).
        daemon = Daemon(conn, loop=SCHEDULER_LOOP, tick_s=args.tick, ready=ready_mod.waiting_on if cell_client.configured() else None)
        selfwatch.start()                   # exits when the loop stops coming round; the console's supervisor puts the clock back
        ticks = await_sync(daemon.serve(max_ticks=args.max_ticks))
        print(f"scheduler stopped after {ticks} tick(s)", file=sys.stderr)
        return 0

    return 2


"""Job definitions and the due-time arithmetic.

Not a cron parser: every job is daily, weekday, weekly or once at a time, or every N minutes, and the hard parts are
timezones, DST and a sleeping laptop.

- The timezone is written down, never inherited: a job in the host's zone would move when the laptop
  travels. `tz` is required and validated at load.
- A missed occurrence is a fact, not a backlog: one catch-up inside a grace, otherwise a recorded skip.
  `previous_due` returns the single most recent occurrence.
"""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from core.jobs.manifest import JOB_NAMES
from core.sandbox.contract import BoxKind
from core.jobs.scheduler import authored as authored_mod
from core.jobs.scheduler.job import (  # noqa: F401
    WEEKDAYS, InvalidJob, Job, at_time, once_at, refuse_gone, schedule_path)
from core.tools import overlay as overlay_mod
from core.clients import hostd as hostd_client
from core.types import now_ms

__all__ = ["Job", "InvalidJob", "load_jobs", "refuse_broken_knobs", "running_jobs", "connected_slugs",
           "connections", "schedule_path", "next_after", "next_run", "previous_due", "occurrences_due", "ran_already", "born_at", "one_off_ahead"]

def _refuse_unknown_handlers(jobs: list[Job]) -> None:
    """A handler this build does not have is refused at LOAD, never at fire time.

    Asks `core.jobs.manifest`, a leaf, rather than `core.jobs.builtin.HANDLERS`, which would import every
    job's implementation into the scheduler. `tests/reads/test_job_cards.py` holds the two registers in step.
    """
    for job in jobs:
        if job.handler and job.handler not in JOB_NAMES:
            raise InvalidJob(
                f"{job.name}: unknown handler {job.handler!r}; known: {sorted(JOB_NAMES)}")


def _refuse_unknown_box_kinds(jobs: list[Job]) -> None:
    """A box kind `BoxKind` does not name is refused at LOAD; "console" is the in-process room."""
    allowed = {k.value for k in BoxKind} | {"console"}
    for job in jobs:
        if job.box not in allowed:
            raise InvalidJob(f"{job.name}: unknown box {job.box!r}; known: {sorted(allowed)}")


def one_off_ahead(instructions: str) -> Job | None:
    """The owner's one-off still to run that has these instructions, at the time the schedule has for it now (a time the owner moved on its page
    counts): a model that doubts the time it gave files the task again under another name."""
    words = instructions.casefold().split()
    mine = {str(entry.get("name")) for entry in authored_mod.entries()}
    try:
        jobs = load_jobs()
    except (InvalidJob, OSError, ValueError):
        return None         # a schedule that will not load is the clock's to report; the guard stands aside
    return next((job for job in jobs if job.name in mine and job.every == "once" and job.task.casefold().split() == words
                 and once_at(job).timestamp() * 1000 > now_ms()), None)


def load_jobs(path: Path | str | None = None) -> list[Job]:
    target = Path(path) if path is not None else schedule_path()
    if not target.is_file():
        return []
    payload = json.loads(target.read_text(encoding="utf-8"))
    entries = payload.get("jobs", []) if isinstance(payload, dict) else payload
    if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
        raise InvalidJob(f"{target.name}: `jobs` must be a list of job objects")

    # The ./data overlay, applied per job by name. `jobs` is `{"<name>": <bool>}`: a bare boolean, so the
    # shape forbids a second key. `cadence` (`{"<name>": {"every","on","at","tz"}}`) is a sibling bucket so
    # the toggle and the cadence editor stay independent. `edited` (`{"<name>": <epoch ms>}`) is when the cadence was
    # last changed, apart from it because a cadence put back to the default is removed. The rest of a job is a rail
    # reviewed in a diff.
    edited: dict = {}
    if path is None:

        # The owner's own tasks join BEFORE the overlay: they arrive switched off and the overlay is the one
        # lever that switches anything on, so a written task needs the same two acts as a shipped one.
        entries = [*entries, *authored_mod.entries()]

        overlay = overlay_mod.read("schedule")
        overrides = overlay.get("jobs") or {}
        if isinstance(overrides, dict) and overrides:
            entries = [
                {**entry, "enabled": overrides[str(entry.get("name"))]}
                if isinstance(entry, dict)
                and isinstance(overrides.get(str(entry.get("name"))), bool) else entry
                for entry in entries
            ]

        stamps = overlay.get("edited")
        edited = stamps if isinstance(stamps, dict) else {}

        cadence = overlay.get("cadence") or {}
        if isinstance(cadence, dict) and cadence:
            for named, value in cadence.items():
                if value is not None and not isinstance(value, dict):
                    raise InvalidJob(f"cadence override for {named!r} must be an object")
            entries = [
                {**entry, **{k: v for k, v in
                             (cadence.get(str(entry.get("name"))) or {}).items()
                             if k in ("every", "on", "at", "tz") and isinstance(v, str)}}
                if isinstance(entry, dict) else entry
                for entry in entries
            ]

    jobs = [Job.from_dict(entry) for entry in entries]
    # A change stamped later than now was made on a clock since set back: it is not read, or the task would stop until that day.
    now = now_ms()
    jobs = [replace(job, edited_ms=at) if type(at := edited.get(job.name)) is int and at <= now else job for job in jobs]

    _refuse_unknown_handlers(jobs)
    _refuse_unknown_box_kinds(jobs)
    for job in jobs:
        if job.handler == "verify-chain":
            from core.jobs import chain as chain_mod              # noqa: PLC0415
            chain_mod.check_cadence(job)
    names = [j.name for j in jobs]
    duplicates = {n for n in names if names.count(n) > 1}
    if duplicates:
        # The queue is keyed on (job, occurrence): two jobs sharing a name would collide into one row.
        raise InvalidJob(f"duplicate job names: {', '.join(sorted(duplicates))}")
    return jobs


def refuse_broken_knobs(jobs: list[Job]) -> None:
    """Raise `PolicyKeyError` naming the key when an enabled job's policy knobs are missing or out of bounds.

    The clock calls this once, as it starts. `load_jobs` does not: it re-reads policy on every tick and
    route, so a knob broken mid-run would stop every job. The analyst's run checks its knobs itself."""
    if any(job.handler in ("analyst", "analyst-controls") and job.enabled for job in jobs):
        from core.jobs import analyst_config                    # noqa: PLC0415
        analyst_config.load()


#: How long one answer from credentials stands, keeping a blocking HTTP route off every tick and screen load.
CONNECTIONS_TTL_MS = 60_000
_CONNECTIONS: dict = {"slugs": frozenset(), "read_ms": None, "state": None}
_CONNECTIONS_LOCK = threading.Lock()
_log = logging.getLogger(__name__)


def _forget_connections() -> None:
    """Drop the cached answer — for a test, or a caller that knows the answer just changed."""
    with _CONNECTIONS_LOCK:
        _CONNECTIONS.update(slugs=frozenset(), read_ms=None, state=None)


def connected_slugs() -> frozenset[str]:
    """The connectors credentials reports connected (as `GET /api/v1/connect/status`), cached for
    `CONNECTIONS_TTL_MS`.

    Empty when it cannot be asked: an unconfirmed credential is not one a job should fire against. Logged
    once when credentials stops answering and once when it answers again; `connections()` puts the state
    on the schedule read.
    """
    with _CONNECTIONS_LOCK:
        read = _CONNECTIONS["read_ms"]
        if read is not None and now_ms() - read < CONNECTIONS_TTL_MS:
            return _CONNECTIONS["slugs"]
    try:

        live = hostd_client.fetch_json("/v1/connect/status", timeout=5.0).get("connectors")
        slugs = frozenset(slug for slug, row in (live or {}).items()
                          if isinstance(row, dict) and row.get("connected"))
        state = "ok"
    except Exception as exc:                                                # noqa: BLE001
        slugs, state = frozenset(), "unreachable"
        reason = f"{type(exc).__name__}: {exc}"
    with _CONNECTIONS_LOCK:
        was = _CONNECTIONS["state"]
        _CONNECTIONS.update(slugs=slugs, read_ms=now_ms(), state=state)
    if state != was:
        if state == "unreachable":
            _log.warning("schedule: credentials cannot say which connectors are connected "
                         "(%s); connector jobs are held until it answers", reason)
        elif was == "unreachable":
            _log.warning("schedule: credentials answers again; connector jobs follow it")
    return slugs


def connections() -> dict:
    """Whether the last read of the connectors' state worked, and when it was taken."""
    connected_slugs()
    with _CONNECTIONS_LOCK:
        return {"connections": _CONNECTIONS["state"] or "unreachable",
                "connections_read_ms": _CONNECTIONS["read_ms"]}


def running_jobs(jobs: list[Job] | None = None, *,
                 connected: frozenset[str] | None = None) -> list[Job]:
    """The schedule as it runs and is shown: every job, less those whose declared connector is not
    connected. Keyed on `Job.connector`, never the name. `connected` is asked only when a job declares one."""
    jobs = load_jobs() if jobs is None else jobs
    declared = [getattr(job, "connector", "") for job in jobs]
    if not any(declared):
        return list(jobs)
    live = connected_slugs() if connected is None else connected
    return [job for job, slug in zip(jobs, declared) if not slug or slug in live]


# ------------------------------------------------------------------ the arithmetic
#
# All in the job's own zone, converted to epoch ms only at the boundary: a UTC offset changes under you on
# a DST day.


def _local(job: Job, moment_ms: int) -> datetime:
    return datetime.fromtimestamp(moment_ms / 1000, tz=job.zone)


def _matches_day(job: Job, day: datetime) -> bool:
    if job.every == "day":
        return True
    if job.every == "weekday":
        return day.weekday() < 5           # Monday..Friday, in the job's own zone
    return day.weekday() == WEEKDAYS[job.on]


def _since_ms(job: Job) -> int | None:
    """When the schedule the job has now began: made, or last changed by the owner. Nothing is owed for a slot before it."""
    return max((ms for ms in (job.created_ms, job.edited_ms) if ms is not None), default=None)


def ran_already(job: Job, scheduled_for: int, newest_ms: int | None) -> bool:
    """Has the clock already taken this occurrence's slot, though at another instant?

    A job's zone can move (`tz: "owner"` follows Settings), and a slot in the new zone is a new instant. The
    rule: one clock run per day on the job's calendar as it stands now, and never a slot before the newest
    one taken. A one-off is exempt. A zone change delays nothing beyond the day it happens on. An owner's edit is not a
    zone that moved: a slot taken before it was the old schedule's, and takes nothing from the new one's day."""
    if job.every in ("once", "interval") or newest_ms is None or scheduled_for == newest_ms:
        return False
    if newest_ms < (_since_ms(job) or 0):
        return False
    if scheduled_for < newest_ms:
        return True
    return _local(job, scheduled_for).date() == _local(job, newest_ms).date()


def born_at(jobs: list[Job], first_boot_ms: int | None, *, not_after: int) -> list[Job]:
    """The shipped jobs, each born at this install's first boot, so no slot from before it is owed.

    `config/schedule.json` carries no `created_ms`: a job that says nothing about when it began owed every
    slot back to the last one, and a fresh install showed last Sunday's weekly run as skipped. An authored
    task keeps the `created_ms` it was stamped with. SECURITY: the first boot is read from the state database,
    which the agent can write, so it is never later than `not_after` (the daemon's own start, held in memory):
    a stamp moved into the future cannot silence an occurrence due after the scheduler started."""
    if first_boot_ms is None:
        return list(jobs)
    born = min(first_boot_ms, not_after)
    return [replace(job, created_ms=born) if job.created_ms is None else job for job in jobs]


def previous_due(job: Job, now_ms_value: int) -> int | None:
    """The most recent occurrence at or before `now`, as epoch ms.

    One occurrence, not a list, and never one from before the job existed or its schedule was last changed.
    """
    since = _since_ms(job)
    if job.every == "interval":
        # A fixed grid from the epoch: a slot is never measured from when the last run ended, so nothing drifts.
        slot = now_ms_value - now_ms_value % job.interval_ms
        return None if since is not None and slot < since else slot
    now = _local(job, now_ms_value)
    born = datetime.fromtimestamp(since / 1000, tz=timezone.utc) if since is not None else None
    if job.every == "once":
        candidate = once_at(job)
        if candidate > now or (born is not None and candidate < born):
            return None
        return int(candidate.timestamp() * 1000)
    # 8 days back covers a weekly job plus a DST day.
    for delta in range(0, 9):
        day = now - timedelta(days=delta)
        if not _matches_day(job, day):
            continue
        candidate = at_time(job, day)
        if candidate <= now:
            if born is not None and candidate < born:
                # The most recent slot predates the job, and older ones more so: nothing is owed.
                return None
            return int(candidate.timestamp() * 1000)
    return None


def next_after(job: Job, now_ms_value: int) -> int | None:
    """The next occurrence strictly after `now`, as epoch ms."""
    if job.every == "interval":
        return now_ms_value - now_ms_value % job.interval_ms + job.interval_ms
    now = _local(job, now_ms_value)
    if job.every == "once":
        candidate = once_at(job)
        return int(candidate.timestamp() * 1000) if candidate > now else None
    for delta in range(0, 9):
        day = now + timedelta(days=delta)
        if not _matches_day(job, day):
            continue
        candidate = at_time(job, day)
        if candidate > now:
            return int(candidate.timestamp() * 1000)
    return None


#: How far `next_run` looks past slots already taken: a weekly task whose next one is taken has another inside it.
LOOK_AHEAD_MS = 31 * 86_400_000


def next_run(job: Job, now_ms_value: int, newest_ms: int | None) -> int | None:
    """The next occurrence the clock will run: `next_after`, past any slot `ran_already` says is taken. `newest_ms` is
    the newest the clock took (`jobledger.Claims.newest`). None when every slot for `LOOK_AHEAD_MS` is taken: a clock that was far ahead took one there."""
    at = next_after(job, now_ms_value)
    while at is not None and ran_already(job, at, newest_ms):
        if at > now_ms_value + LOOK_AHEAD_MS:
            return None
        at = next_after(job, at)
    return at


@dataclass(frozen=True)
class Due:
    job: Job
    scheduled_for: int      # epoch ms of the occurrence
    late_min: float         # how late we are to it
    within_grace: bool
    #: True when the grace did not admit this occurrence: the scheduler was not alive when it came due and
    #: this is the first pass since. Kept apart from `within_grace` so a log line says which rule ran.
    first_since_wake: bool = False

    @property
    def skip_reason(self) -> str:
        return (
            f"{self.late_min:.0f} min late for the "
            f"{_stamp(self.job, self.scheduled_for)} run, past the "
            f"{self.job.catch_up_grace_min} min catch-up grace, and the scheduler was "
            f"awake through it — so this is a missed run rather than a sleeping machine"
        )


def _stamp(job: Job, ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=job.zone).strftime("%Y-%m-%d %H:%M %Z")


#: How long the loop must have been silent before "not alive when this came due" holds. The daemon beats
#: every 20 s, so the previous beat always predates an occurrence inside the current tick; six ticks of
#: silence is a laptop lid, not a tick boundary.
WAKE_GAP_MS = 120_000


def occurrences_due(jobs: list[Job], now_ms_value: int, *,
                    last_beat_ms: int | None = None,
                    wake_gap_ms: int = WAKE_GAP_MS) -> list[Due]:
    """The single most recent occurrence of each enabled job, with how late we are.

    Two ways in. `catch_up_grace_min` measures wall-clock lateness. `last_beat_ms` is the previous
    heartbeat: if it predates the occurrence by a real gap, the loop was not alive when the job came due and
    this pass is the first since, so it fires (wake-anchored). Not a wider grace: a run missed while the
    machine was up is still a skip, and the reason says which happened. `None` means no anchor.

    Whether it actually runs is the queue's call. Returned in the order they were due, not config order,
    so a catch-up morning keeps predecessors first; the sort is stable, so ties keep config order.
    """
    out: list[Due] = []
    for job in jobs:
        if not job.enabled:
            continue
        scheduled = previous_due(job, now_ms_value)
        if scheduled is None:
            continue
        late_min = (now_ms_value - scheduled) / 60_000
        # Strictly before the occurrence AND older than `wake_gap_ms`: only then is the beat evidence the
        # machine slept, not a loop that had not reached it yet.
        first_since_wake = (last_beat_ms is not None and last_beat_ms < scheduled
                            and now_ms_value - last_beat_ms >= wake_gap_ms)
        out.append(Due(
            job=job,
            scheduled_for=scheduled,
            late_min=late_min,
            within_grace=late_min <= job.catch_up_grace_min or first_since_wake,
            first_since_wake=first_since_wake,
        ))
    out.sort(key=lambda d: d.scheduled_for)
    return out

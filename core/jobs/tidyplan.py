"""Tidy memory now, planned then made: the model's answers a preview got, kept so the confirmed run makes
exactly that plan.

The preview (`builtin.preview_tidy`) asks through a `Recording` and writes nothing; the confirm
(`builtin.apply_tidy`) runs curation through a `Replay` of those answers, every check again. A prompt the
preview never sent is no answer, and the run fails with `CHANGED` before writing.

Plans live in process only (`MAX_PLANS`, `TTL_MS`, used once), never on disk: they hold answers about the
owner's notes. Both steps run as a `Job`, off the request, with its own connection. One tidy runs at a
time: a second tap of the same kind is handed the running one; a step of the other kind is `Busy`. A
confirm is `Busy` while ANY step runs, checked and its plan taken under one lock (`confirm`).
"""

from __future__ import annotations

import contextvars
import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from core.types import now_ms
from core.util.fingerprint import sha256_hex

__all__ = ["CHANGED", "MAX_PLANS", "TTL_MS", "Busy", "Job", "Plan", "Recording", "Replay", "confirm", "day_of", "keep", "running", "seen", "start"]

#: What a confirmed run says when its memory is no longer the memory the preview read.
CHANGED = "memory changed since the preview: tidy again to see what it would do now"
#: How long a preview stays confirmable, and how many are kept at once (the oldest goes first).
TTL_MS = 30 * 60_000
MAX_PLANS = 4

_LOCK = threading.Lock()
_PLANS: dict[str, Plan] = {}
_JOBS: dict[str, Job] = {}


def _key(kind: str, system: str, user: str) -> str:
    return sha256_hex("\x00".join((kind, system, user)), "replace")


@dataclass
class Plan:
    day: str
    at: int
    answers: dict[str, tuple[dict[str, Any] | None, str]] = field(default_factory=dict)


class Recording:
    """An `Asker` that asks `asker` and keeps each answer under its prompt."""

    def __init__(self, asker: Any) -> None:
        self.asker, self.answers = asker, {}

    def ask(self, kind: str, system: str, user: str) -> tuple[dict[str, Any] | None, str]:
        answer = self.asker.ask(kind, system, user)
        self.answers[_key(kind, system, user)] = answer
        return answer


class Replay:
    """An `Asker` that answers only what the preview was answered; any other prompt is `CHANGED`."""

    def __init__(self, plan: Plan) -> None:
        self.plan = plan

    def ask(self, kind: str, system: str, user: str) -> tuple[dict[str, Any] | None, str]:
        return self.plan.answers.get(_key(kind, system, user), (None, CHANGED))


def keep(day: str, answers: dict) -> str:
    """Keep a preview's answers; the id the confirm names."""
    plan_id, now = secrets.token_urlsafe(12), now_ms()
    with _LOCK:
        for old in [k for k, p in _PLANS.items() if now - p.at > TTL_MS]:
            del _PLANS[old]
        while len(_PLANS) >= MAX_PLANS:
            del _PLANS[min(_PLANS, key=lambda k: _PLANS[k].at)]
        _PLANS[plan_id] = Plan(day, now, dict(answers))
    return plan_id


def day_of(plan_id: str) -> str:
    """The day a kept plan read, which the page says; "" for a plan not kept."""
    with _LOCK:
        plan = _PLANS.get(str(plan_id or ""))
    return plan.day if plan else ""


@dataclass
class Job:
    """One tidy step running off the request: `kind` is "preview" or "apply"; `result` is the door's answer once `done`."""

    id: str
    kind: str
    at: int
    done: bool = False
    result: dict[str, Any] = field(default_factory=dict)

    def said(self) -> dict[str, Any]:
        """What the page reads back: the job, how long it has run, and once done its outcome."""
        return {"job": self.id, "kind": self.kind, "at": self.at, "running": not self.done,
                "elapsed_ms": max(0, now_ms() - self.at), **(self.result if self.done else {})}


class Busy(Exception):
    """A tidy step is running that this one may not join (one of the other kind, or any step for a confirm); `job` is it."""

    def __init__(self, job: Job) -> None:
        super().__init__(f"a tidy {job.kind} is still running")
        self.job = job


def _running_locked() -> Job | None:
    return next((j for j in _JOBS.values() if not j.done), None)


def running() -> Job | None:
    """The tidy step running now, or None."""
    with _LOCK:
        return _running_locked()


def _new_job_locked(kind: str, now: int) -> Job:
    """A job of `kind` kept in `_JOBS`, the ones done longer than `TTL_MS` ago and the oldest past `MAX_PLANS` dropped. Caller holds `_LOCK`."""
    for old in [k for k, j in _JOBS.items() if j.done and now - j.at > TTL_MS]:
        del _JOBS[old]
    while len(_JOBS) >= MAX_PLANS:
        del _JOBS[min(_JOBS, key=lambda k: _JOBS[k].at)]
    job = Job(secrets.token_urlsafe(12), kind, now)
    _JOBS[job.id] = job
    return job


def start(kind: str, work: Callable[[], dict[str, Any]]) -> Job:
    """Run `work` on a thread of its own, or hand back the tidy step of this kind already running (one at a time); `Busy` when one of the
    other kind is. `work` opens its own connection; an exception out of it is the job's `failed` outcome, never a thread dying silently."""
    with _LOCK:
        running = _running_locked()
        if running is not None and running.kind != kind:
            raise Busy(running)
        if running is not None:
            return running
        job = _new_job_locked(kind, now_ms())
    return _launch(job, work)


def confirm(plan_id: str, make: Callable[[Plan], dict[str, Any]]) -> Job | None:
    """Start making the plan `plan_id` names, taking it once; None when unknown or older than `TTL_MS`.

    `Busy` while any tidy step runs, the plan left confirmable: check, take and new job are one step under
    `_LOCK`, so a confirm is never handed another's job."""
    now = now_ms()
    with _LOCK:
        if (busy := _running_locked()) is not None:
            raise Busy(busy)
        plan = _PLANS.pop(str(plan_id or ""), None)
        if plan is None or now - plan.at > TTL_MS:
            return None
        job = _new_job_locked("apply", now)
    return _launch(job, lambda: make(plan))


def _launch(job: Job, work: Callable[[], dict[str, Any]]) -> Job:
    """Run `work` for `job` on a thread of its own, in this context; its answer, or its exception as `failed`, is the job's result."""

    def run() -> None:
        try:
            result = work()
        except Exception as exc:                                          # noqa: BLE001
            result = {"status": "failed", "what": f"{type(exc).__name__}: {exc}"}
        with _LOCK:
            job.result, job.done = result, True

    context = contextvars.copy_context()
    threading.Thread(target=context.run, args=(run,), name=f"tidy-{job.kind}", daemon=True).start()
    return job


def seen(job_id: str) -> Job | None:
    """The job `job_id` names while it runs and for `TTL_MS` after, else None."""
    with _LOCK:
        job = _JOBS.get(str(job_id or ""))
    return job if job is not None and (not job.done or now_ms() - job.at <= TTL_MS) else None

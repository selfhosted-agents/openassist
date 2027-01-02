"""What a scheduled job IS: the shape, and the validation that refuses a bad one.

A leaf on purpose: its only `core` imports are `core.datadir` and `core.types`, so `authored.py` can
validate against this dataclass without importing `schedule`, which reaches `core.jobs.builtin` and the
largest import component. `schedule.py` re-exports WEEKDAYS, InvalidJob, Job and schedule_path.

Validation is raised at LOAD, never at fire time.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
from collections.abc import Callable

from core import datadir
from core.jobs import manifest as manifest_mod
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from core.types import Caps

__all__ = ["WEEKDAYS", "DAY_NAMES", "CADENCES", "KINDS", "HANDLER_JOB_CAPABILITY_TTL_S", "HANDLER_JOB_CAPABILITY_MARGIN_S", "InvalidJob", "Job", "schedule_path",
           "normalise_cadence", "MIN_INTERVAL_MIN", "script_sha256", "at_time", "once_at", "refuse_gone", "TRIGGERS"]


#: A job's `tz` that means the owner's zone, read when the job is reckoned.
OWNER_TZ = "owner"


def _utc() -> ZoneInfo:
    return ZoneInfo("UTC")


#: What `tz: "owner"` resolves to. `core.settings.tz` installs `owner_zone` here as it loads (this leaf
#: imports no settings; `tests/scheduler/test_scheduler.py` holds it so). UTC only before that.
owner_zone: Callable[[], ZoneInfo] = _utc

WEEKDAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
DAY_NAMES = {"mon": "Monday", "tue": "Tuesday", "wed": "Wednesday", "thu": "Thursday",
             "fri": "Friday", "sat": "Saturday", "sun": "Sunday"}

#: The cadences a job can have. `weekday` is Monday to Friday. `once` is a one-off whose `on` is a
#: `YYYY-MM-DD` date, so "tomorrow at 9am" is one run. `interval`'s `on` is its period in whole minutes.
CADENCES = ("day", "weekday", "week", "once", "interval")
#: The shortest period an interval may have.
MIN_INTERVAL_MIN = 5
_INTERVAL = re.compile(r"(?:every\s+)?(?:(\d+)\s*)?(m|mins?|minutes?|h|hrs?|hours?)")


def _interval(spelled: str) -> str | None:
    """The period in minutes of "every 5 minutes", "every 2 hours", "every hour" or "hourly"; None for any other spelling."""
    m = _INTERVAL.fullmatch("hour" if spelled == "hourly" else spelled)
    if m is None or (m.group(1) is None and not spelled.startswith(("every ", "hour"))):
        return None
    minutes = int(m.group(1) or 1) * (60 if m.group(2).startswith("h") else 1)
    if minutes < MIN_INTERVAL_MIN:
        raise InvalidJob(f"a task runs at most every {MIN_INTERVAL_MIN} minutes, got {spelled!r}")
    return str(minutes)


def script_sha256(script: str) -> str:
    """The digest a script task's card shows and its switch-on pins."""
    return hashlib.sha256(script.encode()).hexdigest()


def _canonical_date(raw) -> str:
    """`on` for a one-off: a real calendar date, `YYYY-MM-DD`, nothing looser.

    A date nobody can read is a task that never fires; `date()` proves the day exists.
    """
    text = str(raw if raw is not None else "").strip()
    try:
        year, month, day = (int(part) for part in text.split("-"))
        date(year, month, day)
    except (TypeError, ValueError):
        raise InvalidJob(
            f"`on` must be a calendar date like '2030-01-15' for a one-off task, "
            f"got {raw!r}") from None
    return f"{year:04d}-{month:02d}-{day:02d}"


def normalise_cadence(every, on) -> tuple[str, str]:
    """`(every, on)` in canonical form, from whatever a person or a model typed.

    `day`/`daily`; `weekday`/`weekdays`; `week`/`weekly` with `on`; or a weekday name (`monday`, `mondays`,
    `mon`), meaning weekly on that day. `once` takes its date either in `every` ("once 2030-01-15") or in
    `on`. Anything else is refused with the vocabulary spelled out.
    """
    spelled = " ".join(str(every if every is not None else "day").lower().split())
    if spelled == "interval":
        spelled = f"every {on} minutes"
    if (minutes := _interval(spelled)) is not None:
        return "interval", minutes
    if spelled == "once" or spelled.startswith("once "):
        return "once", _canonical_date(spelled[4:].strip() or on)
    day = str(on if on is not None else "mon").strip().lower()[:3]
    if spelled in ("day", "daily", "every day"):
        return "day", day
    if spelled in ("weekday", "weekdays"):
        return "weekday", day
    if spelled in ("week", "weekly"):
        return "week", day
    stem = spelled.rstrip("s")
    for key, name in DAY_NAMES.items():
        if spelled == key or stem == name.lower():
            return "week", key
    raise InvalidJob(
        f"`every` must be 'day', 'weekday', 'week' (with `on`), 'once YYYY-MM-DD', 'every N minutes', "
        f"'every N hours' or a weekday name like 'monday', got {every!r}")


class InvalidJob(ValueError):
    """A job definition that cannot be scheduled. Raised at load, never at fire time —
    a scheduler that discovers a bad definition at 07:00 has already failed."""


def schedule_path() -> Path:
    """The shipped schedule, resolved against the code, not the cwd.

    A missing schedule reads as an empty one, so a relative path on an installed venv would silently run
    zero jobs. The named variable still wins.
    """
    named = os.environ.get("OPENASSIST_SCHEDULE_PATH")
    return Path(named) if named else datadir.shipped_root() / "config" / "schedule.json"


#: The longest one handler run is assumed to take (`Job.attempt_s`), which the stale-row budget and the
#: self-watch size from: a handler has no caps-bound wall clock. The minted capability is sized from it plus
#: a minute (`core.jobs.builtin._job_ttl_s`); `tests/deploy/test_turn_ttl_ceiling.py` checks the gateway's
#: ceiling and every shipped manifest cover it.
HANDLER_JOB_CAPABILITY_TTL_S = 1800.0
#: What the minted capability lives past one attempt (`core.jobs.builtin._job_ttl_s`), so a run the clock
#: waits for is never one the gateway stopped honouring.
HANDLER_JOB_CAPABILITY_MARGIN_S = 60.0

#: The keys `caps` may carry: the fields of `Caps`.
CAP_KEYS = ("max_tokens", "max_tool_calls", "max_wall_clock_s", "max_budget_usd")


def _parse_caps(name: str, raw: dict) -> Caps:
    """The capability envelope, parsed when the job is loaded.

    A number that cannot be read fails the load with a sentence, as `max_attempts` does. Unset keys keep
    the `Caps()` defaults.
    """
    defaults = Caps()

    if not isinstance(raw, dict):
        raise InvalidJob(f"{name}: `caps` must be an object, got {raw!r}")
    unknown = sorted(set(raw) - set(CAP_KEYS))
    if unknown:
        # A misspelt key would otherwise run on the default it meant to change.
        raise InvalidJob(f"{name}: unknown `caps` key(s) {unknown}; known: {list(CAP_KEYS)}")
    for key, value in raw.items():
        if isinstance(value, bool):
            raise InvalidJob(f"{name}: `caps.{key}` must be a number, got {value!r}")

    def whole(key: str, default: int) -> int:
        value = raw.get(key, default)
        if isinstance(value, float) and not value.is_integer():
            # `int()` would silently floor 1000.5 to 1000.
            raise InvalidJob(
                f"{name}: `caps.{key}` must be a whole number, got {value!r}"
            )
        try:
            number = int(value)
        except (TypeError, ValueError, OverflowError):
            raise InvalidJob(
                f"{name}: `caps.{key}` must be a whole number, got {raw.get(key)!r}"
            ) from None
        if number <= 0:
            raise InvalidJob(f"{name}: `caps.{key}` must be above zero, got {value!r}")
        return number

    try:
        wall_clock_s = float(raw.get("max_wall_clock_s", defaults.max_wall_clock_s))
    except (TypeError, ValueError):
        raise InvalidJob(
            f"{name}: `caps.max_wall_clock_s` must be a number, "
            f"got {raw.get('max_wall_clock_s')!r}"
        ) from None
    if not math.isfinite(wall_clock_s) or wall_clock_s <= 0:
        # Zero or below makes every live run read as stale at once (`queue.refuse_if_live`).
        raise InvalidJob(
            f"{name}: `caps.max_wall_clock_s` must be a finite number above zero, "
            f"got {raw.get('max_wall_clock_s')!r}"
        )

    budget_usd = raw.get("max_budget_usd")
    if budget_usd is not None:
        try:
            budget_usd = float(budget_usd)
        except (TypeError, ValueError):
            raise InvalidJob(
                f"{name}: `caps.max_budget_usd` must be a number, got {budget_usd!r}"
            ) from None
        if not math.isfinite(budget_usd) or budget_usd < 0:
            raise InvalidJob(
                f"{name}: `caps.max_budget_usd` must be a finite number, zero or above, "
                f"got {raw.get('max_budget_usd')!r}"
            ) from None

    return Caps(
        max_tokens=whole("max_tokens", defaults.max_tokens),
        max_tool_calls=whole("max_tool_calls", defaults.max_tool_calls),
        max_wall_clock_s=wall_clock_s,
        max_budget_usd=budget_usd,
    )


#: What a job is besides an agent run: empty, a reminder, or a script run in the runner with no model (`Job.kind`).
KINDS = ("", "reminder", "script")
#: What starts a job: its clock, or only the owner's tap (`Job.trigger`).
TRIGGERS = ("schedule", "tap")

@dataclass(frozen=True)
class Job:
    name: str
    task: str
    # A builtin handler name (see core.jobs.builtin) instead of an agent task. Empty, the default, runs
    # `task` as an ordinary prompt through the full pipeline.
    handler: str = ""
    every: str = "day"                  # day | weekday | week | once — see CADENCES
    at: str = "07:00"                   # local wall-clock in `tz`
    tz: str = "UTC"
    on: str = "mon"                     # which day: a weekday for every=week, a YYYY-MM-DD date for every=once
    ns: str | None = None
    tier: str | None = None
    # The model this task runs on, `<slug>/<model>`, or empty for the owner's chat chain; the owner's pick.
    # A cloud model needs `allow_cloud` too, or the run is held on this machine and refused.
    model: str = ""
    enabled: bool = True
    # The connector this job fetches for, by slug (`config/connectors/<slug>.json`), or empty. Such a job
    # is neither scheduled nor listed while that connector is not connected (`schedule.running_jobs`).
    connector: str = ""
    catch_up_grace_min: int = 120
    # How many times `daemon.run_job` attempts this occurrence. Default 1: more means accepting that a
    # partial internal write can happen twice, which belongs in a reviewed diff.
    max_attempts: int = 1
    # A job that may spend against the plan unattended. Default False: the unattended path is local-only
    # unless a job says otherwise.
    allow_cloud: bool = False
    # Every SCHEDULED occurrence pauses for the owner's tap: the clock files a card with the task's
    # instructions, and approving it runs the task. A run started by hand is already the tap.
    manual_approve: bool = False
    # "reminder" runs no agent: its words are delivered as they stand (`core.jobs.scheduler.reminder`), with no
    # model, gateway call or spend, so it is born on. Empty is the ordinary task, an agent run.
    kind: str = ""
    # "tap": it has no clock and no switch and runs only when the owner taps it (`enabled` is then always False, and `every` and `at` mean nothing).
    trigger: str = "schedule"
    # THE TWO RETRIEVAL DIALS A RUN HAS (`RunRequest.memory`, `memory_k`): a job sets them, and its words reach the model as written.
    memory: bool = True
    memory_k: int = 8
    # The capability envelope, parsed at load by `_parse_caps`. Authored tasks cannot set it
    # (`authored.WRITABLE`).
    caps: Caps = field(default_factory=Caps)
    # The kind of box this job runs in: a `core.sandbox.BoxKind` value, or "console" for trusted code in the
    # console process. Required: a job that says nothing is refused at load, not run in-process.
    box: str = field(kw_only=True)
    # When the job came to exist, epoch ms; `None` on the shipped schedule. The due arithmetic owes an
    # authored task nothing for a slot before it existed.
    created_ms: int | None = None
    # When the owner last changed when it runs, epoch ms, from the schedule overlay; `None` while they have not. It is
    # no part of the schedule itself, so two jobs that run alike are equal.
    edited_ms: int | None = field(default=None, compare=False)

    @property
    def zone(self) -> ZoneInfo:
        """The job's zone; `tz: "owner"` is the owner's, read now (`core.settings.tz.owner_zone`), so a task
        that follows the owner moves when the Settings zone does."""
        return owner_zone() if self.tz == OWNER_TZ else ZoneInfo(self.tz)

    @property
    def zone_name(self) -> str:
        """The zone as a person reads it: the owner's actual zone for `owner`."""
        return str(self.zone)

    @property
    def interval_ms(self) -> int:
        return int(self.on) * 60_000

    @property
    def hour_minute(self) -> tuple[int, int]:
        hour, _, minute = self.at.partition(":")
        return int(hour), int(minute)

    @property
    def when_text(self) -> str:
        """The schedule as a person reads it, one sentence composed here for every reader: "weekdays at
        07:00 America/Los_Angeles", "Wednesdays at 06:30 UTC", "every day at 05:50 UTC", "every 2 hours"."""
        if self.trigger == "tap":
            return "on tap"
        if self.every == "interval":
            minutes = int(self.on)
            hours, odd = divmod(minutes, 60)
            return f"every {minutes} minutes" if odd else "every hour" if hours == 1 else f"every {hours} hours"
        if self.every == "day":
            lead = "every day"
        elif self.every == "weekday":
            lead = "weekdays"
        elif self.every == "once":
            lead = f"once on {self.on}"
        else:
            lead = f"{DAY_NAMES[self.on]}s"
        return f"{lead} at {self.at} {self.zone_name}"

    @staticmethod
    def from_dict(data: dict) -> "Job":
        if not isinstance(data, dict):
            raise InvalidJob(f"a job must be an object, got {type(data).__name__}")
        try:
            name = str(data["name"]).strip()
            # A shipped job's words are its card's, once (`core/jobs/manifest.py`): the file holds none, so the record a run keeps of what it was asked is the card's summary.
            task = str(data["task"] if "task" in data else manifest_mod.card_for(str(data.get("handler") or "")).summary or data["task"]).strip()
        except KeyError as exc:
            raise InvalidJob(f"job is missing {exc}") from None
        if not name or not task:
            raise InvalidJob("a job needs a non-empty name and task")

        try:
            every, on = normalise_cadence(data.get("every", "day"), data.get("on", "mon"))
        except InvalidJob as exc:
            raise InvalidJob(f"{name}: {exc}") from None

        at = str(data.get("at", "07:00"))
        try:
            hour, minute = at.split(":")
            if not (0 <= int(hour) <= 23 and 0 <= int(minute) <= 59):
                raise ValueError
        except ValueError:
            raise InvalidJob(f"{name}: `at` must be HH:MM, got {at!r}") from None

        tz = str(data.get("tz", "")).strip()
        if not tz:
            raise InvalidJob(
                f"{name}: `tz` is required. Inheriting the host's zone means the job "
                f"follows your laptop to another city and fires at 3am there."
            )
        try:
            if tz != OWNER_TZ:
                ZoneInfo(tz)
        except (ZoneInfoNotFoundError, ValueError):
            raise InvalidJob(f"{name}: unknown timezone {tz!r}") from None

        if every == "week" and on not in WEEKDAYS:
            raise InvalidJob(f"{name}: `on` must be one of {sorted(WEEKDAYS)}, got {on!r}")

        # The daemon spends this as an attempt budget, so `0` or `-1` is refused rather than run once
        # anyway, and a fractional float is refused before coercion (`int(2.9)` is 2).
        attempts_raw = data.get("max_attempts", 1)
        if isinstance(attempts_raw, bool):
            # `bool` is an `int` subclass: `max_attempts: true` would read as 1, so it is refused.
            raise InvalidJob(
                f"{name}: `max_attempts` must be a whole number, got {attempts_raw!r}"
            )
        if isinstance(attempts_raw, float) and not attempts_raw.is_integer():
            raise InvalidJob(
                f"{name}: `max_attempts` must be a whole number, got {attempts_raw!r}"
            )
        try:
            max_attempts = int(attempts_raw)
        except (TypeError, ValueError, OverflowError):
            raise InvalidJob(
                f"{name}: `max_attempts` must be a whole number, "
                f"got {attempts_raw!r}"
            ) from None
        if max_attempts < 1:
            raise InvalidJob(
                f"{name}: `max_attempts` must be at least 1, got {max_attempts} — "
                f"a job that is never attempted is a job that should be `enabled: false`."
            )

        # Same shape as `max_attempts`: a value that is not a whole number is refused with a sentence, and a
        # fractional float is refused before coercion.
        memory_raw = data.get("memory_k", 8)
        if isinstance(memory_raw, bool):
            # Same bool hole as `max_attempts` above: `int(True)` is `1`.
            raise InvalidJob(
                f"{name}: `memory_k` must be a whole number, got {memory_raw!r}"
            )
        if isinstance(memory_raw, float) and not memory_raw.is_integer():
            raise InvalidJob(
                f"{name}: `memory_k` must be a whole number, got {memory_raw!r}"
            )
        try:
            memory_k = int(memory_raw)
        except (TypeError, ValueError, OverflowError):
            raise InvalidJob(
                f"{name}: `memory_k` must be a whole number, "
                f"got {memory_raw!r}"
            ) from None
        if memory_k < 0:
            raise InvalidJob(
                f"{name}: `memory_k` must not be negative, got {memory_k} — "
                f"use `memory: false` to turn retrieval off."
            )

        # Same shape as `max_attempts`: a raw `ValueError` would escape `authored.entries()`' `except
        # InvalidJob` and take the schedule down. A negative grace is refused (`0` already says "none"),
        # a fractional float is refused before coercion, and an infinite one is `InvalidJob`, not
        # `OverflowError`.
        grace_raw = data.get("catch_up_grace_min", 120)
        if isinstance(grace_raw, bool):
            # Same bool hole as `max_attempts` above: `int(True)` is `1`.
            raise InvalidJob(
                f"{name}: `catch_up_grace_min` must be a whole number, "
                f"got {grace_raw!r}"
            )
        if isinstance(grace_raw, float) and not grace_raw.is_integer():
            raise InvalidJob(
                f"{name}: `catch_up_grace_min` must be a whole number, got {grace_raw!r}"
            )
        try:
            catch_up_grace_min = int(grace_raw)
        except (TypeError, ValueError, OverflowError):
            raise InvalidJob(
                f"{name}: `catch_up_grace_min` must be a whole number, "
                f"got {grace_raw!r}"
            ) from None
        if catch_up_grace_min < 0:
            raise InvalidJob(
                f"{name}: `catch_up_grace_min` must not be negative, "
                f"got {catch_up_grace_min} — `0` is how a job says it never catches up."
            )

        # Stamped at creation for authored tasks; absent on the shipped schedule. Refused, not coerced, like
        # the other whole-number knobs.
        created_raw = data.get("created_ms")
        created_ms = None
        if created_raw is not None:
            if isinstance(created_raw, bool):
                raise InvalidJob(
                    f"{name}: `created_ms` must be a whole number, got {created_raw!r}"
                )
            if isinstance(created_raw, float) and not created_raw.is_integer():
                raise InvalidJob(
                    f"{name}: `created_ms` must be a whole number, got {created_raw!r}"
                )
            try:
                created_ms = int(created_raw)
            except (TypeError, ValueError, OverflowError):
                raise InvalidJob(
                    f"{name}: `created_ms` must be a whole number, "
                    f"got {created_raw!r}"
                ) from None
            if created_ms < 0:
                raise InvalidJob(
                    f"{name}: `created_ms` must not be negative, got {created_ms}"
                )

        # Whether the handler name exists is not this leaf's question: checking it imports
        # `core.jobs.builtin`. `schedule.load_jobs` asks it against the tracked file, the only place a
        # handler is written.
        handler = str(data.get("handler") or "").strip()

        model_raw = data.get("model") or ""
        model = model_raw.strip() if isinstance(model_raw, str) else None
        if model is None or (model and not all(model.partition("/")[::2])):
            raise InvalidJob(f"{name}: `model` is empty (the chat chain) or <provider>/<model>, got {model_raw!r}")

        kind = str(data.get("kind") or "").strip()
        if kind not in KINDS:
            raise InvalidJob(f"{name}: `kind` is empty or one of {', '.join(map(repr, KINDS[1:]))}, got {kind!r}")
        if kind and handler:
            raise InvalidJob(f"{name}: a {kind} runs no handler")

        trigger = str(data.get("trigger") or "schedule").strip()
        if trigger not in TRIGGERS:
            raise InvalidJob(f"{name}: `trigger` is one of {', '.join(map(repr, TRIGGERS))}, got {trigger!r}")

        box = data.get("box")
        if not isinstance(box, str) or not box.strip():
            raise InvalidJob(f"{name}: `box` is required — a box kind, or \"console\"")

        return Job(
            name=name,
            task=task,
            handler=handler,
            every=every,
            at=at,
            tz=tz,
            on=on,
            ns=data.get("ns"),
            tier=data.get("tier"),
            model=model,
            enabled=bool(data.get("enabled", True)) and trigger != "tap",
            connector=str(data.get("connector") or "").strip(),
            catch_up_grace_min=catch_up_grace_min,
            max_attempts=max_attempts,
            allow_cloud=bool(data.get("allow_cloud", False)),
            manual_approve=bool(data.get("manual_approve", False)),
            kind=kind,
            trigger=trigger,
            memory=bool(data.get("memory", True)),
            memory_k=memory_k,
            caps=_parse_caps(name, {} if data.get("caps") is None else data["caps"]),
            box=box.strip(),
            created_ms=created_ms,
        )

    @property
    def pick(self) -> tuple[str, str] | None:
        """`(slug, model)` for the run's `provider`, or None for the chain."""
        slug, _, model = self.model.partition("/")
        return (slug, model) if slug and model else None

    def to_caps(self) -> Caps:
        """The envelope this occurrence runs inside — parsed when the job loaded, so a
        bad number fails the load with a sentence rather than the run with a traceback."""
        return self.caps

    def attempt_s(self) -> float:
        """The longest one attempt may run, which the stale-row budget (`queue.refuse_if_live`) and the clock's self-watch (`selfwatch`) both size from: the cap
        for an agent job, and for a handler, whose work has no timeout of its own, the longer of the cap and `HANDLER_JOB_CAPABILITY_TTL_S`."""
        cap = self.caps.max_wall_clock_s
        return max(cap, HANDLER_JOB_CAPABILITY_TTL_S) if self.handler else cap

    def capability_s(self) -> float:
        """The life the daemon asks for a job's capability: one attempt and the margin (`HANDLER_JOB_CAPABILITY_MARGIN_S`). The gateway clamps it to the manifest's `ttl_secs_max`."""
        return self.attempt_s() + HANDLER_JOB_CAPABILITY_MARGIN_S


def at_time(job: Job, day: datetime) -> datetime:
    hour, minute = job.hour_minute
    # `fold=0` picks the FIRST of an ambiguous wall time (fall-back), keeping "once a day" true. A
    # nonexistent wall time (spring-forward) fires at the first instant after the gap.
    wall = day.replace(hour=hour, minute=minute, second=0, microsecond=0, fold=0)
    if wall.astimezone(UTC).astimezone(job.zone).replace(tzinfo=None) == wall.replace(tzinfo=None):
        return wall
    probe = wall.replace(fold=1).astimezone(UTC)    # before the gap closes
    before = probe.astimezone(job.zone).utcoffset()
    while probe.astimezone(job.zone).utcoffset() == before:
        probe += timedelta(minutes=1)
    return probe.astimezone(job.zone)


def once_at(job: Job) -> datetime:
    """The single occurrence of a one-off, in the job's zone. `from_dict` proved `on` a real date, and a
    one-off never scans the 8-day window: its date may sit months out."""
    year, month, day = (int(part) for part in job.on.split("-"))
    return at_time(job, datetime(year, month, day, tzinfo=job.zone))


def refuse_gone(job: Job, now_ms_value: int) -> None:
    """Refuse a one-off with no run ahead of it. For a write (a task made, a schedule changed), never for the load: the
    loader must keep reading a one-off that already fired."""
    if job.every == "once" and once_at(job).timestamp() * 1000 <= now_ms_value:
        raise InvalidJob(f"{job.name}: a one-off for {job.on} at {job.at} is in the past")

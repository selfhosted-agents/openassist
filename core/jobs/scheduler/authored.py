"""Standing tasks the owner wrote, as opposed to the twelve this repository ships.

The store is on the policy volume: only the console writes it. With no handler, an authored task is an
agent run of `task` through the full pipeline. It is a second file rather than a wider overlay:
`schedule.load_jobs`' overlay is a bare boolean per name, since a shipped job is reviewed in a diff.

- An authored task can never name a handler: letting a text field choose one is letting it choose code.
- Creating is not authorising: a task is born `enabled: false` whatever the caller says, and switching it
  on is the enabled overlay, a separate deliberate tap on a card showing the owner's own instructions.
- It may not spend unattended unless told: the default-off `allow_cloud` stops spend, not `manual_approve`.
"""

from __future__ import annotations

import contextlib
import json
import re
import unicodedata
from collections.abc import Iterator
from typing import Any

from core import datadir
from core.jobs.scheduler import job as job_mod
from core.jobs.scheduler.job import InvalidJob, Job, schedule_path
from core.settings import tz as _tz  # noqa: F401  (installs the zone `tz: "owner"` is read in, `job.owner_zone`)
from core.types import now_ms
from core.util import jsonstate

__all__ = [
    "TaskRefused", "STORE", "NAME_GRAMMAR", "as_name", "WRITABLE", "MAX_ATTEMPTS", "MAX_TASKS", "MAX_TASK_CHARS", "DELIVERS", "ABOUT",
    "path", "read", "entries", "tasks", "one_off_ahead", "create", "update", "remove", "about", "check", "SESSION_ID",
]

#: `authored-tasks.json`, on the POLICY volume (`datadir.policy_dir`), which the agent mounts read-only and
#: only the console writes: on the state volume the agent could rewrite a task's words under its enable bit.
#: The agent asks the console for a NEW task (`POST /courier/task`, `core/api/v1/roomdoor.py`); an edit or
#: a removal is the owner's route. Kept out of the tracked tree, which an upgrade replaces.
STORE = "authored-tasks.json"

#: A name is an identifier (the queue keys on (job, occurrence); `load_jobs` raises on duplicates),
#: shaped like a namespace.
NAME_GRAMMAR = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


def as_name(raw: object) -> str:
    """The key a name a person or a model wrote is stored under: "Daily Summary" is `daily_summary`, "7am digest" is `task_7am_digest`. Accents go, every run of anything but a letter or
    digit is one underscore, a name that does not start with a letter gets `task_` first, and it is cut at the 40 characters `NAME_GRAMMAR` allows. "" for a name with no letter or
    digit in it, which cannot become one; the store still checks what this returns."""
    plain = unicodedata.normalize("NFKD", str(raw or "")).encode("ascii", "ignore").decode("ascii")
    words = re.sub(r"[^a-z0-9]+", "_", plain.lower()).strip("_")
    if words and not words[0].isalpha():
        words = f"task_{words}"
    return words[:40].rstrip("_")

#: Fields an authored task may set. `handler` is absent and that absence IS the rail: an allowlist is a guard
#: a later edit must defeat deliberately, where a denylist is one it can forget to extend.
WRITABLE = ("name", "task", "every", "at", "tz", "on", "ns", "tier", "model", "kind",
            "allow_cloud", "manual_approve", "catch_up_grace_min", "max_attempts",
            # The retrieval dials. `caps` stays OUT: an authored task widening its own capability envelope is
            # what this allowlist exists to prevent.
            "memory", "memory_k",
            # THE OWNER'S WORDS ABOUT THE TASK, which no run reads: they say where its output goes and what the owner said.
            "space", "deliver", "said", "made_in", "made_in_session")

#: Where a task's output may be delivered. Today is a read (it draws the newest run's output of every task
#: that lists it), not a send: a push is a call out of the console, which only the sentinel may decide.
DELIVERS = ("today",)
#: The owner's words about a task, each with the longest it may be, and what an absent one reads as.
ABOUT = {"space": (40, ""), "said": (600, ""), "made_in": (120, "")}

#: The chat a task was made in, as a link for the screens (`core.sessions.rail.children`): the shape of a
#: session id and nothing more. Display, never power: no grant, card or tap reaches the chat through it. The
#: door stamps it from the capability of the turn that filed the task, never from what the room says.
SESSION_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

#: How many tasks the store holds and the longest instructions one carries: the clock parses this file every
#: tick and the room can file a task through the door, so neither is open-ended.
MAX_TASKS = 100
MAX_TASK_CHARS = 8000

#: The most attempts an authored task may ask for. A shipped job's retry count is a reviewed diff; an
#: authored task's instructions are free text, so the bound is the judgement and it is small.
MAX_ATTEMPTS = 3


class TaskRefused(ValueError):
    """The task was not written, and the message says what would make it acceptable."""


def path():
    return datadir.policy_dir() / STORE


_STATE = jsonstate.JsonState(lambda: path(), indent=2, sort_keys=True, newline=True)


@contextlib.contextmanager
def _locked() -> Iterator[None]:
    """The store under an exclusive lock: a create, an edit and a delete each read the file and write it back whole, and the room's door route and the owner's
    routes run on different request threads, so without it a POST racing an owner's delete could write the deleted task back."""
    with _STATE.locked():
        yield


def read() -> list[dict]:
    """Every authored task as raw dicts. Never raises: a corrupt store degrades to none.

    The scheduler reads this unattended, and a parse error that took the daemon down would stop the shipped
    jobs too, so a broken store costs the authored tasks and nothing else.
    """
    try:
        return _stored()
    except (OSError, json.JSONDecodeError):
        return []


def count() -> int:
    """How many tasks the owner has. Raises on a store that cannot be read, where `read` says none: the rail hides Tasks on a zero."""
    try:
        return len(_stored())
    except FileNotFoundError:
        return 0


def _stored() -> list[dict]:
    payload = json.loads(path().read_text(encoding="utf-8"))
    found = payload.get("tasks") if isinstance(payload, dict) else payload
    return [t for t in (found or []) if isinstance(t, dict)]


def entries() -> list[dict]:
    """The authored tasks as schedule entries, each one switched OFF.

    Validated here and dropped rather than raised: `load_jobs` builds `Job`s from these alongside the
    shipped entries, so one task that no longer parses must not take the whole schedule down.

    Dicts rather than `Job`s: `load_jobs` applies the enabled overlay to entries before building `Job`s, so
    joining as entries keeps the overlay the one lever that switches a task on. A finished `Job` would be
    born `enabled=True` (the dataclass default) past that lever.
    """
    out: list[dict] = []
    taken = _reserved_names()
    for entry in read():
        if str(entry.get("name")).strip() in taken:
            continue                          # a duplicate name fails the whole load
        # Born off, but for a reminder: it runs no agent, so creating it authorises nothing and it is due the first time its hour comes.
        candidate = {**entry, "handler": "", "box": "console", "enabled": entry.get("kind") == "reminder"}
        candidate.pop("caps", None)           # the envelope is not WRITABLE; a hand edit
        candidate.pop("connector", None)      # cannot widen it or gate on a connector
        try:
            Job.from_dict(candidate)          # validated HERE, dropped rather than raised
        except InvalidJob:
            continue
        out.append(candidate)
    return out


def tasks() -> list[Job]:
    """The authored tasks as `Job`s, skipping any that no longer validate.

    Skipped rather than raised because `load_jobs` runs on every tick and one bad task must not stop the
    shipped schedule. The surface reads the store through `read()`, so a skipped task stays visible.
    """
    out: list[Job] = []
    for entry in entries():
        try:
            out.append(Job.from_dict(entry))
        except InvalidJob:
            continue
    return out


def one_off_ahead(instructions: str) -> Job | None:
    """The one-off still to run that has these instructions: a model that doubts the time it gave files the task again under another name."""
    words = instructions.casefold().split()
    return next((job for job in tasks() if job.every == "once" and job.task.casefold().split() == words
                 and job_mod.once_at(job).timestamp() * 1000 > now_ms()), None)


def _reserved_names() -> set[str]:
    """The names the tracked schedule already uses.

    Read as raw JSON rather than through `load_jobs`, which reaches `core.jobs.builtin` and most of the
    tree: importing it here would put this store inside the largest import component. Read fresh, not
    cached: a new release can add a job.
    """
    try:
        payload = json.loads(schedule_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return set()
    entries = payload.get("jobs", []) if isinstance(payload, dict) else payload
    return {str(e.get("name")).strip() for e in (entries or []) if isinstance(e, dict)}


def _clean(fields: dict[str, Any], *, existing: dict | None = None) -> dict:
    entry = dict(existing or {})
    for key in WRITABLE:
        if key in fields:
            entry[key] = fields[key]

    name = str(entry.get("name", "")).strip().lower()
    if not NAME_GRAMMAR.match(name):
        raise TaskRefused(
            f"{name!r} is not a usable task name. Lower-case letters, digits and "
            f"underscores, starting with a letter, up to 40 characters — it is the key the "
            f"run queue uses, not a label."
        )
    entry["name"] = name

    # Authored tasks are agent runs. Written on every save, not merely left out of `WRITABLE`, so a
    # hand-edited store cannot smuggle a handler in.
    entry["handler"] = ""
    entry["box"] = "console"   # the agent loop runs in this process; no session box is claimed
    # Creating is not authorising: `enabled` is the schedule overlay's and this store never carries it.
    entry.pop("enabled", None)
    for flag in ("allow_cloud", "manual_approve"):
        if not isinstance(entry.get(flag, False), bool):
            raise TaskRefused(f"`{flag}` must be true or false, got {entry[flag]!r}")
        entry[flag] = entry.get(flag, False)
    # A reminder runs no agent: no model, no cloud, no tap, whatever the caller said, and it is delivered to
    # Today (`core.jobs.scheduler.reminder`).
    # A script runs no model either: it runs in the runner, and its card is what turns it on (`core.jobs.scheduler.script`).
    entry["kind"] = str(entry.get("kind") or "").strip()
    if entry["kind"] in ("reminder", "script"):
        entry.update(allow_cloud=False, manual_approve=False)
        entry.pop("tier", None)
        entry.pop("model", None)
    if entry["kind"] == "reminder":
        entry["deliver"] = ["today"]
    elif not entry["kind"]:
        entry.pop("kind")
    # Stored in canonical form: "mondays" is read back everywhere as `week` on `mon`.
    try:
        entry["every"], entry["on"] = job_mod.normalise_cadence(
            entry.get("every", "day"), entry.get("on", "mon"))
    except InvalidJob as exc:
        raise TaskRefused(str(exc)) from None
    if "max_attempts" in entry:
        raw = entry["max_attempts"]
        if isinstance(raw, bool):
            # `bool` is an `int` subclass: `max_attempts: true` would read as 1, so it is refused here, as in
            # `from_dict`.
            raise TaskRefused(f"`max_attempts` must be a whole number, got {raw!r}")
        if isinstance(raw, float) and not raw.is_integer():
            raise TaskRefused(f"`max_attempts` must be a whole number, got {raw!r}")
        try:
            asked = int(raw)
        except (TypeError, ValueError):
            raise TaskRefused("`max_attempts` must be a whole number from 1 to "
                              f"{MAX_ATTEMPTS}") from None
        if not 1 <= asked <= MAX_ATTEMPTS:
            raise TaskRefused(f"`max_attempts` must be from 1 to {MAX_ATTEMPTS}, got {asked}")
        entry["max_attempts"] = asked

    # An empty pick is the chat chain, stored as no key; a malformed one is refused below by the same `Job` the scheduler loads.
    if not str(entry.get("model") or "").strip():
        entry.pop("model", None)
    if len(str(entry.get("task", ""))) > MAX_TASK_CHARS:
        raise TaskRefused(f"the instructions are {len(str(entry['task']))} characters; the most is {MAX_TASK_CHARS}")
    _clean_about(entry)
    try:
        job = Job.from_dict({**entry, "enabled": False})
        # Only where the schedule is being written: a one-off that has run keeps its other fields editable.
        if existing is None or {"every", "on", "at", "tz"} & set(fields):
            job_mod.refuse_gone(job, now_ms())
    except InvalidJob as exc:
        raise TaskRefused(str(exc)) from None
    return entry


def _clean_about(entry: dict) -> None:
    """The owner's words about a task, kept as text and bounded: a space is a name in the same grammar a space has, `deliver` is
    a list of places this build can deliver to, and the sentences are cut off by refusing, never silently."""
    for key, (longest, empty) in ABOUT.items():
        value = entry.get(key, empty)
        if not isinstance(value, str):
            raise TaskRefused(f"`{key}` must be text, got {value!r}")
        value = value.strip()
        if len(value) > longest:
            raise TaskRefused(f"`{key}` is {len(value)} characters; the most is {longest}")
        if key == "space" and value and not NAME_GRAMMAR.match(value):
            raise TaskRefused(f"{value!r} is not a space's name")
        if value:
            entry[key] = value
        else:
            entry.pop(key, None)
    linked = entry.get("made_in_session", "")
    if not isinstance(linked, str) or (linked.strip() and not SESSION_ID.match(linked.strip())):
        raise TaskRefused("`made_in_session` must be a chat's id, up to 64 letters, digits, dashes and underscores")
    if linked.strip():
        entry["made_in_session"] = linked.strip()
    else:
        entry.pop("made_in_session", None)
    deliver = entry.get("deliver", [])
    if not isinstance(deliver, list) or any(not isinstance(d, str) for d in deliver):
        raise TaskRefused("`deliver` must be a list of places")
    unknown = [d for d in deliver if d not in DELIVERS]
    if unknown:
        raise TaskRefused(f"this build delivers to {', '.join(DELIVERS)}, not {', '.join(map(repr, unknown))}")
    if deliver:
        entry["deliver"] = list(dict.fromkeys(deliver))
    else:
        entry.pop("deliver", None)


def about(entry: dict | None) -> dict:
    """The owner's words about one authored task, for the schedule read: every key present, empty when absent."""
    entry = entry or {}
    return {"space": entry.get("space", ""), "deliver": list(entry.get("deliver") or []),
            "said": entry.get("said", ""), "made_in": entry.get("made_in", "")}


def check(**fields: Any) -> dict:
    """What `create` would write for these fields, validated the same way and written nowhere: the entry as it would be stored,
    or a `TaskRefused` that says what would make it acceptable. The one-sentence sheet shows this before the owner saves."""
    entry = _clean(fields)
    if entry["name"] in _reserved_names() or any(str(t.get("name")) == entry["name"] for t in read()):
        raise TaskRefused(f"you already have a task called {entry['name']!r}")
    return entry


def create(**fields: Any) -> Job:
    """Write one new task. It arrives switched OFF; turning it on is a separate act.

    A task that names no place to deliver to goes to Today, where its words are read (otherwise only the
    History log would hold it). An explicit `deliver=[]` is the caller's say-so and is kept."""
    entry = _clean({"deliver": ["today"], **fields})
    # Stamped here, never writable: the due arithmetic owes a job nothing before it existed, so a form must
    # not backdate its own first slot.
    entry["created_ms"] = now_ms()
    if entry["name"] in _reserved_names():
        raise TaskRefused(
            f"{entry['name']!r} is one of the jobs this build ships. Those are reviewed in a "
            f"diff and cannot be replaced from here — choose another name."
        )
    with _locked():
        current = read()
        if any(str(t.get("name")) == entry["name"] for t in current):
            raise TaskRefused(f"you already have a task called {entry['name']!r}")
        if len(current) >= MAX_TASKS:
            raise TaskRefused(f"you have {len(current)} tasks, the most there can be; delete one you no longer use first")
        _STATE.write({"tasks": [*current, entry]})
    return Job.from_dict({**entry, "enabled": entry.get("kind") == "reminder"})


def update(name: str, **fields: Any) -> Job:
    """Edit one task in place. The name may change; the rails may not."""
    with _locked():
        current = read()
        found = next((t for t in current if str(t.get("name")) == name), None)
        if found is None:
            raise TaskRefused(f"no task called {name!r}")
        entry = _clean(fields, existing=found)
        if entry["name"] != name:
            if entry["name"] in _reserved_names():
                raise TaskRefused(f"{entry['name']!r} is one of the jobs this build ships.")
            if any(str(t.get("name")) == entry["name"] for t in current):
                raise TaskRefused(f"you already have a task called {entry['name']!r}")
        _STATE.write({"tasks": [entry if str(t.get("name")) == name else t for t in current]})
    return Job.from_dict({**entry, "enabled": False})


def remove(name: str) -> bool:
    """Delete one task. Returns False when there was nothing to delete."""
    with _locked():
        current = read()
        kept = [t for t in current if str(t.get("name")) != name]
        if len(kept) == len(current):
            return False
        _STATE.write({"tasks": kept})
    return True

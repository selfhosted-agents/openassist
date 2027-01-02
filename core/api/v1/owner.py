
from __future__ import annotations

import contextlib
import json
import logging

from fastapi import Body, Depends, HTTPException, Request

from core.views import reads
from core.inference import chosen as chosen_mod
from core.inference import taskmodel as taskmodel_mod
from core.views.surfaces.chrome import CHROME
from core.jobs.scheduler import authored as authored_mod
from core.security import parks as parks_mod
from core.security import supersede as supersede_mod
from core.security import taskcard, taskterms
from core.jobs.scheduler import schedule as schedule_mod
from core.jobs.scheduler import sentence as sentence_mod
from core.types import now_ms
from core.api.v1._base import _conn, _loads, _writable, guarded, router
from core.api.v1.account import presence_always, require_presence
from core.security import firstrun as firstrun_mod
from core.security import presence as presence_mod
from core.security import presenceacts
from core.jobs.scheduler import queue as queue_mod
from core.tools import overlay as overlay_mod
from core.settings import bounds as bounds_mod
from core.settings import store as settings_mod
from core.settings import api_store as ui_prefs_store

_log = logging.getLogger(__name__)


@router.get("/schedule")
def schedule(request: Request) -> dict:
    with contextlib.closing(_conn(request)) as c:
        read = reads.schedule_dict(c)
    # WHAT A TASK THE OWNER WROTE IS HELD TO PER RUN, so the switch can say it before the owner turns it on: the amount they agreed to if it is on, else what a switch-on that names
    # none would agree to. A shipped job has no terms and no amount.
    for job in read.get("jobs", []):
        if job.get("authored") and job.get("kind") != "reminder":      # a reminder asks no model, so it has no amount
            job["budget_usd"] = _agreed_budget(str(job["name"]))
        # WHY NO MODEL CAN RUN IT, so the switch says so before it is pressed ("" when one can): a script and a reminder ask no model.
        job["no_model"] = taskmodel_mod.why_not(job) if job.get("authored") else ""
    return read


@guarded.post("/schedule/tasks", status_code=201)
def create_task(request: Request, body: dict = Body(default={})) -> dict:
    """Write one standing task the owner authored, switched OFF whatever this body says
    (`core/jobs/scheduler/authored.py`); `PUT /schedule/jobs/{name}/enabled` switches it on."""

    # Creating is not authorising: two acts, so a task nobody read cannot start running unattended.
    # An authored task has no `handler`, so the scheduler runs its `task` as an ordinary prompt
    # through `execute_task`, the door `openassist run` uses, with the router, the caps and the
    # gateway in front of it.
    # THE PICK DECIDES THE BILL: an agent task's `allow_cloud` comes from `taskmodel.pick` alone (as on `set_task_model`), so a body with no model, or with its own `allow_cloud`, cannot widen it.
    # No password here: saving writes the task off, and the card shows its model and where it runs. Presence is asked where it is switched on (`set_job_enabled`, the card's tap), the act that lets it run unattended.
    fields = {k: v for k, v in body.items() if k != "allow_cloud"}
    # An agent task's kind is empty (`Job.kind`), sent or not: the pick applies to it whichever way the body says so.
    if not str(fields.get("kind") or "").strip() and isinstance(fields.get("model", ""), str):
        fields.update(_picked(fields.get("model", "")))
    try:
        job = authored_mod.create(**fields)
    except TypeError as exc:
        raise HTTPException(400, {"error": "unknown_field", "detail": str(exc),
                                  "hint": "A task carries a name, instructions, a cadence, "
                                          "and a timezone."}) from exc
    except authored_mod.TaskRefused as exc:
        raise HTTPException(400, {"error": "task_refused", "detail": str(exc)}) from exc
    # SAVE FILES THE CARD AND NOTHING ELSE (W6): the task is off, and the one card that shows its words, when it runs and what a run may spend is what turns it on.
    card = _file_the_card(request, job.name)
    if job.kind == "reminder":
        return {"name": job.name, "enabled": True, "approval": None, "hint": "It runs nothing: its words show on Today at that time."}
    return {"name": job.name, "enabled": False, "approval": card,
            "hint": "It is written and switched off. One card is waiting for your tap to turn it on."}


def _picked(model: str) -> dict:
    """`taskmodel.pick` as the routes say it: a model no enrolled provider lists now is a 400."""
    try:
        return taskmodel_mod.pick(model)
    except ValueError as exc:
        raise HTTPException(400, {"error": "bad_value", "detail": str(exc)}) from None


def _file_the_card(request: Request, name: str) -> int | None:
    """The `TASK:create` card for the task just written (`core.security.taskcard`): None when one already waits."""
    entry = next((e for e in authored_mod.entries() if str(e.get("name")) == name), None)
    if entry is None or entry.get("kind") == "reminder":      # a reminder runs no agent: nothing to turn on
        return None
    with contextlib.closing(_writable(request)) as conn:
        return taskcard.file(conn, entry, budget_usd=DEFAULT_TASK_BUDGET_USD)


#: The longest sentence a task is said in, and how many names are tried for it before it is sent back to be said another way.
_SENTENCE_MAX = 600
_NAME_TRIES = 20
_NAME_ROOM = 36

@guarded.post("/schedule/tasks/understand")
def understand_task(request: Request, body: dict = Body(default={})) -> dict:
    """A sentence read as the fields of a task and WRITTEN NOWHERE: the same fields `POST /schedule/tasks` takes, validated by the same
    rules, with the schedule as a person says it. No model reads it (`core/jobs/scheduler/sentence.py`); what comes back is exactly what a save
    would store, so the sheet that shows it shows no more than it will do. `tz` is the owner's zone and is required: a task is saved with one."""
    sentence, tz = str((body or {}).get("sentence") or ""), str((body or {}).get("tz") or "")
    if not tz:
        raise HTTPException(400, {"error": "bad_value", "detail": "expected {\"sentence\": text, \"tz\": the owner's time zone}"})
    if len(sentence) > _SENTENCE_MAX:
        raise HTTPException(400, {"error": "too_long", "detail": f"a task is said in at most {_SENTENCE_MAX} characters"})
    try:
        said = sentence_mod.read(sentence, tz=tz)
    except sentence_mod.Unclear as exc:
        raise HTTPException(400, {"error": "unclear", "detail": str(exc)}) from None
    except (ValueError, KeyError):                                  # a zone the system does not know
        raise HTTPException(400, {"error": "bad_value", "detail": f"{tz!r} is not a time zone"}) from None
    # WHAT THE CARD WILL SAY, so the sheet shows no less than the card it files (W6): the budget a run is held to, and nothing pre-allowed.
    # `no_model`: why a task saved with no model picked (the chat chain, held to this machine) could not be switched on, for the sheet to ask for one.
    answer = {**_as_saved(said, said.rest, sentence, tz), "budget_usd": DEFAULT_TASK_BUDGET_USD, "pre_allows": [], "no_model": taskmodel_mod.why_not({})}
    # THE SAME SENTENCE AS A REMINDER, when it can be one: the sheet says which it will save. `plain` is false where the words alone may not be enough.
    if (asked := sentence_mod.reminder(said.rest)) is not None:
        words, plain = asked
        answer["reminder"] = {**_as_saved(said, words, sentence, tz, kind="reminder"), "plain": plain}
    return answer


def _as_saved(said: sentence_mod.Reading, words: str, sentence: str, tz: str, **kind: str) -> dict:
    """The fields a save of `words` on the schedule `said` takes, under the first free name, and that schedule as a person says it. Writes nothing."""
    # A name another task has is told apart by what the instruction goes on to say; only the same instruction filed again is numbered.
    same = any(str(t.get("task")) == words for t in authored_mod.read())
    for name in sentence_mod.names(words, distinct=not same, tries=_NAME_TRIES, room=_NAME_ROOM):
        try:
            entry = authored_mod.check(name=name, task=words, every=said.every, on=said.on, at=said.at, tz=tz,
                                       said=sentence.strip(), deliver=["today"], **kind)
            break
        except authored_mod.TaskRefused as exc:
            if "already have" not in str(exc):
                raise HTTPException(400, {"error": "task_refused", "detail": str(exc)}) from exc
    else:
        raise HTTPException(400, {"error": "task_refused", "detail": "every name this sentence suggests is taken; say it another way"})
    job = schedule_mod.Job.from_dict({**entry, "handler": "", "box": "console", "enabled": False})
    return {"fields": {k: entry[k] for k in ("name", "task", "every", "on", "at", "tz", "said", "deliver", "kind") if k in entry}, "when": job.when_text,
            "title": reads.title_of(entry["name"])}


@guarded.put("/schedule/tasks/{name}/model", dependencies=[Depends(presence_always)])
def set_task_model(name: str, body: dict = Body(default={})) -> dict:
    """The model a task the owner wrote runs on: `{"model": "<provider>/<model>"}`, or `""` for the chat chain. Only a model an enrolled provider lists now, so a
    typo is not stored as a task that fails every night. It changes no instructions, so the terms the owner agreed to stand.

    THE PICK IS THE OWNER'S SAY-SO ABOUT SPEND, written with it: a task may use a model that bills you only when the owner picked one, so a cloud model sets the task's
    `allow_cloud` and a local model or the chain clears it (a run held to this machine refuses a cloud model, which would make the pick a task that never runs). What it may
    spend is still its budget's, held at the sentinel."""

    model = (body or {}).get("model")
    if not isinstance(model, str):
        raise HTTPException(400, {"error": "bad_value", "detail": "expected {\"model\": \"<provider>/<model>\"}, or \"\" for the chat chain"})
    fields = _picked(model)
    try:
        job = authored_mod.update(name, **fields)
    except authored_mod.TaskRefused as exc:
        status = 404 if "no task called" in str(exc) else 400
        raise HTTPException(status, {"error": "no_such_task" if status == 404 else "task_refused", "detail": str(exc)}) from exc
    chosen_mod.owner_chose([chosen_mod.pair_of(fields["model"])], source="task")
    return {"name": job.name, "model": job.model, "allow_cloud": job.allow_cloud}


@guarded.delete("/schedule/tasks/{name}")
def delete_task(request: Request, name: str) -> dict:
    """Remove one authored task. Shipped jobs are unreachable from here: `authored.remove` only
    touches the authored store, so it cannot delete a rail somebody reviewed in a diff."""

    if not authored_mod.remove(name):
        raise HTTPException(404, {"error": "no_such_task", "detail": f"no task {name!r}"})
    taskterms.withdraw(name)
    # The calls it parked for the morning go with it (the sentinel closes them): a tap that raced this meets 'no open park'.
    parks_mod.close_task(name, "the task was removed")
    # The switch and the saved schedule go with the task, so a name filed again is not already on, nor on the old one's schedule.
    overlay_mod.clear_key("schedule", name, nest="jobs")
    overlay_mod.clear_key("schedule", name, nest="cadence")
    overlay_mod.clear_key("schedule", name, nest="edited")
    # A card that asked to turn it on has nothing left to turn on: withdrawn, not left to a tap that would find no task.
    _withdraw_turn_on_card(request, name, "withdrawn: the task was deleted")
    return {"name": name, "removed": True}


def _withdraw_turn_on_card(request: Request, name: str, why: str) -> None:
    """Close the `TASK:create` card still waiting for this task, as withdrawn: the card asks for what has since happened (the task is on) or cannot (it is gone)."""
    with contextlib.closing(_writable(request)) as conn:
        waiting = reads.waiting_ids(conn, taskcard.RULE, f"{taskcard.TRACE_PREFIX}{name}")
        supersede_mod.withdraw_cards(conn, waiting, why)


@guarded.post("/schedule/jobs/{name}/run")
def run_job_now(request: Request, name: str) -> dict:
    """Run one job now as its OWN occurrence, so a 14:00 briefing never consumes tomorrow's 07:00
    slot. 409 when it cannot start: a live row (`queued` counts) or no clock to sweep it."""

    # ONE IMPLEMENTATION OF "RUN IT NOW": the `run_job` tool and this button both go through
    # `queue.start_now`, since two paths to one act drift.
    with contextlib.closing(_writable(request)) as conn:
        try:
            job_run_id, _at = queue_mod.start_now(conn, name, tapped=True)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail={
                "error": "not_found", "hint": str(exc)}) from None
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail={
                "error": "conflict", "hint": str(exc)}) from None

    # The occurrences table updates over the live stream as the job reports; this
    # response is the receipt, not the result.
    return {"started": True, "job": name, "occurrence": job_run_id}


def _declared_enabled() -> dict[str, bool]:
    """Each job's SHIPPED on/off; False for an authored task, which is born off. The overlay
    drops a value equal to its default, so ON is only recorded against False."""
    raw = json.loads(schedule_mod.schedule_path().read_text(encoding="utf-8"))
    declared = {str(e.get("name")): bool(e.get("enabled", True))
                for e in (raw.get("jobs") or []) if isinstance(e, dict)}
    declared.update({str(e.get("name")): bool(e.get("enabled", False))
                     for e in authored_mod.entries()})
    return declared


#: What one run of a task may spend on a metered model when the owner names nothing, and the most they may name. 0 is a task that stays on this machine.
DEFAULT_TASK_BUDGET_USD = taskcard.DEFAULT_BUDGET_USD
MAX_TASK_BUDGET_USD = taskcard.MAX_BUDGET_USD


def switch_on(name: str, budget_usd: float) -> None:
    """Agree to a task's terms and switch it on: the act the switch route and the tap on its `TASK:create` card both are, so the terms the sentinel reads are
    written the same way whichever the owner used. `LookupError` for a task the store no longer holds; `ValueError` for one no model can run; `OSError` when the terms
    cannot be written (it stays off)."""
    declared = _declared_enabled()
    authored = next((e for e in authored_mod.entries() if str(e.get("name")) == name), None)
    if authored is None or name not in declared:
        raise LookupError(name)
    if why := taskmodel_mod.why_not(authored):
        raise ValueError(why)
    taskterms.agree(authored, budget_usd=budget_usd)
    _chosen(authored)
    overlay_mod.write_key("schedule", name, True, default=declared[name], nest="jobs")


def _chosen(entry: dict) -> None:
    """The model a task is pinned to, told to the vault as the owner's choice: switching the task on is the owner's act (it asks for their presence), so a task saved by a sentence or a
    body that named a model can call it once it is on, as on `set_task_model`. A task on the chat chain names none."""
    chosen_mod.owner_chose([chosen_mod.pair_of(entry.get("model"))], source="task")


def _agreed_budget(name: str) -> float:
    """What the terms on file for this task hold it to per run, or the default where it has none (it is off, or its terms predate the amount)."""
    kept = taskterms.read().get(name, {}).get("budget_usd")
    if isinstance(kept, bool) or not isinstance(kept, (int, float)) or not 0 <= kept <= MAX_TASK_BUDGET_USD:
        return DEFAULT_TASK_BUDGET_USD
    return float(kept)


def _budget_of(body: dict | None, name: str) -> float:
    """The per-run budget the owner agreed to with the switch-on. A number, zero or more, finite, within reason. Where they name none, the amount already agreed to stands (a second tap on
    a task that is on is not a new amount, and 0, a task that stays on this machine, is an amount), and a task with no terms yet gets the default."""
    named = (body or {}).get("budget_usd")
    if named is None:
        return _agreed_budget(name)
    if isinstance(named, bool) or not isinstance(named, (int, float)) or not 0 <= named <= MAX_TASK_BUDGET_USD:
        raise HTTPException(400, {"error": "bad_value", "detail": f"budget_usd is a number of dollars from 0 to {MAX_TASK_BUDGET_USD:g}; 0 keeps the task on this machine"})
    return float(named)


def _refuse_tap_only(name: str) -> None:
    """A job with no clock (`trigger: tap`) has no switch to turn on and no cadence to move: it runs when the owner taps it."""
    if any(job.name == name and job.trigger == "tap" for job in schedule_mod.load_jobs()):
        raise HTTPException(409, {"error": "tap_only", "detail": "It has no clock. It runs when you tap it."})


@guarded.put("/schedule/jobs/{name}/enabled")
def set_job_enabled(request: Request, name: str, body: dict = Body(default={})) -> dict:
    """A job's on/off. The handler, caps and cloud reach are a rail reviewed in a diff: a
    form-rewritable entry is an unattended run. Off stops scheduling, not a run already going."""
    enabled = (body or {}).get("enabled")
    if not isinstance(enabled, bool):
        raise HTTPException(400, {"error": "bad_value",
                                  "detail": "expected {\"enabled\": true or false}"})
    try:
        declared = _declared_enabled()
    except (OSError, ValueError) as exc:
        raise HTTPException(409, {"error": "schedule_unreadable", "detail": str(exc)}) from None
    if name not in declared:
        raise HTTPException(404, {"error": "no_such_job",
                                  "detail": f"Nothing in the schedule is called {name!r}."})
    if enabled:
        _refuse_tap_only(name)
    # TURNING A TASK ON IS A STANDING PERMISSION, so it asks for the password as the task's card does (rt-31); off never does.
    require_presence(request, high_stakes=enabled, act=presenceacts.task_on(name))
    # THE TAP IS THE AGREEMENT: switching a task the owner wrote on writes its terms for the sentinel (the instructions as they stand now),
    # and switching it off takes them away. A shipped job has no terms and needs none.
    authored = next((e for e in authored_mod.entries() if str(e.get("name")) == name), None)
    # A TASK NO MODEL CAN RUN IS NOT SWITCHED ON: it would say it is on and fail at its first run (`taskmodel.why_not`). Off is never refused.
    if authored is not None and enabled and (why := taskmodel_mod.why_not(authored)):
        raise HTTPException(409, {"error": "no_model", "detail": why})
    if authored is not None and enabled:
        try:
            taskterms.agree(authored, budget_usd=_budget_of(body, name))
        except OSError as exc:
            raise HTTPException(503, {"error": "terms_unwritable",
                                      "detail": f"the task's terms could not be written, so it was not switched on ({exc.strerror or type(exc).__name__})"}) from None
        _chosen(authored)
    overlay_mod.write_key("schedule", name, enabled, default=declared[name], nest="jobs")
    if authored is not None and enabled:
        # THE SWITCH IS THE SAME AGREEMENT THE TURN-ON CARD ASKS FOR: the card would only find the task already on, and a waiting card counts as needing the owner.
        _withdraw_turn_on_card(request, name, "withdrawn: the task was switched on from its own page")
    if authored is not None and not enabled:
        taskterms.withdraw(name)
        parks_mod.close_task(name, "the task was switched off")
    return {"name": name, "enabled": enabled}


def _declared_jobs() -> dict[str, dict]:
    """Each job's raw declared entry (the tracked file's, or an authored task's) by name,
    UNDECORATED by the overlays: the base a cadence edit validates and diffs against."""
    raw = json.loads(schedule_mod.schedule_path().read_text(encoding="utf-8"))
    declared = {str(e.get("name")): e for e in (raw.get("jobs") or []) if isinstance(e, dict)}
    declared.update({str(e.get("name")): e for e in authored_mod.entries()})
    return declared


#: The cadence fields a form may move — the four `Job` uses to compute a due-time. Anything
#: else about a job (its handler, its caps, whether it may reach the cloud) stays a rail.
_CADENCE_FIELDS = ("every", "on", "at", "tz")


def _hhmm(raw: str) -> str:
    """Zero-padded `HH:MM`: `Job.from_dict` accepts "3:00" too, and stored unpadded, a PUT of the
    job's own cadence would differ from the declared one ("3:00" != "03:00") and pin an override."""
    hour, _, minute = str(raw or "").partition(":")
    try:
        return f"{int(hour):02d}:{int(minute):02d}"
    except ValueError:
        return str(raw or "")


def _slot_moves(base: dict, name: str, new: schedule_mod.Job) -> bool:
    """Whether the newest slot of `new` is another than that of the schedule the job has now. One that both share is the same
    run, still owed until it is taken, so saving a schedule as it stands, or "weekdays" for "every day", stamps nothing."""
    saved = (overlay_mod.nested(overlay_mod.read("schedule"), "cadence") or {}).get(name)
    try:
        was = schedule_mod.Job.from_dict({**base, **(saved if isinstance(saved, dict) else {})})
    except schedule_mod.InvalidJob:                       # an override that does not load: the save puts it right
        return True
    moment = now_ms()
    return schedule_mod.previous_due(was, moment) != schedule_mod.previous_due(new, moment)


@guarded.put("/schedule/jobs/{name}", dependencies=[Depends(presence_always)])
def set_job_cadence(request: Request, name: str, body: dict = Body(default={})) -> dict:
    """A job's cadence, validated by building the SAME `Job` the scheduler loads, not a second
    copy of its grammar. A value equal to the declared cadence removes the overlay key."""
    fields = {k: body.get(k) for k in _CADENCE_FIELDS if body.get(k) is not None}
    if not fields:
        raise HTTPException(400, {"error": "bad_value",
                                  "detail": f"expected at least one of {_CADENCE_FIELDS}"})
    try:
        declared = _declared_jobs()
    except (OSError, ValueError) as exc:
        raise HTTPException(409, {"error": "schedule_unreadable", "detail": str(exc)}) from None
    base = declared.get(name)
    if base is None:
        raise HTTPException(404, {"error": "no_such_job",
                                  "detail": f"Nothing in the schedule is called {name!r}."})
    _refuse_tap_only(name)
    try:
        validated = schedule_mod.Job.from_dict({**base, **fields})
        schedule_mod.refuse_gone(validated, now_ms())
    except schedule_mod.InvalidJob as exc:
        raise HTTPException(400, {"error": "bad_cadence", "detail": str(exc)}) from None
    cadence = {"every": validated.every, "on": validated.on, "at": _hhmm(validated.at),
              "tz": validated.tz}
    default_cadence = {"every": base.get("every", "day"), "on": base.get("on", "mon"),
                       "at": _hhmm(base.get("at", "07:00")), "tz": base.get("tz", "UTC")}
    if _slot_moves(base, name, validated):
        # WHEN IT WAS CHANGED, so the clock tells an edit from a zone that moved (`schedule.ran_already`). Written first: a pass between
        # the two writes never reads the new schedule without it.
        overlay_mod.write_key("schedule", name, now_ms(), nest="edited")
    overlay_mod.write_key("schedule", name, cadence, default=default_cadence, nest="cadence")
    return {"name": name, **cadence}


@router.get("/settings")
def get_settings(request: Request, conversation: str | None = None) -> dict:
    """Every lever and its `source` (the default, or "because you set it"). It returns the
    REGISTRY, so a surface renders from it: a new lever is one entry in `core/settings/store.py`."""

    with contextlib.closing(_conn(request)) as c:
        return settings_mod.describe(c, conversation=conversation)


@router.get("/policy")
def get_policy() -> dict:
    """The bounds the Limits page draws: value, range, source (`the file` or `you`), floor, and the words to print (`label`, `unit`,
    `display`, `range_display`, `note`). Only the keys `core/settings/bounds.SERVED` names, never the policy document."""

    return {"bounds": bounds_mod.rows()}


@guarded.put("/settings")
def put_settings(request: Request, body: dict = Body(...)) -> dict:
    """Move one or more levers; guarded because it writes and can widen spend. ALL-OR-NOTHING:
    every value is validated before any is committed, so one typo changes nothing."""

    # Nothing here can reach `config/policy.json`: a preference and a rail are different lifecycles.
    values = (body or {}).get("values")
    if not isinstance(values, dict) or not values:
        raise HTTPException(400, {
            "error": "no_values", "detail": "expected {\"values\": {key: value}}"})
    scope = str((body or {}).get("scope") or settings_mod.GLOBAL)
    scope_id = str((body or {}).get("scope_id") or "")
    source = str((body or {}).get("source") or "owner")

    models = any(str(key).startswith("models.") for key in values)
    if models:
        # A ROUTING FILE THAT CANNOT BE READ REFUSES A MODELS SAVE BEFORE ANYTHING IS WRITTEN: the save would rewrite a malformed overlay
        # as only the key saved, and the vault's chosen-models record would then be replaced by that smaller set.
        try:
            chosen_mod.routing_pairs(strict=True)
        except chosen_mod.RoutingUnreadable as exc:
            _log.warning("a Models save was refused: a routing file could not be read (%s)", exc)
            raise HTTPException(409, {
                "error": "routing_unreadable",
                "detail": f"nothing was saved: the model settings file could not be read ({exc}); fix or remove it, then save again",
                "hint": f"The file is {exc.path}. Reset model choices on the Models page sets it aside and puts the shipped choices back."}) from None

    with contextlib.closing(_writable(request)) as c:
        # A VALUE THAT LOOSENS ASKS FOR THE PASSWORD (rt-31); a value that narrows never does.
        chat = scope_id if scope == settings_mod.CONVERSATION else None
        loose = _loosening(c, values, conversation=chat)
        require_presence(request, high_stakes=bool(loose), loosening=loose if scope == settings_mod.GLOBAL else frozenset(),
                         act=_settings_act(c, values, loose, conversation=chat) if loose else None)
        try:
            # `set_values`, not a per-key loop: a file-bound lever (`models.chain`, an `ask.*`
            # family) writes straight to its overlay with no transaction, so a loop could put an
            # earlier key on disk before a later key's failure reached `c.rollback()`, which undoes
            # only the `settings` table. `ask.*` can only narrow (`core/settings/store.py`).
            saved = settings_mod.set_values(
                c, values, scope=scope, scope_id=scope_id, source=source)
        except settings_mod.UnknownSetting as exc:
            c.rollback()
            # `hint`, not a bespoke key: the app normalises every error to `{error, detail, hint?}`
            # (core/api/door.py) and silently drops anything else, so it would arrive empty.
            raise HTTPException(404, {
                "error": "unknown_setting", "detail": f"no such setting: {exc.args[0]}",
                "hint": "known settings: " + ", ".join(sorted(settings_mod.REGISTRY)),
            }) from None
        except settings_mod.ReadOnly as exc:
            # The store refuses it for every writer; the reason is the sentence the Models page shows.
            c.rollback()
            raise HTTPException(400, {"error": "read_only", "detail": str(exc)}) from None
        except settings_mod.BadValue as exc:
            c.rollback()
            raise HTTPException(400, {"error": "bad_value", "detail": str(exc)}) from None
        if values.get("setup.state") == "done":
            # THE FIRST-RUN STEPS ARE OVER, so their grace is too (`core/security/firstrun.py`); setting it back to new reopens nothing.
            firstrun_mod.end(c, now_ms=now_ms())
        c.commit()
        if models:
            chosen_mod.settings_saved()
        return {"saved": saved,
                "settings": settings_mod.describe(
                    c, conversation=scope_id if scope == settings_mod.CONVERSATION else None)}


@guarded.post("/settings/ntfy/test")
def ntfy_test(request: Request) -> dict:
    """Post the one fixed test line to the saved topic as `job:ntfy-test`. 409 `no_topic` or 400
    `bad_topic`, both before any ask."""
    from core.jobs import builtin as builtin_mod                       # noqa: PLC0415
    from core.jobs import ntfy as ntfy_mod                             # noqa: PLC0415

    with contextlib.closing(_writable(request)) as c:
        try:
            if ntfy_mod.target(c) is None:
                raise HTTPException(409, {"error": "no_topic", "detail": "no ntfy topic is set; save one first"})
        except ntfy_mod.BadTarget as exc:
            raise HTTPException(400, {"error": "bad_topic", "detail": str(exc)}) from None
        # The owner's principal holds no `ntfy_post`, so the declared job runs it and the sentinel
        # decides.
        job = next(j for j in schedule_mod.load_jobs() if j.name == builtin_mod.NTFY_TEST_JOB)
        outcome = builtin_mod.handler_for(job.handler)(c, job)
    return {"sent": outcome.status == "ok", "detail": outcome.detail, "trace_id": outcome.trace_id}


def _loosening(conn, values: dict, *, conversation: str | None) -> frozenset[str]:
    """The keys of `values` whose write loosens what the assistant may do (`presence.setting_loosens`, a closed table that asks for a
    key it does not name). An unknown key is `set_values`' to refuse."""
    loose = set()
    for setting, value in values.items():
        try:
            before = settings_mod.get(conn, setting, conversation=conversation)
        except settings_mod.UnknownSetting:
            continue
        if presence_mod.setting_loosens(setting, before, value):
            loose.add(str(setting))
    return frozenset(loose)


def _settings_act(conn, values: dict, loose: frozenset[str], *, conversation: str | None) -> str:
    """The loosening keys of a settings write, each named with its old and new value, for the password sheet."""
    declared = settings_mod.registry()
    return presenceacts.setting_writes(
        (key, declared[key].label if key in declared else key, settings_mod.get(conn, key, conversation=conversation), values[key])
        for key in sorted(loose))


@guarded.delete("/settings/{key}")
def delete_setting(request: Request, key: str, scope: str = "global",
                   scope_id: str = "") -> dict:
    """Drop an override so the declared default applies again — the undo for the screen."""
    # DROPPING AN OVERRIDE TO A LOOSER DEFAULT asks for the password (rt-31): the default is read off the registry, the value in force off the store.
    setting, chat = key, (scope_id if scope == settings_mod.CONVERSATION else None)
    declared = settings_mod.registry().get(key)
    with contextlib.closing(_conn(request)) as peek:
        try:
            before = settings_mod.get(peek, setting, conversation=chat)
            # WHAT WILL BE IN FORCE AFTER, not the declared default: a conversation's row cleared leaves the global value, an override included.
            after = settings_mod.get(peek, setting) if chat else declared.default
        except settings_mod.UnknownSetting:
            before = after = None
    loosens = declared is not None and presence_mod.setting_loosens(key, before, after)
    label = declared.label or key if declared is not None else key
    act = presenceacts.setting_default(key, label, after) if after == getattr(declared, "default", None) else presenceacts.setting(key, label, before, after)
    require_presence(request, high_stakes=loosens, act=act if loosens else None)

    with contextlib.closing(_writable(request)) as c:
        try:
            cleared = settings_mod.clear(c, key, scope=scope, scope_id=scope_id)
        except settings_mod.UnknownSetting:
            raise HTTPException(404, {
                "error": "unknown_setting", "detail": f"no such setting: {key}"}) from None
        if key == "setup.state":
            # DROPPING THE STEPS' MARKER takes away the row the first-run grace reads its end from, so the grace ends here, for good.
            firstrun_mod.end(c, now_ms=now_ms())
        c.commit()
    return {"cleared": cleared, "key": key, "scope": scope}


@router.get("/ui/layout")
def get_layout(request: Request) -> dict:
    """The page layout and the look prefs. Not the theme: each browser keeps its own, so a row an older build left is not served as the instance's."""
    with contextlib.closing(_conn(request)) as c:
        rows = reads.ui_layout(c)
    return {row["key"]: _loads(row["json"]) for row in rows}


@guarded.put("/ui/layout")
def put_layout(request: Request, body: dict = Body(...)) -> dict:
    """Guarded though it writes only panel order: a write is guarded like every other,
    mechanically, since each "harmless" carve-out would be re-judged for every new endpoint."""
    if not isinstance(body, dict):
        raise HTTPException(400, {"error": "bad_layout", "detail": "expected an object"})
    if "theme" in body:
        raise HTTPException(400, {"error": "bad_layout", "detail": "theme is each browser's own and the server keeps none"})
    for key, allowed in CHROME.items():
        if key in body and body[key] is not None and body[key] not in allowed:
            raise HTTPException(400, {"error": "bad_layout", "detail": (
                f"{key} must be one of {', '.join(allowed)}, or null for the default")})
    with contextlib.closing(_writable(request)) as c:
        ui_prefs_store.save_ui_prefs(c, body, now=now_ms())
    return {"saved": sorted(body)}


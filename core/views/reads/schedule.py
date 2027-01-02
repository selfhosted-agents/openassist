"""The Automation page's read: the clock, the queue, and what waits on a human.

Split out of the flat `core/views/reads.py` —
one module per read subject, bodies moved verbatim. The package `__init__` re-exports
every public name, so all nine consumers kept their `core.views.reads` spelling. The module
docstring's rule is unchanged and worth restating: nothing in this package opens a
transaction or mutates a row.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable

from core.views.reads import occurrence_cost
from core.views.reads import parked as parked_mod
from core.runs import refusal as refusal_mod
from core.jobs.scheduler import authored as authored_mod
from core.jobs.scheduler import honest as honest_mod
from core.jobs.scheduler import outcomes as outcomes_mod
from core.jobs.scheduler import output as job_output
# AT MODULE LEVEL, and it was deferred inside `schedule_dict` beside three imports that
# genuinely have to be. `core.jobs.scheduler.queue` reaches for sqlite3 and `core.types` and
# nothing else, so it joins no cycle and costs no import graph — and one automation's own
# page needs it too, which would have made a second deferred site for one module in one
# file. A deferred import that dodges nothing only costs the reader a question.
from core.jobs.scheduler import queue as queue_mod
from core.jobs.scheduler import schedule as schedule_mod
from core.jobs.scheduler.schedule import next_run, running_jobs
from core.security import jobledger, rails
from core.types import now_ms
from core.util.parkfiles import TASK_LEG_PREFIX
from core.jobs.scheduler import liveness as liveness_mod
from core.jobs.manifest import CLOUD_SEND, GROUPS, SENDS, card_for
from core.inference import taskmodel as taskmodel_mod


#: The actors live writers stamp, mapped to the job whose card owns them: the curate pass stamps `curation`.
_STAMPED_BY = {"curation": "job:curate"}


def own_task_count() -> int:
    """How many tasks the owner wrote, off their store alone: for the `counts` frame, which cannot afford `schedule_dict`. Raises when the store cannot be read."""
    return authored_mod.count()


def tasks_on() -> list[dict]:
    """The tasks the owner wrote that are switched on, as the fields `taskmodel.why_not` reads: what Health asks of them."""
    return [{"name": job.name, "model": job.model, "allow_cloud": job.allow_cloud, "kind": job.kind}
            for job in running_jobs() if job.enabled and not job.handler]


def _writes_by_job(conn: sqlite3.Connection) -> dict[str, int]:
    """`actor -> notes changed in the last 7 days`, one query for every card.

    Read from `memory_writes`, which is where a write is durable and reconstructable, and
    never from the job's own last-run summary: a summary is what the pass SAID it did, and
    the point of putting a number on the card is to show what it actually did. Seven days
    rather than all time so a pass that stopped working a fortnight ago reads as zero
    instead of coasting on its history.

    `committed_ms`, NOT `intent_ms`, and that is the whole subject of this function. The two
    columns are two different facts: `safe_write` appends its `intent` record before it writes
    the temp file, re-hashes and calls `os.replace`, so a row whose `committed_ms` is NULL is a
    write that was ANNOUNCED and then refused for divergence — or interrupted by a restart —
    with the note on disk unchanged. Counting those made the card say a note had been changed
    when nothing on disk had moved, for the seven days the window then held it, and it
    disagreed with `/api/v1/brains/health` and the morning briefing, both of which have always
    counted `committed_ms >= ?`. One definition of "a write this job actually made", and it is
    the landing, because the card's own sentence is "how many notes it has actually changed".
    The crash window is still findable — it is what the audit ledger shows as uncommitted
    — but it is not a changed note and must not be counted as one.

    THE `#<id>` SUFFIX IS FOLDED IN, and that is the difference between a card that counts
    an approved pass and one that does not. A job stamps `job:categorise` on its own nightly
    writes and `job:categorise#7` on the writes an approved proposal produced — so grouping
    on the raw actor put the owner-approved half under a key no consumer ever looks up.
    Both readers here wanted the job, never the proposal: this module asks for
    `job:<name>` and `core/jobs/scheduler/output.py` slices `actor[4:]`. The proposal id is still
    on the row in `memory_writes`, which is where "which approval produced this write" is
    actually answered.

    Only `job:` actors and `_STAMPED_BY` are folded. Everything else — a terminal, a run's own trace — keeps
    its actor whole, because for those the full string IS the identity.
    """
    since = now_ms() - 7 * 86_400_000
    try:
        rows = conn.execute(
            "SELECT actor, COUNT(*) AS n FROM memory_writes WHERE committed_ms >= ? "
            "GROUP BY actor", (since,)).fetchall()
    except sqlite3.Error:
        return {}
    folded: dict[str, int] = {}
    for row in rows:
        actor = str(row["actor"] or "")
        if not actor:
            continue
        key = actor.split("#", 1)[0] if actor.startswith("job:") else _STAMPED_BY.get(actor, actor)
        folded[key] = folded.get(key, 0) + int(row["n"])
    return folded


#: The two bounds this read takes from the policy file's `agent` block (`config/policy.json`):
#: the history page the screen is sent, and how many `job_runs` rows the strips are read from.
#: Read on every call, so an edit applies at once; read once at import too, so a file that lacks
#: one, or carries a bad one, stops the start naming `agent.<key>`.
HISTORY_LIMIT = "schedule_history_limit"
RECENT_ROWS_MAX = "schedule_recent_rows_max"
rails.agent_required_positive_int(HISTORY_LIMIT)
rails.agent_required_positive_int(RECENT_ROWS_MAX)


#: How many past firings of one job its history bar carries. Twelve, as the Tasks list draws them, and a fixed
#: length because that is what makes the bars of two tasks comparable: a bar count that varies is a second
#: variable the eye has to hold.
_RECENT_PER_JOB = 12


def _recent_by_job(conn: sqlite3.Connection, per_job: int = _RECENT_PER_JOB,
                   rows_max: int | None = None) -> dict[str, list[str]]:
    """`job -> its last few outcomes, newest first`, in ONE query for the whole screen.

    Sixteen calls to `queue.recent(job=…)` would answer the same question and would make the
    clock's read grow a query per job forever. The window is bounded by rows rather than by
    time on purpose: a strip is about the last few firings, and a job that ran twice in
    March should show those two rather than an empty week.
    """
    rows = conn.execute(
        "SELECT job, status FROM job_runs ORDER BY scheduled_for DESC, id DESC "
        "LIMIT ?", (rows_max or rails.agent_required_positive_int(RECENT_ROWS_MAX),)).fetchall()
    out: dict[str, list[str]] = {}
    for row in rows:
        got = out.setdefault(str(row["job"]), [])
        if len(got) < per_job:
            got.append(str(row["status"] or ""))
    return out


def _said_by_the_record(conn: sqlite3.Connection, rows: list[dict]) -> list[dict]:
    """Each occurrence's `reason` (the model's last words for a run that finished ok), with the record's word for a task run that parked a step: the model's account
    of a call that was parked ("the file has been created") is not printed."""
    for row in rows:
        row["reason"] = parked_mod.says(conn, str(row.get("trace_id") or ""), row.get("status"), row.get("reason"))
    return rows


def _code_of(conn: sqlite3.Connection, last: dict | None) -> tuple[str | None, str | None]:
    """`outcomes.code_of` for a job's last occurrence, and the plugin whose tools filled the window when that is why it failed: from the run's refusal facts
    (one statement, only for a failed one)."""
    if not last:
        return None, None
    trace = str(last.get("trace_id") or "")
    failed = str(last.get("status") or "") in outcomes_mod.FAILED
    facts = refusal_mod.read_many(conn, [trace]).get(trace) if trace and failed else None
    ran = bool(trace) and failed and conn.execute("SELECT 1 FROM runs WHERE trace_id = ?", (trace,)).fetchone() is not None
    code = outcomes_mod.code_of(last.get("status"), last.get("reason"), facts, ran=ran)
    return code, (facts or {}).get("plugin") if code == outcomes_mod.TOOLS_FILL_WINDOW else None


def _calls_of(row: dict | None, called: dict[str, int]) -> int | None:
    """How many tool calls the occurrence's model run made: none recorded is 0. Only a task's leg (`task-leg:<id>`) is a model run: a shipped job's and a reminder's traces
    carry no tool call by design and are no answer, so they and an occurrence with no trace have nothing to count (None, which the pages say "Finished")."""
    trace = str((row or {}).get("trace_id") or "")
    return called.get(trace, 0) if trace.startswith(TASK_LEG_PREFIX) else None


def _with_outcome(conn: sqlite3.Connection, rows: list[dict]) -> list[dict]:
    """Each occurrence with what its row on the page needs to say how it ended in the word the list says (`frontend/src/kernel/lib/runOutcome.ts`): the console's code for why
    (`outcomes.code_of`, read from the occurrence's own reason before `_said_by_the_record` rewrites it), the plugin it names, as the Tasks list's row does, and how many tool calls its
    run made, in one statement for the page."""
    called = honest_mod.tool_calls(conn, [str(r["trace_id"]) for r in rows if r.get("trace_id")])
    for row in rows:
        row["code"], row["plugin"] = _code_of(conn, row)
        row["tool_calls"] = _calls_of(row, called)
    return rows


def _newest_taken() -> Callable[[str], int | None]:
    """The newest occurrence the clock took of a job, by name, from one read of its ledger; None for every job where the
    ledger cannot be read, as the clock takes it."""
    claims = jobledger.read_claims()
    return claims.newest if claims is not None else lambda _job: None


#: What a task the owner wrote says of itself where a shipped job's card would: its glyph, what it reads and what it writes, by kind (`""` an
#: agent task, `script`, `reminder`). The rule for every task is one (`words.ts` says it too): changes wait for the owner's OK.
_OWN = {"": ("spark", "As allowed per run", "Waits for your OK"),
        "script": ("box", "As allowed per run", "Waits for your OK"),
        "reminder": ("bell", "Nothing", "A card on Today")}

#: The longest the one line of a task's own row runs before it is cut at a word.
_GIST_CHARS = 60


def _gist(job) -> str:
    """The one line a task the owner wrote says of itself: the first line of what it was told to do, cut at a word when long. A script says what it is, not its first command."""
    if job.kind == "script":
        return "Runs your script"
    line = next((l.strip() for l in job.task.splitlines() if l.strip()), "")
    return line if len(line) <= _GIST_CHARS else line[:_GIST_CHARS].rsplit(" ", 1)[0].rstrip(",.;:") + "…"


def title_of(name: str) -> str:
    """A job as a person reads its name: the shipped job's card title, else the name made readable (`_title`)."""
    return card_for(name).title or _title(name)


def _facts(job, background: str) -> dict:
    """What a row says about a job, in one shape for both kinds: a shipped job's from its card (`core/jobs/manifest.py`), a task the owner
    wrote from its own record. `model_use` is where its model asks go (`none` asks no model, `unset` asks one and none is set up, `here`, `cloud`): a shipped job asks the
    background role's model (`background`, asked once for the payload), a task the owner's leave to use models that bill them (`allow_cloud`)."""
    if job.handler:
        card = card_for(job.name)
        facts = {"title": title_of(job.name), "summary": card.summary, "group": card.group, "icon": card.icon,
                 "touches": {"reads": card.reads, "writes": card.writes, "sends": [SENDS[key] for key in card.sends]},
                 "asks_model": card.asks_model, "model_use": background if card.asks_model else "none",
                 "how": card.how, "produces": card.produces}
    else:
        icon, reads, writes = _OWN[job.kind]
        asks = not job.kind
        # NO MODEL SET UP AT ALL IS NOT "ON THIS MACHINE": a task that asks one and finds none says so (`taskmodel.NO_MODEL`).
        unset = asks and taskmodel_mod.why_not({"model": job.model, "allow_cloud": job.allow_cloud}) == taskmodel_mod.NO_MODEL
        facts = {"title": title_of(job.name), "summary": _gist(job), "group": "", "icon": icon,
                 "touches": {"reads": reads, "writes": writes, "sends": []},
                 "asks_model": asks, "model_use": ("unset" if unset else "cloud" if job.allow_cloud else "here") if asks else "none",
                 "how": "", "produces": ""}
    # A MODEL NOT ON THIS MACHINE IS SENT WHAT THE JOB READS: said once for both kinds, so "Sends" never says nothing over a cloud model.
    if facts["model_use"] == "cloud":
        facts["touches"]["sends"].append(CLOUD_SEND)
    return facts


def schedule_dict(conn: sqlite3.Connection, limit: int | None = None) -> dict:
    """The clock, the queue, and what is waiting on a human.

    `limit` is the history page; left out it is `agent.schedule_history_limit`.

    All of it read-only, like everything else this module serves. A dashboard that could
    approve something would put the approval chokepoint behind a web page with no
    authentication in front of it.
    """
    from core.security.approvals import pending_approvals

    # Asked ONCE, before the jobs, so every row in one payload is qualified by the same
    # observation. The same call answers the system-health pill: two indicators
    # deriving the same claim from different inputs is how a screen contradicts a pill.
    scheduler = liveness_mod.state(conn)
    if limit is None:
        limit = rails.agent_required_positive_int(HISTORY_LIMIT)
    # Read here, outside the try below, which turns any exception into a page-level `error`
    # string: a bad policy file must refuse, not render as a schedule that failed to load.
    scan_rows = rails.agent_required_positive_int(RECENT_ROWS_MAX)

    jobs: list[dict] = []
    shipped: set[str] = set()
    error = None
    try:
        # `manifest`, not `builtin`: this read model wants one sentence of copy per job,
        # and reaching for it through the module that imports every handler pulled the
        # memory engine and the eval suite into a screen render.

        owned = {str(t.get("name")): t for t in authored_mod.read()}
        writes_7d = _writes_by_job(conn)
        recent_by_job = _recent_by_job(conn, rows_max=scan_rows)
        all_jobs = running_jobs()
        shipped = {job.name for job in all_jobs if job.handler}
        output_7d = job_output.by_job(conn, all_jobs, card_for, writes_7d)
        background = taskmodel_mod.background_reach() if any(job.handler and card_for(job.name).asks_model for job in all_jobs) else "here"
        newest = _newest_taken()
        lasts = {job.name: queue_mod.last_outcome(conn, job.name) for job in all_jobs}
        called = honest_mod.tool_calls(conn, [str(last["trace_id"]) for last in lasts.values() if last and last.get("trace_id")])
        for job in all_jobs:
            last = lasts[job.name]
            jobs.append({
                "name": job.name,
                # The sentence a person reads, and the fields a form edits — two shapes
                # on purpose. The card used to split the sentence back apart to prefill
                # its editor, so "Wednesdays at 06:30" could never have been said.
                "when": job.when_text,
                # A job with no clock (`trigger: tap`) has no cadence to draw: its fields are empty, not the defaults of a clock it does not have.
                "every": job.every if job.trigger != "tap" else "", "on": job.on if job.trigger != "tap" else "", "at": job.at if job.trigger != "tap" else "",
                "tz": job.tz, "zone": job.zone_name,
                "max_attempts": job.max_attempts,
                "enabled": job.enabled,
                "box": job.box,
                "allow_cloud": job.allow_cloud,
                # THE MODEL THE TASK IS PINNED TO, `<slug>/<model>`; empty when it runs on the owner's chain.
                "model": job.model,
                # WHOSE JOB THIS IS, and it decides what the card may offer. A shipped job
                # is a reviewed Python handler and the screen must not offer to delete or
                # rewrite one; an authored task is the owner's own sentence and the screen
                # is the only place the owner will read it back. Computed from the handler
                # rather than carried as a flag: an authored task cannot have a handler by
                # construction (`authored._clean` writes `""` on every save), so the
                # absence IS the fact and there is no second field to fall out of step.
                "authored": not job.handler,
                # THE OWNER'S OWN WORDS ABOUT A TASK THEY WROTE, kept beside it and read by nothing that runs it: the space it belongs
                # to, where its output is delivered, what was said and where it was made. An absent one is empty, never a default.
                **authored_mod.about(owned.get(job.name)),
                # Whether each scheduled run waits for the owner's tap. Only ever true for
                # an authored task today, but sent for every row: the card renders the
                # fact, not the provenance.
                "manual_approve": job.manual_approve,
                # The instructions themselves, for the tasks whose instructions are prose.
                # Withheld for builtins deliberately: their card says it (`how`), once.
                "instructions": job.task if not job.handler else "",
                # `script`: the instructions are a shell script, run in the runner with no model; `reminder`: words delivered as they stand.
                "kind": job.kind,
                # WHAT IT IS AND WHAT IT TOUCHES, once (`_facts`): title, summary, group, icon, chips, whether it asks a model and the whole account in `how`.
                # `trigger` is `tap` for a job that runs only when the owner taps it. The count below is the honest half of the sentence: a pass can claim to file
                # notes and have filed none for a fortnight, and the card that shows only the claim is the one that reads as working.
                **_facts(job, background),
                "trigger": job.trigger,
                "writes_7d": writes_7d.get(f"job:{job.name}", 0),
                # WHATEVER IT PRODUCES, not only notes. Absent rather than zero when this
                # kind has no counter, because on a card zero means "it produced nothing"
                # and absent means "nobody looked", and rendering the second as the first
                # is how a working pass comes to read as idle.
                "output_7d": output_7d.get(job.name),
                # TWO DIFFERENT FACTS, and the screen needs both. `next_ms` is when this job
                # WOULD fire — a cron calculation off the job's own flag. `will_fire` is
                # whether anything is running that would honour it. Rendering the first
                # without the second is what made a stopped daemon and a healthy one draw
                # the same screen, on the one screen whose entire subject is what happens
                # while you are not in the room.
                "will_fire": bool(job.enabled and scheduler.get("alive")),
                "next_ms": next_run(job, now_ms(), newest(job.name)) if job.enabled else None,
                "last_status": (last or {}).get("status"),
                "last_reason": parked_mod.says(conn, str((last or {}).get("trace_id") or ""), (last or {}).get("status"), (last or {}).get("reason")),
                "last_trace_id": (last or {}).get("trace_id"),
                # WHY IT FAILED, as a code (`core/jobs/scheduler/outcomes.py`), for the Tasks list to say in plain words: worked out from the occurrence's status and the console's own record, never
                # from what the model said. Absent for an occurrence that did not fail.
                "last_code": (why := _code_of(conn, last))[0],
                "last_plugin": why[1],
                # HOW MANY TOOL CALLS ITS RUN MADE (`honest.tool_calls`), so a run that ended `ok` having called none reads "Answered" and not "Finished". None without a trace.
                "last_tool_calls": _calls_of(last, called),
                "last_occurrence": (last or {}).get("id"),
                "last_finished_ms": (last or {}).get("finished_ts"),
                # THE LAST SEVEN OUTCOMES, so the card can draw a strip rather than one
                # word. `last_status` says how the newest firing went and says nothing
                # about which of four automations is the one to open — which is the
                # question a list of automations exists to answer.
                "recent": recent_by_job.get(job.name, []),
            })
    except Exception as exc:  # a broken schedule file must still render as a page
        error = f"{type(exc).__name__}: {exc}"

    return {
        "jobs": jobs,
        # The groups the shipped jobs fold into, in the order the page shows them.
        "groups": [{"key": key, "label": label} for key, label in GROUPS],
        "upcoming": _upcoming(days=7),
        "error": error,
        "scheduler": scheduler,
        # WHY A CONNECTOR JOB MAY BE ABSENT: `connections` is `ok` or `unreachable` for the
        # last read of which connectors are connected, and `connections_read_ms` when.
        **schedule_mod.connections(),
        # Each occurrence carries what its run cost, joined at read time from the
        # ledger — the only place the number is true — rather than stored on the row.
        # `builtin`: a shipped upkeep job's firing (the memory pass, a sweep), which the mark and the tray's Working group leave alone (`docs/specs/feel.md`).
        "history": [{**row, "builtin": row["job"] in shipped, "title": title_of(str(row["job"]))}
                    for row in _said_by_the_record(conn, _with_outcome(conn, occurrence_cost.attach(conn, queue_mod.recent(conn, limit=limit))))],
        "history_limit": limit,  # a full page means older runs exist; a short one is all of them
        "approvals": pending_approvals(conn),
        # THERE ARE NO PLAN-WINDOW READINGS here: this product does not model a plan, so
        # such a section could never fill. What an automation may spend is its
        # caps and, on a metered provider, the daily budget the admission gate reads.
    }


def _title(name: str) -> str:
    """A job's name as a person reads it: `morning_brief` is "Morning brief", and a name taken before (`write_the_file_2`) is "Write the file (2)", not a word of the name."""
    words = re.sub(r"^(.*[a-z])_(\d{1,2})$", r"\1 (\2)", name).replace("_", " ").strip()
    return words[:1].upper() + words[1:] if words else name


def next_job(conn: sqlite3.Connection, now: int) -> dict | None:
    """The next run the clock will make, as `{title, at}`: the soonest after `now` of every enabled job, by the cron the daemon itself uses (`next_run`). `None` when no job is due to fire, and when the scheduler
    is not running (`liveness.state`: a time on a clock nobody is winding is not a promise); an `alive` it cannot tell (`None`) is not a no."""
    if liveness_mod.state(conn).get("alive") is False:
        return None
    soonest: tuple[int, str] | None = None
    newest = _newest_taken()
    for job in running_jobs():
        at = next_run(job, now, newest(job.name)) if job.enabled else None
        if at is not None and (soonest is None or at < soonest[0]):
            soonest = (at, job.name)
    return None if soonest is None else {"title": title_of(soonest[1]), "at": soonest[0]}


#: How many occurrences of ONE job the week strip will carry. Nothing in the shipped
#: schedule runs more than daily, so eight is a full week with a day of slack — and it is a
#: bound rather than a fit: a job configured to fire more often should crowd its own column
#: and stop, not make this response grow without limit.
_UPCOMING_PER_JOB = 8


def _upcoming(days: int = 7) -> list[dict]:
    """What is scheduled to fire between now and `days` from now.

    THE SAME CRON, NOT A SECOND ONE. `next_run` is the arithmetic the daemon itself uses to
    decide when a job is due, called forward from its own answer. A week strip computed
    from a re-implementation of the schedule format would be a picture of what a different
    program would do — and this screen's whole subject is what happens while nobody is
    watching, which is exactly the claim nobody is in a position to check by eye.

    Disabled jobs are absent rather than greyed: `next_ms` is already None for them on the
    card above, for the same reason. "It would fire on Tuesday if it were on" is a sentence
    about a hypothetical schedule.
    """
    horizon = now_ms() + days * 86_400_000
    out: list[dict] = []
    newest = _newest_taken()
    for job in running_jobs():
        if not job.enabled:
            continue
        at = now_ms()
        for _ in range(_UPCOMING_PER_JOB):
            at = next_run(job, at, newest(job.name)) or 0
            if not at or at > horizon:
                break
            out.append({"job": job.name, "at_ms": at, "allow_cloud": job.allow_cloud})
    return sorted(out, key=lambda row: row["at_ms"])


# ------------------------------------------------------------------ one automation ----


def job_run_count(conn: sqlite3.Connection) -> int:
    """How many job runs the table holds: the export asks `schedule_dict` for every one."""
    return conn.execute("SELECT COUNT(*) FROM job_runs").fetchone()[0]

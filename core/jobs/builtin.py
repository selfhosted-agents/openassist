"""Builtin jobs: scheduled work that is *code*, not a prompt.

Most scheduled work should be an ordinary task through `core.agent.loop.run.execute_task`; a job skipping the
router and the gateway would be a hole. Builtins are the exceptions: Python we wrote, giving no model any
tools, so there is nothing for the gateway to authorise. `curate`, the idle-conversation flush and the two
analyst jobs ask a model, in this process on the background role's model (`core.jobs.asker`), for JSON
the closed schema and grounding and echo checks filter before anything is written. Curation is
`extract` then `curate` under one job name and run row, and can change only a day's note, `MEMORY.md` and
a person's file.

They do not skip the ledger: each gets a real run row, so any model call has somewhere to be recorded.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta

from core.db.events import SqliteEventSink
from core.security import capability as capability_mod
from core.security import rails as rails_mod
from core.security import turn as turn_mod
from core.types import Caps, new_id, now_ms
from core.types import MEMORY_NS
from core.memory import ports as memory_types
from core.jobs import asker as asker_mod
from core.jobs import embed as embed_mod
from core.jobs import flush as flush_mod
from core.jobs import marks as marks_mod
from core.jobs import modelswatch
from core.jobs import tidyplan
from core.memory.factory import service as memory_service
from types import SimpleNamespace

__all__ = ["BuiltinOutcome", "Blocked", "Failed", "handler_for", "run_curate_job", "curate_now", "CURATE_JOB",
           "preview_tidy", "apply_tidy",
           "run_curation_agreement_job", "flush_idle", "AGREEMENT_JOB", "run_verify_chain_job",
           "run_security_reader_job", "run_call_text_prune_job", "run_models_watch_job", "run_analyst_job", "run_analyst_controls_job", "run_skill_learn_job",
           "run_ntfy_test_job", "NTFY_TEST_JOB", "run_topics_job", "run_ideas_job"]

#: The curation job's name, in `config/schedule.json` and on its run rows.
CURATE_JOB = "curate"
#: The jobs after which the private marks are rebuilt: they are what changes the notes the marks are made of.
MARK_JOBS = (CURATE_JOB,)
#: What a confirmed tidy-up says of extraction: it ran no extraction, as its preview ran none.
TIDY_NO_EXTRACT = "extraction left to the nightly run"
#: The weekly agreement line's job name, in `config/schedule.json` and on its run rows.
AGREEMENT_JOB = "curation-agreement"
#: The test post's job name: `POST /settings/ntfy/test` runs it, as `job:ntfy-test`.
NTFY_TEST_JOB = "ntfy-test"

#: `memory_decisions` retention: `/memory/changes` reads only the newest `limit` (default 30) runs, so a
#: row older than this is unreachable.
DECISION_RETENTION_DAYS = 90


def _sweep_old_decisions(conn: sqlite3.Connection) -> None:
    """Delete `memory_decisions` rows whose own curate run started over `DECISION_RETENTION_DAYS` ago.

    Rides the curate pass right after `_write_decisions`, in its own commit, so it needs no job of its own."""
    cutoff = now_ms() - DECISION_RETENTION_DAYS * 86_400_000
    with conn:
        conn.execute(
            "DELETE FROM memory_decisions WHERE trace_id IN "
            "(SELECT trace_id FROM runs WHERE job = ? AND started_ts < ?)",
            (CURATE_JOB, cutoff))


#: Days of `memory_access` (`core.memory.adapters.access`) rows kept. Swept by nightly curation like
#: `_sweep_old_decisions`; a night that stops early leaves them for the next.
ACCESS_RETENTION_DAYS = 90


def _sweep_old_access(conn: sqlite3.Connection) -> None:
    """Delete `memory_access` rows older than `ACCESS_RETENTION_DAYS`, in a commit of their own."""
    cutoff = now_ms() - ACCESS_RETENTION_DAYS * 86_400_000
    with conn:
        conn.execute("DELETE FROM memory_access WHERE ts < ?", (cutoff,))


def _write_decisions(conn: sqlite3.Connection, trace_id: str, decisions: list[dict]) -> None:
    """One row per claim decision, under this run's trace (migration 090), read back for `/memory/changes`.

    `runs.output` and `job_runs.reason` carry only the summary line, since both are read as prose
    everywhere; a structured list belongs in its own table. A `dropped-sensitive` claim is
    `curate.SENSITIVE_PLACEHOLDER`, never the refused text. Keyed on `(trace_id, seq)`; rewriting a run's
    list replaces it.
    """
    if not decisions:
        return
    with conn:
        for seq, item in enumerate(decisions):
            conn.execute(
                "INSERT OR REPLACE INTO memory_decisions "
                "(trace_id, seq, claim, decision, audit_id) VALUES (?, ?, ?, ?, ?)",
                (trace_id, seq, str(item.get("claim") or ""),
                 str(item.get("decision") or ""), str(item.get("audit_id") or "") or None))


class Blocked(RuntimeError):
    """Raised by a builtin's `work` when it could not do its job for a reason the owner can fix (only "no
    local model"). `_run_maintenance_job` makes it the `blocked` outcome on both rows, never a silent `ok`;
    `detail` keeps what happened before the block."""

    def __init__(self, reason: str, *, detail: str = "") -> None:
        super().__init__(reason)
        self.detail = detail or reason


class Failed(RuntimeError):
    """Raised by a builtin's `work` when part of it failed after other parts did their work: the job's
    `failed` outcome, with `detail` saying everything the run did."""

    def __init__(self, reason: str, *, detail: str = "") -> None:
        super().__init__(reason)
        self.detail = detail or reason


@dataclass
class BuiltinOutcome:
    status: str
    trace_id: str
    detail: str = ""


def _job_ttl_s(job, manifest: dict) -> float:
    """The capability's life: `Job.capability_s` (one attempt plus a minute), else the manifest's ceiling.

    A handler's wall-clock cap is not enforced on its work, so it is not what this is sized from. The gateway
    clamps to the manifest's ceiling, held at or above this by `tests/deploy/test_turn_ttl_ceiling.py`."""
    ask = getattr(job, "capability_s", None)
    if ask:
        return float(ask())
    return float(manifest[job.name].get("ttl_secs_max") or 0)


def _run_maintenance_job(conn: sqlite3.Connection, job, *, work, by_hand: bool = False, source: str | None = None) -> BuiltinOutcome:
    """The shared shell every builtin runs inside, giving each a real run row in the ledger. `by_hand` marks the row the owner's
    (`BY_HAND_SOURCE`), which Changes reads: the owner's press, never a claim of a run's own. `source` tags a run of the clock's own that Changes names
    for what it is (`IDLE_SOURCE`)."""
    trace_id = new_id()
    sink = SqliteEventSink(conn)
    started = now_ms()
    sink.start_run(trace_id, f"[job] {job.name}", MEMORY_NS, job.tier or "cheap", "builtin",
                   Caps(), started, raw_prompt=job.task, source=memory_types.BY_HAND_SOURCE if by_hand else source)
    with conn:
        conn.execute("UPDATE runs SET job = ? WHERE trace_id = ?", (job.name, trace_id))

    minted = False
    try:
        cap = ""
        manifest = (rails_mod.effective()[0].get("jobs") or {})
        if job.name in manifest:
            # SECURITY: a manifest job runs as its own principal (`job:<name>`), never the standing bearer:
            # a failed mint fails the job. `begin_turn` raises where a bearer is held and no mint came back;
            # "" means no bearer at all (a bare dev run).
            cap = turn_mod.begin_turn(trace_id, job=job.name, ttl_s=_job_ttl_s(job, manifest))
            minted = bool(cap)
        with capability_mod.use(cap):
            detail = work(conn, trace_id)
    except Blocked as exc:
        sink.finish_run(trace_id, "blocked", now_ms(), exc.detail)
        return BuiltinOutcome("blocked", trace_id, exc.detail)
    except Failed as exc:
        sink.finish_run(trace_id, "error", now_ms(), exc.detail)
        return BuiltinOutcome("failed", trace_id, exc.detail)
    except Exception as exc:
        reason = f"{type(exc).__name__}: {exc}"
        sink.finish_run(trace_id, "error", now_ms(), reason)
        return BuiltinOutcome("failed", trace_id, reason)

    finally:
        if minted:
            turn_mod.end_turn(trace_id)
        if job.name in MARK_JOBS:
            marks_mod.request_rebuild()
            embed_mod.request()

    sink.finish_run(trace_id, "ok", now_ms(), detail)
    return BuiltinOutcome("ok", trace_id, detail)


#: How many days before yesterday the nightly run looks for one it did not finish. It reads one of them a night.
EARLIER_DAYS = 7


def _unfinished(conn: sqlite3.Connection, before: str) -> str:
    """The newest of the `EARLIER_DAYS` before the day `before` that its last curation left facts of, or "".

    The run's own line says so (`LEFT_OVER`), so a fact that was read and turned down never brings its day back."""
    said = [r[0] for r in conn.execute("SELECT output FROM runs WHERE job = ? AND started_ts >= ? AND output NOT LIKE 'preview:%' "
                                       "ORDER BY started_ts DESC, rowid DESC", (CURATE_JOB, now_ms() - (EARLIER_DAYS + 2) * 86_400_000))]
    for back in range(1, EARLIER_DAYS + 1):
        day = (date.fromisoformat(before) - timedelta(days=back)).isoformat()
        note = f"{memory_types.DAILY_DIR}/{day}.md"
        last = next((line for line in said if f"from {note}: " in line or f"nothing to curate in {note}" in line), "")   # a day with no live claim left is finished
        if memory_types.LEFT_OVER.format(day=day) in last:
            return day
    return ""


def _extract_then_curate(conn: sqlite3.Connection, trace_id: str, *, day: str | None,
                         attended: bool, snapshot_reason: str = "nightly", plan=None, catch_up: bool = False) -> str:
    """`extract(day)` then `curate(day)` against the SAME calendar day, computed once
    (`core.memory.adapters.clock`).

    A failed extraction does not skip curation. `attended` is resolved by `run_curate_job`/`curate_now` from
    trusted state and only threaded here: it decides whether curation's derived promotions reach
    `MEMORY.md` (the owner's own claims are written either way).

    Both passes' decisions go to `memory_decisions` before the outcome is decided. Then: `Failed` when either
    pass failed; else `Blocked` when either had no local model or `MEMORY.md` is still full after one
    consolidation; else `ok`. Each carries the whole summary. `plan` is a confirmed tidy preview
    (`core.jobs.tidyplan`): extraction is skipped and curation replays it, making what the owner saw.
    """

    # ONE snapshot, before extraction writes the day's note; curation then skips its own.
    memory = memory_service(conn)
    if refusal := memory.snapshot_before_curate(snapshot_reason):
        raise Failed(refusal)
    the_day = day or memory.memory_day(days_ago=1)
    # No asker: the passes that need no model still run, and the run is `blocked` with `why_not` below.
    asker, why_not = asker_mod.for_run(conn, trace_id)
    try:
        # Each conversation of the day is asked whether it read outside text, as the flush asks it: a word typed in one that did is not `[own]`.
        extracted = (memory_types.ExtractionSummary(day=the_day, why=TIDY_NO_EXTRACT) if plan is not None
                     else memory.extract(day=the_day, trace_id=trace_id, asker=asker,
                                         tainted=lambda session_id: flush_mod.tainted(conn, session_id)))
    except Exception as exc:                                              # noqa: BLE001
        said = _said_of(exc)
        extracted = memory_types.ExtractionSummary(
            day=the_day, why=f"extraction failed: {said}", failed=said)
    try:
        curated = memory.curate(trace_id=trace_id, day=the_day, attended=attended,
                                asker=tidyplan.Replay(plan) if plan is not None else asker, snapshot=False)
    except Exception as exc:                                              # noqa: BLE001
        said = _said_of(exc)
        curated = memory_types.CurationSummary(
            day=the_day, why=f"curation failed: {said}", failed=said)
    keys_said = ""
    try:
        # Search keys for the day's new owner claims (`core.memory.app.keys`), after curation so a promoted
        # line gets its own. A failure never costs curation; it is said.
        keyed = memory.write_keys(trace_id=trace_id, asker=asker)
        keys_said = keyed["failed"] and f"keys failed: {keyed['failed']}" or (keyed["keys"] and keyed["summary"]) or ""
    except Exception as exc:                                              # noqa: BLE001
        keys_said = f"keys failed: {_said_of(exc)}"
    prefs_said, preferences = "", {"decisions": [], "proposed": [], "why": "", "failed": ""}
    try:
        # The owner's working preferences as proposals (`core.memory.app.prefs`): nightly only, reading the
        # whole day. A failure never costs curation.
        preferences = memory.propose_preferences(day=the_day, trace_id=trace_id, asker=asker,
                                                 tainted=lambda session_id: flush_mod.tainted(conn, session_id))
    except Exception as exc:                                              # noqa: BLE001
        prefs_said = _said_of(exc)
    review_said = ""
    try:
        due = memory.review_due(trace_id=trace_id, day=the_day)
    except Exception as exc:                                              # noqa: BLE001
        # A question about an old note never costs the day's curation, but it is said.
        due, review_said = [], _said_of(exc)
    earlier = None
    if catch_up and asker is not None and not curated.failed and curated.places > 0 and (unfinished := _unfinished(conn, the_day)):
        # Last, so that it costs yesterday nothing: a failure is said, and the day is read again the next night.
        earlier = memory.curate(trace_id=trace_id, day=unfinished, attended=attended, asker=asker, snapshot=False, places=curated.places)
    _write_decisions(conn, trace_id, [*extracted.decisions, *curated.decisions, *(earlier.decisions if earlier else ()),
                                      *preferences["decisions"], *due])
    _sweep_old_decisions(conn)
    _sweep_old_access(conn)
    summary = f"{extracted.summary()} · {curated.summary()}"
    if earlier:
        summary += f" · {unfinished} not finished: {earlier.failed}" if earlier.failed else f" · {earlier.summary()}"
    if preferences["proposed"]:
        summary += f" · proposed {len(preferences['proposed'])} working preference(s) for you to accept"
    if keys_said:
        summary += f" · {keys_said}"
    if prefs_said or preferences["failed"]:
        summary += f" · preferences failed: {prefs_said or preferences['failed']}"
    if review_said:
        summary += f" · review failed: {review_said}"
    if extracted.failed or curated.failed:
        raise Failed(extracted.failed or curated.failed, detail=summary)
    no_model = {memory_types.NO_MODEL_EXTRACT, memory_types.NO_MODEL_CURATE}
    if extracted.why in no_model or curated.why in no_model:
        # Nothing was asked, so nothing is half done; struck day lines are still struck (they need no model).
        raise Blocked(why_not, detail=f"{why_not} · {summary}")
    if curated.why == memory_types.MEMORY_FULL:
        raise Blocked(curated.why, detail=summary)
    refused = next((w for w in (curated.why, extracted.why) if memory_types.RECIPE_REFUSED in w), "")
    if refused:
        raise Blocked(refused, detail=summary)
    return summary


def _said_of(exc: BaseException) -> str:
    """`<Type>: <first line>`, capped — an exception as one line of a run's output."""
    return f"{type(exc).__name__}: {(str(exc).strip().splitlines() or [''])[0][:200]}"


def run_curate_job(conn: sqlite3.Connection, job, *,
                   job_run_id: int | None = None, tapped: bool = False) -> BuiltinOutcome:
    """Yesterday's conversation extracted into claims, then claims curated into `MEMORY.md`.

    No local model is `blocked`, an unusable answer `failed`; either is shown on `/memory/changes`.
    SECURITY: `tapped` is the press the console recorded (`core.security.jobledger`), true only for a human's
    Run-now or an approved card, and is curation's `attended` gate: an unattended run holds derived claims
    pending instead of writing them to `MEMORY.md`. It defaults False, the safe reading."""
    return _run_maintenance_job(
        conn, job,
        work=lambda conn, trace_id: _extract_then_curate(conn, trace_id, day=None,
                                                          attended=tapped, catch_up=True), by_hand=tapped)


def curate_now(conn: sqlite3.Connection, *, day: str | None = None,
              attended: bool) -> BuiltinOutcome:
    """`openassist memory curate [day]` and `POST /api/v1/memory/curate`: the same body, own run row.

    `attended` has no default, so a new caller cannot get the writing case by omission. The owner-token route
    passes `True`; `core/cli/memory.py` passes `False` when a run's own shell typed it (`RUN_SHELL_ENV`)."""

    job = SimpleNamespace(name=CURATE_JOB, tier="cheap",
                          task="extract a day's conversation and curate its claims into "
                               "MEMORY.md")
    return _run_maintenance_job(
        conn, job,
        work=lambda conn, trace_id: _extract_then_curate(conn, trace_id, day=day,
                                                          attended=attended,
                                                          snapshot_reason="manual curate"), by_hand=attended)


def preview_tidy(conn: sqlite3.Connection) -> tuple[BuiltinOutcome, str, list[dict]]:
    """"Tidy memory now", first step: `(outcome, plan id, decisions)` for what curating TODAY's note would do (the flush files what
    was said since 03:00 there, and the nightly run takes it tomorrow), booked by `curate(preview=True)` under its own run row and
    written nowhere. The plan id names the model's answers (`core.jobs.tidyplan`) and the day it read for `apply_tidy`; "" when the
    preview did not finish."""
    seen: dict = {"plan": "", "decisions": []}

    def work(conn: sqlite3.Connection, trace_id: str) -> str:
        memory = memory_service(conn)
        day = memory.memory_day(days_ago=0)
        asker, why_not = asker_mod.for_run(conn, trace_id)
        recording = tidyplan.Recording(asker) if asker is not None else None
        curated = memory.curate(trace_id=trace_id, day=day, attended=True, asker=recording, snapshot=False, preview=True)
        if curated.failed:
            raise Failed(curated.failed, detail=f"preview: {curated.summary()}")
        if curated.why == memory_types.NO_MODEL_CURATE:
            raise Blocked(why_not, detail=f"{why_not} · preview: {curated.summary()}")
        seen.update(plan=tidyplan.keep(day, recording.answers if recording else {}), decisions=curated.decisions)
        return f"preview: {curated.summary()}"

    job = SimpleNamespace(name=CURATE_JOB, tier="cheap", task="preview what curating a day's claims into MEMORY.md would do")
    outcome = _run_maintenance_job(conn, job, work=work, by_hand=True)
    return outcome, seen["plan"] if outcome.status == "ok" else "", seen["decisions"]


def apply_tidy(conn: sqlite3.Connection, plan: tidyplan.Plan) -> BuiltinOutcome:
    """"Tidy memory now", confirmed: the previewed run made, attended (the owner's own tap), under a run row its one Undo takes back.
    The door takes `plan` (`tidyplan.confirm`) as it starts the run, so an unknown or expired one is refused at once."""
    job = SimpleNamespace(name=CURATE_JOB, tier="cheap", task="curate a day's claims into MEMORY.md as previewed")
    return _run_maintenance_job(conn, job, work=lambda conn, trace_id: _extract_then_curate(
        conn, trace_id, day=plan.day, attended=True, snapshot_reason="tidy memory now", plan=plan), by_hand=True)


def flush_idle(conn: sqlite3.Connection) -> BuiltinOutcome | None:
    """The scheduler's gap step (`core.jobs.flush`): idle or archived conversations' facts extracted now,
    under a run row and the curate principal's capability. None when nothing is due (no model, no row)."""
    sessions = flush_mod.due(conn)
    if not sessions:
        return None

    def work(conn: sqlite3.Connection, trace_id: str) -> str:
        asker, why_not = asker_mod.for_run(conn, trace_id)
        summary, decisions, trouble = flush_mod.flush(conn, trace_id, asker, sessions)
        _write_decisions(conn, trace_id, decisions)
        if trouble:                                    # never a silent ok, as the nightly pass
            kind, reason = trouble
            if kind == "blocked" and asker is None:
                raise Blocked(why_not, detail=f"{why_not} · {summary}")
            raise (Failed if kind == "failed" else Blocked)(reason, detail=summary)
        return summary

    job = SimpleNamespace(name=CURATE_JOB, tier="cheap", task=memory_types.IDLE_TASK)
    return _run_maintenance_job(conn, job, work=work, source=memory_types.IDLE_SOURCE)


def run_curation_agreement_job(conn: sqlite3.Connection, job, *,
                               job_run_id: int | None = None,
                               tapped: bool = False) -> BuiltinOutcome:
    """The weekly agreement line (`core.memory.app.agreement`) as the run's detail. No model, no note, nothing
    sent: the product holds no GitHub credential. `tapped` is accepted like every handler's."""
    return _run_maintenance_job(
        conn, job,
        work=lambda conn, trace_id: memory_service(conn).agreement()["line"])


def run_topics_job(conn: sqlite3.Connection, job, *, job_run_id: int | None = None,
                   tapped: bool = False) -> BuiltinOutcome:
    """The nightly topics (`core.jobs.topics`): the conversations in no topic yet are filed under names by the model on the jobs' class. No
    model to ask is `blocked` with its reason, an answer of no use is `failed`; `tapped` is accepted so the daemon calls every handler the same way."""
    from core.jobs import topics as topics_job                       # noqa: PLC0415

    def work(conn: sqlite3.Connection, trace_id: str) -> str:
        done, no_model = topics_job.sort_tonight(conn, trace_id)
        if done.why:
            raise (Blocked if no_model else Failed)(done.why, detail=done.why)
        return done.summary()

    return _run_maintenance_job(conn, job, work=work)


def run_ideas_job(conn: sqlite3.Connection, job, *, job_run_id: int | None = None,
                  tapped: bool = False) -> BuiltinOutcome:
    """The nightly ideas (`core.jobs.ideas`): a few suggestions for Today's strip when Proactivity allows them, by the model on the jobs'
    class. No model to ask is `blocked` with its reason, an answer of no use is `failed`; `tapped` is accepted like every handler's."""
    from core.jobs import ideas as ideas_job                          # noqa: PLC0415

    def work(conn: sqlite3.Connection, trace_id: str) -> str:
        done, no_model = ideas_job.file_tonight(conn, trace_id)
        if done.why:
            raise (Blocked if no_model else Failed)(done.why, detail=done.why)
        return done.summary()

    return _run_maintenance_job(conn, job, work=work)


def run_security_review_job(conn: sqlite3.Connection, job, *,
                            job_run_id: int | None = None,
                            tapped: bool = False) -> BuiltinOutcome:
    """The daily security review (`core.jobs.security.review_all`), its summary as the detail.

    The only caller of the time-triggered clocks (MCP manifests, skills, pinned CVEs): without it every vetted
    row is refused once stale. No model; `tapped` is accepted like every handler's."""
    from core.jobs import security as security_mod                    # noqa: PLC0415
    return _run_maintenance_job(
        conn, job,
        work=lambda conn, trace_id: security_mod.review_all(
            conn, security_mod.collect(), trace_id=trace_id).summary())


def run_verify_chain_job(conn: sqlite3.Connection, job, *,
                         job_run_id: int | None = None,
                         tapped: bool = False) -> BuiltinOutcome:
    """The audit chain, walked on a clock (`core.jobs.chain`). A break is the run's `error` with the names as
    detail, so history and the health field agree. No model; `tapped` is accepted like every handler's."""
    from core.jobs import chain as chain_mod                       # noqa: PLC0415

    def work(conn: sqlite3.Connection, trace_id: str) -> str:
        said = chain_mod.check(conn, trace_id=trace_id)
        if chain_mod.state(conn)["breaks"]:
            raise Failed("the audit chain is broken", detail=said)
        return said

    return _run_maintenance_job(conn, job, work=work)


def run_security_reader_job(conn: sqlite3.Connection, job, *,
                            job_run_id: int | None = None,
                            tapped: bool = False) -> BuiltinOutcome:
    """Yesterday's sentinel decisions, read as `job:security-reader`, one note (`core.jobs.security_reader`).
    A read the sentinel refuses is the run's `failed`. No model; `tapped` is accepted like every handler's."""
    from core.jobs import security_reader as reader_mod             # noqa: PLC0415

    def work(conn: sqlite3.Connection, trace_id: str) -> str:
        try:
            return reader_mod.read_day(conn, trace_id)
        except reader_mod.audit_read_mod.Refused as exc:
            raise Failed(str(exc)) from exc

    return _run_maintenance_job(conn, job, work=work)


def run_analyst_job(conn: sqlite3.Connection, job, *,
                    job_run_id: int | None = None,
                    tapped: bool = False) -> BuiltinOutcome:
    """The nightly analyst (`core.jobs.analyst`): findings written, Phase A's criticals paged, the model asked
    once on the jobs' class. A read the sentinel refuses is the run's `failed`."""
    from core.jobs import analyst as analyst_mod                    # noqa: PLC0415

    return _run_maintenance_job(conn, job, work=_analyst_work(analyst_mod.run))


def _analyst_work(run):
    """The analyst's `work` over `run(conn, trace_id, asker=)`; no model to ask is Phase A alone."""
    from core.jobs import analyst as analyst_mod                    # noqa: PLC0415

    def work(conn: sqlite3.Connection, trace_id: str) -> str:
        try:
            return run(conn, trace_id, asker=asker_mod.for_run(conn, trace_id)[0])
        except analyst_mod.audit_read_mod.Refused as exc:
            raise Failed(str(exc)) from exc

    return work


def run_analyst_controls_job(conn: sqlite3.Connection, job, *,
                             job_run_id: int | None = None,
                             tapped: bool = False) -> BuiltinOutcome:
    """The analyst's weekly negative controls (`core.jobs.analyst_controls`): two faults planted in a copy of the
    day's rows, how many the analyst flagged stored. Pages nothing and writes no finding."""
    from core.jobs import analyst_controls as controls_mod          # noqa: PLC0415

    return _run_maintenance_job(conn, job, work=_analyst_work(controls_mod.run))


def run_skill_learn_job(conn: sqlite3.Connection, job, *,
                        job_run_id: int | None = None,
                        tapped: bool = False) -> BuiltinOutcome:
    """Skill proposals for tasks that keep succeeding (`core.skills.learn`), held for the owner. The model
    drafts steps (`core.skills.draft`) only when a candidate is raised; with no model or a refused draft the
    census is staged instead, not blocked. `tapped` is accepted like every handler's."""
    from core.skills import draft as draft_mod                      # noqa: PLC0415
    from core.skills import learn as learn_mod                      # noqa: PLC0415

    def work(conn: sqlite3.Connection, trace_id: str) -> str:
        drafter = draft_mod.ModelDrafter(lambda: asker_mod.client_for_run(conn), conn=conn, trace_id=trace_id)
        return learn_mod.run(conn, trace_id, drafter=drafter)

    return _run_maintenance_job(conn, job, work=work)


def run_ntfy_test_job(conn: sqlite3.Connection, job, *,
                      job_run_id: int | None = None,
                      tapped: bool = False) -> BuiltinOutcome:
    """One fixed line to the owner's ntfy topic (`core.jobs.ntfy.send_test`). A refusal or a failed send
    is the run's `failed` with the reason. No model; `tapped` is accepted like every handler's."""
    from core.jobs import ntfy as ntfy_mod                          # noqa: PLC0415

    def work(conn: sqlite3.Connection, trace_id: str) -> str:
        try:
            return ntfy_mod.send_test(conn, trace_id)
        except (ntfy_mod.Refused, ntfy_mod.BadTarget, LookupError) as exc:
            raise Failed(str(exc)) from exc

    return _run_maintenance_job(conn, job, work=work)


def run_call_text_prune_job(conn: sqlite3.Connection, job, *,
                            job_run_id: int | None = None,
                            tapped: bool = False) -> BuiltinOutcome:
    """Kept prompt and response text past the owner's days, emptied (`core.jobs.call_text_prune`).
    No model; `tapped` is accepted like every handler's."""
    from core.jobs import call_text_prune as prune_mod             # noqa: PLC0415

    return _run_maintenance_job(conn, job, work=lambda conn, trace_id: prune_mod.run(conn))


def run_models_watch_job(conn: sqlite3.Connection, job, *,
                         job_run_id: int | None = None,
                         tapped: bool = False) -> BuiltinOutcome:
    """What the vault saw of model calls, told to the owner (`core.jobs.modelswatch`). A vault that does not answer is the run's `failed`.
    No model; `tapped` is accepted like every handler's."""
    def work(conn: sqlite3.Connection, trace_id: str) -> str:
        try:
            return modelswatch.run(conn)
        except (modelswatch.hostd_client.HostdUnavailable, modelswatch.hostd_client.HostdRefused, ValueError) as exc:
            raise Failed(f"the vault did not answer ({type(exc).__name__})") from exc

    return _run_maintenance_job(conn, job, work=work)


HANDLERS = {
    CURATE_JOB: run_curate_job,
    AGREEMENT_JOB: run_curation_agreement_job,
    "security-review": run_security_review_job,
    "verify-chain": run_verify_chain_job,
    "security-reader": run_security_reader_job,
    "analyst": run_analyst_job,
    "analyst-controls": run_analyst_controls_job,
    "skill-learn": run_skill_learn_job,
    "topics": run_topics_job,
    "ideas": run_ideas_job,
    "call-text-prune": run_call_text_prune_job,
    "models-watch": run_models_watch_job,
    NTFY_TEST_JOB: run_ntfy_test_job,
}


def handler_for(name: str | None):
    return HANDLERS.get(name or "")

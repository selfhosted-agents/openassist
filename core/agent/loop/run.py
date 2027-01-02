"""The run pipeline: route, retrieve, execute, ledger.

Every caller (`cli`, the scheduler through `bootstrap`, `runbus.launch`) goes through this one door, so no job skips the
router, caps or gateway. The caller owns the conversation: no `input` or `sys.exit` below here; the CLI passes callbacks.
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
import time
from dataclasses import replace
from datetime import date

from core import runtime
from core.clients import web as web_client
from core.db.events import SqliteEventSink
from core.inference import router as router_mod
from core.inference import resolve as resolve_mod
from core.runs import spacepin
from core.settings import tz as tz_mod
from core.settings.budget import budget_remaining, start_of_today_ms as _start_of_today_ms  # noqa: F401
from core.types import Context, Task, TaskSpec, new_id, now_ms
# Re-exported so patches on `run_mod` reach every lookup (`tests/loop/test_executor_seam.py`).
from core.agent.loop.outcome import (  # noqa: F401
    Cancelled, EventHook, PlanHook, RunOutcome, RunRequest, WaitHook
)
from core.agent.context.context import (  # noqa: F401
    _assembled_context, _context_stage, _retrieval_depth
)
from core.agent.loop import mode as mode_mod
from core.agent.loop import replyfigures
from core.agent.loop import threadorigin as threadorigin_mod
from core.agent.loop import toolflag
from core.security import provenance as provenance_mod
from core.security import turn as turn_mod
from core.agent.loop.hold import (  # noqa: F401
    park_if_paused, _hold_or_none, _pause_for_cloud_ask
)
from core.agent.loop.executors import (  # noqa: F401
    execute_provider, explain_note, ingest_quietly, _with_reason
)
from core.sessions.store import transcript_text  # noqa: F401
from core.sessions import images as images_mod
from core.obs import log as obslog
from core.types import principal_for
from core.agent.context import memory as loop_memory
from core.agent.context import turnintent
from core.inference.capability import detect
from core.proposals import reports as reports_mod
from core.agent.subagents import tasks as subagents_mod
from core.sessions import store as sessions_mod
from core.config import routing as dial_mod

__all__ = ["RunRequest", "RunOutcome", "execute_task", "Cancelled",
           "transcript_text"]


async def execute_task(
    conn: sqlite3.Connection,
    request: RunRequest,
    *,
    on_plan: PlanHook | None = None,
    on_event: EventHook | None = None,
    on_wait: WaitHook | None = None,
) -> RunOutcome:
    """Run one task end to end. The only way into an adapter."""

    # Every log line in this call carries the trace (a ContextVar, as work crosses async tasks).

    resolved = request if request.trace_id else replace(request, trace_id=new_id())
    # And the request itself, so a `spawn` this run makes reads its reach and budget from here.
    pin = spacepin.held(resolved.trace_id, resolved.pinned_space) if resolved.space_is_pinned else contextlib.nullcontext()
    with obslog.bound_trace(resolved.trace_id), subagents_mod.as_parent(resolved), pin:
        started = time.monotonic()
        try:
            outcome = await _execute_task(conn, resolved, on_plan=on_plan,
                                          on_event=on_event, on_wait=on_wait)
        except BaseException as exc:                                      # noqa: BLE001
            # Re-raised; a dead run still leaves a log line.
            print(f"  run failed after {int((time.monotonic() - started) * 1000)}ms: "
                  f"{type(exc).__name__}: {exc}")
            raise
        print(f"  run {outcome.status} in "
              f"{int((time.monotonic() - started) * 1000)}ms")
        return outcome


def _stamp_provenance(conn, ctx, request, memory_used, cloud_grant_id):
    if memory_used or request.job or cloud_grant_id is not None:
        with conn:
            # A turn handed the memory block read memory: core raises the `memory` posture (confidentiality),
            # never lowers it. Integrity is `gate.outside_seen`'s, from item lineage.
            conn.execute(
                "UPDATE runs SET memory_used = COALESCE(?, memory_used), job = ?,"
                " grant_id = ?, posture_memory = posture_memory | ? WHERE trace_id = ?",
                (json.dumps(memory_used) if memory_used else None, request.job,
                 cloud_grant_id, 1 if memory_used else 0, ctx.trace_id),
            )


async def _route_stage(conn, request, spec, caps_snapshot):
    dial = dial_mod.current()
    principal = principal_for(request.job)

    # Interactive depth before routing, so the router's caps are what run; a job keeps `Caps()` defaults.
    caps = request.caps
    if request.interactive:
        overrides = dial.interactive_caps()
        if overrides:
            caps = replace(caps, **overrides)

    # Who answers: the turn's pick, else `models.chain`; both empty is refused (invariant 6).
    chain = _role_chain(dial, request)
    route = router_mod.route(
        spec,
        caps_snapshot,
        ns_override=request.ns,
        caps=caps,
        policy=router_mod.Policy(
            default_caps=caps,
            allow_cloud=request.allow_cloud,
            provider=_picked_provider(request),
            chain=chain.members,
            refusal=chain.why if chain.pinned_here and not chain.members else "",
        ),
    )

    # `tools=memory` is recorded on the route, which every leg's offered set is read from.
    route = toolflag.mark(route, request.tools)

    # `cloud_grant_id` stays None in the return shape until a migration drops the column.
    return route, principal, None, dial


async def _execute_task(
    conn: sqlite3.Connection,
    request: RunRequest,
    *,
    on_plan: PlanHook | None = None,
    on_event: EventHook | None = None,
    on_wait: WaitHook | None = None,
) -> RunOutcome:

    sink = SqliteEventSink(conn)
    ctx = Context(trace_id=request.trace_id or new_id())
    caps_snapshot = detect()

    # 1. The model receives the owner's words as typed; nothing rewrites them.
    spec = TaskSpec(goal=request.text, raw=request.text)
    # What the system takes the turn to be, from those words alone and by rules (no model before the first token).
    intent = turnintent.compile(request.text, date.today())

    route, principal, cloud_grant_id, dial = await _route_stage(
        conn, request, spec, caps_snapshot)

    ctx, memory_used, supplement = _context_stage(conn, request, spec, route, ctx, dial, intent)

    started = now_ms()
    opened = sink.start_run(
        ctx.trace_id,
        spec.to_prompt(),
        route.ns,
        "",
        route.adapter,
        route.caps,
        started,
        raw_prompt=spec.raw,
        compiled_spec=json.dumps(spec.to_dict()),
        route=json.dumps(route.to_dict()),
        model=route.model,
        source=request.source,
    )
    if opened is False:
        # The door closed this row while it waited; an ended row is not reopened, its ending is the outcome.
        ended = conn.execute("SELECT status, output FROM runs WHERE trace_id = ?", (ctx.trace_id,)).fetchone()
        return RunOutcome(trace_id=ctx.trace_id, status=ended["status"], output=ended["output"] or "")
    _stamp_provenance(conn, ctx, request, memory_used, cloud_grant_id)
    # A pre-153 database has no `intent` column (the room never migrates): "no intent stored", never a killed run.
    try:
        with conn:
            conn.execute("UPDATE runs SET intent = ? WHERE trace_id = ?", (json.dumps(intent.to_dict()), ctx.trace_id))
    except sqlite3.OperationalError as exc:
        if "no such column" not in str(exc) or "intent" not in str(exc):
            raise                       # a locked, full or failing database is not an old schema: the run is told
    mode_mod.stamp(conn, ctx.trace_id, request)

    held = await _hold_or_none(conn, request, spec, route, ctx, memory_used, principal,
                               sink, on_plan, started, budget_remaining)
    if held is not None:
        return held

    # 3. Execute. Newly retrieved notes ride after the question on a pinned conversation; history is
    # re-read, as a queued turn must see the answer before it.
    request = _with_current_history(conn, request)
    # Thread words are checked by the sentinel first: unvouched user rows and task reports go over as
    # outside data and taint the turn (`threadorigin`).
    request = replace(request, history=threadorigin_mod.admit(request.history, request.workdir_key or request.history_of or ctx.trace_id,
                                                                 conn=conn, trace_id=ctx.trace_id))

    # The owner's message holds only the owner's words: what the system looked up rides after it as a tool result
    # (it changes per turn, so it must not move the prefix). Found notes are told to the sentinel first
    # (`/turns/recalled`), and one it did not take is not handed over; lines holding no note text tell nothing.
    if (hits := _hits(memory_used)) and not turn_mod.recalled(hits, text=_hit_text(memory_used), outside=_hit_outside(memory_used)):
        supplement = ""
    context = "\n\n".join(part for part in (request.framing, supplement, _background_line(conn, request), _clock_line()) if part)
    task = Task(prompt=spec.to_prompt(), ns=route.ns, origin=_question_origin(request), context=context, framed=bool(request.framing),
                images=_question_images(conn, request))
    # Nobody to ask, from the request: `job`, `interactive` and `source` disagree, and `interactive`
    # alone would refuse a person at a terminal.
    unattended = request.unattended
    influenced_by = loop_memory.refs_of(memory_used)
    status, output, n_events = await execute_provider(
        task, route, ctx, sink, conn=conn, on_event=on_event, on_wait=on_wait,
        prior=request.history,
        budget_remaining_usd=budget_remaining(conn),
        unattended=unattended, influenced_by=influenced_by,
        **({"wait_budget_s": request.wait_budget_s}
           if getattr(request, "wait_budget_s", None) is not None else {}),
    )

    # 4. File a document answer, written by core (a model's Write would wait for an approval nobody gives).
    try:

        report_slug = _file_report(
            conn, trace_id=ctx.trace_id, question=request.text, output=output,
            status=status, interactive=request.interactive,
            ns=route.ns, model=route.model or "")
    except Exception:
        report_slug = ""

    status, output = sink.finish_run(ctx.trace_id, status, now_ms(), output)
    replyfigures.record(conn, ctx.trace_id, status, output)

    return RunOutcome(ctx.trace_id, status, output, n_events, spec=spec, route=route,
                      report=report_slug)


def _file_report(conn, **run) -> str:
    """The report for a finished run's answer, or ""; in the agent the console files it (`POST /courier/report`)."""
    if runtime.service_role() == "agent":
        return str(web_client.file_report({key: run[key] for key in ("question", "output", "status", "interactive", "ns", "model")}).get("slug") or "")
    return reports_mod.file_if_earned(conn, **run)


def _hits(memory_used) -> int:
    """How many note lines this turn's own search found and hands over (`reason: "hit"`); never the head, a pinned line, "nothing matched" or a note the hint only names."""
    return sum(1 for m in memory_used if m.get("reason") == "hit")


def _hit_text(memory_used) -> str:
    """The lines `_hits` counts, one a line: what the sentinel keeps the words of, so a task whose brief carries none of them holds no recall."""
    return "\n".join(str(m.get("claim") or "") for m in memory_used if m.get("reason") == "hit")


def _hit_outside(memory_used) -> bool:
    """Is any counted line `[outside]` or `[tainted-derived]`? Then the sentinel holds the chat's recall on its tasks."""
    return any(m.get("lineage") for m in memory_used if m.get("reason") == "hit")


def _question_origin(request) -> dict | None:
    """The receipt for the question's words, or none where a sentinel is configured and nothing vouches (read as outside
    text); None without a sentinel."""
    if request.origin:
        return dict(request.origin)
    return dict(provenance_mod.NO_ORIGIN) if provenance_mod.enforced() else None


def _question_images(conn, request) -> tuple[int, ...]:
    """The ids of the images sent with the question; none for a run with no question row."""
    asked = getattr(request, "asked_id", None)
    return tuple(images_mod.ids_of(conn, [asked]).get(asked, ())) if asked is not None and conn is not None else ()


def _clock_line() -> str:
    """The owner's date, time and zone: with the lookup after the question, as a clock in the system prompt would end the cached prefix every minute."""
    now = tz_mod.now()
    return f"The user's local time as this turn began: {now:%A %Y-%m-%d %H:%M} ({now.tzinfo})."


def _background_line(conn, request) -> str:
    """`subagents.background_line` for this turn's conversation; "" for none, a task, or a failed read."""

    if not getattr(request, "history_of", None) or request.source == subagents_mod.KIND:
        return ""
    try:
        return subagents_mod.background_line(conn, request.history_of)
    except sqlite3.Error:
        return ""


def _with_current_history(conn, request):
    if not getattr(request, "history_of", None):
        return request
    try:

        rows = sessions_mod.history_without(conn, request.history_of, request.asked_id, starting=request.trace_id)
    except Exception:                                                        # noqa: BLE001
        return request
    return replace(request, history=rows)


def _role_chain(dial, request) -> resolve_mod.Resolved:
    """The members the request's role (else `chat`) dispatches over; none when unset or local with nothing installed."""
    return resolve_mod.task_chain(resolve_mod.role_for(request), dial=dial)


def _picked_provider(request) -> tuple[str, str] | None:
    return resolve_mod.picked(request)



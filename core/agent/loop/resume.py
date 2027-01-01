"""Continuing a run that stopped: paused for an approval, killed by a cap, or crashed.

A second entrance to the executors: the recorded route, the approved call executed, the topic reopened.
Executors are called through the module, never imported by value, so test stubs reach them
(`tests/loop/test_executor_seam.py`).
"""

from __future__ import annotations

import contextlib
import contextvars
import json
import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import replace

from core.db.events import SqliteEventSink
from core.util.fingerprint import canonical_json
from core.inference import router as router_mod
from core.agent.loop import run as run_mod
from core.agent.loop import runbus as runbus_mod
from core.runs import cancel as cancel_mod
from core.security import approvals as approvals_mod
from core.security import supersede as supersede_mod
from core.agent.loop import nudge as nudge_mod
from core.sessions import store as sessions_mod
from core.agent.loop.run import RunOutcome
from core.jobs.scheduler import queue as queue_mod
from core.types import Caps, Context, Task, now_ms
from core.config.roles import LOCAL_PROVIDER_SLUG
from core.agent.subagents import tasks as subagents_mod
from core.agent.loop import replay
from core.agent.loop import replyfigures
from core.inference import chain as chain_mod
from core.inference import autos as autos_mod
from core.inference import resolve as resolve_mod
from core.agent.subagents import route as subagentroute

__all__ = ["resume_run", "when_taken"]

#: Called once when a leg holds the run; a context variable so stand-ins keep their signatures.
_ON_TAKEN: contextvars.ContextVar[Callable[[], None] | None] = contextvars.ContextVar(
    "resume_on_taken", default=None)


@contextlib.contextmanager
def when_taken(callback: Callable[[], None]) -> Iterator[None]:
    """Inside this block, the first `resume_run` calls `callback` as soon as it holds the run."""
    token = _ON_TAKEN.set(callback)
    try:
        yield
    finally:
        _ON_TAKEN.reset(token)


def _resume_prompt(plan) -> str:
    """What to tell a re-planning turn continued after a tap: what changed, naming the tool."""
    held = plan.pending_approval or {}
    tool = str(held.get("tool") or "").strip()
    if plan.kind == "local" or not tool:
        return plan.task
    if held.get("amended") and isinstance(held.get("arguments"), dict):
        # The edited call spelled out: the model never saw the amendment. The gateway matches its fingerprint.
        try:
            spelled = canonical_json(held["arguments"])
        except Exception:                                          # noqa: BLE001
            spelled = json.dumps(held["arguments"], ensure_ascii=False, sort_keys=True)
        return (
            f"The user has approved the {tool} call you were paused on — with an edit. "
            f"Make the call again now, using exactly these amended arguments in place of "
            f"the ones you proposed:\n\n{spelled}\n\nDo not merge them with your "
            f"originals, do not re-plan the call, and do not check whether it already "
            f"happened — it has not; making the call with these arguments is what makes "
            f"it happen. Then report the result, noting that the owner adjusted the "
            f"arguments.\n\nFor context, the request this came from was:\n\n{plan.task}")
    return (
        f"The user has just approved the {tool} call you were paused on, and only that "
        f"call. Make it again now, with exactly the same arguments you proposed — do not "
        f"re-plan it, do not check whether it already happened, and do not read the file to "
        f"see. It has not happened yet; making the call is what makes it happen. Then report "
        f"the result.\n\nFor context, the request this came from was:\n\n{plan.task}")


def tool_calls_so_far(conn: sqlite3.Connection, trace_id: str) -> int:
    """Tool calls this trace already made, so step numbers continue across legs; silent on a database error."""
    try:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM events WHERE trace_id = ? AND kind = 'tool_call'",
            (trace_id,)).fetchone()
    except sqlite3.Error:
        return 0
    return int(row["n"] or 0) if row else 0


def _resumed_count(conn: sqlite3.Connection, trace_id: str) -> int:
    """The run's `resumed_count` right now, read ahead of `plan_resume` so it is not the stale half of the race."""
    row = conn.execute("SELECT COALESCE(resumed_count, 0) AS n FROM runs WHERE trace_id = ?",
                       (trace_id,)).fetchone()
    return int(row["n"]) if row else 0


def _nothing_local_to_answer_with() -> tuple[str, str, int]:
    return ("refused",
            "Nothing on this machine can answer this — no chat model on it is one you chose, so "
            "the only way to get an answer is to send it. Nothing was sent.", 0)


def _local_route_for(route):
    """The same route answered by `ollama-local` (the chat model if local, else its first listed model); `None` without one."""

    heard = resolve_mod.resolve("chat").members
    slug, chosen = heard[0] if heard else (None, None)
    model = (chosen if slug == LOCAL_PROVIDER_SLUG and chosen
             else autos_mod.local_model())
    if model is None:
        return None
    return replace(route, adapter=router_mod.provider_adapter(LOCAL_PROVIDER_SLUG),
                   model=model, local_only=True, allowed=True,
                   # A pick, always: an inherited chain would fall back onto the cloud members just declined.
                   chain=(),
                   rules_fired=(*route.rules_fired, f"answered-here({model})"),
                   reason="you chose to answer this on the machine rather than send it")


async def resume_run(conn: sqlite3.Connection, trace_id: str, *, on_event=None,
                     here: bool = False, from_crash: bool = False) -> RunOutcome:
    """Continue a run that stopped: paused for approval, killed by a cap, or crashed.

    `here=True` answers on this machine instead of sending (the third choice on an off-box ask).
    `from_crash` is the scheduler's recovery, the only caller that may resume a `running` run.
    """

    # Read first: a count taken before the plan can only be stale in the safe direction.
    baseline_resumed_count = _resumed_count(conn, trace_id)

    leg = subagents_mod.resumed_leg(conn, trace_id)
    if not leg.go:
        return RunOutcome(trace_id, "error",
                          f"cannot resume {trace_id}: it was stopped while it waited for a "
                          f"background slot", stopped_underneath=True)
    held: list = []
    try:
        return await _resume_leg(conn, trace_id, on_event=on_event, here=here, leg=leg,
                                 from_crash=from_crash,
                                 baseline_resumed_count=baseline_resumed_count, held=held)
    finally:
        for lock in held:
            lock.release()
        leg.end()


def _take_the_conversation(conn: sqlite3.Connection, trace_id: str, held: list) -> None:
    """A leg takes its conversation's turn, as a first leg does, after the claim and after it is announced
    taken. A background task's leg takes none; a stop while waiting runs nothing."""
    row = conn.execute("SELECT conversation_id, parent_trace_id FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
    if row is None or not row["conversation_id"] or row["parent_trace_id"]:
        return
    lock = runbus_mod.hold_conversation(row["conversation_id"], trace_id, lambda: cancel_mod.requested(conn, trace_id))
    if lock is not None and lock is not runbus_mod.STOPPED_IN_QUEUE:
        held.append(lock)


async def _resume_leg(conn: sqlite3.Connection, trace_id: str, *, on_event, here: bool,
                      leg, baseline_resumed_count: int, from_crash: bool = False, held: list | None = None,
                      ) -> RunOutcome:
    """`resume_run`'s body, with the leg's slot already held."""
    # The clock's crash recovery is launched unattended: nobody is there to tap.
    unattended = from_crash

    plan = replay.plan_resume(conn, trace_id, sending_refused=here)
    if not plan.resumable:
        # Only a landed claim increments `resumed_count`, so a count past the baseline means another resume
        # won, and the caller must see `superseded_underneath`.
        superseded = _resumed_count(conn, trace_id) > baseline_resumed_count
        return RunOutcome(trace_id, "error", f"cannot resume {trace_id}: {plan.reason}",
                          superseded_underneath=superseded)

    # Read before any write: `prior_usage` raises rather than reset caps, leaving the run resumable.
    usage_seed = replay.prior_usage(conn, trace_id)
    # THE DECISION THIS LEG LIFTS, read before the claim below clears the pause's stamp.
    lifted = None if from_crash else _the_decision_it_lifts(conn, plan)

    # The claim is a compare-and-swap. Lost to a stop, the reopened topic is ended here; lost to another
    # resume, this publishes nothing (a `done` would close the winner's stream).
    if not replay.claim_resume(conn, plan, from_crash=from_crash):
        now = conn.execute("SELECT status, cancel_requested_ms, "
                           "COALESCE(resumed_count, 0) AS resumed_count FROM runs "
                           "WHERE trace_id = ?", (trace_id,)).fetchone()
        stopped = now is not None and bool(now["status"] == "cancelled"
                                           or now["cancel_requested_ms"])
        claimed_since = now is not None and int(now["resumed_count"]) > int(
            baseline_resumed_count)
        if plan.status in replay.UNSETTLED and not from_crash:
            if not stopped and not claimed_since:
                # Untouched: a running run's stream must not be closed by a `done` it never sent.
                said = (f"cannot resume {trace_id}: this run is still marked running; "
                        f"if its process died, restart the stack — its startup sweep "
                        f"reaps the run")
                return RunOutcome(trace_id, "error", said)
            superseded = not stopped and claimed_since
        else:
            superseded = now is not None and not stopped and (
                now["status"] not in replay.PARKED or claimed_since)
        said = f"cannot resume {trace_id}: " + (
            "the run no longer exists" if now is None
            else "the run was stopped while this resume was starting"
            if stopped
            else f"another resume claimed the run first (it is {now['status']} now)")
        if runbus_mod.is_live(trace_id) and not superseded:
            # `stopped_underneath` rides the frame: a door that relays a room's leg records nothing beside the stop.
            runbus_mod.publish(trace_id, "done", {
                "trace_id": trace_id, "status": "error", "output": said, "events": 0,
                "approvals": [], "resumed": True, "stopped_underneath": stopped})
        return RunOutcome(trace_id, "error", said, stopped_underneath=stopped,
                          superseded_underneath=superseded)

    sink = SqliteEventSink(conn)
    # The second leg goes on the bus here: no resume caller goes through `runbus.launch`.
    runbus_mod.reopen(trace_id, tool_calls_so_far(conn, trace_id), decision=lifted)
    announce = _ON_TAKEN.get()
    if announce is not None:
        _ON_TAKEN.set(None)                      # once: the next leg in this context is not this one
        announce()
    if held is not None:
        _take_the_conversation(conn, trace_id, held)

    # Bound under its own name, or `_emit` would call itself.
    caller_hook = on_event

    def _emit(event) -> None:
        # The caller's hook runs after publishing, so a span it raises on is still seen.
        runbus_mod.publish(trace_id, *runbus_mod.frame_for_event(event))
        if caller_hook is not None:
            caller_hook(event)

    on_event = _emit

    def _waiting(model: str, seconds: float, until_ms: int, reason: str = "rate-limited") -> None:
        runbus_mod.publish(trace_id, "waiting",
                           runbus_mod.waiting_frame(model, seconds, until_ms, reason))

    _waiting = leg.hook(_waiting)

    ctx = Context(trace_id=trace_id)
    if plan.kind == "fresh":
        # The tap authorised sending the checkpointed prompt, so that prompt is replayed, never re-retrieved.
        kept = replay.last_checkpoint(conn, trace_id, "system_prompt")
        if isinstance(kept, str) and kept:
            ctx = Context(trace_id=trace_id, system_prompt=kept)
    task = Task(prompt=_resume_prompt(plan), ns=plan.ns)
    route = _route_for_resume(plan, router_mod, conn=conn)

    # Answered here instead of sent: prompt and notes replayed. Settling below applies either way.
    answering_here = here and plan.kind != "local"
    here_route = _local_route_for(route) if answering_here else None
    if answering_here and here_route is None:
        status, output, n_events = _nothing_local_to_answer_with()
    elif here_route is not None:
        route = here_route
        status, output, n_events = await run_mod.execute_provider(
            task, route, ctx, sink, conn=conn, on_event=on_event, on_wait=_waiting,
            usage_seed=usage_seed, unattended=unattended)
    elif plan.kind == "local":
        status, output, n_events = await run_mod.execute_provider(
            task, route, ctx, sink, conn=conn, on_event=on_event, on_wait=_waiting,
            messages=list(plan.messages or []),
            approved_call=plan.pending_approval,
            budget_remaining_usd=run_mod.budget_remaining(conn),
            usage_seed=usage_seed, unattended=unattended,
        )
        # A checkpointed leg that pauses again writes its own checkpoint, so nothing is parked here.
    else:
        # The route the tap authorised, executed fresh; re-deriving it could send the prompt elsewhere.
        status, output, n_events = await run_mod.execute_provider(
            task, route, ctx, sink, conn=conn, on_event=on_event, on_wait=_waiting,
            approved_call=plan.pending_approval,
            budget_remaining_usd=run_mod.budget_remaining(conn),
            usage_seed=usage_seed, unattended=unattended,
        )
        # A resumed run can pause again; without this the second question is moot at once.
        status, output = run_mod.park_if_paused(conn, trace_id, status, output,
                                                unattended=unattended)

    # A stop that landed during the leg turns its `ok` or second pause into `cancelled` (`finish_run`).
    status, output = sink.finish_run(trace_id, status, now_ms(), output)
    replyfigures.record(conn, trace_id, status, output)
    # A leg that pauses again nudges the owner too; a nudge failure must not fail the resume.
    if not answering_here and status.startswith("needs_"):
        with contextlib.suppress(Exception):
            nudge_mod.about_pause(conn, trace_id)
    # Close the leg on the bus; `approvals` is the card still waited on, read from the table, never inferred
    # from a status list (`inflight.PAUSED_STATUSES`).
    supersede_mod.withdraw_superseded(conn, trace_id)
    live = supersede_mod.live_span(conn, trace_id)
    waiting = [dict(r) for r in approvals_mod.pending_approvals(conn)
               if r["trace_id"] == trace_id and (live is None or r["span_id"] == live)]
    runbus_mod.publish(trace_id, "done", {
        "trace_id": trace_id, "status": status, "output": output, "events": n_events,
        "approvals": waiting, "resumed": True,
        "message_id": sessions_mod.pause_bubble(conn, trace_id),
    })
    outcome = RunOutcome(trace_id, status, output, n_events, route=route)
    # The occurrence ends where the run ends; a paused job's queue row is finished by the daemon.
    queue_mod.finish_resumed(conn, trace_id, outcome.status, outcome.ok, outcome.output)
    return outcome


def _the_decision_it_lifts(conn: sqlite3.Connection, plan) -> dict | None:
    """The decision the `resumed` frame carries: one stamped at or after this pause, or None."""

    if plan.status not in replay.PARKED:
        return None
    row = conn.execute("SELECT ended_ts FROM runs WHERE trace_id = ?",
                       (plan.trace_id,)).fetchone()
    decision = replay.latest_decision(conn, plan.trace_id)
    paused = row["ended_ts"] if row is not None else None
    if decision is None or paused is None or replay._stamp(decision["decided_at"]) < paused:
        return None
    return decision


def _route_for_resume(plan, router_mod, *, conn=None):
    """The route a resumed run continues under, rebuilt from the run row, never re-routed.

    Caps are part of the record. A chain run gets its chain rebuilt from Settings as it stands, the last
    answering member first unless cooling (`chain_for_resume`), for its role (`role_of_run`): an empty
    chain would read as a one-model pick.
    """
    stored = {k: v for k, v in (
        ("max_tokens", plan.cap_max_tokens),
        ("max_tool_calls", plan.cap_max_tool_calls),
        ("max_wall_clock_s", plan.cap_max_wall_s),
    ) if v is not None}
    chain: tuple[str, ...] = ()
    if plan.was_chain:

        answering = (chain_mod.spell(router_mod.provider_of(plan.adapter) or "", plan.model)
                     if plan.model else None)
        # The first leg's role as it stands now; an empty chain would be a pick with no fallback.
        role = subagentroute.role_of_run(conn, plan.trace_id) if conn is not None else "chat"
        members = resolve_mod.task_chain(role).members
        chain = chain_mod.chain_for_resume(conn, members, answering=answering)
    return router_mod.Route(
        adapter=plan.adapter,
        ns=plan.ns,
        caps=Caps(**stored),
        # The recorded model, so a swap while parked cannot hand another model this transcript.
        model=plan.model,
        # The route's own word (`plan.local_only`), never `runs.adapter`; the adapter only without a route.
        local_only=(plan.local_only if plan.local_only is not None
                    else plan.adapter in router_mod.ON_MACHINE_ADAPTERS),
        needs_approval=False,
        allowed=True,
        rules_fired=("RESUME:from-checkpoint",),
        reason=f"resuming {plan.trace_id}",
        chain=chain,
    )

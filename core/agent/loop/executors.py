"""The lane that runs a turn, and the bookkeeping only it does: our loop against the route's model, through
the credentials process. `run.py` re-exports these so patches reach them (`tests/loop/test_executor_seam.py`).
"""
from __future__ import annotations

from core.config import fence
from core.agent.context import persona as persona_mod
from core.config.roles import LOCAL_PROVIDER_SLUG
from core.agent.loop import replay
from core.agent.subagents import heavy as heavy_mod
from core.runs import inbox as inbox_mod
from core.runs import record as record_mod
from core.runs import refusal as refusal_mod
from core.sessions import blocks as blocks_mod
from core.inference import model as model_mod
from core.runs import cancel as cancel_mod
from core.security import admission as admission_mod
from core.inference import chain as chain_mod
from core.inference import router as router_mod
from core import runtime
from core.clients import web as web_client

__all__ = ["execute_provider", "explain_note", "ingest_quietly",
           "_with_reason"]


async def execute_provider(task, route, ctx, sink, *, conn, on_event=None, on_wait=None,
                           messages=None, approved_call=None, prior=(),
                           budget_remaining_usd=None, unattended: bool = False,
                           influenced_by=(), usage_seed=None,
                           wait_budget_s: float | None = None, offered_only=None):
    """OpenAssist's own loop against the route's members, through the credentials process.

    A chain route gets a `ChainClient` over every admitted member, a pick one model and no fallback.
    `messages` and `approved_call` are set only on a resume; `usage_seed` is the prior legs'. Offered tools
    come from the row so every leg gets one set; `offered_only` narrows one leg (Plan mode).
    """
    # Lazy: a module-level import here closes a loop<->subagents cycle.
    from core.agent.subagents import route as subagentroute
    from core.agent.subagents import tasks as subagents_mod

    if not router_mod.provider_of(route.adapter):
        return "error", f"{route.adapter!r} is not a provider route", 0
    members, fallback = chain_mod.members_of(route)
    # A background task reads attacker-influenced text, so a local member is built contained: an
    # `ollama-local` pointed off the box is refused.
    background = conn is not None and subagentroute.role_of_run(conn, ctx.trace_id) == "background"
    built = []
    #: Whether every member that failed to build was the admission gate's refusal of an address, key or price (a route pinned to this machine has its own words), which the owner is told in one plain sentence.
    gate_only = True
    for member in members:
        try:
            client = model_mod.client_for("background" if background else "chat", provider=member.slug, model=member.model,
                                          contained=route.local_only or (background and member.slug == LOCAL_PROVIDER_SLUG),
                                          budget_remaining_usd=budget_remaining_usd)
        except Exception as exc:                                          # noqa: BLE001
            # A task run held to this machine that met a model off it: the refusal says the way out (Tasks), not the endpoint it answered at.
            built.append((member, None, admission_mod.TASK_NOT_LOCAL if unattended and isinstance(exc, admission_mod.NotOnThisMachine) else str(exc)))
            gate_only = gate_only and isinstance(exc, admission_mod.NotAdmitted) and not isinstance(exc, admission_mod.NotOnThisMachine)
        else:
            built.append((member, client, None))
    if not any(client is not None for _, client, _ in built):
        refused = [(m, why) for m, _, why in built]
        if all(why == admission_mod.TASK_NOT_LOCAL for _, why in refused):
            # Its own code, so Tasks and Today say the whole of it (`core/jobs/scheduler/outcomes`), not the first sentence of a line.
            if conn is not None:
                replay.checkpoint(conn, ctx.trace_id, refusal_mod.KIND, {"reason": refusal_mod.NOT_ON_THIS_MACHINE})
            return "refused", admission_mod.TASK_NOT_LOCAL, 0
        account = " · ".join(f"{m.model}: {chain_mod.one_line(RuntimeError(why), m)}" for m, why in refused)
        if gate_only:
            # The gate's words are for whoever reads the log, so they follow the sentence, behind the page's Why; the record is what gives the page its link to Models.
            if conn is not None:
                replay.checkpoint(conn, ctx.trace_id, refusal_mod.KIND, {"reason": refusal_mod.NO_MODEL_ALLOWED})
            # Whole, not one line each: the gate's account names the exact host and the card that allows it.
            whole = "\n\n".join(f"{m.model}: {why}" for m, why in refused)
            return "refused", f"{refusal_mod.NO_MODEL_ALLOWED_SAYS}\n\n{whole}", 0
        if len(refused) == 1:
            return "refused", refused[0][1], 0
        return "refused", "no model in the chain could be admitted — " + account, 0
    # `on_wait` and `stopped` go to the chain, where a rate-limit wait happens inside one call.
    offered = subagents_mod.offered(conn, ctx.trace_id)
    if offered_only is not None:
        offered = offered & frozenset(offered_only)
    if wait_budget_s is None and conn is not None \
            and subagents_mod.is_subagent(conn, ctx.trace_id):
        wait_budget_s = subagents_mod.WAIT_BUDGET_S
    client = chain_mod.ChainClient(
        built, conn=conn, fallback=fallback, on_wait=on_wait,
        stopped=(lambda: cancel_mod.requested(conn, ctx.trace_id)) if conn is not None
        else None, wait_budget_s=wait_budget_s, turn_line=persona_mod.this_turn_for)
    outcome = await _owned_loop(task, route, ctx, sink, conn=conn, client=client,
                                on_event=on_event, messages=messages,
                                approved_call=approved_call, prior=prior,
                                unattended=unattended, influenced_by=influenced_by,
                                usage_seed=usage_seed, offered=offered)
    chain_mod.stamp_answering(conn, ctx.trace_id, client)
    return outcome


def _announce(kind: str, trace_id: str, payload: dict) -> None:
    """The loop's port to whoever watches its run: what it read of the owner's mid-run messages and of its tasks' reports, said on the run's own topic."""
    from core.agent.loop import runbus as runbus_mod

    if kind == "steer_taken":
        runbus_mod.publish_steer_taken(trace_id, payload["message_ids"], payload["skipped_calls"], payload.get("answered", False))
    elif kind == "reports_taken":
        runbus_mod.publish_reports_taken(trace_id, payload["tasks"], payload.get("answered", False))
    elif kind == "finishing":
        runbus_mod.publish_finishing(trace_id, payload["tool"])
    elif kind == "compacting":
        runbus_mod.publish_compacting(trace_id, bool(payload.get("done")), **{k: payload[k] for k in ("on_machine", "budget_s", "trimmed") if k in payload})


def _keep_folded(conn):
    """The loop's port writing a continued answer as its own row (`append_answer`) on a leg not ending `ok`."""
    from core.sessions import store as sessions_mod

    def keep(trace_id: str, text: str) -> None:
        row = conn.execute("SELECT conversation_id, anchor_message_id FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
        if row is not None and row["conversation_id"]:
            sessions_mod.append_answer(conn, row["conversation_id"], text, trace_id=trace_id, status="ok", asked_id=row["anchor_message_id"])

    return keep


async def _owned_loop(task, route, ctx, sink, *, conn, client, on_event=None,
                      messages=None, approved_call=None, prior=(),
                      unattended: bool = False, influenced_by=(), usage_seed=None,
                      offered=None):
    from core.agent.turn import AgentLoop

    adapter = AgentLoop(
        conn, client=client, model=route.model, checkpointer=replay.make_checkpointer(conn)
    )
    adapter.offered = offered
    if conn is not None:
        adapter.transcript = blocks_mod.Keeper.for_run(conn, ctx.trace_id)
        # a run with a thread is one the owner can send a message to; a job or a background task has none to send it from
        adapter.inbox = inbox_mod.Inbox(conn, ctx.trace_id) if adapter.transcript is not None else None
        adapter.announce = _announce
        adapter.keep_folded = _keep_folded(conn)
        # THE BUDGETS A MESSAGE RESTARTED survive a card: a leg resumed after one counts from where the owner last spoke, not from the run's first word
        credit = replay.last_checkpoint(conn, ctx.trace_id, "credit")
        if isinstance(credit, dict):
            adapter._wall_credit, adapter._tool_credit = float(credit.get("wall") or 0.0), int(credit.get("tools") or 0)
        # AN ANSWER A MESSAGE CAME IN BEHIND is continued by this leg's answer too (`EventsMixin._take_steers`).
        if isinstance(folded := replay.last_checkpoint(conn, ctx.trace_id, "folded"), str):
            adapter._folded = folded
    if messages:
        adapter.messages = messages
    if prior:
        adapter.prior = tuple(prior)
    if approved_call:
        adapter.approved_call = approved_call
    # A HEAVY HELPER NEVER ASKS (`core.agent.subagents.heavy`): nobody is asked of it, so a pause is a refusal and a mode or space files no card.
    adapter.heavy = heavy_mod.is_helper(conn, ctx.trace_id)
    adapter.group_stage = lambda: heavy_mod.group_stage(conn, ctx.trace_id)
    adapter.group_note = lambda: heavy_mod.group_note(conn, ctx.trace_id)
    adapter.unattended = unattended or adapter.heavy
    adapter.influenced_by = tuple(influenced_by)
    if usage_seed:
        adapter.prior_tokens, adapter.prior_tool_calls, adapter.prior_wall_s = usage_seed

    n_events, status = 0, "error"
    # The run's fences carry its conversation's mark, so earlier results keep their bytes; a child shares its parent's.
    with fence.use((record_mod.conversation_of(conn, ctx.trace_id) if conn is not None else "") or ctx.trace_id):
        async for event in adapter.run_task(task, ctx, route.caps):
            sink.emit(event)
            n_events += 1
            status = event.status
            if on_event is not None:
                on_event(event)

    status = adapter.last_status or status
    output = adapter.last_output
    if status == "budget_exceeded":
        # `last_output` is the cap's own note; `_with_reason` names the cap, numbers and remedy.
        output = _with_reason(status, "", output, first_turn=not prior)

    unaccounted = ingest_quietly(conn, ctx.trace_id)
    if unaccounted:
        # Never `ok`, never a pause with no card: an unfiled held call would finish green with nothing to tap.
        line = f"_({unaccounted})_"
        return "error", (f"{output.rstrip()}\n\n{line}" if output.strip() else line), n_events
    return status, output, n_events


def _with_reason(status: str, output: str, note: str | None,
                 *, first_turn: bool = False) -> str:
    """A failing run says WHY: the note is appended to the answer, never substituted, and only on a failure."""
    if status.startswith("ok") or not note:
        return output
    line = f"_({explain_note(note, first_turn=first_turn)})_"
    return f"{output.rstrip()}\n\n{line}" if output.strip() else line


#: Remedies for a cap note (`which=seen>limit`), which must not reach the owner raw; every `which` a cap
#: path raises needs an entry (`core/agent/turn.py` and `core/agent/dispatch.py` raise them).
_CAP_HELP = {
    # Each sentence names something the owner can do and carries both the measurement and the limit.
    "max_tokens": (
        "this turn used {seen} units, over OpenAssist's own per-run budget cap of {limit}, and asked "
        "for more work after it was told the budget was spent — a setting, not a limit of the model "
        "(a prompt read from the cache counts a tenth). Start a new conversation to reset the "
        "thread, or ask for less at once"),
    # A first turn cannot be told to start a new conversation; it caps when one question fans out.
    "max_tokens/first_turn": (
        "this first turn used {seen} units, over OpenAssist's own per-run budget cap of {limit}, "
        "and asked for more work after it was told the budget was spent — an OpenAssist setting, not "
        "a limit of the model. One question gets there when it fans out into many model calls. "
        "Ask for less at once, or split the question across turns"),
    "max_heavy_group_tokens": (
        "this Heavy helper's group used {seen} units together, over the Heavy group cap of {limit} "
        "(agent.max_heavy_group_tokens), so it stopped with what it had; the other helpers' reports still reach the answer"),
    "max_tool_calls": (
        "this run made {seen} tool calls against a cap of {limit}. Either the task needs more "
        "steps than the cap allows, or the loop was going round in circles — "
        "the turn's trace in the conversation lists what it called"),
    "max_model_calls": (
        "this run needed model call {seen} against a cap of {limit}. Either the task needs more "
        "steps than the cap allows, or the loop was going round in circles — "
        "the turn's trace in the conversation lists what it did"),
    "max_wall_clock_s": (
        "this run was stopped after {seen} seconds of wall clock, over the {limit} allowed. "
        "Work finished before the stop is kept and logged; the answer is the part that did "
        "not finish"),
}


_KIND_WORDS = {
    "in": "fresh (uncached) input to the model",
    "out": "the model's own output",
    "cache_read": "re-reading the cached prompt and thread",
    "cache_write": "writing the prompt and thread into the model's cache",
}


def ingest_quietly(conn, trace_id: str | None = None) -> str | None:
    """Fold the guard's decisions onto the spans; a sentence when it could not.

    Quiet on a host, loud in the room: an unlanded fold leaves held tools with no card and the run `ok`.
    """
    from core.security.critic import review_quietly

    trouble = _fold_the_ledger(conn)
    if trouble:
        return trouble if runtime.service_role() == "agent" else None

    # The critic runs here, scoped to this run; a caller with no trace keeps the sweep.
    review_quietly(conn, trace_id=trace_id, is_read=_is_read)
    return None


def _is_read(tool: str) -> bool:
    """Whether `tool` only reads (`mode.READ_ONLY`, or a plugin tool sealed as one); plugins read only when a card asks."""
    from core.agent.loop import mode as mode_mod
    from core.tools import mcp as mcp_tools

    if tool in mode_mod.READ_ONLY:
        return True
    try:
        return any(tool in reads for reads in mcp_tools.reads_by_plugin().values())
    except Exception:                                                  # noqa: BLE001 -- a store that cannot be read leaves the card reviewed as before
        return False


def _the_ledger_went_unread(exc: Exception) -> str:
    """What the person is told when the fold did not happen: what is unknown, not an asserted hold."""
    return ("this turn could not check whether the guard held anything for you to "
            "approve, so it is being reported as failed rather than done; nothing was "
            "lost, and asking again will pick it up")


def _fold_the_ledger(conn) -> str | None:
    """The fold, wherever the ledger is reachable: in the agent role the door is asked (it mounts `/audit`)."""
    from core.security.audit import ingest

    if runtime.service_role() == "agent":

        try:
            web_client.courier_ingest()
            return None
        except web_client.WebRefused as exc:
            if exc.status == 429:
                # The door is already folding; the cursor picks these lines up next time.
                return None
            return _the_ledger_went_unread(exc)
        except Exception as exc:                                          # noqa: BLE001
            return _the_ledger_went_unread(exc)
    try:
        ingest(conn)
    except Exception:
        return "the guard's ledger could not be read"


def _cap_tallies(tail: str) -> dict[str, tuple[int, float]]:
    """kind -> (raw, weighted) from a note's tallies; empty on any malformed token (an old hostd)."""
    out: dict[str, tuple[int, float]] = {}
    for token in tail.split():
        kind, _, arithmetic = token.partition("=")
        raw, _, product = arithmetic.partition("*")
        _weight, _, weighted = product.partition("=")
        try:
            out[kind] = (int(float(raw)), float(weighted))
        except ValueError:
            return {}
    return out


def explain_note(note: str, *, first_turn: bool = False) -> str:
    """A run's failure note as an actionable sentence. Pure. `first_turn` decides whether "start a new
    conversation" is a remedy."""
    head, _, tail = (note or "").partition(" ")
    which, _, rest = head.partition("=")
    seen, _, limit = rest.partition(">")
    template = _CAP_HELP.get(f"{which}/first_turn" if first_turn else which,
                             _CAP_HELP.get(which))
    if not template or not limit:
        return f"the engine reported: {note}"
    try:
        pretty = f"{int(float(limit)):,}", f"{int(float(seen)):,}"
    except ValueError:                                            # pragma: no cover
        pretty = limit, seen
    text = template.format(limit=pretty[0], seen=pretty[1])
    tallies = _cap_tallies(tail) if which == "max_tokens" else {}
    if tallies:
        kind = max(tallies, key=lambda k: tallies[k][1])
        raw, weighted = tallies[kind]
        text += (f". Most of the charge was {_KIND_WORDS.get(kind, kind)}: "
                 f"{weighted:,.0f} weighted, from {raw:,} raw tokens")
    return text

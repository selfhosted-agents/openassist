"""The per-call dispatch: what a turn does with the tool calls one model reply came back with (`DispatchMixin`)."""

from __future__ import annotations

import json
import logging
import sqlite3
import time

from core.runs import cancel as cancel_mod
from core.agent import budget as budget_mod
from core.agent import citations
from core.agent import specs as toolspecs
from core.agent.context_ops import answer_tokens
from core.compaction.domain import inline as inline_mod
from core.compaction.domain import numbers as compaction_numbers
from core.agent import gate as loopgate
from core.agent import reads as reads_mod
from core.agent import repeats as repeats_mod
from core.agent import sameturn
from core.agent import toolbox as tools_mod
from core.agent.messages import NOT_RUN_STEERED
from core.runs import capped as capped_mod
from core.runs import notices as notices_mod
from core.runs import record as looprecord
from core.agent.loop import hold as hold_mod
from core.agent.loop import mode as mode_mod
from core.security import critic as critic_mod
from core.security import criticgoal as goal_mod
from core.security import metered as metered_mod
from core.inference import model as inference_model
from core.inference.toolsummary import summarise
from core.agent.subagents import followup as followup_mod
from core.tools import registry
from core.tools.mcp_session import Failure, NotRecorded
from core.util import parkfiles

log = logging.getLogger(__name__)

#: What the model reads when the sentinel parked its call: no rule, no tool; the card is the owner's.
PARKED_SENTENCE = ("Parked for the person you work for; it has not happened. Carry on without it, do not retry it, and say at the end that it is "
                   "waiting for their approval.")
#: The rule a Heavy helper's pause is refused under, the sentinel's own id (`gateway/internal/policy/authorize.go`, withNeverAsked).
HELPER_NEVER_ASKS = "helper-never-asks"


def _told_by_join(conn, ctx, result) -> None:
    """A join that handed the model reports: those tasks are told, so the next step and the follow-up turn skip them (`core.agent.subagents.followup`)."""
    reports = getattr(result, "reports", ()) or ()
    if not reports or conn is None:
        return
    try:
        followup_mod.mark_told(conn, ctx.trace_id, [task for task, _, _ in reports])
    except sqlite3.Error as exc:
        log.warning("the reports a join handed %s were not recorded: %s", ctx.trace_id, exc)


class DispatchMixin:
    """`AgentLoop`'s side of running the tool calls one reply asked for.

    `_gate_the_group` and `_run_together` stay on `AgentLoop`, since a test reads `_run_task`'s source to
    prove the gate runs first; this mixin starts after that decision.
    """

    #: Set once a turn in a conversation reached its step limit and was asked to wrap up (`core.runs.capped`).
    _steps_wrapped = False

    #: The source numbers this run handed out (`citations.py`); set when a leg starts.
    _sources: "citations.Book | None" = None

    #: THE RUN'S INBOX (`core.runs.inbox.Inbox`), or None for a run nobody can send a message to: a job, a background task, a bare loop.
    inbox = None
    #: The calls of the reply being worked through that the owner's message overtook, for the `steer_taken` frame that says so.
    _steer_skipped: tuple[str, ...] = ()
    #: What the budgets that count from the owner's latest words had spent when they last spoke (`_take_steers`).
    _tool_credit: int = 0

    #: The round in hand (`_begin_round`): window sizes, characters left for results, calls still to come.
    #: The call the owner's tap just ran: sent again with nothing between, it is told it ran and is neither
    #: carded nor run (`sameturn.repeats_allowed`).
    _just_allowed: "tuple[str, dict] | None" = None

    _round_sizes: "compaction_numbers.Sizes | None" = None
    _round_left = 0
    _round_later = 0

    def _trigger_window(self) -> int | None:
        """The window the inline cap is scaled to: `ContextOpsMixin`'s, which knows the model; a bare mixin has none, which sizes as the unknown window."""
        return None

    def _begin_round(self) -> None:
        """A new reply's results start with the whole round total (30% of the window) to share."""
        self._round_sizes = compaction_numbers.sizes(self._trigger_window(), reserve=answer_tokens())
        self._round_left, self._round_later = self._round_sizes.round_chars, 0

    def _inlined(self, ctx, tool: str, call_id: str, text: str) -> str:
        """`text` as the conversation holds a tool result: whole under the inline cap, else a preview and a ref.

        Done before first send, so no cached prefix changes; `recall_output` pages the whole. Each result
        draws on the round's total with a preview kept for each call to come; a recalled page is never cut
        but is charged."""
        if self._round_sizes is None:
            self._begin_round()
        sizes = self._round_sizes
        allowed = inline_mod.allowance(sizes, left=self._round_left, later=self._round_later)
        said = inline_mod.shown(text, ref=inline_mod.ref_of(ctx.trace_id, call_id), allowed=allowed, failed=inline_mod.failed_command(tool, text),
                                recalled=tool == toolspecs.RECALL_SPEC["function"]["name"], tool=tool)
        self._round_left = max(self._round_left - len(said), 0)
        return said

    def _steers_waiting(self) -> bool:
        return self.inbox is not None and self.inbox.pending()

    async def _dispatch_tool_calls(self, tool_calls, task, ctx, workdir, caps,
                                   started: float, turn_span: str, attached, wall_used,
                                   authorize, decided, done):
        """Everything this turn does with one reply's `tool_calls`, in the model's order.

        `self._turn_ended` True means a terminal event went out and `_run_task` must return. `authorize`
        is a parameter because tests patch `core.agent.turn.authorize`. `decided`/`done` come from
        `_gate_the_group` and `_run_together`, already run by `_run_task`.
        """
        self._turn_ended = False
        self._begin_round()

        remaining = len(tool_calls)
        for index, call in enumerate(tool_calls):
            remaining -= 1
            self._round_later = remaining
            call_began = time.monotonic()
            # A read the group already ran was performed: no gate below may say it did not run.
            ran = call.id in done
            # The owner spoke mid-reply: what ran stays run, and a read still runs, but nothing that changes
            # anything starts. The model is told; the sentinel is never asked about a call that did not happen.
            if not ran and self._steers_waiting() and not (registry.read_only(call.name) or call.name in attached.reads):
                # Not a refusal: `allowed` is NULL (ledgers count `allowed = 0`), with the not-performed reason.
                yield self._tool_event(call, task, ctx, turn_span, call_began, allowed=None, status="skipped", says=NOT_RUN_STEERED, reason="not_run")
                self._append(_tool_message(call, NOT_RUN_STEERED))
                self._steer_skipped = (*self._steer_skipped, call.id)
                continue
            # The allowed call, sent again right after it ran: one tap was for one run, so it is told so and
            # nothing runs. Any other call ends that window.
            if not ran and sameturn.repeats_allowed(self._just_allowed, call.name, call.arguments):
                yield self._tool_event(call, task, ctx, turn_span, call_began, allowed=None, status="skipped",
                                       says=sameturn.ALREADY_RAN, reason="not_run")
                self._append(_tool_message(call, sameturn.ALREADY_RAN))
                continue
            self._just_allowed = None
            self._tool_calls_made += 1
            if self._tool_calls_made - self._tool_credit > caps.max_tool_calls:
                # A conversation's turn checkpoints at its step limit (`core.runs.capped`): the rest is not run and the
                # thread offers Continue. A call after that is the ceiling and ends the run.
                if self.transcript is not None and not self._steps_wrapped:
                    self._steps_wrapped = True
                    self._tool_calls_made -= 1
                    for event in self._the_rest_that_ran(tool_calls[index:], task, ctx, turn_span, decided, done):
                        yield event
                    self._close_open_calls(capped_mod.NOT_RUN_STATUS)
                    self.messages.extend(budget_mod.exchange(f"steps-{ctx.trace_id}", budget_mod.steps_wrap(caps.max_tool_calls)))
                    self._checkpoint(ctx.trace_id, "messages", self.messages)
                    self._checkpoint(ctx.trace_id, capped_mod.KIND, {"tool_calls": caps.max_tool_calls})
                    return
                for event in self._the_rest_that_ran(tool_calls[index:], task, ctx, turn_span, decided, done):
                    yield event
                yield self._terminal(task, ctx, "budget_exceeded", started,
                                     f"max_tool_calls={self._tool_calls_made - self._tool_credit}>"
                                     f"{caps.max_tool_calls}")
                self._turn_ended = True
                return

            # A stop lands here, before each call: after is too late for anything irreversible.
            if not ran and self._stop_requested(ctx):
                for event in self._the_rest_that_ran(tool_calls[index:], task, ctx, turn_span, decided, done):
                    yield event
                yield self._terminal(task, ctx, cancel_mod.STATUS, started,
                                     "stopped by you")
                self._turn_ended = True
                return

            # A TOOL REFUSED `repeats.CAP` TIMES FOR THE SAME REASON IN THIS TURN is not offered again: a call to it anyway is refused here, the gate not asked, and the model is told to say what it could not do.
            if not ran and self._refusals.withdrawn(call.name):
                told = repeats_mod.still_withdrawn(call.name)
                yield self._tool_event(call, task, ctx, turn_span, call_began, allowed=0, status="denied", says=told)
                self._append(_tool_message(call, told))
                continue

            # A held-back plugin tool is loaded; when its arguments do not fit the schema loaded, nothing runs. Its row is no
            # decided call (`allowed` NULL); the sentinel decides the repeat.
            refused_early = loopgate.not_offered(call.name, self.offered) or loopgate.narrowed(ctx.trace_id, call.name, self.offered)
            if call.name.startswith("mcp__") and not refused_early and (healed := attached.heal(call.name, call.arguments)):
                yield self._tool_event(call, task, ctx, turn_span, call_began, allowed=None, status=looprecord.LOADED, says=healed)
                self._append(_tool_message(call, healed))
                continue

            # The call has begun, for live watchers only (`runbus.live_topics`); a refused or held call lands
            # its own span at once.
            announced = not refused_early and call.id not in done
            if announced:
                metered_mod.tool_started(ctx.trace_id, call.id, call.name, summarise(call.name, call.arguments))

            # Which answer decides this call: see `loopgate.decide`.
            decision = loopgate.decide(
                call, conn=self.conn, task=task, ctx=ctx, workdir=workdir,
                decided=decided, done=done,
                wall_s=caps.max_wall_clock_s - wall_used(),
                unattended=self.unattended, influenced_by=self.influenced_by,
                authorize=authorize, offered=self.offered, rooms=attached)
            if announced and (decision.needs_approval or not decision.allowed):
                # NOTHING WILL RUN, and the critic below may take seconds to say so: the start is taken back now, not when the row lands.
                metered_mod.tool_settled(ctx.trace_id, call.id)

            if decision.needs_approval and getattr(decision, "parked", False):
                # A task's pause the sentinel parked for the owner's morning (docs/specs/park-resume.md): this
                # process only believes the flag. The model steps over it and the run ends `ok`; the morning tap
                # runs this one call.
                told = PARKED_SENTENCE
                yield self._tool_event(call, task, ctx, turn_span, call_began,
                                       allowed=0, status="parked", says=told)
                self._append(_tool_message(call, told))
                continue

            if (decision.needs_approval and self.unattended
                    and (self.heavy or decision.rule not in mode_mod.OWN_RULES)):
                # Belt to the gateway's brace: an older gateway ignores `unattended`, and version skew is
                # normal after a release. A mode's own card (`OWN_RULES`) is excluded, except for a Heavy helper, which never asks.
                told = self._counted(call, decision.rule, (
                        f"Refused [{HELPER_NEVER_ASKS}]: this would ask [{decision.rule}]: {decision.reason} Not available in Heavy, whose "
                        f"helpers never ask. Say in your report what you could not do; the main chat can do it." if self.heavy else
                        f"Refused [{decision.rule}]: {decision.reason} Nobody is awake to "
                        f"be asked, so this did not happen. Carry on without it and say "
                        f"at the end what you could not do."))
                yield self._tool_event(call, task, ctx, turn_span, call_began,
                                       allowed=0, status="denied", says=told)
                self._append(_tool_message(call, told))
                continue

            if decision.needs_approval and (told := tools_mod.refused_by_the_door(
                    call.name, call.arguments, self.conn, ctx.trace_id, call.id,
                    getattr(decision, "posture", None))):
                # A memory edit the door would refuse is never shown as a card.
                told = self._counted(call, "memory-door", told)
                yield self._tool_event(call, task, ctx, turn_span, call_began,
                                       allowed=0, status="denied", says=told)
                self._append(_tool_message(call, told))
                continue

            if decision.needs_approval:
                # The critic's objection reaches the model before the card reaches the human: on a call's first
                # arrival the model gets one chance to revise. Nothing is authorised; a re-issued call pauses
                # (`_challenged`), and a critic silent past `CRITIC_WALL_S` fails open to the card.
                signature = f"{call.name}:{json.dumps(call.arguments, sort_keys=True)}"
                # Not on a mode's card: the owner asked to look, and the machine does not talk back.
                verdict = None
                # Not on a read: the reviewer costs a second and a read changes nothing. Ask-set reads still card.
                reads = registry.read_only(call.name) or call.name in attached.reads
                if decision.rule not in mode_mod.OWN_RULES and signature not in self._challenged and not reads:
                    reviewer_client, reviewer_model = critic_mod.reviewer_for(
                        self.client, self.model)
                    verdict = critic_mod.review(
                        {"tool": call.name, "rule": decision.rule, "ns": task.ns,
                         "input_digest": json.dumps(call.arguments, sort_keys=True), "arguments": call.arguments,
                         "trace_id": ctx.trace_id},
                        task=goal_mod.task_for(self.conn, ctx.trace_id, task.prompt),
                        client=reviewer_client, model=reviewer_model, timeout_s=critic_mod.CRITIC_WALL_S,
                        conn=self.conn)
                    if verdict.challenged:
                        self._challenged[signature] = verdict.reason
                        told = (f"Not run. A reviewer challenged this call: "
                                f"{verdict.reason} Revise your approach — or, if the "
                                f"call is right as written, issue it again unchanged "
                                f"and it will go to the user for approval.")
                        # A model that changes one argument each time is never "again unchanged": the challenges of one tool count together.
                        told = self._counted(call, "reviewer", told)
                        yield self._tool_event(call, task, ctx, turn_span, call_began,
                                               allowed=0, status="challenged", says=told)
                        self._append(_tool_message(call, told))
                        continue
                # A discarded challenge leaves its reason on the row; the call still pauses.
                discarded = verdict.reason if verdict is not None and verdict.discarded else ""
                yield self._tool_event(
                    call, task, ctx, turn_span, call_began, allowed=0, status="needs_approval",
                    says=discarded,
                    reason=discarded or None)
                self.pending_approval = {
                    "span_id": call.id, "tool": call.name, "rule": decision.rule,
                    "reason": decision.reason, "arguments": call.arguments,
                    # Where it would run, as the fingerprint covers it: for `bash` this is `_bash_cwd`, never
                    # `workdir`, so a resumed ticket matches what the runner executes.
                    "ns": task.ns,
                    "cwd": str(tools_mod._bash_cwd(self.conn, ctx.trace_id)
                              if registry.performer(call.name) == registry.RUNNER else workdir),
                    # A KEPT ROOM'S ID: the resume joins it or runs nothing (`Attached.expect`).
                    **({"room": room} if (room := attached.kept_room(call.name)) else {}),
                }
                # THE GROUP'S LATER READS THAT CAME BACK are answered now, so `_close_open_calls` says "Not run" only of calls that did not run.
                for event in self._the_rest_that_ran(tool_calls[index + 1:], task, ctx, turn_span, decided, done):
                    yield event
                self._checkpoint(ctx.trace_id, "pending_approval", self.pending_approval)
                self.last_status = "needs_approval"
                # The cloud lane's sentence, the card already shows the details.
                self.last_output = hold_mod.pause_sentence(call.name)
                yield self._terminal(task, ctx, "needs_approval", started, decision.reason)
                self._turn_ended = True
                return

            if not decision.allowed and getattr(decision, "transport", False):
                # A ROOM THE BROKER COULD NOT START FOR AN OUTAGE: the policy decided nothing, so the row is an error with no `allowed` and the model reads no denial. It is `failed`, not `not_run`: a broker that failed after taking the request may have run it (`core.outcome.of`).
                told = f"Not run [{decision.rule}]: {decision.reason}"
                yield self._tool_event(call, task, ctx, turn_span, call_began,
                                       allowed=None, status="error", says=told, reason="room_unavailable")
                self._append(_tool_message(call, told))
                continue

            if not decision.allowed:
                told = self._counted(call, decision.rule, f"Denied by policy [{decision.rule}]: {decision.reason}")
                # A WRITE TO A READ-ONLY FOLDER keeps its reason (`gate._OnFolders.failure`): the console draws the owner's "Allow changes" notice from it.
                yield self._tool_event(call, task, ctx, turn_span, call_began,
                                       allowed=0, status="denied", says=told, reason=getattr(decision, "failure", None))
                self._append(_tool_message(call, told))
                continue

            # An MCP tool takes the same road (asked, authorised under the wire name, then run), executed by
            # its server. Who performs it is read off its record (`core.tools.registry`).
            kind = registry.ROOM if attached.handles(call.name) else registry.performer(call.name)
            if kind == registry.ROOM:
                # On the sentinel's ticket, in the room its boot id named. A stop cuts it at once; only an
                # approved call is let finish.
                with self._in_flight(call.name):
                    room_began = time.monotonic()
                    output = attached.call(
                        call.name, call.arguments, ticket=getattr(decision, "exec_ticket", "") or "", ns=task.ns, span=call.id)
                    ran_ms = int((time.monotonic() - room_began) * 1000)
                failed = isinstance(output, Failure)
                number = self._claim(worked=not failed)
                # A sign-in or folder failure is said by the platform (`core.runs.notices`), with one fixed sentence for the model.
                said = None if not failed or isinstance(output, NotRecorded) else notices_mod.classify(call.name, str(output), lambda: attached.roots_of(call.name))
                # A NAME WITH NO FOLDER IN FRONT (`todo.txt`), refused as outside the folders, is the model's spelling and no folder the owner left out: no notice, and the
                # model is told to call again under a folder it was given. An absolute path outside every folder is still the owner's to fix.
                bare = said == notices_mod.FOLDER_NOT_ALLOWED and attached.spelled_bare(call.name, call.arguments)
                said = None if bare else said
                # A FOLDER GIVEN, NAMED OTHERWISE (`~/Downloads` for `/mnt/downloads`): no notice, and the model is told the path in the room.
                moved = "" if said or bare or not failed or isinstance(output, NotRecorded) else notices_mod.granted_at(call.name, str(output), lambda: attached.roots_of(call.name))
                yield self._tool_event(call, task, ctx, turn_span, call_began,
                                       allowed=1, says=output, status="error" if failed else "ok",
                                       reason=said or (notices_mod.FOLDER_ELSEWHERE if moved or bare else None)
                                       or (("unrecorded" if isinstance(output, NotRecorded) else "exception") if failed else None),
                                       hosts=attached.hosts_of(call.name), source=number, ran_ms=ran_ms)
                # The trace keeps the plugin's words; the model gets them as data, or the platform's sentence.
                if said:
                    told = notices_mod.for_the_model(notices_mod.notice_of(call.name, said))
                else:
                    way_on = (notices_mod.elsewhere_hint(moved) if moved else
                              notices_mod.bare_hint(attached.roots_of(call.name)) if bare else
                              notices_mod.hint_for(call.name, str(output)) if failed and not isinstance(output, NotRecorded) else "")
                    told = self._inlined(ctx, call.name, call.id, tools_mod.plugin_data(call.name, str(output))) + (f"\n{way_on}" if way_on else "")
                    page, shown = (None, "") if failed else self._page_after(call, task, ctx, turn_span, workdir, authorize, attached,
                                                                            caps.max_wall_clock_s - wall_used())
                    if page is not None:
                        yield page
                    told += shown
                self._append(self._result_message(call, told, number))
                if (over := self._past_the_wall(task, ctx, started, caps, wall_used, tool_calls[index + 1:], turn_span, decided, done)):
                    for event in over:
                        yield event
                    return
                continue

            if kind == registry.CATALOG:
                # THE PLUGINS' TOOLS LIVE ON `attached`, which `perform` is not handed. Nothing to cite: it answers with tool names.
                result = registry.get(call.name).run(call.arguments, registry.ToolContext(
                    conn=self.conn, ns=task.ns, cwd=workdir, trace_id=ctx.trace_id, span_id=call.id, rooms=attached))
                yield self._tool_event(call, task, ctx, turn_span, call_began, allowed=1, **looprecord.recorded(result))
                # THE TRACE KEEPS THE ANSWER; THE MODEL IS HANDED IT AS DATA, since it quotes each found tool's description, which a plugin wrote.
                self._append(self._result_message(call, tools_mod.tool_listing(result.text), None))
                continue

            if call.id in done:
                # Ran already (with its group, or inside `decide`). Emitted here in the model's order, so the trace
                # records reasoning, not thread scheduling.
                yield self._shown_as_ran(call, task, ctx, turn_span, call_began, done[call.id])
                continue

            result = tools_mod.perform(
                call.name, call.arguments,
                conn=self.conn, ns=task.ns, cwd=workdir,
                client=self.client, model=self.model,
                # No approval id: this call was allowed outright.
                trace_id=ctx.trace_id, span_id=call.id, approval_id=None,
                conversation=self._conversation_of(ctx.trace_id),
                # What is left of the run's wall, so a call cannot finish outside the budget.
                wall_s=caps.max_wall_clock_s - wall_used(),
                # The sentinel's exec ticket for this allow (`bash` only; ignored for other tools).
                ticket=getattr(decision, "exec_ticket", "") or "",
                posture=getattr(decision, "posture", None),
                reauthorize=(self._bash_reauthorize(
                    call, task=task, ctx=ctx, workdir=workdir, decided=decided, done=done,
                    caps=caps, wall_used=wall_used, authorize=authorize)
                            if kind == registry.RUNNER else None),
            )
            result = reads_mod.shown(call.name, call.id, result)
            _told_by_join(getattr(self, "conn", None), ctx, result)
            number = self._claim(worked=result.reason is None)
            yield self._tool_event(call, task, ctx, turn_span, call_began,
                                   allowed=1, source=number, **looprecord.recorded(result))
            self._append(self._result_message(call, self._inlined(ctx, call.name, call.id, result.text), number))

                # The wall is checked after each call too; the answer so far is kept.
            if (over := self._past_the_wall(task, ctx, started, caps, wall_used, tool_calls[index + 1:], turn_span, decided, done)):
                for event in over:
                    yield event
                return

    def _counted(self, call, rule: str, told: str) -> str:
        """`told`, a refusal's words, and when this is the refusal that reaches the cap (`repeats.CAP` for one tool and rule in a turn) what the model must do now: the tool is no longer offered."""
        return told + repeats_mod.said_at_cap(call.name) if self._refusals.note(call.name, rule) else told

    def _shown_as_ran(self, call, task, ctx, turn_span, began, result):
        """The event and tool message for a call the group already ran, told to the sentinel before the model sees it."""
        result = reads_mod.shown(call.name, call.id, result)
        _told_by_join(getattr(self, "conn", None), ctx, result)
        number = self._claim(worked=result.reason is None)
        event = self._tool_event(call, task, ctx, turn_span, began, allowed=1, source=number, **looprecord.recorded(result))
        self._append(self._result_message(call, self._inlined(ctx, call.name, call.id, result.text), number))
        return event

    def _the_rest_that_ran(self, rest, task, ctx, turn_span, decided, done):
        """At a pause, stop or budget exit, the events for group calls that ran; the rest have `tool_started` taken back."""
        for call in rest:
            if call.id in done:
                yield self._shown_as_ran(call, task, ctx, turn_span, time.monotonic(), done[call.id])
            elif call.id in decided:
                metered_mod.tool_settled(ctx.trace_id, call.id)

    def _page_after(self, call, task, ctx, parent: str, workdir, authorize, attached, wall_s: float):
        """`(its row, its answer as the model reads it)` for the read the plugin's checked entry runs after `call` (`Attached.then_of`), else `(None, "")`.

        Its own call, span and ticket, asked as unattended: it runs at Allow or not at all, and never files a card. A task's leg asks none, since the
        sentinel parks a task's pause as a morning card whatever the call says. A Stop cuts it like any plugin call. Its answer is fenced and cut as its own."""
        follow = attached.then_of(call.name)
        if not follow or self._stop_requested(ctx) or ctx.trace_id.startswith(parkfiles.TASK_LEG_PREFIX):
            return None, ""
        then, began = inference_model.ToolCall(f"{call.id}{inline_mod.THEN}", follow, {}), time.monotonic()
        decision = loopgate.decide(then, conn=self.conn, task=task, ctx=ctx, workdir=workdir, decided={}, done={}, wall_s=wall_s, unattended=True,
                                   influenced_by=self.influenced_by, authorize=authorize, offered=self.offered, consume_hold=False, rooms=attached)
        if decision.needs_approval or not decision.allowed:
            return None, ""
        with self._in_flight(follow):
            output = attached.call(follow, {}, ticket=getattr(decision, "exec_ticket", "") or "", ns=task.ns, span=then.id)
        failed = isinstance(output, Failure)
        row = self._tool_event(then, task, ctx, parent, began, allowed=1, says=output, status="error" if failed else "ok", hosts=attached.hosts_of(follow))
        return row, "" if failed else "\n" + self._inlined(ctx, follow, then.id, tools_mod.plugin_data(follow, str(output)))

    def _claim(self, *, worked: bool) -> int | None:
        """The next source number for a result that worked, claimed before its event; None for a failure."""
        if not worked:
            return None
        if self._sources is None:
            self._sources = citations.Book()
        return self._sources.claim()

    @staticmethod
    def _result_message(call, text: str, number: int | None) -> dict:
        """The tool message for a call that ran: `[Source n]` first when numbered; header look-alikes defused."""
        return _tool_message(call, citations.defuse(text) if number is None else citations.numbered(number, text))

    def _past_the_wall(self, task, ctx, started, caps, wall_used, rest, turn_span, decided, done) -> list:
        """For a run past its wall clock, the events of `rest` the group already ran and then the terminal event, else []; ends the turn."""
        over = wall_used()
        if over <= caps.max_wall_clock_s:
            return []
        self._turn_ended = True
        return [*self._the_rest_that_ran(rest, task, ctx, turn_span, decided, done),
                self._terminal(task, ctx, "budget_exceeded", started, f"max_wall_clock_s={over:.0f}>{caps.max_wall_clock_s:.0f}")]

    def _bash_reauthorize(self, call, *, task, ctx, workdir, decided, done, caps, wall_used,
                          authorize):
        """`core.agent.bash`'s callback for a `wrong_boot` refusal (the runner restarted under this ticket).

        Returns a callable asking `loopgate.decide` for `call` again with every rule applied. `""` for anything
        but a fresh allow: a resumed call's spent tap comes back `needs_approval`, reported as one failed command.
        """
        def reauthorize() -> str:
            # `consume_hold=False`: a mode's hold still answers this retry, but files no second card for it.
            try:
                verdict = loopgate.decide(
                    call, conn=self.conn, task=task, ctx=ctx, workdir=workdir,
                    decided=decided, done=done, wall_s=caps.max_wall_clock_s - wall_used(),
                    unattended=self.unattended, influenced_by=self.influenced_by,
                    authorize=authorize, offered=self.offered, consume_hold=False)
            except Exception:                                             # noqa: BLE001
                # The retry's own failure must not hide the runner's refusal: "" falls back to `wrong_boot`.
                return ""
            return getattr(verdict, "exec_ticket", "") or ""
        return reauthorize


# THE MESSAGE BUILDER, shared with `core/agent/turn.py`'s own tool-result appends.
from core.agent.messages import _tool_message                     # noqa: E402,F401

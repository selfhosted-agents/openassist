"""The turn's own bookkeeping: checkpoints, the stop check, and the one `model_call` event every exit yields (`EventsMixin`)."""

from __future__ import annotations

import contextlib
import dataclasses
import logging
import sqlite3
import time

from core.settings import retention
from core.runs import cancel as cancel_mod
from core.runs import capped as capped_mod
from core.runs import inflight as inflight_mod
from core.runs import stopfacts as stopfacts_mod
from core.runs import record as looprecord
from core.agent import budget as budget_mod
from core.agent.messages import outside_message, steer_message
from core.compaction.domain import inline as inline_mod
from core.security import posture as posture_mod
from core.security import provenance as provenance_mod
from core.sessions import blocks as blocks_mod
from core.agent.subagents import followup as followup_mod
from core.types import Event, new_id
from core.util import stayed


log = logging.getLogger(__name__)


class EventsMixin:
    """`AgentLoop`'s side of recording what a turn did, and of being told to stop."""

    #: The port telling watchers the loop read the owner's messages: `announce(kind, trace_id, payload)`; None tells nobody.
    announce = None
    #: The port writing a continued answer as its own thread row, `keep_folded(trace_id, text)`, when the leg
    #: ends in anything but `ok`; None leaves only the `folded` checkpoint.
    keep_folded = None
    #: The run this loop is answering, for the ref a tool result is given (`_append`); set when a leg starts.
    _trace_id = ""
    #: The calls a stop was let finish (`_let_finish`), in order.
    _finished_through_a_stop: list = []
    watch = None

    def _conversation_of(self, trace_id: str) -> str:
        return looprecord.conversation_of(self.conn, trace_id)

    def _checkpoint(self, trace_id: str, kind: str, payload) -> None:
        if self.checkpointer is None:
            return
        self.checkpointer(trace_id, kind, payload)

    def _append(self, message: dict) -> None:
        """The one way a message joins the transcript: the loop's list, and the conversation's kept transcript when it has one."""
        if message.get("role") == "tool" and "ref" not in message and self._trace_id and message.get("tool_call_id"):
            message["ref"] = inline_mod.ref_of(self._trace_id, str(message["tool_call_id"]))     # the name a stub gives it, whichever run's history it ends up in
        self.messages.append(message)
        if self.transcript is not None:
            by = message.get("produced_by") or ({"provider": self.provider, "model": self.ran_model or self.model}
                                                if message.get("role") == "assistant" else None)
            self.transcript.add(message, by)

    def _take_steers(self, ctx, wall_used: float) -> bool:
        """Read what the owner sent while the run worked, at a step boundary, as one user turn; True when any.

        An answer the message came in behind is continued, not answered again (`_folded`, checkpointed). The
        budgets that count from the owner's latest words restart here; the token cap stays the run's."""
        steers = self.inbox.take() if self.inbox is not None else []
        if not steers:
            return False
        spans = [provenance_mod.steer_span(self.conn, s) for s in steers] if self.conn is not None else []
        owners = self._the_owners_messages(steers, spans)
        if not all(owners):
            # A MESSAGE NOTHING VOUCHES FOR TAINTS THE TURN on the sentinel (`/turns/thread`, which answers no posture), so the run row says it too (`gate.outside_seen`).
            posture_mod.raise_flags(self.conn, ctx.trace_id, internet=True)
        answered = self._answer_so_far is not None
        if answered:
            self._folded = self.last_output = self._answer_so_far        # a stop before the next answer keeps this one
            self._checkpoint(ctx.trace_id, "folded", self._folded)
        self._answer_so_far = None
        shown = [s.text if ours else outside_message(s.text, self._session_of(ctx)) for s, ours in zip(steers, owners)]
        message = steer_message(shown, answered=answered)
        if spans:
            # Receipts per part, so a replay judges a steered message again; unvouched words carry none.
            message["origin"] = {"spans": [{**{k: sp[k] for k in ("kind", "source", "receipt", "trace", "seq")}, "text": text} for sp, text in zip(spans, shown)]}
        self._append(message)
        if any(owners):
            # A message nothing vouches was the owner's restarts no budget: the budgets count from the owner's latest words.
            self._wall_credit += wall_used
            self._tool_credit, self._model_credit = self._tool_calls_made, self._model_calls_made
            self._checkpoint(ctx.trace_id, "credit", {"wall": self._wall_credit, "tools": self._tool_credit})
        skipped, self._steer_skipped = self._steer_skipped, ()
        if self.announce is not None:
            self.announce("steer_taken", ctx.trace_id, {"message_ids": [s.message_id for s in steers if s.message_id is not None],
                                                        "skipped_calls": list(skipped), "answered": answered})
        return True

    #: The tasks whose reports this run was handed (`_take_reports`), kept here as well as on record, so a record that failed to write hands none twice.
    _reported: frozenset = frozenset()

    def _take_reports(self, ctx, *, answered: bool = False) -> bool:
        """The reports of this run's tasks that ended since it was last told, after the sentinel was told
        (`provenance.joined`); True when any. One the sentinel could not be told of stays for the next turn.

        Handed as the system's call and result, never a user turn, so a task's instruction never reads in the
        owner's voice. `answered` means the answer is written again, and the screen replaces the old one."""
        if self.conn is None or not getattr(ctx, "trace_id", ""):
            return False
        try:
            found = followup_mod.for_the_running_parent(self.conn, ctx.trace_id, self.messages, self._reported)
        except sqlite3.Error as exc:
            log.warning("the reports of the tasks of %s were not read: %s", ctx.trace_id, exc)
            return False
        if found is None:
            return False
        text, reports = found
        if provenance_mod.joined(reports) is False:
            return False
        tasks = [task for task, _, _ in reports]
        self._reported = self._reported | frozenset(tasks)
        self.messages.extend(budget_mod.exchange(followup_mod.reports_call_id(ctx.trace_id, len(self.messages)), text, tasks=tasks))
        self._checkpoint(ctx.trace_id, "messages", self.messages)
        try:
            followup_mod.mark_told(self.conn, ctx.trace_id, tasks)
        except sqlite3.Error as exc:
            log.warning("the reports handed to %s were not recorded: %s", ctx.trace_id, exc)
        if self.announce is not None:
            self.announce("reports_taken", ctx.trace_id, {"tasks": tasks, "answered": answered})
        return True

    def _session_of(self, ctx) -> str:
        """The conversation a fence is marked for: the run's own, else its trace."""
        return (self._conversation_of(ctx.trace_id) if self.conn is not None else "") or ctx.trace_id

    def _the_owners_messages(self, steers, spans=None) -> list[bool]:
        """Which inbox messages are the owner's: those the sentinel vouches for by their stored receipt bound to this run.

        The inbox is agent-writable; an unvouched message taints the turn. Only with nothing to check (no
        capability or key) is every message the owner's."""
        if self.conn is None:
            return [True] * len(steers)
        if spans is None:
            spans = [provenance_mod.steer_span(self.conn, s) for s in steers]
        verdicts = provenance_mod.presented(spans)
        return [True] * len(steers) if verdicts is None else verdicts

    def _shield(self, name: str = ""):
        """A shield against a Stop for a call that must not be cut (an approved irreversible one); a bare loop shields nothing."""
        return self.watch.shielded(name) if self.watch is not None else contextlib.nullcontext()

    def _in_flight(self, name: str):
        """Mark a call a Stop would cut mid-flight (a plugin's call, a command), so the stop's summary can name it: whether it finished is not known."""
        return self.watch.flying(name) if self.watch is not None else contextlib.nullcontext()

    def _announce_finishing(self, trace_id: str, tool: str) -> None:
        """Say what a stop is waiting for: an approved call that had already begun. Said once, from the watcher's thread, so the screen is not silent until it returns."""
        if self.announce is not None:
            self.announce("finishing", trace_id, {"tool": tool})

    def _announce_compacting(self, trace_id: str, done: bool, **facts) -> None:
        """Announce a checkpoint being written (with `on_machine`, `budget_s`) and finished (`trimmed`), so the wait is named.

        A failing listener never costs the turn."""
        if self.announce is not None:
            try:
                self.announce("compacting", trace_id, {"done": done, **facts})
            except Exception:                                                    # noqa: BLE001
                log.warning("the compacting frame of run %s was not published", trace_id, exc_info=True)

    def _let_finish(self, name: str, ctx) -> None:
        """Record that a stop landed while this call ran and the call was let finish, for the run's closing words."""
        if self._stop_requested(ctx):
            self._finished_through_a_stop = [*self._finished_through_a_stop, name]

    #: What a call that did not run is told, by how its run ended. The model reads it as the call's result.
    _NOT_RUN = {
        cancel_mod.STATUS: "Not run: the user stopped this run before this step.",
        "budget_exceeded": "Not run: this run reached its limit before this step.",
        "budget_spent": budget_mod.NOT_RUN,
        capped_mod.NOT_RUN_STATUS: budget_mod.STEPS_NOT_RUN,
        "needs_approval": "Not run: this step came after a call that is waiting for the user's approval.",
    }

    def _close_open_calls(self, status: str) -> bool:
        """Give every unanswered call of the last reply a result, since the Messages API refuses a request with an
        orphan tool use; the call waiting on a card is the exception. True when it wrote any."""
        keep = (str((self.pending_approval or {}).get("span_id") or ""),) if status == "needs_approval" else ()
        owed = blocks_mod.closing_messages(self.messages, self._NOT_RUN.get(status, blocks_mod.NOT_RUN), keep)
        for message in owed:
            self._append(message)
        return bool(owed)

    def _tool_event(self, call, task, ctx, parent: str, began: float, *, allowed: int | None,
                    status: str, says: str = "", reason: str | None = None,
                    isolated: bool | None = None, box: str | None = None,
                    hosts: tuple[str, ...] | None = None, source: int | None = None,
                    exit: int | None = None, ran_ms: int | None = None) -> Event:
        if allowed == 1:
            self._ran.append((call.name, call.arguments or {}, says))
        return looprecord.tool_event(call, task, ctx, parent, began, allowed=allowed,
                                     status=status, provider=self.provider, model=self.model,
                                     tier=self.tier, says=says, reason=reason, isolated=isolated,
                                     box=box, hosts=hosts, source=source, exit=exit, ran_ms=ran_ms)

    def _stop_requested(self, ctx) -> bool:
        """Has the owner asked for this run to end?

        One lookup; a database error surfaces. Checked at boundaries, since killing a call in flight loses the
        spans, and the ledger rows, for money already spent.
        """
        return self.conn is not None and cancel_mod.requested(self.conn, ctx.trace_id)

    def _on_machine(self) -> bool | None:
        """Where the last prompt went, for a row with no result to read it from; None when the client does not say."""
        ask = getattr(self.client, "reached_on_machine", None) or getattr(self.client, "answering_on_machine", None)
        said = ask() if callable(ask) else getattr(self.client, "on_machine", None)
        return said if isinstance(said, bool) else None

    def _keep_the_folded(self, ctx, status: str) -> None:
        """An answer the owner already saw is never replaced by an ending: a continued answer ending in anything
        but `ok` is written as its own row first, and the checkpoint cleared."""
        folded = self._folded
        if not folded or status.startswith("ok") or self.keep_folded is None:
            return
        try:
            self.keep_folded(ctx.trace_id, folded)
        except sqlite3.Error as exc:
            log.warning("the answer %s continued was not written as its own row: %s", ctx.trace_id, exc)
            return
        if (self.last_output or "").startswith(folded):
            self.last_output = self.last_output[len(folded):].lstrip()
        self._folded = None
        self._checkpoint(ctx.trace_id, "folded", "")

    def _terminal(self, task, ctx, status: str, started: float, note: str,
                  detail: str = "", sent: bool | None = None) -> Event:
        """The `model_call` row that closes a run on `status`: bookkeeping, not a call. `sent=False` says the model's prompt never left, which the row keeps in its `timings`
        (`stayed.NEVER_LEFT`) so a reader that asks whether anything left does not take the ending for a call; None says nothing."""
        self._keep_the_folded(ctx, status)
        self.last_status = status
        if status != "needs_approval":
            self.last_output = self.last_output or note
        # Every exit closes its calls here; a pause rewrites its `messages` checkpoint when it closed any.
        if self._close_open_calls(status) or status == "needs_approval":
            self._checkpoint(ctx.trace_id, "messages", self.messages)
        if status == cancel_mod.STATUS:
            self._checkpoint(ctx.trace_id, stopfacts_mod.KIND, stopfacts_mod.collect(
                self.conn, ctx.trace_id, cut=list(self.watch.cut) if self.watch is not None else [],
                let_finish=list(self._finished_through_a_stop)))
        # A turn ending without an answer closes its question in the transcript; a pause is not an ending.
        if self.transcript is not None and status not in inflight_mod.PAUSED_STATUSES:
            self.transcript.add({"role": "assistant", "content": blocks_mod.closing_marker(status, self.last_output or note)})
        # A message still waiting keeps the inbox open for the next run (`inbox.leftovers`).
        if self.inbox is not None:
            self.inbox.close()
        # Every exit goes through here, so a pass with no later call keeps its record on this `model_call`.
        return self._attach_compaction(Event(
            # Room for the provider's redacted body (1000 characters) and its sentence.
            input_summary=detail[:1200],
            trace_id=ctx.trace_id,
            span_id=new_id(),
            kind="model_call",
            provider=self.provider,
            model=self.ran_model or self.model,
            tier=self.tier,
            ns=task.ns,
            latency_ms=int((time.monotonic() - started) * 1000),
            status=status,
            on_machine=self._on_machine(),
            **({"timings": {stayed.SENT_KEY: False}} if sent is False else {}),
        ))

    def _attach_compaction(self, event: Event) -> Event:
        """File the pending compaction pass on the `model_call` event about to be yielded, then clear it; a no-op otherwise."""
        if event.kind != "model_call" or self._pending_compaction is None:
            return event
        pending, self._pending_compaction = self._pending_compaction, None
        return dataclasses.replace(event, compaction=dataclasses.asdict(pending))

    def _keep_text(self, event: Event, result) -> Event:
        """The call's prompt, request and response ride its event while the owner keeps text (`retention.days`); nothing when off."""
        if not retention.days(self.conn):
            return event
        sent = list(self.messages)
        system = sent[0].get("content") if sent and sent[0].get("role") == "system" else None
        event.call_text = {"system": system, "request": sent[1:] if system is not None else sent,
                           "response": result.text}
        return event

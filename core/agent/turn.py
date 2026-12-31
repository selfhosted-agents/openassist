"""The agent loop: OpenAssist's own, for every provider (see CLAUDE.md).

It calls the model, runs the tools it asks for, feeds results back and iterates, over a `ModelClient` that
always goes through the credentials process. What makes it trustworthy:

* Every tool call is authorised by the gateway before it runs.
* Irreversible tools stop and wait: `need_approval` checkpoints and halts, an approval resumes.
* Every turn is checkpointed, so a crash is resumable and done work is in the ledger.

`AgentLoop` is built from four mixins: `ContextOpsMixin` (what a turn is given and kept small),
`DispatchMixin` (running one reply's tool calls), `ResumeMixin` (cashing an approval first) and
`EventsMixin` (checkpoints, stop check, the `model_call` event). `_gate_the_group` and `_run_together`
stay here because `test_parallel_reads.py` reads `_run_task`'s source.
"""

from __future__ import annotations

import logging
import sqlite3
import time
from dataclasses import replace
from pathlib import Path
from typing import AsyncIterator, Callable

from core.runs import cancel as cancel_mod
from core.runs import kept as kept_words
from core.runs import markup
from core.runs import record as looprecord
from core.runs import refusal as refusal_facts
from core.runs import stopwatch as stopwatch_mod
from core import sandbox
from core.inference import chain as chain_mod
from core.inference import cut as cut_mod
from core.inference import refusal as refusal_mod
from core.agent import citations
from core.agent.prompt import SYSTEM_PROMPT
from core.agent.context_ops import ANSWER_TOKENS, ContextOpsMixin, answer_tokens
from core.agent.dispatch import DispatchMixin
from core.agent.events import EventsMixin
from core.agent.resume import ResumeMixin
from core.agent import parallel as loopreads
from core.agent import repeats as repeats_mod
from core.agent import budget as budget_mod
from core.compaction.domain import numbers as compaction_numbers
from core.compaction.domain import units as compaction_units
from core.compaction.domain.record import CompactionRecord
from core.agent.context import sections as sections_mod
from core.agent.context import sources as sources_mod
from core.security import metered as metered_mod
from core.agent.subagents import tasks as subagents_mod
from core.security.gateway_client import authorize
from core.cost.metering import event_for, tier_for_local_model
from core.inference import model as model_mod
from core.inference.model import ChatResult, ModelUnavailable
from core.inference.window import learn_ceiling, looks_like_context_exceeded, window_for
from core.sessions import images as images_mod
from core.types import Caps, Context, Event, Task, new_id
from core import datadir
from core import runtime

# Not called here: kept as deliberate re-exports because tests patch `core.agent.turn.X.method`.
from core.security import critic as critic_mod                    # noqa: F401
from core.agent import gate as loopgate                            # noqa: F401
from core.agent import toolbox as tools_mod                        # noqa: F401

__all__ = ["AgentLoop", "SYSTEM_PROMPT", "ANSWER_TOKENS", "answer_tokens"]

log = logging.getLogger(__name__)


def _chat_model_name() -> str:
    try:
        return model_mod.chat_model()[1]
    except ModelUnavailable:
        return ""


#: The waits before each new ask after a stall or a brief outage (`AgentLoop._ask_again_in`), spaced out so a brief outage has time to pass.
RECOVERY_WAITS_S = (15.0, 30.0, 60.0)
#: What the thread's waiting line says while one runs.
RECOVERING = "it stopped responding; asking again"
#: And once it is over and the model is asked: a wait that ended is never left on the line (`_waited_out`).
ASKED_AGAIN = "{model} was asked again — waiting for its first word"
#: Statuses a provider sends when it is briefly unable, not when the request is wrong.
_TRANSIENT = frozenset({408, 429, 500, 502, 503, 504, 529})
#: The longest a provider's own Retry-After is waited out inside a turn; a longer one ends the turn on the line that says when to try again.
RETRY_AFTER_MAX_S = 60.0
#: The ladder's sleep, a name so a test can make it instant.
_sleep = time.sleep


class AgentLoop(ContextOpsMixin, DispatchMixin, EventsMixin, ResumeMixin):
    """The loop over one `ModelClient`, implementing `core.agent.contract.LoopAdapter`; `provider` names the answering row."""

    name = "loop"

    # Set by the executor from the request; class defaults so a bare construction gets the safe answer.
    # `unattended` false means a person is asked. `influenced_by` is what the model could see, in the
    # memory provider's own reference spelling.
    unattended: bool = False
    #: A Heavy helper (`core.agent.subagents.heavy`): it never asks, and `group_stage()` (its group against the group's cap) wraps it up
    #: as its own cap does. Both set by the executor.
    heavy: bool = False
    group_stage: Callable[[], str] | None = None
    #: The stop note when the group's cap, not the helper's own, ends it (`heavy.group_note`).
    group_note: Callable[[], str] | None = None
    influenced_by: tuple[str, ...] = ()
    #: The registry names this run is offered (`tasks.offered`); None is the whole registry. A name
    #: outside it is neither offered nor run (`loopgate.decide`).
    offered: frozenset[str] | None = None

    # Seeded by a resume (`replay.prior_usage`), zero for a fresh run: a resumed leg continues the run's
    # tokens and tool calls, and `prior_wall_s` is added wherever a cap reads the run's wall clock.
    prior_tokens: int = 0
    prior_tool_calls: int = 0
    prior_wall_s: float = 0.0
    def __init__(
        self,
        conn: sqlite3.Connection,
        *,
        client=None,
        model: str | None = None,
        checkpointer=None,
    ) -> None:
        self.conn = conn
        # A bare construction gets the chat model's client.
        self.client = client or model_mod.client_for("chat")
        self.provider = str(getattr(self.client, "provider", "") or "")
        # A turn's default model; product callers pass the route's, and the router refuses an empty one.
        self.model = model or _chat_model_name()
        # What answered, as the provider named it (`model` may be an alias); empty until a call answers.
        self.ran_model: str = ""
        # The price tier, computed once from the pricebook.
        self.tier = tier_for_local_model(self.model)
        self.checkpointer = checkpointer
        self.last_output: str = ""
        self.last_status: str = "ok"
        # Set once at the top of `_run_task`, so `run_task`'s `except` writes a crashed leg's row at the same clock.
        self._leg_started: float | None = None
        self.messages: list[dict] = []
        #: Where this run's messages are kept for the next turn (`blocks.Keeper`); None without a thread.
        self.transcript = None
        #: This run's `Stopwatch` while `run_task` is going: a call that must not be cut mid-flight asks it for a shield (`_shield`).
        self.watch = None
        #: Messages the owner sends while this run works (`inbox.Inbox`), read at step boundaries.
        self.inbox = None
        #: The answer the run just gave while a message waits behind it, until the loop reads the message (`_take_steers`).
        self._answer_so_far: str | None = None
        #: The answer given when a steer arrived mid-answer; the next answer continues it (checkpointed as `folded`).
        self._folded: str | None = None
        #: The owner's message this run answers, for the rule that keeps a repeat the owner asked for (`markup.clean(asked=)`).
        self._asked: str = ""
        #: What the budgets that count from the owner's latest words had spent when they last spoke (`_take_steers`).
        self._wall_credit = 0.0
        self._model_credit = 0
        # The conversation before this turn; `messages` is the whole one, set only on a resume.
        self.prior: tuple[dict, ...] = ()
        self.pending_approval: dict | None = None
        # Call signatures the critic challenged this run: one objection each; a repeat goes to the owner's card.
        self._challenged: dict[str, str] = {}
        # The refusals this turn has met, by tool and rule, and the tools it no longer offers (`core.agent.repeats`).
        self._refusals = repeats_mod.Refusals()
        self._ran: list[tuple[str, dict, str]] = []
        self._written: list[markup.Cleaned] = []
        # Set on a resume: the approved call, run before the model is asked anything.
        self.approved_call: dict | None = None
        # Every compaction pass this run made, in order — logged, and asserted in tests.
        self.compactions: list[CompactionRecord] = []
        # The last call's measured prompt, the trigger's basis; dropped when a pass rewrites the messages.
        self._measured: compaction_units.Measured | None = None
        # Two summary passes in a row that left the provider's own count above 85% of the trigger stop automatic passes for the conversation (`_judge_pass`).
        self._ineffective = 0
        self._cut_passes = 0                                # how many of the counted passes were checkpoints thrown away: the window guard says the stop as what it was
        self._compaction_stopped = False
        # The budget's two latches: the 80% notice was said, and the wrap-up call was granted (`core/agent/budget`).
        self._noticed = False
        self._wrap_up = False
        self._wrap_up_made = False
        self._wrap_why = ""                                     # the cap a wrap-up stands for, said if the model asks for tools again
        # The compaction pass not yet filed against a span: `_attach_compaction` files it onto the next
        # `model_call` event. The last one wins per span; all are logged in `self.compactions`.
        self._pending_compaction: CompactionRecord | None = None
        # Set by the resume and dispatch mixins: True when a terminal event went out and `_run_task` must return.
        self._turn_ended: bool = False
        # The call budget across iterations of one leg, seeded like `prior_tokens`; `_dispatch_tool_calls` increments it.
        self._tool_calls_made: int = 0
        # Model calls this leg, against `caps.max_model_calls`. Per leg: a resume starts it at zero.
        self._model_calls_made: int = 0

    def _real_calls(self) -> tuple[list[tuple[str, object]], set[str]]:
        """The calls that ran and their ids, this leg's and the history's numbered ones; a step copying one is not named as not run."""
        calls, ids = numbered_calls(self.messages)
        return [*((name, arguments) for name, arguments, _ in self._ran), *calls], ids

    def _notice(self, *more: markup.Cleaned) -> str:
        """The notice for what this leg's replies (and `more`) wrote out, or "" (`markup.notice`); the history is read only when one wrote something."""
        said = [*self._written, *more]
        if not any(one.steps or one.results or one.turns or one.invented for one in said):
            return ""
        real, ids = self._real_calls()
        return markup.notice(said, real, ids=ids, given=self._sources.given if self._sources is not None else None)

    def _ask_again_for(self, written: markup.Cleaned) -> str:
        """The line asking again for an answer `written` that the notice would open on, or "" (`markup.again`)."""
        real, ids = self._real_calls()
        return markup.again(written, real, ids=ids, given=self._sources.given if self._sources is not None else None)

    def _ask_again_in(self, exc: ModelUnavailable, asked: int, wall_left: float, *, took: float = 0.0) -> float | None:
        """Seconds to wait before asking the model again after `exc`, or None to end the turn.

        A recovery ladder for a briefly gone provider (after Hermes Agent, MIT): a stall or transient outage is
        retried at `RECOVERY_WAITS_S`, each wait announced (`on_wait`); unwatched, a stall is retried once at
        once. Never after the model said words, past the wall clock, or after a stall longer than the idle
        watchdog (that is a model reading a long request; asking again restarts it)."""
        if exc.spoke or getattr(exc, "by_hostd", False) or getattr(exc, "guard_down", False):
            return None
        if chain_mod.classify(exc.status, exc.account)[0] == chain_mod.SIGN_IN_EXPIRED:
            return None                                                  # it answers the same however long the turn waits
        stalled = exc.status == model_mod.SLOW
        if not (stalled or exc.status in _TRANSIENT):
            return None
        if stalled and took >= runtime.stream_idle_s():
            return None
        if getattr(self.client, "on_wait", None) is None:
            return 0.0 if stalled and asked == 0 else None
        # An answered error is retried once: a provider that said 500 or 429 says it all the way up the ladder.
        if asked >= (len(RECOVERY_WAITS_S) if stalled else 1):
            return None
        # `Retry-After` is honoured: waited out only when soon and inside the wall clock, else the turn ends saying when.
        hinted = exc.retry_after_s
        if hinted is not None and hinted > 0:
            return float(hinted) if hinted <= RETRY_AFTER_MAX_S and hinted < wall_left else None
        return RECOVERY_WAITS_S[asked] if RECOVERY_WAITS_S[asked] < wall_left else None

    def _waited_out(self, wait: float, ctx) -> bool:
        """Announce `wait` on the thread and sleep it in slices; False when the owner's Stop cut it short."""
        try:
            self.client.on_wait(self.model, round(wait, 1), int(time.time() * 1000 + wait * 1000), RECOVERING)
        except Exception:                                                 # noqa: BLE001
            pass
        slept = 0.0
        while slept < wait:
            if self._stop_requested(ctx):
                return False
            step = min(wait - slept, 1.0)
            _sleep(step)
            slept += step
        if self._stop_requested(ctx):
            return False
        try:
            self.client.on_wait(self.model, 0.0, int(time.time() * 1000), ASKED_AGAIN.format(model=self.model))
        except Exception:                                                 # noqa: BLE001
            pass
        return True

    def _group_stage(self, ctx) -> str:
        """A Heavy helper's group against its cap; "ok" for every other run."""
        return self.group_stage() if self.heavy and self.group_stage is not None else "ok"

    def _cap_note(self, tokens_seen: int, caps: Caps, ctx) -> str:
        """Which cap a budget stop stands for: the run's own while it is spent, else the Heavy group's."""
        if budget_mod.stage(tokens_seen, caps.max_tokens) != "stop" and self._group_stage(ctx) in ("wrap", "stop") and self.group_note is not None:
            return self.group_note()
        return f"max_tokens={tokens_seen}>{caps.max_tokens}"

    async def run_task(self, task: Task, ctx: Context, caps: Caps) -> AsyncIterator[Event]:
        """The turn, with this run's admitted MCP servers alive around it.

        A thin wrapper so cleanup is structural: the generator is closed however it ends, and the servers
        (one room per plugin per run) die with it. The `except` writes a terminal `model_call` row for a
        failure `_run_task` did not handle, at this leg's clock, so `replay.prior_usage` never loses a
        crashed leg's wall clock; then it re-raises unchanged.
        """
        attached = self._attach_mcp(ctx.trace_id)
        self._note_offered(attached, ctx.trace_id)
        self._defer_big_plugins(attached, ctx.trace_id)
        try:
            # A STOP IS HEARD WHILE A CALL IS IN FLIGHT: the watcher reads the stop request beside the loop and cuts what the run has going.
            with stopwatch_mod.Stopwatch(self.conn, ctx.trace_id, self._cutters(ctx.trace_id, attached),
                                         on_shielded=lambda tool: self._announce_finishing(ctx.trace_id, tool)) as watch:
                self.watch = watch
                async for event in self._run_task(task, ctx, caps, attached):
                    yield event
        except Exception as exc:
            if self._leg_started is not None:
                yield self._terminal(
                    task, ctx, "error", self._leg_started,
                    f"the loop raised {type(exc).__name__} before it could say why",
                    detail=str(exc))
            raise
        finally:
            attached.close()

    @staticmethod
    def _cutters(trace_id: str, attached) -> list:
        """What a Stop cuts, each idempotent, returning counts: this run's command process groups, the plugins'
        rooms, and the model call it waits on."""
        def commands() -> int:
            try:
                return sandbox.current(allow_host=True).cancel(trace_id)
            except sandbox.SandboxConfigError:
                return 0

        def rooms() -> int:
            return attached.stop()

        def model() -> int:
            return cut_mod.cut(trace_id)

        return [commands, rooms, model]

    def _attach_mcp(self, trace_id: str | None = None):
        """One line, for `_skills_block`'s reason. The plugins of the store this run is offered (a reader's one plugin)."""
        return sources_mod.attach_mcp(self.conn, trace_id)

    async def _run_task(self, task: Task, ctx: Context, caps: Caps,
                        attached) -> AsyncIterator[Event]:
        started = time.monotonic()
        # Published so `run_task`'s `except` uses this clock for a crashed leg's row.
        self._leg_started = started
        workdir = Path(ctx.cwd) if ctx.cwd else datadir.data_root() / "scratch" / ctx.trace_id

        def wall_used() -> float:
            """Cumulative active wall clock against `caps.max_wall_clock_s`: prior legs plus this one.

            `_terminal`'s `latency_ms` stays this leg's alone, since `prior_usage` sums those rows."""
            return self.prior_wall_s + (time.monotonic() - started) - self._wall_credit

        self._trace_id = ctx.trace_id
        self._asked = task.prompt
        fresh = not self.messages
        self.messages = self.messages or self._initial_messages(task, ctx)
        if fresh and self.transcript is not None:
            for message in self.messages[1 + len(self.prior):]:
                self.transcript.add(message)                 # the question as it was sent, and what the system answered beside it, so a replay starts with the same bytes
        # Seeded, not zero: a resumed leg continues the run's usage.
        self._tool_calls_made = self.prior_tool_calls
        # A RESUMED LEG CONTINUES THE NUMBERS: its earlier legs' results are already in `messages`.
        self._sources = citations.Book(
            citations.given_before(self.conn, ctx.trace_id) if self.conn is not None else 0)
        self._model_calls_made = 0
        self._seed_compaction_stop(ctx.trace_id)
        self._seed_hold(ctx.trace_id)
        self._seed_measured(ctx.trace_id)
        tokens_seen = self.prior_tokens
        status = "ok"
        # `answer_needs_a_token` is what the next call carries; `spent_the_retry` latches it once per run.
        answer_needs_a_token = False
        spent_the_retry = False
        # ONCE PER LEG: a reply that wrote its steps out as text instead of calling them is dropped and the model asked again (`markup.ask_again`).
        asked_for_steps = False
        # Once per run: a conversation still too big after a refusal-driven pass is a different problem.
        compacted_on_refusal = False
        # HOW MANY TIMES THIS RUN HAS ASKED AGAIN after a provider stalled or was briefly down (`_ask_again_in`).
        asked_again = 0
        # What this turn ran, `(tool, arguments, output)`, for its closing line if the model cannot answer.
        self._ran = []
        # WHAT EACH REPLY OF THIS LEG WROTE OUT INSTEAD OF CALLING (`core/runs/markup.py`), until an answer carries its notice.
        self._written = []

        # A resume's approved call runs before the model is asked anything (`_execute_approved_call`).
        async for event in self._execute_approved_call(task, ctx, caps, started, workdir,
                                                        authorize, attached):
            yield event
        if self._turn_ended:
            return

        while True:
            elapsed = wall_used()
            if elapsed > caps.max_wall_clock_s:
                status = "budget_exceeded"
                # `which=seen>limit` is what `explain_note` parses, so a capped run names cap, numbers and remedy.
                yield self._terminal(task, ctx, status, started,
                                     f"max_wall_clock_s={elapsed:.0f}>{caps.max_wall_clock_s:.0f}")
                return

            # A cancellation is an external limit, checked with the caps at the top of the turn. In-flight work is
            # cut by the `Stopwatch` and the stream's own check; an approved irreversible call is let finish.
            if self._stop_requested(ctx):
                yield self._terminal(task, ctx, cancel_mod.STATUS, started,
                                     "stopped by you")
                return

            # Steers are read here, before each tool call, and after a final answer; never mid-call.
            self._take_steers(ctx, wall_used())
            # AND WHAT ITS BACKGROUND TASKS BROUGHT BACK since it was last told.
            self._take_reports(ctx)

            # THE BUDGET SPEAKS BEFORE IT STOPS (`core/agent/budget`): once at 80%, as the system's own line. A run past 120% after its wrap-up call is over.
            self._budget_says(tokens_seen, caps, ctx)
            if self._wrap_up_made and "stop" in (budget_mod.stage(tokens_seen, caps.max_tokens), self._group_stage(ctx)):
                status = "budget_exceeded"
                yield self._terminal(task, ctx, status, started, self._cap_note(tokens_seen, caps, ctx))
                return

            # One trigger: the next request's measured size against the window (75% of what the answer leaves).
            base_tools = [*self._registry(), *self._plugin_specs(attached)]
            tokens_seen += self._compacted(task, ctx, caps, tools=base_tools, think=False if answer_needs_a_token else None)
            # A STOP PRESSED WHILE THE SUMMARY WAS BEING WRITTEN ends the run here, not after one more model call.
            if self._stop_requested(ctx):
                yield self._terminal(task, ctx, cancel_mod.STATUS, started, "stopped by you")
                return
            tools = self._offered(base_tools)

            # Still too big after compaction: one message bigger than the window. Say so, do not send it.
            does_not_fit = self._cannot_fit(tools)
            if does_not_fit:
                # `_terminal` sets `last_status`.
                self.last_output = does_not_fit
                self._record_refusal(ctx.trace_id)
                yield self._terminal(task, ctx, "refused", started, does_not_fit, sent=False)       # said before anything was sent
                return
            # A MODEL THE DAEMON HAD NOT LOADED has a context nobody can read yet: its first answer is checked against it below.
            unconfirmed = self._daemon_unconfirmed()

            self._note_request(ctx.trace_id, tools, False if answer_needs_a_token else None)
            # Every pass is a step, the two retries that `continue` included.
            self._model_calls_made += 1
            made = self._model_calls_made - self._model_credit
            if made > caps.max_model_calls:
                yield self._terminal(task, ctx, "budget_exceeded", started, f"max_model_calls={made}>{caps.max_model_calls}")
                return
            # THE LAST CALL THE CAP ALLOWS IS FOR THE ANSWER (`budget.calls_wrap`), as the budget's is: a capped run ends on what it found, not on the cap's sentence.
            if made == caps.max_model_calls > 1 and not self._wrap_up:
                self._wrap_up, self._wrap_why = True, f"max_model_calls={made + 1}>{caps.max_model_calls}"
                self.messages.extend(budget_mod.exchange(f"calls-{ctx.trace_id}", budget_mod.calls_wrap(caps.max_model_calls)))

            # Minted before the call, so hostd's `X-OA-Span` and the call's event name one span.
            model_span = new_id()
            asked_at = time.monotonic()
            chat = self._conversation_of(ctx.trace_id) if self.conn is not None else ""
            try:
                # Labelled so tokens stream live (`metered.ANSWER`); `client.chat` returns the same `ChatResult`.
                with metered_mod.streaming(metered_mod.ANSWER, stopped=lambda: self._stop_requested(ctx),
                                           cache_key=chat,
                                           span=model_span, shown=lambda: markup.Screen(self._folded or "", asked=self._asked)):
                    result = self.client.chat(
                        # THE IMAGES' BYTES GO IN HERE, in a copy: `self.messages` is checkpointed and kept, and holds their ids only.
                        images_mod.inlined(self.conn, self.messages, chat),
                        model=self.model,
                        max_tokens=answer_tokens(),
                        timeout_s=max(caps.max_wall_clock_s - elapsed, 5.0),
                        # How long the model may say nothing before the chain moves on.
                        first_token_s=runtime.first_token_s(),
                        # Our tools plus this run's MCP servers as `mcp__<plugin>__<tool>`, the name the sentinel
                        # and permissions read. `recall_output` rides every call.
                        tools=tools,
                        # `None` keeps the model's default; only the retry below sets `False`.
                        think=False if answer_needs_a_token else None,
                    )
            except ModelUnavailable as exc:
                # EVERY MEMBER THE CHAIN PASSED OVER IS A ROW ON THE RUN, whatever came next.
                for skipped in chain_mod.skip_events(self.client, trace_id=ctx.trace_id,
                                                     ns=task.ns):
                    yield skipped
                # A stop, not a failure: it ends here, before a reactive compaction could spend a call.
                if isinstance(exc, chain_mod.Stopped) or self._stop_requested(ctx):
                    yield self._terminal(task, ctx, cancel_mod.STATUS, started,
                                         "stopped by you")
                    return
                # The reactive trigger: the provider says it does not fit, which overrides our estimate, so
                # compact and ask again. Once: a second failure is a different problem.
                if looks_like_context_exceeded(exc) and not compacted_on_refusal:
                    compacted_on_refusal = True
                    # The refusal measures the window, so the next run's trigger has a number.
                    learn_ceiling(self.model, provider=getattr(self.client, "provider", None),
                                  refused=compaction_units.prompt_size(
                                      self.messages, held=self._schema_tokens(tools),
                                      measured=self._measured)[0] + answer_tokens())
                    tokens_seen += self._compacted(task, ctx, caps, tools=base_tools, caller="overflow")
                    continue
                # A stall (nothing sent) is asked once more; a chain's only member is never cooled for it.
                wait = self._ask_again_in(exc, asked_again, self._wall_left(caps), took=time.monotonic() - asked_at)
                if wait is not None:
                    asked_again += 1
                    if wait and not self._waited_out(wait, ctx):
                        yield self._terminal(task, ctx, cancel_mod.STATUS, started, "stopped by you")
                        return
                    continue
                # The run gets one human line (`exc.human`); the provider's body rides the terminal event.
                self.last_status = "error"
                human = getattr(exc, "human", "") or str(exc)
                if exc.status == model_mod.SLOW and not exc.spoke:
                    # THE PLAIN LINE FIRST: what the owner reads above Retry. The provider's account and what the tools returned stay behind Why.
                    human = looprecord.STALLED.format(said=human)
                human = looprecord.exhausted_ending(self._ran, human, detail=model_mod.account_without_body(str(exc)))
                # Words the owner already read are kept after the reason (`kept.kept_ending`).
                if exc.spoke:
                    # THE WORDS ARE CLEANED AS AN ANSWER IS, under the notice for what they wrote out (`core/runs/markup.py`).
                    partial = markup.clean(exc.partial or "", given=self._sources.given if self._sources is not None else None,
                                           asked=self._asked)
                    human = kept_words.kept_ending(human, markup.noticed(partial.text, self._notice(partial)))
                self.last_output = self.last_output or human
                # THE PROXY'S REFUSAL, AS FACTS FOR THE OWNER'S SCREEN (`core/runs/refusal`): a checkpoint no replay reads, so the model's line above stays "could not be reached".
                if (where := getattr(exc, "unreached", None)) is not None:
                    self._checkpoint(ctx.trace_id, refusal_facts.KIND, {"reason": refusal_facts.PROXY_REFUSED, **where})
                elif exc.status in (401, 403) and not exc.by_hostd and not refusal_mod.about_the_host(exc.status, exc.account):
                    self._checkpoint(ctx.trace_id, refusal_facts.KIND, {"reason": refusal_facts.KEY_REFUSED})
                # WHETHER THE PROMPT LEFT is the chain's word (a try waited out counts); a client with none says it by the call's own `before_send`.
                left = getattr(self.client, "prompt_left", None)
                yield self._terminal(task, ctx, "error", started, str(exc),
                                     detail=str(exc), sent=left() if callable(left) else not exc.before_send)
                return

            # Consumed. The flag governs exactly the call above and nothing after it.
            answer_needs_a_token = False
            for skipped in chain_mod.skip_events(self.client, trace_id=ctx.trace_id,
                                                 ns=task.ns):
                yield skipped
            # Who answered names every row after this one (`core/inference/chain.py`).
            answering = getattr(self.client, "answering", None)
            if answering is not None:
                self.provider, self.model = answering.slug, answering.model
            self.ran_model = result.model or self.ran_model

            # Calls are judged as they will run: declared arguments only, text-typed values typed.
            if (declared := tools_mod.typed_calls(tools_mod.declared_calls(result.tool_calls))) != result.tool_calls:
                result = replace(result, tool_calls=declared)
            # A NUMBER THE MODEL WROTE AS TEXT IS THE NUMBER THE PLUGIN'S SCHEMA ASKS FOR, before anything judges the call: the server would refuse the text, and the model write it again.
            if (typed := attached.coerced(result.tool_calls)) != result.tool_calls:
                result = replace(result, tool_calls=typed)
            turn_span = model_span
            # The call's weight: output + fresh input + a tenth of the cached read (`units_of`).
            call = event_for(result, trace_id=ctx.trace_id, ns=task.ns, span_id=turn_span,
                             prefix=self._measured.unchanged if self._measured is not None else 0)
            tokens_seen += call.units or 0
            # Measured against what was sent (`units.plausible`); a call reporting no usage keeps the last count.
            schemas = self._schema_tokens(tools)                                   # ONE FIGURE for what this call offered: the count below and the breakdown filed on the row
            counted = compaction_units.measure(result.tokens_in, self.messages, held=schemas)
            # THE FIRST CALL AFTER A SUMMARY PASS SAYS WHETHER IT WORKED, in the provider's own count read the same way.
            self._judge_pass(counted.prompt if counted is not None else 0)
            if counted is not None:
                self._measured = counted
            # The pass that made room for this call rides on it (`_attach_compaction`).
            known = self._trigger_window()
            call.timings = {**call.timings, "context_tokens": sections_mod.tokens_by_section(
                self.messages, ctx, schemas),                                     # the prompt's sections, tool list included, on its own row
                            "context_window": compaction_numbers.sizes(known, reserve=0).window,   # what the receipt's "context" is a share of
                            # The receipt's context is the size the trigger reads, not the provider's count.
                            "context_size": compaction_units.prompt_size(self.messages, held=schemas, measured=self._measured)[0],
                            **({} if known and known > 0 else {"context_assumed": True})}          # no window known: the figure is the fallback, and the receipt says so
            yield self._attach_compaction(self._keep_text(call, result))
            # If the daemon holds less than that request, the answer came from a cut one: refuse it.
            if unconfirmed and (cut := self._cut_by_the_daemon(tools)):
                self.last_output = cut
                self._record_refusal(ctx.trace_id)
                yield self._terminal(task, ctx, "refused", started, cut)
                return

            # Reasoning is split out of the answer (Ollama's `thinking` channel, or `<think>` tags), emitted
            # as the Claude path does, and kept out of history so a small model does not reread it.
            thought, cleaned = split_thinking(result.text)
            if result.thinking.strip():
                thought = f"{result.thinking.strip()}\n\n{thought}" if thought \
                    else result.thinking.strip()
            if thought:
                yield Event(
                    trace_id=ctx.trace_id, span_id=new_id(), parent_id=turn_span,
                    kind="thinking", provider=self.provider, model=self.model,
                    tier=self.tier, ns=task.ns, allowed=None, latency_ms=None,
                    status="ok", text=thought,
                )
                result = ChatResult(
                    text=cleaned, model=result.model, provider=result.provider,
                    tokens_in=result.tokens_in, tokens_out=result.tokens_out,
                    latency_ms=result.latency_ms, status=result.status,
                    tool_calls=result.tool_calls, reasoning=result.reasoning,
                )
            # Stray reasoning, transcript tags and steps written as text go (`core/runs/markup.py`); the
            # answer opens with a notice of steps that did not run.
            written = markup.clean(result.text, given=self._sources.given if self._sources is not None else None, asked=self._asked)
            self._written.append(written)
            # AN ANSWER AN ENDPOINT WROTE TWICE is kept once; the other writes are notes in the trace, never dropped (`markup._once`, `markup._again`).
            if written.restated:
                yield Event(trace_id=ctx.trace_id, span_id=new_id(), parent_id=turn_span, kind="thinking", provider=self.provider, model=self.model,
                            tier=self.tier, ns=task.ns, allowed=None, latency_ms=None, status="ok", text=written.restated)
            only_tags = bool(result.text.strip()) and not written.text.strip()
            if written.text != result.text:
                result = replace(result, text=written.text)

            # THE WRAP-UP CALL IS ALWAYS ALLOWED, whatever the call before it cost; it is made once. If it asks for tools again, or anything follows it past 120%, that is the hard stop.
            self._wrap_up_made = self._wrap_up_made or self._wrap_up
            if self._wrap_up and result.tool_calls:
                status = "budget_exceeded"
                yield self._terminal(task, ctx, status, started, self._wrap_why or self._cap_note(tokens_seen, caps, ctx))
                return

            # Thought but never answered: ask again with thinking off (the budget covers thinking and answer
            # together, and `think` is the one lever reserving room for the answer). Before the append, so the
            # empty turn never enters history; `continue`, so the retry passes every check a call does.
            # An answer the notice would open on (steps written out, or a source no result carries) is asked again
            # once a leg, told why, with any held-back tool it named loaded. A second one
            # keeps the notice, and the console folds it (`docs/specs/browser.md`).
            if (not result.tool_calls and (written.steps or written.results or written.invented) and not asked_for_steps
                    and not self._wrap_up and not self._steps_wrapped and (again := self._ask_again_for(written))):
                asked_for_steps = True
                self._written.pop()
                for name in {name for name, _ in written.steps if name}:
                    attached.heal(name)
                self.messages.extend(budget_mod.exchange(f"written-{ctx.trace_id}-{len(self.messages)}", again))
                self._checkpoint(ctx.trace_id, "messages", self.messages)
                continue

            if not result.tool_calls and not result.text.strip() and not spent_the_retry:
                spent_the_retry = True
                answer_needs_a_token = True
                # An empty reply that spent tokens with tools held back is usually a call to an unshown tool:
                # the retry offers the best five a search over the owner's message finds.
                if result.tokens_out:
                    attached.find({"queries": [task.prompt]})
                continue

            # The answer opens once with the steps written out this leg that never ran; a reply with no
            # words left ends `thinking_only`, never `ok`.
            if not result.tool_calls and result.text.strip() and (said := self._notice()):
                result, self._written = replace(result, text=markup.noticed(result.text, said)), []
            self._append(_assistant_message(result))
            self._checkpoint(ctx.trace_id, "messages", self.messages)

            # AT 100% NO NEW TOOL CALL RUNS: each is answered "Not run: budget spent" and the model gets one call to say what is done and what is left. A final answer is let through.
            if result.tool_calls and (tokens_seen >= caps.max_tokens or self._group_stage(ctx) in ("wrap", "stop")) and not self._wrap_up:
                self._wrap_up = True
                self._close_open_calls("budget_spent")
                self.messages.extend(budget_mod.exchange(f"budget-{ctx.trace_id}", budget_mod.wrap_up()))
                self._checkpoint(ctx.trace_id, "messages", self.messages)
                continue

            if not result.tool_calls:
                # An answer the owner's message came in behind continues in this one: one answer, not two.
                self.last_output = (f"{self._folded}\n\n{result.text}" if result.text.strip() else self._folded) if self._folded else result.text
                # Asked to stop while the last call ran: the answer is kept, but the run is stopped, not completed.
                if self._stop_requested(ctx):
                    yield self._terminal(task, ctx, cancel_mod.STATUS, started,
                                         "stopped by you")
                    return
                # Still nothing and the retry is spent: `thinking_only`, which every `startswith("ok")` reader
                # counts as failed; the note becomes the answer text.
                if not result.text.strip() and not self._folded:
                    # Cleared: a whitespace answer is truthy and would keep `_terminal`'s note out.
                    self.last_output = ""
                    yield self._terminal(
                        task, ctx, "thinking_only", started,
                        markup.ONLY_TAGS if only_tags else
                        "The model spent the whole turn thinking and never wrote an answer, "
                        "even when it was asked again without thinking. Try again, or pick another model.")
                    return
                # A TASK THAT ENDED WHILE THE ANSWER WAS BEING WRITTEN keeps the run going too: the answer must not call it still running.
                if self._take_reports(ctx, answered=True):
                    continue
                # A message arriving mid-answer keeps the run going; the next answer continues this one.
                if self.inbox is not None and not self.inbox.close():
                    self._answer_so_far = self.last_output
                    continue
                self.last_status = "ok"
                return

            # Read-only calls of one turn run together, but only once every call is plainly allowed: the gate
            # decides before anything runs. On a pause or denial the loop below carries on with the decisions
            # taken, so `authorize` runs once per call.
            decided: dict[str, object] = {}
            # A TOOL THE REPEAT CAP WITHDREW is in no group: the loop below refuses it without asking the gate (`repeats`), so no read runs for it here.
            together = [call for call in result.tool_calls if not self._refusals.withdrawn(call.name)]
            ready = self._gate_the_group(together, task, ctx, workdir, into=decided)
            done = (self._run_together(ready, task, ctx, workdir, caps, decided)
                    if ready else {})
            # A turn of web reads runs side by side, each decided as performed; emitted in the model's order.
            if not ready:
                loopreads.fetch_together(
                    together, task, ctx, workdir, conn=self.conn, into=decided, done=done,
                    wall=self._wall_left(caps), conversation=self._conversation_of(ctx.trace_id),
                    offered=self.offered, unattended=self.unattended, influenced_by=self.influenced_by)

            async for event in self._dispatch_tool_calls(
                    result.tool_calls, task, ctx, workdir, caps, started, turn_span,
                    attached, wall_used, authorize, decided, done):
                yield event
            if self._turn_ended:
                return

            self._checkpoint(ctx.trace_id, "messages", self.messages)

    # ------------------------------------------------------------------ helpers

    def _gate_the_group(self, calls, task, ctx, workdir, *, into: dict):
        """`loopreads.gate_the_group` with this run's gate; a method because tests patch `authorize` on this module."""
        return loopreads.gate_the_group(
            calls, task, ctx, workdir, into=into,
            authorize=authorize, unattended=self.unattended,
            influenced_by=self.influenced_by,
            offered=self.offered, lineage=subagents_mod.lineage_of(self.conn, ctx.trace_id))

    def _run_together(self, calls, task, ctx, workdir, caps,
                      decided: dict | None = None) -> dict:
        return loopreads.run_together(
            calls, task, ctx, workdir,
            wall=self._wall_left(caps),
            client=self.client, model=self.model,
            conversation=self._conversation_of(ctx.trace_id), decided=decided)

    def _model_window(self) -> int | None:
        """What the model can hold; the run's spend cap has no say in it.

        Kept here because tests patch `core.agent.turn.window_for`.
        """
        return window_for(self.model, provider=getattr(self.client, "provider", None))


# The message builders live in `core/agent/messages.py`, re-exported here.
from core.agent.messages import (                                  # noqa: E402,F401
    _assistant_message,
    _tool_message,
    numbered_calls,
    split_thinking,
)

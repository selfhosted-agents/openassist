"""What a turn is given, and how it is kept small: the window, compaction and the system prompt's skills block (`ContextOpsMixin`)."""

from __future__ import annotations

import json
import logging
import time

from core.agent import budget as budget_mod
from core.agent import messages as messages_mod
from core.agent import prompt as loopprompt
from core.agent import specs as toolspecs
from core.agent import toolbox as tools_mod
from core.compaction.adapters import loop as compaction_loop
from core.compaction.adapters.summariser import ModelSummariser
from core.compaction.app import engine as compaction_engine
from core.compaction.domain import numbers as compaction_numbers
from core.compaction.domain import units as compaction_units
from core.inference import daemon as daemon_mod
from core.inference import window as window_mod
from core.inference.window import OVER_THE_WINDOW, trigger_window_for
from core.agent.loop import contextpin, toolflag
from core.settings.budget import budget_remaining
from core.rooms.domain.ticket import plugin_of
from core.runs import offered as offered_mod
from core.runs import record as looprecord
from core.runs import refusal as refusal_mod
from core.security import provenance, rails
from core.types import plugin_title as title_of
from core import runtime
from core.tools import discovery
from core.tools import mcp as mcp_tools
from core.util.fingerprint import sha256_hex

log = logging.getLogger(__name__)

#: The shipped default for `agent.max_answer_tokens`, reserved per turn for the reply. It comes out of the
#: window (Ollama's `num_predict` is spent inside `num_ctx`), so the room a conversation has is the window
#: less this and the tool schemas. The live value is `answer_tokens()`.
ANSWER_TOKENS = 2048


def answer_tokens() -> int:
    """The reply's token reservation: `agent.max_answer_tokens`, else `ANSWER_TOKENS`.

    It covers thinking too where the provider budgets them together, so the owner can raise it without a
    code change. An invalid value raises `PolicyKeyError`."""
    value = rails.agent_optional_positive_int("max_answer_tokens")
    return ANSWER_TOKENS if value is None else value


class ContextOpsMixin:
    """`AgentLoop`'s side of fitting a conversation into a model's window."""

    #: The facts of the refusal `_cannot_fit` just composed, when they are ones a page can act on (`core/runs/refusal`).
    _refusal: dict | None = None
    #: The digest of the `request` checkpoint last filed by this loop (`_note_request`).
    _request_digest = ""
    #: The prompt size an automatic pass waits for after one that did nothing (`engine.Result.hold`): a summary that came back no smaller would otherwise be asked for again before every model call.
    _hold = 0

    def _skills_block(self, ns: str) -> str:
        """Kept as a method because `test_persona` reaches for it on a bare adapter."""
        return loopprompt.skills_block(getattr(self, "conn", None), ns)

    def _initial_messages(self, task, ctx) -> list[dict]:
        # Through `self._skills_block`, so an override on the adapter reaches the prompt.
        return loopprompt.initial_messages(task, ctx, skills=self._skills_block(task.ns),
                                           prior=self.prior)

    def _note_request(self, trace_id: str, tools: list[dict], think: bool | None) -> None:
        """File this call's prefix (system message, tools, `think`) as a `request` checkpoint when it changes, so a
        console `/compact` can repeat it and hit the provider's cache."""
        system = self.messages[0].get("content") if self.messages and self.messages[0].get("role") == "system" else None
        payload = {"system": system, "tools": tools, "think": think}
        digest = sha256_hex(json.dumps(payload, sort_keys=True, default=str))
        if digest != self._request_digest:
            self._request_digest = digest
            self._checkpoint(trace_id, "request", payload)

    def _trigger_window(self) -> int | None:
        """The window compaction's trigger reads: the published one, lowered to the smallest size the provider refused."""
        provider = getattr(self.client, "provider", None)
        return trigger_window_for(self.model, provider=provider, listed=self._model_window())

    @staticmethod
    def _schema_tokens(tools: list[dict]) -> int:
        """What the tool schemas cost inside the request, at the estimator's rate."""
        return compaction_units.schema_tokens(tools)

    def _defer_big_plugins(self, attached, trace_id: str = "") -> None:
        """Hold the plugins' tools back when too many for this window (`discovery.deferred`).

        Tools the conversation already loaded or called stay offered (`discovery.pinned`); a run holding another space's plugins offers
        `tool_search` for them anyway."""
        window, specs = self._model_window(), attached.specs
        hold = discovery.deferred(len(specs), discovery.schema_tokens(specs), window)
        away = getattr(attached, "away_plugins", ())             # a stand-in for the attach knows no spaces
        if hold or away:
            trail = looprecord.plugin_tools_listed(self.conn, trace_id, discovery.SEARCH, discovery.loaded_in) if self.conn is not None else []
            if hold:
                attached.defer(trail, window)
            else:                                                 # only another space's plugins: a stand-in's `defer` takes no `hold`, and is never here
                attached.defer(trail, window, hold=False)

    def _plugin_specs(self, attached) -> list[dict]:
        """The plugin tool specs this run sends the model: the attach's, and none on a `tools=memory` turn. The one place that is decided, so what a leg stores as offered (`_note_offered`) is what it sends."""
        return [] if toolflag.memory_only(self.offered) else attached.specs

    def _note_offered(self, attached, trace_id: str) -> None:
        """Store the plugin tools this leg is offered (`core.runs.offered`) for `GET /tools?trace=`; every tool, not the pins."""
        if self.conn is not None:
            offered_mod.record(self.conn, trace_id, mcp_tools.plugin_tool_names(self._plugin_specs(attached)))

    def _registry(self) -> list[dict]:
        """The registry's schemas this run is offered, in the registry's order."""
        return tools_mod.offered_specs(self.offered)

    def _offered(self, tools: list[dict]) -> list[dict]:
        """The tools this call offers: the registry's, `recall_output`, then the plugins', on every call.

        The same bytes all run long, so the provider's prefix cache hits. Plugins come last because a deferred
        run appends loaded tools there, keeping every earlier byte. A tool this turn was refused `repeats.CAP` times for the same reason is the one change: it is gone from here on."""
        plugins = [spec for spec in tools if spec.get("source") == mcp_tools.SPEC_SOURCE]
        away = self._refusals.names()
        return [spec for spec in [*(spec for spec in tools if spec.get("source") != mcp_tools.SPEC_SOURCE), toolspecs.RECALL_SPEC, *plugins]
                if spec.get("function", {}).get("name") not in away]

    def _cannot_fit(self, tools: list[dict]) -> str:
        """The sentence for a turn that will not fit in one request, or "" when it will.

        Checked after compaction and before the call: one enormous message is what compaction cannot help, and
        sent anyway it is silently truncated or refused in unactionable words. Measured against the room (the
        window less tool schemas and `answer_tokens()`), not the whole window, or a band of prompts passes
        and is truncated.
        """
        self._refusal = None
        window = self._model_window()
        if window is None:
            return ""
        held = answer_tokens() + self._schema_tokens(tools)
        room = window - held
        tokens = compaction_units.estimate_tokens(self.messages)
        if tokens <= room:
            return ""
        if room <= 0:
            # The tools are the problem, not the message: a plugin's schemas can exceed the window alone.
            return self._tools_fill_the_window(window, tools)
        # Which of the two is too big: a grown conversation is not a paste.
        last = compaction_units.estimate_tokens(self.messages[-1:])
        subject = "That message" if last > room else "This conversation"
        return (OVER_THE_WINDOW.format(subject=subject, tokens=tokens, model=self.model, window=window, room=max(room, 0), held=held)
                + self._daemon_is_short() + (window_mod.compaction_stopped(self._cut_passes, compaction_numbers.INEFFECTIVE_PASSES) if self._compaction_stopped else ""))

    def _tools_fill_the_window(self, window: int, tools: list[dict]) -> str:
        """The refusal for a turn whose tool schemas and answer reserve fill the window, naming the biggest plugin.

        Our template: the plugin comes from its wire name and schema cost, never a model's words; the facts a
        page links to ride a `refusal` checkpoint."""
        remedy = {"policy": window_mod.RAISE_THE_LOCAL_WINDOW, "daemon": window_mod.RAISE_THE_DAEMON, "owner": window_mod.RAISE_THE_OWNER_WINDOW}.get(
            window_mod.source(self.model, provider=getattr(self.client, "provider", None)), window_mod.PICK_A_BIGGER_WINDOW)
        offered = self._schema_tokens(tools)
        account = window_mod.TOOLS_FILL_THE_WINDOW.format(
            model=self.model, window=window, tools=offered, answer=answer_tokens(),
            remedy=remedy.format(window=window, policy=window_mod.local_window(getattr(self.client, "provider", None) or "")))
        biggest = self._heaviest_plugin(tools)
        self._refusal = {"reason": refusal_mod.TOOLS_FILL_WINDOW, "plugin": biggest, "model": self.model,
                         "window": window, "tools": offered}
        if biggest is None:
            lead = window_mod.TOOLS_FILL_LEAD.format(whose="The tools offered this turn")
            share = window_mod.TOOLS_SHARE.format(model=self.model, window=window, tools=offered) + "."
        else:
            title = title_of(biggest)
            lead = window_mod.TOOLS_FILL_LEAD.format(whose=f"{title}'s tools")
            share = window_mod.TOOLS_SHARE.format(model=self.model, window=window, tools=offered) \
                + window_mod.TOOLS_BIGGEST.format(title=title)
        return f"{lead}\n\n{share}\n\n{account}"

    def _heaviest_plugin(self, tools: list[dict]) -> str | None:
        """The plugin whose tool schemas cost the most of this request (`_schema_tokens`), or None."""
        weight: dict[str, int] = {}
        for spec in tools:
            function = spec.get("function") if isinstance(spec.get("function"), dict) else spec
            plugin = plugin_of(str(function.get("name") or ""))
            if plugin:
                weight[plugin] = weight.get(plugin, 0) + self._schema_tokens([spec])
        return max(weight, key=lambda name: (weight[name], name)) if weight else None

    def _record_refusal(self, trace_id: str) -> None:
        """Write the facts of the refusal `_cannot_fit` just composed, if it left any, beside the terminal row that ends the turn."""
        if self._refusal:
            self._checkpoint(trace_id, refusal_mod.KIND, self._refusal)
        self._refusal = None

    def _daemon_is_short(self) -> str:
        """` Ollama has the model loaded with less than the setting says`, or "" when the window is not the daemon's."""
        return window_mod.daemon_is_short(self.model, getattr(self.client, "provider", None))

    def _daemon_unconfirmed(self) -> bool:
        """Was the model not loaded when the guard looked, so its context was a guess? `_cut_by_the_daemon` asks again after it answered."""
        return daemon_mod.unconfirmed(getattr(self.client, "provider", None), self.model)

    def _cut_by_the_daemon(self, tools: list[dict]) -> str:
        """After an unloaded model's first answer: the guard rerun on Ollama's stated context; a refusal discards the answer."""
        daemon_mod.forget(getattr(self.client, "provider", None))
        return self._cannot_fit(tools)

    def _compacted(self, task, ctx, caps, *, tools: list[dict], caller: str = "auto", think: bool | None = None) -> int:
        """Run one compaction pass over this run's transcript; returns the summary call's units for the run's spend.

        One place for the proactive caller and the reactive one (`caller="overflow"`, runs whatever the size).
        The summary request carries the same tools and `think`, so a cloud provider reads its cache.
        """
        offered = self._offered(tools)
        policy = compaction_loop.policy()
        client, model = compaction_loop.chosen(self.client, self.model, budget=budget_remaining(self.conn) if self.conn is not None else None)
        chosen = model != self.model
        asked: list[bool] = []                                    # a checkpoint was asked for: only then is the screen told, and told again when it is over

        def checkpoint_begins() -> None:
            if not asked:
                self._announce_compacting(ctx.trace_id, False, on_machine=summariser.on_machine, budget_s=round(policy.seconds))
            asked.append(True)

        # THE OWNER WAITS ON THIS PASS, so the summary has a hard budget (`max_compaction_summary_seconds`): past it the call is cut and the checkpoint is written without the model.
        summariser = ModelSummariser(
            client, model, ns=task.ns, trace_id=ctx.trace_id, tools=offered, think=think, timeout_s=policy.seconds, wall_s=self._wall_left(caps),
            thinking=answer_tokens(), window=window_mod.window_for(model, provider=getattr(client, "provider", None)) if chosen else None,
            first_token_s=runtime.first_token_s(), cache_key=self._conversation_of(ctx.trace_id) if self.conn is not None else "",
            prefix=self._measured.unchanged if self._measured is not None else 0, conn=self.conn,
            on_start=checkpoint_begins, budget_s=policy.seconds)
        try:
            result = compaction_engine.run(
                compaction_engine.Request(messages=self.messages, window=self._trigger_window(), reserve=answer_tokens(), held=self._schema_tokens(offered), measured=self._measured,
                                          caller=caller, stopped=self._compaction_stopped, hold=self._hold, percent=policy.percent, max_prompt=policy.max_prompt, cap_percent=policy.cap_percent, redact=compaction_loop.redact),
                summariser, prefix=compaction_loop.Reread(lambda system: self._reread_system(task, ctx, system)))
        finally:
            if asked:
                self._announce_compacting(ctx.trace_id, True, trimmed=summariser.late)
        record, messages = result.record, result.messages
        spent = int(result.spent.get("units") or 0)             # THE SUMMARY CALL IS THE RUN'S SPEND WHATEVER CAME OF IT, a pass that came back no smaller included
        if record is None:
            if result.hold:
                # THE WAIT IS THE CONVERSATION'S, NOT THE RUN'S: filed, so the next turn (a new loop with nothing in memory) does not begin with a summary call the same folded middle cannot repay.
                self._hold = result.hold
                compaction_loop.keep_hold(self.conn, ctx.trace_id, hold=result.hold, caller=caller, cut=result.cut)
            if result.cut:
                self._count_pass(ineffective=True, cut=True)        # a checkpoint thrown away with no rung 1 to stand in is a pass that did not help
            return spent
        self._hold = record.hold                                # a pass that changed the conversation ends the wait, a clear that stood in for a cut checkpoint keeps it
        if record.cut:
            self._count_pass(ineffective=True, cut=True)        # and it was a pass that did not help: a model that always loops pays one summary call per payoff of growth, not forever
        # THE MEASUREMENT DESCRIBED THE MESSAGES THIS PASS JUST REWROTE, so it is never read again; the next call's usage re-establishes the basis.
        self._measured = None
        if record.rung == "summary":
            # A SUMMARY IS THE MODEL'S OWN WORDS: the sentinel signs for it when its own ledger says this run was never tainted, and a replay that finds no receipt reads it as outside text.
            messages = provenance.vouch_summaries(self.messages, messages, ctx.trace_id)
        # The pass is a transcript event, so a replay starts from it and the next run does not pay for it again.
        if self.transcript is not None:
            self.transcript.snapshot(messages)
        # The run continues with the checkpoint as the next turn gets it (summaries fenced), so the provider's
        # cache is not read cold twice for one pass.
        session = (self._conversation_of(ctx.trace_id) if self.conn is not None else "") or ctx.trace_id
        self.messages = messages_mod.fence_summaries(messages, session)
        self.compactions.append(record)
        self._pending_compaction = record
        log.info("%s", record.line())
        return spent

    def _judge_pass(self, prompt: int) -> None:
        """Whether a summary pass worked, by the provider's count: two in a row above 85% of the trigger stop
        automatic passes for the conversation (`/compact` still works)."""
        record = self._pending_compaction
        if record is None or record.rung != "summary" or prompt <= 0:
            return
        judged = compaction_loop.judged(record, prompt)
        self._pending_compaction = judged
        self.compactions[-1] = judged
        self._count_pass(ineffective=judged.outcome == "ineffective")

    def _count_pass(self, *, ineffective: bool, cut: bool = False) -> None:
        """Count one more unhelpful pass, or reset after a helpful one; `cut` is a checkpoint thrown away."""
        if ineffective:
            self._ineffective += 1
            self._cut_passes += 1 if cut else 0
        else:
            self._ineffective = self._cut_passes = 0
        self._compaction_stopped = self._ineffective >= compaction_numbers.INEFFECTIVE_PASSES

    def _seed_hold(self, trace_id: str) -> None:
        """A conversation whose newest pass came back no smaller starts this run waiting for the prompt to grow (`compaction_loop.held_at`). A resumed leg of the same run finds it too."""
        if self.conn is not None and not self._hold:
            self._hold = compaction_loop.held_at(self.conn, self._conversation_of(trace_id))

    def _seed_measured(self, trace_id: str) -> None:
        """A new turn starts from the provider's count of the last call, not the estimate (`last_measured`)."""
        if self.conn is not None and self._measured is None:
            self._measured = compaction_loop.last_measured(self.conn, self._conversation_of(trace_id), trace_id, self.model)

    def _seed_compaction_stop(self, trace_id: str) -> None:
        """Whether this conversation's automatic passes are stopped (`compaction_loop.stopped`)."""
        if self.conn is None or self._ineffective:
            return
        stopped, cut = compaction_loop.stopped(self.conn, self._conversation_of(trace_id), excluding=trace_id)
        if stopped:
            self._ineffective = compaction_numbers.INEFFECTIVE_PASSES
            self._cut_passes = cut
            self._compaction_stopped = True

    def _budget_says(self, spent: int, caps, ctx) -> None:
        """The 80% notice, once, as the system's own line (never a user row). It is not written to the conversation's transcript: a later turn has its own budget."""
        if self._noticed or self._wrap_up or budget_mod.stage(spent, caps.max_tokens) == "ok":
            return
        self._noticed = True
        self.messages.extend(budget_mod.exchange(f"budget-notice-{ctx.trace_id}", budget_mod.notice(spent, caps.max_tokens)))

    def _wall_left(self, caps) -> float:
        """What is left of the run's wall clock as `_run_task`'s `wall_used` counts it."""
        leg = 0.0 if self._leg_started is None else time.monotonic() - self._leg_started
        return caps.max_wall_clock_s - (self.prior_wall_s + leg - self._wall_credit)

    def _reread_system(self, task, ctx, system: dict) -> dict:
        """The system message at a summary pass, where the cache is rebuilt anyway: skills reread, the pinned
        prefix let go so the next turn reads persona, head and model line afresh. Never on a clear.

        The call after the pass gets this run's starting system message plus fresh skills
        (`tests/compaction/test_next_turn_prefix.py`)."""
        text = "\n\n".join(p for p in (ctx.system_prompt, loopprompt.SYSTEM_PROMPT, self._skills_block(task.ns)) if p)
        conversation = self._conversation_of(ctx.trace_id) if self.conn is not None else ""
        if conversation:
            contextpin.unpin_context(self.conn, conversation)
        return system if text == system.get("content") else {**system, "content": text}

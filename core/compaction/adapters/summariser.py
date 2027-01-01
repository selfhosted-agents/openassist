"""The model that writes the checkpoint: the run's own client and model, so the request is the last normal request plus one message and a cloud provider reads its cache.
The call repeats the normal call's model, tool list and thinking field and sets no `tool_choice`: a change to any of them drops the message cache."""

from __future__ import annotations

import dataclasses
import threading
import time
from collections.abc import Callable, Sequence
from typing import Any

from core.compaction.domain import numbers, runaway, units
from core.compaction.ports import Reply, SummaryLateError
from core.config.compaction import CHARS_PER_TOKEN
from core.cost.metering import units_of
from core.inference import cut as cut_mod
from core.inference.model import prefill_allowance_s, without_images
from core.security import metered
from core.types import new_id

__all__ = ["ModelSummariser"]


def _on_machine(client: Any) -> bool:
    """Does the model that will answer run on this machine? A chain says where its answering member runs; a client says where its endpoint is. Not known is not on this machine."""
    answering = getattr(client, "answering_on_machine", None)
    return (answering() if callable(answering) else getattr(client, "on_machine", None)) is True


class ModelSummariser:
    """`Summariser` over a `ModelClient`. `prefix` is the part of the prompt the last normal call already sent, which prices the call on an unbilled provider.

    THE WAIT SCALES WITH THE WORK ON THIS MACHINE. `timeout_s` is the owner's (`max_compaction_summary_seconds`) and the least a call is given; a model on this machine is given at least the time to
    read the request (a cold 25,000-token one is two minutes before its first word) plus the time to write `target` tokens, whatever the owner's number says, and never more than `wall_s`, what is left
    of the run's own clock. A provider off this machine keeps the owner's number: it streams promptly or it is not going to, and its first-word deadline is the one that fails it.

    A PASS THE OWNER WAITS ON HAS A HARD BUDGET (`budget_s`, the owner's `max_compaction_summary_seconds` for a pass inside a turn): the call is cut there, first word or not, and
    `summarise` raises `SummaryLateError`, so the engine writes the checkpoint without the model and the turn goes on. The cut closes the connection, so a model on
    this machine stops reading the request and the turn's own call is not queued behind it. The pass after an answer and `/compact` have none: no turn waits on them."""

    def __init__(self, client: Any, model: str, *, ns: str, trace_id: str, tools: list[dict[str, Any]], think: bool | None, timeout_s: float, thinking: int,
                 window: int | None = None, first_token_s: float | None = None, cache_key: str = "", prefix: int = 0, conn: Any = None,
                 on_start: Callable[[], None] | None = None, wall_s: float | None = None, budget_s: float | None = None) -> None:
        self._client, self._model, self._ns, self._trace, self._tools, self._think = client, model, ns, trace_id, tools, think
        self._timeout, self._thinking, self._window, self._first, self._key, self._prefix, self._conn = timeout_s, thinking, window, first_token_s, cache_key, prefix, conn
        self._on_start, self._wall, self._budget = on_start, wall_s, budget_s
        #: True once a call ran past `budget_s` and was cut: the pass's checkpoint was written without the model.
        self.late = False

    @property
    def on_machine(self) -> bool:
        """The model that writes the checkpoint runs on this machine."""
        return _on_machine(self._client)

    @property
    def window(self) -> int | None:
        return self._window

    @property
    def thinking(self) -> int:
        return self._thinking

    def _wait_s(self, messages: Sequence[dict[str, Any]], target: int) -> float:
        """The `timeout_s` of this call: the owner's, or on this machine what reading `messages` and writing `target` tokens takes, less than what the run has left, more than five seconds."""
        wait = self._timeout
        if _on_machine(self._client):
            wait = max(wait, (self._first or 0.0) + prefill_allowance_s(list(messages), self._tools) + numbers.write_allowance_s(target))
        return max(min(wait, self._wall) if self._wall is not None else wait, 5.0)

    def summarise(self, messages: Sequence[dict[str, Any]], *, target: int, cap: int) -> Reply:
        """THE WORDS ARE BOUNDED TWICE. The wire's `max_tokens` is `cap` plus the thinking allowance, so a model that thinks is not cut inside its own thinking; the stream is watched
        and ended at `cap` itself, so a model that does not think cannot spend that allowance on a longer checkpoint, and ended at once when it begins to repeat."""
        # NO IMAGE GOES TO A SUMMARY: the loop's messages hold image ids, which only the turn's own call inlines. The model is told where one was.
        messages = without_images(list(messages), "not shown to the summary")
        if self._on_start is not None:
            self._on_start()                                  # the owner is told a checkpoint is being written (`compacting`), only when one is asked for
        sent_as, began, watch = new_id(), time.monotonic(), runaway.Runaway(target=target, cap=cap)
        budget = self._budget
        cut_as, ran_out = (f"{self._trace}#summary-{sent_as}", threading.Event()) if budget else ("", None)
        timer = threading.Timer(budget, _ran_out, (cut_as, ran_out)) if budget else None
        if timer is not None:
            timer.daemon = True
            timer.start()
        try:
            with metered.streaming("compaction", cache_key=self._key, span=sent_as, watch=watch.feed, cut_as=cut_as):
                result = self._client.chat(list(messages), model=self._model, max_tokens=cap + self._thinking, timeout_s=self._wait_s(messages, target),
                                           first_token_s=self._first, tools=self._tools, think=self._think)
        except Exception:
            if ran_out is not None and ran_out.is_set():
                self.late = True
                raise SummaryLateError(budget or 0.0) from None
            raise
        finally:
            if timer is not None:
                timer.cancel()
        if not (result.tokens_in or result.tokens_out):
            # A CALL THAT REPORTS NO USAGE IS ENTERED AT THE SIZE IT WAS, by the estimate, so the run's spend and the trace do not read a minute of writing as nothing: a stream we ended reports none, and
            # nor does a server that ignores `include_usage`. The thinking it wrote is counted with the answer, where the dialect says it (`ChatResult.thinking`).
            result = dataclasses.replace(result, tokens_in=units.estimate_tokens(messages) + units.schema_tokens(self._tools),
                                         tokens_out=(len(result.text or "") + len(result.thinking or "")) // CHARS_PER_TOKEN)
        metered.record(result, purpose="compaction", ns=self._ns, conn=self._conn, trace_id=self._trace, span_id=sent_as, prefix=self._prefix)
        if ran_out is not None and ran_out.is_set():                       # cut, or done on the same tick: the owner's wait is over either way
            self.late = True
            raise SummaryLateError(budget or 0.0)
        cut = watch.reason or (runaway.LENGTH if result.status == "truncated" else "")
        return Reply(text=str(result.text or "").strip(), cut=cut, called_tool=bool(result.tool_calls), model=str(result.model or self._model),
                     tokens_in=int(result.tokens_in or 0), tokens_out=int(result.tokens_out or 0), cached_in=int(getattr(result, "cached_in", 0) or 0),
                     units=units_of(result, prefix=self._prefix), latency_ms=int((time.monotonic() - began) * 1000))


def _ran_out(cut_as: str, ran_out: threading.Event) -> None:
    """The budget's timer: mark the pass late, then cut its call (`core/inference/cut`), which returns at once as stopped."""
    ran_out.set()
    cut_mod.cut(cut_as)

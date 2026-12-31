"""A conversation as units. A unit is an assistant message with tool calls and all its results, or one other message; every cut lands on a unit boundary, so no
call is parted from its result and signed thinking stays with its call."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from core.compaction.domain.numbers import MEASURED_MAX_RATIO, MEASURED_SLACK
from core.config.compaction import CHARS_PER_TOKEN, IMAGE_TOKENS

__all__ = ["Msg", "estimate_tokens", "schema_tokens", "request_tokens", "Measured", "plausible", "measure", "carried", "prompt_size", "unit_starts", "tail_start", "turns_tail", "calls_by_id", "unpaired", "is_system"]

Msg = dict[str, Any]


def estimate_tokens(messages: Sequence[Msg]) -> int:
    """Four characters to a token, over each message's words and its tool calls, and `IMAGE_TOKENS` an image."""
    total = 0
    for message in messages:
        total += len(str(message.get("content") or "")) // CHARS_PER_TOKEN + len(message.get("images") or ()) * IMAGE_TOKENS
        if message.get("tool_calls"):
            total += len(json.dumps(message["tool_calls"])) // CHARS_PER_TOKEN
    return total


def schema_tokens(tools: Sequence[Msg] | None) -> int:
    """What the tool schemas cost inside a request, at the same rate."""
    return len(json.dumps(list(tools or []))) // CHARS_PER_TOKEN


def request_tokens(messages: Sequence[Msg], *, tools: Sequence[Msg] | None = None, answer: int = 0) -> int:
    """What one request asks of a window: the messages, the tool schemas and the room reserved for the answer, counted by the one rule. The loop's refusal of a turn that will not fit
    (`AgentLoop._cannot_fit`) and the chain's passing over a member whose window is too small (`ChainClient._too_small`) both count with this, so they cannot disagree about the same request."""
    return estimate_tokens(messages) + schema_tokens(tools) + answer


@dataclass(frozen=True)
class Measured:
    """One call's measured prompt (the provider's own count, cached tokens included), the loop's estimate of the same request, and the exact messages it was measured against. A pass replaces
    the messages it rewrites, so a measurement taken before a pass stops describing a prefix and is never read again. `sent` is None for a count carried over from an earlier run of the
    conversation (`carried`): the messages that run sent are not in hand, so only the two sizes say what grew since."""

    prompt: int
    estimate: int
    sent: tuple[Msg, ...] | None

    @property
    def unchanged(self) -> int:
        """The start of the next prompt known to be the bytes of this one: all of a count the loop took itself, none of a carried one."""
        return self.prompt if self.sent is not None else 0


def plausible(prompt: int, estimate: int) -> int:
    """`prompt`, the provider's count of a request the loop estimated at `estimate`, read as no more than this request can be: twice the estimate and a gateway's harness prompt
    (`numbers.MEASURED_MAX_RATIO`, `MEASURED_SLACK`). A larger count is not one request's."""
    return min(prompt, MEASURED_MAX_RATIO * estimate + MEASURED_SLACK) if estimate > 0 else prompt


def measure(prompt: int, messages: Sequence[Msg], *, held: int = 0) -> Measured | None:
    """What the loop keeps after a call: `prompt` tokens against the messages it sent (`plausible`), or None when the provider reported no usage."""
    if prompt <= 0:
        return None
    estimate = estimate_tokens(messages) + held
    return Measured(prompt=plausible(prompt, estimate), estimate=estimate, sent=tuple(messages))


def carried(prompt: int, estimate: int) -> Measured | None:
    """A count from an earlier run of the conversation: `prompt` tokens for a request the loop estimated at `estimate` (messages and tool schemas, `plausible`), or None for no usable pair."""
    return Measured(prompt=plausible(prompt, estimate), estimate=estimate, sent=None) if prompt > 0 and estimate > 0 else None


def prompt_size(messages: Sequence[Msg], *, held: int = 0, measured: Measured | None = None) -> tuple[int, str]:
    """`(size, basis)` of the next request: the provider's count of an earlier call plus four characters a token for what was appended since (basis "measured"), else the whole estimate.
    What was appended is the messages after the ones the call sent, or for a carried count the growth of the estimate; a conversation that is shorter than the count's was rewritten, and its
    count is not read."""
    if measured is None or measured.prompt <= 0:
        return estimate_tokens(messages) + held, "estimate"
    if measured.sent is None:
        grown = estimate_tokens(messages) + held - measured.estimate
        return (measured.prompt + grown, "measured") if grown >= 0 else (estimate_tokens(messages) + held, "estimate")
    if len(messages) < len(measured.sent) or any(a is not b for a, b in zip(measured.sent, messages, strict=False)):
        return estimate_tokens(messages) + held, "estimate"
    return measured.prompt + estimate_tokens(messages[len(measured.sent):]), "measured"


def is_system(message: Msg) -> bool:
    return message.get("role") == "system"


def unit_starts(messages: Sequence[Msg]) -> list[int]:
    """The index each unit begins at, in order. The system message is not a unit."""
    starts: list[int] = []
    at = 1 if messages and is_system(messages[0]) else 0
    while at < len(messages):
        starts.append(at)
        held = bool(messages[at].get("tool_calls"))
        at += 1
        while held and at < len(messages) and messages[at].get("role") == "tool":
            at += 1
    return starts


def tail_start(messages: Sequence[Msg], budget: int) -> int:
    """Where the kept tail begins: whole units from the end while they fit in `budget` tokens. The newest unit is always kept (an unread tool round, or the question)."""
    starts = unit_starts(messages)
    if not starts:
        return len(messages)
    spent, at = 0, starts[-1]
    for begin, end in zip(reversed(starts), [len(messages), *reversed(starts)], strict=False):
        cost = estimate_tokens(messages[begin:end])
        if begin != starts[-1] and spent + cost > budget:
            break
        spent, at = spent + cost, begin
    return at


def turns_tail(messages: Sequence[Msg], turns: int) -> int:
    """Where the newest `turns` questions begin: the index of the `turns`-th user message from the end, 0 when there are fewer (nothing is older)."""
    asked = [at for at, message in enumerate(messages) if message.get("role") == "user"]
    return asked[-turns] if len(asked) >= turns else 0


def calls_by_id(messages: Sequence[Msg]) -> dict[str, tuple[str, dict[str, Any]]]:
    """Every tool call, by id: its name and its parsed arguments."""
    out: dict[str, tuple[str, dict[str, Any]]] = {}
    for message in messages:
        for call in message.get("tool_calls") or []:
            function = (call or {}).get("function") or {}
            arguments = function.get("arguments")
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments)
                except ValueError:
                    arguments = {}
            out[str((call or {}).get("id") or "")] = (str(function.get("name") or ""), arguments if isinstance(arguments, dict) else {})
    return out


def unpaired(messages: Sequence[Msg]) -> set[str]:
    """What breaks a provider's request: `call:<id>` for a call with no result after it and `result:<id>` for a result with no call before it."""
    asked: set[str] = set()
    answered: set[str] = set()
    out: set[str] = set()
    for message in messages:
        for call in message.get("tool_calls") or []:
            asked.add(str((call or {}).get("id") or ""))
        if message.get("role") == "tool":
            ref = str(message.get("tool_call_id") or "")
            if ref not in asked:
                out.add(f"result:{ref}")
            answered.add(ref)
    return out | {f"call:{ref}" for ref in asked - answered}

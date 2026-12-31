"""Every number a pass uses, as a function of the window. The three worked columns of the LLD (32,768, 200,000, 1,000,000) are tests, not lanes."""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["STALE_TURNS", "STALE_PAYOFF", "UNKNOWN_WINDOW", "TRIGGER_PERCENT", "MAX_PROMPT", "PAYOFF_SHARE", "INEFFECTIVE_SHARE", "INEFFECTIVE_PASSES", "SUMMARY_SECONDS", "EARLY_PERCENT", "WAIT_SECONDS", "Sizes", "sizes",
           "summary_target", "summary_cap", "SUMMARY_CAP_PERCENT", "REPEAT_COPIES", "repeat_chars", "DECODE_TOKENS_PER_S", "write_allowance_s", "MEASURED_MAX_RATIO", "MEASURED_SLACK"]

#: What a window is when nobody knows it, until a provider's refusal teaches the real one. Local models are the ones that hit this, and they would otherwise
#: overflow without ever triggering (opencode never compacts on an unknown window).
UNKNOWN_WINDOW = 32_768
#: The owner's keys of `config/policy.json` (`compaction_window_percent`, `compaction_max_prompt_tokens`, `max_compaction_summary_seconds`, `compaction_summary_cap_percent`,
#: `max_compaction_wait_seconds`), as shipped.
TRIGGER_PERCENT = 75
MAX_PROMPT = 200_000
SUMMARY_SECONDS = 180
#: THE PASS AFTER AN ANSWER (`adapters/background.py`) starts once the next request reaches this share of the trigger, so the summary is written while the owner reads
#: and the turn that would have crossed the trigger finds it done. Below it a pass would come back for the same conversation a turn or two later.
EARLY_PERCENT = 90
#: The owner's `max_compaction_wait_seconds` as shipped: the longest a message sent while that pass runs is held for it, while the conversation still fits under the trigger.
WAIT_SECONDS = 60
#: The most a checkpoint may write, as a share of the size it was asked for (`summary_cap`): past it the checkpoint is thrown away, not kept cut.
SUMMARY_CAP_PERCENT = 150
#: A checkpoint is repeating when its tail is one block, digits aside, this many times over and for at least `repeat_chars` characters.
REPEAT_COPIES = 8
_REPEAT_SHARE = 0.5
#: How fast a model on this machine writes, at the slowest measured (a small local model wrote 12 to 19 tokens a second): the wait for a checkpoint is made of this and of how long the
#: prompt takes to read (`core.inference.model.prefill_allowance_s`).
DECODE_TOKENS_PER_S = 8
#: THE MOST A PROVIDER'S COUNT OF ONE REQUEST IS READ AS, against the loop's own estimate of it (`units.plausible`): twice the estimate, plus room for a harness prompt a gateway adds
#: underneath. Text runs 1 to 1.5 times four characters a token; a gateway in front of a provider can add about 10,000 tokens of its own system prompt, so a call it answered in one step
#: counts about 1.7 times a 14,000-token estimate. A count past the ceiling is not one request's: such a gateway can report twice its one-step count for the same prompt when its agent took a
#: second step underneath, and read whole that fires a compaction pass long before the window is near full. The residual: a script of
#: few characters a token (Chinese, Japanese) counts up to three times the estimate, so a long one's pass comes late, near the window, or the provider's "too long" starts one
#: (`core/agent/turn.py`, the reactive pass).
MEASURED_MAX_RATIO, MEASURED_SLACK = 2, 10_000
#: THE STALE CLEAR (`engine.run`, below the trigger): tool results, looked-up notes and reports older than the newest `STALE_TURNS` questions become stubs once that frees
#: `STALE_PAYOFF` tokens, whatever the window (other agents prune old tool output the same way). A long chat on a
#: 200,000-token window otherwise replayed every output it ever read on every turn (`tests/compaction/test_long_chat.py`).
#: Each clear rewrites the prompt only from the first result it stubs, a turn or two back, since the older ones are stubs already: a provider's cache keeps the rest.
STALE_TURNS, STALE_PAYOFF = 2, 6_000
#: A rung-1 edit breaks the cached prefix, so it must buy a long quiet stretch: it commits only if it frees this share of the trigger.
PAYOFF_SHARE = 0.25
#: A summary pass that leaves the measured prompt above this share of the trigger, twice running, stops automatic passes for the conversation.
INEFFECTIVE_SHARE = 0.85
INEFFECTIVE_PASSES = 2

_TAIL_SHARE, _TAIL_MIN, _TAIL_MAX, _TAIL_OF_WINDOW, _TAIL_OF_TRIGGER = 0.025, 10_000, 25_000, 0.20, 0.50
_OWNER_SHARE, _OWNER_MAX = 0.05, 20_000
#: The checkpoint's size is the wait of every pass: a hosted model writes about 100 tokens a second, so the ceiling is what a pass can write in
#: about 30 s. Only windows past 60,000 tokens reach it, where a twentieth of the window is more; a faster model, which the owner picks for the `summariser` role, is what makes it shorter still.
_SUMMARY_MIN, _SUMMARY_OF_FOLDED, _SUMMARY_OF_WINDOW, _SUMMARY_MAX = 2_000, 0.20, 0.05, 3_000
#: The anchor index is a short list of what the next step may need, not a dump of what was seen: about 500 tokens at most.
_ANCHOR_CHARS, _ANCHOR_OF_WINDOW, _CHARS = 2_000, 0.02, 4
#: The list of stored outputs a checkpoint carries (`domain.refs`): the anchor index's share of the window, with a ceiling of its own.
_REFS_CHARS, _REFS_OF_WINDOW = 6_000, 0.02
#: The list of background tasks by the message that started them (`domain.tasks`): half that share, a line a turn.
_TASKS_CHARS, _TASKS_OF_WINDOW = 2_000, 0.01
#: Claude Code's 30,000-character inline result, scaled to 15% of the window; a round's results together are 200,000 characters or 30% of the window.
_INLINE_MAX, _INLINE_OF_WINDOW, _ROUND_MAX, _ROUND_OF_WINDOW = 30_000, 0.15, 200_000, 0.30


@dataclass(frozen=True)
class Sizes:
    """The sizes of one pass, in tokens unless the name says characters."""

    window: int
    trigger: int
    payoff: int
    tail: int
    owner_rows: int
    ineffective_line: int
    anchor_chars: int
    #: Characters the checkpoint's list of stored outputs may take, and its list of background tasks.
    ref_chars: int
    task_chars: int
    #: Characters: what one tool result may take in the conversation, and what one round's results may take together.
    inline_chars: int
    round_chars: int


def sizes(window: int | None, *, reserve: int, percent: int = TRIGGER_PERCENT, max_prompt: int = MAX_PROMPT) -> Sizes:
    """The pass's sizes for `window` (None is `UNKNOWN_WINDOW`), `reserve` tokens kept back for the answer, `percent` of the room as the trigger and `max_prompt` the most a
    prompt may carry before a pass, whatever the window."""
    wide = window if window and window > 0 else UNKNOWN_WINDOW
    trigger = max(1, min(int(max(wide - reserve, 0) * percent / 100), max_prompt))
    tail = min(max(int(wide * _TAIL_SHARE), _TAIL_MIN), _TAIL_MAX, int(wide * _TAIL_OF_WINDOW), int(trigger * _TAIL_OF_TRIGGER))
    return Sizes(window=wide, trigger=trigger, payoff=int(trigger * PAYOFF_SHARE), tail=tail,
                 owner_rows=min(int(wide * _OWNER_SHARE), _OWNER_MAX), ineffective_line=int(trigger * INEFFECTIVE_SHARE),
                 anchor_chars=min(_ANCHOR_CHARS, int(wide * _ANCHOR_OF_WINDOW * _CHARS)), ref_chars=min(_REFS_CHARS, int(wide * _REFS_OF_WINDOW * _CHARS)),
                 task_chars=min(_TASKS_CHARS, int(wide * _TASKS_OF_WINDOW * _CHARS)),
                 inline_chars=min(_INLINE_MAX, int(wide * _INLINE_OF_WINDOW) * _CHARS), round_chars=min(_ROUND_MAX, int(wide * _ROUND_OF_WINDOW) * _CHARS))


def summary_target(folded_tokens: int, window: int) -> int:
    """How long the checkpoint is asked to be: a fifth of what it replaces, at least 2,000 tokens, at most a twentieth of the window and 3,000."""
    return max(_SUMMARY_MIN, min(int(folded_tokens * _SUMMARY_OF_FOLDED), int(window * _SUMMARY_OF_WINDOW), _SUMMARY_MAX))


def summary_cap(target: int, percent: int = SUMMARY_CAP_PERCENT) -> int:
    """The most words a checkpoint asked to be about `target` tokens may write: `percent` of it (`compaction_summary_cap_percent`), never less than `target`. A checkpoint that
    reaches it is not kept (`engine`). The request's own `max_tokens` is this plus the
    thinking allowance in force, which a model that thinks spends inside the same number; the stream is also ended at this cap itself (`domain.runaway`), which a model that
    does not think cannot spend that allowance past."""
    return max(target, target * percent // 100)


def repeat_chars(target: int) -> int:
    """How much of one repeated block a checkpoint of `target` tokens may end with before it is called a loop: half of what it was asked to write. A list of thirty near-identical
    lines is a checkpoint; a list that fills half of it is not."""
    return int(target * _CHARS * _REPEAT_SHARE)


def write_allowance_s(target: int) -> float:
    """Seconds a model on this machine may need to write a checkpoint of `target` tokens, at `DECODE_TOKENS_PER_S`."""
    return target / DECODE_TOKENS_PER_S

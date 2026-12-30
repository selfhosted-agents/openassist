"""How much one request to a model may hold, or nothing (not `Caps.max_tokens`, a run's total spend).

Off this machine: the owner's word, else the endpoint's listing. On it: also no more than the configured
context lowered to what the daemon loaded, which cuts longer requests silently. None: nobody knows."""

from __future__ import annotations

from core.inference import daemon, modelcache
from core.security import admission, rails

__all__ = ["OVER_THE_WINDOW", "COMPACTION_STOPPED", "COMPACTION_STOPPED_CUT", "COMPACTION_STOPPED_MIXED", "compaction_stopped", "RAISE_THE_OWNER_WINDOW", "TOOLS_FILL_THE_WINDOW", "TOOLS_FILL_LEAD", "TOOLS_SHARE", "TOOLS_BIGGEST", "window_for", "source", "trigger_window_for",
           "learn_ceiling", "looks_like_context_exceeded", "daemon_is_short"]


OVER_THE_WINDOW = (
    "{subject} is about {tokens:,} tokens, and this turn has room for {room:,}: {model}'s "
    "window here is {window:,}, less {held:,} kept back for the tools it may call and the "
    "answer it has to write. So nothing was sent — nothing was cut out of it, and nothing "
    "was answered from part of it. Send less at a time.")


#: Said after the long-conversation sentence when two summaries in a row did not make room (`core/agent/context_ops._judge_pass`): automatic compaction stopped for this conversation.
COMPACTION_STOPPED = " Summarising it twice did not make room, so automatic compaction has stopped for this conversation: start a clean conversation, or send /compact."
#: The same line when the two passes were checkpoints thrown away (they ran past their cap or began to repeat themselves), which can have cleared a lot and so did not fail to make room, and when one pass was of each kind.
COMPACTION_STOPPED_CUT = " Its summary was thrown away twice (it ran past its cap or began to repeat itself), so automatic compaction has stopped for this conversation: start a clean conversation, or send /compact."
COMPACTION_STOPPED_MIXED = " Two summaries in a row did not help (one came back no smaller, one was thrown away), so automatic compaction has stopped for this conversation: start a clean conversation, or send /compact."


def compaction_stopped(cut: int, passes: int) -> str:
    """The line for a stop that `passes` passes in a row caused, `cut` of them checkpoints thrown away: what happened, not always "did not make room"."""
    return COMPACTION_STOPPED if cut <= 0 else COMPACTION_STOPPED_CUT if cut >= passes else COMPACTION_STOPPED_MIXED

#: The sentence a turn refused for its tools ends on, and the line under it (`core/agent/context_ops`).
TOOLS_FILL_LEAD = "{whose} fill this model's window, so nothing was sent."
TOOLS_SHARE = "{model} holds {window:,} tokens. Tools offered take about {tools:,}"
TOOLS_BIGGEST = ", and {title} is the biggest."
#: The refusal for a turn whose tools and reserved answer alone fill the window. `{remedy}` is one of the two
#: below.
TOOLS_FILL_THE_WINDOW = (
    "{model}'s window here is {window:,} tokens, and the tools offered this turn (about {tools:,}) "
    "with the {answer:,} kept back for its answer already fill it, so no message could fit. "
    "Nothing was sent. {remedy}")
RAISE_THE_LOCAL_WINDOW = (
    "Turn some of a connector's tools Off on its page, or raise `agent.local_window_tokens` (now {window:,}) "
    "together with Ollama's own `OLLAMA_CONTEXT_LENGTH`, which has to be at least as large.")
RAISE_THE_DAEMON = (
    "Turn some of a connector's tools Off on its page, or raise Ollama's own `OLLAMA_CONTEXT_LENGTH` to {policy:,} or more "
    "and reload the model: Ollama has it loaded with {window:,} tokens, less than `agent.local_window_tokens`.")
PICK_A_BIGGER_WINDOW = "Turn some of a connector's tools Off on its page, or pick a model with a larger window."
RAISE_THE_OWNER_WINDOW = "Turn some of a connector's tools Off on its page, or raise the window you set for this model in Settings › Models (now {window:,})."
#: Said after the long-message sentence when the daemon, not the setting, is what is short.
THE_DAEMON_IS_SHORT = (" Ollama has {model} loaded with {window:,} tokens, less than `agent.local_window_tokens` ({policy:,}): "
                       "raise `OLLAMA_CONTEXT_LENGTH` to {policy:,} or more and reload the model to use all of it.")


def daemon_is_short(model: str | None, provider: str | None) -> str:
    """` Ollama has the model loaded with less than the setting says…`, or "" when the window is not the daemon's: the named fix a refused turn
    ends on (`core/agent/context_ops`), and what the first-run test message says before the first chat is refused for it (`POST /providers/{slug}/test`)."""
    window, said = _measured(model, provider)
    if said != "daemon" or window is None:
        return ""
    return THE_DAEMON_IS_SHORT.format(model=model, window=window, policy=local_window(provider or ""))


def window_for(model: str | None, *, provider: str | None = None) -> int | None:
    """The window `provider` holds `model` to, or None: the published one; on this machine, the smaller of
    that and the configured context, lowered to what the daemon loaded (`core.inference.daemon`)."""
    return _measured(model, provider)[0]


def source(model: str | None, *, provider: str | None = None) -> str:
    """Where `window_for` got its number: `owner`, `listed`, `daemon`, `policy` (`agent.local_window_tokens`)
    or `""`. What a refusal can tell the owner to change."""
    return _measured(model, provider)[1]


def _measured(model: str | None, provider: str | None) -> tuple[int | None, str]:
    """`(window, source)` for `provider/model`, the one place the three numbers are weighed so the two answers cannot disagree."""
    if not provider or not model:
        return None, ""
    owner = modelcache.owner_window_for(provider, model)
    listed = owner or modelcache.window_for(provider, model)
    word = "owner" if owner else "listed"
    configured = local_window(provider)
    if not configured:
        return (listed, word) if listed else (None, "")
    if listed and listed <= configured:
        return listed, word                         # the owner's or the endpoint's word is the smaller; the daemon is not asked
    real = daemon.context_of(provider, model)
    return (real, "daemon") if real and real < configured else (configured, "policy")


def local_window(provider: str) -> int | None:
    """What an on-machine endpoint will hold: `agent.local_window_tokens`, or None for any other row.

    On-machine is the Ollama row or a `custom` row the gate measures at loopback, never a forwarding row.
    The configured context, not the model's maximum; the host's `OLLAMA_CONTEXT_LENGTH` must be at least
    this (32768 fits google-workspace's ~12,400 tokens of tool schema)."""
    try:
        row = admission.provider(provider) or {}
        here = not row.get("forwards") and bool(row.get("on_machine") or admission.on_machine_here(provider, admission.resolve_base_url(provider), row))
    except admission.NotAdmitted:
        return None
    return rails.agent_optional_positive_int("local_window_tokens") if here else None


def trigger_window_for(model: str | None, *, provider: str | None = None,
                       listed: int | None = None) -> int | None:
    """The window compaction measures against: the published one lowered to the smallest refused size, or
    None. The window guard never reads this: a guess must not refuse a turn."""
    if not provider or not model:
        return listed
    ceiling = modelcache.ceiling_for(provider, model)
    known = [n for n in (listed, ceiling) if isinstance(n, int) and n > 0]
    return min(known) if known else None


def learn_ceiling(model: str | None, *, provider: str | None, refused: int) -> int | None:
    """Record that `provider/model` refused a request of about `refused` tokens as too long."""
    if not provider or not model:
        return None
    return modelcache.remember_ceiling(provider, model, refused)


#: What a provider says when the conversation no longer fits (lowercased substrings): no status code says it,
#: and any other 400 is our own bug and must not be retried.
_TOO_LONG = (
    "context_length_exceeded", "context length", "maximum context",
    "too many tokens", "prompt is too long", "reduce the length",
    "exceeds the context window", "input length and `max_tokens` exceed",
)


def looks_like_context_exceeded(exc: BaseException) -> bool:
    """Is this the provider saying the conversation no longer fits? Read from the message, not the code. A
    false positive costs one compaction and retry, a false negative the run, so the list is generous.
    """
    said = str(exc).lower()
    return any(phrase in said for phrase in _TOO_LONG)

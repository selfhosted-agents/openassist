"""The model seam: `client_for()` returns a `ProviderClient`, one turn against one model.

Every call, a local model's included, goes through hostd, which holds the credential."""

from __future__ import annotations

import functools
import json
import logging
import re
import uuid
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from core import runtime
from core.clients import hostd as hostd_client
from core.config import roles as roles_mod
from core.config import wire
from core.config.compaction import CHARS_PER_TOKEN, IMAGE_TOKENS
from core.security import metered as metered_mod
from core.util.redact import redact
from core.inference import sdk, sdk_anthropic, sdk_openai
from core.inference import refusal as refusal_mod
from core.inference import resolve as resolve_mod
from core.inference.enrolment import _enrolled_through_credentials

#: What a caller that needs a model is told when nobody has picked one (invariant 6).
NO_CHAT_MODEL = "no chat model is set — pick one in Settings → Models"


NO_LOCAL_MODEL = resolve_mod.NO_LOCAL_MODEL


def chat_model() -> tuple[str, str]:
    """`(slug, model)` of the chat chain's head; an unset chain is a refusal, never a default."""
    slug, model = resolve_mod.role_model("chat")
    if not slug or not model:
        raise ModelUnavailable(NO_CHAT_MODEL)
    return slug, model


def local_default() -> str | None:
    """The utility model: `models.utility` on any enrolled provider, else the first chat-capable
    `ollama-local` model, else `None`. Never the chat chain by default."""
    return resolve_mod.role_model("utility")[1]


class ModelUnavailable(RuntimeError):
    """The model could not be reached or refused; callers degrade, never escalate to a paid model. `str(exc)`
    may carry the provider's body; `human` is the one sentence a conversation shows.
    """

    def __init__(self, message: str, *, status: int | str | None = None,
                 retry_after_s: float | None = None, human: str | None = None,
                 spoke: bool = False, attempts: list | None = None, by_hostd: bool = False,
                 before_send: bool = False, account: str | None = None, guard_down: bool = False, partial: str = "",
                 unreached: dict | None = None, proxy_down: bool = False) -> None:
        super().__init__(message)
        self.status = status
        #: The provider's own words, without the sentence around them. A 403 is read for one model from these
        #: (`refusal.about_the_model`), never from `str(exc)`.
        self.account = message if account is None else account
        #: True when the call failed before the prompt reached the wire: the member was passed over
        #: (`chain.skip_status`).
        self.before_send = before_send
        #: True when hostd itself refused (a lapsed capability, its gate), so the status says nothing of the provider or its key.
        self.by_hostd = by_hostd
        #: True when hostd refused because the sentinel could not be asked about this turn's capability (`sdk.GUARD_DOWN_HEADER`): the guard is away, which no other model fixes.
        self.guard_down = guard_down
        #: `{host, port}` when the vault's proxy refused the endpoint (`core/inference/proxy_refusal`): for the owner's screens only; `human` and `account` never say it.
        self.unreached = unreached
        #: True when hostd could not reach the vault's own proxy (`proxy_refusal.DOWN_HEADER`): the call never left, and the model's server is not the part that failed.
        self.proxy_down = proxy_down
        self.retry_after_s = retry_after_s
        self.human = human or message
        #: True when words had already streamed: the chain never hands such a turn to another model.
        self.spoke = spoke
        #: The answer words that had streamed when the call ended (`sdk.call`), so the turn can keep what the owner already read.
        self.partial = partial
        #: The wire's own tries of this call, `{status, waited_s}` (`core/inference/sdk.call`).
        self.attempts = list(attempts or [])


#: Seconds one turn may spend waiting out a provider's "come back in N s" (hostd caps it the same).
TURN_MAX_RETRY_AFTER_S = 60.0

#: The slowest measured local prompt read, tokens per second: a local call's first-word deadline grows by
#: prompt tokens over this, so a long cold read is not a model that said nothing.
PREFILL_TOKENS_PER_S = 100


def without_images(messages: list[dict], why: str = "not sent, because this model does not take images") -> list[dict]:
    """`messages` with each message's images taken out and a line in its text saying they are `why`."""
    return [m if not m.get("images") else {**{k: v for k, v in m.items() if k != "images"}, "content": sdk.image_note(m.get("content"), len(m["images"]), why)}
            for m in messages]


def prefill_allowance_s(messages: list[dict], tools: list[dict] | None) -> float:
    """Seconds a model on this machine may need to read `messages` and `tools` before it can say anything, at `PREFILL_TOKENS_PER_S`. An image
    is `IMAGE_TOKENS`, never its base64."""
    words = [{k: v for k, v in m.items() if k != "images"} for m in messages]
    images = sum(len(m.get("images") or ()) for m in messages)
    return (len(json.dumps([words, tools or []], default=str)) / CHARS_PER_TOKEN + images * IMAGE_TOKENS) / PREFILL_TOKENS_PER_S
#: The longest single such wait a call honours; more fails it, and the chain decides.
MAX_RETRY_AFTER_S = sdk.MAX_RETRY_AFTER_S

#: `ModelUnavailable.status` for no word by the first-token deadline; the chain falls through.
SLOW = "slow"

_ANSWERED = re.compile(r"answered (\d{3})")
_BODY_AFTER = re.compile(r"answered \d{3}: (.*)$", re.DOTALL)
#: A JSON `"message": "…"` in a body cut before it closed, so it no longer parses.
_MESSAGE_FIELD = re.compile(r'"message"\s*:\s*"((?:[^"\\]|\\.)*)"')
#: What would render as markdown in the thread; not `_`, which styles nothing inside a word.
_MARKUP = re.compile(r"[`*#<>\[\]|~]")
SAID_CAP = 200


def provider_said(text: str) -> str:
    """The provider's own message out of the wire's sentence, at most `SAID_CAP` plain characters:
    redacted, markdown removed, so a body cannot style or smuggle anything into the thread."""
    found = _BODY_AFTER.search(text or "")
    body = found.group(1) if found else (text or "")
    message = body
    try:
        parsed = json.loads(body)
    except (ValueError, TypeError):
        parsed = None
    if parsed is None and _MESSAGE_FIELD.search(body):
        message = _MESSAGE_FIELD.search(body).group(1)
    if isinstance(parsed, (dict, list)):
        # JSON is quoted only through a field that holds a sentence; a shape nobody knows says nothing rather than show its braces.
        message = ""
    if isinstance(parsed, dict):
        error = parsed.get("error")
        if isinstance(error, dict) and isinstance(error.get("message"), str):
            message = error["message"]
        elif isinstance(error, str):
            message = error
        elif isinstance(parsed.get("message"), str):
            message = parsed["message"]
        elif isinstance(parsed.get("detail"), str):
            message = parsed["detail"]
    plain = " ".join(_MARKUP.sub(" ", redact(message)).split())
    return plain[:SAID_CAP]


def _is_router(provider: str) -> bool:
    """A row of the catalog's `custom` group is the owner's own router, whatever its slug."""
    # Deferred: `core.security.admission` reaches audit, memory writes and previews.
    from core.security.admission import NotAdmitted, provider as catalog_row

    try:
        return provider == "custom" or (catalog_row(provider) or {}).get("group") == "custom"
    except NotAdmitted:
        return provider == "custom"


#: Everything after a status in the wire's sentence (or after a stream `error` event's sentence): the
#: provider's body.
_BODY_TAIL = re.compile(r"(answered \d{3}|the provider did not answer):.*$", re.DOTALL)


def account_without_body(text: str) -> str:
    """The wire's sentence with the provider's body cut off, so a failed turn's account (drawn as Markdown)
    carries no provider text. The whole sentence stays on the run's event for the inspector."""
    return _BODY_TAIL.sub(r"\1", text or "")


def provider_error_line(model: str, provider: str, *, status: int | str | None,
                        retry_after_s: float | None, said: str = "",
                        silent_s: float | None = None, on_machine: bool = False, by_hostd: bool = False,
                        model_only: bool = False, guard_down: bool = False, not_sent: bool = False, host_only: bool = False,
                        proxy_down: bool = False) -> str:
    """One sentence for a failed call, from status and wait only, so a cloud body never reaches a
    conversation. `said` (local providers only) must be `provider_said`'s redacted text. `on_machine` drops
    the status; `by_hostd` blames the vault service, never a key; `not_sent` is hostd's word that no
    connection opened; `model_only` blames one model, not the key; `host_only` the host this machine reached the endpoint as; `proxy_down` the vault's proxy,
    which did not take the connection."""
    name = model.split("/", 1)[-1] if model else "the model"
    if status == SLOW:
        # At the ceiling (`wire`), the wait was cut short of what the prompt's size asked for: say it is the most a first word is waited for, not that the model hung.
        return f"{name} sent nothing for {round(silent_s or 0)} s" + (", the longest a first word is waited for" if (silent_s or 0) >= wire.FIRST_WORD_WAIT_CEILING_S else "")
    if guard_down:
        return f"{name} did not answer: the guard (sentinel) is down, so the vault could not check this turn"
    if proxy_down:
        return f"{name} did not answer: the vault's proxy is not answering, so no connection opened and nothing was sent"
    who = "the router" if _is_router(provider) else provider or "the provider"
    wait = f", retry after {round(retry_after_s)} s" if retry_after_s else ""
    code = (lambda n: "") if on_machine else (lambda n: f" ({n})")
    if status == 429:
        why = f"rate-limited by {who}{wait}"
    elif status in (401, 403) and by_hostd:
        why = f"the vault service refused the call{code(status)}"
    elif status == 502 and by_hostd:
        why = f"{who} could not be reached" + (" (no connection opened; nothing was sent)" if not_sent else "")
    elif model_only:
        why = f"{who} has not opened this model to your key{code(status)}"
    elif host_only:
        why = f"{who} refused this machine{code(status)}"
    elif status in (401, 403):
        why = f"{who} refused the key{code(status)}"
    elif status == 404:
        why = f"{who} does not serve this model{code(404)}"
    elif status and status >= 500:
        why = f"{who} is failing{code(status)}{wait}"
    elif status:
        why = f"{who} refused the request" if on_machine else f"{who} answered {status}"
    else:
        why = f"{who} could not be reached"
    return f"{name} did not answer: {why}" + (f" — {said}" if said and not _already_said(said, why) else "")


def _already_said(said: str, why: str) -> bool:
    """Whether the provider's message is a sentence the line already holds: hostd's own "ollama-local could not be reached." arrives as the provider's message, and was appended to the line that says it."""
    def plain(text: str) -> str:
        return " ".join(text.lower().rstrip(" .").split())

    return plain(said) in plain(why)



@dataclass(frozen=True)
class ToolCall:
    """One tool the model asked for; `id` is the provider's own, used as the tool span's `span_id`."""

    id: str
    name: str
    arguments: dict


@dataclass(frozen=True)
class ChatResult:
    text: str
    model: str
    provider: str
    tokens_in: int = 0
    tokens_out: int = 0
    #: Of `tokens_in`, the part served from the provider's cache (priced below a fresh read).
    cached_in: int = 0
    latency_ms: int = 0
    status: str = "ok"
    #: Where the wait went (Ollama's durations, ns); empty means "not said", never "no time".
    timings: dict = field(default_factory=dict)
    tool_calls: tuple[ToolCall, ...] = ()
    thinking: str = ""
    #: The provider's reasoning as typed parts handed back to its producer (`core.sessions.blocks`);
    #: `thinking` is only the words.
    reasoning: tuple[dict, ...] = ()
    # Whether this call bills per token; the producer says so (the metering module cannot ask the catalog).
    metered: bool = False
    #: Whether the answering endpoint is on this machine (`events.on_machine`); None means not said, never
    #: Stayed.
    on_machine: bool | None = None


#: A catalog row's `wire` to the module that speaks it.
DIALECTS = {"anthropic-messages": sdk_anthropic, "openai-compat": sdk_openai}


@runtime_checkable
class ModelClient(Protocol):
    """One turn, one model. `think=False` asks the provider not to think (`think_control`); otherwise
    `max_tokens` budgets thinking and answer together. Thinking is never forced on."""

    provider: str

    def chat(
        self,
        messages: list[dict],
        *,
        model: str,
        temperature: float = 0.0,
        max_tokens: int = 1024,
        timeout_s: float = 60.0,
        tools: list[dict] | None = None,
        think: bool | None = None,
        first_token_s: float | None = None,
    ) -> ChatResult: ...



#: A leaked channel-format marker (Harmony, gpt-oss): from the first `<|` on is framing, never a name or
#: argument.
_CHANNEL_MARKER = re.compile(r"<\|.*", re.DOTALL)


def strip_channel_markers(value):
    if not isinstance(value, str) or "<|" not in value:
        return value
    return _CHANNEL_MARKER.sub("", value).rstrip()


#: One marker with the word the model puts after it. A group holds no `<` past its first byte, so groups never overlap.
_MARKER = re.compile(r"<\|[A-Za-z0-9_]+\|>[ \t]*[A-Za-z0-9_]*")


def strip_trailing_markers(text: str) -> str:
    """Cut the run of markers at the END of a string argument; `<|` in the middle (code, a regex) stays.

    One forward scan, then a walk back over adjacent groups: linear in the length. The earlier single regex
    `(?:group)+\\s*$` retried from every marker when the run did not reach the end, so 16,000 markers took 11 s.
    """
    groups = list(_MARKER.finditer(text))
    if not groups or text[groups[-1].end():].strip():
        return text.rstrip()
    start = groups[-1].start()
    for before, after in zip(reversed(groups[:-1]), reversed(groups)):
        if before.end() != after.start():
            break
        start = before.start()
    return text[:start].rstrip()


_LOG = logging.getLogger(__name__)


def _clean_arguments(arguments):
    """Strip a trailing Harmony marker from every string, so the sentinel and the agent see the same bytes."""
    if isinstance(arguments, dict):
        return {key: _clean_arguments(item) for key, item in arguments.items()}
    if isinstance(arguments, list):
        return [_clean_arguments(item) for item in arguments]
    if isinstance(arguments, str) and "<|" in arguments:
        return strip_trailing_markers(arguments)
    return arguments


def _parse_tool_calls(raw) -> tuple[ToolCall, ...]:
    """Ollama's `message.tool_calls`. Tolerant on purpose: a malformed entry is skipped, so one bad call
    costs that call, not the run."""
    if not isinstance(raw, list):
        return ()
    calls: list[ToolCall] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        function = entry.get("function") or {}
        name = strip_channel_markers(function.get("name"))
        if not name:
            _LOG.info("dropped a tool call whose name was only a channel marker: %r", function.get("name"))
            continue
        arguments = function.get("arguments")
        if isinstance(arguments, str):
            arguments = strip_trailing_markers(arguments) if "<|" in arguments else arguments
            try:
                arguments = json.loads(arguments)
            except json.JSONDecodeError:
                arguments = {"_raw": arguments}
        if not isinstance(arguments, dict):
            arguments = {}
        arguments = _clean_arguments(arguments)
        # A call with no id gets one unique in the run, since `recall_output` looks calls up by (run, ref).
        calls.append(
            ToolCall(id=str(entry.get("id") or minted_call_id()), name=str(name),
                     arguments=arguments)
        )
    return tuple(calls)

def minted_call_id() -> str:
    return f"call_{uuid.uuid4().hex[:24]}"


#: The role a side call's purpose answers for when its client was built for another (`core.compaction` writes on the chat's client).
_ROLE_OF_PURPOSE = {"reader": "reader", "critic": "utility", "sessions": "utility", "compaction": "summariser"}
#: `(provider, model)` pairs that refused a thinking field this process: sent none again, said once (`_refused`).
_REFUSED: set[tuple[str, str]] = set()


def effort_for(role: str, think: bool | None, purpose: str = "") -> str | None:
    """The thinking word a call sends, `none` or a level, or None for the model's own default. In order: the call's own `think`
    (`False` for the ask-again after a thinking-only reply, `True` the model's own); the owner's `models.effort.<role>`; the job's `metered.THINKING` (only `False` is a
    word, the rest the model's own); the role's `auto` (`routing.EFFORT_AUTO`)."""
    from core.config import routing as dial_mod

    role = _ROLE_OF_PURPOSE.get(purpose, role)
    if think is not None:
        return "none" if think is False else None
    owner = dial_mod.current().effort(role) if role in dial_mod.EFFORT_AUTO else "auto"
    if owner != "auto":
        return owner
    if purpose in metered_mod.THINKING:
        return "none" if metered_mod.THINKING[purpose] is False else None
    return dial_mod.EFFORT_AUTO.get(role)


def refused_effort(provider: str, model: str) -> bool:
    """Whether this model refused a thinking field this process, so it is sent none."""
    return (provider, model) in _REFUSED


def _refused(provider: str, model: str, fields: list[str]) -> None:
    """A model that answered 400 to its thinking field: remembered, and said once."""
    if (provider, model) not in _REFUSED:
        _REFUSED.add((provider, model))
        _LOG.warning("%s/%s refused the thinking setting (%s); it is sent none while this process runs", provider, model, ", ".join(fields))


class ProviderClient:
    """One provider (`provider` is the slug), one turn at a time, through hostd, which holds the key.
    `tests/test_zero_egress.py` counts hostd as egress: that port is the one address that can spend."""

    def __init__(self, slug: str, *, base_url: str | None = None,
                 local_only: bool = True, budget_remaining_usd: float | None = None,
                 metered: bool = False, on_machine: bool = False) -> None:
        self.provider = slug
        #: Whether the endpoint is on this machine; only then does a failure line quote the provider's message.
        self.on_machine = on_machine
        # Whether this provider bills. False is safe only because `client_for` is the sole constructor and
        # always sets it.
        self.metered = metered
        #: What the next call may still spend waiting on the wire's retries; the chain lowers it per turn.
        self.wait_budget_s = TURN_MAX_RETRY_AFTER_S
        self.base_url = base_url
        # Defaults True: a caller that has not thought about containment gets the contained answer.
        self.local_only = local_only
        # `None` is "not established": admission refuses a metered provider on it. hostd's ledger decides the
        # spend.
        self.budget_remaining_usd = budget_remaining_usd
        #: Which role this client answers for, and `:auto` when no owner setting named its model (`sdk.PICK_HEADER`): a word for hostd's note, deciding nothing.
        self.pick = ""

    @property
    def quotes_endpoint(self) -> bool:
        """Whether a failure line quotes the endpoint's own message: only when it runs on this machine (`on_machine`). A cloud provider's body is never
        quoted, since the agent's line is read by the model (`provider_said` redacts and caps what is)."""
        return self.on_machine

    def chat(
        self,
        messages: list[dict],
        *,
        model: str,
        temperature: float = 0.0,
        max_tokens: int = 1024,
        timeout_s: float = 60.0,
        tools: list[dict] | None = None,
        think: bool | None = None,
        first_token_s: float | None = None,
    ) -> ChatResult:
        """One turn. `first_token_s` is how long the model may say nothing (`core/runtime.first_token_s`);
        streams only when `metered.live_delta()` is set.
        """
        # Deferred, as in `client_for`: `core.security.admission` would grow the import cycle.
        from core.security.admission import THINK_FIELDS, provider as catalog_row, takes_images, think_sent

        row = catalog_row(self.provider) or {}
        # AN IMAGE GOES ONLY TO A MODEL ITS ROW SAYS TAKES ONE (`config/providers.json` `images`), whichever role or chain member this is.
        if any(m.get("images") for m in messages) and not takes_images(row, model):
            messages = without_images(messages)
        dialect = DIALECTS.get(row.get("wire"))
        if dialect is None:
            raise ModelUnavailable(f"{self.provider!r} is not a provider this build can call", before_send=True)
        asked = effort_for(self.pick.split(":")[0], think, metered_mod.label())
        fields = None if refused_effort(self.provider, model) else think_sent(row, model, asked)
        payload = dialect.request(self.provider, model, messages, temperature=temperature, max_tokens=max_tokens,
                                  tools=tools or None, off=fields,
                                  cache_key=(metered_mod.cache_key() or None) if row.get("prompt_cache_key") else None)
        # A MODEL ON THIS MACHINE READS THE WHOLE PROMPT BEFORE ITS FIRST WORD, so the deadline for one grows with the prompt; a cloud model's does not.
        if self.on_machine and first_token_s:
            first_token_s += prefill_allowance_s(messages, tools)
        if first_token_s:
            first_token_s = min(first_token_s, wire.FIRST_WORD_WAIT_CEILING_S)         # what `sdk.Deadline` will hold it to, so the line below names the wait that was made
        try:
            answer = sdk.call(functools.partial(dialect.run, slug=self.provider, payload=payload),
                              timeout_s=timeout_s, first_token_s=first_token_s, on_delta=metered_mod.live_delta(),
                              wait_budget_s=self.wait_budget_s, span=metered_mod.span(), cuttable=metered_mod.stoppable_trace(), pick=self.pick)
        except hostd_client.HostdRefused as exc:
            # One exception type out, whichever boundary failed; the account is the provider's redacted
            # message.
            detail = exc.detail if isinstance(exc.detail, dict) else {}
            status = detail.get("http_status")
            if status is None and not detail.get("slow"):
                found = _ANSWERED.search(str(exc))
                status = int(found.group(1)) if found else None
            if detail.get("slow"):
                status = SLOW
            wait = detail.get("retry_after_s")
            by_hostd = bool(detail.get("by_hostd"))
            guard_down = by_hostd and bool(detail.get("guard_down"))
            # Nothing was sent when no try was made, or when hostd refused every try before anything left (`sdk._not_sent`).
            tried = detail.get("attempts") or []
            account = detail.get("message") or str(exc)
            proxy_down = by_hostd and bool(detail.get("proxy_down"))
            raise ModelUnavailable(
                f"the call to {self.provider}/{model} did not complete: {account}"
                + (" (the vault's proxy did not answer, so nothing was sent)" if proxy_down else ""),
                status=status, retry_after_s=wait,
                human=provider_error_line(
                    model, self.provider, status=status, retry_after_s=wait,
                    said=provider_said(str(account)) if self.quotes_endpoint else "",
                    silent_s=detail.get("idle_s") or first_token_s, on_machine=self.on_machine, by_hostd=by_hostd, guard_down=guard_down,
                    not_sent=bool(detail.get("not_sent")), model_only=not by_hostd and refusal_mod.about_the_model(status, str(account)),
                    host_only=not by_hostd and refusal_mod.about_the_host(status, str(account)), proxy_down=proxy_down),
                spoke=bool(detail.get("spoke")), partial=str(detail.get("partial") or ""),
                attempts=detail.get("attempts") if isinstance(detail.get("attempts"), list)
                else None, by_hostd=by_hostd, guard_down=guard_down, before_send=not tried or bool(detail.get("not_sent")), account=str(account),
                unreached=detail.get("unreached"), proxy_down=proxy_down) from None

        refused = [name for name in answer.get("refused") or () if name in THINK_FIELDS]
        if refused:
            _refused(self.provider, model, refused)
        return ChatResult(
            text=str(answer.get("text") or ""),
            model=str(answer.get("model") or model),
            provider=self.provider,
            tokens_in=int(answer.get("tokens_in") or 0),
            cached_in=int(answer.get("cached_in") or 0),
            tokens_out=int(answer.get("tokens_out") or 0),
            latency_ms=int(answer.get("latency_ms") or 0),
            tool_calls=_parse_tool_calls(answer.get("tool_calls")),
            thinking=str(answer.get("thinking") or ""),
            reasoning=tuple(p for p in answer.get("reasoning") or () if isinstance(p, dict)),
            status="truncated" if answer.get("finish_reason") == "length" else "ok",
            metered=self.metered,
            on_machine=self.on_machine,
            timings={**({"attempts": answer["attempts"]} if isinstance(answer.get("attempts"), list) and answer["attempts"] else {}),
                     **({"ttft_ms": answer["ttft_ms"]} if isinstance(answer.get("ttft_ms"), int) else {}),
                     # NOT 0 TOKENS: the provider sent no usage, so what the call read is unknown, and a receipt must not count it as a cold miss.
                     **({"usage_reported": False} if answer.get("usage_reported") is False else {}),
                     **({"thought_tokens": answer["thought_tokens"]} if "thought_tokens" in answer else {}),
                     # WHAT THINKING WAS ASKED FOR AND WHAT WENT: `sent` is None when no field reached the model (unmapped, or refused).
                     **({"effort": {"asked": asked, "sent": None if refused or not fields else asked}} if asked else {})},
        )


def client_for_role(role: str, *, base_url: str | None = None, enrolled: bool | None = None, contained: bool = False,
                    budget_remaining_usd: float | None = None, resolved: resolve_mod.Resolved | None = None) -> tuple[ModelClient, str]:
    """`(client, model)` for the head of `resolve(role)`; pass `resolved` to reuse one answer.

    Raises `ModelUnavailable` or `NotAdmitted`; no fallback. A local member is built `contained` for every
    role but chat, since those roles read attacker-influenced text."""
    if role not in resolve_mod.ROLES:
        raise ValueError(f"no such model role {role!r}; the roles are {resolve_mod.ROLES}")
    got = resolved if resolved is not None else resolve_mod.resolve(role)
    if not got.members:
        raise ModelUnavailable(got.why)
    provider, model = got.members[0]
    local = provider == roles_mod.LOCAL_PROVIDER_SLUG and role != "chat"
    client = client_for(role, base_url=base_url, provider=provider, model=model, enrolled=enrolled,
                        contained=contained or local, budget_remaining_usd=budget_remaining_usd)
    if got.rule == resolve_mod.RULE_AUTO and isinstance(client, ProviderClient):
        client.pick = f"{role}:auto"
    return client, model


def client_for(role: str = "chat", *, base_url: str | None = None,
               provider: str | None = None, model: str = "", enrolled: bool | None = None,
               contained: bool = False,
               budget_remaining_usd: float | None = None) -> ModelClient:
    """The one place the product gets a model client. With no `provider`, `role` decides (`client_for_role`).
    `contained=True` asks the admission gate to refuse any endpoint off this machine.
    """
    if provider is None:
        try:
            return client_for_role(role, base_url=base_url, enrolled=enrolled, contained=contained,
                                   budget_remaining_usd=budget_remaining_usd)[0]
        except (ValueError, ModelUnavailable):
            raise
        except Exception as exc:                                          # noqa: BLE001
            raise ModelUnavailable(str(exc)) from None

    # Deferred: a module-level import of `core.security.admission` would grow the import cycle.
    from core.security.admission import (NotAdmitted, assert_provider_admitted, declared_free, model_on_machine_here,
                                         needs_a_key, on_machine_here)

    # Only when a key can matter: an on-machine endpoint needs none, and the custodian being down must not
    # refuse it.
    if not contained and enrolled is None and needs_a_key(provider, base_url):
        # Ask the custodian first: `enrolled=None` would read this process's own (empty in a container) vault.
        enrolled, reason = _enrolled_through_credentials(provider)
        if enrolled is None and (runtime.in_container() or runtime.service_role()):
            # A container has no local fallback: `reason` says why, not that the owner has no key.
            raise NotAdmitted(
                f"{provider!r} cannot be admitted from here: {reason}, and this process "
                f"holds no vault of its own to ask. Nothing is being guessed at.")

    # The gate runs before a client exists, so a refusal never surfaces inside a caller's retry loop.
    _row, endpoint = assert_provider_admitted(provider, model=model, base_url=base_url,
                                              local_only=contained, enrolled=enrolled,
                                              budget_remaining_usd=budget_remaining_usd)
    # `metered` comes from the store's admitted endpoint, not hostd's reply. Where the call ran follows the
    # model, so a cloud model relayed by local Ollama never "stayed".
    on_machine = on_machine_here(provider, endpoint)
    client = ProviderClient(provider, base_url=endpoint, local_only=contained,
                            budget_remaining_usd=budget_remaining_usd,
                            metered=not on_machine and not declared_free(provider, endpoint),
                            on_machine=model_on_machine_here(provider, model, endpoint))
    client.pick = role
    return client


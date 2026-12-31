"""How core makes a model call: the provider SDKs, pointed at hostd, which puts the vault's key on the call.

- The credential (the turn's capability) is passed, never found: SDKs fall back to `*_API_KEY` env vars.
- Spend settles from the SDK's usage under hostd's `X-OA-Reservation` row; a failed call is not settled, and a
  cut stream or missing usage stays at its estimate (the over-counting side).
- Every call is named (`SPAN_HEADER`). A retry needs a `RETRYABLE` status naming a wait within
  `MAX_RETRY_AFTER_S` and the budget.
"""

from __future__ import annotations

import contextlib
import logging
import math
import re
import time

import anthropic
import httpx2
import openai

from core import runtime
from core.clients import hostd as hostd_client
from core.config import wire
from core.inference import cut as cut_mod
from core.inference import proxy_refusal
from core.types import new_id
from core.util import hops
from core.util.redact import redact

_log = logging.getLogger(__name__)

#: Looked up at each call, so a test can collect the waits instead of taking them.
sleep = time.sleep
RESERVATION_HEADER = "X-OA-Reservation"
#: The id of this model call, sent to hostd only: its forward record and custody row name it.
SPAN_HEADER = "X-OA-Span"
#: How long this call waits for its first word (`WAIT_HEADER`; hostd defaults to 120 s), capped at `timeout_s`
#: and `wire.FIRST_WORD_WAIT_CEILING_S` so both sides give up at the same mark.
WAIT_HEADER = "X-OA-Wait-S"
#: Which role made the call, and `:auto` when no owner setting named the model (`hostd/routes/forward.PICK_HEADER`): read for hostd's chosen-models note only.
PICK_HEADER = "X-OA-Pick"
#: What hostd sets on a refusal it made itself (`hostd/routes/forward.REFUSED_BY_HEADER`); the provider's own answers never carry it.
REFUSED_BY_HEADER = "X-OA-Refused-By"
#: The most of a cut answer's words kept on the failure (`call`'s `partial`): what the owner saw on screen, so it is not lost with the stream.
PARTIAL_KEPT_CHARS = 20_000
#: Set with it when the refusal is hostd's "the sentinel cannot be asked" (`hostd/routes/forward.GUARD_DOWN_HEADER`): the guard is away, nothing is wrong with the model or its key.
GUARD_DOWN_HEADER = "X-OA-Guard-Down"
#: What hostd adds to its "could not be reached" 502 when the call never left (`hostd/routes/forward.NOT_SENT_HEADER`); the only word that makes a 502 unsent.
NOT_SENT_HEADER = "X-OA-Not-Sent"
CONNECT_S = 10.0
#: The longest single wait a provider's "come back in N s" is honoured for; more fails the call, for the chain to act on.
MAX_RETRY_AFTER_S = 20.0
MAX_ATTEMPTS = 4
RETRYABLE = frozenset({408, 409, 429, 500, 502, 503, 504})
#: An SDK's own errors, and the transport's, which a body being streamed raises without the SDK wrapping them.
FAILURES = (anthropic.APIError, openai.APIError, httpx2.HTTPError)
_TIMEOUTS = (anthropic.APITimeoutError, openai.APITimeoutError, httpx2.TimeoutException)


class Slow(Exception):
    """Nothing arrived by the first-token deadline."""


class Deadline:
    """`core/runtime.first_token_s` for one call, retries included: no read waits past it until a word,
    thought or tool-call piece arrives; then `timeout_s`. Capped at `wire.FIRST_WORD_WAIT_CEILING_S`, where
    hostd would cut it."""

    def __init__(self, first_token_s: float | None, timeout_s: float, idle_s: float | None = None) -> None:
        self.seconds = min(float(first_token_s), wire.FIRST_WORD_WAIT_CEILING_S) if first_token_s else None
        #: The idle watchdog (`runtime.stream_idle_s`): after the first word, no read waits longer than this.
        self.idle_s = float(idle_s) if idle_s else runtime.stream_idle_s()
        self.at = time.monotonic() + self.seconds if self.seconds else None
        self.timeout_s = float(timeout_s)
        self.heard = self.at is None
        #: Seconds from the first request to the first word, a thought or a piece of a tool call: what the owner waited before anything arrived. None until one does.
        self.first_word_s: float | None = None
        self._began = time.monotonic()

    def expired(self) -> bool:
        return not self.heard and time.monotonic() >= self.at - 0.05

    def went_quiet(self) -> bool:
        """A stream that had begun (a word arrived) and then said nothing for `idle_s`: the watchdog's cut, not a first-word stall."""
        return self.first_word_s is not None

    def _read_s(self) -> float:
        if self.heard:
            return min(self.timeout_s, self.idle_s) if self.first_word_s is not None else self.timeout_s
        return min(self.timeout_s, max(self.at - time.monotonic(), 0.05))

    def timeout(self) -> httpx2.Timeout:
        if self.expired():
            raise Slow
        return httpx2.Timeout(self.timeout_s, connect=CONNECT_S, read=self._read_s())

    def watch(self, response: httpx2.Response, *, word: bool = False) -> None:
        """On every frame of an open response: the next read waits what the deadline has left (httpx2 reads the
        request's timeout dict before each read)."""
        if word and self.first_word_s is None:
            self.first_word_s = time.monotonic() - self._began
        self.heard = self.heard or word
        if self.expired():
            raise Slow
        response.request.extensions["timeout"]["read"] = self._read_s()


def image_note(content: object, count: int, why: str) -> str:
    """`content` and a line saying `count` images the owner sent here are `why`: what a model is told in place of an image it is not sent."""
    said = f"[The owner sent {count} image{'s' if count > 1 else ''} here that {'are' if count > 1 else 'is'} {why}.]"
    return f"{content}\n\n{said}" if content else said


def images_sent(message: dict) -> tuple[list[dict], object]:
    """A message's images that carry their bytes (`core.sessions.images.inlined`) and its content, with a line for each that does not.
    An image still an id was never inlined (a call outside the turn's own): the model is told of it, and the wire neither sends nor fails on it."""
    images = message.get("images") or ()
    held = [i for i in images if isinstance(i, dict) and i.get("media_type") and i.get("data")]
    content = message.get("content")
    return held, (image_note(content, len(images) - len(held), "not in this call") if len(held) < len(images) else content)


def _transport() -> httpx2.BaseTransport:
    """The way to hostd when no hop directory says otherwise. A function, so a test can put a fake hostd here."""
    return httpx2.HTTPTransport()


def reservation_of(response) -> int | None:
    try:
        return int(response.headers[RESERVATION_HEADER])
    except (KeyError, ValueError):
        return None


#: A 400 that says this about thinking refuses the thinking field even when it names none ("does not support thinking").
_ABOUT_THINKING = re.compile(r"think|reasoning|effort", re.IGNORECASE)


def unless_refused(send, payload: dict, speculative, thinking=()):
    """`send(payload)`, again without each speculative field a provider's 400 names, or its `thinking` fields (the wire's, `hostd/wire_shape.py`
    `_THINK`) when it speaks of thinking (`_ABOUT_THINKING`); the answer's `refused` lists them. Never on hostd's own 400 (`REFUSED_BY_HEADER`):
    that is a product regression, logged and raised."""
    dropped: list[str] = []
    while True:
        try:
            answer = send(payload)
            return {**answer, "refused": dropped} if dropped else answer
        except FAILURES as exc:
            named = [name for name in speculative if name in payload and name.lower() in str(exc).lower()]
            if not named and _ABOUT_THINKING.search(str(exc).replace(str(payload.get("model") or ""), "")):     # a model named `…-thinking` says nothing
                named = [name for name in thinking if name in payload]
            if getattr(exc, "status_code", None) == 400 and _by_hostd(exc):
                _log.error("hostd refused the shape of a request core built (fields named: %s); hostd/wire_shape.py and core disagree",
                           ", ".join(named) or "none of the optional ones")
                raise
            if getattr(exc, "status_code", None) != 400 or not named:
                raise
            dropped += named
            payload = {k: v for k, v in payload.items() if k not in named}


_RETRY_AT = re.compile(r'"retryAtMs"\s*:\s*(\d+(?:\.\d+)?)')


def _hint(raw: str) -> float | None:
    """Seconds until a router's body says to come back: no `Retry-After`, but `retryAtMs`, an epoch in ms, at any depth."""
    found = _RETRY_AT.search(raw)
    return max(float(found[1]) / 1000.0 - time.time(), 0.0) if found else None


def _by_hostd(exc) -> bool:
    """True when hostd refused the call itself (a lapsed capability, the gate) and not the provider whose answer it relays."""
    try:
        return exc.response.headers.get(REFUSED_BY_HEADER) == "hostd"
    except AttributeError:
        return False


def _guard_down(exc) -> bool:
    """True when hostd refused because the sentinel could not be asked about this turn's capability, which no other model would fix."""
    try:
        return _by_hostd(exc) and exc.response.headers.get(GUARD_DOWN_HEADER) == "1"
    except AttributeError:
        return False


def _not_sent(exc) -> bool:
    """True when hostd refused the call and says it never left: its own 401, 402, 403 and 429 are decided before anything is sent, its 502 only on its
    own word (`NOT_SENT_HEADER`), since a failed send other than a connection that never opened may have been billed."""
    try:
        return _by_hostd(exc) and (exc.response.status_code != 502 or exc.response.headers.get(NOT_SENT_HEADER) == "1")
    except AttributeError:
        return False


def _unreached(exc) -> dict | None:
    """`{host, port}` when hostd says the vault's proxy refused the endpoint (`proxy_refusal.HEADER`): for the owner's screens, never the model's line."""
    try:
        return proxy_refusal.parse(exc.response.headers.get(proxy_refusal.HEADER)) if _by_hostd(exc) and exc.response.status_code == 502 else None
    except AttributeError:
        return None


def _proxy_down(exc) -> bool:
    """True when hostd says the vault's proxy itself did not take the connection (`proxy_refusal.DOWN_HEADER`): the call never left, and the model's own server is not what failed."""
    try:
        return _by_hostd(exc) and exc.response.status_code == 502 and exc.response.headers.get(proxy_refusal.DOWN_HEADER) == "1"
    except AttributeError:
        return False


def _described(exc, deadline: Deadline, presented: dict) -> tuple[int | None, float | None, str, bool]:
    """`(status, asked, said, slow)`. `presented` is the credential this call sent, struck from what is quoted."""
    if isinstance(exc, Slow) or (isinstance(exc, _TIMEOUTS) and deadline.expired()):
        return None, None, f"the provider sent nothing for {round(deadline.seconds or 0)} s", True
    if isinstance(exc, _TIMEOUTS) and deadline.went_quiet():
        return None, None, f"the provider went quiet for {round(deadline.idle_s)} s mid-answer", True
    status = getattr(exc, "status_code", None)
    if status is None or status < 300:     # no HTTP error, or an `error` event inside a stream that began with a 200
        code = exc.body.get("code") if isinstance(getattr(exc, "body", None), dict) else None
        said = f"the provider did not answer: {redact(str(exc), presented)}"
        return (code if isinstance(code, int) else None), None, said, False
    try:
        raw = exc.response.text
    except (httpx2.StreamError, AttributeError):
        raw = str(exc)
    try:
        asked = float(exc.response.headers["retry-after"])
    except (KeyError, ValueError, AttributeError):
        asked = _hint(raw)
    return status, asked, f"the provider answered {status}: {redact(raw, presented)[:1000]}", False


def settle(http: httpx2.Client, bearer: str, reservation: int, usage: dict) -> None:
    """Isolated: a ledger that will not take it must not fail a turn that succeeded; the row stays at its estimate."""
    try:
        http.post(f"{hostd_client.base_url()}/v1/spend/settle", headers={"Authorization": f"Bearer {bearer}"},
                  json={"reservation": reservation, **usage}).raise_for_status()
    except httpx2.HTTPError as exc:
        _log.error("settling reservation %s failed: %s", reservation, exc)


def _cut_answer(streamed: list[str]) -> dict:
    """What a call the owner's Stop cut returns: the words streamed so far and no tool call, finished as `stopped`, with no reservation and no usage (nothing was reported, so the
    reservation stays at its estimate, as for a stream that was ended mid-answer)."""
    return {"text": "".join(streamed), "thinking": "", "model": "", "tokens_in": 0, "tokens_out": 0, "cached_in": 0, "tool_calls": [], "finish_reason": "stopped",
            "reservation": None, "usage_reported": False, "usage": None}


def call(run, *, timeout_s: float, first_token_s: float | None, on_delta, wait_budget_s: float, span: str = "", cuttable: str = "", pick: str = "") -> dict:
    """One call through a dialect's `run(http, bearer, deadline, emit)`. `span` names it to hostd;
    `cuttable` is the run whose stop cuts it (`core/inference/cut`), returning `stopped`.

    Returns the answer dict; raises `HostdRefused` with `detail` (`http_status`, `retry_after_s`, `attempts`,
    `spoke`, `partial`, `slow`, `by_hostd`, `guard_down`, `not_sent`: every try unsent, `proxy_down`: the vault's proxy did not take the connection, and every try was unsent). A stream that spoke is never
    retried."""
    bearer = hostd_client.bearer()
    deadline = Deadline(first_token_s, timeout_s)
    spoke = False

    streamed: list[str] = []

    def emit(channel: str, text: str) -> None:
        nonlocal spoke
        spoke = spoke or channel != "thinking"
        if channel == "answer" and sum(map(len, streamed)) < PARTIAL_KEPT_CHARS:
            streamed.append(text)
        on_delta(channel, text)

    attempts: list[dict] = []
    unsent_retried, all_unsent = False, True
    budget = max(float(wait_budget_s), 0.0)
    started = time.perf_counter()
    named = {SPAN_HEADER: span or new_id(), **({PICK_HEADER: pick} if pick else {}), **({WAIT_HEADER: str(math.ceil(min(deadline.seconds, deadline.timeout_s)))} if deadline.seconds else {})}
    with (cut_mod.watched(cuttable) if cuttable else contextlib.nullcontext()) as flight, \
            httpx2.Client(transport=_transport(), mounts=hops.httpx2_mounts(), trust_env=False, headers=named,
                          event_hooks={"request": [flight.hook]} if flight is not None else {}) as http:
        for attempt in range(MAX_ATTEMPTS):
            try:
                answer = run(http, bearer, deadline, emit if on_delta is not None else None)
                break
            except (Slow, *FAILURES) as exc:
                if flight is not None and flight.stopped:
                    answer = _cut_answer(streamed)                              # THE OWNER'S STOP shut the connection: that is what the error is, and nobody is asked again
                    break
                status, asked, said, slow = _described(exc, deadline, {"Authorization": f"Bearer {bearer}"})
                again = (not spoke and attempt < MAX_ATTEMPTS - 1 and status in RETRYABLE
                         and asked is not None and asked <= min(MAX_RETRY_AFTER_S, budget))
                # A CONNECTION THAT NEVER OPENED sent nothing and billed nothing (hostd's word, `_not_sent`): asked again once, at once. A proxy
                # that refused the host (`_unreached`) would refuse it again.
                unsent = status == 502 and _not_sent(exc) and _unreached(exc) is None
                at_once = unsent and not again and not unsent_retried and attempt < MAX_ATTEMPTS - 1
                if at_once:
                    again, asked, unsent_retried = True, 0.0, True
                all_unsent = all_unsent and _not_sent(exc)
                attempts.append({"status": status, "waited_s": round(asked, 1) if again else 0.0})
                if not again:
                    raise hostd_client.HostdRefused(said, status=status or 0, detail={
                        "message": said, "http_status": status, "retry_after_s": asked, "attempts": attempts,
                        "spoke": spoke, "partial": "".join(streamed)[:PARTIAL_KEPT_CHARS], "slow": slow,
                        **({"idle_s": deadline.idle_s} if slow and deadline.went_quiet() else {}), "by_hostd": _by_hostd(exc),
                        "guard_down": _guard_down(exc), "not_sent": all_unsent, "unreached": _unreached(exc),
                        # "NOTHING WAS SENT" IS A FACT ABOUT EVERY TRY, not the last: a provider's 429 that was waited out and then a proxy that did not answer sent a request.
                        "proxy_down": all_unsent and _proxy_down(exc)}) from None
                budget -= asked
                if not at_once:
                    sleep(asked)
        reservation, usage = answer.pop("reservation", None), answer.pop("usage", None)   # a listing bills nothing
        if reservation is not None and usage is not None:
            settle(http, bearer, reservation, usage)
    return {**answer, "attempts": attempts, "latency_ms": int((time.perf_counter() - started) * 1000),
            **({} if deadline.first_word_s is None else {"ttft_ms": round(deadline.first_word_s * 1000)})}


def unbilled(run, *, timeout_s: float) -> dict:
    """`call` for a non-turn request (a listing, an embedding): no first-word deadline, no rate-limit wait."""
    try:
        return call(run, timeout_s=timeout_s, first_token_s=None, on_delta=None, wait_budget_s=0.0)
    except hostd_client.HostdRefused as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        if "http_status" in detail and detail["http_status"] is None:     # no HTTP answer: the transport to hostd failed
            raise hostd_client.HostdUnavailable(
                f"hostd is not reachable at {hostd_client.base_url()} ({exc}). The vault service (hostd) is not "
                "answering — restart it.") from None
        raise

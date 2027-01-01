"""The chain: `models.chain` is an ordered list of `<slug>/<model>`; a call asks the first member not
cooling and falls through on a failure another model could fix, one pass per call. A pick is a one-member
chain with no fallback. Nothing here picks a model outside the list it was handed."""

from __future__ import annotations

import copy
import json
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Collection
from dataclasses import dataclass, replace

from core import runtime as runtime_mod
from core.compaction.domain import units
from core.inference import attempt as attempt_mod
from core.inference import cold as cold_mod
from core.inference.attempt import POOL_SENTENCE, pool_exhausted_line
from core.inference.model import (MAX_RETRY_AFTER_S, SLOW, ChatResult, ModelUnavailable,
                             TURN_MAX_RETRY_AFTER_S, prefill_allowance_s, provider_error_line)
from core.security import metered as metered_mod
from core.types import PASSED_OVER_STATUS, SENT_STATUS, Event, new_id, now_ms
from core.inference import proxy_refusal
from core.inference import refusal as refusal_mod
from core.inference import router as router_mod
from core.inference import resolve as resolve_mod
from core.inference import window as window_mod

__all__ = ["Member", "spell", "parse", "health", "provider_trouble", "mark_failed", "mark_ok", "classify", "SIGN_IN_EXPIRED", "sign_in_expired_say",
           "ChainClient", "FALLBACK_NOTE", "Stopped", "exhausted_line", "exhausted_say", "pool_exhausted_line", "skip_events",
           "stamp_answering", "status_of", "describe", "asked_first", "members_of", "chain_for_resume", "skip_status"]

#: Seconds a member that failed without a retry hint is left alone, when another member can answer meanwhile.
COOLDOWN_S = 60.0
#: Seconds a member the router cannot serve at all (404, or a 503 naming no upstream or key) is left alone.
DEAD_S = 3600.0
#: Reasons a tight per-call deadline can manufacture on a healthy member; a `marks_budget_failures=False`
#: chain (a `sibling()`, a background job's) keeps them out of the shared `model_health`.
_BUDGET_REASONS = frozenset({"timed out", "slow"})
#: The words in a 503's body that mean "nothing behind this name", not "busy".
_NO_UPSTREAM = re.compile(r"no (upstream|provider|key|api key|route|endpoint)|not configured",
                          re.IGNORECASE)
#: The persona's per-turn line (`core/agent/context/persona.this_turn`), rewritten for the member about to answer.
_TURN_LINE = re.compile(r"^This turn runs on .*$", re.MULTILINE)
#: Seconds a rate-limit wait sleeps before reading `stopped` again, so a stop is heard within it.
_SLICE_S = 1.0


class Stopped(ModelUnavailable):
    """The run was stopped between attempts. A `ModelUnavailable` so the critic and summariser degrade; the
    loop ends the run `cancelled`."""


@dataclass(frozen=True)
class Member:
    slug: str
    model: str

    @property
    def name(self) -> str:
        return f"{self.slug}/{self.model}"


def spell(slug: str, model: str) -> str:
    return f"{slug}/{model}"


def parse(value) -> Member | None:
    text = str(value or "").strip()
    slug, _, model = text.partition("/")
    return Member(slug, model) if slug and model else None


def health(conn: sqlite3.Connection | None) -> dict[str, dict]:
    """Every `model_health` row by `<slug>/<model>`; empty when the table cannot be read (a chain with
    nothing cooling, never a dead turn)."""
    if conn is None:
        return {}
    try:
        rows = conn.execute("SELECT * FROM model_health").fetchall()
    except sqlite3.Error:
        return {}
    return {str(r["model"]): dict(r) for r in rows}


#: `classify`'s reason for a call hostd refused because the sentinel could not be asked about the turn's capability.
GUARD_DOWN = "the guard is down"
#: A provider whose sign-in expired and could not be renewed (a hosted gateway answers it as a 500): ended on its own line, never fallen through.
SIGN_IN_EXPIRED = "sign-in expired"
_EXPIRED = re.compile(r"(?:oauth|sign-?in|session|login|refresh token)\b[^.]{0,40}\b(?:expired|could not be refreshed)", re.IGNORECASE)


def sign_in_expired_say(member: "Member") -> str:
    """The owner's line for `SIGN_IN_EXPIRED`: which model, and where to sign in again."""
    return (f"{member.name}'s sign-in has expired, so it did not answer and no other model answered in its place. "
            "Sign in again in Settings › Models.")


def classify(status: int | str | None, message: str, *, by_hostd: bool = False, guard_down: bool = False) -> tuple[str, bool, bool]:
    """`(reason, fall_through, dead)` for one failed call; `message` is the provider's own words.

    `fall_through` False: another model would not fix it (malformed request, window overflow). A refused key
    falls through to another provider (`refusal`); a 403 about one model is `dead` for it alone. `by_hostd`
    and `guard_down` blame no key or model: they end the turn and mark nothing. `dead` is the hour mark."""
    text = message or ""
    if guard_down:
        return GUARD_DOWN, False, False
    if isinstance(status, int) and not by_hostd and _EXPIRED.search(text):
        return SIGN_IN_EXPIRED, False, False
    if status == SLOW:
        return "slow", True, False
    if status == 429:
        return "rate-limited", True, False
    if status == 404:
        return "dead (404)", True, True
    if status == 503 and _NO_UPSTREAM.search(text):
        return "dead (503)", True, True
    if status in (408,) or (status is None and "timed out" in text.lower()):
        return "timed out", True, False
    if status is None or (status == 502 and by_hostd):
        # NO REPLY AT ALL, or hostd's own "could not be reached" for the call it made: the provider is not there, which is not a provider that is busy or failing.
        return "unreachable", True, False
    if status == 409 or status >= 500:
        return f"failing ({status})", True, False
    if status in (401, 403) and not by_hostd:
        if refusal_mod.about_the_model(status, text):
            return refusal_mod.NO_ACCESS, True, True          # stays true until the owner acts at the provider: the hour a 404 gets, on that model alone
        if refusal_mod.about_the_host(status, text):
            return refusal_mod.HOST_REFUSED, True, False      # the endpoint will not answer this machine's host: no key is blamed
        return refusal_mod.KEY_REFUSED, True, False
    return f"refused ({status})", False, False


def mark_failed(conn, member: Member, *, reason: str, dead: bool,
                retry_after_s: float | None, line: str, now: int | None = None) -> int:
    """Write the member's cooldown and return `unavailable_until_ms`: the provider's own wait, else
    `COOLDOWN_S`, a dead member `DEAD_S`. Never raises."""
    now = now_ms() if now is None else now
    wait = DEAD_S if dead else (retry_after_s if retry_after_s is not None else COOLDOWN_S)
    until = now + int(max(float(wait), 0.0) * 1000)
    try:
        with conn:
            conn.execute(
                "INSERT INTO model_health (model, unavailable_until_ms, reason, last_error) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(model) DO UPDATE SET "
                "unavailable_until_ms = excluded.unavailable_until_ms, "
                "reason = excluded.reason, last_error = excluded.last_error",
                (member.name, until, reason, line[:300]))
    except (sqlite3.Error, AttributeError):
        pass
    return until


def mark_ok(conn, member: Member, *, now: int | None = None) -> None:
    """Clear the member's cooldown and stamp `last_ok_ms`; `last_error` stays. The provider accepted a call, so a refusal
    mark on any of its models goes too. Never raises."""
    now = now_ms() if now is None else now
    refusal_mod.clear(conn, member.slug)
    try:
        with conn:
            conn.execute(
                "INSERT INTO model_health (model, unavailable_until_ms, last_ok_ms) "
                "VALUES (?, NULL, ?) ON CONFLICT(model) DO UPDATE SET "
                "unavailable_until_ms = NULL, reason = NULL, last_ok_ms = excluded.last_ok_ms",
                (member.name, now))
    except (sqlite3.Error, AttributeError):
        pass


def _wait(ms: int) -> str:
    """A wait as a person reads it (`58 s`, `4 min`, `2 h`), rounded up so "retry in" is never too soon."""
    seconds = -(-ms // 1000)
    if seconds < 90:
        return f"{seconds} s"
    if seconds < 90 * 60:
        return f"{-(-seconds // 60)} min"
    return f"{-(-seconds // 3600)} h"


def _state(reason: str, until: int | None, now: int) -> str:
    """`rate-limited, retry in 58 s`, or the bare reason once the wait is over. Relative, never a
    clock: the room runs on UTC and the owner does not."""
    return f"{reason}, retry in {_wait(until - now)}" if until and until > now else reason


#: A member's reason while the vault does not answer: not available, and not a missing key. `core/api/v1/ops.py` reads it.
KEY_NOT_KNOWN = "the vault could not say whether it holds this provider's key"


def _endpoint_refusal(member: Member) -> str | None:
    """Why the turn would skip this member before asking it, or None. The loop's `client_for` gate minus the
    money conditions, which a health snapshot cannot know. `local_only` is the chat surface's default."""
    from core.inference.enrolment import _enrolled_through_credentials, no_store_here
    from core.security.admission import NotAdmitted, assert_endpoint_admitted, needs_a_key
    enrolled, _why = _enrolled_through_credentials(member.slug)
    if enrolled is None and no_store_here() and needs_a_key(member.slug):
        return KEY_NOT_KNOWN
    try:
        assert_endpoint_admitted(member.slug, local_only=False, enrolled=enrolled)
    except NotAdmitted as exc:
        return str(exc)
    return None


def status_of(members, conn, *, now: int | None = None,
              gate: Callable[[Member], str | None] | None = None) -> list[dict]:
    """Each member's health: cooling from `model_health`, reachability from `gate` (None asks nothing).
    A refused member is never available. `last_failed` stays `available` but never `answers_now`."""
    now = now_ms() if now is None else now
    rows = health(conn)
    keyless = refusal_mod.refused(rows, now)
    out, first = [], None
    for member in members:
        row = rows.get(member.name) or {}
        held_off = member.slug in keyless
        until = keyless[member.slug] if held_off else row.get("unavailable_until_ms")
        cooling = held_off or bool(until and until > now)
        refusal = gate(member) if gate is not None else None
        failed = None if cooling else row.get("reason") or None
        if refusal is None and not cooling and failed is None and first is None:
            first = member.name
        out.append({"model": member.name, "available": refusal is None and not cooling,
                    "unavailable_until_ms": until if cooling else None,
                    "reason": refusal or (refusal_mod.KEY_REFUSED if held_off else row.get("reason") if cooling else None),
                    "last_failed": failed,
                    "last_ok_ms": row.get("last_ok_ms"), "last_error": row.get("last_error")})
    for entry in out:
        entry["answers_now"] = entry["model"] == first
    return out


#: Reasons that say a provider is not working, as against busy (`rate-limited`), one model's fault or the
#: key's.
_PROVIDER_DOWN = ("failing", "unreachable", "timed out", "slow", "dead (503)", refusal_mod.HOST_REFUSED)


def provider_trouble(rows: dict[str, dict], slug: str, *, in_use: Collection[str] | None = None) -> dict | None:
    """`{reason, said}` when every asked model of this provider last failed for a provider-level reason, else
    None. One model that answered since is a working provider. `in_use` limits the count to names some role
    still asks, so a model dropped from every role cannot pin the pill."""
    asked = [row for name, row in rows.items() if name.startswith(f"{slug}/") and name != f"{slug}/" and (row.get("reason") or row.get("last_ok_ms"))
             and (in_use is None or name in in_use)]
    if not asked or not all(str(row.get("reason") or "").startswith(_PROVIDER_DOWN) for row in asked):
        return None
    first = asked[0]
    return {"reason": first["reason"], "said": first.get("last_error")}


def _last_try(reason: str) -> str:
    """A failed call's reason as a clause about its last try, in the owner's words: `its last try failed (502)`, `its last try timed out`."""
    failed = re.fullmatch(r"(?:failing|dead) \((\d{3})\)", reason)
    if failed:
        return f"its last try failed ({failed[1]})"
    if reason == refusal_mod.KEY_REFUSED:
        return "its key was refused"
    if reason == refusal_mod.HOST_REFUSED:
        return "the endpoint refused this machine"
    words = {"unreachable": "could not reach it", "timed out": "timed out", "slow": "was too slow"}
    return f"its last try {words.get(reason, reason)}"


def _label(name: str) -> str:
    """The model's own name from `<slug>/<model>`, which is what the pickers print under their provider's heading."""
    return name.partition("/")[2] or name


def _chat_rows(conn, now: int | None) -> list[dict]:
    return status_of([Member(s, m) for s, m in resolve_mod.resolve("chat").members], conn, now=now, gate=_endpoint_refusal)


def _asked_first(rows: list[dict]) -> str | None:
    return next((r["model"] for r in rows if r["available"]), rows[0]["model"] if rows else None)


def asked_first(conn, *, now: int | None = None) -> tuple[str, str] | None:
    """`(slug, model)` of the chat chain's member a turn asks first: the first the gate admits that is not cooling, else the head;
    None for no chain. The composer's image note reads the same rule from `describe`'s `asked_first`."""
    first = _asked_first(_chat_rows(conn, now))
    return (parsed.slug, parsed.model) if first and (parsed := parse(first)) else None


def describe(conn, *, now: int | None = None) -> dict:
    """The chat chain for the picker and the CLI: each member's health and which would answer now. A member
    the gate refuses reads unavailable with the refusal as its reason; the Auto label names the member a turn
    asks first."""
    rows = _chat_rows(conn, now)
    asked = _asked_first(rows)
    first = next((r["model"] for r in rows if r["answers_now"]), None)
    failed = next((r for r in rows if r["available"] and r["last_failed"]), None)
    if not rows:
        note = "no chain is set — add models in Settings → Models"
    elif first is None:
        note = ("every member is cooling down; a turn now ends in one line naming each"
                if all(r["unavailable_until_ms"] for r in rows)
                else "no model answered its last try, so a message asks again; each row says what happened"
                if failed else "no member can answer — each row says why")
    elif failed is not None and rows.index(failed) < next(i for i, r in enumerate(rows) if r["model"] == first):
        note = f"{_label(failed['model'])} is asked first; {_last_try(failed['last_failed'])}, so {_label(first)} answers if it fails again."
    else:
        note = ""
    # THE NAMES A PERSON READS, beside the ids: a screen that cut `<slug>/<model>` itself would name the model one way here and another in the picker (`models.model_words`).
    rows = [{**row, "label": _label(row["model"])} for row in rows]
    return {"chain": rows, "answers_now": first, "asked_first": asked, "answers_now_label": _label(first) if first else None, "first_label": rows[0]["label"] if rows else None, "note": note}


def exhausted_line(tried: list[tuple[Member, str, int | None]], *, now: int) -> str:
    """The chain's account of a turn nobody answered: each member and why, for the trace's Details."""
    parts = [f"{m.model}: {_state(reason, until, now)}" for m, reason, until in tried]
    return "no model in the chain answered — " + " · ".join(parts)


#: Reasons that are waiting on something: a member with a wait still ahead is busy and will be back.
_BUSY = ("slow", "timed out", "rate-limited", "failing", "cooling down")


#: What a fallback member that cannot hold the request is skipped for. Ollama cuts a request to its context and says nothing, so a member's window is checked against our own count before it is sent anything.
TOO_SMALL = "too small for this conversation"
#: Said when the models the chain would have fallen back to could not hold the conversation: the owner's remedy is a shorter one, not another try.
TOO_LONG = "This conversation is too long for the models in the chain. Send /compact to shorten it, then ask again."
TOO_LONG_ELSEWHERE = " This conversation is too long for the other models in the chain: send /compact to shorten it, then ask again."


def exhausted_say(tried: list[tuple[Member, str, int | None]], *, now: int, proxy_down: bool = False, sent: bool = False) -> tuple[str, str]:
    """`(sentence, detail)` for a turn nobody answered. The sentence never names a status, model or seconds,
    so a stored one cannot go stale; only a refused key names its provider, since the owner must go change
    it. `proxy_down` is hostd's word that the vault's proxy did not take the connection for a member: the models are not what failed, and the line and its detail say so.
    `sent` is whether any member was sent the prompt: "nothing was sent" is said of the whole turn only when none was, and a proxy that failed beside a member that was sent is said of
    that attempt alone."""
    small = [r.startswith(TOO_SMALL) for _m, r, _u in tried]
    if any(small) and not all(small):
        # THE MEMBERS THAT WERE ASKED SAY WHAT HAPPENED, and the ones passed over for their size say what to do: a model that was never sent the request is not "busy".
        asked, detail = exhausted_say([t for t, was_small in zip(tried, small, strict=True) if not was_small], now=now, proxy_down=proxy_down, sent=sent)[0], exhausted_line(tried, now=now)
        return asked + TOO_LONG_ELSEWHERE, detail
    many = len(tried) > 1
    which = "Every model" if many else "This model"
    waits = [until - now for _m, reason, until in tried
             if until and until > now and reason.startswith(_BUSY)]
    reasons = [reason for _m, reason, _until in tried]
    if reasons and all(small):
        sentence = TOO_LONG
    elif reasons and all(r == refusal_mod.KEY_REFUSED for r in reasons):
        names = list(dict.fromkeys(refusal_mod.provider_word(m.slug) for m, _r, _u in tried))
        sentence = (f"{' and '.join(names)} refused the key. Replace it in Settings → Models."
                    if len(names) == 1 else
                    f"{' and '.join(names)} refused their keys. Replace them in Settings → Models.")
    elif reasons and all(r == refusal_mod.HOST_REFUSED for r in reasons):
        names = list(dict.fromkeys(refusal_mod.provider_word(m.slug) for m, _r, _u in tried))
        sentence = f"{' and '.join(names)} refused this machine. Settings → Models says why."
    elif waits:
        sentence = f"{which} is busy right now."
    elif proxy_down and not sent and all(r.startswith(("unreachable", attempt_mod.ENDPOINT_DOWN)) for r in reasons):
        sentence = proxy_refusal.down_says()
    elif all(r.startswith(("unreachable", attempt_mod.ENDPOINT_DOWN)) for r in reasons):
        sentence = f"{'No model could be' if many else 'This model could not be'} reached. Check that it is running."
    elif reasons and all(r == refusal_mod.NO_ACCESS for r in reasons):
        sentence = "None of these models are open to your keys." if many else "This model is not open to your key."
    elif all(r.startswith("dead") for r in reasons):
        sentence = ("None of these models are available from their providers." if many
                    else "This model is not available from its provider.")
    elif all(r.startswith(("slow", "timed out")) for r in reasons):
        sentence = f"{which} took too long to answer. Try again."
    else:
        sentence = "No model could answer just now." if many else "This model could not answer just now."
    return sentence, exhausted_line(tried, now=now) + (
        "" if not proxy_down else
        " — the vault's proxy did not answer for one attempt, which opened no connection" if sent else
        " — the vault's proxy did not answer, so no connection opened and nothing was sent")


def _after_the_wait(member: Member, waited_s: float, exc: ModelUnavailable) -> str:
    """The line a picked model's turn ends on when it failed again after the chain waited out its 429."""
    waited = _wait(int(waited_s * 1000))
    if exc.status == 429:
        return (f"{member.model} did not answer: waited {waited} and asked again; "
                f"still rate-limited")
    return (f"{getattr(exc, 'human', '') or exc} (asked again after waiting {waited} on a "
            f"rate limit)")



def _request_tokens(messages: list[dict], kw: dict) -> int:
    """What a call asks of a window: the loop's own count (`units.request_tokens`), the messages and their tool calls, the tool schemas, and the room reserved for the answer."""
    return units.request_tokens(messages, tools=kw.get("tools"), answer=int(kw.get("max_tokens") or 0))


#: The note a fallback member is handed at the end of the request, in place of a rewritten system line.
FALLBACK_NOTE = "[Runtime note: this reply is answered by {model} via {slug}, the next model in the owner's chain; the system prompt names the first.]"


def _fallback_note(messages: list[dict], member: Member) -> list[dict]:
    """The messages with `FALLBACK_NOTE` on the last one, when it is the person's turn or a tool's answer as plain text; unchanged otherwise
    (a request that ends any other way is sent as it is, rather than given a row that would break the roles' order)."""
    last = messages[-1] if messages else None
    if not last or last.get("role") not in ("user", "tool") or not isinstance(last.get("content"), str):
        return messages
    note = FALLBACK_NOTE.format(model=member.model, slug=member.slug)
    return [*messages[:-1], {**last, "content": f"{last['content']}\n\n{note}"}]


class ChainClient:
    """A `ModelClient` over the chain's members, one pass per call.

    A fixable failure (`classify`) before any answer word cools the member, records a `model_skip` and asks
    the next; words on screen are never finished by another model. The silent phase shares one pool
    (`runtime.chain_pool_s`) and ends on `pool_exhausted_line` under `chain_floor_s()`. A 429 is waited out
    at most once per member, charged to `waited_s`. `stopped()` is read before every attempt.

    `members` is `[(Member, client or None, refusal or None)]` from `client_for`; `fallback` False is a pick.
    `model_health` is one table for every chain, minus `_BUDGET_REASONS` when `marks_budget_failures=False`.
    """

    def __init__(self, members, *, conn=None, fallback: bool = True, clock=None,
                 sleep=None, on_wait=None, stopped=None, wait_budget_s: float | None = None,
                 marks_budget_failures: bool = True,
                 turn_line: Callable[..., str] | None = None) -> None:
        self.members = list(members)
        #: `core.agent.context.persona.this_turn_for`, handed in by the loop (the chain sits below `core.agent.context`):
        #: the persona's per-turn line for the member about to answer.
        self._turn_line = turn_line
        self.wait_budget_s = (TURN_MAX_RETRY_AFTER_S if wait_budget_s is None
                              else float(wait_budget_s))
        self.conn = conn
        self.fallback = fallback
        self._clock = clock or now_ms
        self._sleep = sleep
        self.on_wait = on_wait
        self.stopped = stopped
        first = next((m for m, client, _ in self.members if client is not None), None)
        first = first or (self.members[0][0] if self.members else Member("", ""))
        self.provider = first.slug
        self.answering = first
        #: The wire's id for the model that answered last, from its own response.
        self.answered_as: str | None = None
        self.waited_s = 0.0
        self._skips: list[dict] = []
        #: Every member the LAST call sent the prompt to, whatever came of it: asked once even when a rate limit was waited out and it was asked again.
        self._asked: list[Member] = []
        #: Whether ANY try of the last call left for an endpoint, a try waited out and tried again included (`prompt_left`).
        self._left = False
        self._turn_lines: dict[str, str] = {}
        #: A member the gate refused is recorded once per turn, not on every call.
        self._noted: set[str] = set()
        self._down = attempt_mod.Down()   # strikes last the turn, not one call
        #: Set only on a `sibling()`: the wall its caller can spring from another thread.
        self._wall: threading.Event | None = None
        #: False writes no `_BUDGET_REASONS` into the shared `model_health`.
        self._marks_budget_failures = marks_budget_failures

    def sibling(self) -> "ChainClient":
        """A private chain for a side call (the critic) that must never speak as the run: its own answering
        state, skips, client copies and sqlite handle. `model_health` is shared except `_BUDGET_REASONS`.
        `stopped` is the sibling's own `wall_out()`; there is no wait budget."""
        wall = threading.Event()
        child = ChainClient(
            [(m, copy.copy(c) if c is not None else None, why) for m, c, why in self.members],
            conn=_private_handle(self.conn), fallback=self.fallback, clock=self._clock,
            sleep=self._sleep, wait_budget_s=0.0, stopped=wall.is_set, marks_budget_failures=False,
            turn_line=self._turn_line)
        child._wall = wall
        return child

    def on_machine_of(self, member: Member) -> bool | None:
        """Whether `member` is on this machine, as its client measured its endpoint when it was built; None when it has no client or its client does not say."""
        for held, client, _why in self.members:
            if held == member and client is not None:
                said = getattr(client, "on_machine", None)
                return said if isinstance(said, bool) else None
        return None

    def answering_on_machine(self) -> bool | None:
        """`on_machine_of` the member that answers (the one that answered last, else the first)."""
        return self.on_machine_of(self.answering)

    def reached_on_machine(self) -> bool | None:
        """Where the last call's prompt went: True only when every member sent the prompt is on this machine,
        False if one is not, None if one was unmeasured. A passed-over member counts for nothing; with no
        member sent, it falls back to the answering member's."""
        if not self._asked:
            return self.answering_on_machine()
        said = [self.on_machine_of(member) for member in self._asked]
        if any(measure is False for measure in said):
            return False
        return None if any(measure is None for measure in said) else True

    def prompt_left(self) -> bool:
        """Whether the last call sent the prompt to any member, whatever came of it: false only when every member was passed over or failed before the wire."""
        return self._left

    def wall_out(self) -> None:
        """Mark this sibling as reaped by its caller's deadline: `stopped()` now reads True, so no further
        member is asked. A no-op on a chain that is not a `sibling()`."""
        if self._wall is not None:
            self._wall.set()

    def drain(self) -> list[dict]:
        out, self._skips = self._skips, []
        return out

    def _skip(self, member: Member, *, status, reason: str, until: int | None,
              attempts=(), latency_ms: int = 0, sent: bool = False) -> None:
        self._skips.append({"member": member, "status": status, "reason": reason,
                            "unavailable_until": until, "attempts": list(attempts or []),
                            "latency_ms": int(latency_ms), "sent": sent})

    def _for(self, member: Member, messages: list[dict]) -> list[dict]:
        """The messages with the persona's per-turn line naming this member. The system prompt stays fixed on
        a fallback (cached prefix); a later member learns its name from `_fallback_note` at the end."""
        if self.fallback and member != next((m for m, client, _ in self.members if client is not None), member):
            return _fallback_note(messages, member)
        head = messages[0] if messages else None
        if not head or head.get("role") != "system" or not isinstance(head.get("content"), str) \
                or not _TURN_LINE.search(head["content"]):
            return messages
        line = self._turn_lines.get(member.name)
        if line is None:
            try:
                line = self._turn_line(member.slug, member.model) if self._turn_line else ""
            except Exception:                                             # noqa: BLE001
                line = ""
            self._turn_lines[member.name] = line
        if not line:
            return messages
        return [{**head, "content": _TURN_LINE.sub(lambda _m: line, head["content"], count=1)},
                *messages[1:]]

    @staticmethod
    def _too_small(member: Member, messages: list[dict], kw: dict) -> str:
        """Why this member is not sent the request: its window (what `core.inference.window` knows) is smaller than our count of it, or "" when it fits or the window is not known. The loop
        measured the request against the model it chose (`AgentLoop._cannot_fit`); a member the chain falls back to can hold less than that one."""
        window = window_mod.window_for(member.model, provider=member.slug)
        need = _request_tokens(messages, kw)
        return f"{TOO_SMALL} (about {need:,} tokens against its {window:,})" if window and need > window else ""

    def chat(self, messages: list[dict], *, model: str = "", **kw) -> ChatResult:
        now = self._clock()
        cooling = health(self.conn) if self.fallback else {}
        keyless = refusal_mod.refused(cooling, now)
        tried: list[tuple[Member, str, int | None]] = []
        unreached: dict | None = None        # the last proxy refusal, kept for the owner's screen when no member answered
        proxy_down = False                   # hostd could not reach the vault's own proxy for a member: said once, over the models, at the end
        # The shared pool: wall clock around each `client.chat()`, not the rate-limit wait. Only a fallback
        # spends it.
        pool_left = runtime_mod.chain_pool_s() if self.fallback else float("inf")
        first_s = runtime_mod.chain_first_s()
        floor_s = runtime_mod.chain_floor_s()
        asked_first = False
        self._asked = []
        self._left = False
        down = self._down.begin_call()
        members = list(self.members)
        for position, (member, client, refusal) in enumerate(members):
            if client is None:
                tried.append((member, f"not admitted — {refusal}", None))
                if member.name not in self._noted:
                    self._noted.add(member.name)
                    self._skip(member, status=None, reason=f"not admitted: {refusal}"[:200],
                               until=None)
                if not self.fallback:
                    raise ModelUnavailable(str(refusal), human=str(refusal))
                continue
            if member.slug in keyless:
                # The provider refused its key: nothing behind it is asked until the wait is over or the key or host changes.
                tried.append((member, refusal_mod.KEY_REFUSED, keyless[member.slug]))
                self._skip(member, status=None, reason=refusal_mod.KEY_REFUSED, until=keyless[member.slug])
                continue
            row = cooling.get(member.name) or {}
            until = row.get("unavailable_until_ms")
            if until and until > now:
                reason = str(row.get("reason") or "cooling down")
                tried.append((member, reason, until))
                self._skip(member, status=None, reason=f"{reason} (cooling down)", until=until)
                continue
            if self.fallback and (small := self._too_small(member, messages, kw)):
                tried.append((member, small, None))
                self._skip(member, status=None, reason=small, until=None)
                continue
            if down.holds(member, client):
                tried.append((member, attempt_mod.ENDPOINT_DOWN, None))
                self._skip(member, status=None, reason=attempt_mod.ENDPOINT_DOWN, until=None)
                continue
            if self.fallback and pool_left < floor_s:
                # The pool ran out, not the member: the rest are skipped unasked, naming the time budget.
                self._pool_out(members[position:])
                raise ModelUnavailable(pool_exhausted_line(pool_left=pool_left, floor_s=floor_s),
                                       human=POOL_SENTENCE)
            if self.fallback and down.defer(members, position, pool_left, floor_s):
                continue
            head = not asked_first
            asked_first = True
            # The chain's one wait for this member: `None` until a 429 is waited out, then its attempt entry.
            waited: dict | None = None
            # What this member's slot cost the turn: attempts plus the chain-level wait, for the skip row.
            asked_ms = 0
            while True:
                if self.stopped is not None and self.stopped():
                    raise Stopped("the run was stopped before this model was asked",
                                  human="stopped by you",
                                  attempts=[waited] if waited else None)
                behind = any(c is not None and m.slug not in keyless and not down.holds(m, c)
                             and not ((cooling.get(m.name) or {}).get("unavailable_until_ms") or 0) > now
                             for m, c, _r in members[position + 1:])
                ordinary_s = attempt_mod.deadline(self.fallback, head, first_s, pool_left, alone=not behind)
                member_first_s = cold_mod.first_token(member, client, self.on_wait, head=head, first_s=ordinary_s, reading_s=self._reading_s(client, member, messages, kw))
                if hasattr(client, "wait_budget_s"):
                    client.wait_budget_s = max(self.wait_budget_s - self.waited_s, 0.0)
                # The pool's clock runs only while a member is being asked: started after any wait.
                attempt_began = time.monotonic()
                # FROM HERE THE PROMPT IS ON ITS WAY to this member's endpoint, and it has left whatever the call comes to.
                if member not in self._asked:
                    self._asked.append(member)
                try:
                    result = client.chat(self._for(member, messages), model=member.model,
                                         **{**kw, "first_token_s": member_first_s})
                except ModelUnavailable as exc:
                    self._left = self._left or not exc.before_send
                    cold_mod.settle(member, answered=False, resident=exc.status == SLOW and not exc.before_send)
                    asked_ms += int((time.monotonic() - attempt_began) * 1000)
                    # A load is not the pool's to pay: else a cold head would leave the pool under its floor.
                    asked_s = time.monotonic() - attempt_began
                    pool_left -= min(asked_s, ordinary_s) if member_first_s > ordinary_s else asked_s
                    self.waited_s += sum(float(a.get("waited_s") or 0) for a in exc.attempts)
                    wait = 0.0 if waited else self._rate_limit_wait(
                        exc, pool_left=pool_left, floor_s=floor_s)
                    if wait:
                        waited = self._wait_out(member, wait, hint=exc.retry_after_s)
                        continue
                    failed = exc
                    break
                self.waited_s += sum(float(a.get("waited_s") or 0)
                                     for a in (result.timings or {}).get("attempts") or [])
                if waited:
                    wire = list((result.timings or {}).get("attempts") or [])
                    result = replace(result, timings={**(result.timings or {}),
                                                      "attempts": [waited, *wire]})
                mark_ok(self.conn, member)
                cold_mod.settle(member, answered=True)
                self.answering, self.provider = member, member.slug
                self.answered_as = result.model or member.model
                return result
            exc = failed
            if exc.before_send and member in self._asked:
                self._asked.remove(member)       # it failed before the prompt left: the member received nothing
            attempts = [waited, *exc.attempts] if waited else list(exc.attempts)
            reason, falls, dead = classify(exc.status, exc.account, by_hostd=exc.by_hostd, guard_down=exc.guard_down)
            until = None
            unreached = getattr(exc, "unreached", None) or unreached
            proxy_down = proxy_down or bool(getattr(exc, "proxy_down", False))
            if reason == SIGN_IN_EXPIRED:
                exc.human = sign_in_expired_say(member)
                mark_failed(self.conn, member, reason=reason, dead=False, retry_after_s=0.0, line=exc.human)
            elif reason == refusal_mod.KEY_REFUSED:
                until = keyless[member.slug] = refusal_mod.mark(
                    self.conn, member.slug, [m.model for m, _c, _r in self.members if m.slug == member.slug],
                    line=getattr(exc, "human", "") or reason, now=self._clock())
            # A pick records its failure too (it is asked whatever its health), so the picker can say "did not
            # answer".
            elif falls and (self._marks_budget_failures or reason not in _BUDGET_REASONS):
                waits = exc.retry_after_s is not None or dead or not self.fallback or self._has_another(member, cooling, now, keyless)
                if reason == "unreachable" and (exc.status is None or not self.fallback or not waits):
                    # No wait with nobody to fall back to: it would only refuse the owner's next sends. The
                    # mark still shows in the picker; an answer clears it.
                    mark_failed(self.conn, member, reason=reason, dead=False, retry_after_s=0.0, line=getattr(exc, "human", "") or reason)
                elif waits:
                    until = mark_failed(self.conn, member, reason=reason, dead=dead,
                                        retry_after_s=exc.retry_after_s,
                                        line=getattr(exc, "human", "") or reason)
            if exc.spoke:
                # No switch once words are on screen; thinking alone never sets `spoke`.
                line = (f"{member.model} stopped mid-answer ({reason}); no other model "
                        f"was asked to finish it")
                raise ModelUnavailable(str(exc), status=exc.status, human=line,
                                       spoke=True, attempts=attempts, account=exc.account, partial=exc.partial) from None
            if not self.fallback or not falls:
                if waited:
                    exc.attempts = attempts
                    exc.human = _after_the_wait(member, waited["waited_s"], exc)
                raise exc
            down.note(member, client, reason)
            tried.append((member, reason, until))
            self._skip(member, status=exc.status, reason=reason, until=until,
                       attempts=attempts, sent=not exc.before_send,
                       latency_ms=asked_ms + int(round(float(
                           (waited or {}).get("waited_s") or 0) * 1000)))
        sentence, detail = exhausted_say(tried, now=self._clock(), proxy_down=proxy_down, sent=self._left)
        raise ModelUnavailable(detail, human=sentence, unreached=unreached, proxy_down=proxy_down and not self._left, before_send=not self._left)

    def _reading_s(self, client, member: Member, messages: list[dict], kw: dict) -> float:
        """What a model on this machine is given to read the request before its first word (`model.prefill_allowance_s`), for the loop's own answer only: a side call's wait
        is said by its own line (the summary's `compacting` note). 0 for every other call."""
        if not getattr(client, "on_machine", False) or metered_mod.label() != metered_mod.ANSWER:
            return 0.0
        return prefill_allowance_s(self._for(member, messages), kw.get("tools"))

    def _has_another(self, member: Member, cooling: dict, now: int, keyless: dict[str, int]) -> bool:
        """Is there another admitted, non-cooling member a turn could fall through to now? Only then is a
        `COOLDOWN_S` cooldown worth writing; otherwise it refuses the owner's next sends for nothing."""
        def usable(other: Member, client) -> bool:
            until = (cooling.get(other.name) or {}).get("unavailable_until_ms")
            return client is not None and other.slug not in keyless and not (until and until > now)
        return any(usable(other, client) for other, client, _ in self.members if other != member)

    def _pool_out(self, remaining) -> None:
        """One `model_skip` per member the pool ran out before trying. Not deduped by `self._noted`, which
        is for a static fact; whether the pool has room is a fresh question on every call."""
        for member, _client, _refusal in remaining:
            self._skip(member, status=None, reason="the chain's time budget ran out",
                       until=None)

    def _rate_limit_wait(self, exc: ModelUnavailable, *, pool_left: float,
                         floor_s: float) -> float:
        """Seconds to wait before asking this member again, or 0: only a 429 the wire did not retry, with a
        hint above `MAX_RETRY_AFTER_S` and within the wait budget, while the pool is above its floor."""
        if exc.status != 429 or exc.spoke or len(exc.attempts) > 1 \
                or any(float(a.get("waited_s") or 0) for a in exc.attempts):
            return 0.0
        hint = exc.retry_after_s
        if hint is not None and float(hint) <= MAX_RETRY_AFTER_S:
            return 0.0
        if self.fallback and pool_left < floor_s:
            return 0.0
        allowed = min(runtime_mod.max_wait_s(), max(self.wait_budget_s - self.waited_s, 0.0))
        if hint is not None:
            return float(hint) if float(hint) <= allowed else 0.0
        return max(min(runtime_mod.default_wait_s(), allowed), 0.0)

    def _wait_out(self, member: Member, wait: float, *, hint: float | None) -> dict:
        """Spend `wait` from the turn's wait budget, announce it (a failing listener never costs the turn),
        sleep it, and return the attempt entry, with `hint_s` when the provider named a wait."""
        self.waited_s += wait
        if self.on_wait is not None:
            try:
                self.on_wait(member.model, round(wait, 1), self._clock() + int(wait * 1000))
            except Exception:                                             # noqa: BLE001
                pass
        slept = self._nap(wait)
        # A wait a stop cut short is recorded as what was slept, and gives the rest back.
        self.waited_s -= wait - slept
        entry = {"status": 429, "waited_s": round(slept, 1), "by": "chain"}
        return entry if hint is None else {**entry, "hint_s": round(float(hint), 1)}

    def _nap(self, wait: float) -> float:
        """Sleep `wait` and return the seconds slept, in slices of at most `_SLICE_S` when something can stop
        the run."""
        sleep = self._sleep or time.sleep
        if self.stopped is None:
            sleep(wait)
            return wait
        slept = 0.0
        while slept < wait and not self.stopped():
            step = min(_SLICE_S, wait - slept)
            sleep(step)
            slept += step
        return slept


def _private_handle(conn):
    """A second handle on `conn`'s database file for a chain used on another thread, or None
    (in memory, or unreadable: health then reads empty and marks nothing). Never raises."""
    if conn is None:
        return None
    try:
        path = conn.execute("PRAGMA database_list").fetchone()[2]
        if not path:
            return None
        handle = sqlite3.connect(path, timeout=5.0, check_same_thread=False)
    except (sqlite3.Error, TypeError, IndexError):
        return None
    handle.row_factory = sqlite3.Row
    return handle


def skip_status(sent: bool) -> str:
    """A `model_skip` row's status: `SENT_STATUS` for a member that was sent the prompt and failed, `PASSED_OVER_STATUS` for one that was passed over
    without it (including a call that failed before the prompt was handed to the wire). The one place the two words are chosen."""
    return SENT_STATUS if sent else PASSED_OVER_STATUS


def skip_events(client, *, trace_id: str, ns: str) -> list[Event]:
    """What `client` passed over or failed on since the last call, as `model_skip` rows (`PASSED_OVER_STATUS` for a member never asked, `SENT_STATUS` for one that was
    sent the prompt); empty for a non-chain client."""
    drain = getattr(client, "drain", None)
    if not callable(drain):
        return []
    where = getattr(client, "on_machine_of", None)
    out = []
    for skip in drain():
        member = skip["member"]
        out.append(Event(
            trace_id=trace_id, span_id=new_id(), kind="model_skip", provider=member.slug,
            model=member.model, ns=ns, allowed=None, on_machine=where(member) if callable(where) else None,
            latency_ms=int(skip.get("latency_ms") or 0),
            status=skip_status(bool(skip.get("sent"))),
            input_summary=json.dumps({"model": member.name, "status": skip["status"],
                                      "reason": skip["reason"],
                                      "unavailable_until": skip["unavailable_until"]}),
            timings={"attempts": skip["attempts"]} if skip["attempts"] else {}))
    return out


def stamp_answering(conn, trace_id: str, client) -> None:
    """`runs.model` and `runs.adapter` name the model that answered, from the wire's response (the
    route named only who was asked first). Never raises."""
    answered = getattr(client, "answered_as", None)
    member = getattr(client, "answering", None)
    if not answered or member is None:
        return

    try:
        with conn:
            conn.execute("UPDATE runs SET model = ?, adapter = ? WHERE trace_id = ?",
                         (answered, router_mod.provider_adapter(member.slug), trace_id))
    except sqlite3.Error:
        pass


def chain_for_resume(conn, current: tuple[tuple[str, str], ...],
                     *, answering: str | None) -> tuple[str, ...]:
    """The chain a resumed run rebuilds from: `current` (the dial's chain for the run's role), with the member
    that was answering moved to the front unless it is cooling.
    """
    members = [spell(s, m) for s, m in current]
    if not answering or answering not in members:
        return tuple(members)
    row = health(conn).get(answering) or {}
    until = row.get("unavailable_until_ms")
    if until and until > now_ms():
        return tuple(members)
    return (answering, *(m for m in members if m != answering))


def members_of(route) -> tuple[list[Member], bool]:
    """`(members, fallback)` for a route: its chain, else the one model it names with no fallback."""
    chain = [m for m in (parse(v) for v in getattr(route, "chain", ()) or ()) if m]
    if chain:
        return chain, True
    slug = router_mod.provider_of(route.adapter) or ""
    return [Member(slug, route.model or "")], False


def one_line(exc: Exception, member: Member) -> str:
    """A refusal as one short line for the chain's record."""
    text = getattr(exc, "human", "") or str(exc)
    return text.splitlines()[0][:160] if text else provider_error_line(
        member.model, member.slug, status=None, retry_after_s=None)


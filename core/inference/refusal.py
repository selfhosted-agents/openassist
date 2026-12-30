"""A provider that refused its key, as `model_health` remembers it.

A provider's 401, or a 403 not about one model, is its word on the key: every model behind the slug is
skipped for `REPROBE_S`, and `standing` reports it. hostd's own 401/403 never comes here. Lifted by
`chain.mark_ok` or `clear`. One row per model, plus `<slug>/` for a refusal with no member.

A 403 that names the host (`about_the_host`) is the endpoint's word on this machine, not on the key: it is no mark here."""

from __future__ import annotations

import re
import sqlite3

from core.types import now_ms

__all__ = ["HOST_REFUSED", "KEY_REFUSED", "NO_ACCESS", "REPROBE_S", "about_the_host", "about_the_model", "provider_word", "refused", "mark", "clear", "standing"]

KEY_REFUSED = "key refused"
#: The reason of a member whose provider took the key and refused that one model (`about_the_model`).
NO_ACCESS = "no access (403)"
#: The reason of a call whose 403 says the endpoint will not answer this machine's host (`about_the_host`): it cools like a failing provider, and no key is blamed.
HOST_REFUSED = "host refused"
#: Seconds the chain leaves a refused provider alone before asking it once more.
REPROBE_S = 3600.0

#: The catalog's name cut at its dash or bracket, as the Models page says it (`frontend/src/kernel/lib/words.ts`, `providerWord`).
_WORD_TAIL = re.compile(r"\s*[—(].*$")


#: OpenAI's own words for a model it will not open to an otherwise good key (an unverified organization, a project without the model): they name the model.
_NAMES_A_MODEL = re.compile(
    r"must be verified to (?:use|stream)|(?:does not|do not|don't) have access to (?:the )?model|not allowed to sample from this model", re.IGNORECASE)
#: Anthropic's `permission_error` and Gemini's `PERMISSION_DENIED` are mostly about the key, so they count as
#: one model's only beside the word "model".
_GENERIC_CODE = re.compile(r"permission_error|permission_denied", re.IGNORECASE)
#: The word "model" as a word: not in a link, a resource path (`/v1beta/models/x`, `models/x:generate`) or an
#: id.
_MODEL_WORD = re.compile(r"(?<![/\w-])models?\b(?![/:])", re.IGNORECASE)
#: Anywhere in the body, the key, project or organization is the trouble: leaked, invalid, expired,
#: blocked, suspended, disabled, revoked, billing, denied access, unregistered callers, scopes.
_ABOUT_THE_KEY = re.compile(
    r"leaked|api[_ ]key[_ ](?:not[_ ]valid|invalid|expired)|unregistered callers|insufficient authentication scopes"
    r"|blocked|suspended|disabled|deactivated|revoked|expired|billing|denied access", re.IGNORECASE)


def about_the_model(status: int | str | None, said: str) -> bool:
    """Is this the provider's 403 on one model, not the key? `said` is the provider's words, never our
    sentence. Only when they say a model is closed to the key and do not also name the key, project or
    organization; anything else (a truncated body, a 401) marks the provider."""
    if status != 403:
        return False
    body = said or ""
    if _ABOUT_THE_KEY.search(body):
        return False
    return bool(_NAMES_A_MODEL.search(body) or (_GENERIC_CODE.search(body) and _MODEL_WORD.search(body)))


#: An endpoint's own words for a caller whose Host it will not serve ("Host host.docker.internal is not allowed. Without an API key this server only answers to localhost",
#: "Invalid host header"): the 403 is about the address the call came in under, so a replaced key would change nothing.
_NAMES_THE_HOST = re.compile(r"\bhost\b[^\n]{0,120}?\bnot (?:allowed|permitted|trusted)|invalid host|disallowed ?host|only answers? to localhost", re.IGNORECASE)


def about_the_host(status: int | str | None, said: str) -> bool:
    """Is this the endpoint's 403 on the host this machine reached it as, not on the key? `said` is the endpoint's words, never our sentence."""
    return status == 403 and bool(_NAMES_THE_HOST.search(said or ""))


def provider_word(slug: str) -> str:
    """The provider as the owner says it ("FreeLLMAPI (free models, one endpoint)" is "FreeLLMAPI"); the slug when the catalog has no row."""
    from core.security import admission
    try:
        name = (admission.provider(slug) or {}).get("name")
    except admission.NotAdmitted:
        name = None
    return _WORD_TAIL.sub("", str(name or slug))


def refused(rows: dict[str, dict], now: int) -> dict[str, int]:
    """`{slug: unavailable_until_ms}` for each provider whose refusal mark among `rows` (`chain.health`) is still in force at `now`."""
    held: dict[str, int] = {}
    for name, row in rows.items():
        until = row.get("unavailable_until_ms")
        if row.get("reason") == KEY_REFUSED and until and until > now:
            slug = name.partition("/")[0]
            held[slug] = max(held.get(slug, 0), until)
    return held


def mark(conn, slug: str, models: list[str], *, line: str, now: int | None = None) -> int:
    """Write the refusal on each of `models` of `slug` (`""` for the provider itself) for `REPROBE_S`, and return when it ends. Never raises."""
    until = (now_ms() if now is None else now) + int(REPROBE_S * 1000)
    try:
        with conn:
            conn.executemany(
                "INSERT INTO model_health (model, unavailable_until_ms, reason, last_error) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(model) DO UPDATE SET unavailable_until_ms = excluded.unavailable_until_ms, "
                "reason = excluded.reason, last_error = excluded.last_error",
                [(f"{slug}/{model}", until, KEY_REFUSED, line[:300]) for model in models])
    except (sqlite3.Error, AttributeError):
        pass
    return until


def clear(conn, slug: str, *, forget_answers: bool = False) -> None:
    """Lift the refusal on every model of `slug`. `forget_answers` also drops `last_ok_ms`, for a replaced key or endpoint, whose
    new provider has answered nothing yet. Never raises."""
    prefix = f"{slug}/"
    try:
        with conn:
            conn.execute(
                "UPDATE model_health SET reason = NULL, last_error = NULL, unavailable_until_ms = NULL "
                "WHERE reason = ? AND substr(model, 1, ?) = ?",
                (KEY_REFUSED, len(prefix), prefix))
            if forget_answers:
                conn.execute("UPDATE model_health SET last_ok_ms = NULL WHERE substr(model, 1, ?) = ?",
                             (len(prefix), prefix))
    except (sqlite3.Error, AttributeError):
        pass


def standing(rows: dict[str, dict], slug: str) -> str:
    """`refused`, `ok` (a call or listing was accepted) or `unknown` for `slug`, from `chain.health`'s rows. A refusal stays `refused`
    after the chain's wait is over: the provider has not said the key is good until it accepts something."""
    mine = [row for name, row in rows.items() if name.partition("/")[0] == slug]
    if any(row.get("reason") == KEY_REFUSED for row in mine):
        return "refused"
    return "ok" if any(row.get("last_ok_ms") for row in mine) else "unknown"


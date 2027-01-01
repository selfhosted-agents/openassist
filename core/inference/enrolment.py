"""Whether a key is held for a provider, asked of the custodian: the agent never sees the vault, so hostd
is the one place to ask, and the answer is cached only briefly."""

from __future__ import annotations

from core import runtime
from core.clients import hostd as hostd_client
from core.types import now_ms

#: How long an "is a key held" answer is reused; short because enrolling is followed at once by a try.
_ENROLLED_TTL_MS = 30_000
#: How long a custodian that could not answer is left alone; shorter, because that is a fault, not a fact.
_UNREACHABLE_TTL_MS = 5_000
_enrolled_seen: dict[str, tuple[int, bool | None, str]] = {}


def no_store_here() -> bool:
    """Whether this process has no vault of its own to ask when the custodian does not answer: its local store is empty, and reading
    it would say of every key that it is not there."""
    return runtime.in_container() or bool(runtime.service_role())


def _enrolled_through_credentials(slug: str) -> tuple[bool | None, str]:
    """Presence, or `(None, reason)` when the custodian cannot answer (the agent never sees the vault)."""
    now = now_ms()
    seen = _enrolled_seen.get(slug)
    if seen:
        window = _ENROLLED_TTL_MS if seen[1] is not None else _UNREACHABLE_TTL_MS
        if now - seen[0] < window:
            return seen[1], seen[2]
    try:
        held = hostd_client.providers_held(timeout=2.0)
    except hostd_client.HostdRefused as exc:
        # status=0 means no turn capability in this caller; never cached, or an out-of-turn probe would poison
        # the next turn.
        if exc.status == 0:
            return None, str(exc)
        reason = f"the credentials process refused: {exc}"
        _enrolled_seen[slug] = (now, None, reason)
        return None, reason
    except hostd_client.HostdUnavailable as exc:
        reason = f"the credentials process is not answering ({exc})"
        _enrolled_seen[slug] = (now, None, reason)
        return None, reason
    answer = bool(held.get(slug, {}).get("enrolled"))
    _enrolled_seen[slug] = (now, answer, "")
    return answer, ""

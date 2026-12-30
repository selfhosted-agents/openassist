"""The sentinel's plugin-call ticket, as the broker spends it (`gateway/internal/exectoken` signs it).

`base64url(claims).base64url(signature)`, Ed25519. `check` fails closed on any doubt: signature, version, expiry,
`kind` plugin, the wire `tool`, the fingerprint over the arguments about to be forwarded, the room's trace and the
boot id. The nonce is spent last, so a refusal for anything else leaves the ticket for its own call. The
fingerprint covers the place too (`tool NUL ns NUL cwd NUL canonical arguments`), so a wrong `ns` is a mismatch.
"""

from __future__ import annotations

import base64
import binascii
import json
import threading
from dataclasses import dataclass
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from core.workload.spec import Refused
from core.util.fingerprint import input_sha256

__all__ = ["CLOCK_SKEW_MS", "Spend", "SpentNonces", "VERSION", "check", "plugin_of", "public_key", "wire_name"]

#: `exectoken.Version`: a ticket of another shape is one this broker cannot bind, and says `bad_signature` as the runner does.
VERSION = 3
#: The broker and the sentinel share a host's clock, so a ticket is not good past its expiry by more than a round trip.
CLOCK_SKEW_MS = 5_000
SPAN_MAX = 64


@dataclass(frozen=True)
class Spend:
    nonce: str
    expires_ms: float
    #: The span the sentinel signed the ticket for, which names the call in the room's egress record (`app/witness.py`); the caller never says it.
    span: str = ""


def wire_name(plugin: str, tool: str) -> str:
    return f"mcp__{plugin}__{tool}"


def plugin_of(wire: str) -> str | None:
    """The plugin a wire name belongs to, or `None`; plugin names have no underscore, so the first `__` ends it."""
    head, sep, rest = wire.removeprefix("mcp__").partition("__")
    return head if wire.startswith("mcp__") and sep and rest and head else None


def public_key(raw: str) -> Ed25519PublicKey | None:
    """The sentinel's key from `OPENASSIST_EXEC_PUBLIC_KEY` (base64 of 32 bytes); None, which refuses every call, otherwise."""
    try:
        return Ed25519PublicKey.from_public_bytes(base64.b64decode(raw.strip(), validate=True))
    except (ValueError, binascii.Error):
        return None


def _claims(ticket: str, key: Ed25519PublicKey) -> dict[str, Any]:
    body, _, signature = ticket.partition(".")
    try:
        raw = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
        key.verify(base64.urlsafe_b64decode(signature + "=" * (-len(signature) % 4)), raw)
        claims = json.loads(raw)
    except (ValueError, binascii.Error, InvalidSignature):
        raise Refused("bad_signature", "the ticket is not one the sentinel signed") from None
    if not isinstance(claims, dict) or claims.get("v") != VERSION:
        raise Refused("bad_signature", "the ticket is not one the sentinel signed")
    return claims


def _expires(claims: dict[str, Any], now_ms: float) -> float:
    expires = claims.get("expires_ms")
    if isinstance(expires, bool) or not isinstance(expires, int | float) or expires <= now_ms - CLOCK_SKEW_MS:
        raise Refused("expired", "the ticket is past its expiry")
    return float(expires)


def _fingerprinted(claims: dict[str, Any], name: str, arguments: dict[str, Any], ns: str) -> None:
    try:
        fingerprint = input_sha256(name, arguments, ns, str(claims.get("cwd") or ""))
    except (ValueError, RecursionError):                 # `UnfingerprintableInput`, or a lone surrogate (`UnicodeEncodeError`)
        raise Refused("fingerprint_mismatch", "the arguments cannot be fingerprinted the way the sentinel does") from None
    if claims.get("command_sha256") != fingerprint:
        raise Refused("fingerprint_mismatch", "the ticket is for other arguments than these")


def check(ticket: str, *, key: Ed25519PublicKey | None, now_ms: float, plugin: str, tool: str, arguments: dict[str, Any], ns: str,
          trace: str, boot: str) -> Spend:
    """The ticket's spend if it is for exactly this call in this room, else `Refused` with the claim that is not."""
    if not ticket:
        raise Refused("no_ticket", "a call runs on the sentinel's ticket")
    if key is None:
        raise Refused("no_public_key", "the broker holds no key to verify a ticket with")
    claims = _claims(ticket, key)
    expires = _expires(claims, now_ms)
    if claims.get("kind") != "plugin":
        raise Refused("wrong_kind", "this is not a connector ticket")
    name = wire_name(plugin, tool)
    if claims.get("tool") != name:
        raise Refused("wrong_tool", "the ticket is for another tool")
    _fingerprinted(claims, name, arguments, ns)
    if claims.get("trace_id") != trace:
        raise Refused("trace_mismatch", "the ticket was minted for another turn than the one that started this room")
    if claims.get("runner_boot") != boot:
        raise Refused("wrong_boot", "the ticket is for another room, or for this one before the broker restarted")
    nonce = claims.get("nonce")
    if not isinstance(nonce, str) or not nonce:
        raise Refused("bad_signature", "the ticket has no nonce")
    span = claims.get("span_id")
    return Spend(nonce, expires, span[:SPAN_MAX] if isinstance(span, str) else "")


class SpentNonces:
    """Accepted nonces, kept while their tickets would pass; a restart forgets them, and the boot id stops replay across it."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._until: dict[str, float] = {}

    def take(self, spend: Spend, now_ms: float) -> None:
        """Marks the nonce, or raises `Refused` if it was marked: the check and the mark are one step across threads."""
        with self._lock:
            self._until = {nonce: end for nonce, end in self._until.items() if end > now_ms}
            if spend.nonce in self._until:
                raise Refused("replayed", "the ticket was already spent")
            self._until[spend.nonce] = spend.expires_ms + CLOCK_SKEW_MS

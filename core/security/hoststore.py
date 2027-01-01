"""The per-install provider endpoint store: the one rail a person may widen, one host at a time.

ADR-034 lets a user add a model from anywhere, so an endpoint arrives at runtime, while every
runtime-writable policy surface is closed (`core/security/rails.OVERLAY_KEYS`: a rail the program
can rewrite is not a rail). The distinction is who writes: the only writer is `grant()`, whose
only caller is the arm of an approved `PROVIDER:endpoint` card that showed the exact URL.

It does not touch `config/policy.json`: no host joins `egress_allowlist` (no tool gains reach)
or `model_provider_hosts` (the gateway's direction check is unchanged). The provider lane never
crosses the Go gateway (core → hostd on loopback → the endpoint), and its enforcement point is
`core/security/admission.py`; wiring the store into the gateway would widen tool egress.

The endpoint lives here and the key in the vault: a URL is shown on cards and screens, while
`admission` is pinned (`tests/security/test_admission.py`) to never `get()` the provider mount.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from core import datadir
from core.tools import overlay as overlay_mod
from core.util import jsonstate

__all__ = ["StoreError", "path", "endpoints", "endpoint_for", "free_for",
           "grant", "revoke", "normalise_base_url", "redacted"]

SCHEMA_VERSION = 1

#: The keys a stored row may carry. Unknown keys are dropped on read: a field nothing reads is one
#: somebody will assume is enforced.
_ROW_KEYS = ("slug", "base_url", "host", "granted_ms", "approval_id", "by", "free")


class StoreError(RuntimeError):
    """The store exists and could not be read. Never silently an empty store: an unreadable rail admits nothing."""


def path(data_root: Path | None = None) -> Path:
    """`<data root>/provider-endpoints.json`, resolved per call (data dirs vary per instance and test).

    `data_root` addresses another instance's store: hostd runs with another instance's data root while serving this one's calls.
    """
    # The policy volume: this unsigned file sends the owner's real key to the hosts it names, so the
    # cell must not be able to rewrite it. An explicit `data_root` is another instance's.
    if data_root is not None:
        return data_root / "provider-endpoints.json"
    return datadir.policy_dir() / "provider-endpoints.json"


def redacted(url: str | None) -> str:
    """The URL with its userinfo, query and fragment replaced, for refusal messages.

    A refusal must not echo the credential it refuses (a key rides userinfo or `?api_key=`). A URL
    with none of the three is returned unchanged. Unparseable input, or an `@` with no authority,
    is named rather than quoted, since the raw string may carry a credential.
    """
    try:
        parts = urlsplit(url or "")
    except ValueError:
        return "<a URL this build could not parse>"
    # NO AUTHORITY, NO HOST TO KEEP: without `//` (`user:key@host/v1`) the userinfo parses
    # as scheme or path, so there is nothing safe to quote around the `@`.
    if not parts.netloc and "@" in (url or ""):
        return "<a URL with no host and an @ in it>"
    if "@" not in parts.netloc and not parts.query and not parts.fragment:
        return url or ""
    netloc = parts.netloc if "@" not in parts.netloc else (
        "[redacted]@" + parts.netloc.rsplit("@", 1)[1])
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query and "[redacted]",
                       parts.fragment and "[redacted]"))


def normalise_base_url(raw: str) -> str:
    """The URL as it will be stored and shown, or raise `ValueError` saying what is wrong.

    * http/https only.
    * A host is required: a bare hostname parses as a path, so it gets a sentence.
    * No credentials in the URL: they would be printed on the card and stored in plaintext.
    * No query or fragment: `wire.py` appends `/chat/completions` to this prefix.
    * The trailing slash goes, so one endpoint has one spelling.
    """
    url = (raw or "").strip()
    if not url:
        raise ValueError("an endpoint URL is required")
    try:
        parts = urlsplit(url)
    except ValueError:
        raise ValueError("this URL could not be parsed; a base URL looks like "
                         "https://api.example.com/v1.") from None
    if parts.scheme not in ("http", "https"):
        raise ValueError(
            f"{redacted(url)!r} is not an http(s) URL. A base URL looks like "
            f"https://api.example.com/v1 — with the scheme, which is what says whether this "
            f"is encrypted in transit.")
    if not parts.hostname:
        raise ValueError(
            f"{redacted(url)!r} names no host. A bare hostname parses as a path, so "
            f"'api.example.com/v1' is read as a relative path and not as a server — "
            f"write https://api.example.com/v1.")
    # `is not None`, not truthiness: `https://@host/v1` has username `""`, still a login slot
    # (`admission.py` refuses it the same way).
    if parts.username is not None or parts.password is not None:
        raise ValueError(
            "credentials in the URL are refused. The key is enrolled separately and held in "
            "the vault; a URL is shown on an approval card and stored in the clear.")
    if parts.query or parts.fragment:
        raise ValueError(
            "a base URL carries no query string or fragment: it is a prefix the wire appends "
            "a path to, so anything after it would end up in the middle of the request path.")
    return url.rstrip("/")


def host_of(base_url: str) -> str:
    return (urlsplit(base_url).hostname or "").lower()


def _read(data_root: Path | None = None) -> dict:
    p = path(data_root)
    try:
        held = jsonstate.raw(p)                  # a `stat` unless the file moved: this gates every call a provider is asked
    except OSError as exc:
        raise StoreError(f"the provider endpoint store at {p} could not be read ({exc})") from None
    if held is None:
        return {"schema_version": SCHEMA_VERSION, "endpoints": []}
    try:
        data = json.loads(held.decode("utf-8"))
    except ValueError as exc:
        raise StoreError(
            f"the provider endpoint store at {p} is not valid JSON ({exc}). It is written "
            f"only by an approved enrolment, so a malformed one means the file was edited by "
            f"hand — which is exactly the case that must not be guessed at.") from None
    if not isinstance(data, dict) or not isinstance(data.get("endpoints"), list):
        raise StoreError(f"the provider endpoint store at {p} is not in this file's shape")
    return data


def endpoints(data_root: Path | None = None) -> tuple[dict, ...]:
    """Every granted endpoint, newest last. Metadata only — there is no key in this file."""
    rows = []
    for row in _read(data_root).get("endpoints") or []:
        if isinstance(row, dict) and row.get("slug") and row.get("base_url"):
            rows.append({k: row.get(k) for k in _ROW_KEYS})
    return tuple(rows)


def endpoint_for(slug: str, data_root: Path | None = None) -> str | None:
    """The granted base URL for this provider, or None. Last write wins, so a corrected re-enrolment takes effect."""
    found = None
    for row in endpoints(data_root):
        if row.get("slug") == slug:
            found = str(row.get("base_url") or "") or None
    return found


def free_for(slug: str, data_root: Path | None = None) -> bool:
    """Whether the granted endpoint for this provider was declared free of charge.

    True only for a row a person approved with the free clause on the card; an old row reads False
    (a refusal, not a bill). Admission also checks the host, so the exemption covers only that endpoint.
    """
    free = False
    for row in endpoints(data_root):
        if row.get("slug") == slug:
            free = bool(row.get("free"))
    return free


def grant(slug: str, base_url: str, *, approval_id: int | None, by: str,
          free: bool = False, data_root: Path | None = None) -> dict:
    """Record an approved endpoint. The only writer in this module.

    Its only caller is the arm of an approved `PROVIDER:endpoint` card in `core/api/v1/approvals.py`;
    `tests/security/test_provider_endpoints.py` keeps it that way. One row per slug: a re-grant replaces.
    """
    url = normalise_base_url(base_url)
    row = {"slug": slug, "base_url": url, "host": host_of(url),
           "granted_ms": int(time.time() * 1000), "approval_id": approval_id, "by": by,
           # What the card said: a re-grant from an ordinary card takes the exemption away.
           "free": bool(free)}
    data = _read(data_root)
    kept = [r for r in (data.get("endpoints") or [])
            if isinstance(r, dict) and r.get("slug") != slug]
    data = {"schema_version": SCHEMA_VERSION,
            "_": ("Provider endpoints a PERSON approved, one card each. Written only by "
                  "core/security/hoststore.grant, from the arm of an approved "
                  "PROVIDER:endpoint approval. Not a secret store — the keys are in the "
                  "vault. Deleting a row revokes the endpoint; the provider is then refused "
                  "by core/security/admission until it is enrolled again."),
            "endpoints": [*kept, row]}
    _write(data, data_root)
    return dict(row)


def revoke(slug: str, data_root: Path | None = None) -> bool:
    """Forget this provider's endpoint. True when a row went. Needs no approval: withdrawing reach needs no gate."""
    data = _read(data_root)
    rows = [r for r in (data.get("endpoints") or []) if isinstance(r, dict)]
    kept = [r for r in rows if r.get("slug") != slug]
    if len(kept) == len(rows):
        return False
    _write({**data, "schema_version": SCHEMA_VERSION, "endpoints": kept}, data_root)
    return True


def _write(data: dict, data_root: Path | None = None) -> None:
    """`overlay.atomic_write`'s discipline (temp file, fsync, `os.replace`): a half-written rail refuses every provider."""
    overlay_mod.atomic_write(path(data_root), data)

"""The tokens an OpenAI-compatible client is given (Settings > Advanced; wall W11): Raycast, Open WebUI, anything that speaks `/v1`.

A token is made here, shown once to the owner, and kept only as its sha256: the store holds no value that can be turned back into one, so a backup, an export or a log of it
cannot hand a client its token again. It buys the three OpenAI routes (`/v1/models`, `/v1/chat/completions`, `/v1/embeddings`) and nothing else: the dependency that accepts one is
`require_owner_or_client` in `core/api/v1/openai_compat.py` alone, and every owner route keeps `require_token`, which does not know client tokens exist. A revoked token is a 401 on
its next call: the store is read on every call, never cached.

THE STORE IS `client-tokens.json` ON THE POLICY VOLUME, which only the console mounts read-write. It was a table in the state database, which the agent writes, and one INSERT of a
sha256 made the agent a token of its own while one UPDATE of `revoked_ms` brought back a revoked one. A digest the agent cannot write is the point: an
HMAC on the row alone would still have left the un-revoke. The agent reads the volume read-only; a token's digest is the sha256 of 256 random bits, which reading does not reverse.

The value is `oa_live_` and 32 random bytes, url-safe. Its last four characters are kept in the clear (`tail`) so the owner can tell two of their own tokens apart in a list; four of
256 bits are no help to a guesser.
"""

from __future__ import annotations

import contextlib
import hmac
import json
import secrets
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from core import datadir
from core.types import now_ms
from core.util import jsonstate
from core.util.fingerprint import sha256_hex

__all__ = ["FILE", "PREFIX", "SCOPE", "MAX_LIVE", "MAX_NAME", "TooMany", "NameTaken", "BadName", "path", "mint", "live", "revoke", "check"]

FILE = "client-tokens.json"

PREFIX = "oa_live_"
#: The one scope there is: the three OpenAI routes. The column is a `CHECK` so a second scope is a migration and a review, not a string.
SCOPE = "chat"
#: A household has a handful of clients; a hundred tokens is a leak or a loop, and the list is read by a person.
MAX_LIVE = 25
MAX_NAME = 80
#: `last_used_ms` moves at most once a minute: the list says "2 h ago", and a write per streamed request would be a write per chunk of work for no one's benefit.
TOUCH_EVERY_MS = 60_000


class TooMany(ValueError):
    """The owner holds `MAX_LIVE` tokens already."""


class NameTaken(ValueError):
    """A live token already wears this name (any case): two of them cannot be told apart in the list or revoked with confidence."""


class BadName(ValueError):
    """A name is what tells two clients apart, so it must say something and fit a row."""


def path() -> Path:
    return datadir.policy_dir() / FILE


#: Written by `_locked` only; READ with `_read`, which opens the file on every call (an auth decision: see the first paragraph).
_STATE = jsonstate.JsonState(lambda: path(), compact=True)


_digest = sha256_hex


_FIELDS = ("id", "name", "scope", "tail", "made_ms", "last_used_ms")


def _shown(row: dict[str, Any]) -> dict[str, Any]:
    return {key: row.get(key) for key in _FIELDS}


def _read() -> list[dict[str, Any]] | None:
    """The tokens on file: none where there is no file yet, `None` where it cannot be read (a caller that would write refuses, and `check` admits nobody)."""
    try:
        found = json.loads(path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        return None
    rows = found.get("tokens") if isinstance(found, dict) else None
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        return None
    return rows


@contextlib.contextmanager
def _locked() -> Iterator[list[dict[str, Any]]]:
    """The tokens under an exclusive lock (the console's request threads share this file), written back on leaving. A file that cannot be read is left as it is."""
    with _STATE.locked():
        rows = _read()
        if rows is None:
            raise OSError(f"{path()} cannot be read; it is left as it is, because writing over it would bring back every revoked token")
        yield rows
        _STATE.write({"tokens": rows})


def mint(name: str) -> tuple[dict[str, Any], str]:
    """A new token: the row as the list shows it, and the value, which exists nowhere else once this returns."""
    name = (name or "").strip()
    if not name or len(name) > MAX_NAME:
        raise BadName(f"a token's name is 1 to {MAX_NAME} characters")
    token = PREFIX + secrets.token_urlsafe(32)
    row = {"id": secrets.token_hex(8), "name": name, "scope": SCOPE, "digest": _digest(token), "tail": token[-4:], "made_ms": now_ms(),
           "last_used_ms": None, "revoked_ms": None}
    with _locked() as rows:
        if sum(1 for r in rows if r.get("revoked_ms") is None) >= MAX_LIVE:
            raise TooMany(f"{MAX_LIVE} tokens are live; revoke one you no longer use first")
        if any(r.get("revoked_ms") is None and str(r.get("name") or "").strip().casefold() == name.casefold() for r in rows):
            raise NameTaken("You already have a token with that name.")
        rows.append(row)
    return _shown(row), token


def live() -> list[dict[str, Any]]:
    """The tokens that still work, newest first. A revoked one is not listed; its row stays as the record that it was made."""
    rows = _read() or []
    return [_shown(r) for r in sorted((r for r in rows if r.get("revoked_ms") is None), key=lambda r: (-int(r.get("made_ms") or 0), str(r.get("id"))))]


def revoke(id_: str) -> bool:
    """End a token now. `False` for one that is not live (never made, or ended already)."""
    with _locked() as rows:
        for row in rows:
            if row.get("id") == id_ and row.get("revoked_ms") is None:
                row["revoked_ms"] = now_ms()
                return True
    return False


def check(presented: str) -> dict[str, Any] | None:
    """The live token this value is, or `None`. A file that cannot be read admits nobody. Compared in constant time against every live digest."""
    if not presented.startswith(PREFIX):
        return None
    rows = _read()
    if not rows:
        return None
    digest = _digest(presented)
    match = None
    for row in rows:
        if row.get("revoked_ms") is None and isinstance(row.get("digest"), str) and hmac.compare_digest(row["digest"], digest):
            match = row
    if match is None:
        return None
    now = now_ms()
    if match.get("last_used_ms") is None or now - int(match["last_used_ms"]) >= TOUCH_EVERY_MS:
        _touch(str(match["id"]), now)
    return _shown(match)


def _touch(id_: str, now: int) -> None:
    """Record when a token was last used. Best effort: a use that could not be written down is still a use, and a revoke that lands first wins."""
    with contextlib.suppress(OSError), _locked() as rows:
        for row in rows:
            if row.get("id") == id_ and row.get("revoked_ms") is None:
                row["last_used_ms"] = now

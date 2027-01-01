"""Which OAuth client a connector signs in with, and where it came from.

One derivation for two processes: hostd resolves the values (it holds the credentials) and core renders the
setup card, so the card and the 503 hint can never name different variables.

Three tiers, narrowest first: a per-connector env pair, a per-vendor pair, then the client this build
ships. The shipped tier exists because registering an OAuth client is console-only; it is Google's
installed-app type, whose secret is public by design, and its loopback-only redirect means a lifted id only
delivers tokens to the lifter's own machine.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

# Top level: `manifest` imports only the standard library, `core.datadir` and the plugins' `domain.workload_spec`.
from core import datadir
from core.plugins.connectors.manifest import manifest_dir

__all__ = ["env_names", "recommended", "shipped", "resolve", "vendor_of", "siblings_of", "Client"]


def _config_dir() -> Path:
    return datadir.shipped_root() / "config"


class Client(tuple):
    """`(client_id, client_secret, source)`: `source` (`env:<NAME>`, `shipped:<vendor>` or `""`) says which tier answered."""

    __slots__ = ()

    @property
    def id(self) -> str:
        return self[0]

    @property
    def secret(self) -> str:
        return self[1]

    @property
    def source(self) -> str:
        return self[2]

    def __bool__(self) -> bool:
        return bool(self[0] and self[1])


def vendor_of(slug: str) -> str:
    """The vendor named in this connector's consent manifest, or "".

    Read from the manifest, the document a person agreed to; public because hostd keys its OAuth client
    custody on the same answer.
    """
    try:
        raw = json.loads((manifest_dir() / f"{slug}.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ""
    return str(raw.get("vendor") or "").strip()


def siblings_of(slug: str) -> tuple[tuple[str, str], ...]:
    """Every other consent signing in through the same OAuth client, `(slug, name)`.

    Google revokes the grant, not one token, so disconnecting one consent takes these with it; this is what
    lets the disconnect say so. Derived from the manifests; only hostd names which sibling holds a
    credential. An empty vendor has no siblings.
    """
    vendor = vendor_of(slug).lower()
    if not vendor:
        return ()
    directory = manifest_dir()
    if not directory.is_dir():
        return ()
    found = []
    # The raw file, not `manifest.load` (which refuses an incomplete one): a malformed manifest must never
    # block withdrawing a grant.
    for path in sorted(directory.glob("*.json")):
        if path.stem == slug:
            continue
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if str(raw.get("vendor") or "").strip().lower() != vendor:
            continue
        found.append((path.stem, str(raw.get("name") or path.stem)))
    return tuple(found)


def env_names(slug: str) -> tuple[tuple[str, str], ...]:
    """Every `(id, secret)` env pair this connector may be read from, in order: per connector, then per vendor
    (one Google project's client serves every Google consent).
    """
    pairs = [(f"OPENASSIST_{slug.upper()}_CLIENT_ID", f"OPENASSIST_{slug.upper()}_CLIENT_SECRET")]
    vendor = vendor_of(slug)
    if vendor:
        pairs.append((f"OPENASSIST_{vendor.upper()}_CLIENT_ID",
                      f"OPENASSIST_{vendor.upper()}_CLIENT_SECRET"))
    return tuple(pairs)


def recommended(slug: str) -> tuple[str, str]:
    """The one pair a person is told to set, by the card and the 503 hint alike: per vendor when there is one."""
    return env_names(slug)[-1]


def shipped(slug: str) -> Client:
    """The client this build ships for the connector's vendor, or an empty one (the normal state until a build is published)."""
    vendor = vendor_of(slug).lower()
    if not vendor:
        return Client(("", "", ""))
    try:
        raw = json.loads(
            (_config_dir() / "oauth-clients.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return Client(("", "", ""))
    entry = (raw.get("clients") or {}).get(vendor) or {}
    client_id = str(entry.get("client_id") or "").strip()
    client_secret = str(entry.get("client_secret") or "").strip()
    if not (client_id and client_secret):
        return Client(("", "", ""))
    return Client((client_id, client_secret, f"shipped:{vendor}"))


def resolve(slug: str, environ: dict[str, str] | None = None) -> Client:
    """The client this connector will use, and which tier produced it.

    Both halves or neither at every tier, so two projects' credentials never mix. `environ` is a parameter so
    tests need not mutate the process environment.
    """
    env = os.environ if environ is None else environ
    for id_name, secret_name in env_names(slug):
        client_id = (env.get(id_name) or "").strip()
        client_secret = (env.get(secret_name) or "").strip()
        if client_id and client_secret:
            return Client((client_id, client_secret, f"env:{id_name}"))
    return shipped(slug)

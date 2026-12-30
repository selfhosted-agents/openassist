"""Consent manifests: what a sign-in may do, in the words the owner agreed to.

One file per consent, in git, rendered verbatim (ADR-007): a paraphrase is where a scope quietly widens. This
module loads and validates that every field the owner is asked to agree to is present, and summarises
nothing. A missing field is a refusal, not a warning: a card with a blank where scopes go cannot be honest.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from core import datadir

__all__ = ["Manifest", "ManifestError", "connector_name", "consent_floor", "consent_levels", "consent_scopes", "load", "load_all", "manifest_dir"]


class ManifestError(ValueError):
    """The manifest cannot be shown to a person, so nothing may be consented to."""


#: Every field the consent card renders; a missing one would render as a reassuring blank.
REQUIRED = (
    "vendor", "name", "tier", "scopes", "scope_means", "egress_hosts", "custody",
    "widening_triggers", "disconnect",
    # Where data reads go: required, since the gateway names a connector call's destination from it.
    "api_host",
)


@dataclass(frozen=True)
class Manifest:
    """One connector's declared behaviour. `raw` is what the card renders."""

    slug: str
    raw: dict

    @property
    def name(self) -> str:
        return str(self.raw["name"])

    @property
    def vendor(self) -> str:
        return str(self.raw["vendor"])

    @property
    def scopes(self) -> tuple[str, ...]:
        return tuple(str(s) for s in self.raw["scopes"])

    @property
    def egress_hosts(self) -> tuple[str, ...]:
        return tuple(str(h) for h in self.raw["egress_hosts"])

    @property
    def api_host(self) -> str:
        """The host this connector's data reads go to — one of `egress_hosts`."""
        return str(self.raw["api_host"])


def manifest_dir() -> Path:
    """Where the manifests live, via `datadir.checkout_root()`, the one repo-root derivation."""
    return datadir.shipped_root() / "config" / "connectors"


def load(slug: str) -> Manifest:
    path = manifest_dir() / f"{slug}.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ManifestError(
            f"no consent manifest for {slug!r}. An account without one cannot ask for "
            f"consent, so it cannot be connected: add {path}."
        ) from None
    except json.JSONDecodeError as exc:
        raise ManifestError(f"{path} is not valid JSON: {exc}") from None

    if not isinstance(raw, dict):
        raise ManifestError(f"{path} is not a JSON object.")
    missing = [field for field in REQUIRED if field not in raw or raw[field] in (None, "", [])]
    if missing:
        raise ManifestError(
            f"{path} is missing {', '.join(missing)}. Every one of those is something the "
            f"owner is being asked to agree to; a card that renders a blank there asks for "
            f"agreement to a shorter promise than the one on disk."
        )
    return Manifest(slug=slug, raw=raw)


def connector_name(slug: str) -> str:
    """The display name of the connector whose consent manifest is `slug`, or "".

    A secret of that name is the connector's (hostd mints its token), whatever room-secret entry shares it."""
    path = manifest_dir() / f"{slug}.json"
    try:
        name = json.loads(path.read_text(encoding="utf-8"))["name"]
    except (OSError, ValueError, KeyError, TypeError):
        return ""
    return name if isinstance(name, str) else ""


def consent_scopes(slug: str) -> tuple[str, ...]:
    """The scopes consent `slug` asks for (none without a manifest); no card-field check, as hostd asks for exactly these."""
    try:
        scopes = json.loads((manifest_dir() / f"{slug}.json").read_text(encoding="utf-8"))["scopes"]
    except (OSError, ValueError, KeyError, TypeError):
        return ()
    return tuple(str(scope) for scope in scopes) if isinstance(scopes, list) else ()


def consent_floor(slug: str) -> tuple[str, ...]:
    """The scopes any sign-in for `slug` must ask for (`required`, else the whole card); None without a manifest."""
    try:
        raw = json.loads((manifest_dir() / f"{slug}.json").read_text(encoding="utf-8"))
        scopes = raw["scopes"]
        asked = [scope for scope in scopes if isinstance(scope, str)]
    except (OSError, ValueError, KeyError, TypeError):
        return ()
    named = raw.get("required")
    floor = [scope for scope in named if isinstance(scope, str) and scope in asked] if isinstance(named, list) else []
    return tuple(dict.fromkeys(floor or asked))


def consent_levels(slug: str) -> tuple[dict, ...]:
    """The sign-in levels the owner may pick (`{id, name, means, scopes}`, widest last), or none.

    Malformed rows, levels naming scopes the consent does not ask for, and levels leaving out the floor are
    dropped, since hostd would refuse them (`part_of_card`)."""
    try:
        raw = json.loads((manifest_dir() / f"{slug}.json").read_text(encoding="utf-8"))
        scopes, levels = set(raw["scopes"]), raw.get("levels") or []
    except (OSError, ValueError, KeyError, TypeError):
        return ()
    floor = set(consent_floor(slug))
    kept = []
    for level in levels if isinstance(levels, list) else []:
        if (isinstance(level, dict) and all(isinstance(level.get(key), str) and level[key] for key in ("id", "name", "means"))
                and isinstance(level.get("scopes"), list) and level["scopes"] and all(isinstance(s, str) for s in level["scopes"]) and set(level["scopes"]) <= scopes and floor <= set(level["scopes"])):
            kept.append(level)
    return tuple(kept)


def load_all() -> tuple[Manifest, ...]:
    """Every consent manifest on disk, by slug. Sorted, so a listing is stable between reads."""
    directory = manifest_dir()
    if not directory.is_dir():
        return ()
    return tuple(load(p.stem) for p in sorted(directory.glob("*.json")))

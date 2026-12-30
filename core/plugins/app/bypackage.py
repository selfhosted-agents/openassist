"""Install by package, up to the entry: the pinned tarball is fetched by the broker, checked, unpacked in memory, parsed closed and made
a checked-list-shaped entry, after which install follows the checked path.

Every refusal is an actionable sentence, nothing is written. One server, or a space and no server: several servers have no install
room yet, and a server beside a space is refused (`lint.rules`). A space-only package goes to the space route's card.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from core.plugins.app import lint
from core.plugins.domain import describe, package, tarball
from core.plugins.domain.block import Listed, Secret, parse_entry
from core.plugins.domain.package import BLOCK, Package, SpaceParser
from core.plugins.domain.risk import FLOOR
from core.workload.canonical import sha256_of

__all__ = ["Neighbours", "Opened", "listed", "own_secrets", "read"]


@dataclass(frozen=True)
class Opened:
    """A package that parsed: what it says, the files it was read from (for its skills) and the pin it hashed to."""

    package: Package[Any]
    files: Mapping[str, bytes]
    pin: tarball.Pin


@dataclass(frozen=True)
class Neighbours:
    """What a package is read beside: `names` it may not take (nor name a room like, as `<plugin>-<server>` is
    ambiguous); `secrets` others declare or waiting cards hold; `taken` the vault's answer for its secrets.

    A card says "held in the vault" for whoever names a secret, so naming another's is refused before the card."""

    names: Collection[str] = ()
    secrets: Callable[[str], Collection[str]] = field(default=lambda name: ())
    taken: Callable[[Sequence[Secret], str, str], Collection[str]] = field(default=lambda rows, plugin, origin: ())


def own_secrets(name: str, rows: Sequence[Secret], beside: Neighbours, what: str, origin: str, accepted: Collection[str] = ()) -> None:
    """Check that the secrets `rows` that `what` names for plugin `name` from `origin` are its own.

    None that the checked list, an installed plugin or a waiting card declares, or the vault keeps for another
    plugin or none. `accepted` names (an update's) are not asked again. `ValueError` says which;
    `VaultUnavailable` refuses."""
    if shared := sorted({row.name for row in rows} & set(beside.secrets(name))):
        raise ValueError(f"{name} names the secret {', '.join(shared)}, which the checked list or a connector already installed declares: {what}'s "
                         "secrets are its own, under names nothing else uses.")
    asked = [row for row in rows if row.name not in accepted]
    if asked and (kept := sorted(beside.taken(asked, name, origin))):
        raise ValueError(f"{name} names the secret {', '.join(kept)}, which the vault already keeps for another connector or for none: {what}'s secrets are "
                         "its own, under names nothing else uses. Forget it on the Vault page if it is not another connector's to keep.")


def _own_secrets(found: Package[Any], beside: Neighbours, origin: str) -> None:
    """A package's secrets are its own: the names `own_secrets` holds (a sign-in is refused before this, by `lint.rules`)."""
    own_secrets(found.name, [row for server in (found.block.servers if found.block else ()) for row in server.secrets], beside, "a package", origin)


def read(source: str, fetch: Callable[[str], bytes], beside: Neighbours, space: SpaceParser[Any] | None = None) -> Opened:
    """The package `source` pins; `ValueError` for each way it is not installable, `Unavailable` when unfetchable.

    `beside` is what it must not claim; without `space` a package carrying a space is refused."""
    pinned = tarball.pin(source)
    files = tarball.unpack(fetch(pinned.url), pinned.sha256)
    found: Package[Any] = package.parse(files, space=space)
    if found.name in beside.names or any(room in beside.names for room in found.rooms):
        raise ValueError(f"{found.name} is the name of a connector on the checked list or one already installed (or a room of its servers would be), "
                         "so this package is not installed under it.")
    if problems := lint.rules(found):
        # The owner reads this, not the author: the package and what is wrong, without the author's fix.
        raise ValueError(f"{found.name}: {problems[0].what}.")
    _own_secrets(found, beside, source)
    return Opened(found, files, pinned)


def listed(opened: Opened) -> Listed:
    """The source for `opened`, which `read` has held to one server."""
    raw = _entry_of(opened.package, opened.files, opened.pin.sha256)
    said = describe.summary(opened.package.description)
    try:
        # The manifest's description is the entry's blurb and no part of what is hashed or staged (`byname.listed`).
        entry = parse_entry({**raw, **({"blurb": said} if said else {})})
    except ValueError as exc:
        raise ValueError(f"This package does not make an entry a room can be started from ({exc}).") from None
    return Listed(entry, sha256_of(raw), raw)


def _entry_of(found: Package[Any], files: Mapping[str, bytes], sha256: str) -> dict[str, Any]:
    """The checked-list-form entry for a one-server package, from its own files only: block, launch, the floor tier
    (no upstream), and the manifest's version, else the sha256."""
    (started,) = found.launches
    return {"name": found.name, "tier": FLOOR.value, "block": json.loads(files[BLOCK]), "launch": started.to_dict(),
            **({"version": found.version} if found.version else {"digest": f"sha256:{sha256}"})}

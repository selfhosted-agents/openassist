"""Install step one: from a source (`checked:<name>`, `registry:<name>`, `package:<url>#sha256=<hex>`, `line:<text>`) to the sealed spec
the owner is shown.

The console resolves the source, has the broker hold the image, and starts an install room (no host, secret
or mount) to list the server's tools; a registry name becomes an entry like a checked one once the broker
has built it. The origin is read once (`origin.of`) and carried. The room runs on a ticket the sentinel mints
for the install's own principal, never from the agent. The broker's report is the only source of the image
key and tool list; `entryspec.propose` pins them, and a pin that is not the list's hash ends the install. The
tier is the risk profile's (`score`), recomputed by accept. Nothing is written to the store here.
"""

from __future__ import annotations

import contextlib
import re
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from typing import Any, TYPE_CHECKING

from core.plugins.app import byname, bypackage, roomspec
from core.plugins.domain import describe, entryspec, infer, installcard, origin, registry_entry, risk, toolspin
from core.plugins.domain.block import SEVERAL_SERVERS, CheckedEntry, Listed, Server
from core.plugins.domain.canonical import SpecError
from core.plugins.domain.effects import Effect
from core.plugins.domain.image import Image
from core.plugins.domain.origin import Origin
from core.plugins.domain.paste import Line
from core.plugins.domain.registry import Resolved, ResolveError
from core.plugins.domain.secret import Secret
from core.plugins.domain.skill import Bundle
from core.plugins.domain.workload_spec import WorkloadSpec
from core.plugins.ports import (Held, Registry, Rooms, SpaceRefused, SpaceRoute, Staging, Started, Tickets, Unavailable, Vault, VaultUnavailable)

if TYPE_CHECKING:
    from core.plugins.adapters.bundles import StagedBundles

__all__ = ["Installed", "InstallError", "SOURCE_MAX", "STEPS", "SpaceOnly", "Update", "beside", "opened", "own_secrets", "pasted_source", "resolve", "run",
           "score", "space_only", "trace_of"]

SOURCE_MAX = byname.SOURCE_MAX
#: The steps an install reports, in order.
STEPS = ("resolving", "pulling", "checking", "card")
_SOURCE = re.compile(r"checked:([a-z0-9][a-z0-9-]{0,63})")
_NO_SOURCE = ("A connector is added from the checked list, by a registry name, from a package or by a pasted line: its source is checked:<name>, "
              "registry:<name>, package:<https url>#sha256=<hex> or line:<text>.")


class InstallError(Exception):
    """The install stopped, and why in a sentence the owner can act on."""


@dataclass(frozen=True)
class Update:
    """What an update adds: the accepted version, what it can now do that it could not (`growth.grown`), and the base spec's digest."""

    previous: str
    grown: tuple[str, ...]
    base: str


@dataclass(frozen=True)
class Installed:
    """What the owner is shown and what accepting writes: the entry, the spec proposed for it, and the tools its server sent."""

    origin: Origin
    entry: CheckedEntry
    #: The entry's source digest (`block.Listed.source_digest`), which the spec's `pins.manifest` records.
    source_digest: str
    spec: WorkloadSpec
    tools: tuple[Mapping[str, Any], ...]
    #: Where each tool starts and where its direction came from (`entryspec.propose`): worked out once, here, and read by the card.
    effects: tuple[Effect, ...]
    #: The risk profile's answer, which is the spec's tier: worked out once here, shown on the card, and recomputed by accept.
    assessment: risk.Assessment
    #: The skills the plugin brings (none from a checked entry), staged for accept to register.
    skills: tuple[Bundle, ...] = ()
    #: What a package brings that is not loaded (`commands`, `agents`, `hooks`), which the card lists under what it cannot do.
    not_loaded: tuple[str, ...] = ()
    #: The rooms a package's servers would be named (`<plugin>-<server>`), which accept refuses to share with a plugin already installed.
    rooms: tuple[str, ...] = ()
    #: The names of the secrets the vault held when the card was filed: part of the card the owner read, so part of what accept compares.
    held: frozenset[str] = frozenset()
    #: The hosts the sentinel did not admit when the card was filed, which the card says keep the plugin off (`admission.unadmitted`).
    unadmitted: tuple[str, ...] = ()
    #: Set when this proposes a new pin for a plugin that is installed (`app/update.py`); its card is the `PLUGIN:update` one.
    update: Update | None = None

    @property
    def source(self) -> str:
        return self.origin.text

    def card(self) -> dict[str, Any]:
        """`preview.plugin` of this install's `PLUGIN:install` (or `PLUGIN:update`) approval. The one definition: the filing and the accept both read it."""
        return installcard.build(self.entry, self.origin, self.spec, self.tools, self.effects, self.assessment, held=self.held,
                                 skills=self.skills, not_loaded=self.not_loaded, unadmitted=self.unadmitted,
                                 update=(self.update.previous, self.update.grown) if self.update else None)


@dataclass(frozen=True)
class SpaceOnly:
    """What a space-only source installs: the card alone; accepting asks the route to write that space."""

    name: str
    shown: Mapping[str, Any]
    #: What the route's parser made of a package's `space.json`, and the package's source; `None` and empty for a space of the checked list.
    space: Any = None
    source: str = ""

    def card(self) -> dict[str, Any]:
        return dict(self.shown)


def space_only(source: str, spaces: SpaceRoute | None) -> SpaceOnly | None:
    """The install of `source` when it names a checked space, else `None`; `InstallError` when the name is taken."""
    where = origin.of(source)
    if spaces is None or where is None or not where.checked or where.name not in spaces.names():
        return None
    try:
        return SpaceOnly(where.name, spaces.card(where.name))
    except SpaceRefused as exc:
        raise InstallError(str(exc)) from None


def opened(source: str, *, rooms: Rooms, beside: Callable[[], bypackage.Neighbours], spaces: SpaceRoute | None) -> SpaceOnly | bypackage.Opened | None:
    """A `package:` source read once, first: the space-only card when it carries a space and no server (high tier: nobody
    reviewed it), else the package for `run`. `None` for other sources or with no space route. `InstallError` for a
    refused package, a server beside a space included."""
    where = origin.of(source)
    if spaces is None or where is None or not where.package:
        return None
    found = _opened(source, rooms, beside(), spaces.parse)
    if found.package.launches:
        return found
    try:
        return SpaceOnly(found.package.name, spaces.offered(found.package.space, source), found.package.space, source)
    except SpaceRefused as exc:
        raise InstallError(str(exc)) from None


def score(where: Origin, entry: CheckedEntry, tools: Sequence[Mapping[str, Any]], profile: risk.Profile, today: date) -> risk.Assessment:
    """The risk profile's answer, here and again in accept. Registry entries have every field inferred (the floor reads
    that); packages and registry servers are another publisher's."""
    if where.checked:
        return risk.assess_entry(entry, tools, profile, today)
    return risk.assess_entry(entry, tools, profile, today, publisher=risk.Publisher.OTHER, inferred=infer.MARKS if where.inferred else (),
                             unreviewed=where.package)


def trace_of(job: str) -> str:
    """The turn an install's tickets are minted for."""
    return installcard.TRACE_PREFIX + job


def resolve(source: str, listed: Mapping[str, Listed]) -> Listed:
    """The checked entry `source` names, and never by searching the list."""
    match = _SOURCE.fullmatch(source)
    if match is None:
        raise InstallError(_NO_SOURCE)
    found = listed.get(match[1])
    if found is None:
        raise InstallError(f"{match[1]} is not on the checked list.")
    if found.setup:
        raise InstallError(found.setup)
    return found


def _listing(found: Listed, rooms: Rooms, tickets: Tickets, trace: str) -> Started:
    room = roomspec.install_room(found.entry, found.source_digest).spec
    try:
        started = rooms.start(room, tickets.mint(room, trace), trace)
    except Unavailable as exc:
        raise InstallError(f"Its tools could not be listed: {exc}") from None
    try:
        # The broker reports a list and the hash of it; a hash that is not the list's is a broker this console should not believe.
        if toolspin.pin_of_list(started.tools) != started.pin:
            raise InstallError("Its tools could not be checked: the rooms broker's pin is not the hash of the list it sent.")
        return started
    except ValueError:
        raise InstallError("Its tools could not be checked: the server listed a tool twice, or one with no name.") from None
    finally:
        # A room the broker's own sweep would end anyway if this call cannot reach it.
        with contextlib.suppress(Unavailable):
            rooms.stop(started.room)


def _said(entry: CheckedEntry, started: Started, where: Origin) -> CheckedEntry:
    """`entry` with the server's own one-line summary as its blurb where the source gave none, cleaned like the source's
    (`describe.summary`); a checked plugin keeps the list's blurb."""
    said = describe.summary(started.summary)
    return replace(entry, blurb=said) if said and not entry.blurb and not where.checked else entry


def _stage(staging: Staging, found: Listed) -> None:
    try:
        staging.stage(found.entry.name, found.raw)
    except (OSError, ValueError):
        raise InstallError("The install room could not be prepared: the connector's source could not be written.") from None


def _only(found: Listed) -> Server:
    if len(found.entry.block.servers) != 1:
        raise InstallError(f"{found.entry.name}: {SEVERAL_SERVERS}")
    return found.entry.block.servers[0]


def _sought(name: str, registry: Registry | None, known: Callable[[], infer.KnownHosts] | None,
            taken: Collection[str]) -> tuple[Resolved, infer.Inference]:
    """The registry's record of `name` and what inference gives its room: `InstallError` for a record that installs nothing."""
    if registry is None or known is None:
        raise InstallError("A connector cannot be added by its registry name here.")
    try:
        return byname.read(name, registry, known(), taken)
    except (ResolveError, Unavailable) as exc:
        raise InstallError(str(exc)) from None


def _pasted(text: str, taken: Collection[str]) -> tuple[Resolved, infer.Inference]:
    try:
        return byname.pasted(text, taken)
    except ResolveError as exc:
        raise InstallError(str(exc)) from None


def pasted_source(raw: str, latest: Callable[[Line], str]) -> str:
    """The `line:` source for what a person pasted (`byname.source_of`), or `InstallError` saying why there is none."""
    try:
        return byname.source_of(raw, latest)
    except ResolveError as exc:
        raise InstallError(str(exc)) from None
    except Unavailable as exc:
        raise InstallError(f"The line names no version and its package registry could not be asked for one: {exc}") from None


def _held(rooms: Rooms, image: Image) -> Held:
    try:
        return rooms.pull(image)
    except Unavailable as exc:
        raise InstallError(f"The image could not be fetched: {exc}") from None


def _made(sought: tuple[Resolved, infer.Inference], held: Held) -> Listed:
    """The source made of the registry's record once the broker has built the package and reported the programs in it."""
    try:
        return byname.listed(*sought, held.bins)
    except ResolveError as exc:
        raise InstallError(str(exc)) from None


def _opened(source: str, rooms: Rooms, beside: bypackage.Neighbours, space: Callable[[object], Any] | None = None) -> bypackage.Opened:
    """The package `source` pins, fetched by the broker, checked against its sha256 and parsed: `InstallError` for each way it is not one."""
    try:
        return bypackage.read(source, rooms.package, beside, space)
    except VaultUnavailable as exc:
        raise InstallError(str(exc)) from None
    except Unavailable as exc:
        raise InstallError(f"The package could not be fetched: {exc}") from None
    except ValueError as exc:
        raise InstallError(f"The package is refused: {exc}") from None


def beside(listed: Mapping[str, Listed], installed: Callable[[], Collection[str]], claimed: Callable[[str], Collection[str]],
            vault: Vault | None, spaces: SpaceRoute | None) -> bypackage.Neighbours:
    """What a package or registry server may not collide with or claim: checked names and spaces, installed plugins, and
    secrets others declare or the vault keeps for another plugin."""
    declared = {row.name for found in listed.values() for server in found.entry.block.servers for row in server.secrets}
    names = {*listed, *installed(), *(spaces.names() if spaces else ())}
    return bypackage.Neighbours(names, lambda name: {*declared, *claimed(name)}, vault.taken if vault else lambda rows, plugin, origin: ())


def own_secrets(name: str, rows: Sequence[Secret], beside: bypackage.Neighbours, where: Origin, accepted: Collection[str] = ()) -> None:
    """A registry server's secrets are its own (`bypackage.own_secrets`), checked before any pull; an unaskable vault
    refuses. `accepted` is what an update's plugin already holds."""
    try:
        bypackage.own_secrets(name, rows, beside, "a registry server", where.text, accepted)
    except (ValueError, VaultUnavailable) as exc:
        raise InstallError(str(exc)) from None


def _acquired(where: Origin, source: str, listed: Mapping[str, Listed], rooms: Rooms, registry: Registry | None,
              known: Callable[[], infer.KnownHosts] | None, beside: Callable[[], bypackage.Neighbours], spaces: SpaceRoute | None,
              step: Callable[[str], None], read: bypackage.Opened | None = None,
              fetching: Callable[[Image], None] = lambda _: None) -> tuple[Listed, bypackage.Opened | None]:
    """The source and its held image: a checked entry, a built registry record, or a fetched package (also returned for
    its skills). `fetching` is told the image first, so the page names what it waits on."""

    def pulled(image: Image) -> Held:
        step("pulling")
        fetching(image)
        return _held(rooms, image)

    if where.checked:
        found = resolve(source, listed)
        pulled(_only(found).image)
        return found, None
    if where.inferred:
        taken = {*listed, *(spaces.names() if spaces else ())}
        sought = _sought(where.name, registry, known, taken) if where.registry else _pasted(where.name, taken)
        own_secrets(registry_entry.plugin_name(sought[0].name), sought[1].secrets, beside(), where)
        return _made(sought, pulled(sought[0].image)), None
    opened = read or _opened(source, rooms, beside())
    try:
        found = bypackage.listed(opened)
    except ValueError as exc:
        raise InstallError(f"The package is refused: {exc}") from None
    pulled(_only(found).image)
    return found, opened


def _skills(bundles: StagedBundles | None, job: str, opened: bypackage.Opened | None) -> tuple[Bundle, ...]:
    """The package's skill folders, staged for accept; one naming `always:` is refused (only bundled skills ride every turn)."""
    if opened is None or not opened.package.skills:
        return ()
    if bundles is None:
        raise InstallError("A package's skills cannot be staged here.")
    try:
        staged = bundles.stage(job, opened.files, opened.package.skills)
    except OSError:
        raise InstallError("The package's skills could not be written to this console's disk.") from None
    if always := [b.name for b in staged if b.always]:
        bundles.clear(job)
        raise InstallError(f"The package's skill {always[0]} asks to apply to every conversation (always:), which only a built-in skill may, "
                           "so nothing was installed.")
    return staged


def run(source: str, *, listed: Mapping[str, Listed], rooms: Rooms, tickets: Tickets, staging: Staging, profile: Callable[[], risk.Profile],
        today: Callable[[], date], job: str, step: Callable[[str], None] = lambda _: None, registry: Registry | None = None,
        known: Callable[[], infer.KnownHosts] | None = None, bundles: StagedBundles | None = None,
        installed: Callable[[], Collection[str]] = tuple, claimed: Callable[[str], Collection[str]] = lambda _: (),
        vault: Vault | None = None, spaces: SpaceRoute | None = None, read: bypackage.Opened | None = None,
        fetching: Callable[[Image], None] = lambda _: None) -> Installed:
    """Resolve, hold the image, list tools in the install room, score, propose the spec. `InstallError` is the owner's
    sentence; an unreadable profile is `StoreError`.

    `registry`/`known` serve registry sources, `bundles` package skills; `installed`/`claimed` are names a package may
    not take. Nothing may take a checked space's name (`spaces`). `read` is a package `opened` already read."""
    step("resolving")
    if (where := origin.of(source)) is None:
        raise InstallError(_NO_SOURCE)
    found, opened = _acquired(where, source, listed, rooms, registry, known, lambda: beside(listed, installed, claimed, vault, spaces), spaces, step,
                              read, fetching)
    step("checking")
    trace = trace_of(job)
    try:
        _stage(staging, found)
        started = _listing(found, rooms, tickets, trace)
    except SpecError as exc:
        raise InstallError(str(exc)) from None
    finally:
        # A source that stays would admit a room nobody is listing for: a failed clear is the next start's sweep.
        with contextlib.suppress(OSError):
            staging.clear(found.entry.name)
        tickets.release(trace)
    step("card")
    entry = _said(found.entry, started, where)
    assessment = score(where, entry, started.tools, profile(), today())
    try:
        spec, shown = entryspec.propose(entry, found.source_digest, started.tools, started.closure, assessment.tier, where)
    except SpecError as exc:
        raise InstallError(str(exc)) from None
    return Installed(where, entry, found.source_digest, spec, started.tools, shown, assessment, _skills(bundles, job, opened),
                     opened.package.not_loaded if opened else (), opened.package.rooms if opened else ())

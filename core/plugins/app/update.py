"""Update: the owner's tap brings an installed plugin to the pin its source names now, and nothing else does.

`begin` checks the plugin is whole, its source rereadable and (where knowable) moved. The update then runs as
an install does and is measured against the accepted spec (`growth.grown`). Anything grown (host, scope,
secret, folder or write, memory, a non-read tool, tier, a card argument) files a `PLUGIN:update` card and
writes nothing until tapped; equal or narrower is written at once, logged, the tap on Update being consent.
Settings are carried, and a plugin changed meanwhile is not overwritten.

`preview` reads, before the tap, the versions and images and what the checked entry now grows. The source is
the spec's recorded origin, never the name: checked entries by digest; registry records built by the broker
(so known only after the build, and no row offer); a package has no update, its sha256 is its pin.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Collection, Mapping
from datetime import date
from typing import TYPE_CHECKING, Any

from core.plugins.app import install
from core.plugins.app.accept import apply_update, told
from core.plugins.app.install import Installed, InstallError, Update
from core.plugins.app.installs import FAILED, INSTALLED, NEEDS_ACCEPT, Install, Installs, attempt
from core.plugins.domain import entryspec, growth, infer, installcard, origin
from core.plugins.domain.canonical import SpecError
from core.plugins.domain.image import Image
from core.plugins.domain.risk import Profile
from core.plugins.domain.stored import version_of, whole
from core.plugins.ports import Changes, Registry, Rooms, Sentinel, Staging, Tickets, Vault

if TYPE_CHECKING:
    from core.plugins.adapters.policystore import PolicyStore
    from core.plugins.domain.block import Listed

__all__ = ["AtThePin", "Refusal", "begin", "execute", "pin_of", "preview", "run"]


_PINNED = "{} came from a package or a pasted line, which pins it: another one is another source, so there is no newer pin to update to."


class Refusal(Exception):  # noqa: N818
    """An update not started: `kind` `missing` or `state`; `code` is stable."""

    def __init__(self, kind: str, code: str, why: str) -> None:
        super().__init__(why)
        self.kind, self.code = kind, code


class AtThePin(InstallError):  # noqa: N818
    """The source names the pin the plugin is at, which only building it could show for a registry name."""


def pin_of(where: origin.Origin, listed: Mapping[str, Listed]) -> str | None:
    """The source digest `where` names now (checked entries only); `None` for registry and package sources.

    `InstallError` for an unreadable checked source."""
    if not where.checked:
        return None
    return install.resolve(where.text, listed).source_digest


def begin(name: str, *, store: PolicyStore, listed: Mapping[str, Listed]) -> str:
    """The source of plugin `name` if it can be updated now; `Refusal` when not installed, off, unreadable or already at the pin."""
    plugin = store.read(name)
    if plugin is None or not whole(plugin.spec):
        if name not in store.names():
            raise Refusal("missing", "no_such_plugin", "No connector by that name.")
        raise Refusal("state", "plugin_off", f"{name} is off: its files are not whole, so there is no accepted pin to update from.")
    where = origin.recorded(plugin.spec.origin, name)
    if where.package or where.line:
        raise Refusal("state", "up_to_date", _PINNED.format(name))
    try:
        pin = pin_of(where, listed)
    except InstallError as exc:
        raise Refusal("state", "source_not_updatable", str(exc)) from None
    assert plugin.spec.pins is not None
    if pin is not None and pin == plugin.spec.pins.manifest:
        raise Refusal("state", "up_to_date", f"{name} is already at the pin its source names.")
    return where.text


def preview(name: str, *, store: PolicyStore, listed: Mapping[str, Listed], profile: Profile, today: date) -> dict[str, Any]:
    """What Update would change, before anything is fetched: `{name, from, to, grows}`.

    `grows` is measured over the current tools (new tools show only once built, as a card). `to` and `grows`
    are `None` when unknowable before the build. `Refusal` where `begin` would refuse."""
    begin(name, store=store, listed=listed)
    plugin = store.read(name)
    assert plugin is not None and plugin.spec.image is not None and plugin.spec.pins is not None
    out: dict[str, Any] = {"name": name, "from": {"version": version_of(plugin.spec), "image": plugin.spec.image.to_dict()}, "to": None, "grows": None}
    where = origin.recorded(plugin.spec.origin, name)
    if not where.checked:
        return out
    found = install.resolve(where.text, listed)
    servers = found.entry.block.servers
    out["to"] = {"version": installcard.checked_at(found.entry), **({"image": servers[0].image.to_dict()} if len(servers) == 1 else {})}
    try:
        tier = install.score(where, found.entry, plugin.tools, profile, today).tier
        proposed, _ = entryspec.propose(found.entry, found.source_digest, plugin.tools, plugin.spec.pins.closure, tier, where)
    except (SpecError, ValueError):
        return out
    return {**out, "grows": list(growth.grown(plugin.spec, proposed))}


def run(name: str, source: str, *, store: PolicyStore, listed: Mapping[str, Listed], rooms: Rooms, tickets: Tickets, staging: Staging,
        profile: Callable[[], Profile], today: Callable[[], date], job: str, step: Callable[[str], None], registry: Registry | None = None,
        known: Callable[[], infer.KnownHosts] | None = None, vault: Vault | None = None,
        claimed: Callable[[str], Collection[str]] = lambda _: (), fetching: Callable[[Image], None] = lambda _: None) -> Installed:
    """The new pin as an install proposes it, with what it grew; `AtThePin` when unchanged.

    A registry server's update is held to its secrets being its own (`claimed`, `vault`), again at the tap and
    under the store's lock on write."""
    plugin = store.read(name)
    if plugin is None or not whole(plugin.spec) or plugin.spec.pins is None:
        raise InstallError(f"{name} is not an installed connector that is on, so there is nothing to update.")
    came = origin.recorded(plugin.spec.origin, name)
    if came.text != source:
        raise InstallError(f"{name} is no longer the connector of {source}, so nothing was updated.")
    if came.package or came.line:
        raise AtThePin(_PINNED.format(name))
    done = install.run(source, listed=listed, rooms=rooms, tickets=tickets, staging=staging, profile=profile, today=today, job=job, step=step,
                       registry=registry, known=known, fetching=fetching)
    if done.entry.name != name:
        raise InstallError(f"{source} is no longer named {name}, so nothing was updated.")
    if done.source_digest == plugin.spec.pins.manifest:
        raise AtThePin(f"{name} is already at the pin its source names.")
    if not came.checked:
        install.own_secrets(name, done.spec.secrets or (), install.beside(listed, tuple, claimed, vault, None), came, plugin.spec.secret_names)
    return dataclasses.replace(done, update=Update(version_of(plugin.spec), growth.grown(plugin.spec, done.spec), plugin.spec.identity.digest))


def execute(installs: Installs, kept: Install, *, name: str, store: PolicyStore, load: Callable[[], Mapping[str, Listed]], rooms: Rooms,
            tickets: Tickets, staging: Staging, profile: Callable[[], Profile], today: Callable[[], date],
            file: Callable[[str, dict[str, Any]], int | None], vault: Vault, changes: Changes, sentinel: Sentinel,
            registry: Registry | None = None, known: Callable[[], infer.KnownHosts] | None = None,
            claimed: Callable[[str], Collection[str]] = lambda _: (), landed: Callable[[str], None] = lambda _: None) -> None:
    """Run one update: a card when something grew, else the plugin written and reloaded.

    `landed` is told before it settles, so a space's watch rules restart first; its failure is only logged."""

    def work() -> None:
        try:
            done = run(name, kept.source, store=store, listed=load(), rooms=rooms, tickets=tickets, staging=staging, profile=profile, today=today,
                       job=kept.id, step=lambda step: installs.step(kept.id, step), registry=registry, known=known, vault=vault, claimed=claimed,
                       fetching=lambda image: installs.fetching(kept.id, image.to_dict()))
        except AtThePin as exc:
            installs.settle(kept.id, INSTALLED, says=str(exc))
            return
        done = dataclasses.replace(done, held=vault.held(done.spec.secrets or (), name, done.origin.text))
        assert done.update is not None
        if done.update.grown:
            card_id = file(kept.id, done.card())
            if card_id is None:
                installs.settle(kept.id, FAILED, error="The card could not be filed.")
            else:
                installs.settle(kept.id, NEEDS_ACCEPT, card_id=card_id, result=done)
            return
        says = apply_update(done, store=store, rooms=rooms, changes=changes)
        loaded = sentinel.reload()
        told(landed, name, kept.id)
        installs.settle(kept.id, INSTALLED, says=says + (f" The sentinel has not loaded it yet ({loaded}); it stays off until it does." if loaded else ""))

    attempt(installs, kept, work)

"""Install step two: the owner's tap writes the plugin store, registers the skills and has the sentinel reload.

It acts on the console's own install record, never on an approvals row (the agent can write those). The row
gives only the card shown, to compare: accept refuses unless that card is exactly what the install builds,
the risk profile scores the plugin as the card said (a moved profile, aged release or altered record ends
it), the block and tier still make the spec, and each effect agrees with the spec's sealed direction. It
writes that spec, the server's tool list, and per-tool postures as shown or chosen (`effects.chosen`).

An update's tap holds the same, and replaces the installed plugin by its `rev`, carrying the owner's
settings; `apply_update` also writes a no-card update. Hosts need no check here: the Go build holds shipped
hosts to the allowlist, and a package's hosts are admitted by this tap for its room alone.
"""

from __future__ import annotations

import dataclasses
import logging
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, TYPE_CHECKING

from core.plugins.app.install import Installed, InstallError, SpaceOnly, score
from core.plugins.app.installs import FAILED, INSTALLED, Installs
from core.plugins.app.switch import held_off
from core.plugins.domain import admission, effects, entryspec, growth, risk
from core.plugins.domain.block import Listed
from core.plugins.domain.canonical import SpecError, intact
from core.workload.canonical import canonical
from core.plugins.domain.secret import Secret, SecretKind
from core.plugins.domain.settings import Posture, Settings
from core.plugins.domain.stored import version_of
from core.plugins.domain.workload_spec import WorkloadSpec
from core.plugins.ports import (Changes, ClashError, ConflictError, Connect, Consent, Rooms, Sentinel, SpaceRefused, SpaceRoute, StoreError, Unavailable, Vault, VaultUnavailable)
from core.rooms.domain.ticket import wire_name

if TYPE_CHECKING:
    from core.plugins.adapters.bundles import StagedBundles
    from core.plugins.adapters.policystore import PolicyStore
    from core.plugins.adapters.skills import PluginSkills


__all__ = ["Accepted", "accept", "accept_update", "apply_update", "told"]

_log = logging.getLogger(__name__)
_UNEXPECTED = "Accepting stopped on an error this console did not expect, so nothing was installed; its log has the details."


@dataclass(frozen=True)
class Accepted:
    name: str
    #: Why the sentinel has not loaded the plugin, or empty when it has. A plugin it has not loaded is off, not wrong.
    not_loaded: str
    skills: tuple[str, ...]
    #: A consent flow for each `oauth` secret the vault did not hold, for the owner's browser to follow.
    connect: tuple[Consent, ...] = ()
    #: The hosts the sentinel does not admit, which keep the plugin off however well the reload went (`admission.unadmitted`).
    unadmitted: tuple[str, ...] = ()
    #: A space (`docs/specs/spaces.md`) and not a plugin: nothing was started, loaded or connected.
    space: bool = False
    #: The tools whose Allow, chosen on the card, was not taken because its warning was not confirmed: each stayed where the card showed it.
    held_back: tuple[str, ...] = ()


def _profile(read: Callable[[], risk.Profile]) -> risk.Profile:
    try:
        return read()
    except StoreError as exc:
        raise InstallError(f"A file this build ships could not be read ({exc}), so nothing was installed.") from None


def _scored(done: Installed, profile: risk.Profile, today: date) -> risk.Assessment:
    """What the profile scores the install's entry and tools now, which has to be what the card was built from."""
    again = score(done.origin, done.entry, done.tools, profile, today)
    if again != done.assessment:
        raise InstallError(f"{done.entry.name} now scores {again.tier.value} ({again.reason}), and its card showed {done.assessment.tier.value} "
                           f"({done.assessment.reason}), so nothing was installed. Add it again.")
    return again


def _listed(done: Installed, load: Callable[[], Mapping[str, Listed]]) -> None:
    """The checked list still has the card's entry at its digest; a registry install or package name must still be off it."""
    try:
        found = load().get(done.entry.name)
    except StoreError as exc:
        raise InstallError(f"The checked list could not be read ({exc}), so nothing was installed.") from None
    if done.origin.checked:
        changed = found is None or found.source_digest != done.source_digest or found.entry != done.entry
    else:
        changed = found is not None
    if changed:
        raise InstallError(f"The checked list changed since this card was filed, so {done.entry.name} is not what it showed. Add it again.")


def _agrees(done: Installed, shown: Mapping[str, Any], load: Callable[[], Mapping[str, Listed]], profile: risk.Profile,
            today: date) -> WorkloadSpec:
    """The spec to write, once card, block, tier and effects agree; `InstallError` says which did not."""
    entry, spec = done.entry, done.spec
    _listed(done, load)
    scored = _scored(done, profile, today)
    if spec.pins is None or spec.tier is not scored.tier or not intact(spec):
        raise InstallError(f"The spec for {entry.name} is not the one its checked entry makes, so nothing was installed.")
    sealed = dict(spec.directions or ())
    for effect in done.effects:
        if sealed.get(effect.name) is not effect.direction:
            raise InstallError(f"{effect.name} is shown as {effect.direction.value}, which is not the direction the spec seals for it, "
                               "so nothing was installed.")
    try:
        again, effects = entryspec.propose(entry, done.source_digest, done.tools, spec.pins.closure, scored.tier, done.origin)
    except SpecError as exc:
        raise InstallError(str(exc)) from None
    if again != spec or effects != done.effects:
        raise InstallError(f"{entry.name} no longer makes the spec this card showed, so nothing was installed.")
    if canonical(done.card()) != canonical(dict(shown)):
        raise InstallError("The card in the queue is not the card this console built for the install, so nothing was installed. "
                           "Add the connector again.")
    return spec


def _vault_keeps_none_of_it(vault: Vault, name: str, rows: Sequence[Secret], origin: str, accepted: Collection[str]) -> None:
    """A registry or package plugin's tokens are still its own at the tap (`own_secrets`); an unaskable vault refuses.

    The vault is another process, so this is the last look; hostd's start (`roomsecrets._lent`) is the wall."""
    try:
        kept = sorted(vault.taken([row for row in rows if row.name not in accepted], name, origin))
    except VaultUnavailable as exc:
        raise InstallError(f"{exc} This card changed nothing.") from None
    if kept:
        raise InstallError(f"{kept[0]} is a secret the vault keeps for another connector or for none, and this connector's is its own, so this card changed nothing.")


def _consents(spec: WorkloadSpec, connect: Connect) -> tuple[Secret, ...]:
    """The `oauth` secrets given, each consent asking for exactly the card's scopes in the manifest's spelling
    (`tests/plugins/test_checked_consents.py`)."""
    rows = tuple(row for row in spec.secrets or () if row.kind is SecretKind.OAUTH)
    for row in rows:
        asked, shown = set(connect.scopes(row.name)), set(row.scopes)
        if asked - shown:
            raise InstallError(f"Connecting {row.name} would ask for {', '.join(sorted(asked - shown))}, which the card did not show, "
                               "so nothing was installed.")
        if shown - asked:
            raise InstallError(f"The consent for {row.name} no longer asks for {', '.join(sorted(shown - asked))}, which the card "
                               "showed, so nothing was installed.")
    return rows


def _write(store: PolicyStore, spec: WorkloadSpec, done: Installed, settings: Settings) -> None:
    name = spec.identity.name
    try:
        # What a package or a registry server names is held to being its own again under the store's write lock: the checks before are early refusals.
        store.install(spec, done.tools, settings, rev=None, exclusive=not done.origin.checked, rooms=done.rooms)
    except ClashError as exc:
        raise InstallError(str(exc)) from None
    except ConflictError:
        raise InstallError(f"{name} was installed while this card waited, so this card changed nothing.") from None
    except ValueError as exc:
        raise InstallError(f"The connector store would not take {name} ({exc}).") from None
    except OSError as exc:
        raise InstallError(f"The connector store could not be written ({type(exc).__name__}).") from None


def _allowed(spec: WorkloadSpec, changes: Changes | None) -> None:
    """Log a tap on a card naming an owner-network host as plugin activity, best effort, after the write."""
    if changes is None:
        return
    for row in spec.lan:
        try:
            changes.record(spec.identity.name, f"Allowed {row.line} on your network for this connector's room alone"
                           f"{', unencrypted across your network' if row.scheme == 'http' else ''}.")
        except StoreError:
            _log.warning("plugin %s: the line for %s could not be kept", spec.identity.name, row.host)


def _install(done: Installed, shown: Mapping[str, Any], *, by: str, load: Callable[[], Mapping[str, Listed]], profile: risk.Profile,
             today: date, store: PolicyStore, skills: PluginSkills, connect: Connect, vault: Vault, sentinel: Sentinel,
             admitted: Callable[[], Collection[str]] | None = None,
             postures: Mapping[str, tuple[Posture, bool]] | None = None, changes: Changes | None = None) -> tuple[Accepted, tuple[Secret, ...]]:
    """Skills first (a skill that will not register leaves no plugin, and a failed write takes them back), then the
    plugin with `postures` held to `effects.chosen`, then the sentinel's reload, so `installed` means already read."""
    spec = _agrees(done, shown, load, profile, today)
    name = spec.identity.name
    consents = _consents(spec, connect)
    if store.read(name) is not None:
        raise InstallError(f"{name} is already installed, so this card changed nothing.")
    if not done.origin.checked and (shared := sorted(set(spec.secret_names) & store.secret_names())):
        raise InstallError(f"{shared[0]} is a secret that a connector already installed declares, and a card says a secret is held for whoever names it, "
                           "so this card changed nothing.")
    if not done.origin.checked:
        _vault_keeps_none_of_it(vault, name, spec.secrets or (), done.origin.text, ())
    if clash := sorted(set(done.rooms) & set(store.names())):
        raise InstallError(f"{clash[0]} is a connector already installed, and a room of this package's servers would be named like it, so this card changed nothing.")
    try:
        written, held = effects.chosen(done.effects, done.tools, postures or {})
    except ValueError as exc:
        raise InstallError(f"{exc}, so nothing was installed.") from None
    settings = Settings(written)
    names = skills.register(name, [wire_name(name, tool) for tool in spec.tools], done.skills, by=by)
    try:
        _write(store, spec, done, settings)
    except Exception:
        skills.forget(name)
        raise
    _allowed(spec, changes)
    return Accepted(name, sentinel.reload(), names, unadmitted=admission.unadmitted(spec.egress, admitted(), spec.origin) if admitted else (), held_back=held), consents


def _space(done: SpaceOnly, shown: Mapping[str, Any], spaces: SpaceRoute | None) -> tuple[Accepted, tuple[Secret, ...]]:
    """The space-only route's write: the card is rebuilt from the checked list and written only if it is the card shown."""
    if spaces is None:
        raise InstallError("This console installs no spaces, so nothing was installed.")
    if canonical(done.card()) != canonical(dict(shown)):
        raise InstallError("The card in the queue is not the card this console built for the install, so nothing was installed. "
                           "Add the space again.")
    try:
        if done.space is not None:
            spaces.take(done.space, done.source, done.card())
        else:
            spaces.keep(done.name, done.card())
    except SpaceRefused as exc:
        raise InstallError(str(exc)) from None
    except StoreError as exc:
        raise InstallError(f"The space could not be written ({exc}), so nothing was installed.") from None
    return Accepted(done.name, "", (), space=True), ()


def told(landed: Callable[[str], None], name: str, job: str) -> None:
    """Tell a space's watch rules that plugin `name` was updated; a failure is logged and the update stands."""
    try:
        landed(name)
    except Exception:                                                                    # noqa: BLE001
        _log.exception("plugin update %s: telling what reads %s that it was updated failed", job, name)


def _claimed(installs: Installs, job: str, card_id: int, work: Callable[[Installed], tuple[Accepted, tuple[Secret, ...]]],
             space: Callable[[SpaceOnly], tuple[Accepted, tuple[Secret, ...]]] | None = None,
             bundles: StagedBundles | None = None, landed: Callable[[str], None] | None = None) -> tuple[Accepted, tuple[Secret, ...]]:
    """Claim the install for `card_id`, run `work` (`space` for a checked space), settle installed or failed.

    Staged skills are cleared either way; `landed` is told the name before the install settles."""
    kept = installs.claim(job, card_id)
    try:
        if kept.result is None:
            raise InstallError("This install holds nothing to write.")
        if isinstance(kept.result, SpaceOnly):
            if space is None:
                raise InstallError("This card is for a space, which only an install writes, so nothing was done.")
            done = space(kept.result)
        else:
            done = work(kept.result)
    except InstallError as exc:
        installs.settle(job, FAILED, error=str(exc), card_id=card_id)
        raise
    except Exception:                                                                    # noqa: BLE001
        _log.exception("plugin install %s: accepting stopped", job)
        installs.settle(job, FAILED, error=_UNEXPECTED, card_id=card_id)
        raise InstallError(_UNEXPECTED) from None
    finally:
        if bundles is not None:
            bundles.clear(job)
    if landed is not None:
        told(landed, done[0].name, job)
    installs.settle(job, INSTALLED, card_id=card_id)
    return done


def _flow(row: Secret, connect: Connect) -> Consent:
    """The card's last step for one grant: its levels when it offers some (no link before the owner picks one), else the whole card's link."""
    if offered := connect.levels(row.name, row.scopes):
        return Consent(row.name, service=row.service, scopes=row.scopes, levels=tuple(offered))
    return dataclasses.replace(connect.start(row.name, row.scopes), service=row.service, scopes=row.scopes)


def _connecting(done: Accepted, consents: tuple[Secret, ...], vault: Vault, connect: Connect) -> Accepted:
    """`done` with a consent flow for each `consents` secret the vault does not hold now, whatever the card said: the browser step, last, after the reload."""
    held = vault.held(consents, done.name, "")      # a consent's grant is not kept for a source: only a typed token is
    return dataclasses.replace(done, connect=tuple(_flow(row, connect) for row in consents if row.name not in held))


def accept(*, job: str, card_id: int, shown: Mapping[str, Any], by: str, installs: Installs, load: Callable[[], Mapping[str, Listed]],
           profile: Callable[[], risk.Profile], today: Callable[[], date], store: PolicyStore, skills: PluginSkills, sentinel: Sentinel, vault: Vault,
           connect: Connect, bundles: StagedBundles | None = None, admitted: Callable[[], Collection[str]] | None = None,
           spaces: SpaceRoute | None = None, postures: Mapping[str, tuple[Posture, bool]] | None = None, changes: Changes | None = None) -> Accepted:
    """Install what card `card_id` of install `job` showed (`shown`, tapped `by`).

    `admitted` is the sentinel's allowlist; `postures` the owner's per-tool choices; `changes` the activity log.
    `InstallError` says why nothing was installed. A checked space goes through `_space`."""
    done, consents = _claimed(installs, job, card_id, lambda held: _install(
        held, shown, by=by, load=load, profile=_profile(profile), today=today(), store=store, skills=skills, connect=connect, vault=vault,
        sentinel=sentinel, admitted=admitted, postures=postures, changes=changes), lambda held: _space(held, shown, spaces), bundles)
    return done if done.space else _connecting(done, consents, vault, connect)


# ------------------------------------------------------------------------------------------------------------------------ updates --


def _restart(name: str, rooms: Rooms) -> str:
    """Stop the plugin's rooms that are idle, so the next call starts one on the new pin; the words for any that could not be, or empty."""
    try:
        live = rooms.of(name)
        for room in live:
            if not room.busy:
                rooms.stop(room.id)
    except (Unavailable, OSError):
        return " Its rooms could not be reached, so one that is running keeps the old pin until it ends."
    busy = sum(room.busy for room in live)
    return f" {busy} running {'room keeps' if busy == 1 else 'rooms keep'} the old pin until the call ends." if busy else ""


def _holds(name: str, store: PolicyStore, kept: dict[str, Posture] | None, carried: Settings, landed: Settings) -> str:
    """For a plugin the owner switched Off (`kept` is its copy, `None` when it is not): keep what each tool comes back to, now the update has landed, and say which
    tools it held Off, or nothing. The copy is written after the update: one that cannot be leaves the update's new tools Off when the plugin is switched on,
    which is the safe way for it to fail."""
    if kept is None:
        return ""
    try:
        store.keep_postures(name, kept)
    except OSError:
        _log.warning("plugin %s: where its new tools start could not be kept after the update", name)
    held = sorted(tool for tool, posture in landed.tools if posture is not dict(carried.tools)[tool])
    one = len(held) == 1
    return f" It is switched off, so {', '.join(held)} start{'s' if one else ''} Off and come{'s' if one else ''} back with it." if held else ""


def apply_update(done: Installed, *, store: PolicyStore, rooms: Rooms, changes: Changes, tapped: bool = False) -> str:
    """Write the new pin over the installed plugin and return the activity sentence.

    The owner's current settings are carried; refused if the plugin or its settings moved since measured
    (`Update.base`). An update that grew reach is written only with `tapped`."""
    update, name = done.update, done.spec.identity.name
    if update is None:
        raise InstallError("This is not an update, so nothing was written.")
    if update.grown and not tapped:
        raise InstallError(f"This update lets {name} {'; '.join(update.grown)}, which only your tap on its card writes, so nothing was updated.")
    if done.skills:
        raise InstallError(f"{name} brings skills, which an update does not replace yet, so nothing was updated.")
    current = store.read(name)
    if current is None or current.spec.identity.digest != update.base:
        raise InstallError(f"{name} is not the connector this update was made for (it was changed or removed meanwhile), so nothing was updated. "
                           "Tap Update again.")
    carried = growth.carried(current.spec, current.settings, done.spec, done.effects)
    settings, kept = held_off(store, name, current.settings, carried)       # a plugin the owner switched Off stays Off, whatever the update brings
    try:
        # A registry server's update is held to its secrets being its own, under the store's write lock as its install was (`ClashError`).
        store.install(done.spec, done.tools, settings, rev=current.rev, exclusive=not done.origin.checked)
    except ClashError as exc:
        raise InstallError(str(exc)) from None
    except ConflictError:
        raise InstallError(f"{name}'s settings changed while it was updating, so nothing was updated. Tap Update again.") from None
    except ValueError as exc:
        raise InstallError(f"The connector store would not take {name} ({exc}).") from None
    except OSError as exc:
        raise InstallError(f"The connector store could not be written ({type(exc).__name__}).") from None
    # A new build under the same version is said as one: "from 0.1.0 to 0.1.0" reads as an update that did nothing.
    now = version_of(done.spec)
    moved = f"to a new build of {now}" if now == update.previous else f"from {update.previous} to {now}"
    says = (f"Updated {name} {moved}{', as its card showed' if tapped else ''}: "
            + (f"wider than before: {'; '.join(update.grown)}." if update.grown else "nothing it can reach grew, and each tool kept its position."))
    says += _holds(name, store, kept, carried, settings)
    says += _restart(name, rooms)
    try:
        changes.record(name, says)
    except StoreError:
        _log.warning("plugin %s: the update's activity line could not be kept", name)
    return says


def _updated(done: Installed, shown: Mapping[str, Any], *, load: Callable[[], Mapping[str, Listed]], profile: risk.Profile, today: date,
             store: PolicyStore, connect: Connect, vault: Vault, rooms: Rooms, changes: Changes,
             sentinel: Sentinel) -> tuple[Accepted, tuple[Secret, ...]]:
    """The update card's tap: the install's holds, then the write and reload, so the plugin is read before it settles."""
    spec = _agrees(done, shown, load, profile, today)
    consents = _consents(spec, connect)
    if not done.origin.checked and (current := store.read(spec.identity.name)) is not None:
        _vault_keeps_none_of_it(vault, spec.identity.name, spec.secrets or (), done.origin.text, current.spec.secret_names)
    apply_update(done, store=store, rooms=rooms, changes=changes, tapped=True)
    return Accepted(spec.identity.name, sentinel.reload(), ()), consents


def accept_update(*, job: str, card_id: int, shown: Mapping[str, Any], installs: Installs, load: Callable[[], Mapping[str, Listed]],
                  profile: Callable[[], risk.Profile], today: Callable[[], date], store: PolicyStore, sentinel: Sentinel, vault: Vault,
                  connect: Connect, rooms: Rooms, changes: Changes, landed: Callable[[str], None] = lambda _: None) -> Accepted:
    """Update the plugin to what card `card_id` of update `job` showed; a grown oauth scope starts its consent.

    `landed` is told before it settles; `InstallError` says why nothing was updated."""
    done, consents = _claimed(installs, job, card_id, lambda held: _updated(
        held, shown, load=load, profile=_profile(profile), today=today(), store=store, connect=connect, vault=vault, rooms=rooms, changes=changes,
        sentinel=sentinel), landed=landed)
    return _connecting(done, consents, vault, connect)

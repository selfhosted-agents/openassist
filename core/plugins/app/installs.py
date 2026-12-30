"""The installs in flight and finished, as `GET /plugins/install/{job}` reports them, and the run of one.

An install is the console's in-memory record; the card is an approval row that outlives it and decides
whether it still waits (a new card withdraws the ones it replaces). A restarted console forgets installs,
so accepting a leftover card refuses.

Cancel is safe until the card step: before it the job wrote nothing and each step's `finally` undoes it;
the job stops at its next step (`Cancelled`). From the card on, the card's own Cancel is the way to say
no. A new install of the same source waits for a cancelled job's thread (`StillStopping`), since both
would stage under one plugin name.
"""

from __future__ import annotations

import dataclasses
import logging
import threading
import time
import uuid
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any, TYPE_CHECKING

from core.plugins.app import install
from core.plugins.app.install import InstallError
from core.plugins.domain import admission
from core.plugins.domain.risk import Profile
from core.plugins.domain.block import Listed
from core.plugins.domain.infer import KnownHosts
from core.plugins.ports import Registry, Rooms, SpaceRoute, Staging, StoreError, Tickets, Vault

if TYPE_CHECKING:
    from core.plugins.adapters.bundles import StagedBundles

__all__ = ["ACCEPTING", "CANCELLED", "FAILED", "INSTALLED", "INSTALLING", "Cancelled", "Install", "Installs", "NEEDS_ACCEPT", "StillStopping", "Sweep",
           "attempt", "execute"]

INSTALLING, NEEDS_ACCEPT, ACCEPTING, INSTALLED, FAILED, CANCELLED = "installing", "needs_accept", "accepting", "installed", "failed", "cancelled"
#: The step from which an install files its card (or an update writes), and so may no longer be cancelled.
_NO_RETURN = install.STEPS[-1]
_log = logging.getLogger(__name__)


class Cancelled(Exception):  # noqa: N818
    """The owner cancelled this install before its card step: the job stops where it is, and its own `finally` blocks undo what it held."""


class StillStopping(Exception):  # noqa: N818
    """An install of this source was cancelled and its job has not stopped yet (`Installs.begin`): a second one now would run beside it."""


@dataclass
class Install:
    id: str
    source: str
    state: str = INSTALLING
    step: str = install.STEPS[0]
    card_id: int | None = None
    error: str = ""
    result: install.Installed | install.SpaceOnly | None = None
    #: An update of an installed plugin (`app/update.py`) and not an install of one: the same job, polled the same way.
    update: bool = False
    #: What an update that needed no card did, in a sentence for the owner.
    says: str = ""
    #: Cards tapped before this install waited for them (the gap between filing and waiting); `settle` ends
    #: it then. A plain set, gone with the install.
    early: set[int] = field(default_factory=set)
    #: The plugin this is for, when it is known before the source is read: an update's, a checked entry's, a registry server's (`flight_name`).
    name: str = ""
    #: When the job began and when its step did, in ms since the epoch: the page counts the wait from them, and a refresh keeps the count.
    started_ms: int = 0
    step_ms: int = 0
    #: What the job is fetching or building (`Image.to_dict()`), once it is known: the page names it while it waits.
    image: dict[str, Any] | None = None
    #: The job's thread has not returned yet (`attempt`): a cancelled install that is still stopping holds its source (`StillStopping`).
    running: bool = True

    def report(self) -> dict[str, Any]:
        """`{state, step, kind, started_ms, step_ms, name?, image?, cancellable?, card_id?, error?, says?}` for the polling page."""
        named = self.name or (self.result.spec.identity.name if isinstance(self.result, install.Installed) else "")
        out: dict[str, Any] = {"state": self.state, "step": self.step, "kind": "update" if self.update else "install",
                               "started_ms": self.started_ms, "step_ms": self.step_ms}
        if named:
            out["name"] = named
        if self.image is not None:
            out["image"] = self.image
        if self.cancellable:
            out["cancellable"] = True
        if self.card_id is not None:
            out["card_id"] = self.card_id
        if self.error:
            out["error"] = self.error
        if self.says:
            out["says"] = self.says
        return out

    @property
    def cancellable(self) -> bool:
        return self.state == INSTALLING and self.step != _NO_RETURN


def _early(kept: Install, said: str) -> str:
    """The sentence for a tap that came before the install waited: what the owner does next is to add the plugin again, or to tap Update again."""
    if kept.update:
        return f"This update {said}, so nothing was updated. Tap Update again."
    return f"This install {said}, so nothing was installed. Add the connector again."


@dataclass(frozen=True)
class Sweep:
    """How a package's staging is swept. `waiting`: a card filed and not denied, withdrawn or expired (approved
    counts, as the accept may be about to register it). `keep` removes what any other install staged."""

    waiting: Callable[[int], bool]
    keep: Callable[[Collection[str]], None]


class Installs:
    def __init__(self, keep: int = 32, new_id: Callable[[], str] = lambda: uuid.uuid4().hex,
                 now_ms: Callable[[], int] = lambda: int(time.time() * 1000)) -> None:
        self._keep, self._new_id, self._now_ms = keep, new_id, now_ms
        self._lock = threading.Lock()
        self._installs: dict[str, Install] = {}

    def _live(self, pending: Callable[[int], bool]) -> list[Install]:
        """The installs that are running or being accepted, and the ones whose card `pending` says still waits for its tap. The lock is held."""
        return [kept for kept in self._installs.values() if kept.state in (INSTALLING, ACCEPTING) or (
            kept.state == NEEDS_ACCEPT and kept.card_id is not None and pending(kept.card_id))]

    def _staged(self, waiting: Callable[[int], bool]) -> set[str]:
        """The ids of the installs whose staging stands: running, being accepted, or waiting (`Sweep.waiting`). The lock is held."""
        return {kept.id for kept in self._live(waiting)}

    def begin(self, source: str, pending: Callable[[int], bool], *, update: bool = False,
              sweep: Sweep | None = None, name: str = "") -> tuple[Install, bool]:
        """`(install, fresh)`. A running install of the same source, or one whose card still waits, is the same install,
        so a second Add starts no second room; a decided card is never handed back, and an update never stands in
        for an install. A fresh install sweeps others' staging under the lock; a failed sweep removes nothing."""
        with self._lock:
            for kept in self._installs.values():
                if kept.source == source and kept.update == update and kept.state == CANCELLED and kept.running:
                    raise StillStopping("The install you cancelled is still stopping. Try again in a moment.")
                if kept.source == source and kept.update == update and (kept.state == INSTALLING or (
                        kept.state == NEEDS_ACCEPT and kept.card_id is not None and pending(kept.card_id))):
                    return kept, False
            at = self._now_ms()
            made = Install(self._new_id(), source, update=update, name=name, started_ms=at, step_ms=at)
            self._installs[made.id] = made
            done = [kept.id for kept in self._installs.values() if kept.state not in (INSTALLING, NEEDS_ACCEPT, ACCEPTING)
                    and not (kept.state == CANCELLED and kept.running)]
            for old in done[:max(0, len(self._installs) - self._keep)]:
                del self._installs[old]
            if sweep is not None:
                # The sweep is a clean-up: when it cannot read its cards, it removes nothing and the install goes on.
                try:
                    sweep.keep(self._staged(sweep.waiting))
                except Exception:                                                        # noqa: BLE001
                    _log.exception("plugin install: sweeping what other installs staged failed")
            return made, True

    def in_flight(self, pending: Callable[[int], bool]) -> list[Install]:
        """The installs a page still shows: one that is running or being accepted, and one whose card `pending` says still waits for its tap."""
        with self._lock:
            return self._live(pending)

    def sweep(self, sweep: Sweep) -> None:
        """Under `begin`'s lock, remove what installs that no longer stand staged."""
        with self._lock:
            sweep.keep(self._staged(sweep.waiting))

    def cancel(self, install_id: str) -> Install | None:
        """Mark the install cancelled while that is safe, and answer it; `None` for one this console lacks. Otherwise nothing changes."""
        with self._lock:
            kept = self._installs.get(install_id)
            if kept is not None and kept.cancellable:
                kept.state, kept.error, kept.result = CANCELLED, "", None
            return kept

    def fail(self, install_id: str, error: str) -> None:
        """Fail the install with `error` only while it is being made; a claimed install is the accept's."""
        with self._lock:
            kept = self._installs.get(install_id)
            if kept is not None and kept.state == INSTALLING:
                kept.state, kept.card_id, kept.error, kept.result, kept.says = FAILED, None, error, None, ""

    def declared(self, waiting: Callable[[int], bool], other_than: str) -> frozenset[str]:
        """Secret names the plugins of accepting or waiting installs would hold, except `other_than`'s: a package beside
        them may not name one, or two cards would both get the vault's secret."""
        with self._lock:
            return frozenset(name for kept in self._live(waiting) if isinstance(kept.result, install.Installed)
                             and kept.result.spec.identity.name != other_than for name in kept.result.spec.secret_names)

    def declined(self, card_id: int, clear: Callable[[str], None]) -> None:
        """`clear` the install whose waiting card `card_id` is: the owner said no. The id is the console's own."""
        with self._lock:
            for kept in self._installs.values():
                if kept.card_id == card_id and kept.state == NEEDS_ACCEPT:
                    clear(kept.id)

    def ended(self, install_id: str) -> None:
        """The install's job has returned (`attempt`)."""
        with self._lock:
            if install_id in self._installs:
                self._installs[install_id].running = False

    def get(self, install_id: str) -> Install | None:
        with self._lock:
            return self._installs.get(install_id)

    def claim(self, install_id: str, card_id: int) -> Install:
        """The install a tap on `card_id` acts on, moved to `ACCEPTING` so no second tap acts.

        `InstallError` for an unknown install, one still being made (the tap is remembered), the wrong card, or one not waiting."""
        with self._lock:
            kept = self._installs.get(install_id)
            if kept is None:
                raise InstallError("This console does not remember the install this card belongs to, so nothing was installed. "
                                   "Add the connector again.")
            if kept.state == INSTALLING:
                # Filed but not yet waiting: the tap is early; `settle` ends the install when it waits.
                kept.early.add(card_id)
                raise InstallError(_early(kept, "was not ready for a tap yet when the card was answered"))
            if kept.card_id != card_id:
                raise InstallError("This is not the card that install filed, so nothing was installed.")
            if kept.state != NEEDS_ACCEPT or kept.result is None:
                raise InstallError("This install is not waiting for a tap (it was accepted, or it ended), so nothing was installed.")
            kept.state = ACCEPTING
            return kept

    def step(self, install_id: str, step: str) -> None:
        """Move the install to `step`, or raise `Cancelled` when the owner cancelled it: each step is where a cancelled job stops."""
        with self._lock:
            kept = self._installs.get(install_id)
            if kept is None:
                return
            if kept.state == CANCELLED:
                raise Cancelled(install_id)
            if kept.step != step:
                kept.step, kept.step_ms = step, self._now_ms()

    def fetching(self, install_id: str, image: dict[str, Any]) -> None:
        """Name what the install is pulling or building, for its page."""
        with self._lock:
            if install_id in self._installs:
                self._installs[install_id].image = dict(image)

    def settle(self, install_id: str, state: str, *, card_id: int | None = None, error: str = "",
               result: install.Installed | install.SpaceOnly | None = None, says: str = "") -> None:
        with self._lock:
            if install_id in self._installs and self._installs[install_id].state != CANCELLED:
                kept = self._installs[install_id]
                if state == NEEDS_ACCEPT and card_id in kept.early:
                    # A refused early tap answered this card, so the install ends rather than wait on a dead card.
                    state, result, error = FAILED, None, _early(kept, "was not ready for a tap when the card was answered")
                kept.state, kept.card_id, kept.error, kept.result, kept.says = state, card_id, error, result, says


def attempt(installs: Installs, kept: Install, work: Callable[[], None]) -> None:
    """Run `work`, which settles a success; anything else ends in the install's state, never an unread exception."""
    try:
        work()
    except Cancelled:
        _log.info("plugin %s %s was cancelled before its card", "update" if kept.update else "install", kept.id)
    except install.InstallError as exc:
        installs.fail(kept.id, str(exc))
    except StoreError as exc:
        installs.fail(kept.id, f"A file this build ships could not be read: {exc}")
    except Exception:                                                                    # noqa: BLE001
        _log.exception("plugin %s %s stopped", "update" if kept.update else "install", kept.id)
        installs.fail(kept.id, "The install stopped on an error this console did not expect; its log has the details.")
    finally:
        installs.ended(kept.id)


def _swept(installs: Installs, kept: Install, sweep: Sweep) -> None:
    """Once this install waits, remove what no-longer-waiting installs staged; a failure is logged, never touching a claimed install."""
    try:
        installs.sweep(sweep)
    except Exception:                                                                    # noqa: BLE001
        _log.exception("plugin install %s: sweeping what other installs staged failed", kept.id)


def execute(installs: Installs, kept: Install, *, load: Callable[[], Mapping[str, Listed]], rooms: Rooms, tickets: Tickets,
            staging: Staging, profile: Callable[[], Profile], today: Callable[[], date],
            file: Callable[[str, dict[str, Any]], int | None], vault: Vault | None = None, registry: Registry | None = None,
            known: Callable[[], KnownHosts] | None = None, bundles: StagedBundles | None = None,
            installed: Callable[[], Collection[str]] = tuple, claimed: Callable[[str], Collection[str]] = lambda _: (),
            admitted: Callable[[], Collection[str]] | None = None, sweep: Sweep | None = None,
            spaces: SpaceRoute | None = None) -> None:
    """Run one install to its card.

    The vault is asked which secrets it holds (else "not checked"). `registry` and `known` read a registry source,
    `bundles` stages a package's skills (`installed`/`claimed` may not be taken), `admitted` is the sentinel's
    allowlist for the hosts line. A card replaces the plugin's pending card. A space source is a card and
    nothing before it."""

    def work() -> None:
        done: install.Installed | install.SpaceOnly | None = install.space_only(kept.source, spaces)
        read = None
        if done is None:
            listed = load()
            installs.step(kept.id, "resolving")
            got = install.opened(kept.source, rooms=rooms, beside=lambda: install.beside(listed, installed, claimed, vault, spaces), spaces=spaces)
            done, read = (got, None) if isinstance(got, install.SpaceOnly) else (None, got)
        if done is None:
            found = install.run(kept.source, listed=listed, rooms=rooms, tickets=tickets, staging=staging, profile=profile, today=today,
                                job=kept.id, step=lambda step: installs.step(kept.id, step), registry=registry, known=known, bundles=bundles,
                                installed=installed, claimed=claimed, vault=vault, spaces=spaces, read=read,
                                fetching=lambda image: installs.fetching(kept.id, image.to_dict()))
            done = dataclasses.replace(found, held=vault.held(found.spec.secrets or (), found.spec.identity.name, found.origin.text) if vault else frozenset(),
                                       unadmitted=admission.unadmitted(found.spec.egress, admitted(), found.spec.origin) if admitted else ())
        else:
            installs.step(kept.id, "card")
        card_id = file(kept.id, done.card())
        if card_id is None:
            installs.settle(kept.id, FAILED, error="The card could not be filed.")
        else:
            installs.settle(kept.id, NEEDS_ACCEPT, card_id=card_id, result=done)
            if sweep is not None:
                _swept(installs, kept, sweep)

    attempt(installs, kept, work)
    if bundles is not None and kept.state in (FAILED, CANCELLED):
        # Only a failed, cancelled or unfiled install clears its staging here; an `ACCEPTING` one is registering it.
        bundles.clear(kept.id)

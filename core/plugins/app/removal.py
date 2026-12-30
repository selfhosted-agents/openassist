"""Removing a plugin: its rooms stop, its files, skills and image go, and its Google grant is revoked only when nothing else uses it.

`plan` says what will go and stay, from fields, never server text; `remove` does it. No approval: withdrawing
reach is never gated. The owner's audit record and folders stay.

The order makes a refusal leave the plugin whole: checks that can refuse first (exists, broker answers, no
call running, rooms stop), then the files, the point of no return; the rest is cleanup whose failures go in
`Done.left`. A running call refuses rather than waits. A cut-short removal is finished by asking again.

Removals take turns under one process lock, so two cannot each count the other as a user of a shared grant
or image; an image is recounted just before it is dropped. A resource is dropped only when no other plugin's
spec uses it; an unreadable spec counts as using both.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any, TYPE_CHECKING

from core.plugins.connectors import manifest
from core.plugins.domain.imagekey import image_key
from core.plugins.domain.origin import recorded
from core.plugins.domain.secret import Secret, SecretKind
from core.plugins.domain.workload_spec import WorkloadSpec
from core.plugins.ports import Grant, Grants, Room, Rooms, Sentinel, Unavailable, Vault, VaultUnavailable

if TYPE_CHECKING:
    from core.plugins.adapters.policystore import PolicyStore
    from core.plugins.adapters.skills import PluginSkills

__all__ = ["KEPT_IMAGE", "Done", "Left", "Plan", "Refusal", "Removal", "PolicyStore", "Withdrawal"]

#: Said when the broker kept an image it has no record of making: only that much is known.
KEPT_IMAGE = "Its image was left on this computer: this install has no record of making it, so it did not remove it."

_TURN = threading.Lock()


class Refusal(Exception):  # noqa: N818
    """Nothing was removed: `kind` `missing`, `state` (a call is running) or `unavailable`; `code` is stable."""

    def __init__(self, kind: str, code: str, why: str) -> None:
        super().__init__(why)
        self.kind, self.code = kind, code


@dataclass(frozen=True)
class Left:
    """A step of the cleanup that did not happen, and why, in a sentence for the owner."""

    step: str
    says: str


@dataclass(frozen=True)
class Withdrawal:
    """One `oauth` secret: other plugins still using its consent, else hostd's answer (`says` when unaskable)."""

    secret: str
    users: tuple[str, ...]
    grant: Grant | None
    says: str = ""


def _typed_rows(spec: WorkloadSpec) -> tuple[Secret, ...]:
    """The `token` rows of the spec; a spec sealed before secrets had rows names each in `secret_names`, and each is a token."""
    rows = spec.secrets if spec.secrets is not None else tuple(Secret(each, SecretKind.TOKEN) for each in spec.secret_names)
    return tuple(row for row in rows if row.kind is SecretKind.TOKEN)


def _image_users(others: dict[str, WorkloadSpec | None], key: str | None) -> tuple[str, ...]:
    """The plugins that run the image `key`; one whose spec cannot be read might, so it counts."""
    return tuple(sorted(other for other, one in others.items() if one is None or (key is not None and image_key(one) == key)))


def _consent(slug: str) -> str:
    return manifest.connector_name(slug) or slug


def _names(slugs: tuple[str, ...]) -> str:
    return ", ".join(_consent(slug) for slug in slugs)


@dataclass(frozen=True)
class Plan:
    name: str
    rooms: tuple[Room, ...]
    skills: tuple[str, ...]
    #: The key of the image the plugin runs, `None` when its spec cannot be read; and the other plugins that run it too.
    image: str | None
    image_users: tuple[str, ...]
    withdrawals: tuple[Withdrawal, ...]
    folders: tuple[str, ...]
    readable: bool
    #: Each host of the owner's own network the plugin was allowed to reach, as `Lan.line` says it; its place on the network goes with the plugin.
    lan: tuple[str, ...] = ()
    #: The typed tokens the vault keeps for exactly this plugin and the source it came from, which go with it (`Vault.forget`), and the rows and source they are asked by.
    tokens: tuple[str, ...] = ()
    secrets: tuple[Secret, ...] = ()
    origin: str = ""

    @property
    def busy(self) -> bool:
        return any(room.busy for room in self.rooms)

    @property
    def drops_image(self) -> bool:
        return self.image is not None and not self.image_users

    def _grant_lines(self) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
        goes: list[dict[str, str]] = []
        stays: list[dict[str, str]] = []
        for w in self.withdrawals:
            who = _consent(w.secret)
            if w.users:
                stays.append(_line("grant", w.secret, f"Its {who} sign-in stays: {', '.join(w.users)} still use it."))
            elif w.grant is None:
                stays.append(_line("grant", w.secret, f"Its {who} sign-in is left as it is: {w.says or 'hostd could not be asked'}."))
            elif w.grant.revokes:
                goes.append(_line("grant", w.secret, f"Revokes its {who} sign-in at Google, which nothing else signs in with."))
            elif w.grant.connected:
                goes.append(_line("grant", w.secret, f"Forgets its {who} sign-in on this machine."))
                stays.append(_line("grant", w.secret, f"Google's grant stays: {_names(w.grant.kept_for)} still sign in with it."))
        return goes, stays

    def to_dict(self) -> dict[str, Any]:
        goes = [_line("room", room.id, "Its running room stops.") for room in self.rooms]
        goes.append(_line("files", self.name, "Its tool settings, and what you allowed it."))
        goes += [_line("lan", line.split(" at ")[0], f"Its place on your network: {line}, the rule that let its room reach it, and the certificate it was given.") for line in self.lan]
        goes += [_line("skill", skill, f"Its skill {skill}.") for skill in self.skills]
        goes += [_line("token", token, f"Its typed token {token} is forgotten from the vault, so a connector of the same name from another source is never lent it. "
                                       "Type it again if you add the connector back.") for token in self.tokens]
        stays = [_line("audit", "", "Its calls stay in Activity."), _line("chats", "", "Chats that used it stay, and say it is gone.")]
        if self.drops_image and self.image:
            goes.append(_line("image", self.image[:12], "Its image, unless another install of OpenAssist on this computer may use it."))
        elif self.image:
            stays.append(_line("image", self.image[:12], f"Its image stays: {', '.join(self.image_users)} still run it."))
        grant_goes, grant_stays = self._grant_lines()
        goes += grant_goes
        stays += grant_stays
        stays += [_line("folder", folder, f"Your files in {folder}, untouched.") for folder in self.folders]
        if not self.readable:
            stays.append(_line("unreadable", "", "Its files could not be read, so its image and its sign-ins are left as they are."))
        blocked = None if not self.busy else {
            "code": "call_running", "says": f"A call of {self.name} is running. Remove it when the call has finished."}
        return {"name": self.name, "blocked": blocked, "goes": goes, "stays": stays}


def _line(kind: str, name: str, says: str) -> dict[str, str]:
    return {"kind": kind, "says": says, **({"name": name} if name else {})}


@dataclass(frozen=True)
class Done:
    plan: Plan
    left: tuple[Left, ...]


class Removal:
    def __init__(self, *, store: PolicyStore, rooms: Rooms, skills: PluginSkills, sentinel: Sentinel, grants: Grants, vault: Vault) -> None:
        self._store, self._rooms, self._skills, self._sentinel, self._grants, self._vault = store, rooms, skills, sentinel, grants, vault

    def _live(self, name: str) -> tuple[Room, ...]:
        try:
            return self._rooms.of(name)
        except Unavailable as exc:
            raise Refusal("unavailable", "rooms_unreachable", f"{exc}, so nothing was removed.") from None

    def _others(self, name: str | None) -> dict[str, WorkloadSpec | None]:
        """Every plugin's spec but `name`'s, read alone (`None` when it cannot be)."""
        return {other: self._store.spec(other) for other in self._store.names() if other != name}

    def plan(self, name: str) -> Plan:
        """What removing `name` does now, with nothing changed. `Refusal` if there is no such plugin or the broker cannot say which rooms it has."""
        if name not in self._store.names():
            raise Refusal("missing", "no_such_plugin", "No connector by that name.")
        spec, held = self._store.spec(name), self._store.read(name)
        rooms, others = self._live(name), self._others(name)
        key = image_key(spec) if spec else None
        rows = tuple(row for row in (spec.secrets or ()) if row.kind is SecretKind.OAUTH) if spec else ()
        typed = _typed_rows(spec) if spec else ()
        origin = recorded(spec.origin, name).text if spec else ""
        return Plan(name, rooms, self._skills.names(name), key, _image_users(others, key), tuple(self._withdrawal(row, others) for row in rows),
                    tuple(folder.host_dir for folder in held.settings.files) if held else (), spec is not None, tuple(row.line for row in spec.lan) if spec else (),
                    tuple(sorted(self._vault.kept(typed, name, origin))), typed, origin)

    def _withdrawal(self, row: Secret, others: dict[str, WorkloadSpec | None]) -> Withdrawal:
        users = tuple(sorted(other for other, one in others.items()
                             if one is None or any(r.name == row.name and r.kind is SecretKind.OAUTH for r in one.secrets or ())))
        if users:
            return Withdrawal(row.name, users, None)
        try:
            return Withdrawal(row.name, (), self._grants.plan(row.name))
        except Unavailable as exc:
            return Withdrawal(row.name, (), None, str(exc))

    def remove(self, name: str) -> Done:
        """Remove `name`, or `Refusal` with files unchanged; after the files go, each later failure is in `Done.left`."""
        with _TURN:
            return self._remove(name)

    def _remove(self, name: str) -> Done:
        plan = self.plan(name)
        if plan.busy:
            raise Refusal("state", "call_running", plan.to_dict()["blocked"]["says"])
        stopped: list[str] = []
        for room in plan.rooms:
            try:
                self._rooms.stop(room.id)
            except Unavailable as exc:
                raise Refusal("unavailable", "rooms_unreachable", f"{exc}, so nothing was removed." if not stopped else
                              f"{exc}. Already stopped: {', '.join(stopped)}; they start again at the next call, and nothing else was removed.") from None
            stopped.append(room.id)
        try:
            self._store.remove(name)
        except LookupError:
            raise Refusal("missing", "no_such_plugin", "No connector by that name.") from None
        except OSError as exc:
            raise Refusal("state", "store_not_writable",
                          f"The connector store could not be written ({type(exc).__name__}); the connector is off, and removing it can be asked again.") from None
        left: list[Left] = []
        self._cleanup(name, plan, left)
        return Done(plan, tuple(left))

    def _cleanup(self, name: str, plan: Plan, left: list[Left]) -> None:
        if reason := self._sentinel.reload():
            left.append(Left("sentinel", f"The sentinel has not read the store again ({reason}); it will at its next reload."))
        try:
            for room in self._rooms.of(name):
                self._rooms.stop(room.id)
        except Unavailable as exc:
            left.append(Left("rooms", f"{exc}; a room started while the connector was being removed may run until the broker's sweep stops it."))
        if not self._skills.forget(name):
            left.append(Left("skills", "Its skills could not be taken out of the registry; they stay listed until they are removed there."))
        if not plan.readable:
            left += [Left("image", "Its spec could not be read, so its image was not touched."),
                     Left("grant", "Its spec could not be read, so its sign-ins were not touched."),
                     Left("tokens", "Its spec could not be read, so its typed tokens were not touched.")]
            return
        self._drop_image(plan, left)
        for w in plan.withdrawals:
            self._withdraw(w, left)
        self._forget_tokens(name, plan, left)

    def _forget_tokens(self, name: str, plan: Plan, left: list[Left]) -> None:
        """Forget the typed tokens kept for this plugin and source; an unaskable vault leaves them for it alone, never lent elsewhere."""
        if not plan.secrets:
            return
        try:
            self._vault.forget(plan.secrets, name, plan.origin)
        except VaultUnavailable as exc:
            left.append(Left("tokens", f"Its typed tokens were not forgotten: {exc} They stay kept for {name} from its own source alone; forget them in the Vault."))

    def _withdraw(self, w: Withdrawal, left: list[Left]) -> None:
        if w.users or (w.grant is not None and not w.grant.connected):
            return
        who = _consent(w.secret)
        if w.grant is None:         # the page was told it stays, and it does: hostd answering now changes what was said, not what is done
            left.append(Left("grant", f"Its {who} sign-in was left as it is: {w.says or 'hostd could not be asked'}."))
            return
        try:
            self._grants.withdraw(w.secret)
        except Unavailable as exc:
            left.append(Left("grant", f"Its {who} sign-in was not withdrawn: {exc}"))

    def _drop_image(self, plan: Plan, left: list[Left]) -> None:
        if plan.image is None or not plan.drops_image:
            return
        if users := _image_users(self._others(None), plan.image):
            left.append(Left("image", f"Its image was kept: {', '.join(users)} run it now."))
            return
        try:
            gone = self._rooms.drop_image(plan.image)
        except Unavailable as exc:
            left.append(Left("image", f"Its image was not deleted: {exc}"))
            return
        if not gone:
            left.append(Left("image", KEPT_IMAGE))

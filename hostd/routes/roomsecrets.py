"""`POST /v1/rooms/{room}/secrets`: the one route a room's secrets leave the vault by, and the second wall of every start.

The rooms broker, starting a room, asks for exactly the secret names its spec holds and gets their values once, plus
the tools the plugin's accepted spec offers. Nothing else is handed to a room.

The broker alone: scope `rooms`, opened only to the hop gate's name for the connecting uid (`core/util/hops.gated`,
SO_PEERCRED); no bearer opens it (`hostd/identity.py`). Everyone else is refused before the body is read.

Two walls before a read. The sentinel's ticket is spent first, bound to the turn's trace, the room spec's digest and
the sorted secret names (`binding_path`, mirrored by Go's `ticket.RoomStartPath`). The sentinel cannot read the plugin
store, so this process re-derives the room itself from the plugin's `spec.json` (`roomspec.stored_room`) or, for an
install room, from the checked list or the staged source (`roomspec.install_room`), and the start is that room only if
its digest is the ticket's. Any changed command, host, mount, environment, secret name or mode is another digest.

Once: a (room, name) pair and a ticket are handed out once per `HANDED_TTL_S`, in memory. A refusal gives the pair back;
a reply whose audit row was refused (`VaultAuditUnavailable`) does not leave and keeps the pair taken (fails closed).

What a name means, as the vault answers: a consent's slug is `oauth`, a one-hour access token minted at the start from
the stored refresh token by the vendor's mint (`MINTS`), with the client resolved as `server.py::_client_pair` does;
never the cached token. A grant below the floor or wider than the card is refused with a reconnect sentence; one short
of the card at the floor is minted for its own scopes, and tools needing the rest are left out (`PluginRoom.within`).
Any other name is `token`, an entry of the room-secret mount. The refresh token and the OAuth client never enter a
room: `oauth-client.*` is refused before a ticket is spent. The `oauth` answer is JSON
(`contracts/room-oauth-grant.schema.json`).

A typed secret is kept for one plugin: the entry seals the plugin's name and install source (`vaultmeta.store`), and only
that plugin from that source is lent it (`_lent`); a removed plugin's entries are forgotten (`vaultmeta.forget`). An
older entry is adopted by the one installed plugin that declares its name (`_adopt`); with two, by neither.

The layout comes from the sealed spec (`WorkloadSpec.secrets`): one reply row per secret
(`contracts/room-secret-layout.schema.json`). The spec's `kind` must match the vault's, or the start is refused first.

The value goes one way: in the reply, never in a log line, audit row or exception text. One audit row per request,
refusals included (written in a `finally`).
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, NamedTuple

from fastapi import APIRouter, Body, Header, HTTPException, Request

from core.plugins.connectors import clients
from core.plugins.connectors.manifest import connector_name
from core.plugins import accepted
from core.plugins.domain.secret import Secret
from core.plugins.domain.workload_spec import NAME as PLUGIN, ORIGIN
from core.security import gateway_client
from core.security import vault as vault_mod
from core.util.fingerprint import sha256_hex
from hostd.routes import connectors
from hostd.secrets import ROOM_SECRET_MOUNT

__all__ = ["HANDED_TTL_S", "MAX_NAMES", "METHOD", "MINTS", "NAME", "SLUG", "binding_path", "kept_exactly_for", "kept_for", "mount", "origin_of", "typable"]

#: A vendor's OAuth client in the vault, named `oauth-client.<vendor>`. Never handed to a room.
CLIENT_PREFIX = "oauth-client."

#: What the gateway's ticket for a room start is redeemed under (`ticket.RoomStartSlug` and `RoomStartMethod` in Go).
SLUG = "room-secret"
METHOD = "START"
#: A secret's name: a spec's (`workload_spec.SECRET`, 32 characters) and a vault slug's (`oauth-client.google`, a
#: box credential's 64), so every name an accepted spec holds is one the vault can.
NAME = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
_DIGEST = re.compile(r"^[0-9a-f]{64}$")
#: A turn's trace as the sentinel was told it: printable ASCII with no space, so it cannot add a line to `binding_path`.
_TRACE = re.compile(r"^[\x21-\x7e]{1,128}$")
_ROOM = re.compile(r"^[0-9a-f]{16}$")
MAX_NAMES = 16
#: Longer than a room lives (`core/rooms/app/broker.py::ROOM_MAX_AGE_S`), so a pair outlives the room it was for.
HANDED_TTL_S = 7200.0


def binding_path(trace: str, digest: str, names: list[str]) -> str:
    """What the ticket is bound to: the turn's trace, the digest, then each name, sorted, one per line."""
    return "\n".join([trace, digest, *sorted(names)])


class _Handed:
    """What was handed out, each for `HANDED_TTL_S`: a (room, name) pair, and a ticket."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock, self._lock, self._until = clock, threading.Lock(), {}

    def take(self, keys: list[str]) -> bool:
        """Marks every key, or marks none and says one was already."""
        now = self._clock()
        with self._lock:
            self._until = {key: end for key, end in self._until.items() if end > now}
            if any(key in self._until for key in keys):
                return False
            self._until.update({key: now + HANDED_TTL_S for key in keys})
            return True

    def give_back(self, keys: list[str]) -> None:
        with self._lock:
            for key in keys:
                self._until.pop(key, None)


def _keys(ask: _Ask) -> list[str]:
    return [f"{ask.room}/{name}" for name in ask.names] + ["ticket/" + sha256_hex(ask.ticket)]


class _Ask(NamedTuple):
    room: str
    plugin: str
    #: The turn the ticket was minted for, and the digest it is on: the room's own spec, as the broker computes it.
    trace: str
    digest: str
    names: list[str]
    ticket: str

    def row(self, outcome: str) -> None:
        vault_mod.audit("room_secret", ROOM_SECRET_MOUNT, ",".join(self.names), outcome=(
            f"{outcome} (room {self.room}, connector {self.plugin}, trace {self.trace}, spec {self.digest})"))

    def refuse(self, status: int, why: str) -> HTTPException:
        self.row(f"refused: {why}")
        return HTTPException(status_code=status, detail={"error": why})


def _asked(room: str, body: dict) -> _Ask:
    plugin, trace, digest = body.get("plugin"), body.get("trace"), body.get("spec_digest")
    names, ticket = body.get("secret_names"), body.get("ticket")
    if not (_ROOM.match(room) and isinstance(plugin, str) and re.fullmatch(PLUGIN, plugin)
            and isinstance(trace, str) and _TRACE.match(trace) and isinstance(digest, str) and _DIGEST.match(digest)
            and isinstance(ticket, str) and 0 < len(ticket) <= 256
            and isinstance(names, list) and len(names) <= MAX_NAMES
            and all(isinstance(n, str) and NAME.match(n) for n in names) and len(set(names)) == len(names)):
        raise HTTPException(status_code=400, detail={
            "error": "room, plugin, trace, spec_digest, secret_names and ticket are not valid"})
    return _Ask(room, plugin, trace, digest, names, ticket)


def _derived(ask: _Ask) -> accepted.Made:
    """The room this start is, or why it is none. A plugin of the plugin store, on the checked list or staged by the console, is started
    only as one of the rooms those make (the installed plugin's, and the install room that lists a plugin's tools from the list's
    entry or the staged source), and only on the digest the ticket is on; whatever else the start names, it is refused, and so is a plugin
    neither knows. A checked list that cannot be read names nothing: it admits no install room."""
    found, unreadable = accepted.rooms_of(ask.plugin)
    if not found:
        return None, f"{ask.plugin} is neither a connector of the store nor one on the checked list" + (f" ({unreadable})" if unreadable else "")
    for room, _ in found:
        if room is not None and room.spec.spec_digest == ask.digest and sorted(room.spec.secret_names) == sorted(ask.names):
            return room, ""
    reasons = "; ".join(why for _, why in found if why)
    return None, ("this is not a room that the plugin store or the checked list (or a source the console staged) makes for this plugin: its launch, hosts, "
                  "environment, secret names or source differ" + (f" ({reasons})" if reasons else ""))


def _kind(name: str) -> str:
    """What a name is in the vault: a consent's slug is `oauth` whatever else shares it, and any other name is `token`."""
    return "oauth" if connector_name(name) else "token"


def typable(name: str) -> str:
    """Why nothing typed can be kept under `name`, or empty: a name a room is never handed as an entry of the room mount. An OAuth client's
    name is refused at every start, and a consent's slug is that consent's token whatever else shares it (`_kind`), so an entry under either
    would sit unread."""
    if not NAME.fullmatch(name):
        return "a secret's name is a lowercase letter, then lowercase letters, digits, . - or _, 64 characters at most"
    if name.startswith(CLIENT_PREFIX):
        return "a room is never handed an OAuth client, so nothing is kept under that name"
    if _kind(name) == "oauth":
        return f"{name} is the name of a connection: a room is handed a token minted from it, never an entry typed under its name"
    return ""


def _misnamed(rows: tuple[Secret, ...]) -> str:
    """Why the spec's kinds are not the vault's, or empty. A spec that calls a typed entry an OAuth grant, or a consent a token,
    has misread what the vault holds."""
    for row in rows:
        if row.kind.value != _kind(row.name):
            return (f"secret {row.name} is {row.kind.value} in the connector's spec and {_kind(row.name)} in the vault; "
                    f"nothing was handed")
    return ""


def _json(**fields: Any) -> str:
    return json.dumps(fields, sort_keys=True)


def _oauth_client(slug: str) -> tuple[str, str, str]:
    """The OAuth client hostd mints the connector's access token with, and which tier answered: pasted in the browser,
    then the connector's own environment pair, then the vendor's, then the one the build ships. A client that did not
    mint the refresh token cannot spend it, so the connector picks the client. It stays in hostd."""
    vendor = clients.vendor_of(slug)
    if vendor and (pasted := connectors.stored_client(vendor)):
        return pasted[0], pasted[1], "stored"
    found = clients.resolve(slug)
    if not found:
        raise HTTPException(status_code=503, detail={
            "error": f"hostd has no OAuth client to mint {slug}'s access token with; set up the vendor's client "
                     f"(`openassist connect {slug} --setup` says how)"})
    return found.id, found.secret, found.source


#: The vendors whose token endpoint hostd speaks (`connectors.mint_access_token`). A consent of another vendor has no mint here,
#: and is refused rather than sent to Google's.
MINTS = frozenset({"google"})


def _expiry(minted: dict) -> str:
    """When the minted token stops working, as RFC 3339: UTC to the second, ending in `Z`. The store's own `expires_at` already
    holds a minute back, so a room's file never claims longer than the token lasts."""
    return datetime.fromtimestamp(float(minted["expires_at"]), UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _token(slug: str, shown: tuple[str, ...] | None = None, narrowed: bool = False) -> tuple[str | None, str]:
    """What a plugin signs in with: an access token minted now, its scopes, the account and when it expires. Not the refresh
    token, and not the cached access token, which may have a minute left where a room is promised an hour. None when nothing
    is connected. Only a vendor in `MINTS` (`clients.vendor_of`) has a mint.

    The token carries what was granted, within the card. `shown` is the scopes the plugin's sealed row names (`None` only
    for a spec with no row: then the consent's own; a row that names none expects none). A grant beyond the card or below the
    consent's floor (`connectors.reconnect_why`) is refused before the refresh token is spent. A grant short of the card but
    at the floor is minted for its own scopes and `PluginRoom.within` drops the tools needing the rest, but only when the
    spec narrows (`narrowed`, it seals `tool_scopes`); an older spec is refused as before, naming the update."""
    if (vendor := clients.vendor_of(slug)).lower() not in MINTS:
        raise HTTPException(status_code=501, detail={
            "error": f"hostd mints access tokens for {', '.join(sorted(MINTS))} only, and {slug}'s consent names "
                     f"{vendor or 'no vendor'}; nothing was handed"})
    held = connectors.read_token(slug)
    if not held or not held.get("refresh_token"):
        return None, ""
    expected = connectors.asked_scopes(slug) if shown is None else shown
    why = connectors.reconnect_why(slug, held.get("scopes"), expected)[0]
    if not why and not narrowed and (lacking := connectors.missing_scopes(held.get("scopes"), expected)):
        why = (f"{connectors.reconnect_sentence(slug, lacking)} This version of the connector runs only on all of it: update it to use a limited grant, "
               f"or leave every permission ticked.")
    if why:
        raise HTTPException(status_code=409, detail={"error": f"{why} Connect it again; nothing was handed."})
    client_id, client_secret, tier = _oauth_client(slug)
    try:
        minted = connectors.mint_access_token(slug, held, client_id=client_id, client_secret=client_secret)
    except connectors.CredentialError as exc:
        # The text names Google's own answer and never a secret, but a room-facing sentence picks its words.
        if "invalid_grant" in str(exc):
            raise HTTPException(status_code=409, detail={"error": (
                f"Reconnect {slug}: Google no longer honours the stored grant (it was revoked, or the consent screen "
                f"is in Testing mode, where refresh tokens last seven days). Nothing was handed.")}) from None
        raise HTTPException(status_code=502, detail={"error": (
            f"hostd could not mint a fresh {slug} access token (Google gave none, or the store would not keep it). "
            f"Nothing was handed; start the room again.")}) from None
    return (_json(access_token=minted["access_token"], scopes=minted.get("scopes") or [], account=minted.get("account") or "",
                  expiry=_expiry(minted)),
            f"{slug}: a fresh access token, minted with {tier}")


def _granted(found: dict[str, tuple[str, str]]) -> set[str] | None:
    """The scopes of the grants the room is handed, together: what the minted documents say they hold. None for a room that holds no grant, which no scope leaves a tool out of."""
    held: set[str] | None = None
    for name, (value, _) in found.items():
        if _kind(name) == "oauth":
            held = (held or set()) | {str(scope) for scope in json.loads(value).get("scopes", [])}
    return held


def _typed(name: str) -> dict | None:
    """The room-mount entry as it was sealed (`value`, and `plugin` and `origin` when it was typed for one), or None when nothing usable is held."""
    held = vault_mod.LocalEncryptedStore().get(ROOM_SECRET_MOUNT, name)
    value = (held or {}).get("value")
    return held if isinstance(value, str) and value else None


def origin_of(plugin: str) -> str:
    """The source `plugin` of the store was installed from, as its sealed spec records it (`origin.recorded`): `checked:<name>`, `registry:<name>` or
    `package:<url>#sha256=<hex>`. Empty when the store holds no spec of it."""
    return accepted.origin_of(plugin)


def _identity(plugin: str | None, origin: str | None) -> tuple[str, str] | None:
    """The plugin a typed value is kept for, as its name and the source it came from, or None for none. A source the caller omits is the one the plugin's
    sealed spec records (`origin_of`, the same read a room start binds by), because the Vault page knows only a plugin's name; a plugin the store holds no
    spec of, or a source that is no origin, is refused (400)."""
    if plugin is None:
        return None
    if not re.fullmatch(PLUGIN, plugin):
        raise HTTPException(status_code=400, detail="plugin and origin are the plugin the secret is typed for and the source it was installed from")
    if origin is None and not (origin := origin_of(plugin)):
        raise HTTPException(status_code=400, detail=f"{plugin} is not installed, so the token was not stored.")
    if not isinstance(origin, str) or not re.fullmatch(ORIGIN, origin):
        raise HTTPException(status_code=400, detail="plugin and origin are the plugin the secret is typed for and the source it was installed from")
    return plugin, origin


def kept_for(name: str, plugin: str | None, origin: str | None) -> tuple[str, str] | None:
    """The plugin a value typed under `name` is kept for: `plugin` of `origin` when the owner typed it on that plugin's page, else the plugin the entry
    already was for. A name that is held for another plugin, or for a plugin of the same name from another source, is refused (409): a typed secret
    is tied to the plugin that stored it, and nothing else is lent it."""
    mine = _identity(plugin, origin)
    status = vault_mod.LocalEncryptedStore().status(ROOM_SECRET_MOUNT, name)
    bound = _bound(status) if status.get("present") else None
    if mine and bound and bound != mine:
        raise HTTPException(status_code=409, detail=(
            f"{name} is kept for {bound[0]} ({bound[1]}), so it is not stored for {mine[0]} ({mine[1]}): forget it first, or type it on that connector's page"))
    return mine or bound


def _bound(record: dict) -> tuple[str, str] | None:
    """The plugin and source an entry's record says it is kept for (its sealed data, or its listed metadata), or None for none."""
    plugin, origin = record.get("plugin"), record.get("origin")
    return (plugin, origin if isinstance(origin, str) else "") if isinstance(plugin, str) and plugin else None


def kept_exactly_for(name: str, plugin: str, origin: str) -> bool:
    """Whether the entry under `name` is held and kept for exactly `plugin` of `origin`: what a removal forgets (`vaultmeta.forget`)."""
    status = vault_mod.LocalEncryptedStore().status(ROOM_SECRET_MOUNT, name)
    return bool(status.get("present")) and _bound(status) == (plugin, origin)


def _adopt(name: str, plugin: str, origin: str, held: dict) -> tuple[str, str]:
    """The plugin an entry kept for none is now kept for: the one installed plugin whose spec declares the name. With two or
    none it is nobody's until the owner types it on a plugin's page, since the first asker would get the other's token.

    Safe only because no two installed plugins declare one name: the install refuses a clash under the store's write lock
    (`PolicyStore._clash`) and the checked list names each token once (`tests/plugins/test_checked_secrets_are_one_plugins.py`)."""
    declared = accepted.declared_by(name)
    if declared != (plugin,):
        raise HTTPException(status_code=403, detail={"error": (
            f"secret {name} is held but kept for no connector, and {' and '.join(declared) or 'no connector'} "
            f"declare{'s' if len(declared) == 1 else ''} it: type it again on the page of the connector it is for; nothing was handed")})
    vault_mod.LocalEncryptedStore().put(ROOM_SECRET_MOUNT, name, {**held, "plugin": plugin, "origin": origin}, label={"plugin": plugin, "origin": origin})
    return plugin, origin


def _lent(name: str, plugin: str, origin: str) -> str | None:
    """The typed value for `plugin`'s room: the plugin and source the entry is kept for (sealed in it) must be `plugin` of `origin`, and a plugin that is
    not it is told whose it is."""
    held = _typed(name)
    if held is None:
        return None
    owner = _bound(held) or _adopt(name, plugin, origin, held)
    if owner != (plugin, origin):
        raise HTTPException(status_code=403, detail={"error": (
            f"secret {name} is kept for {owner[0][:64]} ({owner[1][:100]}), not for {plugin} ({origin[:100]}); nothing was handed")})
    return held["value"]


def _value(name: str, plugin: str, origin: str, shown: tuple[str, ...] | None = None, narrowed: bool = False, optional: bool = False) -> tuple[str, str]:
    """The value and a note of where it came from for the audit row (empty unless there is more than one place). `shown` is the
    scopes the spec's row for an `oauth` name carries, and `narrowed` whether the spec seals the scopes its tools need. An `optional`
    token nobody typed is handed empty: the plugin starts, and only what needs it fails."""
    try:
        found = _token(name, shown, narrowed) if _kind(name) == "oauth" else (_lent(name, plugin, origin), "")
    except vault_mod.VaultAuditUnavailable:
        raise
    except vault_mod.VaultError:
        # A secret that exists and will not decrypt needs re-enrolling; it is not "not enrolled".
        raise HTTPException(status_code=503, detail={"error": f"secret {name} cannot be read; re-enrol it"}) from None
    if found[0] is None and optional:
        return "", f"{name}: optional and not held, handed empty"
    if found[0] is None:
        raise HTTPException(status_code=404, detail={"error": f"secret {name} is not held"})
    return found[0], found[1]


def mount(app: Any, authorize) -> None:
    router = APIRouter()
    handed = _Handed()

    @router.post("/v1/rooms/{room}/secrets")
    def room_secrets(room: str, request: Request, body: dict = Body(default={}),
                     authorization: str | None = Header(default=None)) -> dict:
        """Spend the ticket for exactly this turn, spec and these names, re-derive the room, then answer with the values
        and the tools its spec offers."""
        authorize(request, authorization)
        ask = _asked(room, body)
        if any(name.startswith(CLIENT_PREFIX) for name in ask.names):
            raise ask.refuse(403, "a room is never handed an OAuth client: hostd keeps it and mints the access token "
                                  "a plugin signs in with")
        spent, why = gateway_client.redeem(ticket=ask.ticket, slug=SLUG, method=METHOD,
                                           path=binding_path(ask.trace, ask.digest, ask.names))
        if not spent:
            raise ask.refuse(403, f"no live decision from the sentinel authorises this start ({why})")
        derived, why = _derived(ask)
        if derived is None:
            raise ask.refuse(403, why)
        if clash := _misnamed(derived.secrets):
            raise ask.refuse(409, clash)
        keys = _keys(ask)
        if not handed.take(keys):
            raise ask.refuse(409, "a secret named here, or this ticket, was already used for this room")
        outcome, sent = "refused", False       # a failure that raises sets its own words below
        try:
            sealed = {row.name: row for row in derived.secrets}
            origin = origin_of(ask.plugin)
            found = {name: _value(name, ask.plugin, origin, sealed[name].scopes if name in sealed else None, bool(derived.needs),
                                  name in sealed and sealed[name].optional) for name in ask.names}
            offered = derived.within(_granted(found))
            if derived.tools and not offered.tools:      # an install room is offered none, and a grant leaves it none
                raise HTTPException(status_code=409, detail={"error": (
                    f"{ask.plugin}: what Google granted covers none of its tools that are on, so nothing was handed. Connect it again and leave the permissions ticked.")})
            notes = [note for _, note in found.values() if note]
            if left := [tool for tool in derived.tools if tool not in offered.tools]:
                notes.append(f"{len(left)} tool{'s' if len(left) != 1 else ''} left out: {', '.join(left)}")
            outcome, sent = "handed" + (f" [{'; '.join(notes)}]" if notes else ""), True
        except HTTPException as exc:
            outcome = f"refused: {exc.detail['error'] if isinstance(exc.detail, dict) else exc.detail}"
            raise
        except BaseException as exc:
            outcome = f"refused: the read of a secret failed ({type(exc).__name__})"
            raise
        finally:
            if not sent:
                handed.give_back(keys)
            ask.row(outcome)
        reply: dict[str, Any] = {"secrets": {name: value for name, (value, _) in found.items()}, "tools": list(offered.tools)}
        if derived.secrets:
            reply["layout"] = [row.place().to_dict() for row in derived.secrets]
        return reply

    app.include_router(router)

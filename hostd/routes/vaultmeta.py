"""`GET /v1/vault`: what the vault holds and what each item may be used for. Never a value.

One entry per held name: kind, scope, state, when written and last handed out. Built from `list`,
`status` and the trail's `get` rows, so no branch reaches a value; `full` scope only.

It is itself a vault access, recorded when it learns something: `list`/`status` rows are left the
first time a mount or entry is described and on each change (`_described`), not per poll. A load
answers the fixed 503 when the log cannot take a row, or (writing none) when the trail cannot be
appended to: `vault_audit.last_reads` checks and reads `last_used_ms` in one open, so a cut trail
never reads as "never used", and a deleted trail is not recreated (`vault_audit.audit`).

`GET /v1/vault/audit` is the access log: the trail's rows, newest first, with the chain's verdict
(`vault_audit.trail_view`); fields are picked by name, and the read leaves no row.

Scope is what the mount is for (`_KINDS`), not a field of the entry. The connector and account mounts
are named under `hostd/` alone (`tests/repo/test_connector_custody.py`), so the table lives here.
"""

from __future__ import annotations

import calendar
import copy
import threading
import time
from typing import Any

from fastapi import APIRouter, Body, Header, HTTPException, Query, Request

from core.security import rails
from core.security import vault as vault_mod
from core.security import vault_audit
from core.security.admission import PROVIDER_MOUNT
from core.clients import hostd_api as api
from core.rooms.domain.answer import MIN_LENGTH as ROOM_SECRET_MIN
from hostd.routes import roomsecrets
from hostd.secrets import ACCOUNT_MOUNT, BOX_SECRET_MOUNT, CHANNEL_MOUNT, CONNECTOR_MOUNT, ROOM_SECRET_MOUNT

__all__ = ["MAX_VALUE", "audit_rows", "described", "entries", "forget", "mount", "store"]

#: The most rows one `GET /v1/vault/audit` may ask for (`agent.vault_audit_rows_ceiling`, no default in code). The
#: read's memory follows `limit`. Its one caller, the console, asks `agent.vault_audit_rows_max`.
ROWS_CEILING = rails.agent_required_positive_int("vault_audit_rows_ceiling")

#: mount -> (kind the screen shows, what the name is scoped to; `{name}` is the held name). A kind names one mount: `secret` is the room mount
#: a plugin's token is typed into, so an entry id (`secret:<name>`) and a kind filter cannot mean a box's credential.
_KINDS: dict[str, tuple[str, str]] = {
    PROVIDER_MOUNT: ("api_key", "inference"),
    CONNECTOR_MOUNT: ("oauth_token", "connector:{name}"),
    ACCOUNT_MOUNT: ("password", "door"),
    ROOM_SECRET_MOUNT: ("secret", "room:{name}"),
    BOX_SECRET_MOUNT: ("box_credential", "box-edge:{name}"),
    CHANNEL_MOUNT: ("channel", "channel:{name}"),
}


#: mount -> the directory the access log names it by. The mount's own name is custody's, not the page's.
_DIRS: dict[str, str] = {PROVIDER_MOUNT: "providers", CONNECTOR_MOUNT: "connectors", ACCOUNT_MOUNT: "account",
                         ROOM_SECRET_MOUNT: "room-secrets", BOX_SECRET_MOUNT: "box-credentials",
                         CHANNEL_MOUNT: "channels"}


def _ms(stamp: str | None) -> int | None:
    """Epoch milliseconds of a `%Y-%m-%dT%H:%M:%SZ` stamp, or None when absent or unparseable."""
    try:
        return calendar.timegm(time.strptime(str(stamp), "%Y-%m-%dT%H:%M:%SZ")) * 1000
    except ValueError:
        return None


#: What the last load told the screen about each held entry: `(vault root, mount) -> name -> (revision, status)`, so a
#: load asks the store (audited) only for what differs and an open tab writes no rows. Metadata only; the lock makes
#: concurrent loads at a change write its rows once.
_SEEN: dict[tuple[str, str], dict[str, tuple[str | None, dict]]] = {}
_SEEN_LOCK = threading.Lock()


def _described(store: vault_mod.LocalEncryptedStore, root: str, mount_name: str) -> dict[str, dict]:
    """`name -> status` for one mount, leaving rows only for what changed since the last load.

    `revisions` says which entries differ without a row; only those are asked of `status`, and a mount seen
    first or whose names changed leaves its `list` row. A fresh process writes them all once. Revisions are
    taken before the reads (an extra row, never a stale answer). A refused row raises with nothing remembered.
    A record missing when read is remembered against no revision; a file whose name `status` would look up as
    another (` x.json`) is answered unreadable. Returns copies.
    """
    with _SEEN_LOCK:
        now = store.revisions(mount_name)
        before = _SEEN.get((root, mount_name))
        if before is None or before.keys() != now.keys():
            store.list(mount_name)
        learned: dict[str, tuple[str | None, dict]] = {}
        for name, revision in now.items():
            if before is not None and name in before and before[name][0] == revision:
                learned[name] = before[name]
                continue
            try:
                meta = store.status(mount_name, name)
            except vault_mod.VaultAuditUnavailable:
                raise
            except vault_mod.VaultError:
                meta = {"unreadable": True}   # shown as such: an entry that will not parse still exists
            missing = meta.get("present") is False and not meta.get("deleted")
            if missing and not vault_mod.is_plain(name):
                # `status` looked up another file than the one listed (` x.json` strips to `x`), so "missing" says
                # nothing about the listed entry: it is unreadable by its name.
                meta, missing = {"unreadable": True}, False
            learned[name] = (None if missing else revision, meta)
        _SEEN[(root, mount_name)] = learned
        return {name: copy.deepcopy(meta) for name, (_, meta) in learned.items()}


def described(mount_name: str) -> dict[str, dict]:
    """`name -> status` for one mount, a row only for what changed: the read of any screen that polls a mount (`_described`)."""
    return _described(vault_mod.LocalEncryptedStore(), str(vault_mod.vault_root()), mount_name)


def entries() -> list[dict]:
    """Every held name across every mount: metadata only, sorted by kind then name."""
    store, root = vault_mod.LocalEncryptedStore(), str(vault_mod.vault_root())
    described = [(mount_name, _described(store, root, mount_name)) for mount_name in vault_mod.mounts()]
    # One open of the trail is both the check that it takes a row and the read; a vault that holds nothing needs neither.
    used = vault_mod.last_reads() if any(held for _, held in described) else {}
    found: list[dict] = []
    for mount_name, held in described:
        kind, scope = _KINDS.get(mount_name, ("secret", f"mount:{mount_name}"))
        for name, meta in held.items():
            found.append({
                "id": f"{kind}:{name}", "service": name, "kind": kind,
                "scoped_to": [scope.format(name=name)],
                "state": ("unreadable" if meta.get("unreadable")
                          else "held" if meta.get("present") else "revoked"),
                "version": meta.get("version"),
                "created_ms": _ms(meta.get("created_time")),
                "last_used_ms": _ms(used.get((mount_name, name))),
                # The plugin and source a held room secret was typed for, when it was (`store`): what the console checks a new plugin's names against.
                **({"plugin": meta["plugin"], "origin": str(meta.get("origin") or "")}
                   if kind == "secret" and meta.get("present") and isinstance(meta.get("plugin"), str) else {}),
            })
    return sorted(found, key=lambda e: (e["kind"], e["service"]))


def audit_rows(limit: int, name: str | None = None, kind: str | None = None) -> dict:
    """The access log for the screen: `{rows, lines, break_at}`, newest first, narrowed to one name when given.

    A row is `{at_ms, actor, action, path, kind, why, outcome, linked}`, picked by name so no future field rides
    along. `why` is the opening route, `linked` whether the chain vouches for the row. Leaves no row.
    """
    held = next((m for m, (k, _) in _KINDS.items() if k == kind), None) if kind else None
    view = vault_audit.trail_view(limit, mount=held, path=name or None)
    rows = []
    for row in view["rows"]:
        mount_name = str(row.get("mount") or "")
        row_kind = _KINDS.get(mount_name, ("secret", ""))[0]
        rows.append({
            "at_ms": _ms(row.get("ts")), "actor": str(row.get("actor") or row.get("by") or ""),
            "action": str(row.get("action") or ""),
            "path": f"{_DIRS.get(mount_name, mount_name)}/{row.get('path') or ''}", "kind": row_kind,
            "why": str(row.get("by") or row.get("grant") or ""), "outcome": str(row.get("outcome") or ""),
            "linked": bool(row["linked"])})
    return {"rows": rows, "lines": view["lines"], "break_at": view["break_at"]}


#: The doors for the kinds with no reader of a free-form entry: a refusal names where each one is taken.
_DOORS = {"oauth_token": "an OAuth token is taken when you sign in from a connector's page",
          "password": "the account password is changed in Settings, under account",
          "channel": "a channel is enrolled and removed on its own door (PUT and DELETE /v1/channels/{platform}), which connects and disconnects it"}

#: The kinds the screen writes, replaces and forgets by name, each in the one mount its reader opens: a provider key (`forward._key_for`) and
#: a secret a plugin's room is lent (`roomsecrets._typed`).
_WRITABLE = {"api_key": PROVIDER_MOUNT, "secret": ROOM_SECRET_MOUNT}
#: What can be forgotten: the above, and a box credential an earlier lane stored. Nothing reads or writes one now, so forgetting is
#: the only verb it takes, and it is the owner's way to clear what the list still shows.
_FORGETTABLE = {**_WRITABLE, "box_credential": BOX_SECRET_MOUNT}

#: The longest value a room's file is made of. A typed token is a line; a service-account document or a key is a few kilobytes.
MAX_VALUE = 16384


def _mount_of(kind: str, takes: dict[str, str] = _WRITABLE) -> str:
    if kind not in takes:
        raise HTTPException(status_code=400, detail=_DOORS.get(kind, f"{kind!r} is not a kind the vault takes here; "
                                                                    "use api_key or secret"))
    return takes[kind]


def _value(secret: str) -> str:
    """The value as it is held: trimmed, and refused when it is empty, longer than `MAX_VALUE`, holds a NUL, or is not UTF-8 (a lone
    surrogate is valid JSON and cannot be written to a file). The refusal names the rule and never the value."""
    text = secret.strip()
    if not text or len(text) > MAX_VALUE or "\x00" in text:
        raise HTTPException(status_code=400, detail=f"the value must be 1 to {MAX_VALUE} characters with no NUL byte")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        raise HTTPException(status_code=400, detail="the value must be text a file can hold (UTF-8)") from None
    return text


def _plain(name: str) -> None:
    """Refuse a name the store would read as another entry (surrounding whitespace is stripped), so a write or a forget reaches the entry it names."""
    if not vault_mod.is_plain(name):
        raise HTTPException(status_code=400, detail="the name must have no surrounding whitespace")


def _row(kind: str, name: str, **fields: Any) -> dict:
    return {"id": f"{kind}:{name}", "kind": kind, "service": name, **fields}


def store(kind: str, name: str, secret: str, plugin: str | None = None, origin: str | None = None) -> dict:
    """Write one entry the screen typed, replacing any: `api_key` to the provider mount, `secret` to the room mount.

    Written in the shape its one reader takes (`chat._key_for`, `roomsecrets._typed`). Answers the list's row, never
    the value; a log that will not write raises `VaultAuditUnavailable` with nothing stored. A typed secret is kept
    for the plugin and install `origin` that stored it (from the plugin's page, or its sealed spec), and only that
    plugin's room is lent it (`roomsecrets._lent`). A replace naming none keeps the entry's plugin; a name kept for
    another plugin or source is refused.
    """
    held = _mount_of(kind)
    _plain(name)
    if kind == "secret" and (why := roomsecrets.typable(name)):
        raise HTTPException(status_code=400, detail=why)
    if plugin is not None and kind != "secret":
        raise HTTPException(status_code=400, detail="only a token typed for a plugin is kept for one")
    if kind == "secret" and 0 < len(secret.strip()) < ROOM_SECRET_MIN:
        raise HTTPException(status_code=400, detail=f"a connector's secret is at least {ROOM_SECRET_MIN} characters: a shorter one could not be "
                                                    "taken out of what its room answers, so the model could read it. Use a longer password.")
    try:
        data: dict[str, Any] = {"key" if kind == "api_key" else "value": _value(secret)}
        owner = roomsecrets.kept_for(name, plugin, origin) if kind == "secret" else None
        label = {"plugin": owner[0], "origin": owner[1]} if owner else None
        data.update(label or {})
        put = vault_mod.LocalEncryptedStore().put(held, name, data, label=label)
    except vault_mod.VaultAuditUnavailable:
        raise
    except (ValueError, vault_mod.VaultError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return _row(kind, name, stored=True, version=(put or {}).get("version"))


def forget(kind: str, name: str, plugin: str | None = None, origin: str | None = None) -> dict:
    """Forget one entry: the ciphertext goes and the name stays as revoked, so a plugin whose secret was forgotten is told it is not held.

    Always allowed and immediate; `forgotten` says whether anything went. A running room keeps its lent file until it
    stops. With `plugin` and `origin` it forgets only an entry kept for exactly that plugin and source (a removal's).
    """
    held = _mount_of(kind, _FORGETTABLE)
    if plugin is not None and (not vault_mod.is_plain(name) or kind != "secret" or not isinstance(origin, str)
                               or not roomsecrets.kept_exactly_for(name, plugin, origin)):
        return _row(kind, name, held=False, forgotten=False)        # a removal's forget of a name it could not have stored is the same answer as one nothing holds
    _plain(name)
    try:
        gone = vault_mod.LocalEncryptedStore().delete(held, name)
    except vault_mod.VaultAuditUnavailable:
        raise
    except (ValueError, vault_mod.VaultError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return _row(kind, name, held=False, forgotten=bool(gone))


def _plugin_of(body: Any) -> tuple[str | None, str | None]:
    """The plugin a typed token is for and the source it was installed from, if the request names them."""
    plugin, origin = (body.get("plugin"), body.get("origin")) if isinstance(body, dict) else (None, None)
    if (plugin is not None and not isinstance(plugin, str)) or (origin is not None and not isinstance(origin, str)):
        raise HTTPException(status_code=400, detail="plugin and origin are the plugin the secret is typed for and the source it was installed from")
    return plugin, origin


def mount(app: Any, authorize) -> None:
    router = APIRouter()

    @router.post("/v1/vault")
    def vault_put(request: Request, body: dict = Body(default={}),
                  authorization: str | None = Header(default=None)) -> api.VaultStored:
        """Store one provider key or typed secret the owner typed. Answers that it is held, never what it is."""
        authorize(request, authorization)
        text = {k: body.get(k) if isinstance(body.get(k), str) else "" for k in ("kind", "name", "secret")}
        if not text["name"].strip():
            raise HTTPException(status_code=400, detail="name is required")
        if text["kind"] in ("api_key", "secret") and not text["secret"].strip():
            raise HTTPException(status_code=400, detail="secret is required")
        return api.VaultStored(**store(text["kind"], text["name"].strip(), text["secret"].strip(), *_plugin_of(body)))

    @router.put("/v1/vault/{kind}/{name}")
    def vault_replace(kind: str, name: str, request: Request, body: Any = Body(default=None),
                      authorization: str | None = Header(default=None)) -> api.VaultHeld:
        """Replace what is held under `name` with `{value}`. Answers that it is held and which version, never the value."""
        authorize(request, authorization)
        value = body.get("value") if isinstance(body, dict) else None
        if not isinstance(value, str):
            raise HTTPException(status_code=400, detail="value is required: the text to hold")
        done = store(kind, name, value, *_plugin_of(body))
        return api.VaultHeld(**_row(kind, name, held=True, version=done["version"]))

    @router.delete("/v1/vault/{kind}/{name}")
    def vault_forget(kind: str, name: str, request: Request, plugin: str | None = Query(default=None), origin: str | None = Query(default=None),
                     authorization: str | None = Header(default=None)) -> api.VaultForgotten:
        """Forget what is held under `name`, or with `plugin` and `origin` only what is kept for exactly that plugin. Never refused for a name nothing holds."""
        authorize(request, authorization)
        return api.VaultForgotten(**forget(kind, name, plugin, origin))

    @router.get("/v1/vault")
    def vault_entries(request: Request, authorization: str | None = Header(default=None)) -> api.VaultEntries:
        """The Vault surface's list. A refused log is a 503 (`vault-audit-unavailable`), not a partial list."""
        authorize(request, authorization)
        return api.VaultEntries(entries=entries())

    @router.get("/v1/vault/audit")
    def vault_audit_rows(request: Request, limit: int | None = Query(default=None), name: str | None = Query(default=None),
                         kind: str | None = Query(default=None),
                         authorization: str | None = Header(default=None)) -> api.VaultAudit:
        """The Vault surface's access log: rows (never a value) and where the chain breaks, if it does."""
        authorize(request, authorization)
        if limit is None or limit < 1:   # the caller names the count (the console reads it from the policy); none is assumed here
            raise HTTPException(status_code=400, detail="limit is required and must be a positive integer")
        if limit > ROWS_CEILING:
            raise HTTPException(status_code=400, detail=f"limit is at most {ROWS_CEILING} (agent.vault_audit_rows_ceiling "
                                "in config/policy.json)")
        return api.VaultAudit(**audit_rows(limit, name, kind))

    app.include_router(router)

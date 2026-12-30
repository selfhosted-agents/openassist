"""`POST /api/v1/plugins/{name}/connect`: the owner connects an installed plugin's Google grant from its page (`docs/specs/plugins.md`).

The flow is the consent door's (`core.plugins.connectors.consent`, through `connect.begin_flow`), started for the scopes sealed in the plugin's
`spec.json` for that secret: the card the owner accepted, and not what the consent manifest says today. A link that asks Google for any
other set never leaves the console. The body may name the `secret` when a plugin has more than one grant; the callback is this console's
own, whatever the page sends. The grant itself is hostd's (`/connect/callback`): this route only starts it.

The owner may ask for LESS than the card, never more: a `level` the page offered (`core.plugins.domain.levels`, from the consent manifest) before Google's screen, or `add` (scopes of
the card) on top of what Google granted now, which is what "Grant send" sends. Both are an explicit list: no `include_granted_scopes`, so the grant is exactly what was asked.
"""

from __future__ import annotations

from fastapi import Body, Depends, HTTPException, Request

from core.api.v1._base import guarded
from core.api.v1.account import presence_always
from core.api.v1.connect import _callback_uri, begin_flow
from core.clients import hostd as hostd_client
from core.plugins.connectors import manifest
from core.plugins.adapters import policystore
from core.plugins.adapters.hostd import NO_CLIENT_SAYS, HostdVault
from core.plugins.domain import levels
from core.plugins.domain.secret import Secret, SecretKind

__all__ = ["connect_plugin"]


def _grant(rows: tuple[Secret, ...], named: object) -> Secret:
    """The `oauth` secret to connect: the one named, else the plugin's only one."""
    grants = [row for row in rows if row.kind is SecretKind.OAUTH]
    if not grants:
        raise HTTPException(409, {"error": "nothing_to_connect", "hint": "This connector holds no Google grant: it needs nothing connected."})
    if named is None:
        if len(grants) > 1:
            raise HTTPException(400, {"error": "secret_required", "hint": f"This connector has several grants ({', '.join(r.name for r in grants)}): name one."})
        return grants[0]
    if not isinstance(named, str):
        raise HTTPException(400, {"error": "bad_secret", "hint": "secret is the name of one of the connector's grants."})
    for row in grants:
        if row.name == named:
            return row
    raise HTTPException(404, {"error": "no_such_secret", "hint": f"This connector has no grant named {named[:64]}."})


def _part(grant: Secret, body: dict) -> list[str] | None:
    """The part of the card this tap asks for, or None for all of it: a `level` the card offers, or the scopes granted now plus `add`."""
    level, add = body.get("level"), body.get("add")
    if level is not None and add is not None:
        raise HTTPException(400, {"error": "one_of_level_or_add", "hint": "Ask for a level or for more on top of what is granted, not both."})
    if level is not None:
        consent, floor = manifest.consent_levels(grant.name), manifest.consent_floor(grant.name)
        chosen = levels.scopes_of(consent, grant.scopes, level, floor) if isinstance(level, str) else None
        if chosen is None:
            offered = ", ".join(row["id"] for row in levels.offered(consent, grant.scopes, floor)) or "none"
            raise HTTPException(400, {"error": "no_such_level", "hint": f"This sign-in has no such level. It offers: {offered}."})
        return chosen
    if add is None:
        return None
    if not isinstance(add, list) or not add or not all(isinstance(scope, str) for scope in add):
        raise HTTPException(400, {"error": "bad_add", "hint": "add is a list of the scopes to grant on top of what is granted."})
    if beyond := [scope[:120] for scope in dict.fromkeys(add) if scope not in grant.scopes]:
        # THE CARD IS THE CEILING HERE TOO, and said before hostd is asked or a link is made (the consent door holds the same line, one layer down, as `scopes_beyond_card`).
        raise HTTPException(400, {"error": "bad_add", "hint": f"{', '.join(beyond)} is not on this sign-in's card, so it cannot be added. It can be added to only what the card holds: {', '.join(grant.scopes)}."})
    held = HostdVault(hostd_client.connector_status).granted([grant])      # hostd's answer now, not what the page read when it was drawn
    if held is None:
        raise HTTPException(409, {"error": "not_connected", "hint": "Nothing is signed in for this connector yet (or what is stored has to be made again): sign in first."})
    if set(add) <= held:
        raise HTTPException(409, {"error": "already_granted", "hint": "That permission is already granted."})
    return [scope for scope in dict.fromkeys([*grant.scopes, *add]) if scope in held or scope in add]


@guarded.post("/plugins/{name}/connect", dependencies=[Depends(presence_always)])
def connect_plugin(name: str, request: Request, body: dict = Body(default={})) -> dict:
    store = policystore.files()
    if name not in store.names():
        raise HTTPException(404, {"error": "no_such_plugin", "detail": "No connector by that name."})
    held = store.read(name)
    if held is None:
        raise HTTPException(409, {"error": "plugin_off", "hint": "This connector is off: its files are missing, torn or not from one install."})
    grant = _grant(held.spec.secrets or (), (body or {}).get("secret"))
    part = _part(grant, body or {})
    try:
        began = begin_flow(grant.name, _callback_uri(request), card=grant.scopes, scopes=part)
    except HTTPException as exc:
        # hostd's hint for a machine with no OAuth client names environment variables and a terminal command: the page gets the code and a sentence for the owner.
        if isinstance(exc.detail, dict) and exc.detail.get("error") == "no_oauth_client":
            raise HTTPException(exc.status_code, {"error": "no_oauth_client", "hint": NO_CLIENT_SAYS}) from None
        raise
    return {"name": grant.name, "url": began.url, "expires_in_s": began.expires_in_s}

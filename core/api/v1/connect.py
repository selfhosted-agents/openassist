"""A proxy to hostd's OAuth consent flow, and only a proxy. hostd answers on its own port behind its
own bearer (`OPENASSIST_HOST_ADAPTER_TOKEN`), which also opens hostd's account, vault and chat
routes, so the page must never hold it: a person reaches a consent flow only through these routes.
The refresh token must never reach core, so NOTHING HERE TOUCHES A CREDENTIAL and no parameter could
ask for one. GUARDED, INCLUDING THE READ: it asks another process who the owner is signed in to, and
starting a flow is an act. The one exception is the callback Google sends the browser to, which
carries no credential of ours and is guarded by hostd's ticket instead.
"""

from __future__ import annotations

import html
import re
from collections.abc import Sequence

from fastapi import Body, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse

from core.plugins import connectors as connectors_mod
from core.api.v1._base import guarded, public
from core.api.v1.account import presence_always
from core.api.v1.account import refuse_the_room
from core.api.v1.spaces import rearm_rules_of
from core.plugins.connectors import clients as clients_mod
from core.plugins.connectors import consent
from core.plugins.connectors import setup as setup_mod
from core.clients import hostd as hostd_client
from core.db import migrate as migrations
from core.plugins.adapters import policystore
from core.plugins.adapters.keys import KeyRefusals

__all__ = ["CALLBACK_PATH", "begin_flow", "connect_status", "connect_start", "connect_callback",
           "connect_disconnect"]


#: The shape of an OAuth error code (`access_denied`). Anything else in `error` is a web page's own
#: text, which hostd would print on this origin.
_OAUTH_ERROR = re.compile(r"[a-z_]{1,64}")

#: Where Google sends the browser back. hostd lists the same path among the two it will put in a
#: redirect URI (`callback_uri`), and the flow test in `tests/connectors/test_connect_callback.py` fails if they drift.
CALLBACK_PATH = "/api/v1/connect/callback"


def _callback_uri(request: Request) -> str:
    """This door's own callback on the origin the browser reached it by. COMPUTED, NEVER ACCEPTED:
    `base_url` comes from the caller-controlled Host header, so it is not trusted, only NOT
    SUPPLIED BY THE PAGE. hostd validates it, keeps it on the ticket, and the callback says the
    same string again: a flow that comes back by another road is refused there."""
    return f"{str(request.base_url).rstrip('/')}{CALLBACK_PATH}"


def _must_exist(slug: str) -> None:
    """Refuse an unknown connector HERE, in our own words, before hostd is troubled: hostd's 404 is
    about consent files on disk and cannot say which names ARE real."""
    try:
        connectors_mod.load(slug)
    except connectors_mod.ManifestError as exc:
        known = sorted(m.slug for m in connectors_mod.load_all())
        raise HTTPException(404, {
            "error": "no_such_connector",
            "hint": f"{exc} This build ships: {', '.join(known) or 'none'}.",
        }) from None


def _hostd(call, *, unreachable: str):
    """One taxonomy for every hostd call, so three routes cannot disagree: a refusal keeps hostd's
    status where it means something to a surface, else 502, with hostd's inner object as
    `detail`."""
    try:
        return call()
    except hostd_client.HostdRefused as exc:
        # The statuses travel through: a `503 no_oauth_client` is a SETUP STEP the page renders as
        # instructions, and a 502 would read "connecting is broken".
        travels = exc.status if exc.status in (400, 404, 409, 503) else 502
        raise HTTPException(travels, exc.detail if exc.detail is not None else str(exc)) from None
    except hostd_client.HostdUnavailable as exc:
        raise HTTPException(503, {
            "error": "hostd_unreachable",
            "hint": f"{unreachable} ({exc})",
        }) from None


def _item(manifest, *, live: dict, reachable: bool) -> dict:
    """One consent's answers, assembled: the file verbatim, who shares its OAuth client, and hostd's account of it."""
    here = dict(live.get(manifest.slug) or {})
    return {
        "slug": manifest.slug,
        "name": manifest.name,
        "vendor": manifest.vendor,
        "manifest": manifest.raw,
        # WHAT ELSE A DISCONNECT TAKES DOWN: one OAuth client per vendor, and Google revokes the
        # grant rather than one token of it, so withdrawing one consent withdraws every other on the
        # client. Served with the card because the moment to be told is the moment of deciding, not a
        # 409 after the press.
        "siblings": [{"slug": slug, "name": name}
                     for slug, name in clients_mod.siblings_of(manifest.slug)],
        "live": {
            "known": reachable,
            "connected": bool(here.get("connected")) if reachable else False,
            "connected_ms": here.get("connected_ms"),
            "scopes": here.get("scopes") or [],
            "account": here.get("account"),
            "client_configured": bool(here.get("client_configured")) if reachable
                                 else False,
        },
    }


@guarded.get("/connect/status")
def connect_status(request: Request) -> dict:
    """Every consent this build ships, as two answers from two places, because they fail independently."""
    # `manifest` is the consent file VERBATIM and entire (a selection is the paraphrase ADR-007
    # forbids); `live` is hostd's, and `unknown` when hostd is down is not the same as disconnected.
    try:
        live = hostd_client.connector_status()
        reachable = True
    except (hostd_client.HostdUnavailable, hostd_client.HostdRefused):
        # NOT AN ERROR RESPONSE: every manifest is still true; only one field per card is unknown,
        # and the card says so.
        live, reachable = {}, False

    items = [_item(manifest, live=live, reachable=reachable) for manifest in connectors_mod.load_all()]
    return {"items": items, "setup": setup_mod.setup_card(callback_uri=_callback_uri(request), page=True),
            "hostd_reachable": reachable}


#: The status a surface sees for each way the door withholds a flow: the card or the consent changed under it (409), or hostd answered
#: with a link that is not the consent's (502, since the answer is the fault).
_CONSENT_STATUS = {"no_such_consent": 404, "card_differs": 409, "scopes_beyond_card": 400}


def begin_flow(slug: str, redirect_uri: str, card: Sequence[str] | None = None, scopes: Sequence[str] | None = None) -> consent.Began:
    """The consent door (`core.plugins.connectors.consent`) as a route calls it: hostd's refusals keep the statuses `_hostd` gives them, and
    the door's own become `{error, hint}` with the code the door gave. `card` is the sealed scopes of a plugin's secret, none for the
    Settings sign-in, which asks for the manifest's own. `scopes` is the part of the card the owner chose, none for all of it."""
    try:
        return _hostd(
            lambda: consent.begin(slug, redirect_uri=redirect_uri, card=card, scopes=scopes),
            unreachable="the credential boundary is not answering, and it is the only process "
                        "that may hold a Google credential — so the flow cannot start. "
                        "The vault service (hostd) is not running — restart it.")
    except consent.ConsentError as exc:
        raise HTTPException(_CONSENT_STATUS.get(exc.code, 502), {"error": exc.code, "hint": str(exc)}) from None


@guarded.post("/connect/{slug}/start", dependencies=[Depends(presence_always)])
def connect_start(slug: str, request: Request) -> dict:
    """Begin a consent flow and hand back the URL the browser has to visit. RETURNED, not redirected
    to: a 303 from an XHR is followed by the fetch, not by the window."""
    _must_exist(slug)
    began = begin_flow(slug, _callback_uri(request))
    return {"slug": slug, "url": began.url, "expires_in_s": began.expires_in_s}


#: A browser is looking at the callback, so what the door itself has to say is a page, not JSON. Token
#: names only (`tokens.css` owns the palette); the title and the sentence are ours, never hostd's or Google's.
_NOTICE = """<!doctype html>
<html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>OpenAssist \u00b7 {title}</title>
<link rel=stylesheet href="/app/static/tokens.css">
<style>body{{margin:0;min-height:100vh;display:grid;place-items:center;background:var(--bg);
color:var(--fg);font-family:var(--sans);font-size:var(--t-body-size);line-height:var(--t-body-lh)}}
main{{max-width:34rem;padding:var(--s-5)}} h1{{font-family:var(--serif);font-weight:500}}
p{{color:var(--fg-dim)}} a{{color:var(--fg)}}</style></head>
<body><main><h1>{title}</h1><p>{hint}</p><p><a href="/app/chat">Back to OpenAssist</a></p></main></body></html>
"""


def _notice(status: int, title: str, hint: str) -> HTMLResponse:
    """The door's own word about a callback it could not relay, as the page the browser asked for."""
    return HTMLResponse(_NOTICE.format(title=html.escape(title), hint=html.escape(hint)),
                        status_code=status,
                        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@public.get("/connect/callback", dependencies=[Depends(refuse_the_room)])
def connect_callback(request: Request, code: str | None = None, state: str | None = None,
                     error: str | None = None) -> HTMLResponse:
    """Where Google sends the owner's browser, relayed to hostd and answered with hostd's page, or
    with the door's own when hostd did not answer.

    PUBLIC, because a browser arriving from another site carries neither the bearer nor a
    `SameSite=Strict` cookie; the guard is hostd's single-use ticket. NOTHING HERE KEEPS OR LOGS THE
    CODE: it is passed on and gone (`tests/connectors/test_connect_callback.py` greps for it).
    """
    if error and not _OAUTH_ERROR.fullmatch(error):
        error = "unrecognised"
    try:
        status, page = hostd_client.connector_callback(
            code=code, state=state, error=error, redirect_uri=_callback_uri(request))
    except hostd_client.HostdUnanswered:
        # NOT "nothing was stored": hostd may be on its token exchange or its store right now.
        return _notice(504, "hostd did not answer in time",
                       "It may still be finishing: the account's card shows whether it connected.")
    except hostd_client.HostdUnavailable:
        return _notice(503, "hostd did not answer",
                       "The credential boundary is not running, so nothing was stored. Start the "
                       "vault service (hostd), then connect again from the account's page.")
    if page is None:
        return _notice(502, "hostd refused the callback",
                       "The account's card shows whether it connected; if not, start again from "
                       "its page.")
    if status < 400:
        # SIGNED IN AGAIN: a plugin's "Sign-in rejected" was the old grant's, and goes now rather than at its next call that answers.
        marks = KeyRefusals(lambda: migrations.connect(request.app.state.openassist_db))
        for plugin in marks.signed_in(policystore.files()):            # its watches paused on the old grant are read again
            rearm_rules_of(request.app.state.openassist_db, plugin)
    return HTMLResponse(page, status_code=status, headers={
        "Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@guarded.post("/connect/client", dependencies=[Depends(presence_always)])
def connect_client(body: dict = Body(...)) -> dict:
    """A courier for a vendor's OAuth client: core never sees the value (no branch reads one back;
    only the boolean `client_configured` returns), the custody rule in `hostd/secrets.py`."""
    # Keyed by VENDOR: one Google Cloud project issues one OAuth client for every Google consent.
    vendor = str((body or {}).get("vendor") or "").strip()
    if not vendor:
        raise HTTPException(400, "vendor is required")
    # FORWARDED WITHOUT BEING READ: the fields are picked out by key and never bound to a name in
    # core (`hostd_client.connector_client_setup` says why that is the custody rail, and what this
    # transit gives up).
    fields = {k: v for k, v in (body or {}).items() if k != "vendor"}
    return _hostd(
        lambda: hostd_client.connector_client_setup(vendor, fields),
        unreachable="the credential boundary is not answering, and it is the only process "
                    "that may hold this — so nothing was saved. "
"The vault service (hostd) is not running — restart it.")


@guarded.post("/connect/{slug}/disconnect")
def connect_disconnect(slug: str, acknowledge: bool = False) -> dict:
    """Revoke with the vendor and delete locally. THE SIBLINGS GO TOO: without
    `acknowledge` hostd answers 409 naming them and revokes nothing, so omission cannot kill a
    connector."""
    _must_exist(slug)
    return _hostd(
        lambda: hostd_client.connector_disconnect(slug, acknowledge=acknowledge),
        unreachable="the credential boundary is not answering, so nothing was revoked and "
                    "the credential is still where it was.")

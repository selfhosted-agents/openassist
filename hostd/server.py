"""`hostd`: the credentials process, the only process that holds a credential.

The control plane holds none: it asks hostd to attach a key to a call, and hostd answers with the
result, never the key. Anything that reaches this port can spend on the owner's keys, so:

  * on a host it binds loopback only and refuses to start otherwise; a wildcard needs the
    container marker and the waiver, both;
  * it requires a bearer token, and refuses to start without one;
  * it requires a usable daily spend ceiling (`hostd/spend.py`);
  * no route returns a credential, a prefix of one, or its length. The account routes answer
    with the session salt (useless without the bearer) and `verify` with yes or no; a room's
    credentials go to the rooms broker alone, under the sentinel's one-shot ticket
    (`hostd/routes/roomsecrets.py`).

From a container's point of view this port is the cloud: a `finance`/`health` task that can POST
here has reached a provider, so the zero-egress tests assert against this port by name.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import os
import time
from pathlib import Path

from fastapi import Body, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from core.runtime import in_container
from core.util import hops, watchdog
from core.security import turn as turn_mod
from core.security import vault as vault_mod
from hostd.routes import account as account_mod
from hostd.routes import connectors as connectors_mod
from hostd import secrets as secrets_mod
from hostd import spend as spend_mod
from core.plugins.connectors import clients as clients_mod
from core.plugins.connectors.clients import Client
from core.plugins.connectors.manifest import manifest_path
from html import escape
import hmac
from core.clients import hostd_api as api
from hostd import forwards
from hostd import identity
from hostd import restart
from hostd.routes import channels as channels_route
from hostd.routes import proxylist as proxylist_route
from hostd.routes import forward as forward_route
from hostd.routes import forwards as forwards_route
from hostd.routes import providers as providers_route
from hostd.routes import roomsecrets as roomsecrets_route
from hostd.routes import vaultmeta as vaultmeta_route

__all__ = ["create_app", "serve", "resolve_bind", "NonLoopbackBind", "MissingToken"]

DEFAULT_PORT = 8787
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "[::1]"})

#: Which bearer opens which route. A turn needs a model, the models it may pick from and which
#: accounts are connected; everything that changes custody is `full`, which a turn's capability
#: never satisfies. No route signs a connector read for a turn: the plugin's room reads with a
#: token this process mints.
#:
#: The only place a scope is written: `authorize()` reads it by the matched route, and
#: `tests/hostd/test_hostd_scopes.py` enumerates `app.openapi()` against it (not `app.routes`,
#: which hides included routers).
ROUTE_SCOPES: dict[tuple[str, str], str] = {
    ("GET", "/healthz"): "public",
    ("GET", "/v1/connect/callback"): "public",
    # The provider SDKs' `base_url` and the settlement of what they spent: a turn's capability swapped for the vault's key.
    ("POST", "/v1/anthropic/{path}"): "turn",
    ("GET", "/v1/anthropic/{path}"): "turn",  # `v1/models` alone: every other path is refused by method
    ("POST", "/v1/openai/{slug}/{path}"): "turn",
    ("GET", "/v1/openai/{slug}/{path}"): "turn",  # `models` alone: every other path is refused by method
    ("POST", "/v1/spend/settle"): "turn",
    ("GET", "/v1/providers"): "turn",
    # The models the owner chose (rt-75): written on the console's owner acts alone, so a turn's capability cannot widen it.
    ("GET", "/v1/models/chosen"): "full",
    ("PUT", "/v1/models/chosen"): "full",
    ("POST", "/v1/models/chosen/remove"): "full",
    ("PUT", "/v1/models/enforce"): "full",  # refusing models the owner did not choose, on or off
    ("GET", "/v1/vault"): "full",  # what the vault holds, never a value: the owner's surface, not a turn's
    ("POST", "/v1/vault"): "full",  # store a provider key or a typed secret from the Vault screen; the answer never carries it
    ("PUT", "/v1/vault/{kind}/{name}"): "full",  # replace what one name holds; the answer says held, never the value
    ("DELETE", "/v1/vault/{kind}/{name}"): "full",  # forget one name: its ciphertext goes and the name stays as revoked
    ("GET", "/v1/vault/trail"): "full",  # the custody trail's length and head, for the console's anchor: metadata only
    ("GET", "/v1/vault/audit"): "full",  # the access log's rows for the Vault screen, never a value; no row of its own
    ("GET", "/v1/forwards"): "full",  # the forward record's rows for one trace: span, proxy answer, status, timings; never a value
    # `rooms`: the same, for the rooms broker's uid and the secrets of a room it is starting.
    ("POST", "/v1/rooms/{room}/secrets"): "rooms",
    # On the turn path through `persona.connected_summary`: a 403 here makes the assistant
    # tell the owner no accounts are connected, which is a lie it cannot detect.
    ("GET", "/v1/connect/status"): "turn",

    ("POST", "/v1/connect/{slug}/start"): "full",
    ("POST", "/v1/connect/{slug}/disconnect"): "full",
    ("GET", "/v1/connect/{slug}/withdrawal"): "full",     # what a disconnect would do, as a read: it has no verb to mistake for the act
    ("POST", "/v1/connect/client"): "full",
    ("PUT", "/v1/providers/{slug}/key"): "full",
    # The owner's model hosts on the vault's proxy (`routes/proxylist.py`): `PUT` also takes the account password, checked here.
    ("GET", "/v1/egress"): "full",
    ("PUT", "/v1/egress/{slug}"): "full",
    ("DELETE", "/v1/egress/{slug}"): "full",
    ("DELETE", "/v1/providers/{slug}/key"): "full",
    # The owner's account, `full` only: the room reaching `verify` could guess the password
    # off-line; reaching `PUT` could choose it.
    ("GET", "/v1/account"): "full",
    ("PUT", "/v1/account"): "full",
    ("POST", "/v1/account/verify"): "full",
    # `channels`: a chat channel's entry, lent to the channels service's uid alone (`routes/channels.py`).
    ("GET", channels_route.PATH): "channels",
    ("PUT", channels_route.PATH): "channels",
    ("DELETE", channels_route.PATH): "channels",
}

#: The memory engines' own bearer. No route opens to it; one that presents it is refused. Absent means it has no
#: way in at all, which is the right default for a host: an empty expected value never matches.
ENGINE_TOKEN_ENV = "OPENASSIST_HOST_ADAPTER_ENGINE_TOKEN"
#: The 503 detail when the sentinel cannot be asked about a turn's capability (`GUARD_DOWN_HEADER`).
GUARD_DOWN_SAYS = "the guard (sentinel) is not answering, so this turn's pass cannot be checked"


#: Addresses that mean "every interface", which is the absence of a decision about which
#: network rather than a wider one. Refused unconditionally — see `resolve_bind`.
WILDCARD_HOSTS = frozenset({"0.0.0.0", "::", "[::]", "*", ""})


class NonLoopbackBind(RuntimeError):
    """The adapter was asked to listen somewhere it must not."""


class MissingToken(RuntimeError):
    """No usable bearer token. Fail closed — an open credential endpoint is worse
    than no endpoint."""


#: Every literal value `.env.example` has told someone to paste in: "copy this line exactly" is how
#: a placeholder reaches production. One place:
#: `tests/hostd/test_hostd.py::test_every_env_example_placeholder_is_on_the_refusal_list` greps
#: that file and fails on a value not here.
PLACEHOLDER_TOKENS = frozenset({"change-me-before-first-run"})

#: `PLACEHOLDER_TOKENS` casefolded once, for comparing against `_normalised_for_placeholder_check`.
_PLACEHOLDER_TOKENS_CASEFOLDED = frozenset(p.casefold() for p in PLACEHOLDER_TOKENS)


def _normalised_for_placeholder_check(value: str) -> str:
    """Whitespace and one layer of matching quotes stripped, then casefolded: an env-file writer or
    `compose`'s `env_file:` parsing can wrap the placeholder without it ceasing to be the placeholder."""
    stripped = value.strip()
    if len(stripped) >= 2 and stripped[0] == stripped[-1] and stripped[0] in "'\"":
        stripped = stripped[1:-1].strip()
    return stripped.casefold()


def resolve_bind(host: str | None = None) -> str:
    """The bind address, refusing anything that is not loopback.

    The escape hatch needs the words typed: a default that exposes the credential port to the LAN
    is the failure this avoids (Tailscale is the intended remote path, never 0.0.0.0 or Funnel).
    A wildcard needs both the container marker and the waiver; the same conditions live in
    `core.api.resolve_bind` and the Go gateway (`tests/api/test_bind_and_suite_boundaries.py`).
    """
    resolved = host or os.environ.get("OPENASSIST_BIND_ADDR") or "127.0.0.1"
    if resolved in LOOPBACK_HOSTS:
        return resolved
    if resolved.strip() in WILDCARD_HOSTS:
        if in_container() and os.environ.get("OPENASSIST_ALLOW_REMOTE_HOSTD") == "1":
            return resolved
        raise NonLoopbackBind(
            f"refusing to bind the credential endpoint to {resolved!r}, and "
            f"OPENASSIST_ALLOW_REMOTE_HOSTD does not widen this one on a host. A wildcard "
            f"binds every interface this machine has — café wifi included — and this port "
            f"spends on your provider keys. Bind 127.0.0.1, or name the "
            f"interface you mean: a Tailscale address is private by construction, "
            f"`0.0.0.0` is the opposite of a decision. Inside a container it is scoped by "
            f"the network namespace and is permitted with the waiver set."
        )
    if os.environ.get("OPENASSIST_ALLOW_REMOTE_HOSTD") == "1":
        return resolved
    raise NonLoopbackBind(
        f"refusing to bind the credential endpoint to {resolved!r}. This port spends on "
        f"your provider keys. Bind 127.0.0.1, or "
        f"a Tailscale address with OPENASSIST_ALLOW_REMOTE_HOSTD=1 if you mean it."
    )


def resolve_token(token: str | None = None) -> str:
    resolved = token if token is not None else os.environ.get("OPENASSIST_HOST_ADAPTER_TOKEN", "")
    normalised = _normalised_for_placeholder_check(resolved)
    if not normalised:
        # Unset, whitespace or a bare quote pair: a line that looks set but carries nothing is no bearer.
        raise MissingToken(
            "OPENASSIST_HOST_ADAPTER_TOKEN is not set. The credentials process will not start "
            "without one — an unauthenticated endpoint that can spend on your "
            "keys is not a boundary. Generate one with "
            "`python -c 'import secrets; print(secrets.token_urlsafe(32))'`."
        )
    if normalised in _PLACEHOLDER_TOKENS_CASEFOLDED:
        # `.env.example`'s value still in place (in any packaging): every copy of the repo would open the same door.
        raise MissingToken(
            "OPENASSIST_HOST_ADAPTER_TOKEN is still .env.example's placeholder. Run "
            "`bash deploy/mint-secrets.sh` to mint a real one."
        )
    return resolved



# ---------------------------------------------------------------- connectors ----

def _manifest_dir() -> Path:
    """The consent manifests, read from the product repo. hostd reads which scopes to ask Google for;
    core renders the consent card from the same file, so the URL's scopes are the card's by construction."""
    from core.plugins.connectors.manifest import manifest_dir

    return manifest_dir()


def _clients():
    """`core.plugins.connectors.clients`, deferred for the reason `_manifest_dir` is: one module answers which
    environment names hostd reads and which the setup card prints."""

    return clients_mod


def _client_pair(slug: str):
    """The OAuth client for this connector: pasted, then environment, then what this build ships.

    Four tiers, narrowest first: pasted in the browser, per-connector env, per-vendor env, shipped
    default; bring-your-own wins at every level. The pasted tier is a secret in custody that core
    never sees, so it is resolved here; only `client_configured`'s boolean crosses.
    """
    vendor = _clients().vendor_of(slug)
    if vendor and (pasted := connectors_mod.stored_client(vendor)):
        return Client((pasted[0], pasted[1], "stored"))
    return _clients().resolve(slug)


def _client_configured(slug: str) -> bool:
    """Is there a complete OAuth client for this connector? Never its values.

    The pasted tier is read through `client_held` (once per change, not per poll), since this runs for
    every manifest on every status poll and `stored_client` writes a custody row per call.
    """
    vendor = _clients().vendor_of(slug)
    if vendor and connectors_mod.client_held(vendor):
        return True
    return bool(_clients().resolve(slug))


def _oauth_client(slug: str) -> dict:
    """The OAuth client id and secret for one connector, plus its scopes.

    An installed app's client secret is not a user credential (it ships in every copy), so it comes
    from the environment, not the vault. The scopes come from the manifest, never the environment:
    a scope not on the card was not consented to.
    """
    client = _client_pair(slug)
    if not client:
        # THE NAME THE CARD PRINTS, from the same function the card asks. This hint used to
        # derive its own and named a different pair than the instructions did.
        wanted = _clients().recommended(slug)
        raise HTTPException(status_code=503, detail={
            "error": "no_oauth_client",
            "hint": (f"this build ships no Google client, so set {wanted[0]} and "
                     f"{wanted[1]}. `openassist connect {slug} --setup` prints the fifteen "
                     f"minutes of Google Cloud Console this needs, and so does the "
                     f"Library page."),
        })
    try:
        raw = json.loads(manifest_path(slug).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise HTTPException(status_code=404, detail={
            "error": "no_manifest",
            "hint": f"no consent manifest for {slug!r}, so there is nothing to consent to.",
        }) from None
    return {"client_id": client.id, "client_secret": client.secret,
            "scopes": tuple(raw.get("scopes", ()))}


def _redirect_uri(request: Request) -> str:
    """Where Google sends the browser back, derived from the bind this process answers on so it matches
    the registered URI byte for byte (else `redirect_uri_mismatch`)."""
    return f"http://{request.url.netloc}/v1/connect/callback"


#: The consent page's only style, a constant so the page's CSP can allow it by hash.
_CONSENT_STYLE = ("body{font:16px/1.6 -apple-system,system-ui,sans-serif;max-width:34rem;"
                  "margin:14vh auto;padding:0 1.5rem;color:#1a1a1a;background:#fafaf9}"
                  "h1{font-size:1.35rem;margin:0 0 .6rem}p{margin:0;color:#555}"
                  "@media(prefers-color-scheme:dark){body{background:#16181a;color:#e8e8e6}"
                  "p{color:#a8aca8}}")

#: hostd is its own origin, so the door's headers (`core/api/door.py: SECURITY_HEADERS`) do not reach its pages. The page runs no script and loads
#: nothing, so its CSP allows nothing but its one hashed style. `X-Frame-Options` is for browsers without `frame-ancestors`.
_PAGE_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; style-src 'sha256-"
                               + base64.b64encode(hashlib.sha256(_CONSENT_STYLE.encode("utf-8")).digest()).decode("ascii")
                               + "'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def _consent_page(title: str, detail: str, *, status: int = 200) -> HTMLResponse:
    """The page a person sees at the end of a consent flow.

    Every HTML hostd serves goes through here and is never framed
    (`tests/hostd/test_consent_page_never_framed.py`). It renders no code, state or token, the
    failure pages especially: echoing a rejected value puts it in a phished browser's history.
    """

    return HTMLResponse(status_code=status, headers=_PAGE_HEADERS, content=(
        "<!doctype html><meta charset=utf-8>"
        "<meta name=viewport content='width=device-width,initial-scale=1'>"
        f"<title>{escape(title)}</title>"
        f"<style>{_CONSENT_STYLE}</style>"
        f"<h1>{escape(title)}</h1><p>{escape(detail)}</p>"
    ))


def create_app(token: str | None = None, engine_token: str | None = None) -> FastAPI:
    expected = resolve_token(token)
    expected_engine = (engine_token if engine_token is not None
                       else os.environ.get(ENGINE_TOKEN_ENV, "")).strip()
    # Fail fast like `resolve_token`: a bad ceiling raises `CeilingError` now, not on the first metered call.
    spend_mod.ceiling_usd()
    spend_mod.jobs_share()
    grants = identity.load()

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI):
        lock = await run_in_threadpool(restart.take_lock)       # BEFORE any row is touched: a second hostd stops here and settles nothing of the first's
        try:
            await run_in_threadpool(restart.settle_leftovers)
            yield
        finally:
            os.close(lock)

    app = FastAPI(title="openassist hostd", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    @app.exception_handler(StarletteHTTPException)
    async def _hostd_refused(_req: Request, exc: StarletteHTTPException):
        """FastAPI's own answer to an `HTTPException`, plus the tag that says hostd made it (`forward_route.REFUSED_BY_HEADER`).
        A provider's relayed 401 is a `Response`, never an exception, so it never carries the tag: that is the whole of how core
        tells a refused key from a lapsed capability or a closed gate."""
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code,
                            headers={**(exc.headers or {}), forward_route.REFUSED_BY_HEADER: "hostd"})

    @app.exception_handler(vault_mod.VaultAuditUnavailable)
    async def _vault_audit_unavailable(_req: Request, _exc: vault_mod.VaultAuditUnavailable):
        """One answer for every vault-backed route: the log refused.

        Every route's own `except VaultAuditUnavailable: raise` is load-bearing: it sits in front of a
        broader `except VaultError`, and without it the exception answers 400 or is swallowed.
        """
        return JSONResponse(status_code=503, content={"detail": "vault-audit-unavailable"})

    @app.exception_handler(secrets_mod.VaultUnavailable)
    async def _vault_unavailable(_req: Request, _exc: secrets_mod.VaultUnavailable):
        """The vault FAILED (logged with its exception where it was caught): not "absent"."""
        return JSONResponse(status_code=503, content={"detail": "vault-unavailable"})

    def authorize(request: Request, header: str | None) -> str:
        """Which caller opened this route: `full`, `turn`, `rooms` or `public`. Refuses otherwise.

        The scope comes from `ROUTE_SCOPES` by the matched route, and every arm names the caller for
        `vault.caller`. A turn-scoped route opens to a live capability alone, asked of the gateway
        (`POST /turns/check`) on every request, never cached, so revocation is immediate.
        """
        # Constant-time compare: this guards a credential, and a timing oracle on a
        # loopback socket is still an oracle.

        # The template as `app.openapi()` writes it (`{path}`), which is what the census and the policy grants name;
        # `.path` would say `{path:path}` for a catch-all.
        route_path = getattr(request.scope.get("route"), "path_format", "")
        scope = ROUTE_SCOPES.get((request.method, route_path))
        if scope is None:
            # An unscoped route is refused, not defaulted: a safe default would hide the omission.
            raise HTTPException(status_code=403, detail="this route has no scope")
        # Which SERVICE, before which bearer: a caller outside the policy's `services.vault` is refused (hostd/identity.py).
        hop = identity.admit(grants, request, route_path, scope)
        via = f"services.vault.{hop}>" if grants else ""

        def _name_the_caller(opened: str, who: str, because: str) -> None:
            vault_mod.named(f"{opened}:{request.method} {route_path}", who, via + because)

        # Every arm names the route (`by`), the actor and the grant that opened it, on each vault row.
        if scope == "public":  # the OAuth callback writes a credential: public by necessity, not by exemption
            _name_the_caller("public", hop, "public")
            return "public"
        if scope in identity.ONLY:
            _name_the_caller(scope, hop, f"hop:{scope}")
            return scope

        supplied = ""
        if header and header.lower().startswith("bearer "):
            supplied = header[7:].strip()

        if hmac.compare_digest(supplied, expected):
            _name_the_caller("full", hop, "bearer:full")
            return "full"
        # THE ENGINE BEARER OPENS NO ROUTE. It is still minted, so a request that presents it is told so; an
        # empty expected value never matches, and `compare_digest("", "")` is true.
        if expected_engine and hmac.compare_digest(supplied, expected_engine):
            # A real bearer that may not have this route. 403 and not 401, because the
            # caller must not be told to go and find a better token.
            raise HTTPException(status_code=403,
                                detail="this bearer may not reach this route")
        # A TURN'S OWN CAPABILITY, for a turn-scoped route, once every fixed
        # bearer above has already failed to match.
        if supplied and scope == "turn":
            try:
                live, trace_id, principal, *terms = turn_mod.who_holds_turn(supplied)
            except turn_mod.GuardUnreachable:
                # NOT A BAD BEARER: the sentinel that would say whether it is good cannot be asked, and nothing runs on a pass nobody can vouch for (fail closed). Said apart from
                # the 401 so the owner reads that the guard is away and not that something of theirs is wrong (`GUARD_DOWN_HEADER`).
                raise HTTPException(status_code=503, detail=GUARD_DOWN_SAYS, headers={forward_route.GUARD_DOWN_HEADER: "1"}) from None
            if live:
                # WHAT THIS RUN MAY SPEND, for the route to read (`forward`): the capability's principal and root, and a task's budget.
                request.state.run_terms = spend_mod.RunTerms(principal, *(terms or ("", None)))
                request.state.trace_id = trace_id      # the gateway's answer, which is what the forward record keeps
                short = turn_mod.short_id(trace_id)
                # THE SPAN THE AGENT NAMED, first eight, so the custody row for the key names the call it was put on.
                span = request.headers.get(forwards.SPAN_HEADER, "")
                _name_the_caller(f"turn:{principal or 'unnamed'}:{short}{':' + span[:8] if forwards.valid_span(span) else ''}",
                                 f"{hop}/{principal or 'unnamed'}", f"capability:turn:{short}")
                return "turn"
        raise HTTPException(status_code=401, detail="bad or missing bearer token")

    # THE PRODUCT'S ONLY LANE TO A MODEL: the provider SDKs' `base_url`s, with the vault's key put on the call.
    forward_route.mount(app, authorize)
    forwards_route.mount(app, authorize)
    proxylist_route.mount(app, authorize)
    roomsecrets_route.mount(app, authorize)
    vaultmeta_route.mount(app, authorize)
    channels_route.mount(app, authorize)

    # Connectors: custody lives here as for provider keys (ADR-007, ADR-010 §1). Core asks; hostd holds.

    @app.post("/v1/connect/{slug}/start")
    def connect_start(slug: str, request: Request, body: dict = Body(default={}),
                      authorization: str | None = Header(default=None)) -> api.ConnectStarted:
        """Begin a consent flow: mint a single-use ticket and say where the browser goes.

        Bearer-guarded, which makes the unauthed callback safe: the callback carries a `state` only this
        route can produce, that lives ten minutes and is spent on first presentation. The flow ends on a
        page (hostd's own, or the console's relay); nothing a caller sends becomes a `Location` header.
        """
        authorize(request, authorization)
        client = _oauth_client(slug)
        # A page-started flow names the console's callback (the owner's browser never reaches this
        # port); a terminal-started one names none and gets this process's own. Either rides the ticket.
        supplied = str((body or {}).get("redirect_uri") or "")
        redirect_uri = connectors_mod.callback_uri(supplied) if supplied else _redirect_uri(request)
        if not redirect_uri:
            raise HTTPException(status_code=400, detail={
                "error": "bad_redirect_uri",
                "hint": "a consent flow comes back to a loopback origin on this product's own "
                        "callback path, and the one offered is neither.",
            })
        # The whole card unless the caller names part of it: what the owner chose before Google's screen, or the grant held plus one more. Refused before a ticket exists.
        chosen = (body or {}).get("scopes")
        try:
            scopes = connectors_mod.part_of_card(slug, chosen) if chosen is not None else tuple(client["scopes"])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail={"error": "bad_scopes", "hint": str(exc)}) from None
        state = connectors_mod.mint_state(slug, redirect_uri=redirect_uri, scopes=scopes if chosen is not None else ())
        return api.ConnectStarted(
            slug=slug,
            url=connectors_mod.authorize_url(
                client_id=client["client_id"],
                redirect_uri=redirect_uri,
                scopes=scopes,
                state=state,
                # PKCE: the verifier stays in this process and the URL carries its SHA-256. A public
                # client's shipped secret proves nothing, so this proves who redeems the code.
                code_challenge=connectors_mod.challenge_for(state)),
            expires_in_s=connectors_mod.STATE_TTL_S,
        )

    @app.get("/v1/connect/callback")
    def connect_callback(request: Request, code: str | None = None,
                         state: str | None = None, error: str | None = None,
                         redirect_uri: str | None = None):
        """Where Google sends the browser back. One of two routes here with no bearer.

        The guard is the ticket: forged, expired and reused fail alike, since `consume_state` pops.
        The HTML page never renders a token, code or state. `redirect_uri` is the URI the browser
        arrived on, as the console relays it (absent: this process's own); it must equal the ticket's.
        """
        authorize(request, None)
        if error:
            # Google's error redirect carries the ticket too: it is SPENT, so a Cancel ends the flow,
            # and a state that is not live is counted like any other probe.
            with contextlib.suppress(connectors_mod.StateError):
                connectors_mod.consume_state(state or "")
            return _consent_page("Google refused", f"Google said: {error}. Nothing was stored.")
        if not code or not state:
            connectors_mod.note_refused_callback()
            return _consent_page("Something is missing",
                                 "That link did not carry both a code and a ticket. "
                                 "Start the connection again from OpenAssist.")
        try:
            ticket = connectors_mod.consume_state(state)
        except connectors_mod.StateError as exc:
            return _consent_page("That link is not one we are waiting for", str(exc), status=401)
        slug = ticket.slug
        if ticket.redirect_uri != (redirect_uri if redirect_uri is not None else _redirect_uri(request)):
            # The ticket is spent, so a callback by another road ends the flow; the row names no URI.
            vault_mod.audit("consent", connectors_mod.CONNECTOR_MOUNT, slug,
                            outcome="refused: the callback's redirect_uri is not the ticket's")
            return _consent_page("That link is not one we are waiting for",
                                 "It did not come back by the road this connection started on. "
                                 "Start again from OpenAssist.", status=401)

        client = _oauth_client(slug)
        try:
            got = connectors_mod.exchange_code(
                code=code, client_id=client["client_id"],
                client_secret=client["client_secret"],
                redirect_uri=ticket.redirect_uri,
                # The verifier off the ticket just spent, so a code presented with another ticket has none.
                code_verifier=ticket.verifier)
        except connectors_mod.CredentialError as exc:
            return _consent_page("The exchange failed", str(exc), status=502)

        granted = got.get("scope", "").split() or list(ticket.scopes or client["scopes"])
        card = connectors_mod.asked_scopes(slug)
        # A grant that would be a reconnect never replaces one that is kept: a raise the owner cut below the floor leaves the old grant working.
        if connectors_mod.reconnect_why(slug, granted, card)[0] and (kept := connectors_mod.read_token(slug)) and not connectors_mod.reconnect_why(slug, kept.get("scopes"), card)[0]:
            return _consent_page("Nothing was changed", "Google granted less than this sign-in needs, or more than its card shows, "
                                 "so the sign-in you had is kept and still works. You can close this tab.")
        # NOR DOES ONE NARROWER THAN THE GRANT HELD: a raise the owner trimmed on Google's screen would drop what they had, unsaid.
        if (kept := connectors_mod.read_token(slug)) and (lost := [s for s in kept.get("scopes") or [] if s not in granted and s in card]):
            return _consent_page("Nothing was changed", "Google did not return: " + ", ".join(s.rsplit("/", 1)[-1] for s in lost)
                                 + ". The sign-in you had is kept and still works. To add more, start again from OpenAssist and leave "
                                 "those ticked on Google's screen. You can close this tab.")
        connectors_mod.store_token(slug, {
            "refresh_token": got["refresh_token"],
            "access_token": got.get("access_token"),
            "expires_at": time.time() + float(got.get("expires_in", 3600)) - 60,
            "scopes": granted,
            # What this flow asked Google for, kept beside what Google granted (`scopes`): a page tells a level the owner
            # chose from a grant Google cut short by comparing the two. Scope names only.
            "asked": list(ticket.scopes or client["scopes"]),
            "connected_ms": int(time.time() * 1000),
            "account": connectors_mod.probe_account(slug, token=got.get("access_token") or ""),
        })
        return _consent_page(
            f"{slug} is connected",
            "The credential is in OpenAssist's own encrypted store on this Mac and never "
            "leaves it. You can close this tab and go back to OpenAssist.")

    @app.get("/v1/connect/status")
    def connect_status(request: Request,
                       authorization: str | None = Header(default=None)) -> api.ConnectStatus:
        """Whether each connector is connected: never the credential, not even its length.

        `client_configured` tells "not connected" from "no OAuth client yet" (different next steps);
        a boolean, nothing of the contents. `refused_callbacks` counts callbacks with no live ticket
        since start, so a scan is visible without a custody row per probe.
        """
        authorize(request, authorization)
        slugs = sorted(p.stem for p in _manifest_dir().glob("*.json")) if _manifest_dir().is_dir() else []
        found = {slug: {**connectors_mod.status(slug), "client_configured": _client_configured(slug)}
                 for slug in slugs}
        return api.ConnectStatus(connectors=found, refused_callbacks=connectors_mod.refused_callbacks())

    @app.post("/v1/connect/{slug}/disconnect")
    def connect_disconnect(slug: str, request: Request,
                           acknowledge: bool = Query(default=False),
                           only_if_last: bool = Query(default=False),
                           authorization: str | None = Header(default=None)) -> api.Disconnected:
        """Revoke with the vendor, then delete locally. A miss is not an error.

        409 when the grant is shared: Google revokes the whole grant of an OAuth client, so this
        answers with the sibling connectors it would take down and does nothing until the caller
        confirms. `only_if_last` withdraws without the 409: it forgets this credential and revokes
        with the vendor only if no other consent holds one (`connectors.withdraw`); `kept_for`
        names those that kept it. No dry run: a flag that turns the act into a question is one
        dropped parameter from the act; read `GET /v1/connect/{slug}/withdrawal` instead.
        """
        authorize(request, authorization)
        if only_if_last:
            revoked, kept = connectors_mod.withdraw(slug)
            return api.Disconnected(slug=slug, revoked_upstream=revoked, kept_for=list(kept))
        try:
            revoked = connectors_mod.revoke(slug, acknowledge=acknowledge)
        except connectors_mod.SharedGrant as shared:
            # 409, not 400: nothing about the request is malformed. The state of the world
            # is that this credential is shared, and the caller is being told so.
            raise HTTPException(status_code=409, detail={
                "error": "shared_grant", "slug": slug,
                "siblings": [{"slug": s, "name": n} for s, n in shared.siblings],
                "says": str(shared)}) from None
        return api.Disconnected(slug=slug, revoked_upstream=revoked)

    @app.get("/v1/connect/{slug}/withdrawal")
    def connect_withdrawal(slug: str, request: Request,
                           authorization: str | None = Header(default=None)) -> api.Withdrawal:
        """What `only_if_last` would do for this consent, and nothing done: whether it holds a credential, whether the grant would
        be revoked at the vendor, and the consents that would keep it (`connectors.withdrawal`). Metadata, never a value."""
        authorize(request, authorization)
        return api.Withdrawal(slug=slug, **connectors_mod.withdrawal(slug))

    @app.post("/v1/connect/client")
    async def connect_client(request: Request,
                             authorization: str | None = Header(default=None)) -> api.ClientHeld:
        """Hold a vendor's OAuth client, pasted from the browser. Never reads one back.

        So a connector is set up with clicks, not a secret in a working-tree file. The pair goes into
        the encrypted store beside the refresh token; it answers whether, never what, and no path
        here or under `core/` reads it back.
        """
        authorize(request, authorization)
        body = await request.json()
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="expected a JSON object")
        vendor = str(body.get("vendor") or "").strip()
        if not vendor:
            raise HTTPException(status_code=400, detail="vendor is required")
        try:
            if body.get("forget"):
                return api.ClientHeld(vendor=vendor, configured=False,
                                      forgotten=connectors_mod.forget_client(vendor))
            connectors_mod.put_client(
                vendor, client_id=str(body.get("client_id") or ""),
                client_secret=str(body.get("client_secret") or ""))
        except connectors_mod.vault.VaultAuditUnavailable: raise
        except (ValueError, connectors_mod.vault.VaultError) as exc:
            # 400 for both refusals: a vendor name with a separator or leading dot is the person's
            # next keystroke, and the vault's sentence goes back to them.
            raise HTTPException(status_code=400, detail=str(exc)) from None
        return api.ClientHeld(vendor=vendor, configured=True)

    # The provider-key routes live in their own module now — `providers.py`'s own header
    # says why — mounted here exactly as `forward_route` is above.
    providers_route.mount(app, authorize)

    # The account. Why it is a credential and lives here: `hostd/routes/account.py` (the room mounts
    # the door's database read-write and could replace a verifier there). The verifier goes one way:
    # `PUT` stores, `GET` answers presence and the cookie salt, `verify` yes or no.

    @app.get("/v1/account")
    def account_status(request: Request,
                       authorization: str | None = Header(default=None)) -> api.AccountStatus:
        """Whether an account exists, its username, and the session salt."""
        authorize(request, authorization)
        try:
            return api.AccountStatus(**account_mod.status())
        except vault_mod.VaultAuditUnavailable: raise
        except vault_mod.VaultError as exc:
            # 503, not an empty answer: "the vault will not open" is not "no account", and the
            # second sends the owner to a setup form that cannot write.
            raise HTTPException(status_code=503, detail=str(exc)) from None

    @app.put("/v1/account")
    def account_put(request: Request, body: dict = Body(default={}),
                    authorization: str | None = Header(default=None)) -> api.AccountWritten:
        """Create the account or change it. Rotates the session salt either way.

        No current password is asked: the caller holds the `full` bearer, which already decides
        approvals, and this is the recovery path. The door's `POST /api/v1/password` asks, because
        its caller may be a cookie.
        """
        authorize(request, authorization)
        try:
            return api.AccountWritten(**account_mod.put(str((body or {}).get("username") or ""),
                                                        str((body or {}).get("password") or ""),
                                                        if_absent=bool((body or {}).get("if_absent"))))
        except account_mod.AccountExists as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        except account_mod.AccountRefused as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        except vault_mod.VaultAuditUnavailable: raise
        except vault_mod.VaultError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from None

    @app.post("/v1/account/verify")
    def account_verify(request: Request, body: dict = Body(default={}),
                       authorization: str | None = Header(default=None)) -> api.AccountVerified:
        """Does this pair open the account? `{ok, session_salt}`.

        200 either way: a 401 here would mean the caller's bearer was wrong.
        """
        authorize(request, authorization)
        try:
            return api.AccountVerified(**account_mod.verify(str((body or {}).get("username") or ""),
                                                            str((body or {}).get("password") or "")))
        except vault_mod.VaultAuditUnavailable: raise
        except vault_mod.VaultError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from None

    @app.get("/healthz")
    def healthz(request: Request, authorization: str | None = Header(default=None)) -> api.Health:
        """Public for liveness (a container healthcheck has no bearer and the slim image no curl): `{"status":
        "ok"}` and nothing else, still through `authorize` so the `public` row of `ROUTE_SCOPES` governs it."""
        authorize(request, None)
        return api.Health(status="ok")

    @app.get("/v1/vault/trail")
    def vault_trail(request: Request, authorization: str | None = Header(default=None),
                    at: int = Query(0, ge=0)) -> api.VaultTrail:
        """The custody trail's `{lines, head, at_hash}` (line `at`'s hash) for the console's external anchor:
        metadata only, and not a custody access. Its scope is the table's `full` row, like every owner route."""
        authorize(request, authorization)
        return api.VaultTrail(vault_trail=vault_mod.trail_head(at))

    return app


def serve(host: str | None = None, port: int | None = None) -> None:
    import uvicorn  # lazy: test_hostd.py stubs sys.modules["uvicorn"]; needs a fresh import.

    bind = resolve_bind(host)
    resolved_port = port or int(os.environ.get("OPENASSIST_HOST_ADAPTER_PORT", DEFAULT_PORT))
    app = create_app()
    print("  hostd  the credential boundary")
    # The address actually resolved, not the default.
    reach = "loopback only" if bind in LOOPBACK_HOSTS else "REACHABLE OFF THIS MACHINE"
    print(f"  bind   http://{bind}:{resolved_port}   ({reach})")
    print("  every credential this product holds lives HERE and nowhere else\n")
    watchdog.start("hostd", watchdog.http_ok(watchdog.probe_host(bind), resolved_port, "/healthz"))
    if hops.hop_dir() is not None:      # the port serves the loopback healthcheck; every caller uses the socket
        return hops.run(app, "vault", host=bind, port=resolved_port, tcp=True)
    uvicorn.run(app, host=bind, port=resolved_port, log_level="warning", proxy_headers=False)

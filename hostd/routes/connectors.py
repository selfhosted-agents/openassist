"""Connector custody: the OAuth dance, and the store the refresh token lives in.

hostd holds every credential (ADR-007, ADR-010 §1): core asks hostd to fetch, hostd attaches the
token, and the token never crosses back. No route returns a token, and `status()` answers with a
boolean and a timestamp; a test asserts the mount name appears here and nowhere under `core/`.

The callback is the one route that cannot be bearer-authed (Google redirects a browser). Its
guard: the bearer-guarded start route mints a single-use `state` with a ten-minute life, and the
callback accepts one presentation of one unexpired value. Forged, expired and reused are three
tested refusals.

The store is the product's encrypted, audited vault, through `hostd/secrets.py`, never a plaintext
file beside the code. No new dependency here: every package imported into the process that holds
every credential is a supply-chain path to all of them.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeVar

from core.plugins.connectors import clients as clients_mod
from core.plugins.connectors import manifest as manifest_mod
from core.security import vault

from hostd import secrets as secrets_mod

__all__ = [
    "CONNECTOR_MOUNT", "STATE_TTL_S", "CredentialError", "StateError",
    "Ticket", "callback_uri", "mint_state", "challenge_for", "consume_state", "store_token", "read_token", "forget_token",
    "status", "note_refused_callback", "refused_callbacks", "exchange_code", "access_token", "mint_access_token",
    "authorize_url", "revoke", "holding", "withdraw", "withdrawal",
    "api_get", "API_HOSTS", "google_url", "JOURNEY_GOOGLE_ENV",
    "ACCOUNT_PROBE", "probe_account", "asked_scopes", "required_scopes", "part_of_card", "missing_scopes", "extra_scopes", "reconnect_sentence", "reconnect_why",
    "limited_sentence", "widened_sentence",
]

#: The connector mount, one path per slug; defined in `hostd/secrets.py` and re-exported.
CONNECTOR_MOUNT = secrets_mod.CONNECTOR_MOUNT

#: How long a consent flow may stay open: longer than a consent screen, shorter than a closed lid.
STATE_TTL_S = 600.0

#: Google's endpoints: wire details, not manifest fields. The manifest's `egress_hosts` is what the
#: owner sees, and a test conserves these against it.
AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
REVOKE_ENDPOINT = "https://oauth2.googleapis.com/revoke"

#: The one way a Google endpoint moves: set on the vault by `deploy/journey.override.yml` alone
#: (`tests/connectors/test_google_endpoints.py`), for the journey's fake host only. A setting that
#: could name any host would send the refresh token and client secret there.
JOURNEY_GOOGLE_ENV = "OPENASSIST_JOURNEY_GOOGLE_BASE"
_JOURNEY_GOOGLE_HOST = "stub"


def google_url(url: str) -> str:
    """`url` as it is, or the same path on the journey's fake Google when the journey says so."""
    try:
        base = urllib.parse.urlsplit(os.environ.get(JOURNEY_GOOGLE_ENV, "").strip())
        named = base.hostname == _JOURNEY_GOOGLE_HOST and base.username is None
    except ValueError:
        return url
    if base.scheme != "http" or not named:
        return url
    real = urllib.parse.urlsplit(url)
    return real._replace(scheme=base.scheme, netloc=base.netloc,
                         path=base.path.rstrip("/") + real.path).geturl()


class CredentialError(RuntimeError):
    """The credential could not be stored, read or removed. Never carries the secret."""


class StateError(RuntimeError):
    """The callback presented a `state` this process did not mint, or minted once already."""


# ------------------------------------------------------------------ the state token ----

@dataclass(frozen=True)
class Ticket:
    """One live consent flow: which connector, and the redirect URI and verifier it was minted with."""

    slug: str
    #: Where Google sends the browser back, fixed at the start: the authorize URL, the callback check
    #: and the token exchange must use the same string byte for byte.
    redirect_uri: str = ""
    #: The PKCE code verifier for this flow. Minted with the ticket, spent with it, and it
    #: never leaves this process: what travels is its SHA-256, which is the whole mechanism.
    verifier: str = ""
    #: The scopes this flow asks Google for, in the manifest's order: the whole card, or the part the owner chose (`connect_start`). Empty is the manifest's, whole.
    scopes: tuple[str, ...] = ()


#: Live consent flows: state -> (ticket, minted_at). In memory only: a restart invalidates every open
#: flow, and a durable one would be an authorization bypass on disk.
_PENDING: dict[str, tuple[Ticket, float]] = {}

#: Hostnames a consent flow may come back on. Narrower than `core.clients.hostd.is_loopback`:
#: `host.docker.internal` is not where Google sends the owner's browser.
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "[::1]"})


#: PKCE verifier length: RFC 7636 allows 43-128 characters; 64 random bytes sits inside the range.
_VERIFIER_BYTES = 64


def _challenge(verifier: str) -> str:
    """The S256 transform: base64url(SHA-256(verifier)), no padding. Never `plain`, which puts the verifier in a browser URL."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


#: The paths a consent flow may come back on: hostd's own callback (a flow started from a
#: terminal, whose browser reaches hostd's loopback port) and the console's relay to it (a flow
#: started from a page, whose browser reaches only the console).
_CALLBACK_PATHS = frozenset({"/v1/connect/callback", "/api/v1/connect/callback"})


def callback_uri(candidate: str) -> str:
    """A redirect URI this process will give Google, or "" for none: a loopback origin and one of
    the two callback paths, refused rather than trimmed: a caller sending a query has an intent this
    process cannot guess, and guessing is how a redirect URI grows a payload."""
    parts = urllib.parse.urlsplit((candidate or "").strip())
    if parts.path not in _CALLBACK_PATHS or parts.query or parts.fragment:
        return ""
    if parts.scheme not in ("http", "https") or (parts.hostname or "").lower() not in _LOOPBACK_HOSTS:
        return ""
    return f"{parts.scheme}://{parts.netloc}{parts.path}"


def mint_state(slug: str, *, redirect_uri: str = "", scopes: tuple[str, ...] = (), now: float | None = None) -> str:
    """A single-use ticket for one consent flow. Called only from the bearer-guarded route.

    The PKCE verifier rides this ticket, which already has what PKCE needs: minted by a guarded
    route, in memory only, single use, swept after ten minutes. A public client's secret ships in
    every copy, so PKCE is what stops an intercepted code being redeemed by someone else.
    """
    _sweep(now)
    state = secrets.token_urlsafe(32)
    _PENDING[state] = (Ticket(slug=slug, redirect_uri=redirect_uri, scopes=scopes,
                              verifier=secrets.token_urlsafe(_VERIFIER_BYTES)),
                       time.monotonic() if now is None else now)
    return state


def challenge_for(state: str) -> str:
    """The `code_challenge` for a ticket this process minted.

    Reads, does not pop: the challenge builds the authorize URL; `consume_state` spends the ticket
    at the callback. Raises on an unknown state: a silent "" would build a URL with no PKCE and
    the flow would still work.
    """
    found = _PENDING.get(state)
    if found is None or not found[0].verifier:
        raise StateError(
            "no live consent flow for that ticket, so there is no code challenge to send. "
            "The authorize URL must be built from a ticket this process has just minted."
        )
    return _challenge(found[0].verifier)


def consume_state(state: str, *, now: float | None = None) -> Ticket:
    """Spend a ticket, returning what it was minted for.

    Popped, not read: a check-then-delete leaves the window a replay wants. Reuse and forgery get the same refusal.
    """
    _sweep(now)
    found = _PENDING.pop(state, None)
    if found is None:
        note_refused_callback()
        raise StateError(
            "that consent link is not one this process is waiting for. It may have "
            "expired, been used already, or come from somewhere else. Start again."
        )
    return found[0]


#: Callbacks that carried no live ticket since this process started. The callback is PUBLIC (any page
#: can hit it), so a probe earns no custody row; this count is how a scan shows. In memory, a number only.
_REFUSED = [0]
_REFUSED_LOCK = threading.Lock()


def note_refused_callback() -> None:
    with _REFUSED_LOCK:
        _REFUSED[0] += 1


def refused_callbacks() -> int:
    return _REFUSED[0]


def _sweep(now: float | None = None) -> None:
    moment = time.monotonic() if now is None else now
    for state, (_ticket, minted) in list(_PENDING.items()):
        if moment - minted > STATE_TTL_S:
            del _PENDING[state]


def pending_count() -> int:
    """For the tests and for `status()`. Never the states themselves."""
    _sweep()
    return len(_PENDING)


# ----------------------------------------------------------------------- the store ----

def store_token(slug: str, payload: dict) -> None:
    """Write one connector's credential bundle to the store, replacing any previous one.

    And read it back: the only thing between a failed store and a connector reporting connected
    while holding nothing (an earlier custody truncated secrets at 128 bytes and exited 0).
    """
    try:
        secrets_mod.provider().put(CONNECTOR_MOUNT, slug, payload)
    except vault.VaultAuditUnavailable: raise     # the log refused, not the write
    except vault.VaultError as exc:
        raise CredentialError(str(exc)) from None
    if read_token(slug) != payload:
        raise CredentialError(
            f"the credential store did not keep the {slug} credential. Nothing is connected.")


def read_token(slug: str) -> dict | None:
    """The credential bundle, or None when nothing is connected. hostd-only by construction."""
    try:
        return secrets_mod.provider().get(CONNECTOR_MOUNT, slug)
    except vault.VaultAuditUnavailable: raise    # NOT "not connected" — unknown, not absent
    except vault.VaultError:
        # An entry that will not open reads as not connected (reconnecting overwrites it), not a 500.
        return None


def forget_token(slug: str) -> bool:
    """Revoke the stored credential. False when there was nothing to revoke."""
    try:
        return secrets_mod.provider().delete(CONNECTOR_MOUNT, slug)
    except vault.VaultAuditUnavailable: raise
    except vault.VaultError:
        return False


#: What the last audited open of a stored entry told `status`, by the entry's `vault.revision`: a poll at
#: the same revision is answered from here and writes no custody row. Non-secret fields only; one slot per entry.
_OPENED: dict[tuple[str, str], tuple[str, object]] = {}
_OPENED_LOCK = threading.Lock()
_T = TypeVar("_T")


def _opened_once(path: str, ask: Callable[[], _T], nothing: _T) -> _T:
    """What `ask()` says about `CONNECTOR_MOUNT/path`, opening the entry only when it has changed.

    A status poll hands nothing over, so it must not leave a hand-over's row per poll: `ask` (an
    audited open) runs once per change of the entry (`vault.revision`). Nothing held answers
    `nothing` without opening. The revision is taken before `ask`, so a racing write costs an
    extra row, never a stale answer; the lock makes two polls at a change write one row. A raised
    failure stores nothing; a refusal (`read_token` answering not connected) is remembered against
    the revision.
    """
    try:
        revision = secrets_mod.provider().revision(CONNECTOR_MOUNT, path)
    except vault.VaultError:
        return ask()
    if revision is None:
        return copy.deepcopy(nothing)
    key = (str(vault.vault_root()), path)
    with _OPENED_LOCK:
        held = _OPENED.get(key)
        if held is not None and held[0] == revision:
            return copy.deepcopy(held[1])
        answer = ask()
        _OPENED[key] = (revision, answer)
        return copy.deepcopy(answer)


def _manifest_list(slug: str, key: str) -> tuple[str, ...] | None:
    """One list of the consent manifest `slug`, read from the file as it is now, or None for a connector with no manifest, one that will not
    parse or one with no such list. Never cached: a release that changes the manifest has to show on the next poll."""
    try:
        raw = json.loads((manifest_mod.manifest_dir() / f"{slug}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict) or not isinstance(raw.get(key), list):
        return None
    return tuple(str(scope) for scope in raw[key])


def asked_scopes(slug: str) -> tuple[str, ...]:
    """The scopes the consent manifest asks the vendor for now. A connector with no manifest, or one that will not parse, asks for none, so none
    can be missing."""
    return _manifest_list(slug, "scopes") or ()


def required_scopes(slug: str) -> tuple[str, ...]:
    """The floor: the scopes a grant must hold to be kept at all, the manifest's `required`. A manifest that names none (or names a scope its card does
    not ask for) takes the whole card as its floor, so a connector that never said it can be limited keeps the all-or-nothing rule."""
    asked = asked_scopes(slug)
    named = tuple(scope for scope in _manifest_list(slug, "required") or () if scope in asked)
    return named or asked


def part_of_card(slug: str, asked: object) -> tuple[str, ...]:
    """The scopes a flow for part of the card asks Google for, in the manifest's order. The owner may choose less than the card (a level before Google's screen, or the card's
    granted scopes and send), never more, and never less than the floor (`required_scopes`): a grant below it is one the vault would call for a reconnect at once. `ValueError`
    with the sentence for the owner for a list that is not a list of whole scopes of the card, or one that leaves the floor out."""
    card = asked_scopes(slug)
    if not isinstance(asked, list) or not asked or not all(isinstance(scope, str) for scope in asked) or len(set(asked)) != len(asked):
        raise ValueError("scopes is a list of the card's scopes, each named once.")
    if beyond := [scope for scope in asked if scope not in card]:
        raise ValueError(f"{slug} asks for no {', '.join(beyond)}: a sign-in may ask for less than the card and never more.")
    if lacking := [scope for scope in required_scopes(slug) if scope not in asked]:
        raise ValueError(f"A sign-in for {slug} has to ask for {', '.join(lacking)} at least: a grant without it is not kept.")
    return tuple(scope for scope in card if scope in asked)


def missing_scopes(granted: object, asked: tuple[str, ...]) -> list[str]:
    """The scopes in `asked` that a stored grant does not hold, in the manifest's order."""
    held = {str(scope) for scope in granted} if isinstance(granted, (list, tuple)) else set()
    return [scope for scope in asked if scope not in held]


def extra_scopes(granted: object, expected: tuple[str, ...]) -> list[str]:
    """The scopes in a stored grant that are not in `expected`, in the grant's order."""
    held = granted if isinstance(granted, (list, tuple)) else ()
    return [str(scope) for scope in held if str(scope) not in expected]


def reconnect_why(slug: str, granted: object, card: tuple[str, ...]) -> tuple[str, list[str]]:
    """Why a stored grant must be made again, as `(the sentence, the floor scopes it lacks)`, or `("", [])` when it may be kept: it holds the floor
    (`required_scopes`, of `card`) and nothing beyond `card`. A grant short of `card` but at the floor is **limited**, not a reconnect: the owner
    unticked scopes on Google's screen and what remains is theirs to use. Wider than `card` is never kept: a room is handed what its card showed."""
    floor = tuple(scope for scope in required_scopes(slug) if scope in card) or card
    if lacking := missing_scopes(granted, floor):
        return reconnect_sentence(slug, lacking), lacking
    if wider := extra_scopes(granted, card):
        return widened_sentence(slug, wider), []
    return "", []


def limited_sentence(not_granted: list[str]) -> str:
    """What a grant at the floor lacks of its card, as the owner reads it."""
    named = ", ".join(f"`{scope.rsplit('/', 1)[-1]}`" for scope in not_granted)
    return f"Limited: Google did not grant {named}. The tools that need {'it' if len(not_granted) == 1 else 'them'} are off."


def widened_sentence(slug: str, extra: list[str]) -> str:
    """What a grant holds beyond its card, as the owner reads it: the room is refused until the grant is made again."""
    named = ", ".join(f"`{scope.rsplit('/', 1)[-1]}`" for scope in extra)
    return f"Reconnect {slug}: the stored grant also holds {named}, which this connector's card never showed."


def reconnect_sentence(slug: str, missing: list[str]) -> str:
    """What a stored grant lacks, as the owner reads it: the one sentence both `status` and a room's refusal begin with."""
    named = ", ".join(f"`{scope.rsplit('/', 1)[-1]}`" for scope in missing)
    return f"Reconnect {slug}: the stored grant lacks {named}, which the consent now asks for."


def status(slug: str) -> dict:
    """What core is allowed to know: whether it is connected, and since when. No token, prefix or length.

    Opens the sealed bundle through `read_token` once per change (`_opened_once`), not per poll.

    A grant below the manifest's `required` floor, or wider than the card, carries `reconnect: true`,
    `missing_scopes` and `says`; one that holds the floor but lacks some card scopes (the owner can
    untick scopes, and a refresh token cannot be widened in place) carries `limited: true`,
    `not_granted` and `says`. Compared against the manifest as it is now, after the cache.
    """
    def ask() -> dict:
        bundle = read_token(slug)
        if not bundle:
            return {"connected": False}
        return {
            "connected": True,
            "connected_ms": bundle.get("connected_ms"),
            "scopes": bundle.get("scopes", []),
            "account": bundle.get("account"),
            # What the sign-in asked for, when it was recorded (`server.py`'s callback): scope names, for the comparison with `scopes`.
            **({"asked": [str(scope) for scope in bundle["asked"]]} if isinstance(bundle.get("asked"), list) else {}),
        }

    answer = _opened_once(slug, ask, nothing={"connected": False})
    if not answer.get("connected"):
        return answer
    card = asked_scopes(slug)
    why, lacking = reconnect_why(slug, answer.get("scopes"), card)
    if why:
        return {**answer, "reconnect": True, "missing_scopes": lacking,
                "says": why + (" It keeps working for what it already holds." if lacking else "")}
    if missing := missing_scopes(answer.get("scopes"), card):
        return {**answer, "limited": True, "not_granted": missing, "says": limited_sentence(missing)}
    return answer


# ------------------------------------------------------------------------- the wire ----

#: Where a vendor's OAuth client lives when the owner pasted it into the browser. Per vendor: one
#: Google Cloud project serves every Google consent (as `clients.env_names` also reads per vendor).
#: Held in hostd's encrypted store beside the refresh token, never travelling back to core, so no
#: secret sits in a working-tree file and setup needs no editor. A dot, not a slash: the store
#: refuses a separator rather than sanitising it.
_CLIENT_PATH = "oauth-client.{vendor}"
_client_path = lambda vendor: _CLIENT_PATH.format(vendor="-".join(vendor.lower().split()))  # noqa: E731 a vault path has no space


def put_client(vendor: str, *, client_id: str, client_secret: str) -> None:
    """Hold this vendor's OAuth client. Both halves or neither: a half pair would mix two projects' credentials."""
    client_id, client_secret = client_id.strip(), client_secret.strip()
    if not (client_id and client_secret):
        raise ValueError("both the client id and the client secret are required")
    secrets_mod.provider().put(
        CONNECTOR_MOUNT, _client_path(vendor),
        {"client_id": client_id, "client_secret": client_secret})


def stored_client(vendor: str) -> tuple[str, str] | None:
    """This vendor's stored OAuth client, or None when ABSENT (falls through to the environment
    tier). A vault that fails raises `VaultUnavailable`, and the custody log refusing a row
    (`VaultAuditUnavailable`) is re-raised, neither read as "nothing is stored" (534.4)."""
    try:
        held = secrets_mod.provider().get(CONNECTOR_MOUNT,
                                          _client_path(vendor))
    except vault.VaultAuditUnavailable: raise
    except Exception as exc:                                            # noqa: BLE001
        raise secrets_mod.failed("read", f"the {vendor} OAuth client", exc) from None
    if not held:
        return None
    client_id = str(held.get("client_id") or "").strip()
    client_secret = str(held.get("client_secret") or "").strip()
    return (client_id, client_secret) if client_id and client_secret else None


def client_held(vendor: str) -> bool:
    """Is a complete OAuth client stored for this vendor? A yes or no, for the status route.

    Opens the pair once per change (`_opened_once`); `stored_client` leaves a row on every read.
    """
    return bool(_opened_once(_client_path(vendor),
                             lambda: stored_client(vendor) is not None, nothing=False))


def forget_client(vendor: str) -> bool:
    """Drop this vendor's stored client; False when none was held. A vault that fails raises
    `VaultUnavailable` (not False), and the custody log refusing a row is re-raised (534.4)."""
    path = vault._safe_segment(_client_path(vendor), what="path")  # noqa: SLF001
    try:
        return bool(secrets_mod.provider().delete(CONNECTOR_MOUNT, path))
    except vault.VaultAuditUnavailable: raise
    except Exception as exc:                                            # noqa: BLE001
        raise secrets_mod.failed("forget", f"the {vendor} OAuth client", exc) from None


def authorize_url(*, client_id: str, redirect_uri: str, scopes: tuple[str, ...],
                  state: str, code_challenge: str) -> str:
    """Where the browser goes.

    `access_type=offline` with `prompt=consent`: Google issues a refresh token on the first consent
    only. No `include_granted_scopes`: it would fold in every scope the user ever gave this client,
    beyond the card. `code_challenge` has no default, so forgetting PKCE is a `TypeError`.
    """
    if not code_challenge:
        raise CredentialError(
            "refusing to start a consent flow with no code challenge: this is a public "
            "client whose secret ships with the build, so PKCE is what proves the code is "
            "being redeemed by whoever asked for it."
        )
    query = urllib.parse.urlencode({
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(scopes),
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
        "code_challenge": code_challenge,
        # S256 ALWAYS. `plain` is legal in the RFC and sends the verifier itself through the
        # browser, which is the thing being avoided.
        "code_challenge_method": "S256",
    })
    return f"{google_url(AUTH_ENDPOINT)}?{query}"


def _post_form(url: str, fields: dict[str, str], *, opener=None) -> dict:
    body = urllib.parse.urlencode(fields).encode()
    request = urllib.request.Request(
        google_url(url), data=body, headers={"Content-Type": "application/x-www-form-urlencoded"})
    send = opener or urllib.request.urlopen
    try:
        with send(request, timeout=30) as response:
            return json.loads(response.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        # A token-endpoint error body names the problem and never echoes the secret: safe to surface.
        detail = exc.read().decode(errors="replace")[:300]
        raise CredentialError(f"{url} answered {exc.code}: {detail}") from None
    except urllib.error.URLError as exc:
        raise CredentialError(f"could not reach {url}: {exc.reason}") from None


def exchange_code(*, code: str, client_id: str, client_secret: str, redirect_uri: str,
                  code_verifier: str, opener=None) -> dict:
    """Trade the one-time code for a refresh token; the result goes straight to the store. `code_verifier` is required, like
    the challenge."""
    if not code_verifier:
        raise CredentialError(
            "refusing to redeem a code with no verifier: the authorize URL committed to a "
            "challenge, so an exchange without its verifier is either a bug here or a code "
            "that was not obtained by this process."
        )
    got = _post_form(TOKEN_ENDPOINT, {
        "code": code, "client_id": client_id, "client_secret": client_secret,
        "redirect_uri": redirect_uri, "grant_type": "authorization_code",
        "code_verifier": code_verifier,
    }, opener=opener)
    if not got.get("refresh_token"):
        raise CredentialError(
            "Google returned no refresh token. That happens when the account has already "
            "granted this app and the request did not ask for consent again — disconnect "
            "and reconnect, or revoke this app at myaccount.google.com/permissions."
        )
    return got


def access_token(slug: str, *, client_id: str, client_secret: str, opener=None) -> str:
    """A short-lived access token: the cached one while it is valid, else a fresh one (`mint_access_token`)."""
    bundle = read_token(slug)
    if not bundle:
        raise CredentialError(f"{slug} is not connected")
    if bundle.get("access_token") and time.time() < float(bundle.get("expires_at", 0)):
        return str(bundle["access_token"])
    return str(mint_access_token(slug, bundle, client_id=client_id, client_secret=client_secret,
                                 opener=opener)["access_token"])


def mint_access_token(slug: str, bundle: dict, *, client_id: str, client_secret: str, opener=None) -> dict:
    """Spends `bundle`'s refresh token for a new access token, whatever the cache holds, and answers the bundle as
    stored. A room's token is minted here at its start and lives one hour from it (`roomsecrets.py`).

    The refreshed token is written back on receipt, before use: Google rotates refresh tokens for
    some clients, and this keeps the crash window to one file write.
    """
    # The moment the refresh token is spent: one audit line, beside the open's `get` row.
    vault.audit("use", CONNECTOR_MOUNT, slug, outcome="refreshing the access token")

    got = _post_form(TOKEN_ENDPOINT, {
        "refresh_token": str(bundle["refresh_token"]),
        "client_id": client_id, "client_secret": client_secret,
        "grant_type": "refresh_token",
    }, opener=opener)
    if not got.get("access_token"):
        raise CredentialError(f"{TOKEN_ENDPOINT} answered no access token")
    refreshed = {
        **bundle,
        "access_token": got["access_token"],
        "expires_at": time.time() + float(got.get("expires_in", 3600)) - 60,
    }
    if got.get("refresh_token"):
        refreshed["refresh_token"] = got["refresh_token"]
    if not bundle.get("account"):
        # Backfill the account for a bundle stored before the field existed: the first refresh is the
        # only write it will get. Non-fatal.
        fetched = probe_account(slug, token=str(refreshed["access_token"]))
        if fetched:
            refreshed["account"] = fetched
    store_token(slug, refreshed)
    return refreshed


class SharedGrant(RuntimeError):
    """This disconnect would take other connectors with it, and nobody has said so yet.

    Google revokes the whole grant, and every Google consent signs in through one client (ADR-007),
    so disconnecting one kills its siblings. Carries them so the surface can name them.
    """

    def __init__(self, slug: str, siblings: tuple[tuple[str, str], ...]) -> None:
        self.slug = slug
        self.siblings = siblings
        names = ", ".join(name for _slug, name in siblings)
        super().__init__(
            f"disconnecting {slug} also disconnects {names}: they sign in through one "
            f"OAuth client, and revoking withdraws the whole consent. Reconnecting "
            f"{names} means the Google consent screen again.")


def _taken_down_with(slug: str) -> tuple[tuple[str, str], ...]:
    """The other consents a revoke of this one would take down: those on the same OAuth client that hold a credential, so a card
    never warns of a consent nobody signed in to."""
    return tuple(held for held in clients_mod.siblings_of(slug) if status(held[0]).get("connected"))


def revoke(slug: str, *, acknowledge: bool = False, opener=None) -> bool:
    """Tell Google to forget us, then forget the credential.

    In that order: forgetting first would leave a live grant nothing here can name. Refuses first
    when the grant is shared (`SharedGrant`), before any upstream call, so no half-state.
    """
    siblings = _taken_down_with(slug)
    if siblings and not acknowledge:
        raise SharedGrant(slug, siblings)

    bundle = read_token(slug)
    revoked = False
    if bundle and bundle.get("refresh_token"):
        try:
            _post_form(REVOKE_ENDPOINT, {"token": str(bundle["refresh_token"])}, opener=opener)
            revoked = True
        except CredentialError:
            # A revocation that fails must not block the local delete: a credential we
            # cannot revoke is one we especially want to stop holding.
            revoked = False
    forget_token(slug)
    return revoked


#: One withdrawal at a time: two consents on one client, withdrawn together, must not each see the other still held.
_WITHDRAWING = threading.Lock()


def holding(slug: str) -> tuple[str, ...]:
    """The other consents on this one's OAuth client that hold a credential for the same Google account, and so keep the grant when this
    one goes. Google holds a grant per account and client, so a consent signed in as someone else keeps nothing of this one's. A
    consent whose account is not known, or whose neighbour's is not, is taken as the same: wrongly revoking would cost another
    connection its sign-in, and wrongly keeping leaves a grant the owner can still remove at Google."""
    mine = str(status(slug).get("account") or "").casefold()
    kept = []
    for other, _name in clients_mod.siblings_of(slug):
        got = status(other)
        theirs = str(got.get("account") or "").casefold()
        if got.get("connected") and (not mine or not theirs or mine == theirs):
            kept.append(other)
    return tuple(kept)


def withdrawal(slug: str) -> dict:
    """What `withdraw` would do now, and changes nothing: whether this consent holds a credential, whether the grant would be revoked at the
    vendor, and the consents that would keep it."""
    kept = holding(slug)
    connected = bool(status(slug).get("connected"))
    return {"connected": connected, "would_revoke_upstream": connected and not kept, "kept_for": list(kept)}


def withdraw(slug: str, *, opener=None) -> tuple[bool, tuple[str, ...]]:
    """Drop this consent's credential, and tell Google to forget the grant only if this was the last consent on the client.

    While another consent still holds a credential for the same account (`holding`), this forgets
    locally and revokes nothing; the last withdrawal revokes. Never gated: withdrawing reach takes
    nothing else down. Answers `(revoked with the vendor, the slugs that kept the grant)`."""
    with _WITHDRAWING:
        kept = holding(slug)
        if kept:
            forget_token(slug)
            return False, kept
        return revoke(slug, acknowledge=True, opener=opener), ()


#: Which host each consent's reads go to. A closed map, never derived from the path: a consent that
#: could choose its host could be pointed at an attacker's. A slug with no entry cannot be read.
#: The Google Workspace plugin reads nothing through hostd; this host is for the account probe.
API_HOSTS: dict[str, str] = {
    "google": "https://gmail.googleapis.com",
}


def _retry_after_suffix(exc: urllib.error.HTTPError) -> str:
    """`" (retry-after: 5s)"`, or `""`: text, since errors toward core are messages. Only plain seconds are
    trusted; an HTTP-date is dropped rather than misread."""
    headers = getattr(exc, "headers", None)
    raw = headers.get("Retry-After") if headers else None
    if raw is None:
        return ""
    try:
        seconds = float(str(raw).strip())
    except ValueError:
        return ""
    return f" (retry-after: {seconds:g}s)"


def api_get(slug: str, path: str, *, token: str) -> dict:
    """One signed read, for the account probe below. GET only: read-only a second time, beside the scope."""
    host = API_HOSTS.get(slug)
    if not host:
        raise CredentialError(
            f"{slug} has no API host on this side, so nothing will be signed for it. An "
            f"account's host is named in hostd and never derived from the path it asks "
            f"for.")
    request = urllib.request.Request(
        google_url(f"{host}{path}"), method="GET",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.loads(response.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:300]
        # The hint goes ahead of the body: `core/clients/hostd.py::_refusal` keeps 400 characters.
        raise CredentialError(
            f"{slug} API {exc.code}{_retry_after_suffix(exc)}: {detail}") from None
    except urllib.error.URLError as exc:
        raise CredentialError(f"could not reach the {slug} API: {exc.reason}") from None


#: Which field of which already-allowed read names a credential's account. A closed per-slug table;
#: `users.getProfile` is inside `gmail.readonly`, so it widens no scope.
ACCOUNT_PROBE: dict[str, tuple[str, str]] = {
    # The plugin names its credentials file and its account setting by this address.
    "google": ("/gmail/v1/users/me/profile", "emailAddress"),
}


def probe_account(slug: str, *, token: str) -> str | None:
    """Which account this credential belongs to, best-effort. None on anything but success.

    Never fatal: it runs inside an exchange and a refresh that already produced a working credential.
    """
    probe = ACCOUNT_PROBE.get(slug)
    if not probe or not token:
        return None
    path, field = probe
    try:
        got = api_get(slug, path, token=token)
    except Exception:                                                   # noqa: BLE001
        return None
    value = got.get(field)
    return str(value) if value else None

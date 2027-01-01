"""Signing in: the account routes, the session cookie, and the lockout in front of them. The
verifier lives in `hostd/routes/account.py`; this process knows only what `core/security/account.py`
lets it. The cookie is no lesser credential than the bearer: what the sign-in buys is custody
(`attach_session`).
"""

from __future__ import annotations

import base64
import contextlib
import json
import os
import threading
import time
import logging
import urllib.parse

from fastapi import Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse

from core.api.v1._base import _writable, api_token, guarded, proved_session, public
from core.views import reads
from core.security import account as account_mod
from core.security import approval_card, bind as bind_mod, firstrun, presenceacts
from core.security import presence as presence_mod
from core.settings import store as settings_mod
from core.security import signedout
from core.views.surfaces import ui as ui_mod
from core.api.door import PRESENCE_FIELD, _TrustedHostGate
from core.api.v1._base import api_token as _token_now
from core.clients import cell as cell_client
from core.clients import hostd as hostd_client
from core.api.v1.room_locate import (ROOM_HOSTS_ENV, forget_the_rooms_addresses,
                                     room_addresses, room_has_no_route)
from core.api.v1._base import same_origin, supplied_token, token_hint, tokens_match
from core.runtime import in_container
from core.api import APP_CACHE_HEADERS, saved_chrome


_log = logging.getLogger(__name__)

__all__ = ["attach_session", "ROOM_FACING_HOSTS_ENV", "ROOM_HOSTS_ENV",
           "LOCKOUT_AFTER", "LOCKOUT_S", "room_facing_hosts", "room_addresses",
           "forget_every_lockout", "forget_the_rooms_addresses", "require_presence", "presented_password",
           "presence_always", "PRESENCE_ASKS", "PRESENCE_FIELD", "PRESENCE_HEADER", "PRESENCE_WRONG", "PRESENCE_WRONG_NO_CARD", "PRESENCE_NO_PASSWORD"]

#: The Host names the ROOM reaches this door by, comma separated. Compose sets it to the service
#: name, and `tests/deploy/test_compose.py` holds it against the URL the cell is handed. UNSET MEANS
#: REFUSE NOTHING, on purpose: on a host there is no room on another network, and a default naming a
#: container would be this file guessing at somebody's topology.
ROOM_FACING_HOSTS_ENV = "OPENASSIST_ROOM_FACING_HOSTS"

#: `LOCKOUT_AFTER` wrong passwords from one address inside `LOCKOUT_S`, then that address waits out
#: the rest. The wait is measured from the OLDEST failure still in the window: measuring from the
#: newest would let somebody extend the owner's own lockout by going on guessing.
#:
#: IN MEMORY, which is sound because `core/api.serve` builds one `uvicorn.Config` with no `workers`
#: and runs it in-process. The lock is for the next caller, not today's (`login` is `async def` and
#: the counter operations contain no `await`): a plain `def` handler runs on a thread pool.
LOCKOUT_AFTER = 5
LOCKOUT_S = 30.0

_FAILURES: dict[str, list[float]] = {}
_FAILURES_LOCK = threading.Lock()


def room_facing_hosts() -> frozenset[str]:
    """The names in `ROOM_FACING_HOSTS_ENV`, normalised the way the Host gate normalises."""

    names = set()
    for entry in os.environ.get(ROOM_FACING_HOSTS_ENV, "").split(","):
        entry = entry.strip()
        if entry:
            names.add(_TrustedHostGate.name_of(entry).lower())
    return frozenset(names)


def refuse_while_the_room_cannot_be_located(request: Request, *, way_forward: str) -> None:
    """Fail closed when a deployment HAS a room whose address this door cannot resolve:
    `room_addresses()` is empty then, which would switch off `refuse_the_room`'s address check."""
    # `way_forward` is the caller's: a guard that cannot say what to do next gets switched off.

    # A VALID BEARER IS LET THROUGH FIRST, because `openassist account create` and its siblings
    # present one and are not the room, which holds no API bearer (`deploy/mint-secrets.sh`
    # deliberately gives the cell none; its one secret is the shared cell token, which opens nothing
    # here).
    offered = supplied_token(request)
    if offered and tokens_match(offered, _token_now()):
        return
    # WHETHER THERE IS A ROOM AT ALL is asked of the variable that means it:
    # `cell_client.configured()` is how the dispatch point decides where a turn runs, so a host
    # install with no room pays nothing here. Skipped too when the deployment states the room has no
    # route here (hops on, ROOM_ROUTE=none, held against compose's networks by a wall): nothing is
    # looked up, and the room arrives on the socket, named and refused by `refuse_the_room`.
    # Otherwise it must be locatable.
    if cell_client.configured() and not room_has_no_route() and not room_addresses():
        raise HTTPException(status_code=503, detail={
            "error": "unavailable",
            "detail": (
                f"this deployment has a room and this door cannot resolve where it is, so it "
                f"cannot refuse it, and this route is one the room must never reach. Check "
                f"{ROOM_HOSTS_ENV} (the compose file sets it to `agent`) and that the room is "
                f"up. {way_forward}"),
        })


def refuse_the_room(request: Request) -> None:
    """Signing in is not something the room does. Two checks, one binds: the NAME is a narrowing
    (anyone opening the socket writes Host), the SOURCE ADDRESS is the boundary."""

    refuse_while_the_room_cannot_be_located(
        request,
        way_forward="This clears itself when it resolves. Or present this door's bearer, "
                    "which `openassist account create` takes and the room does not hold.")

    # THE ADDRESS IS THE BOUNDARY: the journey once posted a login from inside the cell with `Host:
    # localhost` and the owner's password and got a full-privilege cookie back. The room is the
    # untrusted half and must not be an online password-guessing oracle, so the source address is
    # compared against what the room's own names resolve to. IN HOP MODE THE SOCKET NAME AND THE
    # NETWORK LAYOUT ARE THE BOUNDARY: the agent arrives on its socket, where the hop gate names the
    # service and the names check refuses it, and the console shares no network with the agent
    # (`tests/deploy/test_network_reach.py`), so no address of the agent's can arrive; with
    # `OPENASSIST_ROOM_ROUTE=none` no name is looked up.
    where = (request.client.host if request.client else "") or ""
    # A unix-socket caller has no address: the hop gate names it by service, so the names in
    # ROOM_HOSTS_ENV count too.
    names = [e.strip() for e in os.environ.get(ROOM_HOSTS_ENV, "").split(",")]
    if where and (where in room_addresses() or where in names):
        raise HTTPException(status_code=403, detail={
            "error": "forbidden",
            "detail": (f"this request came from {where}, which is the room. Signing in "
                       f"happens in a browser on this machine, not in the half that runs "
                       f"the work."),
        })

    # THE NAME IS A NARROWING: `localhost` inside the cell is the cell, so the one name the room can
    # resolve this door by is the compose service name, and refusing it takes these routes off the
    # room's map. It stops an accidental call and nothing else. Compared through the Host gate's own
    # parser, so `console:8080` (what the room really sends) is the name `console`.
    refused = room_facing_hosts()
    if not refused:
        return
    name = _TrustedHostGate.name_of(request.headers.get("host", "")).lower()
    if name in refused:
        raise HTTPException(status_code=403, detail={
            "error": "forbidden",
            "detail": (f"this route does not answer to Host {name!r}, which is the name "
                       f"the room reaches this door by. Sign in from a browser on this "
                       f"machine."),
        })


# WHAT THE COOKIE IS WORTH: it is no lesser credential than the bearer (`require_token` takes
# either), so what the sign-in buys is CUSTODY: the bearer is no longer written into the page, so a
# cross-site read of `/app` or a scraping extension no longer walks away with the secret every
# process shares. A stolen cookie is still the owner until it expires, the password changes, or its session signs out.
def attach_session(response: Response, request: Request, *, minted: str | None = None) -> Response:
    """Attach the session cookie in ONE place, so no two routes drift about its flags. `max_age` is
    the browser's copy of a deadline the SERVER enforces. `minted`: a value the caller minted itself, to know its sid."""
    # `Secure` only over TLS: hard-coded, the browser would drop the cookie over plain http on the
    # tailnet address, which remote UI uses (no localhost exception covers it), and the sign-in
    # would loop with nothing in any log.
    response.set_cookie(ui_mod.session_cookie_name(request.url.port),
                        minted or ui_mod.mint_session(account_mod.session_key(api_token())),
                        max_age=ui_mod.SESSION_MAX_AGE_S, httponly=True,
                        samesite="strict", path="/",
                        secure=request.url.scheme == "https")
    return response


def clear_session(response: Response, request: Request) -> Response:
    """Clear the session cookie. ONE place with `attach_session`, so the flags that set it clear it:
    a logout with another path or samesite leaves the real cookie standing and the person signed
    in."""
    response.delete_cookie(ui_mod.session_cookie_name(request.url.port),
                           path="/", samesite="strict",
                           secure=request.url.scheme == "https")
    return response


def _locked_for(where: str) -> float:
    """Seconds this address must wait, or 0. Prunes as it reads."""
    now = time.monotonic()
    with _FAILURES_LOCK:
        recent = [t for t in _FAILURES.get(where, ()) if now - t < LOCKOUT_S]
        if recent:
            _FAILURES[where] = recent
        else:
            _FAILURES.pop(where, None)
        if len(recent) < LOCKOUT_AFTER:
            return 0.0
        return max(0.0, LOCKOUT_S - (now - min(recent)))


def _a_failure_at(where: str) -> int:
    """Count one wrong password from `where`; returns how many it has in the lockout window now."""
    now = time.monotonic()
    with _FAILURES_LOCK:
        held = _FAILURES.setdefault(where, [])
        held.append(now)
        return sum(1 for t in held if now - t < LOCKOUT_S)


def _cleared(where: str) -> None:
    with _FAILURES_LOCK:
        _FAILURES.pop(where, None)


def forget_every_lockout() -> None:
    """Drop the whole counter. For a test that has just driven one on purpose."""
    with _FAILURES_LOCK:
        _FAILURES.clear()


def private_link(request: Request) -> bool:
    """Can a copied cookie NOT be read off the wire this request came over (`presence.resolve_reauth`)? Over HTTPS: the request's own scheme, or
    `X-Forwarded-Proto: https` from a peer in `OPENASSIST_TRUSTED_PROXIES` (whose word alone counts: a proxy may face the LAN). Or to a console
    only this machine reaches: in a container every client is the bridge gateway, so it is the host's published bind
    (`OPENASSIST_PUBLISHED_BIND`, beside the compose file's literal port); on the host, the bind `serve` recorded. Either must be loopback, and so
    must the Host the browser named, and no request may ever have reached this process off the box (`bind.reached_off_box`): the Host is the
    requester's own word, so a replayed cookie naming loopback asks once anything else was seen. Unknown is not private."""
    if request.url.scheme == "https":
        return True
    peer = request.client.host if request.client else ""
    if peer in {p.strip() for p in os.environ.get("OPENASSIST_TRUSTED_PROXIES", "").split(",") if p.strip()}:
        return request.headers.get("x-forwarded-proto", "").strip().lower() == "https"
    bind = os.environ.get("OPENASSIST_PUBLISHED_BIND") if in_container() else getattr(request.app.state, "bind", None)
    if bind_mod.reached_off_box(request.app.state, request.url.hostname or "", peer):
        return False
    return bind in bind_mod.LOOPBACK_HOSTS


def _who(request: Request) -> str:
    """The source address this process sees. Through Docker everything outside the stack
    arrives from one bridge address, so a browser and a `curl` on the same Mac share a
    bucket — it is the owner's own browser this slows down, and it is not a per-person
    rate limit."""
    return (request.client.host if request.client else "") or "unknown"


_FIELDS_CAP = 8192  #: enforced as the body streams in, not after it is fully buffered


async def _fields(request: Request) -> dict:
    """The submitted fields, as JSON or the sign-in page's form. BY HAND: `Form(...)` would demand
    `python-multipart`, and a declared `Body(...)` validates BEFORE the handler, so a form post gets
    a 422."""
    # Read off the stream, not `request.body()`, which has no ceiling of its own.
    raw, total = b"", 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > _FIELDS_CAP:
            raise HTTPException(status_code=413, detail="request body too large")
        raw += chunk
    if "form-urlencoded" in request.headers.get("content-type", "").lower():
        parsed = urllib.parse.parse_qs(raw.decode("utf-8", "replace"))
        return {key: values[0] for key, values in parsed.items() if values}
    try:
        loaded = json.loads(raw or b"{}")
    except ValueError:
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _wants_a_page(request: Request) -> bool:
    """Did a browser navigate here, or did a script call? The content type it SENT: a form post must
    answer with a navigation, because JSON in the address bar is a dead end."""
    return "form-urlencoded" in request.headers.get("content-type", "").lower()


def setup_is_reachable(request: Request) -> None:
    """Who may make the FIRST account: whoever reaches this door, until there is one. The window
    closes for good: the route answers 409 once an account exists, so it opens once per instance,
    not per restart: the verifier is a vault entry and outlives the process."""
    # The owner chose this over a one-time code in the log, knowing the cost: until an account
    # exists, whoever can reach this door can become its owner.

    # `refuse_the_room` is the ONLY thing refusing the room, on the SOURCE ADDRESS, so the half of
    # this product that runs model-authored code cannot name itself the owner. A cross-site post is
    # refused too, and the flow pays nothing for it: a form on any page the owner's browser opens
    # can post here with that page's `Origin`, and one that is not this door's is refused; an absent
    # `Origin` is refused unless the browser said `Sec-Fetch-Site: same-origin` instead
    # (`same_origin` argues that pair). The bearer is checked FIRST, because `openassist account
    # create` sends neither.
    offered = supplied_token(request)
    if offered:
        # A BEARER THAT DOES NOT MATCH IS ITS OWN ANSWER. Falling through to the origin
        # check would refuse a stale or mistyped credential with a sentence about where the
        # request came from — a guard naming a measurement it did not make, and one that
        # sends somebody looking at their proxy for a problem in their environment file.
        if tokens_match(offered, _token_now()):
            return
        raise HTTPException(status_code=401, detail={
            "error": "unauthorized",
            "detail": ("that bearer does not match this door's. It is in "
                       f"{token_hint()}. Leave it off entirely to make the first account "
                       "from this door's own page instead."),
        })

    # NOTHING PRESENTED: the browser path, and the one that needs bounding — by
    # `refuse_the_room` -> `refuse_while_the_room_cannot_be_located`, shared by every route
    # under this rule, declared ahead of this dependency.
    if not same_origin(request):
        raise HTTPException(status_code=403, detail={
            "error": "forbidden",
            "detail": (
                f"making the first account has to be asked for by this door's own page. "
                f"This one carried {request.headers.get('origin') or 'no Origin header'}, "
                f"which is not {request.headers.get('host') or 'this door'}. A script "
                f"should send the bearer instead."),
        })


@public.get("/setup")
def setup_needed(request: Request) -> dict:
    """Is there an account yet? `known` IS THE HONEST HALF: when credentials cannot be asked,
    `needed: false, known: false`, not a guess of "yes" into a setup form that cannot write."""
    try:
        return {"needed": not account_mod.exists(), "known": True, "detail": ""}
    except account_mod.AccountUnavailable as exc:
        return {"needed": False, "known": False, "detail": str(exc)}


@public.post("/setup", dependencies=[Depends(refuse_the_room),
                                     Depends(setup_is_reachable)])
async def setup(request: Request) -> Response:
    """Create the FIRST account, from the page or the command line; refuses to overwrite one, signs
    a browser straight in. PUBLIC, WITH TWO ROUTE-LEVEL GUARDS; the 409 makes "public" mean
    "once"."""

    by_the_bearer = tokens_match(supplied_token(request), _token_now())
    where = _who(request)
    # A BUCKET OF ITS OWN: a refused create must never make it harder to sign in. They are different
    # secrets and different threats, and counting both in one bucket spent a sign-in attempt on a
    # refused `openassist account create`.
    metered = f"setup:{where}"
    waiting = _locked_for(metered)
    if waiting and not by_the_bearer:
        return _refused(request, 429,
                        f"too many refused attempts from {where}. Try again in "
                        f"{int(waiting) + 1} seconds.",
                        headers={"Retry-After": str(int(waiting) + 1)})

    fields = await _fields(request)
    password = str(fields.get("password") or "")
    # THE SECOND FIELD IS THE PAGE'S, and it is checked only when the page sent it: a typo
    # in the one password nobody has typed before locks the owner out of their own instance
    # with no way to discover which character it was. A script posting JSON has no such
    # problem and is not made to invent a field.
    if "confirm" in fields and str(fields.get("confirm") or "") != password:
        _a_failure_at(metered)
        return _refused(request, 400, "those two passwords are not the same.")
    try:
        # `if_absent` ON THE WRITE ITSELF, never a separate `exists()` read first: a read-then-write
        # race there would let two callers both see "no account" and the later write win silently.
        # The lock across the check and the write lives in `hostd/routes/account.put`, which this
        # route asks for rather than decides. ALWAYS `if_absent`, INCLUDING FOR THE BEARER: this
        # route is the CREATE, and replacing a forgotten password is `POST /api/v1/password`'s job,
        # which asks credentials without this flag — tying the flag to the credential instead let
        # `openassist account create` silently replace the owner's account.
        answer = account_mod.put(str(fields.get("username") or ""), password,
                                 if_absent=True)
    except account_mod.AccountExists:
        # NOT COUNTED. "There is already an account" is the normal answer to `openassist
        # account create` on a running instance, and credentials refuses it now without
        # hashing anything, so it costs nothing worth rationing. Counting it would let two
        # ordinary command-line mistakes ration the form.
        return _refused(request, 409,
                        "an account already exists. Change its password with "
                        "`openassist account password`, which does not need the old one.")
    except account_mod.AccountRefused as exc:
        _a_failure_at(metered)
        return _refused(request, 400, str(exc))
    except account_mod.AccountUnavailable as exc:
        return _refused(request, 503, str(exc))
    _cleared(metered)
    minted = ui_mod.mint_session(account_mod.session_key(api_token()))
    if answer.get("created") and not by_the_bearer:
        _grant_first_run(request, minted)
    if _wants_a_page(request):
        # 303 FOR THE SAME REASON THE SIGN-IN USES ONE: the browser must follow with GET, or
        # a 307 replays this POST — the password in its body — at `/app`.
        return attach_session(RedirectResponse("/app", status_code=303), request, minted=minted)
    # `created` IS READ OFF THE ANSWER and not hardcoded True, because credentials owns
    # that fact and this route should not re-derive one it was just told.
    return attach_session(JSONResponse(
        {"username": answer.get("username", ""),
         "created": bool(answer.get("created"))}), request, minted=minted)


def _grant_first_run(request: Request, minted: str) -> None:
    """The first-run grace, to the session this create mints and to no other (`core/security/firstrun.py`). A grace that cannot
    be written is no grace: the steps then ask for the password like any other page."""
    try:
        with contextlib.closing(_writable(request)) as conn:
            firstrun.grant(conn, minted.split(".", 1)[0], now_ms=int(time.time() * 1000))
    except Exception:                                                  # noqa: BLE001
        _log.warning("the first-run grace could not be recorded; the first-run steps will ask for the password")


def sign_in_is_same_origin(request: Request) -> None:
    """Refuse a sign-in another site caused, BEFORE the lockout counts it.

    The counter is keyed on one address, and behind Docker every outside caller shares it, so
    a foreign page's blind wrong passwords would keep the owner out of their own door. As on
    every cookie route, an absent `Origin` is refused unless `Sec-Fetch-Site: same-origin`
    stands in for it or the bearer is held (`same_origin` argues that pair); a foreign page
    can send neither the bearer nor a forged `Origin`.
    """

    offered = supplied_token(request)
    if offered and tokens_match(offered, _token_now()):
        return
    if not same_origin(request):
        raise HTTPException(status_code=403, detail={
            "error": "forbidden",
            "detail": (
                f"signing in has to be asked for by this door's own page. This request "
                f"carried {request.headers.get('origin') or 'no Origin header'}, which is "
                f"not {request.headers.get('host') or 'this door'}. A script should send "
                f"the bearer instead."),
        })


@public.post("/login", dependencies=[Depends(refuse_the_room),
                                     Depends(sign_in_is_same_origin)])
async def login(request: Request) -> Response:
    """Trade a username and a password for the session cookie. ONE SENTENCE FOR BOTH WRONG: naming
    which half was wrong turns the form into a way to ask whether a name is the owner's."""
    where = _who(request)
    fields = await _fields(request)
    # WHERE THE PERSON WAS GOING, from the form's hidden `next`: an app path or None (`ui_mod.safe_next`), so a posted value can send the browser nowhere else.
    going = ui_mod.safe_next(fields.get("next"))
    waiting = _locked_for(where)
    if waiting:
        return _refused(request, 429,
                        f"too many wrong passwords from {where}. Try again in "
                        f"{int(waiting) + 1} seconds.",
                        headers={"Retry-After": str(int(waiting) + 1)}, said="locked", going=going)
    try:
        opened = account_mod.verify(str(fields.get("username") or ""),
                                    str(fields.get("password") or ""))
    except account_mod.AccountUnavailable as exc:
        return _refused(request, 503, str(exc))
    if not opened:
        _a_failure_at(where)
        return _refused(request, 401, "that username and password do not open this account.", said="wrong", going=going)
    _cleared(where)
    if _wants_a_page(request):
        # 303 AND NOT 307: the browser must follow with GET. A 307 replays the POST — the
        # password in its body — at the page asked for, which is the page that just sent it here.
        return attach_session(RedirectResponse(going or "/app", status_code=303), request)
    return attach_session(JSONResponse({"ok": True}), request)


@guarded.post("/password", dependencies=[Depends(refuse_the_room)])
async def change_password(request: Request) -> Response:
    """Change the password; rotates the salt, so every other session ends, and the browser that did
    it gets a fresh cookie. Whether the CURRENT password is required follows which credential proved
    the request."""

    # The BEARER already decides approvals and reads every note, so a check in front of it protects
    # nothing and would leave somebody who has forgotten (`openassist account password`) no way back
    # in. A session COOKIE can be copied, and letting a copy change the password would turn a stolen
    # session into a permanent one, so that caller proves the current password and is metered like a
    # sign-in.
    by_the_bearer = tokens_match(supplied_token(request), _token_now())
    where = _who(request)
    waiting = _locked_for(where)
    if waiting and not by_the_bearer:
        # THE SAME WAIT THE SIGN-IN HAS, because this route checks the same secret: without it a
        # stolen cookie has an unmetered oracle against the current password. Not applied to the
        # bearer, which is not guessing.
        raise HTTPException(status_code=429, detail={
            "error": "rate_limited",
            "detail": (f"too many wrong passwords from {where}. Try again in "
                       f"{int(waiting) + 1} seconds."),
        })
    fields = await _fields(request)
    new = str(fields.get("new") or "")
    # THE SECOND FIELD IS THE PAGE'S, as on the first-run form: checked only when sent, so a script posting `{current, new}` is not made to invent it. A typo in a
    # new password replaces the one that worked with one nobody can type, and the only way back is a command on the machine. Checked BEFORE the current password,
    # so a typo is a sentence and not a wrong-password count against the lockout.
    if "confirm" in fields and str(fields.get("confirm") or "") != new:
        raise HTTPException(status_code=400, detail={
            "error": "unprocessable",
            "detail": "those two new passwords are not the same. Nothing was changed."})
    try:
        status = account_mod.status()
        username = str(status.get("username") or "")
        if not status.get("exists"):
            raise HTTPException(status_code=409, detail={
                "error": "conflict",
                "detail": "there is no account yet. `openassist account create` makes one.",
            })
        if not by_the_bearer and not account_mod.verify(
                username, str(fields.get("current") or "")):
            _a_failure_at(where)
            # 403 AND NOT 401: the cookie is good and the owner is signed in, so this is a refusal and
            # not an ended session. The client treats every 401 as the second and leaves for the sign-in
            # page (`_signedOut`, `frontend/src/kernel/lib/api.ts`), which would swallow this sentence.
            raise HTTPException(status_code=403, detail={
                "error": "forbidden",
                "detail": "That is not your current password.",
            })
        account_mod.put(username, new)
    except account_mod.AccountRefused as exc:
        raise HTTPException(status_code=400, detail={
            "error": "unprocessable", "detail": str(exc)}) from None
    except account_mod.AccountUnavailable as exc:
        raise HTTPException(status_code=503, detail={
            "error": "unavailable", "detail": str(exc)}) from None
    return attach_session(JSONResponse({"ok": True}), request)


#: What a high-stakes allow without the password is told, and what the card says above its field.
PRESENCE_ASKS = "Type your password to allow this, so a copied sign-in alone cannot do it."
#: Where the password rides. A JSON request carries it as the body's `PRESENCE_FIELD`, which the door takes off the body before any
#: route reads it (`core/api/door._PresenceField`); a request with no JSON body carries it in `PRESENCE_HEADER`, as the UTF-8 bytes
#: base64url-encoded, since a header takes Latin-1 only and an owner's password may hold any character. Never logged, never kept.
PRESENCE_HEADER = "x-openassist-presence"
#: A wrong one: nothing about the session, only that nothing was allowed.
PRESENCE_WRONG = "That password didn't match the one you sign in with. Nothing was allowed; the card is still waiting."
#: The same, on a route that is not a card's decide: there is no card to wait (a sheet must not say "the card is still waiting").
PRESENCE_WRONG_NO_CARD = "That password didn't match the one you sign in with. Nothing was changed."
#: An instance with no password to check (a future passkey-only account): closed, in a sentence.
PRESENCE_NO_PASSWORD = ("This console has no password to check, so a card like this cannot be allowed from a browser. "
                        "Allow it on the machine with `openassist approve`.")


def require_presence(request: Request, *, high_stakes: bool, password: object = None,
                     loosening: frozenset[str] = frozenset(), act: str | None = None, grace: bool = True) -> None:
    """THE ONE GATE (rt-31) every act that makes or widens a standing permission, or allows an action marked destructive or
    irreversible, passes, whatever path it arrives by: the decide route, every route `core/security/presence.ROUTES` gates, and a
    chat channel's decide later. The password comes in the decide body's `password`, a JSON body's `PRESENCE_FIELD` or `PRESENCE_HEADER`. Returns, or
    raises with nothing done.

    Only the operator's bearer is exempt: it already decides every approval and reads every note, and it is the way
    back for an owner who is locked out (`openassist approve`). Every other proof (a session cookie, or any credential a
    later path brings) must carry the account password ON THIS REQUEST; no proof is remembered (`core/security/presence.py`).

    403 AND NOT 401: the session is good, and the client reads every 401 as signed out (`frontend/src/kernel/lib/api.ts`),
    which would take the owner away from the card. A wrong password counts toward the sign-in lockout for the address, and
    a locked address is told to wait (429); a deny, a low-stakes allow and the bearer are never locked.

    THE ONE EXCEPTION is the first-run grace (`core/security/firstrun.py`): the session that made the first account, for what
    `presence.FIRST_RUN` names (`loosening`: a settings write's loosening keys), until the steps end or 30 minutes pass.

    `act` is what the refusal names: the act and its object in the server's words, from this request (`core/security/presenceacts.py`);
    without one, the route's `presence.ROUTES` row."""
    if not high_stakes or tokens_match(supplied_token(request), _token_now()):
        return
    # WHICH FIELD THE PASSWORD CAME IN, for the log line a wrong one leaves: the card's own field (the decide body's `password`) or the shell's sheet.
    via = "card field" if password is not None else "sheet"
    if password is None:
        password = getattr(request.state, PRESENCE_FIELD, None) or _from_header(request.headers.get(PRESENCE_HEADER))
    # `grace=False` is an act whose password the vault checks for itself, so nothing stands in for it.
    if grace and (not isinstance(password, str) or not password) and _first_run_grace(request, loosening):
        return
    if not isinstance(password, str) or not password:
        raise HTTPException(status_code=403, detail={"error": "presence_required", "detail": act or _action_of(request)})
    where = _who(request)
    waiting = _locked_for(where)
    if waiting:
        raise HTTPException(status_code=429, detail={
            "error": "rate_limited",
            "detail": (f"Too many wrong passwords from here. Try again in {int(waiting) + 1} seconds. "
                       + ("Nothing was allowed; the card is still waiting." if _a_card(request) else "Nothing was changed."))},
            headers={"Retry-After": str(int(waiting) + 1)})
    try:
        status = account_mod.status()
        if not status.get("exists"):
            raise HTTPException(status_code=403, detail={"error": "presence_unavailable", "detail": PRESENCE_NO_PASSWORD})
        opened = account_mod.verify(str(status.get("username") or ""), password)
    except account_mod.AccountUnavailable as exc:
        raise HTTPException(status_code=503, detail={"error": "unavailable", "detail": str(exc)}) from None
    if not opened:
        wrong = _a_failure_at(where)
        # A WRONG APPROVAL PASSWORD LEAVES A LINE, never the value: when, where (the route and the field), and how many in the lockout window, so a
        # repeat of a correct password being refused can be told from typing.
        _log.warning("presence refused, wrong password: %s via the %s (%d wrong in %d s from this address)",
                     _route_of(request), via, wrong, int(LOCKOUT_S))
        raise HTTPException(status_code=403, detail={"error": "wrong_password", "detail": PRESENCE_WRONG if _a_card(request) else PRESENCE_WRONG_NO_CARD})
    _cleared(where)
    _log.warning("presence proved by password: %s", _route_of(request))


def _a_card(request: Request) -> bool:
    """Whether the request decides a card, so a refusal may say the card is still waiting. A route with no `route` scope (a test's bare request) is taken as one."""
    path = getattr(request.scope.get("route"), "path", "")
    return not path or path.endswith("/decide")


def _route_of(request: Request) -> str:
    return f"{request.method} {getattr(request.scope.get('route'), 'path', '')}"


def _first_run_grace(request: Request, loosening: frozenset[str]) -> bool:
    """Does the first-run grace let this request through with no password? Counted and logged when it does; fails closed."""
    route = _route_of(request)
    if not presence_mod.first_run_covers(route, loosening=loosening):
        return False
    sid = proved_session(request)
    try:
        with contextlib.closing(_writable(request)) as conn:
            now = int(time.time() * 1000)
            if settings_mod.get(conn, "setup.state") == "done":
                firstrun.end(conn, now_ms=now)
                return False
            if not firstrun.holds(conn, sid, now_ms=now) or (route == "POST /api/v1/providers/{slug}/enrol" and _a_key_is_held(request)):
                return False
            firstrun.used(conn, sid, route)
    except Exception:                                                  # noqa: BLE001 - any doubt asks for the password
        return False
    _log.warning("presence proved by first run: %s", route)
    return True


def _a_key_is_held(request: Request) -> bool:
    """Does this enrol's provider hold a key already? The grace enrols a first key and never replaces one; any doubt is a yes."""
    try:
        held = hostd_client.providers_held(timeout=5.0).get(str(request.path_params.get("slug") or ""))
        return bool(held and held.get("enrolled"))
    except Exception:                                                  # noqa: BLE001
        return True


def presented_password(request: Request) -> str | None:
    """The password this request carried for `require_presence`, for a route that must hand it on to the vault, which checks it itself
    (`hostd/routes/proxylist.py`). None for the bearer, which carries none."""
    found = getattr(request.state, PRESENCE_FIELD, None) or _from_header(request.headers.get(PRESENCE_HEADER))
    return found if isinstance(found, str) and found else None


def _from_header(value: str | None) -> str | None:
    """The password from `PRESENCE_HEADER`: base64url of its UTF-8 bytes, padding optional. Anything else is no password."""
    if not value:
        return None
    try:
        return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return None


def _action_of(request: Request) -> str:
    """What the refusal names: the gated row's `action` with the path's own parameters filled in, so the password sheet says what it
    allows in the server's words and never in the page's. A route the table does not name says the card's sentence."""
    route = _route_of(request)
    if route == "POST /api/v1/approvals/{approval_id}/decide":
        return _card_act(request)
    row = presence_mod.ROUTES.get(route)
    if not isinstance(row, presence_mod.Gated):
        return PRESENCE_ASKS
    params = {key: str(value) for key, value in request.path_params.items()}
    try:
        return row.action.format_map(params)
    except (KeyError, ValueError):
        return row.action


def _card_act(request: Request) -> str:
    """A card's allow, named by the card itself (its headline: an install, a task, an endpoint) or by its tool, read off the stored row."""
    try:
        with contextlib.closing(_writable(request)) as conn:
            row = reads.card(conn, int(request.path_params["approval_id"]))
            inputs = approval_card.executor_inputs(conn, row) if row is not None else None
    except Exception:                                                  # noqa: BLE001 - the sentence is a courtesy; the refusal stands
        return presenceacts.card(None, None)
    return presenceacts.card((inputs or {}).get("headline"), row["tool"] if row is not None else None)


def presence_always(request: Request) -> None:
    """`require_presence` as a route dependency, for a route every call of which loosens (`core/security/presence.ROUTES`)."""
    require_presence(request, high_stakes=True)


@guarded.post("/logout", dependencies=[Depends(refuse_the_room)])
async def logout(request: Request) -> Response:
    """Sign out this browser: its session ends on the server (`core/security/signedout.py`), so a copy of
    the cookie is refused from now on, and the cookie is cleared. Other browsers keep their own sessions;
    a password change remains the way to end those — it rotates the salt every cookie is signed with.
    """
    # THE SESSION THAT VERIFIED, never a cookie merely sent: a made-up value lists nothing.
    sid = proved_session(request)
    presented = (signedout.parts(request.cookies.get(name)) for name in
                 (ui_mod.session_cookie_name(request.url.port), ui_mod.SESSION_COOKIE))
    ended = next((found for found in presented if found and found[0] == sid), None) if sid else None
    if ended:
        with contextlib.closing(_writable(request)) as conn:
            signedout.revoke(conn, ended[0], ended[1], now_ms=int(time.time() * 1000))
            firstrun.end(conn, now_ms=int(time.time() * 1000), sid=ended[0])
    if _wants_a_page(request):
        return clear_session(RedirectResponse("/app", status_code=303), request)
    return clear_session(JSONResponse({"ok": True}), request)


@guarded.get("/account")
def who_am_i() -> dict:
    """The account this credential signed in as: just the username, which IS the account contract
    (no email, display name or avatar on the wire)."""
    try:
        status = account_mod.status()
    except account_mod.AccountUnavailable as exc:
        raise HTTPException(status_code=503, detail={
            "error": "unavailable", "detail": str(exc)}) from None
    return {"username": str(status.get("username") or "")}


def _refused(request: Request, status: int, detail: str,
             headers: dict | None = None, said: str | None = None, going: str | None = None) -> Response:
    """A refusal in the shape the caller can read: the page it came from (JSON in the address bar
    loses the form), or the error body. The status stays intact, the only part a script driving the
    form can read. The sign-in page sends itself by fetch and reads the body; a form posted with
    scripts off gets `said`, a code from `ui.SAID`, as a 303 back to `/app`, so the address is the
    page's own and a reload shows the form, not a request to post it again. `going` (a checked app path) rides along as `next`, so a second try still lands where
    the first was headed."""
    if said and _wants_a_page(request):
        carried = f"&next={urllib.parse.quote(going, safe='')}" if going else ""
        return RedirectResponse(f"/app?said={said}{carried}", status_code=303, headers=headers or {})
    # WHICH of the two pages is ASKED rather than passed: the first run is a form too, so a typo in
    # the confirm field would otherwise answer with the sign-in screen for an account that does not
    # exist yet. A parameter would have a caller forget it; "is there an account" has an answer, so
    # it is read. The fallback matches `/app`'s: a credentials process that cannot be reached
    # renders the sign-in form, which fails with a sentence naming the reason.
    if _wants_a_page(request):

        # THE SAME THEME `/app` WOULD HAVE SERVED: the page a person reaches by getting their
        # password wrong is one they see twice, and must not flash the browser's default into an
        # instance set to dark.
        try:
            setup = not account_mod.exists()
        except account_mod.AccountUnavailable:
            setup = False
        return Response(ui_mod.sign_in_page(chrome=saved_chrome(request), error=detail,
                                            setup=setup),
                        status_code=status, media_type="text/html",
                        headers={**APP_CACHE_HEADERS, **(headers or {})})
    return JSONResponse({"error": _ERRORS.get(status, "error"), "detail": detail},
                        status_code=status, headers=headers or {})


#: The one shape every refusal in this product has, for the statuses these routes answer.
_ERRORS = {400: "unprocessable", 401: "unauthorized", 403: "forbidden", 409: "conflict",
           429: "rate_limited", 503: "unavailable"}

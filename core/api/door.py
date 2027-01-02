"""The door: the only port anything publishes, serving the API and the shell. It OWNS the single
SQLite write and applies the migrations. The API bearer is resolved before anything binds (exit 2
rather than serve without one); NO credential lives here, the `vault` service holds them alone.
"""

from __future__ import annotations

import asyncio
import functools
import json
import re
import os
import sys
import threading
from collections.abc import Mapping
from contextlib import asynccontextmanager, closing, contextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.datastructures import MutableHeaders
from starlette.responses import Response

from core.db import migrate as migrations
from core.db.migrate import open_readonly
# RE-EXPORTED, not copied: `tests/api/test_bind_and_suite_boundaries.py` pins
# `core.api.in_container` as the very function `core.runtime` and `hostd.server` read, not a
# second copy of the predicate.
from core.runtime import in_container  # noqa: F401
from core.security.bind import (  # noqa: F401
    NonLoopbackBind, LOOPBACK_HOSTS, WILDCARD_HOSTS, reached_off_box, resolve_bind
)
from core.security import presence
from core.types import now_ms
from core import datadir
from core.db import events as events_db
from core.db import migrate as migrate_mod
from core.db import otlp_mirror
from core.plugins.adapters.bundles import StagedBundles
from core.plugins.adapters.pending import console_writer
from core.plugins.adapters.skills import PluginSkills
from core.plugins.adapters import policystore
from core.plugins.adapters.rooms import ConsoleRooms
from core.plugins.app.installs import Installs
from core.plugins.app.prepare import Prepare
from core.sessions import filings as filings_mod
from core.skills import backfill as skill_backfill
from core.skills import learned as learned_drafts
from core.security import admission, rails
from core.security import approvals as approvals_mod
from core.security import audit as audit_mod
from core.security import cardwake
from core.security import account as _account
from core.views.surfaces.chrome import Chrome, read as chrome_read
from core.security import account as account_mod
from core.clients import hostd as hostd_client
from core.config.roles import LOCAL_PROVIDER_SLUG
import uvicorn
from core.util import hops, watchdog
from core.views.surfaces import ui as ui_here


_ERROR_NAMES = {400: "bad_request", 401: "unauthorized", 403: "forbidden",
                404: "not_found", 409: "conflict", 422: "unprocessable",
                429: "rate_limited", 500: "internal"}


#: Host names this server answers to before any route runs: the request-side twin of
#: `LOOPBACK_HOSTS` (which interfaces it may BIND). Compared after `name_of` strips the brackets,
#: so `[::1]` is `::1` and one name differs, "testserver", the Host FastAPI's TestClient sends: no
#: public resolver answers a bare name, so a rebinding page cannot wear it, and threading a flag
#: through every test app would harden nothing real.
TRUSTED_HOST_NAMES = frozenset({"127.0.0.1", "localhost", "::1", "testserver"})


# WHY NOT starlette's TrustedHostMiddleware (AGENTS.md, "Build or adopt": the no-fit reason is
# written down): its parser is `host.split(":")[0]`, which turns `[::1]:8000`, the one loopback
# spelling an IPv6 browser sends, into `[`, and its refusal is bare text, outside the one error
# shape.
class _TrustedHostGate:
    """Refuse any request whose Host header names a server this is not. `same_origin`
    (`core/api/v1/_base.py`) compares `Origin` with the request's own `Host`, so a DNS-rebinding
    page passes it; without this gate, while no account exists, that page could create the first
    account at the public `POST /api/v1/setup`, which signs it straight in, or guess logins at
    `/api/v1/login`. Host is the one part of that request the attacker cannot forge. PURE ASGI,
    never `@app.middleware("http")`: that wraps the response stream, and the main connection is
    an SSE stream that never ends."""

    def __init__(self, app, allowed: frozenset[str]) -> None:
        self.app = app
        self.allowed = allowed

    @staticmethod
    def name_of(host: str) -> str:
        """The host name alone, port stripped without mangling a bracketed IPv6.
        Bracket-dependent on purpose: a BARE `::1` parses to `:` and is refused, the safe
        direction for a spelling only a hand-built client sends."""
        if host.startswith("["):
            return host.partition("]")[0].lstrip("[")
        return host.rsplit(":", 1)[0] if ":" in host else host

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        host = ""
        for key, value in scope.get("headers", []):
            if key == b"host":
                host = value.decode("latin-1")
                break
        if self.name_of(host).lower() not in self.allowed:
            refusal = JSONResponse(status_code=400, content={
                "error": "foreign_host",
                "detail": f"this server does not answer to Host {host!r}",
                "hint": "reach it by the address it is bound to — 127.0.0.1, or the exact "
                        "name passed to `openassist serve --host` under OPENASSIST_ALLOW_REMOTE_UI",
            })
            await refusal(scope, receive, send)
            return
        # EVERY REQUEST LET IN IS NOTED, not only one that reaches a card: a page load by a LAN name latches `auto` reauth to ask (`bind.reached_off_box`).
        if (app := scope.get("app")) is not None:
            reached_off_box(app.state, self.name_of(host), (scope.get("client") or ("",))[0] or "")
        await self.app(scope, receive, send)


def trusted_host_names(bind: str) -> frozenset[str]:
    """Every extra name to answer to when bound to `bind`: the bind, plus
    `OPENASSIST_TRUSTED_HOSTS` (comma-separated). A socket binds an ADDRESS but a tailnet service
    is reached by its MagicDNS NAME, so the IP alone would refuse it."""
    names = {_TrustedHostGate.name_of(bind).lower()}
    for entry in os.environ.get("OPENASSIST_TRUSTED_HOSTS", "").split(","):
        entry = entry.strip()
        if entry:
            names.add(_TrustedHostGate.name_of(entry).lower())
    return frozenset(names)


#: The console's CSP and its companions (`core/views/surfaces/ui.SECURITY_HEADERS`): no foreign page may frame the door (`same_origin` cannot see a framed
#: click), and no script, image or connection reaches past this origin.
SECURITY_HEADERS = ui_here.SECURITY_HEADERS
REPORT_CONTENT_SECURITY_POLICY = ui_here.REPORT_CONTENT_SECURITY_POLICY


class _SecurityHeaders:
    """Stamp `SECURITY_HEADERS` on every response, a refusal, a JSON answer and a static file included, so a new
    route cannot forget them. PURE ASGI, for `_TrustedHostGate`'s reason."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def stamped(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                # A route's own stricter referrer policy stands (`core/api/v1/connect.py` sends `no-referrer` on the OAuth callback), and so does the
                # model-written page's sandbox (`REPORT_CONTENT_SECURITY_POLICY`, and only that exact value); the rest always wins.
                kept = headers.get("referrer-policy")
                sandboxed = headers.get("content-security-policy") == REPORT_CONTENT_SECURITY_POLICY
                headers.update(SECURITY_HEADERS)
                if kept:
                    headers["referrer-policy"] = kept
                if sandboxed:
                    headers["content-security-policy"] = REPORT_CONTENT_SECURITY_POLICY
            await send(message)

        await self.app(scope, receive, stamped)


#: The body field a JSON request carries the owner's password in for a gated act (rt-31, `core/api/v1/account.PRESENCE_FIELD`).
PRESENCE_FIELD = "presence_password"
#: The door before sign-in: no password step is ever asked there, so its bodies are never read here.
_NO_PRESENCE_PATHS = frozenset({"/api/v1/login", "/api/v1/setup"})
#: The largest body a gated route is read up to: above the largest body one takes, the decide route's edited call
#: (`approval_decide.AMENDMENT_MAX_BYTES` of encoded JSON) with room for the card's other fields and its escapes, so an edited allow near
#: that bound still has its password read (`tests/api/test_account.py` holds it at twice that bound; imported here it would be a cycle).
#: A larger body is refused (413) after reading at most one byte past it, so the door never holds more than this for one request.
PRESENCE_BODY_MAX = 128 * 1024

_TOO_LARGE = {"error": "body_too_large", "detail": (
    f"This request is over {PRESENCE_BODY_MAX // 1024} KiB, more than this action ever takes, so it was not read and nothing was done.")}


def _is_json(content_type: bytes | None) -> bool:
    """FastAPI's own rule for a body it parses as JSON (`fastapi.routing`): no content type, or `application/json` or
    `application/*+json`, whatever the parameters."""
    if not content_type:
        return True
    media = content_type.decode("latin-1").split(";", 1)[0].strip().lower()
    main, _, sub = media.partition("/")
    return main == "application" and (sub == "json" or sub.endswith("+json"))


@functools.cache
def _gated_routes() -> tuple[tuple[str, re.Pattern], ...]:
    """`presence.ROUTES`' gated rows as `(method, path pattern)`: the only requests whose bodies this door reads."""
    return tuple((key.split(" ", 1)[0], re.compile("^" + re.sub(r"\\\{[^}]+\\\}", "[^/]+", re.escape(key.split(" ", 1)[1])) + "$"))
                 for key, row in presence.ROUTES.items() if isinstance(row, presence.Gated))


def _gated(method: str, path: str) -> bool:
    return any(method == m and pattern.match(path) for m, pattern in _gated_routes())


def _carries_the_field(body: bytes) -> dict | None:
    """The parsed body when it is an object carrying the field, else None. Parsed only when the field's name, or an escape that could
    spell it, is in the bytes: every other body is replayed as it came, never decoded here."""
    if PRESENCE_FIELD.encode() not in body and b"\\u" not in body:
        return None
    try:
        parsed = json.loads(body)
    except (ValueError, RecursionError):
        return None
    return parsed if isinstance(parsed, dict) and PRESENCE_FIELD in parsed else None


class _PresenceField:
    """Take the owner's password off a JSON request's body before any route reads it, and leave it on the request's state, where
    `account.require_presence` reads it. So no route's validation meets an extra key, no handler can store or echo it, and a route
    with a JSON body needs no header for it. PURE ASGI, for `_TrustedHostGate`'s reason. ONLY A GATED ROUTE'S BODY IS READ
    (`presence.ROUTES`, the routes that call `require_presence`), and only one FastAPI would parse as JSON (`_is_json`); every other
    request passes through unread. A gated body over `PRESENCE_BODY_MAX` is refused (413) as soon as it is known to be, from its declared
    length or after one byte past the bound, so nothing is held past it; one that does not carry the field is replayed byte for byte."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if (scope["type"] != "http" or scope.get("method") not in ("POST", "PUT", "PATCH", "DELETE")
                or not str(scope.get("path", "")).startswith("/api/") or scope.get("path") in _NO_PRESENCE_PATHS
                or not _gated(str(scope.get("method")), str(scope.get("path")))):
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers") or [])
        if not _is_json(headers.get(b"content-type")):
            await self.app(scope, receive, send)
            return
        length = headers.get(b"content-length", b"")
        if length.isdigit() and int(length) > PRESENCE_BODY_MAX:
            await JSONResponse(_TOO_LARGE, status_code=413)(scope, receive, send)
            return
        body, more = b"", True
        while more:
            message = await receive()
            if message["type"] != "http.request":
                await self.app(scope, receive, send)
                return
            body += message.get("body", b"")
            more = message.get("more_body", False)
            if len(body) > PRESENCE_BODY_MAX:
                await JSONResponse(_TOO_LARGE, status_code=413)(scope, receive, send)
                return
        parsed = _carries_the_field(body)
        if parsed is not None:
            password = parsed.pop(PRESENCE_FIELD)
            scope.setdefault("state", {})[PRESENCE_FIELD] = password if isinstance(password, str) else None
            body = json.dumps(parsed).encode("utf-8")
            scope["headers"] = [(k, v) for k, v in scope.get("headers") or [] if k != b"content-length"] + [
                (b"content-length", str(len(body)).encode())]
        sent = False

        async def replay():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        await self.app(scope, replay, send)


def _forget_the_bridge_token() -> None:
    """Remove the bridge token (the tools doors' credential) wherever it has lived. A FAILURE IS
    PRINTED, never raised: a root-owned leftover must not hide a live 0600 credential, nor an
    unreadable file stop a door opening."""

    # IN THE COMPOSE STACK THE `/audit` COPY IS THE GUARD'S TO REMOVE: the door mounts that volume
    # read-only, so its unlink there can only fail (the gateway forgets it at its own start,
    # `ForgetBridgeToken`). NO SENTINEL PATH: `Path(os.environ.get(...) or "x")` would turn the
    # unset case into an unlink of `x` in whatever directory the process started in, since the
    # path is the DELETE TARGET.
    seen = {datadir.data_root() / "bridge_token",
            # `derived`, not a hardcoded `/audit`: every other reader of this directory resolves
            # it that way, and a forget path that cannot drift from the write path is the only
            # kind worth having.
            datadir.derived("OPENASSIST_AUDIT_DIR", "audit") / "bridge_token"}
    moved = (os.environ.get("OPENASSIST_BRIDGE_TOKEN_FILE", "") or "").strip()
    if moved:
        seen.add(Path(moved))
    for path in sorted(seen):
        # LOOKED FOR FIRST: on a read-only mount (the door's `/audit`) unlink answers EROFS
        # before it looks, so an absent file read as one "still on disk" on every boot.
        if not os.path.lexists(path):
            continue
        try:
            path.unlink()
        except FileNotFoundError:
            continue
        except OSError as exc:
            print(f"  warn     {path} could not be removed ({exc}); a credential for a "
                  f"door that no longer answers is still on disk", file=sys.stderr)
            continue
        print(f"  forgot   {path} — the bridge token's doors are gone")


def saved_chrome(request: Request) -> Chrome:
    """The stored look, stamped into the HTML so every view is correct on its first paint (the
    sign-in page needs it too); exported so `core/api/v1/account.py` reads the same rows, not a
    second copy."""
    try:
        with closing(request.app.state.openassist_conn()) as connection:
            return chrome_read(connection)
    except Exception:                                            # noqa: BLE001
        return Chrome()                       # a preference, not the page: serve it default


#: The longest the door goes between two sweeps of the approvals nobody will decide (`approvals.expire_stale`); it wakes sooner for the next card's
#: deadline (`approvals.next_expiry`) and for a card filed meanwhile (`cardwake`), but never sooner than `APPROVAL_SWEEP_MIN_S` after its last: a tap past a deadline is refused at the tap anyway (`expire_due`).
APPROVAL_SWEEP_S = 3600.0
APPROVAL_SWEEP_MIN_S = 5.0


def sweep_wait(due_ms: int | None, now: int) -> float:
    """Seconds until the door's next approvals sweep: the next card's deadline, held between `APPROVAL_SWEEP_MIN_S` and `APPROVAL_SWEEP_S`."""
    return APPROVAL_SWEEP_S if due_ms is None else min(APPROVAL_SWEEP_S, max(APPROVAL_SWEEP_MIN_S, (due_ms - now) / 1000 + 1))
#: How often the console checks that every installed plugin's image is still held, and makes a lost one ready again (`core/plugins/app/prepare.py`).
PREPARE_EVERY_S = 600.0

#: `/app` returns one of three pages to the same URL (the product, the sign-in form, the
#: first-account command), by a header and a cookie; a cache that does not know that hands one
#: caller's page to the next. `no-store` is about a signed-in page reaching a browser that is not
#: signed in; `Vary` because an intermediary that ignores the first should still not confuse the
#: two. MODULE LEVEL: the sign-in routes answer with the same page on a refusal, and a second
#: copy could lose `no-store`.
APP_CACHE_HEADERS = {"Cache-Control": "no-store, private",
                     "Vary": "Cookie, Authorization"}


def create_app(db: Path | str | None = None, *,
               trusted_hosts: "frozenset[str] | set[str] | tuple[str, ...] | None" = None) -> FastAPI:
    # NO SERVED API MAP: a served openapi.json would be a directory of the read surface for anyone
    # who reaches this port (`hostd` passes `docs_url=None, openapi_url=None` too). The schema is
    # still generated in-process, so `app.openapi()` and the route inventory are unaffected.
    async def _expire_approvals(_app: FastAPI) -> None:
        """Close the cards nobody will decide (`approvals.expire_stale`), at boot and then at the next card's deadline, an hour at most (`sweep_wait`),
        or when a card is filed (`cardwake`), so a card closes when it says it does. The clock is each card's own `requested_at`, so a restart moves no
        deadline. The door's job, never a tool's: the process that owns the queue writes expiry."""
        from core.api.v1 import sweep_staged                             # lazy, as `apiv1` below: v1 reaches back into this module

        def sweep(db) -> tuple[list[int], int | None]:
            # Opened, used and closed on the worker thread: sqlite refuses a connection handed
            # across threads.
            conn = migrate_mod.connect(db)
            try:
                return approvals_mod.expire_stale(conn), approvals_mod.next_expiry(conn)
            finally:
                conn.close()

        loop, filed = asyncio.get_running_loop(), asyncio.Event()

        def wake() -> None:
            loop.call_soon_threadsafe(filed.set)                              # from the filer's thread: only hand the news on

        cardwake.subscribe(wake)
        try:
            while True:
                filed.clear()
                due = None
                try:
                    closed, due = await asyncio.to_thread(sweep, _app.state.openassist_db)
                    if closed:
                        print(f"approvals: {len(closed)} card(s) expired", flush=True)
                    # The skills of a package whose card expired or was withdrawn are no install's any more.
                    await asyncio.to_thread(sweep_staged, _app.state.plugin_installs, _app.state.openassist_db)
                except Exception as exc:                                        # noqa: BLE001
                    print(f"approvals: expiry sweep failed: {type(exc).__name__}: {exc}",
                          flush=True)
                try:
                    await asyncio.wait_for(filed.wait(), sweep_wait(due, now_ms()))
                    await asyncio.sleep(APPROVAL_SWEEP_MIN_S)                   # a burst of cards is one sweep, not one each
                except TimeoutError:
                    pass
        finally:
            cardwake.unsubscribe(wake)

    async def _prepare_images(_app: FastAPI) -> None:
        """An installed plugin whose image is gone is made ready again (`core/plugins/app/prepare.py`): at boot, then every `PREPARE_EVERY_S`, so an image
        another install or a prune removed is back before the plugin's next use."""
        while True:
            try:
                await asyncio.to_thread(_app.state.plugin_prepare.check)
            except Exception as exc:                                        # noqa: BLE001
                print(f"plugins: the image check failed: {type(exc).__name__}: {exc}", flush=True)
            await asyncio.sleep(PREPARE_EVERY_S)

    def _withdraw_dead_cards(db) -> None:
        """The cards a console that is gone left waiting that nothing here can act on: an install card whose install lived in that console's
        memory (`Installs`), and a card of a retired kind. Withdrawn at boot, before the first request, each with the sentence that says why."""
        conn = migrate_mod.connect(db)
        try:
            closed = audit_mod.withdraw_forgotten_installs(conn) + audit_mod.withdraw_retired_cards(conn)
        except Exception as exc:                                                    # noqa: BLE001
            print(f"approvals: withdrawing the cards nothing can act on failed: {type(exc).__name__}: {exc}", flush=True)
            return
        finally:
            conn.close()
        if closed:
            print(f"approvals: {len(closed)} card(s) nothing can act on withdrawn", flush=True)

    def _fill_tool_outcomes(db) -> None:
        """A tool call an older build wrote after migration 170 has no outcome, and a reader that asks for one would not see it. Filled at boot from what `allowed` and `status` say (`events_db.fill_missing_outcomes`)."""
        try:
            with closing(migrate_mod.connect(db)) as conn:
                filled = events_db.fill_missing_outcomes(conn)
        except Exception as exc:                                                    # noqa: BLE001
            print(f"events: filling the outcomes an older build left out failed: {type(exc).__name__}: {exc}", flush=True)
            return
        if filled:
            print(f"events: {filled} tool call(s) an older build wrote had no outcome; filled", flush=True)

    def _clear_staged_sources() -> None:
        """The sources of install rooms a console that is gone left staged (`pending.py`), and the skills of a package it left staged. Installs live in a console's memory, so none of
        them belongs to an install any more, and a source that stood would admit a room nobody is listing for."""
        try:
            StagedBundles().clear_all()
            console_writer().clear_all()
        except OSError as exc:
            print(f"plugin installs: clearing the staged sources failed: {type(exc).__name__}: {exc}", flush=True)

    def _adopt_legacy_skills(db) -> None:
        """Skill bundles an install made before the `skills` volume left at `<data>/skills`, where the agent can write, move to the volume once (`PluginSkills.adopt`: only those
        that still hash to their registry row; nothing at the old place is deleted). Where the volume is not named the old place is the registry's own, every bundle is already there, and this does nothing."""
        try:
            moved, left = PluginSkills(lambda: migrate_mod.connect(db)).adopt(datadir.data_root() / "skills")
        except Exception as exc:                                                    # noqa: BLE001
            print(f"skills: moving the bundles to the skills volume failed: {type(exc).__name__}: {exc}", flush=True)
            return
        if moved or left:
            print(f"skills: {len(moved)} bundle(s) moved to the skills volume" + (f"; {', '.join(left)} left where {'it was' if len(left) == 1 else 'they were'} (changed since, or not readable)" if left else ""),
                  flush=True)

    def _adopt_legacy_drafts(db) -> None:
        """Skill drafts an install made before the `documents` volume left in `<data>/proposals`, where the agent can write, move to the volume once (`learned.adopt`: only those a pending proposal
        names that still hash to it; nothing at the old place is deleted). A draft the agent plants after that is never read."""
        try:
            with closing(migrate_mod.connect(db)) as conn:
                moved, left = learned_drafts.adopt(conn)
        except Exception as exc:                                                    # noqa: BLE001
            print(f"skill drafts: moving them to the documents volume failed: {type(exc).__name__}: {exc}", flush=True)
            return
        if moved or left:
            print(f"skill drafts: {len(moved)} moved to the documents volume" + (f"; {', '.join(left)} left where {'it was' if len(left) == 1 else 'they were'} (changed since, or not readable)" if left else ""),
                  flush=True)

    def _seed_filings(db) -> None:
        """The console's own record of which space each conversation is filed under (`core.sessions.filings`), written from the database on the first
        start that has none, so a sealed space's conversations stay sealed from then on whatever their rows say."""
        try:
            with closing(migrate_mod.connect(db)) as conn:
                if filings_mod.seed(conn):
                    print("space filings: the console's record of filed conversations was written from the database", flush=True)
        except Exception as exc:                                                    # noqa: BLE001
            print(f"space filings: the record could not be written: {type(exc).__name__}: {exc}", flush=True)

    def _unvouched_reads() -> None:
        """Installed plugins from outside the checked list lose the reads their server's label alone made, postures kept (`v1.unvouched_reads`).
        `apiv1` is this function's own import below, made before any start runs."""
        try:
            apiv1.unvouched_reads(lambda line: print(line, flush=True))
        except Exception as exc:                                                    # noqa: BLE001
            print(f"plugins: rewriting unchecked read-only labels as writes failed: {type(exc).__name__}: {exc}", flush=True)

    def _sends_always_ask(db) -> None:
        """Installed connectors keep every tool that sends to people at Ask for good, an Allow on one turned back to Ask (`v1.sends_always_ask`), ahead of any request."""
        try:
            apiv1.sends_always_ask(db, lambda line: print(line, flush=True))
        except Exception as exc:                                                    # noqa: BLE001
            print(f"plugins: holding the tools that send to people at Ask failed: {type(exc).__name__}: {exc}", flush=True)

    def _check_provider_catalog() -> None:
        """A provider catalog the closed reader refuses admits no provider, and every picker that reads it would go quietly empty. So the
        door does not start on one: the refusal names the file and the key (`admission.catalog`)."""
        try:
            admission.catalog()
        except admission.NotAdmitted as exc:
            raise RuntimeError(f"OpenAssist will not start: {exc}") from None

    @asynccontextmanager
    async def _lifespan(_app: FastAPI):
        """Starts the approval-expiry sweep and the OTLP mirror, and on the way out sets
        `shutting_down`: an event, not a flag, so a stream waiting on its queue wakes at once, not
        on its next 20-second ping (a 5-second drain would already have cancelled it)."""
        # THE FIRST MOMENT THERE IS A LOOP: `handle_exit` runs in a signal handler and needs this
        # loop to wake the event safely.
        _app.state.loop = asyncio.get_running_loop()
        _check_provider_catalog()
        await asyncio.to_thread(_clear_staged_sources)
        await asyncio.to_thread(_unvouched_reads)
        await asyncio.to_thread(_sends_always_ask, _app.state.openassist_db)
        await asyncio.to_thread(_adopt_legacy_skills, _app.state.openassist_db)
        await asyncio.to_thread(_adopt_legacy_drafts, _app.state.openassist_db)
        # A skill added before the grant store gets the record its pin implies, so its switch works (`core/skills/backfill.py`).
        await asyncio.to_thread(skill_backfill.run, lambda: migrate_mod.connect(_app.state.openassist_db), lambda line: print(line, flush=True))
        await asyncio.to_thread(_fill_tool_outcomes, _app.state.openassist_db)
        await asyncio.to_thread(_withdraw_dead_cards, _app.state.openassist_db)
        await asyncio.to_thread(_seed_filings, _app.state.openassist_db)
        sweeping = asyncio.get_running_loop().create_task(_expire_approvals(_app))
        preparing = asyncio.get_running_loop().create_task(_prepare_images(_app))
        # THE CHAT CHANNELS' PUMP (`core/channels/app/pump.py`): the channels service's events into the chat door, the answers back. It
        # never holds the loop; with nothing enrolled it reads an empty ring, and with no channels service deployed there is none.
        pump = apiv1.pump_for(_app.state.openassist_db)                     # `apiv1` is bound below, before any start
        _app.state.channel_pump = pump                                      # the channel routes tell it of a removal (`core/api/v1/channels.py`)
        pumping = asyncio.get_running_loop().create_task(pump.run()) if pump else None
        mirror = otlp_mirror.start(_app.state.openassist_db,
                                   os.environ.get("OPENASSIST_OTLP_ENDPOINT"),
                                   rails.agent_required_positive_int)
        yield
        sweeping.cancel()
        preparing.cancel()
        if pumping:
            pumping.cancel()
        if mirror:
            mirror.cancel()
        # A BACKSTOP, not the mechanism: it closes the streams for a shutdown that never saw a
        # signal (a `with TestClient(app)` block ending, an embedded server stopped in process).
        _app.state.shutting_down.set()

    app = FastAPI(title="OpenAssist", docs_url=None, redoc_url=None,
                  openapi_url=None, lifespan=_lifespan)
    # CREATED HERE, NOT IN THE LIFESPAN: `TestClient(create_app(db))` without a `with` never enters
    # one, and every reader would need a `getattr` fallback exercised only in tests (an
    # `asyncio.Event` binds to no loop at construction).
    app.state.shutting_down = asyncio.Event()
    # First thing on the app, so nothing routes for a name this server is not: a tailnet bind
    # answers to its own address and its MagicDNS name, and still refuses every other spelling.
    allowed = set(TRUSTED_HOST_NAMES)
    for name in (trusted_hosts or ()):
        allowed.add(_TrustedHostGate.name_of(name).lower())
    # INSIDE THE HOST GATE: a foreign Host is refused before its body is read.
    app.add_middleware(_PresenceField)
    app.add_middleware(_TrustedHostGate, allowed=frozenset(allowed))
    # ADDED LAST, so OUTERMOST: the gate's own refusal carries the headers too.
    app.add_middleware(_SecurityHeaders)
    app.state.db_path = db
    # On app.state, not captured in a closure: the database path belongs to each app
    # (`create_app(db)`), not to this module, so the routers in `core/api/v1/` read the reader
    # factory and the path off `request.app.state`. Read-only is a per-reader choice, not a
    # property of the service: SQLite is single-writer, and a reader that can take a write lock
    # can stall a run.
    app.state.openassist_db = db if db is not None else migrations.db_path()
    app.state.openassist_conn = lambda: open_readonly(app.state.db_path)

    @contextmanager
    def conn():
        # One connection per request, not a shared handle: a long-lived handle in a threaded server
        # is how you get "database table is locked" hours later. Closed explicitly (sqlite3's own
        # context manager ends the transaction, not the connection).
        handle = open_readonly(app.state.db_path)
        try:
            yield handle
        finally:
            handle.close()

    # ONE ERROR SHAPE, always `{error, detail, hint?}`: FastAPI's `{"detail": ...}`, a nested
    # `{"detail": {"error", "hint"}}` and an uncaught exception's HTML 500 page would each reach the
    # client, which cannot tell which it holds and renders "[object Object]".

    #: The two paths a BROWSER posts a form to. Anything refused on one of them has to come back as
    #: the page, or the person is left looking at JSON in the address bar with the form they were
    #: filling gone: `account._refused` cannot prevent that, because a refusal raised by a route's
    #: DEPENDENCY never reaches the handler.
    _DOOR_FORMS = frozenset({"/api/v1/setup", "/api/v1/login"})

    @app.exception_handler(HTTPException)
    def _http_error(_request, exc: HTTPException):
        posted_a_form = ("form-urlencoded"
                         in (_request.headers.get("content-type") or "").lower())
        if posted_a_form and _request.url.path in _DOOR_FORMS:
            detail = exc.detail
            said = (detail.get("detail") or detail.get("hint") or ""
                    if isinstance(detail, dict) else str(detail))
            try:
                first_run = not _account.exists()
            except _account.AccountUnavailable:
                first_run = False
            return HTMLResponse(
                ui.sign_in_page(chrome=saved_chrome(_request), error=said, setup=first_run),
                status_code=exc.status_code,
                headers={**APP_CACHE_HEADERS, **(getattr(exc, "headers", None) or {})})
        payload = exc.detail
        if isinstance(payload, dict):
            body = {"error": payload.get("error", "error"),
                    "detail": payload.get("detail") or payload.get("hint") or "",
                    **({"hint": payload["hint"]} if payload.get("hint") else {})}
        else:
            body = {"error": _ERROR_NAMES.get(exc.status_code, "error"),
                    "detail": str(payload)}
        return JSONResponse(body, status_code=exc.status_code,
                            headers=getattr(exc, "headers", None))

    # Starlette's ROUTER raises the BASE `starlette.exceptions.HTTPException` when nothing matches a
    # path, and FastAPI's subclasses it: registering only the subclass misses every 404 raised by
    # routing itself, a plain `{"detail": "Not Found"}` the browser cannot read.
    @app.exception_handler(StarletteHTTPException)
    def _routing_error(request, exc: StarletteHTTPException):
        return _http_error(request, exc)

    @app.exception_handler(RequestValidationError)
    def _bad_request(_request, exc: RequestValidationError):
        """`RequestValidationError` (a `Query(le=365)` breach) answers 422 with `detail` as an
        ARRAY of pydantic error objects, which `api()` in the browser cannot read. Flattened into
        the house shape, keeping WHICH parameter and WHY."""
        problems = []
        for err in exc.errors():
            # `loc` is like ("query", "days"); the source is noise, the name is the point.
            where = ".".join(str(p) for p in err.get("loc", ()) if p != "body")
            problems.append(f"{where}: {err.get('msg', 'is invalid')}".lstrip(": "))
        return JSONResponse(
            {"error": "bad_request",
             "detail": "; ".join(problems) or "the request did not validate",
             "hint": "Check the parameter named above — it was out of range or the wrong "
                     "type. Nothing was changed."},
            status_code=422)

    # Imported by its own name here: `apiv1` is bound further down this function, so naming it in a
    # decorator that runs at registration time reads it before assignment. Lazy: core.api.v1 reaches
    # back into this module (account needs _TrustedHostGate).
    from core.api.v1 import TokenUnavailable as _TokenUnavailable

    @app.exception_handler(_TokenUnavailable)
    def _no_bearer(request: Request, exc: Exception):
        """A vault this process cannot open is a STATE, not a crash: one handler covers every
        route and the sign-in page, which must be able to say this instance will not let the
        owner in. 503, not 500: nothing is wrong with the request, so a deployment retries."""
        # `ui_here` is the module-level import: this handler is registered above the block that
        # binds `ui`. HTML for a browser (the reader typed a URL), JSON otherwise (a healthcheck).

        wants_html = (request.url.path.startswith("/app")
                      or "text/html" in request.headers.get("accept", ""))
        if wants_html:
            return HTMLResponse(
                ui_here.sign_in_page(chrome=saved_chrome(request), error=str(exc)),
                status_code=503,
                headers={"Cache-Control": "no-store, private"})
        return JSONResponse(
            {"error": "vault_unavailable", "detail": str(exc),
             "hint": "This instance cannot resolve its own bearer. It is misconfigured, "
                     "not busy — retrying will not help until the vault or "
                     "OPENASSIST_API_TOKEN is fixed."},
            status_code=503)

    @app.exception_handler(Exception)
    def _unhandled(_request, exc: Exception):
        # The type and message, never a traceback: a stack trace in a response body is a habit that
        # stops being harmless the first time something is put behind a tunnel.
        return JSONResponse(
            {"error": "internal", "detail": f"{type(exc).__name__}: {exc}",
             "hint": "The server log has the traceback."}, status_code=500)

    @app.get("/")
    def index() -> RedirectResponse:
        """A browser landing on the root is sent to mission control; no second renderer lives
        here."""
        return RedirectResponse("/app", status_code=302)

    # Two faces over one pipeline: `apiv1` and `openai_compat` both end at
    # `core.agent.loop.run.execute_task` ("exactly one pipeline", `docs/decisions.md`).
    from core.api import v1 as apiv1
    from core.api.v1 import openai_compat
    from core.api.v1.overview_sources import Sources
    from core.views.surfaces import ui as ui

    # Nothing reads the bridge token any more: a leftover file is removed here, at app build.
    _forget_the_bridge_token()

    # WHEN THIS PROCESS STARTED SERVING, on the app rather than a module global: a global is set at
    # IMPORT, and this has to mean "since this instance came up". `record_client_error` stamps it.
    app.state.started_ms = now_ms()
    # The installs this console is running or waiting on (`core/api/v1/plugins_install.py`): its own memory, one table for the app.
    app.state.plugin_installs = Installs()
    # Each installed plugin's image, held again when the broker lost it (`core/plugins/app/prepare.py`): what each is doing, in this process's memory.
    app.state.plugin_prepare = Prepare(policystore.files, ConsoleRooms())
    # The console's door to the rooms broker for a plugin's page: Restart, Try now and the stop after a switch Off (`core/api/v1/plugins_settings.py`).
    app.state.plugin_rooms = ConsoleRooms()
    # What the Overview route keeps between refetches (`core/api/v1/overview_sources.py`): the gateway's audit lines parsed once, the plugins' sealed specs, a broker that failed.
    app.state.overview_sources = Sources()

    app.include_router(apiv1.public)
    app.include_router(apiv1.router)
    app.include_router(apiv1.guarded)
    app.include_router(apiv1.courier)
    app.include_router(openai_compat.guarded)

    def _shell(request: Request) -> str:
        # NOTHING SECRET GOES INTO THIS PAGE: inlining the bearer for a caller that proved itself
        # would turn a password into this process's own full-privilege credential. The browser
        # carries its cookie instead, which the door accepts on every route the bearer opens.
        return ui.page(chrome=saved_chrome(request))

    def _unlocked(request: Request) -> bool:
        """Has this caller proved itself, by bearer or by a session cookie? The second exists
        because a browser cannot put a header on a navigation."""
        # ONE HOME for both halves: the header check and the cookie check are `require_token`'s, so
        # this function and the API cannot disagree.
        return (apiv1.tokens_match(apiv1.supplied_token(request), apiv1.api_token())
                or apiv1.cookie_proves_it(request))

    def _shell_or_sign_in(request: Request) -> str:
        """`/app` answers everyone with one of three screens: the product, the sign-in form, or
        the command that makes the first account."""
        # WHETHER AN ACCOUNT EXISTS IS ASKED, not assumed: a form asking for a password nobody has
        # set refuses forever and says nothing about why. A credentials process that cannot be
        # reached answers neither, and the sign-in form is what a stranger should see then, since it
        # fails with a sentence naming the reason.
        if _unlocked(request):
            return _shell(request)

        try:
            setup = not account_mod.exists()
        except account_mod.AccountUnavailable:
            setup = False
        # A refusal that came back here with scripts off names a code from a closed set (`ui.SAID`), never text of its own.
        # The page asked for rides on the form (`ui.sign_in_next`), so signing in lands there and not on Today.
        going = ui.sign_in_next(request.url.path, request.query_params.multi_items(), request.query_params.get("next"))
        return ui.sign_in_page(chrome=saved_chrome(request), setup=setup, error=ui.SAID.get(request.query_params.get("said", "")), next_path=going)

    @app.get("/app", response_class=HTMLResponse)
    def mission_control(request: Request) -> Response:
        return HTMLResponse(_shell_or_sign_in(request), headers=APP_CACHE_HEADERS)

    @app.get("/setup")
    def setup_address(request: Request) -> RedirectResponse:
        """`/setup` is what a person types for the first-run steps. It was the API's JSON 404; it goes to `/app/welcome` for a signed-in caller, and to `/app` (the form
        that makes the account, or the sign-in) for anyone else."""
        return RedirectResponse("/app/welcome" if _unlocked(request) else "/app", status_code=302)

    # `/app/session` is gone: it traded the API token (pasted, or in a one-use grant) for the
    # session cookie. `POST /api/v1/login` is where the password is spent, and a second way in that
    # took the bearer would be the credential this design stops handing out, through another door.

    # The static mount is registered BEFORE the catch-all, because Starlette matches in order and a
    # catch-all that swallowed /app/static/app.js would serve the shell as JavaScript: a blank page
    # whose only symptom is a syntax error in a console nobody has open.
    app.mount("/app/static", ui.static_files(), name="ui-static")

    @app.get("/app/{path:path}", response_class=HTMLResponse)
    def mission_control_deep(request: Request, path: str) -> Response:
        """Every route under /app returns the same shell and the browser's router mounts the
        view, so a reload on any view is not a 404."""
        del path
        return HTMLResponse(_shell_or_sign_in(request), headers=APP_CACHE_HEADERS)

    return app


app = None  # built lazily by `openassist serve`; importing this module must not touch the DB


def sign_in_line(bind: str, port: int) -> str:
    """The startup banner's way in: a URL and nothing else. IT CARRIES NO CREDENTIAL, which is
    why it is unconditional: startup output lands in the container log
    (`docker compose logs console`), where a printed key would be appended on every restart."""
    return f"  sign in  http://{bind}:{port}/app"


#: True for the life of `serve()`. NOTHING READS IT NOW but
#: `tests/scheduler/test_run_now_isolation.py`, which pins that `serve()` clears it. It is the
#: flag a primitive that would repoint OPENASSIST_DB / OPENASSIST_API_TOKEN / the brain and audit
#: directories by mutating `os.environ` must check, and refuse on: every request handler
#: re-reads those per request, so doing it in this process 401s the owner out of their own surface
#: and lands concurrent writes somewhere temporary. `queue.start_now` gets the work done as a
#: queued row the room's clock picks up.
SERVING = False


def serve(host: str | None = None, port: int = 8000, db: Path | str | None = None) -> None:
    """Serve the owner's real API; returns only when the server stops. `host=None` means whatever
    `resolve_bind` decides (`OPENASSIST_BIND_ADDR`, then loopback): a literal `"127.0.0.1"`
    default would win over that variable, and a container would bind its own loopback and answer
    nothing."""
    global SERVING
    SERVING = True
    try:
        _serve(host, port, db)
    finally:
        # Cleared on the way out, not left set: a module global that only goes one way is shared
        # state a test can leave for its neighbours, and a flag left set would tell every later
        # check in that process, an xdist worker's included, that a server is still serving.
        SERVING = False


def refill_the_model_lists_now() -> list[str]:
    """Ask every enrolled provider what it serves, once; returns the slugs it asked about. The
    lists are a cache; enrolment and approval fill it as they happen, and this is the one moment
    nobody is present for, so it declines to replace a full listing with an empty one.
    SYNCHRONOUS and returning what it did, so a test can drive it without joining a thread."""

    from core.inference.modelcache import refresh_models

    try:
        # `{slug: {"enrolled": bool, ...}}`, unwrapped by the accessor its readers share.
        held = hostd_client.providers_held(timeout=5.0)
    except Exception:                                                     # noqa: BLE001
        return []

    asked: list[str] = []
    for slug, row in (held or {}).items():
        # Only the enrolled: asking about a slug with no key just spends a refusal.
        if slug and isinstance(row, Mapping) and row.get("enrolled"):
            asked.append(str(slug))
            refresh_models(str(slug), timeout=10.0, keep_a_full_list=True)
    # AND THE MACHINE'S OWN DAEMON, which needs no key and so is never "enrolled".
    if LOCAL_PROVIDER_SLUG not in asked:
        asked.append(LOCAL_PROVIDER_SLUG)
        refresh_models(LOCAL_PROVIDER_SLUG, timeout=10.0, keep_a_full_list=True)
    return asked


def _refill_the_model_lists() -> None:
    """The above on a daemon thread: startup must not wait on a provider. In `_serve` rather than
    `create_app`, because a test builds apps constantly and none should reach a network."""
    threading.Thread(target=refill_the_model_lists_now, name="model-lists",
                     daemon=True).start()


def _serve(host: str | None, port: int, db: Path | str | None) -> None:
    from core.api import v1 as apiv1

    _refill_the_model_lists()
    bind = resolve_bind(host)
    print(f"  openassist  http://{bind}:{port}/app   (the app)")
    print(f"  api         http://{bind}:{port}/api/v1  ·  openai-compatible at /v1")
    print(f"  token       {apiv1.token_hint()}  (needed for anything that writes or spends)")
    # A LINK AND NOT A CREDENTIAL: the page carries no token, so the way in is the address.
    print(sign_in_line(bind, port))

    class _DrainsItsStreams(uvicorn.Server):
        """A server that tells its long-lived streams to let go BEFORE waiting for them: uvicorn
        closes the listening socket, waits `timeout_graceful_shutdown` for open connections, and
        only THEN runs the lifespan's shutdown, so a flag set there is set after the drain it
        exists to allow. Overriding `handle_exit` is the fix: it runs on the signal itself, before
        any of that."""

        openassist_app = None

        def handle_exit(self, sig, frame):
            # `call_soon_threadsafe`, not a bare `set()`: this runs inside a signal handler, and
            # waking an `asyncio.Event`'s waiters from there means resolving futures at an
            # arbitrary point between two bytecodes of whatever the loop was doing. The loop is
            # captured at lifespan startup; a missing loop falls back to setting it directly (a
            # server that never served has no stream to strand).
            state = getattr(self.openassist_app, "state", None)
            event = getattr(state, "shutting_down", None)
            loop = getattr(state, "loop", None)
            if event is not None:
                if loop is not None and not loop.is_closed():
                    loop.call_soon_threadsafe(event.set)
                else:
                    event.set()
            super().handle_exit(sig, frame)

    app = create_app(db, trusted_hosts=trusted_host_names(bind))
    app.state.bind = bind  # `account.private_link` reads it on the host
    config = uvicorn.Config(app, host=bind, port=port,
                log_level="warning",
                # NO CREDENTIAL TRAVELS IN A URL, so the access log is not what stands between a
                # raised log level and live keys in the container log; it stays off because a
                # log of every request the browser makes is noise, and the next credential that
                # travels in a query string should meet a log already off.
                access_log=False, proxy_headers=False,
                # WITHOUT THIS, A STOP HANGS UNTIL DOCKER KILLS THE CONTAINER: uvicorn waits
                # indefinitely for open connections to drain, and the main connection is
                # `/events/stream`, an SSE stream that never ends, so on shutdown it closes the
                # LISTENING socket and then waits forever: alive, holding the owner's tab,
                # refusing every new connection. Five seconds is longer than any real request
                # here and shorter than the console's `stop_grace_period` (15s,
                # `docker-compose.yml`), so uvicorn exits by itself before Docker has to SIGKILL
                # it. It is a BACKSTOP: the streams let go on the signal, so the drain completes
                # in milliseconds.
                timeout_graceful_shutdown=5)
    server = _DrainsItsStreams(config)
    server.openassist_app = app
    # ITS OWN ROUTE ANSWERING, whatever its `status` says: `degraded` is the sentinel or the vault being silent, and a console restarted for that would lose its runs for nothing.
    watchdog.start("console", watchdog.http_ok(watchdog.probe_host(bind), port, "/api/v1/health"))
    server.run(sockets=hops.attach(config, "console", tcp=True))

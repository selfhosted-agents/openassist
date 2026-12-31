"""`/v1/anthropic/{path}` and `/v1/openai/{slug}/{path}`: a provider's own API with hostd's key on it.

Core points a provider SDK's `base_url` here with the turn's capability as its bearer. A route checks the
capability, takes the key out of the vault for one request, sends the call to the admitted endpoint and hands
the answer back unread. The capability is never forwarded and the key never returned: only `PASSED` and
`OPENAI_PASSED` headers leave, and the key header is set here (none for a keyless provider such as Ollama).
The OpenAI SDK's `base_url` is `/v1/openai/{slug}`, so a path is relative to the admitted endpoint.

The ledger is this module's: a reservation is made before anything is sent (402 and nothing leaves on
refusal), its id travels back in `X-OA-Reservation`, and core settles it at `POST /v1/spend/settle`. A provider
error drops it; a broken, abandoned or unsettled stream keeps its estimate (the fail-safe side; the reserved
output cap covers thinking). No clock releases one; `hostd/restart.py` releases at start only those whose call
never reached a provider.

Only the paths in `PATHS`, `OPENAI_PATHS` and (Ollama's row alone) `OLLAMA_PATHS`. On-machine or declared-free
endpoints are not reserved for (`how_priced`). Every body and query is shape-checked first (`hostd/wire_shape.py`):
a field that would make the provider fetch or run something is a 400 naming it, on every endpoint, with nothing
reserved, recorded or sent. Every call is a CONNECT through the declared proxy, plain http too (`_Tunnel`), so a
streamed reply is not held back. Every call is recorded before it is sent (`hostd/forwards.py`); a row that cannot
be written is a 503. `X-OA-Span` is read here and never reaches a provider.
"""

from __future__ import annotations

import contextvars
import json
import logging
import math
import os
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, ClassVar

import anyio
import httpcore
import httpx
from fastapi import APIRouter, Body, Header, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from starlette.concurrency import run_in_threadpool

from core.config.compaction import CHARS_PER_TOKEN
from core.config.wire import FIRST_WORD_WAIT_CEILING_S, image_tokens_max
from core.config.roles import LOCAL_PROVIDER_SLUG
from core.cost.metering import estimate_cost
from core.inference import proxy_refusal
from core.security.admission import (PROVIDER_MOUNT, NotAdmitted, assert_endpoint_admitted, assert_model_is_priced,
                                     declared_free, on_machine_here, provider, remote_model)
from core.security.vault import LocalEncryptedStore, VaultAuditUnavailable, VaultError
from core.security.hoststore import StoreError
from core.util import redact
from core.util.fingerprint import sha256_hex

from hostd import chosen as chosen_mod
from hostd import proxylist as proxylist_mod
from hostd import forwards
from hostd import spend as spend_mod
from hostd import wire_shape

__all__ = ["RESERVATION_HEADER", "REFUSED_BY_HEADER", "GUARD_DOWN_HEADER", "NOT_SENT_HEADER", "UNREACHED_HEADER", "PROXY_DOWN_HEADER", "ProxyRefused",
           "build_router", "mount"]

_log = logging.getLogger(__name__)

SLUG = "anthropic"

#: What the Anthropic SDK may ask, `(method, path)`, and whether a call there is billed (and so reserved for).
PATHS = {("POST", "v1/messages"): True, ("POST", "v1/messages/count_tokens"): False, ("GET", "v1/models"): False}

#: The only request headers that leave. The caller's own `authorization` is the capability and `x-api-key`
#: is the vault's. Never `anthropic-beta`: a beta flag turns on provider-side tools and fetches the body check cannot see (rt-12).
PASSED = ("anthropic-version", "content-type")

OPENAI_WIRE = "openai-compat"

#: What an OpenAI-compatible provider may be asked, `(method, path)`, and whether a call there is billed. The path
#: is relative to the admitted endpoint, which carries its own `/v1`.
OPENAI_PATHS = {("POST", "chat/completions"): True, ("POST", "embeddings"): True, ("GET", "models"): False}

#: Ollama's native API, for the Ollama row only: `GET api/ps` lists loaded models with their context, which is
#: what a longer request is silently cut to. Never billed, relayed unread; the target drops `/v1` (`_native`).
OLLAMA_PATHS = frozenset({("GET", "api/ps")})

#: The only request headers that leave for an OpenAI-compatible provider; `Authorization` is the vault's, or absent.
OPENAI_PASSED = ("accept", "content-type")

#: The one OpenAI-compatible path that carries the owner's stored text rather than a prompt: it is admitted for an endpoint on this machine only.
EMBEDDINGS_PATH = "embeddings"

RESERVATION_HEADER = "X-OA-Reservation"
#: Set (to `hostd`) on every refusal hostd itself makes: a bad or lapsed bearer, the gate. A provider's own 401 or 403 relayed through
#: here never carries it, so `core/inference/sdk` can tell "the provider refused the key" from "the vault would not make the call".
REFUSED_BY_HEADER = "X-OA-Refused-By"
#: Set (to `1`) with `REFUSED_BY_HEADER` on the refusal hostd makes when the sentinel cannot be asked whether a turn's capability is live: the call was refused
#: because the guard is away, not because the capability was bad. `core/inference/sdk` reads it so a turn says so and no model is marked failing for it.
GUARD_DOWN_HEADER = "X-OA-Guard-Down"
#: Set (to `1`) on the 502 only when the call never left (no usable proxy, a connection never opened): any other send
#: failure may have been billed. `core/inference/sdk` records a call as not sent only on this word.
NOT_SENT_HEADER = "X-OA-Not-Sent"

#: Set on the 502 when the proxy refused the CONNECT (smokescreen's 407): `proxy_refused <host>:<port>` (`ProxyRefused`).
#: The body stays the sentence the agent quotes; only the console reads this, to tell the owner which host to add.
UNREACHED_HEADER = proxy_refusal.HEADER
#: Set (to `1`) on the 502 when the vault's proxy itself did not take the connection (down, or no usable one declared), which is not the model's server being down.
PROXY_DOWN_HEADER = proxy_refusal.DOWN_HEADER
#: Smokescreen's answer to a CONNECT its list does not allow (a host not listed, an address not allowed). A 502 from it is a name that did not resolve or a server that is down.
PROXY_REFUSED_STATUS = 407

#: The deployment's proxy for every provider call. Read here and not from `HTTPS_PROXY`, so an ambient proxy variable
#: is still not a destination for the key (`tests/jobs/test_no_proxy_is_honoured.py`).
PROXY_ENV = "OPENASSIST_EGRESS_PROXY"

CONNECT_TIMEOUT_S = 10.0
#: The longest answer to a CONNECT that is read; a proxy's reply is a status line and a few headers.
PROXY_HEAD_CAP_BYTES = 8192
#: A call that has not answered in this long is not going to; an unbounded wait holds a connection until hostd restarts.
DEFAULT_TIMEOUT_S = 120.0
READ_TIMEOUT_S = DEFAULT_TIMEOUT_S
#: How long the agent says it will wait, in seconds: a cold local model can read a long prompt for minutes. The agent's own
#: first-word deadline decides slowness (`core.inference.sdk.Deadline`), so hostd waits that long, clamped to
#: `[READ_TIMEOUT_S, MAX_WAIT_S]`. Never passed on.
WAIT_HEADER = "X-OA-Wait-S"
MAX_WAIT_S = FIRST_WORD_WAIT_CEILING_S       # the agent reads the same number (`core.config.wire`) and stops there too
#: Set once an agent has been said to ask past the ceiling: an older agent asks so on every call, and a line each would flood the log.
_CEILING_SAID = threading.Event()

#: What a billed call is reserved at when it names no output cap.
DEFAULT_MAX_TOKENS = 1024

#: The largest output cap a request may name, so a caller's `max_tokens` cannot inflate the reservation;
#: `_numeric`'s minimum stops a zero or negative cap pricing it at nothing.
MAX_OUTPUT_TOKENS_CAP = 100_000

#: Hop-by-hop headers (RFC 9110 7.6.1): meaningful for one connection only, so never relayed.
_HOP_BY_HOP = frozenset({"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te",
                         "trailer", "trailers", "transfer-encoding", "upgrade"})

#: Far above any real usage figure; it only keeps a typo from pricing a row at billions of dollars.
_MAX_TOKENS_REPORTED = 100_000_000


#: What the proxy answered to this call's CONNECT, `{"gate": int | None, "refused": ProxyRefused | None, "proxy_down": bool}`, set by `_send` around `client.send` and filled
#: by `_Tunnel`: a context variable, since the connection is made inside httpcore.
_CROSSING: contextvars.ContextVar[dict | None] = contextvars.ContextVar("hostd_forward_crossing", default=None)


@dataclass(frozen=True)
class ProxyRefused:
    """The vault's proxy refused the CONNECT to `host:port`: a stable code and the target, never the key, a header or the body of the call."""

    host: str
    port: int
    CODE: ClassVar[str] = proxy_refusal.CODE

    @classmethod
    def of(cls, target: str) -> ProxyRefused | None:
        host, _, port = target.rpartition(":")
        return cls(host, int(port)) if host and port.isdigit() else None

    def headers(self) -> dict[str, str]:
        return {UNREACHED_HEADER: f"{self.CODE} {self.host}:{self.port}"}


class _Tunnel(httpcore.AnyIOBackend):
    """Opens each connection as a CONNECT through the proxy, whatever the scheme (httpcore's own pool would forward
    plain http, and its tunnel always starts TLS). The pool then speaks TLS or not per the origin. `NO_PROXY` hosts are
    dialled directly."""

    def __init__(self, proxy: urllib.parse.SplitResult) -> None:
        self._proxy = proxy

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        if urllib.request.proxy_bypass_environment(host):
            return await super().connect_tcp(host, port, timeout, local_address, socket_options)
        try:
            stream = await super().connect_tcp(self._proxy.hostname, self._proxy.port, timeout, local_address,
                                               socket_options)
        except BaseException:
            if (crossing := _CROSSING.get()) is not None:
                crossing["proxy_down"] = True               # the proxy itself did not take the connection: not the model's server
            raise
        try:
            await self._connect(stream, f"{host}:{port}", CONNECT_TIMEOUT_S if timeout is None else timeout)
        except BaseException:
            with anyio.CancelScope(shield=True):         # a caller that gave up cancels this task
                await stream.aclose()
            raise
        return stream

    @staticmethod
    async def _connect(stream, target: str, timeout: float) -> None:
        """The CONNECT exchange, under one deadline and one size cap, so a slow or endless proxy head cannot hold the
        connection. Nothing has reached the provider yet, so every failure is a connect failure: 502, reservation dropped."""
        deadline = time.monotonic() + timeout

        def left() -> float:
            if (remaining := deadline - time.monotonic()) <= 0:
                raise httpcore.ConnectTimeout("the proxy did not answer the CONNECT in time")
            return remaining

        try:
            await stream.write(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode(), left())
            head = b""
            while not head.endswith(b"\r\n\r\n"):     # a byte at a time: whatever follows the head is the origin's
                if len(head) >= PROXY_HEAD_CAP_BYTES:
                    raise httpcore.ConnectError("the proxy's answer to the CONNECT has no end")
                byte = await stream.read(1, left())
                if not byte:
                    break
                head += byte
        except (httpcore.ReadTimeout, httpcore.WriteTimeout) as exc:
            raise httpcore.ConnectTimeout("the proxy did not answer the CONNECT in time") from exc
        except (httpcore.ReadError, httpcore.WriteError) as exc:
            raise httpcore.ConnectError("the proxy dropped the CONNECT") from exc
        code = head.split(b" ", 2)[1:2]
        if (crossing := _CROSSING.get()) is not None:
            crossing["gate"] = int(code[0]) if code and len(code[0]) == 3 and code[0].isdigit() else None
            crossing["refused"] = ProxyRefused.of(target) if crossing["gate"] == PROXY_REFUSED_STATUS else None
        if not (code and code[0].startswith(b"2")):
            raise httpcore.ProxyError(head.split(b"\r\n", 1)[0].decode("latin-1") or "the proxy closed the connection")


def _transport() -> httpx.AsyncHTTPTransport:
    """Direct when no proxy is declared (a host process outside compose); otherwise every connection tunnels. A value
    that is not an http URL with a host and a port raises rather than sending the call, and the key in it, unproxied."""
    tls = httpx.create_ssl_context()
    transport = httpx.AsyncHTTPTransport(verify=tls)
    raw = os.environ.get(PROXY_ENV, "").strip()
    if not raw:
        return transport
    proxy = urllib.parse.urlsplit(raw)
    try:
        port = proxy.port          # `urlsplit` raises on a bad port only when it is read
    except ValueError:
        port = None
    if proxy.scheme != "http" or not proxy.hostname or not port:
        raise ValueError(f"{PROXY_ENV} must be an http URL with a host and a port")
    # httpx keeps its pool in a private attribute and has no hook for a network backend; swapping it is the way
    # `core/util/hops.py` does it too, and a release that moves it must fail here, not send unproxied.
    if not hasattr(transport, "_pool"):
        raise RuntimeError("httpx no longer keeps its pool at AsyncHTTPTransport._pool; refusing to send unproxied")
    transport._pool = httpcore.AsyncConnectionPool(ssl_context=tls, network_backend=_Tunnel(proxy))
    return transport


def _client() -> httpx.AsyncClient:
    """The ambient proxy variables are not read (`trust_env=False`): the proxy is the declared one. Tests replace this."""
    return httpx.AsyncClient(transport=_transport(),
                             timeout=httpx.Timeout(READ_TIMEOUT_S, connect=CONNECT_TIMEOUT_S), trust_env=False)


def _numeric(body: dict, key: str, default, *, minimum: float | None = None,
             maximum: float | None = None, integer: bool = False):
    """One request field as a real, finite, in-range number, or a 400 naming the field; None for a JSON null.

    Never a bare `float()`: Python's `json` takes `NaN`/`Infinity`, and `estimate_cost` has no bounds, so a negative
    `max_tokens` would price a reservation below zero. `integer=True` refuses a fraction rather than truncating it.
    """
    raw = body.get(key, default)
    if raw is None:
        return None
    if isinstance(raw, bool):
        raise HTTPException(status_code=400, detail=f"{key!r} must be a number, not a boolean.")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail=f"{key!r} must be a number, not {raw!r}.") from None
    if not math.isfinite(value):
        raise HTTPException(status_code=400, detail=f"{key!r} must be a finite number, not {raw!r}.")
    if integer and value != int(value):
        raise HTTPException(status_code=400, detail=f"{key!r} must be a whole number, not {raw!r}.")
    if minimum is not None and value < minimum:
        raise HTTPException(status_code=400, detail=f"{key!r} must be at least {minimum}, not {raw!r}.")
    if maximum is not None and value > maximum:
        raise HTTPException(status_code=400, detail=f"{key!r} must be at most {maximum}, not {raw!r}.")
    return int(value) if integer else value


def _key_for(slug: str) -> str | None:
    """The provider's key, or None when it needs none. The only place in this process that reads a provider
    secret, into a local that lives for one request: nothing returns or logs it.

    No `data_root`: it would override `OPENASSIST_VAULT_DIR` inside the store; the vault's location is the environment's.
    """
    try:
        held = LocalEncryptedStore().get(PROVIDER_MOUNT, slug)
    except VaultAuditUnavailable:
        raise                                   # the log refused, not the credential
    except VaultError as exc:
        # A credential that will not decrypt is not a credential: saying so names the fix (enrol again).
        raise HTTPException(status_code=503, detail=str(exc)) from None
    return str((held or {}).get("key") or "") or None


def how_priced(slug: str, endpoint: str) -> str:
    """`on-machine`, `declared-free` or `book`: the branch of the admission gate this endpoint takes. The gate has
    already decided whether a price and a budget are required; this names the branch it took."""
    if on_machine_here(slug, endpoint):
        return "on-machine"
    return "declared-free" if declared_free(slug, endpoint) else "book"


def _relayed(headers: httpx.Headers, *, drop: tuple[str, ...] = ()) -> dict[str, str]:
    """A provider's headers for the caller, minus the connection's own and hostd's own words (`REFUSED_BY_HEADER`, `NOT_SENT_HEADER`, `UNREACHED_HEADER`, `PROXY_DOWN_HEADER`): a provider cannot speak as hostd."""
    return {name: value for name, value in headers.items()
            if name.lower() not in _HOP_BY_HOP and name.lower() not in drop
            and name.lower() not in (REFUSED_BY_HEADER.lower(), NOT_SENT_HEADER.lower(), UNREACHED_HEADER.lower(), PROXY_DOWN_HEADER.lower())}


def _holder(authorization: str | None) -> str:
    """Who may settle a reservation: a SHA-256 of the bearer that made it, so the ledger never holds a capability.
    The bearer is read as `authorize` reads it, so one capability is one holder however the header is spelled."""
    supplied = authorization[7:].strip() if authorization and authorization.lower().startswith("bearer ") else ""
    return sha256_hex(supplied)


def _discard(reservation: int | None) -> None:
    """Drop a reservation for a call that was not billed. Isolated: a ledger failure must not change the
    answer, and the row left behind is an over-count, the safe direction for a ceiling."""
    if reservation is None:
        return
    try:
        conn = spend_mod.connect()
        try:
            spend_mod.discard(conn, reservation)
        finally:
            conn.close()
    except Exception as exc:                                              # noqa: BLE001
        _log.error("forward: discarding reservation %s failed: %s", reservation, exc)


def _admitted(slug: str, *, local_only: bool = False) -> tuple[str | None, str]:
    """`(key, endpoint)` once the gate admits the endpoint. The key is None for a provider that holds none. `local_only` refuses an endpoint that is not on this machine, whatever the
    provider's name says: an owner may approve a LAN Ollama as `ollama-local`'s endpoint, and an embedding is their text in another form."""
    key = _key_for(slug)
    try:
        _row, endpoint = assert_endpoint_admitted(slug, base_url=None, local_only=local_only,
                                                  enrolled=key is not None)
    except NotAdmitted as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None
    # A CARD APPROVED SINCE THE LAST CALL puts its host on the proxy's copy here (`hostd/proxylist.py`), and the call waits for the proxy to take it up.
    try:
        if proxylist_mod.reconcile():
            time.sleep(proxylist_mod.SETTLE_S)
    except (OSError, ValueError, StoreError) as exc:
        _log.error("forward: the vault's proxy list could not be brought up to date (%s); the call goes on the list the proxy holds", exc)
    return key, endpoint


def _span_of(request: Request) -> None:
    """Read the agent's `X-OA-Span` into `request.state.span`: `''` when it sent none, a 400 when it sent something that is
    not a 32-hex id. After `authorize`, so a caller with no bearer learns nothing about the header."""
    raw = request.headers.get(forwards.SPAN_HEADER)
    if raw is not None and not forwards.valid_span(raw):
        raise HTTPException(status_code=400, detail=f"{forwards.SPAN_HEADER} must be a 32-character lowercase hex id.")
    request.state.span = raw or ""


def _wait_of(request: Request) -> None:
    """Read the agent's `X-OA-Wait-S` into `request.state.wait`: the read timeout this call is sent with, or None for the client's own (an absent header, or one no longer than the default).
    A 400 for something that is not a positive finite number of seconds. After `authorize`, so a caller with no bearer learns nothing about the header."""
    raw = request.headers.get(WAIT_HEADER)
    wait = None
    if raw is not None:
        try:
            wait = float(raw)
        except ValueError:
            wait = None
        if wait is None or not math.isfinite(wait) or wait <= 0:
            raise HTTPException(status_code=400, detail=f"{WAIT_HEADER} must be a positive number of seconds.")
    if wait is not None and wait > MAX_WAIT_S and not _CEILING_SAID.is_set():
        _CEILING_SAID.set()
        _log.warning("forward: an agent asked to wait %.0f s on a provider; held to %.0f s (an agent on this release never asks for more; said once)", wait, MAX_WAIT_S)
    request.state.wait = min(wait, MAX_WAIT_S) if wait is not None and wait > READ_TIMEOUT_S else None


def _admit(authorize, request: Request, authorization: str | None, path: str) -> tuple[str, str]:
    """`(key, endpoint)`, or the refusal. One thread, so the vault's audit row names the caller `authorize` set."""
    authorize(request, authorization)
    _span_of(request)
    _wait_of(request)
    if (request.method, path) not in PATHS:
        raise HTTPException(status_code=404, detail=f"{request.method} {path!r} is not a call this route forwards.")
    key, endpoint = _admitted(SLUG)
    if key is None:
        raise HTTPException(status_code=403, detail=f"no key is enrolled for {SLUG!r}.")
    return key, endpoint


def _admit_openai(authorize, request: Request, authorization: str | None, slug: str,
                  path: str) -> tuple[str | None, str]:
    """As `_admit`, for a catalog row on the OpenAI-compatible wire. The slug is checked against the catalog, never
    taken as a host: where the call goes is the admitted endpoint."""
    authorize(request, authorization)
    _span_of(request)
    _wait_of(request)
    row = provider(slug)
    if row is None or row.get("wire") != OPENAI_WIRE:
        raise HTTPException(status_code=404, detail=f"{slug!r} is not an OpenAI-compatible provider.")
    ollama = slug == LOCAL_PROVIDER_SLUG and (request.method, path) in OLLAMA_PATHS
    if (request.method, path) not in OPENAI_PATHS and not ollama:
        raise HTTPException(status_code=404, detail=f"{request.method} {path!r} is not a call this route forwards.")
    return _admitted(slug, local_only=path == EMBEDDINGS_PATH)


def _model_in(raw: bytes) -> tuple[dict, str]:
    """The JSON object a billed call sends and the model it names, or the 400."""
    try:
        body = json.loads(raw)
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="the request body must be a JSON object.")
    model = body.get("model")
    if not isinstance(model, str) or not model.strip():
        raise HTTPException(status_code=400, detail="'model' is required.")
    return body, model


def _shaped(wire: str, method: str, path: str, raw: bytes, query: str) -> None:
    """The body's and the query's shape, or the 400 naming the refused field (`wire_shape`). Never the body or a value from it, in the answer or
    the log. The bytes checked are the bytes relayed: `wire_shape` refuses what two parsers could read two ways."""
    try:
        wire_shape.check(wire, method, path, raw, query)
    except wire_shape.Refused as exc:
        _log.warning("forward: refused a %s request to %s by its shape at %s", wire, path, exc.field)
        raise HTTPException(status_code=400, detail=str(exc), headers={REFUSED_BY_HEADER: "hostd"}) from None


#: The agent's word for which role made a call and whether `auto` picked its model (`core.inference.sdk.PICK_HEADER`). A LABEL ONLY: `_bound`
#: counts the call under it, cleaned and capped (`chosen.said_role`), and it never makes a call chosen. Never forwarded (on neither `PASSED` list).
PICK_HEADER = "X-OA-Pick"


#: Where the owner chooses a model, named in the refusal.
CHOOSE_WHERE = "Settings → Models"


def _bound(slug: str, method: str, raw: bytes, request: Request) -> None:
    """Count whether the model this call names is one the owner chose (`hostd/chosen.py`, rt-75), and refuse it before any reservation
    when refusing is on and a turn's capability names a pair not chosen or no model: 403 `model_not_chosen`. The standing bearer is counted,
    never refused. A count that fails costs no call: an unreadable record reads as off."""
    if method != "POST":
        return
    try:
        body = json.loads(raw)
    except ValueError:
        return
    model = body.get("model") if isinstance(body, dict) else None
    model = model if isinstance(model, str) and model.strip() else None
    try:
        outcome = chosen_mod.observe(slug, model, said=request.headers.get(PICK_HEADER, ""),
                                     bearer="full" if _terms_of(request) is None else "turn")
    except Exception as exc:                                              # noqa: BLE001 - a count that fails never costs the call
        _log.error("forward %s: the chosen-models count failed: %s", slug, type(exc).__name__)
        return
    if outcome == chosen_mod.REFUSED:
        raise HTTPException(status_code=403, headers={REFUSED_BY_HEADER: "hostd"}, detail={
            "error": "model_not_chosen", "provider": slug, "model": (model or "")[:80], "where": CHOOSE_WHERE})


def _terms_of(request: Request) -> spend_mod.RunTerms | None:
    """What the gateway said about the capability that opened this request (`authorize` set it), or None for the standing bearer, which belongs to no run."""
    return getattr(request.state, "run_terms", None)


def _hold(slug: str, model: str, raw: bytes, body: dict, max_tokens: int, holder: str, terms: spend_mod.RunTerms | None = None) -> int:
    """The reservation for a billed call, or the refusal (403 for a model with no price, 402 for no headroom).

    The input is estimated from the whole body, so it errs high: settling lowers it, never raises it. An image counts as
    `image_tokens_max(model)`, not as its base64, which would reserve a phone photo at a million tokens.
    """
    try:
        assert_model_is_priced(model)
    except NotAdmitted as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None
    images, image_chars = wire_shape.images_in(body)
    tokens_in = (len(raw) - image_chars) // CHARS_PER_TOKEN + images * image_tokens_max(model)
    conn = spend_mod.connect()
    try:
        row_id, refusal = spend_mod.reserve(
            conn, slug=slug, model=model, tokens_in=tokens_in, tokens_out=max_tokens,
            estimated_cost_usd=estimate_cost(model, tokens_in, max_tokens) or 0.0, holder=holder, terms=terms)
    finally:
        conn.close()
    if row_id is None:
        raise HTTPException(status_code=402, detail=refusal)
    return row_id


def _reserve(method: str, path: str, raw: bytes, holder: str, terms: spend_mod.RunTerms | None = None) -> int | None:
    """The reservation for a billed Anthropic call, or None for one that costs nothing. A run that stays on this machine sends nothing here, billed or not:
    `count_tokens` carries the whole prompt too."""
    if method == "POST" and spend_mod.keeps_local(terms):
        raise HTTPException(status_code=402, detail=spend_mod.stays_on_this_machine(SLUG))
    if not PATHS[(method, path)]:
        return None
    body, model = _model_in(raw)
    max_tokens = (_numeric(body, "max_tokens", DEFAULT_MAX_TOKENS, minimum=1,
                           maximum=MAX_OUTPUT_TOKENS_CAP, integer=True) or DEFAULT_MAX_TOKENS)
    return _hold(SLUG, model, raw, body, max_tokens, holder, terms)


def _reserve_openai(slug: str, endpoint: str, method: str, path: str, raw: bytes, holder: str,
                    terms: spend_mod.RunTerms | None = None) -> int | None:
    """The reservation for a billed OpenAI-compatible call. None for a call that costs nothing, and for any call to
    an endpoint on this machine or declared free: those are not priced, so their model need not be.

    A $0 budget is a task that stays on this machine, so it is refused (402) at a declared-free endpoint too:
    free is the price, not the place. Embeddings answer no tokens. A chat call is reserved at the output cap it
    names, or at the largest cap this ledger allows.
    """
    if not OPENAI_PATHS.get((method, path)):
        return None
    priced = how_priced(slug, endpoint)
    if priced == "declared-free" and spend_mod.keeps_local(terms):
        raise HTTPException(status_code=402, detail=spend_mod.stays_on_this_machine(slug))
    # THE MODEL TOO, NOT ONLY THE ENDPOINT: an on-machine Ollama relays a `-cloud` model to its own cloud, so a run held here is refused it.
    if spend_mod.keeps_local(terms) and remote_model(named := _model_in(raw)[1]):
        raise HTTPException(status_code=402, detail=spend_mod.stays_on_this_machine(f"{slug}/{named}"))
    if priced != "book":
        return None
    body, model = _model_in(raw)
    max_tokens = 0
    if path != "embeddings":
        named = (_numeric(body, field, None, minimum=1, maximum=MAX_OUTPUT_TOKENS_CAP, integer=True)
                 for field in ("max_completion_tokens", "max_tokens"))
        max_tokens = next((cap for cap in named if cap is not None), MAX_OUTPUT_TOKENS_CAP)
    return _hold(slug, model, raw, body, max_tokens, holder, terms)


def _record(request: Request, slug: str, path: str, reservation: int | None) -> forwards.Open:
    """The forward's row, written before anything is sent. A ledger that will not take it refuses the call (503, tagged as
    hostd's own) and drops the reservation: a call that left off the record is a key on the wire nobody can account for."""
    try:
        return forwards.begin(trace=getattr(request.state, "trace_id", ""), span=request.state.span, slug=slug, path=path,
                              reservation=reservation)
    except forwards.ForwardRecordUnavailable as exc:
        _discard(reservation)
        _log.error("forward %s: %s", slug, exc)
        raise HTTPException(status_code=503, detail="forward-record-unavailable") from None


async def _relay(upstream: httpx.Response, client: httpx.AsyncClient, row: forwards.Open):
    """The body as the provider sent it. Closing is shielded: a caller that disconnects cancels this task, and
    an unshielded await would raise again before the upstream connection was released. The row's end is whenever
    this stops, a caller that left included."""
    try:
        async for chunk in upstream.aiter_raw():
            yield chunk
    finally:
        with anyio.CancelScope(shield=True):
            await upstream.aclose()
            await client.aclose()
            await run_in_threadpool(forwards.ended, row)


#: How often the route asks whether the caller is still there while it waits for the provider's first byte.
HANGUP_POLL_S = 0.25


async def _head_unless_hung_up(client: httpx.AsyncClient, built: httpx.Request, request: Request) -> httpx.Response | None:
    """The provider's response head, or None when the caller hung up first.

    A provider may answer nothing until it is done, so the caller is watched while the send is awaited and the send
    cancelled when it leaves: an agent stopped by the owner must not leave the provider call running. Send errors are raised as is."""
    result: dict = {}
    async with anyio.create_task_group() as group:
        async def send() -> None:
            try:
                result["head"] = await client.send(built, stream=True)
            except httpx.HTTPError as exc:
                result["error"] = exc
            finally:
                group.cancel_scope.cancel()

        async def watch() -> None:
            while not await request.is_disconnected():
                await anyio.sleep(HANGUP_POLL_S)
            group.cancel_scope.cancel()

        group.start_soon(send)
        group.start_soon(watch)
    if "error" in result:
        raise result["error"]
    return result.get("head")


async def _send(name: str, request: Request, url: str, headers: dict[str, str], raw: bytes,
                secret: str | None, reservation: int | None, row: forwards.Open) -> Response:
    """Send the call and hand the answer back unread; `secret` is the key to strike from a rejection."""
    # `identity`: the body is relayed as sent, and the error path below can only scrub what is not compressed.
    headers = {**headers, "accept-encoding": "identity"}
    try:
        client = _client()
    except (ValueError, RuntimeError) as exc:     # no usable proxy: nothing was sent, and nothing will be unproxied
        await run_in_threadpool(_discard, reservation)
        await run_in_threadpool(forwards.unreached, row, gate=None)
        _log.error("forward %s: %s", name, exc)
        raise HTTPException(status_code=502, detail=f"{name} could not be reached.",
                            headers={NOT_SENT_HEADER: "1", PROXY_DOWN_HEADER: "1"}) from None
    crossing: dict = {"gate": None, "refused": None, "proxy_down": False}
    marked = _CROSSING.set(crossing)
    try:
        wait = getattr(request.state, "wait", None)
        built = client.build_request(request.method, url, headers=headers, content=raw,
                                     **({"timeout": httpx.Timeout(wait, connect=CONNECT_TIMEOUT_S)} if wait else {}))
        upstream = await _head_unless_hung_up(client, built, request)
    except httpx.HTTPError as exc:
        await client.aclose()
        # A connection that never opened (or a proxy that refused the host) sent nothing; any other failure
        # may have been billed.
        never_left = isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.ProxyError))
        if never_left:
            await run_in_threadpool(_discard, reservation)
        await run_in_threadpool(forwards.unreached, row, gate=crossing["gate"])
        _log.error("forward %s: %s", name, redact.redact(f"{type(exc).__name__}: {exc}", headers))
        refused = crossing["refused"].headers() if never_left and crossing["refused"] else {}
        down = {PROXY_DOWN_HEADER: "1"} if never_left and crossing["proxy_down"] else {}
        raise HTTPException(status_code=502, detail=f"{name} could not be reached.",
                            headers={NOT_SENT_HEADER: "1", **refused, **down} if never_left else None) from None
    finally:
        _CROSSING.reset(marked)
    if upstream is None:
        # THE CALLER HUNG UP BEFORE THE PROVIDER ANSWERED (the owner's Stop): the call to the provider is cancelled and closed, and the row ends with no status, which reads as
        # "outcome unrecorded". The reservation is NOT dropped: the request went out and the provider may bill it, so it keeps its estimate, as a stream cut mid-way does.
        with anyio.CancelScope(shield=True):
            await client.aclose()
            await run_in_threadpool(forwards.ended, row)
        _log.info("forward %s: the caller hung up before the provider answered; the call to the provider was closed", name)
        return Response(status_code=499)
    await run_in_threadpool(forwards.answered, row, gate=crossing["gate"], status=upstream.status_code)

    if upstream.status_code >= 400:
        # Small and not billed. Read whole so the key can be struck from it: a provider that echoed
        # request headers on a rejection would otherwise hand the key to the caller.
        body = await upstream.aread()
        await upstream.aclose()
        await client.aclose()
        await run_in_threadpool(_discard, reservation)
        await run_in_threadpool(forwards.ended, row)
        if secret:
            body = body.replace(secret.encode(), redact.PLACEHOLDER.encode())
        return Response(body, status_code=upstream.status_code,
                        headers=_relayed(upstream.headers, drop=("content-length", "content-encoding")))

    reply = _relayed(upstream.headers)
    if reservation is not None:
        reply[RESERVATION_HEADER] = str(reservation)
    return StreamingResponse(_relay(upstream, client, row), status_code=upstream.status_code, headers=reply)


def _target(endpoint: str, path: str, request: Request) -> str:
    return f"{endpoint.rstrip('/')}/{path}" + (f"?{request.url.query}" if request.url.query else "")


def _native(endpoint: str, method: str, path: str) -> str:
    """The endpoint a call is made against: Ollama's own API is beside its `/v1`, not under it."""
    base = endpoint.rstrip("/")
    return base.removesuffix("/v1") if (method, path) in OLLAMA_PATHS else base


def build_router(authorize) -> APIRouter:
    router = APIRouter()

    @router.get("/v1/anthropic/{path:path}")
    @router.post("/v1/anthropic/{path:path}")
    async def forward(path: str, request: Request, authorization: str | None = Header(default=None)):
        """**`async`**, because the body is relayed as it arrives; every blocking step (the capability check, the
        vault, the ledger) runs on a worker thread."""
        key, endpoint = await run_in_threadpool(_admit, authorize, request, authorization, path)
        raw = await request.body()
        await run_in_threadpool(_shaped, wire_shape.ANTHROPIC, request.method, path, raw, request.url.query)
        await run_in_threadpool(_bound, SLUG, request.method, raw, request)
        reservation = await run_in_threadpool(_reserve, request.method, path, raw, _holder(authorization), _terms_of(request))
        row = await run_in_threadpool(_record, request, SLUG, path, reservation)

        headers = {name: request.headers[name] for name in PASSED if name in request.headers}
        headers["x-api-key"] = key
        return await _send("Anthropic", request, _target(endpoint, path, request), headers, raw, key, reservation, row)

    @router.get("/v1/openai/{slug}/{path:path}")
    @router.post("/v1/openai/{slug}/{path:path}")
    async def forward_openai(slug: str, path: str, request: Request,
                             authorization: str | None = Header(default=None)):
        """The OpenAI SDK's `base_url` for one OpenAI-compatible slug. **`async`**, for `forward`'s reason."""
        key, endpoint = await run_in_threadpool(_admit_openai, authorize, request, authorization, slug, path)
        raw = await request.body()
        await run_in_threadpool(_shaped, wire_shape.OPENAI, request.method, path, raw, request.url.query)
        await run_in_threadpool(_bound, slug, request.method, raw, request)
        reservation = await run_in_threadpool(_reserve_openai, slug, endpoint, request.method, path, raw,
                                              _holder(authorization), _terms_of(request))
        row = await run_in_threadpool(_record, request, slug, path, reservation)

        headers = {name: request.headers[name] for name in OPENAI_PASSED if name in request.headers}
        if key:
            headers["authorization"] = f"Bearer {key}"
        return await _send(slug, request, _target(_native(endpoint, request.method, path), path, request), headers, raw,
                           key, reservation, row)

    @router.post("/v1/spend/settle")
    def settle(request: Request, body: dict = Body(default={}),
               authorization: str | None = Header(default=None)) -> dict:
        """Turn a reservation into the usage the SDK reported. Only an open one, and only by the capability that
        made it: anything else is the same 404, so nothing settled can be rewritten and a probe learns nothing. The
        model is the one reserved for.

        The SDK's `input_tokens` excludes both cache figures and `spend.settle`'s `tokens_in` includes them, so the
        three are summed. Cache writes are priced at the 5-minute rate.
        """
        authorize(request, authorization)
        counts = {name: _numeric(body, name, 0, minimum=0, maximum=_MAX_TOKENS_REPORTED, integer=True)
                  for name in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")}
        for name, count in counts.items():
            if count is None:                       # `_numeric` passes an explicit null through
                raise HTTPException(status_code=400, detail=f"{name!r} must be a number, not null.")
        reservation = _numeric(body, "reservation", None, minimum=1, integer=True)
        if reservation is None:
            raise HTTPException(status_code=400, detail="'reservation' is required.")
        conn = spend_mod.connect()
        try:
            model = spend_mod.open_model(conn, reservation, _holder(authorization))
            if model is None:
                raise spend_mod.NotOpen(reservation)
            cost = spend_mod.settle(
                conn, reservation, model=model, estimated=False,
                tokens_in=counts["input_tokens"] + counts["cache_read_tokens"] + counts["cache_write_tokens"],
                tokens_out=counts["output_tokens"], cached_in=counts["cache_read_tokens"],
                cache_write=counts["cache_write_tokens"])
        except spend_mod.NotOpen:
            raise HTTPException(status_code=404, detail=f"no open reservation {reservation}.") from None
        finally:
            conn.close()
        return {"reservation": reservation, "cost_usd": cost}

    return router


def mount(app: Any, authorize) -> None:
    app.include_router(build_router(authorize))

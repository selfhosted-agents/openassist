"""Asking the gateway, from inside our own loop.

We own the local loop, so it calls `/authorize` directly: same policy, same audit log, same rule
ids. Fails closed: an unreachable gateway denies.

`_call()` is the one HTTP round trip to the sentinel for every module that asks it; `_post()` is
its fail-closed decode. Bodies and responses are `core.security.sentinel_wire` classes generated
from `gateway/api/v1/schema.json`: `_request_body()` is the one serialiser, `_decision_from_payload()`
the one decode. `execute()` and `Run` live in `core.security.gateway_execute` and are re-exported here.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from core import datadir
from core.security import capability as capability_mod
from core.security import posture as posture_mod
from core.security import sentinel_wire as wire
from core.util import hops, parkfiles

__all__ = ["Decision", "Effect", "Run", "authorize", "bearer_headers", "execute",
           "gateway_url", "redeem", "release_grants", "GatewayUnavailable", "NO_PROXY_OPENER",
           "G0_GATEWAY_ERROR", "G0_GATEWAY_UNREACHABLE", "G0_BAD_DECISION", "G0_NO_BEARER"]

DEFAULT_URL = "http://127.0.0.1:8788"

#: Every bearer-carrying call opens through this: an explicitly empty proxy map. A bare `urlopen`
#: reads `HTTPS_PROXY`/`HTTP_PROXY`/`ALL_PROXY`, an undeclared, unaudited destination for the bearer.
#: `HopHandler` stays: with OPENASSIST_HOP_DIR set the sentinel has only its socket, where the uid is checked.
NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), hops.HopHandler)

# Mirrors `gateway/api/v1/request.go`'s `DefaultTimeout`: the default `/execute` budget and the
# ceiling `Request.Budget` clamps to. One number on both sides.
EXECUTE_CEILING_S = 30.0

# Added to a caller's `timeout_s` for this process's read deadline on `/execute`: a socket timeout
# equal to the budget races the gateway's answer and reports a completed call as unreachable.
_EXECUTE_SOCKET_GRACE_S = 15.0

# Minted here, never by the gateway: nothing answered, or the answer could not be parsed.
# `rulewords.PLAIN_RULES` carries a sentence for each, so Audit never renders them as an unknown rule.
G0_GATEWAY_ERROR = "G0:gateway-error"
G0_GATEWAY_UNREACHABLE = "G0:gateway-unreachable"
G0_BAD_DECISION = "G0:bad-decision"
G0_NO_BEARER = "G0:no-bearer"  # authorize()/execute() refuse with this, never a bare `Bearer `
_NO_BEARER_REASON = ("no turn capability is in flight in this process, and the agent "
                     "holds no standing bearer")


class GatewayUnavailable(RuntimeError):
    """Surfaced only where a caller wants to distinguish 'denied' from 'no gateway'.
    `authorize()` itself never raises it — it returns a denial."""


class _GatewayError(Exception):
    """This process could not turn an HTTP round trip into a `Response`: no connection, or a body
    that was not JSON. Carries the rule id and sentence a denial is minted from.

    Not raised for an ordinary refusal: a non-200 with a real `Response` body (`bad-method`,
    `unauthenticated`, ...) is a decision `_post()` returns like any other.
    """

    def __init__(self, rule: str, reason: str) -> None:
        super().__init__(reason)
        self.rule = rule
        self.reason = reason


#: One thing a call will do (`gateway/api/v1/effect.go`), as the schema generates it: every field
#: the Go zero value when an older sentinel leaves it out.
Effect = wire.Effect

#: The `Response` keys a `Decision` is read from, beside the raw verdict, rule, reason, posture and
#: `parked`. Only these are decoded, so a field only `Run` reads cannot refuse an `/authorize` answer.
_DECISION_KEYS = ("ticket", "exec_ticket", "mutating", "host", "path", "version", "hold_id", "effects")


#: A task occurrence's trace id begins with this (`gateway/internal/policy/parks.go`, `TaskLegPrefix`): the console names it, the sentinel
#: mints a task's capability only for a trace so named, and a tap on such a trace is for a parked call and nothing else. Defined in
#: `core.util.parkfiles`, where `core.db` can reach it.
TASK_LEG_PREFIX = parkfiles.TASK_LEG_PREFIX


@dataclass(frozen=True)
class Decision:
    decision: str  # allow | deny | need_approval
    rule: str
    reason: str
    #: A one-shot permission for one call the gateway decides and does not perform (a room start),
    #: redeemed by the process that holds the room's secrets. Empty otherwise.
    ticket: str = ""
    exec_ticket: str = ""  #: the runner's own signed permission (L2); distinct from `ticket`
    #: An allowed call that changed something on this machine (`Decision.Mutating`). Carries no authority.
    mutating: bool = False
    #: What this decision was ABOUT, from the effects the rules were given — empty when the
    #: call named nothing the rules could resolve to a host or a path.
    host: str = ""
    path: str = ""
    #: The wire contract version (`request.go`'s `Version`): tells an old gateway from an empty field.
    version: int = 0
    #: What the gateway understood the call to do — the answer to "why", in the rules' own
    #: terms. Empty for a gateway build that predates `Effects`, not for a call with none.
    effects: tuple[Effect, ...] = ()
    #: The pause the gateway recorded, on a `need_approval`. Spending the approval on `/execute`
    #: needs a hold the sentinel held; an id and fingerprint this side could mint are not enough.
    hold_id: str = ""
    #: The sentinel's posture (`Posture` in `request.go`) as two flags: the run or its session has read
    #: the memory folder / anything else its taint rule counts. Both False when absent (read `posture`
    #: for "unknown"). They feed the run row's flags (`core.security.posture`), which nothing enforces.
    posture_memory: bool = False
    posture_internet: bool = False
    #: The chat holds the private posture (`Posture.private`): the page reader keeps a page and its question on this machine. FAILS CLOSED:
    #: only a literal false clears it, so an answer that carries no posture, or a sentinel that does not send it, reads as private.
    posture_private: bool = True
    #: The same as one object with the session's reads joined, what the memory rule reads. None (unknown)
    #: reads as tainted (`posture.parse`).
    posture: posture_mod.Posture | None = None
    #: A `need_approval` the sentinel filed as a morning card (`gateway/internal/policy/parks.go`): the call
    #: has not happened and the run carries on. Only a literal true counts.
    parked: bool = False
    #: What an "Allow for this chat" on this card would write (`policy/classgrants.go`): the mode-controlled case, and the command
    #: prefixes the sentinel's parser read. Words for the card only: the sentinel works the grant out again from the call when the tap is spent.
    chat_class: str = ""
    chat_prefixes: tuple[str, ...] = ()

    @property
    def allowed(self) -> bool:
        return self.decision == "allow"

    @property
    def needs_approval(self) -> bool:
        return self.decision == "need_approval"


def _decision_from_payload(payload: dict) -> Decision:
    """`_decoded_decision`, or a denial when the payload cannot be read: this never raises, so a
    garbled field is a refusal the loop records and not a crash."""
    try:
        return _decoded_decision(payload)
    except (AttributeError, TypeError, ValueError) as exc:
        return Decision("deny", G0_BAD_DECISION, f"unreadable decision ({type(exc).__name__})")


def _decoded_decision(payload: dict) -> Decision:
    """Every `Decision` field this build understands, decoded once for `authorize()` and `execute()`.

    An unrecognised `decision` is `G0_BAD_DECISION`, never a guess among the three verdicts.
    """
    decision = str(payload.get("decision", "")).lower()
    if decision not in {"allow", "deny", "need_approval"}:
        return Decision("deny", G0_BAD_DECISION, f"unrecognised decision {decision!r}")
    # TWO READINGS OF ONE FIELD. The run row's flags raise only on a literal true, as they always
    # have; `posture` is what the memory rule reads, so a flag that is not a literal false is set.
    raw = payload.get("posture")
    raw = raw if isinstance(raw, dict) else {}
    answer = wire.decode(wire.Response, payload, keys=_DECISION_KEYS)
    return Decision(
        decision,
        str(payload.get("rule", "?")),
        str(payload.get("reason", "")),
        ticket=answer.ticket, exec_ticket=answer.exec_ticket, mutating=answer.mutating,
        host=answer.host, path=answer.path, version=answer.version, hold_id=answer.hold_id,
        posture_memory=raw.get("memory") is True,
        posture_internet=raw.get("internet") is True,
        posture_private=raw.get("private") is not False,
        posture=posture_mod.parse(payload.get("posture")),
        effects=answer.effects,
        parked=decision == "need_approval" and payload.get("parked") is True,
        chat_class=str(payload.get("chat_class") or "") if decision == "need_approval" else "",
        chat_prefixes=tuple(str(p) for p in (payload.get("chat_prefixes") or ()) if isinstance(p, str)) if decision == "need_approval" else (),
    )


def _standing_bearer() -> str:
    """This instance's gateway token, ignoring any capability in flight: the injected value first, then
    the file `childprocs.ensure_gateway_token` mints on the host. Every trusted-only route (`/reload`,
    `/grants/release`, `/redeem`, `turn.py`'s calls but `/turns/child`) uses this. Empty when neither
    exists: the guard then refuses."""
    injected = os.environ.get("OPENASSIST_GATEWAY_TOKEN", "").strip()
    if injected:
        return injected
    path = Path(os.environ.get("OPENASSIST_GATEWAY_TOKEN_FILE", str(datadir.data_root() / "gateway_token")))
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _bearer() -> str:
    """The current turn's capability if one is in flight, else the standing one, else `""` (`G0_NO_BEARER`).
    Only for `/authorize`, `/execute` and `/exec/outcome`; every other route uses `_standing_bearer()`."""
    return capability_mod.current() or _standing_bearer()


def bearer_headers() -> dict[str, str]:
    """The Authorization header for a trusted-only diagnostic (`/healthz`), or nothing when
    no token exists. Always the standing bearer, never a turn's own capability."""
    token = _standing_bearer()
    return {"Authorization": f"Bearer {token}"} if token else {}


def gateway_url() -> str:
    return os.environ.get("OPENASSIST_GATEWAY_URL", DEFAULT_URL).rstrip("/")


def _request_body(
    *,
    trace_id: str,
    span_id: str,
    ns: str,
    tool: str,
    tool_input: dict,
    session_id: str = "",
    cwd: str = "",
    declared_tools: Sequence[str] | None = None,
    approval_id: str = "",
    approved_tool: str = "",
    approved_digest: str = "",
    approved_sha256: str = "",
    approval_mac: str = "",
    approval_decided_at: str = "",
    approval_scope: str = "",
    unattended: bool = False,
    influenced_by: Sequence[str] | None = None,
    timeout_s: float = 0.0,
    parent_trace_id: str = "",
    parent_span_id: str = "",
    depth: int = 0,
    runner_boot: str = "",
) -> dict:
    """The one shape `/authorize` and `/execute` take (`request.go`'s `Request`).
    `test_one_serializer_writes_the_gateways_wire_contract` holds the tree to this one copy.

    `declared_tools=None` omits the key and `[]` sends an empty list: no narrowing versus nothing
    allowed. The `approved_*`/`approval_id` fields, `unattended` and `timeout_s` are omitted when
    falsy, matching `omitempty`. `unattended=False` is the default because the gateway can only turn
    a pause into a deny with it. `parent_trace_id`, `parent_span_id` and `depth` mark a background
    task's call and are omitted at zero; the gateway refuses a `spawn` from a call naming a parent and
    admits a task's web read under the grant tapped on its spawn. `runner_boot` (for `bash` only)
    binds the exec ticket to the runner that will verify it.
    """
    signed = bool(approval_mac and approval_decided_at)
    return wire.encode(wire.Request(
        trace_id=trace_id, span_id=span_id, ns=ns, tool=tool, tool_input=tool_input,
        tool_use_id=span_id, session_id=session_id, cwd=cwd,
        declared_tools=None if declared_tools is None else list(declared_tools),
        approval_id=approval_id or None, approved_tool=approved_tool or None,
        approved_digest=approved_digest or None, approved_sha256=approved_sha256 or None,
        approval_mac=approval_mac if signed else None,
        approval_decided_at=approval_decided_at if signed else None,
        # Only beside a tag: the scope is inside it, and unsigned it would widen nothing.
        approval_scope=(approval_scope or None) if signed else None,
        # A TASK'S OCCURRENCE (`task-leg:<id>`) NEVER SAYS IT: the sentinel decides that nobody is there from the capability's principal, which
        # this process cannot state, and a flag in the body would be a second opinion about a fact it already holds (docs/specs/park-resume.md, "What can park").
        unattended=True if unattended and not trace_id.startswith(TASK_LEG_PREFIX) else None,
        # Omitted when empty rather than sent as `[]`, unlike `declared_tools`: "the loop
        # supplied no provenance" and "the turn had none" are the same fact to every reader.
        influenced_by=list(influenced_by) if influenced_by else None,
        timeout_s=timeout_s if timeout_s > 0 else None,
        parent_trace_id=parent_trace_id or None, parent_span_id=parent_span_id or None,
        depth=depth or None, runner_boot=runner_boot or None,
    ))


def _unreachable(exc: BaseException) -> _GatewayError:
    return _GatewayError(
        G0_GATEWAY_UNREACHABLE,
        f"gateway unreachable at {gateway_url()} ({type(exc).__name__}); "
        f"denying, because a guardrail that fails open is not a guardrail")


def _call(path: str, body: dict | None, timeout_s: float, *, bearer: str,
              method: str = "POST") -> tuple[int, bytes | None]:
    """The one HTTP round trip to the sentinel: `(status, the body's bytes)`. `body` is sent as
    JSON (`None` sends none). Every call opens through `NO_PROXY_OPENER`. `bearer` is the caller's
    choice, never resolved here; an empty one sends no `Authorization` header.

    A non-2xx status is returned with its body (`None` if unreadable). Raises `_GatewayError`
    (`G0_GATEWAY_UNREACHABLE`) only when nothing answered or a 2xx body could not be read.
    Pass the route as a literal: `tests/security/test_console_sentinel_route_list.py` finds them."""
    response = _opened(path, body, timeout_s, bearer=bearer, method=method)
    if isinstance(response, urllib.error.HTTPError):
        try:
            return response.code, response.read()
        except Exception:                                                 # noqa: BLE001
            return response.code, None
    try:
        with response:
            return response.status, response.read()
    except Exception as exc:                                              # noqa: BLE001
        raise _unreachable(exc) from exc


def _opened(path: str, body: dict | None, timeout_s: float, *, bearer: str, method: str = "POST"):
    """The socket under `_call`, its reply left open for a caller that reads it as it arrives (`gateway_execute._streamed`, a `fetch_source`
    download in frames). A non-2xx comes back as its `HTTPError`, itself a reply to read; the caller closes either. Raises `_GatewayError`
    (`G0_GATEWAY_UNREACHABLE`) when nothing answered. Never open a sentinel connection anywhere else: `tests/contract/test_gateway_wire_contract.py`."""
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        f"{gateway_url()}{path}",
        data=data,
        headers={"Content-Type": "application/json",
                 **({"Authorization": f"Bearer {bearer}"} if bearer else {})},
        method=method,
    )
    try:
        return NO_PROXY_OPENER.open(request, timeout=timeout_s)
    except urllib.error.HTTPError as exc:
        return exc
    except Exception as exc:                                              # noqa: BLE001
        raise _unreachable(exc) from exc


def _post(path: str, body: dict, timeout_s: float, *, bearer: str) -> dict:
    """POST `body` through `_call` and return the decoded response, for routes whose caller fails
    closed. `bearer` is the caller's choice, never resolved here.

    A non-200 whose body is a JSON object is returned like a 200 (the gateway writes ordinary
    denies that way). Raises `_GatewayError` only when there is nothing to decode.
    """
    status, raw = _call(path, body, timeout_s, bearer=bearer)
    try:
        answer = json.loads((raw or b"").decode())
    except Exception as exc:                                              # noqa: BLE001
        if 200 <= status < 300:
            raise _unreachable(exc) from exc
        raise _GatewayError(G0_GATEWAY_ERROR, f"gateway returned HTTP {status}") from exc
    if not isinstance(answer, dict):
        # JSON that is not an object (`null`, a list) is no answer: every caller reads `.get`.
        raise _GatewayError(G0_GATEWAY_ERROR, "gateway answered something other than a decision")
    return answer


def reload(timeout_s: float = 5.0) -> str:
    """Ask the gateway to re-read its policy and overlay. The empty string when it did, else
    the sentence saying why not — the overlay on disk is then what the NEXT start enforces."""
    try:
        answer = _post("/reload", {}, timeout_s, bearer=_standing_bearer())
    except _GatewayError as exc:
        return str(exc)
    if answer.get("status") == "reloaded":
        return ""
    return str(answer.get("error") or "the gateway did not say it reloaded")


def release_grants(keys: Sequence[str], timeout_s: float = 5.0) -> tuple[int, str]:
    """Tell the gateway a run is over, so the "Allow for this task" grants it was given end
    with it. `(forgotten, why not)`.

    `keys` are run keys: a trace id, and for a background task `sub:<parent trace>:<spawn span>`.
    Blank keys are dropped (an empty one would match every grant). Never raises and never retries:
    the route only takes away, and `TaskGrantTTL` is the backstop.
    """
    named = [key for key in (str(k).strip() for k in keys) if key]
    if not named:
        return 0, ""
    try:
        answer = _post("/grants/release", wire.encode(wire.ReleaseRequest(keys=named)), timeout_s,
                       bearer=_standing_bearer())
    except _GatewayError as exc:
        return 0, exc.reason
    if answer.get("error"):
        return 0, str(answer["error"])
    return int(answer.get("released") or 0), ""


@dataclass(frozen=True)
class Settled:
    """The sentinel's answer to `settle_park`. `spent` is True when the park's one tap was used, False when it was not, and None when the
    sentinel could not be asked or said something else (`why`); `gone` is True when it holds no such open park."""

    spent: bool | None
    gone: bool = False
    why: str = ""


def settle_park(park_id: str, approval_id: str, timeout_s: float = 5.0) -> Settled:
    """End a perform: the sentinel revokes the park's capability at once, takes back the tap `approval_id` made, and says whether the
    park is spent; only then does the console decide what the card says. Never raises: an unreachable gateway is `spent=None`
    ("unknown"), which leaves the park open for the next sync."""
    try:
        answer = _post("/parks/settle", {"id": park_id, "approval_id": approval_id}, timeout_s, bearer=_standing_bearer())
    except _GatewayError as exc:
        return Settled(None, why=exc.reason)
    if answer.get("error"):
        return Settled(None, gone="no open park" in str(answer["error"]), why=str(answer["error"]))
    spent = answer.get("spent")
    return Settled(spent if isinstance(spent, bool) else None, why="" if isinstance(spent, bool) else "the sentinel did not say")


def close_park(park_id: str, reason: str, timeout_s: float = 5.0) -> bool:
    """Close a park (its file goes; the log keeps the fact). True when it is closed, or was not open. NEVER RAISES: a close that did not land
    leaves the park open, which `parks.sync` retries, and an open park is only ever a card. Only the owner's routes call it."""
    try:
        answer = _post("/parks/close", {"id": park_id, "reason": reason[:80]}, timeout_s, bearer=_standing_bearer())
    except _GatewayError:
        return False
    return answer.get("closed") is True or "no open park" in str(answer.get("error") or "")


def inherit_posture(from_key: str, to_key: str, timeout_s: float = 5.0) -> str:
    """Tell the gateway a forked conversation starts under its parent's posture: `to_key` takes in everything `from_key` holds.
    `""` when it did, else why not. Never raises. A reason means the fork must not start (a clean fork would dodge the parent's
    posture). It only adds; no grant is copied, and only `release_grants` on the session key lowers a posture."""
    try:
        answer = _post("/posture/inherit", wire.encode(wire.InheritPostureRequest(from_=from_key, to=to_key)),
                       timeout_s, bearer=_standing_bearer())
    except _GatewayError as exc:
        return exc.reason
    if answer.get("error"):
        return str(answer["error"])
    return "" if answer.get("inherited") is True else "the sentinel did not confirm it"


def read_posture(trace_id: str, timeout_s: float = 3.0, *, text: str = "") -> posture_mod.Posture | None:
    """What the sentinel holds for `trace_id`'s session right now: its own reads joined with the session's, as an `/authorize` answer carries it.
    Asked before the console changes memory for a room, so the room's word is never the only one (`posture.joined`). `text` is a memory
    write about to be made; the answer's `derived` is the sentinel's reading of it. Never raises: `None` reads as tainted. Console only
    (`services.sentinel.console`)."""
    try:
        answer = _post("/posture/read", wire.encode(wire.ReadPostureRequest(trace=trace_id, text=text or None)),
                       timeout_s, bearer=_standing_bearer())
    except _GatewayError:
        return None
    return None if answer.get("error") else posture_mod.parse(answer.get("posture"))


def private_reads(session_id: str, timeout_s: float = 3.0) -> list[str] | None:
    """What chat `session_id` has read since Start clean that keeps it private, as the sentinel's codes (`contracts/private-sources.vectors.json`); `[]` when nothing. NEVER RAISES: `None` is an
    answer the console could not get, which a surface must not draw as a clean chat. Only the console may call it, as `read_posture`."""
    try:
        answer = _post("/posture/read", wire.encode(wire.ReadPostureRequest(session=session_id)), timeout_s, bearer=_standing_bearer())
    except _GatewayError:
        return None
    if answer.get("error"):
        return None
    return [str(word) for word in answer.get("private") or () if isinstance(word, str)]


def authorize(
    *,
    trace_id: str,
    span_id: str,
    ns: str,
    tool: str,
    tool_input: dict,
    session_id: str = "",
    cwd: str = "",
    declared_tools: Sequence[str] | None = None,
    unattended: bool = False,
    influenced_by: Sequence[str] | None = None,
    timeout_s: float = 5.0,
    approval_id: str = "",
    approved_tool: str = "",
    approved_digest: str = "",
    approved_sha256: str = "",
    approval_mac: str = "",
    approval_decided_at: str = "",
    approval_scope: str = "",
    parent_trace_id: str = "",
    parent_span_id: str = "",
    depth: int = 0,
    runner_boot: str = "",
) -> Decision:
    """One policy decision, recorded in the gateway's append-only audit. `span_id` is the model's
    tool-call id, so the audit line joins onto the event row.

    `ns` is the run's routed namespace (`RunRequest.ns`, else the spec's target, default `MEMORY_NS`);
    the gateway derives the memory root from it.
    `declared_tools` narrows below the global allow list (ADR-031); the gateway intersects, never
    unions, so a wrong value only refuses. `None` means no narrowing; `[]` means nothing is allowed.
    `unattended` (nobody to ask) turns a pause into a refusal with the same rule id, so the run
    survives. `influenced_by` is what was in context; no rule reads it yet. The `approval*` fields
    re-present a tap for a resumed `bash` call; an unverifiable one comes back `need_approval`.
    `parent_trace_id`/`parent_span_id`/`depth` and `runner_boot`: see `_request_body`."""
    if not (bearer := _bearer()):
        return Decision("deny", G0_NO_BEARER, _NO_BEARER_REASON)
    body = _request_body(
        trace_id=trace_id, span_id=span_id, ns=ns, tool=tool, tool_input=tool_input,
        session_id=session_id, cwd=cwd, declared_tools=declared_tools,
        approval_id=approval_id, approved_tool=approved_tool,
        approved_digest=approved_digest, approved_sha256=approved_sha256,
        approval_mac=approval_mac, approval_decided_at=approval_decided_at,
        approval_scope=approval_scope,
        unattended=unattended, influenced_by=influenced_by,
        parent_trace_id=parent_trace_id, parent_span_id=parent_span_id, depth=depth,
        runner_boot=runner_boot,
    )
    try:
        payload = _post("/authorize", body, timeout_s, bearer=bearer)
    except _GatewayError as exc:
        return Decision("deny", exc.rule, exc.reason)
    return _decision_from_payload(payload)


def verdict(*, trace_id: str, span_id: str, ns: str, tool: str, tool_input: dict, cwd: str = "", runner_boot: str = "",
            timeout_s: float = 2.0) -> dict | None:
    """What the sentinel would decide of a call a conversation's mode held (`core.security.modeverdict.ask_if_missing`):
    `{decision, rule, irreversible, fingerprint, mac, held}`. Console only, with the standing bearer; `/verdict` spends, mints,
    writes and performs nothing. Never raises: None means the card asks for the password. `runner_boot` marks the runner's line
    (`modeverdict.RUNNER_QUESTION`); without it no mode case is read and no "Allow for this chat" is offered."""
    if not (bearer := _standing_bearer()):
        return None
    body = _request_body(trace_id=trace_id, span_id=span_id, ns=ns, tool=tool, tool_input=tool_input, cwd=cwd, runner_boot=runner_boot)
    try:
        answer = _post("/verdict", body, timeout_s, bearer=bearer)
    except _GatewayError:
        return None
    return answer if isinstance(answer.get("irreversible"), bool) and answer.get("decision") else None


# `execute()` and `Run` live in `core.security.gateway_execute`, re-exported for callers.
from core.security.gateway_execute import Run, execute          # noqa: E402,F401


def redeem(*, ticket: str, slug: str, method: str, path: str,
           timeout_s: float = 5.0) -> tuple[bool, str]:
    """Spend a one-shot ticket for exactly this call. `(ok, why not)`.

    Called by the process that holds the secrets, before it opens them. It does not constrain
    that process; it constrains the side that asks: the control plane cannot start a room without
    a gateway decision, because hostd checks for one. The call is presented again rather than read
    from the ticket, so a ticket cannot be acted on without asking. Fails closed.
    """
    body = wire.encode(wire.RedeemRequest(ticket=ticket, slug=slug, method=method, path=path))
    try:
        payload = _post("/redeem", body, timeout_s, bearer=_standing_bearer())
    except _GatewayError as exc:
        return False, exc.reason
    ok = bool(payload.get("ok"))
    return ok, "" if ok else str(payload.get("error") or "the gateway did not say why")

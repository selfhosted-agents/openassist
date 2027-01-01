"""The approval queue, its history, its per-class fatigue telemetry, and both
`approvals_store.decide` routes: a subject of its own, apart from `owner.py`. Importing this module
from `core/api/v1/__init__.py` is what registers its routes on the shared `router`/`guarded` (see
that file's header).
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import functools

from fastapi import Body, HTTPException, Query, Request

from core.jobs.scheduler import authored as authored_mod
from core.jobs.scheduler import queue as task_queue_mod
from core.sessions import store as sessions_mod
from core.api.v1._base import guarded, router, _conn, _decider, _writable
from core.views import reads
from core.agent.loop import relay as relay_mod
from core.agent.loop import resume_retry as resume_retry_mod
from core.runs import cancel as cancel_mod
from core.agent.loop import replay as replay_mod
from core.security import approvals as approvals_store
from core.security import gateway_client
from core.security import previews
from core.security import parks as parks_mod
from core.security import turn as turn_mod
from core.security import taskcard
from core.security import supersede as supersede_mod
from core.inference import modelcache as modelcache_mod
from core.inference import refusal as refusal_mod
from core.security import hoststore as hoststore_mod
from core.security import admission as admission_mod
from core.api.v1 import approvals_always as always_mod
from core.api.v1 import owner as owner_mod
from core.api.v1.account import private_link, require_presence
from core.security import modeverdict
from core.security import presence as presence_mod
from core.security import presenceacts
from core.security.rulewords import rule_name
from core.settings import store as settings_mod
from core.api.v1.connect import _callback_uri
from core.api.v1.plugins_accept import accept_the_install, accept_the_update, decline_the_install
from core.workload.spec import NAME
from core.plugins.domain.settings import Posture
from core.security import approval_kind
from core.clients import cell as cell_client
from core.agent.subagents import tasks as subagents_mod


# The history cursor is opaque per the wire contract's cursor rule ("opaque server-minted token"):
# base64 rather than a bare `decided_at:id`, so a client that inspects the wire never learns it can
# construct one by hand. It only has to round-trip and fail closed on garbage.

def _encode_cursor(decided_at: int, approval_id: int) -> str:
    raw = f"{decided_at}:{approval_id}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode_cursor(token: str) -> tuple[int, int] | None:
    """`None` for anything malformed (the route answers 400, never a 500 or a silent restart from
    the top). An EMPTY STRING is malformed too, so a falsy cursor must still reach here
    (`approvals()`)."""
    try:
        padded = token + "=" * (-len(token) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode()).decode()
        decided_at_s, id_s = decoded.split(":", 1)
        return int(decided_at_s), int(id_s)
    except Exception:                                                     # noqa: BLE001
        return None


#: The per-page cap `decided_approvals` enforces, which the `state=all` embedded decided slice
#: honours too rather than a second number.
_DECIDED_PAGE_CAP = 100


@router.get("/reviewer/shadow")
def reviewer_shadow(request: Request) -> dict:
    """What the reviewer would have allowed in Auto on the asks it is measured on, against what the owner decided (`core/views/reads/reviewer_shadow.py`).
    A count, read-only: nothing acts on it."""
    from core.views.reads import reviewer_shadow as shadow_mod

    with contextlib.closing(_conn(request)) as c:
        return shadow_mod.count(c)


@router.get("/approvals")
def approvals(request: Request, include: str = "actionable",
              state: str | None = Query(None, pattern="^(pending|history|all|paused)$"),
              limit: int = Query(50, ge=1, le=100),
              cursor: str | None = Query(None),
              plugin: str | None = Query(None, pattern=f"^{NAME}$"),
              kind: str | None = Query(None, pattern=f"^({'|'.join(approval_kind.KINDS)})$"),
              conversation: str = Query("any", pattern=f"^({'|'.join(approval_kind.CONVERSATIONS)})$")) -> dict | list[dict]:
    """Approvals you can act on (`?include=all` adds those whose run ended): narrow by default,
    since a queue that is mostly noise is one you stop reading, and this one guards irreversible
    actions. `plugin`, `kind` and `conversation=none` narrow every state alike (`approval_kind`):
    a card with no conversation is listed and decided like any other."""
    # `state=history` IS THE PAGINATED INSTANCE: `{items, total, limit, cursor}`, keyset on
    # `(decided_at, id)`, `limit` at most 100. `pending|actionable|all` DELIBERATELY KEEP the bare
    # array (`tests/api/test_approval_history_page.py` pins the exemption).

    keep = approval_kind.wanted_by(plugin=plugin, kind=kind, conversation=conversation)
    with contextlib.closing(_conn(request)) as c:
        state = (state or include or "actionable").strip()
        if state == "history":
            before = None
            # `cursor is not None`, not `if cursor:`: an EMPTY cursor (`?cursor=`) must not pass for
            # "no cursor given" and silently restart from page 1, which looks to a client like an
            # empty history. Every other garbage token already 400s.
            if cursor is not None:
                before = _decode_cursor(cursor)
                if before is None:
                    raise HTTPException(400, {
                        "error": "bad_cursor",
                        "detail": "cursor is not a token this endpoint issued",
                        "hint": "page with the cursor this endpoint returned, unmodified"})
            rows, has_more = approvals_store.decided_approvals(c, limit=limit, before=before, keep=keep)
            total = approvals_store.count_decided(c, keep)
            next_cursor = (
                _encode_cursor(rows[-1]["decided_at"], rows[-1]["id"])
                if has_more and rows else None)
            return {"items": rows, "total": total, "limit": limit, "cursor": next_cursor}

        if state == "paused":
            # THE CARDS THE OWNER DENIED WHOSE RUN IS STILL PAUSED (a Deny the process that runs turns could not carry on): not pending, so not in the queue, and
            # counted in the badge all the same (`counts`). Each is answered by a second Deny (`_deny_again`).
            return [dict(r) for r in approvals_store.paused_after_deny(c, keep)]
        rows = [dict(r) for r in approvals_store.pending_approvals(c, keep, private_link=private_link(request))]
        if state == "all":
            rows += [dict(r) for r in approvals_store.stale_approvals(c, keep)]
            # `limit` HONOURED HERE, not a second hardcoded 100 that ignored the caller. This branch
            # is the bare-array shape (the exemption above), so it has no `has_more`/`cursor`: a
            # caller who needs to know whether more decided history exists wants `state=history`.
            # `_DECIDED_PAGE_CAP` stays the ceiling `limit` is already bounded to (`le=100`).
            decided_rows, _has_more = approvals_store.decided_approvals(
                c, limit=min(limit, _DECIDED_PAGE_CAP), keep=keep)
            rows += decided_rows
        return rows


@router.get("/approvals/{approval_id}")
def get_approval(request: Request, approval_id: int) -> dict:

    with contextlib.closing(_conn(request)) as c:
        found = approvals_store.approval_detail(c, approval_id)
        if found is None:
            raise HTTPException(404, "no such approval")
        # WHAT A DECISION RECORDED, in the words the list uses: a client whose decide POST got no answer
        # reads the card back to learn whether it landed, and for which scope.
        # WHEN IT CLOSES UNANSWERED, as the list says it (`expires_at`): an install's page draws this one card, never the list.
        return {**found, **_decided_fields(c, approval_id), "expires_at": approvals_store.next_expiry(c, approval_id) if found["actionable"] else None}


def _stated_decision(body: dict) -> str:
    """"approve" | "deny" | "here" from a body, never inferred from absence or from a truthy
    non-bool (`{"approve": "no"}` is truthy). `here` is the third answer to a cloud ask."""
    # `here` is refused on every rule that is not a question about sending. It is not a deny that
    # does extra work: a deny still closes the run.
    decision = body.get("decision")
    if decision is None and isinstance(body.get("approve"), bool):
        decision = "approve" if body["approve"] else "deny"
    if decision not in ("approve", "deny", "here"):
        raise HTTPException(400, {
            "error": "no_decision",
            "detail": f"expected 'approve', 'deny' or 'here', got {decision!r}",
            "hint": 'Send {"decision": "approve"}, {"decision": "deny"} or '
                    '{"decision": "here"} — or the legacy {"approve": true|false}. This '
                    "endpoint will not guess, because guessing wrong here decides an "
                    "irreversible action."})
    return decision


def _stated_reason(body: dict) -> str | None:
    """An optional ≤500-char string, or a 400 — never silently truncated or coerced,
    since a caller that got the shape wrong deserves to know before it is dropped."""
    reason = body.get("reason")
    if reason is None:
        return None
    if not isinstance(reason, str):
        raise HTTPException(400, {"error": "bad_reason", "detail": "reason must be a string"})
    reason = reason.strip()
    if len(reason) > 500:
        raise HTTPException(400, {
            "error": "bad_reason", "detail": "reason must be 500 characters or fewer"})
    return reason or None


def _stated_scope(body: dict, decision_word: str) -> str | None:
    """`once` (the default), `run` or, on a private-data card, `mark` — "Allow for this task" — `chat` or `chat-prefix` on a mode-controlled
    card — "Allow for this chat", what it covers worked out by the sentinel from the call — or `always`, which also sets a plugin
    tool to Allow (`approvals_always`). Only an approval has a scope; `run` never outlives the run
    (the guard keys the repeat on the trace) and `always` reaches this one call."""
    scope = body.get("scope")
    if scope is None or scope == "once":
        return None if scope is None else "once"
    if scope not in ("run", "mark", "chat", "chat-prefix", approvals_store.ALWAYS):
        raise HTTPException(400, {"error": "bad_scope",
                                  "detail": f"scope must be 'once', 'run', 'mark', 'chat', 'chat-prefix' or 'always', got {scope!r}"})
    if decision_word != "approve":
        raise HTTPException(400, {"error": "bad_scope",
                                  "detail": "only an approval reaches further than one call"})
    return scope


def _reauth(conn) -> str:
    """The owner's `approvals.reauth`; `risky` when it cannot be read, never the looser default."""
    try:
        return str(settings_mod.get(conn, presence_mod.REAUTH_KEY))
    except Exception:                                                   # noqa: BLE001
        return "risky"


def _stated_confirm(body: dict) -> bool:
    """`confirm` is true or false, or a 400: it is the second word an Allow on a risky tool waits for,
    and it is never read from a truthy non-bool."""
    confirm = body.get("confirm", False)
    if not isinstance(confirm, bool):
        raise HTTPException(400, {"error": "bad_confirm", "detail": "confirm is true or false"})
    return confirm


_POSITIONS = {posture.value for posture in Posture}


def _stated_postures(body: dict, decision_word: str) -> dict[str, tuple[Posture, bool]]:
    """The positions the owner chose for an install card's tools, `{tool: {posture, confirm?}}`, or a 400. Shape only: which card may carry them is
    the caller's, and which tools and which Allows are taken is `effects.chosen`'s."""
    asked = body.get("postures")
    if asked is None:
        return {}
    if decision_word != "approve":
        raise HTTPException(400, {"error": "bad_postures", "detail": "only an approval carries positions for the tools"})
    ok = isinstance(asked, dict) and all(
        isinstance(tool, str) and isinstance(one, dict) and set(one) <= {"posture", "confirm"} and one.get("posture") in _POSITIONS
        and isinstance(one.get("confirm", False), bool) for tool, one in asked.items())
    if not ok:
        raise HTTPException(400, {"error": "bad_postures",
                                  "detail": "postures is {tool: {posture: allow|ask|off, confirm?: true|false}}"})
    return {tool: (Posture(one["posture"]), one.get("confirm", False)) for tool, one in asked.items()}


def _stated_amendment(body: dict) -> dict | None:
    """The owner's edited arguments, or None — shape-checked only; everything about
    whether THIS pause can carry the edit is `prepare_amendment`'s to refuse."""
    amended = body.get("amended_input")
    if amended is None:
        return None
    if not isinstance(amended, dict):
        raise HTTPException(400, {
            "error": "bad_amendment",
            "detail": "amended_input must be a JSON object holding the tool's full "
                      "arguments — the whole object runs, not a patch of it"})
    return amended


# THE THREE RULES THAT EXECUTE ON APPROVAL RATHER THAN RESUMING SOMETHING: they have no run
# underneath, so the tap is not permission to continue but the act itself (the job starts, the
# endpoint is granted, the plugin installed) while the person who tapped is still looking at the
# card. They live out here, not inline in `decide_approval`: the quality ratchet's remedy for a
# block that wide is a split at an existing seam, never a raised budget. Each returns `status` and
# `output` (the install also the consent flows for the page to follow); the route wraps the fields every decision carries. A rule not in
# `_EXECUTED_ON_APPROVAL` is an ordinary pause-and-resume.

def _run_the_task(row, *, conn, db_path, approval_id: int, decided_by: str) -> dict:
    """`start_now` is the same one implementation the Run-now button uses, and the
    occurrence it queues carries the tap, so the manual gate is not re-entered."""
    inputs = approvals_store.executor_inputs(conn, row)
    if inputs is None:
        return {"status": "failed", "output": _UNREADABLE}
    name = inputs["task"]
    try:
        job_run_id, _at = task_queue_mod.start_now(conn, name, tapped=True)
    except (LookupError, RuntimeError) as exc:
        return {"status": "failed", "output": f"Approved, and starting it failed: {exc}"}
    # THE ROWS THE CARD PARKED: one card is filed however many times the clock comes round, but each
    # occurrence still finished `needs_approval` with no trace, and the closer matches on a trace,
    # so nothing else would close them (each would tell the morning page a tap is still owed).
    task_queue_mod.close_parked_occurrences(
        conn, name, reason=f"you approved the card; occurrence {job_run_id} took it over")
    # QUEUED, NOT RUNNING: nothing has picked this row up yet, the clock sweeps it at the top of its
    # next pass, so "running now" would be a sentence the owner can disprove by looking at the row.
    return {"status": "queued",
            "output": f"{name} is queued (occurrence {job_run_id}); "
                      f"the clock picks it up next."}


def _grant_the_endpoint(row, *, conn, db_path, approval_id: int, decided_by: str) -> dict:
    """**THE ONLY CALLER OF `hoststore.grant` IN THE TREE** (ADR-034 §3): the store is the one
    policy surface a running install may widen, and only here, past a tap on a card that showed the
    URL."""
    # A second caller would turn a person's act back into the program's, which
    # `core/security/rails.OVERLAY_KEYS` refuses; `tests/security/test_provider_endpoints.py` reads
    # the source tree to prove it. FROM THE CARD, never from the request that is approving it: the
    # slug, the URL and the free flag are `executor_inputs`' — the one reading the card was
    # headlined from — so the provider named on the card is the provider pointed, at the URL the
    # card named.
    inputs = approvals_store.executor_inputs(conn, row)
    if inputs is None:
        return {"status": "failed",
                "output": ("Approved, and the card carried no endpoint to grant. "
                           "Nothing was granted; enrol it again.")}
    slug, url, free = inputs["slug"], inputs["url"], inputs["free"]
    try:
        # A card filed before the enrol door refused a loopback URL in a container is still on the queue: the tap is where it is caught.
        admission_mod.refuse_container_loopback(url)
    except admission_mod.NotAdmitted as exc:
        return {"status": "failed",
                "output": f"Approved, and nothing was granted: {exc}. Deny this card and enrol {slug} again."}
    try:
        granted = hoststore_mod.grant(slug, url, approval_id=approval_id, by=decided_by,
                                      free=free)
    except (ValueError, hoststore_mod.StoreError) as exc:
        return {"status": "failed",
                "output": f"Approved, and recording the endpoint failed: {exc}. "
                          f"Nothing was granted; enrol it again to retry."}
    refusal_mod.clear(conn, slug, forget_answers=True)    # a new host is a new answer to the key
    costs = (" You declared it free of charge, so nothing is counted against the monthly "
             "budget for it." if free else "")
    return {"status": "granted",
            "output": (f"{slug} answers at {granted['base_url']} now.{costs} "
                       f"`openassist providers test {slug} --model <name>` makes one real call; "
                       f"`openassist providers forget {slug}` undoes this and asks nobody.")}


#: How long the tap waits for the endpoint's model list: the vault's proxy restarts to take the new host before the question is sent
#: (`hostd.proxylist.SETTLE_S`), and the page gives the whole answer 20 seconds.
_LISTING_PATIENCE_S = 8.0


async def _what_it_lists(slug: str) -> str:
    """THE PICKER FILLS ON THE TAP, because an endpoint still waiting for its card refuses to say what it serves, which is the point of
    the card. In a thread: `decide_approval` runs on the event loop, and a wait there is one in which this process answers nothing."""
    cached = await asyncio.to_thread(modelcache_mod.refresh_models, slug, timeout=_LISTING_PATIENCE_S)
    if not cached:
        return ""
    return " It lists 1 model and it is in the pickers now." if cached == 1 else f" It lists {cached} models, and they are in the pickers now."


#: Said when a card's row cannot be read the one way its card was drawn from.
_UNREADABLE = "Approved, and the card could not be read unambiguously. Nothing was done."


def _turn_the_task_on(row, *, conn, db_path, approval_id: int, decided_by: str) -> dict:
    """The tap on a `TASK:create` card: the task is switched on and its terms written for the sentinel, exactly as the switch on its page does, but only when the task as it
    stands is the one the card's text was built from. An edited or deleted task is not switched on by a tap that was for other words."""
    inputs = approvals_store.executor_inputs(conn, row)
    if inputs is None:
        return {"status": "failed", "output": _UNREADABLE}
    name = inputs["task"]
    entry = next((e for e in authored_mod.entries() if str(e.get("name")) == name), None)
    if not taskcard.unchanged(row["input_digest"], entry):
        return {"status": "failed", "output": f"Approved, but the task {name!r} is not the one this card showed (it was changed or deleted). Nothing was switched on."}
    try:
        owner_mod.switch_on(name, inputs["budget_usd"])
    except (LookupError, OSError, ValueError) as exc:
        return {"status": "failed", "output": f"Approved, and switching {name!r} on failed: {exc}. It stays off."}
    return {"status": "enabled", "output": f"{name} is on. Each run is held to ${inputs['budget_usd']:.2f}."}


#: Rule → the function that carries it out. A rule reaching `decide_approval` that is NOT in
#: here is an ordinary paused run, and approving it resumes rather than executes.
_EXECUTED_ON_APPROVAL = {
    "TASK:run": _run_the_task,
    "TASK:create": _turn_the_task_on,
    "PROVIDER:endpoint": _grant_the_endpoint,
    "PLUGIN:install": accept_the_install,
    "PLUGIN:update": accept_the_update,
}


@guarded.post("/approvals/{approval_id}/decide")
async def decide_approval(request: Request, approval_id: int,
                          body: dict = Body(default={})) -> dict:
    """One tap, and then the run it paused carries on: a resume must EXECUTE the approved call, not
    nudge the model to re-issue it (decision 13). Body `{"decision": "approve"|"deny"|"here",
    "reason"?, "password"?}`: `password` is the account's, required to allow a high-stakes card from anything but the
    bearer (`core/security/presence.py`, rt-31)."""
    # The legacy `{"approve": bool}` is type-checked, not read as truthy, and it is a live caller
    # contract: `openassist approve` still sends it (`core/cli/runs.py` `_decide_over_http`), so the
    # legacy branch of `_stated_decision` stays. An APPROVAL must carry `content_sha256`, the
    # fingerprint the card showed: missing or stale is a 409 that decides nothing, as is a run that
    # has not parked yet.

    body = dict(body or {})
    # THE PASSWORD IS TAKEN OFF THE BODY AT ONCE, so no arm below can store, echo or log it.
    password = body.pop("password", None)
    decision_word = _stated_decision(body)
    reason = _stated_reason(body)
    amended_input = _stated_amendment(body)
    scope = _stated_scope(body, decision_word)
    confirm = _stated_confirm(body)
    postures = _stated_postures(body, decision_word)
    # `here` RECORDS AS `denied`, the true fact about the ask (the question was "may this leave the
    # machine" and the answer was no); what differs is what happens NEXT, which the reason records
    # and the resume carries out. Two stored words keep every reader of this table (the queue, the
    # morning page, the audit chain, `close_denied_run`) working on the two states they were written
    # for.
    decision = "approved" if decision_word == "approve" else "denied"
    answer_here = decision_word == "here"
    decided_by = _decider(request)
    if amended_input is not None and decision != "approved":
        raise HTTPException(400, {
            "error": "bad_amendment",
            "detail": "editing is part of approving — a deny needs no edit"})
    with contextlib.closing(_writable(request)) as c:
        # The endpoint arm grants the URL the CARD showed (`input_digest`); an amendment is fingerprinted against `cwd` (`cards._DECIDED`).
        row = reads.decided_card(c, approval_id)
        # A MORNING CARD, FOUND IN THE SENTINEL'S FILES ("The card follows the file"), is taken AHEAD of everything below: the run it belongs to has finished, so the run
        # machinery has nothing to say about it, and a card the run "moved past" (`_withdrawn_if_stale`) is a thing the agent can forge. No
        # checkpoint, no `runs` row and no resume is read for it. A `task-leg:` card no open park is for cannot be allowed at all.
        # A HIGH-STAKES ALLOW PROVES PRESENCE FIRST (rt-31), above every arm (the morning card's included), so a refusal decides nothing. ON EVERY
        # ALLOW, whatever `decided_at` says: the room writes that column too, and one it sets for the gate and clears for `decide` skipped the gate.
        # `decide` then holds the row to the tuple judged here (`judged`), so a call swapped in between is refused, not signed.
        park = parks_mod.for_row(row) if row is not None else None
        # A CARD PAST ITS DEADLINE IS CLOSED AT THE TAP, as the sweep would close it (`expire_due`): the card said when it closes, and a tap after that
        # is told it expired and nothing ran, with no password asked for a card that can no longer be allowed. A morning card keeps the park's clock.
        if park is None and row is not None and row["decided_at"] is None and (expired := approvals_store.expire_due(c, approval_id)):
            raise HTTPException(409, {"error": "expired", "detail": expired})
        judged = None
        # A CALL NOBODY CAN READ IS NEVER APPROVED (409, nothing decided): its card is Deny only. The sentinel refuses such a shell call
        # back to the model before any card; this is the door for a card filed before it did, and for a plugin's.
        if decision == "approved" and row is not None and (unread := approvals_store.unreadable_call(c, row)):
            raise HTTPException(409, {"error": "unreadable", "detail": unread})
        if decision == "approved" and row is not None:
            judged = dict(row) | {"sentinel_verdict": row["sentinel_verdict"] if park is not None else modeverdict.ask_if_missing(c, row)}
            # THE OWNER'S `approvals.reauth` (`presence.card_asks`): off, the default, asks no card for the password; risky is the classifier's word.
            level = presence_mod.resolve_reauth(_reauth(c), private_link=private_link(request))
            require_presence(request, password=password, high_stakes=presence_mod.card_asks(level, presence_mod.high_stakes(
                row["rule"], scope=scope, amended=amended_input is not None,
                **approvals_store.facts_of(row["rule"], row["tool"], row["input_digest"], judged, park))),
                # THE ACT THE REFUSAL NAMES is the sentence the card drew over its field (`presenceacts.of_card`), so the sheet and the card say one thing.
                act=presenceacts.of_card((approvals_store.card_view(c, approval_id) or {}).get("preview"), row["tool"], scope or "once", row["input_digest"]))
            judged = {name: judged[name] for name in approvals_store.GATED_COLUMNS}
        if park is not None:
            return await _decide_a_park(request, c, approval_id, row, park, decision, reason, body,
                                        parks_mod.AllowedBy(scope=scope, amended=amended_input is not None, postures=bool(postures),
                                                            answer_here=answer_here), decided_by, judged=judged)
        if (decision == "approved" and row is not None
                and str(row["trace_id"] or "").startswith(gateway_client.TASK_LEG_PREFIX)):
            raise HTTPException(409, {"error": "no_park", "detail": "This step is no longer waiting: the sentinel does not hold it, so nothing can "
                                                                    "run it and nothing was decided."})
        # A CARD FOR A CALL THE RUN MOVED PAST decides nothing — any answer to it, since a
        # deny would otherwise close the run that is waiting on its live card. Withdrawn
        # here and said so; a card already withdrawn answers 409 below with the reason.
        withdrawn = _withdrawn_if_stale(c, approval_id, row)
        if withdrawn is not None:
            return withdrawn
        # THE RUN HAS NOT PARKED ON THIS CARD YET: `executors.ingest_quietly` can file a card before
        # `finish_run` parks the run, and a fold can land during the critic's own wall, so a tap can
        # reach here while the run is still `queued`/`running`. Stamping the decision now would
        # leave the card decided with nothing resumed and no live card left to tap when the run
        # parks. Checked BEFORE `approvals_store.decide()`, on every arm, so a tap that lands too
        # early decides nothing. `_already_resuming`'s 200 below stays the rare case: the run WAS
        # paused when this read it and lost the claim to another tap. ONLY FOR A CARD STILL PENDING: a
        # decided card whose leg is going is not early, it is answered, so a second tap on it (a retry
        # after a lost answer, another copy of the card) meets "not pending" below, never "tap again".
        if (row is not None and row["trace_id"] and row["decided_at"] is None
                and _going(c, row["trace_id"])):
            raise HTTPException(409, {
                "error": "not_paused",
                "detail": "The run has not paused on this yet — tap again in a moment."})
        if postures and row is not None and row["rule"] != "PLUGIN:install":
            raise HTTPException(400, {"error": "bad_postures", "detail": "only a connector's install card takes positions for its tools"})
        # BEFORE ANYTHING IS RECORDED: a refusal must not have decided anything, or the card is left
        # decided (no longer approvable or deniable) and still holding a run.
        if answer_here and row is not None and not approvals_store.asks_about_sending(
                row["rule"]):
            raise HTTPException(400, {
                "error": "no_local_answer",
                "detail": "only a question about sending something can be answered here "
                          "instead; there is no second way to do what this card asks."})
        # AN EDIT IS VALIDATED AND MINTED BEFORE ANYTHING IS RECORDED, so a refused one
        # leaves the row pending: the owner reads the sentence, fixes the edit, taps
        # again. What comes back is the canonical amended JSON, its fingerprint (the
        # lockstep-pinned Python twin of the gateway's), and the fresher
        # `pending_approval` checkpoint — appended AFTER `approvals_store.decide()` succeeds, so a 409
        # (someone else decided first) amends nothing.
        prepared = None
        # NOT FOR A CARD ALREADY DECIDED: a retry of an edit (a lost answer, a second tab) is judged
        # against a pause the first tap has moved on from, and would read as a refused amendment (400)
        # where the truth is "not pending" (`decide()` below, which records nothing).
        if amended_input is not None and not (row is not None and row["decided_at"] is not None):
            if row is None:
                raise HTTPException(400, {
                    "error": "amendment_refused",
                    "detail": "no such approval — there is nothing to edit"})
            held = replay_mod.last_checkpoint(c, row["trace_id"], "pending_approval")
            try:
                prepared = approvals_store.prepare_amendment(
                    row=row, checkpoint=held if isinstance(held, dict) else None,
                    amended=amended_input)
            except approvals_store.AmendmentRefused as exc:
                raise HTTPException(400, {"error": "amendment_refused",
                                          "detail": str(exc)}) from exc
        # `reason=reason` lands on THIS row (`decided_reason`) whichever branch runs next, so a
        # decision with no run behind it still has somewhere for its reason to live;
        # `close_denied_run` appends to the run's `output` separately.
        # `always` SETS THE TOOL TO ALLOW AS THE DECISION'S OWN `effect`, inside its transaction and
        # after the fingerprint check: a refused write or a warning leaves the card pending.
        if (scope in ("chat", "chat-prefix") and row is not None and rule_name(row["rule"] or "") not in presence_mod.CHAT_GRANT_RULES
                and not (scope == "chat" and row["rule"] == "SPACE:elsewhere")):
            raise HTTPException(400, {"error": "bad_scope",
                                      "detail": "“Allow for this chat” belongs to a card a mode controls (a workspace edit, an unread or fetched "
                                                "program, a delete inside the workspace or a line with a computed target), a chat's search or page "
                                                "read, or a background task's brief"})
        if scope == "mark" and row is not None and row["rule"] != approvals_store.PRIVATE_DATA_RULE:
            raise HTTPException(400, {"error": "bad_scope",
                                      "detail": "the 'mark' scope belongs to a private-data card, the only one that names a mark"})
        # A card for text this chat can no longer check is Allow once and Deny (docs/specs/read-leak.md, "Gaps"): the store refuses a wider scope too, and this is the
        # route saying so in words for a client that sends one.
        if scope in ("run", "mark", approvals_store.ALWAYS) and row is not None and row["rule"] == approvals_store.PRIVATE_DATA_RULE:
            if previews.is_gap((approvals_store.card_view(c, approval_id) or {}).get("preview")):
                raise HTTPException(400, {"error": "bad_scope", "detail": "this card is for text the chat can no longer check, so it takes Allow once or Deny; Start clean clears it"})
        # A SEND TO PEOPLE IS ALLOW ONCE OR DENY: its connector holds the tool at Ask for good (`approval_kind.held_at_ask`), so no scope reaches past this call. The card
        # lists none; this is the route refusing one for a client that sends it, and `decide` refuses it too.
        if (scope in ("run", "mark", "chat", "chat-prefix", approvals_store.ALWAYS) and row is not None and decision == "approved"
                and approval_kind.held_at_ask(row["tool"], unknown=scope != approvals_store.ALWAYS)):
            raise HTTPException(400, {"error": "bad_scope", "detail": "this connector tool sends to people, so it always asks: Allow once or Deny, and the next one asks again"})
        # PRIVATE DATA NEVER GETS "ALWAYS": a standing yes for a tool is a standing yes for whatever it is asked to carry, and this card exists because it
        # carries what the owner keeps. The card lists no such verb; this is the route refusing it for a client that sends one.
        if scope == approvals_store.ALWAYS and row is not None and row["rule"] == approvals_store.PRIVATE_DATA_RULE:
            raise HTTPException(400, {"error": "bad_scope", "detail": "private data never gets “Always”: each time it would leave, you are asked"})
        # The effect is built from the row `decide` itself reads (`effect_for`), never from this earlier read: the room can write `tool` in between.
        effect_for = None
        if scope == approvals_store.ALWAYS and row is not None:
            always_mod.allowing(request, row["rule"], row["tool"], confirm=confirm)    # a card that is no plugin tool's is a 400 at once
            effect_for = lambda rule, tool: always_mod.allowing(request, rule, tool, confirm=confirm)       # noqa: E731
        try:
            decided = approvals_store.decide(
                c, approval_id, decision, by=decided_by, reason=reason,
                amendment=prepared[:2] if prepared else None, scope=scope,
                shown=body.get("content_sha256"), effect_for=effect_for, judged=judged)
        except always_mod.Unconfirmed as exc:
            return {"id": approval_id, "decided": False, "posture": exc.posture.value,
                    "warning": {"reason": exc.reason}}
        except approvals_store.CardUnverified as exc:
            raise HTTPException(409, {"error": "unverified", "detail": str(exc),
                                      "hint": "deny it; the text on the card is not the action"}
                                ) from exc
        except approvals_store.ShownChanged as exc:
            raise HTTPException(409, {"error": "changed", "detail": str(exc),
                                      "hint": "reload the card and decide what it shows now"}
                                ) from exc
        if not decided:
            gone = reads.card_state(c, approval_id)
            if gone is not None and gone["decision"] == "expired":
                # AN EXPIRED CARD IS A REFUSAL THAT ALREADY HAPPENED: said as one, never as
                # a generic conflict the screen would offer to retry.
                raise HTTPException(409, {"error": "expired",
                                          "detail": gone["decided_reason"] or "expired"})
            if decision == "denied" and not answer_here and gone is not None and gone["decision"] == "denied" and row is not None:
                again = await _deny_again(request, c, approval_id, row)
                if again is not None:
                    return again
            raise HTTPException(409, "that approval is not pending")
        if prepared is not None:
            replay_mod.checkpoint(c, row["trace_id"], "pending_approval", prepared[2])

        # A DENIED TOOL CALL IS REPORTED, NOT A STOP. The card's Deny means "not this —
        # carry on with what you may do": the skip marker rides the newest checkpoint (the
        # same newest-wins channel an amendment uses), the loop tells the model "refused by
        # you" and the run resumes. A pause with no live call checkpoint — a cloud ask, a
        # task card — still closes its run, below, exactly as before.
        if decision == "denied" and row is not None and not answer_here:
            held = replay_mod.last_checkpoint(c, row["trace_id"], "pending_approval")
            if (isinstance(held, dict) and not held.get("done")
                    and held.get("span_id") == row["span_id"]):
                replay_mod.checkpoint(c, row["trace_id"], "pending_approval", {**held, "skipped": True})
                plan = replay_mod.plan_resume(c, row["trace_id"])
                if plan.resumable:
                    return await _carried_on(request, c, approval_id, decision, row["trace_id"],
                                             skipped=True)
            # No live checkpoint to skip past — fall through to the ordinary close.
        # ANSWERED HERE: the send is refused and the turn continues on this machine. Placed
        # before the ordinary deny so the run is NOT closed — `close_denied_run` would settle
        # it as refused and there would be nothing left to resume.
        if answer_here and row is not None:
            return await _carried_on(request, c, approval_id, decision, row["trace_id"],
                                     here=True, answered="here")

        if decision == "denied" or row is None:
            # Denial closes the run it paused — every kind of pause, not only the cloud
            # ask. The rule lives in `core.security.approvals` because there are two ways to
            # say no and a rule enforced on one of them is a rule with a hole in it.
            # (A denied MODEL:delete needs nothing more: the card was the only thing
            # that existed, and the model it named is exactly as installed as before.)
            closed = (approvals_store.close_denied_run(c, approval_id, reason=reason)
                     if decision == "denied" else None)
            # A DECLINED TASK:run has parked occurrences too, and they are the same rows the
            # approve path closes. `close_denied_run` works off the approval's own trace,
            # which for this rule is the sentinel `task-run:<name>` and belongs to no run.
            if decision == "denied" and row is not None and (row["rule"] or "") == "TASK:run":
                task_queue_mod.close_parked_occurrences(
                    c, (row["trace_id"] or "").split(":", 1)[1],
                    reason=reason or "you declined the tap this task asks for")
            # A DECLINED PLUGIN:install ends its install: what its package staged goes with it, as it does when the tap is approved.
            if decision == "denied" and row is not None and (row["rule"] or "") == "PLUGIN:install":
                decline_the_install(request.app.state.plugin_installs, approval_id)
            return {"id": approval_id, "decision": decision, "resumed": False,
                    "trace_id": closed, "status": "refused" if closed else None,
                    **_decided_fields(c, approval_id)}

        # AN APPROVED RULE THAT EXECUTES RATHER THAN RESUMES is handled by its own function, above:
        # each creates what approving it authorises (a job run, an endpoint grant, an installed
        # server), so there is no paused run underneath and the code below does not apply.
        # THE EXECUTOR ACTS ON THE ROW THE TAP WAS CHECKED AGAINST. `row` above was read before `decide` re-read the card and checked the
        # echo over it, and the room can write these columns in between: an executor that read the older row (its rule, its digest) would act
        # on something the echo never covered. So the row is read again after the decision, and for a kind that acts the card's echo is taken
        # over THAT SAME ROW (`acting_echo`, not a third read) and must be the one the tap carried; the executor then reads that row and no other.
        if decision == "approved":
            fresh = reads.decided_card(c, approval_id)
            if fresh is not None:
                if (approvals_store.acts_on_approval(fresh["rule"])
                        and approvals_store.acting_echo(c, fresh) != (body.get("content_sha256") or "")):
                    return {"id": approval_id, "decision": decision, "resumed": False, "status": "failed",
                            "output": ("Approved, and the card changed while the tap was being made. Nothing was done; "
                                       "look at the card again."),
                            **_decided_fields(c, approval_id)}
                row = fresh
        executed = _EXECUTED_ON_APPROVAL.get(row["rule"] or "")
        if executed is not None:
            if executed in (accept_the_install, accept_the_update):
                # The arms that act on this console's memory (the install the card belongs to) beside the row they are handed; only an install's takes the owner's positions.
                executed = functools.partial(executed, installs=request.app.state.plugin_installs, redirect_uri=_callback_uri(request),
                                             **({"postures": postures} if executed is accept_the_install else {}))
            done = executed(row, conn=c, db_path=request.app.state.openassist_db,
                            approval_id=approval_id, decided_by=decided_by)
            if executed is _grant_the_endpoint and done["status"] == "granted":
                done["output"] += await _what_it_lists(approvals_store.executor_inputs(c, row)["slug"])
            return {"id": approval_id, "decision": decision, "resumed": False, **done,
                    **_decided_fields(c, approval_id)}

        # Ask BEFORE claiming to resume: approving a row whose run already finished is neither an
        # error nor the user's fault. The decision is still recorded (a human said yes, which is
        # worth keeping even when it changes nothing).
        plan = replay_mod.plan_resume(c, row["trace_id"])
        if not plan.resumable:
            return {"id": approval_id, "decision": decision, "resumed": False,
                    "trace_id": row["trace_id"], "status": "moot", "note": plan.reason,
                    "output": "Recorded. The run this belonged to had already ended, so "
                              "there was nothing left to resume — the blocked call never "
                              "ran and cannot now.",
                    **_decided_fields(c, approval_id)}
        # ONE DECISION, ONE RESUME: a run already going is another tap's leg.
        if plan.status in cancel_mod.UNSETTLED:
            return _already_resuming(c, approval_id, decision, row["trace_id"])
        return await _carried_on(request, c, approval_id, decision, row["trace_id"],
                                 amended=prepared is not None)


async def _decide_a_park(request: Request, conn, approval_id: int, row, park, decision: str, reason: str | None, body: dict,
                         how: parks_mod.AllowedBy, decided_by: str, *, judged: dict | None = None) -> dict:
    """The tap on a morning card (docs/specs/park-resume.md, "One tap, one call"). No resume, no carried-on leg, no model: an Allow runs the one step the
    sentinel parked, once; a Deny closes the card and nothing runs.

    ALLOW: refuse what a morning card cannot give (a standing yes, an edit, a card that is not the file's), MINT THE CAPABILITY BEFORE THE DECISION
    (a refused tap decides nothing and the card stays; `/turns/begin` replaces a live capability, so a tap during a live run would cut that run's),
    decide, and then, on a thread of its own, have the agent run it, ask the sentinel whether it was spent, and only then say what happened."""
    if how.answer_here or how.postures:
        # The third answer is for a chat's send, and positions belong to an install card: neither is a deny that does more.
        raise HTTPException(400, {"error": "bad_scope", "detail": "That answer belongs to a different kind of card."})
    if decision == "denied":
        if not approvals_store.decide(conn, approval_id, "denied", by=decided_by, reason=reason):
            raise HTTPException(409, "that approval is not pending")
        if not gateway_client.close_park(park.id, "denied"):
            # THE DENY STANDS AND NOTHING WILL RUN, but the sentinel did not confirm the close: say that, and not "Closed". The park stays open there
            # and its card says it is closing; `GET /parked` and the next fold ask again.
            return {"id": approval_id, "decision": decision, "resumed": False, "status": "closing", "park": park.id,
                    "note": "Denied: nothing will run. The sentinel could not be reached to close this card, so it stays until it can.",
                    **_decided_fields(conn, approval_id)}
        return {"id": approval_id, "decision": decision, "resumed": False, "status": "closed", "park": park.id,
                "note": "Closed. Nothing was run.", **_decided_fields(conn, approval_id)}
    try:
        parks_mod.check_to_allow(conn, row, park, how)
    except parks_mod.ParkRefused as exc:
        raise HTTPException(exc.status, exc.body()) from exc
    if not parks_mod.hold(park.id):
        raise HTTPException(409, {"error": "going", "detail": "This step is already being run."})
    try:
        try:
            capability = turn_mod.begin_perform(park.id)
        except turn_mod.PerformRefused as exc:
            raise HTTPException(409, {"error": "not_ready", "detail": exc.says}) from exc
        try:
            decided = approvals_store.decide(conn, approval_id, "approved", by=decided_by, reason=reason, scope=None,
                                             shown=body.get("content_sha256"), judged=judged)
        except (approvals_store.CardUnverified, approvals_store.ShownChanged) as exc:
            gateway_client.settle_park(park.id, str(approval_id))                    # the capability just minted is of no use to anyone
            raise HTTPException(409, {"error": "unverified" if isinstance(exc, approvals_store.CardUnverified) else "changed",
                                      "detail": str(exc), "hint": "deny it; the text on the card is not the action"}) from exc
        if not decided:
            gateway_client.settle_park(park.id, str(approval_id))
            raise HTTPException(409, "that approval is not pending")
    except BaseException:
        parks_mod.release(park.id)
        raise
    tap = parks_mod.tap_of(conn, approval_id)
    parks_mod.start(request.app.state.openassist_db, park, approval_id, tap, str(capability))
    return {"id": approval_id, "decision": decision, "resumed": False, "status": "performing", "park": park.id,
            "note": "Running that one step now. The card will say what the agent reported.", **_decided_fields(conn, approval_id)}


async def _carried_on(request: Request, conn, approval_id: int, decision: str, trace_id: str,
                      *, here: bool = False, **said) -> dict:
    """The run behind a decided card carries on, and the tap is answered WHEN ITS LEG IS TAKEN UP, not
    when the leg ends: `resumed: true, status: "running"`, and the leg's ending is on the run's stream
    (`runs/{id}/stream`), where the transcript is written at the end (`finish`)."""
    # A leg runs as long as its work does (a slow local model, a long page read, several more model
    # calls), and the browser gives a request 20 seconds: an answer that waited for the end read as
    # a tap that failed, put the verbs back, and let the owner decide the same card twice.
    #
    # A BACKGROUND TASK'S LEG is started and answered the same way (`_in_the_background`). A leg that
    # ended before it could be called taken (a stand-in that returns at once, a resume that lost its
    # claim) is answered with its ending, as it always was.
    background = _in_the_background(request, conn, approval_id, decision, trace_id, here=here, **said)
    if background is not None:
        return background
    # NOTHING OF THIS CONNECTION'S IS LEFT PENDING while the leg's own connections write the run.
    conn.commit()
    private = private_link(request)
    try:
        ended = await relay_mod.resume_taken(
            request.app.state.openassist_db, trace_id, here=here,
            finish=lambda work_conn, outcome: _record_assistant_turn(work_conn, trace_id, outcome, private_link=private))
    except relay_mod.ResumeInFlight:
        # ONE LEG PER RUN: another tap of this card (a Deny tapped twice, a retry of the first) is already starting it, and a second mint would cut its capability.
        raise HTTPException(409, "that approval is not pending") from None
    except Exception as exc:                                              # noqa: BLE001
        if _going(conn, trace_id):
            return _already_resuming(conn, approval_id, decision, trace_id)
        return _decided_not_resumed(conn, approval_id, decision, trace_id, exc, db_path=request.app.state.openassist_db)
    if getattr(ended, "superseded_underneath", False):
        return _already_resuming(conn, approval_id, decision, trace_id)
    if ended is None:
        return {"id": approval_id, "decision": decision, "resumed": True, **said,
                "trace_id": trace_id, "status": "running", **_decided_fields(conn, approval_id)}
    return {"id": approval_id, "decision": decision, "resumed": True, **said,
            "trace_id": ended.trace_id, "status": ended.status, "output": ended.output,
            **_decided_fields(conn, approval_id)}


async def _deny_again(request: Request, conn, approval_id: int, row) -> dict | None:
    """A Deny tapped again on a card whose first Deny was recorded and whose run could not be carried on (`_decided_not_resumed`): the same
    resume is tried once more. It decides nothing new and it can only continue what the first Deny already skipped, so the held call
    never runs, whatever the answer; and a run that is not still paused on that one skipped call (it moved on, it is going, it ended)
    gets None, which is the ordinary "not pending"."""
    if not row["trace_id"]:
        return None
    held = replay_mod.last_checkpoint(conn, row["trace_id"], "pending_approval")
    if not (isinstance(held, dict) and held.get("skipped") and not held.get("done") and held.get("span_id") == row["span_id"]):
        return None
    plan = replay_mod.plan_resume(conn, row["trace_id"])
    if not plan.resumable or plan.status in cancel_mod.UNSETTLED:
        return None
    return await _carried_on(request, conn, approval_id, "denied", row["trace_id"], skipped=True)


def _in_the_background(request: Request, conn, approval_id: int, decision: str,
                       trace_id: str, *, here: bool = False, **said) -> dict | None:
    """A background task's card: the leg is started and the tap answered AT ONCE (a leg can run
    fifteen minutes). None for any other run, whose leg is started and answered when it is taken up
    (`_carried_on`)."""
    # The claim is `resume_run`'s compare-and-swap, so a second resume of the same card starts
    # nothing and is answered 409 moot.

    if not subagents_mod.is_subagent(conn, trace_id):
        return None
    try:
        started = subagents_mod.resume_in_the_background(
            conn, trace_id, here=here, db_path=request.app.state.openassist_db)
    except cell_client.CellRefused as exc:
        if exc.status != 409:
            return _decided_not_resumed(conn, approval_id, decision, trace_id, exc)
        started = False
    except Exception as exc:                                              # noqa: BLE001
        return _decided_not_resumed(conn, approval_id, decision, trace_id, exc)
    if not started:
        raise HTTPException(409, {"error": "moot", "trace_id": trace_id,
                                  "detail": "this background task was already resumed or "
                                            "has ended; nothing more was started"})
    return {"id": approval_id, "decision": decision, "resumed": True, "background": True,
            "trace_id": trace_id, **said, **_decided_fields(conn, approval_id)}


#: What a tap on a withdrawn card is told, by why it was withdrawn (`supersede`).
_WITHDRAWN_NOTE = {
    supersede_mod.CHALLENGED: "This card was withdrawn — the reviewer challenged the call and "
                              "the run moved on. The card for the call it is waiting on is "
                              "the newest one.",
    supersede_mod.SUPERSEDED: "This card was withdrawn — a later call in the same run "
                              "replaced it. The card for the call it is waiting on is the "
                              "newest one.",
}

#: What the second tap on one pause is told: the first tap's resume has the run.
ALREADY_RESUMING = "Already resuming — the first tap took it."


def _withdrawn_if_stale(conn, approval_id: int, row) -> dict | None:
    """The answer for a card whose run waits on a different call, or None to decide it."""
    if row is None or not row["trace_id"]:
        return None
    live = supersede_mod.live_span(conn, row["trace_id"])
    if live is None or row["span_id"] == live:
        return None
    if approval_id not in supersede_mod.withdraw_superseded(conn, row["trace_id"],
                                                            parked=False):
        return None                       # already closed: `decide()` answers it, below
    said = reads.card_state(conn, approval_id)["decided_reason"]
    return {"id": approval_id, "resumed": False, "trace_id": row["trace_id"],
            "status": "withdrawn", "reason": said,
            "note": _WITHDRAWN_NOTE.get(said, _WITHDRAWN_NOTE[supersede_mod.SUPERSEDED])}


def _going(conn, trace_id: str) -> bool:
    """The run is still going: its row says so, or its last leg has not let go of it (`relay.leg_in_flight`), when a resume would be refused
    after the tap had already been recorded."""
    return reads.run_status(conn, trace_id) in cancel_mod.UNSETTLED or relay_mod.leg_in_flight(trace_id)


def _already_resuming(conn, approval_id: int, decision: str, trace_id: str) -> dict:
    """The run is already going — another tap's leg. THIS tap's `decide()` stamped the row
    before that was found, so the answer carries what it recorded (`_decided_fields`)."""
    return {"id": approval_id, "decision": decision, "resumed": False,
            "trace_id": trace_id, "status": "running", "note": ALREADY_RESUMING,
            **_decided_fields(conn, approval_id)}


def _decided_fields(conn, approval_id: int) -> dict:
    """`span_id, decided_at, decided_via, scope` off the row `decide()` just stamped, so the tap's
    answer says what a reload will show (`reads.trace.steps_of`, `frames.resumed_frame`)."""
    # Spread into EVERY shape this tap decided, `running` included, and into none of the others:
    # `withdrawn` was closed by the run moving on, and a 409 carries an error body (`{error,
    # detail}`, or a bare `detail` string for "not pending"), never a `DecideResult` one.
    return reads.decided_fields(conn, approval_id)


#: What a route answers when the decision is recorded and the resume did not happen.
def _decided_not_resumed(conn, approval_id: int, decision: str, trace_id: str,
                         exc: Exception, *, db_path=None) -> dict:
    """The decision stands and the run is still paused. A Deny is recovered by tapping Deny again (the Still paused list). An Approve has no tap left on its card, so
    when the sentinel or the room could not be reached the resume is tried again by itself (`core.agent.loop.resume_retry`) and the pause bubble says so; for any other
    reason nothing will, and the sentence says that instead of promising a control that does not exist."""
    if decision == "denied":
        said = ("Your Deny is recorded, so the held call will not run. The run is still paused: the process that runs turns could not be "
                "reached. Tap Deny again once it is back, or send a message to close the run.")
    else:
        unreachable = isinstance(exc, (turn_mod.MintUnavailable, cell_client.CellUnavailable))
        card = reads.decided_fields(conn, approval_id)
        retrying = (unreachable and db_path is not None and bool(card) and not subagents_mod.is_subagent(conn, trace_id)
                    and resume_retry_mod.keep_trying(db_path, trace_id, card["span_id"]))
        if retrying:
            sentinel = isinstance(exc, turn_mod.MintUnavailable)
            said = resume_retry_mod.WAITING.format(why="the sentinel could not be reached" if sentinel else "the process that runs turns could not be reached",
                                                   back="the sentinel" if sentinel else "it")
        else:
            said = ("You approved this, and the run is still paused: it could not be carried on, so nothing ran. "
                    "Send a message in this chat to close the run.")
        if not subagents_mod.is_subagent(conn, trace_id):
            sessions_mod.settle_turn(conn, trace_id, said, "needs_approval")
    return {"id": approval_id, "decision": decision, "ok": False, "status": "failed",
            "resumed": False, "trace_id": trace_id,
            "error": f"{type(exc).__name__}: {exc}",
            "output": said,
            **_decided_fields(conn, approval_id)}


def _record_assistant_turn(conn, trace_id: str, outcome, *, private_link: bool = False) -> dict:
    """Record a resumed run's answer into its conversation through `sessions.record_outcome`, the
    one place that duty is spelled, and answer the cards the leg's `done` frame carries, read here at the door
    (`approvals_store.waiting_cards`): the room's own list cannot ask the sentinel's verdict, so it drew a mode card's
    Allow once as asking for the password while this door's list and its decide said one tap."""
    # `record_outcome` does both halves of the duty: it writes the assistant turn and
    # `remember_cli_session` carries the CLI session id onto the conversation. Every caller hands it
    # an outcome unconditionally, even one whose resume never ran because a stop won the race:
    # `record_outcome` skips that one (`outcome.stopped_underneath`), so this grows no check.
    sessions_mod.record_outcome(conn, trace_id, outcome, deliver_leg=subagents_mod.deliver_leg)
    return {"approvals": approvals_store.waiting_cards(conn, trace_id, private_link=private_link) if outcome.status == "needs_approval" else []}

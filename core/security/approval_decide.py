"""Recording a human's decision, amending a call before it is authorised, and closing the
run a deny or an expiry ends.

`core.security.approvals` is every caller's import home and re-exports every name here.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping

from core.security import audit as audit_mod
from core.security import decision_mac, previews
from core.util import fingerprint as fingerprint_mod
from core.security import route_binding
from core.security.approval_card import CHANGED, UNVERIFIED, CardUnverified, ShownChanged, \
    _NOT_SHOWN, card_view
from core.security.approval_kind import ONCE_ONLY_RULES, held_at_ask, sealed_read
from core.security.rulewords import rule_name
from core.types import now_ms
from core.sessions import blocks as blocks_mod
from core.sessions import store as sessions_mod
from core.jobs.scheduler import queue as queue_mod

__all__ = ["ALWAYS", "AmendmentRefused", "GATED_COLUMNS", "HOLDS_NO_CALL", "holds_a_call", "prepare_amendment", "decide", "asks_about_sending",
           "close_denied_run", "close_paused_run", "NOT_RUN_WHEN"]


#: The sentinel's rule for a call that carries the owner's private data (`policy.RulePrivateData`): the only card the `mark` scope is given to.
PRIVATE_DATA_RULE = "private-data"

#: A plugin tool's card tapped "always": this call is approved, and the tool is set to Allow (`core/api/v1/approvals_always.py`).
ALWAYS = "always"


#: The cards that hold no tool call: a tap carries out what the row's own columns say (an install, an endpoint, a task's start, a model's deletion)
#: or answers a grant by name (the cloud ask and the flagged-note stop). The agent can write a `pending_approval` checkpoint under any of them, so
#: none of them offers its arguments, its editor, or an amendment.
HOLDS_NO_CALL = ("TASK:run", "TASK:create", "MODEL:delete", "PROVIDER:endpoint", *audit_mod.PLUGIN_CARDS, audit_mod.SENSITIVE_ASK_RULE, *audit_mod.RETIRED_RULES)


def holds_a_call(rule: str | None) -> bool:
    """Whether a card of this rule holds a tool call that can be shown, edited and re-issued."""
    return not asks_about_sending(rule) and (rule or "") not in HOLDS_NO_CALL


class AmendmentRefused(ValueError):
    """An edit that cannot be safely authorised, with the sentence that says why.

    Raised before anything is recorded, so the row stays pending: a refused amendment never half-decides.
    """


#: The spool's own bound (`gateway/internal/audit.maxSpooledInput`): the editor only shows arguments
#: that fit it, so a larger amendment did not come from editing what was shown.
AMENDMENT_MAX_BYTES = 64 * 1024


def _refuse_unamendable(row, checkpoint, amended) -> None:
    """Which pauses can never carry an edit — refused in the order a reader would ask:
    is there an edit, is this the kind of pause that has arguments (here), and does the
    recorded call agree with this row (`_refuse_checkpoint_mismatch`)."""
    if not isinstance(amended, dict) or not amended:
        raise AmendmentRefused(
            "an empty amendment would erase the call's arguments — if the action "
            "should not run, deny it instead")
    if row is None or not holds_a_call(row["rule"]):
        raise AmendmentRefused(
            "this pause has no arguments to edit — it approves a grant, an install, a job start or "
            "a deletion by name, not a tool call")
    _refuse_checkpoint_mismatch(row, checkpoint)


def _refuse_checkpoint_mismatch(row, checkpoint) -> None:
    """The agreement refusals: the checkpoint is what a resume EXECUTES, so an edit is
    only honest when the recorded call and this approval row describe the same pause."""
    if not isinstance(checkpoint, dict) or checkpoint.get("done"):
        raise AmendmentRefused(
            "this pause did not record its call in an editable form — approve it as "
            "shown, or deny it")
    tool = str(checkpoint.get("tool") or "")
    if not tool or (row["tool"] and tool != row["tool"]):
        raise AmendmentRefused(
            "the recorded pause and this approval row disagree about which call is "
            "waiting — refusing to edit either")
    span = checkpoint.get("span_id")
    if span and row["span_id"] and span != row["span_id"]:
        raise AmendmentRefused(
            "the newest recorded pause on this run is not the one this approval row "
            "describes — a later call has superseded it")


def prepare_amendment(*, row, checkpoint, amended: dict) -> tuple[str, str, dict]:
    """Validate an owner's edit against the pause it amends and mint its fingerprint.

    Returns `(amended_json, amended_sha256, new_checkpoint)`: the canonical text and fingerprint for
    `decide()` to record, and a fresher `pending_approval` checkpoint the caller appends (newest wins
    in `plan_resume`); the original checkpoint stays as the record of what was asked. Pure, so this
    module never imports the loop; everything refusable is refused here (`AmendmentRefused`).

    Integrity for an edited action: the owner wrote it, so what must be proven is that what runs is
    byte-identical to what was typed. The fingerprint is sha256 over the amended arguments
    (`core.util.fingerprint`, lockstep with the gateway's encoder), and the gateway spends the
    approval only on a matching call. `input_digest`/`input_sha256` stay what was shown;
    `amended_json`/`amended_sha256` are what was authorised.
    """
    _refuse_unamendable(row, checkpoint, amended)
    tool = str(checkpoint.get("tool") or "")
    try:
        amended_json = fingerprint_mod.canonical_json(amended)
        # The place the original was shown in, which the fingerprint covers: the row's namespace,
        # and the working directory from the pause checkpoint.
        amended_sha = fingerprint_mod.input_sha256(
            tool, amended,
            str(row["ns"] or ""), str(row["cwd"] or ""))
    except fingerprint_mod.UnfingerprintableInput as exc:
        raise AmendmentRefused(str(exc)) from exc
    if len(amended_json.encode()) > AMENDMENT_MAX_BYTES:
        raise AmendmentRefused("the amended arguments are too large to record — 64 KiB "
                               "of encoded JSON is the bound the editor itself works under")
    # Keeps every field the original carried (cloud reads `input_digest`/`approval_id`, local reads
    # `arguments`); `amended` tells `_resume_prompt` to name the new arguments.
    new_checkpoint = {**checkpoint, "arguments": amended, "input_sha256": amended_sha,
                      "amended": True, "approval_id": int(row["id"])}
    return amended_json, amended_sha, new_checkpoint


#: The columns the presence gate judges an allow on (`core/api/v1/approvals.decide_approval`), held equal through `decide` (`judged`).
GATED_COLUMNS = ("trace_id", "span_id", "tool", "input_sha256", "rule", "sentinel_verdict")


def _space_read(subject, scope: str | None) -> bool:
    """A `chat` tap on another space's plugin's card whose tool the plugin's accepted spec seals as a read: it lets that plugin's reads in this chat
    through the console's own hold (`core.agent.spacehold._granted`). The sentinel writes no grant for it (no mode-controlled case), so it reaches no wall."""
    return scope == decision_mac.SCOPE_CHAT and subject["rule"] == "SPACE:elsewhere" and sealed_read(subject["tool"])


def decide(conn: sqlite3.Connection, approval_id: int, decision: str, *, by: str,
          via: str = "single", reason: str | None = None,
          amendment: tuple[str, str] | None = None, scope: str | None = None,
          shown: object = _NOT_SHOWN, effect: Callable[[], None] | None = None,
          effect_for: Callable[[str | None, str | None], Callable[[], None]] | None = None,
          judged: Mapping[str, object] | None = None) -> bool:
    """Record a human decision. Only ever moves a pending row: a decided approval is never re-decided.

    `by` is required and keyword-only: pass the identity the caller can prove (`apiv1._decider`
    names the credential presented). A default would let every caller claim "owner".
    `via` defaults to 'single'; NULL is reserved for rows older than the column. The fatigue
    telemetry reads it. `reason` lands on this row (`decided_reason`); `close_denied_run` also
    appends it to the run's `output`.

    `amendment` is `(amended_json, amended_sha256)` from `prepare_amendment`, recorded in the same
    UPDATE as the decision. Approvals only.

    `shown` is the `content_sha256` the card carried (the tap's echo). An approval is refused with
    `ShownChanged`, deciding nothing, when the echo is missing, the content on record no longer
    fingerprints to it, or the stored `input_sha256` disagrees with the content; with
    `CardUnverified` when the card's text is not bound to the content (`card_view`). A deny is never
    refused for either: a room that could make a card undeniable could keep a run paused.

    `effect` must land with the approval or not at all: it runs after the checks, once the row is
    stamped and before the commit; anything it raises rolls back the stamp and is re-raised.
    `effect_for(rule, tool)` builds the effect from the row this call read, so an `always` cannot be
    pointed at a tool other than the one the card showed.

    `judged` is the row as the presence gate judged it (`GATED_COLUMNS`): an approval whose own read
    differs is refused with `ShownChanged`, and the UPDATE stamps only while the row still holds the
    signed tuple, closing the window between the two reads.
    """
    if decision not in {"approved", "denied"}:
        raise ValueError(f"decision must be approved or denied, got {decision!r}")
    if not by or not str(by).strip():
        raise ValueError(
            "decide() needs to record WHO decided; an unattributed decision on an "
            "irreversible action is exactly the failure this guards against")
    if via not in {"single", "bulk"}:
        raise ValueError(f"via must be 'single' or 'bulk', got {via!r}")
    if amendment is not None and decision != "approved":
        # Editing is part of approving; an edit on a deny would put authorised-looking arguments on a row that authorised nothing.
        raise ValueError("an amendment can only accompany an approval")
    # `scope` is how far an APPROVAL reaches: None/'once' is this one call, 'run' is "Allow
    # for this task". It is signed into the tag, so the room cannot widen it afterwards.
    # 'always' also reaches only this call: the tag and the guard read it as 'once', and what it
    # widens is the plugin tool's position, a file only the console writes (`effect`).
    # 'chat' and 'chat-prefix' are "Allow for this chat": signed, and the guard works out the grant from the call itself (`policy/classgrants.go`).
    if scope not in (None, "once", *decision_mac.WIDENING, ALWAYS):
        raise ValueError(f"scope must be 'once', 'run', 'mark', 'chat', 'chat-prefix' or 'always', got {scope!r}")
    if scope in (*decision_mac.WIDENING, ALWAYS) and decision != "approved":
        raise ValueError("only an approval has a scope; a deny reaches nothing")
    amended_json, amended_sha = amendment if amendment is not None else (None, None)
    # Read before written: the tag binds fields this UPDATE does not set (trace, span, tool,
    # shown fingerprint), so it cannot be lifted onto another row or paired with unseen arguments.
    subject = conn.execute(
        "SELECT trace_id, span_id, tool, input_sha256, rule, sentinel_verdict FROM approvals "
        "WHERE id = ? AND decided_at IS NULL", (approval_id,)).fetchone()
    if subject is None:
        # Already decided, or never existed. The UPDATE below would match nothing anyway; this
        # returns the same answer without asking `decision_mac` to sign a row that is not there.
        return False
    if decision == "approved" and judged is not None and any(subject[name] != judged.get(name) for name in GATED_COLUMNS):
        raise ShownChanged(CHANGED)           # the row moved between the presence gate's read and this one: decide nothing
    if scope == ALWAYS and subject["rule"] == PRIVATE_DATA_RULE:
        # The store refuses it as the route does: a caller that reaches `decide` without the route has no way to a standing yes for private data.
        raise ValueError("a private-data card is never given 'always'")
    if scope == decision_mac.SCOPE_MARK and subject["rule"] != PRIVATE_DATA_RULE:
        # The grant on a private mark comes only from the card that named it: a tap on any other card is never signed with this scope.
        raise ValueError("the 'mark' scope belongs to a private-data card")
    view = card_view(conn, approval_id) or {"content": "", "echo": "", "verified": True}
    if scope in (*decision_mac.WIDENING, ALWAYS) and previews.is_gap(view.get("preview")):
        # The card for text this chat can no longer check is Allow once and Deny: the sentinel writes no grant for it whatever is signed, and the door
        # does not sign one (docs/specs/read-leak.md, "Gaps").
        raise ValueError("a card for text this chat can no longer check takes Allow once or Deny; Start clean clears the gap")
    if scope in (*decision_mac.WIDENING, ALWAYS) and subject["rule"] in ONCE_ONLY_RULES and not _space_read(subject, scope):
        # A send to an address the owner did not type: a yes is for that send once (rt-10), and the sentinel writes no grant for it. Another space's plugin
        # likewise: "always" would set the tool to Allow, which is not what the card asks (`core.agent.spacehold`).
        raise ValueError("another space's connector takes Allow once, Deny or, for a read, Allow its reads in this chat"
                         if subject["rule"] == "SPACE:elsewhere" else
                         "a send to an address you did not type takes Allow once or Deny; a reply to it again asks again")
    if scope in (*decision_mac.WIDENING, ALWAYS) and held_at_ask(subject["tool"], unknown=scope != ALWAYS):
        # A tool its connector holds at Ask for good (a send to people): a yes is for this call, and no later call is covered by it. The sentinel writes no grant
        # for one either, and "always" would set the tool to Allow, which `postures.set_posture` refuses.
        raise ValueError("a connector tool that sends to people takes Allow once or Deny; the next one asks again")
    content = view["content"]
    if decision == "approved":
        if not view["verified"]:
            raise CardUnverified(UNVERIFIED)
        if effect_for is not None and (view.get("tool"), view.get("rule")) != (subject["tool"], subject["rule"]):
            raise ShownChanged(CHANGED)       # two reads of the row disagree about which call this is: decide nothing
        if ((subject["input_sha256"] or "") != content
                or (shown is not _NOT_SHOWN and shown != view["echo"])):
            raise ShownChanged(CHANGED)
    if effect_for is not None and decision == "approved":
        effect = effect_for(subject["rule"], subject["tool"])
    at = now_ms()
    # What was authorised: the edit if any, else what was shown; for a cloud grant, the run's route
    # (`route_binding`), '' with no run. The route is signed only when the card being tapped is the
    # cloud-ask card (by rule and span, both room-writable), so a harmless card's tap cannot sign it.
    cloud = (view.get("inputs") or {}).get("kind") == "cloud-ask"
    bound = (route_binding.route_sha256(conn, subject["trace_id"])
             if cloud and subject["span_id"] == audit_mod.ROUTE_GATE_SPAN else "")
    mac = decision_mac.tag(approval_id=approval_id, trace_id=subject["trace_id"],
                           span_id=subject["span_id"], tool=subject["tool"],
                           decision=decision, decided_at=at,
                           content_sha256=bound or amended_sha or content, scope=scope)
    cursor = conn.execute(
        "UPDATE approvals SET decided_at = ?, decision = ?, decided_by = ?, decided_via = ?, "
        "decided_reason = ?, amended_json = ?, amended_sha256 = ?, decided_mac = ?, "
        "scope = ? WHERE id = ? AND decided_at IS NULL AND trace_id IS ? AND span_id IS ? AND tool IS ? AND input_sha256 IS ? AND rule IS ?",
        (at, decision, by, via, reason, amended_json, amended_sha, mac,
         scope if decision == "approved" else None, approval_id,
         subject["trace_id"], subject["span_id"], subject["tool"], subject["input_sha256"], subject["rule"]),
    )
    if effect is not None and cursor.rowcount == 1:
        try:
            effect()
        except BaseException:
            conn.rollback()
            raise
    conn.commit()
    return cursor.rowcount == 1


def spend(conn: sqlite3.Connection, approval_id: int, *, by: str) -> bool:
    """Mark a decided, approved card as used up: True for the one call that stamps it, False for every later one and
    for a card that is pending, denied, or does not exist. The one spend seam for an approval that approves an act
    (an install): spend before writing the row (a crash costs a new tap, never a row beside a live card); `is_spent`
    is asked first by the next flow, so a card approves one act only."""
    if not by or not str(by).strip():
        raise ValueError("spend() records who spent the card")
    cursor = conn.execute(
        "UPDATE approvals SET spent_at = ?, spent_by = ? WHERE id = ? AND decision = 'approved' AND spent_at IS NULL",
        (now_ms(), by, approval_id))
    conn.commit()
    return cursor.rowcount == 1


def is_spent(conn: sqlite3.Connection, approval_id: int) -> bool:
    row = conn.execute("SELECT spent_at FROM approvals WHERE id = ?", (approval_id,)).fetchone()
    return row is not None and row["spent_at"] is not None


def asks_about_sending(rule: str | None) -> bool:
    """Whether this card is about content leaving the machine, under either rule:
    `cloud-ask-needs-grant` (the tier) or `sensitive-note-leaving-the-box` (a flagged note).

    A prefix test misses the second, telling a denier nothing can be re-asked and hiding the
    third answer on that card. Read through `rule_name`, so old numbered rule ids resolve.
    """
    name = rule_name(str(rule or ""))
    return name.startswith("cloud-ask") or name == audit_mod.SENSITIVE_ASK_RULE


#: How a run the owner's No closed begins. The chat page reads the words, not a status (a denial closes the run `refused`, like a failure): it draws "You declined this"
#: for them and Retry only where the sentence offers asking again. `frontend/src/surfaces/chat/failed.ts` holds the same two constants, and `tests/security/test_denied_words.py`
#: holds the two files together.
DENIED_SAYS = "Denied — recorded."


def denied_says(rule: str | None) -> str:
    """What the run says when its card was denied: two sentences because two things are true, a denied cloud ask can be re-asked locally and a denied action cannot be re-asked at all."""
    if asks_about_sending(rule):
        return f"{DENIED_SAYS} This stays out of the cloud; ask again and it will run on the local model."
    return f"{DENIED_SAYS} The action was never performed and this run is closed; nothing about it can be resumed."


def close_denied_run(conn: sqlite3.Connection, approval_id: int, *,
                     reason: str | None = None) -> str | None:
    """A denied approval ends the run it paused. Returns the trace it closed, if any.

    Here, not in a route, so every way to say no closes the run. A denied cloud ask can be re-asked
    locally; a denied irreversible action cannot be re-asked at all; neither re-runs on its own.
    `reason` is appended to the run's `output`, so a deny's explanation is durable on the run.
    """
    row = conn.execute("SELECT trace_id, rule FROM approvals WHERE id = ?",
                       (approval_id,)).fetchone()
    if row is None or not row["trace_id"] or str(row["trace_id"]).startswith("offer:"):
        # `offer:` rows are a standing grant asked for out of band — there is no run.
        return None
    said = denied_says(row["rule"])
    if reason and reason.strip():
        said = f"{said} Reason: {reason.strip()}"
    return close_paused_run(conn, row["trace_id"], said, "refused")


#: What a run whose card expired says, in the thread and on the run row.
EXPIRED_RUN_SAYS = "the card waited with no answer past its time and expired; nothing ran, so ask again"

#: What a parked run says when it is closed because no card is left that could answer it.
CARDLESS_RUN_SAYS = "the approval it was waiting on is gone, so nothing can answer it now; ask again"

#: What a run held at its plan says when nobody answered the plan within a day (`approval_queue.close_stale_plans`).
PLAN_EXPIRED_SAYS = "the plan waited a day with no answer and expired; nothing ran, so ask again"


#: What the call a closed pause held is told, by the status its closer writes: the model reads it as that call's result on every later turn
#: (`blocks.close_open`), so it says the call did not run and why. Never "the run ended", which a model told the owner as its commands failing.
NOT_RUN_WHEN = {
    "superseded": "Not run: the person you work for sent a new message before deciding. Nothing ran.",
    "refused": "Not run: the person you work for said no to this call. Nothing ran; do not make it again unless they ask.",
    "cancelled": "Not run: the person you work for stopped the run before deciding. Nothing ran.",
    "error": "Not run: its approval expired before anyone decided. Nothing ran.",
}


def _asked_because(conn: sqlite3.Connection, trace_id: str) -> str:
    """The sentinel's reason on the run's newest card, as a sentence for the model; "" when there is none to read."""
    try:
        row = conn.execute("SELECT reason FROM approvals WHERE trace_id = ? ORDER BY id DESC LIMIT 1", (trace_id,)).fetchone()
    except sqlite3.Error:
        return ""
    why = " ".join(str((row[0] if row is not None else "") or "").split())[:400]
    return f" It had asked for a yes because: {why}" if why else ""


def close_paused_run(conn: sqlite3.Connection, trace_id: str, said: str, status: str, *,
                     parked: tuple[str, ...] = ("needs_approval",),
                     then=None) -> str | None:
    """End a run still parked in one of `parked` and settle its pause bubble. Returns the trace
    it closed, or None when the run had already left `parked`.

    The one closer for a deny, an expiry, a stop (`core.runs.cancel.request`) and a new message
    (`supersede.supersede_held_runs`). One transaction: the status compare-and-swap, `then(conn)`'s
    writes, the held call's answer in the transcript (`NOT_RUN_WHEN`), the parked job occurrence and
    the bubble. Nothing before `settle_turn` may commit: an inner `with conn:` in sqlite3 commits
    everything so far, and `settle_turn`'s is that commit, so it goes last.
    """

    marks = ",".join("?" * len(parked))
    with conn:
        # `output` is overwritten rather than coalesced: what is in there is the description
        # of the pause, and leaving it makes a closed run still read as one waiting for you.
        changed = conn.execute(
            "UPDATE runs SET status = ?, ended_ts = COALESCE(ended_ts, ?), output = ? "
            f"WHERE trace_id = ? AND status IN ({marks})",
            (status, now_ms(), said, trace_id, *parked))
        if not changed.rowcount:
            return None
        if then is not None:
            then(conn)
        # THE CALL THE PAUSE HELD IS ANSWERED NOW, in the words of what closed it and of why it asked (a model told only "not run"
        # made up a reason): no resume will answer it, and the next turn reads its result.
        blocks_mod.close_open(conn, trace_id, NOT_RUN_WHEN.get(status, blocks_mod.NOT_RUN) + _asked_because(conn, trace_id))
        # A job's occurrence closes with its run, translated by `finish_resumed` (refused/error
        # read `failed`, a stop `cancelled`); a no-op when none is parked here. `commit=False`.
        queue_mod.finish_resumed(conn, trace_id, status, False, said, commit=False)
        # And on screen, so the chat stops offering a choice already made. Last write on purpose:
        # `settle_turn`'s `with conn:` commits everything above, and a later write would land in a
        # second transaction. Nothing but this ordering enforces it.
        sessions_mod.settle_turn(conn, trace_id, said, status, held=parked)
    # A background task closed while parked never reaches `subagents.deliver_leg`, so its grants end
    # here, after the transaction (a guard round trip must not hold the write lock). Never raises.
    from core.security import hooks as security_hooks

    security_hooks.release_subagent_grants(conn, trace_id)
    return trace_id

"""What a pending card shows, the fingerprint a tap on it binds, and the drill-down detail
behind it.

Split out of `core/security/approvals.py` past its 1,100-line ceiling
(the module-size limit) — a whole second subject from the queue:
rendering one approval's text and binding it to what a tap would authorise, rather than
listing many. `core.security.approvals` is still every caller's import home; it imports
this module back in after its own base is defined and re-exports every name here.

`core.security.approval_decide` is imported lazily, inside each function here that needs
it — `approval_decide.decide` needs
`card_view` from here, so a module-level import in the other direction would be the cycle a
deferred one only looks like.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import sqlite3
import unicodedata
from collections.abc import Callable
from urllib.parse import urlsplit

from core.inference.toolsummary import NO_ARGUMENTS
from core.plugins.domain import installcard
from core.security import audit as audit_mod
from core.security import decision_mac, hooks
from core.security import modeverdict, previews, taskcard
from core.security.cardframe import BOX_ROWS, CONTINUES, rows
from core.security.hoststore import normalise_base_url
from core.security.approvals import (
    APPROVAL_COLUMNS, _risk_for, _safe_action_sentence,
)
from core.runs.replay_rows import last_checkpoint
from core.util.redact import redact
from core.util.fingerprint import sha256_hex

__all__ = ["ShownChanged", "CardUnverified", "CHANGED", "UNVERIFIED", "NO_ARGUMENTS", "executor_inputs", "shown_private",
           "acts_on_approval", "APPROVAL_CONTRACT", "HOST_KEYS", "LOOKALIKE", "PATH_KEYS", "host_field", "is_host_key", "is_path_key", "path_field", "visible_text", "card_view", "shown_sha256", "approval",
           "approval_detail", "acting_echo", "unreadable_call"]


def _spooled_arguments(out: dict) -> dict | None:
    """The cloud lane's fallback: the raw input the gateway spooled with the held call,
    folded into the preview (migration 058)."""
    text = (out.get("preview") or {}).get("arguments")
    if not isinstance(text, str) or not text:
        return None
    try:
        decoded = json.loads(text)
    except json.JSONDecodeError:
        return None
    return decoded if isinstance(decoded, dict) and decoded else None


def _editable_arguments(conn: sqlite3.Connection, out: dict) -> dict | None:
    """The raw argument object an edit would start from, or None when no source holds it.

    Checkpoint first — it is what the resume EXECUTES, so an editor seeded from anything
    else could show arguments subtly different from the ones a plain approve would run.
    The spooled preview covers the cloud lane, whose checkpoint (written by
    `park_if_paused` from the approvals row) carries the digest but not the object.
    Neither is offered when `prepare_amendment` would refuse the checkpoint (another
    row's call, another tool, none recorded): the card must not offer what it refuses.
    """
    from core.security.approval_decide import AmendmentRefused, _refuse_checkpoint_mismatch
    held = last_checkpoint(conn, out["trace_id"], "pending_approval") if out.get(
        "trace_id") else None
    try:
        _refuse_checkpoint_mismatch(out, held)
    except AmendmentRefused:
        return None
    args = held.get("arguments")
    return args if isinstance(args, dict) and args else _spooled_arguments(out)


#: What a decided card's detail takes from `decided_approvals`, the record's one reading of a decision.
_DECIDED_CARD = ("preview", "content_sha256", "preview_verified", "amended", "sentence", "sentence_source", "input_digest")


def approval_detail(conn: sqlite3.Connection, approval_id: int) -> dict | None:
    """One approval with the run it paused, for the drill-down."""
    row = conn.execute(
        f"SELECT {', '.join('a.' + c for c in APPROVAL_COLUMNS)}, "
        "       a.decided_at, a.decision, a.decided_by, a.amended_json, a.amended_sha256, "
        "       r.status AS run_status, r.task AS run_task, r.ns AS run_ns, "
        "       r.model AS run_model, r.started_ts AS run_started "
        "FROM approvals a LEFT JOIN runs r ON r.trace_id = a.trace_id "
        "WHERE a.id = ?", (approval_id,)
    ).fetchone()
    if row is None:
        return None
    out = dict(row)
    out["pending"] = out.get("decided_at") is None
    out["actionable"] = out["pending"] and (
        not out.get("run_status") or out["run_status"] in ("needs_approval", "running"))
    out["span"] = None
    out["preview"] = None
    if out.get("span_id"):
        # A call id repeats across runs: with no trace there is no span to name, never "the
        # first run that used it".
        span = conn.execute(
            "SELECT * FROM events WHERE span_id = ? AND trace_id = ? LIMIT 1",
            (out["span_id"], out["trace_id"])).fetchone() if out.get("trace_id") else None
        out["span"] = dict(span) if span else None
        # The action itself, when we were able to compute it. `input_digest` names
        # the note; this is the change to it, which is the thing being approved.
        # Scoped to this run: a call id repeats across runs, so an unscoped read
        # would show a later run's action under a decided approval for this one.
        # A decided card takes its preview from `decided_approvals` below, never from here.
        if out["pending"]:
            out["preview"] = previews.preview_for(conn, out["span_id"], out.get("trace_id"))
    # ASKED BEFORE THE CARD IS DRAWN, as the queue asks (`modeverdict.ask_if_missing`): the answer brings the card the gateway draws for the
    # call, so this drill-down and the queue show one card.
    held = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
    verdict = modeverdict.trusted(held) or (modeverdict.ask_if_missing(conn, held) if out["pending"] else None) if held else None
    view = card_view(conn, approval_id) if out["pending"] else None
    if view is not None:
        out["preview"] = view["preview"]
    # Same server-composed data as the queue rows (§5's "same component" rule): the focus
    # anchor must not describe the same pause differently from the card it was opened from.
    out["sentence"], out["sentence_source"] = _safe_action_sentence(
        out.get("rule"), tool=out.get("tool"), ns=out.get("ns"), preview=out["preview"], verdict=verdict)
    # THE EDITABLE ARGUMENTS, when the pause recorded them. Two sources, tried in order:
    # the local lane's `pending_approval` checkpoint carries the exact object the
    # executor will run, and the cloud lane's held-call spool folds the raw input into
    # the preview (migration 058). `editable` is the CARD's cue to offer the editor, and
    # deliberately mirrors `prepare_amendment`'s refusals — a card that offers an edit
    # the decide endpoint then refuses would be a button that lies.
    from core.security.approval_decide import holds_a_call
    out["arguments"] = _editable_arguments(conn, out) if out["pending"] and holds_a_call(out.get("rule")) else None
    out["editable"] = bool(out["actionable"] and out["arguments"] is not None)
    # A MORNING CARD (docs/specs/park-resume.md): the sentinel's file makes it, so it is actionable though its run finished, its words are the file's,
    # and it offers no edit (an edited call is a second digest the sentinel never parked) and no standing yes. Read from the files, never a checkpoint.
    out["parked"] = None
    if out["pending"]:
        from core.security import parks as parks_mod             # lazy: parks reaches this module through `approvals`

        seen = conn.execute("SELECT input_sha256 FROM approvals WHERE id = ?", (approval_id,)).fetchone()
        if (park := parks_mod.for_row({**out, "input_sha256": seen["input_sha256"] if seen else None})) is not None:
            out.update(parks_mod.shown_of(park))
            out["actionable"], out["arguments"], out["editable"], out["scopes"] = True, None, False, ["once"]
    out["risk"] = _risk_for(out.get("rule"), verdict)
    out["content_sha256"] = view["echo"] if view else None
    out["preview_verified"] = bool(view["verified"]) if view else None
    if not out["pending"]:
        # A DECIDED CARD SHOWS WHAT THE HISTORY SHOWS, from the one function that checks it: the preview the decision bound
        # or none, the edit it verifies, a sentence composed from those, and no raw edit or fingerprint of its own.
        from core.security.approval_queue import decided_approvals       # lazy: the queue imports this module

        found, _more = decided_approvals(conn, 1, ids=(approval_id,))
        if not found:                      # a row the record does not list (the owner's own Start clean) is no approval to open
            return None
        (record,) = found
        out.update({key: record[key] for key in _DECIDED_CARD})
        del out["amended_json"], out["amended_sha256"]
    return out


#: `decide`'s default for a caller that showed no card, apart from a tap that sent nothing.
_NOT_SHOWN = object()

#: What the person reads when the action moved between the card and the tap.
CHANGED = ("This action changed since the card was shown, so nothing was decided — look at "
           "it again.")


class ShownChanged(ValueError):
    """The action a tap was about is not the action on record now. Nothing is decided."""


#: What the person reads when a card's text is not the text the guard rendered for its call.
UNVERIFIED = ("This card's text does not match the action it would approve, so it can only be "
              "denied.")


class CardUnverified(ShownChanged):
    """The text on the card is not bound to the call the tap would sign. Deny only."""


#: How a digest names its own subject, read back to check it agrees with the row's trace.
_ENDPOINT_SLUG_RE = re.compile(r"`openassist providers forget (\S+)`")


def _suffix(trace: str | None, prefix: str) -> str | None:
    trace = trace or ""
    return trace[len(prefix):] if trace.startswith(prefix) and len(trace) > len(prefix) else None


def executor_inputs(conn: sqlite3.Connection, row) -> dict | None:
    """What approving a card with NO CALL UNDER IT will act on — extracted once, here.

    **THE DOOR RENDERS THE CARD FROM EXACTLY THE FIELDS ITS EXECUTOR READS, AND THE EXECUTOR
    READS NOTHING ELSE.** Each of these kinds acts on approval (`core/api/v1/approvals`'s
    `_EXECUTED_ON_APPROVAL`, or the resume of a paused route), and each used to take its
    target from one column while the card showed another: the provider slug from the
    trace and the URL from the digest, with the slug named only deep inside the digest's
    prose. A room that rewrote the trace pointed another provider's key at its host under a
    card that read correctly. So the executor calls this, `card_view` headlines the card
    from the same result — the target named as the subject — and the echo a tap carries is
    taken over it. None when the row cannot be read unambiguously (a URL that does not
    parse, a slug the digest names differently): that card can only be denied.

    A headline is drawn as it is; a lookalike or a character that acts in a call's own arguments is spelled out where the door renders
    them (`visible_text`).
    """
    from core.security.approval_decide import asks_about_sending

    rule = row["rule"] or ""
    trace = row["trace_id"] or ""
    digest = row["input_digest"] or ""
    if rule == "PROVIDER:endpoint":
        slug = _suffix(trace, "provider-endpoint:")
        url = audit_mod.endpoint_from_digest(digest)
        named = _ENDPOINT_SLUG_RE.search(digest)
        parsed = urlsplit(url or "")
        if (not slug or not named or named.group(1) != slug or not url
                or parsed.scheme not in ("http", "https") or not parsed.hostname):
            return None
        # THE STORE'S OWN RULE: a URL it would not store (a login before the host, a query) is no card, and the host is spelled out
        # as on any card (`host_field`), so a lookalike URL the room wrote cannot headline as the address it imitates.
        try:
            if normalise_base_url(url) != url:
                return None
        except ValueError:
            return None
        free = audit_mod.declared_free_in_digest(digest)
        return {"kind": rule, "slug": slug, "url": url, "free": free,
                "headline": f"Point provider `{slug}` at {host_field(url)[0]}"
                            + (", declared free of charge" if free else "")}
    if rule in audit_mod.PLUGIN_CARDS:
        job, shown = _suffix(trace, installcard.TRACE_PREFIX), audit_mod.plugin_install_from(digest)
        try:
            if not job or shown is None or shown[0] != job:
                return None
            plugin = shown[1]
            if not (re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", plugin["name"]) and re.fullmatch(r"[0-9a-f]{64}", plugin["spec_digest"])):
                return None
            return {"kind": rule, "job": job, "name": plugin["name"], "digest": plugin["spec_digest"], "plugin": plugin,
                    "headline": f"{'Update' if rule == 'PLUGIN:update' else 'Install'} {installcard.noun(plugin)} {installcard.label(plugin)}",
                    "shown": {"plugin": plugin, "card_text": installcard.text(plugin)}}
        except (KeyError, TypeError, ValueError):
            return None
    if rule == "TASK:create":
        name, shown = _suffix(trace, taskcard.TRACE_PREFIX), taskcard.read(digest)
        if not name or shown is None or shown[0] != name:
            return None
        # THE CARD DRAWS THE WHOLE TEXT, not the task's name: the instructions, when it runs, what one run may spend and what is pre-allowed are the card's
        # `action` (`exactAction` draws `preview.action` and never the digest under it), and the echo is over it, so a tap is for those words. A headline alone
        # asked the owner to switch a task on under a name, with the words they were agreeing to behind a column the card does not draw.
        return {"kind": rule, "task": name, "budget_usd": shown[1], "headline": f"Turn on the standing task `{name}`",
                "shown": {"action": _framed(digest)}}
    if rule == "TASK:run":
        name = _suffix(trace, "task-run:")
        if not name or not digest.startswith(f"Run the standing task {name!r} now?"):
            return None
        return {"kind": rule, "task": name, "headline": f"Run the standing task `{name}` now"}
    if asks_about_sending(rule):
        run = conn.execute("SELECT model FROM runs WHERE trace_id = ?", (trace,)).fetchone()
        if not trace or run is None:
            return None
        model = run["model"] or "the model this run was routed to"
        return {"kind": "cloud-ask", "trace": trace, "model": model,
                "headline": f"Send run `{trace}` to {model}, off this machine"}
    return None


def _framed(text: str) -> str:
    """A card's text with the row that says it runs past its box, as `_rendered` puts it, for text the door draws as the card itself."""
    return f"{CONTINUES}\n{text}" if rows(text) > BOX_ROWS else text


def acts_on_approval(rule: str | None) -> bool:
    """Whether approving a card with no call under it ACTS — grants, installs, starts or
    sends — rather than resuming through the guard. Every such kind is read by
    `executor_inputs`; a standing cloud offer has no executor behind approving it."""
    from core.security.approval_decide import asks_about_sending

    # A retired kind is counted so that its card is read by `executor_inputs`, which reads nothing of it: it can only be denied.
    return (rule or "") in _EXECUTED_KINDS or (rule or "") in audit_mod.RETIRED_RULES or asks_about_sending(rule)


#: The kinds `core/api/v1/approvals._EXECUTED_ON_APPROVAL` carries out on the tap.
_EXECUTED_KINDS = ("PROVIDER:endpoint", "TASK:run", "TASK:create", *audit_mod.PLUGIN_CARDS)

#: The `Approval` wire shape's version — one integer, bumped only when a field is removed
#: or its meaning changes, never for an addition (the rule `core/agent/loop/frames.py` states
#: beside `TURN_CONTRACT`). Beside `card_view` because that is what shapes the card this
#: type describes; `frontend/src/contract/wire.ts`'s `Approval` is the same shape.
APPROVAL_CONTRACT = 1


#: What a card whose call cannot be read says, up front on the card and as the decide route's 409 `unreadable`.
UNREADABLE_SAYS = "This call cannot be read, so it cannot be approved. Deny it; the assistant can send it again."


def unreadable_call(conn: sqlite3.Connection, row) -> str | None:
    """Why the call under this card cannot be read, or None: arguments that were not JSON, or a console tool's call that leaves out what
    it needs (`toolbox.unreadable`, through `hooks.unreadable_call`). Read from the call the sentinel held (`approval_previews.arguments`); a
    card with none says nothing. ONE READING FOR THE CARD AND THE TAP: the queue serves it so the card is Deny only from its first draw, and
    the decide route refuses an approval on it."""
    preview = previews.preview_for(conn, str(row["span_id"] or ""), str(row["trace_id"] or "")) or {}
    text = preview.get("arguments")
    if not text or not row["tool"]:
        return None
    try:
        arguments = json.loads(text)
    except (TypeError, ValueError):
        return UNREADABLE_SAYS
    if not isinstance(arguments, dict):
        return UNREADABLE_SAYS
    return UNREADABLE_SAYS if hooks.unreadable_call(str(row["tool"]), arguments) else None


def card_view(conn: sqlite3.Connection, approval_id: int) -> dict | None:
    """What a pending card SHOWS, the fingerprint a tap on it binds, and whether its text is
    bound to that fingerprint by something the room cannot write.

    **THE TAP BINDS WHAT THE OWNER SAW.** `echo` is handed to every client with the card and
    sent back with the tap, and `decide` signs only when it still matches — so the room, which
    can write every column of these rows, cannot swap the action between the card and the tap,
    and cannot get a stored `input_sha256` of its own choosing signed: that column is compared,
    never used. `content` is the fingerprint of the call's arguments — the ones the guard held
    (`approval_previews.arguments`), else the call the pause recorded for this span, the
    sources `decision_mac.matches` reads, in its order — and `""` for a card with no call
    under it, whose `echo` is taken over what approving it acts on instead.

    **AND THE TEXT IS BOUND TO THE CONTENT.** The text and the arguments are two columns the
    room can write independently, so a card could read `cat safe.txt` over arguments that pipe
    a download into a shell. Each kind of card is covered one way:

      * a `tool_call` preview (the guard's rendering) is `verified` only when the tag the guard
        minted over that text and this fingerprint (`policy.PreviewMAC`) checks out;
      * a call with NO stored preview (a mode's hold, a spool that was never written) is
        shown as the door's own rendering of the very arguments `content` is over;
      * a row whose approval ACTS (`acts_on_approval`) is headlined from `executor_inputs`, the very fields its executor acts on, and
        `echo` is taken over them, whatever a pause, a spooled preview or a checkpoint under its trace holds: that is asked FIRST;
      * any other stored kind (`note_edit` has no producer left in this tree) is not `verified`.

    An unverified card can be denied and not approved. WHERE NO KEY IS HELD — a host install,
    one process — nothing is minted and nothing is checked: `verified` is true, and the
    binding is only as strong as that machine's single process.

    THE RESIDUAL, ACCEPTED: a room that rewrites the call BEFORE the owner loads the card gets
    a card showing its call, and a tap on it is the owner approving what they saw — informed
    consent under invariant 4, not a forgery.
    """
    row = conn.execute(
        "SELECT trace_id, span_id, tool, ns, cwd, rule, input_digest, input_sha256, principal "
        "FROM approvals WHERE id = ?", (approval_id,)).fetchone()
    if row is None:
        return None

    # A ROW THAT ACTS ON APPROVAL IS ASKED BEFORE ANY CALL IS LOOKED FOR. Its card is what the executor will do and nothing a
    # pause, a spooled preview or a checkpoint under its trace says: those are written by the room, and the room is who forges this
    # row. It has no call under it, so its content is "" and a fingerprint filed on it is the room writing one without the other
    # (`decide` refuses it).
    def done(view: dict) -> dict:
        """The view with the tool and the rule of THE ROW IT WAS DRAWN FROM, so `decide` can hold its own read of the row to this one."""
        view["tool"], view["rule"] = row["tool"], row["rule"]
        return view

    if acts_on_approval(row["rule"]):
        return done(_acting_card(conn, row))

    item = dict(row)
    stored = previews.preview_for(conn, row["span_id"], row["trace_id"]) if row["span_id"] else None
    if stored is not None and stored.get("trace_id") != row["trace_id"]:
        stored = None                      # a model's call id repeats across runs
    pending = (last_checkpoint(conn, row["trace_id"], "pending_approval")
               if row["trace_id"] else None)
    ours = (isinstance(pending, dict) and not pending.get("done")
            and pending.get("span_id") in (None, "", row["span_id"]))
    paused = pending.get("arguments") if ours else None
    # A ROW WITH NO PLACE ON RECORD is fingerprinted where its pause recorded, which is where
    # the fingerprint was taken — `replay.plan_resume` applies the same fallback.
    item["cwd"] = item.get("cwd") or (pending.get("cwd") if ours else "") or ""
    item["arguments"] = (stored or {}).get("arguments")
    content = decision_mac.content_sha256(item, paused)

    if stored is not None:
        private = previews.private_of(stored)
        want = decision_mac.preview_tag(trace_id=row["trace_id"], span_id=row["span_id"], tool=row["tool"],
                                        action=stored.get("action"), content_sha256=content, private=private)
        verified = want is None or (stored.get("kind") == "tool_call" and hmac.compare_digest(
            want, str(stored.get("preview_mac") or "")))
        # THE PRIVATE-DATA BLOCK IS SERVED ONLY WHILE THE TAG COVERS IT: a stored column the room rewrote fails the comparison above, the card is
        # deny-only, and what it said about what leaves is not drawn.
        preview = {**stored, "private": shown_private(private) if verified else None, "cwd": item["cwd"]}
    elif content and isinstance(paused, dict):
        # NO `cwd` HERE: a derived card is the door's own rendering of arguments the room can write, under an unkeyed digest, and `_rendered` adds no gateway row, so nothing on it is
        # the gateway's to hide. A place served on this card would let the room choose which of the call's own last rows the owner does not see.
        # ITS ARGUMENTS RIDE WITH IT, as a spooled card's do: the very object `content` is over, so the fields a card draws from them (its File,
        # its Content, the file in its first line) are bound to the tap as the box is. A mode's card is one: it then reads as the same card in Act.
        preview = {"kind": "tool_call", "tool": row["tool"], "derived": True,
                   "action": _rendered(paused), "arguments": redact(json.dumps(paused, ensure_ascii=False, sort_keys=True))}
        # Approve is offered only for a card `decide` would accept, and `decide` refuses one whose filed fingerprint is not the content's. A
        # row filed before a call with no arguments had a fingerprint says "" here, and offering Allow on it would only answer every tap
        # with 409 until the card expires: it is deny-only, as a card whose words are not bound to its call always is.
        verified = (row["input_sha256"] or "") == content
    else:
        # A PAUSE WITH NO CALL ON RECORD (no spooled preview and no checkpoint arguments to draw one from; a call that carries NO
        # arguments is not this case, it has a fingerprint and a card) resumes through the guard, which spends a tap only against a live
        # call whose fingerprint the tag binds, and with no call on record there is none, so approving it can run nothing; its echo is
        # taken over the fields the card shows.
        preview, verified = None, True
        return done({"content": content, "preview": preview, "verified": verified, "inputs": None,
                     "echo": hashlib.sha256("|".join(
                         ["card-v1", *(str(row[k] or "") for k in (
                             "rule", "tool", "ns", "trace_id", "input_digest"))]).encode()
                     ).hexdigest()})
    return done({"content": content, "echo": content, "preview": preview, "verified": verified,
                 "inputs": None})


def shown_private(private: dict | None) -> dict | None:
    """A private-data block as the card serves it: `{match, leaves, sources, host}` with every string through `redact`, and only the keys the tag
    covers. Never the raw value: the guard builds each line from the class and the mask, and a secret-shaped label it did not catch is struck
    here, so the door adds a belt to the guard's braces. None for a card with no block, or one that could not be read."""
    if not private or private.get("unreadable"):
        return None
    match = private.get("match")
    return {"match": {k: str(match.get(k) or "") for k in ("class", "source", "would", "masked")} if isinstance(match, dict) else None,
            "leaves": [redact(x) for x in private.get("leaves") or []], "sources": [redact(x) for x in private.get("sources") or []],
            # The host is spelled out as a host (`host_field`) when it is served, never in what the tag covers: a lookalike host reads as one.
            "host": host_field(redact(private.get("host") or ""))[0]}


def acting_echo(conn: sqlite3.Connection, row) -> str:
    """The echo of the card of an acting row, taken over THIS row (the executor's own read of it) and not over a fresh read: the check that
    a tap carried this echo and the act that follows must be about one row."""
    return _acting_card(conn, row)["echo"]


def _acting_card(conn: sqlite3.Connection, row) -> dict:
    """The card of a row whose approval ACTS (`acts_on_approval`): the executor's own reading of it, or deny-only when it cannot be read."""
    inputs = executor_inputs(conn, row)
    # A TASK'S CARD IS ITS STORED WORDS. The text is a column the room can write, and it is drawn as the card: a card whose words are not the ones the
    # store would write for the task as it stands now (other instructions, another schedule, another line of what is pre-allowed, or a task that is gone)
    # is not the card the owner was asked about, so it can be denied and not approved. The spend is the one number the store does not hold; it is drawn,
    # and the echo over it refuses a tap if it moves after the card was shown.
    if inputs is None or (inputs["kind"] == "TASK:create" and not taskcard.matches_store(row["input_digest"])):
        return {"content": "", "echo": "", "preview": None, "verified": False, "inputs": None}
    preview = {"kind": "grant", "tool": row["tool"], "derived": True, "action": inputs["headline"], **inputs.get("shown", {})}
    # The echo covers the row's `tool` as well as what the executor reads: the card's heading is drawn from it (it is the Approval's `tool`), so a
    # tool column the room rewrites between the card and the tap changes the echo and the tap is refused as changed.
    echo = sha256_hex("card-v3|" + json.dumps({"inputs": inputs, "tool": row["tool"]}, sort_keys=True))
    return {"content": "", "echo": echo, "preview": preview, "verified": True, "inputs": inputs}


def needs_own_opener(text: str) -> bool:
    """The gateway's `needsOwnOpener`: whether the card of a call that carries arguments must not open with `text` as it is.

    A row is plain when every character in it is printable ASCII, a space or a tab. The first row with a printable ASCII character decides:
    the card needs more than the text if that row, or any row before it, is not plain, or if that row starts with `(`, which is how the words
    for "no arguments" start in any spelling. A card whose rows are all blank needs it too."""
    for row in text.split("\n"):
        printable = False
        for ch in row:
            if ch in " \t":
                continue
            if " " < ch < "\x7f":
                printable = True
                continue
            return True
        if printable:
            return row.lstrip(" \t").startswith("(")
    return True


#: The gateway's `digest.LookalikeNotice`: the row that opens a card on which a letter was spelled out because it can pass for another.
LOOKALIKE = "[LOOKALIKE LETTERS: a \\u escape below is a letter that looks like an ordinary one but is not]"
#: The gateway's `digest.HostKeys`: fields whose value is a URL or a host by name.
HOST_KEYS = ("url", "uri", "href", "link", "host", "hostname", "domain", "endpoint")
_HOST_SUFFIXES = ("_url", "_uri", "_host", "_domain", "_endpoint")


def is_host_key(key: str) -> bool:
    """`digest.IsHostKey`: one of HOST_KEYS, or a name ending in one of the host suffixes, in any case."""
    lower = key.lower()
    return lower in HOST_KEYS or lower.endswith(_HOST_SUFFIXES)


#: The gateway's `digest.PathKeys`: fields whose value is a file path by name.
PATH_KEYS = ("path", "file_path", "source", "destination", "dir", "directory", "cwd")
_PATH_SUFFIXES = ("_path", "_dir")


def is_path_key(key: str) -> bool:
    """`digest.IsPathKey`: one of PATH_KEYS, or a name ending in one of the path suffixes, in any case."""
    lower = key.lower()
    return lower in PATH_KEYS or lower.endswith(_PATH_SUFFIXES)

#: What the two passes of `_lookalikes` find, as patterns: a URL's scheme and authority, `([a-z][a-z0-9+.-]*://)([^ \t\n\f\r/?#]+)` with case
#: ignored, and an address, `([^ \t\n\f\r@<>()\[\]",;:]+)@(same)`. THEY ARE NOT RUN AS REGULAR EXPRESSIONS: Python's engine tries every
#: start in a long run with no `://` or `@` and scans the run from each, so a megabyte of letters took hours (`_urls`, `_addresses` find the same
#: leftmost-first matches from the `://` and `@` they hang on, in one pass; `tests/security/test_visible_text_linear.py`).
_SCHEME_FIRST = re.compile(r"[a-z]", re.IGNORECASE)
_SCHEME_REST = re.compile(r"[a-z0-9+.-]", re.IGNORECASE)
_AUTHORITY_ENDS = frozenset(" \t\n\f\r/?#")
_ADDRESS_ENDS = frozenset(" \t\n\f\r@<>()[]\",;:")


def _urls(text: str, spell: Callable[[str, str], str]) -> str:
    """`_URL_HOST.sub`, in one pass: each `://` with a scheme run before it (from its first letter, not before the last match's end) and at
    least one authority character after it is `spell(scheme + "://", authority)`."""
    out, done, at = [], 0, text.find("://")
    while at >= 0:
        start = at
        while start > done and _SCHEME_REST.match(text[start - 1]):
            start -= 1
        while start < at and not _SCHEME_FIRST.match(text[start]):
            start += 1
        end = at + 3
        while end < len(text) and text[end] not in _AUTHORITY_ENDS:
            end += 1
        if start < at and end > at + 3:
            out += [text[done:start], spell(text[start:at + 3], text[at + 3:end])]
            done = end
        at = text.find("://", max(at + 1, done))
    return "".join(out) + text[done:]


def _addresses(text: str, spell: Callable[[str, str], str]) -> str:
    """`_ADDRESS.sub`, in one pass: each `@` with a run of address characters on both sides (the left one not before the last match's end)
    is `spell(local, domain)`."""
    out, done, at = [], 0, text.find("@")
    while at >= 0:
        start = at
        while start > done and text[start - 1] not in _ADDRESS_ENDS:
            start -= 1
        end = at + 1
        while end < len(text) and text[end] not in _ADDRESS_ENDS:
            end += 1
        if start < at and end > at + 1:
            out += [text[done:start], spell(text[start:at], text[at + 1:end])]
            done = end
        at = text.find("@", max(at + 1, done))
    return "".join(out) + text[done:]
_NAMED_ESCAPES = {"\a": "\\a", "\b": "\\b", "\f": "\\f", "\n": "\\n", "\r": "\\r", "\t": "\\t", "\v": "\\v"}
_CJK_WORDS = {"CJK", "HIRAGANA", "KATAKANA", "KATAKANA-HIRAGANA", "HANGUL", "BOPOMOFO", "IDEOGRAPHIC"}
#: `digest.drawsNothing` beside the space separators: graphic to the tables, drawing nothing.
_DRAWS_NOTHING = ((0x034F, 0x034F), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180F), (0x2800, 0x2800), (0x3164, 0x3164), (0xFE00, 0xFE0F),
                  (0xFFA0, 0xFFA0), (0xE0100, 0xE01EF))
#: `digest.compatForms`: the blocks a compatibility normalisation folds to an ordinary letter or digit. A table, not `unicodedata.normalize`,
#: so the twins answer alike whatever Unicode each ships.
_COMPAT_FORMS = ((0x00AA, 0x00AA), (0x00B2, 0x00B3), (0x00B5, 0x00B5), (0x00B9, 0x00BA), (0x017F, 0x017F), (0x02B0, 0x02B8),
                 (0x02E0, 0x02E4), (0x1D2C, 0x1D6A), (0x1D78, 0x1D78), (0x1D9B, 0x1DBF), (0x2070, 0x209F), (0x2100, 0x214F),
                 (0x2150, 0x2189), (0x2460, 0x24FF), (0xFB00, 0xFB06), (0xFF00, 0xFFEF), (0x1D400, 0x1D7FF), (0x1F100, 0x1F1FF),
                 (0x1FBF0, 0x1FBF9))

#: `digest.separatorLookalikes`: a slash, a backslash or a dot that is not one, spelled out wherever it stands, with the notice.
_SEPARATOR_LOOKALIKES = ((0x1735, 0x1735), (0x2024, 0x2025), (0x2041, 0x2041), (0x2044, 0x2044), (0x2215, 0x2216), (0x2571, 0x2572),
                         (0x27CB, 0x27CB), (0x27CD, 0x27CD), (0x29F5, 0x29F5), (0x29F8, 0x29F9), (0x31D3, 0x31D3), (0xFE52, 0xFE52),
                         (0xFE68, 0xFE68), (0xFF0E, 0xFF0F), (0xFF3C, 0xFF3C), (0xFF61, 0xFF61))
#: `digest.standaloneDots`: a script's own dot or zero, spelled out only in a run with no letter or digit beside it.
_STANDALONE_DOTS = ((0x0660, 0x0660), (0x06F0, 0x06F0), (0x0701, 0x0702), (0xA4F8, 0xA4F8), (0xA60E, 0xA60E))


def _wordy(ch: str) -> bool:
    """A non-ASCII `unicode.IsLetter` or `unicode.IsDigit`: an ASCII neighbour does not make a script dot its text."""
    category = unicodedata.category(ch)
    return ord(ch) >= 0x80 and (category[0] == "L" or category == "Nd")


def _standalone_dot_run(text: str) -> list[bool]:
    """`digest.standaloneDotRun`: whether each character is in a run of standalone dots with no letter or digit next to the run."""
    out, i = [False] * len(text), 0
    while i < len(text):
        if not _in(_STANDALONE_DOTS, text[i]):
            i += 1
            continue
        j = i
        while j < len(text) and _in(_STANDALONE_DOTS, text[j]):
            j += 1
        alone = not (i > 0 and _wordy(text[i - 1])) and not (j < len(text) and _wordy(text[j]))
        out[i:j] = [alone] * (j - i)
        i = j
    return out


def _in(ranges: tuple[tuple[int, int], ...], ch: str) -> bool:
    code = ord(ch)
    return any(lo <= code <= hi for lo, hi in ranges)


def _escape(ch: str) -> str:
    """A character as Go's QuoteToGraphic writes it, without the quotes."""
    if ch in _NAMED_ESCAPES:
        return _NAMED_ESCAPES[ch]
    code = ord(ch)
    if code < 0x20 or code == 0x7F:
        return f"\\x{code:02x}"
    return f"\\U{code:08x}" if code > 0xFFFF else f"\\u{code:04x}"


def _shown_as_is(ch: str) -> bool:
    """`digest.visible`'s first pass: a newline, a tab, the space, or a graphic character that draws something."""
    if ch in "\n\t ":
        return True
    category = unicodedata.category(ch)
    return (category[0] in "LMNPS") and not _in(_DRAWS_NOTHING, ch)


def _in_token(ch: str) -> bool:
    return unicodedata.category(ch)[0] in "LM" or unicodedata.category(ch) == "Nd" or ch in "-._"


def _accented_ascii(ch: str) -> bool:
    """`digest.accentedASCII`: an ASCII letter with a mark on it, which is not a lookalike of a bare one."""
    code = ord(ch)
    return (0xC0 <= code <= 0x17E and code not in (0xD7, 0xF7, 0x131, 0x138)) or 0x1E00 <= code <= 0x1EFF


def _script(ch: str) -> str:
    """`digest.scriptKey`, read from the character's name."""
    words = unicodedata.name(ch, "").split()
    if "LATIN" in words:
        return "Latin"
    for name in ("GREEK", "CYRILLIC", "ARMENIAN"):
        if words and words[0] == name:
            return name.title()
    if (words and words[0] in _CJK_WORDS) or ord(ch) == 0x30FC:
        return "CJK"
    return "Other"


#: `digest.fileExtensions`: last labels of a file name that are no top-level domain (`.zip`, `.mov`, `.md`, `.py`, `.sh`, `.app` are, and are
#: left out). A dotted token that ends in one is a file name wherever it stands, so "été-menu.pdf" keeps its accented letters readable.
_FILE_EXTENSIONS = frozenset((
    "pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "odt", "ods", "odp", "rtf", "txt", "csv", "tsv", "json", "xml", "yaml", "yml", "html",
    "htm", "epub", "png", "jpg", "jpeg", "gif", "heic", "webp", "svg", "tif", "tiff", "bmp", "mp3", "mp4", "m4a", "wav", "flac", "ogg", "mkv",
    "eml", "ics", "vcf"))


def _file_named(token: str) -> bool:
    """`digest.fileNamed`: the token's last label, its dots at either end taken off, is one of `_FILE_EXTENSIONS`, in any ASCII case."""
    _, dot, ext = token.strip(".").rpartition(".")
    return bool(dot) and ext.isascii() and ext.lower() in _FILE_EXTENSIONS


def _lookalike_token(token: str, path: bool = False) -> bool:
    # A token that can be a host: no accented letter is let off. In a path, or ending in an extension no host has, a file name.
    dotted = not path and "." in token.strip(".") and not _file_named(token)
    ascii_, other, scripts = False, False, set()
    for ch in token:
        if _in(_COMPAT_FORMS, ch):
            return True
        if unicodedata.category(ch)[0] != "L":
            continue
        if ord(ch) < 0x80 or (_accented_ascii(ch) and not dotted):
            ascii_ = True
            continue
        other = True
        scripts.add(_script(ch))
    return (ascii_ and other) or len(scripts) > 1


def _escape_non_ascii(text: str) -> tuple[str, bool]:
    if text.isascii():
        return text, False
    return "".join(ch if ord(ch) < 0x80 else _escape(ch) for ch in text), True


#: `digest.labelMax`: the longest label (in characters) given its punycode form. RFC 3492's encoding takes time in the label's length times its
#: distinct characters, and a DNS label is at most 63 octets, so a longer one is no host and is named instead (`LABEL_TOO_LONG`) in all three twins.
LABEL_MAX = 63
LABEL_TOO_LONG = "(label too long for a host)"


def _spell_host(host: str) -> tuple[str, bool]:
    """`digest.spellHost`: every non-ASCII character escaped, and the punycode form beside it."""
    if host.isascii():
        return host, False
    spelled = "".join(ch if 0x20 <= ord(ch) < 0x7F else _escape(ch) for ch in host)
    labels = [label if label.isascii() else LABEL_TOO_LONG if len(label) > LABEL_MAX else "xn--" + label.encode("punycode").decode("ascii")
              for label in host.split(".")]
    return f"{spelled} ({'.'.join(labels)})", True


def _spell_authority(authority: str) -> tuple[str, bool]:
    user, at, host = authority.rpartition("@")
    user = user + at
    port = ""
    if (i := host.rfind(":")) >= 0 and "]" not in host[i:]:
        host, port = host[:i], host[i:]
    spelled_user, user_alike = visible_text(user)
    spelled_host, host_alike = _spell_host(host)
    return spelled_user + spelled_host + visible_text(port)[0], user_alike or host_alike


def _lookalikes(text: str, path: bool = False) -> tuple[str, bool]:
    if text.isascii():
        return text, False
    flagged = False

    def url(scheme: str, authority: str) -> str:
        nonlocal flagged
        spelled, alike = _spell_authority(authority)
        flagged = flagged or alike
        return scheme + spelled

    def address(local: str, domain: str) -> str:
        nonlocal flagged
        local, local_alike = _escape_non_ascii(local)
        domain, domain_alike = _spell_host(domain)
        flagged = flagged or local_alike or domain_alike
        return f"{local}@{domain}"

    text = _addresses(_urls(text, url), address)
    out, i = [], 0
    while i < len(text):
        if not _in_token(text[i]):
            out.append(text[i])
            i += 1
            continue
        j = i
        while j < len(text) and _in_token(text[j]):
            j += 1
        token = text[i:j]
        if _lookalike_token(token, path):
            out.append(_escape_non_ascii(token)[0])
            flagged = True
        else:
            out.append(token)
        i = j
    return "".join(out), flagged


def visible_text(text: str) -> tuple[str, bool]:
    """The gateway's `digest.Visible` (visible.go, rt-13): every character that acts written out as its escape (a newline and a tab kept), a
    host's non-ASCII characters spelled out with its punycode form beside it, and the non-ASCII characters of a lookalike token spelled out.
    The flag says a lookalike was spelled out. `gateway/testdata/card-characters.json` holds the two to the same answers."""
    return _spell(text, False)


def path_field(value: str) -> tuple[str, bool]:
    """`digest.PathField`: a file path field's value, spelled out as `visible_text` does except that a segment keeps its accented Latin
    letters readable though it holds a dot (a file name is not a host), when the value is anchored as a local path (`_local_path`); any other
    value is read as any text is. Each whitespace-separated part is judged on its own: a tool may split one path on whitespace, so
    the first part's anchor does not let a dotted name after a space off."""
    out, flagged = [], False
    for part in _SPACED.findall(value):
        spelled, alike = _spell(part, not _SPACE_RUN.fullmatch(part) and _local_path(part))
        out.append(spelled)
        flagged = flagged or alike
    return "".join(out), flagged


#: `digest.isSplitSpace`: Go's `unicode.IsSpace` and the four information separators, spelled out so the twins split alike.
_SPACE = "\t\n\v\f\r\x1c-\x1f \u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000"
#: A run of whitespace, or a run of anything else: `digest.splitSpaced`.
_SPACED = re.compile(f"[{_SPACE}]+|[^{_SPACE}]+")
_SPACE_RUN = re.compile(f"[{_SPACE}]+")


def _local_path(value: str) -> bool:
    """`digest.localPath`: `/x` (not `//`), `./x`, `../x`, `~/x`, or a relative path whose first segment holds no dot, colon or backslash."""
    if value.startswith(("//", "\\\\")) or "://" in value:
        return False
    if value.startswith(("/", "./", "../", "~/")):
        return True
    first = value.split("/", 1)[0]
    return bool(first) and not any(ch in first for ch in ".:\\")


def _spell(text: str, path: bool) -> tuple[str, bool]:
    if all(ch in "\n\t" or " " <= ch < "\x7f" for ch in text):
        return text, False
    marks = [_in(_SEPARATOR_LOOKALIKES, ch) or alone for ch, alone in zip(text, _standalone_dot_run(text))]
    marked = any(marks)
    first = "".join(ch if _shown_as_is(ch) and not mark else _escape(ch) for ch, mark in zip(text, marks))
    spelled, alike = _lookalikes(first, path)
    return spelled, alike or marked


def host_field(value: str) -> tuple[str, bool]:
    """`digest.HostField`: a URL or host field's value with its host spelled out as a host, with or without a scheme."""
    text, alike = visible_text(value)
    if value.isascii():
        return text, alike
    lead, rest = "", value
    if (i := rest.find("://")) >= 0:
        lead, rest = rest[:i + 3], rest[i + 3:]
    elif rest.startswith("//"):
        lead, rest = "//", rest[2:]
    end = min((k for k in (rest.find(c) for c in "/?# \t\n") if k >= 0), default=len(rest))
    host, host_alike = _spell_authority(rest[:end])
    tail, tail_alike = visible_text(rest[end:])
    return visible_text(lead)[0] + host + tail, host_alike or tail_alike or alike


def _rendered(arguments: dict) -> str:
    """The door's own rendering of a call's arguments: the one value when there is one, the
    whole object otherwise — never cut, because a card that shows the first part of a command
    asks the owner to approve the part that looked fine. Redacted like every surface a person
    reads. A card that runs past its box says so on its first row (`CONTINUES`), as the gateway's does."""
    shown = _rendered_text(arguments)
    # A lone path value is read as `path_field` reads it, anchor and all: a bare `exámple.com` under `path` is a host, not a file name.
    text, alike = path_field(shown) if _one_path_value(arguments) else visible_text(shown)
    text = fold_blank_rows(text)
    # A URL or host field is spelled out as a host on a line of its own (`host_field`), so a whole-script host is never read as prose.
    for key, value in sorted((arguments or {}).items()):
        if is_host_key(key) and isinstance(value, str) and not value.isascii():
            spelled, _ = host_field(redact(value))
            text, alike = f"{text}\n{visible_text(key)[0]} as a host: {spelled}", True
    if alike:
        text = f"{LOOKALIKE}\n{text}"
    return f"{CONTINUES}\n{text}" if rows(text) > BOX_ROWS else text


def fold_blank_rows(text: str) -> str:
    """`digest.foldBlankRows`: more than three rows in a row that hold only spaces draw as one, `[412 blank rows]` (rt-13)."""
    out: list[str] = []
    run: list[str] = []
    for row in [*text.split("\n"), None]:
        if row is not None and not row.strip(" "):
            run.append(row)
            continue
        out += [f"[{len(run)} blank rows]"] if len(run) > 3 else run
        run = []
        if row is not None:
            out.append(row)
    return "\n".join(out)


def _one_path_value(arguments: dict) -> bool:
    """Whether the card is one string under a key that names a file path, drawn bare: spelled out as a path (`path_field`)."""
    if not arguments or len(arguments) != 1:
        return False
    ((key, value),) = arguments.items()
    return is_path_key(key) and isinstance(value, str) and "://" not in value


def _rendered_text(arguments: dict) -> str:
    if not arguments:
        return NO_ARGUMENTS           # a tool that takes none: the card says so, and the tap binds to this tool with nothing
    values = list(arguments.values())
    if len(values) == 1 and isinstance(values[0], str):
        text = redact(values[0])
        # A value that is blank shows as nothing, and one whose first row is not plain would let the words for "no arguments" be spelled in a
        # way no list of spellings catches (a combining mark, a filler, another script's letter, one more space): both are shown as the whole
        # object, so an argument always reads as one. The shape is the gateway's (`needsOwnOpener`), pinned by the same fixture.
        if text.strip() and not needs_own_opener(text):
            return text
    return redact(json.dumps(arguments, ensure_ascii=False, sort_keys=True))


def shown_sha256(conn: sqlite3.Connection, approval_id: int) -> str:
    """The `content_sha256` a card carries: `card_view`'s `echo`."""
    view = card_view(conn, approval_id)
    return view["echo"] if view else ""


def approval(conn: sqlite3.Connection, approval_id: int) -> dict | None:
    row = conn.execute(
        f"SELECT {', '.join(APPROVAL_COLUMNS)} FROM approvals WHERE id = ?", (approval_id,)
    ).fetchone()
    return dict(zip(APPROVAL_COLUMNS, row)) if row else None

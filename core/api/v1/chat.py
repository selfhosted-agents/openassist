
from __future__ import annotations

import contextlib

from fastapi import Body, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse

from core.channels.adapters import threads as threads_mod
from core.inference import chain as chain_mod
from core.inference import chosen as chosen_mod
from core.proposals import reports as reports_mod
from core.views.surfaces import ui as ui_mod
from core.types import new_id, now_ms
from core.views.surfaces import folders as folders_mod
from core.views.reads.waiting import held_plan
from core.runs import inflight as inflight_mod
from core.runs import kept as kept_mod
from core.runs import refusal as refusal_mod
from core.jobs.goals.store import SqliteGoals
from core.jobs.goals.store import StoreError as GoalsUnreadable
from core.sessions import clean as clean_mod
from core.sessions import moderecord as moderecord_mod
from core.sessions import rail as rail_mod
from core.sessions import images as images_mod
from core.sessions import store as sessions_mod
from core.settings import store as settings_mod
from core.topics.adapters.store import SqliteTopics
from core.topics.ports import StoreError as TopicsUnreadable
from core.api.v1._base import (
    _conn, _decider, _sse, _writable, guarded, model_catalog, resolve_model, router
)
from core.views import reads
from core.api.v1 import _streams as streams_mod
from core.api.v1 import rooms as rooms_routes
from core.api.v1.account import private_link, require_presence
from core import chat as chat_mod
from core.agent.loop import frames as frames_mod
from core.agent.loop import mode as mode_mod
from core.agent.loop import runbus as runbus_mod
from core.agent.loop import toolflag as toolflag_mod
from core.security import admission as admission_mod
from core.security import approvals as approvals_mod
from core.security import presence as presence_mod, presenceacts
from core.security import gateway_client, posture as posture_mod, standing_grants
from core.security import provenance as provenance_mod, rails as rails_mod


def _bound(key: str) -> int:
    value = rails_mod.agent_optional_positive_int(key)
    if value is None:
        raise rails_mod.PolicyKeyError(f"agent.{key} is not in the policy file")
    return value


def _list_bounds() -> tuple[int, int, int]:
    """(default, max, query chars) from `agent.sessions_*`, each read strictly."""
    default, top = _bound("sessions_list_default"), _bound("sessions_list_max")
    if default > top:
        raise rails_mod.PolicyKeyError(
            f"agent.sessions_list_default ({default}) is over agent.sessions_list_max ({top})")
    return default, top, _bound("sessions_query_chars_max")


_list_bounds()   # a bad key stops the start, naming agent.<key>
_bound("run_label_chars_max")   # same rule for the run label cut


@router.get("/sessions")
def list_sessions(request: Request, limit: int | None = Query(None, ge=1),
                  archived: bool = False, spoken_in: bool = False,
                  keep: str | None = None,
                  q: str | None = None,
                  overhead: bool | None = None,
                  attribution: str | None = None,
                  folder: str | None = None,
                  space: str | None = None,
                  pinned: bool = False) -> list[dict]:
    """The DATABASE filters, not the browser: a filter after the limit hides rows the query
    spent. `keep` stays listed while empty and when it is the machine's own (`overhead`); a junk
    `attribution` or `folder` is a 400. `space` lists the conversations filed under that space; `pinned=true` the pinned ones, whatever their age, and the forks made from them."""
    default, top, q_max = _list_bounds()
    limit = default if limit is None else limit
    if limit > top:
        raise HTTPException(422, f"limit {limit} is over agent.sessions_list_max ({top})")
    if q is not None and len(q) > q_max:
        raise HTTPException(
            422, f"q is {len(q)} characters, over agent.sessions_query_chars_max ({q_max})")
    in_folder: int | None = None
    unfiled = False
    if folder is not None:
        if folder == "none":
            unfiled = True
        else:
            # THE PARSE IS A `try`, not a predicate: `isdigit()` is true for characters `int()`
            # refuses (`²`, `٣`), so `?folder=²` would pass the guard and 500. Ask the conversion,
            # not a proxy for it.
            try:
                in_folder = int(folder)
            except ValueError:
                raise HTTPException(
                    400, "folder must be a folder id or the word 'none'") from None
    if attribution is not None and attribution not in sessions_mod.ATTRIBUTIONS:
        raise HTTPException(
            400, f"attribution must be one of {sessions_mod.ATTRIBUTIONS}")
    with contextlib.closing(_conn(request)) as c:
        rows = [s.to_dict() for s in sessions_mod.listing(
            c, limit=limit, include_archived=archived,
            spoken_in_only=spoken_in, keep=keep, query=q, overhead=overhead,
            attribution=attribution, folder=in_folder, unfiled_only=unfiled, space=space, pinned=pinned)]
    # THE TOPIC EACH ROW IS FILED UNDER, composed here and not in `core.sessions`: topics are another feature's table. A list that cannot read
    # them is still the list; the Topics view asks `GET /topics` too, which says so.
    try:
        under = SqliteTopics(lambda: _conn(request)).of([row["id"] for row in rows])
    except TopicsUnreadable:
        under = {}
    for row in rows:
        topic = under.get(row["id"])
        row["topic"] = {"id": topic.id, "name": topic.name} if topic else None
    return rows


@router.get("/sessions/{session_id}")
def get_session(request: Request, session_id: str) -> dict:
    with contextlib.closing(_conn(request)) as c:
        found = sessions_mod.get(c, session_id)
        if found is None:
            raise HTTPException(404, "no such session")
        messages = sessions_mod.messages_of(c, session_id)
        # THE OWNER ROWS NOTHING VOUCHES FOR, asked of the sentinel here at the console's own door and not by the store: the thread says "not verified as yours" under each.
        bad = provenance_mod.unverified(session_id, [{"id": m.id, "role": m.role, "content": m.content, "origin": m.origin} for m in messages])
        for m in messages:
            m.unverified = m.id in bad
        # WHAT EACH ANSWER'S RUN DID, in the ledger's words, as its `done` frame said live; a read that fails leaves the footer out, never the thread.
        did = runbus_mod.did_by_trace(c, [m.trace_id for m in messages if m.role == "assistant" and m.trace_id and not m.kind])
        payload = {**found.to_dict(),
                   "messages": [{**m.to_dict(), **({"did": did[m.trace_id]} if m.role == "assistant" and not m.kind and m.trace_id in did else {})}
                                for m in messages],
                   "cost": sessions_mod.cost_of(c, session_id)}
        # THE GOAL IT WORKS TOWARD, if the owner made it one: the menu offers to finish a goal it is on and to make one it is not.
        try:
            goal = SqliteGoals(lambda: _conn(request)).of_session(session_id)
        except GoalsUnreadable:
            goal = None
        payload["goal"] = {"id": goal.id, "title": goal.title} if goal else None
        # WHERE THE OWNER STARTED IT CLEAN: the `seq` of the newest message the model no longer sees (`core.sessions.clean`), so the thread can draw the line
        # where its context was dropped. Omitted when never started clean.
        floor = clean_mod.floor(c, session_id)
        if floor != clean_mod.NONE:
            payload["clean_after"] = floor
        # WHAT IT IS DOING RIGHT NOW, and what to subscribe to: a run outlives the request that
        # launched it, but only the tab that started it held the stream, so a second tab would show
        # a finished-looking conversation. The trace id lets it follow through `GET
        # /runs/{trace}/stream`. Omitted rather than null when at rest.
        live = inflight_mod.live_run(c, session_id)
        if live:
            # A HELD PLAN SURVIVES WALKING AWAY: the run is held and the money unspent, so the
            # control that releases it must not go off screen with the tab. No new column:
            # `runs.compiled_spec` holds the spec, so the three fields the card needs are RECOMPOSED
            # from the row, and the Accept button and the run agree by construction.
            if live.get("state") == "paused":
                plan = held_plan(c, live["trace_id"])
                if plan is not None:
                    # `asked_id`, the question this plan replaces, is already `live`'s own: the run's anchor (`inflight.live_run`).
                    live.update(plan)
            payload["live"] = live
        # THE ALTERNATIVES, only when there are any: `tree` is every row, including those an edit
        # walked away from, and a branch picker cannot exist without it (siblings share a parent). A
        # separate key, not folded into `messages`, so every existing reader keeps the list it had.
        tree = sessions_mod.tree_of(c, session_id)
        if len(tree) > len(messages):
            payload["tree"] = [m.to_dict() for m in tree]
        return payload


# Sources only the control plane stamps on a run; relay.py reads `subagent` as a signal.
_RESERVED_SOURCES = frozenset({"subagent", "compact"})


def _named_mode(body: dict) -> str | None:
    """The body's `mode` (manual|accept_edits|plan|auto; a retired `ask` or `act` reads as manual), or None when it names none; 422 for any other word."""
    try:
        return mode_mod.normalise(body.get("mode"))
    except ValueError as bad:
        raise HTTPException(422, str(bad)) from bad


def _reauth(conn) -> str:
    """The owner's `approvals.reauth`, as the decide route reads it; `risky` when it cannot be read, never the looser default."""
    try:
        return str(settings_mod.get(conn, presence_mod.REAUTH_KEY))
    except Exception:                                                   # noqa: BLE001
        return "risky"


def _reauth_here(conn, request: Request) -> object:
    """`_reauth` as this request meets it (`presence.resolve_reauth`)."""
    return presence_mod.resolve_reauth(_reauth(conn), private_link=private_link(request))


#: The picker's name for "no model of its own": the turn runs on `models.chain`.
AUTO = "openassist-auto"


def _pinned_model(body: dict) -> tuple[bool, str | None]:
    """`(True, name)` when the body pins the conversation to a model the picker lists, `(True, None)`
    when it asks for Auto, `(False, None)` when it names none; 422 for any other value, so nothing
    is stored that a turn would silently fall back from."""
    if "model" not in body:
        return False, None
    asked = body["model"]
    if asked is None or asked == "" or asked == AUTO:
        return True, None
    if isinstance(asked, str) and model_catalog().get(asked, {}).get("provider"):
        return True, asked
    raise HTTPException(422, "model must be Auto or a model an enrolled provider has listed, "
                             "named <provider>/<model>")


def _model_for_turn(named: object, pinned: str | None) -> str | None:
    """The model a turn runs on: the one it names, else (Auto or nothing) the conversation's pin. A name nobody lists is a 422 in a
    sentence before anything is written: answering on the pin instead would pick a model for the owner (invariant 6)."""
    name = named.strip() if isinstance(named, str) else ""
    if not name or name == AUTO:
        return pinned
    if name not in model_catalog():
        raise HTTPException(422, f"{name[:80]} is not a model any provider lists, so this turn did not run. "
                                 "Pick a model from the menu and send it again.")
    return name


def _client_source(body: dict, default: str) -> str:
    """The body's `source`, or 422 naming the field when it claims a reserved one."""
    source = str(body.get("source") or default)
    if source.strip().casefold() in _RESERVED_SOURCES:
        raise HTTPException(422, f"source {source!r} is reserved for the system; "
                                 "send another value in the `source` field")
    return source

def _space_installed(c, space) -> None:
    """422 for a space that is not a name, 404 for one not installed; nothing is written either way."""
    if not isinstance(space, str):
        raise HTTPException(422, "space must be a space's name, or null for none")
    if not reads.space_installed(c, space):
        raise HTTPException(404, "no such space")


def _file_in_space(c, session_id: str, space) -> None:
    """File a conversation under an installed space (None unfiles it). A space that is not installed is a 404, a
    non-string a 422. A label only: nothing the conversation may read changes."""
    if space is not None and not isinstance(space, str):
        raise HTTPException(422, "space must be a space's name, or null for none")
    try:
        filed = rail_mod.set_space(c, session_id, space)
    except LookupError:
        raise HTTPException(404, "no such space") from None
    if not filed:
        raise HTTPException(404, "no such session")
    # The owner's own move: a chat app's row for the conversation is marked again with the space, so its next message keeps it.
    threads_mod.respace(c, session_id, space)


@guarded.post("/sessions", status_code=201)
def create_session(request: Request, body: dict = Body(default={})) -> dict:
    """Start a conversation and record who said they were knocking: `attribution` goes through
    `sessions_mod.declared` (a caller may leave `owner`, never enter it; unknown is a 400). `model` pins the new
    conversation as `PATCH` does, checked before anything is stored, so a New chat's pick and its row are one call."""
    # `overhead` follows the two buckets that mean the control plane's own work, not `unverified`
    # (see `create`'s docstring).
    try:
        declared = sessions_mod.declared(body.get("attribution"))
    except ValueError as bad:
        raise HTTPException(400, str(bad)) from bad
    named = _named_mode(body)
    _, model = _pinned_model(body)
    space = body.get("space")
    with contextlib.closing(_writable(request)) as c:
        # THE SPACE IS CHECKED BEFORE THE ROW IS MADE: a space that is gone or never was is a 404 that stores nothing.
        if space is not None:
            _space_installed(c, space)
        # A NAMED MODE WIDER THAN THE DEFAULT asks as the PATCH does: the composer's first send names the picked mode here (`storeNewChat`).
        if named and presence_mod.mode_asks(_reauth_here(c, request), mode_mod.default(c), named):
            require_presence(request, high_stakes=True, act=presenceacts.chat_mode(named))
        started = named or mode_mod.default(c)
        created = sessions_mod.create(
            c, title=str(body.get("title") or ""),
            tier=body.get("tier"), source=_client_source(body, "api"),
            overhead=declared in ("smoke", "test_poke"), attribution=declared, mode=started)
        moderecord_mod.record(created.id, started)              # what its turns are minted under and GET serves (core.sessions.moderecord)
        if model:
            sessions_mod.set_model(c, created.id, model)
            chosen_mod.owner_chose([chosen_mod.pair_of(model)], source="pin")
        if space is not None:
            _file_in_space(c, created.id, space)
        return sessions_mod.get(c, created.id).to_dict()


@guarded.patch("/sessions/{session_id}")
def patch_session(request: Request, session_id: str, body: dict = Body(default={})) -> dict:
    """Rename, archive, pin (`{"pinned": true|false}`), file under an installed space (`{"space": "<name>"|null}`, a label
    that widens nothing the conversation reads), or CLAIM a conversation. `{"attribution": "owner"}` is the only value this
    key takes: the owner saying afterwards that it was theirs is the one act that can reach `owner`.
    `{"model": "<provider>/<model>"}` pins the conversation to a listed model and Auto unpins it:
    a turn that names no model of its own runs on the pin. `{"mode": ...}` sets its mode in the console's record, the one way a
    mode widens: a turn's own `mode` only narrows it."""
    named = _named_mode(body)
    pinned, model = _pinned_model(body)
    with contextlib.closing(_writable(request)) as c:
        # A WIDER MODE FOLLOWS THE OWNER'S `approvals.reauth` (rt-31): Auto and Accept edits run some workspace calls with no card, so at risky or
        # always widening asks for the password; a narrower mode, a title or a folder never does.
        held = sessions_mod.get(c, session_id) if named else None
        if held is not None and presence_mod.mode_asks(_reauth_here(c, request), held.mode, named):
            require_presence(request, high_stakes=True, act=presenceacts.chat_mode(named))
        if named and not sessions_mod.set_mode(c, session_id, named):
            raise HTTPException(404, "no such session")
        if named:
            moderecord_mod.record(session_id, named)
        if pinned and not sessions_mod.set_model(c, session_id, model):
            raise HTTPException(404, "no such session")
        if pinned and model:
            chosen_mod.owner_chose([chosen_mod.pair_of(model)], source="pin")
        if "title" in body:
            sessions_mod.rename(c, session_id, str(body["title"]))
        if "archived" in body:
            sessions_mod.archive(c, session_id, bool(body["archived"]))
        if "attribution" in body:
            if str(body["attribution"]) != "owner":
                raise HTTPException(
                    400, "attribution here may only be 'owner' — this endpoint claims a "
                         "conversation as yours. A caller describing ITSELF declares at "
                         "POST /sessions, where 'owner' is exactly what it may not say.")
            if sessions_mod.claim(c, session_id, by=_decider(request)) is None:
                raise HTTPException(404, "no such session")
        if "folder_id" in body:
            # PUT AWAY, which is a write about the conversation rather than one inside it, so
            # `sessions.updated_ms` deliberately does not move. `None` unfiles. THE FOLDER IS
            # CHECKED FIRST, not left to the foreign key: that fires only while `PRAGMA
            # foreign_keys` is on, and with it off, filing into a folder deleted in another tab
            # succeeds and leaves a conversation in no folder and absent from the unfiled list.
            raw = body["folder_id"]
            if raw is not None and folders_mod.folder(c, int(raw)) is None:
                raise HTTPException(404, "no such folder")
            if not folders_mod.file_session(
                    c, session_id, None if raw is None else int(raw)):
                raise HTTPException(404, "no such session")
        if "pinned" in body:
            if not isinstance(body["pinned"], bool):
                raise HTTPException(422, "pinned must be true or false")
            if not rail_mod.pin(c, session_id, body["pinned"]):
                raise HTTPException(404, "no such session")
        if "space" in body:
            _file_in_space(c, session_id, body["space"])
        if "head_id" in body:
            # LOOKING AT A DIFFERENT BRANCH IS A WRITE, not a query string on the read: a picker
            # whose position lives in the tab lies the moment you refresh, and this is
            # per-conversation state.
            if not sessions_mod.set_head(c, session_id, int(body["head_id"])):
                raise HTTPException(404, "no such message in this conversation")
        found = sessions_mod.get(c, session_id)
        if found is None:
            raise HTTPException(404, "no such session")
        return found.to_dict()


@guarded.post("/sessions/{session_id}/start-clean")
def start_clean_session(request: Request, session_id: str) -> dict:
    """Start clean: the sentinel forgets what this conversation has read, so its next turn begins
    with the posture of a new one. A turn already running keeps its own reads."""
    with contextlib.closing(_conn(request)) as c:
        if sessions_mod.get(c, session_id) is None:
            raise HTTPException(404, "no such session")
    # THE FLOOR FIRST, THEN THE SENTINEL. The floor is what the model no longer sees; the release is what lets private data leave again. A write that
    # failed after the release would answer "not started clean" for a conversation whose posture is clean while its model still holds the page text. In this
    # order a failure at either step leaves the conversation guarded: the sentinel is only told once the model has forgotten the page. A release the
    # sentinel did not make takes the row back, since the row is also the record that one happened.
    with contextlib.closing(_writable(request)) as c:
        audit_id = standing_grants.record_start_clean(c, session_id=session_id, by=_decider(request))
    _, why = gateway_client.release_grants([posture_mod.session_key(session_id)])
    if why:
        with contextlib.closing(_writable(request)) as c:
            standing_grants.withdraw_start_clean(c, audit_id)
        raise HTTPException(502, f"the sentinel did not release this conversation: {why}")
    return {"session": session_id, "clean": True, "audit_id": audit_id}


@router.get("/sessions/{session_id}/private")
def session_private(request: Request, session_id: str) -> dict:
    """Why a chat is private, for the chip by the composer: the sentinel's words for what it read since Start clean (`[]` for none, `null` when the
    sentinel could not be asked). It decides nothing: the sentinel holds the posture whatever this says."""
    with contextlib.closing(_conn(request)) as c:
        if sessions_mod.get(c, session_id) is None:
            raise HTTPException(404, "no such session")
    return {"private": gateway_client.private_reads(session_id)}


@guarded.post("/sessions/{session_id}/fork", status_code=201)
def fork_session(request: Request, session_id: str, body: dict = Body(default={})) -> dict:
    """Fork a conversation at one of its messages: a new conversation with the history up to and including it.

    THE FORK STARTS UNDER ITS PARENT'S POSTURE AND TAKES NONE OF ITS GRANTS. The sentinel is told first, and when it does
    not confirm, no fork is made (a fork that began clean would be a way round what the parent has read); only the fork's
    own Start clean lowers it. A grant belongs to a run or to the parent's session key, and neither is copied."""
    raw = body.get("message_id")
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise HTTPException(422, "message_id is the id of a message of this conversation")
    with contextlib.closing(_conn(request)) as c:
        if sessions_mod.get(c, session_id) is None:
            raise HTTPException(404, "no such session")
        if sessions_mod.message(c, session_id, raw) is None:
            raise HTTPException(404, "no such message in this conversation")
    child = new_id()
    why = gateway_client.inherit_posture(posture_mod.session_key(session_id), posture_mod.session_key(child))
    if why:
        raise HTTPException(
            502, f"the sentinel did not carry this conversation's posture to the fork, so none was made: {why}")
    with contextlib.closing(_writable(request)) as c:
        forked = rail_mod.fork(c, session_id, raw, new_session_id=child)
    if forked is None:
        raise HTTPException(404, "no such message in this conversation")
    return forked.to_dict()


@router.get("/sessions/{session_id}/children")
def session_children(request: Request, session_id: str) -> dict:
    """What a conversation started: `forks` made from it and `tasks` its runs spawned, each with where it stands."""
    with contextlib.closing(_conn(request)) as c:
        if sessions_mod.get(c, session_id) is None:
            raise HTTPException(404, "no such session")
        return rail_mod.children(c, session_id)


@guarded.delete("/sessions/{session_id}")
def delete_session(request: Request, session_id: str) -> dict:
    with contextlib.closing(_writable(request)) as c:
        deleted = sessions_mod.delete(c, session_id)
    if deleted:
        moderecord_mod.forget(session_id)
        reports_mod.drop_pages(session_id)
        # The key holds until the session ends. A release that did not land costs a ledger row.
        gateway_client.release_grants([posture_mod.session_key(session_id)])
        rooms_routes.stop_chat(session_id)
    return {"deleted": deleted}


@router.get("/sessions/{session_id}/images/{image_id}")
def session_image(request: Request, session_id: str, image_id: int) -> Response:
    """One image the owner sent in this chat, as its bytes; another chat's image is a 404."""
    with contextlib.closing(_conn(request)) as c:
        found = images_mod.one(c, session_id, image_id)
    if found is None:
        raise HTTPException(404, "no such image in this chat")
    return Response(found.data, media_type=found.media_type, headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@router.get("/sessions/{session_id}/reports")
def session_reports(session_id: str) -> list[dict]:
    """The HTML reports this chat saved (`save_report`), oldest first: the line under a reply matches them by `trace_id`."""
    return reports_mod.pages(session_id)


@router.get("/sessions/{session_id}/reports/{report_id}")
def session_report(session_id: str, report_id: str, download: bool = False) -> Response:
    """One report of this chat, as the page the model wrote. It is the model's words, so it is served under `REPORT_CONTENT_SECURITY_POLICY`:
    a bare sandbox (no script, an opaque origin, no form or popup) that loads nothing from anywhere, nor looks up a name. A download opens with the same policy as a
    meta (`REPORT_DOWNLOAD_HEAD`), since a file on disk has no headers. Another chat's report is a 404."""
    found = reports_mod.page(session_id, report_id)
    if found is None:
        raise HTTPException(404, "no such report in this chat")
    record, html = found
    headers = {"Content-Security-Policy": ui_mod.REPORT_CONTENT_SECURITY_POLICY, "Referrer-Policy": "no-referrer", "Cache-Control": "no-store",
               "X-DNS-Prefetch-Control": "off"}
    if download:
        name = reports_mod.slug_for(record["title"], record["created_ms"] or now_ms())
        headers["Content-Disposition"] = f'attachment; filename="{name}.html"'
        html = ui_mod.REPORT_DOWNLOAD_HEAD.encode("utf-8") + html
    return Response(html, media_type="text/html; charset=utf-8", headers=headers)


@guarded.delete("/sessions/{session_id}/reports/{report_id}")
def delete_session_report(session_id: str, report_id: str) -> dict:
    if not reports_mod.drop_page(session_id, report_id):
        raise HTTPException(404, "no such report in this chat")
    return {"deleted": True}


@guarded.delete("/sessions/{session_id}/steers/{message_id}")
def withdraw_steer(request: Request, session_id: str, message_id: int) -> dict:
    """Take back a message sent to a running turn before the run reads it. 409 once it has: the run has the words and nothing here can unsay them."""
    with contextlib.closing(_writable(request)) as c:
        found = sessions_mod.get(c, session_id)
        if found is None:
            raise HTTPException(404, "no such session")
        if not chat_mod.withdraw(c, found, message_id):
            raise HTTPException(409, {"error": "read", "detail": "The agent has already read this message, or it was never waiting."})
    return {"withdrawn": True, "message_id": message_id}


@router.get("/sessions/{session_id}/sent/{client_msg_id}")
def sent_message(request: Request, session_id: str, client_msg_id: str) -> dict:
    """Did this conversation take the message a client sent with this id (`client_msg_id` on `POST .../chat`)? `{trace_id, message_id,
    started, live}`: the run it went to, its thread row (null while the turn is still being written), whether it started that run (else it
    was a steer into a run already going), and that run's state while it is the conversation's live run. 404 `not_sent` when it did not take
    it. A client whose send was cut before its first frame asks this, BY THE ID, never by the words: the same words sent twice are two ids."""
    if not client_msg_id or len(client_msg_id) > 64:
        raise HTTPException(422, "client_msg_id must be a string of at most 64 characters")
    with contextlib.closing(_conn(request)) as c:
        found = sessions_mod.get(c, session_id)
        if found is None:
            raise HTTPException(404, "no such session")
        took = chat_mod.sent(c, found, client_msg_id)
    if took is None:
        raise HTTPException(404, {"error": "not_sent", "detail": "This conversation has no message with that id."})
    return {"trace_id": took.trace_id, "message_id": took.message_id, "started": took.started, "live": took.live}


@guarded.post("/sessions/{session_id}/chat")
async def chat(request: Request, session_id: str, body: dict = Body(...)) -> StreamingResponse:
    """One turn, finished whether or not you stay: the response watches the run and does not own
    it (a closed tab does not cancel; Stop does). `replaces` is edit AND regenerate."""

    text = str(body.get("content") or "").strip()
    if not text:
        raise HTTPException(400, "content is required")
    try:
        images = images_mod.read(body.get("images"))
    except images_mod.Refused as bad:
        raise HTTPException(400, str(bad)) from None
    replaces = body.get("replaces")
    named = _named_mode(body)
    approved = body.get("plan_approved", False)
    if not isinstance(approved, bool):
        raise HTTPException(422, "plan_approved must be true or false")
    # `tools` CAN ONLY NARROW the turn's tool set: the one value is `memory`, anything else is a 400.
    try:
        narrowed = toolflag_mod.normalise(body.get("tools"))
    except ValueError as bad:
        raise HTTPException(400, str(bad)) from bad
    # `/heavy <question>` IS THE OWNER'S HEAVY: the question goes to helpers at once and the turn judges (`core.agent.subagents.heavy`). Only this door sets it.
    if (asked := toolflag_mod.heavy_question(text)) is not None or narrowed == toolflag_mod.HEAVY:
        text = text if asked is None else asked
        if not text or narrowed not in (None, toolflag_mod.HEAVY):
            raise HTTPException(400, "/heavy needs a question, and no other tools flag")
        narrowed = toolflag_mod.HEAVY
    # What the turn is about (a Today block's title), as one bounded line the model reads before
    # the question. On the task, not the message row: the transcript shows what was typed.
    about = " ".join(str(body.get("about") or "").split())[:_bound("run_label_chars_max")]
    framed = (f"(The user is asking about the Today block {about!r}."
              f"{' Answer from their memory alone.' if narrowed == toolflag_mod.MEMORY else ''})" if about else "")
    framed = "\n\n".join(p for p in (framed, toolflag_mod.HEAVY_FRAMING if narrowed == toolflag_mod.HEAVY else "") if p)

    # The request's own connection covers exactly the bookkeeping that must happen before the run
    # starts (the user's message is on the record before the run; a launch that fails takes it back) and is closed
    # here; the run gets its own, in its own thread. It is open (and idle) while the launch writes
    # the queue row on a connection of its own, which is safe by reason: `sessions.append` commits
    # inside `with conn:`, a bare SELECT opens no implicit transaction, so no write lock is held
    # across the call, and the database is WAL. If this surfaces as `database is locked`, start
    # here.
    with contextlib.closing(_writable(request)) as conn:
        found = sessions_mod.get(conn, session_id)
        if found is None:
            raise HTTPException(404, "no such session")
        # NOT A CHOICE (rt-75): the page sends back the pin the state database holds, which the agent can write. Only the pin PATCH records one.
        picked = resolve_model(_model_for_turn(body.get("model"), found.model))
        # A MESSAGE SENT WHILE THE AGENT WORKS GOES TO THE AGENT, in the same run, at its next step (`core/runs/inbox.py`). The server decides
        # which this is: a turn with a run going takes it as a steer, except an edit or a regenerate (it rewrites the history the run is
        # standing on), a plan being accepted, a narrowed tool set, or a model the owner picked that is not the run's (each is a turn of its
        # own, and waits behind the one in front). A run nothing is reading is not steered into: nothing is written, and the answer says why.
        # A retry of a message this conversation already took is that message, whichever run took it.
        # The decision is `chat_mod.into_the_going_run`, the one every chat channel's door makes too.
        # A RETRY OF A MESSAGE THAT STARTED A TURN IS THAT TURN: the same `client_msg_id` follows the run it started, never a second
        # one; a new id with the same words is a new message. By the id alone, never by the words.
        client_msg_id = _client_msg_id(body)
        again = chat_mod.sent(conn, found, client_msg_id)
        if again is not None and again.started:
            return _turn_response(session_id, again.trace_id, again.message_id)
        into = chat_mod.into_the_going_run(conn, found, text, client_msg_id=client_msg_id, picked=picked,
                                           steerable=replaces is None and not approved and narrowed is None and not about and not images)
        if isinstance(into, chat_mod.NotAnswering):
            return _not_answering_response(into.trace_id)
        if into is not None:
            return _steered_response(session_id, into, text)
        if named:
            # A TURN'S MODE ONLY NARROWS: the page sends back the mode it read, so a wider one is held to the console's
            # record (`found.mode`), and only the owner's PATCH widens. A narrower one is the conversation's from here on.
            named = mode_mod.narrower(named, found.mode)
            sessions_mod.set_mode(conn, session_id, named)
            moderecord_mod.record(session_id, named)
        preamble = ""
        forked = {}
        if replaces is not None:
            replaced = sessions_mod.message(conn, session_id, int(replaces))
            if replaced is None:
                raise HTTPException(404, "no such message in this conversation")
            if replaced.role != "user":
                # Regenerate arrives as the id of the QUESTION, not of the answer being
                # discarded — the answer has no independent existence to fork from, and
                # accepting an assistant id would silently drop the question it belongs to.
                raise HTTPException(400, "only a message you sent can be replaced")
            # The fork, as arguments to the ordinary append: land beside the replaced
            # message rather than after it, and say on the row which one it replaces.
            forked = {"parent_id": replaced.parent_id, "replaces_id": replaced.id}
            # Only on a conversation that has a `cli_session_id`: on a cold session there is nothing
            # for the model to disregard, and a preamble telling it to forget something it never saw
            # is an instruction to invent one.
            if found.cli_session_id:
                preamble = sessions_mod.supersede_preamble(conn, replaced, text)
            # A REGENERATE SENDS THE QUESTION'S IMAGES AGAIN; an edit sends the list it carries, and an empty one drops them.
            if "images" not in body:
                images = images_mod.of_message(conn, replaced.id)
        try:
            images = images_mod.resolved(conn, session_id, images)
        except images_mod.Refused as bad:
            raise HTTPException(400, str(bad)) from None
        if images:
            _refuse_images_unless_taken(conn, picked)

        private = private_link(request)

        def extras(conn, outcome, written) -> dict:
            """What THIS face's `done` frame carries beyond the shared cost; the compat face
            sends `reply` instead: its client has no second channel to render an approval card."""
            # ONE CARD PER PAUSE, read at the door (`approvals_mod.waiting_cards`).
            waiting = approvals_mod.waiting_cards(conn, outcome.trace_id, private_link=private) if outcome.status == "needs_approval" else []
            # `message_id` completes the pair the `accepted` frame started (the question's row id up
            # front, the answer's on the way out), so a finished turn on screen carries the same two
            # ids as the rows on disk and a branch picker can send a head the server can store. THE
            # PLAN, when the run stopped to show it: on the frame, not fetched afterwards, so the
            # card renders in the same breath as the pause.
            held = {}
            if outcome.status == "needs_spec":
                # What ACCEPT will send, composed here so the button and the run agree: the owner approves a string, and that string is the one that goes. From
                # the run row, not the outcome: a turn that ran in the room hands back an outcome with no spec.
                plan = held_plan(conn, outcome.trace_id)
                if plan is not None:
                    held = {**plan, "asked_id": written.asked.id}
            # WHY IT WAS REFUSED, as facts (`core/runs/refusal`): the page links the plugin whose tools filled the window.
            refused = refusal_mod.read(conn, outcome.trace_id) if outcome.status in ("refused", "error") else None
            # THE ANSWER AS THE THREAD STORES IT, when the store put a line under it (the note under an answer that says it kept something and kept nothing,
            # `core.chat.default_answer_text`): the open chat draws what a reload draws, not the model's words alone. Only an answer that ended well and was added to.
            said = outcome.output
            if outcome.status == "ok" and (said or "").strip() and written.answered.content.startswith(said.rstrip()):
                said = written.answered.content
            # THE WORDS A FAILED TURN HAD ALREADY WRITTEN ride their own field, and `output` is why it stopped (`core.runs.kept`): the page never searches a text for the line between them. This
            # `output` replaces the frame's own, which the run bus put there whole.
            return {"approvals": waiting, "message_id": written.answered.id, **held,
                    **kept_mod.done_fields(outcome.status, said),
                    **({"refusal": refused} if refused else {}),
                    **({"reason": refused["reason"]} if refused and outcome.status == "refused" else {})}

        # THE ID IS CLAIMED BEFORE THE TURN IS WRITTEN, in one statement, so two deliveries of one message racing here start one turn.
        trace_id = new_id()
        try:
            first = chat_mod.claim_turn(conn, found, client_msg_id, trace_id)
        except chat_mod.ClaimContended:
            raise HTTPException(503, "this message could not be taken while its conversation kept changing; nothing was started, so send it again") from None
        if first is not None:
            return _turn_response(session_id, first.trace_id, first.message_id)
        # THE BIND IS INSIDE: nothing between the claim and the bound claim can leave the id claimed with no turn behind it (`bind_turn` never raises,
        # and a launch that raised took its question back, `chat_mod.turn`).
        try:
            started = _start_turn(conn, request, found, text, picked, body, preamble, framed, forked, extras, named, approved, narrowed, trace_id, images)
            chat_mod.bind_turn(conn, found, client_msg_id, trace_id, started.asked.id)
        except BaseException:
            chat_mod.release_turn(conn, found, client_msg_id, trace_id)
            raise
        trace_id, asked = started.trace_id, started.asked
    return _turn_response(session_id, trace_id, asked.id)


def _refuse_images_unless_taken(conn, picked: dict) -> None:
    """A 422 before anything is written when the model this turn goes to first does not take images (`config/providers.json` `images`): the
    owner picks another model or sends no image, and nothing picks one for them (invariant 6). Auto is the member the chain asks first
    (`chain.asked_first`), the one the composer's note names."""
    if picked.get("provider") and picked.get("provider_model"):
        slug, model = picked["provider"], picked["provider_model"]
    else:
        slug, model = chain_mod.asked_first(conn) or (None, None)
        if not slug or not model:
            raise HTTPException(422, "No chat model is set up, so the image was not sent. Choose one on the Models page.")
    try:
        row = admission_mod.provider(slug)
    except admission_mod.NotAdmitted:
        row = None
    if not admission_mod.takes_images(row, model):
        raise HTTPException(422, f"{model} does not take images, so nothing was sent. Pick a model that does, or send the message without the image.")


def _start_turn(conn, request: Request, found, text: str, picked, body: dict, preamble: str, framed: str, forked: dict, extras, named, approved,
                narrowed, trace_id: str, images: list):
    """The console's own turn: `chat_mod.turn` with this face's framing and `done` extras, under the run name the claim already holds."""
    return chat_mod.turn(
            conn, request.app.state.openassist_db, found, text,
            picked=picked,
            source=_client_source(body, "chat"),
            kind="chat",
            label=text.splitlines()[0][:_bound("run_label_chars_max")],
            # THE PREAMBLE AND THE TODAY FRAME RIDE BESIDE THE QUESTION, NOT IN IT: the row and the question are
            # what the owner typed (a receipt covers exactly that), and the console's own words about the turn are
            # handed over with what a search found, as the result of a call after the question.
            framing="\n\n".join(p for p in (preamble, framed) if p),
            fork=forked,
            extras=extras,
            mode=named, plan_approved=approved, tools=narrowed,
            # The console's own composer: what arrives here is what the owner typed.
            owner_typed=True, trace_id=trace_id, images=images)


def _turn_response(session_id: str, trace_id: str, message_id: int | None) -> StreamingResponse:
    """The stream of a turn: a new one, or the one a retry of its message already started."""
    async def stream():
        # `trace_id` up front, before any frame: a client that drops the connection now still knows
        # the run to reconnect to at /runs/{trace_id}/stream.
        #
        # AND THE MESSAGE ID: a live turn and its stored row would otherwise be two identities for
        # one message.
        yield _sse("accepted", {"trace_id": trace_id, "session": session_id,
                                "message_id": message_id})
        async for frame in streams_mod.heartbeat(runbus_mod.follow(trace_id), every=streams_mod.STREAM_PING_S):
            yield _sse(*frame) if frame is not None else _sse("ping", {"ts": now_ms()})

    return StreamingResponse(stream(), media_type="text/event-stream", headers={
        "Cache-Control": "no-store", "X-Accel-Buffering": "no"})


def _client_msg_id(body: dict) -> str | None:
    """The client's id for this message, so a retry from a flaky connection is one message; 422 for anything but a short string."""
    raw = body.get("client_msg_id")
    if raw is None or raw == "":
        return None
    if not isinstance(raw, str) or len(raw) > 64:
        raise HTTPException(422, "client_msg_id must be a string of at most 64 characters")
    return raw


def _not_answering_response(trace_id: str) -> StreamingResponse:
    """The answer for a message the run cannot take because nothing is reading its inbox: its first frame is `queued` with the reason, and nothing was written, so the
    words stay in the box and Stop sends them as a new turn."""
    async def stream():
        yield _sse("queued", {"trace_id": trace_id, "reason": "agent_not_responding", "ts": now_ms(),
                              "note": "Not delivered yet: the agent is not responding. Stop it to send this now."})

    return StreamingResponse(stream(), media_type="text/event-stream", headers={
        "Cache-Control": "no-store", "X-Accel-Buffering": "no"})


def _steered_response(session_id: str, steered: chat_mod.Steered, text: str) -> StreamingResponse:
    """The answer to a message a run took: its first frame is `steered` (where a new run's is `accepted`), and the stream ends there. The
    stream is only a watch and the POST returns as soon as the row is written; the run's own stream is the one that tells its story."""
    async def stream():
        yield _sse("steered", {**frames_mod.steered_frame(steered.trace_id, steered.message_id, trusted=steered.trusted, text=text),
                               "session": session_id, **({"duplicate": True} if steered.duplicate else {})})

    return StreamingResponse(stream(), media_type="text/event-stream", headers={
        "Cache-Control": "no-store", "X-Accel-Buffering": "no"})

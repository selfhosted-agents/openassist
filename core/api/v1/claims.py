"""The owner's claims over HTTP: the claim is the unit and the note is only where it stands.

The reads, the create that writes a new claim, and the five verbs that change one: edit, pin,
unpin, forget and move. Each is one write under one `trace_id` that
`POST /memory/changes/{trace_id}/revert` undoes whole, and answers `{claim, trace_id}`: the claim as
it stands afterwards, under the new id an edit, a pin or a move gave it, and a `trace_id` of null
when the verb wrote nothing. Memory is reached through the memory seam alone, never the folder.
"""

from __future__ import annotations

import contextlib
import logging
import re
import sqlite3
from collections.abc import Callable, Iterable

from fastapi import Body, HTTPException, Query, Request

from core.api.v1._base import _conn, _writable, guarded, router
from core.views import reads
from core.api.v1.notes import _diverged_body
from core.memory.claimverbs import Acted, ClaimGone, ClaimVerbs, IndexBehind, NoRoom, NotPinned
from core.memory import ports as memory_errors
from core.memory import ports as memory_types
from core.memory.factory import service as memory_service
from core.sessions import store as sessions_mod
from core.spaces.adapters.layouts import SqliteLayouts
from core.spaces.adapters.store import SqliteSpaces
from core.spaces.app import layout as layouts_mod
from core.spaces.ports import StoreError
from core.types import new_id

log = logging.getLogger(__name__)

#: What to do about each bad query, by the field `BadClaimQuery` names.
_HINTS = {"view": "one of pinned, head, people, areas, days, area:<slug>, person:<name>, recent, held",
          "cursor": "page with the cursor this endpoint returned, unmodified"}

#: The conversation a claim's source names: the curator's extraction (`extracted from conversation
#: <8 hex>`) and the owner's "remember" in chat (`you, chat <8 hex>`).
_CHAT = re.compile(r"(?:extracted from conversation|\bchat) (?P<short>[0-9a-f]{8})\b")

#: The scope that means "in no space".
NO_SPACE = "none"

#: How many of the claims built on a claim ride with its row in a listing; the rest are one tap away
#: (`GET .../derived`).
BUILT_SHOWN = 10


def _chats(conn: sqlite3.Connection, claims: Iterable[memory_types.ClaimView]) -> dict[str, dict]:
    """`{short id: {id, title}}` for the conversations the claims' sources name that still exist. A
    short id that matches more than one conversation names none: a link must not guess."""
    out: dict[str, dict] = {}
    for short in {m.group("short") for c in claims if (m := _CHAT.search(c.source))}:
        found = reads.sessions_by_short(conn, short)
        if len(found) == 1:
            out[short] = {"id": found[0]["id"], "title": found[0]["title"] or ""}
    return out


def _space_areas(request: Request) -> dict[str, str]:
    """`{area slug: space name}` of the installed spaces. A store that cannot be read is no map:
    the claims still list, without a space."""
    try:
        return {item.space.area: item.space.name
                for item in SqliteSpaces(lambda: _conn(request)).installed()}
    except StoreError:
        return {}


def _claim(c: memory_types.ClaimView, chats: dict[str, dict] | None = None,
           spaces: dict[str, str] | None = None) -> dict:
    """The claim as the page reads it. `parent` is the claim it was built on and `derived` how many were
    built on it; `pin` is the live pin that copies it; `chat` the conversation its source names, when it
    still exists; `space` the installed space whose area it stands in."""
    found = _CHAT.search(c.source)
    return {"id": c.id, "text": c.text, "source": c.source, "label": c.label, "day": c.day,
            "kind": c.kind, "area": c.area, "person": c.person, "pinned": c.pinned,
            "state": c.state, "tainted": c.tainted, "sha256": c.sha256,
            "parent": c.parent or None, "derived": c.derived, "pin": c.pin or None,
            "chat": (chats or {}).get(found.group("short")) if found else None,
            "space": (spaces or {}).get(c.area or "") if c.kind == "area" else None}


def _named(e: memory_types.RosterEntry) -> dict:
    return {"name": e.name, "count": e.count, "as_of": e.as_of}


def _area(e: memory_types.RosterEntry) -> dict:
    return {**_named(e), "banner": e.banner}


def _scope(request: Request, space: str | None) -> memory_types.Scope | None:
    """The cut a `space` asks for: that space's area, or (`none`) everything outside every space's
    areas. A name no installed space has is a 400, never an empty page that reads as "nothing here"."""
    if space is None:
        return None
    areas = _space_areas(request)
    if space == NO_SPACE:
        return memory_types.Scope(tuple(areas), inside=False)
    mine = tuple(area for area, name in areas.items() if name == space)
    if not mine:
        raise HTTPException(400, {"error": "bad_space", "detail": f"no installed space is called {space!r}",
                                  "hint": f"a space's name from GET /spaces, or {NO_SPACE!r}"})
    return memory_types.Scope(mine)


@router.get("/memory/claims")
def memory_claims(request: Request, view: str = Query("recent"), q: str = Query(""),
                  cursor: str | None = Query(None), space: str | None = Query(None),
                  limit: int = Query(50, ge=1, le=100)) -> dict:
    """`{claims, next}`: live claims of one view, newest day first; `next` is the cursor of the
    following page, null on the last. A claim's `id` hashes its path: a move gives it a new one.
    `space` keeps the claims in that installed space's area, or (`none`) those in no space's."""
    scope = _scope(request, space)
    with contextlib.closing(_conn(request)) as conn:
        try:
            page = memory_service(conn).list_claims(view, q, cursor, limit, scope)
        except memory_errors.BadClaimQuery as exc:
            raise HTTPException(400, {"error": f"bad_{exc.field}", "detail": str(exc),
                                      "hint": _HINTS[exc.field]}) from None
        memory = memory_service(conn)
        built = {c.id: memory.derived_claims(c.id)[:BUILT_SHOWN] for c in page.claims if c.derived}
        chats = _chats(conn, [*page.claims, *(b for bs in built.values() for b in bs)])
    spaces = _space_areas(request)
    return {"claims": [{**_claim(c, chats, spaces),
                        **({"built": [_claim(b, chats, spaces) for b in built[c.id]]} if c.id in built else {})}
                       for c in page.claims], "next": page.next}


@router.get("/memory/totals")
def memory_totals(request: Request, space: str | None = Query(None)) -> dict:
    """`{claims, own, outside, tainted, imported, unlabeled, held}`: the live claims of the owner's
    page counted by the label each carries, and the lines waiting in `PENDING-HEAD.md`, which are no
    claim yet. `space` counts that space's area, or (`none`) everything outside the spaces."""
    scope = _scope(request, space)
    with contextlib.closing(_conn(request)) as conn:
        memory = memory_service(conn)
        t = memory.claim_totals(scope)
        held = len(memory.held_claims())
    return {"claims": t.claims, "own": t.own, "outside": t.outside, "tainted": t.tainted,
            "imported": t.imported, "unlabeled": t.unlabeled, "held": held}


@router.get("/memory/claims/{claim_id}/derived")
def memory_claim_derived(request: Request, claim_id: str) -> dict:
    """`{claims}`: every live claim built on this one, and on those, nearest first: what a forget would
    take with it. An id that names no claim, or a claim nothing was built on, answers an empty list."""
    with contextlib.closing(_conn(request)) as conn:
        built = memory_service(conn).derived_claims(claim_id)
        chats = _chats(conn, built)
    spaces = _space_areas(request)
    return {"claims": [_claim(c, chats, spaces) for c in built]}


@router.get("/memory/areas")
def memory_areas(request: Request) -> dict:
    """`{areas: [{name, count, as_of, banner, sealed, space}]}`: each area slug with a live claim, its claim count
    and the day it was last confirmed. `name` is what `view=area:<name>` takes; `banner` is the
    line a `fast` area wears above its claims ("last confirmed <day>"), "" for any other. `sealed` is whether
    only chats of its own space read it (a space's area by its layout, any other by `PUT /memory/areas/{slug}`), `space` the installed space
    that owns it or null (`sealed` is left off when the spaces cannot be read). A sealed area with no live claim is listed too, with a count of 0, so it can be opened."""
    spaces = _space_areas(request)
    with contextlib.closing(_conn(request)) as conn:
        memory = memory_service(conn)
        rows = {e.name: _area(e) for e in memory.roster("area")}
        try:
            sealed: frozenset[str] | None = memory.sealed_areas()
        except sqlite3.Error:
            sealed = None       # a space row that does not read back whole: the list stays, with no word on its seals
    rows |= {slug: {"name": slug, "count": 0, "as_of": None, "banner": ""} for slug in sealed or () if slug not in rows}
    return {"areas": [{**row, **({"sealed": row["name"] in sealed} if sealed is not None else {}), "space": spaces.get(row["name"])}
                      for row in sorted(rows.values(), key=lambda r: r["name"])]}


_SLUG = re.compile(r"[a-z][a-z0-9_-]{0,63}")


@guarded.put("/memory/areas/{slug}")
def memory_area_seal(slug: str, request: Request, body: object = Body(...)) -> dict:
    """Seal an area (only chats of its own space read it, and none when no space owns it) or open it: `{"sealed": true|false}`. A space's own area is sealed through its layout
    (the same switch as `PUT /spaces/{name}/layout`; an older seal in `area_seals` of that area is cleared with it), any other in `area_seals`. Answers `{name, sealed, space}`. 404 for a name no area has."""
    if not isinstance(body, dict) or set(body) != {"sealed"} or not isinstance(body["sealed"], bool):
        raise _bad("body: exactly {\"sealed\": true or false}")
    if not _SLUG.fullmatch(slug):
        raise _bad("an area's name is lower-case letters, digits, - and _")
    sealed, owner = body["sealed"], _space_areas(request).get(slug)
    with contextlib.closing(_conn(request)) as read:
        memory = memory_service(read)
        try:
            known = slug in {e.name for e in memory.roster("area")} or slug in memory.sealed_areas() or owner is not None
        except sqlite3.Error as exc:
            raise HTTPException(503, {"error": "spaces_unreadable", "detail": str(exc)}) from None
        if not known:
            raise HTTPException(404, {"error": "no_such_area", "detail": "No area by that name has a claim, a space or a seal."})
    try:
        if owner:
            found = SqliteSpaces(lambda: _conn(request)).one(owner)
            if found is None:
                raise HTTPException(404, {"error": "no_such_space", "detail": "The space that owns that area is gone."})
            layouts_mod.patch(found, SqliteLayouts(lambda: _writable(request)), {"sealed": sealed})
        # One word per area: the layout speaks for an area a space owns, so a seal made before the space was installed (`area_seals`) is cleared as the switch is moved, in either direction.
        with contextlib.closing(_writable(request)) as conn:
            memory_service(conn).seal_area(slug, False if owner else sealed)
    except StoreError as exc:
        raise HTTPException(503, {"error": "spaces_unreadable", "detail": str(exc)}) from None
    return {"name": slug, "sealed": sealed, "space": owner}


@router.get("/memory/people")
def memory_people(request: Request) -> dict:
    """`{people: [{name, count, as_of}]}`, as `/memory/areas`; `name` is what `view=person:<name>`
    takes."""
    with contextlib.closing(_conn(request)) as conn:
        return {"people": [_named(e) for e in memory_service(conn).roster("person")]}


def _bad(detail: str) -> HTTPException:
    return HTTPException(400, {"error": "bad_value", "detail": detail})


def _text(body: dict, key: str) -> str:
    value = body.get(key)
    if not isinstance(value, str) or not value.strip():
        raise _bad(f"{key} must be a non-empty string")
    return value


def _acted(request: Request, verb: Callable[[ClaimVerbs, str], Acted]) -> dict:
    """Run one verb on a connection that may write, and answer in the house shape."""
    trace_id = new_id()
    with contextlib.closing(_writable(request)) as conn:
        try:
            done = verb(memory_service(conn), trace_id)
        except ClaimGone:
            raise HTTPException(404, {
                "error": "gone", "detail": "no live claim has that id",
                "hint": "list the claims again: an edit or a move gives a claim a new id"}) from None
        except NotPinned:
            raise HTTPException(409, {
                "error": "not_pinned", "detail": "that claim is not a pin",
                "hint": "a pin is named by its own id: list view=pinned"}) from None
        except NoRoom as exc:
            raise HTTPException(400, {"error": "no_room", "detail": str(exc)}) from None
        except IndexBehind as exc:
            raise HTTPException(500, {
                "error": "index_behind", "detail": str(exc),
                "hint": f"if this call wrote, trace {trace_id} undoes it"}) from None
        except memory_errors.WriteConflict as exc:
            raise HTTPException(409, _diverged_body(exc)) from None
        except memory_errors.MemoryServiceError as exc:     # `InvalidInput` and every other refusal
            raise _bad(str(exc)) from None
    return {"claim": _claim(done.claim), "trace_id": done.trace_id,
            "also": [{"id": c.id, "text": c.text} for c in done.also]}


@guarded.post("/memory/claims")
def memory_claim_create(request: Request, body: dict = Body(...)) -> dict:
    """`{text, target}`, `target` being `{head: true}`, `{day: true}`, `{area}` or `{person}`: one new claim
    the owner wrote, answered with the claim and the trace that reverts it (null when the line already
    stood as written and nothing was written). The head target stands under `## Pinned` (a full
    head is a 400 `no_room`); the day target is today's note, where a fact the owner tells the page
    waits to be kept; an area note is made only for a slug on the areas list, a person's for any name. The text and a name are at most `claim_chars` long, a text shaped like a secret is
    refused, and both are a 400 `bad_value`. The owner writes at once: nothing is held."""
    text, target = _text(body, "text"), body.get("target")
    kind = next(iter(target)) if isinstance(target, dict) and len(target) == 1 else ""
    if kind in ("head", "day") and target[kind] is True:
        where: dict = {kind: True}
    elif kind in ("area", "person"):
        where = {kind: _text(target, kind)}
    else:
        raise _bad("target must be exactly one of {head: true}, {day: true}, {area} and {person}")
    return _acted(request, lambda memory, trace: memory.create_claim(text, trace_id=trace, **where))


@guarded.patch("/memory/claims/{claim_id}")
def memory_claim_edit(request: Request, claim_id: str, body: dict = Body(...)) -> dict:
    """`{text, expect_sha256}`: the claim re-worded in place, the old wording struck above it. The
    claim keeps its source, so its label and day. `expect_sha256` is the `sha256` the listing gave:
    a note that moved since is a 409 `changed`. A head the longer wording would overfill is a 400
    `no_room`, and a wording longer than `claim_chars` or shaped like a secret is a 400 `bad_value`, as at create."""
    text, expect = _text(body, "text"), _text(body, "expect_sha256")
    return _acted(request, lambda memory, trace: memory.edit_claim(
        claim_id, text, expect, trace_id=trace))


@guarded.post("/memory/claims/{claim_id}/pin")
def memory_claim_pin(request: Request, claim_id: str) -> dict:
    """A copy of the claim under the head's `## Pinned`, answered with its own id; its source names
    the claim it was copied from. A full head is a 400 `no_room`."""
    return _acted(request, lambda memory, trace: memory.pin_claim(claim_id, trace_id=trace))


@guarded.post("/memory/claims/{claim_id}/unpin")
def memory_claim_unpin(request: Request, claim_id: str) -> dict:
    """Strike a pin, named by the pin's own id (`view=pinned`); the claim it copies stays. A claim
    that is no pin is a 409 `not_pinned`."""
    return _acted(request, lambda memory, trace: memory.unpin_claim(claim_id, trace_id=trace))


#: How many phrases one count takes, and how long one may be: past `claim_chars`, so a claim's own words fit.
MAX_PHRASES, PHRASE_CHARS = 10, 1000


def _phrases(body: object) -> list[str] | None:
    """The owner's `phrases`, or None when the body names none: 1 to `MAX_PHRASES` strings of 3 to `PHRASE_CHARS` characters."""
    if not isinstance(body, dict) or "phrases" not in body:
        return None
    given = body["phrases"]
    if not (isinstance(given, list) and 1 <= len(given) <= MAX_PHRASES
            and all(isinstance(p, str) and 3 <= len(" ".join(p.split())) <= PHRASE_CHARS for p in given)):
        raise _bad(f"phrases: 1 to {MAX_PHRASES} strings of 3 to {PHRASE_CHARS} characters")
    return given


def _remains(request: Request, phrases: list[str]) -> dict:
    with contextlib.closing(_conn(request)) as conn:
        found = memory_service(conn).remains(phrases, sessions_mod.holding(conn))
    return {"phrases": list(found.phrases), "held": [{"store": store, "count": n} for store, n in found.held],
            "untouched": list(found.untouched)}


@guarded.post("/memory/remains")
def memory_remains(request: Request, body: object = Body(...)) -> dict:
    """`{phrases}`: `{phrases, held: [{store, count}], untouched}`, how many chats, index rows, run traces, memory snapshots and
    undo-log writes hold one of them, literally and without case (a null count could not be read); `untouched` are never read.
    A read, sent as a POST so the words stay out of the URL and its logs."""
    phrases = _phrases(body)
    if phrases is None:
        raise _bad("body: {\"phrases\": [...]}")
    return _remains(request, phrases)


@guarded.post("/memory/claims/{claim_id}/forget")
def memory_claim_forget(request: Request, claim_id: str, body: object = Body(None)) -> dict:
    """Strike the claim, the day's line it was filed from, and every claim built on it (`GET .../derived` lists them first): no view lists
    them any more and the change log keeps the writes, all under the one `trace_id`. `also` names those
    taken with it; `remains` is where the body's `phrases` (else the claim's words) still are, counted after the strike within a budget."""
    phrases = _phrases(body)
    done = _acted(request, lambda memory, trace: memory.forget_claim(claim_id, trace_id=trace, origin=True))
    # THE STRIKE IS THE ANSWER: the count runs under `claim_actions.BUDGET_S` (a store past it reads "could not check"), and a count that
    # fails outright leaves `remains` out ("was not counted"), never a failure over a forget that worked.
    try:
        return {**done, "remains": _remains(request, phrases or [done["claim"]["text"]])}
    except Exception:  # noqa: BLE001 -- the forget is committed; whatever the count raised is not its outcome
        log.warning("forget %s: where its words still are was not counted", claim_id, exc_info=True)
        return done


@guarded.post("/memory/claims/{claim_id}/move")
def memory_claim_move(request: Request, claim_id: str, body: dict = Body(...)) -> dict:
    """`{area}` or `{person}`: the claim appended to that note, struck where it stood, answered with
    the id it has now. The note is made when it is not there."""
    if ("area" in body) == ("person" in body):
        raise _bad("name exactly one of area and person")
    target = "area" if "area" in body else "person"
    name = _text(body, target)
    return _acted(request, lambda memory, trace: memory.move_claim(
        claim_id, trace_id=trace, **{target: name}))

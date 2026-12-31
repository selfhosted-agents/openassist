"""Undo and "That's wrong" on one line of the morning digest (`docs/specs/feel.md`).

Each writes as the owner under one trace that `POST /memory/changes/{trace_id}/revert` undoes whole. The act is found again from the night as it stands now, never from what the page
last showed: a claim the owner or a later run changed since writes nothing and is a 409 `changed`, and so is a line another act already settled the other way. A lost race takes back what
the act wrote, reads the night once more and tries again; when that write cannot be taken back, the answer carries its trace, so "Undo that" still has it.
"""

from __future__ import annotations

import contextlib
import logging
from zoneinfo import ZoneInfo

from fastapi import HTTPException, Request

from core.api.v1._base import _writable
from core.api.v1.claims import _bad, _remains
from core.memory import ports as memory_errors
from core.memory.claimverbs import ClaimGone, ClaimVerbs, IndexBehind, NoRoom
from core.memory.factory import service as memory_service
from core.memory.ports import fate
from core.types import new_id
from core.views.reads import digest as digest_mod

log = logging.getLogger(__name__)

#: The owner's word for each act, as the reason of the strike and the actor of the write carry it (`fate.UNDONE`, `fate.WRONG`).
WORDS = {"undo": fate.UNDONE, "wrong": fate.WRONG}

#: How many writes of one act are read to see whether any stays: an act writes two at most.
_WRITES = 10


def _asked(line: digest_mod.Line, kind: str) -> bool:
    """Whether the line already stands as this act leaves it, so a second press is a no-op; a Let go put back reads the same for either."""
    return line.state == WORDS[kind] or line.state == "restored"


def _changed() -> HTTPException:
    return HTTPException(409, {"error": "changed", "detail": "that claim has changed since the night",
                               "hint": "open it in Memory"})


def _line(conn, zone: ZoneInfo, now: int, line_id: str) -> digest_mod.Line:
    found = digest_mod.of_night(conn, zone, now, footer=False).find(line_id)
    if found is None:
        raise HTTPException(404, {"error": "no_such_line", "detail": "the night has no such line"})
    return found


def _write(memory: ClaimVerbs, line: digest_mod.Line, word: str, trace_id: str) -> str | None:
    """What the act does to this kind of line, and the trace it wrote (None when everything already stood)."""
    wrong = word == fate.WRONG
    if line.kind == "learned":
        return memory.forget_claim(line.claim_id, trace_id=trace_id, why=word, origin=wrong).trace_id
    if line.kind == "updated":
        return memory.restore_claim(line.olds, trace_id=trace_id, why=word, replace=line.claim_id, origin=wrong).trace_id
    return memory.restore_claim([line.claim_id], trace_id=trace_id, why=word).trace_id


def _take_back(memory: memory_errors.MemoryService, trace_id: str) -> bool:
    """Whether what an act wrote before a race stopped it is undone or was never written; False when a write stays because its note moved again."""
    try:
        memory.revert_trace(trace_id, actor="owner:api")
    except memory_errors.RevertRefused:
        return not any(w["committed"] and not w["reverts_audit_id"] for w in memory.memory_writes(trace_id=trace_id, limit=_WRITES))
    return True


def act(request: Request, zone: ZoneInfo, now: int, line_id: str, kind: str) -> dict:
    """`{line, trace_id}` (and `remains` for a "wrong"): the line as it now stands, and the trace that undoes the act, null when nothing was written."""
    word = WORDS[kind]
    with contextlib.closing(_writable(request)) as conn:
        memory = memory_service(conn)
        for attempt in (1, 2):
            line = _line(conn, zone, now, line_id)
            if line.state in digest_mod.SETTLED:
                if not _asked(line, kind):
                    raise _changed()
                return {"line": line.public(), "trace_id": None}
            if line.kind == "stopped":
                raise _bad("that line has nothing to undo")
            if line.state == "changed":
                raise _changed()
            trace_id = new_id()
            try:
                written = _write(memory, line, word, trace_id)
                break
            except (ClaimGone, memory_errors.WriteConflict):
                if not _take_back(memory, trace_id):
                    written = trace_id      # half done and it stays: the line says what it now is, and this trace is what undoes it
                    break
                if attempt == 2:
                    raise _changed() from None
            except NoRoom as exc:
                raise HTTPException(409, {"error": "no_room", "detail": str(exc)}) from None
            except IndexBehind as exc:
                raise HTTPException(500, {"error": "index_behind", "detail": str(exc),
                                          "hint": f"if this call wrote, trace {trace_id} undoes it"}) from None
            except memory_errors.MemoryServiceError as exc:
                raise _bad(str(exc)) from None
        answer = {"line": _line(conn, zone, now, line_id).public(), "trace_id": written}
    if kind == "wrong":
        # The act is the answer: a count that fails leaves `remains` out, as the forget route does.
        try:
            answer["remains"] = _remains(request, [line.text])
        except Exception:  # noqa: BLE001 -- the act is committed; whatever the count raised is not its outcome
            log.warning("digest %s: where its words still are was not counted", line_id, exc_info=True)
    return answer

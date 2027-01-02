"""`MemoryDoor` over `MemoryService` and the index: what the loop is handed from memory.

The six memory tools each leave a `memory_access` row (a room door writes the room's own file). The tools
are `MemoryService.handle_tool` unchanged; the door adds the log, the digest budget, the namespace policy
(`policy`) and the space seals (`spacescope`: a sealed area of another space, and lines belonging to it,
are refused or left out everywhere; an unsealed area only ranks first in its own space). An unreadable
index is an empty digest, not a failed turn.

Policy is applied to the folder's spelling of a path. A read in a closed namespace is refused and its
hits left out; a write is refused where the namespace is `none`, or `owner` after the session read the
internet; a write to a held namespace waits in `PENDING-HEAD.md`. Whole-note and head tools run only
after the owner's card, and are refused when `pause_irreversible` is off. A `None` posture is unknown and
counts as internet taint.
"""

from __future__ import annotations

import logging
import re
import sqlite3
from collections.abc import Callable, Iterable, Mapping
from dataclasses import replace
from typing import Any

from core.memory.adapters import access, embedder, folder, keyfile, store, vectors
from core.memory.app import asked, curate, episodic, pending, policy, retrieval, spacescope
from core.memory.domain import asks
from core.memory.domain import caps as caps_mod
from core.memory.domain import claimtext
from core.memory.domain import lineage as lineage_mod
from core.memory.domain.cut import cut_on_line
from core.memory.door import NO_MATCH_ROW, TEXT_NOT_A_STRING, Digest, Persona, Posture, Turn, not_a_string
from core.memory.ports import MEMORY_FILE, PERSONA_FILE, MemoryService
from core.plugins.domain.workload_spec import WriteMode
from core.security import rails
from core.types import FailedAnswer

__all__ = ["MemoryDoorAdapter"]

logger = logging.getLogger(__name__)

#: The sentences `looptools` answers a write with.
_KEPT = re.compile(r"^(?:Already kept|Kept) in (?P<path>[^,;]+)(?:, line (?P<line>\d+))?")

#: A search hit's fence, `<note path="…">`.
_FENCE = re.compile(r'<note path="([^"]*)">')

#: How many held changes the owner is asked about before a turn's holds are refused.
HELD_LIMIT = 50


def _canonical(path: Any) -> str:
    """The folder's spelling of `path`, `""` when blank or outside (the tool refuses those itself)."""
    raw = str(path or "").strip()
    try:
        return folder.canonical(raw) if raw else ""
    except (store.OutsideFolder, OSError, ValueError):
        return ""


def _namespace(path: Any) -> str:
    canonical = _canonical(path)
    try:
        return policy.namespace_of(canonical) if canonical else ""
    except policy.PolicyError:
        return ""


class _Readable:
    """Whether a hit's note is open to a turn: its namespace's read mode under `posture`, and not `closed`.

    `closed`, `semantic` and `area` are public so the search can use them in its query."""

    def __init__(self, posture: Posture | None, closed: tuple[str, ...] = (), semantic: retrieval.Semantic | None = None, area: str | None = None) -> None:
        self._posture, self.closed, self.semantic, self.area = posture, closed, semantic, area
        self._shut = {note.casefold() for note in closed}

    def __call__(self, path: str) -> bool:
        canonical = _canonical(path)
        if canonical.casefold() in self._shut:
            return False
        try:
            return policy.read_allowed(policy.namespace_of(canonical), self._posture)
        except policy.PolicyError:
            return False


def _int(value: Any) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _paths(found: Iterable[str]) -> tuple[str, ...]:
    """The notes a row names: each once, the first fifty."""
    return tuple(dict.fromkeys(found))[:50]


class MemoryDoorAdapter:
    """The one `MemoryDoor`; `conn` None answers only what needs no index."""

    def __init__(self, memory: MemoryService, conn: sqlite3.Connection | None,
                 is_outside: Callable[[str, str], bool] | None = None, *, room: bool = False) -> None:
        self._memory, self._conn, self._is_outside, self._room = memory, conn, is_outside, room

    # ------------------------------------------------------------------------- the digest ----

    def digest(self, turn: Turn, posture: Posture | None) -> Digest:
        """The persona, head and hits in one call and one row; the persona is read even with memory off."""
        persona = self.persona(turn.persona_bytes).shown if turn.persona_bytes > 0 else ""
        head, hits, used, hinted = self._block(turn, persona, posture) if turn.memory else ("", "", [], ())
        digest = Digest(persona, head, hits, tuple(used), lede=f"{retrieval.RETRIEVED_HEADING}\n\n{retrieval.UNTRUSTED_BANNER}", hinted=hinted)
        text = persona + digest.block
        # The row says when the question was searched and nothing matched, so the receipt can (`retrieval.found_nothing`).
        self._record(turn, "digest", posture, text, len(text.encode("utf-8")),
                     paths=_paths(u["path"] for u in used), namespace=NO_MATCH_ROW if retrieval.found_nothing(hits) else "")
        return digest

    def _block(self, turn: Turn, persona: str,
               posture: Posture | None) -> tuple[str, str, list[dict[str, Any]], tuple[str, ...]]:
        """Head and hits within `memory.digest_bytes` beside the persona; only hits are cut."""
        budget = caps_mod.caps()["digest_bytes"] - len(persona.encode("utf-8"))
        limit = turn.depth if turn.words.strip() else 0
        try:
            return retrieval.memory_parts(
                self._conn, turn.words, hits=limit > 0, limit=limit, head=turn.prefix is None,
                exclude=turn.seen, shown=turn.prefix, budget=budget,
                readable=_Readable(posture, self._closed_areas(turn)),
                semantic=self._semantic(turn.words) if limit > 0 else None, area=self._lens(turn),
                past=self._past(turn, posture) if limit > 0 else None)
        except sqlite3.Error:
            return "", "", [], ()

    def _past(self, turn: Turn, posture: Posture | None) -> Callable[[str], list[tuple[str, str, int]]] | None:
        """`episodic.pointer` for this turn, leaving out its own conversation and sealed spaces' chats; None when shut."""
        conn = self._conn
        if conn is None or not turn.run:
            return None
        try:
            if not policy.read_allowed("days", posture):
                return None
        except policy.PolicyError:
            return None

        def named(words: str) -> list[tuple[str, str, int]]:
            row = conn.execute("SELECT conversation_id FROM runs WHERE trace_id = ?", (turn.run,)).fetchone()
            return episodic.pointer(conn, words, exclude_session=str(row[0] or "") if row else "",
                                    exclude_spaces=spacescope.sealed_spaces_from(conn, turn.run),
                                    exclude_areas=tuple(sorted(spacescope.closed_to(conn, turn.run))))
        return named

    def _closed_areas(self, turn: Turn) -> tuple[str, ...]:
        """The area notes this turn may not read. Raises when the database cannot say: no area is read on a guess."""
        return spacescope.sealed_from(self._conn, turn.run) if self._conn is not None else ()

    def _lens(self, turn: Turn) -> str | None:
        """The area of the space this turn is filed under, which ranks first; none when it cannot be told."""
        try:
            return spacescope.boosted_area(self._conn, turn.run) if self._conn is not None else None
        except sqlite3.Error:
            return None

    def _semantic(self, words: Any, wait_s: float | None = None) -> retrieval.Semantic | None:
        """The meaning arm for these words, or None (switched off, no vectors, no sqlite-vec, embedder slower than `wait_s`).

        Never raises and never calls a chat model."""
        planned = embedder.plan()
        words = str(words or "")
        if planned is None or self._conn is None or not words.strip():
            return None
        try:
            dim = vectors.stored_dim(self._conn, planned.model, planned.dim)
            if dim is None or vectors.availability(self._conn):
                return None
            vector = embedder.embed_query(words, model=planned.model, dim=dim, wait_s=caps_mod.caps()["embed_wait_ms"] / 1000 if wait_s is None else wait_s)
        except (embedder.EmbedderUnavailable, sqlite3.Error) as exc:
            logger.info("memory is searched by keyword alone this turn: %s", exc)
            return None
        conn, model = self._conn, planned.model
        return retrieval.Semantic(lambda **kw: vectors.nearest(conn, vector, model=model, dim=dim, **kw))

    # --------------------------------------------------------------------------- the tools ----

    def memory_read(self, path: Any, from_: Any = None, lines: Any = None, *, turn: Turn,
                    posture: Posture | None) -> str:
        where = str(path or "").strip()
        # A past conversation reads as the day notes it is kept as; the `days` row decides.
        talk = where.casefold().startswith("conversation:")
        if not talk and (sidecar := self._sidecar("memory_read", where, turn, posture)):
            return sidecar
        namespace = "days" if talk else _namespace(where)
        if closed := self._closed("memory_read", namespace, turn, posture, path=where):
            return closed
        if not talk and (shut := self._shut_area("memory_read", where, turn, posture)):
            return shut
        # EVERY NOTE IS READ THROUGH THE SEAL: the index lists the areas, and a day or person note holds lines written from a sealed space's chat (`looptools._read` blanks them).
        try:
            readable = _Readable(posture, self._closed_areas(turn))
        except sqlite3.Error:
            return self._refuse(turn, posture, "memory_read", "which areas of memory belong to which space could not be read, so no note is read. Nothing was read.",
                                path=_canonical(where), namespace=namespace)
        answer = self._memory.handle_tool(
            "memory_read", {"path": path, "from": from_, "lines": lines}, trace_id=turn.run, readable=readable)
        self._record(turn, "read", posture, answer, _size(answer), path=where,
                     namespace=namespace, line=_int(from_))
        return answer

    def memory_search(self, query: Any, limit: Any = None, scope: Any = None, since: Any = None, until: Any = None, history: Any = None, *,
                      turn: Turn, posture: Posture | None) -> str:
        # Past conversations are searched as the day notes they are kept as: the `days` row decides.
        if str(scope or "").strip().lower() == "conversations" \
                and (closed := self._closed("memory_search", "days", turn, posture)):
            return closed
        try:
            readable = _Readable(posture, self._closed_areas(turn), self._semantic(query, embedder.SEARCH_WAIT_S) if str(scope or "notes").strip().lower() == "notes" else None, self._lens(turn))
        except sqlite3.Error:
            return self._refuse(turn, posture, "memory_search", "which areas of memory belong to which space could not be read, so no area is searched. "
                                "Nothing was read.")
        answer = self._memory.handle_tool(
            "memory_search", {"query": query, "limit": limit, "scope": scope, "since": since, "until": until, "history": history}, trace_id=turn.run,
            readable=readable)
        # The search's own outcome, so a receipt never reads an answer of past conversations (`<note source=…>`, no path) as "nothing matched".
        self._record(turn, "search", posture, answer, _size(answer),
                     paths=_paths(_FENCE.findall(answer)), namespace=NO_MATCH_ROW if answer.strip() and "<note " not in answer else "")
        return answer

    def memory_write(self, text: Any, person: Any = None, *, turn: Turn,
                     posture: Posture | None) -> str:
        who = str(person or "").strip()
        target = self._write_target(who)
        # A turn answering the owner keeps only when their words ask; a passing fact is extraction's.
        if self._unasked(turn, posture):
            return self._refuse(turn, posture, "memory_write", asks.UNASKED, path=target)
        if isinstance(text, str):
            # THE FACT THE MODEL COMPOSED, not the answer's reference mark or the "just save it" it was typed with; a text that is only that instruction holds no fact, and is not kept as one.
            text = claimtext.without_save_tail(claimtext.without_citation_marks(text))
            if claimtext.only_tells_how_to_save(text):
                return self._refuse(turn, posture, "memory_write", "the text only says how to save, so it holds no fact. Nothing was written.", path=target)
        try:
            namespace = policy.namespace_of(target)
            mode = policy.write_mode(namespace)
        except policy.PolicyError as exc:
            return self._refuse(turn, posture, "memory_write", str(exc), path=target)
        if mode is WriteMode.HELD:
            return self._hold(turn, posture, text, who, target, namespace)
        if mode is not WriteMode.ALWAYS:
            return self._refuse(turn, posture, "memory_write", _barred(target, namespace, mode),
                                path=target, namespace=namespace)
        owner = self._owner_said(turn, text)
        label = self._label(turn, posture, owner)
        answer = self._memory.handle_tool(
            "memory_write", {"text": text, "person": person}, trace_id=turn.run,
            lineage=label, owner=label == lineage_mod.OWN and owner)
        kept = _KEPT.match(answer)
        path, line = (kept["path"], _int(kept["line"])) if kept else ("", 0)
        # A refused claim is never hashed: a hash of a guessable secret is the secret.
        claim = "" if isinstance(answer, FailedAnswer) else str(text or "").strip()
        self._record(turn, "write", posture, claim, _size(answer), path=path,
                     namespace=_namespace(path), line=line, claim_id=self._claim_id(path, line))
        return answer

    def memory_edit_head(self, action: Any = None, old_text: Any = None, new_text: Any = None,
                         file: Any = None, *, turn: Turn, posture: Posture | None) -> str:
        arguments = {"action": action, "old_text": old_text, "new_text": new_text, "file": file}
        return self._edit("memory_edit_head", arguments, turn, posture)

    def delete_note(self, path: Any, why: Any = None, *, turn: Turn,
                    posture: Posture | None) -> str:
        return self._edit("delete_note", {"path": path, "why": why}, turn, posture)

    def move_note(self, path: Any, to_path: Any, to_ns: Any = None, why: Any = None, *,
                  turn: Turn, posture: Posture | None) -> str:
        arguments = {"path": path, "to_path": to_path, "to_ns": to_ns, "why": why}
        return self._edit("move_note", arguments, turn, posture)

    def _unasked(self, turn: Turn, posture: Posture | None) -> bool:
        """Does this turn answer the owner with words that ask nothing to be kept? False for a run that answers no message of theirs; True when their words cannot be read."""
        if self._conn is None or not turn.run:
            return False
        try:
            words = asked.owner_words(self._conn, turn.run)
            if words is None or asks.keep_asked(words):
                return False
            if not asks.said_yes(words):
                return True
            # A YES COUNTS ONLY FOR THE ASSISTANT'S OWN OFFER: outside text read by any answer the model still sees may have written it.
            offer, runs = asked.answered(self._conn, turn.run)
        except sqlite3.Error:
            return True
        return not (asks.keep_offered(offer) and self._label(turn, posture) == lineage_mod.OWN
                    and all(self._lineage(replace(turn, run=run)) == lineage_mod.OWN for run in runs))

    def refusal(self, name: str, arguments: Mapping[str, Any], *, turn: Turn,
                posture: Posture | None) -> str:
        """Why a card-gated tool may not change what it names, before any card is drawn; "" when nothing bars it.

        A sealed area's note is shut to change as to reading, so no card is drawn for it."""
        touched = _touched(name, arguments)
        # A block of the head is not one line: the edit matches one live line, so a card for a section could only fail.
        if name == "memory_edit_head" and touched and asks.block_edit(arguments.get("old_text"), arguments.get("new_text"),
                                                                      head=touched[0] == MEMORY_FILE):
            return str(self._refuse(turn, posture, name, asks.BLOCK_EDIT, path=touched[0], namespace=_namespace(touched[0])))
        for note in touched:
            if refused := self._sidecar(name, note, turn, posture):
                return str(refused)
        for note in touched:
            if refused := self._shut_area(name, note, turn, posture, changing=True):
                return str(refused)
        for note in touched:
            if refused := self._barred_write(name, note, turn, posture):
                return str(refused)
        return ""

    def _edit(self, name: str, arguments: dict[str, Any], turn: Turn,
              posture: Posture | None) -> str:
        """Re-check a card-gated tool when it runs: the card satisfied `held`; `owner` also needs a clean session.

        The same question is asked before the card (`refusal`)."""
        if sentence := self.refusal(name, arguments, turn=turn, posture=posture):
            return FailedAnswer(sentence, "not_run")
        answer = self._memory.handle_tool(name, arguments, trace_id=turn.run,
                                          lineage=self._lineage(turn))
        # The row names the folder's spelling of the note, not the model's.
        first = str(arguments.get("path") or arguments.get("file") or MEMORY_FILE).strip()
        self._record(turn, "write", posture, answer, _size(answer), tool=name,
                     path=_canonical(first) or first, namespace=_namespace(first))
        return answer

    # --------------------------------------------------------------------- the policy ----

    def _write_target(self, person: str) -> str:
        """The note `memory_write` appends to: a person's file that exists, else today's note."""
        try:
            return ((folder.person_file(person) if person else None)
                    or folder.daily_path(folder.today()))
        except ValueError:
            return folder.daily_path(folder.today())

    def _barred_write(self, tool: str, note: str, turn: Turn,
                      posture: Posture | None) -> FailedAnswer | None:
        """The refusal for a card-gated tool changing `note`, `None` when the policy lets it."""
        canonical = _canonical(note)
        if not canonical:           # blank, or outside the folder: the tool refuses in its words
            return None
        try:
            namespace = policy.namespace_of(canonical)
            mode = policy.write_mode(namespace)
        except policy.PolicyError as exc:
            return self._refuse(turn, posture, tool, str(exc), path=canonical)
        if mode is WriteMode.NONE or (mode is WriteMode.OWNER and policy.tainted(posture)):
            return self._refuse(turn, posture, tool, _barred(canonical, namespace, mode),
                                path=canonical, namespace=namespace)
        # The card is these tools' only brake: with the pause off nobody approved this.
        if why := rails.card_missing(tool):
            return self._refuse(turn, posture, tool, f"{why} Nothing was changed.",
                                path=canonical, namespace=namespace)
        return None

    def _closed(self, tool: str, namespace: str, turn: Turn, posture: Posture | None, *,
                path: str = "") -> FailedAnswer | None:
        """The refusal for a read of `namespace`, `None` when the policy opens it to this posture."""
        try:
            if policy.read_allowed(namespace, posture):
                return None
        except policy.PolicyError as exc:
            return self._refuse(turn, posture, tool, str(exc), path=path, namespace=namespace)
        return self._refuse(turn, posture, tool,
                            f"the {namespace} notes are closed to this session. Nothing was read.",
                            path=path, namespace=namespace)

    def _sidecar(self, tool: str, where: str, turn: Turn, posture: Posture | None) -> FailedAnswer | None:
        """The refusal for a path in a `.keys/` sidecar (derived paraphrases, not a note); `None` otherwise."""
        canonical = _canonical(where) or str(where or "").strip().lstrip("./")
        if not canonical.casefold().startswith(f"{keyfile.KEYS_DIR}/") and canonical.casefold() != keyfile.KEYS_DIR:
            return None
        return self._refuse(turn, posture, tool, f"{canonical} holds derived search keys, not a note. Nothing was read or changed.", path=canonical)

    def _shut_area(self, tool: str, where: str, turn: Turn, posture: Posture | None, *, changing: bool = False) -> FailedAnswer | None:
        """The refusal for a read (or, with `changing`, a move or a delete) of another space's area note, `None` for any other note and for the area of the turn's own space."""
        done = "changed" if changing else "read"
        canonical = _canonical(where)
        if not canonical.casefold().startswith(f"{folder.AREAS_DIR}/".casefold()):     # a disk that ignores case reads `Areas/Homelab.md` as `areas/homelab.md`
            return None
        try:
            shut = canonical.casefold() in {closed.casefold() for closed in self._closed_areas(turn)}
        except sqlite3.Error:
            return self._refuse(turn, posture, tool, f"which areas of memory belong to which space could not be read, so no area is {done}. Nothing was {done}.",
                                path=canonical, namespace="areas")
        if not shut:
            return None
        return self._refuse(turn, posture, tool, f"{canonical} is the memory area of a space this conversation is not in, and the user keeps it to that space. "
                            f"Nothing was {done}.", path=canonical, namespace="areas")

    def _refuse(self, turn: Turn, posture: Posture | None, tool: str, why: str, *, path: str = "",
                namespace: str = "") -> FailedAnswer:
        sentence = f"Refused: {why}"
        self._record(turn, "refused", posture, sentence, 0, tool=tool, path=path, namespace=namespace)
        return FailedAnswer(sentence, "not_run")

    def _hold(self, turn: Turn, posture: Posture | None, text: Any, person: str, target: str,
              namespace: str) -> str:
        """A write to a held namespace waits in `PENDING-HEAD.md`, checked as `append_claim` checks, its kind carrying the posture."""
        tool = "memory_write"
        if not_a_string(text):
            return self._refuse(turn, posture, tool, TEXT_NOT_A_STRING, path=target, namespace=namespace)
        claim = " ".join(str(text or "").split())
        if not claim:
            return self._refuse(turn, posture, tool, "memory_write needs text.", path=target)
        if curate.is_sensitive(claim):
            return self._refuse(turn, posture, tool, "that reads like a secret (a password, key or "
                                "token), not a fact worth keeping. Nothing was held.",
                                path=target, namespace=namespace)
        if len(pending.held()) >= HELD_LIMIT:
            return self._refuse(turn, posture, tool, f"{HELD_LIMIT} changes already wait for the "
                                "user; they judge those first. Nothing was held.", path=target,
                                namespace=namespace)
        kind = f"person {folder.file_stem(person)} ({access.posture_text(posture) or 'unknown'})"
        if not (pending.hold(self._conn, kind=kind, claim=claim, day=folder.today(),
                             source_path=target, trace_id=turn.run or "unattributed",
                             label=self._label(turn, posture))
                or pending.standing(kind=kind, claim=claim)):
            return self._refuse(turn, posture, tool, "the held list changed under the write; "
                                "say it again. Nothing was held.", path=target,
                                namespace=namespace)
        answer = (f"Held for the person you work for: nothing was written to {target} yet. "
                  "They judge it on the Memory page.")
        self._record(turn, "held", posture, claim, len(answer.encode("utf-8")), tool=tool,
                     path=target, namespace=namespace)
        return answer

    # ------------------------------------------------------------- beside a turn's calls ----

    def persona(self, cap: int) -> Persona:
        try:
            text = self._memory.read_note(PERSONA_FILE)
        except Exception:                                                 # noqa: BLE001
            return Persona()
        shown, cut = cut_on_line(text, cap, PERSONA_FILE)
        return Persona(text, shown, cut)

    def has_claims(self) -> bool:
        try:
            return any(not c.struck for entry in self._memory.list_tree()
                       for c in self._memory.note_claims(entry["path"]))
        except FileNotFoundError:
            return False

    def note_identity(self, ns: str, path: str) -> tuple[str | None, int | None]:
        return self._memory.note_identity(ns, path)

    def owner_tz(self) -> str:
        return str(self._memory.owner_tz())

    def tool_specs(self) -> list[dict[str, Any]]:
        return self._memory.tool_specs()

    # ----------------------------------------------------------------------------- the log ----

    def _label(self, turn: Turn, posture: Posture | None, owner: bool = False) -> str:
        """The label this turn's claim carries: doubtful after the internet was read, or when the sentinel says
        the words came from a read (`policy.derived`), so copied owner lines are never written as `own`.

        ONE EXCEPTION: `owner`, the text is what the owner typed this turn (`asked.owner_said`), and the sentinel does not mark it derived. Nothing a run read
        produced those words, so they are `[own]` in any chat, and only those."""
        if policy.derived(posture):
            return lineage_mod.DERIVED
        if owner:
            return lineage_mod.OWN
        return lineage_mod.DERIVED if policy.tainted(posture) else self._lineage(turn)

    def _owner_said(self, turn: Turn, text: Any) -> bool:
        if self._conn is None or not turn.run or not isinstance(text, str):
            return False
        try:
            return asked.owner_said(text, asked.owner_words(self._conn, turn.run))
        except sqlite3.Error:
            return False      # unread words are never the owner's: the claim is written doubtful, not `[own]`

    def _lineage(self, turn: Turn) -> str:
        """The label a claim this run writes carries: what the run read, else the doubtful one."""
        if self._is_outside is None:
            return lineage_mod.DERIVED
        return self._memory.lineage_of_run(turn.run, self._is_outside)

    def _claim_id(self, path: str, line: int) -> str:
        if not line or self._conn is None:
            return ""
        try:
            row = self._conn.execute("SELECT claim_id FROM claims WHERE path = ? AND line_no = ?",
                                     (path, line)).fetchone()
        except sqlite3.Error:
            return ""
        return row[0] if row else ""

    def _record(self, turn: Turn, kind: str, posture: Posture | None, text: str, nbytes: int, *,
                tool: str = "", paths: tuple[str, ...] = (), **where: Any) -> None:
        if turn.run and self._conn is not None:
            access.record(self._conn, run=turn.run, turn=turn.id, kind=kind,
                          tool=tool or ("digest" if kind == "digest" else f"memory_{kind}"),
                          posture=posture, text=text, nbytes=nbytes, paths=paths, room=self._room, **where)


def _touched(name: str, arguments: Mapping[str, Any]) -> tuple[str, ...]:
    """The notes a card-gated tool changes, as the model spelled them (a move's destination too)."""
    def given(key: str) -> str:
        return str(arguments.get(key) or "").strip()

    if name == "memory_edit_head":
        where = given("file") or MEMORY_FILE
        return (where,) if where in (MEMORY_FILE, PERSONA_FILE) else ()
    if name == "delete_note":
        return (given("path"),)
    return (given("path"), given("to_path")) if name == "move_note" else ()


def _size(answer: str) -> int:
    """What a call handed over: nothing, for a call that failed."""
    return 0 if isinstance(answer, FailedAnswer) else len(answer.encode("utf-8"))


def _barred(path: str, namespace: str, mode: WriteMode) -> str:
    """Why a turn may not write `path`."""
    if not namespace:
        return (f"no part of the memory folder is named for {path}, so a turn may not write it. "
                "Nothing was changed.")
    if mode is WriteMode.OWNER:
        return (f"{path} is for the person you work for to write, and this session has read the internet or shows "
                "no posture to say it has not; they edit it on the Memory page. "
                "Nothing was changed.")
    return f"{path} is not written from a conversation. Nothing was changed."

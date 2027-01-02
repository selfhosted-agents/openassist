"""`InProcessMemoryService`: the one `MemoryService` implementation, delegating to `core.memory`.

It takes the SQLite connection by constructor. Every result is translated into the port's own type
(`_cast`) and every refusal into the port's own exception (`_translated`), so a caller never imports
`core.memory` internals.
"""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, fields
from datetime import datetime
from pathlib import Path
from typing import Any, TypeVar
from zoneinfo import ZoneInfo

from core.memory.adapters import access as access_mod
from core.memory.adapters import claimrows as claimrows_mod
from core.memory.app import claim_actions as claim_actions_mod
from core.memory.app import agreement as agreement_mod
from core.memory.app import areas as areas_mod
from core.memory.adapters import areatag as areatag_mod
from core.memory.app import asked as asked_mod
from core.memory.adapters import asker as asker_mod
from core.memory.domain import caps as caps_mod
from core.memory.domain import claimedit as claimedit_mod
from core.memory.domain import claimid as claimid_mod
from core.memory.domain import claimview as claimview_mod
from core.memory.adapters import clock as clock_mod
from core.memory.adapters import embedding as embedding_mod
from core.memory.app import curate as curate_mod
from core.memory.app import episodic as episodic_mod
from core.memory.app import extract as extract_mod
from core.memory.adapters import folder as folder_mod
from core.memory.app import importer as importer_mod
from core.memory.app import list_claims as list_claims_mod
from core.memory.app import marks as marks_mod
from core.memory.adapters import index as index_mod
from core.memory.domain import lineage as lineage_mod
from core.memory.app import keys as keys_mod
from core.memory.adapters import keyfile as keyfile_mod
from core.memory.app import pending as pending_mod
from core.memory.app import prefs as prefs_mod
from core.memory.app import retrieval as retrieval_mod
from core.memory.app import saidsaved as saidsaved_mod
from core.memory.app import spacescope as spacescope_mod
from core.memory.adapters import revert as revert_mod
from core.memory.app import review as review_mod
from core.memory.adapters import safe_write as sw
from core.memory.adapters import snapshot as snapshot_mod
from core.memory.adapters import store as store_mod
from core.memory.adapters import looptools as tools_mod
from core.memory.app import unanswered as unanswered_mod
from core.memory.adapters import write_audit as write_audit_mod
from core.memory.adapters import writes as writes_mod
from core.memory import ports as err
from core.memory import ports as t
from core.memory.claimverbs import Acted, Remains
from core.memory.door import FORGET_TOOL
from core.memory.ownerlog import Access

__all__ = ["InProcessMemoryService", "OWNER_TYPED"]

#: The actor of the owner's own write of a whole note from the page (`PUT /memory/notes`): the one writer whose bare list items are facts it typed.
OWNER_TYPED = "owner:api"

_T = TypeVar("_T")


def _cast(target: type[_T], source: object) -> _T:
    """`source` copied field by field onto the port's `target` type; the one translation point."""
    names = {f.name for f in fields(target)}
    return target(**{k: v for k, v in asdict(source).items() if k in names})


def _forget_key(what: str, session_id: str) -> str:
    """What a forget's row is hashed from: its conversation and its words, so a retry of it is known and the row tells neither."""
    return f"{session_id}\n{' '.join(what.casefold().split())}"


@contextlib.contextmanager
def _translated():
    """Re-raise every `core.memory` refusal as the port's own exception."""
    try:
        yield
    except folder_mod.MemoryFileRefused as exc:
        raise err.MemoryFileRefused(str(exc)) from exc
    except folder_mod.SensitiveClaim as exc:
        raise err.SensitiveClaimRefused(str(exc)) from exc
    except (sw.Diverged, claim_actions_mod.Changed) as exc:
        raise err.WriteConflict(str(exc), expected=exc.expected, found=exc.found) from exc
    except sw.NotUTF8 as exc:
        raise err.NotUTF8(str(exc)) from exc
    except (sw.SafeWriteError, folder_mod.MoveIncomplete) as exc:
        raise err.MemoryServiceError(str(exc)) from exc
    except store_mod.OutsideFolder as exc:
        raise err.OutsideFolder(str(exc)) from exc
    except revert_mod.RevertError as exc:
        raise err.RevertRefused(str(exc)) from exc
    except snapshot_mod.SnapshotError as exc:
        raise err.SnapshotFailed(str(exc)) from exc
    except importer_mod.ImportRefused as exc:
        raise err.ImportRefused(exc.reasons) from exc
    except IsADirectoryError as exc:  # the folder itself, or a directory in it: not a note
        raise err.MemoryServiceError(f"{exc.filename!r} is a directory, not a note") from exc
    except (claimview_mod.BadViewError, claimview_mod.BadCursorError) as exc:
        raise err.BadClaimQuery(str(exc), field=exc.field) from exc
    except pending_mod.NotHeld as exc:
        raise err.HeldNotLive(str(exc)) from exc
    except pending_mod.NoRoom as exc:
        raise err.HeldNoRoom(str(exc)) from exc
    except ValueError as exc:  # last: `store_mod.OutsideFolder` above is a ValueError too
        raise err.InvalidInput(str(exc)) from exc


class InProcessMemoryService:
    """`MemoryService` over a live folder and index; satisfies the Protocol and `ClaimVerbs` structurally."""

    def __init__(self, conn: sqlite3.Connection | None = None) -> None:
        """`conn` may be omitted for calls that never touch the database.

        `core.memory` skips work when `conn=None`; here every call that needs it raises
        `MemoryServiceError` instead of degrading silently. `handle_tool` and `lineage_of_run` keep their
        own deliberate `None` behaviour."""
        self._conn = conn

    def _db(self) -> sqlite3.Connection:
        """The connection, or `MemoryServiceError` when this service was built without one."""
        if self._conn is None:
            raise err.MemoryServiceError("this MemoryService holds no database connection; "
                                         "build it with InProcessMemoryService(conn)")
        return self._conn

    # ----------------------------------------------------------------- search / read ----

    @_translated()
    def search_notes(self, query: str, *, limit: int = 20) -> list[t.NoteHit]:
        return [_cast(t.NoteHit, h) for h in index_mod.search(self._db(), query, limit=limit)]

    @_translated()
    def search_claims(self, query: str, *, limit: int = 5,
                      include_memory_file: bool = True) -> list[t.ClaimHit]:
        hits = retrieval_mod.search(self._db(), query, limit=limit,
                                    include_memory_file=include_memory_file)
        return [_cast(t.ClaimHit, h) for h in hits]

    @_translated()
    def memory_block(self, query: str, *, hits: bool = True, limit: int = 5, head: bool = True,
                     exclude: frozenset = frozenset(),
                     shown: str | None = None) -> tuple[str, list[dict]]:
        return retrieval_mod.memory_block(self._db(), query, hits=hits, limit=limit, head=head,
                                          exclude=exclude, shown=shown)

    @_translated()
    def defuse(self, text: str) -> str:
        return retrieval_mod.defuse(text)

    @_translated()
    def read_note(self, path: str) -> str:
        return folder_mod.read(path)

    @_translated()
    def list_tree(self) -> list[dict]:
        return folder_mod.tree()

    @_translated()
    def area_view(self, path: str, text: str) -> dict | None:
        if not path.startswith(f"{areas_mod.AREAS_DIR}/"):
            return None
        return {**areas_mod.meta_of(text), "banner": areas_mod.banner(path, text)}

    @_translated()
    def area_path(self, name: str) -> str:
        return areas_mod.path_of(name)

    @_translated()
    def note_claims(self, path: str, text: str | None = None) -> list[t.Claim]:
        return [_cast(t.Claim, c) for c in folder_mod.claims(path, text)]

    @_translated()
    def is_real_day(self, day: str | None) -> bool:
        return folder_mod.is_real_day(day)

    @_translated()
    def daily_path(self, day: str) -> str:
        return folder_mod.daily_path(day)

    @_translated()
    def today(self, now: datetime | None = None) -> str:
        return folder_mod.today(now)

    @_translated()
    def find_claims(self, words: str, *, paths: list[str] | None = None, every: bool = False) -> list[t.Claim]:
        return [_cast(t.Claim, c) for c in folder_mod.find_claims(words, paths=paths, every=every)]

    @_translated()
    def record_forget(self, trace_id: str, outcome: str, *, what: str, session_id: str) -> None:
        access_mod.record(self._db(), run=trace_id, turn="", kind="search", tool=FORGET_TOOL, posture=None,
                          namespace=outcome, text=_forget_key(what, session_id))

    @_translated()
    def forgotten_before(self, what: str, *, session_id: str) -> bool:
        return bool(session_id) and access_mod.struck_before(self._db(), FORGET_TOOL, _forget_key(what, session_id))

    @_translated()
    def facts_in(self, text: str) -> list[str]:
        return asked_mod.facts_in(text)

    @_translated()
    def forget_in(self, text: str) -> str | None:
        return asked_mod.forget_in(text)

    @_translated()
    def area_tagged(self, source: str, *, run: str = "", session: str = "") -> str:
        return spacescope_mod.tagged(self._db(), source, run=run, session=session)

    @_translated()
    def sealed_areas(self) -> frozenset[str]:
        return spacescope_mod.sealed_areas(self._db())

    @_translated()
    def configured_areas(self) -> frozenset[str]:
        """The area slugs the routing file names (or the shipped list): the owner's own, notes or none."""
        return frozenset(slug.casefold() for slug in areas_mod.slugs())

    @_translated()
    def seal_area(self, slug: str, sealed: bool) -> None:
        spacescope_mod.seal_area(self._db(), slug, sealed)

    @_translated()
    def tag_areas(self) -> int:
        return areatag_mod.backfill(self._db())

    @_translated()
    def unkept_note(self, trace_id: str, answer: str) -> str:
        if not saidsaved_mod.claims_saved(answer):
            return ""
        conn = self._db()
        # A write of any outcome but a refusal counts: "Already kept in …; nothing written" is a turn that did what the answer says.
        kept = writes_mod.memory_writes(conn, trace_id=trace_id, limit=1) or any(
            row.kind != "refused" for row in access_mod.rows(conn, run=trace_id, tool="memory_write", limit=50))
        return "" if kept else saidsaved_mod.NOTE

    @_translated()
    def memory_writes(self, *, path: str | None = None, trace_id: str | None = None,
                      actor: str | None = None, limit: int = 50) -> list[dict]:
        return writes_mod.memory_writes(self._db(), path=path, trace_id=trace_id, actor=actor,
                                        limit=limit)

    @_translated()
    def memory_write_detail(self, audit_id: str) -> dict | None:
        return writes_mod.memory_write_detail(self._db(), audit_id)

    @_translated()
    def note_identity(self, ns: str, path: str) -> tuple[str | None, int | None]:
        return index_mod.note_identity(self._db(), ns, path)

    @_translated()
    def loadable(self, audit_id: str) -> dict | None:
        return revert_mod.loadable(audit_id)

    # ----------------------------------------------------------------- propose / write ----

    @_translated()
    def write_note(self, path: str, body: str, *, actor: str, trace_id: str,
                   expected_sha256: str | None = None) -> t.WriteReceipt:
        # A source-less list item the owner typed is their claim (`claimedit.owned`); only `owner:api` is
        # a hand at the keyboard, and persona prose is not a claim note.
        if actor == OWNER_TYPED and claimid_mod.kind_of(folder_mod.canonical(path)) in claimid_mod.CLAIM_NOTES:
            body = claimedit_mod.owned(body, folder_mod.today(), keep=lambda words: not curate_mod.is_sensitive(words))
        receipt = folder_mod.write(self._db(), path, body, actor=actor, trace_id=trace_id,
                                   expected_sha256=expected_sha256)
        return _cast(t.WriteReceipt, receipt)

    @_translated()
    def append_claim(self, day: str, text: str, source: str, *, actor: str, trace_id: str,
                     person: str | None = None,
                     lineage: str = lineage_mod.DERIVED) -> t.Written:
        written = folder_mod.append_claim(self._db(), day, text, source, actor=actor,
                                          trace_id=trace_id, person=person, lineage=lineage)
        return _cast(t.Written, written)

    @_translated()
    def supersede(self, path: str, line_no: int, why: str = "", *, actor: str, trace_id: str,
                 day: str | None = None, expect: str | None = None) -> t.Written:
        try:
            written = folder_mod.supersede(self._db(), path, line_no, why, actor=actor,
                                           trace_id=trace_id, day=day, expect=expect)
        except store_mod.OutsideFolder:
            raise  # a ValueError too, but a containment refusal: `_translated` names it
        except ValueError as exc:
            # "no such line" / "not a claim line": the note is not what the caller read.
            raise err.WriteConflict(str(exc)) from exc
        return _cast(t.Written, written)

    @_translated()
    def delete_note(self, path: str, *, expected_sha256: str, actor: str,
                    trace_id: str) -> t.Written:
        written = folder_mod.delete(self._db(), path, expected_sha256=expected_sha256,
                                    actor=actor, trace_id=trace_id)
        return _cast(t.Written, written)

    @_translated()
    def move_note(self, path: str, to_path: str, *, actor: str, trace_id: str) -> t.Written:
        written = folder_mod.move(self._db(), path, to_path, actor=actor, trace_id=trace_id)
        return _cast(t.Written, written)

    @_translated()
    def revert(self, audit_id: str, *, trace_id: str, actor: str | None = None) -> t.Reverted:
        reverted = revert_mod.revert(self._db(), audit_id, trace_id=trace_id, actor=actor)
        return _cast(t.Reverted, reverted)

    @_translated()
    def list_claims(self, view: str = "recent", q: str = "", cursor: str | None = None,
                    limit: int = 50, scope: t.Scope | None = None) -> t.ClaimPage:
        listing = list_claims_mod.ListClaims(claimrows_mod.SqlClaims(self._db()))
        return listing(view, q, cursor, limit, scope)

    # Reads of the owner's page that are not on `MemoryService` (its file is at its size cap).

    @_translated()
    def claim_totals(self, scope: t.Scope | None = None) -> t.Totals:
        return claimrows_mod.SqlClaims(self._db()).totals(scope)

    @_translated()
    def derived_claims(self, claim_id: str) -> list[t.ClaimView]:
        return claimrows_mod.SqlClaims(self._db()).derived_of(claim_id)

    # The owner's claim verbs (`ClaimVerbs`), kept off `MemoryService`, which is at its size cap.

    @_translated()
    def create_claim(self, text: str, *, head: bool = False, day: bool = False, area: str = "",
                     person: str = "", trace_id: str) -> Acted:
        return claim_actions_mod.CreateClaim(claimrows_mod.FolderNotes(self._db()))(
            text, head=head, day=day, area=area, person=person, trace_id=trace_id)

    @_translated()
    def edit_claim(self, claim_id: str, text: str, expect_sha256: str, *,
                   trace_id: str) -> Acted:
        notes = claimrows_mod.FolderNotes(self._db())
        return claim_actions_mod.EditClaim(notes)(claim_id, text, expect_sha256, trace_id=trace_id)

    @_translated()
    def pin_claim(self, claim_id: str, *, trace_id: str) -> Acted:
        return claim_actions_mod.PinClaim(claimrows_mod.FolderNotes(self._db()))(
            claim_id, trace_id=trace_id)

    @_translated()
    def unpin_claim(self, claim_id: str, *, trace_id: str) -> Acted:
        return claim_actions_mod.UnpinClaim(claimrows_mod.FolderNotes(self._db()))(
            claim_id, trace_id=trace_id)

    @_translated()
    def forget_claim(self, claim_id: str, *, trace_id: str, why: str = "", origin: bool = False) -> Acted:
        return claim_actions_mod.ForgetClaim(claimrows_mod.FolderNotes(self._db(), claimrows_mod.actor_of(why)))(
            claim_id, trace_id=trace_id, why=why, origin=origin)

    @_translated()
    def restore_claim(self, claim_ids: Sequence[str], *, trace_id: str, why: str, replace: str = "", origin: bool = False) -> Acted:
        return claim_actions_mod.RestoreClaim(claimrows_mod.FolderNotes(self._db(), claimrows_mod.actor_of(why)))(
            claim_ids, trace_id=trace_id, replace=replace, why=why, origin=origin)

    @_translated()
    def remains(self, phrases: Sequence[str], elsewhere: Mapping[str, Callable[[tuple[str, ...], float], int]]) -> Remains:
        """Where `phrases` still are: memory's snapshots and undo log, and the stores `elsewhere` counts (`claim_actions.STORES`)."""
        return claim_actions_mod.remains(phrases, {**elsewhere, "snapshots": snapshot_mod.holding, "undo log": write_audit_mod.holding})

    @_translated()
    def move_claim(self, claim_id: str, *, area: str = "", person: str = "",
                   trace_id: str) -> Acted:
        return claim_actions_mod.MoveClaim(claimrows_mod.FolderNotes(self._db()))(
            claim_id, area=area, person=person, trace_id=trace_id)

    @_translated()
    def roster(self, kind: str) -> list[t.RosterEntry]:
        return claimrows_mod.SqlClaims(self._db()).roster(kind)

    @_translated()
    def held_claims(self) -> list[t.HeldClaim]:
        return [_cast(t.HeldClaim, h) for h in pending_mod.held()]

    @_translated()
    def decide_held(self, decisions: Sequence[dict], *, trace_id: str,
                    actor: str = "owner:api") -> list[t.HeldDecided]:
        return [t.HeldDecided(**d) for d in
                pending_mod.decide(self._db(), decisions, trace_id=trace_id, actor=actor)]

    @_translated()
    def revert_trace(self, trace_id: str, *, actor: str | None = None) -> list[t.Reverted]:
        reverted = revert_mod.revert_trace(self._db(), trace_id, actor=actor)
        return [_cast(t.Reverted, r) for r in reverted]

    # ----------------------------------------------------------------- curate inputs ----

    @_translated()
    def memory_day(self, now: datetime | None = None, *, days_ago: int = 1) -> str:
        return clock_mod.memory_day(now, days_ago=days_ago)

    @_translated()
    def owner_tz(self) -> ZoneInfo:
        return clock_mod.owner_tz()

    @_translated()
    def client_asker(self, client: Any, model: str, *, trace_id: str) -> Any:
        return asker_mod.ClientAsker(client, model, conn=self._db(), trace_id=trace_id)

    @_translated()
    def extract(self, *, day: str, trace_id: str, asker: Any = None, session_id: str = "",
                since_ms: int = 0, tainted: bool | Callable[[str], bool] = False) -> t.ExtractionSummary:
        extracted = extract_mod.extract(self._db(), day=day, trace_id=trace_id, asker=asker,
                                        session_id=session_id, since_ms=since_ms,
                                        tainted=tainted)
        return _cast(t.ExtractionSummary, extracted)

    @_translated()
    def curate(self, *, trace_id: str, day: str | None = None, asker: Any = None,
              attended: bool = True, snapshot: bool = True, preview: bool = False, session: str = "", promote: bool = True,
              places: int | None = None) -> t.CurationSummary:
        curated = curate_mod.curate(self._db(), trace_id=trace_id, day=day, asker=asker, attended=attended,
                                    snapshot=snapshot, preview=preview, session=session, promote=promote, places=places)
        return _cast(t.CurationSummary, curated)

    @_translated()
    def review_due(self, *, trace_id: str, day: str) -> list[dict]:
        return review_mod.propose(self._db(), trace_id=trace_id, day=day)

    @_translated()
    def propose_preferences(self, *, day: str, trace_id: str, asker: Any = None,
                            tainted: Callable[[str], bool], session_id: str = "",
                            since_ms: int = 0) -> dict[str, Any]:
        try:
            persona = folder_mod.read(folder_mod.PERSONA_FILE)
        except FileNotFoundError:
            persona = ""
        found = prefs_mod.propose(self._db(), day=day, trace_id=trace_id, asker=asker, tainted=tainted,
                                  persona=persona, session_id=session_id, since_ms=since_ms)
        return asdict(found)

    @_translated()
    def write_keys(self, *, trace_id: str, asker: Any = None) -> dict[str, Any]:
        done = keys_mod.write_keys(self._db(), trace_id=trace_id, asker=asker, store=keyfile_mod)
        return {**asdict(done), "summary": done.summary()}

    @_translated()
    def append_preference(self, rule: str, *, cap_bytes: int, trace_id: str) -> t.WriteReceipt:
        try:
            receipt = tools_mod.append_preference(self._db(), rule, cap_bytes=cap_bytes, trace_id=trace_id)
        except tools_mod.PersonaFull as exc:
            raise err.MemoryServiceError(str(exc)) from exc
        return _cast(t.WriteReceipt, receipt)

    @_translated()
    def agreement(self, *, days: int | None = None) -> dict:
        writes_mod.ingest_memory_writes(self._db())
        return agreement_mod.compute(self._db(), days=days)

    @_translated()
    def read_for_write(self, relative: str) -> tuple[str, str, str]:
        return sw.read_for_write(relative)

    # ------------------------------------------------------------------- snapshots ----

    @_translated()
    def list_snapshots(self) -> list[t.Snapshot]:
        return [_cast(t.Snapshot, s) for s in snapshot_mod.list_snapshots()]

    @_translated()
    def take_snapshot(self, reason: str) -> str:
        return snapshot_mod.take(reason)

    @_translated()
    def snapshot_before_curate(self, reason: str = "before curation") -> str | None:
        return snapshot_mod.before_curate(reason)

    @_translated()
    def plan_restore(self, snapshot_id: str) -> t.RestorePlan:
        return _cast(t.RestorePlan, snapshot_mod.plan(snapshot_id))

    @_translated()
    def restore_snapshot(self, snapshot_id: str, *, trace_id: str | None = None) -> t.Restored:
        return _cast(t.Restored, snapshot_mod.restore(snapshot_id, trace_id=trace_id))

    @_translated()
    def import_folder(self, source: Path, *, apply: bool = True,
                      trace_id: str | None = None) -> t.ImportReport:
        return _cast(t.ImportReport,
                     importer_mod.run(self._db(), Path(source), apply=apply, trace_id=trace_id))

    # ----------------------------------------------------------------------- admin ----

    @_translated()
    def caps(self) -> dict[str, int]:
        return caps_mod.caps()

    @_translated()
    def embed_missing(self, *, restart: bool = False) -> t.Embedded:
        return embedding_mod.run(self._db(), restart=restart)

    @_translated()
    def embed_coverage(self) -> tuple[int, int]:
        return embedding_mod.coverage(self._db())

    @_translated()
    def watch_index(self, callback: Callable[[], None]) -> None:
        index_mod.observe(callback)

    @_translated()
    def unwatch_index(self, callback: Callable[[], None]) -> None:
        index_mod.forget(callback)

    @_translated()
    def private_spans(self) -> list[err.PrivateSpan]:
        return list(marks_mod.spans(store_mod.walk()))

    @_translated()
    def memory_root(self) -> Path:
        return store_mod.root()

    @_translated()
    def reindex_notes(self, *, force: bool = False) -> dict:
        return index_mod.reindex(self._db(), force=force)

    @_translated()
    def upsert_note(self, path: str) -> None:
        index_mod.upsert(self._db(), path)

    @_translated()
    def reindex_episodes(self) -> int:
        return episodic_mod.reindex(self._db())

    @_translated()
    def backfill_claims(self) -> int:
        return index_mod.backfill_claims(self._db())

    @_translated()
    def ingest_memory_writes(self) -> dict:
        return writes_mod.ingest_memory_writes(self._db())

    @_translated()
    def prune_write_trail(self, *, now: datetime | None = None) -> dict[str, int]:
        conn = self._db()                  # a service with no connection refuses before it deletes anything
        done = write_audit_mod.prune(now=now)
        writes_mod.forget_cursors(conn, done.days)
        return {"days": len(done.days), "diffs": done.diffs}

    @_translated()
    def explain_unanswered(self, *, floor_ms: int = unanswered_mod.FLOOR_MS) -> list[str]:
        return unanswered_mod.explain_unanswered(self._db(), floor_ms=floor_ms)

    # The owner's read of the log the door writes: `core.memory.ownerlog.AccessLog`.

    @_translated()
    def access_log(self, *, run: str = "", tool: str = "", since: int = 0, before: int = 0,
                   limit: int = 50) -> list[Access]:
        return access_mod.rows(self._db(), run=run, tool=tool, since=since, before=before,
                               limit=limit)

    # ------------------------------------------------- tools, lineage, providers, parsing ----

    @_translated()
    def tool_names(self) -> tuple[str, ...]:
        return tools_mod.NAMES

    @_translated()
    def tool_specs(self) -> list[dict]:
        return tools_mod.SPECS

    @_translated()
    def handle_tool(self, name: str, args: dict, *, trace_id: str = "",
                    lineage: str = lineage_mod.DERIVED,
                    readable: Callable[[str], bool] | None = None, owner: bool = False) -> str:
        return tools_mod.handle(name, args, conn=self._conn, trace_id=trace_id, lineage=lineage,
                                readable=readable, owner=owner)

    @_translated()
    def lineage_of_run(self, trace_id: str, is_outside: Callable[[str, str], bool]) -> str:
        return lineage_mod.of_run(self._conn, trace_id, is_outside)

    @_translated()
    def parse_json_object(self, text: str) -> dict | None:
        return curate_mod.parse_json_object(text)

    @_translated()
    def usable_list(self, value: object) -> list | None:
        return curate_mod.usable_list(value)

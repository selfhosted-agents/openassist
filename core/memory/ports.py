"""The memory port: everything a caller of core.memory sees.

`MemoryService` is the caller-facing Protocol; its dataclasses live in `domain/shapes.py` and are
re-exported here, its errors are declared here. `Asker` is the seam to a model's answer.
`InProcessMemoryService` is the implementation. `@runtime_checkable` checks method names only, so the
contract test also calls every method.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol, runtime_checkable
from zoneinfo import ZoneInfo

from core.memory.domain.shapes import (
    NoteHit, ClaimHit, Claim, WriteReceipt, Written, Reverted, ExtractionSummary,
    CurationSummary, HeldClaim, HeldDecided, Snapshot, RestorePlan, Restored, ImportReport,
    PrivateSpan, Embedded, NEW_FILE, NO_MODEL_EXTRACT, NO_MODEL_CURATE, MEMORY_FULL, LEFT_OVER,
    RECIPE_REFUSED, CONNECTOR_ORIGIN, SOURCES_DIR, OUTSIDE_ROLE, MEMORY_FILE, PENDING_FILE,
    PERSONA_FILE, DAILY_DIR, IMMUTABLE_KEYS, LINEAGE_OWN, LINEAGE_DERIVED, KEEPABLE_KINDS,
)
from core.memory.domain.cut import cut_on_line
from core.memory.domain.asks import FORGET_WORDS_MAX, told as asks_told
from core.memory.domain.changes import Edit as ChangeEdit, BY_HAND_SOURCE, IDLE_SOURCE, IDLE_TASK, by_of as change_by, run_by as change_run_by, parse as parse_change, run_sentence, sentence as change_sentence
from core.memory.domain.claimview import ClaimPage, ClaimView, RosterEntry, Scope, Totals
from core.memory.domain.claimid import claim_ids, normalise, pins_of
from core.memory.domain.claimedit import parent_of
from core.memory.domain import fate

__all__ = [
    "fate", "claim_ids", "normalise", "pins_of", "parent_of", "MemoryServiceError", "OutsideFolder", "WriteConflict", "NotUTF8", "RevertRefused",
    "SensitiveClaimRefused", "MemoryFileRefused", "SnapshotFailed", "InvalidInput", "HeldNotLive",
    "HeldNoRoom", "ImportRefused", "BadClaimQuery", "ClaimPage", "ClaimView", "RosterEntry", "Scope", "Totals", "ChangeEdit", "BY_HAND_SOURCE", "IDLE_SOURCE", "IDLE_TASK", "change_by", "change_run_by", "parse_change",
    "run_sentence", "change_sentence", "cut_on_line", "asks_told", "FORGET_WORDS_MAX",
    "NoteHit", "ClaimHit", "Claim", "WriteReceipt", "Written",
    "Reverted", "ExtractionSummary", "CurationSummary", "HeldClaim", "HeldDecided",
    "Snapshot", "RestorePlan", "Restored", "ImportReport", "PrivateSpan", "Embedded", "NEW_FILE",
    "NO_MODEL_EXTRACT", "NO_MODEL_CURATE", "MEMORY_FULL", "LEFT_OVER", "RECIPE_REFUSED",
    "CONNECTOR_ORIGIN", "SOURCES_DIR", "OUTSIDE_ROLE", "MEMORY_FILE", "PENDING_FILE",
    "PERSONA_FILE", "DAILY_DIR", "IMMUTABLE_KEYS", "LINEAGE_OWN", "LINEAGE_DERIVED", "KEEPABLE_KINDS", "Asker",
    "MemoryService",
]

# Errors: the names are the port's vocabulary, so the missing `Error` suffix stays.


class MemoryServiceError(Exception):
    """Base for every refusal `MemoryService` makes. Nothing was written."""


class OutsideFolder(MemoryServiceError):  # noqa: N818
    """A path that resolves outside the memory folder (`core.memory.adapters.store.OutsideFolder`)."""


class WriteConflict(MemoryServiceError):  # noqa: N818
    """Disk is not what the caller said (`safe_write.Diverged`); `expected`/`found` are full digests."""

    def __init__(self, message: str, *, expected: str | None = None,
                found: str | None = None) -> None:
        super().__init__(message)
        self.expected = expected
        self.found = found


class NotUTF8(MemoryServiceError):  # noqa: N818
    """The target cannot be decoded losslessly (`core.memory.adapters.safe_write.NotUTF8`)."""


class RevertRefused(MemoryServiceError):  # noqa: N818
    """The undo did not happen, and nothing was written (`core.memory.adapters.revert.RevertError`)."""


class SensitiveClaimRefused(MemoryServiceError):  # noqa: N818
    """A claim shaped like a secret, refused (`core.memory.adapters.folder.SensitiveClaim`)."""


class MemoryFileRefused(MemoryServiceError):  # noqa: N818
    """`MEMORY.md` written by anyone but the owner or curation, or deleted by anyone."""


class SnapshotFailed(MemoryServiceError):  # noqa: N818
    """A snapshot could not be taken, found or restored; the folder is unchanged."""


class InvalidInput(MemoryServiceError, ValueError):  # noqa: N818
    """An argument that is not a day, a claim or a path (also a `ValueError`)."""


# The held-line refusals are siblings of `InvalidInput`: one in-package base class at most.
class HeldNotLive(MemoryServiceError, ValueError):  # noqa: N818
    """A decided line is not live-held, or its text is no longer the line's."""


class HeldNoRoom(MemoryServiceError, ValueError):  # noqa: N818
    """The batch's keeps together would pass `MEMORY.md`'s cap."""


class BadClaimQuery(MemoryServiceError, ValueError):  # noqa: N818
    """A `view` or a `cursor` `list_claims` cannot read; `field` says which."""

    def __init__(self, message: str, *, field: str) -> None:
        super().__init__(message)
        self.field = field


class ImportRefused(MemoryServiceError):  # noqa: N818
    """A folder refused whole, nothing written; `reasons` lists every one."""

    def __init__(self, reasons: list[str]) -> None:
        super().__init__("; ".join(reasons))
        self.reasons = reasons


class Asker(Protocol):
    """Asks the model for curation: `ask(kind, system, user)` returns `(plan, "")` or `(None, why)`."""

    def ask(self, kind: str, system: str, user: str) -> tuple[dict[str, Any] | None, str]: ...


@runtime_checkable
class MemoryService(Protocol):
    """The caller-facing memory seam. See the module docstring."""

    # ----------------------------------------------------------------- search / read ----

    def search_notes(self, query: str, *, limit: int = 20) -> list[NoteHit]:
        """Whole notes matching `query` (`core.memory.adapters.index.search`)."""

    def search_claims(self, query: str, *, limit: int = 5,
                      include_memory_file: bool = True) -> list[ClaimHit]:
        """Claim lines matching `query` (`index.search_claims` / `retrieval.search`)."""

    def memory_block(self, query: str, *, hits: bool = True, limit: int = 5, head: bool = True,
                     exclude: frozenset[Any] = frozenset(),
                     shown: str | None = None) -> tuple[str, list[dict[str, Any]]]:
        """`(block, used)` for one turn (`core.memory.app.retrieval.memory_block`)."""

    def defuse(self, text: str) -> str:
        """Close no note's own fence early (`core.memory.app.retrieval.defuse`)."""

    def read_note(self, path: str) -> str:
        """One file's text; `FileNotFoundError` if absent (`core.memory.adapters.folder.read`)."""

    def list_tree(self) -> list[dict[str, Any]]:
        """Every note a person reads here (`core.memory.adapters.folder.tree`)."""

    def area_view(self, path: str, text: str) -> dict[str, Any] | None:
        """An area note's frontmatter and banner; `None` for any other note."""

    def area_path(self, name: str) -> str:
        """`memory/areas/<name>.md` (`core.memory.app.areas.path_of`)."""

    def note_claims(self, path: str, text: str | None = None) -> list[Claim]:
        """Every claim line in one file (`core.memory.adapters.folder.claims`)."""

    def is_real_day(self, day: str | None) -> bool:
        """Shaped `YYYY-MM-DD` and a real calendar date (`folder.is_real_day`)."""

    def daily_path(self, day: str) -> str:
        """The day note's path (`core.memory.adapters.folder.daily_path`)."""

    def today(self, now: datetime | None = None) -> str:
        """The owner's calendar day (`core.memory.adapters.folder.today`)."""

    def find_claims(self, words: str, *, paths: list[str] | None = None, every: bool = False) -> list[Claim]:
        """Standing claims a "forget …" is about (`core.memory.adapters.folder.find_claims`); `InvalidInput` past `FORGET_WORDS_MAX` words."""

    def record_forget(self, trace_id: str, outcome: str, *, what: str, session_id: str) -> None:
        """Log what run `trace_id`'s own "forget …" came to (`core.memory.door.FORGET_TOOL`), so its receipt can say so (`core.agent.loop.presenter`)."""

    def forgotten_before(self, what: str, *, session_id: str) -> bool:
        """Whether this conversation already struck a line for the same words, and it was not undone: a retry is a new run."""

    def facts_in(self, text: str) -> list[str]:
        """The facts in an explicit "remember …" (`core.memory.app.asked.facts_in`)."""

    def forget_in(self, text: str) -> str | None:
        """The words an explicit "forget …" names (`core.memory.app.asked.forget_in`)."""

    def unkept_note(self, trace_id: str, answer: str) -> str:
        """The note an `answer` that says it saved something gets when run `trace_id` kept or held nothing, else "" (`core.memory.app.saidsaved`)."""

    def memory_writes(self, *, path: str | None = None, trace_id: str | None = None,
                      actor: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        """Recorded writes, newest first (`core.memory.adapters.writes.memory_writes`)."""

    def memory_write_detail(self, audit_id: str) -> dict[str, Any] | None:
        """One write with its retained diff (`core.memory.adapters.writes.memory_write_detail`)."""

    def note_identity(self, ns: str, path: str) -> tuple[str | None, int | None]:
        """A note's indexed identity (`core.memory.adapters.index.note_identity`)."""

    def loadable(self, audit_id: str) -> dict[str, Any] | None:
        """The commit record for a write, or `None` (`core.memory.adapters.revert.loadable`)."""

    # ----------------------------------------------------------------- propose / write ----

    def write_note(self, path: str, body: str, *, actor: str, trace_id: str,
                   expected_sha256: str | None = None) -> WriteReceipt:
        """Replace one file's text (`folder.write`); the page's bare list items become the owner's claims (`claimedit.owned`)."""

    def append_claim(self, day: str, text: str, source: str, *, actor: str, trace_id: str,
                     person: str | None = None,
                     lineage: str = LINEAGE_DERIVED) -> Written:
        """Add a claim to a day's note, or a person's file (`folder.append_claim`)."""

    def supersede(self, path: str, line_no: int, why: str = "", *, actor: str, trace_id: str,
                 day: str | None = None, expect: str | None = None) -> Written:
        """Strike one claim; never deletes it (`core.memory.adapters.folder.supersede`)."""

    def delete_note(self, path: str, *, expected_sha256: str, actor: str,
                    trace_id: str) -> Written:
        """Remove one note outright (`core.memory.adapters.folder.delete`)."""

    def move_note(self, path: str, to_path: str, *, actor: str, trace_id: str) -> Written:
        """Rename one note inside the folder, copy then remove, one trace (`core.memory.adapters.folder.move`)."""

    def revert(self, audit_id: str, *, trace_id: str, actor: str | None = None) -> Reverted:
        """Put one note back the way it was before `audit_id` (`core.memory.adapters.revert.revert`)."""

    def revert_trace(self, trace_id: str, *, actor: str | None = None) -> list[Reverted]:
        """Undo every write one trace committed, newest first (`revert.revert_trace`)."""

    def list_claims(self, view: str = "recent", q: str = "", cursor: str | None = None,
                    limit: int = 50, scope: Scope | None = None) -> ClaimPage:
        """One page of live claims for a `view` (`pinned`, `head`, `area:<slug>`, `person:<name>`, …), cut to `scope`.

        `BadClaimQuery` for a view or cursor it cannot read."""

    def embed_missing(self, *, restart: bool = False) -> Embedded:
        """One embedding pass over claims with no vector (`restart` redoes all); never raises, `why` says why."""

    def embed_coverage(self) -> tuple[int, int]:
        """`(live claim texts with a vector, live claim texts)` for the owner's embedder (`core.memory.adapters.embedding.coverage`)."""

    def watch_index(self, callback: Callable[[], None]) -> None:
        """Have `callback` called after every note written to the index, in this process (`core.jobs.embed` asks for a pass), until `unwatch_index`."""

    def unwatch_index(self, callback: Callable[[], None]) -> None:
        """Stop calling `callback`."""

    def private_spans(self) -> list[PrivateSpan]:
        """The owner's private text for the console's marks file (`core.memory.app.marks.spans`); nothing from outside."""

    def roster(self, kind: str) -> list[RosterEntry]:
        """The areas or people holding a live claim, with counts; an area row carries its banner."""

    def held_claims(self) -> list[HeldClaim]:
        """The live lines of `PENDING-HEAD.md` (`core.memory.app.pending.held`)."""

    def decide_held(self, decisions: Sequence[dict[str, Any]], *, trace_id: str,
                    actor: str = "owner:api") -> list[HeldDecided]:
        """Keep, hold or drop held lines, all or none; `InvalidInput` when a line is not held."""

    # ----------------------------------------------------------------- curate inputs ----

    def memory_day(self, now: datetime | None = None, *, days_ago: int = 1) -> str:
        """The owner's day, `days_ago` back (`core.memory.adapters.clock.memory_day`)."""

    def owner_tz(self) -> ZoneInfo:
        """The owner's zone (`core.memory.adapters.clock.owner_tz`)."""

    def client_asker(self, client: Any, model: str, *, trace_id: str) -> Any:
        """An asker for curation's model asks on `client`, metered under `trace_id`."""

    def extract(self, *, day: str, trace_id: str, asker: Any = None, session_id: str = "",
                since_ms: int = 0, tainted: bool | Callable[[str], bool] = False) -> ExtractionSummary:
        """Extract a day's facts into its note. `asker` None is no local model; `session_id` reads one
        conversation after `since_ms`; `tainted` says its runs read outside content: a bool for that
        conversation, or a function of a conversation's id for a day's."""

    def curate(self, *, trace_id: str, day: str | None = None, asker: Any = None, attended: bool = True, snapshot: bool = True, preview: bool = False, session: str = "",
               promote: bool = True, places: int | None = None) -> CurationSummary:
        """Promote a day's claims into `MEMORY.md`. `attended` gates every head write; `snapshot=False` when
        the caller took the pass's snapshot; `preview=True` writes nothing. `session` keeps the claims one conversation said;
        `promote=False` runs the supersede step alone. `places` is how many new facts it may file or hold (None is
        `facts_per_day`); the summary's `places` is how many it did not use."""

    def review_due(self, *, trace_id: str, day: str) -> list[dict[str, Any]]:
        """Hold one "is X still true?" proposal per note due for review; the `review-due` decisions made (`core.memory.app.review.propose`)."""

    def propose_preferences(self, *, day: str, trace_id: str, asker: Any = None, tainted: Callable[[str], bool], session_id: str = "", since_ms: int = 0) -> dict[str, Any]:
        """The owner's stated working preferences as `preference` proposals (`core.memory.app.prefs.propose`)."""

    def write_keys(self, *, trace_id: str, asker: Any = None) -> dict[str, Any]:
        """Search keys for the `[own]` claims that have none, in `.keys/` sidecars (`core.memory.app.keys`)."""

    def append_preference(self, rule: str, *, cap_bytes: int, trace_id: str) -> WriteReceipt:
        """An accepted preference into `PERSONA.md`, one approved write; over `cap_bytes`, `MemoryServiceError`."""

    def agreement(self, *, days: int | None = None) -> dict[str, Any]:
        """How far the owner agrees with curation over `days`, with its one-line `line`."""

    def read_for_write(self, relative: str) -> tuple[str, str, str]:
        """`(expected_sha256, frontmatter, body)` (`safe_write.read_for_write`)."""

    # ------------------------------------------------------------------- snapshots ----

    def list_snapshots(self) -> list[Snapshot]:
        """The snapshots that exist, oldest first (`core.memory.adapters.snapshot.list_snapshots`)."""

    def take_snapshot(self, reason: str) -> str:
        """Snapshot the memory folder now; the new id, or `SnapshotFailed`."""

    def snapshot_before_curate(self, reason: str = "before curation") -> str | None:
        """Snapshot before a pass that may write: `None`, or the sentence the pass reports for not writing."""

    def plan_restore(self, snapshot_id: str) -> RestorePlan:
        """What restoring `snapshot_id` would write and delete; `SnapshotFailed` for an unknown id."""

    def restore_snapshot(self, snapshot_id: str, *, trace_id: str | None = None) -> Restored:
        """Restore the notes as `snapshot_id` had them; `SnapshotFailed` when it cannot start."""

    def import_folder(self, source: Path, *, apply: bool = True,
                      trace_id: str | None = None) -> ImportReport:
        """Import a memory folder additively; `apply=False` only plans. `ImportRefused` refuses it whole."""

    # ----------------------------------------------------------------------- admin ----

    def caps(self) -> dict[str, int]:
        """Every memory cap, overlay included (`core.memory.domain.caps.caps`)."""

    def memory_root(self) -> Path:
        """The memory folder's root (`core.memory.adapters.store.root`)."""

    def reindex_notes(self, *, force: bool = False) -> dict[str, Any]:
        """Rebuild the notes/claims index from the files (`core.memory.adapters.index.reindex`)."""

    def upsert_note(self, path: str) -> None:
        """Re-index one note (`core.memory.adapters.index.upsert`)."""

    def reindex_episodes(self) -> int:
        """Rebuild the episodic (conversation) index (`core.memory.app.episodic.reindex`)."""

    def backfill_claims(self) -> int:
        """Index claim rows for notes that predate the claims table (`index.backfill_claims`)."""

    def ingest_memory_writes(self) -> dict[str, Any]:
        """Fold the write log onto the readable table (`writes.ingest_memory_writes`)."""

    def prune_write_trail(self, *, now: datetime | None = None) -> dict[str, int]:
        """Delete undo history older than its days, and the fold cursors it took; the `days` and `diffs` removed."""

    def explain_unanswered(self, *, floor_ms: int = 3_600_000) -> list[str]:
        """Close out questions no run was ever recorded for (`unanswered.explain_unanswered`)."""

    # ------------------------------------------------------------ tools, lineage, parsing ----

    def tool_names(self) -> tuple[str, ...]:
        """The memory tools' names (`core.memory.adapters.looptools.NAMES`)."""

    def tool_specs(self) -> list[dict[str, Any]]:
        """The memory tools' model-facing specs (`core.memory.adapters.looptools.SPECS`)."""

    def handle_tool(self, name: str, args: dict[str, Any], *, trace_id: str = "",
                    lineage: str = LINEAGE_DERIVED,
                    readable: Callable[[str], bool] | None = None, owner: bool = False) -> str:
        """One memory tool call, answered in a sentence, never raised. `readable(path)` hides search hits and
        `INDEX.md` lines it says no to; the run's own seals still apply. `owner`: a write is the owner's own words."""

    def lineage_of_run(self, trace_id: str, is_outside: Callable[[str, str], bool]) -> str:
        """`own` for a run that read nothing from outside, else `tainted-derived`."""

    def parse_json_object(self, text: str) -> dict[str, Any] | None:
        """A model's answer as one JSON object, or `None` (`core.memory.app.curate.parse_json_object`)."""

    def usable_list(self, value: object) -> list[Any] | None:
        """`value` as a list, `[]` when absent, `None` when not a list."""

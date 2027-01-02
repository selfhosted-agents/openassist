"""The shapes `MemoryService` passes across the port: field-for-field copies of the engine's dataclasses.

Declared here so the port names nothing in `app/` or `adapters/`; `adapters/inprocess.py` translates, and
the contract test checks the constants against their originals.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "NoteHit", "ClaimHit", "Claim", "WriteReceipt", "Written", "Reverted",
    "ExtractionSummary", "CurationSummary", "HeldClaim", "HeldDecided", "Snapshot",
    "RestorePlan", "Restored", "ImportReport", "PrivateSpan", "Embedded", "NEW_FILE", "NO_MODEL_EXTRACT",
    "NO_MODEL_CURATE", "MEMORY_FULL", "LEFT_OVER", "RECIPE_REFUSED",
    "CONNECTOR_ORIGIN", "SOURCES_DIR", "OUTSIDE_ROLE", "MEMORY_FILE", "PENDING_FILE",
    "PERSONA_FILE", "DAILY_DIR", "IMMUTABLE_KEYS", "LINEAGE_OWN", "LINEAGE_DERIVED", "KEEPABLE_KINDS",
]


@dataclass(frozen=True)
class NoteHit:
    """One whole-note match (`index.Hit`), the fields `GET /memory/search` reads."""

    path: str
    title: str
    excerpt: str
    score: float


@dataclass(frozen=True)
class ClaimHit:
    """One claim LINE match (`core.memory.adapters.index.ClaimHit`)."""

    path: str
    line_no: int
    day: str | None
    text: str
    source: str
    score: float
    title: str


@dataclass(frozen=True)
class Claim:
    """One claim line as the folder parses it (`core.memory.adapters.folder.Claim`)."""

    path: str
    line_no: int
    text: str
    source: str
    struck: bool = False
    struck_on: str | None = None
    #: The reason in brackets after the strike's day, "" for none (`core.memory.domain.fate` reads it).
    struck_why: str = ""


@dataclass(frozen=True)
class WriteReceipt:
    """What a whole-file write did (`core.memory.adapters.safe_write.WriteReceipt`)."""

    path: str
    created_note: bool
    sha256_before: str
    sha256_after: str
    bytes_before: int
    bytes_after: int
    audit_id: str
    audit_path: str
    diff_path: str
    trace_id: str
    approval_id: str | None
    grant_id: str | None
    grant_sha256: str | None
    artifact_sha256: str | None
    index_dirty: bool


@dataclass(frozen=True)
class Written:
    """What a claim-line write did (`core.memory.adapters.folder.Written`)."""

    path: str
    line_no: int
    line: str
    audit_id: str
    retries: int = 0


@dataclass(frozen=True)
class Reverted:
    """What an undo did (`core.memory.adapters.revert.Reverted`)."""

    audit_id: str
    path: str
    restored_sha256: str
    new_audit_id: str
    removed: bool = False  # a create's inverse unlinks the note; nothing was restored

    def render(self) -> str:
        what = (f"removed {self.path}" if self.removed
                else f"reverted {self.path} to {self.restored_sha256[:12]}…")
        return (f"{what} (undo of {self.audit_id}, recorded as {self.new_audit_id})")


@dataclass
class ExtractionSummary:
    """What one extraction pass did; `summary()` word for word, as `core.jobs.builtin` prints it."""

    day: str
    extracted: list[str] = field(default_factory=list)
    ungrounded: int = 0
    echoes: int = 0
    #: Claims whose quote was only ever asked, never said (`claimtext.asked`, `dropped-question`).
    asked: int = 0
    forgotten: int = 0
    diverged: int = 0
    retried: int = 0
    capped: int = 0
    why: str = ""
    failed: str = ""
    decisions: list[dict[str, Any]] = field(default_factory=list)

    def summary(self) -> str:
        if self.why:
            return self.why
        parts = [f"extracted {len(self.extracted)} claim(s) from conversation into "
                 f"{DAILY_DIR}/{self.day}.md"]
        if self.ungrounded or self.echoes:
            parts.append(f"dropped {self.ungrounded} ungrounded and {self.echoes} already "
                         f"known")
        if self.asked:
            parts.append(f"kept out {self.asked} only asked, never said")
        if self.forgotten:
            parts.append(f"kept out {self.forgotten} you had struck")
        if self.capped:
            parts.append(f"{self.capped} more claim(s) not extracted, over the cap")
        if self.diverged:
            parts.append(f"{self.diverged} write(s) refused: the note kept changing under "
                         f"them")
        if self.retried:
            parts.append(f"retried {self.retried} write(s) a concurrent edit had refused")
        if self.failed:
            parts.append(f"stopped early: {self.failed}")
        return " · ".join(parts)


@dataclass
class CurationSummary:
    """What one curation pass did; `summary()` word for word."""

    day: str
    promoted: list[str] = field(default_factory=list)
    superseded: list[str] = field(default_factory=list)
    people: list[str] = field(default_factory=list)
    ungrounded: int = 0
    echoes: int = 0
    forgotten: int = 0
    diverged: int = 0
    retried: int = 0
    held: int = 0
    consolidated: int = 0
    capped: int = 0
    pending: int = 0
    places: int = 0
    why: str = ""
    failed: str = ""
    decisions: list[dict[str, Any]] = field(default_factory=list)

    def summary(self) -> str:  # noqa: C901
        if self.why and self.why != MEMORY_FULL:
            return self.why
        parts = [f"from {DAILY_DIR}/{self.day}.md: promoted {len(self.promoted)} claim(s) "
                 f"into {MEMORY_FILE}", f"superseded {len(self.superseded)}"]
        if self.people:
            parts.append(f"opened {', '.join(self.people)}")
        if self.ungrounded or self.echoes:
            parts.append(f"dropped {self.ungrounded} ungrounded and {self.echoes} already known")
        if self.forgotten:
            parts.append(f"kept out {self.forgotten} you had struck")
        if self.capped:
            parts.append(f"{self.capped} {LEFT_OVER.format(day=self.day)}")
        if self.diverged:
            parts.append(f"{self.diverged} write(s) refused: the file kept changing under them")
        if self.retried:
            parts.append(f"retried {self.retried} write(s) a concurrent edit had refused")
        if self.held:
            parts.append(f"{self.held} durable claim(s) held for space in {MEMORY_FILE}")
        if self.consolidated:
            parts.append(f"consolidated {self.consolidated} line(s) of {MEMORY_FILE} "
                         f"to make room")
        if self.pending:
            parts.append(f"{self.pending} head change(s) held pending in {PENDING_FILE}")
        if self.why:
            parts.append(self.why)
        return " · ".join(parts)


@dataclass(frozen=True)
class Embedded:
    """What one embedding pass did: `embedded` texts, `why` it stopped short, `off` the owner's switch (not a fault)."""

    embedded: int = 0
    why: str = ""
    off: bool = False


@dataclass(frozen=True)
class Snapshot:
    """One copy of the memory folder (`core.memory.adapters.snapshot.Snapshot`)."""

    id: str
    reason: str
    files: int


@dataclass(frozen=True)
class RestorePlan:
    """What restoring a snapshot would do (`core.memory.adapters.snapshot.RestorePlan`)."""

    write: list[str]
    delete: list[str]
    keep: list[str]
    refused: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Restored:
    """What a restore did (`core.memory.adapters.snapshot.Restored`)."""

    undo: str
    written: list[str]
    deleted: list[str]
    refused: dict[str, str]
    kept: list[str]


@dataclass(frozen=True)
class HeldClaim:
    """One live line of `PENDING-HEAD.md` (`core.memory.app.pending.Held`)."""

    line: int
    kind: str
    claim: str
    source_path: str
    day: str
    lineage: str
    posture: str = ""
    by: str = ""


@dataclass(frozen=True)
class HeldDecided:
    """What one owner decision did (`core.memory.app.pending.decide`'s answer)."""

    line: int
    decision: str
    audit_id: str
    path: str


@dataclass(frozen=True)
class PrivateSpan:
    """A piece of the owner's private text for the console's marks: `kind` `name` or `text`, and the
    `source` note or connector folder, so a card can say where without saying what."""

    kind: str
    text: str
    source: str


@dataclass
class ImportReport:
    """What a memory-folder import did, or would (`core.memory.app.importer.ImportReport`)."""

    applied: bool
    snapshot: str = ""
    trace_id: str = ""
    layers: dict[str, dict[str, int]] = field(default_factory=dict)
    conflicts: list[str] = field(default_factory=list)
    conflicts_more: int = 0
    skipped: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    held: list[str] = field(default_factory=list)
    head_bytes: int = 0
    head_cap: int = 0
    registry_lines: int = 0
    registry_cap: int = 0
    bench: dict[str, Any] | None = None
    bench_note: str = ""
    head_note: str = ""


#: `safe_write.NEW_FILE`, "nothing here yet"; mirrored, pinned by the contract test.
NEW_FILE = "NEW_FILE"

#: `extract.NO_MODEL` and `curate.NO_MODEL`: the texts differ, so each keeps its own name.
NO_MODEL_EXTRACT = "nothing extracted: no local model"
NO_MODEL_CURATE = "nothing curated: no local model"

#: `core.memory.app.curate.MEMORY_FULL`.
MEMORY_FULL = "MEMORY.md is full — consolidate by hand"
#: What a pass says of a day it did not finish, after the count. `core.jobs.builtin` finds the day by it, so it has one spelling.
LEFT_OVER = "more durable claim(s) of {day} left for the next run"

#: `core.memory.app.curate.RECIPE_REFUSED` — a substring of `why` when the curation recipe was refused.
RECIPE_REFUSED = "the curation recipe was refused"

#: `core.memory.domain.origins.CONNECTOR_ORIGIN` / `.SOURCES_DIR`.
CONNECTOR_ORIGIN = "connector:"
SOURCES_DIR = "sources"

#: The role a recalled background-task report is shown with: searchable, labelled as outside text,
#: never the owner's or the assistant's words.
OUTSIDE_ROLE = "background task report (outside content)"

#: `core.memory.adapters.folder.MEMORY_FILE` / `PENDING_FILE` / `PERSONA_FILE` / `DAILY_DIR`.
MEMORY_FILE = "MEMORY.md"
PENDING_FILE = "PENDING-HEAD.md"
PERSONA_FILE = "PERSONA.md"
DAILY_DIR = "memory"

#: `core.memory.adapters.safe_write.IMMUTABLE_KEYS` — frontmatter keys a synced note may not author.
IMMUTABLE_KEYS: frozenset[str] = frozenset({"created"})

#: `core.memory.domain.lineage.OWN` / `.DERIVED` — the label a claim carries for what its run read.
LINEAGE_OWN = "own"
#: The kinds of held line a Keep does something for (`core.memory.app.pending.decide`): a promotion, a replacement, a write to a person and an
#: imported line. A `strike`, a `review-due` and an `area <slug>` are only ever discarded, left, or judged by the next upkeep run.
KEEPABLE_KINDS = ("promote", "supersede", "person ", "import ")
LINEAGE_DERIVED = "tainted-derived"

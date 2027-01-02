"""What changed in memory, in a person's words: a write's diff read as claims, and its sentence.

For the owner's Changes tab: a struck line is a claim taken away (its parenthesis says why), a new live
line a claim put in. Pure; `core.api.v1.notes` hands the diffs in.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from core.memory.domain import claimedit, lineage
from core.util.plural import plural

__all__ = ["Edit", "BY_HAND_SOURCE", "IDLE_SOURCE", "IDLE_TASK", "run_by", "by_of", "left_out", "parse", "sentence", "run_sentence"]

#: The `runs.source` of a memory upkeep run the owner started by hand (Run now, `openassist memory curate`, Tidy memory now): Changes names
#: it theirs, not the overnight run's. Not one of `core.runs.states.HUMAN_SOURCES`: it is no turn, so nothing that counts a person's tasks
#: or lets one be critiqued should count it.
BY_HAND_SOURCE = "manual"
#: The `runs.source` of the upkeep run the scheduler's gap step makes when a chat has gone quiet (`core.jobs.builtin.flush_idle`): it is the daytime, after-a-chat extraction, not the overnight tidy-up. Changes names it so.
IDLE_SOURCE = "idle"
#: The task that run is filed under: what the runs of before the source was written carry, so they read the same.
IDLE_TASK = "extract an idle conversation's facts into today's note"


def run_by(source: str | None, task: str | None) -> str:
    """Who a memory upkeep run's row is credited to: `you` for a run started by hand, `idle` for one made after a chat went quiet, `curator` for the overnight one."""
    if source == BY_HAND_SOURCE:
        return "you"
    return "idle" if source == IDLE_SOURCE or task == IDLE_TASK else "curator"

#: `- text — source`, a live claim line.
_CLAIM = re.compile(r"^- (?P<text>.+?) — (?P<source>.*?)\s*$")
#: `- ~~text — source~~ superseded 2030-01-15 (why)`, what `claimedit.strike` writes.
_STRUCK = re.compile(r"^- ~~(?P<text>.+?) — (?P<source>.*?)~~ superseded \d{4}-\d{2}-\d{2}"
                     r"(?: \((?P<why>.*)\))?\s*$")


@dataclass
class Edit:
    """The claims a set of diffs put in and took out. `removed` carries the reason each was struck."""

    added: list[tuple[str, str]] = field(default_factory=list)      # (text, source)
    removed: list[tuple[str, str]] = field(default_factory=list)    # (text, why)
    #: Lines held in or released from `PENDING-HEAD.md`: not claims yet, only the row's sentence.
    held: int = 0
    #: Those of `held` that wait on nobody (`left_out`).
    outside: int = 0
    reasons: list[str] = field(default_factory=list)

    def __iadd__(self, other: Edit) -> Edit:
        self.added += other.added
        self.removed += other.removed
        self.held += other.held
        self.outside += other.outside
        self.reasons += other.reasons
        return self


def left_out(kind: str, label: str) -> bool:
    """Whether a held line is one Suggestions never asks about, in its closed fold "Read from outside" (`fromOutside`, `surfaces/memory/context.ts`)."""
    return not kind.startswith("person ") and (lineage.DERIVED in kind or label == lineage.DERIVED)


def parse(diff: str | None, *, pending: bool = False) -> Edit:
    """The claims one diff put in and took out; a moved or struck-in-place line is not also added.

    `pending` marks `PENDING-HEAD.md`'s diff, whose lines are held changes, not claims."""
    if not diff:
        return Edit()
    if pending:
        found = parse(diff)
        outside = sum(left_out(text.partition(": ")[0], lineage.of(source)) for text, source in found.added)
        return Edit(held=len(found.added), outside=outside, reasons=[why for _, why in found.removed])
    plus = [line[1:].rstrip("\n") for line in diff.splitlines(keepends=True)
            if line.startswith("+") and not line.startswith("+++")]
    minus = [line[1:].rstrip("\n") for line in diff.splitlines(keepends=True)
             if line.startswith("-") and not line.startswith("---")]
    struck_after = [m for m in map(_STRUCK.match, plus) if m]
    live_after = [m for line in plus if not _STRUCK.match(line) and (m := _CLAIM.match(line))]
    live_before = [m for m in map(_CLAIM.match, minus) if m and not _STRUCK.match(m.string)]
    before = {m.group("text") for m in live_before}
    after = {m.group("text") for m in live_after}
    out = Edit()
    out.removed = [(m.group("text"), m.group("why") or "") for m in struck_after]
    gone = {t for t, _ in out.removed}
    out.removed += [(m.group("text"), "deleted") for m in live_before
                    if m.group("text") not in after and m.group("text") not in gone]
    out.added = [(m.group("text"), m.group("source")) for m in live_after
                 if m.group("text") not in before]
    return out


def by_of(actor: str) -> str:
    """Who made a write: `you`, `curator`, `assistant` or `system`. (A run's row can also be `idle`: `run_by`.)"""
    if actor.startswith("owner"):
        return "you"
    if actor.startswith("curation"):
        return "curator"
    if actor == "assistant":
        return "assistant"
    return "system"


#: What an owner's strike says about itself, in the order a row is told: the first reason found names the row.
_OWNER_REASONS = (
    ("edited by the owner", "You reworded a claim"),
    ("unpinned by the owner", "You unpinned a claim"),
    ("moved to", "You moved a claim"),
    ("kept by the owner", "You kept a held claim"),
    ("dropped by the owner", "You discarded a held claim"),
)


def _owner_sentence(edit: Edit, whys: str) -> str:
    added, removed = len(edit.added), len(edit.removed)
    if "forgotten by the owner" in whys:
        return "You removed a fact" if removed == 1 else f"You removed a fact and {removed - 1} built on it"
    for reason, said in _OWNER_REASONS:
        if reason in whys:
            return said
    if any(claimedit.pin_origin(src) for _, src in edit.added):
        return "You pinned a claim"
    if added == 1 and not removed:
        return "You added a fact"
    if added:
        return f"You added {plural(added, 'claim')}" + (f" and removed {removed}" if removed else "")
    return f"You removed {plural(removed, 'claim')}" if removed else "You changed memory"


def _assistant_sentence(edit: Edit) -> str:
    added, removed = len(edit.added), len(edit.removed)
    if added and not removed:
        return f"It noted {plural(added, 'new thing')} in a chat"
    if removed and not added:
        return f"It struck {plural(removed, 'claim')} in a chat"
    return "It changed a claim in a chat"


def _system_sentence(notes: tuple[str, ...]) -> str:
    """A write by none of the four that changed no claim: the note it wrote, so the row is never a bare "Memory changed"."""
    if len(notes) == 1:
        return f"Changed the note {notes[0]}"
    return f"Changed {len(notes)} notes" if notes else "Memory changed"


def _curator_sentence(edit: Edit, by: str, notes: tuple[str, ...] = ()) -> str:
    added, removed = len(edit.added), len(edit.removed)
    if removed >= 2 and added == 1:
        parts = [f"Merged {removed} claims into one"]
    elif removed == 1 and added == 1:
        parts = ["Updated a claim"]
    elif not added and removed == 1:
        parts = ["Dropped a stale claim"]
    else:
        parts = []
        if added:
            parts.append(f"Kept {plural(added, 'new thing')} about you")
        if removed:
            parts.append(f"dropped {removed}")
    if mine := edit.held - edit.outside:
        parts.append(f"held {mine} for you")
    if edit.outside:
        parts.append(f"left out {plural(edit.outside, 'fact')} read from outside (in Suggestions, under Read from outside)")
    said = ", ".join(parts)
    return said[:1].upper() + said[1:] or (_system_sentence(notes) if by == "system" else "Memory upkeep changed a note")


def sentence(by: str, edit: Edit, *, persona: bool = False, notes: tuple[str, ...] = ()) -> str:
    """The row's one line: the owner's strike reasons, the curator's kept and dropped counts, or a system write's notes."""
    if persona and not (edit.added or edit.removed):
        return "You changed how it talks" if by == "you" else "The persona changed"
    if by == "you":
        return _owner_sentence(edit, " ".join([why for _, why in edit.removed] + edit.reasons))
    return _assistant_sentence(edit) if by == "assistant" else _curator_sentence(edit, by, notes)


def run_sentence(status: str, *, wrote: bool, output: str) -> str:
    """Why an upkeep run wrote nothing, without driver or sandbox words."""
    if status == "blocked":
        return "Memory upkeep is waiting for a model to run on"
    if status and status not in ("ok", "running", "queued"):
        return "Memory upkeep did not finish: see Tasks"
    if status in ("running", "queued"):
        return "Memory upkeep is running"
    if re.match(r"(?i)nothing said on", output or ""):
        return "Nothing was said that day to keep"
    return "Looked over memory and kept nothing new" if not wrote else "Memory upkeep changed a note"

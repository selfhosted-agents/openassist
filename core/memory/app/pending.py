"""Where an unattended curate run holds a head candidate: `folder.PENDING_FILE`.

Never read back by `curate` (a line cannot feed itself into the head) and never indexed (search and the
per-turn block cannot surface it).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from core.memory.adapters import folder
from core.memory.domain import claimedit, claimid, claimtext, fate, lineage, memcap, shapes
from core.memory.adapters import safe_write as sw

__all__ = ["CURATION_POSTURE", "HEADER", "IMPORT_KIND", "PENDING_HELD", "PERSON_KIND", "UNATTENDED_ACTOR", "Held", "decide", "held", "hold",
           "origin_label", "standing", "strike_held", "strike_one", "would_strike"]

#: The decision a held candidate is recorded with: held, not refused.
PENDING_HELD = "pending-head"

#: A turn's write to a person's file, held for the owner; a keep files it in `source_path`.
PERSON_KIND = "person "

#: A line of an imported note that read like an order (`core.memory.domain.instruction`), held for the owner as
#: `import <note>: <claim>`; a keep files it back in `source_path` under its weakest label. Until then it is in no note.
IMPORT_KIND = "import "

#: The posture word of a person write curation held (`person <stem> (curation)`), beside the door's session postures.
CURATION_POSTURE = "curation"

#: What the file opens with: no single cause (a nightly run, an import, a turn's write to a person all hold lines here).
HEADER = "# Pending head changes\n\nHeld for you, not written to a note. Memory › Suggestions keeps, holds or drops each one."

#: The actor of an unattended run's own `[own]` promotion: still `curation` before the colon.
UNATTENDED_ACTOR = "curation:unattended"


def _line(kind: str, claim: str, by: str = "") -> str:
    return f"{kind}: {claim}" + (f" (replaced by: {by})" if by else "")


def said(kind: str, claim: str, by: str = "") -> str:
    """A held change as two spellings of it compare."""
    return " ".join(_line(kind, claim, by).split()).replace("—", "-").casefold()


def standing(*, kind: str, claim: str, by: str = "") -> bool:
    """Whether this exact change is already held and live (tells a dedup from a lost race)."""
    # `folder.append_line` dedups on this spelling (whitespace, em dash, case), so must this.
    line = said(kind, claim, by)
    return any(c.text.casefold() == line for c in folder.claims(folder.PENDING_FILE)
               if not c.struck)


def hold(conn, *, kind: str, claim: str, day: str, source_path: str, trace_id: str,
         by: str = "", label: str = "", actor: str = "curation", parent: str = "") -> bool:
    """Append one head change, verbatim, to `folder.PENDING_FILE` through `append_line`.

    `kind` names what waited: `promote` (or `promote (tainted-derived)`), `supersede`, `strike`,
    `review-due`, `area <slug>`, `import <note>`, or `person <stem> (<posture>)`. `by` is a held supersede's replacement.
    `parent` is the id of the day claim it came from, which a keep passes on. Returns whether a new line landed (`False` on a lost race or an existing line). `ValueError` for a
    `source_path` holding an em dash or a label mark: `held` reads the path and label back out of the source.
    """
    if any(mark in source_path for mark in "—[]"):
        raise ValueError(f"{source_path!r} cannot name a held line's source: it holds an em dash or a label mark")
    source = claimedit.derived_source(lineage.stamp(f"curation, from {source_path}", label), parent)
    try:
        written = folder.append_line(
            conn, folder.PENDING_FILE, _line(kind, claim, by), f"{source}, {day}",
            heading=HEADER,
            actor=actor, trace_id=trace_id, strikes=_waiting_for(claim, by) if kind == "supersede" else None)
    except sw.Diverged:
        return False
    return bool(written.audit_id)


def _waiting_for(claim: str, by: str) -> Callable[[folder.Claim], str]:
    """A second hold of the same claim takes the place of the line waiting for it, so one claim is one yes: `append_line`
    strikes the waiting line in the same write as the new one, unless it is this very one."""
    line = " ".join(_line("supersede", claim, by).split()).replace("—", "-").casefold()
    said = " ".join(claim.split()).replace("—", "-").casefold()

    def why(c: folder.Claim) -> str:
        kind, text = _split(c.text)
        return "replaced by a newer hold" if kind == "supersede" and text.casefold() == said and c.text.casefold() != line else ""
    return why


def would_strike(*, day: str, judged: Callable[[str, str], bool]) -> list[str]:
    """The claims of the live held lines of `day` that `strike_held` would strike, writing nothing: what a preview lists."""
    return [_split(c.text)[1] for c in folder.claims(folder.PENDING_FILE)
            if not c.struck and (not day or c.source.endswith(f", {day}")) and judged(*_split(c.text))]


def strike_held(conn, *, day: str, trace_id: str, judged: Callable[[str, str], bool],
                actor: str = "curation", why: str = "judged by an attended run") -> int:
    """Strike every live held line of `day` (any day when empty) that `judged(kind, claim)` says an attended
    run decided; returns how many."""
    done = refused = 0
    while refused < folder.APPEND_ATTEMPTS:
        try:
            hit = next((c for c in folder.claims(folder.PENDING_FILE)
                        if not c.struck and (not day or c.source.endswith(f", {day}"))
                        and judged(*_split(c.text))), None)
            if hit is None:
                return done
            folder.supersede(conn, folder.PENDING_FILE, hit.line_no, why,
                             actor=actor, trace_id=trace_id, expect=hit.text)
            done += 1
        except sw.Diverged:
            refused += 1
    return done


def _split(text: str) -> tuple[str, str]:
    """A held line's `(kind, claim)`, undoing `hold`'s `kind: claim (replaced by: by)`."""
    kind, _, rest = text.partition(": ")
    # `hold` appends the marker last, so split at the final one, and only for a supersede.
    return kind, rest.rsplit(" (replaced by: ", 1)[0] if kind == "supersede" else rest


def _replacement(text: str) -> str:
    """The newer claim a held supersede names (`hold`'s `(replaced by: by)`), else ""."""
    kind, _, rest = text.partition(": ")
    found = rest.rsplit(" (replaced by: ", 1)
    return found[1].removesuffix(")") if kind == "supersede" and len(found) == 2 else ""


def strike_one(conn, kind: str, claim: str, day: str, trace_id: str) -> int:
    """`strike_held` for the one held line of exactly this `kind` and `claim`."""
    claim = " ".join(claim.split()).replace("—", "-")  # as `folder.append_line` stored it
    return strike_held(conn, day=day, trace_id=trace_id, judged=lambda k, c: (k, c) == (kind, claim))


_SOURCE = re.compile(r"^curation, from (?P<path>.+), (?P<day>\d{4}-\d{2}-\d{2})$")
DECISIONS = ("keep", "hold", "drop")


@dataclass(frozen=True)
class Held:
    line: int
    kind: str
    claim: str
    source_path: str
    day: str
    lineage: str       # the weakest label of the day claims it came from; never `own` by default
    raw: str = ""      # the line's text, what a strike must still find there
    posture: str = ""  # the session's posture word on a turn's own write to a person, else ""
    by: str = ""       # a held supersede's replacement: the newer claim, whose label the line carries
    parent: str = ""   # the id of the day claim it came from, "" when the hold named none


def _origin(source: str) -> str:
    """`source` without its label and its `built on <id>`."""
    return lineage.bare(source).removeprefix(f"{claimedit.BUILT_MARK}{claimedit.parent_of(source)}, ")


def held() -> list[Held]:
    """Every live held line as the owner is asked about it; a line without the `hold` source shape is skipped."""
    out = []
    for c in folder.claims(folder.PENDING_FILE):
        found = _SOURCE.match(_origin(c.source))
        if c.struck or not found:
            continue
        kind, claim = _split(c.text)
        by = _replacement(c.text)
        out.append(Held(c.line_no, kind, claim, found["path"], found["day"],
                        origin_label(kind, claim, found["path"], c.lineage, by), c.text,
                        _posture(kind), by, claimedit.parent_of(c.source)))
    return out


def _posture(kind: str) -> str:
    """The posture word in `person <stem> (<posture>)`; `""` for any other kind."""
    if kind.startswith(PERSON_KIND) and kind.endswith(")") and " (" in kind:
        return kind[:-1].rpartition(" (")[2]
    return ""


def origin_label(kind: str, claim: str, path: str, stamped: str, by: str = "") -> str:
    """The claim's original label, the weakest of the day-note lines that say it (`DERIVED` when none).

    This is the label Suggestions reads a held line with, so `hold`'s callers stamp it and a preview counts by it: one answer for "read from outside".

    A held supersede is the NEWER claim's (`by`): that is the line a keep acts on, and the old one is not in the day note.
    A keep never launders a label upward; a held person write or import keeps the label it was stamped."""
    if kind.startswith((PERSON_KIND, IMPORT_KIND)):
        return stamped or lineage.DERIVED
    try:
        origin = [c.lineage for c in folder.claims(path)
                  if not c.struck and claimtext.faithful(by or claim, c.text)]
    except ValueError:      # a path outside the folder: no origin to read
        origin = []
    if "tainted-derived" in kind or not origin:
        return lineage.DERIVED
    return lineage.weakest(origin)


def _to_head(mine: Held) -> bool:
    """Does a keep of `mine` land in `MEMORY.md`, and so count against its cap?"""
    return mine.kind.startswith("promote") or (mine.kind.startswith(IMPORT_KIND) and mine.source_path == folder.MEMORY_FILE)


class NotHeld(ValueError):
    """A line of the batch is not live-held, or its text is no longer the line's."""


class NoRoom(ValueError):
    """The batch's keeps together would pass the head's cap."""


def decide(conn, decisions: Sequence[dict], *, trace_id: str,
           actor: str = "owner:api") -> list[dict]:
    """Apply the owner's keep / hold / drop for each `{line, text, decision}`.

    Every line is checked live-held first, so a stale batch applies nothing. Keep promotes as `curate`
    does (label kept) and strikes the held line; drop strikes it; hold writes nothing. Keeps that would
    pass the head's cap refuse the batch. One `trace_id`, so one revert undoes it.
    """
    live = {h.line: h for h in held()}
    seen: set[int] = set()
    for d in decisions:
        mine = live.get(d.get("line"))
        if mine is None or mine.claim != d.get("text") or d.get("line") in seen:
            raise NotHeld(f"line {d.get('line')} of {folder.PENDING_FILE} is not held")
        if d.get("decision") not in DECISIONS:
            raise ValueError(f"decision must be one of {', '.join(DECISIONS)}")
        if d["decision"] == "keep" and not mine.kind.startswith(shapes.KEEPABLE_KINDS):
            raise ValueError(f"line {mine.line} is a {mine.kind}: judge it with "
                             f"`openassist memory curate {mine.day}`")
        if d["decision"] == "keep" and mine.kind.startswith(IMPORT_KIND) and mine.kind[len(IMPORT_KIND):] != mine.source_path:
            raise ValueError(f"line {mine.line} names one note in its kind and another as its source")
        seen.add(d["line"])
    keeps = [live[d["line"]] for d in decisions if d["decision"] == "keep" and _to_head(live[d["line"]])]
    if keeps and memcap.would_exceed_cap_all([(k.claim, k.source_path, k.day, k.lineage) for k in keeps]):
        raise NoRoom("MEMORY.md has no room for these keeps: drop or hold some, "
                         "or let `openassist memory curate` consolidate it")
    out = []
    for d in decisions:
        mine, choice = live[d["line"]], d["decision"]
        answer = {"line": mine.line, "decision": choice, "audit_id": "", "path": folder.PENDING_FILE}
        if choice == "keep":
            source = claimedit.derived_source(lineage.stamp(f"curation, from {mine.source_path}", mine.lineage), mine.parent)
            path, heading = (folder.MEMORY_FILE, folder.MEMORY_HEADING)
            if mine.kind.startswith(PERSON_KIND):       # a turn's held write to a person's file
                path, heading = mine.source_path, f"# {mine.kind.split()[1]}"
            elif mine.kind.startswith(IMPORT_KIND):     # an imported line goes back where the folder had it
                path, heading = mine.source_path, folder.heading_of(mine.source_path)
                source = lineage.stamp(f"export {mine.source_path}", lineage.weakest([mine.lineage, lineage.IMPORTED]))
            if mine.kind == "supersede":                # the held replacement: the old line is struck, as an attended run strikes it
                answer.update(audit_id=_strike_replaced(conn, mine, actor=actor, trace_id=trace_id), path=folder.MEMORY_FILE)
            else:
                written = folder.append_line(conn, path, mine.claim, f"{source}, {mine.day}",
                                             heading=heading, actor=actor, trace_id=trace_id)
                answer.update(audit_id=written.audit_id, path=path)
        if choice != "hold":
            struck = folder.supersede(conn, folder.PENDING_FILE, mine.line,
                                      "kept by the owner" if choice == "keep"
                                      else "dropped by the owner",
                                      actor=actor, trace_id=trace_id, expect=mine.raw)
            if choice == "drop":
                answer["audit_id"] = struck.audit_id
                _strike_copies(conn, mine, actor=actor, trace_id=trace_id)
        out.append(answer)
    return out


def _strike_replaced(conn, mine: Held, *, actor: str, trace_id: str) -> str:
    """Keep of a held supersede: strike the `MEMORY.md` line it would replace (`curate._strike`'s write), the reason naming the day claim that replaces it.

    The audit id of that strike; "" when no live line says the claim any more, which leaves nothing to replace."""
    said = claimid.normalise(mine.claim).casefold()
    old = next((c for c in folder.claims(folder.MEMORY_FILE) if not c.struck and claimid.normalise(c.text).casefold() == said), None)
    if old is None:
        return ""
    day = folder.claims(mine.source_path)
    ids = claimid.claim_ids(mine.source_path, [c.text for c in day])        # a struck line counts as a copy, as curate numbers them
    newer = claimid.normalise(mine.by).casefold()
    named = next((i for i, c in zip(ids, day, strict=True) if not c.struck and claimid.normalise(c.text).casefold() == newer), "")
    why = fate.superseded_reason(mine.source_path, named) if named else f"superseded by {mine.source_path}"
    return folder.supersede(conn, folder.MEMORY_FILE, old.line_no, why, actor=actor, trace_id=trace_id, expect=old.text).audit_id


def _strike_copies(conn, mine: Held, *, actor: str, trace_id: str) -> int:
    """Strike the copies curation filed in person files from this card's day note while it waited.

    Never the owner's own lines; under the Drop's trace. Returns how many."""
    if mine.kind.startswith(PERSON_KIND):
        paths = [mine.source_path]
    elif mine.kind.startswith("promote"):
        paths = [e["path"] for e in folder.tree() if e["path"].startswith(f"{folder.PEOPLE_DIR}/")]
    else:
        return 0
    said = " ".join(mine.claim.split()).replace("—", "-").casefold()
    # Only copies filed from this card's day note; the `built on <id>` prefix is read past.
    filed_from = f"curation, from memory/{mine.day}.md"

    done = 0
    for path in paths:
        refused = 0
        while refused < folder.APPEND_ATTEMPTS:
            hit = next((c for c in folder.claims(path) if not c.struck and c.lineage != lineage.OWN
                        and " ".join(c.text.split()).replace("—", "-").casefold() == said
                        and (_origin(c.source) == filed_from or _origin(c.source).startswith(filed_from + ","))), None)
            if hit is None:
                break
            try:
                folder.supersede(conn, path, hit.line_no, "dropped by the owner with its card",
                                 actor=actor, trace_id=trace_id, expect=hit.text)
                done += 1
            except sw.Diverged:
                refused += 1
    return done

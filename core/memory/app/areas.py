"""Area notes: `memory/areas/<slug>.md`, one rewritten note per area of the owner's life.

Money, home, health and the like would crowd the head. An area note has frontmatter (`title`,
`question`, `as_of`, `volatility`), a prose body and a `## Claims` section in the usual claim grammar.
It grows by rewriting: a restating claim strikes its line (the strike stays as the note's history, so the
digest's Undo can put it back) and `as_of` moves. The slug list is config
plus every installed space's area and every sealed area; other claims are not placed here. What a run may
not file itself, curation holds before it gets here.
"""

from __future__ import annotations

import re
import sqlite3

from core.config import routing as dial_mod
from core.memory.domain import caps as caps_mod
from core.memory.domain import claimtext
from core.memory.adapters import folder
from core.memory.app import spacescope
from core.memory.domain import claimedit
from core.memory.domain import fate as fate_mod
from core.memory.domain import lineage as lineage_mod
from core.memory.app import pending as pending_mod
from core.memory.adapters import safe_write as sw

__all__ = ["AREAS_DIR", "DEFAULT_AREAS", "LANDED", "banner", "confirmed", "filed", "meta_of",
           "new_body", "new_meta", "place", "slug_of", "slugs"]

AREAS_DIR = folder.AREAS_DIR
#: The shipped slug list, used when the routing file names none (`memory.areas`).
DEFAULT_AREAS = ("person", "health", "money", "home", "work", "documents")
#: The decisions of a claim `place` wrote into an area note.
LANDED = ("area-file", "area-rewrite")
#: Volatility of a note curation opens; the owner edits the frontmatter to change it.
NEW_VOLATILITY = "slow"
CLAIMS_HEADING = "## Claims"
_KEY = re.compile(r"^(?P<key>[A-Za-z_]+):[ \t]*(?P<value>.*?)\s*$")


def slugs(conn: sqlite3.Connection | None = None) -> list[str]:
    """The slugs a claim may be filed under: the configured list, plus with `conn` every installed space's
    area and every sealed area (so a removed space's lines still file to it, never to the head).

    An unreadable database (`ScopeUnreadable`) adds no slug."""
    base = dial_mod.current().memory_areas() or list(DEFAULT_AREAS)
    if conn is None:
        return base
    extra: list[str] = []
    try:
        extra += [item.area for item in spacescope.space_areas(conn)]
    except sqlite3.Error:
        pass
    try:
        extra += sorted(spacescope.sealed_slugs(conn))
    except sqlite3.Error:
        pass
    return [*base, *(a for a in dict.fromkeys(extra) if a not in base)]


def slug_of(raw: object, conn: sqlite3.Connection | None = None) -> str:
    """The slug a model's `area` names, or "" when it names none."""
    slug = str(raw or "").strip().casefold()
    return slug if slug in slugs(conn) else ""


def path_of(slug: str) -> str:
    return f"{AREAS_DIR}/{slug}.md"


def meta_of(text: str) -> dict[str, str]:
    """The frontmatter keys of an area note, as strings."""
    block, _ = sw.split_frontmatter(text)
    out: dict[str, str] = {}
    for line in block.split("\n")[1:]:
        found = _KEY.match(line)
        if found:
            out[found.group("key")] = found.group("value").strip("'\"")
    return out


def confirmed(volatility: str | None, as_of: str | None) -> str:
    """"last confirmed <as_of>" for a `fast` area, else ""; the one place the line is worded."""
    return f"last confirmed {as_of}" if volatility == "fast" and as_of else ""


def banner(path: str, text: str) -> str:
    """`confirmed` of an area note's text; "" on any other note."""
    if not path.startswith(f"{AREAS_DIR}/"):
        return ""
    meta = meta_of(text)
    return confirmed(meta.get("volatility"), meta.get("as_of"))


def new_meta(slug: str, day: str) -> dict[str, str]:
    """The frontmatter a new area note opens with."""
    return {"title": slug.replace("-", " ").title(),
            "question": f"What is currently true about {slug.replace('-', ' ')}?",
            "as_of": day, "volatility": NEW_VOLATILITY}


def new_body(slug: str) -> str:
    return (f"What is currently true about {slug}. Curation rewrites a line here when a newer "
            f"claim restates it; the older wording stays in its day note.\n\n"
            f"{CLAIMS_HEADING}\n")


def _stands(body: str, claim: str, parent: str) -> bool:
    """Is `claim` in the note already: a live line, or one filed from the same day line that a later line has replaced since?
    Without the second, two lines of a day that restate each other take turns at every run."""
    return any(c.text.casefold() == claim.casefold() and (not c.struck or parent and claimedit.parent_of(c.source) == parent)
               for c in folder.claims("", body))


def _restated(body: str, claim: str) -> folder.Claim | None:
    """The live claim in `body` that `claim` restates, the closest of them."""
    pct = caps_mod.caps()["area_restate_pct"]
    near = [c for c in folder.claims("", body) if not c.struck and claimtext.restates(c.text, claim, pct)]
    return max(near, key=lambda c: claimtext.content_share(c.text, claim)) if near else None


def filed(report, slug: str, claim: str, parent: str, day: str) -> bool:
    """Would filing `claim`, read from the note of `day`, under `slug` add nothing, after what a preview would have filed?
    True when the note has it, or holds a restatement from a later day, which `_compose` leaves standing."""
    body, fact = _note(report, path_of(slug))[2], _fact(claim)
    if _stands(body, fact, parent):
        return True
    best = None if not body else _restated(body, fact)
    return best is not None and claimedit.later(best.source, day)


def _note(report, path: str) -> tuple[str, str, str]:
    return report.drafts.get(path) or sw.read_for_write(path)


def _fact(claim: str) -> str:
    return " ".join(claim.split()).replace("—", "-")


def _compose(body: str, slug: str, line: str, claim: str, why: str, parent: str) -> tuple[str, bool]:
    """`(new body, rewrote)`: `line` under `## Claims`, or beneath the claim it restates, struck for `why`."""
    body = body or new_body(slug)
    if CLAIMS_HEADING not in body:
        body = f"{body.rstrip(chr(10))}\n\n{CLAIMS_HEADING}\n"
    if _stands(body, claim, parent):
        return body, False
    if best := _restated(body, claim):
        if claimedit.later(best.source, line[-10:]):
            return body, False
        return claimedit.strike(body, best.line_no, folder.today(), why, line), True
    return f"{body.rstrip(chr(10))}\n{line}\n", False


def place(conn, report, *, slug: str, claim: str, label: str, day: str, source_path: str,
          trace_id: str, parent: str = "", said_in: str = "") -> None:
    """File one promoted claim under `slug`, and book the decision on `report`.

    `parent` is the day claim's id, written into the source; `said_in` is that claim's source, which a line this replaces names the chat from."""
    path = path_of(slug)
    fact = _fact(claim)
    source = claimedit.derived_source(
        lineage_mod.stamp(f"curation, from {source_path}", label), parent)
    line = f"- {fact} — {source}, {day}"
    why = fate_mod.superseded_reason(source_path, parent, *fate_mod.change_of(said_in))
    for _attempt in range(folder.APPEND_ATTEMPTS):
        expected, block, body = _note(report, path)
        after, rewrote = _compose(body, slug, line, fact, why, parent)
        as_of = meta_of(block).get("as_of") or ""
        newest = as_of if claimedit.later(as_of, day) else day      # an earlier day read late never turns the note back
        meta = {"as_of": newest} if block else new_meta(slug, day)
        if after == body and as_of == newest:
            if not report.preview:
                pending_mod.strike_one(conn, f"area {slug}", claim, day, trace_id)
            report.decisions.append({"claim": claim, "decision": "area-already-present",
                                     "audit_id": ""})
            return
        decision = "area-rewrite" if rewrote else "area-file" if after != body else "area-already-present"
        if report.preview:      # the note as this line would leave it, for the lines after it
            report.drafts[path] = expected, f"---\nas_of: {newest}\n---\n", after
            report.decisions.append({"claim": claim, "audit_id": "", "decision": decision})
            return
        try:
            receipt = sw.safe_write(path, expected_sha256=expected, body=after, meta=meta,
                                    trace_id=trace_id, actor="curation")
        except sw.Diverged:
            continue
        folder.settle(conn, path)
        pending_mod.strike_one(conn, f"area {slug}", claim, day, trace_id)
        report.decisions.append({"claim": claim, "audit_id": receipt.audit_id, "decision": decision})
        if path not in report.people:
            report.people.append(path)
        return
    report.diverged += 1
    report.decisions.append({"claim": claim, "decision": "dropped-diverged", "audit_id": ""})

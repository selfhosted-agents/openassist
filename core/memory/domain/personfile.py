"""Who the day names, and how a filed person name is tokenized.

Split out of `core.memory.app.curate` so neither file grows large: `mentions` counts how many
of the day's claims name each capitalised word, and `person_words` tokenizes a filed person
name the SAME way, so the filing gate matches on tokens — `Mary-Jane Watson` is the
three mention-tokens `mary`, `jane`, `watson`, never the one string `mary-jane`.
"""

from __future__ import annotations

import re
import sqlite3
from typing import Any

from core.memory.adapters import folder
from core.memory.domain import claimedit, claimtext
from core.memory.domain import lineage as lineage_mod
from core.memory.adapters import safe_write as sw

__all__ = ["file_under", "mentions", "person_words"]


def mentions(claims: list[folder.Claim]) -> dict[str, int]:
    """How many of the day's claims name each capitalised word — the person test."""
    counts: dict[str, int] = {}
    for claim in claims:
        for name in set(re.findall(r"\b[A-Z][a-z]{2,}\b", claim.text)):
            counts[name.casefold()] = counts.get(name.casefold(), 0) + 1
    return counts


def person_words(person: str) -> list[str]:
    """Word tokens of a filed person name, cut with exactly the pattern `mentions` counts claim
    text with: the filing gate looks these up in the mention counts, so the two must agree token
    for token ("McDonald" has no mention-token at all, neither "donald" nor "mcdonald"). A name
    contributing no word (a dash, an initial) files nothing: `all()` of an empty set is
    vacuously true, so callers require a nonempty list."""
    return [word.casefold() for word in re.findall(r"\b[A-Z][a-z]{2,}\b", person)]


def file_under(conn: sqlite3.Connection, day: str, person: str, claim: str, source_path: str,
               trace_id: str, report: Any, label: str = lineage_mod.UNLABELED,
               parent: str = "") -> None:
    """The promoted claim, copied into the person's file — its own write, with its own
    decision row (`person-file`, or `person-already-present` when the claim already stood and
    nothing was written), so it is shown and revertible like the promotion. `parent` is the id of the
    day claim it was promoted from. A preview books the same decision and writes nothing."""
    if report.preview:
        stands = any(not c.struck and (c.text.casefold() == claim.casefold() or c.lineage == label and claimtext.repeats(c.text, claim))
                     for c in folder.claims(folder.person_path(person)))      # as `folder.append_line` tells a repeat
        report.decisions.append({"claim": claim, "decision": "person-already-present" if stands else "person-file", "audit_id": ""})
        return
    try:
        written = folder.append_claim(conn, day, claim,
                                      claimedit.derived_source(f"curation, from {source_path}", parent),
                                      actor="curation", trace_id=trace_id, person=person,
                                      lineage=label)
    except sw.Diverged:
        report.diverged += 1
        report.decisions.append({"claim": claim, "decision": "dropped-diverged", "audit_id": ""})
        return
    report.retried += written.retries
    decision = "person-file" if written.audit_id else "person-already-present"
    report.decisions.append({"claim": claim, "decision": decision, "audit_id": written.audit_id})
    if written.audit_id and written.path not in report.people:
        report.people.append(written.path)

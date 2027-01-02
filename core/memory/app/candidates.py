"""The candidate list: what curation shows its model in one ask.

Areas, live `MEMORY.md` claims (M1…) and the day's live claims (D1…). Never listed: struck claims, day
claims repeating a struck one (a forgotten fact does not return), and claims the head already holds. The
7B answers about three claims per ask, so the day is asked `ask_claims` at a time beside the whole head.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from core.memory.app import areas as areas_mod
from core.memory.app import retrieval as retrieval_mod
from core.memory.domain import claimtext
from core.memory.domain import lineage as lineage_mod
from core.security import privatemarks

__all__ = ["asks", "related", "without_forgotten", "without_standing", "is_echo", "origin", "quote_of", "private_value"]

#: An account, card or document number of five-plus digits after the word that names it.
_PRIVATE_LABEL = re.compile(
    r"(?i)\b(?:passport|account|acct|iban|routing|sort code|card|ssn|social security|national insurance|"
    r"licen[cs]e|member(?:ship)?|policy|tax|ein|itin|medicare|medicaid|nhs|national id|id)\b"
    r"[^;\n0-9]{0,30}[a-z]{0,3}[0-9](?:[ -]?[0-9]){4,}")
#: The private-marks classes `i` (an ID) and `d` (eight-plus digits; a comma-less amount stays a fact).
_ID_CLASS, _DIGITS_CLASS, _DIGITS_MIN = "i", "d", 8


def asks(memory: list, day_claims: list, batch: int, areas: list[str] | None = None, older: list = ()) -> Iterator[str]:
    """The user text of each ask; `batch` is how many day claims one ask carries. `older` are claims outside `MEMORY.md`, numbered on from it."""
    listing = "\n".join(f"M{i}: {c.text}" for i, c in enumerate(memory, start=1)) or "(empty)"
    more = "\n".join(f"M{i}: {c.text}" for i, c in enumerate(older, start=len(memory) + 1))
    head = (f"Areas: {', '.join(areas if areas is not None else areas_mod.slugs())}\n\nMEMORY.md:\n{listing}\n\n"
            + (f"Older claims, shown only to find one a day claim makes false:\n{more}\n\n" if more else "") + "The day's claims:\n")
    numbered = [f"D{i}: {c.text}" for i, c in enumerate(day_claims, start=1)]
    step = max(int(batch), 1)
    for at in range(0, len(numbered), step):
        yield head + "\n".join(numbered[at:at + step])


#: How many live claims a search for one day claim offers as what it may make false, and how many such claims one ask holds at most.
RELATED_POOL = 10
RELATED_MAX = 30


def related(conn, day_claims: list, *, source_path: str) -> list:
    """The owner's live claims outside `MEMORY.md` (areas, people, any day's note) that each of `day_claims` may make false: what a search finds for it, deduped.

    Only `[own]` or unlabeled lines are offered: a doubtful line is never what the owner said, so there is nothing to keep it true for. The day claim itself, and a
    restatement of it, are left out; an earlier line of the same day's note is offered, which is where a fact said and corrected the same day stands."""
    if conn is None:
        return []
    found: dict[tuple[str, int], object] = {}
    for day in day_claims:
        try:
            hits = retrieval_mod.similar(conn, day.text, limit=RELATED_POOL)
        except Exception:                                                  # noqa: BLE001
            continue
        for hit in hits:
            if ((hit.path, hit.line_no) in found or lineage_mod.of(hit.source) in (lineage_mod.OUTSIDE, lineage_mod.DERIVED)
                    or (hit.path == source_path and hit.line_no >= day.line_no)
                    or not claimtext.related(hit.text, day.text) or claimtext.repeats(hit.text, day.text)):
                continue
            found[(hit.path, hit.line_no)] = hit
            if len(found) >= RELATED_MAX:
                return list(found.values())
    return list(found.values())


_LABEL = re.compile(r"^[DM][0-9]+:\s*")


def quote_of(item: dict) -> str:
    """A quote without the `D3: ` label the ask added, which the model often copies."""
    return _LABEL.sub("", str(item.get("quote") or ""))


def origin(by_day: dict, ref: str, quote: str):
    """The day claim a promotion came from: `ref`'s if it holds `quote`, else the only one holding it,
    else `ref`'s again (grounding is re-checked), or None."""
    named = by_day.get(ref)
    if named is not None and claimtext.grounded(quote, named.text):
        return named
    holding = [c for c in by_day.values() if claimtext.grounded(quote, c.text)]
    return holding[0] if len(holding) == 1 else named


def without_forgotten(day_claims: list, forgotten: list[str], at: float) -> tuple[list, list]:
    """`(kept, gone)`: `gone` repeat a struck `MEMORY.md` claim; a forgotten fact is never a candidate."""
    gone = [c for c in day_claims
            if any(claimtext.content_share(c.text, text) >= at for text in forgotten)]
    return [c for c in day_claims if c not in gone], gone


def is_echo(claim: str, quote: str, standing: list[str], at: float) -> bool:
    """Whether a standing claim already says `claim`, or sits whole in `quote`: curation's echo rule."""
    return any(claimtext.containment(claim, said) >= at or claimtext.containment(said, quote) >= at
               for said in standing)


def without_standing(day_claims: list, memory: list, at: float) -> tuple[list, list]:
    """`(kept, known)`: `known` are day claims a standing claim already says whole, not asked.

    Only that half of `is_echo` applies: a day claim containing a standing one may update it."""
    standing = [m.text for m in memory]
    known = [c for c in day_claims if any(claimtext.containment(c.text, said) >= at for said in standing)]
    return [c for c in day_claims if c not in known], known


def private_value(text: str) -> bool:
    """Whether a claim carries a private value (an ID, a long digit run, a labelled card or account number).

    Curation never files one as a plain fact; it holds it for the owner's card."""
    return bool(_PRIVATE_LABEL.search(text or "")) or any(
        cls == _ID_CLASS or (cls == _DIGITS_CLASS and len(gram) >= _DIGITS_MIN)
        for cls, gram in privatemarks.grams(privatemarks.TEXT, text or "", frozenset()))

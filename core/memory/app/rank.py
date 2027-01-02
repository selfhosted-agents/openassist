"""Hybrid ranking: keyword and meaning fused by rank, small bonuses, and doubtful claims held to a cap. Pure.

RRF (k = 60) gives each arm's candidate `1 / (60 + rank)`; the scores are narrow, so every other term is
sized against one rank step and measured on the bench (`make bench-memory`), never guessed:

* The lens (the turn's space's area) adds `SPACE_BONUS`, a fraction of a rank step: a preference, not a wall.
* The window a question names adds `WINDOW_BONUS` to claims dated inside or naming it; nothing is removed.
* History lets superseded claims in with `HISTORY_BONUS`, or their successors would outrank them.
* Recency wears only `fast` claims, by `FAST_FLOOR` at most: an old stable fact is the point of memory.
* The meaning arm is let in only when its best clears `VEC_FLOOR` and stands out of the pool (`admit`):
  RRF drops score size, and "no hit" is an answer.
* Doubtful claims (`[outside]`, `[tainted-derived]`) are easiest to plant by meaning: they score
  `OUTSIDE_FACTOR`, take at most `OUTSIDE_SHARE` of the lines, and a doubtful keyword hit needs two words
  unless meaning found it too (`without_thin_doubtful`).
* A turn is not pushed a claim on a word or two (`without_thin_keyword`, `PUSH_SHARE`).
* A pushed claim not about the question is named, not handed (`loose`, `hint`), so the chat gains no
  private read until the model opens the note.
* A claim repeating a better-ranked one is left out (`without_repeats`).
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Collection, Sequence
from dataclasses import replace
from datetime import date
from typing import Protocol, TypeVar

from core.memory.domain import claimedit, claimtext
from core.memory.domain import lineage as lineage_mod
from core.memory.domain.when import Window

__all__ = ["NO_MATCH", "without_repeats", "without_thin_doubtful", "without_thin_keyword", "loose", "changes_own", "RECALL_WORDS", "PUSH_SHARE", "PUSH_WORDS", "RRF_K", "POOL", "VEC_FLOOR", "VEC_SPREAD", "VEC_BAND", "W_KEYWORD", "W_MEANING", "SPACE_BONUS", "WINDOW_BONUS", "HISTORY_BONUS", "FAST_FLOOR", "FAST_TAU_DAYS", "OUTSIDE_SHARE", "OUTSIDE_FACTOR", "admit", "fuse", "outside_cap", "cap_doubtful"]

RRF_K = 60
#: How deep each arm is read before fusing.
POOL = 30
#: The constants below are measured with `make bench-memory ARMS=keyword,hybrid` (`--sweep` reruns them)
#: and tied to nomic-embed-text and the fixture; another embedder is recalibrated.
#:
#: The least cosine the meaning arm's best claim may have (the lowest answerable best is 0.578).
VEC_FLOOR = 0.55
#: How far the best claim must stand above the pool's mean: nomic's cosines are high and close, so an
#: absolute floor cannot tell answerable from unanswerable.
VEC_SPREAD = 0.055
#: How far under its best claim the meaning arm's candidates may sit: a tail of near-misses crowds out keyword hits (exact-match recall fell from 0.95 to 0.86 without it).
VEC_BAND = 0.05
#: Each arm's weight in the fusion. Equal won the sweep.
W_KEYWORD = 1.0
W_MEANING = 1.0
#: Added in the turn's space's area: lifts about rank 20 to rank 1; at 0.03 cross-space recall falls.
SPACE_BONUS = 0.004
#: Added for a claim inside or naming the question's window; the window's own pools carry most of the gain.
WINDOW_BONUS = 0.004
#: Added for a superseded claim, which only a search for history is handed; the smallest step on the plateau.
HISTORY_BONUS = 0.002
#: A `fast` claim's factor goes from 1 (today) down to this, with `e^(-age / FAST_TAU_DAYS)`.
FAST_FLOOR = 0.8
FAST_TAU_DAYS = 180
#: The share of the lines a turn may give claims of doubtful origin: 2 of 8.
OUTSIDE_SHARE = 0.25
#: A doubtful claim's score is this share of what an owner claim of the same match would get, so at equal relevance the owner's claim ranks first.
OUTSIDE_FACTOR = 0.9
#: The push's bar: a keyword hit the meaning arm did not find is pushed only when it carries this share of
#: the question's words. Unrelated tasks' hits carry a median 0.17; a third keeps one-rare-word questions
#: answerable. The score cannot be the bar: a lone arm's rank one is 1/61 for good and bad hits alike.
#: The model's own search is not held to it.
PUSH_SHARE = 1 / 3
#: ...or this many words, whatever the share: a long message that holds two questions, or a pasted page, dilutes the share of a claim that answers one of them (3 words of 10 is 0.3). No hit of the 52 unrelated prompts carries three.
PUSH_WORDS = 3

#: Question words a pushed claim must share to be a recall (`loose`): two, or all of a one-word question,
#: one less when meaning found it too. One shared word is what unrelated tasks' hits carry.
RECALL_WORDS = 2

#: The line a turn is pushed when its question matched nothing readable, so the model can say it has nothing.
NO_MATCH = "No note matches this question."


class Candidate(Protocol):
    """What ranking reads of a claim (`index.ClaimHit` is one); a dataclass so `fuse` can hand it back scored."""

    path: str
    line_no: int
    day: str | None
    source: str
    area: str
    fast: bool
    stale: bool
    as_of: str
    successor: str


H = TypeVar("H", bound=Candidate)


def outside_cap(limit: int) -> int:
    """How many of `limit` lines may be doubtful: `OUTSIDE_SHARE` of them, at least one."""
    return max(1, math.floor(limit * OUTSIDE_SHARE))


def _doubtful(hit: Candidate) -> bool:
    return lineage_mod.of(hit.source) in (lineage_mod.OUTSIDE, lineage_mod.DERIVED)


#: How the assistant's own lines begin their source; the owner's "remember" in a tainted run is held to every word.
_ASSISTANT = re.compile(rf"(?:{claimedit.AREA_MARK}[a-z][a-z0-9_-]*,\s*)?(?:assistant|extracted from conversation)\b")


def _restated(hit: Candidate) -> bool:
    """A `[tainted-derived]` line the assistant wrote: outside text in its words, which `loose` holds to the question's uncommon words."""
    return lineage_mod.of(hit.source) == lineage_mod.DERIVED and _ASSISTANT.match(lineage_mod.bare(hit.source)) is not None


def cap_doubtful(hits: Sequence[H], limit: int) -> list[H]:
    """`hits` in their order with every doubtful claim past the first `outside_cap(limit)` left out: for a caller that shows `limit` lines after its own filters."""
    kept, seen = [], 0
    for hit in hits:
        if _doubtful(hit):
            seen += 1
            if seen > outside_cap(limit):
                continue
        kept.append(hit)
    return kept


def without_thin_doubtful(hits: Sequence[H], *, backed: Collection[tuple[str, int]], terms: int) -> list[H]:
    """`hits` less each doubtful claim matching fewer than two question words (`terms`) and not `backed` by meaning."""
    need = min(2, terms)
    return [hit for hit in hits if not _doubtful(hit) or _key(hit) in backed or len(getattr(hit, "terms", ())) >= need]


def without_thin_keyword(hits: Sequence[H], *, backed: Collection[tuple[str, int]], asked: int, carried: Callable[[H], int], share: float = PUSH_SHARE, words: int = PUSH_WORDS) -> list[H]:
    """`hits` less each keyword hit carrying under `share` (or `words`) of the question's words and not `backed` by meaning.

    A `share` of 0 keeps everything, as the search tool and the bench have it."""
    if share <= 0 or asked <= 0:
        return list(hits)
    need = min(share * asked, words) - 1e-9
    return [hit for hit in hits if _key(hit) in backed or carried(hit) >= need]


def loose(hit: H, *, backed: Collection[tuple[str, int]], asked: int, carried: Callable[[H], int], rare: Callable[[H], int] | None = None) -> bool:
    """Whether a pushed `hit` is too loose to be about the question (its note is named instead).

    It must carry `RECALL_WORDS` of the question's words (or `PUSH_SHARE` up to `PUSH_WORDS` in a long
    message), one less when `backed`. A meaning-only claim is loose. An assistant line written after outside
    reading counts only its rare words; the owner's own lines count every word."""
    need = min(PUSH_WORDS, max(RECALL_WORDS, math.ceil(asked * PUSH_SHARE - 1e-9)), asked) - (1 if _key(hit) in backed else 0)
    count = rare if rare is not None and _restated(hit) else carried
    return count(hit) < max(1, need)


def changes_own(hit: H, handed: Sequence[H]) -> bool:
    """Is `hit` a doubtful line, newer than and about an `[own]` line among `handed`? Such a line is handed, not only named (`loose`): the turn sees what a page or a tool
    said against what the owner said, each labelled, and a model never answers from the page's version unknowingly."""
    if not _doubtful(hit) or not hit.day:
        return False
    return any(lineage_mod.of(own.source) == lineage_mod.OWN and own.day and own.day < hit.day and claimtext.related(own.text, hit.text)   # type: ignore[attr-defined]
               for own in handed)


def without_repeats(hits: Sequence[H]) -> list[H]:
    """`hits` less each one repeating a better-ranked claim (`claimtext.repeats`); a changed word, figure or "not" stays."""
    kept: list[H] = []
    for hit in hits:
        if not any(claimtext.repeats(held.text, hit.text) for held in kept):    # type: ignore[attr-defined]
            kept.append(hit)
    return kept


def admit(found: Sequence[tuple[H, float]], *, floor: float | None = None, spread: float | None = None, band: float | None = None) -> list[tuple[H, float]]:
    """The meaning arm's candidates (best first, with their cosines) that are let in: none unless the best clears `floor` and sits `spread` above the mean of the pool, then those at or over the floor."""
    floor, spread, band = VEC_FLOOR if floor is None else floor, VEC_SPREAD if spread is None else spread, VEC_BAND if band is None else band
    if not found:
        return []
    top, mean = found[0][1], sum(c for _, c in found) / len(found)
    if top < floor or top - mean < spread:
        return []
    return [(hit, c) for hit, c in found if c >= floor and c >= top - band]


def _key(hit: Candidate) -> tuple[str, int]:
    return hit.path, hit.line_no


def _wear(hit: Candidate, today: str | None) -> float:
    """The recency factor: 1 for any claim but a `fast` one."""
    if not hit.fast or not today or not hit.as_of:
        return 1.0
    try:
        age = (date.fromisoformat(today) - date.fromisoformat(hit.as_of[:10])).days
    except ValueError:
        return 1.0
    return FAST_FLOOR + (1 - FAST_FLOOR) * math.exp(-max(age, 0) / FAST_TAU_DAYS)


def _bonus(hit: Candidate, area: str | None, window: Window | None) -> float:
    """The lens, window and history bonuses a claim's fused score gets."""
    return ((SPACE_BONUS if area and hit.area == area else 0.0) + (WINDOW_BONUS if window and (window.holds(hit.day or hit.as_of) or window.named_in(hit.text)) else 0.0)
            + (HISTORY_BONUS if hit.successor else 0.0))


def fuse(keyword: Sequence[H], meaning: Sequence[tuple[H, float]], *, limit: int, area: str | None = None, today: str | None = None, window: Window | None = None) -> list[H]:
    """At most `limit` claims: RRF over both arms, the bonuses, `fast` wear, stale `fast` claims last, doubtful
    claims capped. `score` is the fused score, higher is better."""
    scored: dict[tuple[str, int], float] = {}
    made: dict[tuple[str, int], H] = {}
    for weight, arm in ((W_KEYWORD, list(keyword)), (W_MEANING, [hit for hit, _ in meaning])):
        for rank, hit in enumerate(arm, start=1):
            scored[_key(hit)] = scored.get(_key(hit), 0.0) + weight / (RRF_K + rank)
            made.setdefault(_key(hit), hit)
    for key, hit in made.items():
        scored[key] = (scored[key] + _bonus(hit, area, window)) * _wear(hit, today) * (OUTSIDE_FACTOR if _doubtful(hit) else 1.0)
    ordered = sorted(made.values(), key=lambda h: (h.stale, -scored[_key(h)], _doubtful(h), -h.line_no))
    return [replace(h, score=scored[_key(h)]) for h in cap_doubtful(ordered, limit)[:limit]]

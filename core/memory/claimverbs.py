"""The owner's verbs on claims, as a caller sees them: the Protocol, what it answers and what it refuses.

The verbs are not on `MemoryService` (`ports.py` holds its size cap). `InProcessMemoryService`
implements them (`tests/memory/test_claim_verbs.py` holds the two together), and the loop never
reaches them: it takes memory through the door alone (`tests/architecture/test_memory_door.py`).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from core.memory.domain.claimview import ClaimView

__all__ = ["ClaimVerbs", "Acted", "Remains", "ClaimGone", "NoRoom", "NotPinned", "IndexBehind"]


class ClaimGone(LookupError):
    """No live claim has this id."""


class NoRoom(Exception):  # noqa: N818
    """The head would pass its byte cap."""


class NotPinned(Exception):  # noqa: N818
    """The claim is live and is not a pin: only a pin can be unpinned."""


class IndexBehind(RuntimeError):
    """The claim index does not hold a note as it is on disk (a write's index pass failed), so no
    row of it can be trusted to be the claim on that line. `memory reindex` rebuilds the index."""


@dataclass(frozen=True)
class Acted:
    """What a verb did. `trace_id` is the trace its writes share, and None when it wrote nothing:
    there is then nothing to revert."""

    claim: ClaimView
    trace_id: str | None = None
    #: The claims a forget took with it, because they were built on the one forgotten.
    also: tuple[ClaimView, ...] = ()


@dataclass(frozen=True)
class Remains:
    """Where the owner's `phrases` still are after a forget: `held` is `(store, count)`, a count of None a store that could
    not be read; `untouched` are named and never read."""

    phrases: tuple[str, ...]
    held: tuple[tuple[str, int | None], ...]
    untouched: tuple[str, ...]


@runtime_checkable
class ClaimVerbs(Protocol):
    def create_claim(self, text: str, *, head: bool = False, day: bool = False, area: str = "",
                     person: str = "", trace_id: str) -> Acted: ...

    def edit_claim(self, claim_id: str, text: str, expect_sha256: str, *,
                   trace_id: str) -> Acted: ...

    def pin_claim(self, claim_id: str, *, trace_id: str) -> Acted: ...

    def unpin_claim(self, claim_id: str, *, trace_id: str) -> Acted: ...

    def forget_claim(self, claim_id: str, *, trace_id: str, why: str = "", origin: bool = False) -> Acted: ...

    def restore_claim(self, claim_ids: Sequence[str], *, trace_id: str, why: str, replace: str = "", origin: bool = False) -> Acted: ...

    def move_claim(self, claim_id: str, *, area: str = "", person: str = "",
                   trace_id: str) -> Acted: ...

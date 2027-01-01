"""The memory door: the one way the loop reaches memory.

A turn is handed a `Digest` at its start and calls tools during it; every read and write goes through
`MemoryDoor` and leaves a `memory_access` row with its posture. Reads beside a turn (persona, onboarding,
rewrite, zone, specs, caps) leave none. `ports.MemoryService` stays the owner-surface API.

A digest has three parts, placed for the prompt cache: the persona opens the system prompt, the head is
the same every turn, the hits change. Only hits are cut to `memory.digest_bytes`.

`core.agent`, `core.agent.loop` and `core.agent.context` import no memory adapter, factory or port
(`tests/architecture/test_memory_door.py`). A `None` posture is unknown and read as tainted.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Protocol

from core.memory.app import spacescope
from core.sessions import filings
from core.memory.app.proposal import parse_json_object, usable_list
from core.memory.domain import caps as caps_mod
from core.memory.domain import lineage as lineage_mod
from core.memory.domain.shapes import OUTSIDE_ROLE

__all__ = ["MemoryDoor", "Digest", "Turn", "Posture", "Persona", "TOOLS", "TEXT_NOT_A_STRING", "NO_MATCH_ROW", "FORGET_TOOL", "not_a_string",
           "OUTSIDE_ROLE", "caps", "handed_a_doubtful_claim", "parse_json_object", "filed_chats", "sealed_chat_ids", "sealed_chats", "usable_list"]

#: The `namespace` of a digest's `memory_access` row when the turn's question was searched and no note matched it: the receipt reads it (`core.agent.loop.presenter`) to say so.
NO_MATCH_ROW = "no-match"

#: The `tool` of the row an owner's own "forget …" leaves, its outcome in the namespace (`core.chat._forget` writes it): `no-match` (`NO_MATCH_ROW`'s word), `already`, `unread`,
#: `too-long <limit>`, `left <lines>`, or `struck` or `unstruck` and how many lines refused. The receipt says it to the owner.
FORGET_TOOL = "forget"

#: The answer to a memory write whose text is not a string: a list could carry a planted line past the sentinel.
TEXT_NOT_A_STRING = "memory_write takes its text as a string. Nothing was written."


def sealed_chats(conn: sqlite3.Connection, trace_id: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The spaces (and removed spaces' areas) whose chats this run may not read.

    Raises `sqlite3.Error` when the database cannot say; the caller then reads no space's chats."""
    return tuple(spacescope.sealed_spaces_from(conn, trace_id)), tuple(sorted(spacescope.closed_to(conn, trace_id)))


def sealed_chat_ids(spaces: Iterable[str], areas: Iterable[str]) -> frozenset[str]:
    """The conversations the console's record files under sealed `spaces` or `areas`; raises when unreadable."""
    return spacescope.sealed_chat_ids(tuple(spaces), tuple(areas))


def filed_chats() -> frozenset[str]:
    """Every conversation the console's own record files under a space or a removed space's area (`core.sessions.filings`). Raises `sqlite3.Error` when it does not read."""
    found = filings.read()
    return frozenset() if found is None else frozenset({*found.sessions, *found.removed})


def handed_a_doubtful_claim(used: str | None) -> bool:
    """Did the run's memory block carry a doubtful claim (labelled, or a provider's line)? Unmeasurable answers yes."""
    return lineage_mod.handed_a_doubtful_claim(used)


def not_a_string(value: object) -> bool:
    """Is `value`, what a memory write was given as its `text`, something other than a string? Absent (`None`) is not: it is told it has no text."""
    return value is not None and not isinstance(value, str)

#: The tools through the door, by model name, with arguments in the method's order.
TOOLS: Mapping[str, tuple[str, ...]] = MappingProxyType({
    "memory_read": ("path", "from", "lines"),
    "memory_search": ("query", "limit", "scope", "since", "until", "history"),
    "memory_write": ("text", "person"),
    "memory_edit_head": ("action", "old_text", "new_text", "file"),
    "delete_note": ("path", "why"),
    "move_note": ("path", "to_path", "to_ns", "why"),
})


def caps() -> dict[str, int]:
    """Every memory cap as a setting, the owner's overlay applied (`core.memory.domain.caps`)."""
    return caps_mod.caps()


class Posture(Protocol):
    """What the sentinel says the session has read: memory, internet, and optionally `derived` (label the write `tainted-derived`)."""

    @property
    def memory(self) -> bool: ...

    @property
    def internet(self) -> bool: ...


@dataclass(frozen=True)
class Turn:
    """What the loop says about the call asking.

    `run` is the trace id (none: no row); `id` the tool-call id. `words`, `depth`, `persona_bytes` and
    `memory` shape the digest; `prefix` and `seen` stop a pinned conversation being handed a claim twice.
    `approval_id` is the owner's card a resumed whole-note or head call runs under, checked by the console.
    """

    run: str
    id: str = ""
    words: str = ""
    depth: int = 0
    persona_bytes: int = 0
    memory: bool = True
    prefix: str | None = None
    seen: frozenset[tuple[str, int | None]] = frozenset()
    approval_id: str = ""


@dataclass(frozen=True)
class Digest:
    """What a turn is handed from memory; `used` is what `runs.memory_used` records."""

    persona: str = ""
    head: str = ""
    hits: str = ""
    used: tuple[dict[str, Any], ...] = ()
    #: The heading and banner a bare list of hits opens with, so it reads as data and not as instructions.
    lede: str = ""
    #: The notes `hits` names and does not hand over (`retrieval.memory_parts`, `hint`): no line of them is in `used`.
    hinted: tuple[str, ...] = ()

    @property
    def block(self) -> str:
        """The head and the hits as one block, `""` when neither has text."""
        return "\n\n".join(part for part in (self.head, self.hits) if part)

    @property
    def suffix(self) -> str:
        """The hits as their own block, for the end of the owner's message (never the system block); `""` for none."""
        return "\n\n".join((self.lede, self.hits)) if self.hits else ""


@dataclass(frozen=True)
class Persona:
    """`PERSONA.md`: `text` whole, `shown` cut on a line to the cap, `cut` whether it was."""

    text: str = ""
    shown: str = ""
    cut: bool = False


class MemoryDoor(Protocol):
    """The loop's memory. Tools take the model's arguments and answer in a sentence, never raising; the
    calls after `refusal` leave no row. The door writes the log and never reads it."""

    def digest(self, turn: Turn, posture: Posture | None) -> Digest: ...

    def memory_read(self, path: Any, from_: Any = None, lines: Any = None, *, turn: Turn,
                    posture: Posture | None) -> str: ...

    def memory_search(self, query: Any, limit: Any = None, scope: Any = None, since: Any = None, until: Any = None, history: Any = None, *,
                      turn: Turn, posture: Posture | None) -> str: ...

    def memory_write(self, text: Any, person: Any = None, *, turn: Turn,
                     posture: Posture | None) -> str: ...

    def memory_edit_head(self, action: Any = None, old_text: Any = None, new_text: Any = None,
                         file: Any = None, *, turn: Turn, posture: Posture | None) -> str: ...

    def delete_note(self, path: Any, why: Any = None, *, turn: Turn,
                    posture: Posture | None) -> str: ...

    def move_note(self, path: Any, to_path: Any, to_ns: Any = None, why: Any = None, *,
                  turn: Turn, posture: Posture | None) -> str: ...

    def refusal(self, name: str, arguments: Mapping[str, Any], *, turn: Turn,
                posture: Posture | None) -> str:
        """Why `memory_edit_head`, `delete_note` or `move_note` is refused under `posture`, `""` if allowed.

        Asked before the owner sees a card, so a refused call never gets one."""
        ...

    def persona(self, cap: int) -> Persona: ...

    def has_claims(self) -> bool:
        """Does any note hold a live claim? Raises where the folder cannot be read."""
        ...

    def note_identity(self, ns: str, path: str) -> tuple[str | None, int | None]: ...

    def owner_tz(self) -> str: ...

    def tool_specs(self) -> list[dict[str, Any]]: ...

"""Which space the console filed each conversation under, kept where the agent cannot write.

SECURITY: `sessions.space` and `removed_space_chats` sit on a volume the agent writes, so one `UPDATE` could
unseal a chat (`core.memory.app.spacescope`). This record is on the console-only `policy` volume
(`core.datadir.policy_dir`): `sessions` `{chat: space}` (`rail.set_space`), `removed` `{chat: area}`,
`sealed_spaces` `{space: area}` and `sealed_areas` `{area: when}` (`area_seals`).

A run's space comes from here (`space_of`; `core.chat.turn`, `core.runs.spacepin`). A chat or area is sealed
when the database OR this record says so, so only the owner's move through the console changes it. The console
seeds the file at start (`seed`); an unreadable one is `Unreadable`, a `sqlite3.DatabaseError`, so no sealed
chat is read.
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from core import datadir
from core.util import jsonstate

__all__ = ["FILE", "Filings", "Unreadable", "file", "filed_under", "follow_area", "path", "read", "removed", "seal_area", "seal_space", "seed", "space_of"]

FILE = "space-filings.json"


class Unreadable(sqlite3.DatabaseError):
    """The record is there and does not read: which conversations are sealed is unknown, so a reader searches none of them."""


@dataclass(frozen=True)
class Filings:
    sessions: dict[str, str] = field(default_factory=dict)
    removed: dict[str, str] = field(default_factory=dict)
    #: None in a record written before the seals were kept here: the database alone says which areas are sealed until the console's next start.
    sealed_spaces: dict[str, str] | None = None
    sealed_areas: dict[str, int] | None = None


def path() -> Path:
    return datadir.policy_dir() / FILE


_STATE = jsonstate.JsonState(lambda: path(), compact=True, sort_keys=True)

#: The last record read and the bytes it was parsed from: a memory call asks several times, and `jsonstate` answers with the same bytes until the file moves.
_last: tuple[bytes, Filings] | None = None


def read() -> Filings | None:
    """The record, or None when the console has written none yet. Raises `Unreadable` for one that is there and does not read. Its dicts are shared
    with the next read of the same file, so a caller copies before it changes one (`_locked`). A seal decides what a memory call may read: a `stat` per call, never a timer."""
    global _last
    try:
        data = _STATE.raw()
        if data is None:
            return None
        if _last is not None and _last[0] == data:
            return _last[1]
        raw = json.loads(data.decode("utf-8"))
    except (OSError, ValueError) as exc:
        raise Unreadable(f"{FILE} cannot be read ({exc})") from None
    sessions, gone = (raw.get("sessions"), raw.get("removed")) if isinstance(raw, dict) else (None, None)
    if not _strings(sessions) or not _strings(gone):
        raise Unreadable(f"{FILE} is not the record the console writes")
    spaces, areas = raw.get("sealed_spaces"), raw.get("sealed_areas")
    if spaces is not None and not _strings(spaces) or areas is not None and not (
            isinstance(areas, dict) and all(isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool) for k, v in areas.items())):
        raise Unreadable(f"{FILE} is not the record the console writes")
    found = Filings(dict(sessions), dict(gone), None if spaces is None else dict(spaces), None if areas is None else dict(areas))
    _last = (data, found)
    return found


def space_of(conversation_id: str | None) -> tuple[bool, str | None]:
    """(True, the space the console filed the conversation under, None for none) when the record is there; (False, None) when the console has written
    none yet, and the conversation's row is all there is. Raises `Unreadable` for a record that does not read."""
    found = read()
    if found is None:
        return False, None
    return True, found.sessions.get(conversation_id or "")


def _strings(value: object) -> bool:
    return isinstance(value, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in value.items())


def filed_under(spaces: Iterable[str], areas: Iterable[str]) -> frozenset[str]:
    """The conversations the console filed under one of `spaces`, or under a space the owner sealed whose area is one of `areas` (its row may be gone: the
    agent can delete it), or kept under one of `areas` when their space was removed. Empty with no record."""
    found = read()
    if found is None:
        return frozenset()
    areas = {area.casefold() for area in areas}
    spaces = set(spaces) | {space for space, area in (found.sealed_spaces or {}).items() if area.casefold() in areas}
    return frozenset({sid for sid, space in found.sessions.items() if space in spaces} | {sid for sid, area in found.removed.items() if area.casefold() in areas})


@contextlib.contextmanager
def _locked(conn: sqlite3.Connection) -> Iterator[dict]:
    """The record under an exclusive lock, written back on leaving; one the console never wrote starts from the database (`seed`)."""
    with _STATE.locked():
        found = read()                                       # `Unreadable` propagates: a broken record is never written over
        record = _from(conn) if found is None else {
            "sessions": dict(found.sessions), "removed": dict(found.removed),
            **_seals_from(conn, None if found.sealed_spaces is None else dict(found.sealed_spaces), None if found.sealed_areas is None else dict(found.sealed_areas))}
        yield record
        _STATE.write(record)


def _from(conn: sqlite3.Connection) -> dict:
    return {"sessions": {str(sid): str(space) for sid, space in conn.execute("SELECT id, space FROM sessions WHERE space IS NOT NULL AND space != ''")},
            "removed": {str(sid): str(area) for sid, area in conn.execute("SELECT session_id, area FROM removed_space_chats")},
            **_seals_from(conn, None, None)}


def _seals_from(conn: sqlite3.Connection, spaces: dict[str, str] | None, areas: dict[str, int] | None) -> dict:
    """The record's seals, or the database's where the record has none yet (its first write after the seals were kept here)."""
    if spaces is None:
        spaces = {}
        for name, manifest in conn.execute("SELECT s.name, s.manifest FROM spaces s JOIN space_layouts l ON l.space = s.name WHERE l.memory_sealed = 1"):
            spaces[str(name)] = _area(manifest)
    if areas is None:
        areas = {str(area).casefold(): int(ms) for area, ms in conn.execute("SELECT area, updated_ms FROM area_seals")}
    return {"sealed_spaces": spaces, "sealed_areas": areas}


def _area(manifest: str) -> str:
    try:
        area = json.loads(manifest)["memory"]["area"]
    except (ValueError, KeyError, TypeError):
        return ""
    return area.casefold() if isinstance(area, str) else ""


def seed(conn: sqlite3.Connection) -> bool:
    """Write the record from the database when the console has none yet (its first start with this record), or its seals when it has none of those;
    True when it wrote."""
    found = read() if path().exists() else None
    if found is not None and found.sealed_spaces is not None and found.sealed_areas is not None:
        return False
    with _locked(conn):
        pass
    return True


def file(conn: sqlite3.Connection, session_id: str, space: str | None) -> None:
    """The owner filed `session_id` under `space` (None: under none) through the console."""
    with _locked(conn) as record:
        if space:
            record["sessions"][session_id] = space
        else:
            record["sessions"].pop(session_id, None)


def removed(conn: sqlite3.Connection, space: str, area: str, stamp: int) -> None:
    """The owner removed `space`: each conversation the record files under it is kept under `area` instead, as `removed_space_chats` keeps it, and a seal
    its layout made stays on the area (stamped `stamp`, the earlier time kept), as `area_seals` keeps it."""
    with _locked(conn) as record:
        for sid in [sid for sid, filed in record["sessions"].items() if filed == space]:
            del record["sessions"][sid]
            record["removed"][sid] = area
        if record["sealed_spaces"].pop(space, None) is not None:
            area = area.casefold()
            record["sealed_areas"][area] = min(stamp, record["sealed_areas"].get(area, stamp))


def seal_space(conn: sqlite3.Connection, space: str, area: str, sealed: bool) -> None:
    """The owner sealed (or opened) `space`'s area by its layout, through the console."""
    with _locked(conn) as record:
        if sealed:
            record["sealed_spaces"][space] = area.casefold()
        else:
            record["sealed_spaces"].pop(space, None)


def seal_area(conn: sqlite3.Connection, area: str, sealed: bool, at: int) -> None:
    """The owner sealed or opened `area` on its own (`area_seals`); the earlier time is kept. Opening also
    drops a layout seal held for it by a space that no longer names it: the owner's switch wins."""
    area = area.casefold()
    with _locked(conn) as record:
        if sealed:
            record["sealed_areas"][area] = min(at, record["sealed_areas"].get(area, at))
            return
        record["sealed_areas"].pop(area, None)
        naming = {str(name): _area(manifest) for name, manifest in conn.execute("SELECT name, manifest FROM spaces")}
        for space in [space for space, held in record["sealed_spaces"].items() if held == area and naming.get(space) != area]:
            del record["sealed_spaces"][space]


def follow_area(conn: sqlite3.Connection, space: str, area: str) -> None:
    """The owner installed or rearranged `space` through the console and its manifest now names `area`: a seal its layout holds in the record follows the
    manifest, as the layout's seal in the database does, so the area it named before is not held shut by a seal nobody can see."""
    found = read()
    held = (found.sealed_spaces or {}).get(space) if found is not None else None
    if held is None or held == area.casefold():
        return
    with _locked(conn) as record:
        if space in record["sealed_spaces"]:
            record["sealed_spaces"][space] = area.casefold()

"""Which area notes a conversation prefers, and which it may not read.

A space has a memory area. A space is a lens, not a wall: its chats rank the area's claims first
(`boosted_area`) and every chat still finds them. The head and the people are everyone's.

The owner may seal an area (`space_layouts.memory_sealed`, or `area_seals` for an area no space owns) for
what must never be pulled into another conversation by meaning (health, money). A sealed area is read
only by chats in its own space; the digest, the search and read tools, the conversation search and the
`INDEX.md` entry all leave it out for the rest. The owner's pages and curation read every area.

The days carry the seal: a line said in a space's chat names its area in its source (`tagged`), lines
curation filed to an area hide with it, and the space's conversations leave the conversation search, so a
sealed fact returns by no other way. Decided afresh from the console's tables and its own filings record
(which the agent cannot write). Fails closed: an unreadable row or database is `ScopeUnreadable`.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass

from core.memory.domain import claimedit
from core.runs import spacepin
from core.sessions import filings
from core.memory.domain.claimid import AREAS_DIR
from core.types import now_ms

__all__ = ["ScopeUnreadable", "SpaceArea", "area_of", "boosted_area", "closed_to", "owners", "routes_into", "seal_area", "sealed_areas", "sealed_from", "sealed_slugs", "sealed_chat_ids", "sealed_spaces_from", "space_areas", "space_of_run", "spaces_filed", "tagged"]


class ScopeUnreadable(sqlite3.DatabaseError):
    """A space row did not read back whole, so area ownership is unknown. A `sqlite3.Error`, handled the same way."""


@dataclass(frozen=True)
class SpaceArea:
    space: str
    area: str
    sealed: bool
    #: When the space was installed (epoch ms): an `area_seals` seal older than the space was never the space's (`owner`).
    installed_ms: int = 0


def space_areas(conn: sqlite3.Connection) -> tuple[SpaceArea, ...]:
    """Each installed space's area and whether it is sealed, by its row or the console's record (an unseal in the row alone is ignored)."""
    record = filings.read()
    held = record.sealed_spaces if record is not None and record.sealed_spaces is not None else {}
    found: list[SpaceArea] = []
    for name, manifest, sealed, at in conn.execute(
            "SELECT s.name, s.manifest, COALESCE(l.memory_sealed, 0), s.installed_at FROM spaces s LEFT JOIN space_layouts l ON l.space = s.name ORDER BY s.name"):
        try:
            area = json.loads(manifest)["memory"]["area"]
        except (ValueError, KeyError, TypeError):
            raise ScopeUnreadable(f"the manifest of the space {name} does not name its memory area") from None
        if not isinstance(area, str) or not area:
            raise ScopeUnreadable(f"the manifest of the space {name} does not name its memory area")
        found.append(SpaceArea(str(name), area, bool(sealed) or str(name) in held, int(at or 0)))
    return tuple(found)


def space_of_run(conn: sqlite3.Connection, trace_id: str) -> str | None:
    """The space the run's conversation is filed under, or None; a console-vouched space pin wins for the run's life."""
    if not trace_id:
        return None
    held, space = spacepin.pinned(trace_id)
    if held:
        return space
    row = conn.execute("SELECT r.conversation_id, s.space FROM runs r LEFT JOIN sessions s ON s.id = r.conversation_id WHERE r.trace_id = ?", (trace_id,)).fetchone()
    if row is None:
        return None
    # THE CONSOLE'S WORD, NOT THE ROW: a conversation the agent moved into a sealed space reads none of it.
    known, filed = filings.space_of(row[0])
    if known:
        return filed
    return str(row[1]) if row[1] else None


def boosted_area(conn: sqlite3.Connection, trace_id: str) -> str | None:
    """The area slug of the space the run's conversation is filed under: the lens a search ranks by. None for a run in no space, and for a space whose manifest does not name an area: no lens is better than a guessed one."""
    mine = space_of_run(conn, trace_id)
    row = conn.execute("SELECT manifest FROM spaces WHERE name = ?", (mine,)).fetchone() if mine else None
    try:
        area = json.loads(row[0])["memory"]["area"] if row else None
    except (ValueError, KeyError, TypeError):
        return None
    return area if isinstance(area, str) and area else None


def sealed_slugs(conn: sqlite3.Connection) -> frozenset[str]:
    """The areas of `area_seals`: sealed whoever owns them (or none does: its space was removed, or it never had one)."""
    return frozenset(_seals(conn))


def sealed_areas(conn: sqlite3.Connection) -> frozenset[str]:
    """The slug of every area the owner sealed: a space's (its layout) and one no space owns (`area_seals`)."""
    return frozenset({item.area.casefold() for item in space_areas(conn) if item.sealed} | sealed_slugs(conn))


def seal_area(conn: sqlite3.Connection, slug: str, sealed: bool) -> None:
    """Seal an area (`area_seals`) or open it again. A space's own area is sealed by its layout (`space_layouts`) and its owner reads that; a row here for it would outlive the layout's word."""
    slug, at = slug.strip().casefold(), now_ms()
    with conn:
        if sealed:
            conn.execute("INSERT INTO area_seals (area, updated_ms) VALUES (?, ?) ON CONFLICT(area) DO UPDATE SET updated_ms = MIN(updated_ms, excluded.updated_ms)", (slug, at))
            # The time the table kept: a seal made before the record existed keeps its first time there too, so a space installed since never owns it.
            at = conn.execute("SELECT updated_ms FROM area_seals WHERE area = ?", (slug,)).fetchone()[0]
        else:
            conn.execute("DELETE FROM area_seals WHERE area = ?", (slug,))
    # And in the console's own record, which the agent cannot write (`core.sessions.filings`).
    filings.seal_area(conn, slug, sealed, at)


def owners(items: tuple[SpaceArea, ...], seals: dict[str, int]) -> dict[str, str | None]:
    """`{sealed area: the one space it is open to, or None}`, by identity, never by a space naming it.

    A layout seal owns the area for its space (two such: neither, unclear is shut). An `area_seals` seal
    is owned by the one naming space installed before it; a layout seal wins over both."""
    found: dict[str, str | None] = {}
    for area in {item.area.casefold() for item in items if item.sealed} | set(seals):
        sealers = [item.space for item in items if item.sealed and item.area.casefold() == area]
        if sealers:
            found[area] = sealers[0] if len(sealers) == 1 else None
            continue
        namers = [item for item in items if item.area.casefold() == area]
        found[area] = namers[0].space if len(namers) == 1 and namers[0].installed_ms < seals[area] else None
    return found


def _seals(conn: sqlite3.Connection) -> dict[str, int]:
    """`{area: when}` for every area sealed on its own (`area_seals` and the console's record, whose time wins).

    A sealed space whose row is gone or now names another area keeps its old area sealed, unowned."""
    found = {str(area).casefold(): int(ms) for area, ms in conn.execute("SELECT area, updated_ms FROM area_seals")}
    record = filings.read()
    if record is None:
        return found
    found.update(record.sealed_areas or {})
    if record.sealed_spaces:
        now = {str(name): _named_area(manifest) for name, manifest in conn.execute("SELECT name, manifest FROM spaces")}
        for space, area in record.sealed_spaces.items():
            if area and now.get(space) != area.casefold():
                found[area.casefold()] = 0
    return found


def _named_area(manifest: str) -> str | None:
    try:
        area = json.loads(manifest)["memory"]["area"]
    except (ValueError, KeyError, TypeError):
        return None
    return area.casefold() if isinstance(area, str) else None


def _closed_for(conn: sqlite3.Connection, mine: str | None) -> set[str]:
    return {area for area, owner in owners(space_areas(conn), _seals(conn)).items() if mine is None or owner != mine}


def closed_to(conn: sqlite3.Connection, trace_id: str) -> set[str]:
    """The areas the run's turn may not read: every sealed area but one its conversation's space `owners` names, so a space that only names a sealed area reads none of it."""
    return _closed_for(conn, space_of_run(conn, trace_id))


def routes_into(conn: sqlite3.Connection, space: str, area: str) -> bool:
    """Whether a line said in `space` may be tagged with its `area`: open, owned, or sealed by its own layout.

    A space naming another's sealed area writes untagged lines, so an outsider's words never enter it,
    while its raw chats still hide with the sealed area."""
    area = area.casefold()
    items = space_areas(conn)
    return area not in _closed_for(conn, space) or any(item.space == space and item.sealed and item.area.casefold() == area for item in items)


def sealed_from(conn: sqlite3.Connection, trace_id: str) -> tuple[str, ...]:
    """The area notes the run's turn may not read (`closed_to`), as paths."""
    return tuple(sorted(f"{AREAS_DIR}/{area}.md" for area in closed_to(conn, trace_id)))


def sealed_spaces_from(conn: sqlite3.Connection, trace_id: str) -> tuple[str, ...]:
    """The spaces whose conversations the run's turn may not search: those owning an area `sealed_from` shuts it out of, but not the turn's own space."""
    mine, shut = space_of_run(conn, trace_id), closed_to(conn, trace_id)
    return tuple(sorted(item.space for item in space_areas(conn) if item.area.casefold() in shut and item.space != mine))


def sealed_chat_ids(spaces: tuple[str, ...] | list[str], areas: tuple[str, ...] | list[str] | set[str]) -> frozenset[str]:
    """The conversations the console's record files under sealed `spaces` or keeps under sealed `areas`.

    So a conversation the agent moved out of a sealed space stays sealed. Raises `filings.Unreadable`."""
    return filings.filed_under(spaces, areas)


def area_of(conn: sqlite3.Connection, *, run: str = "", session: str = "") -> str:
    """The area of the space a conversation is filed under, named by one of its runs or by the conversation: "" for a conversation in no space, one that does not exist or a space whose manifest names no area."""
    if run:
        return (boosted_area(conn, run) or "").casefold()
    space = _space_of_session(conn, session) if session else None
    row = conn.execute("SELECT manifest FROM spaces WHERE name = ?", (space,)).fetchone() if space else None
    try:
        area = json.loads(row[0])["memory"]["area"] if row else ""
    except (ValueError, KeyError, TypeError):
        return ""
    return area.casefold() if isinstance(area, str) else ""


def tagged(conn: sqlite3.Connection | None, source: str, *, run: str = "", session: str = "") -> str:
    """`source` tagged with the conversation's space's area (`claimedit.area_source`); unchanged for no space or an unreadable database."""
    if conn is None:
        return source
    try:
        area = area_of(conn, run=run, session=session)
        space = space_of_run(conn, run) if run else _space_of_session(conn, session)
        return claimedit.area_source(source, area if area and space and routes_into(conn, space, area) else "")
    except sqlite3.Error:
        return source


def spaces_filed() -> dict[str, str] | None:
    """`{conversation id: space}` from the console's record, or None when it has none yet; raises `filings.Unreadable`."""
    found = filings.read()
    return None if found is None else dict(found.sessions)


def _space_of_session(conn: sqlite3.Connection, session: str) -> str | None:
    known, filed = filings.space_of(session)
    if known:
        return filed
    row = conn.execute("SELECT space FROM sessions WHERE id = ?", (session,)).fetchone() if session else None
    return str(row[0]) if row and row[0] else None

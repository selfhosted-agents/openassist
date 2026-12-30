"""A chat's reach (`core.spaces.domain.reach`) as `openassist.db` holds it: each space's plugins and title,
and the plugins set for every chat (`plugin_everywhere`, migration 164). `read` is the one reader;
`SqliteEverywhere` is the owner's switch."""

from __future__ import annotations

import contextlib
import json
import sqlite3
from collections.abc import Callable

from core.spaces.domain.reach import Reach, reach_of
from core.spaces.ports import StoreError
from core.types import now_ms

__all__ = ["SqliteEverywhere", "read"]


def read(conn: sqlite3.Connection, space: str | None) -> Reach:
    """The reach of a chat in `space`, on the caller's open connection. `StoreError` when the spaces cannot be
    read or a manifest's plugins are misshapen: a caller then offers none rather than guess."""
    try:
        rows = conn.execute("SELECT s.name, s.manifest, l.title FROM spaces s LEFT JOIN space_layouts l ON l.space = s.name").fetchall()
    except sqlite3.Error as exc:
        raise StoreError(f"the spaces could not be read ({exc})") from None
    try:
        marks = [str(row[0]) for row in conn.execute("SELECT source FROM plugin_everywhere")]
    except sqlite3.OperationalError:
        marks = []
    return reach_of(space, [_space(str(name), manifest, title) for name, manifest, title in rows], marks)


def _space(name: str, manifest: object, title: object) -> tuple[str, str, list[str]]:
    try:
        held = json.loads(str(manifest))
        plugins = held.get("plugins", [])
    except (ValueError, AttributeError):
        raise StoreError(f"the space {name} does not read back") from None
    if not isinstance(plugins, list) or not all(isinstance(source, str) for source in plugins):
        raise StoreError(f"the space {name} names its connectors in a shape no parse writes")
    said = title if isinstance(title, str) and title else held.get("title")
    return name, said if isinstance(said, str) else name, plugins


class SqliteEverywhere:
    """The plugins the owner set for every chat, by source."""

    def __init__(self, connect: Callable[[], sqlite3.Connection]) -> None:
        self._connect = connect

    def mark(self, source: str, on: bool) -> None:
        """Set `source` for every chat, or back to its spaces' chats alone. `StoreError` if it cannot be written."""
        try:
            with contextlib.closing(self._connect()) as conn, conn:
                if on:
                    conn.execute("INSERT INTO plugin_everywhere (source, updated_ms) VALUES (?, ?) ON CONFLICT(source) DO UPDATE SET updated_ms = excluded.updated_ms",
                                 (source, now_ms()))
                else:
                    conn.execute("DELETE FROM plugin_everywhere WHERE source = ?", (source,))
        except sqlite3.Error as exc:
            raise StoreError(f"where the connector works could not be written ({exc})") from None

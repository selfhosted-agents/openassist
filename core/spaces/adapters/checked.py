"""The checked list's spaces: `config/plugins/checked/_spaces.json` (`docs/specs/spaces.md`), each
vouched for.

Plugin names are read only to refuse a name both lists hold, since `checked:<name>` must name one thing.
Shipped in the image, never written at run time. A missing, unreadable or partial list is `StoreError`, never
empty; a refusal names the defect, never a value.
"""

from __future__ import annotations

from pathlib import Path

from core.workload import catalog
from core.spaces.domain.manifest import Entry, parse_entry
from core.spaces.ports import StoreError

__all__ = ["load", "path"]


def path() -> Path:
    """The catalog's directory."""
    return catalog.directory()


def load(directory: Path | None = None) -> dict[str, Entry]:
    """Every space of the list by name; none when the catalog has no `_spaces.json`."""
    try:
        body = catalog.read(directory or path())
        rows = body["spaces"]
        found = {entry.name: entry for entry in map(parse_entry, rows)}
        if len(found) != len(rows):
            raise ValueError("checked list: each space is listed once")
        named = body.get("plugins", [])
        if not isinstance(named, list) or not all(isinstance(row, dict) and isinstance(row.get("name"), str) for row in named):
            raise ValueError("checked list: plugins is a list of named plugins")
        plugins = {row["name"] for row in named}
        if clash := sorted(found.keys() & plugins):
            raise ValueError(f"checked list: {clash[0]} is both a connector and a space")
    except (OSError, ValueError, RecursionError) as exc:
        raise StoreError(f"the checked spaces could not be read ({exc if isinstance(exc, ValueError) else type(exc).__name__})") from None
    return found

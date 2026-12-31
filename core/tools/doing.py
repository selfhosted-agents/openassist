"""What a tool is doing, in the owner's words: the verb the mark and the chat's live line say while it runs (`docs/specs/feel.md`).

RESOLVED HERE, NEVER STORED. A connector of the checked list says it by tool (`verbs` on its entry, reviewed text); any other connector, and a checked one with no verb for the tool, is "Using
<its title>"; a built-in has none, since the page words its own (`BUILTINS` in the browser). The checked list vouches for the words, so a connector the owner added from anywhere else never borrows them,
whatever name it was given.
"""

from __future__ import annotations

import functools
from pathlib import Path

from core.plugins.adapters import checked, policystore
from core.plugins.domain import origin
from core.plugins.ports import StoreError
from core.rooms.domain.ticket import plugin_of, wire_name
from core.types import plugin_title

__all__ = ["doing"]


@functools.lru_cache(maxsize=2)
def _listed(directory: Path, stamp: tuple) -> dict[str, dict[str, str]]:
    """The verbs of each checked connector, by tool; `stamp` is the list's files as they are, so an edit to one is read at the next call. A list that cannot be read gives none."""
    try:
        return {name: dict(found.entry.verbs) for name, found in checked.load(directory).items() if found.entry.verbs}
    except StoreError:
        return {}


def doing(wire: str) -> str | None:
    """The verb for a tool's wire name, or None for a built-in."""
    plugin = plugin_of(wire)
    if plugin is None:
        return None
    spec = policystore.files().spec(plugin)
    if spec is not None and origin.recorded(spec.origin, plugin).checked:
        directory = checked.path()
        stamp = tuple(sorted((file.name, file.stat().st_mtime_ns) for file in directory.glob("*.json")))
        for tool, verb in _listed(directory, stamp).get(plugin, {}).items():
            if wire_name(plugin, tool) == wire:
                return verb
    return f"Using {plugin_title(plugin)}"

"""What a tool is doing, in the owner's words: the verb the mark and the chat's live line say while it runs (`docs/specs/feel.md`).

RESOLVED HERE, NEVER STORED. A connector of the checked list says it by tool (`verbs` on its entry, reviewed text); any other connector, and a checked one with no verb for the tool, is "Using
<its title>"; a built-in has none, since the page words its own (`BUILTINS` in the browser). The checked list vouches for the words, so a connector the owner added from anywhere else never borrows them,
whatever name it was given.
"""

from __future__ import annotations

import functools
import logging
from pathlib import Path

from core.plugins.adapters import checked, policystore
from core.plugins.domain import origin
from core.plugins.ports import StoreError
from core.rooms.domain.ticket import plugin_of, wire_name
from core.types import plugin_title

__all__ = ["doing"]

log = logging.getLogger(__name__)


def _stamp(*files: Path) -> tuple:
    """Each file's modified time and size as it is, or None for one that is not there: a cache key that changes when the file does."""
    stamps = []
    for file in files:
        try:
            found = file.stat()
        except OSError:
            stamps.append(None)
        else:
            stamps.append((found.st_mtime_ns, found.st_size))
    return tuple(stamps)


@functools.lru_cache(maxsize=64)
def _said(plugin: str, spec: Path, directory: Path, stamp: tuple) -> dict[str, str]:
    """The verb of each tool of a checked connector, by wire name; none for one the owner added from anywhere else. `stamp` is the spec's and the list's files as they are, so an edit to one is read at the next call."""
    found = policystore.files().spec(plugin)
    if found is None or not origin.recorded(found.origin, plugin).checked:
        return {}
    try:
        listed = checked.load(directory).get(plugin)
    except StoreError:      # a list that cannot be read says none
        return {}
    return {wire_name(plugin, tool): verb for tool, verb in listed.entry.verbs} if listed else {}


def doing(wire: str) -> str | None:
    """The verb for a tool's wire name, or None for a built-in. Words for display never break a turn: whatever goes wrong reading them says "Using <title>"."""
    plugin = plugin_of(wire)
    if plugin is None:
        return None
    try:
        spec, directory = policystore.files().root / plugin / "spec.json", checked.path()
        said = _said(plugin, spec, directory, _stamp(spec, *sorted(directory.glob("*.json"))))
    except Exception:  # noqa: BLE001 -- display text only; the turn and the trace read go on
        log.warning("the verb of %s was not read", wire, exc_info=True)
        said = {}
    return said.get(wire, f"Using {plugin_title(plugin)}")

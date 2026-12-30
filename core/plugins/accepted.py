"""What hostd reads of the plugin store, the only module of this package it imports beside `domain` and `ports`.

A room start is judged against the rooms the accepted spec, the checked entry and a staged source make; a typed
secret is bound to its install origin and lent only to its declaring plugin. Read only.
"""

from __future__ import annotations

from core.plugins.adapters import checked, pending, policystore
from core.plugins.app.roomspec import PluginRoom, install_room, stored_room
from core.plugins.domain.block import Listed
from core.plugins.domain.canonical import SpecError
from core.plugins.domain.origin import recorded
from core.plugins.ports import StoreError

__all__ = ["Made", "PluginRoom", "declared_by", "origin_of", "rooms_of"]

#: A room a source makes for the plugin, or none and why.
Made = tuple[PluginRoom | None, str]


def _installed(plugin: str) -> Made | None:
    """The plugin's room, or `None` when absent; an off plugin is present and starts nothing."""
    if plugin not in policystore.files().names():
        return None
    held = policystore.files().read(plugin)
    if held is None:
        return None, f"{plugin} is off: its files in the connector store are missing, torn or not from one install"
    try:
        return stored_room(held.spec, held.tools, held.settings), ""
    except SpecError as exc:
        return None, str(exc)


def _listed(listed: Listed) -> Made:
    """The install room of a plugin on the checked list, or of the source the console staged for it (`pending.py`): one derivation."""
    try:
        return install_room(listed.entry, listed.source_digest), ""
    except SpecError as exc:
        return None, str(exc)


def rooms_of(plugin: str) -> tuple[list[Made], str]:
    """Every room the store, checked list and staged source make for `plugin`, each with why it is none, and any
    list-read error; an unreadable list admits no install room."""
    try:
        listed, unreadable = checked.load().get(plugin), ""
    except StoreError as exc:
        listed, unreadable = None, str(exc)
    staged = pending.read(plugin)         # the broker is the narrower door: it reads one source, the staged one before the list's
    found = [made for made in (_installed(plugin), _listed(listed) if listed else None, _listed(staged) if staged else None)
             if made is not None]
    return found, unreadable


def origin_of(plugin: str) -> str:
    """The source `plugin` was installed from, per its sealed spec; empty when there is none."""
    spec = policystore.files().spec(plugin)
    return recorded(spec.origin, plugin).text if spec is not None else ""


def declared_by(name: str) -> tuple[str, ...]:
    """The installed plugins whose specs declare a secret called `name`."""
    return tuple(policystore.files().declared_by(name))

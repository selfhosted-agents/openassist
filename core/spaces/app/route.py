"""The space-only install route: a `checked:` source that is a space, installed through the plugins' one card.

`SpaceInstalls` is `core.plugins.ports.SpaceRoute`: it builds the card and keeps the space on the owner's tap;
a space brings no host, secret, folder or code. Keeping rebuilds the card from the list as it is now and
refuses unless it is the card shown, and the name must still be free.

A template draft (`app/draft.py`) is a list entry until its card is taken; its card is rebuilt from the draft
and the template, so a changed template refuses the tap.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Collection, Mapping
from typing import Any

from core.plugins.ports import SpaceRefused
from core.plugins.ports import StoreError as PluginsStoreError
from core.spaces.app.draft import RESERVED
from core.spaces.domain import packaged
from core.spaces.domain.manifest import Entry, Space, parse
from core.spaces.domain.templates import area_of, instance
from core.spaces.ports import Drafts, Spaces, StoreError, Templates
from core.types import now_ms
from core.util.fingerprint import sha256_hex

__all__ = ["DRAFT_MS", "GRANTS", "LOOKS", "SpaceInstalls", "can", "card", "plain"]

#: A draft that has waited this long for its card is not asked after: a day.
DRAFT_MS = 86_400_000

#: A space is not scored, so its tier is fixed.
TIER, TIER_REASON = "low", "a space brings no host, secret, folder or code of its own, so nothing is scored"
#: A packaged space is not scored: no tier gates a space, so its card claims none and names all it arranges.
PACKAGE_TIER_REASON = "nobody reviewed this package; a space brings no host, secret, folder or code of its own, so nothing is scored"
CANT = ("install or change a connector", "call a connector tool other than one marked as a read and set to Allow", "hold a password or key, or reach the internet on its own", "run code")


#: Every space field is in `GRANTS` (a `can` line, worded from the manifest the tap writes) or `LOOKS`;
#: `tests/spaces/test_card_grants.py` fails on a field that is neither.
GRANTS = ("area", "files", "watch", "plugins", "blocks", "asks")
LOOKS = ("name", "title", "icon", "hue", "template")


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def can(space: Space, *, area: bool = False) -> list[str]:
    """What a space is granted when kept, one line per `GRANTS` field, templated from its fields so what is
    shown is what the written manifest does. `area` names the area."""
    # A template's area is derived from the title, so its card says it has one and the signed text names it.
    lines = [f"keep its notes in a new area of memory of its own, {space.area}" if area else "keep its notes in an area of memory of its own"]
    if space.files:
        lines.append(f"index the files in the folders you give the connector {space.files}, so its page and chats can search them")
    if space.blocks:
        lines.append(f"show {_count(len(space.blocks), 'widget', 'widgets')} on its page")
        if links := [block.app.open for block in space.blocks if block.app is not None]:
            lines.append(f"link from its page to {', '.join(links)}; your browser opens a link, the space reaches nothing")
    if space.watch:
        lines.append(f"check {_count(len(space.watch), 'read', 'reads')} of your installed connectors on a schedule; "
                     "only tools marked as reads and set to Allow run")
    if space.plugins:
        lines.append(f"suggest {_count(len(space.plugins), 'connector', 'connectors')}; each asks you on its own card before it installs")
    if space.asks:
        lines.append(f"offer {_count(len(space.asks), 'quick question', 'quick questions')}")
    return lines


def plain(space: Space) -> bool:
    """A space that shows, runs, reads and installs nothing is made from a name and a button with no card
    (`SpaceInstalls.make`). Any widget, or `files` (`fileindex.plugins_of`), takes the card."""
    return not space.plugins and not space.watch and not space.blocks and not space.files


def card(entry: Entry, source: str = "") -> dict[str, Any]:
    """`preview.plugin` of a space's `PLUGIN:install` approval, ending in the digest of the manifest it
    writes. A packaged space (`source`) is unreviewed and its card names its area."""
    manifest = entry.space.to_dict()
    digest = sha256_hex(json.dumps(manifest, sort_keys=True, separators=(",", ":")))
    reason = PACKAGE_TIER_REASON if source else TIER_REASON
    return {"name": entry.name, "version": "", "source": source or f"checked:{entry.name}", "publisher": "other" if source else "checked",
            "image": {"kind": "none", "ref": ""}, "tier": TIER, "tier_reason": reason, "tier_rule": "space", "inferred": [], "hosts": [], "services": [], "secrets": [],
            "capabilities": {"memory": "none", "files": []}, "files": [], "tools": [], "skills": [], "can": can(entry.space, area=bool(source)), "cant": list(CANT), "unadmitted": [], "spec_digest": digest, "space": manifest}


class SpaceInstalls:
    """`listed` is the checked list, `store` the installed spaces, `plugins` the installed plugin names;
    `drafts` and `templates` add drafts. `held_areas` are sealed, `noted_areas` hold notes: a template's space
    may take back an unsealed area, a package's never."""

    def __init__(self, listed: Callable[[], Mapping[str, Entry]], store: Spaces, plugins: Callable[[], Collection[str]],
                 drafts: Drafts | None = None, templates: Templates | None = None, clock: Callable[[], int] = now_ms,
                 held_areas: Callable[[], Collection[str]] = lambda: (), noted_areas: Callable[[], Collection[str]] = lambda: (),
                 configured_areas: Callable[[], Collection[str]] = lambda: ()) -> None:
        self._listed, self._store, self._plugins = listed, store, plugins
        self._drafts, self._templates, self._clock, self._held, self._noted = drafts, templates, clock, held_areas, noted_areas
        self._configured = configured_areas

    def _entries(self) -> Mapping[str, Entry]:
        try:
            found = dict(self._listed())
            if self._drafts is not None and self._templates is not None:
                made = self._templates.all()
                wanted = [d for d in self._drafts.live(self._clock() - DRAFT_MS) if d.name not in found and d.template in made]
                if wanted:
                    # A sealed area stays sealed when its space goes, so a new space never gets it. Read only
                    # when a space is about to be made; unreadable seals are a `StoreError`, never "none".
                    areas = {item.space.area for item in self._store.installed()} | set(self._held())
                for draft in wanted:
                    template = made[draft.template]
                    try:
                        area = area_of(draft.name, areas, template.space.area)
                        found[draft.name] = Entry(draft.name, instance(template, draft.name, draft.title, area))
                    except ValueError:
                        continue
                    areas.add(area)
            return found
        except StoreError as exc:
            raise PluginsStoreError(str(exc)) from None

    def names(self) -> Collection[str]:
        return self._entries().keys()

    def _checked(self, name: str) -> tuple[Entry, dict[str, Any]]:
        """The entry of the list as it is now and the card it makes, once the name is free."""
        entry = self._entries().get(name)
        if entry is None:
            raise SpaceRefused(f"{name} is not a space of the checked list.")
        if name in RESERVED:
            raise SpaceRefused(f"{name} is the name of a page of the spaces, so no space is installed under it.")
        if name in self._plugins():
            raise SpaceRefused(f"{name} is the name of an installed connector, so no space is installed under it.")
        try:
            kept = {item.space.name for item in self._store.installed()}
        except StoreError as exc:
            raise SpaceRefused(f"The installed spaces could not be read ({exc}), so nothing was installed.") from None
        if name in kept:
            raise SpaceRefused(f"The space {name} is already installed, so this card changed nothing.")
        self._own_area(entry.space)
        return entry, card(entry)

    def _own_area(self, space: Space) -> None:
        """The checked list's area rule: the area must be new (not held by a space, sealed, holding notes or
        configured), or the space's chats would read what is there. A draft may take back an unsealed area
        that holds notes or is configured. Unreadable areas refuse."""
        try:
            drafted = space.name not in self._listed()
            areas = {*(item.space.area for item in self._store.installed()), *self._held(), *(() if drafted else (*self._noted(), *self._configured()))}
        except (StoreError, PluginsStoreError) as exc:
            raise SpaceRefused(f"The installed spaces or the memory areas could not be read ({exc}), so nothing was installed.") from None
        if space.area.casefold() in {area.casefold() for area in areas}:
            raise SpaceRefused(f"{space.name} asks for the memory area {space.area}, which already exists, so it was not installed: a space of the checked "
                               "list keeps its notes in an area of its own.")

    def card(self, name: str) -> dict[str, Any]:
        return self._checked(name)[1]

    def _free(self, space: Space) -> None:
        """A package's space takes no page, installed or listed name; says nothing `packaged.refusals` names;
        and keeps notes in a new area (not held, sealed, holding notes or configured), so it never opens a
        sealed area or files its chats under the owner's notes."""
        name = space.name
        if name in RESERVED:
            raise SpaceRefused(f"{name} is the name of a page of the spaces, so no space is installed under it.")
        if name in self._plugins():
            raise SpaceRefused(f"{name} is the name of an installed connector, so no space is installed under it.")
        if refused := packaged.refusals(space):
            raise SpaceRefused(f"{name}'s space.json: {refused[0][0]} {refused[0][1]}, so nothing was installed.")
        try:
            listed = self._entries()
            installed = self._store.installed()
            areas = {*(item.space.area for item in installed), *(entry.space.area for entry in listed.values()), *self._held(), *self._noted(),
                     *self._configured()}
        except (StoreError, PluginsStoreError) as exc:
            raise SpaceRefused(f"The installed spaces or the memory areas could not be read ({exc}), so nothing was installed.") from None
        if name in listed:
            raise SpaceRefused(f"{name} is the name of a space of the checked list, so this package's space is not installed under it.")
        if name in {item.space.name for item in installed}:
            raise SpaceRefused(f"The space {name} is already installed, so this card changed nothing.")
        if space.area.casefold() in {area.casefold() for area in areas}:
            raise SpaceRefused(f"{name} asks for the memory area {space.area}, which already exists, so it was not installed: a package's space keeps "
                               "its notes in an area of its own.")

    def parse(self, raw: object) -> Space:
        return parse(raw)

    def offered(self, space: Space, source: str) -> dict[str, Any]:
        self._free(space)
        return card(Entry(space.name, space), source)

    def take(self, space: Space, source: str, shown: Mapping[str, Any]) -> None:
        if self.offered(space, source) != dict(shown):
            raise SpaceRefused(f"The card in the queue is not the card of {space.name}'s space, so nothing was installed. Add it again.")
        try:
            self._store.save(space, source)
        except StoreError as exc:
            raise PluginsStoreError(str(exc)) from None

    def make(self, name: str) -> bool:
        """Keep the drafted space `name` now, with no card, when it is `plain`; False, and nothing written, for one that is not, which waits on its card.
        It is held to every rule the card's tap is (`_checked`, `keep`): a free name, and an area of its own that no installed space holds and the owner never sealed."""
        entry, shown = self._checked(name)
        if not plain(entry.space):
            return False
        self.keep(name, shown)
        return True

    def keep(self, name: str, shown: Mapping[str, Any]) -> None:
        entry, now = self._checked(name)
        if now != dict(shown):
            raise SpaceRefused(f"The checked list changed since this card was filed, so {name} is not what it showed. Add it again.")
        try:
            self._store.save(entry.space, f"checked:{name}")
            if self._drafts is not None:
                self._drafts.drop(name)
        except StoreError as exc:
            raise PluginsStoreError(str(exc)) from None

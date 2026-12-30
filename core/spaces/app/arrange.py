"""`PUT /spaces/{name}/blocks`, `PUT /spaces/{name}/plugins`, `GET /spaces/{name}/blocks/catalog`: Customize.

A body names one change: `{"add"|"remove": <block id>}`, `{"order": [...]}`, or `{"add"|"remove": <source>}`
for plugins. The owner never writes a rule, a tool or arguments: an added block brings its template's rule,
and `core.plugins.adapters.reads.standing` still decides at every read. Written to the manifest
(`Spaces.rearrange`). A refusal is a `ValueError` naming what was wrong, never a value.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any

from core.spaces.domain import catalog
from core.spaces.domain.manifest import Space
from core.spaces.domain.templates import Template
from core.spaces.ports import Installed, Spaces

__all__ = ["blocks", "offers", "plugins"]


def _template_of(space: Space, templates: Mapping[str, Template]) -> str:
    """The id of the template the space was made from; empty when it was not made from one the build still ships."""
    return next((t.id for t in templates.values() if t.name == space.template), "")


def _one(body: object, keys: tuple[str, ...]) -> tuple[str, Any]:
    if not isinstance(body, Mapping) or len(body) != 1 or next(iter(body)) not in keys:
        raise ValueError(f"an object with one of {', '.join(keys)}")
    key = next(iter(body))
    return str(key), body[key]


def _title(block_id: str) -> str:
    return block_id.replace("-", " ").capitalize()


def offers(item: Installed, templates: Mapping[str, Template], installed: Collection[str]) -> dict[str, Any]:
    """The blocks this space may be given and does not have: each with its title, how it is drawn, where it reads from and, for a plugin's, whether that plugin is installed.
    `ValueError` if the shipped templates disagree about a block."""
    space = item.space
    out = []
    for offer in catalog.offered(catalog.offers(templates), space, _template_of(space, templates)):
        block = offer.block
        row: dict[str, Any] = {"id": block.id, "title": block.title or _title(block.id)}
        if block.kind is not None:
            row["kind"] = block.kind.value
        if block.feed is not None:
            row["feed"] = block.feed.value
        if offer.rule is not None:
            row["plugin"] = offer.rule.plugin
            row["installed"] = offer.rule.plugin in installed
        if block.waits is not None:
            row["waits"] = {"on": block.waits.on, "says": block.waits.says}
        if block.app is not None:
            row["app"] = True
        out.append(row)
    return {"name": space.name, "offers": out}


def blocks(item: Installed, store: Spaces, templates: Mapping[str, Template], body: object) -> Space:
    """Apply the one change the body names to the space's blocks and keep it. `ValueError` for a body or a change that is not allowed; `StoreError` from the store."""
    key, value = _one(body, ("add", "remove", "order"))
    space = item.space
    if key == "add":
        everything = catalog.offers(templates)
        offer = everything.get(value) if isinstance(value, str) else None
        may = {o.block.id for o in catalog.offered(everything, space, _template_of(space, templates))}
        if offer is None or (offer.block.id not in may and offer.block.id not in {b.id for b in space.blocks}):
            raise ValueError("add: a widget this space may be given")
        template = templates.get(_template_of(space, templates))
        changed = catalog.add(space, offer, [b.id for b in template.space.blocks] if template else ())
    elif key == "remove":
        if not isinstance(value, str):
            raise ValueError("remove: a widget id")
        changed = catalog.remove(space, value)
    else:
        if not isinstance(value, list):
            raise ValueError("order: a list of widget ids")
        changed = catalog.order(space, value)
    if not store.rearrange(changed):
        raise ValueError("this space is no longer installed")
    return changed


def plugins(item: Installed, store: Spaces, body: object) -> Space:
    """Add a plugin (by its source) to those the space names, or take one off the list. The plugin itself is neither installed nor removed: this is which of the owner's
    plugins the space shows as its own. `ValueError` for a change that is not allowed."""
    key, value = _one(body, ("add", "remove"))
    if not isinstance(value, str):
        raise ValueError(f"{key}: a connector's source")
    changed = catalog.bind(item.space, value) if key == "add" else catalog.unbind(item.space, value)
    if not store.rearrange(changed):
        raise ValueError("this space is no longer installed")
    return changed

"""The blocks a space can be given, and Customize (add, remove, order).

What the build offers is the blocks the shipped templates carry; two templates naming one block id must agree
(`offers` refuses otherwise). The owner picks; they never write a rule, and `reads.standing` decides at each
read. A waiting block is offered only to its template's spaces. Every function returns a parsed `Space`.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace

from core.spaces.domain.manifest import FILE_FEEDS, MAX_BLOCKS, MAX_PLUGINS, MAX_WATCH, SOURCE, Block, Space, Watch, parse
from core.spaces.domain.templates import Template

__all__ = ["Offer", "add", "bind", "offers", "offered", "order", "remove", "unbind"]


@dataclass(frozen=True)
class Offer:
    """A block the build can give a space, the rule it reads (none for a feed or a waiting block), and the template that ships it."""

    block: Block
    rule: Watch | None
    template: str


def offers(templates: Mapping[str, Template]) -> dict[str, Offer]:
    """Every block the templates carry, by block id, the first template's order kept. `ValueError` when two templates name one id and mean different blocks."""
    found: dict[str, Offer] = {}
    for template in templates.values():
        rules = {w.id: w for w in template.space.watch}
        for block in template.space.blocks:
            offer = Offer(block, rules.get(block.reads) if block.reads else None, template.id)
            if (earlier := found.get(block.id)) is not None:
                if (earlier.block, earlier.rule) != (offer.block, offer.rule):
                    raise ValueError(f"the templates {earlier.template} and {template.id} name a block {block.id} and mean different ones")
                continue
            found[block.id] = offer
    return found


def offered(everything: Mapping[str, Offer], space: Space, template: str) -> list[Offer]:
    """The blocks `space` (made from `template`, by id, or '' when it was not) may be given and does not have, in the order the build ships them."""
    have = {b.id for b in space.blocks}
    out = []
    for offer in everything.values():
        if offer.block.id in have:
            continue
        if offer.block.waits is not None and offer.template != template:
            continue
        if offer.block.feed in FILE_FEEDS and not space.files:
            continue
        out.append(offer)
    return out


def _made(space: Space, **changes: object) -> Space:
    """`space` with the changes, through the same closed parse as a manifest read from disk."""
    return parse(replace(space, **changes).to_dict())  # type: ignore[arg-type]


def add(space: Space, offer: Offer, slots: Sequence[str] = ()) -> Space:
    """`space` with the block (and its rule) added, placed by the template's order in `slots`, else last.
    `ValueError` when already there, the space is full, or a rule of that name means something else."""
    if any(b.id == offer.block.id for b in space.blocks):
        raise ValueError(f"{offer.block.id} is already on this space's page")
    if len(space.blocks) >= MAX_BLOCKS:
        raise ValueError(f"a space shows at most {MAX_BLOCKS} widgets")
    watch = space.watch
    if offer.rule is not None and not any(w == offer.rule for w in watch):
        if any(w.id == offer.rule.id for w in watch):
            raise ValueError(f"this space already has a different rule called {offer.rule.id}")
        if len(watch) >= MAX_WATCH:
            raise ValueError(f"a space reads at most {MAX_WATCH} tools")
        watch = (*watch, offer.rule)
    after = slots[slots.index(offer.block.id) + 1:] if offer.block.id in slots else ()
    at = next((i for i, b in enumerate(space.blocks) if b.id in after), len(space.blocks))
    return _made(space, blocks=(*space.blocks[:at], offer.block, *space.blocks[at:]), watch=watch)


def remove(space: Space, block_id: str) -> Space:
    """`space` without the block, and without its rule when no other block reads it. `ValueError` when it has no such block."""
    gone = next((b for b in space.blocks if b.id == block_id), None)
    if gone is None:
        raise ValueError(f"this space has no widget {block_id}")
    blocks = tuple(b for b in space.blocks if b.id != block_id)
    still = {b.reads for b in blocks}
    return _made(space, blocks=blocks, watch=tuple(w for w in space.watch if w.id in still or w.id != gone.reads))


def order(space: Space, ids: Iterable[object]) -> Space:
    """`space` with its blocks in the order of `ids`, which must be every block of it once. `ValueError` otherwise."""
    wanted = list(ids)
    have = {b.id: b for b in space.blocks}
    if len(wanted) != len(have) or set(wanted) != set(have) or any(not isinstance(i, str) for i in wanted):
        raise ValueError("order: every widget of the space once")
    return _made(space, blocks=tuple(have[str(i)] for i in wanted))


def bind(space: Space, source: str) -> Space:
    """`space` naming one more plugin it uses, by the source it installs from. `ValueError` when it is not a source, is there, or the space is full."""
    if not re.fullmatch(SOURCE, source):
        raise ValueError("a connector is named by its source, checked:<name> or registry:<name>")
    if source in space.plugins:
        raise ValueError("this space already uses that connector")
    if len(space.plugins) >= MAX_PLUGINS:
        raise ValueError(f"a space names at most {MAX_PLUGINS} connectors")
    return _made(space, plugins=(*space.plugins, source))


def unbind(space: Space, source: str) -> Space:
    """`space` without that plugin among those it names. The plugin itself is not touched: it was never the space's to install. `ValueError` when it is not named."""
    if source not in space.plugins:
        raise ValueError("this space does not name that connector")
    return _made(space, plugins=tuple(p for p in space.plugins if p != source))

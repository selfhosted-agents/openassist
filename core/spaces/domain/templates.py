"""A space template: a starting arrangement the owner picks, parsed closed like the manifest it carries.

Data the build ships. A pick is a suggestion reviewed one install card at a time. `instance` makes the
manifest the owner's: their name and title, an area of its own, the template's name, nothing else changed.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from core.spaces.domain.manifest import AREA, ICON, NAME, SOURCE, TITLE_CHARS, Space, _line, _list, parse
from core.util.fields import exact as _exact, text as _text

__all__ = ["Kind", "Pick", "Template", "instance", "parse_template", "slug"]

BLURB_CHARS, MAX_PICKS, MAX_ORDER = 140, 8, 99


class Kind(StrEnum):
    """Where a pick comes from, as the page badges it. Only a pick with a `source` can be started from the page."""

    CHECKED = "checked"
    REGISTRY = "registry"
    PACKAGE = "package"
    GITHUB = "github"


@dataclass(frozen=True)
class Pick:
    name: str
    kind: Kind
    source: str = ""


@dataclass(frozen=True)
class Template:
    id: str
    name: str
    icon: str
    blurb: str
    picks: tuple[Pick, ...]
    widgets: str
    #: What step 3 says it reads (a label and what it is), and whether the owner chooses folders for it.
    reads_label: str
    reads: str
    folders: bool
    space: Space
    #: Where it stands in the list, as the prototype draws the cards (Documents, Work, Personal, Custom); two with one place are ordered by id.
    order: int

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "icon": self.icon, "blurb": self.blurb, "widgets": self.widgets,
                "picks": [{"name": p.name, "kind": p.kind.value, "source": p.source} for p in self.picks],
                "reads": {"label": self.reads_label, "value": self.reads, "folders": self.folders},
                "space": self.space.to_dict()}


def _pick(raw: object) -> Pick:
    body = _exact(raw, ("name", "kind"), "picks", optional=("source",))
    kind = body["kind"]
    if not isinstance(kind, str) or kind not in tuple(Kind):
        raise ValueError(f"picks.kind: not one of {', '.join(Kind)}")
    source = _text(body["source"], SOURCE, "picks.source") if "source" in body else ""
    return Pick(_line(body["name"], TITLE_CHARS, "picks.name"), Kind(kind), source)


def parse_template(raw: object) -> Template:
    """The template `raw` describes, or a `ValueError` naming the field it refused. Every `source` of a pick is one the manifest suggests too, so the
    page and the card cannot name two lists."""
    body = _exact(raw, ("id", "name", "icon", "blurb", "picks", "widgets", "reads", "space", "order"), "template")
    order = body["order"]
    if isinstance(order, bool) or not isinstance(order, int) or not 1 <= order <= MAX_ORDER:
        raise ValueError(f"template.order: not a whole number from 1 to {MAX_ORDER}")
    reads = _exact(body["reads"], ("label", "value"), "reads", optional=("folders",))
    folders = reads.get("folders", False)
    if not isinstance(folders, bool):
        raise ValueError("reads.folders: not true or false")
    space = parse(body["space"])
    picks = tuple(_pick(row) for row in _list(body["picks"], "picks", MAX_PICKS))
    if unlisted := [p.source for p in picks if p.source and p.source not in space.plugins]:
        raise ValueError(f"picks.source: {unlisted[0]} is not one of the manifest's connectors")
    if len({p.name for p in picks}) != len(picks):
        raise ValueError("picks: two with one name")
    return Template(_text(body["id"], NAME, "template.id"), _line(body["name"], TITLE_CHARS, "template.name"), _text(body["icon"], ICON, "template.icon"),
                    _line(body["blurb"], BLURB_CHARS, "template.blurb"), picks, _line(body["widgets"], BLURB_CHARS, "template.widgets"),
                    _line(reads["label"], TITLE_CHARS, "reads.label"), _line(reads["value"], BLURB_CHARS, "reads.value"), folders, space, order)


def slug(title: str) -> str:
    """A name for a space from the title the owner typed: lower case, letters and digits, a hyphen for any run of the rest, 40 characters at most;
    empty when the title holds none."""
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40].strip("-")


def instance(template: Template, name: str, title: str, area: str) -> Space:
    """The space a new one of `template` is: the template's manifest under the owner's name, title and area, and the template's name as where it came
    from. `ValueError` when the result is not a manifest (a name or an area that does not parse)."""
    base: Mapping[str, Any] = template.space.to_dict()
    return parse({**base, "name": name, "title": title, "memory": {"area": area}, "template": template.name})


def area_of(name: str, taken: set[str], fallback: str) -> str:
    """A memory area of the space's own: its name as `slug` makes it, digits kept (Rack 1 and Rack 2 are two areas), or the template's when the name starts with no letter,
    else the name with a letter after it when that is taken. Areas that already exist are never renamed: a space keeps the area it was installed with."""
    stem = re.sub(r"[^a-z0-9]+", "-", name).strip("-")[:30].strip("-")
    stem = stem if re.match(r"[a-z]", stem) else fallback
    for candidate in (stem, *(f"{stem}-{letter}" for letter in "bcdefghijk")):
        if candidate not in taken and re.fullmatch(AREA, candidate):
            return candidate
    raise ValueError("no free memory area")

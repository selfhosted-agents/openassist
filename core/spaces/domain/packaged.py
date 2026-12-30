"""What a packaged space may not say, beyond the manifest's parse.

`files` (indexing plugin folders) and `template` (reading as a held template) do what the card cannot show as
a choice, so only the checked list and template lane keep them. A package's `memory.area` must be its own
name, so it can never name the owner's area or another space's; `app/route.py` holds that area to being new,
since a space's chats read its area even when sealed (`memory.app.spacescope.closed_to`).
"""

from __future__ import annotations

import re

from core.spaces.domain.manifest import AREA, FILE_FEEDS, Space

__all__ = ["refusals"]


def refusals(space: Space) -> list[tuple[str, str, str]]:
    """Each `(field, what is wrong, how to fix)` that keeps `space` from installing from a package; empty when none does."""
    out: list[tuple[str, str, str]] = []
    if space.area != space.name:
        fix = (f"write {space.name}: a package's space keeps its notes in the area named as it is" if re.fullmatch(AREA, space.name)
               else "name the space with a letter first and at most 32 characters, and write that name as the area too")
        out.append(("memory.area", f"is {space.area}, not the space's own name, and a package's space may name no other area", fix))
    if space.files:
        out.append(("files", "turns on the indexing of a connector's folders, which a package's space may not",
                    "leave files out: only a space of the checked list or a template reads folders"))
    if feeds := sorted({str(block.feed) for block in space.blocks if block.feed in FILE_FEEDS}):
        out.append(("blocks.feed", f"{', '.join(feeds)} is a feed of files, which a package's space may not draw", "use the chats or memory feed"))
    if space.template:
        out.append(("template", "names a template of this product's, which a package's space may not",
                    "leave template out"))
    return out

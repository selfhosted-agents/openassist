"""How a note's text changes when the owner acts on one claim: text in, text out, no disk.

Lines are numbered as `folder.claims` numbers them. A claim is never deleted: the struck line `strike`
writes is the one `folder.claims` reads back as struck.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from core.memory.domain import claimid, lineage

__all__ = ["PIN_MARK", "BUILT_MARK", "AREA_MARK", "CLOSING_HEADING", "OWNER_SOURCE", "fact", "claim_line",
           "owner_source", "owned", "strike", "restore", "pin_source", "derived_source", "later", "parent_of", "area_source", "area_of_source",
           "pin_origin", "pinned", "appended"]

#: A pin's source mark before the origin's id; label first and day last, so a pin ranks and taints as its origin.
PIN_MARK = "pin of "
#: The heading closing `## Pinned` when nothing follows it, so later claims stand outside the pins.
CLOSING_HEADING = "## About you"
#: What a claim the owner typed on the page names as its source, ahead of the day.
OWNER_SOURCE = "you, memory page"


def fact(text: str) -> str:
    """`text` as one claim line carries it: whitespace folded, the em dash (the source separator) a hyphen."""
    return " ".join(text.split()).replace("—", "-")


def claim_line(text: str, source: str) -> str:
    claim = fact(text)
    if not claim:
        raise ValueError("an empty claim is not a claim")
    return f"- {claim} — {source.strip()}"


def owner_source(day: str) -> str:
    """The source of a claim the owner wrote on the page: `[own] you, memory page, <day>`."""
    return lineage.stamp(f"{OWNER_SOURCE}, {day}", lineage.OWN)


#: A list item, `- `, `* ` or `+ ` (indented or not), and its words.
_ITEM = re.compile(r"^(?P<indent>\s*)[-*+]\s+(?P<words>\S.*?)\s*$")
#: A claim line as `folder.claims` reads it: `- <text> — <source>`, the source holding no em dash.
_CLAIM_LINE = re.compile(r"^- .+? — [^—]+?$")


def owned(text: str, day: str, keep: Callable[[str], bool] = lambda _words: True) -> str:
    """`text` with each source-less list item made the owner's claim (`- <words> — [own] you, memory page, <day>`).

    Every writer tags its lines, so a bare item was typed by a person, and the index reads only claims.
    Claim lines, task boxes, headings, prose, frontmatter, fenced blocks and secret-shaped words stay."""
    lines = text.split("\n")
    fenced = front = False
    for i, line in enumerate(lines):
        bare = line.strip()
        if front or (i == 0 and bare == "---"):
            front = i == 0 or bare != "---"        # open from the first line to the next `---`
            continue
        if bare.startswith(("```", "~~~")):
            fenced = not fenced
            continue
        item = None if fenced else _ITEM.match(line)
        if item is None or _CLAIM_LINE.match(f"- {item['words']}") or item["words"].startswith(("~~", "[ ]", "[x]", "[X]")):
            continue
        if keep(item["words"]):
            lines[i] = f"{item['indent']}{claim_line(item['words'], owner_source(day))}"
    return "\n".join(lines)


def strike(text: str, line_no: int, day: str, why: str, *then: str) -> str:
    """`text` with line `line_no` struck on `day`, and the claim lines `then` right after it."""
    lines = text.split("\n")
    old = lines[line_no - 1].strip()
    lines[line_no - 1:line_no] = [f"- ~~{old[2:]}~~ superseded {day} ({why})", *then]
    return "\n".join(lines)


#: A line `strike` wrote, as `folder.claims` reads one: `- ~~<text> — <source>~~ superseded <day> (<why>)`.
_STRUCK_LINE = re.compile(r"^- ~~(?P<inner>.+)~~ superseded \d{4}-\d{2}-\d{2}(?:\s*\(.*\))?$")


def restore(text: str, line_no: int) -> str:
    """`text` with the claim struck on line `line_no` standing again, its own words and source, as a new line right below the struck one, which stays as the history of its strike.

    `ValueError` when that line is no struck claim."""
    lines = text.split("\n")
    found = _STRUCK_LINE.match(lines[line_no - 1].strip()) if 0 < line_no <= len(lines) else None
    if found is None:
        raise ValueError(f"line {line_no} is not a struck claim")
    lines.insert(line_no, f"- {found['inner']}")
    return "\n".join(lines)


def pin_source(source: str, origin_id: str) -> str:
    """`source` carrying the id of the claim it is a copy of, after its label."""
    return lineage.stamp(f"{PIN_MARK}{origin_id}, {lineage.bare(source)}", lineage.of(source))


#: A derived claim's source mark (`built on <id>`), after the label with the day last; a pin carries it on.
BUILT_MARK = "built on "

_BUILT = re.compile(rf"(?:^|,\s*){BUILT_MARK}(?P<id>[0-9a-f]{{16}})(?:,|$)")


_PIN = re.compile(rf"(?:^|,\s*){PIN_MARK}(?P<id>[0-9a-f]{{16}})(?:,|$)")


def pin_origin(source: str) -> str:
    """The id of the claim a pin's source says it copies, or "" for a source that is no pin's."""
    found = _PIN.search(lineage.bare(source))
    return found.group("id") if found else ""


def derived_source(source: str, parent_id: str) -> str:
    """`source` carrying `parent_id` after its label; an empty id changes nothing."""
    if not parent_id:
        return source
    return lineage.stamp(f"{BUILT_MARK}{parent_id}, {lineage.bare(source)}", lineage.of(source))


#: The source mark of a claim written in a space's chat (`in area <slug>`); the line is shut with that area's seal.
AREA_MARK = "in area "

_AREA = re.compile(rf"(?:^|,\s*){AREA_MARK}(?P<slug>[a-z][a-z0-9_-]*)(?:,|$)")


def area_source(source: str, area: str) -> str:
    """`source` naming `area`, the memory area of the space the claim was written from, after its label. An empty area leaves it as it was, and so does a source that names one already."""
    slug = area.strip().casefold()
    if not slug or area_of_source(source):
        return source
    return lineage.stamp(f"{AREA_MARK}{slug}, {lineage.bare(source)}", lineage.of(source))


def area_of_source(source: str) -> str:
    """The area a source tag names (`area_source`), or "" when it names none."""
    found = _AREA.search(lineage.bare(source))
    return found.group("slug") if found else ""


def later(dated: str, day: str) -> bool:
    """Does `dated`, a claim's source or a note's `as_of`, end in a day after `day`? False when it ends in none."""
    found = re.search(r"\d{4}-\d{2}-\d{2}$", dated)
    return found is not None and found[0] > day


def parent_of(source: str) -> str:
    """The id a source says the claim was built on, or ""; a pin's `pin of <id>` is a copy, not a parent."""
    found = _BUILT.search(lineage.bare(source))
    return found.group("id") if found else ""


def _is_pinned_heading(line: str) -> bool:
    return line.startswith("#") and line.strip().casefold() == claimid.PINNED_HEADING.casefold()


def _words(line: str) -> str:
    """What a claim line says, without its bullet and its source (`claim_line`'s shape)."""
    body = line.strip()
    body = body[2:] if body.startswith("- ") else body
    return claimid.normalise(body.split(" — ", 1)[0])


def pinned(head: str, line: str) -> tuple[str, int]:
    """`head` with claim `line` last under `## Pinned`, and its number.

    The section is made after the title when missing, closed by `CLOSING_HEADING`. A pin already saying the
    same words is returned as is: the head goes to the provider every turn."""
    lines = head.split("\n")
    if standing := next((n for n in sorted(claimid.pinned_lines(head))
                         if _words(lines[n - 1]) == _words(line)), None):
        return head, standing
    start = next((i for i, text in enumerate(lines) if _is_pinned_heading(text)), None)
    if start is not None:
        end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("#")),
                   len(lines))
        at = max((i + 1 for i in range(start + 1, end) if lines[i].strip()), default=start + 1)
        lines.insert(at, line)
        return "\n".join(lines), at + 1
    title = next((i for i, text in enumerate(lines) if text.startswith("# ")), -1)
    rest = lines[title + 1:]
    after = next((text for text in rest if text.strip()), "")
    closing = [] if after.startswith("#") else ["", CLOSING_HEADING]
    if not closing and rest[:1] != [""]:
        closing = [""]
    opening = [""] if title >= 0 else []
    lines[title + 1:title + 1] = [*opening, claimid.PINNED_HEADING, line, *closing]
    return "\n".join(lines), title + len(opening) + 3


def appended(text: str, line: str, heading: str) -> tuple[str, int]:
    """`text` with `line` appended (`heading` opens an empty note), and its number; an existing identical line is returned as is."""
    lines = [held.strip() for held in text.split("\n")]
    if line in lines:
        return text, lines.index(line) + 1
    out = f"{text.rstrip(chr(10)) if text.strip() else heading}\n{line}\n"
    return out, len(out.split("\n")) - 1

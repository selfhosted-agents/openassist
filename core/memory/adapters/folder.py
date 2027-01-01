"""The memory folder: one place, readable by a person, and the only way a claim is written.

    MEMORY.md                 what is durable: written by curation and the owner
    memory/YYYY-MM-DD.md      the day's claims, as they were said
    memory/people/<name>.md   claims about one person, created by curation
    memory/areas/<slug>.md    one note per area of life (`core.memory.app.areas`)

A claim is one line, `- <text> — <source>`, the tag saying where it came from and when. A newer claim
supersedes an older one by striking it; nothing here deletes a line, the struck line is the record.
Every write goes through `safe_write` and then the index; `MEMORY.md` is refused to every actor but
curation and the owner.
"""

from __future__ import annotations

import os
import re
import sqlite3
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from core.memory.adapters import safe_write as sw
from core.memory.adapters import store
from core.memory.adapters import clock
from core.memory.adapters import index as index_mod
from core.memory.domain import claimedit, claimtext
from core.memory.domain.asks import FORGET_WORDS_MAX
from core.memory.domain import lineage as lineage_mod
from core.memory.adapters import writes as writes_mod

__all__ = ["MEMORY_FILE", "INDEX_FILE", "PERSONA_FILE", "PENDING_FILE", "DAILY_DIR", "PEOPLE_DIR",
           "MEMORY_WRITERS", "APPEND_ATTEMPTS", "Claim", "Written", "SensitiveClaim",
           "MemoryFileRefused", "today", "is_day", "is_real_day", "daily_path", "person_path",
           "file_stem", "person_file", "heading_of", "canonical", "tag", "read", "tree", "claims", "write",
           "append_claim", "append_line", "supersede",
           "find_claims", "is_struck", "delete", "move", "plain_note_refusal", "verb_path",
           "MoveIncomplete"]

MEMORY_FILE, INDEX_FILE, MEMORY_HEADING = "MEMORY.md", "INDEX.md", "# MEMORY"  # the heading every writer reads
#: The owner's prose about who the assistant is (`core.agent.context.persona`). No claim shape and no writer
#: gate: `memory_edit_head`'s approval is what stands between a model and this file.
PERSONA_FILE = "PERSONA.md"
#: Where an unattended curate run holds a head candidate. `curate` never reads it back, so a planted
#: line cannot feed itself into the head.
PENDING_FILE = "PENDING-HEAD.md"
DAILY_DIR = "memory"
PEOPLE_DIR, AREAS_DIR = "memory/people", "memory/areas"

#: The actors that may write `MEMORY.md`; never a model mid-turn. Compared on the part before `:`.
MEMORY_WRITERS = ("owner", "curation", "owner:approved")

#: Retries of an append a concurrent write refused: re-reading and appending is the merge.
APPEND_ATTEMPTS = 3

_CLAIM = re.compile(r"^- (?P<text>.+?) — (?P<source>[^—]*[^—\s])\s*$")   # no `[^—]+?\s*$`: padding with spaces makes that quadratic
_STRUCK = re.compile(r"^- ~~(?P<inner>.+)~~ superseded (?P<day>\d{4}-\d{2}-\d{2})(?:\s*\((?P<why>.*)\))?")
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_NAME = re.compile(r"[^a-z0-9]+")


@dataclass(frozen=True)
class Claim:
    path: str
    line_no: int          # 1-based, as a person counts lines in the file
    text: str
    source: str
    struck: bool = False
    struck_on: str | None = None     # the `superseded YYYY-MM-DD` day, on a struck claim
    struck_why: str = ""             # the reason in brackets after that day, "" for none (`core.memory.domain.fate` reads it)

    @property
    def lineage(self) -> str:
        """`own`, `outside` or `tainted-derived`; "" on an old line that carries none."""
        return lineage_mod.of(self.source)


class SensitiveClaim(sw.SafeWriteError):
    """A secret-shaped claim, refused where every `append_claim` lands.

    `curate` checks `is_sensitive` itself before `append_line`; the owner's own `folder.write` is trusted."""


class MemoryFileRefused(PermissionError):
    """`MEMORY.md` refused to a writer outside `MEMORY_WRITERS`, and to any delete. A `PermissionError`."""


@dataclass(frozen=True)
class Written:
    path: str
    line_no: int
    line: str
    audit_id: str         # "" when nothing was written (the claim was already there)
    retries: int = 0      # how many times a concurrent write refused this one first


def today(now: datetime | None = None) -> str:
    """The owner's calendar day, the one day rule every write and read agrees on. `now` is for tests."""

    return clock.memory_day(now, days_ago=0)


def is_day(day: str) -> bool:
    """Whether `day` has the shape `YYYY-MM-DD`; untrusted input wants `is_real_day`."""
    return bool(_DAY.match(day or ""))


def is_real_day(day: str | None) -> bool:
    """Whether `day` is shaped `YYYY-MM-DD` and a real date: shape alone passes `2026-13-40`, `strptime` alone `2026-9-5`."""
    if not is_day(day):
        return False
    try:
        datetime.strptime(day, "%Y-%m-%d")
    except ValueError:
        return False
    return True


def daily_path(day: str) -> str:
    if not is_day(day):
        raise ValueError(f"{day!r} is not a YYYY-MM-DD day")
    return f"{DAILY_DIR}/{day}.md"


def file_stem(name: str) -> str:
    """`name` as a note stem: lower case, other runs one hyphen, "" when nothing is left."""
    return _NAME.sub("-", (name or "").strip().lower()).strip("-")


def person_path(name: str) -> str:
    slug = file_stem(name)
    if not slug:
        raise ValueError(f"{name!r} is not a usable person's name")
    return f"{PEOPLE_DIR}/{slug}.md"


def person_file(name: str) -> str | None:
    """`name`'s note when it exists (only curation opens one). `ValueError` for a name that is no one's."""
    path = person_path(name)
    try:
        read(path)
    except FileNotFoundError:
        return None
    return path


def tag(source: str, day: str) -> str:
    """`you, chat` on `2030-01-15` → `— you, chat, 2030-01-15`."""
    return f"— {source.strip()}, {day}"


def read(path: str) -> str:
    """A file's text. `FileNotFoundError` when it does not exist yet."""
    return store.resolve(path).read_text(encoding="utf-8", errors="replace")


def tree() -> list[dict]:
    """Every note, `MEMORY.md` first, then days newest first, people, areas. Connector sources are not memory."""
    base = store.root().resolve()
    out: list[dict] = []
    top = base / MEMORY_FILE
    if top.is_file():
        out.append(_entry(base, top))
    days = base / DAILY_DIR
    if days.is_dir():
        out += [_entry(base, p) for p in sorted(days.glob("*.md"), reverse=True)]
    for sub in (PEOPLE_DIR, AREAS_DIR):
        out += [_entry(base, p) for p in sorted((base / sub).glob("*.md"))]
    return out


def _entry(base, path) -> dict:
    stat = path.stat()
    return {"path": str(path.relative_to(base)).replace("\\", "/"), "bytes": stat.st_size,
            "modified_ms": int(stat.st_mtime * 1000)}


def is_struck(line: str) -> bool:
    return bool(_STRUCK.match(line.strip()))


def heading_of(rel: str) -> str:
    """The heading a note opens with when a claim is the first thing written to it: `MEMORY.md`'s own, else its file stem."""
    return MEMORY_HEADING if rel == MEMORY_FILE else f"# {rel.rsplit('/', 1)[-1][:-3]}"


def claims(path: str, text: str | None = None) -> list[Claim]:
    """Every claim line in one file, struck ones included and marked."""
    if text is None:
        try:
            text = read(path)
        except FileNotFoundError:
            return []
    out: list[Claim] = []
    # split("\n"), not splitlines(): `supersede` counts lines the same way.
    for number, line in enumerate(text.split("\n"), start=1):
        struck = _STRUCK.match(line.strip())
        if struck:
            inner = _CLAIM.match(f"- {struck.group('inner')}")
            if inner:
                out.append(Claim(path, number, inner.group("text"), inner.group("source"), True,
                                 struck.group("day"), struck.group("why") or ""))
            continue
        match = _CLAIM.match(line.strip())
        if match:
            out.append(Claim(path, number, match.group("text"), match.group("source")))
    return out


def _canonical(path: str) -> str:
    """The spelling `store.read` gives a note. Writes and the index key on it, so a second spelling cannot dodge the gate."""
    base = store.root().resolve()
    return str(store.resolve(path).relative_to(base)).replace(os.sep, "/")


def canonical(path: str) -> str:
    """The folder's spelling of `path`, the one a rule must be asked about. `store.OutsideFolder` outside."""
    return _canonical(path)


def _may_write(path: str, actor: str) -> None:
    """Refuse `MEMORY.md` to every actor but `MEMORY_WRITERS`, case-folded for case-insensitive disks."""
    if path.casefold() == MEMORY_FILE.casefold() \
            and actor.split(":", 1)[0] not in MEMORY_WRITERS:
        raise MemoryFileRefused(
            f"{MEMORY_FILE} is written by the curation job and the user, not by {actor!r}; "
            f"a claim goes into today's note")
    if path.casefold() == INDEX_FILE.casefold() and actor != "registry":
        raise MemoryFileRefused(f"{INDEX_FILE} is generated from the folder; edit the note")


def write(conn: sqlite3.Connection | None, path: str, body: str, *, actor: str,
          trace_id: str, expected_sha256: str | None = None) -> sw.WriteReceipt:
    """Replace one file's text through `safe_write`, and index it.

    `expected_sha256` is the sha `body` was composed from; `None` is a blind replace (the owner's `PUT`)."""
    path = _canonical(path)
    _may_write(path, actor)
    if expected_sha256 is None:
        expected_sha256 = sw.read_for_write(path)[0]
    return _replace(conn, path, body, actor=actor, trace_id=trace_id,
                    expected_sha256=expected_sha256)


def append_claim(conn: sqlite3.Connection | None, day: str, text: str, source: str, *,
                 actor: str, trace_id: str, person: str | None = None,
                 lineage: str = lineage_mod.DERIVED) -> Written:
    """Add `- <text> — [<lineage>] <source>, <day>` to a day's note or a person's file.

    No `lineage` means `tainted-derived`: `own` is measured, never a default. Every caller lands here, so
    the secret-shape check lives here once. `curate` is imported late: it imports `folder` back."""
    from core.memory.app import curate

    if curate.is_sensitive(text):
        raise SensitiveClaim(
            "that reads like a secret (a password, key or token), not a fact worth keeping; "
            "it is not written")
    source = lineage_mod.stamp(source, lineage)
    if person:
        return append_line(conn, person_path(person), text, f"{source}, {day}",
                           heading=f"# {person.strip()}", actor=actor, trace_id=trace_id, repeats=True)
    return append_line(conn, daily_path(day), text, f"{source}, {day}",
                       heading=f"# {day}", actor=actor, trace_id=trace_id, repeats=True)


def append_line(conn: sqlite3.Connection | None, path: str, text: str, source: str, *,
                heading: str, actor: str, trace_id: str, repeats: bool = False,
                strikes: Callable[[Claim], str] | None = None) -> Written:
    """Append `- <text> — <source>` to `path`, opening it with `heading` when empty.

    Text and compare-and-swap sha come from one read; a refused write is recomposed up to
    `APPEND_ATTEMPTS` times. A claim standing word for word is not written twice. With `repeats`, a line
    saying the same (`claimtext.repeats`) with the same label and area is left as is; a different label
    is a different witness and a different area a different seal, so those are written.
    `strikes` names a reason for each live claim this line takes the place of: they are struck in the same
    write, so a refused write leaves them standing, never struck with nothing in their place.
    """
    path = _canonical(path)
    _may_write(path, actor)
    fact = " ".join((text or "").split()).strip()
    if not fact:
        raise ValueError("an empty claim is not a claim")
    fact = fact.replace("—", "-")      # the em dash is the tag separator; one per line
    line = f"- {fact} — {source.strip()}"
    said, in_area = lineage_mod.of(source), claimedit.area_of_source(source)
    for attempt in range(APPEND_ATTEMPTS):
        expected, block, body = sw.read_for_write(path)
        before = block + body
        found = claims(path, before)
        standing = next((c for c in found if not c.struck and (c.text.casefold() == fact.casefold() or (
            repeats and c.lineage == said and claimedit.area_of_source(c.source) == in_area
            and claimtext.repeats(c.text, fact)))), None)
        replaced = {c.line_no: strikes(c) for c in found if strikes and not c.struck and strikes(c)}
        if standing and not replaced:
            return Written(path, standing.line_no, before.split("\n")[standing.line_no - 1], "", attempt)
        lines = before.split("\n")
        for line_no, why in replaced.items():
            lines[line_no - 1] = _struck(lines[line_no - 1].strip(), why)
        before = "\n".join(lines)
        after = before if standing else f"{before.rstrip(chr(10)) if before.strip() else heading}\n{line}\n"
        try:
            receipt = _replace(conn, path, after, actor=actor, trace_id=trace_id,
                               expected_sha256=expected)
        except sw.Diverged:
            if attempt + 1 >= APPEND_ATTEMPTS:
                raise
            continue
        if standing:       # only the replaced lines were struck: no new line landed
            return Written(path, standing.line_no, lines[standing.line_no - 1], "", attempt)
        # `after` ends with "\n", so the claim is the last real line, numbered as `claims()` counts.
        return Written(path, len(after.split("\n")) - 1, line, receipt.audit_id, attempt)
    raise AssertionError("unreachable: the last attempt returns or raises")


def supersede(conn: sqlite3.Connection | None, path: str, line_no: int, why: str = "", *,
              actor: str, trace_id: str, day: str | None = None,
              expect: str | None = None, reverts_audit_id: str | None = None) -> Written:
    """Strike one claim (`- ~~<text> — <source>~~ superseded <day>`); never delete it.

    Line and sha come from one read; not retried, since a line number means nothing against new text.
    When the file moved, the one live claim still holding `expect` is struck; none or several, refused.
    `reverts_audit_id` records the strike as the undo of that write (`revert`)."""
    path = _canonical(path)
    _may_write(path, actor)
    expected, block, body = sw.read_for_write(path)
    if expected == sw.NEW_FILE:
        raise FileNotFoundError(f"no file at {path!r} in the memory folder")
    text = block + body
    if expect is not None:
        line_no = _line_holding(path, text, line_no, expect)
    lines = text.split("\n")
    if not 1 <= line_no <= len(lines):
        raise ValueError(f"{path} has no line {line_no}")
    current = lines[line_no - 1].strip()
    if is_struck(current):
        return Written(path, line_no, current, "")
    match = _CLAIM.match(current)
    if not match:
        raise ValueError(f"{path}:{line_no} is not a claim line: {current[:80]!r}")
    struck = _struck(current, why, day)
    lines[line_no - 1] = struck
    receipt = _replace(conn, path, "\n".join(lines), actor=actor, trace_id=trace_id,
                       expected_sha256=expected, reverts_audit_id=reverts_audit_id)
    return Written(path, line_no, struck, receipt.audit_id)


def _struck(current: str, why: str = "", day: str | None = None) -> str:
    """`current`, a live claim line, struck through: `- ~~<text> — <source>~~ superseded <day> (<why>)`."""
    reason = f" ({' '.join(why.split())})" if why and why.strip() else ""
    return f"- ~~{current[2:]}~~ superseded {day or today()}{reason}"


def _line_holding(path: str, text: str, line_no: int, expect: str) -> int:
    """`line_no` if it still holds `expect`, else the one live claim that does; `sw.Diverged` for none or several."""
    found = claims(path, text)
    if any(c.line_no == line_no and c.text == expect for c in found):
        return line_no
    live = [c.line_no for c in found if not c.struck and c.text == expect]
    if len(live) == 1:
        return live[0]
    raise sw.Diverged(f"{path}: line {line_no} no longer holds {expect[:60]!r}, and "
                      f"{len(live)} live line(s) do. Nothing was struck.")


def delete(conn: sqlite3.Connection | None, path: str, *, expected_sha256: str, actor: str,
          trace_id: str) -> Written:
    """Remove one note outright: for a run's own unread residue, not the owner's notes.

    Through `safe_write.safe_delete`; refused on `MEMORY_FILE`; `expected_sha256` is required.
    """
    path = _canonical(path)
    if path.casefold() == MEMORY_FILE.casefold():
        raise MemoryFileRefused(f"{MEMORY_FILE} is never deleted outright; strike a claim instead")
    receipt = sw.safe_delete(path, expected_sha256=expected_sha256, trace_id=trace_id,
                             actor=actor)
    _settle_delete(conn, path)
    return Written(path, 0, "", receipt.audit_id)


class MoveIncomplete(RuntimeError):
    """A move stopped half done: a copy was written, and the message says what is on disk."""


def plain_note_refusal(path: str) -> str | None:
    """Why `path` is not a note a whole-file verb may touch (head file, `sources/`, hidden, not `.md`); else `None`."""
    if path.casefold() in {f.casefold() for f in (MEMORY_FILE, INDEX_FILE, PERSONA_FILE, PENDING_FILE)}:
        return f"{path} is a head file; it is edited a line at a time, never removed or moved"
    if lineage_mod.is_source_path(path):
        return f"{path} is a synced note from an account; only that account changes it"
    if any(part.startswith(".") for part in path.split("/")) or not path.lower().endswith(".md"):
        return f"{path} is not a note (hidden, or not a .md file)"
    return None


def verb_path(raw: str) -> str:
    """The canonical path a whole-note verb acts on, or a refusal; a symlink anywhere is refused."""
    canonical = _canonical(raw)
    # After `_canonical`, so an outside spelling is `OutsideFolder`. An absolute or `..` spelling is
    # refused: the walk below only sees lexical parts and would miss a link.
    if os.path.isabs(raw) or ".." in raw.split("/"):
        raise MemoryFileRefused(f"{raw}: spell the note from the memory folder — no absolute "
                                "path, no `..`")
    walk = store.root()
    for part in [p for p in os.path.normpath(raw).split(os.sep) if p not in ("", ".")]:
        walk = walk / part
        if walk.is_symlink():
            raise MemoryFileRefused(f"{raw} passes through a symlink; name the real file")
    reason = plain_note_refusal(canonical)
    if reason:
        raise MemoryFileRefused(reason)
    return canonical


def move(conn: sqlite3.Connection | None, path: str, to_path: str, *, actor: str,
         trace_id: str) -> Written:
    """Rename one note: create `to_path`, then remove `path` against its read sha, under one `trace_id`.

    Content moves byte for byte, lineage included. Refused unchanged for a bad end, an existing
    destination or a missing source. If removal fails after the copy, a source gone or changed keeps the
    copy, a source unchanged gets it taken back, and an unfinished move raises `MoveIncomplete`."""
    source, target = verb_path(path), verb_path(to_path)
    if source.casefold() == target.casefold():
        raise sw.SafeWriteError(f"{source} is already there; nothing to move")
    expected, block, body = sw.read_for_write(source)
    if expected == sw.NEW_FILE:
        raise FileNotFoundError(source)
    copied = sw.safe_write(target, expected_sha256=sw.NEW_FILE, body=body, block=block or None,
                           trace_id=trace_id, actor=actor)
    try:
        removed = sw.safe_delete(source, expected_sha256=expected, trace_id=trace_id, actor=actor)
    except Exception as exc:                                              # noqa: BLE001
        try:
            now = sw.read_for_write(source)[0]
            if now == expected:
                sw.safe_delete(target, expected_sha256=copied.sha256_after, trace_id=trace_id,
                               actor=actor)
        except Exception as undo:                                         # noqa: BLE001
            _settle(conn, target)
            raise MoveIncomplete(
                f"{source} could not be removed ({exc}); the take-back of the copy at "
                f"{target} did not succeed ({undo}) — the note may be at either path, or both.") from exc
        if now == sw.NEW_FILE:
            _settle(conn, target)
            _settle_delete(conn, source)
            raise MoveIncomplete(
                f"{source} was removed but the move did not finish cleanly ({exc}); the note "
                f"is now at {target} — do not revert this run.") from exc
        if now != expected:
            _settle(conn, target)
            raise MoveIncomplete(
                f"{source} could not be removed ({exc}) and now holds other bytes; the read "
                f"bytes are at {target} — do not revert this run.") from exc
        _settle_delete(conn, target)
        raise
    _settle(conn, target)
    _settle_delete(conn, source)
    return Written(target, 0, "", copied.audit_id or removed.audit_id)


def _settle_delete(conn: sqlite3.Connection | None, path: str) -> None:
    """Fold the delete's write trail and drop the note from the index; failure never undoes the delete."""
    if conn is None:
        return
    try:
        writes_mod.ingest_memory_writes(conn)
        index_mod.remove(conn, path)
    except Exception as exc:                                              # noqa: BLE001
        print(f"  memory: {path} deleted, index not updated ({type(exc).__name__}: {exc})")


_STOPWORDS = frozenset(
    "the and are was were for from has have that this with about into what who its his her "
    "their my our your you all any everything anything just said please".split())

#: A letter of a script `_STOPWORDS` has no words for. "I have" and "name" count there as much as the word that matters, so every asked word must be on the line.
_UNLISTED = re.compile(r"[^\W\d_\u0000-\u024f\u1e00-\u1eff]")
#: Scripts that put no space between words, or (Hangul) join particles after them, so a word of one is looked for inside a claim's run, a Hangul one at a word's start.
_UNSPACED = re.compile(r"[\u1000-\u109f\u0e00-\u0eff\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff\uac00-\ud7a3]")


def _said(text: str) -> set[str]:
    """`text`'s words in any script, case folded, without the punctuation around them: "cats." is "cats", and "10.0.0.1" and "sister's" stay whole."""
    plain = unicodedata.normalize("NFKC", (text or "").replace("…", " ")).casefold().replace("’", "'")     # NFKC makes "…" three stops
    # A mark (M) is part of its word: a Hindi vowel sign is no letter to `\w`, which would cut the word at it.
    kept = "".join(ch if unicodedata.category(ch)[0] in "LNM" or ch in ".'-" else " " for ch in plain)
    return {word for raw in kept.split() if (word := raw.strip(".'-"))}


def find_claims(words: str, *, paths: list[str] | None = None, every: bool = False) -> list[Claim]:
    """The standing claims a "forget …" is about: those with the largest share (at least half) of its content words, or only those with every one of them
    (`every`, or a word of a script with no stopwords: a wrong line struck is worse than one missed). `ValueError` for more than `FORGET_WORDS_MAX` words."""
    asked = _said(words) - _STOPWORDS
    unlisted = {w for w in asked if _UNLISTED.search(w)}
    telling = {w for w in asked if len(w) >= (2 if _UNSPACED.search(w) else 3)}
    if not telling:
        return []
    wanted = telling | unlisted
    if len(wanted) > FORGET_WORDS_MAX:
        raise ValueError(f"a forget can name at most {FORGET_WORDS_MAX} words")
    inside = {w: f" {w}" if "\uac00" <= w[0] <= "\ud7a3" else w for w in wanted if _UNSPACED.search(w)}
    least = 1.0 if every or unlisted else 0.5
    scored: list[tuple[float, Claim]] = []
    for entry in (paths or [e["path"] for e in tree()]):
        for claim in claims(entry):
            if claim.struck:
                continue
            said = _said(claim.text)
            runs = " " + " ".join(said) if inside else ""
            share = len((wanted & said) | {w for w, run in inside.items() if run in runs}) / len(wanted)
            if share >= least:
                scored.append((share, claim))
    if not scored:
        return []
    best = max(share for share, _ in scored)
    return [claim for share, claim in scored if share == best]


def _replace(conn, path: str, after: str, *, actor: str, trace_id: str,
             expected_sha256: str, reverts_audit_id: str | None = None) -> sw.WriteReceipt:
    """Write `after` as the whole file, or refuse (`sw.Diverged`) if the file is not the one `after` was read from.

    The sha is required: one taken after composing would let a write in between be lost."""
    _current, block, _body = sw.read_for_write(path)
    if block and after.startswith(block):
        after = after[len(block):]
    receipt = sw.safe_write(path, expected_sha256=expected_sha256, body=after,
                            block=block or None, trace_id=trace_id, actor=actor,
                            reverts_audit_id=reverts_audit_id)
    _settle(conn, path)
    return receipt


def _settle(conn: sqlite3.Connection | None, path: str) -> None:
    """Fold the write trail and index the file; failure never undoes the write."""
    if conn is None:
        return
    try:
        writes_mod.ingest_memory_writes(conn)
        index_mod.upsert(conn, path)
    except Exception as exc:                                              # noqa: BLE001
        print(f"  memory: {path} written, index not updated ({type(exc).__name__}: {exc})")

settle = _settle    # for `core.memory.app.areas`, which composes its own frontmatter

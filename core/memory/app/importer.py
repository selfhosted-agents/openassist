"""`openassist memory import <folder>`: a memory folder carried in, additive and measured.

The folder is data. It may hold `MEMORY.md`, `memory/YYYY-MM-DD.md`, `memory/areas/*.md`,
`memory/people/*.md` and `questions.json`; anything else is skipped, symlinks are never followed, and
`INDEX.md` is generated here.

Refused whole before any write (`ImportRefused`, every reason named): no `MEMORY.md`; too many or too large notes; a head over
`head_bytes`; a secret- or ID-shaped line (`file:line`, never the line); over `import_held` held lines. A line shaped like an
order (`domain.instruction`), or a heading or `question` opening with a verb, is held (`pending.IMPORT_KIND`); a note named
like an order is left out and listed. A new note keeps only structural frontmatter; the rest of its words become `[imported]` claims.

Additive only: a standing claim is left, a restatement is added beside it as `- ⚠ <claim>`, anything else appended;
nothing is struck or rewritten. Claims are labelled `[imported]` unless already weaker. A snapshot is taken first and every
write is `owner:import <snapshot>` under one trace, so revert or restore undoes it. `apply=False` plans only.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from core.memory.domain import caps as caps_mod
from core.memory.domain import claimtext
from core.memory.domain import instruction
from core.memory.app import curate
from core.memory.adapters import folder
from core.memory.adapters import index as index_mod
from core.memory.domain import lineage as lineage_mod
from core.memory.domain import recall_score
from core.memory.adapters import registry as registry_mod
from core.memory.app import pending as pending_mod
from core.memory.app import retrieval
from core.memory.adapters import safe_write as sw
from core.memory.adapters import snapshot
from core.memory.adapters import store
from core.types import new_id

__all__ = ["ImportRefused", "ImportReport", "MARK", "QUESTIONS_FILE", "ACTOR", "id_shaped",
           "run"]

MARK = "⚠"
QUESTIONS_FILE = "questions.json"
ACTOR = "owner:import"
#: How much of a held line the report shows; the whole line is held.
HELD_TEXT = 200
#: What the preview says of a held line that was too long to read (`instruction.too_long`); the line is held cut.
_LONG = "a line too long to check, held: "
LAYERS = ("head", "areas", "people", "days")
_NOTE_NAME = re.compile(r"[^/\\]+\.md\Z", re.IGNORECASE)
#: What an area or person note may be called: its name is printed in the registry every turn reads.
_SLUG_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\.md\Z")
#: Every line separator Python and an editor may show as a break.
_LINE_BREAKS = re.compile(r"\r\n|[\r\v\f\x1c-\x1e\x85\u2028\u2029]")
_HEADING = re.compile(r"#{1,6}\s+\S")
_HEADING_MARK = re.compile(r"\A#{1,6}\s+")
_FENCE = re.compile(r"`{3,}|~{3,}")
_BULLET = re.compile(r"\A(?:[*+>]|\d+[.)])\s+")
#: The frontmatter keys a new note keeps, and only when their value has the shape the registry and search expect.
_STRUCTURAL = ("as_of", "volatility", "aliases", "tags")
#: What a new head keeps: a date and a word, never a phrase that would ride every turn (tags and aliases are left out there).
_HEAD_STRUCTURAL = ("as_of", "volatility")
_AS_OF = re.compile(r"\d{4}-\d{2}-\d{2}\Z")
_WORD = re.compile(r"[a-z]{1,12}\Z")
#: A tag or alias: one word of letters and digits (the Hangul fillers look blank), with at most one inner hyphen or apostrophe.
_TAG = re.compile(r"(?=.{1,30}\Z)[^\W_\u115f\u1160\u3164\uffa0]+(?:['-][^\W_\u115f\u1160\u3164\uffa0]+)?\Z")
_SEQ_ITEM = re.compile(r"[ \t]*-[ \t]+(.*)\Z")
#: ID numbers a note has no business holding: government ID shapes, card numbers, nine-plus digits.
_ID_SHAPES = (
    re.compile(r"\b\d{3}[- ]\d{2}[- ]\d{4}\b"),
    re.compile(r"\b[A-Z][- ]?\d{8,9}\b"),
    re.compile(r"\b[A-Z]{3}\d{10}\b"),
    re.compile(r"\b\d{4}([ -])\d{4}\1\d{4}\1\d{4}\b"),
    re.compile(r"(?<![\w.])\d{9,}(?!\w)"),
)
#: An ID-naming word, then nearby a token of six-plus characters with a digit in it.
_ID_LABEL = re.compile(
    r"\b(?:ssn|social security|passport|driver'?s?[ -]licen[cs]e|driving licen[cs]e|national id|"
    r"id (?:number|no)|tax id|itin|permit (?:number|no))\b(?P<after>.{0,24})", re.IGNORECASE)
_ID_TOKEN = re.compile(r"[A-Za-z0-9-]{6,}")
#: The one token after an ID label read as a date (YYYY-MM-DD, YYYY-MM, YYYYMMDD, YYYYMM), not an ID.
_DATE = re.compile(
    r"(?:19|20)\d\d(?P<dash>-?)(?:0[1-9]|1[0-2])(?:(?P=dash)(?:0[1-9]|[12]\d|3[01]))?\Z")


def id_shaped(line: str) -> bool:
    """A line shaped like an ID number (see `_ID_SHAPES`); `curate.is_sensitive` has no such shape."""
    if any(shape.search(line) for shape in _ID_SHAPES):
        return True
    return any(any(ch.isdigit() for ch in token) and not _DATE.match(token)
               for found in _ID_LABEL.finditer(line)
               for token in _ID_TOKEN.findall(found.group("after")))


class ImportRefused(Exception):
    """The folder was refused and nothing was written. `reasons` is every one, in words."""

    def __init__(self, reasons: list[str]) -> None:
        super().__init__("; ".join(reasons))
        self.reasons = reasons


@dataclass
class ImportReport:
    """What an import did, or with `applied` False what it would."""

    applied: bool
    snapshot: str = ""
    trace_id: str = ""
    layers: dict[str, dict[str, int]] = field(default_factory=dict)
    conflicts: list[str] = field(default_factory=list)
    conflicts_more: int = 0
    skipped: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    held: list[str] = field(default_factory=list)       # `file:line: text` of each line held, not imported
    head_bytes: int = 0
    head_cap: int = 0
    registry_lines: int = 0
    registry_cap: int = 0
    bench: dict | None = None
    bench_note: str = ""
    head_note: str = ""


@dataclass
class _Note:
    rel: str
    layer: str
    text: str


@dataclass
class _Plan:
    rel: str
    layer: str
    skeleton: str                     # what a missing note is created with ("" for none)
    block: str                        # its frontmatter
    adds: list[tuple[str, str]] = field(default_factory=list)       # (text, source) to append
    held: list[tuple[int, str, str]] = field(default_factory=list)  # (line in the file, text, label) of an order-shaped line
    long: set[int] = field(default_factory=set)                     # the lines of `held` that were too long to read: held cut
    present: int = 0
    conflicts: int = 0
    skipped: int = 0


def _normalized(text: str) -> str:
    """The note's text with every line separator a newline and no HTML comment marks, so each line is read once, as an editor shows it."""
    return instruction.uncommented(_LINE_BREAKS.sub("\n", text))


def _layer_of(rel: str) -> str | None:
    parts = rel.split("/")
    if rel == folder.MEMORY_FILE:
        return "head"
    if parts[0] != folder.DAILY_DIR or not _NOTE_NAME.match(parts[-1]):
        return None
    if len(parts) == 2:
        return "days" if folder.is_real_day(parts[1][:-3]) else None
    if len(parts) == 3 and parts[1] in ("areas", "people"):
        return parts[1]
    return None


def _read(source: Path, cap: dict[str, int]) -> tuple[list[_Note], list[str], list[str]]:
    """`(notes, skipped, refusals)` for a folder: regular files only, never through a link."""
    notes: list[_Note] = []
    skipped: list[str] = []
    refusals: list[str] = []
    for dirpath, dirnames, filenames in os.walk(source):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        for name in sorted(filenames):
            path = Path(dirpath) / name
            rel = path.relative_to(source).as_posix()
            if name.startswith(".") or rel == QUESTIONS_FILE:
                continue
            if path.is_symlink():
                skipped.append(f"{rel}: a link, never followed")
            elif not path.is_file():
                skipped.append(f"{rel}: not a regular file")
            elif rel == folder.INDEX_FILE:
                skipped.append(f"{rel}: generated here from the notes")
            elif (layer := _layer_of(rel)) is None:
                skipped.append(f"{rel}: not a head, day, area or person note")
            elif path.stat().st_size > cap["import_file_bytes"]:
                refusals.append(f"{rel} is {path.stat().st_size} bytes; "
                                f"memory.import_file_bytes is {cap['import_file_bytes']}")
            elif layer in ("areas", "people") and not _SLUG_NAME.match(name):
                refusals.append(f"{rel}: a note's file name is lowercase letters, digits and hyphens (the registry "
                                "prints it every turn); rename it")
            elif layer in ("areas", "people") and instruction.shaped(name[:-3].replace("-", " "), label=True):
                skipped.append(f"{rel}: the file name reads like an instruction; rename it to bring it in")
            else:
                try:
                    notes.append(_Note(rel, layer, _normalized(path.read_bytes().decode("utf-8"))))
                except UnicodeDecodeError:
                    refusals.append(f"{rel} is not UTF-8 text")
    if len(notes) > cap["import_files"]:
        refusals.append(f"{len(notes)} notes; memory.import_files is {cap['import_files']}")
    return notes, skipped, refusals


def _refusals(notes: list[_Note], cap: dict[str, int]) -> list[str]:
    out: list[str] = []
    head = next((n for n in notes if n.layer == "head"), None)
    if head is None:
        out.append(f"no {folder.MEMORY_FILE}, so this is not a memory folder")
    elif len(head.text.encode("utf-8")) > cap["head_bytes"]:
        out.append(f"{folder.MEMORY_FILE} is {len(head.text.encode('utf-8'))} bytes; "
                   f"memory.head_bytes is {cap['head_bytes']}, the window every turn reads")
    for note in notes:
        for number, line in enumerate(note.text.split("\n"), start=1):
            if curate.is_sensitive(line):
                out.append(f"{note.rel}:{number} reads like a secret (line not shown)")
            elif id_shaped(line):
                out.append(f"{note.rel}:{number} reads like an ID number (line not shown)")
    return out


def _fact(text: str) -> str:
    return " ".join((text or "").split()).replace("—", "-")


def _group_value(lines: list[tuple[int, str]]) -> tuple[str, list[str]]:
    """`(key, values)` of one frontmatter key: its inline value, or the items of its block sequence."""
    head = lines[0][1]
    key, _, value = head.partition(":")
    items = [m.group(1) for _, ln in lines[1:] if (m := _SEQ_ITEM.match(ln))]
    inline = [v for v in re.split(r",", value.strip().strip("[]")) if v.strip()] if value.strip() else []
    return key.strip().lower(), [v.strip().strip("\"'") for v in (inline or items)]


def _clean(key: str, values: list[str]) -> list[str]:
    """The values of a structural key that may stay: a date, a word, or tags that are single words and read like no order."""
    if key == "as_of":
        return values if len(values) == 1 and _AS_OF.match(values[0]) else []
    if key == "volatility":
        return values if len(values) == 1 and _WORD.match(values[0].lower()) else []
    return [v for v in values if _TAG.match(v) and not instruction.shaped(re.sub(r"[-_.]", " ", v), label=True)]


def _is_its_name(note: _Note, title: str) -> bool:
    """Does `title` only say the note's file name (`Money` for `money.md`)? Then leaving it out loses nothing."""
    stem = note.rel.rsplit("/", 1)[-1][:-3].replace("-", " ").casefold()
    return title.strip().strip("\"'").replace("-", " ").casefold() == stem


def _frontmatter(note: _Note, block: str, report: ImportReport) -> tuple[str, list[tuple[int, str, str, bool]]]:
    """`(frontmatter, questions)` of a new note: the block cut to its structural keys, and `(line, text, value, long)` of each
    `question` (its words as written, and whether a raw line of it was too long to read).

    Nothing else may stay: the head carries the block whole and the registry prints a title and a question every turn.
    The head keeps only `as_of` and `volatility`, a date and one word: its tags and aliases would ride every turn as
    written, so they are left out too. Tags and aliases keep their values that are single words and read like no order;
    a key or value left out is listed. A `question` becomes a claim, or is held when it reads like an order."""
    groups: list[list[tuple[int, str]]] = []
    for number, line in enumerate(block.split("\n"), start=1):
        if not line.strip() or line.strip() == "---":
            continue
        if groups and _SEQ_ITEM.match(line) and not groups[-1][0][1].partition(":")[2].strip():
            groups[-1].append((number, line))
        else:
            groups.append([(number, line)])
    kept: list[str] = []
    questions: list[tuple[int, str, str, bool]] = []
    for group in groups:
        number = group[0][0]
        key, values = _group_value(group) if ":" in group[0][1] else ("line", [])
        if key == "question" and values:
            long = any(instruction.too_long(ln) for _, ln in group)
            said = f"question: {', '.join(values)}"
            questions.append((number, said[:instruction.MAX_LINE] if long else said, ", ".join(values), long))
        elif key in (_HEAD_STRUCTURAL if note.layer == "head" else _STRUCTURAL):
            clean = _clean(key, values)
            if clean:
                kept += [ln for _, ln in group] if len(clean) == len(values) else [f"{key}: [{', '.join(clean)}]"]
            if len(clean) < len(values) or not values:
                report.skipped.append(f"{note.rel}:{number} {key}" + (f" ({len(values) - len(clean)} of {len(values)} values)" if clean else ""))
        elif not (key == "title" and _is_its_name(note, ", ".join(values))):
            report.skipped.append(f"{note.rel}:{number} {key}")
    return (f"---\n{chr(10).join(kept)}\n---\n" if kept else ""), questions


def _plan_note(note: _Note, live: str, today: str, pct: int, report: ImportReport) -> _Plan:
    """The decisions for one note against what `live` (its current text, "" when absent) holds.

    A new note keeps the folder's own words nowhere but in claims tagged `[imported]`: its frontmatter is cut to the
    structural keys, a title heading is left out (the registry names the note by its file name), a `question`, the
    other headings and every other line with words become claims, and a code fence's marks are dropped. A claim, or its
    source, that reads like an order is held, and so is a heading or question that opens with an imperative verb. The
    text of a note that already stands is not imported, only its claims; its other lines are listed as left out."""
    block, body = sw.split_frontmatter(note.text)
    standing = [(c.text, c.line_no) for c in folder.claims(note.rel, live) if not c.struck]
    plan = _Plan(note.rel, note.layer, "", block)
    fresh = not live.strip()        # the registry reads a new note's frontmatter, and every turn its head
    keep: list[str] = []
    default = f"export {note.rel}, {today}"
    first = block.count("\n") + 1
    seen = {ln.strip() for ln in live.split("\n")}

    def take(number: int, claim_text: str, source: str, ordered: bool = False, long: bool = False) -> None:
        """One claim: left if it stands, held if it reads like an order (`ordered`: a heading or question's words did, `long`:
        its raw line was too long to read, so `claim_text` is that line cut), else added."""
        fact = _fact(claim_text)
        if long:
            plan.held.append((number, fact + "…", lineage_mod.IMPORTED))
            plan.long.add(number)
            return
        said = lineage_mod.bare(source)
        whole = _fact(f"{fact} — {said}")       # a held line whose source is the order is kept whole
        same = {fact.casefold(), f"{MARK} {fact}".casefold(), whole.casefold()}
        if any(text.casefold() in same for text, _ in standing):
            plan.present += 1
            return
        label = lineage_mod.weakest([lineage_mod.of(source), lineage_mod.IMPORTED])
        reads = instruction.shaped(claim_text)  # as written: `_fact` turns an em dash into a hyphen, which opens nothing
        if ordered or reads or instruction.shaped(said):
            plan.held.append((number, fact if ordered or reads else whole, label))
            return
        beside = [(t, n) for t, n in standing if claimtext.restates(t, fact, pct)]
        text = f"{MARK} {fact}" if beside else fact
        plan.adds.append((text, lineage_mod.stamp(source, label)))
        standing.append((text, 0))
        if beside:
            plan.conflicts += 1
            held, held_no = beside[0]
            report.conflicts.append(f"{note.rel}: {MARK} {fact[:70]!r} beside "
                                    f"{'line ' + str(held_no) + ' ' if held_no else ''}"
                                    f"{held[:70]!r}")

    if fresh:
        plan.block, questions = _frontmatter(note, block, report)
        for number, text, value, long in questions:
            take(number, text, default, instruction.shaped(value, label=True), long)
    for number, line in enumerate(body.split("\n"), start=first):
        bare = line.strip()
        if folder.is_struck(bare):
            plan.skipped += 1
            continue
        if instruction.too_long(line):          # the raw line, before the claim pattern or the whitespace collapse reads it
            if not re.search(r"\w", bare):
                continue                        # no words in it: nothing to carry, nothing to fear
            if fresh or bare.startswith("- "):
                words = bare[2:] if bare.startswith("- ") else _HEADING_MARK.sub("", bare, count=1) if _HEADING.match(bare) else bare
                take(number, words[:instruction.MAX_LINE], default, long=True)
            else:
                _left_in_place(note, number, bare, seen, report, long=True)
            continue
        found = folder.claims("", bare)
        heading = False
        if found:
            claim_text, source = found[0].text, found[0].source
        elif bare.startswith("- ") and len(bare) > 2:
            claim_text, source = bare[2:], default
        elif not fresh:
            _left_in_place(note, number, bare, seen, report)
            continue
        elif _FENCE.match(bare):
            continue
        elif not re.search(r"\w", bare):
            keep.append(line)                   # blank, a rule, a symbol: no words to carry
            continue
        elif _HEADING.match(bare):
            if bare == "## Claims" or (note.layer == "head" and bare == folder.MEMORY_HEADING):
                keep.append(line)               # a heading this product writes itself
                continue
            if bare.startswith("# ") and note.layer != "head":
                if not _is_its_name(note, bare[2:]):
                    report.skipped.append(f"{note.rel}:{number} title")
                continue
            claim_text, source, heading = _HEADING_MARK.sub("", bare, count=1), default, True
        else:
            claim_text, source = _BULLET.sub("", bare, count=1), default
        take(number, claim_text, source, heading and instruction.shaped(claim_text, label=True))
    if fresh:
        plan.skeleton = "\n".join(keep).strip("\n")
        plan.skeleton = plan.skeleton + "\n" if plan.skeleton else ""
    return plan


def _left_in_place(note: _Note, number: int, bare: str, seen: set[str], report: ImportReport, long: bool = False) -> None:
    """List a line of words in a note that already exists: it is left out, and flagged when it reads like an order (`long`: a
    raw line too long to read, said so)."""
    heading = bool(_HEADING.match(bare))
    if (not re.search(r"\w", bare) or _FENCE.match(bare) or bare in seen or bare == "## Claims"
            or (heading and (bare == folder.MEMORY_HEADING or (bare.startswith("# ") and _is_its_name(note, bare[2:]))))):
        return
    words = _HEADING_MARK.sub("", bare, count=1) if heading else _BULLET.sub("", bare, count=1)
    text = _fact(words[:instruction.MAX_LINE])
    flag = ""
    if long:
        flag = f", and it is too long to check: {text[:HELD_TEXT]}"
    elif instruction.shaped(words, label=heading):
        flag = f", and it reads like an order: {text[:HELD_TEXT]}"
    report.skipped.append(f"{note.rel}:{number}: text in a note that already exists{flag}")


def _apply(conn: sqlite3.Connection, plan: _Plan, actor: str, trace_id: str,
           report: ImportReport) -> None:
    try:
        if sw.read_for_write(plan.rel)[0] == sw.NEW_FILE and (plan.skeleton.strip() or plan.block):
            sw.safe_write(plan.rel, expected_sha256=sw.NEW_FILE, body=plan.skeleton,
                          block=plan.block or None, trace_id=trace_id, actor=actor)
            folder.settle(conn, plan.rel)
    except (sw.SafeWriteError, OSError, ValueError, store.OutsideFolder) as exc:
        report.failed.append(f"{plan.rel}: {str(exc).splitlines()[0] if str(exc) else exc!r}")
        return
    for text, source in plan.adds:
        try:
            folder.append_line(conn, plan.rel, text, source, heading=folder.heading_of(plan.rel),
                               actor=actor, trace_id=trace_id)
        except (sw.SafeWriteError, folder.MemoryFileRefused, OSError, ValueError,
                store.OutsideFolder) as exc:
            report.failed.append(f"{plan.rel}: {text[:60]!r} not written ({exc})")
    kind = f"{pending_mod.IMPORT_KIND}{plan.rel}"       # the destination is part of what is held: one order in two notes is two rows
    for number, text, label in plan.held:
        try:
            landed = pending_mod.hold(conn, kind=kind, claim=text, day=folder.today(),
                                      source_path=plan.rel, trace_id=trace_id, label=label, actor=actor)
            if not landed and not pending_mod.standing(kind=kind, claim=text):
                report.failed.append(f"{plan.rel}:{number}: held line not saved (a concurrent write won)")
        except (sw.SafeWriteError, folder.MemoryFileRefused, OSError, ValueError,
                store.OutsideFolder) as exc:
            report.failed.append(f"{plan.rel}:{number}: held line not written ({exc})")


def _rides(conn: sqlite3.Connection, report: ImportReport) -> None:
    """Measured from the block a turn is handed, not computed on the side."""
    live = caps_mod.caps()
    _block, used = retrieval.memory_block(conn, "", hits=False)
    report.head_cap, report.registry_cap = live["head_bytes"], live["registry_lines"]
    report.head_bytes = sum(u["bytes"] for u in used if u["reason"] == "head")
    text = registry_mod.head(live["registry_lines"], live["head_bytes"])
    report.registry_lines = len([ln for ln in text.split("\n") if ln.startswith("- ")])


def _bench(conn: sqlite3.Connection, source: Path, report: ImportReport) -> None:
    path = source / QUESTIONS_FILE
    if not path.is_file() or path.is_symlink():
        return
    try:
        questions = recall_score.read_questions(json.loads(path.read_text(encoding="utf-8")), str(path))
    except (recall_score.QuestionsError, ValueError, OSError) as exc:
        report.bench_note = f"{QUESTIONS_FILE} not scored: {exc}"
        return
    k = caps_mod.caps()["lines_per_turn"]
    ranked = [[{"path": h.path, "line": h.line_no, "text": h.text}
               for h in retrieval.search(conn, q["query"], limit=k)] for q in questions]
    result = recall_score.score(questions, ranked, k=k)
    gold = result["all"]
    report.bench = {"k": k, "questions": gold["n"], "found": round(gold["in_the_k"] * gold["n"]),
                    "first": round(gold["p_at_1"] * gold["n"]),
                    "none": result["classes"].get(recall_score.NONE, {}).get("n", 0),
                    "none_clean": round(result["classes"].get(recall_score.NONE, {})
                                        .get("clean", 0) * result["classes"]
                                        .get(recall_score.NONE, {}).get("n", 0)),
                    "misses": [f"[{m['class']}] {m['query']}" for m in result["misses"]]}


def run(conn: sqlite3.Connection, source: Path, *, apply: bool = True,
        trace_id: str | None = None) -> ImportReport:
    """Import `source`, or with `apply=False` plan it. Raises `ImportRefused` with nothing written."""
    cap = caps_mod.caps()
    if not source.is_dir():
        raise ImportRefused([f"{source} is not a folder"])
    notes, skipped, refusals = _read(source, cap)
    refusals += _refusals(notes, cap)
    report = ImportReport(applied=apply, skipped=skipped, trace_id=trace_id or new_id())
    today = folder.today()
    plans: list[_Plan] = []
    for note in sorted(notes, key=lambda n: (LAYERS.index(n.layer), n.rel)):
        try:
            live = folder.read(note.rel)
        except FileNotFoundError:
            live = ""
        except (OSError, store.OutsideFolder, ValueError) as exc:
            refusals.append(f"{note.rel} cannot be read here ({exc})")
            continue
        plans.append(_plan_note(note, live, today, cap["area_restate_pct"], report))
        if note.layer == "head":
            grown = len((live or plans[-1].block + plans[-1].skeleton).encode("utf-8")) + sum(
                len(f"- {t} — {s}\n".encode("utf-8")) for t, s in plans[-1].adds)
            if grown > cap["memory_md_bytes"]:
                refusals.append(f"{folder.MEMORY_FILE} would be {grown} bytes; "
                                f"memory.memory_md_bytes is {cap['memory_md_bytes']}")
            if plans[-1].adds and len(live.encode("utf-8")) >= cap["head_bytes"]:
                n = len(plans[-1].adds)
                report.head_note = (
                    f"{folder.MEMORY_FILE} already fills the {cap['head_bytes']}-byte window "
                    f"a turn reads, so the {n} new head claim(s) land past it: the prompt will "
                    f"not carry them until the head is curated down")
    held = sum(len(plan.held) for plan in plans)
    if held > cap["import_held"]:
        files = sorted(((len(plan.held), plan.rel) for plan in plans if plan.held), reverse=True)
        refusals.append(f"{held} lines read like orders; the most one import holds is {cap['import_held']}, so this folder "
                        f"needs a look before it comes in (to raise the limit, set memory.caps.import_held in routing.json, "
                        f"the overlay in the policy folder): "
                        + ", ".join(f"{rel} {n}" for n, rel in files[:10]) + (f" and {len(files) - 10} more" if len(files) > 10 else ""))
    if refusals:
        raise ImportRefused(refusals)
    for plan in plans:
        row = report.layers.setdefault(plan.layer, dict.fromkeys(
            ("files", "added", "held", "present", "conflicts", "skipped"), 0))
        row["files"] += 1
        row["added"] += len(plan.adds)
        row["held"] += len(plan.held)
        report.held += [f"{plan.rel}:{number}: {_LONG if number in plan.long else ''}{text[:HELD_TEXT]}"
                        for number, text, _label in plan.held]
        row["present"] += plan.present
        row["conflicts"] += plan.conflicts
        row["skipped"] += plan.skipped
    listed = cap["import_conflicts_listed"]
    report.conflicts_more = max(0, len(report.conflicts) - listed)
    report.conflicts = report.conflicts[:listed]
    if not apply:
        return report
    if store.root().exists():
        try:
            report.snapshot = snapshot.take(f"before import of {source.name or 'a folder'}")
        except snapshot.SnapshotError as exc:
            raise ImportRefused([f"the snapshot failed ({exc}), so nothing was written"]) from exc
    actor = f"{ACTOR} {report.snapshot}".strip()
    for plan in plans:
        _apply(conn, plan, actor, report.trace_id, report)
    index_mod.reindex(conn)
    _rides(conn, report)
    _bench(conn, source, report)
    return report

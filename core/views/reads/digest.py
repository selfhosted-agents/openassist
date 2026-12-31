"""The morning digest: what memory changed in the night, as at most five lines the owner can undo.

BUILT ON READ, NO TABLE AND NO JOB. A line is one claim the night changed (`docs/specs/feel.md`): Learned (a promotion, a person's copy, a filing into an area note, a claim a chat or an import added),
Updated (a strike paired with the promotion built on the day claim it names, a merge, or an area line rewritten to restate one), Let go (a strike left unpaired, a lone merge strike, a claim a chat
removed) and Didn't finish (the clock's curate run did not end well). The night is `slept.night`; the owner's own writes, a run they started by hand, a strike that follows their own forget and a trace already reverted are left out.

PAIRING IS RECORDED, NEVER GUESSED: a curate strike names the day claim that replaced it (`fate.superseded_by`) and the promotion built on that claim carries its id (`parent_of`). One promotion
makes an Updated line; none or two make a Let go beside a Learned, since shared words cannot say which line replaced which.

A LINE'S STATE compares its claim now with how the night left it: `open`, `undone`, `wrong` (from the strike's reason), `restored` (a Let go whose words stand again) or `changed` (anything else).
`olds` is what an Updated line's acts put back; it stays on the server.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from core.memory import ports as memory_types
from core.memory.factory import service as memory_service
from core.util.fingerprint import sha256_hex
from core.views.reads import memory as memory_reads
from core.views.reads import push, slept

__all__ = ["MAX_LINES", "AGREEMENT_DAYS", "Line", "Night", "of_night"]

#: The kinds, in the order a card ranks them: a change to what memory knew is riskier than a new fact.
KINDS = ("stopped", "updated", "let_go", "learned")
MAX_LINES = 5
#: The window of the footer's "Last 7 days".
AGREEMENT_DAYS = 7
#: The task that curates, as `job_runs` and `memory_changes` name it.
CURATE_JOB = "curate"
#: How many feed rows a night reads at most (a chat's trace is one row).
_FEED = 200
#: The states of a line whose act has been done: a second press writes nothing.
SETTLED = ("undone", "wrong", "restored")

_COUNTED = ("promoted", "person-file", "area-file", "area-rewrite", "struck", "consolidated")
_HOLD = "pending-head"
#: The notes a write of a chat may touch that hold no claims of the night: the index, and the held lines a yes has not made claims yet.
_NOT_CLAIMS = ("INDEX.md", memory_types.PENDING_FILE)
_PLACES = ((memory_types.MEMORY_FILE, 0), ("memory/people/", 1), ("memory/areas/", 2))
_NOT_DONE = ("running", "queued")


@dataclass(frozen=True)
class Line:
    kind: str
    text: str
    where: str
    by: str
    run: str
    claim_id: str | None
    state: str
    was: str = ""
    olds: tuple[str, ...] = ()

    @property
    def id(self) -> str:
        """Stable across reads: a promotion and its person's copy differ, as they have different claims."""
        return "dg_" + sha256_hex(f"{self.run}\0{self.kind}\0{self.claim_id or ''}")[:16]

    def public(self) -> dict:
        shown = {"id": self.id, "kind": self.kind, "text": self.text, "where": self.where, "by": self.by, "run": self.run,
                 "claim_id": self.claim_id, "state": self.state}
        return {**shown, "was": self.was} if self.was else shown


@dataclass(frozen=True)
class Night:
    from_ms: int
    to_ms: int
    lines: tuple[Line, ...]     # every line the night has, ranked: the card shows the first `MAX_LINES`
    held: int
    agreement: dict | None
    newest: str = ""            # the id of the line made last: a close hides the lines it saw, so a later one reopens the card

    def find(self, line_id: str) -> Line | None:
        return next((line for line in self.lines if line.id == line_id), None)

    def public(self) -> dict:
        return {"night": {"from_ms": self.from_ms, "to_ms": self.to_ms, "newest": self.newest},
                "lines": [line.public() for line in self.lines[:MAX_LINES]], "more": max(0, len(self.lines) - MAX_LINES),
                "held": self.held, "agreement": self.agreement}


@dataclass(frozen=True)
class _Seen:
    """One change before its claim is looked for: where it stands, how its line reads, and the strikes it replaced."""

    kind: str
    path: str
    text: str
    by: str
    run: str
    when: int
    source: str = ""
    why: str = ""
    olds: tuple[tuple[str, str], ...] = ()      # (text, why) of the lines an Updated line replaced


class _Notes:
    """Each note's claims with their ids, read once."""

    def __init__(self, memory: memory_types.MemoryService) -> None:
        self._memory = memory
        self._read: dict[str, list[tuple[str, memory_types.Claim]]] = {}

    def of(self, path: str) -> list[tuple[str, memory_types.Claim]]:
        if path not in self._read:
            try:
                text = self._memory.read_note(path)
            except (FileNotFoundError, memory_types.MemoryServiceError):
                text = ""
            claims = self._memory.note_claims(path, text)
            pins = memory_types.pins_of(path, text)
            ids = memory_types.claim_ids(path, [c.text for c in claims], [c.line_no in pins for c in claims])
            self._read[path] = list(zip(ids, claims, strict=True))
        return self._read[path]

    def find(self, path: str, text: str, *, struck: bool, source: str = "", why: str | None = None) -> tuple[str, memory_types.Claim] | None:
        words, origin = memory_types.normalise(text), memory_types.normalise(source)
        return next(((cid, c) for cid, c in self.of(path)
                     if c.struck == struck and memory_types.normalise(c.text) == words
                     and (not source or memory_types.normalise(c.source) == origin)
                     and (why is None or c.struck_why == why)), None)


class _Writes:
    """What each write of a run put in and took out, read once."""

    def __init__(self, memory: memory_types.MemoryService) -> None:
        self._memory = memory
        self._seen: dict[str, tuple[memory_types.ChangeEdit, int]] = {}

    def edit(self, audit_id: str) -> tuple[memory_types.ChangeEdit, int]:
        """`(edit, committed_ms)`; an empty edit for a diff no longer kept."""
        if audit_id not in self._seen:
            detail = self._memory.memory_write_detail(audit_id) or {}
            self._seen[audit_id] = (memory_types.parse_change(detail.get("diff")), detail.get("committed_ms") or 0)
        return self._seen[audit_id]


def _place(path: str) -> int:
    return next((rank for prefix, rank in _PLACES if path == prefix or path.startswith(prefix)), 3)


def _stopped(clock: dict, conn: sqlite3.Connection) -> list[_Seen]:
    status = clock["status"]
    if status.startswith("ok") or status in _NOT_DONE:
        return []
    row = conn.execute("SELECT output FROM runs WHERE trace_id = ?", (clock["trace_id"],)).fetchone()
    said = memory_types.run_sentence(status, wrote=False, output=(row["output"] if row else "") or "")
    return [_Seen("stopped", "", said, "curator", clock["trace_id"], clock["scheduled_for"])]


def _curated(conn: sqlite3.Connection, writes: _Writes, run: str) -> tuple[list[_Seen], list[str]]:
    """The clock's run as changes, and the claims it held for the owner's yes."""
    found, held = [], []
    promoted: dict[str, list[tuple[str, str, str, int]]] = {}       # a day claim's id -> (text, path, source, when) of the promotions built on it
    strikes: list[tuple[str, str, str, int]] = []                   # (text, path, why, when)
    merges: dict[str, list[dict]] = {}
    for d in memory_reads.decisions_of(conn, run):
        if d["decision"] == _HOLD:
            held.append(d["claim"])
        if d["decision"] not in _COUNTED or not d["audit_id"] or d["reverted"]:
            continue
        edit, when = writes.edit(d["audit_id"])
        path = d.get("path", "")
        if d["decision"] == "consolidated":
            merges.setdefault(d["audit_id"], []).append(d)
        elif d["decision"] == "struck":
            why = next((w for t, w in edit.removed if t == d["claim"]), "")
            if not memory_types.fate.routine(why):
                strikes.append((d["claim"], path, why, when))
        else:
            source = next((s for t, s in edit.added if t == d["claim"]), "")
            if d["decision"] == "area-rewrite" and len(edit.removed) == 1:
                # An area line that restated one: its strike stays in the note, so the old words can be put back.
                found.append(_Seen("updated", path, d["claim"], "curator", run, when, source=source, olds=tuple(edit.removed)))
                continue
            found.append(_Seen("learned", path, d["claim"], "curator", run, when, source=source))
            if d["decision"] == "promoted":
                promoted.setdefault(memory_types.parent_of(source), []).append((d["claim"], path, source, when))
    for text, path, why, when in strikes:
        built = promoted.get(sid, []) if (sid := memory_types.fate.superseded_by(why)) else []       # a strike that names no claim pairs with none
        if len(built) == 1:
            new, new_path, source, new_when = built.pop()
            found = [s for s in found if not (s.text == new and s.path == new_path and s.source == source)]
            found.append(_Seen("updated", new_path, new, "curator", run, new_when, source=source, olds=((text, why),)))
        else:
            found.append(_Seen("let_go", path, text, "curator", run, when, why=why))
    for audit_id, group in merges.items():
        edit, when = writes.edit(audit_id)
        path = group[0].get("path", "")
        if len(edit.added) == 1 and len(edit.removed) >= 2:
            (text, source), = edit.added
            found.append(_Seen("updated", path, text, "curator", run, when, source=source, olds=tuple(edit.removed)))
        elif len(group) == 1 and len(edit.removed) == 1 and not edit.added:
            found.append(_Seen("let_go", path, group[0]["claim"], "curator", run, when, why=edit.removed[0][1]))
    return found, held


def _chats(conn: sqlite3.Connection, memory: memory_types.MemoryService, writes: _Writes, begin: int, end: int) -> list[_Seen]:
    """What a chat or an import added and took out in the night: the feed's rows that are neither the owner's nor the curator's nor undone."""
    found = []
    for row in memory_reads.memory_changes(conn, memory, job=CURATE_JOB, limit=_FEED, between=(begin, end)):
        if row["by"] not in ("assistant", "system") or row["reverted"]:
            continue
        for write in memory.memory_writes(trace_id=row["run"], limit=_FEED):
            if write["reverts_audit_id"] or not write["committed"] or write["path"] in _NOT_CLAIMS or write["path"].startswith("sources/"):
                continue
            edit, when = writes.edit(write["audit_id"])
            if not begin <= when <= end:        # a chat that kept writing past the night's edge: only what it wrote inside is the night's
                continue
            found += [_Seen("learned", write["path"], t, row["by"], row["run"], when, source=s) for t, s in edit.added]
            found += [_Seen("let_go", write["path"], t, row["by"], row["run"], when, why=w) for t, w in edit.removed if w != "deleted"]
    return found


def _line(notes: _Notes, seen: _Seen) -> Line:
    if seen.kind == "stopped":
        return Line("stopped", seen.text, "", seen.by, seen.run, None, "open")
    if seen.kind == "let_go":
        return _let_go(notes, seen)
    live = notes.find(seen.path, seen.text, struck=False, source=seen.source)
    struck = None if live else notes.find(seen.path, seen.text, struck=True, source=seen.source)
    found = live or struck
    claim_id = found[0] if found else memory_types.claim_ids(seen.path, [seen.text])[0]
    state = "open" if live else (memory_types.fate.owner_word(struck[1].struck_why) or "changed") if struck else "changed"
    olds = [notes.find(seen.path, text, struck=True, why=why) for text, why in seen.olds]
    if state == "open" and not all(olds):
        state = "changed"           # an input the owner or a later run edited or removed cannot be put back, so the act would restore part and strike the rest
    return Line(seen.kind, seen.text, seen.path, seen.by, seen.run, claim_id, state,
                was="; ".join(text for text, _ in seen.olds), olds=tuple(old[0] for old in olds if old))


def _let_go(notes: _Notes, seen: _Seen) -> Line:
    struck = notes.find(seen.path, seen.text, struck=True, why=seen.why)
    claim_id = struck[0] if struck else memory_types.claim_ids(seen.path, [seen.text])[0]
    state = "restored" if notes.find(seen.path, seen.text, struck=False) else "open" if struck else "changed"
    return Line("let_go", seen.text, seen.path, seen.by, seen.run, claim_id, state)


def _rank(changes: list[tuple[Line, int]]) -> list[Line]:
    """One line of each kind present first, in the order of `KINDS`; then the rest by kind, place and newest. The first `MAX_LINES` are what the card shows."""
    order = sorted(changes, key=lambda pair: (KINDS.index(pair[0].kind), _place(pair[0].where), -pair[1]))
    firsts: dict[str, int] = {}
    for i, (line, _) in enumerate(order):
        firsts.setdefault(line.kind, i)
    rest = [i for i in range(len(order)) if i not in firsts.values()]
    room = MAX_LINES - len(firsts)
    return [order[i][0] for i in sorted([*firsts.values(), *rest[:room]]) + rest[room:]]


_AGREED: dict[tuple, dict | None] = {}
#: The actor of a write the digest's "That's wrong" made (`claimrows.actor_of`), whoever wrote the line.
_WRONG_ACTOR = "owner:digest:wrong"


def _nights(zone: ZoneInfo, begin: int) -> list[tuple[int, int]]:
    """The footer's window: the night that began at `begin` and the ones before it, `AGREEMENT_DAYS` in all, newest first."""
    out = [slept.night(zone, begin)]
    while len(out) < AGREEMENT_DAYS:
        out.append(slept.night(zone, out[-1][0] - 1))
    return out


def _agreement(conn: sqlite3.Connection, memory: memory_types.MemoryService, zone: ZoneInfo, ranked: list[Line], parts: tuple[_Writes, _Notes],
               begin: int) -> dict | None:
    """The footer's figures: THE CARD'S OWN COUNT over the last seven nights (a Learned or Updated line, whoever made it) and the "That's wrong" acts since the oldest began,
    kept for the night and the memory's revision so the nights are read once, not on every visit."""
    key = (str(memory.memory_root()), str(zone), begin, push.revisions(conn)["memory"])
    if key not in _AGREED:
        _AGREED.clear()
        nights = _nights(zone, begin)
        earlier = [line for b, e in nights[1:] for line, _ in _night(conn, memory, *parts, b, e)[0]]
        learned = sum(1 for line in [*ranked, *earlier] if line.kind in ("learned", "updated"))
        marks = conn.execute("SELECT audit_id, trace_id FROM memory_writes WHERE actor = ? AND committed_ms >= ?", (_WRONG_ACTOR, nights[-1][0])).fetchall()
        taken_back = memory_reads.reverted_of(conn, [audit_id for audit_id, _ in marks])      # a committed undo, unless that was undone in turn
        wrong = len({trace_id for audit_id, trace_id in marks if not taken_back[audit_id]})
        _AGREED[key] = {"days": AGREEMENT_DAYS, "learned": learned, "wrong": wrong} if learned else None
    return _AGREED[key]


def _night(conn: sqlite3.Connection, memory: memory_types.MemoryService, writes: _Writes, notes: _Notes, begin: int, end: int) -> tuple[list[tuple[Line, int]], list[str]]:
    """The lines a night made, each with when, and the claims the clock's run held for the owner's yes."""
    clock = next((r for r in slept.runs(conn, begin, end) if r["job"] == CURATE_JOB), None)
    seen: list[_Seen] = []
    held: list[str] = []
    if clock is not None:
        # A run that did not finish can still have curated: extraction failing does not stop curation, so what it decided keeps its lines beside the stopped one.
        seen = _stopped(clock, conn)
        curated, held = _curated(conn, writes, clock["trace_id"])
        seen += curated
    seen += _chats(conn, memory, writes, begin, end)
    return [(_line(notes, s), s.when) for s in seen], held


def _asks_a_yes(held: memory_types.HeldClaim) -> bool:
    """Whether Memory › Suggestions draws a Keep that works for it: a kind `pending.decide` keeps (`KEEPABLE_KINDS`), and not a line built from outside, which is only
    ever discarded (`fromOutside` in `frontend/src/surfaces/memory/context.ts`)."""
    return held.kind.startswith(memory_types.KEEPABLE_KINDS) and (held.lineage != memory_types.LINEAGE_DERIVED or held.kind.startswith("person "))


def of_night(conn: sqlite3.Connection, zone: ZoneInfo, now: int, *, footer: bool = True) -> Night:
    """The most recent night's digest as it stands at `now`; `footer` False leaves the week's figures out (an act reads the lines alone)."""
    memory = memory_service(conn)
    begin, end = slept.night(zone, now)
    parts = (_Writes(memory), _Notes(memory))
    changes, held = _night(conn, memory, *parts, begin, end)
    ranked = _rank(changes)
    asking = {memory_types.normalise(h.claim) for h in memory.held_claims() if _asks_a_yes(h)}
    waiting = {memory_types.normalise(claim) for claim in held} & asking
    newest = max(changes, key=lambda pair: pair[1])[0].id if changes else ""
    return Night(begin, end, tuple(ranked), len(waiting), _agreement(conn, memory, zone, ranked, parts, begin) if footer else None, newest)

"""Curation's quality, measured by the owner's own edits: no model, no judge.

Over `memory_writes` and its diffs, for a window of days:

* Promoted: `MEMORY.md` lines the curator added.
* False promotions: curator lines an owner write struck, edited or removed in the window, split by the
  strike's stated reason (wrong / stale / private / `unstated`). Moves, re-tags, merges and snapshot
  restores do not count; an owner revert does.
* Restored: curator strikes the digest's acts put back, split `wrong` and `undone` by the write's actor.
* Misses: claims the owner appended that a day note the curator had already read said
  (`containment` both ways); appends the curator also promoted are duplicates.

Unreadable diffs are counted and named "(N writes unreadable)"; altered ones are used and named.
`compute` returns the dict and its one-line `line`. Nothing here writes.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone

from core.memory.domain import claimtext
from core.memory.domain import fate
from core.memory.adapters import clock
from core.memory.app import curate as curate_mod
from core.memory.adapters import folder
from core.memory.app import pending as pending_mod
from core.memory.app import quality as quality_mod
from core.memory.adapters import writes as writes_mod
from core.types import now_ms

__all__ = ["compute", "REASONS"]

_DAY_MS = 86_400_000
#: Words a strike's stated reason is split on, first match wins; none is `unstated`, never guessed.
_REASON_WORDS = (
    ("private", ("private", "confidential", "sensitive", "personal", "not mine to", "someone else")),
    ("wrong", ("wrong", "incorrect", "untrue", "not true", "false", "mistake", "never said")),
    ("stale", ("stale", "outdated", "out of date", "no longer", "old", "changed", "moved")),
)
#: Each phrase matched as whole words, never inside a longer one ("told", "household").
_REASON_RE = tuple((name, re.compile(r"\b(?:" + "|".join(re.escape(w) for w in words) + r")\b"))
                   for name, words in _REASON_WORDS)
REASONS = tuple(name for name, _ in _REASON_WORDS) + ("unstated",)
_CURATED = re.compile(r"(?:\[[\w-]+\]\s*)?curation, from (memory/\d{4}-\d{2}-\d{2}\.md)")
_WHY = re.compile(r"~~ superseded \d{4}-\d{2}-\d{2}(?: \((?P<why>.*)\))?\s*$")


def _digest_word(actor: str) -> str:
    """`wrong` or `undone` for a write the digest's acts made, else '' (`claimrows.actor_of`)."""
    head, _, word = actor.partition(":digest:")
    return word if head == "owner" and word in (fate.WRONG, fate.UNDONE) else ""


def _is_owner(actor: str) -> bool:
    return actor.split(":", 1)[0] == "owner" and not actor.startswith("owner:restore")


def _reason(why: str | None) -> str:
    said = (why or "").casefold()
    for name, pattern in _REASON_RE:
        if pattern.search(said):
            return name
    return "unstated"


def _diff_lines(conn: sqlite3.Connection, audit_id: str, unreadable: set[str] | None = None,
                altered: set[str] | None = None) -> tuple[list[str], list[str]]:
    """`(removed, added)` lines of one retained diff; unreadable ones go to `unreadable`, altered ones are used and go to `altered`."""
    detail = writes_mod.memory_write_detail(conn, audit_id)
    diff = (detail or {}).get("diff")
    if diff is None and unreadable is not None:
        unreadable.add(audit_id)
    if diff is not None and altered is not None and detail["diff_intact"] is False:
        altered.add(audit_id)
    diff = diff or ""
    removed, added = [], []
    for line in diff.split("\n"):
        if line.startswith(("---", "+++")):
            continue
        if line.startswith("-"):
            removed.append(line[1:])
        elif line.startswith("+"):
            added.append(line[1:])
    return removed, added


def _claims(lines: list[str]) -> list[folder.Claim]:
    return folder.claims(folder.MEMORY_FILE, "\n".join(lines))


def _day(ms: int) -> str:
    return clock.memory_day(datetime.fromtimestamp(ms / 1000, tz=timezone.utc), days_ago=0)


def _days_read(conn: sqlite3.Connection, start: int, end: int,
               curator_rows: list[sqlite3.Row], unreadable: set[str],
               altered: set[str]) -> dict[str, int]:
    """`day -> earliest ms the curator read it` inside the window."""
    days: dict[str, int] = {}

    def seen(day: str, ms: int) -> None:
        days[day] = min(ms, days.get(day, ms))

    for row in curator_rows:
        _, added = _diff_lines(conn, row["audit_id"], unreadable, altered)
        for line in added:
            for found in _CURATED.finditer(line):
                seen(found.group(1)[len("memory/"):-len(".md")], row["intent_ms"])
    for (started,) in conn.execute(
            "SELECT started_ts FROM runs WHERE job = ? AND status = 'ok' "
            "AND started_ts >= ? AND started_ts <= ?", ("curate", start, end)):
        seen(clock.memory_day(datetime.fromtimestamp(started / 1000, tz=timezone.utc)), started)
    return days


def compute(conn: sqlite3.Connection, *, days: int | None = None,
            now: int | None = None) -> dict:
    """The agreement for the last `days` days (`memory.quality.agreement_days` by default)."""
    days = days if days is not None else quality_mod.agreement_days()
    end = now if now is not None else now_ms()
    start = end - days * _DAY_MS
    rows = conn.execute(
        "SELECT audit_id, actor, path, intent_ms FROM memory_writes WHERE committed_ms IS NOT NULL "
        "AND intent_ms >= ? AND intent_ms <= ? ORDER BY intent_ms, rowid", (start, end)).fetchall()
    head = [r for r in rows if r["path"].casefold() == folder.MEMORY_FILE.casefold()]
    curator = [r for r in rows if r["actor"].split(":", 1)[0] == "curation"]

    unreadable: set[str] = set()
    altered: set[str] = set()           # a set: a head row passes through `_diff_lines` twice
    when = {r["audit_id"]: r["intent_ms"] for r in rows}
    promoted: list[str] = []
    unattended: set[str] = set()        # promoted by an unattended run
    for row in (r for r in head if r["actor"].split(":", 1)[0] == "curation"):
        _, added = _diff_lines(conn, row["audit_id"], unreadable, altered)
        found = [c.text for c in _claims(added) if not c.struck and _CURATED.search(c.source)]
        promoted += found
        if row["actor"] == pending_mod.UNATTENDED_ACTOR:
            unattended.update(t.casefold() for t in found)

    restored = dict.fromkeys((fate.WRONG, fate.UNDONE), 0)
    struck_items: list[dict] = []
    appended: list[tuple[str, str]] = []            # (audit_id, claim text)
    for row in (r for r in head if _is_owner(r["actor"])):
        removed, added = _diff_lines(conn, row["audit_id"], unreadable, altered)
        gone = [c for c in _claims(removed) if not c.struck and _CURATED.search(c.source)]
        gone_texts = {c.text.casefold() for c in _claims(removed) if not c.struck}
        now_struck = {}
        for line in added:
            hit = _WHY.search(line)
            if hit:
                now_struck[line] = hit.group("why")
        live = [c for c in _claims(added) if not c.struck]
        word = _digest_word(row["actor"])
        if word:
            restored[word] += sum(1 for c in live if c.text.casefold() not in gone_texts)
        taken: set[int] = set()
        for held in gone:
            struck_line = next((l for l in now_struck if held.text in l and held.source in l), None)
            if struck_line is not None:
                kind, why = "struck", now_struck[struck_line]
            elif any(c.text == held.text for c in live):
                continue            # moved or re-tagged, not struck
            else:
                twin = next((i for i, c in enumerate(live)
                             if i not in taken and c.text != held.text
                             and claimtext.related(held.text, c.text)), None)
                if twin is not None:
                    taken.add(twin)
                kind, why = ("replaced" if twin is not None else "removed"), None
            struck_items.append({"audit_id": row["audit_id"], "claim": held.text,
                                 "kind": kind, "reason": _reason(why)})
        appended += [(row["audit_id"], c.text) for i, c in enumerate(live)
                     if i not in taken and not _CURATED.search(c.source)
                     and c.text.casefold() not in gone_texts]

    read = _days_read(conn, start, end, curator, unreadable, altered)
    cover = quality_mod.evidence_cover()
    said: list[tuple[str, int]] = []
    for day, first in sorted(read.items()):
        said += [(c.text, first) for c in folder.claims(folder.daily_path(day)) if not c.struck]
    miss_items = []
    for audit_id, text in appended:
        if any(claimtext.containment(text, p) >= curate_mod.ECHO_AT for p in promoted):
            continue
        if any(first < when[audit_id]
               and claimtext.containment(text, s) >= curate_mod.ECHO_AT
               and claimtext.containment(s, text) >= cover for s, first in said):
            miss_items.append({"audit_id": audit_id, "claim": text})

    struck = {name: sum(1 for i in struck_items if i["reason"] == name) for name in REASONS}
    struck.update(total=len(struck_items), items=struck_items)
    auto = {"promoted": len(unattended),
            "struck": sum(1 for i in struck_items if i["claim"].casefold() in unattended)}
    result = {"window": {"from": _day(start), "to": _day(end), "days": days},
              "promoted": len(promoted), "struck": struck, "unattended": auto,
              "restored": {**restored, "total": sum(restored.values())},
              "misses": {"total": len(miss_items), "items": miss_items},
              "unreadable": len(unreadable), "altered": len(altered)}
    split = ", ".join(f"{name} {struck[name]}" for name in REASONS if struck[name])
    auto_note = f" ({auto['promoted']} unattended, {auto['struck']} struck)" if unattended else ""
    result["line"] = (
        f"curation agreement {result['window']['from']}..{result['window']['to']}: "
        f"{len(promoted)} promoted{auto_note}, {len(struck_items)} struck by you"
        f"{f' ({split})' if split else ''}, "
        f"{len(miss_items)} of your own additions the curator had evidence for"
        f"{f' ({len(unreadable)} writes unreadable)' if unreadable else ''}"
        f"{f' ({len(altered)} diffs altered)' if altered else ''}")
    return result

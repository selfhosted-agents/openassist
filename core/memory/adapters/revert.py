"""Undo one memory write, from its own audit trail.

Scheduled jobs rewrite notes without a tap, on condition that every write can be undone in one command.

A revert reverses the retained diff and then proves it: the reconstruction is hashed against the
write's `sha256_before`, so it restores exactly those bytes or refuses; nothing inferred is written.
If the note changed after the write, it refuses rather than throw that edit away. The revert is itself a
write (its own row and diff), so it can be reverted, except a revert of a revert on MEMORY.md, which
would put back what the owner undid. The restored path is re-indexed here (`_fold`), as `folder._settle`
does for every other write.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from core.memory.adapters import folder as folder_mod
from core.memory.adapters import safe_write as sw
from core.memory.adapters import write_audit as _audit
from core.memory.adapters import index as index_mod
from core.memory.adapters import writes as writes_mod
from core.types import now_ms
from core.util.fingerprint import sha256_hex

__all__ = ["RevertError", "reverse_apply", "revert", "revert_trace", "Reverted", "loadable"]

_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


class RevertError(Exception):
    """The revert did not happen, and nothing was written."""


@dataclass
class Reverted:
    audit_id: str
    path: str
    restored_sha256: str
    new_audit_id: str
    removed: bool = False  # a create's inverse unlinks the note; nothing was restored

    def render(self) -> str:
        what = (f"removed {self.path}" if self.removed
                else f"reverted {self.path} to {self.restored_sha256[:12]}…")
        return (f"{what} (undo of {self.audit_id}, recorded as {self.new_audit_id})")


def reverse_apply(diff: str, current: str) -> str:
    """`current` with the diff undone; `RevertError` when a hunk's context does not match the file.

    `\\ No newline at end of file` modifies the line before it, never content.
    """
    after = _audit._lines(current)
    out: list[str] = []
    cursor = 0                       # index into `after`
    lines = _audit._lines(diff)
    i = 0
    seen_hunk = False

    while i < len(lines):
        raw = lines[i]
        match = _HUNK.match(raw)
        if match is None:
            i += 1
            continue
        seen_hunk = True
        start_after = int(match.group(3))
        # A hunk deleting at position 0 is `+0,0`; others are 1-based, so clamp.
        start_index = max(0, start_after - 1)
        if start_index < cursor:
            raise RevertError("hunks are out of order — this is not a diff of this file")
        out.extend(after[cursor:start_index])
        cursor = start_index
        i += 1

        while i < len(lines):
            line = lines[i]
            if _HUNK.match(line):
                break
            if line.startswith("\\"):
                i += 1
                continue          # consumed as a modifier on the line before it, see below
            tag, text = line[:1], line[1:]
            # The marker follows a line `_diff_text` wrote with an added newline; taking it off
            # restores a note whose last line has no terminator.
            if (i + 1 < len(lines) and lines[i + 1].startswith("\\")
                    and text.endswith("\n")):
                text = text[:-1]
            if tag == " ":
                if cursor >= len(after) or after[cursor] != text:
                    raise RevertError(
                        f"context does not match the file at line {cursor + 1} — the note "
                        f"has changed since this write")
                out.append(text)
                cursor += 1
            elif tag == "+":
                # A line the write ADDED: present in the file now, absent from the result.
                if cursor >= len(after) or after[cursor] != text:
                    raise RevertError(
                        f"line {cursor + 1} is not what this write added — the note has "
                        f"changed since")
                cursor += 1
            elif tag == "-":
                out.append(text)      # a line the write REMOVED: put it back
            else:
                raise RevertError(f"unreadable diff line {line[:40]!r}")
            i += 1

    if not seen_hunk:
        raise RevertError("the retained diff has no hunks — nothing to reverse")
    out.extend(after[cursor:])
    return "".join(out)


def _diff_for(record: dict) -> str:
    """The retained diff: inlined in the record when it was small, a sidecar when not."""
    inline = record.get("diff")
    if isinstance(inline, str) and inline:
        return inline
    path = record.get("diff_path")
    if not path:
        raise RevertError("this write kept no diff, so there is nothing to reverse")
    try:
        # Bytes, then decode: `read_text` folds CRLF, and the diff of a CRLF note would hash differently.
        text = Path(path).read_bytes().decode("utf-8")
    except OSError as exc:
        raise RevertError(f"the retained diff is unreadable: {exc}") from None
    except UnicodeDecodeError as exc:
        raise RevertError(f"the retained diff is not valid UTF-8: {exc}") from None
    expected = record.get("diff_sha256")
    if expected and sha256_hex(text) != expected:
        raise RevertError(
            "the retained diff does not match the hash recorded with it — refusing to "
            "reverse a diff that has been altered since the write")
    return text


def _expired(conn: sqlite3.Connection | None, audit_id: str) -> bool:
    """True when the write is one `memory_writes` knows and is past the days its undo history is kept (`write_audit.prune`): its audit record is gone because it was pruned."""
    if conn is None:
        return False
    row = conn.execute("SELECT intent_ms FROM memory_writes WHERE audit_id = ?", (audit_id,)).fetchone()
    return row is not None and int(row[0]) < now_ms() - _audit.RETENTION_DAYS * 86_400_000


def _commit_record(audit_id: str) -> dict:
    records = _audit.audit_records(audit_id)
    if not records:
        raise RevertError(f"no audit record for {audit_id}")
    for record in reversed(records):
        if record.get("phase") == "commit":
            return record
    # An intent with no commit may never have happened; reverting it would destroy content.
    raise RevertError(
        f"{audit_id} has an intent record but no commit — the write did not complete, so "
        f"there is nothing to undo. Compare the note against `sha256_before` by hand.")


def revert(conn: sqlite3.Connection | None, audit_id: str, *, trace_id: str,
           actor: str | None = None) -> Reverted:
    """Put one note back the way it was before `audit_id`, or refuse.

    A `create`'s inverse removes the note (`safe_delete`, audited with `reverts_audit_id`), the one road
    that can remove a head file. A `delete`'s inverse re-creates it from the retained diff as an ordinary
    create. The `MEMORY_WRITERS` gate applies here too, since this writes through `safe_write` directly;
    `actor` defaults to `owner:revert`.
    """
    actor = actor or "owner:revert"
    try:
        record = _commit_record(audit_id)
    except RevertError:
        if _expired(conn, audit_id):
            raise RevertError(f"This change is older than {_audit.RETENTION_DAYS} days, so it can no longer be undone.") from None
        raise
    relative = record["path"]
    op = record.get("op") or ("create" if record.get("created_note") else "write")
    if op not in ("write", "create", "delete"):
        raise RevertError(f"{audit_id}: no inverse is defined for op {op!r}")
    try:
        folder_mod._may_write(relative, actor)
    except PermissionError as exc:
        raise RevertError(str(exc)) from None
    if record.get("reverts_audit_id") and relative == folder_mod.MEMORY_FILE:
        raise RevertError(f"{audit_id} is itself an undo of a MEMORY.md write; redoing it would put back "
                          f"what you undid. Make the edit again by hand. Nothing was written.")

    current_sha, block, body = sw.read_for_write(relative)
    # A delete records `GONE` as "after", but disk then reads as `NEW_FILE`: one state, two names.
    expected_after = sw.NEW_FILE if op == "delete" else record.get("sha256_after")
    if (current_sha != expected_after and relative == folder_mod.PENDING_FILE and op != "delete"
            and _added_claims(_diff_for(record))):
        return _unhold(conn, record, audit_id, trace_id=trace_id, actor=actor)
    if current_sha != expected_after:
        raise RevertError(
            f"{relative} has changed since that write "
            f"({str(record.get('sha256_after'))[:12]}… → {current_sha[:12]}…). Reverting now "
            f"would throw away whatever changed it. Nothing was written.")

    if op == "create":
        # A create's inverse is an unlink; `safe_delete` re-verifies the sha under its lock and keeps the diff.
        try:
            receipt = sw.safe_delete(
                relative,
                expected_sha256=current_sha,
                trace_id=trace_id,
                actor=actor,
                reverts_audit_id=audit_id,
            )
        except sw.SafeWriteError as exc:
            raise RevertError(
                f"{relative}: the create cannot be undone by removing the note "
                f"— {exc}.") from None
        _fold(conn, relative, removed=True)
        return Reverted(audit_id=audit_id, path=relative, restored_sha256=sw.GONE,
                        new_audit_id=receipt.audit_id, removed=True)
    restored = reverse_apply(_diff_for(record), block + body)
    got = sw._store_sha(restored.encode("utf-8"))
    wanted = record.get("sha256_before")
    if wanted == sw.NEW_FILE:
        wanted = sw._store_sha(b"")
    if got != wanted:
        raise RevertError(
            f"reversing the diff produced {got[:12]}…, not the {str(wanted)[:12]}… "
            f"this write recorded. Refusing to write content nobody can vouch for.")
    restored_block, restored_body = sw.split_frontmatter(restored)
    # A delete's undo is a create: the precondition is `NEW_FILE`.
    expected_for_write = sw.NEW_FILE if op == "delete" else current_sha
    try:
        receipt = sw.safe_write(
            relative,
            expected_sha256=expected_for_write,
            body=restored_body,
            block=restored_block,
            trace_id=trace_id,
            actor=actor,
            reverts_audit_id=audit_id,
        )
    except sw.SafeWriteError as exc:
        raise RevertError(
            f"{relative}: this write cannot be undone through the safe-write primitive "
            f"— {exc}. The previous content is intact in the retained diff at "
            f"{record.get('diff_path')}.") from None
    _fold(conn, relative)
    return Reverted(audit_id=audit_id, path=relative,
                    restored_sha256=got, new_audit_id=receipt.audit_id)


def _added_claims(diff: str) -> list[str]:
    """The live claim lines a retained diff added, as written (`- <claim> — <source>`); a struck line is no claim added."""
    out: list[str] = []
    in_hunk = False
    for line in _audit._lines(diff):
        if _HUNK.match(line):
            in_hunk = True
        elif in_hunk and line.startswith("+") and line[1:].strip().startswith("- ") \
                and not folder_mod.is_struck(line[1:].strip()):
            out.append(line[1:].strip())
    return out


def _unhold(conn: sqlite3.Connection | None, record: dict, audit_id: str, *, trace_id: str,
            actor: str) -> Reverted:
    """Undo a write to `PENDING-HEAD.md` after the file moved on, one line at a time.

    The held lines are other writers' too (a nightly run, a chat, the owner's Keep), so the file as a whole cannot be put
    back. Each line this write added and that still stands is struck, as a Discard strikes it; a line already kept,
    dropped or struck is left as it is."""
    relative = record["path"]
    wanted = _added_claims(_diff_for(record))
    last = ""
    for claim in folder_mod.claims(relative):
        if claim.struck or f"- {claim.text} — {claim.source}" not in wanted:
            continue
        try:
            last = folder_mod.supersede(conn, relative, claim.line_no, "undone with the write that held it",
                                        actor=actor or "owner:revert", trace_id=trace_id, expect=claim.text,
                                        reverts_audit_id=audit_id).audit_id or last
        except sw.SafeWriteError as exc:
            raise RevertError(f"{relative}: {exc}. Nothing more was struck.") from None
    return Reverted(audit_id=audit_id, path=relative, restored_sha256=sw.read_for_write(relative)[0],
                    new_audit_id=last)


def _fold(conn: sqlite3.Connection | None, path: str | None = None, *,
          removed: bool = False) -> None:
    """Reconcile `memory_writes` and re-index (or drop) the restored note; a failure never undoes the revert."""
    if conn is None:
        return
    try:

        writes_mod.ingest_memory_writes(conn)
        if path is not None:
            if removed:
                index_mod.remove(conn, path)
            else:
                index_mod.upsert(conn, path)
    except Exception as exc:                                              # noqa: BLE001
        # A failed removal would leave a hit for a gone note, so it is printed.
        print(f"  memory: index not updated after the revert of {path} "
              f"({type(exc).__name__}: {exc})")


def _import_untouched(rows: list) -> None:
    """Refuse, before undoing anything, an import's undo that a later write would stop part-way.

    Each note the import wrote must still read as its newest write left it; every one that does not (a Keep appended a
    line, say) is named, and the later change is the one to undo first. `PENDING-HEAD.md` is exempt: other writers hold and
    judge lines there all the time, and `_unhold` takes the import's own lines back one by one."""
    seen: set[str] = set()
    changed: list[str] = []
    for _audit_id, path, actor, sha_after in rows:                  # newest first: the first row of a path is its last write
        if not str(actor).startswith("owner:import") or path in seen or path == folder_mod.PENDING_FILE:
            continue
        seen.add(path)
        if sw.read_for_write(path)[0] != sha_after:
            changed.append(path)
    if changed:
        raise RevertError(f"nothing was undone: {', '.join(sorted(changed))} {'has' if len(changed) == 1 else 'have'} changed since "
                          f"the import wrote {'it' if len(changed) == 1 else 'them'} (a kept line or another write came after). "
                          f"Undo that later change first, then undo the import.")


def revert_trace(conn: sqlite3.Connection, trace_id: str, *, actor: str | None = None
                 ) -> list[Reverted]:
    """Undo every write one trace committed, newest first, so each divergence check sees its own record's file.

    Fail-stop: the first refusal ends the pass, carrying what was already undone (which stays undone). Undo
    acts in the trace are skipped, or the pass would re-apply what they took back.
    """
    rows = conn.execute(
        "SELECT audit_id, path, actor, sha256_after FROM memory_writes WHERE trace_id = ? AND committed_ms IS NOT NULL "
        "AND reverts_audit_id IS NULL ORDER BY committed_ms DESC, intent_ms DESC",
        (trace_id,)).fetchall()
    if not rows:
        raise RevertError(f"no committed writes carry trace {trace_id!r} — "
                          f"`GET /api/v1/memory-writes` lists what exists")
    _import_untouched(rows)
    undone: list[Reverted] = []
    for row in rows:
        try:
            undone.append(revert(conn, str(row[0]), trace_id=f"undo-{trace_id}"[:40],
                                 actor=actor))
        except RevertError as exc:
            raise RevertError(
                f"stopped after undoing {len(undone)} of {len(rows)} write(s): {exc}. "
                f"The {len(undone)} already undone stay undone — each is its own audited "
                f"act — and the rest are untouched.") from None
    return undone


def loadable(audit_id: str) -> dict | None:
    """The commit record for a write, or None: offer undo only where it would work."""
    try:
        return _commit_record(audit_id)
    except RevertError:
        return None

"""`FakeMemoryService`: a complete, in-memory `MemoryService` — no file, no SQLite — for a consumer's own unit tests."""

from __future__ import annotations

import hashlib
import itertools
import json
import os
import posixpath
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from zoneinfo import ZoneInfo

from core.memory.app.curate import is_sensitive
from core.memory.domain import claimview
from core.memory.adapters.folder import claims as folder_claims
from core.memory.adapters.folder import person_path
from core.memory import ports as err
from core.memory import ports as t

__all__ = ["FakeMemoryService", "BrokenFakeMemoryService"]

#: `core.memory.adapters.folder.MEMORY_FILE` / `MEMORY_WRITERS`, restated: the contract test refuses
#: the same actors on both implementations, so a drift shows there.
_MEMORY_FILE = "MEMORY.md"
_MEMORY_WRITERS = ("owner", "curation", "owner:approved")


_SHA_RE = re.compile(r"\A[0-9a-f]{64}\Z")  # `core.memory.adapters.safe_write._SHA_RE`, restated


def _sha(body: str) -> str:
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


class FakeMemoryService:
    """Notes live in `self._notes` by path; every write records an ever-increasing audit id
    in `self._writes` so a revert has something to look up."""

    def __init__(self) -> None:
        self._notes: dict[str, str] = {}
        self._writes: dict[str, dict] = {}
        #: audit id -> the note's text before that write (`None`: the note did not exist),
        #: what a revert puts back; kept apart so `memory_writes` rows carry no extra key.
        self._before: dict[str, str | None] = {}
        #: audit id -> the note's digest right after that write (`NEW_FILE`: it removed the
        #: note); a revert is refused unless the note is still exactly that.
        self._after: dict[str, str] = {}
        #: path -> sha256 the (fake) index last saw, what `reindex_notes` reports against.
        self._indexed: dict[str, str] = {}
        self._ids = itertools.count(1)

    def _audit_id(self) -> str:
        return f"fake-{next(self._ids)}"

    @staticmethod
    def _inside(path: str) -> str:
        """`core.memory.adapters.store.resolve`'s containment check, and its canonical spelling: only a
        path that ESCAPES the folder is refused, so `notes/../notes/a.md` is `notes/a.md`."""
        canonical = posixpath.normpath(path) if path else ""
        if PurePosixPath(path).is_absolute() or canonical == ".." or canonical.startswith("../"):
            raise err.OutsideFolder(f"{path!r} resolves outside the memory folder")
        return canonical

    def _refuse_directory(self, path: str) -> None:
        """The real service refuses a directory (the folder itself, or one holding notes) on
        every verb that names a note, not only on a read."""
        if path in ("", ".") or any(p.startswith(path.rstrip("/") + "/") for p in self._notes):
            raise err.MemoryServiceError(f"{path!r} is a directory, not a note")

    @staticmethod
    def _may_write(path: str, actor: str) -> None:
        if path.casefold() == _MEMORY_FILE.casefold() \
                and actor.split(":", 1)[0] not in _MEMORY_WRITERS:
            raise err.MemoryFileRefused(f"{_MEMORY_FILE} is not written by {actor!r}")

    def _digest(self, path: str) -> str:
        return _sha(self._notes[path]) if path in self._notes else t.NEW_FILE

    def _put(self, path: str, body: str, *, actor: str, trace_id: str) -> str:
        """Store `body`, index it, and record the write; returns its audit id."""
        audit_id = self._audit_id()
        self._before[audit_id] = self._notes.get(path)
        self._after[audit_id] = _sha(body)
        self._notes[path] = body
        self._indexed[path] = _sha(body)
        self._writes[audit_id] = {
            "audit_id": audit_id, "path": path, "trace_id": trace_id, "actor": actor}
        return audit_id


    def search_notes(self, query, *, limit=20):
        return [t.NoteHit(path=p, title=p, excerpt=body[:280], score=0.0)
                for p, body in self._notes.items() if query and query in body][:limit]

    def search_claims(self, query, *, limit=5, include_memory_file=True):
        out = []
        for path, claim in self._claim_lines():
            if query and query in claim.text:
                out.append(t.ClaimHit(path=path, line_no=claim.line_no, day=None,
                                      text=claim.text, source=claim.source, score=0.0,
                                      title=path))
        return out[:limit]

    def _claim_lines(self):
        for path, body in self._notes.items():
            for claim in self.note_claims(path, body):
                yield path, claim

    def memory_block(self, query, *, hits=True, limit=5, head=True, exclude=frozenset(),
                     shown=None):
        found = [h for h in (self.search_claims(query, limit=limit) if hits else [])
                if (h.path, h.line_no) not in exclude]
        used = [{"path": h.path, "line_no": h.line_no, "claim": h.text, "bytes": len(h.text),
                "reason": "hit"} for h in found]
        return "\n".join(h.text for h in found), used

    def defuse(self, text):
        return (text or "").replace("<note", "&lt;note").replace("</note", "&lt;/note")

    def read_note(self, path):
        path = self._inside(path)
        self._refuse_directory(path)
        if path not in self._notes:
            raise FileNotFoundError(path)
        return self._notes[path]

    def area_view(self, path, text):
        return None

    def area_path(self, name):
        return f"memory/areas/{name}.md"

    def list_tree(self):
        return [{"path": p, "bytes": len(b), "modified_ms": 0} for p, b in self._notes.items()]

    def note_claims(self, path, text=None):
        if text is None:
            path = self._inside(path)
            self._refuse_directory(path)
        return self._parse(path, text if text is not None else self._notes.get(path, ""))

    @staticmethod
    def _parse(path, body):
        out = []
        for i, line in enumerate(body.splitlines(), start=1):
            if not line.startswith("- "):
                continue
            rest = line[2:]
            claim_text, _, source = rest.rpartition(" — ")
            out.append(t.Claim(path=path, line_no=i, text=(claim_text or rest).strip(),
                               source=source.strip()))
        return out

    def is_real_day(self, day):
        try:
            datetime.strptime(day or "", "%Y-%m-%d")
            return True
        except ValueError:
            return False

    def daily_path(self, day):
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day or ""):  # `folder.is_day`: shape only
            raise err.InvalidInput(f"{day!r} is not a YYYY-MM-DD day")
        return f"memory/{day}.md"

    def today(self, now=None):
        return (now or datetime.now(UTC)).strftime("%Y-%m-%d")

    def find_claims(self, words, *, paths=None, every=False):
        wanted = (paths or list(self._notes))
        return [c for path in wanted for c in self._parse(path, self._notes.get(path, ""))
                if any(w in c.text for w in words.split())]

    def record_forget(self, trace_id, outcome, *, what, session_id):
        return None

    def forgotten_before(self, what, *, session_id):
        return False

    def facts_in(self, text):
        low = (text or "").strip().lower()
        if not low.startswith("remember"):
            return []
        fact = text.split(":", 1)[-1].strip().rstrip(".")
        return [f"{fact[:1].upper()}{fact[1:]}."]

    def forget_in(self, text):
        low = (text or "").strip().lower()
        return text.split(":", 1)[-1].strip() if low.startswith("forget") else None

    def unkept_note(self, trace_id, answer):
        return ""

    def memory_writes(self, *, path=None, trace_id=None, actor=None, limit=50):
        rows = list(self._writes.values())[::-1]  # newest first
        if path:
            rows = [r for r in rows if r["path"] == path]
        if trace_id:
            rows = [r for r in rows if r["trace_id"] == trace_id]
        if actor:
            rows = [r for r in rows if r["actor"] == actor]
        return rows[:limit]

    def memory_write_detail(self, audit_id):
        return self._writes.get(audit_id)

    def note_identity(self, ns, path):
        return (ns, 1) if path in self._notes else (None, None)

    def loadable(self, audit_id):
        return self._writes.get(audit_id)


    def write_note(self, path, body, *, actor, trace_id, expected_sha256=None):
        path = self._inside(path)
        self._refuse_directory(path)
        if not actor or not trace_id or not isinstance(body, str):
            raise err.MemoryServiceError("a write needs an actor, a trace id and a text body")
        if expected_sha256 is not None and expected_sha256 != t.NEW_FILE \
                and not _SHA_RE.match(expected_sha256.lower()):
            raise err.MemoryServiceError(f"expected_sha256 {expected_sha256!r} is neither "
                                         "NEW_FILE nor a 64-char hex digest")
        self._may_write(path, actor)
        before = self._digest(path)
        if expected_sha256 is not None and expected_sha256 != before:
            raise err.WriteConflict(f"{path}: expected {expected_sha256[:12]} but found "
                                    f"{before[:12]}", expected=expected_sha256, found=before)
        old = self._notes.get(path)
        audit_id = self._put(path, body, actor=actor, trace_id=trace_id)
        return t.WriteReceipt(path=path, created_note=old is None, sha256_before=before,
                              sha256_after=_sha(body),
                              bytes_before=len((old or "").encode("utf-8")),
                              bytes_after=len(body.encode("utf-8")),
                              audit_id=audit_id, audit_path="", diff_path="", trace_id=trace_id,
                              approval_id=None, grant_id=None, grant_sha256=None,
                              artifact_sha256=None, index_dirty=True)

    def append_claim(self, day, text, source, *, actor, trace_id, person=None,
                     lineage=t.LINEAGE_DERIVED):
        if is_sensitive(text):  # the real check, so the fake refuses exactly what prod does
            raise err.SensitiveClaimRefused("that reads like a secret; it is not written")
        path = person_path(person) if person else self.daily_path(day)
        if not (text or "").strip():
            raise err.InvalidInput("a claim needs text")
        line = f"- {text} — {source}"
        for claim in self.note_claims(path):
            if claim.text == text:
                return t.Written(path=path, line_no=claim.line_no, line=line, audit_id="")
        body = (self._notes.get(path, "") + "\n" + line).strip("\n") + "\n"
        audit_id = self._put(path, body, actor=actor, trace_id=trace_id)
        return t.Written(path=path, line_no=len(body.splitlines()), line=line, audit_id=audit_id)

    def supersede(self, path, line_no, why="", *, actor, trace_id, day=None, expect=None):
        path = self._inside(path)
        self._may_write(path, actor)
        if path not in self._notes:
            raise FileNotFoundError(f"no file at {path!r} in the memory folder")
        if expect is not None:  # `folder._line_holding`: follow a moved claim, refuse none or many
            found = folder_claims(path, self._notes[path])
            if not any(c.line_no == line_no and c.text == expect for c in found):
                live = [c.line_no for c in found if not c.struck and c.text == expect]
                if len(live) != 1:
                    raise err.WriteConflict(
                        f"{path}:{line_no} no longer reads {expect[:80]!r}, and "
                        f"{len(live)} live line(s) do")
                line_no = live[0]
        lines = self._notes[path].splitlines()
        if not (1 <= line_no <= len(lines)):
            raise err.WriteConflict(f"{path} has no line {line_no}")
        current = lines[line_no - 1].strip()
        if current.startswith("- ~~"):
            return t.Written(path=path, line_no=line_no, line=current, audit_id="")
        if not current.startswith("- "):
            raise err.WriteConflict(f"{path}:{line_no} is not a claim line: {current[:80]!r}")
        lines[line_no - 1] = f"- ~~{current[2:]}~~ superseded {day or self.today()} {why}".rstrip()
        audit_id = self._put(path, "\n".join(lines) + "\n", actor=actor, trace_id=trace_id)
        return t.Written(path=path, line_no=line_no, line=lines[line_no - 1], audit_id=audit_id)

    def delete_note(self, path, *, expected_sha256, actor, trace_id):
        path = self._inside(path)
        if path.casefold() == _MEMORY_FILE.casefold():
            raise err.MemoryFileRefused(f"{_MEMORY_FILE} is never deleted outright")
        if expected_sha256 == t.NEW_FILE:
            raise err.MemoryServiceError("expected_sha256 must name what is on disk; NEW_FILE "
                                         "means nothing is there, which no delete can expect")
        found = self._digest(path)
        if path not in self._notes or expected_sha256 != found:
            raise err.WriteConflict(
                f"{path}: expected {expected_sha256[:12]} but found "
                f"{found[:12] if path in self._notes else 'nothing'}",
                expected=expected_sha256, found=found if path in self._notes else None)
        audit_id = self._audit_id()
        self._before[audit_id] = self._notes.pop(path)
        self._after[audit_id] = t.NEW_FILE
        self._indexed.pop(path, None)
        self._writes[audit_id] = {
            "audit_id": audit_id, "path": path, "trace_id": trace_id, "actor": actor}
        return t.Written(path=path, line_no=0, line="", audit_id=audit_id)

    def move_note(self, path, to_path, *, actor, trace_id):
        path, to_path = self._inside(path), self._inside(to_path)
        for end in (path, to_path):
            head = end.casefold() in {f.casefold() for f in (_MEMORY_FILE, "PERSONA.md")}
            if head or PurePosixPath(end).parts[0].casefold() == "sources":
                raise err.MemoryFileRefused(f"{end} is not a note that can be moved")
        if path not in self._notes:
            raise FileNotFoundError(path)
        if to_path in self._notes:
            raise err.WriteConflict(f"{to_path}: expected to CREATE this note but it exists",
                                    expected=t.NEW_FILE, found=self._digest(to_path))
        body = self._notes[path]
        audit_id = self._put(to_path, body, actor=actor, trace_id=trace_id)
        removed = self._audit_id()
        self._before[removed] = self._notes.pop(path)
        self._after[removed] = t.NEW_FILE
        self._indexed.pop(path, None)
        self._writes[removed] = {
            "audit_id": removed, "path": path, "trace_id": trace_id, "actor": actor}
        return t.Written(path=to_path, line_no=0, line="", audit_id=audit_id)

    def revert(self, audit_id, *, trace_id, actor=None):
        record = self._writes.get(audit_id)
        if record is None:
            raise err.RevertRefused(f"{audit_id} is not a recorded write")
        path = record["path"]
        before = self._before[audit_id]
        if self._digest(path) != self._after[audit_id]:
            raise err.RevertRefused(f"{audit_id}: {path} has changed since that write; reverting "
                                    "now would overwrite what is there")
        if before is None:
            # A create's inverse unlinks the note — the mirror of `revert.revert`:
            # the note is gone, never left as an empty file.
            self._notes.pop(path, None)
            self._indexed.pop(path, None)
            return t.Reverted(audit_id=audit_id, path=path, restored_sha256="GONE",  # safe_write.GONE, restated
                              new_audit_id=self._audit_id(), removed=True)
        self._notes[path] = before
        self._indexed[path] = _sha(before)
        return t.Reverted(audit_id=audit_id, path=path, restored_sha256=_sha(before),
                          new_audit_id=self._audit_id())

    def revert_trace(self, trace_id, *, actor=None):
        matches = [aid for aid, r in self._writes.items() if r["trace_id"] == trace_id]
        if not matches:
            raise err.RevertRefused(f"no committed writes carry trace {trace_id!r}")
        return [self.revert(aid, trace_id=trace_id, actor=actor) for aid in matches[::-1]]

    def list_claims(self, view="recent", q="", cursor=None, limit=50):
        """Refuses what the real listing refuses; the fake indexes no claim, so a page is empty."""
        try:
            claimview.parse_view(view)
            if cursor is not None:
                claimview.decode_cursor(cursor)
        except (claimview.BadViewError, claimview.BadCursorError) as exc:
            raise err.BadClaimQuery(str(exc), field=exc.field) from exc
        return t.ClaimPage([], None)

    def roster(self, kind):
        return []

    def embed_missing(self, *, restart=False):
        return t.Embedded()

    def embed_coverage(self):
        return 0, 0

    def watch_index(self, callback):
        pass

    def unwatch_index(self, callback):
        pass

    def private_spans(self):
        return []

    def held_claims(self):
        return []

    def decide_held(self, decisions, *, trace_id, actor="owner:api"):
        if decisions:
            raise err.InvalidInput("the fake holds no claims")
        return []


    def memory_day(self, now=None, *, days_ago=1):
        return ((now or datetime.now(UTC)) - timedelta(days=days_ago)).strftime("%Y-%m-%d")

    def owner_tz(self):
        # The fake has no schedule to read, so the env var (the real service's first
        # source) is the whole contract here; anything else degrades to UTC.
        named = os.environ.get("OPENASSIST_TZ", "").strip()
        if named:
            try:
                return ZoneInfo(named)
            except Exception:                                               # noqa: BLE001
                pass
        return ZoneInfo("UTC")

    def client_asker(self, client, model, *, trace_id):
        return object()

    def extract(self, *, day, trace_id, asker=None):
        return t.ExtractionSummary(day=day, why="" if asker is not None else t.NO_MODEL_EXTRACT)

    def curate(self, *, trace_id, day=None, asker=None, attended=True, snapshot=True, preview=False, session="", promote=True, places=None):
        day = day or self.today()
        return t.CurationSummary(day=day, why="" if asker is not None else t.NO_MODEL_CURATE)

    def review_due(self, *, trace_id, day):
        return []

    def propose_preferences(self, *, day, trace_id, asker=None, tainted, session_id="", since_ms=0):
        return {"proposed": [], "decisions": [], "why": "" if asker is not None else t.NO_MODEL_EXTRACT, "failed": ""}

    def write_keys(self, *, trace_id, asker=None):
        return {"claims": 0, "keys": 0, "refused": 0, "why": "no new claim to write keys for", "failed": "",
                "audit_ids": [], "summary": "no new claim to write keys for"}

    def append_preference(self, rule, *, cap_bytes, trace_id):
        raise NotImplementedError("the fake keeps no PERSONA.md")

    def list_snapshots(self):
        return []

    def take_snapshot(self, reason):
        return "20260101T000000Z"

    def snapshot_before_curate(self, reason="before curation"):
        return None

    def plan_restore(self, snapshot_id):
        from core.memory import ports as err
        raise err.SnapshotFailed(f"no snapshot {snapshot_id}")

    def restore_snapshot(self, snapshot_id, *, trace_id=None):
        from core.memory import ports as err
        raise err.SnapshotFailed(f"no snapshot {snapshot_id}")

    def import_folder(self, source, *, apply=True, trace_id=None):
        from pathlib import Path

        from core.memory import ports as err
        if not (Path(source) / t.MEMORY_FILE).is_file():
            raise err.ImportRefused([f"no {t.MEMORY_FILE}, so this is not a memory folder"])
        raise err.ImportRefused(["the fake holds no folder to import into"])

    def agreement(self, *, days=None):
        return {"line": "curation agreement (fake)", "promoted": 0,
                "struck": {"total": 0}, "misses": {"total": 0}}

    def read_for_write(self, relative):
        relative = self._inside(relative)
        self._refuse_directory(relative)
        if relative not in self._notes:
            return t.NEW_FILE, "", ""
        return self._digest(relative), "", self._notes[relative]


    def caps(self):
        return {"head_bytes": 2048, "lines_per_turn": 8}

    def memory_root(self):
        return Path("/fake/memory")

    def reindex_notes(self, *, force=False):
        """`core.memory.adapters.index.reindex`'s summary: same keys, same meaning."""
        summary = {"scanned": len(self._notes), "added": 0, "updated": 0, "restamped": 0,
                   "removed": 0, "unchanged": 0, "refused": []}
        for path, body in self._notes.items():
            found = self._indexed.get(path)
            if found == _sha(body) and not force:
                summary["unchanged"] += 1
            elif found is None:
                summary["added"] += 1
            else:
                summary["restamped" if found == _sha(body) else "updated"] += 1
            self._indexed[path] = _sha(body)
        stale = [path for path in self._indexed if path not in self._notes]
        for path in stale:
            del self._indexed[path]
        summary["removed"] = len(stale)
        return summary

    def upsert_note(self, path):
        path = self._inside(path)
        self._refuse_directory(path)
        if path in self._notes:
            self._indexed[path] = _sha(self._notes[path])
        return None

    def reindex_episodes(self):
        return 0

    def backfill_claims(self):
        return 0

    def ingest_memory_writes(self):
        return {"files": 0, "lines": 0, "intents": len(self._writes),
                "commits": len(self._writes), "orphan_commits": 0, "abandoned": 0}

    def prune_write_trail(self, *, now=None):
        return {"days": 0, "diffs": 0}

    def explain_unanswered(self, *, floor_ms=3_600_000):
        return []


    def tool_names(self):
        return ("memory_search", "memory_read")

    def tool_specs(self):
        return [{"type": "function", "function": {"name": name}} for name in self.tool_names()]

    def handle_tool(self, name, args, *, trace_id="", lineage=t.LINEAGE_DERIVED, readable=None, owner=False):
        return f"fake {name} answered"

    def lineage_of_run(self, trace_id, is_outside):
        return t.LINEAGE_DERIVED if not trace_id else t.LINEAGE_OWN

    def parse_json_object(self, text):
        try:
            value = json.loads(text)
        except ValueError:
            return None
        return value if isinstance(value, dict) else None

    def usable_list(self, value):
        if value is None:
            return []
        return value if isinstance(value, list) else None


class BrokenFakeMemoryService(FakeMemoryService):
    """`FakeMemoryService` with `search_notes = None`. A `@runtime_checkable` Protocol check
    reads members through `inspect.getattr_static` and treats a class attribute of `None` as
    "this member does not exist"; `__getattr__` is never consulted, so it could not hide one
    method here."""

    search_notes = None

"""The memory folder over HTTP: the tree, the owner's read and write of one file, what the curation
job changed, and a way to run it now.
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import re
import shutil
import tempfile
from pathlib import Path, PurePosixPath

from fastapi import Body, HTTPException, Query, Request

from core.api.v1._base import _conn, _writable, guarded, router
from core.views import reads
from core.db import migrate as migrations
from core.memory import ports as memory_errors
from core.memory import ports as memory_types
from core.memory.factory import service as memory_service
from core.jobs.scheduler import queue as queue_mod
from core.tools import rolelevers as rolelevers_mod
from core.types import new_id, now_ms
from core.config.roles import LOCAL_PROVIDER_SLUG
from core.inference import embeddings as embeddings_mod
from core.inference import modelcache as modelcache_mod
from core.jobs import builtin as builtin_mod
from core.jobs import embed as embed_job
from core.jobs import tidyplan

#: The job `POST /memory/curate` queues and `GET /memory/changes` reads back.
CURATE_JOB = "curate"

#: The changes read model is `core/views/reads/memory.py`; the curate routes here hand back a run's decisions.
_revertible, _reverted_of, _decisions_of = reads.same_sha, reads.reverted_of, reads.decisions_of


def _diverged_body(exc: memory_errors.WriteConflict) -> dict:
    """The error handler keeps only `{error, detail, hint?}` of an `HTTPException` dict, so the
    two full digests travel JSON-encoded in `hint` (`deploy/attack_door.py` reads them there)."""
    return {"error": "changed", "detail": str(exc),
            "hint": json.dumps({"expected_sha256": exc.expected, "found_sha256": exc.found})}


@router.get("/memory/notes")
def memory_notes(request: Request) -> dict:
    """The folder as a person reads it: `MEMORY.md`, the days newest first, then people, then areas."""
    memory = memory_service()
    return {"root": str(memory.memory_root()), "notes": memory.list_tree()}


@router.get("/memory/search")
def memory_search(request: Request, q: str = Query(""),
                  limit: int = Query(20, ge=1, le=50)) -> dict:
    """Claim LINES first, then the folder's own notes; `score` is bm25 (lower is better, comparable
    only within one query). A blank `q` matches nothing: two empty lists, not an error."""
    with contextlib.closing(_conn(request)) as c:
        memory = memory_service(c)
        claims = memory.search_claims(q, limit=limit)
        notes = memory.search_notes(q, limit=limit)
    return {"query": q,
            "claims": [{"path": h.path, "line": h.line_no, "day": h.day, "text": h.text,
                        "source": h.source, "title": h.title, "score": h.score}
                       for h in claims],
            "notes": [{"path": h.path, "title": h.title, "excerpt": h.excerpt,
                       "score": h.score} for h in notes]}


@router.get("/memory/notes/{path:path}")
def memory_note(request: Request, path: str) -> dict:
    """One file's text, its sha (what a `PUT` must name), and its claims."""
    memory = memory_service()
    if re.fullmatch(r"areas/[a-z0-9-]+", path):      # `areas/<slug>` names `memory/areas/<slug>.md`
        path = memory.area_path(path.split("/")[1])
    try:
        text = memory.read_note(path)
    except memory_errors.OutsideFolder as exc:
        raise HTTPException(400, str(exc)) from None
    except (FileNotFoundError, memory_errors.MemoryServiceError):
        # The seam names a directory in the folder as a `MemoryServiceError`; nothing else
        # `read_note` raises reaches here.
        raise HTTPException(404, f"no file at {path!r} in the memory folder") from None
    current, _block, _body = memory.read_for_write(path)
    area = memory.area_view(path, text)
    return {"path": path, "text": text, "sha256": current,
            **({"area": area} if area else {}),
            "claims": [{"line": c.line_no, "text": c.text, "source": c.source,
                        "superseded": c.struck} for c in memory.note_claims(path, text)]}


@guarded.put("/memory/notes/{path:path}")
def memory_note_write(request: Request, path: str, body: dict = Body(...)) -> dict:
    """The owner writes one file whole, `MEMORY.md` included; audited and revertible.
    `expected_sha256`, when sent, is what the owner last read: a file that moved since is a 409."""
    text = body.get("text")
    if not isinstance(text, str):
        raise HTTPException(400, "text is required")
    if not path.endswith(".md"):
        raise HTTPException(400, "a memory file ends in .md")
    expected = str(body.get("expected_sha256") or "") or None
    with contextlib.closing(_writable(request)) as c:
        try:
            done = memory_service(c).write_note(
                path, text, actor="owner:api", trace_id=new_id(), expected_sha256=expected)
        except memory_errors.OutsideFolder as exc:
            raise HTTPException(400, str(exc)) from None
        except memory_errors.WriteConflict as exc:
            raise HTTPException(409, _diverged_body(exc)) from None
        except memory_errors.MemoryServiceError as exc:
            raise HTTPException(400, str(exc)) from None
    return {"path": done.path, "sha256": done.sha256_after, "audit_id": done.audit_id}


@guarded.delete("/memory/notes/{path:path}")
def memory_note_delete(request: Request, path: str, body: dict | None = Body(default=None),
                       sha: str | None = Query(default=None)) -> dict:
    """Remove one note outright, for a run's own residue; `MEMORY.md` refuses it.
    `expected_sha256` (body or `?sha=`) is REQUIRED: a delete never takes whatever is there."""
    expected = (str((body or {}).get("expected_sha256") or "") or None) or sha
    if not expected:
        raise HTTPException(400, "expected_sha256 is required — in the body or as ?sha=, "
                                 "naming what this delete believes is on disk")
    with contextlib.closing(_writable(request)) as c:
        try:
            done = memory_service(c).delete_note(
                path, expected_sha256=expected, actor="owner:api", trace_id=new_id())
        except memory_errors.OutsideFolder as exc:
            raise HTTPException(400, str(exc)) from None
        except (memory_errors.MemoryFileRefused, PermissionError) as exc:
            raise HTTPException(400, str(exc)) from None
        except memory_errors.WriteConflict as exc:
            if exc.found is None:
                raise HTTPException(404,
                                    f"no file at {path!r} in the memory folder") from None
            raise HTTPException(409, _diverged_body(exc)) from None
        except memory_errors.MemoryServiceError as exc:
            raise HTTPException(400, str(exc)) from None
    return {"path": done.path, "deleted": True, "audit_id": done.audit_id}


@router.get("/memory/changes")
def memory_changes(request: Request, limit: int = Query(30, ge=1, le=200)) -> list[dict]:
    """What changed in memory, newest first, one row per run of the curation job or per trace of the
    owner's and the assistant's writes. `what` is a sentence (the run's own output stays on its page);
    `added` and `removed` are the claims the retained diffs put in and took out; `by` is `curator`, `you`,
    `assistant` or `system`; `revertible` and `reverted` say whether `POST /memory/changes/{run}/revert`
    would undo it or already has. A run's per-claim `decisions` ride along. `memory_decisions` is swept
    past `builtin.DECISION_RETENTION_DAYS`; `limit` caps the rows."""
    with contextlib.closing(_conn(request)) as c:
        return reads.memory_changes(c, memory_service(c), job=CURATE_JOB, limit=limit)


@router.get("/memory/changes/summary")
def memory_changes_summary(request: Request, since: int = Query(0, ge=0)) -> dict:
    """How many changes the feed (`GET /memory/changes`) lists since a moment (unix ms), counted by the database and not by the first page
    of it. THE SAME THINGS THE FEED SHOWS: a change is one trace that landed a committed write, whoever made it (the curator, the owner,
    the assistant, the system), an undo is not one and nor is a source file, and a trace counts by its newest write, the `when` the feed
    gives its row. Left out, `since` is 0: everything."""
    with contextlib.closing(_conn(request)) as c:
        changes = reads.memory_changes_since(c, since)
    return {"since": since, "changes": changes}


@router.get("/memory/pending")
def memory_pending(request: Request) -> dict:
    """The claims held in `PENDING-HEAD.md`, live ones only. `lineage` is the label a keep would
    write; `posture` is the word for what the session had read when a turn held its own write to a
    person (`clean`, `memory`, `internet`, `memory+internet`, `unknown`), else empty; `by` is the newer
    claim of a held `supersede` (its `claim` is the line it would replace), else empty."""
    held = memory_service().held_claims()
    return {"path": memory_types.PENDING_FILE, "count": len(held),
            "held": [{"line": h.line, "kind": h.kind, "claim": h.claim,
                      "source_path": h.source_path, "day": h.day, "lineage": h.lineage,
                      "posture": h.posture, "by": h.by}
                     for h in held]}


@guarded.post("/memory/pending/decide")
def memory_pending_decide(request: Request, body: dict = Body(...)) -> dict:
    """Keep, hold or drop held claims in one batch: a refused line refuses all of it and writes
    nothing. One `trace_id`, so `POST /memory/changes/{trace_id}/revert` undoes it whole."""
    decisions = body.get("decisions")
    if not isinstance(decisions, list) or not all(isinstance(d, dict) for d in decisions):
        raise HTTPException(400, {"error": "bad_value",
                                  "detail": "decisions must be a list of {line, text, decision}"})
    trace_id = new_id()
    with contextlib.closing(_writable(request)) as c:
        try:
            done = memory_service(c).decide_held(decisions, trace_id=trace_id)
        except (memory_errors.InvalidInput, memory_errors.HeldNotLive,
                memory_errors.HeldNoRoom) as exc:
            # `no_room` is the keeps together passing the head's cap, which refuses the batch too.
            label = {memory_errors.HeldNotLive: "not_held",
                     memory_errors.HeldNoRoom: "no_room"}.get(type(exc), "bad_value")
            raise HTTPException(400, {"error": label, "detail": str(exc)}) from None
        except memory_errors.WriteConflict as exc:
            raise HTTPException(409, _diverged_body(exc)) from None
    return {"trace_id": trace_id,
            "decided": [{"line": d.line, "decision": d.decision, "audit_id": d.audit_id,
                         "path": d.path} for d in done]}


def _unpacked(files, caps: dict[str, int]) -> str:
    """Write `files` under a new scratch directory the caller removes, by the CLI's path rules
    (`core.cli.memory_import.unpack`): none absolute, none leaving it."""
    if not isinstance(files, list) or not all(
            isinstance(f, dict) and isinstance(f.get("path"), str) and isinstance(f.get("text"), str)
            for f in files):
        raise ValueError("files must be a list of {path, text}")
    if len(files) > caps["import_files"]:
        raise ValueError(f"{len(files)} files; memory.import_files is {caps['import_files']}")
    total = sum(len(f["text"].encode("utf-8")) for f in files)
    if total > caps["import_tar_bytes"]:
        raise ValueError(f"{total} bytes; memory.import_tar_bytes is {caps['import_tar_bytes']}")
    scratch = tempfile.mkdtemp(prefix="memory-import-")
    root = Path(scratch).resolve()
    try:
        for f in files:
            name = PurePosixPath(f["path"])
            target = (root / Path(*name.parts)).resolve() if name.parts else root
            if name.is_absolute() or ".." in name.parts or root not in target.parents:
                raise ValueError(f"{f['path']!r} leaves the folder")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(f["text"], encoding="utf-8")
    except (ValueError, OSError):
        shutil.rmtree(scratch, ignore_errors=True)
        raise
    return scratch


def _imported(request: Request, body: dict, *, apply: bool) -> dict:
    """Run the importer over the uploaded files. A refusal is a 400 `refused`; its reasons are
    one per line in `detail`, never a line of the folder itself."""
    try:
        scratch = _unpacked(body.get("files"), memory_service().caps())
    except (ValueError, OSError) as exc:
        raise HTTPException(400, {"error": "refused", "detail": str(exc)}) from None
    try:
        with contextlib.closing(_writable(request) if apply else _conn(request)) as c:
            report = memory_service(c).import_folder(Path(scratch), apply=apply)
    except memory_errors.ImportRefused as exc:
        raise HTTPException(400, {"error": "refused", "detail": "\n".join(exc.reasons)}) from None
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    return dataclasses.asdict(report)


@guarded.post("/memory/import/plan")
def memory_import_plan(request: Request, body: dict = Body(...)) -> dict:
    """What importing `{files: [{path, text}]}` would do, per layer, and writes nothing: no note,
    no snapshot (`importer.run(apply=False)`)."""
    return _imported(request, body, apply=False)


@guarded.post("/memory/import")
def memory_import(request: Request, body: dict = Body(...)) -> dict:
    """Import the same files: a snapshot first, then every write under one `trace_id` that
    `POST /memory/changes/{trace_id}/revert` undoes."""
    return _imported(request, body, apply=True)


@guarded.post("/memory/curate")
def memory_curate(request: Request, body: dict = Body(default={})) -> dict:
    """Queue the curation job now, once (it runs in the room), or, given `day`, run extraction and
    curation SYNCHRONOUSLY for that day; the nightly run and the Run-now button never send `day`.
    "Tidy memory now" plans then acts, each step a job off the request (`core.jobs.tidyplan.start`), since a local model takes minutes:
    `{preview: true}` starts the preview of today's note, writing nothing (`builtin.preview_tidy`), and answers the `day` it read; `{plan}` starts making exactly that plan, or 409s at
    once when the preview is gone. Either answers the job at once; `GET /memory/curate/jobs/{job}` reads it back until it is done. While another
    step runs, a step of the other kind is a 409 `busy` and the plan stays confirmable: the page waits and sends it again."""
    db = request.app.state.openassist_db
    if body.get("preview") is True:
        def look() -> dict:
            with contextlib.closing(migrations.connect(db)) as c:
                outcome, plan, decisions = builtin_mod.preview_tidy(c)
            return {"preview": True, "plan": plan, "day": tidyplan.day_of(plan), "status": outcome.status, "what": outcome.detail, "decisions": decisions}
        try:
            return tidyplan.start("preview", look).said()
        except tidyplan.Busy as exc:
            raise HTTPException(409, {"error": "busy", "detail": f"{exc}: wait for it to finish."}) from None
    if "plan" in body:
        at = now_ms()

        def make(plan: tidyplan.Plan) -> dict:
            with contextlib.closing(migrations.connect(db)) as c:
                outcome = builtin_mod.apply_tidy(c, plan)
                decisions = _decisions_of(c, outcome.trace_id)
            return {"ran": True, "trace_id": outcome.trace_id, "at": at, "status": outcome.status, "what": outcome.detail,
                    "decisions": decisions}
        # Busy while any step runs, an apply of another plan too, checked and the plan taken under one lock (`tidyplan.confirm`).
        try:
            job = tidyplan.confirm(str(body.get("plan") or ""), make)
        except tidyplan.Busy as exc:
            raise HTTPException(409, {"error": "busy", "detail": f"{exc}: wait for it to finish."}) from None
        if job is None:
            raise HTTPException(409, {"error": "plan_gone", "detail": "That preview has expired: tidy again to see a new one."})
        return job.said()
    day = body.get("day")
    if day is not None and not isinstance(day, str):
        raise HTTPException(400, {"error": "bad_value", "detail": "day must be a string"})
    if day is not None:
        # `folder.is_real_day` pairs shape (`is_day`) with a real calendar date (`2026-13-40` has
        # the shape and is still not a day). `folder.daily_path`/`clock.day_window` refuse the same
        # input further in, but only after `curate_now` has opened a run row for it: a caller's typo
        # should 400 before that row exists, not read back as the job itself failing.
        if not memory_service().is_real_day(day):
            raise HTTPException(400, {"error": "bad_value",
                                      "detail": f"day must be YYYY-MM-DD: {day!r}"})

        with contextlib.closing(_writable(request)) as c:
            outcome = builtin_mod.curate_now(c, day=day, attended=True)  # owner token
            decisions = _decisions_of(c, outcome.trace_id)
        return {"queued": False, "ran": True, "trace_id": outcome.trace_id,
               "status": outcome.status, "what": outcome.detail, "decisions": decisions}
    with contextlib.closing(_writable(request)) as c:
        try:
            job_run_id, at = queue_mod.start_now(c, CURATE_JOB, tapped=True)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from None
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from None
    return {"queued": True, "job_run_id": job_run_id, "at": at}


@router.get("/memory/curate/jobs/{job}")
def memory_curate_job(request: Request, job: str) -> dict:
    """A "Tidy memory now" step read back: `running` and `elapsed_ms` while it runs, then the step's own answer (the preview's
    `plan` and `decisions`, or the made run's `trace_id`). 404 once it is unknown: a restart, or older than the plan it made."""
    found = tidyplan.seen(job)
    if found is None:
        raise HTTPException(404, {"error": "no_such_job", "detail": "That tidy-up is no longer known: tidy again."})
    return found.said()


@router.get("/memory/embedder")
def memory_embedder(request: Request) -> dict:
    """The meaning arm's health beside its switch on the Models page: `{on, model, present, done, total, last_error}`. `present` is whether this machine's model listing names the
    model (null before a listing was fetched; false for a listing that names only chat models); `done` of `total` live claim texts have a vector; `last_error` is the embedding pass's last failure, `{reason, at}`, or null."""
    chosen = embeddings_mod.chosen()
    listed = {name.removesuffix(":latest") for name in rolelevers_mod.embedders()}
    fetched = LOCAL_PROVIDER_SLUG in modelcache_mod.all_models()       # a listing of chat models alone still says the embedder is missing
    with contextlib.closing(_conn(request)) as conn:
        done, total = memory_service(conn).embed_coverage()
        failed = next((r for r in queue_mod.recent(conn, 1, job=embed_job.JOB) if r["status"] == "failed"), None)
    return {"on": chosen.on, "model": chosen.model, "present": chosen.model.removesuffix(":latest") in listed if fetched else None,
            "done": done, "total": total, "last_error": {"reason": failed["reason"] or "", "at": failed["scheduled_for"]} if failed else None}


@router.get("/memory-writes")
def memory_write_list(request: Request, path: str | None = None,
                      trace_id: str | None = None, actor: str | None = None,
                      limit: int = Query(50, ge=1, le=500)) -> list[dict]:
    """Every write to the memory folder, from `memory_writes`, not the JSONL as `/audit` is: a
    complete projection of an append-only log, so a missing row means the ingest has not run yet."""

    with contextlib.closing(_conn(request)) as c:
        return memory_service(c).memory_writes(
            path=path, trace_id=trace_id, actor=actor, limit=limit)


@router.get("/memory-writes/{audit_id}")
def memory_write_one(request: Request, audit_id: str) -> dict:
    """One write with its retained diff as text, and `diff_intact`: whether the sidecar still hashes
    to what the audit recorded, which a caller must not drop."""

    with contextlib.closing(_conn(request)) as c:
        found = memory_service(c).memory_write_detail(audit_id)
        if found is None:
            raise HTTPException(404, {"error": "no_such_write",
                                      "detail": "no recorded write with that audit id"})
        return found


@guarded.post("/memory-writes/{audit_id}/revert")
def memory_write_revert(request: Request, audit_id: str) -> dict:
    """Undo one audited write: curation writes without a card, so every write must be undoable. A
    refusal is 404 when the audit id names nothing, 409 when the note changed since, else 400."""
    with contextlib.closing(_writable(request)) as c:
        try:
            memory = memory_service(c)
            done = memory.revert(audit_id, trace_id=new_id(), actor="owner:api")
        except memory_errors.RevertRefused as exc:
            message = str(exc)
            if message.startswith(("no audit record for", "This change is older than")):
                raise HTTPException(404, message) from None
            if "has changed since that write" in message:
                raise HTTPException(409, message) from None
            raise HTTPException(400, message) from None
        # `revert()` folds its own write onto `memory_writes` on this same connection before
        # returning, so the row is already there to read back: never a second, unaudited source for
        # the sha the caller is told.
        detail = memory.memory_write_detail(done.new_audit_id) or {}
    return {"path": done.path, "sha256_before": detail.get("sha256_before"),
            "sha256_after": detail.get("sha256_after") or done.restored_sha256,
            "audit_id": done.new_audit_id, "removed": done.removed}


@guarded.post("/memory/changes/{trace_id}/revert")
def memory_change_revert(request: Request, trace_id: str) -> dict:
    """Undo a whole run: a pass writes several claims to one file as separate audited writes, so the
    per-write route only reverts the newest; `revert_trace` undoes them newest-first."""
    with contextlib.closing(_writable(request)) as c:
        try:
            undone = memory_service(c).revert_trace(trace_id, actor="owner:api")
        except memory_errors.RevertRefused as exc:
            message = str(exc)
            if message.startswith("no committed writes carry trace"):
                raise HTTPException(404, message) from None
            raise HTTPException(409, {"error": "conflict", "detail": message}) from None
    return {"trace_id": trace_id,
            "undone": [{"path": r.path, "audit_id": r.new_audit_id} for r in undone]}

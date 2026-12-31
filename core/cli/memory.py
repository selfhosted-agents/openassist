"""`openassist memory search | reindex | curate | agreement | revert | snapshot | restore | list | import`
— the memory folder by hand."""

from __future__ import annotations

import argparse
import json
import os
import sys

from core.cli import memory_import
from core.db import migrate as migrations
from core.jobs import builtin as builtin_mod
from core.jobs import embed as embed_mod
from core.memory import ports as memory_errors
from core.memory import ports as memory_types
from core.memory.factory import service as memory_service
from core.runtime import RUN_SHELL_ENV
from core.types import new_id


def _memory_search(args: argparse.Namespace, conn) -> int:
    """The same search a turn's memory block and `memory_search` use."""

    if not args.query:
        print("what to look for? `openassist memory search <words>`", file=sys.stderr)
        return 2
    hits = memory_service(conn).search_claims(args.query, limit=args.k)
    if not hits:
        print(f"nothing in the memory folder matches {args.query!r}")
        return 0
    for hit in hits:
        print(f"  {hit.score:>7.2f}  {hit.path}:{hit.line_no}")
        print(f"           {hit.text[:150]}")
    return 0


def _memory_reindex(args: argparse.Namespace, conn) -> int:
    """Rebuild the index from the folder, then the conversation index from `messages`, then the meaning vectors. The
    folder's files and the conversation store are both the truth; these are caches."""

    memory = memory_service(conn)
    summary = memory.reindex_notes(force=getattr(args, "force", False))
    print(json.dumps(summary))
    print(f"memory folder at {memory.memory_root()}", file=sys.stderr)
    turns = memory.reindex_episodes()
    print(f"conversation index: {turns} turn(s)", file=sys.stderr)
    # THE VECTORS ARE DERIVED TOO: a pass fills what is missing, and `--force` makes the whole set again (a model or width change does the same by itself).
    embedded = memory.embed_missing(restart=bool(getattr(args, "force", False)))
    if not embedded.why:
        embed_mod.recovered(conn)             # a pass that works in the foreground ends a failed receipt too, as the console's own pass does
    print(f"meaning vectors: {embedded.embedded} made{f' ({embedded.why})' if embedded.why else ''}", file=sys.stderr)
    return 1 if summary["refused"] else 0


def _memory_curate(args: argparse.Namespace, conn) -> int:
    """Run the curation job on one day now: `openassist memory curate [YYYY-MM-DD]`.

    The clock's body (`core/jobs/builtin.run_curate_job`) under its own run row; an unreal day
    (`MemoryService.is_real_day`) is refused before the row opens. Attended unless a run's own shell
    typed it (`RUN_SHELL_ENV`, as `_cmd_schedule` checks): then it curates unattended, holding derived
    candidates in `PENDING_FILE`. The marker is not a wall (`env -u` removes it); the runner's lack of
    a `/memory` mount and a database is (`docs/security.md`, rule 4).
    """

    day = args.query or None
    if day is not None and not memory_service().is_real_day(day):
        print(f"which day? `openassist memory curate [YYYY-MM-DD]` — {day!r} is not a "
              "real day.", file=sys.stderr)
        return 2
    typed_by_run = os.environ.get(RUN_SHELL_ENV, "")
    if typed_by_run:
        print(f"typed by run {typed_by_run}'s own shell, not by you, so this is not a "
              f"tap: derived candidates are held pending in {memory_types.PENDING_FILE}, not "
              "written to MEMORY.md", file=sys.stderr)
    outcome = builtin_mod.curate_now(conn, day=day, attended=not typed_by_run)
    print(f"  {outcome.detail}")
    print(f"  run {outcome.trace_id}", file=sys.stderr)
    return 0 if outcome.status == "ok" else 1


def _memory_agreement(args: argparse.Namespace, conn) -> int:
    """`openassist memory agreement [--days N]`: how far the owner agrees with curation, as the
    one line the weekly job records. Reads `memory_writes` and its diffs; changes nothing."""

    days = getattr(args, "days", None)
    if days is not None and days < 1:
        print("how many days? `openassist memory agreement --days N`, N at least 1.",
              file=sys.stderr)
        return 2
    print(memory_service(conn).agreement(days=days)["line"])
    return 0


def _memory_revert(args: argparse.Namespace, conn) -> int:
    """Undo one write (an audit id) or a whole pass (a trace id). Not a tap from a run's own shell."""

    if typed_by_run := os.environ.get(RUN_SHELL_ENV, ""):
        print(f"  refused: typed by run {typed_by_run}'s own shell, not by you, so this is not a tap",
              file=sys.stderr)
        return 1
    if not args.query:
        print("which write? `openassist memory revert <audit-id>` — or a trace id, from "
              "`GET /api/v1/memory/changes`.", file=sys.stderr)
        return 2
    # An audit id names one write; a TRACE id names a whole pass. Tried as an audit id first
    # because that is the narrower meaning.
    matched_trace = conn.execute(
        "SELECT COUNT(*) FROM memory_writes WHERE trace_id = ?", (args.query,)).fetchone()
    is_trace = bool(matched_trace and int(matched_trace[0]))
    memory = memory_service(conn)
    try:
        if is_trace and not memory.loadable(args.query):
            undone = memory.revert_trace(args.query)
        else:
            undone = [memory.revert(args.query, trace_id=new_id())]
    except memory_errors.RevertRefused as exc:
        print(f"  refused: {exc}", file=sys.stderr)
        return 1
    for done in undone:
        print(f"  {done.render()}")
        # A create's inverse removes the note — `revert`'s own `_fold` already dropped it
        # from the index, and upserting a path with no file would raise.
        if not done.removed:
            memory.upsert_note(done.path)
    memory.ingest_memory_writes()
    return 0


def _memory_snapshot(args: argparse.Namespace, conn) -> int:
    """Copy the memory folder now and print the id."""

    try:
        print(memory_service(conn).take_snapshot("by hand"))
    except memory_errors.SnapshotFailed as exc:
        print(f"  refused: {exc}", file=sys.stderr)
        return 1
    return 0


def _memory_restore(args: argparse.Namespace, conn) -> int:
    """Put the notes back as a snapshot had them: `openassist memory restore ID --yes`.

    Without `--yes` it only prints which notes would be written and which deleted. With it,
    the folder as it was is snapshotted first (the id is printed, so the restore can be
    undone), then each note goes through the writer, audited as `owner:restore <id>`. A note
    that changed meanwhile is refused by name and the exit code is 1."""

    if not args.query:
        print("which snapshot? `openassist memory restore <id>` — `openassist memory list` "
              "shows them.", file=sys.stderr)
        return 2
    memory = memory_service(conn)
    try:
        todo = memory.plan_restore(args.query)
        if not getattr(args, "yes", False):
            for rel in todo.write:
                print(f"  would write   {rel}")
            for rel in todo.delete:
                print(f"  would delete  {rel}")
            for rel in todo.keep:
                print(f"  would keep    {rel} (a restore never deletes it)")
            for rel, why in todo.refused.items():
                print(f"  would refuse  {rel}: {why}")
            print(f"  {len(todo.write)} to write, {len(todo.delete)} to delete; nothing "
                  f"changed. Add --yes to restore {args.query}.", file=sys.stderr)
            return 2
        done = memory.restore_snapshot(args.query, trace_id=new_id())
    except memory_errors.SnapshotFailed as exc:
        print(f"  refused: {exc}", file=sys.stderr)
        return 1
    memory.ingest_memory_writes()
    summary = memory.reindex_notes(force=True)
    for rel in done.written:
        print(f"  wrote    {rel}")
    for rel in done.deleted:
        print(f"  deleted  {rel}")
    for rel in done.kept:
        print(f"  kept     {rel} (a restore never deletes it)")
    print(f"  restored {args.query}; the folder as it was is {done.undo}")
    for rel, why in done.refused.items():
        print(f"  refused {rel}: {why}", file=sys.stderr)
    return 1 if done.refused or summary["refused"] else 0


def _memory_list(args: argparse.Namespace, conn) -> int:
    """The snapshots that exist, oldest first."""

    for snap in memory_service(conn).list_snapshots():
        print(f"  {snap.id}  {snap.files:>4} file(s)  {snap.reason}")
    return 0


#: `openassist memory <action>` -> the function that serves it; every key is one of the
#: parser's `choices`.
_MEMORY_ACTIONS = {
    "search": _memory_search,
    "reindex": _memory_reindex,
    "curate": _memory_curate,
    "agreement": _memory_agreement,
    "revert": _memory_revert,
    "snapshot": _memory_snapshot,
    "restore": _memory_restore,
    "list": _memory_list,
    "import": memory_import.run,
}


def _cmd_memory(args: argparse.Namespace) -> int:
    if args.action == "import" and (refused := memory_import.precheck(args)) is not None:
        return refused          # before the database is opened, let alone the folder
    conn = migrations.connect()
    migrations.migrate(conn)
    return _MEMORY_ACTIONS[args.action](args, conn)

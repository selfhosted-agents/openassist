"""`openassist memory import <folder> [--prod] [--dry-run]`: the verb over `MemoryService.import_folder`.

THE FOLDER IS READ, NEVER CHANGED, and `-` reads one from stdin as a tar stream, so a folder on
the Mac reaches the console container without a mount or a `docker cp`:

    tar -C <folder> -cf - . | <how you reach the console> openassist memory import - --prod

The stream is unpacked into a throwaway directory under the temp dir (`memory.import_files`,
`memory.import_tar_bytes`; regular files and directories only, no link, no path leaving the
directory), imported, and removed. Writes land only in the memory folder, on the data volume.

A PROD CONTEXT NEEDS `--prod`. A process is non-prod only when its stack names itself, with
`OPENASSIST_INSTANCE` set to something other than `prod` (the journey, a scratch run); a process
that names nothing is the live assistant. The check is made before the folder is opened.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import tarfile
import tempfile
import unicodedata
from pathlib import Path, PurePosixPath

from core.memory import ports as memory_errors
from core.memory import ports as memory_types
from core.memory.factory import service as memory_service
from core.runtime import INSTANCE_ENV

__all__ = ["in_prod", "precheck", "unpack", "render", "run"]

STDIN = "-"
_PROD_NAMES = ("", "prod")


def in_prod(env=None) -> bool:
    """Whether this process is the live assistant: its stack names nothing (or names `prod`)."""
    value = (os.environ if env is None else env).get(INSTANCE_ENV, "")
    return value.strip().lower() in _PROD_NAMES


def unpack(stream, dest: Path, *, max_files: int, max_bytes: int) -> None:
    """Unpack a tar stream into `dest`, or raise `ValueError` naming the member that is not
    welcome. Nothing but regular files and directories, every name inside `dest`, and the
    stream's total size and member count bounded."""
    total = count = 0
    root = dest.resolve()
    with tarfile.open(fileobj=stream, mode="r|*") as tar:
        for member in tar:
            name = PurePosixPath(member.name)
            if name.is_absolute() or ".." in name.parts:
                raise ValueError(f"{member.name!r} leaves the folder")
            if not (member.isfile() or member.isdir()):
                raise ValueError(f"{member.name!r} is a link or a device, not a file")
            count += 1
            total += max(0, member.size)
            if count > max_files * 2:
                raise ValueError(f"more than {max_files * 2} entries; memory.import_files "
                                 f"is {max_files}")
            if total > max_bytes:
                raise ValueError(f"more than {max_bytes} bytes; memory.import_tar_bytes is {max_bytes}")
            target = (root / Path(*name.parts)).resolve() if name.parts else root
            if root != target and root not in target.parents:
                raise ValueError(f"{member.name!r} leaves the folder")
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with open(target, "wb") as out:
                shutil.copyfileobj(tar.extractfile(member), out)


def _visible(line: str) -> str:
    """`line` with every control and format character spelled as an escape: an imported line cannot clear, move or hide itself on a terminal."""
    return "".join(ch.encode("unicode_escape").decode("ascii") if unicodedata.category(ch) in ("Cc", "Cf") else ch
                   for ch in line)


def render(report: memory_types.ImportReport, source: str) -> list[str]:
    """The report as lines: what was done, per layer, the conflicts, the held lines, what rides every turn, the bench."""
    verb = "imported" if report.applied else "would import (dry run, nothing written)"
    lines = [f"{verb} {source}"]
    if report.snapshot:
        lines.append(f"  snapshot {report.snapshot}: `openassist memory restore {report.snapshot} "
                     f"--yes` puts the folder back as it was; `openassist memory revert "
                     f"{report.trace_id}` undoes the writes")
    for layer, row in report.layers.items():
        lines.append(f"  {layer:<7} {row['files']} file(s): {row['added']} added, "
                     f"{row['held']} held, "
                     f"{row['present']} already there, {row['conflicts']} conflict(s), "
                     f"{row['skipped']} struck line(s) left out")
    for line in report.conflicts:
        lines.append(f"  conflict {line}")
    if report.conflicts_more:
        lines.append(f"  ... and {report.conflicts_more} more conflict(s), each marked in its note")
    if report.held:
        lines.append(f"  held {len(report.held)} line(s), each an order or a note's question: not imported, "
                     "they wait under Suggestions until you Keep each one")
        lines += [f"    held {line}" for line in report.held]
    lines += [f"  left out {line}" for line in report.skipped]
    if report.head_note:
        lines.append(f"  {report.head_note}")
    if report.applied:
        lines.append(f"  rides every turn: {report.head_bytes} of {report.head_cap} head bytes; "
                     f"registry {report.registry_lines} of {report.registry_cap} line(s)")
    if report.bench:
        b = report.bench
        lines.append(f"  recall bench: {b['found']} of {b['questions']} questions find their "
                     f"claim in the top {b['k']} ({b['first']} ranked first)"
                     + (f"; {b['none_clean']} of {b['none']} off-topic questions came back empty"
                        if b["none"] else ""))
        lines += [f"    missed {m}" for m in b["misses"]]
    if report.bench_note:
        lines.append(f"  {report.bench_note}")
    lines += [f"  FAILED {line}" for line in report.failed]
    return [_visible(line) for line in lines]


def precheck(args: argparse.Namespace) -> int | None:
    """The exit code of a refusal made before the database is opened or the folder is, else None."""
    if not args.query:
        print("which folder? `openassist memory import <folder>` (or `-` for a tar stream on stdin)",
              file=sys.stderr)
        return 2
    if in_prod() and not getattr(args, "prod", False):
        print(f"refused: this is the live assistant ({INSTANCE_ENV} is not set to a scratch "
              "stack), so nothing was read or written. Add --prod to import into it.",
              file=sys.stderr)
        return 2
    return None


def run(args: argparse.Namespace, conn) -> int:
    """Exit 0 when imported (or planned), 2 when refused before the folder was opened, 1 when the
    folder was refused or a write failed."""
    refused = precheck(args)
    if refused is not None:
        return refused
    folder = args.query
    memory = memory_service(conn)
    scratch = None
    try:
        if folder == STDIN:
            caps = memory.caps()
            scratch = tempfile.mkdtemp(prefix="memory-import-")
            try:
                unpack(sys.stdin.buffer, Path(scratch), max_files=caps["import_files"],
                       max_bytes=caps["import_tar_bytes"])
            except (ValueError, tarfile.TarError, OSError) as exc:
                print(f"refused: the tar stream is not a folder ({exc}); nothing was written",
                      file=sys.stderr)
                return 1
            source, label = Path(scratch), "the folder on stdin"
        else:
            source, label = Path(folder).expanduser(), folder
        try:
            report = memory.import_folder(source, apply=not getattr(args, "dry_run", False))
        except memory_errors.ImportRefused as exc:
            print(f"refused {label}; nothing was written:", file=sys.stderr)
            for why in exc.reasons:
                print(f"  {_visible(why)}", file=sys.stderr)
            return 1
        except memory_errors.MemoryServiceError as exc:
            print(f"refused {label}: {exc}; nothing was written", file=sys.stderr)
            return 1
        print("\n".join(render(report, label)))
        return 1 if report.failed else 0
    finally:
        if scratch:
            shutil.rmtree(scratch, ignore_errors=True)

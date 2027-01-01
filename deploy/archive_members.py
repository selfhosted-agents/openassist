#!/usr/bin/env python3
"""Read a plain tar on standard input and refuse it if any member leaves its own volume or is a pipe or a device: the check `deploy/restore.sh` makes before it stops the stack.

The rule is `member_ok` in `core/db/backup/archive.py`, loaded from that file and not copied, so the console's `stage` and this script cannot drift: a known top-level
volume, no absolute path, no `..` in a name or in a symbolic link's target (so a chain of links cannot climb out by names that only look inside), and a link (symbolic, or hard, which `tar` reads from the root of the archive) that points inside the volume it is in, and only a file, a folder or a link (a pipe at `secrets/.vault-key` blocks the vault's read of its key for ever). `tar -x` run as root
with `--overwrite` would otherwise plant a hard link to the vault's key in the notes the agent reads. Standard library only, so it runs on the host with nothing installed.

Exit 0 when every member is fine. Exit 4 and the first offenders on standard error when one is not. Anything else is a check that did not finish: 2 when the stream is not a
tar this can read, 1 when Python itself stopped (so a refusal is never 1).
"""

from __future__ import annotations

import importlib.util
import sys
import tarfile
from pathlib import Path

ARCHIVE = Path(__file__).resolve().parents[1] / "core" / "db" / "backup" / "archive.py"
SHOWN = 3
REFUSED = 4


def _rule():
    spec = importlib.util.spec_from_file_location("openassist_backup_archive", ARCHIVE)
    module = importlib.util.module_from_spec(spec)          # type: ignore[arg-type]
    spec.loader.exec_module(module)                          # type: ignore[union-attr]
    return module.member_ok


def main() -> int:
    member_ok = _rule()
    refused: list[str] = []
    try:
        with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as archive:  # type: ignore[call-overload]
            for member in archive:
                link = member.linkname if member.issym() or member.islnk() else ""
                if not member_ok(member.name, link, hard=member.islnk(), kind=member.type):
                    refused.append(f"{member.name[:60]!r}" + (f" -> {link[:60]!r}" if link else ""))
    except (tarfile.TarError, EOFError, ValueError, OSError) as exc:
        print(f"not a tar this can read ({type(exc).__name__})", file=sys.stderr)
        return 2
    if refused:
        print("; ".join(refused[:SHOWN]) + (f"; and {len(refused) - SHOWN} more" if len(refused) > SHOWN else ""), file=sys.stderr)
        return REFUSED
    return 0


if __name__ == "__main__":
    sys.exit(main())

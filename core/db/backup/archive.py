"""What a backup holds and what its file is called.

The console mounts `memory`, `memwrite` and `policy`, never `secrets`: the vault alone holds credentials, so a
backup made here never holds a key. A `deploy/backup.sh` file also holds the vault and is checked like any
other. `deploy/archive_members.py` loads this file on the host's own python3, so it keeps to Python 3.9.
"""

from __future__ import annotations

import posixpath
import re
import tarfile
from datetime import datetime, timezone

__all__ = ["KNOWN", "LAST", "NAME", "NEVER", "VOLUMES", "filename", "label_of", "member_ok", "stamp"]

#: What a backup from the console holds, in the order it is written.
VOLUMES = ("memory", "memwrite", "policy")
#: What a file may hold at its top level: the script's four.
KNOWN = ("secrets", *VOLUMES)
#: Records that only go one way, which no backup holds and no restore writes back: an older
#: `client-tokens.json` would revive a revoked token, an older `job-ledger.json` would let the clock re-take a
#: run. `deploy/backup.sh` and `deploy/restore.sh` exclude the same names
#: (`tests/deploy/test_backup_leaves_out_what_only_goes_one_way.py`).
NEVER = ("policy/client-tokens.json", "policy/job-ledger.json")
#: `<project>-<stamp>.tar.enc`, as `deploy/backup.sh` names its file.
NAME = re.compile(r"[a-z0-9][a-z0-9_.-]{0,40}-\d{8}T\d{6}Z\.tar\.enc")
#: What `deploy/backup.sh` leaves in the data folder once its archive is whole: when, in epoch seconds. Its file lands on the machine,
#: which the console cannot read, so this is how the Health page knows of it. The agent can write that folder too.
LAST = "last-backup"
LABEL = re.compile(r"[^a-z0-9_-]+")
#: The only member types a backup holds: file, folder or link. `tar` as root recreates a pipe or device, and a
#: pipe at `secrets/.vault-key` would block the vault forever.
PLAIN = (*tarfile.REGULAR_TYPES, tarfile.DIRTYPE, tarfile.SYMTYPE, tarfile.LNKTYPE)


def label_of(raw: str) -> str:
    """The part of a file's name that says whose it is: the compose project when the console knows it, else `openassist`."""
    return LABEL.sub("-", raw.lower()).strip("-")[:40] or "openassist"


def stamp(at: datetime) -> str:
    return at.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def filename(label: str, at: datetime) -> str:
    return f"{label_of(label)}-{stamp(at)}.tar.enc"


def member_ok(name: str, link: str = "", *, hard: bool = False, kind: bytes) -> bool:
    """Whether an archive member stays inside its own top-level folder: a known volume, no absolute path, no
    `..`, a link that points inside it, and a `kind` in `PLAIN` (file, folder or link).

    No `..` anywhere, in a name or a link target: the check reads names, not the disk, and `tar` follows a
    link it just extracted, so a chain of `..` links can climb out. Without `..` names mean what the disk
    will. The product makes no links, so a backup holding one was made by hand and is refused.

    A symbolic link's target is read from the link's folder; a hard link's from the archive root, where `tar`
    looks it up (else `memory/x.md` -> `secrets/.vault-key` would plant the key in the notes).

    This is the one rule: `stage` and `deploy/restore.sh` (via `deploy/archive_members.py`) both apply it."""
    if kind not in PLAIN:
        return False
    norm = posixpath.normpath(name)
    if posixpath.isabs(norm) or norm.startswith("..") or ".." in name.split("/") or norm.split("/")[0] not in KNOWN:
        return False
    if link:
        if posixpath.isabs(link) or (not hard and ".." in link.split("/")):
            return False
        target = posixpath.normpath(link if hard else posixpath.join(posixpath.dirname(norm), link))
        return target.split("/")[0] == norm.split("/")[0] and not target.startswith("..")
    return True

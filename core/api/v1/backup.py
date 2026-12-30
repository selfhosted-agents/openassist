"""`/api/v1/backup`: what Settings › Data draws and does for Backup and Restore.

`GET /backup` says whether a folder is mounted for backups, what a backup holds and leaves out, and the files in it. `POST /backup` seals the notes, their write trail and
the approved rules into one file there under a passphrase the owner types (never kept, never in a log). `POST /backup/restore` opens a file with its passphrase and reads it
through, so a wrong passphrase or a damaged file is found while the stack is up; `GET /backup/restore` says what was staged and whether the files on disk are now the backup's;
`DELETE /backup/restore` forgets it. NOTHING IS RESTORED HERE: the restore writes over the folders the console is reading from, and it runs with the stack down
(`deploy/restore.sh`, the passphrase on its standard input). The owner's routes, behind the bearer like the rest, and the agent holds no bearer that opens them.
The use cases are `core.db.backup.backup` and `.restore`.
"""

from __future__ import annotations

import os
import time
from typing import Any

from fastapi import Body, Depends, HTTPException, Request

from core import datadir
from core.api.v1._base import guarded
from core.api.v1.account import presence_always
from core.db.backup.folder import ENV, MountedFolder
from core.db.backup.volumes import DiskVolumes
from core.db.backup import backup as backing
from core.db.backup import restore as restoring
from core.db.backup.archive import LAST, VOLUMES, label_of
from core.db.backup.folder import FolderError
from core.memory.factory import service as memory_service
from core.security import audit as audit_mod

__all__ = ["backup_now", "backup_state", "discard_stage", "last_backup_at", "stage_restore", "stage_state"]

#: What a backup made here leaves out, said to the owner so it is read and not assumed.
LEFT_OUT = ("The vault: its credentials never leave it. Backing up from the machine (bash deploy/backup.sh) includes them.",
            "Connector skills: they come back when the connector is installed again (after a restore, remove it and add it).",
            "Conversations, approvals and spend: a reset is meant to drop those.",
            "The file index: it is rebuilt from your folders, and the patterns you added to what is never indexed are not in a backup.",
            "Client tokens and the job ledger, here and from the machine (bash deploy/backup.sh): a restore must never bring back a token you revoked or let the clock run a task twice. Make new tokens after restoring on a new machine.")


def _folder() -> MountedFolder:
    return MountedFolder(os.environ.get(ENV))


def _volumes() -> DiskVolumes:
    return DiskVolumes({"memory": memory_service().memory_root(), "memwrite": audit_mod.memwrite_dir(), "policy": datadir.policy_dir()})


def _label() -> str:
    return label_of(os.environ.get("OPENASSIST_PROJECT") or os.environ.get("OPENASSIST_INSTANCE") or "")


def last_backup_at() -> float | None:
    """The Health page's last backup: the folder's newest file or the stamp `deploy/backup.sh` leaves in the data folder."""
    return backing.last_at(_folder(), datadir.data_root() / LAST)


def _bad(status: int, detail: str, error: str = "bad_backup") -> HTTPException:
    return HTTPException(status, {"error": error, "detail": detail})


def _entry(e: Any) -> dict[str, Any]:
    return {"name": e.name, "bytes": e.size, "at_ms": int(e.at * 1000)}


@guarded.get("/backup")
def backup_state() -> dict[str, Any]:
    folder = _folder()
    why = folder.unavailable()
    try:
        files = [_entry(e) for e in folder.entries()] if why is None else []
    except FolderError as exc:
        raise _bad(503, str(exc), "backup_folder_unreadable") from None
    return {"folder": {"ready": why is None, "says": why}, "holds": list(VOLUMES), "left_out": list(LEFT_OUT), "files": files}


def _fields(body: object, *names: str) -> dict[str, str]:
    if not isinstance(body, dict) or any(k not in names for k in body) or not all(isinstance(body.get(k), str) for k in names):
        raise _bad(400, "That request is not what a backup takes: " + ", ".join(names) + ".")
    return {k: body[k] for k in names}


@guarded.post("/backup")
def backup_now(body: object = Body(...)) -> dict[str, Any]:
    """Seal a backup. `{"passphrase", "again"}`; the two must be the same, because a typo in the one passphrase nobody has typed before is a file nobody can open."""
    fields = _fields(body, "passphrase", "again")
    if fields["passphrase"] != fields["again"]:
        raise _bad(400, "The two passphrases are not the same. Nothing was backed up.")
    try:
        made = backing.make(_folder(), _volumes(), fields["passphrase"], _label(), time.time())
    except ValueError as exc:
        raise _bad(400, str(exc)) from None
    except FolderError as exc:
        raise _bad(503, str(exc), "backup_folder_unavailable") from None
    return {"name": made.name, "bytes": made.bytes, "files": made.files, "at_ms": int(made.at * 1000), "holds": list(VOLUMES)}


def _staged(request: Request) -> dict[str, Any]:
    record = restoring.staged(_folder())
    if record is None:
        return {"staged": None}
    seen = restoring.verify(record, _volumes().roots().get("memory"))
    restarted = int(request.app.state.started_ms) > int(record.at * 1000)
    return {"staged": {"name": record.name, "at_ms": int(record.at * 1000), "volumes": record.volumes},
            "restarted": restarted,
            "compared": {"checked": seen.checked, "matched": seen.matched, "missing": seen.missing, "differ": seen.differ, "already": record.already}}


@guarded.post("/backup/restore", dependencies=[Depends(presence_always)])
def stage_restore(request: Request, body: object = Body(...)) -> dict[str, Any]:
    """Open a file of the folder and read it through: `{"file", "passphrase"}`. Nothing on this machine changes except the record that it was staged."""
    fields = _fields(body, "file", "passphrase")
    try:
        restoring.stage(_folder(), fields["file"], fields["passphrase"], time.time(), _volumes().roots().get("memory"))
    except ValueError as exc:
        raise _bad(400, str(exc), "bad_restore") from None
    except FolderError as exc:
        raise _bad(503, str(exc), "backup_folder_unavailable") from None
    return _staged(request)


@guarded.get("/backup/restore")
def stage_state(request: Request) -> dict[str, Any]:
    return _staged(request)


@guarded.delete("/backup/restore")
def discard_stage() -> dict[str, Any]:
    restoring.discard(_folder())
    return {"staged": None}

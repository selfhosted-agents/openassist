"""The owner's check of a folder before a plugin is given it: one sentence under the field, and the same refusal at save.

The console judges the spelling: not a full path, dot segments or control characters, the disk, a system place
(`SYSTEM_TREES`), or a whole home (it holds `~/.ssh`). The broker judges the disk through the picker's list
(`ports.Folders`), in its own words. An unaskable broker gives `unchecked`; the room's start judges again. This
is the owner finding out early, not the rule that keeps a folder out.
"""

from __future__ import annotations

import posixpath
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from core.plugins.ports import FolderList, FolderRefused, Unavailable
from core.rooms.domain.mounts import SYSTEM_PLACES

__all__ = ["SYSTEM_TREES", "Verdict", "check", "first_refusal", "spelling"]

#: The broker's own places and the system's programs and libraries, on Linux and Mac.
SYSTEM_TREES = (*SYSTEM_PLACES, "/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32", "/System", "/Library", "/Applications", "/cores", "/private/etc", "/private/tmp",
                "/private/var")
#: The folders that hold every home: a plugin is never given the home itself, since `~/.ssh` and `~/.docker` are in it.
HOMES = ("/home", "/Users")
#: The word the broker uses for a directory it could not list: the folder is not there, or nothing may read it.
NOT_THERE = "mount_unreadable"


@dataclass(frozen=True)
class Verdict:
    """`ok` if the folder may be added; `says` the owner's sentence otherwise, `code` the short reason, `looked` whether the
    broker answered."""

    ok: bool
    says: str = ""
    code: str = ""
    looked: bool = False


def _no(code: str, says: str) -> Verdict:
    return Verdict(False, says, code)


def _parts(path: str) -> tuple[str, ...]:
    """The components of `path` as the comparison reads them: no empty ones, and no regard for case, as a Mac's disk has none."""
    return tuple(part.casefold() for part in path.split("/") if part)


def spelling(raw: object) -> tuple[str, Verdict | None]:
    """`(path, None)` with the path made plain (`//` and a trailing `/` collapsed) when its spelling passes, else `("", the refusal)`. No I/O."""
    if not isinstance(raw, str) or not raw.strip():
        return "", _no("empty", "Type the full path of a folder, starting with /.")
    typed = raw.strip()
    if any(ord(ch) < 0x20 or ch == "\x7f" for ch in typed):
        return "", _no("odd_characters", "A folder's path has no line break or other control character in it.")
    if not typed.startswith("/"):
        return "", _no("not_full", f"{typed} is not a full path. Start it with /, as in /home/you/Documents.")
    if {".", ".."} & set(typed.split("/")):
        return "", _no("dots", "Leave out . and .. and write the whole path.")
    plain = posixpath.normpath(typed)
    if plain.startswith("//"):                       # POSIX keeps a leading `//` as its own root
        plain = "/" + plain.lstrip("/")
    parts = _parts(plain)
    if not parts:
        return "", _no("whole_disk", "That is the whole disk. Pick a folder inside it: a connector is not given everything.")
    for place in SYSTEM_TREES:
        if parts[:len(_parts(place))] == _parts(place):
            return "", _no("system_folder", f"{plain} is at or under {place}, where the system keeps its own files, so no connector is given it.")
    if len(parts) <= 2 and parts[0] in {home.casefold().strip("/") for home in HOMES}:
        return "", _no("home_folder", f"{plain} is a whole home folder, with private files in it. Pick a folder inside it, such as Documents.")
    return plain, None


def first_refusal(paths: Iterable[str]) -> str | None:
    """The sentence for the first of `paths` whose spelling is refused, or none."""
    return next((bad.says for path in paths if (bad := spelling(path)[1]) is not None), None)


def check(raw: object, lister: Callable[[str], FolderList]) -> Verdict:
    """The verdict on one folder: the spelling first, then the broker's list of it (`lister` is `Folders.list`)."""
    plain, refused = spelling(raw)
    if refused is not None:
        return refused
    try:
        found = lister(plain)
    except FolderRefused as exc:
        if exc.code == NOT_THERE:
            return Verdict(False, f"{plain} is not a folder on this computer, or it cannot be read.", "not_found", True)
        return Verdict(False, str(exc), exc.code, True)
    except Unavailable:
        return Verdict(True, "OpenAssist could not look at the folders on this computer just now, so this one was not checked. It is checked again when the connector starts.", "unchecked")
    if not found.pickable:
        return Verdict(False, f"{plain} is a folder the picker only walks through, not one a connector is given. Pick a folder inside it.", "walk_through", True)
    return Verdict(True, looked=True)

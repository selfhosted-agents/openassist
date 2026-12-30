"""The names of the folders in a host directory, for the folder picker.

A broker one-shot on the pinned busybox (no network, read-only root, the room's uid) lists the directory bound at
`/browse`, NUL-separated. Only folders: files, links (`[ -L ]`) and hidden folders are not printed, and names with
control or format characters, `/` or non-UTF-8 are dropped. The directory is judged first by `mounts.py` and `browse.py`.
"""

from __future__ import annotations

import posixpath
import unicodedata

from core.workload.spec import READ_ONLY, Mount, RoomSpec

__all__ = ["BROWSE_DIR", "COMMAND", "LOOKS_AS", "MAX_FOLDERS", "MAX_OUT_BYTES", "SCRIPT", "is_listing", "listing", "names", "unreadable"]

BROWSE_DIR = "/browse"
#: The most names one answer holds, and the bytes the look may print: a folder with more is cut, and says so.
MAX_FOLDERS = 400
MAX_OUT_BYTES = 64 * 1024
#: A directory the look cannot search is exit 2, not an empty list: the picker says it cannot be read.
SCRIPT = (f'cd {BROWSE_DIR} || exit 2; for d in */; do d=${{d%/}}; if [ -d "$d" ] && [ ! -L "$d" ]; then printf "%s\\0" "$d"; fi; done; exit 0')
COMMAND = ("sh", "-c", SCRIPT)
#: The look's uid and gid, every room's (`test_folder_list.py`); a folder lists only if "other" may enter.
LOOKS_AS = "65520"


def unreadable(where: str, *, desktop: bool) -> str:
    """Why a folder could not be listed, and the narrowest true fix: on a Mac share, sharing or privacy settings; on
    Docker Engine an ACL for the look's user, never `chmod o+rx`, which opens it to every account."""
    lead = f"{where!r} could not be read, so no folder of it is offered."
    if desktop:
        return (f"{lead} It is not shared with Docker (Docker Desktop: Settings > Resources > File sharing), or macOS privacy settings keep "
                f"Docker from it (System Settings > Privacy & Security > Files and Folders).")
    return (f"{lead} On Linux: connectors look as user {LOOKS_AS}, and this folder lets in only its owner and group. Pick a folder you share on "
            f"purpose, or let only that user in: sudo setfacl -m u:{LOOKS_AS}:rx {where} (sudo apt install acl if setfacl is missing). Its private "
            f"subfolders (mode 0700) stay closed until shared the same way. chmod o+rx would open it to every account here.")


def listing(image: str, src: str) -> RoomSpec:
    """The one-shot that prints the folders of `src`, bound read-only at `/browse`."""
    return RoomSpec(image=image, command=COMMAND, mounts=(Mount(src, BROWSE_DIR, READ_ONLY),))


def is_listing(spec: RoomSpec, image: str) -> bool:
    """Whether `spec` is exactly `listing(image, src)`: one directory, read-only. No `image`, no listing."""
    if not image or len(spec.mounts) != 1:
        return False
    src = spec.mounts[0].src
    return src.startswith("/") and src != "/" and posixpath.normpath(src) == src and spec == listing(image, src)


def _fit(name: str) -> bool:
    return bool(name) and name not in (".", "..") and "/" not in name and not name.startswith(".") \
        and not any(unicodedata.category(ch) in ("Cc", "Cf") for ch in name)


def names(printed: bytes) -> tuple[tuple[str, ...], bool]:
    """The printable folder names, sorted for people, and whether bytes or `MAX_FOLDERS` cut more."""
    raw = printed.split(b"\0")[:-1]            # the script ends every name with a NUL: what follows the last one is a name the log cut
    found = set()
    for item in raw:
        try:
            name = item.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if _fit(name):
            found.add(name)
    ordered = sorted(found, key=lambda n: (n.casefold(), n))
    return tuple(ordered[:MAX_FOLDERS]), len(ordered) > MAX_FOLDERS or len(printed) >= MAX_OUT_BYTES

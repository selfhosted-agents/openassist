"""Which folders a plugin's room is given, decided at every start from facts the broker read in that start.

A start never names a folder. Folders are the join of the spec's `capabilities.files` (room path and accepted ceiling)
and the owner's `settings.files` (host folder, a mode that may only tighten), joined only for the intact spec's
digest, so an install room mounts nothing. Paths compare as normalised, case-insensitive components.

A source must be absolute, not `/`, and not at or under `SYSTEM_PLACES`, the engine's socket, data root,
`ENGINE_STATE`, a named volume or the data directory (nor hold one): a room could otherwise reach the vault or
rewrite images. On Docker Desktop the engine's disk lives in the owner's home, so a folder must be strictly
inside that home (`mount_outside_home`), or none is given where Desktop does not say (`mount_engine_unknown`).
Inside a home, top-level hidden folders and `~/Library` are refused (`mount_home_private`), as is a folder
holding them (a whole home holds `~/.ssh`); the picker may list such a folder to walk through, never offer it.

A slot (`many`) gives folders at `<slot>/<one clean name>`, at most `MANY_MAX`, rechecked here every start
(`mount_slot`). No source holds or sits under another plugin's or another of its own, so a planted link cannot
be followed across; no destination covers `/run/secrets`, the spec's secret paths or `/gate`.

Limits: rules judge spelling; host links are found by the engine look before start (`links.py`), leaving a
race between look and bind. A granted folder is granted whole (Desktop's share ignores file owners). Desktop
for Linux and Windows get no folder; OrbStack and Colima keep the disk in the home and are not covered.
"""

from __future__ import annotations

import os
import posixpath
import unicodedata
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from core.workload.spec import Refused, READ_ONLY, READ_WRITE, SECRETS_DIR, Mount
from core.workload.slots import MANY_MAX, folder_name

__all__ = ["ENGINE_STATE", "SYSTEM_PLACES", "Grant", "Places", "join", "mounts"]

#: Host places no room gets a folder at or under: kernel views (`/proc`, `/sys`, `/dev`) and system files, sockets
#: and root's home. Engine and OpenAssist places are asked of the engine each start (`mount_reserved`).
SYSTEM_PLACES = ("/proc", "/sys", "/dev", "/etc", "/boot", "/run", "/var/run", "/var/lock", "/tmp", "/root")

#: A Linux engine's containerd state (not in `docker info`): refused at, under and above, or a room could rewrite an image.
ENGINE_STATE = ("/var/lib/containerd",)

#: `~/Library` as a lower-case component: the one top-level non-hidden home folder no room gets.
LIBRARY = "library"

Parts = tuple[str, ...]


@dataclass(frozen=True)
class Grant:
    """A declared path beside the owner's row for it: `host_dir` empty without a row, `slot` the slot it stands
    under, `ceiling` empty for a row nothing declared answers to."""

    path: str
    ceiling: str
    host_dir: str = ""
    mode: str = ""
    slot: str = ""


@dataclass(frozen=True)
class Places:
    """What the engine says of the host: its own places (`reserved`), the homes a folder must be strictly inside
    (`within`), and `shared` (a Mac file share ignoring owners, so an unreadable folder is the share's doing)."""

    reserved: tuple[str, ...] = ()
    within: tuple[str, ...] = ()
    shared: bool = False


def _parts(path: str) -> Parts:
    """The path's components after collapsing `//`, `.` and `..`, case- and composition-insensitive like a macOS disk."""
    return tuple(unicodedata.normalize("NFD", unicodedata.normalize("NFD", part).casefold())
                 for part in posixpath.normpath(path).split("/") if part)


def _forms(path: str) -> tuple[Parts, Parts]:
    """The path as written and as the broker's own filesystem resolves it, each as components."""
    return _parts(path), _parts(os.path.realpath(path))


def _under(parts: Parts, place: Parts) -> bool:
    return parts[:len(place)] == place


def _overlap(a: Parts, b: Parts) -> bool:
    """Whether the paths are the same or one holds the other, by component."""
    return _under(a, b) or _under(b, a)


def _off_the_system(plugin: str, src: str, form: Parts) -> None:
    for place in SYSTEM_PLACES:
        if _under(form, _parts(place)):
            raise Refused("mount_system", f"{plugin}: {src!r} is at or under {place}, which the kernel or the system keeps and no room is given")


def _in_a_private_place(form: Parts, within: Sequence[str]) -> bool:
    """Whether `form` is at or under a home's top-level hidden folder or `~/Library` (each home in `within`, else `/home/<user>`)."""
    homes = [_parts(home) for home in within] or ([form[:2]] if form[:1] == ("home",) else [])
    private = (LIBRARY,) if within else ()
    return any(len(form) > len(home) and _under(form, home) and (form[len(home)].startswith(".") or form[len(home)] in private) for home in homes)


def _holds_a_private_place(form: Parts, within: Sequence[str]) -> bool:
    """Whether `form` is or holds a home (`/home`, `/home/<user>`) where the engine names none; Desktop's inside-home rule
    covers the rest."""
    return not within and form[:1] == ("home",) and len(form) <= 2


def _source(plugin: str, grant: Grant, reserved: Iterable[Parts], within: Sequence[str], listing: bool = False) -> str:
    src = grant.host_dir
    if not src:
        raise Refused("mount_unset", f"{plugin}: {grant.path} has no folder chosen for it")
    if not posixpath.isabs(src) or not _parts(src):
        raise Refused("mount_root", f"{plugin}: {src!r} is not an absolute, normalised folder other than /")
    written, resolved = _forms(src)
    _off_the_system(plugin, src, written)
    if not all(len(written) > len(_parts(home)) and _under(written, _parts(home)) for home in within):
        raise Refused("mount_outside_home", f"{plugin}: on Docker Desktop a connector can only be given a folder inside your home folder "
                                            f"({' and '.join(within)}), and {src!r} is not in it. Choose a folder inside your home folder.")
    if any(_overlap(form, held) for form in (written, resolved) for held in reserved):
        raise Refused("mount_reserved", f"{plugin}: {src!r} is, holds or sits under a place the engine or OpenAssist keeps its own state")
    if any(_in_a_private_place(form, within) for form in (written, resolved)):
        raise Refused("mount_home_private", f"{plugin}: {src!r} is in a hidden folder of a home folder (one whose name starts with a dot, such as "
                                            "~/.ssh or ~/.docker, where programs keep their settings, keys and plugins) or in ~/Library; "
                                            "a connector is not given one")
    if not listing and any(_holds_a_private_place(form, within) for form in (written, resolved)):
        raise Refused("mount_home_private", f"{plugin}: {src!r} is a home folder, or holds one, and a home holds the places programs keep their own "
                                            "state in (~/.ssh, ~/.config, ~/.docker); a connector is given a folder inside it, not the home")
    _off_the_system(plugin, src, resolved)
    if posixpath.normpath(src) != src:
        raise Refused("mount_root", f"{plugin}: {src!r} is not an absolute, normalised folder other than /")
    return src


def join(declared: Sequence[tuple[str, str, bool]], rows: Sequence[tuple[str, str, str]]) -> tuple[Grant, ...]:
    """The grants of a room: each declared file `(path, ceiling, slot?)` joined with the owner's rows `(path, host_dir, mode)`.

    A single path takes its exact row, a slot every row under it; in a plugin with a slot an unanswered row becomes a
    ceiling-less grant `mounts` refuses, otherwise it is passed over."""
    slots = [path for path, _, many in declared if many]
    singles = {path for path, _, many in declared if not many}
    chosen = {path: (host_dir, mode) for path, host_dir, mode in rows}
    out = [Grant(path, ceiling, *chosen.get(path, ("", ""))) for path, ceiling, many in declared if not many]
    for slot, ceiling in ((path, ceiling) for path, ceiling, many in declared if many):
        out += [Grant(path, ceiling, host_dir, mode, slot) for path, host_dir, mode in rows if path == slot or path.startswith(slot + "/")]
    if slots:
        out += [Grant(path, "", host_dir, mode) for path, host_dir, mode in rows
                if path not in singles and not any(path == slot or path.startswith(slot + "/") for slot in slots)]
    return tuple(out)


def _slot_folders(plugin: str, grants: Sequence[Grant]) -> None:
    """`Refused` `mount_slot` for the first way the grants break a slot's rule, before any source is looked at."""
    for grant in grants:
        if not grant.ceiling:
            raise Refused("mount_slot", f"{plugin}: {grant.path} is under no folder slot the connector declared, and a folder is only given at a path it declared")
        if grant.slot and folder_name(grant.slot, grant.path) is None:
            raise Refused("mount_slot", f"{plugin}: {grant.path} is not one folder directly under {grant.slot}, which is a slot and never a folder itself "
                                        f"(each stands at {grant.slot}/<name>, a name of lower-case letters, digits, . _ and -)")
    held = Counter(grant.slot for grant in grants if grant.slot)
    if (over := next((slot for slot, count in held.items() if count > MANY_MAX), None)) is not None:
        raise Refused("mount_slot", f"{plugin}: {over} holds {held[over]} folders and takes at most {MANY_MAX}")
    if twice := next((path for path, count in Counter(grant.path for grant in grants if grant.slot).items() if count > 1), None):
        raise Refused("mount_slot", f"{plugin}: {twice} is given two folders")


def mounts(plugin: str, grants: Sequence[Grant], others: Mapping[str, Sequence[str]], reserved: Iterable[str],
           secret_paths: Iterable[str] = (SECRETS_DIR,), within: Sequence[str] = (), listing: bool = False) -> tuple[Mount, ...]:
    """The mounts of `plugin`'s room, or `Refused` for the first rule broken. `others` are other plugins' folders,
    `within` the required homes. `listing` (picker only) relaxes only the holds-a-home's-private-places rule."""
    _slot_folders(plugin, grants)
    held = [form for path in (*reserved, *ENGINE_STATE) for form in _forms(path)]
    sources: list[tuple[str, Grant]] = []
    for grant in sorted(grants, key=lambda g: g.path):
        sources.append((_source(plugin, grant, held, within, listing), grant))
        mode = grant.mode or grant.ceiling
        if mode == READ_WRITE and grant.ceiling == READ_ONLY:
            raise Refused("mount_mode_wider", f"{plugin}: {grant.path} was accepted read-only, and a setting cannot widen it")
        if kept := next((place for place in secret_paths if _overlap(_parts(grant.path), _parts(place))), None):
            raise Refused("mount_destination", f"{plugin}: {grant.path} is at, above or below {kept}, where the room keeps a secret or its gate")
    srcs = [src for src, _ in sources]
    theirs = [form for roots in others.values() for root in roots for form in _forms(root)]
    for src in srcs:
        forms = _forms(src)
        clash = any(_overlap(form, other) for form in forms for other in theirs)
        clash = clash or any(_overlap(form, other) for form in forms for again in srcs if _parts(again) != _parts(src) for other in _forms(again))
        if clash:
            raise Refused("mount_nested", f"{plugin}: {src!r} is the same as, holds or sits under another folder a room is given")
    return tuple(Mount(src, grant.path, grant.mode or grant.ceiling) for src, grant in sources)

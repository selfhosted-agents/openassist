"""The folders the owner gave a plugin, as a run knows them (`grants_of`: room path, machine folder, mode).

Nothing here starts a room or asks the sentinel. Before any card:
- a write to a read-only folder (`read_only_hit`) or outside every folder (`outside_every`) is refused;
- a shell command naming a folder, or a `find /` (`named_in`, `searches_disk`), is told `bash` cannot see
  them: the runner holds only `/workspace`;
- a refused write is read back for the owner (`refused_folder`); only the owner's click widens it;
- a bare file name in `search_files` is searched at any depth (`recursive_pattern`);
- `/notes/a.md` naming a folder by its own name is that folder's room path (`into_room`).
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from core.plugins.adapters import policystore
from core.plugins.app import foldercheck
from core.plugins.domain import slots
from core.plugins.domain.settings import Settings
from core.plugins.domain.workload_spec import Direction, FsMode, Tier, WorkloadSpec
from core.rooms.domain.ticket import plugin_of
from core.runs import notices

__all__ = ["PATH_KEYS", "TRIED_CAP", "WIDENED", "Grant", "described", "grants_of", "into_room", "named_in", "noticed", "only_bare", "outside_every", "read_only_hit", "recursive_pattern",
           "refused_folder", "searches_disk", "under"]


@dataclass(frozen=True)
class Grant:
    """One folder of a plugin: `path` in its room, `host_dir` on the owner's machine, and `slot` (the declared path it stands under, "" for a single folder)."""

    plugin: str
    path: str
    host_dir: str
    read_only: bool
    slot: str = ""
    #: Whether the plugin declared this path read and write, so the owner may widen it; a path it declared read-only stays so.
    widenable: bool = False
    #: Whether a write refused on it offers "Allow changes in <folder>" (`refused_folder`): widenable, not
    #: high tier, and spelled as the Folders setting still takes it.
    offered: bool = False


def grants_of(plugin: str, spec: WorkloadSpec, settings: Settings) -> tuple[Grant, ...]:
    """The folders `settings` gives `plugin`. A row no declared path answers to is not one: the broker refuses it, so no room holds it."""
    declared = spec.capabilities.files if spec.capabilities else ()
    high = spec.tier is not None and settings.tier_in_force(spec.tier) is Tier.HIGH
    out = []
    for folder in settings.files:
        entry = slots.governing(declared, folder.path)
        if entry is not None:
            widenable = entry.mode is FsMode.RW
            out.append(Grant(plugin, folder.path, folder.host_dir, (folder.mode or entry.mode) is FsMode.RO, entry.path if entry.many else "",
                             widenable, widenable and not high and foldercheck.spelling(folder.host_dir)[1] is None))
    return tuple(out)


def _clean(path: str) -> str:
    return "/" + posixpath.normpath(path).lstrip("/")


def under(path: str, root: str) -> bool:
    """Whether the absolute `path` is `root` or inside it, once `..`, `.` and `//` are collapsed."""
    here, there = _clean(path), _clean(root)
    return here == there or here.startswith(there.rstrip("/") + "/")


def _strings(arguments: Mapping[str, Any]) -> Iterable[str]:
    """Every string of a call's arguments, and of each list among them: a path is named by one of these."""
    for value in arguments.values():
        if isinstance(value, str):
            yield value
        elif isinstance(value, list):
            yield from (item for item in value if isinstance(item, str))


def _holding(grants: Sequence[Grant], path: str) -> Grant | None:
    """The grant whose folder holds `path` most closely: of two nested ones (`/data` and `/data/out`), the inner one, whose mode is the one in force there."""
    return max((grant for grant in grants if under(path, grant.path)), key=lambda grant: len(_clean(grant.path)), default=None)


def _named(grants: Sequence[Grant], arguments: Mapping[str, Any]) -> tuple[Grant, str] | None:
    """The first path a call's arguments name that lies in a read-only folder, with that folder (the most specific one holding it), else None."""
    for text in _strings(arguments):
        if text.startswith("/") and (grant := _holding(grants, text)) is not None and grant.read_only:
            return grant, text
    return None


def read_only_hit(grants: Sequence[Grant], arguments: Mapping[str, Any]) -> Grant | None:
    """The read-only folder a call's arguments name a path in, or None. A path is named by an argument that starts with `/`, and it is in the most specific
    folder that holds it: a read and write folder declared inside a read-only one is not read-only."""
    hit = _named(grants, arguments)
    return hit[0] if hit else None


def _beside(grants: Sequence[Grant], path: str) -> bool:
    """Whether `path` lies beside the folders, where only a folder could be: under the folder that holds one of them, in the room (`/mnt`) or on the
    machine (the owner's home for `~/notes`), never `/` itself. A plugin that reads `/Daily/a.md` against its own root is not judged by this."""
    parents = {posixpath.dirname(_clean(p).rstrip("/")) for grant in grants for p in (grant.path, grant.host_dir) if p}
    return any(parent != "/" and under(path, parent) for parent in parents)


def outside_every(grants: Sequence[Grant], arguments: Mapping[str, Any]) -> str:
    """The first path-typed argument (`PATH_KEYS`, by name) that lies in none of the plugin's folders but beside them (`_beside`), as `_shown_path`
    carries it, else "". The room holds those folders and nothing else there, so a write to it can only fail after the owner's tap."""
    if not grants:
        return ""
    for key in PATH_KEYS:
        value = arguments.get(key)
        for text in (value if isinstance(value, list) else [value]):
            first = text.splitlines()[0] if isinstance(text, str) and text else ""
            if first.startswith("/") and _holding(grants, first) is None and _beside(grants, first):
                return _shown_path(text)
    return ""


#: The top-level folders of a Linux disk: `/tmp/a` or `/home/x` is never read as a folder of the owner's that happens to share the name.
_SYSTEM_TOPS = frozenset({"bin", "boot", "dev", "etc", "home", "lib", "lib64", "media", "mnt", "opt", "proc", "root", "run", "sbin", "srv", "sys", "tmp",
                          "usr", "var", "workspace", "Users", "Volumes", "private"})


def _by_own_name(grants: Sequence[Grant], name: str) -> Grant | None:
    """The one folder under a slot (`/mnt/notes`) whose own name, in the room or on the machine, is `name`; None for none, for two, or for a system place."""
    if not name or name in _SYSTEM_TOPS:
        return None
    hits = {grant.path: grant for grant in grants if grant.slot and name in {posixpath.basename(grant.path.rstrip("/")), posixpath.basename(grant.host_dir.rstrip("/"))}}
    return next(iter(hits.values())) if len(hits) == 1 else None


#: The owner's home at the front of a folder's path on the machine: `/Users/<name>` on a Mac, `/home/<name>` on Linux.
_HOME = re.compile(r"^/(?:Users|home)/[^/]+(?=/|$)")
#: How a model spells the owner's home at the front of a path it writes.
_TILDE = re.compile(r"^(?:~|\$HOME|\$\{HOME\})(?=/|$)")


def _below(path: str, root: str) -> str | None:
    """What of `path` lies below `root` ("" for the folder itself), compared without regard to case as a Mac's disk is; None when it is not in it."""
    here, there = _clean(path).rstrip("/") or "/", _clean(root).rstrip("/")
    if here.lower() == there.lower():
        return ""
    return here[len(there):] if len(here) > len(there) and here.lower().startswith(there.lower() + "/") and len(here.lower()) == len(here) else None


def _home_spelled(host_dir: str) -> str:
    """`host_dir` as the owner would say it: `~/Downloads` for `/Users/<name>/Downloads`, else as it is."""
    found = _HOME.match(_clean(host_dir))
    return "~" + _clean(host_dir)[found.end():] if found else host_dir


def _from_the_machine(grants: Sequence[Grant], text: str) -> str | None:
    """The room's path for `text` when it is a path on the owner's machine inside a folder given (`~/Downloads/a.pdf`, `/Users/<name>/Downloads/a.pdf`), else None.
    A path that starts at the home is read against each folder's place below its home; an absolute one against the folder's own path. The innermost folder wins."""
    tilde = _TILDE.match(text)
    best: tuple[int, str] | None = None
    for grant in grants:
        if not grant.host_dir:
            continue
        if tilde:
            home = _HOME.match(_clean(grant.host_dir))
            if home is None:
                continue
            rest = _below("/" + text[tilde.end():].lstrip("/"), _clean(grant.host_dir)[home.end():] or "/")
        else:
            rest = _below(text, grant.host_dir)
        if rest is not None and (best is None or len(grant.host_dir) > best[0]):
            best = (len(grant.host_dir), grant.path.rstrip("/") + rest)
    return best[1] if best else None


def described(grants: Sequence[Grant]) -> str:
    """The folders a plugin was given, as the model is told them beside its listing tools: where the room holds each and where it is on the owner's machine. "" for none.
    A model told only the folder's name on the machine writes `~/Downloads`, which the room does not hold."""
    if not grants:
        return ""
    shown = ", ".join(f"{grant.path} ({_home_spelled(grant.host_dir)} on the user's machine)" for grant in grants)
    return f"Its folders: {shown}; use these paths."


def _moved_in(grants: Sequence[Grant], text: Any) -> Any:
    """`text` as the room's path when it is a path on the owner's machine inside a folder given (`~/Downloads` -> `/mnt/downloads`) or names one folder by its own
    name at the top (`/notes/a.md` -> `/mnt/notes/a.md`), else `text` as it came."""
    if not isinstance(text, str) or "\n" in text:
        return text
    if _TILDE.match(text) or (text.startswith("/") and _holding(grants, text) is None):
        if (moved := _from_the_machine(grants, text)) is not None:
            return moved
    if not text.startswith("/") or _holding(grants, text) is not None:
        return text
    top, _, rest = text.lstrip("/").partition("/")
    grant = _by_own_name(grants, top)
    return text if grant is None else grant.path.rstrip("/") + (f"/{rest}" if rest else "")


def only_bare(arguments: Any, grants: Sequence[Grant] = ()) -> bool:
    """Whether a call names a path with no folder in front: at least one path-typed argument (`PATH_KEYS`) is a name like `todo.txt` or `Projects/todo.txt`, and every other one
    that starts with `/` lies in a folder given (`grants`; `~/Downloads` was already made `/mnt/downloads` by `into_room`). A move from `/mnt/projects/a.txt` to `b.txt` is that
    case: the bare name is the model's spelling, the granted one is no folder left out. Any path outside the folders, or a `~` that stayed one, is the owner's to read. The room
    reads a bare name against its own working folder, which is none of the owner's, so a refusal of it is the model's spelling (`core.runs.notices.bare_hint`)."""
    if not isinstance(arguments, Mapping):
        return False
    named = []
    for key in PATH_KEYS:
        value = arguments.get(key)
        named += [text.splitlines()[0].strip() for text in (value if isinstance(value, list) else [value]) if isinstance(text, str) and text.strip()]
    bare = [text for text in named if not text.startswith("/") and not _TILDE.match(text)]
    return bool(bare) and all(text in bare or (text.startswith("/") and _holding(grants, text) is not None) for text in named)


def into_room(grants: Sequence[Grant], arguments: Any) -> Any:
    """`arguments` with each path-typed one (`PATH_KEYS`) inside a given folder, or naming a folder by its own
    name at the top, made that folder's room path; else as they came.

    A machine path moves for any folder. A top-level name moves only for a folder under a slot (`/mnt/<name>`)
    whose name is unique. Changed BEFORE the sentinel decides, so card, ticket and room see the same path and
    a write meets the folder's mode. A plugin with one fixed folder (`/vault`) is never changed."""
    if not grants or not isinstance(arguments, Mapping):
        return arguments
    out = dict(arguments)
    for key in PATH_KEYS:
        value = out.get(key)
        out[key] = [_moved_in(grants, item) for item in value] if isinstance(value, list) else _moved_in(grants, value)
        if key not in arguments:
            del out[key]
    return arguments if out == dict(arguments) else out


def noticed(tool: str, reason: str | None, arguments: Any) -> dict[str, Any] | str | None:
    """What a notice of a refused write may say of the folder, by its reason: `refused_folder` for a read-only one, `{tool, file}` for one in no
    folder the plugin was given (`FOLDER_NOT_GIVEN`: the file a path-typed argument named, from the call's own arguments), else None."""
    if reason in (notices.FOLDER_READ_ONLY, notices.FOLDER_READ_ONLY_OUTSIDE):
        return refused_folder(tool, arguments)
    if reason != notices.FOLDER_NOT_GIVEN or plugin_of(tool) is None:
        return None
    given = arguments if isinstance(arguments, Mapping) else {}
    named = next((value for value in (given.get(key) for key in PATH_KEYS) if isinstance(value, str) and value.startswith("/")), "")
    return {"tool": tool.split("__", 2)[2], **({"file": _shown_path(named)} if named else {})}


#: What `refused_folder` answers for a folder the owner has widened since the refusal: nothing to say or offer.
WIDENED = "widened"

#: The argument names that carry a path to write: only these name the file a notice shows. `content`, `text`,
#: `body` and `data` are the model's words, never a path.
PATH_KEYS = ("path", "paths", "file_path", "filepath", "file", "filename", "source", "destination", "target", "directory", "dir", "src", "dst", "dest")

#: The most of a tried path a notice carries: about two lines of a chat column. Longer is cut and marked.
TRIED_CAP = 160


def _shown_path(text: str) -> str:
    """A tried path as a notice carries it: its first line, normalised, cut at `TRIED_CAP` with a marked ellipsis. A surface still draws it through its
    visibility rules (control and bidi characters made visible), as a value, never inside a sentence."""
    lines = text.splitlines()
    plain = posixpath.normpath(lines[0]) if lines and lines[0] else ""
    return plain if len(plain) <= TRIED_CAP else plain[:TRIED_CAP - 1] + "…"


def _tried(arguments: Mapping[str, Any], grants: Sequence[Grant], grant: Grant) -> str:
    """The first path-typed argument (`PATH_KEYS`, by name) that lies in `grant`, as `_shown_path` carries it, else ""."""
    for key in PATH_KEYS:
        value = arguments.get(key)
        for text in (value if isinstance(value, list) else [value]):
            if isinstance(text, str) and text.startswith("/") and _holding(grants, text.splitlines()[0] if text else text) is grant:
                return _shown_path(text)
    return ""


def refused_folder(tool: str, arguments: Any, store: policystore.PolicyStore | None = None) -> dict[str, Any] | str | None:
    """What a notice may say of a refused write `tool`, from the plugin's settings as they stand. Nothing is
    written.

    `{tool, path, host_dir, file, offer}` for the read-only folder the call named; `{tool}` when the folder
    cannot be read back (cut or hashed arguments); `WIDENED` when the path now lies in a read-write folder;
    None for a tool that is not the plugin's write or a plugin gone.

    The folder is the most specific grant over the call's OWN recorded arguments and the plugin's OWN grants,
    so outside text can only name a folder this call named. `offer` is false where the owner cannot widen it
    here: a path the plugin declared read-only, a high-tier plugin, or a spelling the Folders setting would
    refuse."""
    plugin = plugin_of(tool)
    if plugin is None:
        return None
    try:
        held = (store or policystore.files()).read(plugin)
    except (OSError, ValueError):
        return None
    name = tool.split("__", 2)[2]
    declared = next((own for own, how in dict(held.spec.directions or ()).items() if own == name and how is Direction.WRITE), None) if held else None
    if held is None or declared is None:
        return None
    if not isinstance(arguments, Mapping):
        return {"tool": declared}
    grants = grants_of(plugin, held.spec, held.settings)
    hit = _named(grants, arguments)
    if hit is None:
        named = [text for text in _strings(arguments) if text.startswith("/") and _holding(grants, text) is not None]
        return WIDENED if named else {"tool": declared}
    grant = hit[0]
    return {"tool": declared, "path": grant.path, "host_dir": grant.host_dir, "file": _tried(arguments, grants, grant), "offer": grant.offered}


def _spots(grant: Grant, grants: Sequence[Grant] = ()) -> tuple[str, ...]:
    """Where a command names a folder: its place in the room, the folder behind it, the slot above it (`ls /mnt`), and its own name at the top (`/notes`)
    when that names it alone among `grants` (`_by_own_name`)."""
    own = posixpath.basename(grant.path.rstrip("/"))
    top = f"/{own}" if grant.slot and _by_own_name(grants or (grant,), own) is grant else ""
    return tuple(dict.fromkeys(p.rstrip("/") for p in (grant.path, grant.host_dir, grant.slot, top) if p.rstrip("/")))


def named_in(grants: Sequence[Grant], command: str) -> tuple[Grant, str] | None:
    """The folder a shell `command` names, with the spelling it used, or None; of several, the most exact (`/mnt/docs` before the slot `/mnt`).
    A path is named whole: `/mnt/notes` is not found in `/mnt/notes-old` or `/srv/mnt/notes`."""
    found = [(grant, spot) for grant in grants for spot in _spots(grant, grants) if re.search(rf"(?<![\w.~/-]){re.escape(spot)}(?![\w.-])", command)]
    return max(found, key=lambda hit: len(hit[1]), default=None)


#: `find` in command position (the start, or after `;`, `&`, `|`, `(`, optionally under `sudo`), with `/` itself as its first path.
_FIND_ROOT = re.compile(r"(?:^|[;&|(])\s*(?:sudo\s+)?find\s+(?:-[HLP]\s+)*/(?=$|[\s;&|)])")

#: The characters that make a pattern a glob of the model's own.
_GLOB = frozenset("*?[]{}")


def searches_disk(command: str) -> bool:
    """Whether a shell `command` runs `find` over the whole disk (`find / -name x`). `find /workspace` and `echo find /` do not."""
    return bool(_FIND_ROOT.search(command))


def recursive_pattern(pattern: Any) -> Any:
    """`**/<name>` for a bare file name, else `pattern` as written: a glob character or a `/` makes it the model's own pattern."""
    if not isinstance(pattern, str) or not pattern.strip():
        return pattern
    name = pattern.strip()
    return pattern if "/" in name or _GLOB & set(name) else f"**/{name}"

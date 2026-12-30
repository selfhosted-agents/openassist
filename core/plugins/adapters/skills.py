"""A plugin's skills in the registry, source `plugin:<name>`.

`register` is the owner's tap on a card that showed each whole `SKILL.md`, so it records their accept of those
bytes and grants what the card said loads (`scripts/` are never loaded; `always:` is refused). `forget` takes
the grants back from the grant store. Bundles are copied with `allowed-tools` narrowed to the plugin's own.

Checks run before any write, and a failed write is undone. The staging folder is agent-writable, so a bundle
is read once, by handle without following links (`rootfd.read_folder`), hashed and written from those bytes;
a swapped folder or planted link reads as nothing. It must match the hash the install recorded.
"""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
from collections.abc import Callable, Sequence
from pathlib import Path

from core.plugins.adapters import bundles
from core.plugins.app.install import InstallError
from core.plugins.domain.skill import Bundle
from core.skills import bundled as bundled_mod
from core.skills import frontmatter, grants, registry
from core.util import rootfd, shape

__all__ = ["PluginSkills"]

_KEY = "allowed-tools"
#: What a pass of `adopt` leaves on the volume when it is done, and what a bundle is called while it is built.
_ADOPTED, _TEMP = ".legacy-skills-adopted", ".adopting-"


def source_of(plugin: str) -> str:
    return f"plugin:{plugin}"


def narrowed(text: str, own: Sequence[str]) -> str:
    """`text` with `allowed-tools` limited to `own` (all of them if it asked for none); any other name is `ValueError`."""
    match = frontmatter.FENCE.match(text)
    if match is None:
        raise ValueError("no frontmatter")
    asked = frontmatter.parse(match.group(1)).get(_KEY)
    if asked is not None and not isinstance(asked, str):
        raise ValueError(f"{_KEY} is not a list of names")
    wanted = (asked or "").replace(",", " ").split()
    if stray := [name for name in wanted if name not in own]:
        raise ValueError(f"{_KEY} names {stray[0]}, which is not one of this connector's tools")
    lines = [line for line in match.group(1).splitlines() if not line.startswith(f"{_KEY}:")]
    return "---\n" + "\n".join([*lines, f"{_KEY}: {' '.join(wanted or own)}"]) + "\n---\n" + text[match.end():]


def _left_out(path: str) -> bool:
    """What a copy leaves out: any `scripts` folder or file, in whatever case (a name differing only in case is one on a filesystem that folds it)."""
    return any(part.casefold() == "scripts" for part in path.split("/"))


class PluginSkills:
    """The skills registry, as a plugin's install writes to it."""

    def __init__(self, connect: Callable[[], sqlite3.Connection], root: Path | None = None, staged: Path | None = None) -> None:
        self._connect, self._root, self._staged = connect, root, staged

    def _folder(self) -> Path:
        return self._root or registry.root()

    def _stage(self, plugin: str, own: Sequence[str], bundle: Bundle) -> dict[str, bytes]:
        """The files to install for `bundle`, or `InstallError`; writes nothing. Read once under the staging root."""
        said = f"The skill {bundle.name} cannot be registered"
        root = self._staged or bundles.staging_root()
        try:
            try:
                parts = Path(bundle.path).relative_to(root).parts
            except ValueError:
                raise OSError("it is not under the folder skills are staged in") from None
            if parts[-1:] != (bundle.name,):
                raise OSError("its folder is not named for it")
            files = rootfd.read_folder(root, parts)
            if bundled_mod.digest_of(files) != bundle.sha256:
                raise InstallError(f"{said}: it is not the bundle the install recorded.")
            if not registry.NAME_OK.match(bundle.name) or registry.is_reserved(bundle.name) or (self._folder() / bundle.name).exists():
                raise InstallError(f"{said}: its name is taken.")
            if "SKILL.md" not in files:
                raise OSError("it has no SKILL.md")
            raw = files["SKILL.md"].decode("utf-8")
            if raw != bundle.text:
                raise InstallError(f"{said}: it is not the text the card showed.")
            if bundles.asks_always(raw):
                raise InstallError(f"{said}: it asks to apply to every conversation (always:), which only a built-in skill may.")
            text = narrowed(raw, own)
        except (OSError, ValueError) as exc:
            raise InstallError(f"{said}: {exc}.") from None
        kept = {path: body for path, body in files.items() if not _left_out(path)}
        return {**kept, "SKILL.md": text.encode("utf-8")}

    def register(self, plugin: str, tools: Sequence[str], bundles: Sequence[Bundle], *, by: str) -> tuple[str, ...]:
        """Register each bundle, writing and undoing only by a handle on the skills root that follows no link."""
        if not bundles:
            return ()
        staged = [(bundle, self._stage(plugin, tools, bundle)) for bundle in bundles]
        made: list[str] = []
        try:
            shape.ensure_folder(self._folder())
            with rootfd.opened(self._folder()) as fd, contextlib.closing(self._connect()) as conn:
                if fd is None:
                    raise OSError("the skills folder is not a plain folder")
                try:
                    for bundle, files in staged:
                        rootfd.make(fd, bundle.name)       # exclusive: a folder another install made since `_stage` looked is not ours to copy into or to take back
                        made.append(bundle.name)           # before the copy: one that fails midway leaves a folder the undo must find
                        rootfd.fill(fd, bundle.name, files)
                        where = self._folder() / bundle.name
                        row = registry.register(conn, registry.read_skill(where, source=source_of(plugin)), installed_by=by,
                                                source_ref=source_of(plugin), origin_note=f"brought by the connector {plugin}")
                        registry.record_review(conn, row, files)
                        grants.accept(bundle.name, row.bundle_sha256, owner=source_of(plugin), loads=bundle.loaded)
                        if bundle.loaded:
                            registry.set_enabled(conn, row.bundle_sha256, True)
                except (OSError, ValueError, sqlite3.Error):    # a registry that fails on a later bundle takes back the earlier ones
                    self.forget(plugin)
                    for name in made:
                        rootfd.remove(fd, name)
                    raise
        except (OSError, ValueError, sqlite3.Error) as exc:
            raise InstallError(f"A skill of {plugin} could not be registered ({type(exc).__name__}).") from None
        return tuple(bundle.name for bundle, _ in staged)

    def adopt(self, legacy: Path) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """`(moved, left)`: bundles from the old `legacy` folder copied here once.

        Only bytes read by handle that still hash to their row, under a non-reserved name; anything else is
        `left`. Nothing is overwritten or deleted, and each copy is renamed into place. Once is a marker on
        this volume: the rows live on an agent-writable volume, so repeating the pass would give the agent a
        standing way onto the console's."""
        folder = self._folder()
        if legacy == folder or os.path.lexists(folder.parent / _ADOPTED):
            return (), ()
        try:
            names = sorted(os.listdir(legacy))
        except OSError:
            names = []
        if (hashes := self._hashes()) is None:
            return (), ()
        self._clear_temps()
        moved: list[str] = []
        left: list[str] = []
        for name in names:
            if name not in hashes or not registry.NAME_OK.match(name) or os.path.lexists(folder / name):
                continue
            try:
                if registry.is_reserved(name):
                    raise OSError("it is a bundled skill's name")
                self._bring(legacy, name, hashes[name])
            except (OSError, ValueError):
                left.append(name)
            else:
                moved.append(name)
        self._mark(folder.parent, moved, left)
        return tuple(moved), tuple(left)

    def _hashes(self) -> dict[str, set[str]] | None:
        """The hashes the registry holds for each name of a bundle that is not a bundled skill, or `None` when it cannot be read."""
        try:
            with contextlib.closing(self._connect()) as conn:
                found: dict[str, set[str]] = {}
                for skill in registry.all_skills(conn):
                    if skill.source != "bundled":
                        found.setdefault(skill.name, set()).add(skill.bundle_sha256)
                return found
        except sqlite3.Error:
            return None

    def _clear_temps(self) -> None:
        """What a pass that was killed left under a hidden name."""
        shape.ensure_folder(self._folder())
        with rootfd.opened(self._folder()) as fd:
            for stale in (rootfd.children(fd) if fd is not None else ()):
                if stale.startswith(_TEMP):
                    rootfd.remove(fd, stale)

    def _mark(self, volume: Path, moved: Sequence[str], left: Sequence[str]) -> None:
        """The pass is done: say so on the volume, with what it moved and left. Best effort; a marker that cannot be written means one more pass, which finds the same."""
        with contextlib.suppress(OSError, ValueError), rootfd.opened(volume) as fd:
            if fd is not None:
                out = rootfd.open_file(fd, [_ADOPTED], os.O_WRONLY | os.O_CREAT | os.O_EXCL)
                with os.fdopen(out, "w", encoding="utf-8") as handle:
                    json.dump({"moved": list(moved), "left": list(left)}, handle)

    def _bring(self, legacy: Path, name: str, wanted: set[str]) -> None:
        """One bundle from `legacy`, read by handle, built under a hidden name, renamed; `OSError` leaves nothing behind."""
        files = rootfd.read_folder(legacy.parent, (legacy.name, name))
        if bundled_mod.digest_of(files) not in wanted:
            raise OSError("it is no longer the bundle its row names")
        with rootfd.opened(self._folder()) as fd:
            if fd is None:
                raise OSError("the skills folder is not a plain folder")
            temp = _TEMP + name
            rootfd.remove(fd, temp)
            rootfd.make(fd, temp)
            try:
                rootfd.fill(fd, temp, files)
                os.rename(temp, name, src_dir_fd=fd, dst_dir_fd=fd)
            except OSError:
                rootfd.remove(fd, temp)
                raise

    def names(self, plugin: str) -> tuple[str, ...]:
        """The skills registered as this plugin's. A registry that cannot be read lists none."""
        try:
            with contextlib.closing(self._connect()) as conn:
                return tuple(sorted(skill.name for skill in registry.all_skills(conn) if skill.source == source_of(plugin)))
        except (OSError, sqlite3.Error):
            return ()

    def _remove(self, name: str) -> None:
        """Delete the folder a skill of this name was copied to, and only that.

        The row's name is agent-writable, so it must be a safe name, and removal goes through a handle that
        follows no link."""
        if registry.SAFE_NAME.match(name):
            with rootfd.opened(self._folder()) as fd:
                if fd is not None:
                    rootfd.remove(fd, name)

    def forget(self, plugin: str) -> bool:
        """Take back the plugin's grants by the console's grant store (`withdraw_owner`), never by a registry row, then its
        rows and folders.

        Only a record an accept card wrote names a folder to delete: a row's name is the agent's, and a folder may
        be the owner's. A row's pin is taken back, its folder kept."""
        try:
            taken, carded = grants.withdraw_owner(source_of(plugin))
        except (OSError, ValueError):
            return False
        try:
            with contextlib.closing(self._connect()) as conn:
                for skill in registry.all_skills(conn):
                    if skill.source == source_of(plugin) or grants.pin(skill.name, skill.bundle_sha256) in taken:
                        # a pin with no record (an install before the grant store) is taken back too
                        grants.withdraw(skill.name, skill.bundle_sha256)
                        registry.unregister(conn, skill.bundle_sha256)
                # A pin whose row is gone goes too, or a row written back under its name would be granted. Only the pin.
                grants.withdraw_unnamed({grants.pin(skill.name, skill.bundle_sha256) for skill in registry.all_skills(conn)})
                for name in sorted({p.partition("@")[0] for p in carded}):
                    self._remove(name)
        except (OSError, ValueError, sqlite3.Error):
            return False
        return True

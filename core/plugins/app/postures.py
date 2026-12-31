"""The owner's writes to an installed plugin: where a tool stands, and the folders behind its declared paths.

Each is one rename of `settings.json` (`PolicyStore.flip`), live at the sentinel's next decision and the
broker's next start. A write names the file it was built from, retries on a race a few times, then refuses;
it never overwrites another write. An Allow on a non-read or destructive tool needs `confirm`. `set_group`
only narrows (Off, or Off back to Ask), never writing an Allow, since earlier positions are not stored; an
Allow keeps its own tap. Mount rules are the broker's; here a mode may tighten a declared path, never widen.
"""

from __future__ import annotations

import contextlib
import dataclasses
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, TypeVar

from core.plugins.app import foldercheck
from core.plugins.domain import origin, slots
from core.plugins.domain.effects import does, label, sends
from core.plugins.domain.settings import Posture, Settings
from core.plugins.domain.slots import MANY_MAX
from core.plugins.domain.stored import Plugin, vouched, whole
from core.plugins.domain.workload_spec import Direction, FsEntry, FsMode, Runtime, Tier, WorkloadSpec
from core.plugins.ports import Change, Changes, ConflictError, SettingsRefused, StoreError

if TYPE_CHECKING:
    from core.plugins.adapters.policystore import PolicyStore

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from core.plugins.domain.block import Listed

__all__ = ["Flipped", "GROUP_POSTURES", "Refusal", "UNRECORDED", "Unrecorded", "PolicyStore", "add_folder", "remove_folder", "set_files", "set_group", "set_posture", "warning"]

#: How often a write is made again on what a racing write left before it is refused.
TRIES = 3
_ADVANCED = "in Settings › Privacy and asking › Advanced"
E = TypeVar("E", Tier, Runtime, FsMode)


class Refusal(Exception):  # noqa: N818
    """A write that changed nothing: `kind` `invalid`, `missing` or `state`; `code` is stable across rewordings."""

    def __init__(self, kind: str, code: str, why: str) -> None:
        super().__init__(why)
        self.kind, self.code = kind, code


@dataclass(frozen=True)
class Flipped:
    """Where the tool stands now. `warning` is the reason an Allow was not written until it is confirmed."""

    posture: Posture
    warning: str = ""


def warning(plugin: Plugin, tool: str, *, vouched: Callable[[], bool]) -> str:
    """The reason an Allow on `tool` must be confirmed, or empty when it need not be. `vouched` is asked only to word a reason."""
    spec = plugin.spec
    assert spec.directions is not None and spec.tier is not None
    how = dict(spec.directions)[tool]
    destructive = any(label(t) == "destructive" for t in plugin.tools if t["name"] == tool)
    if how is Direction.READ and not destructive:
        return ""
    kind = "a send" if how is Direction.SEND else "a destructive" if destructive else "a write"
    where = origin.recorded(spec.origin, spec.identity.name)
    if not where.checked:
        who = f"{'the MCP registry' if where.registry else 'a pasted line' if where.line else 'a package'}, where nothing was reviewed"
    else:
        who = "a checked publisher" if vouched() else "a publisher the checked list no longer vouches for"
    return f"{plugin.settings.tier_in_force(spec.tier).value}: {kind} tool, from {who}"


def _read(store: PolicyStore, name: str) -> Plugin:
    plugin = store.read(name)
    if plugin is not None and whole(plugin.spec):
        return plugin
    if name not in store.names():
        raise Refusal("missing", "no_such_plugin", "No connector by that name.")
    raise Refusal("state", "plugin_off", f"{name} is off: its files are missing, torn or not from one install, and a setting does not bring it "
                                          "back. Add it again.")


def _write(store: PolicyStore, name: str, plugin: Plugin, settings: Settings) -> bool:
    """Whether the write landed (`False` if another write moved the file); `Refusal` if the plugin went off or the store refused."""
    try:
        store.flip(name, settings, rev=plugin.rev)
    except ConflictError:
        return False
    except LookupError:
        raise Refusal("state", "plugin_off", f"{name} went off while this was saved, so nothing was saved.") from None
    except SettingsRefused as exc:
        raise Refusal("invalid", "folder_refused", str(exc)) from None
    return True


def _warn(plugin: Plugin, tool: str, listed: Callable[[], Mapping[str, Listed]]) -> str:
    return warning(plugin, tool, vouched=lambda: vouched(listed(), plugin.spec.identity.name, plugin.spec))


def _conflict() -> Refusal:
    return Refusal("state", "conflict", "The connector's settings kept changing while this was saved, so nothing was saved. Try again.")


def _tool_line(plugin: Plugin, tool: str, posture: Posture) -> str:
    """The line of the plugin's activity for one tool, in the words `_group_line` uses and naming the tool and what it does."""
    assert plugin.spec.directions is not None
    what = f"the {dict(plugin.spec.directions)[tool].value} tool {tool}"
    return f"You turned off {what}." if posture is Posture.OFF else f"You set {what} to {posture.value.capitalize()}."


class Unrecorded:
    """A `Changes` keeping nothing, for a writer already inside the target database's transaction (its decision is the record)."""

    def record(self, plugin: str, says: str) -> None:
        return None

    def recent(self, plugin: str, limit: int) -> tuple[Change, ...]:
        return ()


UNRECORDED = Unrecorded()


def set_posture(store: PolicyStore, listed: Callable[[], Mapping[str, Listed]], name: str, tool: str, posture: Posture, *,
                confirm: bool, changes: Changes = UNRECORDED) -> Flipped:
    """Set `tool` to `posture`. Narrowing never waits; `listed` is read only to word a warning. A position change logs
    one activity line before its rename."""
    for _ in range(TRIES):
        plugin = _read(store, name)
        postures = dict(plugin.settings.tools)
        if tool not in postures:
            raise Refusal("missing", "no_such_tool", f"{name} has no tool by that name.")
        # A send is held at Ask by what it is, not only by the stored `ask_only`: an install the start-up step has not moved yet is refused too, and an
        # Allow already on one is never answered as done.
        how = dict(plugin.spec.directions or ()).get(tool)
        if posture is Posture.ALLOW and how is not None and sends(tool, how):
            raise Refusal("invalid", "ask_only", f"{tool} sends to people, so it always asks: it can be Ask or Off. Turn it Off if you do not want it offered.")
        if postures[tool] is posture:
            return Flipped(posture)
        if posture is not Posture.OFF and tool in (plugin.spec.off_only or ()):
            raise Refusal("invalid", "off_only", f"{tool} stays off: the connector's list entry holds it off, because its answers could carry what the connector holds.")
        if posture is Posture.ALLOW and tool in (plugin.spec.ask_only or ()):
            raise Refusal("invalid", "ask_only", f"{tool} always asks: the connector's list entry does not let it be set to Allow. Turn it Off if you do not want it offered.")
        if posture is Posture.ALLOW and not confirm and (why := _warn(plugin, tool, listed)):
            return Flipped(postures[tool], why)
        changed = tuple(sorted({**postures, tool: posture}.items()))
        lines = [_tool_line(plugin, tool, posture)]
        _record(changes, name, lines)
        if _landed(store, changes, name, plugin, dataclasses.replace(plugin.settings, tools=changed), lines):
            return Flipped(posture)
        _unsaved(changes, name, lines)
    raise _conflict()


#: The two things a whole direction can be asked: every tool Off, or the tools that are Off back on. Neither is an Allow the owner asked for.
GROUP_POSTURES = ("off", "default")


def _members(plugin: Plugin, how: Direction | str) -> list[str]:
    """The tools of a group: those of direction `how`, or, for one of `effects.DOES`, those its plugin's page draws under it (`effects.does`)."""
    assert plugin.spec.directions is not None
    return [tool for tool, how_of in plugin.spec.directions if (how_of is how if isinstance(how, Direction) else does(tool, how_of) == how)]


def _grouped(plugin: Plugin, how: Direction | str, to: str) -> dict[str, Posture]:
    """The tools of group `how` that `to` moves, and where: `default` returns Off tools at Ask, never Allow."""
    held = dict(plugin.settings.tools)
    members = [tool for tool in _members(plugin, how) if tool in held and tool not in (plugin.spec.off_only or ())]
    if to == "off":
        return {tool: Posture.OFF for tool in members if held[tool] is not Posture.OFF}
    return {tool: Posture.ASK for tool in members if held[tool] is Posture.OFF}


#: A group of `effects.DOES` as the plugin's activity line names its tools.
_DOES_WORDS = MappingProxyType({"read": "tool{s} that read{s_}", "change": "tool{s} that change{s_} things", "send": "tool{s} that send{s_}",
                                "run": "tool{s} that run{s_} commands"})


def _group_line(how: Direction | str, to: str, moved: Mapping[str, Posture]) -> str:
    one = len(moved) == 1
    kind = f"{how.value} tool{'' if one else 's'}" if isinstance(how, Direction) else _DOES_WORDS[how].format(s="" if one else "s", s_="s" if one else "")
    many = f"{len(moved)} {kind}"
    return f"You turned off {many}." if to == "off" else f"You put {many} that were off back on, at Ask."


def set_group(store: PolicyStore, changes: Changes, name: str, how: Direction | str, to: str) -> dict[str, Posture]:
    """Turn group `how` Off, or (`default`) put its Off tools back at Ask, in one rename, logging one line; the tools moved.

    Never writes Allow, so it reads no list. `Refusal` for another `to`, `missing` for an empty group."""
    if to not in GROUP_POSTURES:
        raise Refusal("invalid", "bad_posture", "posture is off or default")
    for _ in range(TRIES):
        plugin = _read(store, name)
        assert plugin.spec.directions is not None
        if not _members(plugin, how):
            raise Refusal("missing", "no_such_tools", f"{name} has no {how.value if isinstance(how, Direction) else _DOES_WORDS[how].format(s='s', s_='')}.")
        moved = _grouped(plugin, how, to)
        if not moved:
            return {}
        lines = [_group_line(how, to, moved)]
        _record(changes, name, lines)
        changed = tuple(sorted({**dict(plugin.settings.tools), **moved}.items()))
        if _landed(store, changes, name, plugin, dataclasses.replace(plugin.settings, tools=changed), lines):
            return moved
        _unsaved(changes, name, lines)
    raise _conflict()


def _read_write(spec: WorkloadSpec, settings: Settings) -> set[str]:
    """The paths `settings` gives read-write: a folder with no mode of its own gets what the plugin declared."""
    assert spec.capabilities is not None    # the entry that answers for a row (`slots.governing`): a slot answers for every folder under it
    return {f.path for f in settings.files if (f.mode or getattr(slots.governing(spec.capabilities.files, f.path), "mode", None)) is FsMode.RW}


def _widened(plugin: Plugin, settings: Settings) -> list[str]:
    """The folders `settings` newly gives read-write that only the owner's override allows: on a plugin computed high and held lower."""
    spec = plugin.spec
    assert spec.tier is not None
    held = settings.tier_in_force(spec.tier)
    if spec.tier is not Tier.HIGH or held is Tier.HIGH:
        return []
    return [f"You gave {path} read-write, which a high tier does not allow: your override {_ADVANCED} holds {spec.identity.name} at {held.value}."
            for path in sorted(_read_write(spec, settings) - _read_write(spec, plugin.settings))]


def _record(changes: Changes, name: str, lines: list[str]) -> None:
    """Keep `lines` before the rename they are about (a line with no change does no harm, a change with no line does): `Refusal` if they cannot be."""
    try:
        for line in lines:
            changes.record(name, line)
    except StoreError as exc:
        raise Refusal("state", "activity_unwritten", f"Nothing was saved: the line for the connector's activity could not be written ({exc}).") from None


def _unsaved(changes: Changes, name: str, lines: list[str]) -> None:
    """The rename `lines` were kept for did not land: say so, best effort. Nothing is put back; a write made meanwhile is the owner's."""
    if lines:
        with contextlib.suppress(StoreError):
            changes.record(name, "That change was not saved: the connector's settings moved or the connector went off.")


def _landed(store: PolicyStore, changes: Changes, name: str, plugin: Plugin, settings: Settings, lines: list[str]) -> bool:
    """`_write`, with `lines` already kept: a write that raises says its change was not saved."""
    try:
        return _write(store, name, plugin, settings)
    except Refusal:
        _unsaved(changes, name, lines)
        raise


def _checked_rows(name: str, plugin: Plugin, rows: Any) -> Settings:
    """The settings with `rows` as folders, or the `Refusal` for the first rule broken (grammar, undeclared path, slot
    rule, mode wider than the ceiling)."""
    try:
        settings = plugin.settings.with_files(rows)
    except ValueError as exc:
        raise Refusal("invalid", "bad_files", f"Each folder is {{path, host_dir, mode?}}: an absolute host_dir of at most 4096 characters, with no . or .. and no control character ({exc}).") from None
    assert plugin.spec.capabilities is not None
    # A FOLDER ALREADY SAVED IS NOT JUDGED AGAIN HERE (a save that only changes a mode must not fail on what the owner was given before this rule); a new one is.
    kept = {folder.host_dir for folder in plugin.settings.files}
    if (said := foldercheck.first_refusal(f.host_dir for f in settings.files if f.host_dir not in kept)) is not None:
        raise Refusal("invalid", "bad_files", said)
    declared = plugin.spec.capabilities.files
    if (broken := slots.misuse(declared, [folder.path for folder in settings.files])) is not None:
        raise Refusal("invalid" if broken[0] != "slot_full" else "state", broken[0], broken[1])
    for folder in settings.files:
        if (entry := slots.governing(declared, folder.path)) is None:
            raise Refusal("invalid", "unknown_path", f"{name} declares no folder at {folder.path}.")
        if folder.mode is FsMode.RW and entry.mode is FsMode.RO:
            raise Refusal("invalid", "wider_than_declared", f"{folder.path} was declared read-only by the connector, so it cannot be given read-write.")
    return settings


def _save_files(store: PolicyStore, name: str, plugin: Plugin, rows: Any, changes: Changes) -> bool:
    """One try at saving `rows`; whether it landed. Read-write on a computed-high plugin needs the owner's override and is logged."""
    settings = _checked_rows(name, plugin, rows)
    lines = _widened(plugin, settings)
    _record(changes, name, lines)
    if _landed(store, changes, name, plugin, settings, lines):
        return True
    _unsaved(changes, name, lines)
    return False


def set_files(store: PolicyStore, name: str, rows: Any, *, changes: Changes) -> Plugin:
    """Save `rows` as the plugin's folders in place of the ones it had, and answer the plugin as it now stands."""
    for _ in range(TRIES):
        plugin = _read(store, name)
        if _save_files(store, name, plugin, rows, changes):
            return _read(store, name)
    raise _conflict()


def _the_slot(name: str, plugin: Plugin) -> FsEntry:
    assert plugin.spec.capabilities is not None
    if (entry := slots.slot(plugin.spec.capabilities.files)) is None:
        raise Refusal("state", "no_folder_slot", f"{name} takes one folder for each path it declares. Update it to a version that takes more than one, "
                                                 "and you can add more here.")
    return entry


def add_folder(store: PolicyStore, name: str, host_dir: Any, mode: Any, *, changes: Changes) -> Plugin:
    """Append one folder to the plugin's slot (`<slot>/<unique name>`) through `set_files`'s rules, keeping another tab's.

    `Refusal`: `no_folder_slot`, `slot_full`, `already_added`."""
    chosen = _pick(FsMode, mode, "bad_mode")
    if not isinstance(host_dir, str):
        raise Refusal("invalid", "bad_files", "host_dir is the full path of a folder on this machine, as text.")
    host_dir, bad = foldercheck.spelling(host_dir)
    if bad is not None:
        raise Refusal("invalid", "bad_files", bad.says)
    for _ in range(TRIES):
        plugin = _read(store, name)
        entry, rows = _the_slot(name, plugin), plugin.settings.file_rows()
        names = {part for row in rows if (part := slots.folder_name(entry.path, row["path"])) is not None}
        if any(row["host_dir"] == host_dir and slots.folder_name(entry.path, row["path"]) for row in rows):
            raise Refusal("state", "already_added", f"{host_dir} is already one of {name}'s folders.")
        if len(names) >= MANY_MAX:
            raise Refusal("state", "slot_full", f"{name} takes at most {MANY_MAX} folders and has {len(names)}. Take one back to add another.")
        new = {"path": f"{entry.path}/{slots.name_for(host_dir, names)}", "host_dir": host_dir, **({"mode": chosen.value} if chosen else {})}
        if _save_files(store, name, plugin, [*rows, new], changes):
            return _read(store, name)
    raise _conflict()


def remove_folder(store: PolicyStore, name: str, path: Any, *, changes: Changes) -> Plugin:
    """Remove one folder from the slot by room path; `Refusal`: `no_folder_slot`, `no_such_folder`."""
    for _ in range(TRIES):
        plugin = _read(store, name)
        entry, rows = _the_slot(name, plugin), plugin.settings.file_rows()
        if not isinstance(path, str) or slots.folder_name(entry.path, path) is None or not any(row["path"] == path for row in rows):
            raise Refusal("missing", "no_such_folder", f"{name} has no folder at that place in {entry.path}.")
        if _save_files(store, name, plugin, [row for row in rows if row["path"] != path], changes):
            return _read(store, name)
    raise _conflict()


def _pick(kind: type[E], value: Any, code: str) -> E | None:
    """`None` for none, else the member of `kind` the owner named, or the refusal."""
    if value is not None and not (isinstance(value, str) and value in {member.value for member in kind}):
        raise Refusal("invalid", code, f"{code.removeprefix('bad_')} is one of {', '.join(member.value for member in kind)}, or null for none.")
    return None if value is None else kind(value)


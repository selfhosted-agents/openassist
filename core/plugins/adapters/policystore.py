"""The plugin store, `<policy dir>/plugins/<name>/{spec,tools,settings}.json`. Only the console writes it.

The read-only mount is the authenticity control; the hash the integrity one. A file is
`{"body":<JSON>,"sha256":"<hex>"}` hashed over the body's bytes as framed, so no canonical form is needed
(the Go sentinel checks the same). `settings.json` is written last and holds the other two files' hashes, so
mixed files are not a plugin. A missing, torn or mismatched file, an unparsable body, or a tool with no
posture or direction is off: `read` answers `None`, `names` still lists it, a reader never raises.

A write names the settings hash it was built from (`Plugin.rev`); a moved file is `ConflictError`, so the
owner's `off` cannot be undone by a stale write. Compare and rename run under a `flock` on `<root>/.lock`. The postures held before a switch Off are kept
beside the store, in `<policy dir>/switched-off/<name>.json` (`kept_postures`).
"""

from __future__ import annotations

import dataclasses
import fcntl
import json
import re
import shutil
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from core import datadir
from core.plugins.domain.block import RESERVED, check_name
from core.plugins.domain.fields import text
from core.plugins.domain import risk, slots
from core.workload.canonical import canonical
from core.plugins.domain.settings import Posture, Settings
from core.plugins.domain.stored import Plugin
from core.plugins.domain.workload_spec import NAME, TOOL_PIN, FsMode, WorkloadSpec
from core.plugins.ports import ClashError, ConflictError, SettingsRefused
from core.util import shape
from core.util.atomic import atomic_write_bytes
from core.util.fingerprint import sha256_hex

__all__ = ["ClashError", "ConflictError", "Plugin", "PolicyStore", "SettingsRefused", "files", "seal", "unseal"]

_ORDER = ("tools", "spec", "settings")
_HEAD, _MID, _TAIL = '{"body":', ',"sha256":"', '"}'
#: The folder beside `plugins/` that holds each switched-off plugin's postures (`PolicyStore.keep_postures`), and the version of its file.
_KEPT, _KEPT_VERSION = "switched-off", 1


def files(policy_dir: Path | None = None) -> PolicyStore:
    """The store of this instance, resolved per call: the data directory is set per instance and per test."""
    return PolicyStore((policy_dir or datadir.policy_dir()) / "plugins")


def seal(body: object) -> tuple[str, str]:
    """(the file's text, its hash)."""
    text = canonical(body)
    digest = sha256_hex(text)
    return _HEAD + text + _MID + digest + _TAIL, digest


def unseal(path: Path) -> tuple[Any, str] | None:
    """(body, hash) of a file that is whole, `None` for anything else. The pending sources are sealed the same way."""
    try:
        raw = path.read_bytes().decode("utf-8")      # not `read_text`: it turns CRLF into LF, and the hash is over the bytes
    except (OSError, ValueError):
        return None
    body, mid, tail = raw[len(_HEAD):].rpartition(_MID)
    digest = sha256_hex(body)
    if not (raw.startswith(_HEAD) and mid and tail == digest + _TAIL):
        return None
    try:
        return json.loads(body), digest
    except (ValueError, RecursionError):
        return None


def _tools(raw: object) -> tuple[Mapping[str, Any], ...]:
    if not isinstance(raw, list) or not all(isinstance(t, dict) and isinstance(t.get("name"), str) for t in raw):
        raise ValueError("tools: a list of tools, each with a name")
    if len({t["name"] for t in raw}) != len(raw):
        raise ValueError("tools: a tool is listed twice")
    return tuple(raw)


def _match(tools: Sequence[Mapping[str, Any]], settings: Settings) -> None:
    """A posture for every advertised tool and for no other: an absent one would be each reader's own default."""
    advertised, given = {t["name"] for t in tools}, {name for name, _ in settings.tools}
    if advertised != given:
        raise ValueError(f"settings: a posture for each advertised tool and no other "
                         f"(missing {sorted(advertised - given)}, unknown {sorted(given - advertised)})")


def _directed(tools: Sequence[Mapping[str, Any]], spec: WorkloadSpec) -> None:
    """A direction for every advertised tool and for no other, as for a posture: the sentinel derives none of its own."""
    advertised, given = {t["name"] for t in tools}, {name for name, _ in spec.directions or ()}
    if spec.directions is None or advertised != given:
        raise ValueError(f"spec: a direction for each advertised tool and no other "
                         f"(missing {sorted(advertised - given)}, unknown {sorted(given - advertised)})")


def _folders(spec: WorkloadSpec, settings: Settings, *, writing: bool = False) -> Settings:
    """The settings with the tier's folder rule applied, or `SettingsRefused` with the owner's sentence.

    A mode may tighten a declared path, never widen it; a slot folder answers to the slot's ceiling; a write
    also refuses a slot-rule break. On a high tier a folder is read-only: `rw` is refused and an absent mode is
    written `ro`. Every folder write passes here."""
    declared = spec.capabilities.files if spec.capabilities else ()
    tier = settings.tier_in_force(spec.tier) if spec.tier else None
    start = risk.files_mode(tier) if tier else None
    if writing and (broken := slots.misuse(declared, [folder.path for folder in settings.files])):
        raise SettingsRefused(broken[1])
    rows = []
    for folder in settings.files:
        ceiling = entry.mode if (entry := slots.governing(declared, folder.path)) else None
        if folder.mode is FsMode.RW and ceiling is FsMode.RO:
            raise SettingsRefused(f"{folder.path} was accepted read-only, and a setting cannot widen it.")
        if start is not None and tier is not None:
            if folder.mode is FsMode.RW:
                raise SettingsRefused(f"{folder.path} cannot be read-write: {spec.identity.name} is on the {tier.value} tier, "
                                      "whose folders are read-only.")
            folder = folder._replace(mode=start)
        rows.append(folder)
    return dataclasses.replace(settings, files=tuple(rows))


class PolicyStore:
    """The plugin store, as a page and a use case read it."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def _dir(self, name: str) -> Path:
        return self.root / check_name(name)

    @contextmanager
    def _writing(self) -> Iterator[None]:
        with shape.open_lock(self.root / ".lock") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            yield

    def names(self) -> tuple[str, ...]:
        """Every plugin directory, off or on."""
        try:
            return tuple(sorted(p.name for p in self.root.iterdir()
                                if p.is_dir() and re.fullmatch(NAME, p.name) and p.name not in RESERVED))
        except OSError:
            return ()

    def _load(self, name: str) -> tuple[Plugin, Mapping[str, str]]:
        """The plugin and the hashes its settings recorded, or `ValueError` for any defect."""
        opened = {f: unseal(self._dir(name) / f"{f}.json") for f in _ORDER}
        spec, tools, settings = opened["spec"], opened["tools"], opened["settings"]
        if spec is None or tools is None or settings is None or not isinstance(settings[0], dict):
            raise ValueError(f"{name}: a file is missing, torn or off its hash")
        seals = settings[0].get("seals")
        if seals != {"spec": spec[1], "tools": tools[1]}:
            raise ValueError(f"{name}: the files are not from one install")
        plugin = Plugin(WorkloadSpec.from_dict(spec[0]), _tools(tools[0]),
                        Settings.from_dict({k: v for k, v in settings[0].items() if k != "seals"}), settings[1])
        if plugin.spec.identity.name != name:
            raise ValueError(f"{name}: the spec is another connector's")
        _match(plugin.tools, plugin.settings)
        _directed(plugin.tools, plugin.spec)
        # An old file with no mode on a high tier's folder reads as `ro`; a `rw` there turns the plugin off.
        return dataclasses.replace(plugin, settings=_folders(plugin.spec, plugin.settings)), seals

    def read(self, name: str) -> Plugin | None:
        """The plugin when it is installed and whole, else `None`."""
        try:
            return self._load(name)[0]
        except ValueError:
            return None

    def spec(self, name: str) -> WorkloadSpec | None:
        """The plugin's `spec.json` alone when whole, for removing or counting an off plugin; `None` otherwise."""
        try:
            opened = unseal(self._dir(name) / "spec.json")
            spec = WorkloadSpec.from_dict(opened[0]) if opened else None
        except ValueError:
            return None
        return spec if spec is not None and spec.identity.name == name else None

    def secret_names(self, other_than: str | None = None) -> frozenset[str]:
        """Secret names declared by installed plugins (off ones too) other than `other_than`'s: names a later install may not take."""
        return frozenset(secret for name in self.names() if name != other_than and (spec := self.spec(name)) is not None for secret in spec.secret_names)

    def declared_by(self, secret: str) -> tuple[str, ...]:
        """The installed plugins, off ones included, whose spec declares a secret named `secret`, sorted."""
        return tuple(sorted(name for name in self.names() if (spec := self.spec(name)) is not None and secret in spec.secret_names))

    def _clash(self, spec: WorkloadSpec, rooms: Sequence[str]) -> str:
        """Why an install may not take what it names (another's secret, a room's name); read under the write lock."""
        if shared := sorted(set(spec.secret_names) & self.secret_names(other_than=spec.identity.name)):
            return (f"{shared[0]} is a secret that a connector already installed declares, and a card says a secret is held for whoever names it, "
                    "so this card changed nothing.")
        if taken := sorted(set(rooms) & set(self.names())):
            return (f"{taken[0]} is a connector already installed, and a room of this package's servers would be named like it, "
                    "so this card changed nothing.")
        return ""

    def install(self, spec: WorkloadSpec, tools: Sequence[Mapping[str, Any]], settings: Settings, *,
                rev: str | None, exclusive: bool = False, rooms: Sequence[str] = ()) -> None:
        """Write all three, `tools` first and `settings` last.

        `rev` is the read plugin's `Plugin.rev` (None for a first install or an off plugin's repair); a mismatch is
        `ConflictError`. `exclusive` and `rooms` hold a package or registry install to its own names under the lock (`ClashError`)."""
        folder = self._dir(spec.identity.name)
        listed = _tools(list(tools))
        _match(listed, settings)
        _directed(listed, spec)
        settings = _folders(spec, settings, writing=True)
        tools_text, tools_hash = seal(list(listed))
        spec_text, spec_hash = seal(spec.to_dict())
        settings_text, _ = seal({**settings.to_dict(), "seals": {"spec": spec_hash, "tools": tools_hash}})
        with self._writing():
            current = self.read(spec.identity.name)
            if (current.rev if current else None) != rev:
                raise ConflictError(f"{spec.identity.name}: the connector changed since it was read")
            if exclusive and (clash := self._clash(spec, rooms)):
                raise ClashError(clash)
            for file, content in zip(_ORDER, (tools_text, spec_text, settings_text), strict=True):
                atomic_write_bytes(folder / f"{file}.json", content.encode())

    def remove(self, name: str) -> tuple[str, ...]:
        """Delete the plugin's directory, `settings.json` first so readers see it off at once; the files it held.

        `LookupError` if absent. The postures kept for its switch go with it."""
        with self._writing():
            try:
                folder = self._dir(name)
                held = tuple(sorted(p.name for p in folder.iterdir()))
            except (ValueError, OSError):
                raise LookupError(f"{name} is not installed") from None
            (folder / "settings.json").unlink(missing_ok=True)
            shutil.rmtree(folder)
            self.forget_postures(name)
        return held

    def _kept_file(self, name: str) -> Path:
        return self.root.parent / _KEPT / f"{check_name(name)}.json"

    def keep_postures(self, name: str, postures: Mapping[str, Posture]) -> None:
        """Keep where each of `name`'s tools stood, to be put back when the owner switches it on again. `OSError` when it cannot be written."""
        body = {"version": _KEPT_VERSION, "postures": {tool: posture.value for tool, posture in sorted(postures.items())}}
        atomic_write_bytes(self._kept_file(name), seal(body)[0].encode())

    def kept_postures(self, name: str) -> dict[str, Posture] | None:
        """What `keep_postures` kept for `name`, or `None` for none and for anything that is not a whole copy."""
        opened = unseal(self._kept_file(name))
        if opened is None:
            return None
        body = opened[0]
        if not (isinstance(body, dict) and body.get("version") == _KEPT_VERSION and isinstance(body.get("postures"), dict)):
            return None
        try:
            return {text(tool, TOOL_PIN, "postures"): Posture(posture) for tool, posture in body["postures"].items()}
        except (ValueError, TypeError):
            return None

    def forget_postures(self, name: str) -> None:
        """Drop the copy `keep_postures` made; none is nothing to do."""
        self._kept_file(name).unlink(missing_ok=True)

    def flip(self, name: str, settings: Settings, *, rev: str) -> None:
        """Replace `settings.json` alone by one rename; an off or missing plugin is `LookupError`. `rev` as for `install`."""
        folder = self._dir(name)
        with self._writing():
            try:
                plugin, seals = self._load(name)
            except ValueError:
                raise LookupError(f"{name} is not an installed connector that is on") from None
            if plugin.rev != rev:
                raise ConflictError(f"{name}: the settings changed since they were read")
            _match(plugin.tools, settings)
            settings = _folders(plugin.spec, settings, writing=True)
            atomic_write_bytes(folder / "settings.json", seal({**settings.to_dict(), "seals": seals})[0].encode())

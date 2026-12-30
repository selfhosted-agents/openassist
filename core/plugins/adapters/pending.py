"""`<policy dir>/pending/<name>.json`: the source an install room is admitted from when no shipped list holds it.

The console writes the entry it resolved, then starts the install room; hostd and the broker re-derive the room
from it on the entry's hash. Only the console writes it (`PendingFiles`, the only writable mount), and only what it
resolved itself. A torn or off-hash file is no source. It outlives nothing: removed when listing ends and at
console start. It sits beside `plugins/` because everything inside is read as a plugin.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from core import datadir
from core.plugins.adapters.checked import source_digest
from core.plugins.adapters.policystore import seal, unseal
from core.plugins.domain.block import Listed, check_name, parse_entry
from core.plugins.domain.fields import exact
from core.util.atomic import atomic_write_bytes

__all__ = ["PendingFiles", "console_writer", "read"]

_VERSION = 1


def _directory(policy_dir: Path | None) -> Path:
    return (policy_dir or datadir.policy_dir()) / "pending"


def _listed(name: str, body: object) -> Listed:
    """The source `body` holds for plugin `name`, or `ValueError`: the parser of a checked list's entry, and an entry of this plugin."""
    parts = exact(body, ("version", "entry"), "pending")
    if type(parts["version"]) is not int or parts["version"] != _VERSION:
        raise ValueError("pending: version 1")
    entry = parse_entry(parts["entry"])
    if entry.name != name:
        raise ValueError("pending: the entry is another connector's")
    return Listed(entry, source_digest(parts["entry"]), parts["entry"])


def read(name: str, policy_dir: Path | None = None) -> Listed | None:
    """The source staged for plugin `name`, `None` for none or for anything that is not a whole source."""
    try:
        opened = unseal(_directory(policy_dir) / f"{check_name(name)}.json")
        return None if opened is None else _listed(name, opened[0])
    except (ValueError, KeyError, TypeError):
        return None


class PendingFiles:
    """The console's writer."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def stage(self, name: str, raw: Mapping[str, Any]) -> None:
        """Write `raw` as plugin `name`'s source; `ValueError` for what a reader would refuse (one parser for both)."""
        body = {"version": _VERSION, "entry": raw}
        _listed(check_name(name), body)
        target = self.root / f"{name}.json"
        atomic_write_bytes(target, seal(body)[0].encode())

    def clear(self, name: str) -> None:
        (self.root / f"{check_name(name)}.json").unlink(missing_ok=True)

    def clear_all(self) -> None:
        for staged in self.root.glob("*.json"):
            staged.unlink(missing_ok=True)


def console_writer(policy_dir: Path | None = None) -> PendingFiles:
    """The writer for this instance, resolved per call: the data directory is set per instance and per test."""
    return PendingFiles(_directory(policy_dir))

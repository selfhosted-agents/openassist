"""The checked list, `config/plugins/checked/`: the plugins this build vouches for, each at the version or digest checked;
shipped in images, changed only by release.

An entry's `source_digest` is the sha256 of its canonical JSON (plus the product's own source for a `bundled` image): what an install room
is ticketed on and `pins.manifest` records. A one-byte edit is another source, so old tickets buy nothing and installs are offered the
update. Owner-network entries ship a placeholder applied from `core/lab.py` after the digest. A missing or broken list is `StoreError`,
never empty: "nothing is checked" would refuse wrongly, and a default would admit the unchecked.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from core import lab as lab_file
from core.plugins.domain.block import Listed, parse_entry
from core.workload import catalog
from core.workload.canonical import sha256_of
from core.plugins.ports import StoreError
from core.rooms.adapters import sources as bundled_sources
from core.workload.spec import Refused
from core.util.fingerprint import sha256_hex

__all__ = ["load", "path", "source_digest"]


def path() -> Path:
    """The catalog's directory."""
    return catalog.directory()


def _bundled_refs(raw: object) -> list[str]:
    """The `ref` of each `bundled` image of the entry as written; nothing for a shape the entry's parser will refuse."""
    servers = raw.get("block", {}).get("servers", {}) if isinstance(raw, dict) and isinstance(raw.get("block"), dict) else {}
    images = [server.get("image") for server in servers.values() if isinstance(server, dict)] if isinstance(servers, dict) else []
    return sorted({image["ref"] for image in images if isinstance(image, dict) and image.get("kind") == "bundled" and isinstance(image.get("ref"), str)})


def source_digest(raw: object, root: Path | None = None) -> str:
    """The sha256 of entry `raw` as written, plus each bundled image's first-party source; `ValueError` if that source is missing."""
    refs = _bundled_refs(raw)
    if not refs:
        return sha256_of(raw)
    try:
        source = {ref: {path: sha256_hex(body) for path, body in bundled_sources.read(ref, root).items()} for ref in refs}
    except Refused as exc:
        raise ValueError(f"checked list: {exc}") from None
    return sha256_of({"entry": raw, "source": source})


def _checked(row: dict[str, Any]) -> dict[str, Any]:
    """The entry without its blurb, notes, verbs and examples: what is hashed and what a staged source records is what was checked, and a sentence about it is not."""
    return {key: value for key, value in row.items() if key not in ("blurb", "notes", "verbs", "examples")}


def _listed(row: dict[str, Any], owner: lab_file.Lab, root: Path | None) -> Listed:
    try:
        merged, setup = lab_file.apply(row, owner)
        entry = parse_entry(merged)
    except ValueError as exc:
        merged, _ = lab_file.apply(row, lab_file.EMPTY)
        entry, setup = parse_entry(merged), f"Needs setup: your lab file's row for {row['name']} is not right ({exc})."
    return Listed(entry, source_digest(_checked(row), root), _checked(row), setup)


def load(directory: Path | None = None, lab: lab_file.Lab | None = None, plugins: Path | None = None) -> dict[str, Listed]:
    """Every listed plugin by name, with the owner's addresses from `lab` (by default the file `OPENASSIST_LAB_FILE` names). The refusal names the defect and never a value of the list."""
    try:
        rows = catalog.read(directory or path())["plugins"]
        owner = lab if lab is not None else lab_file.read()
        found = {row["name"]: _listed(row, owner, plugins) for row in rows if isinstance(row, dict)}
        if len(found) != len(rows):
            raise ValueError("checked list: each connector is an object and is listed once")
    except (OSError, ValueError, KeyError) as exc:
        why = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
        raise StoreError(f"the checked list could not be read ({why})") from None
    return found

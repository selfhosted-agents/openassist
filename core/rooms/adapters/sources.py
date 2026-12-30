"""First-party plugin source: what a `bundled` image is built from (`core/rooms/domain/image.py`).

The product ships `plugins/<name>/<package>` beside `config/` (in a checkout at the repository root, in an install under `core/_shipped`); the broker reads that
directory itself, so a request can only choose among what the product shipped, and the bytes are never fetched, never named against an index, and cannot be a
symlink out of the tree. The package directory is the name with `_` for `-`; only `.py` and `.json` files go, and the whole is capped.
"""

from __future__ import annotations

from pathlib import Path

from core import datadir
from core.workload.spec import Refused

__all__ = ["MAX_BYTES", "MAX_FILES", "read"]

MAX_FILES, MAX_BYTES = 64, 1024 * 1024
_KEPT = (".py", ".json")


def read(ref: str, root: Path | None = None) -> dict[str, bytes]:
    """The files of `plugins/<ref>/<ref with _>` as `{<package>/<relative path>: bytes}`, or `Refused` when the product ships no such plugin or it is not whole."""
    package = ref.replace("-", "_")
    base = (root or datadir.shipped_root() / "plugins") / ref / package
    if base.is_symlink() or not base.is_dir():
        raise Refused("no_such_source", "the product ships no connector source by that name")
    files = {f"{package}/{path.relative_to(base).as_posix()}": path.read_bytes() for path in sorted(base.rglob("*"))
             if path.is_file() and not path.is_symlink() and path.suffix in _KEPT and "__pycache__" not in path.parts}
    if not files or len(files) > MAX_FILES or sum(map(len, files.values())) > MAX_BYTES or any(p.is_symlink() for p in base.rglob("*")):
        raise Refused("source_not_whole", "the connector's source is empty, has a link in it, or is over the size the broker builds")
    return files

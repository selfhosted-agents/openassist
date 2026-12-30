"""The entry an install by registry name proposes: checked-list shaped, from the record, inference, and the programs the broker found.

The program is the package's own `bin` from the pinned lock, reported by the broker, never guessed: one `bin`; several, the one named
as the package (npx's rule); otherwise nothing installs. The room runs `node` on it with the record's fixed arguments and values;
secret variables are typed tokens, never given a value here. The tier is the floor: every field is inferred.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Collection, Mapping
from typing import Any

from core.plugins.domain.block import RESERVED
from core.plugins.domain.image import ImageKind
from core.plugins.domain.patterns import VERSION
from core.workload.spec import NAME
from core.plugins.domain.infer import Inference
from core.plugins.domain.launch import Launch
from core.plugins.domain.registry import Resolved, ResolveError
from core.plugins.domain.risk import FLOOR

__all__ = ["CLOSURE", "entry_of", "environment", "plugin_name", "program"]

#: Where the npm template puts the closure's packages, and the runtime (Node's base image).
CLOSURE = "/mcp/node_modules"
PYPI_CLOSURE = "/mcp"
_RUNTIME = "node"


def _no(why: str) -> ResolveError:
    return ResolveError("not_installable", why)


def _slug(word: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", word.lower()).strip("-")


def plugin_name(registry_name: str) -> str:
    """The plugin's name here: the server's name led by its namespace's last label unless that is already one of its
    hyphen-separated words. A clash with an installed plugin is refused."""
    space, _, server = registry_name.partition("/")
    label = _slug(space.rpartition(".")[2])
    named = _slug(server)
    name = (named if label in named.split("-") else f"{label}-{named}")[:64].strip("-")
    if not named or not re.fullmatch(NAME, name) or name in RESERVED:
        raise _no("This server's name cannot be a connector's name here.")
    return name


def program(found: Resolved, bins: Mapping[str, str]) -> tuple[str, ...]:
    """The command a room runs for `found`: `node`, the package's program, and the record's fixed arguments. A pasted pypi line runs the
    program uvx names from the closure's `bin` (pip's `--target` puts it there); an image runs its entrypoint on the line's own words."""
    if found.image.kind is ImageKind.PYPI:
        return ("python", f"{PYPI_CLOSURE}/bin/{found.program}", *found.arguments)
    if found.image.kind is ImageKind.OCI:
        return found.arguments
    package = found.image.ref.rpartition("@")[0]
    if not bins:
        raise _no(f"{package} declares no program of its own (no `bin`), so a room has nothing to run: it is a library or it is run another way.")
    if len(bins) == 1:
        (command,) = bins
    elif (command := package.rpartition("/")[2]) not in bins:
        raise _no(f"{package} declares several programs ({', '.join(sorted(bins))}) and none is named as the package is, so nothing says which is the server.")
    path = posixpath.normpath(bins[command])
    if path.startswith(("/", "..")) or path == ".":
        raise _no(f"{package}'s program {command} is not a file inside the package.")
    return (_RUNTIME, f"{CLOSURE}/{package}/{path}", *found.arguments)


def environment(found: Resolved, secrets: Collection[str]) -> tuple[tuple[str, str], ...]:
    """The room's fixed environment: the record's values for non-secret variables (a required one with none is unaskable yet)."""
    pairs = []
    for option in found.variables:
        if option.name in secrets:
            continue
        if option.value:
            pairs.append((option.name, option.value))
        elif option.required:
            raise _no(f"This server needs {option.name}, a value only you could give, which an install by name cannot ask for yet.")
    return tuple(sorted(pairs))


def entry_of(found: Resolved, inferred: Inference, bins: Mapping[str, str]) -> dict[str, Any]:
    """The entry for `found`, built by the broker with `bins`; `ResolveError` for what cannot run."""
    name = plugin_name(found.name)
    command, *args = program(found, bins)
    env = environment(found, {row.var for row in inferred.secrets})
    server = {"image": found.image.to_dict(), "hosts": list(inferred.hosts), "secrets": [row.to_dict() for row in inferred.secrets]}
    pinned = {"version": found.version} if re.fullmatch(VERSION, found.version) else {"digest": found.digest}
    return {"name": name, "tier": FLOOR.value, **pinned, "block": {"version": 1, "servers": {name: server}},
            "launch": Launch(name, command, tuple(args), env).to_dict()}

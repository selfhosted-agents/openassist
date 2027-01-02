"""Which compose stack this process belongs to, for the commands a page tells the owner to run.

The console is told its stack's project name by the compose file (`OPENASSIST_PROJECT`); outside a container, or on a stack that was not told, it is the
default one. A hint that names `openassist`, or no project, on the owner's second stack runs against the first, so every command a page prints builds on these.
"""

from __future__ import annotations

import os
import re

__all__ = ["DEFAULT", "console_container", "named", "project", "second"]

DEFAULT = "openassist"
#: What compose accepts in a project name (lower-case letters, digits, dashes and underscores, starting with a letter or digit): anything else is not a name to print in a command.
_NAME = re.compile(r"[a-z0-9][a-z0-9_-]*")
#: A compose command that names no project yet.
_COMPOSE = re.compile(r"docker compose (?!-p )")


def project() -> str:
    """The compose project this stack runs as: `OPENASSIST_PROJECT`, else `COMPOSE_PROJECT_NAME`, else `openassist`. A value that is not a name compose could have made is not printed."""
    for raw in (os.environ.get("OPENASSIST_PROJECT"), os.environ.get("COMPOSE_PROJECT_NAME")):
        if raw and _NAME.fullmatch(raw.strip()):
            return raw.strip()
    return DEFAULT


def second(name: str) -> bool:
    """True when `name` is a project compose could have made and is not the default stack's."""
    return name != DEFAULT and _NAME.fullmatch(name) is not None


def named(text: str, name: str | None = None) -> str:
    """`text` with this stack's project in each `docker compose` command of it, or `name`'s when the caller diagnoses a stack it was told (the host's doctor, which loads this file
    alone); unchanged on the default stack and for a `name` that is no project."""
    name = project() if name is None else name
    return _COMPOSE.sub(f"docker compose -p {name} ", text) if second(name) else text


def console_container() -> str:
    """The console's container, as compose names it: `<project>-console-1`."""
    return f"{project()}-console-1"

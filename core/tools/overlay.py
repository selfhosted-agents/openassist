"""Config the owner can turn, written over the repo's copy: to `policy` for routing and the schedule, to the
data directory for everything else.

Never the tracked file: a new build silently reverts it. `policy` holds routing (the chat-model pin must
survive a clean slate, which drops `state`) and the schedule (it turns unattended jobs on and off, so it lives
where only the console writes, not on the agent's `state`).

The write is atomic and locked (`core.util.jsonstate`: temp file plus `os.replace`), and a read costs a `stat` unless the file moved; the read
never raises (a corrupt overlay degrades to the repo default); a value equal to the default REMOVES the key, so later default changes still
reach the owner.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from core import datadir
from core.config import routing as routing_mod
from core.security import rails as rails_mod
from core.util import jsonstate
from core.util.atomic import atomic_write_bytes

__all__ = ["read", "nested", "write_key", "clear_key", "set_aside_key", "path_for", "atomic_write", "atomic_write_bytes",
           "OVERLAYS", "ON_POLICY"]

#: name -> overlay filename; `path_for` picks the directory. Names are what `Setting.binding` refers to. The
#: `policy` overlay is the gateway's (`namespaces`, `ask`), resolved by `core/security/rails`. The overlays
#: that live on the `policy` volume, which only the console writes.
ON_POLICY = frozenset({"routing", "schedule"})

OVERLAYS: dict[str, str] = {
    "routing": "routing.json",
    "schedule": "schedule-overrides.json",
    "policy": "policy-overlay.json",
}


def path_for(name: str) -> Path:
    """Where a config's overlay layer lives. Env vars win, so a test never writes into a real volume.

    Goes through `datadir.derived`, never a relative path: one resolver per file, matching
    `core/config/routing.overlay_path` (`tests/util/test_profile.py`).
    """
    if name == "policy":
        return rails_mod.overlay_path()
    filename = OVERLAYS[name]
    var = f"OPENASSIST_{name.upper()}_OVERLAY"
    if name in ON_POLICY and not os.environ.get(var):
        # Routing: `core/config/routing.overlay_path` must resolve the same file
        # (`tests/util/test_profile.py`). Schedule: `state` is agent-writable, and this file turns jobs on and
        # off with no card.
        return datadir.policy_dir() / filename
    return datadir.derived(var, filename)


def _state(name: str) -> jsonstate.JsonState:
    """The overlay as a file. Its write lock is the policy overlay's own (`rails.overlay_lock`, shared with `core.skills.grants`), else `<overlay>.lock` beside it,
    so two writers (two Models saves) never lose each other's key."""
    if name == "policy":
        return jsonstate.JsonState(lambda: path_for(name), lock=rails_mod.overlay_lock_path, nofollow=True, indent=2, sort_keys=True, newline=True)
    return jsonstate.JsonState(lambda: path_for(name), lock=lambda: path_for(name).with_name(path_for(name).name + ".lock"),
                               indent=2, sort_keys=True, newline=True)


def read(name: str) -> dict:
    """The overlay layer, or `{}`; a copy the caller may change. Never raises: a missing or corrupt overlay is not an outage."""
    try:
        got = _state(name).read({})
    except (OSError, ValueError):                 # unreadable, not UTF-8, not JSON
        return {}
    if not isinstance(got, dict):
        return {}
    return routing_mod.upgraded(got) if name == "routing" else got


def atomic_write(target: Path, payload: dict) -> None:
    """`payload` as JSON, written by `atomic_write_bytes` and dropped from the read cache (`jsonstate.write_bytes`)."""
    jsonstate.write_bytes(target, (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode())


def _locked(name: str):
    """Held around every read-modify-write."""
    return _state(name).locked()


def write_key(name: str, key: str, value: Any, *, default: Any = None,
              nest: str | None = None) -> bool:
    with _locked(name):
        return _write_key(name, key, value, default=default, nest=nest)


def _write_key(name: str, key: str, value: Any, *, default: Any = None,
               nest: str | None = None) -> bool:
    """Set one key in an overlay. Returns True if the file changed.

    `nest` addresses the object the key is in, dotted for one deeper (`models`, `models.effort`). Writing the default
    removes the key, so the overlay stays the list of places the owner disagreed with the shipped config.
    """
    current = read(name)
    before = json.dumps(current, sort_keys=True)

    holder = nested(current, nest, make=True)
    if default is not None and value == default:
        holder.pop(key, None)
        _prune(current, nest)
    else:
        holder[key] = value

    if json.dumps(current, sort_keys=True) == before:
        return False
    if current:
        _state(name).write(current)
    else:
        # An empty overlay is deleted, not written as `{}`.
        _state(name).delete()
    return True


def nested(current: dict, nest: str | None, *, make: bool = False) -> dict | None:
    """The object at the dotted `nest`; made (a corrupt one replaced, not merged) when `make`, else None when absent."""
    holder = current
    for part in (nest.split(".") if nest else ()):
        inner = holder.get(part)
        if not isinstance(inner, dict):
            if not make:
                return None
            inner = holder[part] = {}
        holder = inner
    return holder


def _prune(current: dict, nest: str | None) -> None:
    """Drop the objects along `nest` that a removal left empty, deepest first."""
    parts = nest.split(".") if nest else []
    for depth in range(len(parts), 0, -1):
        parent = nested(current, ".".join(parts[:depth - 1]))
        if parent is not None and parent.get(parts[depth - 1]) == {}:
            parent.pop(parts[depth - 1])


def clear_key(name: str, key: str, *, nest: str | None = None) -> bool:
    """Drop an override so the repo default applies again. True if the file changed."""
    with _locked(name):
        return _clear_key(name, key, nest=nest)


def _clear_key(name: str, key: str, *, nest: str | None = None) -> bool:
    current = read(name)
    holder = nested(current, nest)
    if not isinstance(holder, dict) or key not in holder:
        return False
    holder.pop(key)
    _prune(current, nest)
    if current:
        _state(name).write(current)
    else:
        _state(name).delete()
    return True


def set_aside_key(name: str, key: str) -> Path | None:
    """Put the shipped `key` back: the overlay is copied aside as `<file>.reset-<UTC stamp>` (kept, never deleted) and keeps every other key;
    one that does not read goes whole. The copy's path, or None when there was nothing to put back."""
    with _locked(name):
        target = path_for(name)
        try:
            raw = target.read_bytes()
        except FileNotFoundError:
            return None
        try:
            held = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError):
            held = None
        if isinstance(held, dict) and key not in held:
            return None
        aside = target.with_name(f"{target.name}.reset-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}-{time.time_ns() % 1000:03d}")
        atomic_write_bytes(aside, raw)
        rest = {k: v for k, v in held.items() if k != key} if isinstance(held, dict) else {}
        if rest:
            _state(name).write(rest)
        else:
            _state(name).delete()
        return aside

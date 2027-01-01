"""What a contributed surface may add to the live push, and the refusal when it may not.

**THIS IS THE SEAM THREE PROPOSED PLUGIN ARCHITECTURES BROKE ON.** The design review
attacked all three with the owner's own next feature — a home-server dashboard that wants to
show whether the box is up — and every one of them failed the same two ways, because both
sides of the live push are built from one hardcoded statement:

  * `core/views/reads/push.py::revisions` returns fourteen fixed keys from one SQL SELECT, so a
    contributed surface has **no way to be told anything changed**. `setInterval` is banned
    by `eslint.config.js` and by `test_nothing_polls_on_a_timer`, correctly — a tab that
    polls is a tab that spends the owner's battery on nothing — so "just poll" is not the
    escape hatch it looks like.
  * `core/views/surfaces/activity/counts.py::counts` builds its dict the same way, so a surface that
    declares `badge: "homeserver"` gets a dark dot forever and **no error anywhere**. That
    is the worst shape a defect can take: the feature looks built and is not.

So both merge a registry, and the registry is this module. A contributed reader is a
callable taking the connection and returning a value; it is registered by name; and the
merge happens after the fixed set is built, never inside the SQL, because a contributed
reader must not be able to take the core statement down with it.

**AN UNKNOWN KEY IS A REFUSAL, NOT A SILENCE.** `emittable()` is the set of names anything
can produce, fixed plus contributed, and `tests/contract/test_contributed_seam.py` asserts every
`badge` a manifest declares is in it. A surface cannot ship a badge that nothing lights.

**EVERY READER IS WRAPPED.** A contributed reader that raises loses its own key and leaves
every other one standing — the same rule the activity panel already applies to its
sources, for the same reason: this stream running at all is worth more than any one row in
it, and a plugin that throws must not be able to stop the owner seeing their approvals.
"""

from __future__ import annotations

import sqlite3
from typing import Callable

__all__ = ["revision", "count", "setting", "extra_revisions", "extra_counts", "emittable",
           "registered_revisions", "registered_counts", "registered_settings", "surface",
           "registered_surfaces",
           "SETTING_PREFIX", "NameTaken"]

#: Where a contributed lever's key must start. `x` is `contract/index.ts`'s
#: `EXTENSION_PREFIX` said in the settings registry's own vocabulary: a contributed name can
#: never shadow one the product ships, and a prefix is the cheapest form of that promise
#: that a person reading `x.homeserver.host` can also verify by eye.
SETTING_PREFIX = "x."

#: name -> a reader of one opaque version string. See `push.revisions` for what opaque
#: means and why nothing may parse these.
_REVISIONS: dict[str, Callable[[sqlite3.Connection], str]] = {}
#: name -> a reader of one integer. These are BADGE candidates: `contract/manifest.ts`'s
#: `BadgeKey` is what a surface declares and this is what can answer it.
_COUNTS: dict[str, Callable[[sqlite3.Connection], int]] = {}

#: The keys the core statements already produce. Named here rather than derived by calling
#: them, because deriving would need a connection and this set is consulted by a contract
#: test that has none — and because a collision has to be refused at REGISTRATION time,
#: which is import time, not at the first frame.
CORE_REVISIONS = frozenset({
    "events", "runs", "approvals", "proposals", "operations", "schedule", "ledger",
    "sessions", "memory", "todos", "bench", "grants", "activity",
})
CORE_COUNTS = frozenset({
    "approvals", "proposals", "unapplied", "running", "operations", "failed", "jobs",
    "runs", "permissions", "tasks", "needs_you", "busy", "news",
})


class NameTaken(ValueError):
    """A contributed key that shadows one the product ships.

    Refused rather than merged, and refused in the direction that protects the core: a
    plugin overwriting `approvals` would change the number the rail badge shows for the one
    queue the owner is the blocker on. A contributed ROUTE
    follows the same rule: it can never shadow a name the product ships.
    """


def revision(key: str) -> Callable:
    """Register a reader of one opaque revision string, by name."""
    def take(fn: Callable[[sqlite3.Connection], str]):
        if key in CORE_REVISIONS or key in _REVISIONS:
            raise NameTaken(f"the revision key {key!r} is already taken")
        _REVISIONS[key] = fn
        return fn
    return take


def count(key: str) -> Callable:
    """Register a reader of one integer, by name. This is what lights a badge."""
    def take(fn: Callable[[sqlite3.Connection], int]):
        if key in CORE_COUNTS or key in _COUNTS:
            raise NameTaken(f"the count key {key!r} is already taken")
        _COUNTS[key] = fn
        return fn
    return take


def _safely(readers: dict, conn: sqlite3.Connection, cast) -> dict:
    out = {}
    for key, fn in readers.items():
        try:
            out[key] = cast(fn(conn))
        except Exception:                                                 # noqa: BLE001
            # ONE KEY, NOT THE FRAME. See the module docstring: a contributed reader that
            # throws loses itself and nothing else. Silent on purpose — this runs twice a
            # second, and a log line per frame would be the loudest thing in the file.
            continue
    return out


def extra_revisions(conn: sqlite3.Connection) -> dict[str, str]:
    return _safely(_REVISIONS, conn, str)


def extra_counts(conn: sqlite3.Connection) -> dict[str, int]:
    return _safely(_COUNTS, conn, int)


def registered_revisions() -> frozenset[str]:
    return frozenset(_REVISIONS)


def registered_counts() -> frozenset[str]:
    return frozenset(_COUNTS)


def emittable() -> frozenset[str]:
    """Every badge key anything on this machine can produce.

    What `test_a_declared_badge_is_a_count_something_can_emit` compares a manifest against.
    A surface declaring anything outside this set is refused by the gate rather than
    rendering a dot that can never light.
    """
    return CORE_COUNTS | registered_counts()


# ------------------------------------------------------------------- settings ----

#: key -> the `Setting` a contributed surface declared. Merged by
#: `core.settings.store.registry()`, which is the function every read and every write
#: already validates against.
_SETTINGS: dict[str, object] = {}


def setting(declared) -> object:
    """Declare one contributed lever, and get a real one.

    **THE THIRD THING EVERY PROPOSED PLUGIN ARCHITECTURE ASSUMED AND NONE HAD.** A surface
    that wants to remember which host to read has nowhere to put it:
    `core.settings.store.set_value` raises `UnknownSetting` for any key the registry does not
    declare, and `PUT /api/v1/settings` turns that into a 404. All three designs wrote
    `openassist.settings.set(...)` as though it worked.

    THE DESIGN REVIEW ASKED FOR A SECOND STORE — one table, one migration. This registers
    into the FIRST one instead, and the difference is worth the paragraph. A second store
    would have its own read path, its own write path, its own provenance (or, more likely,
    none), and would appear on no screen: the settings room renders whatever the registry
    declares, so a lever outside the registry is a lever with no UI, no bounds checking, no
    `set by you, 4 Sep`, and no reset. Coming in through the registry, a contributed lever
    is a lever — it lands on `Advanced`, it validates against its own bounds, and it carries
    the same provenance columns everything else does.

    The one thing it costs is the prefix, which is the same promise `EXTENSION_PREFIX` makes
    about routes: a contributed name can never shadow one the product ships.
    """
    key = getattr(declared, "key", "")
    if not key.startswith(SETTING_PREFIX):
        raise NameTaken(
            f"a contributed lever must be namespaced — {key!r} does not start with "
            f"{SETTING_PREFIX!r}, and an unprefixed name can shadow one the product ships")
    if key in _SETTINGS:
        raise NameTaken(f"the setting {key!r} is already declared")
    _SETTINGS[key] = declared
    return declared


def registered_settings() -> dict:
    """Every contributed lever, for `core.settings.store.registry()` to merge."""
    return dict(_SETTINGS)


# ------------------------------------------------------------------- surfaces ----

#: name -> what a contributed surface declared about itself: the row the Extensions hub draws.
_SURFACES: dict[str, dict] = {}


def surface(name: str, *, title: str, route: str, box: str) -> dict:
    """Declare one contributed surface; refused when the name is taken, like a lever."""
    if name in _SURFACES:
        raise NameTaken(f"the surface {name!r} is already declared")
    _SURFACES[name] = {"title": title, "route": route, "box": box}
    return dict(_SURFACES[name])


def registered_surfaces() -> dict[str, dict]:
    """Every contributed surface, for `GET /extensions`."""
    return {name: dict(row) for name, row in _SURFACES.items()}

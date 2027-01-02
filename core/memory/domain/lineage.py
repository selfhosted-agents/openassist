"""Where a claim came from, carried in its own source tag as a bracketed label.

* `[own]`: the owner said or wrote it, in a run that read nothing from outside.
* `[outside]`: taken from a fetched page, mail or a connector.
* `[tainted-derived]`: written by a run that read outside content; also any path that cannot tell.
* `[imported]`: from `openassist memory import`; ranks below unlabeled but does not taint a reader.

A line with no label is old and reads as unlabeled, never `own`: nothing was measured.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable, Iterable
from typing import Any

from core import outcome as outcome_mod
from core.memory.domain import origins
from core.memory.adapters import store
from core.skills import registry
from core.util import redact

__all__ = ["OWN", "OUTSIDE", "DERIVED", "IMPORTED", "LABELS", "UNLABELED", "stamp", "of", "bare", "day_of", "of_run", "weakest", "mark_source_read",
           "tainting_label_in", "mark_doubtful_read", "handed_a_doubtful_claim"]

OWN = "own"
OUTSIDE = "outside"
DERIVED = "tainted-derived"
IMPORTED = "imported"
LABELS = (OWN, OUTSIDE, DERIVED, IMPORTED)
UNLABELED = ""

_LABEL = re.compile(r"^\[(?P<label>own|outside|tainted-derived|imported)\](?:\s+|$)")


_TRAILING_DAY = re.compile(r"(\d{4}-\d{2}-\d{2})\s*$")


def day_of(source: str) -> str | None:
    """The `YYYY-MM-DD` a claim's source tag ends with, or `None`."""
    found = _TRAILING_DAY.search(source or "")
    return found.group(1) if found else None


def of(source: str) -> str:
    """The label a source tag carries, or `UNLABELED` for an old line."""
    found = _LABEL.match(source or "")
    return found.group("label") if found else UNLABELED


def bare(source: str) -> str:
    """`source` without its label."""
    return _LABEL.sub("", (source or "").strip(), count=1)


def stamp(source: str, label: str) -> str:
    """`source` carrying `label`, replacing any it already had. `UNLABELED` leaves it bare."""
    if label not in (*LABELS, UNLABELED):
        raise ValueError(f"{label!r} is not a claim lineage; use one of {', '.join(LABELS)}")
    return f"[{label}] {bare(source)}" if label else bare(source)


_TAINTING = re.compile(r"\[(outside|tainted-derived)\]")


def tainting_label_in(text: str) -> str:
    """The weakest label in a block of text: `DERIVED`, else `OUTSIDE`, else `UNLABELED`."""
    found = {m.group(1) for m in _TAINTING.finditer(text or "")}
    return DERIVED if DERIVED in found else OUTSIDE if OUTSIDE in found else UNLABELED


#: The two tools whose output is the owner's own claims, source tags and all.
_CLAIM_TOOLS = ("memory_search", "memory_read")

#: Least assured last: a merge of lines takes the worst label among them.
_ASSURANCE = (OWN, UNLABELED, IMPORTED, OUTSIDE, DERIVED)

#: Skill sources written by this product or its owner; any other is text from outside.
_OWN_SKILL_SOURCES = ("builtin", "authored")


def weakest(labels: Iterable[str]) -> str:
    """The least-assured of `labels` (`DERIVED` worst, `OWN` best); `UNLABELED` for none."""
    found = [label for label in labels]
    return max(found, key=_ASSURANCE.index) if found else UNLABELED


def _read_outside(tool: str, output: str, args: str,
                  is_outside: Callable[[str, str], bool]) -> bool:
    """Did this one call bring outside text in? The caller's rule, plus a `memory_read` of `sources/` and a
    `load_skill` of a skill we did not write."""
    if is_outside(tool, output):
        return True
    if tool != "memory_read":
        return False
    # Backstop for a `sources/` read nobody marked. Fails closed: recorded input is capped, so JSON that
    # will not parse is not a clean read.
    try:
        given = json.loads(args) if args else None
    except ValueError:
        given = None
    path = given.get("path") if isinstance(given, dict) else None
    if not isinstance(path, str) or not path.strip() or redact.PLACEHOLDER in path:
        return True             # a redacted path is not the path that was read
    try:
        parts = store.resolve(path.strip()).relative_to(store.root().resolve()).parts
    except (store.OutsideFolder, ValueError):
        return False            # a refused or foreign path read nothing from the folder
    # Case-folded: the memory folder is case-insensitive on macOS, so `Sources/` is `sources/`.
    return bool(parts) and parts[0].casefold() == origins.SOURCES_DIR


def of_run(conn: sqlite3.Connection | None, trace_id: str,  # noqa: C901
           is_outside: Callable[[str, str], bool]) -> str:
    """`OWN` for a run that read nothing from outside, else `DERIVED`.

    Read from `tool_call` events of the run, its parents and its children (a child's page reaches the parent
    through `join`). A run that cannot be accounted for is `DERIVED`: `OWN` is a measurement.
    """
    if conn is None or not trace_id:
        return DERIVED
    try:
        rows = conn.execute(_TREE_CALLS, (trace_id, trace_id)).fetchall()
        if conn.execute(_TREE_MARKS, (trace_id, trace_id)).fetchone():
            return DERIVED
        if conn.execute(_TREE_DOUBTFUL, (trace_id, trace_id)).fetchone():
            return DERIVED
        if any(handed_a_doubtful_claim(used)
               for (used,) in conn.execute(_TREE_USED, (trace_id, trace_id))):
            return DERIVED
        skills: dict[str, list[str]] = {}
        for name, source in conn.execute("SELECT name, source FROM skills"):
            skills.setdefault(name, []).append(source or "")
    except sqlite3.Error:
        return DERIVED
    for tool, output, args in rows:
        tool = str(tool or "")
        if tool == "load_skill":
            try:
                name = str((json.loads(args) or {}).get("name") or "")
            except (ValueError, AttributeError):
                name = ""
            if not registry.is_reserved(name) \
                    and any(src not in _OWN_SKILL_SOURCES for src in skills.get(name, [""])):
                return DERIVED
        elif _read_outside(tool, str(output), args, is_outside):
            return DERIVED
        elif tool in _CLAIM_TOOLS and tainting_label_in(str(output)):
            # No two-hop laundering: a run that took in a doubtful claim writes `[tainted-derived]`.
            return DERIVED
    return OWN


def handed_a_doubtful_claim(used: str | None) -> bool:
    """Did the memory block (`runs.memory_used`) hand this run an `[outside]` or `[tainted-derived]` claim?

    A value that is not the expected list fails closed."""
    if not used:
        return False
    try:
        items = json.loads(used)
    except ValueError:
        return True
    if not isinstance(items, list):
        return True
    return any(isinstance(item, dict) and _doubtful_item(item) for item in items)


def _doubtful_item(item: dict[str, Any]) -> bool:
    """A `memory_used` item of doubtful origin: labelled so, or a memory provider's unlabelled candidate."""
    if item.get("lineage") in (OUTSIDE, DERIVED):
        return True
    return str(item.get("path") or "").startswith("provider:")


_TREE_CTE = """
WITH RECURSIVE up(t) AS (
    SELECT ? UNION SELECT r.parent_trace_id FROM runs r JOIN up ON r.trace_id = up.t
    WHERE r.parent_trace_id IS NOT NULL),
down(t) AS (
    SELECT ? UNION SELECT r.trace_id FROM runs r JOIN down ON r.parent_trace_id = down.t)
"""

_TREE_CALLS = _TREE_CTE + f"""
SELECT e.tool, COALESCE(o.output, ''), COALESCE(i.input, '')
FROM events e
LEFT JOIN tool_outputs o ON o.trace_id = e.trace_id AND o.event_id = e.id
LEFT JOIN tool_inputs i ON i.trace_id = e.trace_id AND i.event_id = e.id
WHERE e.trace_id IN (SELECT t FROM up UNION SELECT t FROM down)
  AND e.kind = 'tool_call' AND {outcome_mod.performed('e')}
"""

_TREE_USED = _TREE_CTE + """
SELECT memory_used FROM runs
WHERE trace_id IN (SELECT t FROM up UNION SELECT t FROM down) AND memory_used IS NOT NULL
"""

_TREE_DOUBTFUL = _TREE_CTE + """
SELECT 1 FROM memory_doubtful_reads WHERE trace_id IN (SELECT t FROM up UNION SELECT t FROM down)
LIMIT 1
"""

_TREE_MARKS = _TREE_CTE + """
SELECT 1 FROM memory_source_reads WHERE trace_id IN (SELECT t FROM up UNION SELECT t FROM down)
LIMIT 1
"""


def mark_source_read(conn: sqlite3.Connection | None, trace_id: str, canonical: str) -> None:
    """Record that this run opened `canonical` under `sources/`. Raises `sqlite3.Error` so an unmarked read never happens."""
    if conn is None:
        raise sqlite3.OperationalError("no connection to record the read on")
    with conn:
        conn.execute("INSERT OR IGNORE INTO memory_source_reads (trace_id, path) VALUES (?, ?)",
                     (trace_id or "unattributed", canonical))


def is_source_path(canonical: str) -> bool:
    """Is this path under `sources/` (case-folded)? The rule lives in import-free `origins` for the index."""
    return origins.is_source_path(canonical)


def mark_doubtful_read(conn: sqlite3.Connection | None, trace_id: str, label: str) -> None:
    """Record that this run's read selected a doubtful claim, before any cut; clean labels record nothing.

    Raises `sqlite3.Error` so an unmarked read never happens."""
    if label not in (OUTSIDE, DERIVED):
        return
    if conn is None:
        raise sqlite3.OperationalError("no connection to record the read on")
    with conn:
        conn.execute("INSERT OR IGNORE INTO memory_doubtful_reads (trace_id, label) VALUES (?, ?)",
                     (trace_id or "unattributed", label))

"""The nightly skill-learn pass: a task that keeps succeeding earns a skill proposal, held for the owner.

Rules, no model: finished human tasks of the last `agent.skill_days` with 3+ calls over 2+ tools are grouped by task
words and tool sequence; `agent.skill_repeats` runs of OWN lineage make a candidate (outside reads or foreign
skills make a run derived).

Code writes the frontmatter (`tools:` observed and allowed); with a `drafter` the jobs model writes the body from
the evidence (`core.skills.draft`, refusing other tools, `always:`, scripts or secrets), else a code-written census.
The proposal carries the exact staged text, hashed again on install.

It holds and never decides: one `proposals` row plus a `SKILL.md` staged outside `registry.root()`, so it is neither
listed nor loadable; a fingerprint is never raised twice; at most `agent.skill_weekly_cap` a week. Writes only
`proposals` (`tests/jobs/test_skill_learn_no_write.py`).
"""

from __future__ import annotations

import contextlib
import itertools
import os
import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass

from core import outcome as outcome_mod
from core.memory import ports as memory_types
from core.memory.factory import service as memory_service
from core.proposals import proposals as proposals_mod
from core.runs.states import HUMAN_SOURCES
from core.jobs.scheduler import hooks as scheduler_hooks
from core.security import rails as rails_mod
from core.skills import bundled as bundled_mod
from core.skills import draft as draft_mod
from core.types import now_ms
from core.util import rootfd, shape

__all__ = ["JOB", "KIND", "Knobs", "load", "run", "stage_new"]

JOB = "skill-learn"
KIND = "skill"
_DAY_MS = 86_400_000
_WORDS = re.compile(r"[^\W\d_]+")
_DESCRIPTION_MAX = 1024


@dataclass(frozen=True)
class Knobs:
    repeats: int
    days: int
    weekly_cap: int


def load() -> Knobs:
    """`agent.skill_repeats`, `agent.skill_days` and `agent.skill_weekly_cap`, or `PolicyKeyError`."""
    return Knobs(repeats=rails_mod.agent_required_positive_int("skill_repeats"),
                 days=rails_mod.agent_required_positive_int("skill_days"),
                 weekly_cap=rails_mod.agent_required_positive_int("skill_weekly_cap"))


def _runs(conn: sqlite3.Connection, since_ms: int):
    """`(trace_id, task, [tools])` per finished human task, newest first, tools in call order."""
    marks = ",".join("?" * len(HUMAN_SOURCES))
    rows = conn.execute(f"""
        SELECT r.trace_id, COALESCE(NULLIF(r.raw_prompt, ''), r.task), e.tool
          FROM runs r JOIN events e ON e.trace_id = r.trace_id
                                   AND e.kind = 'tool_call' AND {outcome_mod.sql(outcome_mod.PERFORMED, 'e')}
         WHERE r.job IS NULL AND r.status = 'ok' AND COALESCE(r.source, '') IN ({marks})
           AND COALESCE(r.ended_ts, r.started_ts) >= ?
         ORDER BY COALESCE(r.ended_ts, r.started_ts) DESC, r.trace_id, e.id
    """, (*HUMAN_SOURCES, since_ms)).fetchall()
    for (trace, task), calls in itertools.groupby(rows, key=lambda r: (r[0], r[1])):
        yield trace, task or "", [c[2] or "" for c in calls]


def _groups(conn: sqlite3.Connection, since_ms: int) -> dict[tuple, dict]:
    """Runs with 3+ calls over 2+ tools, keyed by their task words and ordered tools (repeats collapsed)."""
    found: dict[tuple, dict] = {}
    for trace, task, calls in _runs(conn, since_ms):
        words = _WORDS.findall(task.lower())
        if len(calls) < 3 or len(set(calls)) < 2 or not words:
            continue
        order = tuple(tool for tool, _ in itertools.groupby(calls))
        group = found.setdefault((tuple(sorted(set(words))), order),
                                 {"words": list(dict.fromkeys(words)), "order": order, "traces": []})
        group["traces"].append(trace)
    return found


def _head(name: str, group: dict, allowed: list[str], evidence: list[str]) -> str:
    """The frontmatter and the title, written by code for a census and a drafted body alike."""
    described = (f"Learned from {len(evidence)} successful runs of: {' '.join(group['words'])}. "
                 f"Tools used: {', '.join(allowed)}.")[:_DESCRIPTION_MAX]
    return f"---\nname: {name}\ndescription: {described}\ntools: {', '.join(allowed)}\n---\n\n# {name}\n\n"


def _skill_text(name: str, group: dict, allowed: list[str], evidence: list[str], knobs: Knobs) -> str:
    words, ordered = " ".join(group["words"]), " -> ".join(t for t in group["order"] if t in allowed)
    return (f"{_head(name, group, allowed, evidence)}A census of what ran, written by code from your own history. It is not advice "
            f"and grants nothing.\n\n- **Task words:** {words}\n- **Tools, in the order they ran:** {ordered}\n"
            f"- **Repeats:** {len(evidence)} successful runs in the last {knobs.days} days\n"
            f"- **Evidence traces:** {', '.join(evidence)}\n")


def _drafted_text(name: str, group: dict, allowed: list[str], evidence: list[str], body: str) -> str:
    """The model's four sections under the code's frontmatter, with the evidence they came from."""
    return (f"{_head(name, group, allowed, evidence)}Written by the model you set for jobs from {len(evidence)} of your own "
            f"successful runs. It is instructions only and grants nothing.\n\n{body}"
            f"- **Evidence traces:** {', '.join(evidence)}\n")


def _stage(name: str, files: dict[str, bytes]) -> None:
    """Stage the draft under `<proposals>/skill-learn/<name>/` by a handle that follows no link, overwriting an orphan draft."""
    root = proposals_mod.proposals_dir()
    shape.ensure_folder(root)
    with rootfd.opened(root) as fd:
        if fd is None:
            raise OSError(f"{root} is not a plain folder")
        for path, body in files.items():
            parts = [JOB, name, *path.split("/")]
            try:
                rootfd.write(fd, parts, body)
            except FileExistsError:
                rootfd.write(fd, parts, body, replace=True)


def stage_new(name: str, files: dict[str, bytes]) -> None:
    """`_stage` for a draft that must not already be there: a name that is taken (a link included) is `FileExistsError`, and a copy that fails part way leaves no folder behind."""
    root = proposals_mod.proposals_dir()
    shape.ensure_folder(root)
    if os.path.lexists(root / JOB / name):
        raise FileExistsError(name)
    with rootfd.opened(root) as fd:
        if fd is None:
            raise OSError(f"{root} is not a plain folder")
        try:
            for path, body in files.items():
                rootfd.write(fd, [JOB, name, *path.split("/")], body)
        except OSError:
            with contextlib.suppress(OSError), rootfd.opened(root / JOB) as folder:
                if folder is not None:
                    rootfd.remove(folder, name)
            raise


def run(conn: sqlite3.Connection, trace_id: str, *, knobs: Knobs | None = None, now: int | None = None,
        is_outside: Callable[[str, str | None], bool] | None = None, drafter: draft_mod.Drafter | None = None) -> str:
    """Hold a proposal for each task that keeps succeeding, up to the cap; returns one line. `drafter` writes bodies, else the census."""
    knobs = knobs or load()
    now = now_ms() if now is None else now
    outside = is_outside or scheduler_hooks.outside_content
    allow = set(rails_mod.global_allow())
    memory = memory_service(conn)
    spent = conn.execute("SELECT COUNT(*) FROM proposals WHERE job = ? AND kind = ? AND created_ms >= ?",
                         (JOB, KIND, now - 7 * _DAY_MS)).fetchone()[0]
    candidates, outside_only, raised, census = 0, 0, [], []
    for key, group in _groups(conn, now - knobs.days * _DAY_MS).items():
        if len(group["traces"]) < knobs.repeats:
            continue
        evidence = []
        for trace in group["traces"]:
            if memory.lineage_of_run(trace, outside) == memory_types.LINEAGE_OWN:
                evidence.append(trace)
                if len(evidence) == knobs.repeats:
                    break
        allowed = list(dict.fromkeys(t for t in group["order"] if t in allow))
        if len(evidence) < knobs.repeats or not allowed:
            outside_only += 1
            continue
        candidates += 1
        fingerprint = proposals_mod.fingerprint_of(" ".join(key[0]), ">".join(key[1]))
        if spent + len(raised) >= knobs.weekly_cap or conn.execute(
                "SELECT 1 FROM proposals WHERE job = ? AND fingerprint = ?", (JOB, fingerprint)).fetchone():
            continue
        slug = re.sub(r"[^a-z0-9]+", "-", "-".join(group["words"][:5]).lower()).strip("-")[:40].strip("-")
        name = f"{slug or 'task'}-{fingerprint[:8]}"
        text, refused, by, model = _skill_text(name, group, allowed, evidence, knobs), "", "code", None
        if drafter is not None:
            body, refused = draft_mod.write(conn, drafter, words=" ".join(group["words"]), allowed=allowed, trace_ids=evidence,
                                            allow=allow)
            if body is not None:
                text, by, model = _drafted_text(name, group, allowed, evidence, body), "model", drafter.model
        draft = {"SKILL.md": text.encode("utf-8")}
        _stage(name, draft)
        proposals_mod.propose(
            conn, job=JOB, kind=KIND, title=f"A skill for the task you keep repeating: {' '.join(group['words'][:8])}",
            body=f"Held, not installed: it is not listed or loadable until you accept it.\n\n```markdown\n{text}```",
            trace_id=trace_id, fingerprint=fingerprint,
            payload={"name": name, "sha256": bundled_mod.digest_of(draft), "tools": allowed, "trace_ids": evidence, "text": text,
                     "written_by": by, "model": model, "refused": refused})
        raised.append(name)
        if refused:
            census.append(f"{name}: {refused}")
    if raised:
        said = f"{len(raised)} skill{'s' * (len(raised) != 1)} proposed: {', '.join(raised)}"
        return f"{said}; written as a census ({'; '.join(census)})" if census else said
    if candidates:
        return (f"{candidates} repeated task{'s' * (candidates != 1)}, none new to propose: already raised, "
                f"or the weekly cap of {knobs.weekly_cap} is spent")
    if outside_only:
        return (f"{outside_only} repeated task{'s' * (outside_only != 1)}, none proposed: "
                f"read outside content or used no allowed tool")
    return "no task repeated enough to propose a skill"

"""What each scheduled pass actually produced, as opposed to what it claims to do, so a pass that adds no
value can be pruned or slowed. Beside `schedule.py` and `queue.py`, which own a job card's other facts.
"""

from __future__ import annotations

import sqlite3

from core.types import now_ms

__all__ = ["by_job", "COUNTABLE"]


def _proposals_by_job(conn: sqlite3.Connection, cutoff: int, kinds: dict[str, str],
                      out: dict[str, int]) -> None:
    """Proposals raised in the window, from the table's own `job` column."""
    try:
        rows = conn.execute(
            "SELECT job, COUNT(*) AS n FROM proposals WHERE created_ms > ? "
            "AND job IS NOT NULL GROUP BY job", (cutoff,)).fetchall()
    except sqlite3.Error:  # the jobs this count was for are unmeasured, not zero
        for job in [j for j, kind in kinds.items() if kind == "proposals"]:
            out.pop(job, None)
        return
    for row in rows:
        if str(row["job"]) in out:
            out[str(row["job"])] += int(row["n"] or 0)


#: Where each note-producing job files its notes (its card's `produces`, `core/jobs/manifest.py`): job
#: name to `notes.path` prefixes. A `produces: "notes"` job with no entry reports zero; held in step by
#: `tests/scheduler/test_job_output.py::test_every_note_producing_job_has_an_attributed_path_prefix`.
_NOTES_PREFIX = {
    "curate": "memory/",
    "security-reader": "security/",
}


def _notes_by_job(conn: sqlite3.Connection, cutoff: int, kinds: dict[str, str],
                  out: dict[str, int]) -> None:
    """Notes a pass filed, counted per job: a job's notes are the ones under its own path (`_NOTES_PREFIX`).

    `COALESCE(created_ts, indexed_ts)`: `created_ts` comes from frontmatter and is NULL for an undated note,
    which `NULL > x` would never count. `indexed_ts` is when this machine saw it.
    """
    for job, kind in kinds.items():
        if kind != "notes" or job not in out:
            continue
        prefix = _NOTES_PREFIX.get(job)
        if prefix is None:
            continue
        try:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM notes WHERE path LIKE ? "
                "AND COALESCE(created_ts, indexed_ts) > ?",
                (prefix + "%", cutoff)).fetchone()
        except sqlite3.Error:
            out.pop(job, None)  # this job was not counted: absent, not a false zero
            continue
        out[job] += int((row["n"] if row else 0) or 0)


#: What each `produces` kind is counted FROM. A kind absent here reports `None`, rendered as nothing:
#: zero claims a pass produced nothing, absent admits nobody looked.
COUNTABLE = frozenset({"note-writes", "proposals", "notes", "agreement-line"})


def _lines_by_job(conn: sqlite3.Connection, cutoff: int, kinds: dict[str, str],
                  out: dict[str, int]) -> None:
    """A pass whose whole product is the line in its own run detail: the runs that finished
    `ok` in the window, so a week the job did not run reads as zero, not as absent."""
    for job, kind in kinds.items():
        if kind != "agreement-line" or job not in out:
            continue
        try:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM runs WHERE job = ? AND status = 'ok' "
                "AND started_ts > ?", (job, cutoff)).fetchone()
        except sqlite3.Error:
            out.pop(job, None)  # this job was not counted: absent, not a false zero
            continue
        out[job] += int((row["n"] if row else 0) or 0)


def by_job(conn: sqlite3.Connection, jobs, card_for,
                   writes_7d: dict[str, int]) -> dict[str, int]:
    """`job -> things it actually produced in the last 7 days`, whatever it produces.

    Counted from where each kind is durable, never from the job's own summary (what the pass SAID it did).
    Seven days, so a pass that stopped reads as zero. Seeded with zero for every countable job, because
    grouping rows returns nothing for a job that produced nothing, and that is zero, not absent.
    """
    cutoff = now_ms() - 7 * 86_400_000
    kinds = {job.name: card_for(job.name).produces for job in jobs}
    out = {name: 0 for name, kind in kinds.items() if kind in COUNTABLE}

    for actor, count in writes_7d.items():
        name = actor[4:] if actor.startswith("job:") else ""
        if name in out and kinds[name] != "notes":   # notes are counted from the table below
            out[name] += count

    _proposals_by_job(conn, cutoff, kinds, out)
    _notes_by_job(conn, cutoff, kinds, out)
    _lines_by_job(conn, cutoff, kinds, out)
    return out

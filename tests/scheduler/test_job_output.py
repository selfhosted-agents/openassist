"""What each scheduled pass produced, as opposed to what it claims to do."""

from __future__ import annotations

import sqlite3

import pytest

from core.views import reads
from core.jobs.manifest import JobCard, card_for
from core.jobs.scheduler import liveness
from core.jobs.scheduler import output as job_output
from core.jobs.scheduler.schedule import load_jobs
from core.types import now_ms
from tests.doubles import fresh_db


@pytest.fixture
def conn(tmp_path, monkeypatch):
    """Its own database AND its own data dir."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    c = fresh_db(tmp_path / "openassist.db")
    yield c
    c.close()


@pytest.fixture
def wanted(monkeypatch):
    monkeypatch.setattr(liveness, "_wanted", lambda: True)


def test_every_countable_kind_the_cards_declare_has_somewhere_to_be_counted():
    """The two lists that must not drift apart."""
    declared = {card_for(job.name).produces for job in load_jobs()}
    declared.discard("")
    uncounted = declared - job_output.COUNTABLE
    assert not uncounted, f'kinds with no counter: {sorted(uncounted)}.'


def test_a_pass_that_produced_nothing_says_zero_and_not_silence(conn, wanted):
    """A reviewer's question: how do you tell whether a scheduled runner is providing value."""
    payload = reads.schedule_dict(conn)
    countable = [j for j in payload["jobs"] if j.get("produces") in
                 {"note-writes", "proposals", "notes"}]
    assert countable, "no countable jobs in the shipped schedule — this pin would be vacuous"
    for job in countable:
        assert job.get("output_7d") == 0, f"{job['name']} produces {job['produces']} and produced none"


class _Job:
    """A scheduled job, as `by_job` reads one: a name and nothing else."""

    def __init__(self, name: str):
        self.name = name


def _proposer(_name: str) -> JobCard:
    return JobCard(produces="proposals")


def test_the_proposals_a_pass_raised_this_week_are_counted(conn, wanted):
    """Counted from where proposals are durable, never from the job's own summary."""
    from core.proposals import proposals as proposals_mod

    made = proposals_mod.propose(conn, job="auditor", kind="note", title="a finding",
                                 body="body", next_step="look at it")
    assert made.id
    counted = job_output.by_job(conn, [_Job("auditor")], _proposer, {})
    assert counted["auditor"] == 1


def test_a_proposal_from_last_month_does_not_flatter_this_week(conn, wanted):
    """Seven days, so a pass that stopped working a fortnight ago reads as zero rather than coasting on its history."""
    from core.proposals import proposals as proposals_mod

    made = proposals_mod.propose(conn, job="auditor", kind="note", title="old",
                                 body="body", next_step="x")
    with conn:
        conn.execute("UPDATE proposals SET created_ms = ? WHERE id = ?",
                     (now_ms() - 30 * 86_400_000, made.id))
    counted = job_output.by_job(conn, [_Job("auditor")], _proposer, {})
    assert counted["auditor"] == 0


def _note(conn, ns: str, path: str, ts: int) -> None:
    """One row in the notes index, the way `core/memory/adapters/index.py` upserts it."""
    with conn:
        conn.execute(
            "INSERT INTO notes (ns, path, body, sha256, created_ts, indexed_ts) "
            "VALUES (?, ?, 'body', 'sha', ?, ?)", (ns, path, ts, ts))


def test_notes_are_counted_per_job_by_their_path_prefix(conn, wanted):
    """`curate` files into the day's note, and its card must show only its own notes."""
    now = now_ms()
    _note(conn, "memory", "memory/2026-10-07.md", now)
    _note(conn, "memory", "security/2026-10-07.md", now)
    _note(conn, "memory", "MEMORY.md", now)
    _note(conn, "memory", "sources/gmail/a.md", now)
    _note(conn, "memory", "memory/2026-09-01.md", now - 30 * 86_400_000)
    counted = job_output.by_job(conn, [_Job("curate"), _Job("security-reader")], card_for, {})
    assert counted["curate"] == 1, f"each note-producing job owes its own count, not the database's: got {counted!r}"


def test_every_note_producing_job_has_an_attributed_path_prefix():
    """`_NOTES_PREFIX` is held in step with the manifest: a job added to a card with `produces: "notes"` and
    forgotten here would silently report zero — an idle pass wearing "nothing filed", the exact inversion the
    zero-seeding docstring defends against."""
    from core.memory.adapters import folder as folder_mod

    note_jobs = {job.name for job in load_jobs()
                 if card_for(job.name).produces == "notes"}
    assert note_jobs, "no note-producing jobs — this pin would be vacuous"
    missing = note_jobs - set(job_output._NOTES_PREFIX)
    assert not missing, f"jobs with produces='notes' but no path prefix in _NOTES_PREFIX: {sorted(missing)}"
    assert job_output._NOTES_PREFIX["curate"] == folder_mod.DAILY_DIR + "/", (
        "curate's attribution prefix must follow the daily-note directory")


class _FailsFor:
    """A connection whose queries raise for one job's parameters and pass for the rest."""

    def __init__(self, real, needle: str):
        self._real, self._needle = real, needle

    def execute(self, sql, params=()):
        if self._needle in [str(p) for p in params] or self._needle in sql:
            raise sqlite3.OperationalError("wedged page")
        return self._real.execute(sql, params)


def _agreement(_name: str) -> JobCard:
    return JobCard(produces="agreement-line")


def test_one_jobs_failed_query_is_reported_for_that_job_and_spares_the_others(conn):
    """A failing COUNT for one job used to `return` out of the loop: every later job kept its seeded zero."""
    for name in ("first", "second", "third"):
        conn.execute("INSERT INTO runs (trace_id, job, status, started_ts, task, adapter, ns, tier)"
                     " VALUES (?, ?, 'ok', ?, 'q', 'a', 'work', 'cheap')", (name, name, now_ms()))
    conn.commit()
    jobs = [_Job("first"), _Job("second"), _Job("third")]
    counted = job_output.by_job(_FailsFor(conn, "first"), jobs, _agreement, {})
    assert "first" not in counted
    assert counted["second"] == 1 and counted["third"] == 1


def test_no_job_name_is_hardcoded_into_the_counters():
    import inspect

    source = inspect.getsource(job_output)
    assert '"research"' not in source and '"briefing"' not in source
    assert not hasattr(job_output, "_files_by_job")


def test_a_failed_proposals_query_leaves_proposal_jobs_unmeasured_not_zero(conn):
    counted = job_output.by_job(_FailsFor(conn, "FROM proposals"), [_Job("auditor"), _Job("x")],
                                lambda n: JobCard(produces="proposals" if n == "auditor" else "agreement-line"), {})
    assert "auditor" not in counted and counted["x"] == 0


def test_a_note_the_job_wrote_is_not_counted_twice(conn, wanted):
    """`writes_7d` and the notes table both see a curated note; `curate` reads 1, not 2."""
    _note(conn, "memory", "memory/2026-10-07.md", now_ms())
    counted = job_output.by_job(conn, [_Job("curate")], card_for, {"job:curate": 1})
    assert counted == {"curate": 1}

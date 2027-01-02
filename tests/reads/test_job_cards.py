"""The scheduled-job cards: a clock firing a builtin handler."""

from __future__ import annotations

import importlib
import inspect
import re
from pathlib import Path

import sqlite3

import pytest

from core.jobs import builtin as builtin_mod
from core.jobs import manifest as manifest_mod


def test_every_scheduled_job_has_a_card(monkeypatch):
    """The completeness pin."""
    missing = set(builtin_mod.HANDLERS) - set(manifest_mod.CARDS)
    assert not missing, f"handlers with no card copy: {sorted(missing)}"


def test_no_card_describes_a_handler_that_does_not_exist():
    """The other direction, which is the one that rots silently."""
    orphaned = set(manifest_mod.CARDS) - set(builtin_mod.HANDLERS)
    assert not orphaned, f"card copy for handlers that no longer exist: {sorted(orphaned)}"


def test_every_job_in_the_schedule_file_is_one_of_these():
    """The third set, and the one a reader would assume is implied by the first two."""
    from core.jobs.scheduler.schedule import load_jobs

    for job in load_jobs():
        assert job.name in manifest_mod.CARDS, f'{job.name} is scheduled but has no card'


def test_a_card_says_what_it_does_in_words_a_reader_owns():
    """Not a shape assertion for its own sake."""
    for name, card in manifest_mod.CARDS.items():
        assert card.how.strip(), f"{name} has no description"
        assert card.how.strip().endswith("."), f"{name}: not a sentence"
        assert card.produces, f"{name} does not say what it produces"


def test_an_unknown_job_gets_a_blank_card_not_an_invented_one():
    """A guess here would be the surface claiming to know something it does not."""
    assert manifest_mod.card_for("nonexistent") == manifest_mod.JobCard()
    assert manifest_mod.card_for("") == manifest_mod.JobCard()


def _words(text: str) -> int:
    return len(text.split())


def test_a_card_stays_inside_the_words_budget_the_page_is_drawn_for():
    """Row: a name of four words and a line of eight. Chips: four words each."""
    for name, card in manifest_mod.CARDS.items():
        assert 0 < _words(card.title) <= 4, f"{name}: title {card.title!r}"
        assert 0 < _words(card.summary) <= 8, f"{name}: summary {card.summary!r}"
        assert 0 < _words(card.reads) <= 4, f"{name}: reads {card.reads!r}"
        assert 0 < _words(card.writes) <= 4, f"{name}: writes {card.writes!r}"
    titles = [card.title for card in manifest_mod.CARDS.values()]
    assert len(set(titles)) == len(titles), "two jobs share a title"


def _icon_names() -> set[str]:
    """The names of `IconName` in the console's contract, read from the file that names them."""
    text = (Path(__file__).resolve().parents[2] / "frontend/src/contract/icons.ts").read_text()
    code = "\n".join(line for line in text.split("export type IconName =", 1)[1].splitlines() if not line.strip().startswith("//"))
    return set(re.findall(r'"([a-z-]+)"', code.split(";", 1)[0]))


def test_a_card_points_only_at_things_that_exist():
    icons, groups = _icon_names(), {key for key, _ in manifest_mod.GROUPS}
    assert {"memory", "spark", "box", "bell"} <= icons, "the icon list did not parse"
    for name, card in manifest_mod.CARDS.items():
        assert card.icon in icons, f"{name}: no icon {card.icon!r}"
        assert card.group in groups, f"{name}: no group {card.group!r}"
        assert set(card.sends) <= set(manifest_mod.SENDS), f"{name}: sends {card.sends}"
    assert {card.group for card in manifest_mod.CARDS.values()} == groups, "a group holds no job"


#: Where each job's work lives besides its handler's own body: a helper in `builtin.py`, or the module it calls.
_BEHIND = {
    "curate": (builtin_mod._extract_then_curate,),
    "analyst": (builtin_mod._analyst_work,), "analyst-controls": (builtin_mod._analyst_work,),
    "curation-agreement": ("core.memory.app.agreement",), "topics": ("core.jobs.topics",), "ideas": ("core.jobs.ideas",),
    "security-review": ("core.jobs.security",), "verify-chain": ("core.jobs.chain",), "security-reader": ("core.jobs.security_reader",),
    "call-text-prune": ("core.jobs.call_text_prune",), "models-watch": ("core.jobs.modelswatch",), "ntfy-test": ("core.jobs.ntfy",),
}
#: How a job reaches the model of the jobs' class: the seam `core.jobs.asker`, or the client of a role.
_SEAM = re.compile(r"\basker_mod\b|\bjobs import asker\b|\bclient_for(?:_role|_run)?\(")


def _reaches_the_model(job: str) -> bool:
    parts = [builtin_mod.HANDLERS[job], *_BEHIND.get(job, ())]
    return any(_SEAM.search(inspect.getsource(importlib.import_module(p) if isinstance(p, str) else p)) for p in parts)


def test_what_a_card_says_about_the_model_is_what_the_code_does():
    """`asks_model` is a fact about the code. Read from the source, so a job that starts asking a model, or stops, fails here
    until its card and its words say so; the two that once read otherwise (the skill draft, the weekly test of the analyst)
    ask the model on the jobs' class."""
    asked = {name for name in manifest_mod.CARDS if _reaches_the_model(name)}
    assert asked == {name for name, card in manifest_mod.CARDS.items() if card.asks_model}
    assert {"skill-learn", "analyst", "analyst-controls"} <= asked


def test_a_card_that_says_no_model_is_asked_does_not_say_the_opposite_in_its_words():
    for name, card in manifest_mod.CARDS.items():
        said_no = "No model is asked" in card.how
        assert said_no != card.asks_model, f"{name}: the card's words and its asks_model disagree"


@pytest.fixture()
def conn():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    # `committed_ms` as well as `intent_ms`, because a hand-cut copy of a table drifts from the migration it
    # copies: this fixture was cut before the crash window had a column, and the counting query it feeds now
    # reads the timestamp that says the write LANDED.
    db.execute(
        "CREATE TABLE memory_writes (audit_id TEXT PRIMARY KEY, ns TEXT, path TEXT, "
        "  actor TEXT, trace_id TEXT, intent_ms INTEGER, committed_ms INTEGER)")
    return db


def _write(conn, audit_id, actor, *, age_days=0):
    """One write that LANDED — both timestamps stamped, as `safe_write` leaves a committed row."""
    from core.types import now_ms

    ts = now_ms() - age_days * 86_400_000
    conn.execute(
        "INSERT INTO memory_writes (audit_id, ns, path, actor, trace_id, intent_ms, "
        "committed_ms) VALUES (?,?,?,?,?,?,?)",
        (audit_id, "work", "a.md", actor, "t", ts, ts))
    conn.commit()


def test_the_count_on_a_card_is_what_was_written_not_what_was_claimed(conn):
    """From `memory_writes`, never from the pass's own last-run summary."""
    from core.views.reads.schedule import _writes_by_job

    _write(conn, "a", "job:mail")
    _write(conn, "b", "job:mail")
    _write(conn, "c", "job:calendar")

    counts = _writes_by_job(conn)

    assert counts["job:mail"] == 2
    assert counts["job:calendar"] == 1


def test_the_actors_live_writers_stamp_land_on_their_jobs_card(conn):
    """Nothing stamps `job:<name>`: the curate pass stamps `curation`. That must read as the curate card."""
    from core.views.reads.schedule import _writes_by_job
    from core.jobs import builtin

    _write(conn, "d", "curation")
    _write(conn, "e", "assistant")

    counts = _writes_by_job(conn)

    assert counts["job:curate"] == 1
    assert counts["assistant"] == 1
    assert "curate" in builtin.HANDLERS
    root = Path(builtin.__file__).resolve().parents[2]
    assert 'actor="curation"' in (root / "core/memory/app/curate.py").read_text()


def test_a_pass_that_stopped_working_a_fortnight_ago_reads_as_zero(conn):
    """Seven days, not all time."""
    from core.views.reads.schedule import _writes_by_job

    _write(conn, "old", "job:mail", age_days=14)

    assert _writes_by_job(conn).get("job:mail", 0) == 0


def test_a_missing_table_is_an_empty_count_not_a_broken_page(conn):
    """The schedule page must render on a database that predates the audit fold."""
    from core.views.reads.schedule import _writes_by_job

    conn.execute("DROP TABLE memory_writes")

    assert _writes_by_job(conn) == {}



"""Where a run's calls ran is what each call RECORDED (`events.on_machine`), never a provider's name."""

import pytest

from core.views.reads import run_tree
from core.views.reads import runs as reads_mod
from core.util import stayed
from tests.doubles import fresh_db


@pytest.fixture()
def db(tmp_path):
    conn = fresh_db(tmp_path / "openassist.db")
    yield conn
    conn.close()


def _run(db, trace, calls, *, adapter="provider:ollama-local", started=1):
    """A run with `calls`: one `(provider, on_machine)` per model call, `on_machine` as the gate measured it (1, 0 or None)."""
    db.execute("INSERT INTO runs (trace_id, task, adapter, started_ts, status, ns, tier) "
               "VALUES (?, 'q', ?, ?, 'ok', 'work', 'cheap')", (trace, adapter, started))
    for i, (provider, on_machine) in enumerate(calls):
        db.execute("INSERT INTO events (trace_id, span_id, kind, ts, provider, model, status, on_machine) "
                   "VALUES (?, ?, 'model_call', ?, ?, 'qwen2.5:7b', 'ok', ?)",
                   (trace, f"{trace}-{i}", 2 + i, provider, on_machine))
    db.commit()


def _listed(db):
    return {r["trace_id"]: r["local"] for r in reads_mod.list_runs(db)}


def test_a_cloud_call_through_a_local_looking_name_lists_as_not_local(db):
    """`ollama-local` re-pointed at another host: the run's adapter."""
    _run(db, "t-left", [("ollama-local", 0)])
    assert _listed(db)["t-left"] is False
    assert run_tree(db, "t-left")["calls_local"] is False


def test_a_call_nobody_recorded_lists_as_unsaid_never_local(db):
    _run(db, "t-null", [("ollama-local", None)])
    _run(db, "t-nothing-yet", [])
    listed = _listed(db)
    assert listed["t-null"] is None and listed["t-nothing-yet"] is None
    assert "calls_local" not in run_tree(db, "t-null")


def test_local_needs_every_call_to_have_recorded_that_it_stayed(db):
    _run(db, "t-here", [("ollama-local", 1), ("custom", 1)], adapter="provider:custom")
    _run(db, "t-one-unrecorded", [("ollama-local", 1), ("ollama-local", None)])
    _run(db, "t-one-left", [("ollama-local", 1), ("openai", 0)])
    assert _listed(db) == {"t-here": True, "t-one-unrecorded": None, "t-one-left": False}


def test_a_resume_marker_made_no_call_and_decides_nothing(db):
    """`replay._stamp_the_resume` writes a `model_call` row with status `resumed` and no client behind it."""
    _run(db, "t-resumed", [("ollama-local", 1)])
    db.execute("INSERT INTO events (trace_id, span_id, kind, ts, status) VALUES ('t-resumed', 'marker', 'model_call', 9, 'resumed')")
    db.commit()
    assert _listed(db)["t-resumed"] is True
    assert run_tree(db, "t-resumed")["calls_local"] is True


def test_the_sql_columns_and_the_python_reader_agree(db):
    """`COLUMNS` counts in SQL what `of_events` counts over rows already read: one rule, two readers."""
    cases = {"a": [("x", 1)], "b": [("x", 0)], "c": [("x", None)], "d": [("x", 1), ("y", 0)], "e": [("x", 1), ("y", None)], "f": []}
    for trace, calls in cases.items():
        _run(db, trace, calls)
    for trace in cases:
        counts = db.execute(f"SELECT {stayed.COLUMNS} FROM events e WHERE e.trace_id = ?", (trace,)).fetchone()
        events = [dict(r) for r in db.execute("SELECT * FROM events WHERE trace_id = ?", (trace,))]
        assert stayed.stayed(counts) == stayed.of_events(events), trace


@pytest.mark.parametrize(("before", "reads"), [([], None), ([("ollama-local", 1)], True)])
def test_a_cloud_model_the_prompt_never_left_for_does_not_make_the_run_cloud(db, before, reads):
    """The vault's proxy was down: the run's closing row names the cloud model it meant to ask and says `sent: false`, so nothing left."""
    _run(db, "t-down", before)
    db.execute("INSERT INTO events (trace_id, span_id, kind, ts, provider, model, status, on_machine, timings) "
               "VALUES ('t-down', 'end', 'model_call', 9, 'openai', 'gpt-x', 'model_unavailable', 0, '{\"sent\": false}')")
    db.commit()
    assert _listed(db)["t-down"] is reads
    assert run_tree(db, "t-down").get("calls_local") is reads


def test_a_local_model_that_was_never_asked_still_reads_as_stayed_and_a_torn_timings_row_still_counts_as_left(db):
    _run(db, "t-here", [])
    _run(db, "t-torn", [])
    for trace, on_machine, timings in (("t-here", 1, '{"sent": false}'), ("t-torn", 0, "{not json"), ("t-torn", 0, "[1]")):
        db.execute("INSERT INTO events (trace_id, span_id, kind, ts, provider, model, status, on_machine, timings) "
                   "VALUES (?, 'end', 'model_call', 9, 'p', 'm', 'model_unavailable', ?, ?)", (trace, on_machine, timings))
    db.commit()
    assert _listed(db) == {"t-here": True, "t-torn": False}
    assert run_tree(db, "t-here")["calls_local"] is True and run_tree(db, "t-torn")["calls_local"] is False

"""Schema migrations: the numbered files that evolve the database every process reads."""

from __future__ import annotations

import sqlite3

import pytest

from core.db import migrate as migrations

#: The canonical set from CLAUDE.md, plus every column a numbered migration has added since.
EVENT_COLUMNS = {
    # 169. What a tool call came to (`core/outcome.py`); NULL on a row that is no tool call.
    "outcome",
    # 149. What the call weighs against the run's budget (output + fresh input + a tenth of the cached read), the sum a resumed run continues from.
    "units",
    "id", "trace_id", "span_id", "parent_id", "ts", "kind", "provider", "model",
    "tier", "tokens_in", "tokens_out", "cache_read", "cache_write",
    # 075.
    "input_summary",
    # 077. Where the wait went, for the one producer that decomposes it.
    "timings",
    # 074. ONE COST COLUMN THAT THE PRODUCT READS, and TWO THAT ONLY A ROLLBACK DOES.
    "cost", "baseline_cost", "actual_cost",
    "tool", "ns", "allowed", "latency_ms", "status",
    "skill",
    # 051.
    "overhead", "purpose",
    # 136. Where a model call ran, as the admission gate measured the endpoint when the client was built: 1 stayed on this machine, 0 did not, NULL unrecorded.
    # The receipt's Stayed is this and never the provider slug, which can be re-pointed.
    "on_machine",
}


def test_fresh_db_applies_every_migration(tmp_path):
    conn = migrations.connect(tmp_path / "fresh.db")
    assert migrations.applied_version(conn) == 0
    # Asserted against what is on disk, not a hardcoded count: every future migration
    # would otherwise break this test for no reason.
    assert migrations.migrate(conn) == [v for v, _, _ in migrations.discover()]
    assert migrations.applied_version(conn) == max(v for v, _, _ in migrations.discover())


def test_migrate_is_idempotent(tmp_path):
    """The gate runs `openassist migrate` twice; the second run must be a clean no-op."""
    conn = migrations.connect(tmp_path / "twice.db")
    migrations.migrate(conn)
    assert migrations.migrate(conn) == []
    assert migrations.applied_version(conn) == max(v for v, _, _ in migrations.discover())
    rows = conn.execute("SELECT COUNT(*) AS n FROM schema_version").fetchone()["n"]
    assert rows == len(migrations.discover()), "a re-run must not append duplicate version rows"


#: The migrations whose second application still raises, and must: each rewrites data a later migration or the
#: product has moved on (048 re-derives every branch's parent chain, 139 every subagent leg), or reads a shape
#: a later one dropped (049 `note_chunks`, 145 `memory_shared`).
RAISES_ON_A_SECOND_RUN = {48, 49, 139, 145}


def test_every_migration_can_run_twice_except_the_frozen_few(tmp_path):
    """A lost `schema_version` row re-applies migrations at the next start."""
    conn = migrations.connect(tmp_path / "again.db")
    migrations.migrate(conn)
    raised = set()
    for version, _, path in migrations.discover():
        conn.execute("SAVEPOINT again")
        try:
            migrations.apply_statements(conn, path.read_text())
        except sqlite3.OperationalError:
            raised.add(version)
        conn.execute("ROLLBACK TO again")
        conn.execute("RELEASE again")
    assert raised == RAISES_ON_A_SECOND_RUN, "make the new one idempotent, or shrink the frozen set when one is fixed"


def test_losing_the_version_rows_after_the_last_frozen_one_re_applies_them_all(tmp_path):
    """The real path, in order: drop every version row after the newest migration that may not run twice."""
    conn = migrations.connect(tmp_path / "lost.db")
    migrations.migrate(conn)
    floor = max(RAISES_ON_A_SECOND_RUN)
    conn.execute("DELETE FROM schema_version WHERE version > ?", (floor,))
    conn.commit()
    assert migrations.migrate(conn) == [v for v, _, _ in migrations.discover() if v > floor]
    assert migrations.schema_drift(conn) == {}


def test_events_table_matches_the_frozen_schema(db):
    """CLAUDE.md freezes these columns."""
    cols = {r["name"] for r in db.execute("PRAGMA table_info(events)")}
    assert cols == EVENT_COLUMNS


def test_runs_table_exists_for_replay_durability(db):
    cols = {r["name"] for r in db.execute("PRAGMA table_info(runs)")}
    assert {"trace_id", "task", "ns", "tier", "adapter", "status", "output"} <= cols


def test_migration_filenames_are_well_formed():
    found = migrations.discover()
    assert found, "no migrations discovered"
    assert [v for v, _, _ in found] == list(range(1, len(found) + 1)), "versions must be gapless"


def test_two_migrations_cannot_claim_the_same_number(tmp_path, monkeypatch):
    """A duplicate number is unrecoverable in the field, so it is refused at discovery."""
    (tmp_path / "001_first.sql").write_text("CREATE TABLE a (x INTEGER);")
    (tmp_path / "002_second.sql").write_text("CREATE TABLE b (x INTEGER);")
    (tmp_path / "002_also_second.sql").write_text("CREATE TABLE c (x INTEGER);")
    monkeypatch.setattr(migrations, "SCHEMA_DIR", tmp_path)

    with pytest.raises(ValueError) as caught:
        migrations.discover()
    message = str(caught.value)
    assert "002_second.sql" in message and "002_also_second.sql" in message, 'the error must name both files'


def test_wal_mode_is_on(db):
    """WAL is what lets the Go gateway and scheduler read while one writer writes ."""
    assert db.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"


def test_an_old_database_migrated_forward_matches_a_fresh_one(tmp_path, monkeypatch):
    """The population every other test in this file cannot reach (the neighbourhood where an edited migration hides)."""
    memory_dir = tmp_path / "memory_folder"
    (memory_dir / "memory").mkdir(parents=True)
    (memory_dir / "memory" / "2026-01-01.md").write_text(
        "# 2026-01-01\n- MIGRATIONPROOF089 is the claim 089's triggers must index — "
        "you, chat, 2026-01-01\n")
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(memory_dir))

    cut = max(v for v, _, _ in migrations.discover()) - 3

    def schema_of(conn) -> dict[str, set[str]]:
        tables = [r["name"] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        return {t: {r[1] for r in conn.execute(f"PRAGMA table_info({t})")} for t in tables}

    old = migrations.connect(tmp_path / "old.db")
    for version, name, path in migrations.discover():
        if version > cut:
            break
        old.execute("BEGIN")
        for stmt in migrations.statements(path.read_text()):
            try:
                old.execute(stmt)
            except sqlite3.OperationalError as exc:
                # THE RUNNER'S OWN TOLERANCE, and this loop must share it rather than re-implement half of it.
                if not ("duplicate column name" in str(exc).lower()
                        and migrations._is_add_column(stmt)):
                    raise
        old.execute("INSERT INTO schema_version (version, applied_at, name) VALUES (?, 0, ?)",
                    (version, name))
        old.execute("COMMIT")
    assert migrations.applied_version(old) == cut, "the old database was not built to the cut"
    migrations.migrate(old)

    fresh = migrations.connect(tmp_path / "fresh.db")
    migrations.migrate(fresh)

    old_schema, fresh_schema = schema_of(old), schema_of(fresh)
    assert set(old_schema) == set(fresh_schema), 'tables differ'
    for table in sorted(fresh_schema):
        assert old_schema[table] == fresh_schema[table], (
            f"{table} has different columns depending on whether the database was migrated "
            f"forward or built fresh: only-old={old_schema[table] - fresh_schema[table]}, "
            f"only-fresh={fresh_schema[table] - old_schema[table]}. An applied migration was "
            f"edited — migrations are history, not source.")

    # Same note, same file, indexed separately through each database's own copy of 089 — a `claims_ai` trigger
    # dropped, or a tokenizer that only fresh 089 got right, would leave `claims` looking identical (columns
    # only) while `claims_fts` disagreed on whether the claim is findable.
    from core.memory.adapters import index as index_mod

    def claims_of(conn) -> list[tuple]:
        return sorted(conn.execute(
            "SELECT path, line_no, day, text, source, struck FROM claims").fetchall())

    index_mod.reindex(old)
    index_mod.reindex(fresh)
    old_claims, fresh_claims = claims_of(old), claims_of(fresh)
    assert old_claims, "the planted note produced no claims row at all — check the fixture"
    assert old_claims == fresh_claims, (
        f"089's claims table disagrees between a forward-migrated database and a fresh one: "
        f"old={old_claims} fresh={fresh_claims}")

    old_hits = [(h.path, h.line_no) for h in index_mod.search_claims(old, "MIGRATIONPROOF089")]
    fresh_hits = [(h.path, h.line_no) for h in index_mod.search_claims(fresh, "MIGRATIONPROOF089")]
    assert old_hits, "claims_fts on the forward-migrated database never indexed the claim"
    assert old_hits == fresh_hits, 'claims_fts search disagrees between forward and fresh'


def test_schema_drift_reports_a_database_that_is_not_what_its_version_claims(tmp_path):
    """The actual catcher for that defect. A clean result must also be provably non-vacuous."""
    conn = migrations.connect(tmp_path / "live.db")
    migrations.migrate(conn)
    assert migrations.schema_drift(conn) == {}, "a freshly built database must not drift"

    conn.execute("ALTER TABLE artifact_reviews DROP COLUMN scanner_version")
    conn.commit()
    drift = migrations.schema_drift(conn)
    assert drift.get("artifact_reviews", {}).get("missing") == ["scanner_version"], (
        f"the drift check did not notice a missing column: {drift}")

    conn.execute("CREATE TABLE something_nobody_migrated (x INTEGER)")
    conn.commit()
    assert migrations.schema_drift(conn)["something_nobody_migrated"]["unexpected_table"]


def test_an_edited_add_column_migration_is_tolerated_rather_than_fatal(tmp_path):
    """The repair path, and the narrowness of the tolerance."""
    conn = migrations.connect(tmp_path / "twice.db")
    migrations.migrate(conn)
    before = {r[1] for r in conn.execute("PRAGMA table_info(artifact_reviews)")}
    conn.execute("BEGIN")
    for stmt in migrations.statements(
            (migrations.SCHEMA_DIR / "036_scanner_version_repair.sql").read_text()):
        try:
            conn.execute(stmt)
        except Exception as exc:  # the runner's tolerance, exercised directly
            assert "duplicate column" in str(exc).lower()
            assert migrations._is_add_column(stmt), 'the statement was not recognised as ADD COLUMN'
    conn.execute("ROLLBACK")
    assert {r[1] for r in conn.execute("PRAGMA table_info(artifact_reviews)")} == before


def test_two_migrators_racing_one_database_do_not_both_apply(tmp_path, monkeypatch):
    """DETERMINISTIC, not a sleep and a hope — the lock is held on purpose."""
    import sqlite3
    import threading

    from core.db import migrate as migrations

    db_path = tmp_path / "openassist.db"
    first = migrations.connect(db_path)
    migrations.migrate(first)
    top = migrations.applied_version(first)
    first.close()

    # A REAL unapplied migration, above the top, for both migrators to want.
    pending = tmp_path / f"{top + 1:03d}_a_table_two_processes_both_want.sql"
    pending.write_text("CREATE TABLE race_probe (id INTEGER PRIMARY KEY);\n",
                       encoding="utf-8")
    real = migrations.discover()
    monkeypatch.setattr(migrations, "discover",
                        lambda: real + [(top + 1, pending.stem, pending)])

    # The winner: holds the write lock, then applies and releases.
    holder = sqlite3.connect(db_path, timeout=30)
    holder.row_factory = sqlite3.Row
    holder.execute("BEGIN IMMEDIATE")

    finished = threading.Event()
    result: dict = {}

    def loser():
        conn = migrations.connect(db_path)
        try:
            result["ran"] = migrations.migrate(conn)
        except Exception as exc:                                            # noqa: BLE001
            result["raised"] = exc
        finally:
            conn.close()
            finished.set()

    thread = threading.Thread(target=loser, daemon=True)
    thread.start()
    # The loser is now blocked on the lock. With a deferred BEGIN it would instead already
    # have failed; give it long enough that a fast failure is visible as one.
    assert not finished.wait(timeout=1.0), 'the second migrator returned while the write lock was still held'

    holder.execute("CREATE TABLE race_probe (id INTEGER PRIMARY KEY)")
    holder.execute(
        "INSERT INTO schema_version (version, applied_at, name) VALUES (?, ?, ?)",
        (top + 1, 0, pending.stem))
    holder.execute("COMMIT")
    holder.close()

    thread.join(timeout=30)
    assert finished.is_set(), "the second migrator never finished — it is stuck on the lock"
    assert "raised" not in result, f"the second migrator raised instead of waiting: {result.get('raised')!r}"
    assert result["ran"] == [], 'the second migrator applied a migration the first had already applied'

    after = migrations.connect(db_path)
    try:
        assert migrations.applied_version(after) == top + 1
        # ONE row, not two. A double bump is what the plain INSERT is there to make loud.
        count = after.execute(
            "SELECT COUNT(*) AS n FROM schema_version WHERE version = ?",
            (top + 1,)).fetchone()["n"]
        assert count == 1, f"the version was recorded {count} times"
    finally:
        after.close()


def test_serve_start_fills_the_claim_index_of_a_database_indexed_before_it(tmp_path,
                                                                          monkeypatch):
    """The owner's upgrade, end to end."""
    from core.cli import _sweep_on_start
    from core.memory.adapters import index as index_mod
    from core.memory.adapters import store
    from tests.doubles import write_note

    db_path = tmp_path / "openassist.db"
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(db_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    claims_version = next(v for v, name, _ in migrations.discover() if name == "claims")
    everything = migrations.discover
    monkeypatch.setattr(migrations, "discover",
                        lambda: [m for m in everything() if m[0] < claims_version])
    old = migrations.connect(db_path)
    migrations.migrate(old)
    write_note("MEMORY.md", "# MEMORY\n- The boat is called Heron — you, 2026-09-01")
    write_note("memory/2026-09-23.md",
               "# 2026-09-23\n- The NAS is called wrenlow — you, chat, 2026-09-23")
    for path in ("MEMORY.md", "memory/2026-09-23.md"):
        old.execute(index_mod._UPSERT, index_mod._row(store.read(path)))
    old.commit()
    assert "claims" not in {r["name"] for r in old.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'")}, "fixture: before 089"
    old.close()
    monkeypatch.setattr(migrations, "discover", everything)

    _sweep_on_start()

    after = migrations.connect(db_path)
    try:
        rows = {(r["path"], r["text"]) for r in after.execute("SELECT path, text FROM claims")}
        assert rows == {("MEMORY.md", "The boat is called Heron"),
                        ("memory/2026-09-23.md", "The NAS is called wrenlow")}
        assert index_mod.backfill_claims(after) == 0
    finally:
        after.close()


def test_a_held_plan_and_a_background_task_carry_over_the_rewriter_and_the_light_chain(tmp_path, monkeypatch):
    """`background_route_why` and `plan_spec_keeps_goal_and_steps`."""
    import json

    here = migrations.discover()
    first = next(v for v, name, _ in here if name == "background_route_why")
    monkeypatch.setattr(migrations, "discover", lambda: [m for m in here if m[0] < first])
    db_path = tmp_path / "old.db"
    old = migrations.connect(db_path)
    migrations.migrate(old)
    spec = json.dumps({"goal": "g", "raw": "r", "constraints": ["c"], "acceptance_criteria": ["a"], "sensitivity": "low",
                       "suggested_tier": "cheap", "task_class": "general", "context_needed": [], "compiler": "rules",
                       "compiler_ms": 12, "steps": [{"text": "s"}]})
    for trace, status, why in (("held", "needs_spec", None), ("ended", "ok", None), ("light", "running", "effort=light → models.light")):
        old.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, compiled_spec, route_why) VALUES (?, 't', 'memory', '', '', 1, ?, ?, ?)",
                    (trace, status, spec, why))
    old.commit()
    old.close()

    monkeypatch.setattr(migrations, "discover", lambda: here)
    new = migrations.connect(db_path)
    migrations.migrate(new)
    rows = {r["trace_id"]: r for r in new.execute("SELECT trace_id, compiled_spec, route_why FROM runs")}
    new.close()
    assert json.loads(rows["held"]["compiled_spec"]) == {"goal": "g", "raw": "r", "steps": [{"text": "s"}]}
    # The card the migration exists to keep: the thread read rebuilds a `TaskSpec` from the stored spec, and a key it does not know costs the card.
    from core.api.v1.chat import held_plan

    migrated = migrations.connect(db_path)
    migrated.row_factory = sqlite3.Row
    try:
        assert held_plan(migrated, "held") == {"spec": {"goal": "g", "raw": "r", "target_namespace": "memory", "steps": [{"text": "s"}]},
                                               "spec_prompt": "g"}
    finally:
        migrated.close()
    assert json.loads(rows["ended"]["compiled_spec"]) == json.loads(spec)
    assert rows["light"]["route_why"] == "effort=light → background models"

"""`GET /memory/changes`: what changed in memory, in a person's words."""

from __future__ import annotations

import pytest

from tests.doubles import fresh_db, write_note

CLAIMS = "/api/v1/memory/claims"
CHANGES = "/api/v1/memory/changes"
SAID = "you, chat, "
HEAD = (f"# MEMORY\n\n## Pinned\n- The tutor is Dr Marlowe — [own] {SAID}2026-09-20\n\n"
        f"## About you\n- The NAS is called wrenlow — [own] {SAID}2026-09-23\n")


@pytest.fixture
def api(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from core.api import create_app
    from core.db import migrate as migrations
    from core.memory.adapters import index as index_mod

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "test-token-abc")
    monkeypatch.setenv("OPENASSIST_SCHEDULER", "1")
    db = tmp_path / "openassist.db"
    fresh_db(db).close()
    write_note("MEMORY.md", HEAD)
    conn = migrations.connect(db)
    index_mod.reindex(conn)
    conn.close()
    client = TestClient(create_app(db))
    client.headers.update({"Authorization": "Bearer test-token-abc"})
    client.db = db
    return client


def _claim(api, text, view="head"):
    return next(c for c in api.get(CLAIMS, params={"view": view}).json()["claims"] if c["text"] == text)


def _rows(api):
    answered = api.get(CHANGES)
    assert answered.status_code == 200, answered.text
    return answered.json()


def test_an_edit_is_a_row_that_shows_the_old_words_out_and_the_new_in(api):
    claim = _claim(api, "The NAS is called wrenlow")
    assert api.patch(f"{CLAIMS}/{claim['id']}", json={
        "text": "The NAS is called orchard", "expect_sha256": claim["sha256"]}).status_code == 200
    [row] = _rows(api)
    assert (row["by"], row["what"], row["status"]) == ("you", "You reworded a claim", "ok")
    assert (row["removed"], row["added"]) == (["The NAS is called wrenlow"], ["The NAS is called orchard"])
    assert row["revertible"] is True and row["reverted"] is False


def test_a_forget_a_pin_and_a_new_fact_each_say_what_the_owner_did(api):
    vet = _claim(api, "The tutor is Dr Marlowe", "pinned")
    nas = _claim(api, "The NAS is called wrenlow")
    api.post(f"{CLAIMS}/{nas['id']}/pin")
    api.post(f"{CLAIMS}/{vet['id']}/forget")
    api.post(CLAIMS, json={"text": "The printer is a Brother", "target": {"head": True}})
    said = {row["what"]: row for row in _rows(api)}
    assert set(said) == {"You pinned a claim", "You removed a fact", "You added a fact"}
    assert said["You removed a fact"]["removed"] == ["The tutor is Dr Marlowe"]
    assert said["You pinned a claim"]["added"] == ["The NAS is called wrenlow"]
    assert said["You added a fact"]["added"] == ["The printer is a Brother"]
    assert all(row["by"] == "you" for row in said.values())


@pytest.mark.parametrize("why", ["undone", "wrong"])
def test_a_forget_the_digest_made_is_still_a_removed_fact(api, why):
    from core.memory.factory import service as memory_service
    from core.db import migrate as migrations

    nas = _claim(api, "The NAS is called wrenlow")
    conn = migrations.connect(api.db)
    memory_service(conn).forget_claim(nas["id"], trace_id="t-digest", why=why)
    conn.close()
    [row] = _rows(api)
    assert (row["by"], row["what"], row["removed"]) == ("you", "You removed a fact", ["The NAS is called wrenlow"])


def test_one_tap_undoes_a_row_and_the_row_then_reads_reverted(api):
    claim = _claim(api, "The NAS is called wrenlow")
    trace = api.post(f"{CLAIMS}/{claim['id']}/forget").json()["trace_id"]
    [row] = _rows(api)
    assert row["run"] == trace and row["revertible"] is True
    assert api.post(f"/api/v1/memory/changes/{trace}/revert").status_code == 200
    [row] = _rows(api)
    assert (row["reverted"], row["revertible"]) == (True, False)
    assert _claim(api, "The NAS is called wrenlow")


def test_a_row_cannot_be_undone_once_a_later_write_touched_the_same_note(api):
    nas = _claim(api, "The NAS is called wrenlow")
    first = api.post(f"{CLAIMS}/{nas['id']}/forget").json()["trace_id"]
    api.post(CLAIMS, json={"text": "A later pin", "target": {"head": True}})
    rows = {row["run"]: row for row in _rows(api)}
    assert rows[first]["revertible"] is False and rows[first]["reverted"] is False


def _run(api, status, output, trace="r-curate"):
    from core.db import migrate as migrations

    conn = migrations.connect(api.db)
    conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, ended_ts, status, "
                 "job, output) VALUES (?, 'curate', 'memory', 'local', 'x', 5, 6, ?, 'curate', ?)",
                 (trace, status, output))
    conn.commit()
    conn.close()


def test_a_failed_upkeep_run_is_one_plain_sentence_with_none_of_its_log(api):
    _run(api, "failed", "no job box: the sentinel answered HTTP 503: OPENASSIST_SANDBOX_DRIVER is not box")
    [row] = _rows(api)
    assert row["what"] == "Memory upkeep did not finish: see Tasks"
    assert "503" not in row["what"] and "SANDBOX" not in row["what"]
    assert (row["by"], row["run"], row["added"], row["removed"]) == ("curator", "r-curate", [], [])


def test_an_upkeep_run_that_kept_nothing_is_no_row_and_one_waiting_for_a_model_says_so(api):
    """Changes lists changes."""
    _run(api, "ok", "nothing said on 2026-11-05 to extract from - nothing curated", "r-a")
    _run(api, "ok", "looked at three notes - nothing curated", "r-c")
    _run(api, "blocked", "nothing curated: no local model", "r-b")
    said = {row["run"]: row["what"] for row in _rows(api)}
    assert said == {"r-b": "Memory upkeep is waiting for a model to run on"}


def test_the_rows_are_newest_first_and_limited(api):
    nas = _claim(api, "The NAS is called wrenlow")
    api.post(f"{CLAIMS}/{nas['id']}/pin")
    api.post(CLAIMS, json={"text": "Second", "target": {"head": True}})
    both = _rows(api)
    assert [row["what"] for row in both] == ["You added a fact", "You pinned a claim"]
    assert len(api.get(CHANGES, params={"limit": 1}).json()) == 1


def test_the_registry_the_system_keeps_of_the_notes_is_no_row(api):
    nas = _claim(api, "The NAS is called wrenlow")
    api.post(f"{CLAIMS}/{nas['id']}/pin")
    from core.memory.adapters import safe_write

    safe_write.safe_write("INDEX.md", expected_sha256="NEW_FILE", body="- [home](memory/areas/home.md)\n",
                          trace_id="sys-1", actor="product")
    from core.db import migrate as migrations
    from core.memory.factory import service as memory_service

    conn = migrations.connect(api.db)
    memory_service(conn).ingest_memory_writes()
    conn.close()
    assert [row["what"] for row in _rows(api)] == ["You pinned a claim"]


def _decided(api, trace, decision):
    from core.db import migrate as migrations

    conn = migrations.connect(api.db)
    conn.execute("INSERT INTO memory_decisions (trace_id, seq, claim, decision, audit_id) VALUES (?, 0, 'The library card renews in March', ?, '')", (trace, decision))
    conn.commit()
    conn.close()


def test_an_upkeep_run_that_held_something_back_is_a_row_with_what_waited_and_one_that_only_dropped_things_is_not(api):
    """`held-for-space` writes no file and no audit id, only a decision row: the run kept nothing."""
    _run(api, "ok", "looked at three notes - nothing curated", "r-held")
    _decided(api, "r-held", "held-for-space")
    _run(api, "ok", "looked at two notes - nothing curated", "r-pending")
    _decided(api, "r-pending", "pending-head")
    _run(api, "ok", "looked at one note - nothing curated", "r-dropped")
    _decided(api, "r-dropped", "dropped-ungrounded")
    rows = {row["run"]: row for row in _rows(api)}
    assert set(rows) == {"r-held", "r-pending"}
    assert [d["decision"] for d in rows["r-held"]["decisions"]] == ["held-for-space"]

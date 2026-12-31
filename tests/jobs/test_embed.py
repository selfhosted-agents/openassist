"""The claims' vectors (`core.jobs.embed`): the backfill and the pass after a write, through hostd's route for `ollama-local` and the real `openai` SDK; only hostd is a double."""

from __future__ import annotations

import json
import time

import httpx2
import pytest

from core.config import routing as dial_mod
from core.db import migrate as migrations
from core.jobs import embed as embed_mod
from core.memory.adapters import index as index_mod
from core.memory.adapters import vectors
from tests.doubles import write_note

PATH = "/v1/openai/ollama-local/embeddings"


def by_meaning(request) -> httpx2.Response:
    """Three features: a membership, climbing, anything else. The text the SDK sent is what is looked at, so a prefix shows."""
    inputs = json.loads(request.content)["input"]
    rows = []
    for i, text in enumerate(inputs):
        lowered = text.casefold()
        rows.append({"object": "embedding", "index": i, "embedding": [1.0 if "membership" in lowered or "club fee" in lowered else 0.0, 1.0 if "climb" in lowered else 0.0, 0.1]})
    return httpx2.Response(200, json={"object": "list", "model": "nomic-embed-text", "data": rows})


@pytest.fixture
def home(tmp_path, monkeypatch, fake_hostd):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "m.db"))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    conn = migrations.connect(tmp_path / "m.db")
    migrations.migrate(conn)
    write_note("memory/2026-02-01.md", "# 2026-02-01\n- The membership autopay runs on the 3rd — [own] you, chat, 2026-02-01\n"
               "- Dana likes climbing — [own] you, chat, 2026-02-01\n- ~~A dead fact~~ superseded 2026-02-02 — [own] you, chat, 2026-02-01\n")
    index_mod.reindex(conn)
    fake_hostd.on(PATH, by_meaning)
    yield conn, fake_hostd, tmp_path
    conn.close()


def overlay(tmp_path, models: dict) -> None:
    path = dial_mod.overlay_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"models": models}), encoding="utf-8")


def test_every_live_claim_is_embedded_once_with_the_models_document_prefix_and_a_second_pass_asks_nothing(home):
    conn, hostd, _ = home
    done = embed_mod.run(conn)
    assert (done.embedded, done.why) == (2, "") and vectors.coverage(conn, model="nomic-embed-text", dim=3) == (2, 2), "the struck claim has none"
    sent = [text for request in hostd.sent(PATH) for text in json.loads(request.content)["input"]]
    assert "search_document: The membership autopay runs on the 3rd" in sent and "search_query: ping" in sent, "claims as documents, the probe as a query"
    before = len(hostd.sent(PATH))
    assert embed_mod.run(conn).embedded == 0
    assert len(hostd.sent(PATH)) == before + 1, "only the probe"


def test_a_model_narrower_than_the_cap_keeps_its_own_width_and_the_vectors_are_unit_length(home):
    conn, _, _ = home
    embed_mod.run(conn)
    assert vectors.stored_dim(conn, "nomic-embed-text", 768) == 3
    assert vectors.stored_dim(conn, "nomic-embed-text", 2) is None, "a cap lowered under what is kept finds nothing until the job has embedded again"
    (blob,) = conn.execute("SELECT vec FROM claim_vectors WHERE text_key = (SELECT text_key FROM claims WHERE text LIKE 'The membership%')").fetchone()
    import struct
    values = struct.unpack("<3f", blob)
    assert sum(v * v for v in values) == pytest.approx(1.0)


def test_a_cap_narrower_than_the_model_cuts_the_vector_and_renormalises_it(home):
    conn, _, tmp_path = home
    (tmp_path / "caps").mkdir(exist_ok=True)
    path = dial_mod.overlay_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"memory": {"caps": {"embed_dim": 2}}}), encoding="utf-8")
    embed_mod.run(conn)
    assert vectors.stored_dim(conn, "nomic-embed-text", 2) == 2
    (blob,) = conn.execute("SELECT vec FROM claim_vectors WHERE dim = 2 LIMIT 1").fetchone()
    import struct
    assert sum(v * v for v in struct.unpack("<2f", blob)) == pytest.approx(1.0)


def test_switched_off_the_job_sends_nothing(home):
    conn, hostd, tmp_path = home
    overlay(tmp_path, {"embedder_on": False})
    done = embed_mod.run(conn)
    assert done.embedded == 0 and "off" in done.why and hostd.sent(PATH) == []


def test_an_embedder_that_does_not_answer_is_said_and_costs_no_vector_and_the_next_pass_finishes_the_work(home):
    conn, hostd, _ = home
    hostd.on(PATH, httpx2.Response(503, json={"error": "the model is loading"}))
    done = embed_mod.run(conn)
    assert done.embedded == 0 and "did not embed" in done.why and vectors.coverage(conn, model="nomic-embed-text", dim=3) == (0, 2)
    hostd.on(PATH, by_meaning)
    assert embed_mod.run(conn).embedded == 2


def test_only_this_machines_row_is_ever_asked_even_when_the_owner_names_a_cloud_embedder(home):
    conn, hostd, tmp_path = home
    overlay(tmp_path, {"embedder": "openai/text-embedding-3-small"})
    embed_mod.run(conn)
    assert {r.url.path for r in hostd.requests} <= {PATH, "/v1/spend/settle"}
    assert all(r.url.path == PATH for r in hostd.requests if "embeddings" in r.url.path)


def test_a_forgotten_claims_vector_is_dropped_on_the_next_pass(home):
    conn, _, tmp_path = home
    embed_mod.run(conn)
    write_note("memory/2026-02-01.md", "# 2026-02-01\n- Dana likes climbing — [own] you, chat, 2026-02-01\n")
    index_mod.reindex(conn)
    embed_mod.run(conn)
    assert vectors.coverage(conn, model="nomic-embed-text", dim=3) == (1, 1)
    assert conn.execute("SELECT COUNT(*) FROM claim_vectors").fetchone()[0] == 1


def test_a_write_asks_for_an_embedding_off_its_own_thread_and_the_claim_is_found_by_meaning_soon_after(home):
    conn, _, tmp_path = home
    embed_mod.subscribe()
    try:
        write_note("memory/2026-02-03.md", "# 2026-02-03\n- The club fee payment moved to the 5th — [own] you, chat, 2026-02-03\n")
        started = time.monotonic()
        index_mod.upsert(conn, "memory/2026-02-03.md")
        assert time.monotonic() - started < 1.0, "the write did not wait for the model"
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and vectors.coverage(migrations.connect(tmp_path / "m.db"), model="nomic-embed-text", dim=3)[0] < 3:
            time.sleep(0.05)
        assert vectors.coverage(migrations.connect(tmp_path / "m.db"), model="nomic-embed-text", dim=3) == (3, 3)
    finally:
        embed_mod.unsubscribe()


def test_memory_reindex_makes_the_vectors_and_force_makes_them_again(home, capsys):
    import argparse

    from core.cli import memory as cli_mod

    conn, hostd, _ = home
    assert cli_mod._memory_reindex(argparse.Namespace(force=False), conn) == 0
    assert vectors.coverage(conn, model="nomic-embed-text", dim=3) == (2, 2)
    assert "meaning vectors: 2 made" in capsys.readouterr().err
    sent = len(hostd.sent(PATH))
    assert cli_mod._memory_reindex(argparse.Namespace(force=False), conn) == 0
    assert "meaning vectors: 0 made" in capsys.readouterr().err
    conn.execute("UPDATE claim_vectors SET vec = zeroblob(12)")
    conn.commit()
    assert cli_mod._memory_reindex(argparse.Namespace(force=True), conn) == 0
    assert "meaning vectors: 2 made" in capsys.readouterr().err
    (blob,) = conn.execute("SELECT vec FROM claim_vectors LIMIT 1").fetchone()
    assert blob != bytes(12) and len(hostd.sent(PATH)) > sent


def _sets(conn) -> set[tuple[str, int]]:
    return {(model, dim) for model, dim in conn.execute("SELECT DISTINCT model, dim FROM claim_vectors")}


def test_switching_the_model_drops_the_old_models_vectors_once_the_new_one_answers(home):
    conn, _, tmp_path = home
    embed_mod.run(conn)
    assert _sets(conn) == {("nomic-embed-text", 3)}
    overlay(tmp_path, {"embedder": "mxbai-embed-large"})
    assert embed_mod.run(conn).embedded == 2
    assert _sets(conn) == {("mxbai-embed-large", 3)} and _vector_count(conn) == 2, "the old set was dead weight: nothing ranks by it any more"


def test_narrowing_the_width_drops_the_wider_set(home):
    conn, _, tmp_path = home
    embed_mod.run(conn)
    path = dial_mod.overlay_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"memory": {"caps": {"embed_dim": 2}}}), encoding="utf-8")
    embed_mod.run(conn)
    assert _sets(conn) == {("nomic-embed-text", 2)} and _vector_count(conn) == 2


def test_the_old_set_is_kept_while_the_new_embedder_has_not_answered_and_while_the_owner_has_it_off(home):
    """A model name with a typo, or an Ollama that is down at the moment of the switch, is not a reason to throw away the set that works: the old vectors go when the new model has proved it answers."""
    conn, hostd, tmp_path = home
    embed_mod.run(conn)
    overlay(tmp_path, {"embedder": "mxbai-embed-large"})
    hostd.on(PATH, httpx2.Response(503, json={"error": "the model is loading"}))
    assert "did not embed" in embed_mod.run(conn).why and _sets(conn) == {("nomic-embed-text", 3)}
    overlay(tmp_path, {"embedder": "mxbai-embed-large", "embedder_on": False})
    assert embed_mod.run(conn).off and _sets(conn) == {("nomic-embed-text", 3)}
    overlay(tmp_path, {"embedder": "mxbai-embed-large"})
    hostd.on(PATH, by_meaning)
    embed_mod.run(conn)
    assert _sets(conn) == {("mxbai-embed-large", 3)}


def _vector_count(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM claim_vectors").fetchone()[0]


def test_a_forgotten_claims_vector_goes_at_the_start_of_a_pass_with_the_embedder_down_off_or_the_extension_missing(home, monkeypatch):
    conn, hostd, tmp_path = home
    embed_mod.run(conn)
    assert _vector_count(conn) == 2
    write_note("memory/2026-02-01.md", "# 2026-02-01\n- Dana likes climbing — [own] you, chat, 2026-02-01\n")
    index_mod.upsert(conn, "memory/2026-02-01.md")                      # the owner forgot the membership claim; a write does not prune
    assert _vector_count(conn) == 2
    hostd.on(PATH, httpx2.Response(503, json={"error": "the model is loading"}))
    done = embed_mod.run(conn)
    assert "did not embed" in done.why and _vector_count(conn) == 1, "the embedder was down and the forgotten text's vector went anyway"
    # ... and off, and with no extension to load
    write_note("memory/2026-02-01.md", "# 2026-02-01\n")
    index_mod.upsert(conn, "memory/2026-02-01.md")
    overlay(tmp_path, {"embedder_on": False})
    assert embed_mod.run(conn).off and _vector_count(conn) == 0
    overlay(tmp_path, {"embedder_on": True})
    monkeypatch.setattr(vectors, "availability", lambda c: "this interpreter's SQLite cannot load extensions")
    conn.execute("INSERT INTO claim_vectors (text_key, model, dim, vec, embedded_ms) VALUES ('orphan', 'm', 1, zeroblob(4), 0)")
    conn.commit()
    assert "cannot load extensions" in embed_mod.run(conn).why and _vector_count(conn) == 0


def test_deleting_a_note_drops_the_vectors_of_its_claims_at_once_and_asks_for_a_pass(home):
    conn, _, _ = home
    embed_mod.run(conn)
    asked = []
    index_mod.observe(lambda: asked.append(1))
    try:
        from core.memory.adapters import store
        store.resolve("memory/2026-02-01.md").unlink()
        index_mod.remove(conn, "memory/2026-02-01.md")
    finally:
        index_mod._OBSERVERS.clear()
    assert _vector_count(conn) == 0 and asked == [1]


def test_a_reindex_that_finds_a_note_gone_drops_its_vectors_too(home):
    conn, _, _ = home
    embed_mod.run(conn)
    from core.memory.adapters import store
    store.resolve("memory/2026-02-01.md").unlink()
    index_mod.reindex(conn, force=True)
    assert _vector_count(conn) == 0


def test_an_embedder_that_answers_off_this_machine_is_not_asked_and_today_says_so(home):
    from core.security import hoststore

    conn, hostd, _ = home
    hoststore.grant("ollama-local", "http://10.123.0.50:11434/v1", approval_id=1, by="test")
    done = embed_mod.run(conn)
    assert not done.off and "answers off this machine" in done.why and done.embedded == 0
    assert hostd.requests == [], "not a single claim left"


# ---- a pass that fails and then works: the retry, the receipt, and the words ------------------------------------------------------------------


@pytest.fixture
def retries(monkeypatch):
    """The one retry as a timer the test fires itself: no thread, no wait. Its pass runs where `request` would have run it."""
    armed: list = []

    class Armed:
        def __init__(self, seconds, fn):
            self.seconds, self.fn = seconds, fn

    monkeypatch.setattr(embed_mod, "_later", lambda seconds, fn: armed.append(Armed(seconds, fn)))
    monkeypatch.setattr(embed_mod, "request", lambda: embed_mod._pass())
    return armed


def _health(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from core.api import create_app
    from core.inference import modelcache

    modelcache.remember("ollama-local", ["nomic-embed-text"])          # the Models page has listed this machine's models
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "test-token-abc")
    client = TestClient(create_app(tmp_path / "m.db"))
    client.headers.update({"Authorization": "Bearer test-token-abc"})
    return client


def _memory_search_row(client) -> dict:
    return next(row for row in client.get("/api/v1/health/checks").json()["rows"] if row["id"] == "embedder")


def test_a_pass_that_fails_at_start_is_tried_once_more_and_says_nothing_while_it_waits(home, retries, monkeypatch):
    conn, hostd, tmp_path = home
    client = _health(tmp_path, monkeypatch)
    hostd.on(PATH, httpx2.Response(502, json={"detail": "ollama-local could not be reached."}))
    embed_mod._pass()
    assert [t.seconds for t in retries] == [embed_mod.RETRY_S]
    assert client.get("/api/v1/memory/embedder").json()["last_error"] is None, "a start that fails is not yet a failure the owner is told"
    embed_mod._pass()                                                    # a write's pass while the retry waits: still nothing said
    assert len(retries) == 1 and client.get("/api/v1/memory/embedder").json()["last_error"] is None
    hostd.on(PATH, by_meaning)                                           # the proxy list now carries the address
    retries[0].fn()
    assert vectors.coverage(conn, model="nomic-embed-text", dim=3) == (2, 2)
    row = _memory_search_row(client)
    assert row["state"] == "ok" and row["sentence"] == "2 of 2 memories can be found by meaning"


def test_a_retry_that_fails_too_is_said_once_in_words_with_no_json_and_the_warn_opens_the_models_page_at_memory_search(home, retries, monkeypatch):
    conn, hostd, tmp_path = home
    client = _health(tmp_path, monkeypatch)
    hostd.on(PATH, httpx2.Response(502, json={"detail": "ollama-local could not be reached."}))
    embed_mod._pass()
    retries[0].fn()                                                      # the retry comes, and fails
    assert len(retries) == 1, "one retry, not one a minute"
    said = client.get("/api/v1/memory/embedder").json()["last_error"]["reason"]
    assert "ollama-local could not be reached." in said and "{" not in said and '"detail"' not in said, said
    row = _memory_search_row(client)
    assert row["state"] == "warn" and "{" not in row["sentence"]
    assert (row["fix"], row["to"]) == ("Settings › Models › Memory search", "/models#memory-search")


def test_a_working_pass_after_a_said_failure_clears_the_warn_and_the_doctor(home, retries, monkeypatch):
    conn, hostd, tmp_path = home
    client = _health(tmp_path, monkeypatch)
    hostd.on(PATH, httpx2.Response(503, json={"error": "the model is loading"}))
    embed_mod._pass()
    retries[0].fn()
    assert _memory_search_row(client)["state"] == "warn"
    hostd.on(PATH, by_meaning)
    embed_mod._pass()
    health = client.get("/api/v1/memory/embedder").json()
    assert health["last_error"] is None and (health["done"], health["total"]) == (2, 2)
    row = _memory_search_row(client)
    assert row["state"] == "ok" and "fix" not in row and "to" not in row
    embed_mod._pass()
    rows = conn.execute("SELECT status FROM job_runs WHERE job = ? ORDER BY id", (embed_mod.JOB,)).fetchall()
    assert [r[0] for r in rows] == ["failed", "ok"], "a working pass after a working pass writes nothing more"


def _receipts(conn) -> list[str]:
    return [r[0] for r in conn.execute("SELECT status FROM job_runs WHERE job = ? ORDER BY id", (embed_mod.JOB,)).fetchall()]


def test_a_timer_armed_before_a_pass_worked_spends_nothing_of_a_later_failures_retry(home, retries):
    """Fail, recover, fail again: the first failure's timer goes off while the second failure waits for its own, and must not say the second one early."""
    conn, hostd, _ = home
    hostd.on(PATH, httpx2.Response(503, json={"error": "down"}))
    embed_mod._pass()                                                    # the first failure arms timer 0
    hostd.on(PATH, by_meaning)
    embed_mod._pass()                                                    # recovered
    hostd.on(PATH, httpx2.Response(503, json={"error": "down"}))
    embed_mod._pass()                                                    # the second failure arms timer 1
    assert len(retries) == 2
    retries[0].fn()                                                      # the first one goes off late
    assert embed_mod._fired is False and _receipts(conn) == [], "a stale timer says nothing and spends nothing"
    retries[1].fn()                                                      # the second failure's own retry comes, and fails: now it is said
    assert _receipts(conn)[-1] == "failed"


def test_a_foreground_reindex_that_works_ends_the_failed_receipt_as_the_consoles_own_pass_does(home, retries, monkeypatch):
    import argparse

    from core.cli import memory as cli_mod

    conn, hostd, tmp_path = home
    client = _health(tmp_path, monkeypatch)
    hostd.on(PATH, httpx2.Response(503, json={"error": "the model is loading"}))
    embed_mod._pass()
    retries[0].fn()
    assert _memory_search_row(client)["state"] == "warn" and _receipts(conn) == ["failed"]
    hostd.on(PATH, by_meaning)
    assert cli_mod._memory_reindex(argparse.Namespace(force=False), conn) == 0
    assert _receipts(conn) == ["failed", "ok"] and _memory_search_row(client)["state"] == "ok"
    assert cli_mod._memory_reindex(argparse.Namespace(force=True), conn) == 0
    assert _receipts(conn) == ["failed", "ok"], "a foreground pass after a working one writes nothing more"


def test_a_pass_that_works_gives_the_retry_back_for_the_next_failure(home, retries):
    conn, hostd, _ = home
    hostd.on(PATH, httpx2.Response(503, json={"error": "down"}))
    embed_mod._pass()
    hostd.on(PATH, by_meaning)
    embed_mod._pass()
    hostd.on(PATH, httpx2.Response(503, json={"error": "down"}))
    embed_mod._pass()
    assert len(retries) == 2


def test_a_refusal_with_a_json_body_reads_as_its_words():
    from core.memory.adapters import embedder

    plain = embedder._plain
    assert plain(RuntimeError('the provider answered 502: {"detail":"ollama-local could not be reached."}')) == "the provider answered 502: ollama-local could not be reached."
    assert plain(RuntimeError('the provider answered 404: {"error": {"message": "model not found"}}')) == "the provider answered 404: model not found"
    assert plain(RuntimeError("the provider answered 502: not json {")) == "the provider answered 502: not json {"
    assert plain(RuntimeError("hostd did not answer")) == "hostd did not answer"
    assert plain(RuntimeError('refused: {"other": 1}')) == 'refused: {"other": 1}'

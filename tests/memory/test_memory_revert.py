"""`POST /api/v1/memory-writes/{audit_id}/revert`, the Memory screen's one-tap undo, over the door."""

from __future__ import annotations

import json

import pytest

from core.db import migrate as migrations
from tests.doubles import fresh_db


@pytest.fixture
def api(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from core.api import create_app

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "test-token-abc")
    monkeypatch.setenv("OPENASSIST_SCHEDULER", "1")
    db = tmp_path / "openassist.db"
    conn = fresh_db(db)
    conn.close()
    client = TestClient(create_app(db))
    client.headers.update({"Authorization": "Bearer test-token-abc"})
    return client


def test_the_door_reverts_a_write_and_the_revert_is_its_own_audited_write(api):
    made_a = api.put("/api/v1/memory/notes/MEMORY.md",
                     json={"text": "# MEMORY\n- first — you, 2026-09-23\n"})
    assert made_a.status_code == 200, made_a.text
    sha_a = made_a.json()["sha256"]

    made_b = api.put("/api/v1/memory/notes/MEMORY.md",
                     json={"text": "# MEMORY\n- second — you, 2026-09-23\n",
                           "expected_sha256": sha_a})
    assert made_b.status_code == 200, made_b.text
    audit_b = made_b.json()["audit_id"]
    sha_b = made_b.json()["sha256"]

    reverted = api.post(f"/api/v1/memory-writes/{audit_b}/revert")
    assert reverted.status_code == 200, reverted.text
    body = reverted.json()
    assert body["path"] == "MEMORY.md"
    assert body["sha256_before"] == sha_b
    assert body["sha256_after"] == sha_a
    assert body["audit_id"] and body["audit_id"] != audit_b, "a revert's own write must carry its OWN audit id"

    now = api.get("/api/v1/memory/notes/MEMORY.md").json()
    assert now["sha256"] == sha_a
    assert "second" not in now["text"] and "first" in now["text"]

    listed = api.get("/api/v1/memory-writes", params={"path": "MEMORY.md"}).json()
    assert any(w["audit_id"] == body["audit_id"] for w in listed), \
        "the revert must show up in /memory-writes like any other write"
    detail = api.get(f"/api/v1/memory-writes/{body['audit_id']}")
    assert detail.status_code == 200, detail.text


def test_reverting_a_write_older_than_the_undo_history_says_so_in_plain_words(api, tmp_path):
    from datetime import datetime, timedelta, timezone
    import sqlite3
    import time

    from core.memory.adapters import write_audit as write_prune

    made = api.put("/api/v1/memory/notes/MEMORY.md", json={"text": "# MEMORY\n- first — you, 2026-09-23\n"})
    assert made.status_code == 200, made.text
    (write,) = api.get("/api/v1/memory-writes", params={"path": "MEMORY.md"}).json()
    long_ago = int((time.time() - 100 * 86_400) * 1000)
    with sqlite3.connect(tmp_path / "openassist.db") as conn:
        conn.execute("UPDATE memory_writes SET intent_ms = ? WHERE audit_id = ?", (long_ago, write["audit_id"]))
    write_prune.prune(now=datetime.now(timezone.utc) + timedelta(days=100))      # what the daily job does 100 days on

    refused = api.post(f"/api/v1/memory-writes/{write['audit_id']}/revert")

    assert refused.status_code == 404, refused.text
    assert refused.json()["detail"] == "This change is older than 90 days, so it can no longer be undone."


def test_reverting_an_unknown_audit_id_404s(api):
    missing = api.post("/api/v1/memory-writes/no-such-audit-id/revert")
    assert missing.status_code == 404, missing.text


def test_reverting_after_the_file_moved_since_409s(api):
    """Reversing the older diff would throw away a later edit: refused, never overwritten."""
    made_a = api.put("/api/v1/memory/notes/MEMORY.md",
                     json={"text": "# MEMORY\n- first — you, 2026-09-23\n"})
    sha_a = made_a.json()["sha256"]
    made_b = api.put("/api/v1/memory/notes/MEMORY.md",
                     json={"text": "# MEMORY\n- second — you, 2026-09-23\n",
                           "expected_sha256": sha_a})
    audit_b = made_b.json()["audit_id"]
    sha_b = made_b.json()["sha256"]
    made_c = api.put("/api/v1/memory/notes/MEMORY.md",
                     json={"text": "# MEMORY\n- third — you, 2026-09-23\n",
                           "expected_sha256": sha_b})
    assert made_c.status_code == 200, made_c.text

    moved = api.post(f"/api/v1/memory-writes/{audit_b}/revert")
    assert moved.status_code == 409, moved.text


def test_reverting_a_create_drops_the_claim_from_search_and_the_index(api, tmp_path):
    """Revert must also call `core/memory/adapters/index.upsert`, as `folder._settle` does."""
    from core.db import migrate as migrations
    from core.memory.adapters import index as index_mod
    from core.memory.app import retrieval

    made = api.put("/api/v1/memory/notes/memory/2026-09-23.md",
                   json={"text": "# 2026-09-23\n- the NAS is called wrenlow — you, "
                                "2026-09-23\n"})
    assert made.status_code == 200, made.text
    audit_id = made.json()["audit_id"]

    conn = migrations.connect(tmp_path / "openassist.db")
    try:
        assert any(hit.text == "the NAS is called wrenlow"
                  for hit in index_mod.search_claims(conn, "wrenlow")), \
            "the claim must be indexed right after the write"
        assert any(hit.text == "the NAS is called wrenlow"
                  for hit in retrieval.search(conn, "wrenlow"))
    finally:
        conn.close()

    reverted = api.post(f"/api/v1/memory-writes/{audit_id}/revert")
    assert reverted.status_code == 200, reverted.text

    conn = migrations.connect(tmp_path / "openassist.db")
    try:
        assert index_mod.search_claims(conn, "wrenlow") == [], 'a reverted claim must not still be searchable'
        assert retrieval.search(conn, "wrenlow") == []
        live = conn.execute(
            "SELECT COUNT(*) FROM claims WHERE path = ? AND struck = 0",
            ("memory/2026-09-23.md",)).fetchone()[0]
        assert live == 0, "the claims table must carry no live row for the reverted claim"
    finally:
        conn.close()


def test_reverting_the_revert_of_a_create_recreates_the_note(api):
    made = api.put("/api/v1/memory/notes/memory/2026-10-12.md",
                   json={"text": "# 2026-10-12\n- the NAS is called wrenlow\n"})
    assert made.status_code == 200, made.text

    undone = api.post(f"/api/v1/memory-writes/{made.json()['audit_id']}/revert")
    assert undone.status_code == 200, undone.text
    assert api.get("/api/v1/memory/notes/memory/2026-10-12.md").status_code == 404

    redone = api.post(f"/api/v1/memory-writes/{undone.json()['audit_id']}/revert")
    assert redone.status_code == 200, redone.text
    note = api.get("/api/v1/memory/notes/memory/2026-10-12.md")
    assert note.status_code == 200, note.text
    assert "the NAS is called wrenlow" in note.text, "the re-created note must carry the retained diff's content"


def test_a_create_revert_says_removed_not_reverted(api, tmp_path):
    from core.memory.adapters import revert as revert_mod

    made = api.put("/api/v1/memory/notes/memory/2026-10-12.md",
                   json={"text": "# 2026-10-12\n- the NAS is called wrenlow\n"})
    assert made.status_code == 200, made.text

    conn = migrations.connect(tmp_path / "openassist.db")
    try:
        done = revert_mod.revert(conn, made.json()["audit_id"],
                                 trace_id="test-sentence", actor="owner:test")
    finally:
        conn.close()
    assert done.removed is True
    assert done.render().startswith("removed memory/2026-10-12.md"), done.render()


def test_reverting_a_delete_makes_the_claim_searchable_again(api, tmp_path):
    from core.db import migrate as migrations
    from core.memory.adapters import index as index_mod
    from core.memory.app import retrieval

    made = api.put("/api/v1/memory/notes/memory/2026-09-24.md",
                   json={"text": "# 2026-09-24\n- the router is a netgear — you, "
                                "2026-09-24\n"})
    assert made.status_code == 200, made.text
    sha = made.json()["sha256"]

    conn = migrations.connect(tmp_path / "openassist.db")
    try:
        assert any(hit.text == "the router is a netgear"
                  for hit in index_mod.search_claims(conn, "netgear"))
    finally:
        conn.close()

    deleted = api.delete("/api/v1/memory/notes/memory/2026-09-24.md", params={"sha": sha})
    assert deleted.status_code == 200, deleted.text
    delete_audit_id = deleted.json()["audit_id"]

    conn = migrations.connect(tmp_path / "openassist.db")
    try:
        assert index_mod.search_claims(conn, "netgear") == [], "a deleted note's claim must not still be searchable"
    finally:
        conn.close()

    reverted = api.post(f"/api/v1/memory-writes/{delete_audit_id}/revert")
    assert reverted.status_code == 200, reverted.text

    conn = migrations.connect(tmp_path / "openassist.db")
    try:
        assert any(hit.text == "the router is a netgear"
                  for hit in index_mod.search_claims(conn, "netgear")), \
            "undoing a delete must make its claims searchable again"
        assert any(hit.text == "the router is a netgear"
                  for hit in retrieval.search(conn, "netgear"))
        live = conn.execute(
            "SELECT COUNT(*) FROM claims WHERE path = ? AND text = ? AND struck = 0",
            ("memory/2026-09-24.md", "the router is a netgear")).fetchone()[0]
        assert live == 1
    finally:
        conn.close()


def test_reverting_an_intent_with_no_commit_400s(api):
    """A write that announced itself and never landed has nothing to put back: refused with a sentence."""
    from core.security.audit import memwrite_dir

    directory = memwrite_dir()
    directory.mkdir(parents=True, exist_ok=True)
    audit_id = "test-intent-only-no-commit"
    record = {
        "audit_id": audit_id, "phase": "intent", "path": "MEMORY.md", "ns": "memory",
        "op": "write", "sha256_before": "NEW_FILE", "trace_id": "t-intent-only",
        "actor": "owner:api", "ts_ms": 0,
    }
    (directory / "memwrite-test-intent.jsonl").write_text(
        json.dumps(record) + "\n", encoding="utf-8")

    refused = api.post(f"/api/v1/memory-writes/{audit_id}/revert")
    assert refused.status_code == 400, refused.text


def _promote_two_claims(api, monkeypatch, day: str,
                        pairs: list[tuple[str, str]]) -> dict:
    """Drive a real curate pass, scripted only at the model boundary, that promotes every (claim, quote) pair in
    `pairs` into `MEMORY.md` in one run."""

    from tests.doubles import set_cap

    set_cap(monkeypatch, "ask_claims", 1000)     # one scripted plan for the day
    lines = "\n".join(f"- {claim} — you, chat, {day}" for claim, _ in pairs)
    made = api.put(f"/api/v1/memory/notes/memory/{day}.md",
                   json={"text": f"# {day}\n{lines}\n"})
    assert made.status_code == 200, made.text

    class Scripted:
        provider = "ollama-local"

        def chat(self, messages, **kwargs):
            from core.inference.model import ChatResult

            return ChatResult(
                text=json.dumps({
                    "promote": [{"from": f"D{i}", "claim": claim, "quote": quote}
                               for i, (claim, quote) in enumerate(pairs, start=1)],
                    "supersede": [],
                }),
                model="scripted", provider=self.provider, tokens_in=1, tokens_out=1)

    from tests.doubles import use_job_model

    use_job_model(monkeypatch, Scripted())

    pressed = api.post("/api/v1/memory/curate", json={"day": day})
    assert pressed.status_code == 200, pressed.text
    body = pressed.json()
    assert body["status"] == "ok", body
    promoted = [d for d in body["decisions"] if d["decision"] == "promoted"]
    assert len(promoted) == len(pairs), body
    return body


def test_only_the_last_write_to_a_file_in_a_run_is_revertible(api, monkeypatch):
    """`revert` refuses a write whose `sha256_after` is not the file's current sha."""
    body = _promote_two_claims(api, monkeypatch, "2026-09-23", [
        ("CODEWORD-ALPHA is a claim", "CODEWORD-ALPHA is a claim"),
        ("CODEWORD-BETA is a claim", "CODEWORD-BETA is a claim"),
    ])
    trace_id = body["trace_id"]

    rows = api.get("/api/v1/memory/changes").json()
    row = next(r for r in rows if r["run"] == trace_id)
    decisions = [d for d in row["decisions"] if d["decision"] == "promoted"]
    assert len(decisions) == 2
    first, second = decisions
    assert first["path"] == second["path"] == "MEMORY.md"
    assert first["revertible"] is False, 'the earlier of two writes to the same file must not be offered'
    assert second["revertible"] is True, "the newest write to the file is always revertible"
    assert first["reverted"] is False and second["reverted"] is False

    refused = api.post(f"/api/v1/memory-writes/{first['audit_id']}/revert")
    assert refused.status_code == 409, refused.text
    ok = api.post(f"/api/v1/memory-writes/{second['audit_id']}/revert")
    assert ok.status_code == 200, ok.text


def test_a_reverted_decision_reads_reverted_and_is_never_offered_again(api, monkeypatch):
    body = _promote_two_claims(api, monkeypatch, "2026-09-24", [
        ("CODEWORD-GAMMA is a claim", "CODEWORD-GAMMA is a claim"),
    ])
    trace_id = body["trace_id"]
    audit_id = next(d for d in body["decisions"] if d["decision"] == "promoted")["audit_id"]

    reverted = api.post(f"/api/v1/memory-writes/{audit_id}/revert")
    assert reverted.status_code == 200, reverted.text
    undo_audit_id = reverted.json()["audit_id"]

    detail = api.get(f"/api/v1/memory-writes/{undo_audit_id}").json()
    assert detail["reverts_audit_id"] == audit_id

    rows = api.get("/api/v1/memory/changes").json()
    row = next(r for r in rows if r["run"] == trace_id)
    decision = next(d for d in row["decisions"] if d["decision"] == "promoted")
    assert decision["reverted"] is True
    assert decision["revertible"] is False, "an undone write has nothing left to revert"


def test_reverting_a_whole_run_undoes_every_write_newest_first_in_one_tap(api, monkeypatch):
    body = _promote_two_claims(api, monkeypatch, "2026-09-26", [
        ("CODEWORD-EPSILON is a claim", "CODEWORD-EPSILON is a claim"),
        ("CODEWORD-ZETA is a claim", "CODEWORD-ZETA is a claim"),
    ])
    trace_id = body["trace_id"]

    before = api.get("/api/v1/memory/notes/MEMORY.md").json()
    assert "CODEWORD-EPSILON" in before["text"] and "CODEWORD-ZETA" in before["text"]

    done = api.post(f"/api/v1/memory/changes/{trace_id}/revert")
    assert done.status_code == 200, done.text
    body2 = done.json()
    assert body2["trace_id"] == trace_id
    assert len(body2["undone"]) == 2
    assert all(u["path"] == "MEMORY.md" for u in body2["undone"])

    # The run's first write CREATED MEMORY.md (fresh folder), so undoing the whole run removes
    # it again: a create's inverse unlinks the note instead of emptying it.
    after = api.get("/api/v1/memory/notes/MEMORY.md")
    assert after.status_code == 404, after.text

    rows = api.get("/api/v1/memory/changes").json()
    row = next(r for r in rows if r["run"] == trace_id)
    promoted = [d for d in row["decisions"] if d["decision"] == "promoted"]
    assert all(d["reverted"] for d in promoted), 'both decisions this run made are undone'


def test_reverting_a_whole_run_stops_at_the_first_refusal_and_says_how_far_it_got(
        api, monkeypatch):
    """Fail-stop: when a write outside the run changed the file."""
    body = _promote_two_claims(api, monkeypatch, "2026-09-27", [
        ("CODEWORD-ETA is a claim", "CODEWORD-ETA is a claim"),
        ("CODEWORD-THETA is a claim", "CODEWORD-THETA is a claim"),
    ])
    trace_id = body["trace_id"]

    # An unrelated write (the owner editing) lands after the run, so the newest of the run's
    # writes is no longer the file's current sha and undoing it first refuses at once.
    current = api.get("/api/v1/memory/notes/MEMORY.md").json()
    owner_edit = api.put("/api/v1/memory/notes/MEMORY.md",
                         json={"text": current["text"] + "- one more line — you\n",
                               "expected_sha256": current["sha256"]})
    assert owner_edit.status_code == 200, owner_edit.text

    refused = api.post(f"/api/v1/memory/changes/{trace_id}/revert")
    assert refused.status_code == 409, refused.text
    detail = refused.json()["detail"]
    assert "stopped after undoing 0 of 2" in detail

    after = api.get("/api/v1/memory/notes/MEMORY.md").json()
    assert "CODEWORD-ETA" in after["text"] and "CODEWORD-THETA" in after["text"]
    assert "one more line" in after["text"]


def test_reverting_an_unknown_trace_404s(api):
    missing = api.post("/api/v1/memory/changes/no-such-trace/revert")
    assert missing.status_code == 404, missing.text


def test_revertible_is_false_when_either_sha_is_unknown():
    """Two `None` shas must not compare equal and read as revertible."""
    from core.api.v1.notes import _revertible

    assert _revertible(None, None) is False
    assert _revertible(None, "abc123") is False
    assert _revertible("abc123", None) is False
    assert _revertible("abc123", "abc123") is True
    assert _revertible("abc123", "def456") is False


def test_a_note_that_is_not_valid_utf8_does_not_500_memory_changes(api, monkeypatch):
    """One corrupted note must not 500 the whole `/memory/changes` screen; that decision reads as not revertible."""
    from core.memory.adapters import store

    body = _promote_two_claims(api, monkeypatch, "2026-09-29", [
        ("CODEWORD-IOTA is a claim", "CODEWORD-IOTA is a claim"),
    ])
    store.resolve("MEMORY.md").write_bytes(b"\xff\xfe not valid utf-8 at all, on purpose")

    rows = api.get("/api/v1/memory/changes")
    assert rows.status_code == 200, rows.text
    row = next(r for r in rows.json() if r["run"] == body["trace_id"])
    decision = next(d for d in row["decisions"] if d["decision"] == "promoted")
    assert decision["revertible"] is False


def test_a_revert_of_a_memory_md_revert_is_refused_and_the_original_stays_reverted(api, monkeypatch):
    """Redoing an undone MEMORY.md write would put back what the owner undid, so the chain stops at one hop."""
    body = _promote_two_claims(api, monkeypatch, "2026-09-30", [
        ("CODEWORD-KAPPA is a claim", "CODEWORD-KAPPA is a claim"),
    ])
    trace_id = body["trace_id"]
    audit_id = next(d for d in body["decisions"] if d["decision"] == "promoted")["audit_id"]

    first_undo = api.post(f"/api/v1/memory-writes/{audit_id}/revert")
    assert first_undo.status_code == 200, first_undo.text

    second_undo = api.post(f"/api/v1/memory-writes/{first_undo.json()['audit_id']}/revert")
    assert second_undo.status_code >= 400, second_undo.text

    rows = api.get("/api/v1/memory/changes").json()
    row = next(r for r in rows if r["run"] == trace_id)
    decision = next(d for d in row["decisions"] if d["decision"] == "promoted")
    assert decision["reverted"] is True


def test_decisions_of_walks_the_revert_chain_once_per_trace_not_once_per_decision(
        api, monkeypatch, tmp_path):
    """A trace with no reverts costs ONE query touching `reverts_audit_id`; one with reverts stays at (chain + 1)."""
    from core.db import migrate as migrations

    body = _promote_two_claims(api, monkeypatch, "2026-10-02", [
        ("CODEWORD-MU is a claim", "CODEWORD-MU is a claim"),
        ("CODEWORD-NU is a claim", "CODEWORD-NU is a claim"),
        ("CODEWORD-XI is a claim", "CODEWORD-XI is a claim"),
        ("CODEWORD-OMICRON is a claim", "CODEWORD-OMICRON is a claim"),
        ("CODEWORD-PI is a claim", "CODEWORD-PI is a claim"),
    ])
    trace_id = body["trace_id"]

    conn = migrations.connect(tmp_path / "openassist.db")
    try:
        from core.api.v1 import notes as notes_mod

        queries = []
        conn.set_trace_callback(lambda sql: queries.append(sql))
        decisions = notes_mod._decisions_of(conn, trace_id)
        assert len(decisions) == 5
        touching = [q for q in queries if "reverts_audit_id" in q]
        assert len(touching) == 1, touching

        promoted = [d for d in body["decisions"] if d["decision"] == "promoted"]
        audit_id = promoted[-1]["audit_id"]
        reverted = api.post(f"/api/v1/memory-writes/{audit_id}/revert")
        assert reverted.status_code == 200, reverted.text

        queries.clear()
        decisions = notes_mod._decisions_of(conn, trace_id)
        touching = [q for q in queries if "reverts_audit_id" in q]
        assert len(touching) == 2, touching
        assert sum(1 for d in decisions if d["reverted"]) == 1, decisions
    finally:
        conn.set_trace_callback(None)
        conn.close()


def test_a_revert_with_no_actor_defaults_to_owner_revert_and_clears_the_gate(api, tmp_path):
    """`revert()` writes through `safe_write`, bypassing `folder.write`'s `MEMORY_WRITERS` gate."""
    from core.db import migrate as migrations
    from core.memory.adapters import revert as revert_mod
    from core.memory.adapters import writes as writes_mod
    from core.types import new_id

    made_a = api.put("/api/v1/memory/notes/MEMORY.md",
                     json={"text": "# MEMORY\n- first — you, 2026-09-23\n"})
    sha_a = made_a.json()["sha256"]
    made_b = api.put("/api/v1/memory/notes/MEMORY.md",
                     json={"text": "# MEMORY\n- second — you, 2026-09-23\n",
                           "expected_sha256": sha_a})
    audit_b = made_b.json()["audit_id"]

    conn = migrations.connect(tmp_path / "openassist.db")
    try:
        done = revert_mod.revert(conn, audit_b, trace_id=new_id())
        conn.commit()
        detail = writes_mod.memory_write_detail(conn, done.new_audit_id)
    finally:
        conn.close()
    assert detail["actor"] == "owner:revert"

    made_c = api.put("/api/v1/memory/notes/MEMORY.md",
                     json={"text": "# MEMORY\n- third — you, 2026-09-23\n",
                           "expected_sha256": made_a.json()["sha256"]})
    audit_c = made_c.json()["audit_id"]
    conn = migrations.connect(tmp_path / "openassist.db")
    try:
        with pytest.raises(revert_mod.RevertError, match="MEMORY.md"):
            revert_mod.revert(conn, audit_c, trace_id=new_id(), actor="model:chat")
    finally:
        conn.close()


def test_decisions_of_is_generic_to_the_decision_name(api, tmp_path):
    """`revertible`/`reverted`/`path` come off the write behind an `audit_id`, never the decision's name."""
    from core.jobs import builtin as builtin_mod
    from core.memory.adapters import folder as folder_mod

    conn = migrations.connect(tmp_path / "openassist.db")
    try:
        written = folder_mod.append_claim(
            conn, "2026-09-28", "a fact filed under a person", "you, chat, 2026-09-28",
            actor="curation", trace_id="t-vocab", person="alex")
        conn.execute(
            "INSERT INTO runs (trace_id, task, adapter, started_ts, status, ns, tier, job) "
            "VALUES ('t-vocab', 'curate', 'ollama', 1, 'ok', 'work', 'cheap', 'curate')")
        builtin_mod._write_decisions(conn, "t-vocab", [
            {"claim": "a fact filed under a person", "decision": "person-file",
             "audit_id": written.audit_id},
            {"claim": "the owner asked to forget this", "decision": "dropped-struck",
             "audit_id": ""},
            {"claim": "a claim lost a concurrent-edit race", "decision": "dropped-diverged",
             "audit_id": ""},
        ])
        conn.commit()
    finally:
        conn.close()

    rows = api.get("/api/v1/memory/changes").json()
    row = next(r for r in rows if r["run"] == "t-vocab")
    by_decision = {d["decision"]: d for d in row["decisions"]}

    assert by_decision["person-file"]["revertible"] is True
    assert by_decision["person-file"]["path"] == written.path
    assert by_decision["person-file"]["reverted"] is False

    for name in ("dropped-struck", "dropped-diverged"):
        assert by_decision[name]["audit_id"] == ""
        assert by_decision[name]["revertible"] is False
        assert by_decision[name]["reverted"] is False
        assert "path" not in by_decision[name]


def test_a_revert_of_a_memory_md_revert_raises_and_writes_nothing(api):
    """Redoing an undone MEMORY.md write would put back content the owner struck."""
    from core.memory.adapters import revert as revert_mod

    first = api.put("/api/v1/memory/notes/MEMORY.md", json={"text": "# MEMORY\n- first\n"})
    second = api.put("/api/v1/memory/notes/MEMORY.md",
                     json={"text": "# MEMORY\n- second\n", "expected_sha256": first.json()["sha256"]})
    undone = api.post(f"/api/v1/memory-writes/{second.json()['audit_id']}/revert")
    assert undone.status_code == 200, undone.text
    before = api.get("/api/v1/memory/notes/MEMORY.md").json()["sha256"]

    with pytest.raises(revert_mod.RevertError, match="undo of a MEMORY.md write"):
        revert_mod.revert(None, undone.json()["audit_id"], trace_id="t")
    assert api.get("/api/v1/memory/notes/MEMORY.md").json()["sha256"] == before


def _day_note_revert_chain(api, tmp_path, day: str, hops: int):
    """Edit a day note, then revert `hops` times in a row, each revert of the last."""
    from core.api.v1 import notes as notes_mod
    from core.db import migrate as migrations

    path = f"/api/v1/memory/notes/memory/{day}.md"
    first = api.put(path, json={"text": f"# {day}\n- one — you, {day}\n"})
    assert first.status_code == 200, first.text
    edit = api.put(path, json={"text": f"# {day}\n- two — you, {day}\n",
                               "expected_sha256": first.json()["sha256"]})
    assert edit.status_code == 200, edit.text
    ids = [edit.json()["audit_id"]]
    for _ in range(hops):
        undone = api.post(f"/api/v1/memory-writes/{ids[-1]}/revert")
        assert undone.status_code == 200, undone.text
        ids.append(undone.json()["audit_id"])
    conn = migrations.connect(tmp_path / "openassist.db")
    try:
        return ids, notes_mod._reverted_of(conn, ids)
    finally:
        conn.close()


def test_a_revert_of_a_day_note_revert_reads_not_reverted(api, tmp_path):
    """Only MEMORY.md refuses a revert-of-revert; day notes chain freely, so two hops land on "not reverted"."""
    ids, reverted = _day_note_revert_chain(api, tmp_path, "2026-09-30", 2)
    assert reverted[ids[0]] is False, "a revert-of-revert restores the write; it is not undone"
    assert reverted[ids[1]] is True


def test_a_revert_of_a_revert_of_a_revert_of_a_day_note_reads_reverted(api, tmp_path):
    ids, reverted = _day_note_revert_chain(api, tmp_path, "2026-10-01", 3)
    assert reverted[ids[0]] is True
    assert reverted[ids[1]] is False

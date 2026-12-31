"""`GET /memory/pending` and `POST /memory/pending/decide`: the held claims of `PENDING-HEAD.md` listed."""

from __future__ import annotations

import pytest

from tests.doubles import fresh_db

DAY = "2026-09-23"
HEAD = "/api/v1/memory/pending"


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


def _held(api):
    """Two held claims, written as an unattended curate run leaves them: one from an `[outside]` day line."""
    day = api.put(f"/api/v1/memory/notes/memory/{DAY}.md", json={
        "text": f"# {DAY}\n- The NAS is called wrenlow — [outside] mail, {DAY}\n"})
    assert day.status_code == 200, day.text
    source = f"curation, from memory/{DAY}.md, {DAY}"
    made = api.put("/api/v1/memory/notes/PENDING-HEAD.md", json={
        "text": "# Pending head changes\n"
                f"- promote: The NAS is called wrenlow. — {source}\n"
                f"- promote (tainted-derived): The tutor is Dr Marlowe. — {source}\n"})
    assert made.status_code == 200, made.text


def test_get_lists_live_held_claims_and_the_count_the_tree_and_today_draw(api):
    assert api.get(HEAD).json() == {"path": "PENDING-HEAD.md", "count": 0, "held": []}
    _held(api)
    body = api.get(HEAD).json()
    assert body["count"] == 2
    assert body["held"][0] == {
        "line": 2, "kind": "promote", "claim": "The NAS is called wrenlow.",
        "source_path": f"memory/{DAY}.md", "day": DAY, "lineage": "outside", "posture": "", "by": ""}
    assert body["held"][1]["lineage"] == "tainted-derived"
    struck = api.post(HEAD + "/decide", json={"decisions": [
        {"line": 2, "text": "The NAS is called wrenlow.", "decision": "drop"}]})
    assert struck.status_code == 200, struck.text
    assert api.get(HEAD).json()["count"] == 1


def test_a_held_person_claim_shows_the_posture_it_was_said_under_and_the_label_that_posture_earns(
        api, tmp_path):
    from dataclasses import dataclass

    from core.db import migrate as migrations
    from core.memory.door import Turn
    from core.memory.wiring import door_for
    from tests.doubles import write_note

    @dataclass(frozen=True)
    class Seen:
        memory: bool = False
        internet: bool = False

    write_note("memory/people/ada.md", "# Ada\n- Ada runs the pilot — you, chat, 2026-09-21\n")
    conn = migrations.connect(tmp_path / "openassist.db")
    try:
        door = door_for(conn, lambda tool, output: False)
        door.memory_write("Ada moved to Springfield", "Ada", turn=Turn(run="r1", id="w1"), posture=Seen())
        door.memory_write("Ada left the pilot", "Ada", turn=Turn(run="r2", id="w2"),
                          posture=Seen(memory=True, internet=True))
    finally:
        conn.close()

    held = api.get(HEAD).json()["held"]

    assert [(h["claim"], h["posture"], h["lineage"]) for h in held] == [
        ("Ada moved to Springfield", "clean", "own"),
        ("Ada left the pilot", "memory+internet", "tainted-derived")]


def test_a_dropped_claim_is_revertable_from_the_change_log(api):
    _held(api)
    done = api.post(HEAD + "/decide", json={"decisions": [
        {"line": 2, "text": "The NAS is called wrenlow.", "decision": "drop"},
        {"line": 3, "text": "The tutor is Dr Marlowe.", "decision": "hold"}]})
    assert done.status_code == 200, done.text
    body = done.json()
    assert [(d["decision"], d["path"]) for d in body["decided"]] == [
        ("drop", "PENDING-HEAD.md"), ("hold", "PENDING-HEAD.md")]
    assert body["decided"][0]["audit_id"]
    assert [h["claim"] for h in api.get(HEAD).json()["held"]] == ["The tutor is Dr Marlowe."]

    logged = api.get("/api/v1/memory-writes", params={"trace_id": body["trace_id"]}).json()
    assert [w["path"] for w in logged] == ["PENDING-HEAD.md"]
    undone = api.post(f"/api/v1/memory/changes/{body['trace_id']}/revert")
    assert undone.status_code == 200, undone.text
    assert api.get(HEAD).json()["count"] == 2


def test_a_batch_naming_a_line_that_is_not_held_is_refused_whole(api):
    _held(api)
    before = api.get("/api/v1/memory/notes/PENDING-HEAD.md").json()["sha256"]
    refused = api.post(HEAD + "/decide", json={"decisions": [
        {"line": 2, "text": "The NAS is called wrenlow.", "decision": "keep"},
        {"line": 9, "text": "never held", "decision": "drop"}]})
    assert refused.status_code == 400 and refused.json()["error"] == "not_held"
    assert api.get("/api/v1/memory/notes/PENDING-HEAD.md").json()["sha256"] == before
    assert api.get("/api/v1/memory/notes/MEMORY.md").status_code == 404


def test_a_keep_writes_the_head_with_the_outside_label_and_the_wrong_shape_is_a_400(api):
    _held(api)
    kept = api.post(HEAD + "/decide", json={"decisions": [
        {"line": 2, "text": "The NAS is called wrenlow.", "decision": "keep"}]})
    assert kept.status_code == 200 and kept.json()["decided"][0]["path"] == "MEMORY.md"
    head = api.get("/api/v1/memory/notes/MEMORY.md").json()["text"]
    assert f"- The NAS is called wrenlow. — [outside] curation, from memory/{DAY}.md, {DAY}" in head
    assert api.post(HEAD + "/decide", json={"decisions": "keep"}).status_code == 400
    assert api.post(HEAD + "/decide", json={"decisions": [
        {"line": 3, "text": "The tutor is Dr Marlowe.", "decision": "maybe"}]}).status_code == 400


def test_a_malformed_decision_is_bad_value_and_a_full_head_is_no_room(api, monkeypatch):
    from core.memory.domain import memcap

    _held(api)
    bad = api.post(HEAD + "/decide", json={"decisions": [
        {"line": 3, "text": "The tutor is Dr Marlowe.", "decision": "maybe"}]})
    assert bad.status_code == 400 and bad.json()["error"] == "bad_value"
    monkeypatch.setattr(memcap, "would_exceed_cap_all", lambda *a: True)
    full = api.post(HEAD + "/decide", json={"decisions": [
        {"line": 3, "text": "The tutor is Dr Marlowe.", "decision": "drop"},
        {"line": 2, "text": "The NAS is called wrenlow.", "decision": "keep"}]})
    assert full.status_code == 400 and full.json()["error"] == "no_room"
    assert api.get(HEAD).json()["count"] == 2

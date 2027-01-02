"""`GET /api/v1/sessions/{id}/trace`, driven over the wire like its sibling `get_session`."""

from __future__ import annotations

from core.sessions import store as sessions_mod


def test_the_route_serves_the_read(wired):
    client, conn = wired
    session = sessions_mod.create(conn, ns="work")
    sessions_mod.append(conn, session.id, "user", "what happened?")

    got = client.get(f"/api/v1/sessions/{session.id}/trace")

    assert got.status_code == 200
    body = got.json()
    assert body["session_id"] == session.id and body["truncated"] is False
    assert [t["asked"]["content"] for t in body["turns"]] == ["what happened?"]
    assert body["totals"]["turns"] == 1 and body["ledger"]["runs"] == 0


def test_an_unknown_session_is_a_404_in_get_sessions_words(wired):
    client, _ = wired
    traced = client.get("/api/v1/sessions/nope/trace")
    plain = client.get("/api/v1/sessions/nope")
    assert traced.status_code == plain.status_code == 404
    assert traced.json() == plain.json()

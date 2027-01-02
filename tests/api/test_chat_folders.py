"""The Chats pane's folders over the API: make (idempotent on the name), list with counts, rename, remove (the conversations stay), file."""

from __future__ import annotations

import pytest

from core.sessions import store as sessions_mod


def _said(conn, title):
    session = sessions_mod.create(conn, title=title).id
    sessions_mod.append(conn, session, "user", "hello")
    conn.commit()
    return session


def test_making_a_folder_twice_by_name_is_the_same_folder_and_it_is_listed_with_its_count(wired):
    client, conn = wired
    first = client.post("/api/v1/chat-folders", json={"name": "Home"})
    again = client.post("/api/v1/chat-folders", json={"name": "home"})
    assert first.status_code == 201 and again.json()["id"] == first.json()["id"]
    session = _said(conn, "library")
    client.patch(f"/api/v1/sessions/{session}", json={"folder_id": first.json()["id"]})

    listed = client.get("/api/v1/chat-folders").json()

    assert [(f["name"], f["conversations"]) for f in listed] == [("Home", 1)]


@pytest.mark.parametrize("body", [{}, {"name": ""}, {"name": "  "}, {"name": 3}])
def test_a_folder_needs_a_name(wired, body):
    client, _ = wired
    assert client.post("/api/v1/chat-folders", json=body).status_code == 422


def test_a_folder_is_renamed_and_removing_it_leaves_its_conversations_unfiled(wired):
    client, conn = wired
    folder = client.post("/api/v1/chat-folders", json={"name": "Projects"}).json()["id"]
    session = _said(conn, "draft")
    client.patch(f"/api/v1/sessions/{session}", json={"folder_id": folder})

    assert client.patch(f"/api/v1/chat-folders/{folder}", json={"name": "Project search"}).json()["name"] == "Project search"
    assert client.patch("/api/v1/chat-folders/999", json={"name": "x"}).status_code == 404
    assert client.delete(f"/api/v1/chat-folders/{folder}").json() == {"deleted": True}
    assert client.get(f"/api/v1/sessions/{session}").json()["folder_id"] is None
    assert client.get("/api/v1/chat-folders").json() == []


def test_a_folders_name_is_one_line_of_at_most_sixty_characters_and_a_longer_one_is_refused_in_words(wired):
    client, _ = wired
    sixty = client.post("/api/v1/chat-folders", json={"name": "x" * 60})
    assert sixty.status_code == 201 and sixty.json()["name"] == "x" * 60
    long = client.post("/api/v1/chat-folders", json={"name": "x" * 61})
    assert long.status_code == 422 and "at most 60 characters" in long.json()["detail"]
    assert [f["name"] for f in client.get("/api/v1/chat-folders").json()] == ["x" * 60], "the long one made nothing"
    squeezed = client.post("/api/v1/chat-folders", json={"name": "  Report \x00 2025\n notes "}).json()
    assert squeezed["name"] == "Report 2025 notes"


def test_renaming_onto_another_folders_name_is_a_409_and_leaves_both_as_they_were(wired):
    client, _ = wired
    one = client.post("/api/v1/chat-folders", json={"name": "Home"}).json()["id"]
    two = client.post("/api/v1/chat-folders", json={"name": "Work"}).json()["id"]
    refused = client.patch(f"/api/v1/chat-folders/{two}", json={"name": "HOME"})
    assert refused.status_code == 409 and refused.json()["error"] == "name_taken" and "already called HOME" in refused.json()["detail"]
    assert [f["name"] for f in client.get("/api/v1/chat-folders").json()] == ["Home", "Work"]
    assert client.patch(f"/api/v1/chat-folders/{one}", json={"name": "home"}).json()["name"] == "home", "a folder may change its own case"
    assert client.patch(f"/api/v1/chat-folders/{two}", json={"name": "y" * 61}).status_code == 422

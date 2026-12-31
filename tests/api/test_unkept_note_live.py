"""The note under an answer that says it kept something and kept nothing is in the `done` frame, so the open chat shows it without a reload (#115)."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.memory.app import saidsaved
from tests.doubles import ReplayClient, fresh_db, use_scripted_model

TOKEN = "unkept-note-token"


@pytest.fixture()
def wired(tmp_path, monkeypatch, threads_end_with_the_test):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    conn = fresh_db(tmp_path / "openassist.db")
    client = TestClient(create_app(tmp_path / "openassist.db"))
    client.headers.update({"Authorization": f"Bearer {TOKEN}"})
    yield client, conn
    conn.close()


def _turn(client, said: str) -> tuple[dict, str, dict]:
    """The `done` frame of a turn, the delta text it streamed, and the answer's row as a reload reads it."""
    made = client.post("/api/v1/sessions", json={}).json()
    with client.stream("POST", f"/api/v1/sessions/{made['id']}/chat", json={"content": said}) as response:
        frames = "".join(response.iter_text())
    done = json.loads(frames.split("event: done\ndata: ")[1].split("\n")[0])
    streamed = "".join(json.loads(part.split("\n")[0]).get("text", "") for part in frames.split("event: delta\ndata: ")[1:])
    row = [m for m in client.get(f"/api/v1/sessions/{made['id']}").json()["messages"] if m["role"] == "assistant"][-1]
    return done, streamed, row


def test_the_done_frame_carries_the_note_a_reload_shows_when_an_answer_says_it_noted_and_nothing_was_kept(wired, monkeypatch):
    client, _conn = wired
    answer = "I've noted that you are allergic to penicillin."
    use_scripted_model(monkeypatch, lambda: ReplayClient([{"text": answer}]))
    done, streamed, row = _turn(client, "I am allergic to penicillin, so mind that when you suggest anything.")
    assert row["content"] == f"{answer}\n\n{saidsaved.NOTE}", "the store keeps the note"
    assert saidsaved.NOTE not in streamed, "the stream is the model's own words: only the frame at its end can carry the store's line"
    assert done["status"] == "ok" and done["output"] == row["content"], "and the frame the open chat ends on says the same, with no reload"


def test_an_answer_that_claims_nothing_is_the_frame_as_it_always_was(wired, monkeypatch):
    client, _conn = wired
    use_scripted_model(monkeypatch, lambda: ReplayClient([{"text": "Four."}]))
    done, _streamed, row = _turn(client, "What is two plus two?")
    assert row["content"] == "Four." and done["output"] == "Four." and saidsaved.NOTE not in done["output"]

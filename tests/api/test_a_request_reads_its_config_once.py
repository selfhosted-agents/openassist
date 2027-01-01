"""One API request opens a bounded number of files: each config file once, not once per call.

The request that made a conversation and the one that read it back used to open about 250 files between them (the model cache ninety times).
`core.util.jsonstate` reads those files through a cache keyed on stat; this ceiling keeps a new reader from walking back to that.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.settings import store as settings_mod
from core.util import jsonstate
from tests.doubles import fresh_db
from tests.opens import aged, assert_under, counting_opens

TOKEN = "opens-test-token"

#: The most files one request may open, the files a route's first touch of the data directory opens included.
REQUEST_CEILING = 40
#: The most times any one config file may be opened by one request: the model cache was opened ninety-one times by three.
PER_FILE_CEILING = 2


@pytest.fixture()
def instance(tmp_path, monkeypatch):
    """A running console as it is a minute after its owner last changed a setting: the files a setting writes are old."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    conn = fresh_db(tmp_path / "openassist.db")
    client = TestClient(create_app(tmp_path / "openassist.db"))
    client.headers.update({"Authorization": f"Bearer {TOKEN}"})
    settings_mod.set_value(conn, "chat.mode", "plan")
    conn.commit()
    first = client.post("/api/v1/sessions", json={"mode": "auto"}).json()
    aged(monkeypatch)
    jsonstate.forget_all()
    yield client, first["id"]
    conn.close()


def test_a_request_that_makes_a_conversation_stays_under_the_ceiling(instance):
    client, _ = instance
    with counting_opens() as opened:
        made = client.post("/api/v1/sessions", json={})
    assert made.status_code == 201 and made.json()["mode"] == "plan"
    assert_under(opened, total=REQUEST_CEILING, per_file=PER_FILE_CEILING)


def test_a_request_that_reads_a_conversation_back_stays_under_the_ceiling(instance):
    client, session_id = instance
    with counting_opens() as opened:
        got = client.get(f"/api/v1/sessions/{session_id}")
        listed = client.get("/api/v1/sessions")
    assert got.json()["mode"] == "auto" and listed.json()[0]["mode"] in ("auto", "plan")
    assert_under(opened, total=REQUEST_CEILING, per_file=PER_FILE_CEILING)

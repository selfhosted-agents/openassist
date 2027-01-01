"""Hermetic by construction, as the root guards are, for the one service the console's pages now ask."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from tests.doubles import fresh_db

TOKEN = "api-test-token-not-a-real-secret"


@pytest.fixture(autouse=True)
def _the_console_never_reaches_a_live_rooms_broker(monkeypatch):
    """A plugin's page asks the rooms broker why its last start was refused."""
    monkeypatch.setenv("OPENASSIST_ROOMS_URL", "http://127.0.0.1:1")


@pytest.fixture
def wired(tmp_path, monkeypatch):
    """`(client, conn)`: the console signed in as the owner, and a connection to the database it serves."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    conn = fresh_db(tmp_path / "openassist.db")
    client = TestClient(create_app(tmp_path / "openassist.db"))
    client.headers.update({"Authorization": f"Bearer {TOKEN}"})
    yield client, conn
    conn.close()


@pytest.fixture
def api(tmp_path, monkeypatch):
    """The console signed in as the owner, on this test's own database and memory folder, with the scheduler named as on."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    monkeypatch.setenv("OPENASSIST_SCHEDULER", "1")
    db = tmp_path / "openassist.db"
    fresh_db(db).close()
    client = TestClient(create_app(db))
    client.headers.update({"Authorization": f"Bearer {TOKEN}"})
    return client

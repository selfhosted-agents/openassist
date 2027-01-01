"""The in-process hostd most of these tests drive, and the two bearers it knows. A file whose hostd differs defines its own `client`."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.security import vault
from hostd import server

TOKEN = "hostd-test-token-not-a-real-secret"
ENGINE_TOKEN = "hostd-test-engine-token-not-a-real-secret"


@pytest.fixture
def client(tmp_path, monkeypatch):
    """A real hostd on this test's own vault and audit folder. A request carries only the bearer its test gives it."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.delenv("OPENASSIST_VAULT_PASSPHRASE", raising=False)
    vault.named("", "", "")
    yield TestClient(server.create_app(token=TOKEN, engine_token=ENGINE_TOKEN), raise_server_exceptions=False)
    vault.named("", "", "")


def auth(token: str = TOKEN) -> dict:
    return {"Authorization": f"Bearer {token}"}

"""What several security tests stand on. A file that needs something else defines its own."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.security import vault_audit
from tests.doubles import fresh_db

TOKEN = "security-test-token-not-a-real-secret"


@pytest.fixture
def wired(tmp_path, monkeypatch):
    """`(client, conn)`: the console, which the test signs in to itself, and a connection to the database it serves."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    client = TestClient(create_app(db_path))
    yield client, conn
    conn.close()


@pytest.fixture
def _trail_dir(tmp_path, monkeypatch):
    """The vault's audit trail in a folder of the test's own; the vault audit files ask for it with `usefixtures`."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.delenv("OPENASSIST_VAULT_AUDIT_DIR", raising=False)
    vault_audit.named("", "", "")
    yield
    vault_audit.named("", "", "")

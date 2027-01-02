"""`ntfy.topic` is bound to the routing overlay on the policy volume; each test gets its own."""

import pytest

from tests.doubles import fresh_db


@pytest.fixture(autouse=True)
def _own_routing_overlay(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(tmp_path / "routing-overlay.json"))


@pytest.fixture
def conn(tmp_path, monkeypatch):
    """A database, an audit folder and a vault trail of the test's own."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.setenv("OPENASSIST_VAULT_AUDIT_DIR", str(tmp_path / "vault"))
    db = fresh_db(tmp_path / "t.db")
    yield db
    db.close()

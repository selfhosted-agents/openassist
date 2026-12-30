"""`POST /api/v1/vault` carries one typed entry to hostd and hostd's answer back; core stores and keeps nothing."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.clients import hostd as hostd_mod
from core.security import vault
from tests.doubles import fresh_db

TOKEN = "vault-write-api-test-token"
SECRET = "sk-A-VALUE-THAT-MUST-NEVER-COME-BACK-TO-THE-PAGE"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    (tmp_path / "audit").mkdir()
    conn = fresh_db(tmp_path / "openassist.db")
    conn.close()
    return TestClient(create_app(tmp_path / "openassist.db"))


def _post(client, **body):
    return client.post("/api/v1/vault", headers={"Authorization": f"Bearer {TOKEN}"}, json=body)


def test_the_relay_stores_through_hostd_and_the_value_appears_in_no_answer_or_log(client, credentials_process, caplog):
    caplog.set_level("DEBUG")
    stored = _post(client, kind="secret", name="payroll", secret=SECRET)
    key = _post(client, kind="api_key", name="custom", secret=SECRET)

    assert stored.status_code == 200 and stored.json()["id"] == "secret:payroll", stored.text
    assert key.status_code == 200 and key.json()["id"] == "api_key:custom", key.text
    listed = client.get("/api/v1/vault", headers={"Authorization": f"Bearer {TOKEN}"})
    assert {e["id"] for e in listed.json()["entries"]} >= {"secret:payroll", "api_key:custom"}
    assert SECRET not in stored.text + key.text + listed.text + caplog.text


def test_hostds_refusal_reaches_the_page_with_its_reason_and_an_unreachable_vault_is_a_503(client, credentials_process, monkeypatch):
    refused = _post(client, kind="oauth_token", name="gmail", secret=SECRET)
    assert refused.status_code == 400 and "sign in" in refused.text and SECRET not in refused.text
    assert vault.LocalEncryptedStore().list("connectors") == ()

    def nobody_home(*_a, **_k):
        raise hostd_mod.HostdUnavailable("connection refused")
    monkeypatch.setattr(hostd_mod, "fetch_json", nobody_home)
    down = _post(client, kind="secret", name="payroll", secret=SECRET)
    assert down.status_code == 503 and "hostd_unreachable" in down.text and SECRET not in down.text


def test_an_api_key_for_a_slug_not_in_the_catalog_is_404(client, credentials_process):
    assert _post(client, kind="api_key", name="not-a-provider", secret=SECRET).status_code == 404
    assert vault.LocalEncryptedStore().list("providers") == ()
    assert _post(client, kind="api_key", name="custom", secret=SECRET).status_code == 200, "control"

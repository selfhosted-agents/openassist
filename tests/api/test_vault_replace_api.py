"""`PUT /api/v1/vault/{kind}/{name}` and `DELETE /api/v1/vault/{kind}/{name}` carry the owner's replace and
forget to hostd and hostd's answer back."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.clients import hostd as hostd_mod
from core.security import vault
from hostd.secrets import ROOM_SECRET_MOUNT
from tests.doubles import fresh_db

TOKEN = "vault-replace-api-test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
FIRST = "first-VALUE-THAT-MUST-NEVER-COME-BACK-TO-THE-PAGE"
SECOND = "second-VALUE-THAT-MUST-NEVER-COME-BACK-TO-THE-PAGE"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    (tmp_path / "audit").mkdir()
    fresh_db(tmp_path / "openassist.db").close()
    return TestClient(create_app(tmp_path / "openassist.db"))


def put(client, kind: str, name: str, **body):
    return client.put(f"/api/v1/vault/{kind}/{name}", headers=AUTH, json=body)


def test_a_typed_secret_is_replaced_and_forgotten_through_hostd_and_the_value_is_in_no_answer_or_log(client, credentials_process, caplog):
    caplog.set_level("DEBUG")
    first = put(client, "secret", "widgets-token", value=FIRST)
    second = put(client, "secret", "widgets-token", value=SECOND)
    listed = client.get("/api/v1/vault", headers=AUTH)
    gone = client.delete("/api/v1/vault/secret/widgets-token", headers=AUTH)
    after = client.get("/api/v1/vault", headers=AUTH)

    assert first.status_code == second.status_code == 200, (first.text, second.text)
    assert first.json()["held"] is True and (first.json()["version"], second.json()["version"]) == (1, 2)
    assert next(e for e in listed.json()["entries"] if e["id"] == "secret:widgets-token")["state"] == "held"
    assert gone.status_code == 200 and gone.json()["forgotten"] is True and gone.json()["held"] is False
    assert next(e for e in after.json()["entries"] if e["id"] == "secret:widgets-token")["state"] == "revoked"
    assert vault.LocalEncryptedStore().get(ROOM_SECRET_MOUNT, "widgets-token") is None
    assert not any(v in text for v in (FIRST, SECOND) for text in (first.text, second.text, listed.text, gone.text, after.text, caplog.text))


def test_the_console_sends_hostd_the_value_once_and_writes_it_nowhere(client, monkeypatch, tmp_path):
    sent: list[tuple[str, str, dict | None]] = []
    monkeypatch.setattr(hostd_mod, "fetch_json", lambda path, *, method="GET", body=None, **_k: sent.append((method, path, body)) or {"held": True})

    reply = put(client, "secret", "widgets-token", value=FIRST)
    forgot = client.delete("/api/v1/vault/secret/widgets-token", headers=AUTH)

    assert (reply.status_code, forgot.status_code) == (200, 200)
    assert sent == [("PUT", "/v1/vault/secret/widgets-token", {"value": FIRST}), ("DELETE", "/v1/vault/secret/widgets-token", None)]
    assert FIRST not in reply.text + forgot.text
    assert not any(FIRST.encode() in p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()), "the console wrote the value down"


def test_a_model_key_for_a_slug_not_in_the_catalog_is_404_and_forgetting_is_never_gated_on_it(client, credentials_process):
    assert put(client, "api_key", "not-a-provider", value=FIRST).status_code == 404
    assert vault.LocalEncryptedStore().list("providers") == ()
    assert put(client, "api_key", "custom", value=FIRST).status_code == 200, "control"
    assert client.delete("/api/v1/vault/api_key/custom", headers=AUTH).json()["forgotten"] is True
    assert client.delete("/api/v1/vault/api_key/not-a-provider", headers=AUTH).json()["forgotten"] is False


def test_hostds_refusal_reaches_the_page_with_its_reason_and_an_unreachable_vault_is_a_503(client, credentials_process, monkeypatch):
    for refused in (put(client, "oauth_token", "gmail", value=FIRST), client.delete("/api/v1/vault/password/owner", headers=AUTH),
                    put(client, "secret", "Bad Name", value=FIRST)):
        assert refused.status_code == 400 and FIRST not in refused.text, refused.text
    assert "sign in" in put(client, "oauth_token", "gmail", value=FIRST).text

    def nobody_home(*_a, **_k):
        raise hostd_mod.HostdUnavailable("connection refused")
    monkeypatch.setattr(hostd_mod, "fetch_json", nobody_home)
    for down in (put(client, "secret", "widgets-token", value=FIRST), client.delete("/api/v1/vault/secret/widgets-token", headers=AUTH)):
        assert down.status_code == 503 and "hostd_unreachable" in down.text and FIRST not in down.text


@pytest.mark.parametrize("body", [{}, {"value": 7}, {"value": ""}, {"value": "  "}, {"value": None}, {"secret": FIRST}])
def test_a_body_with_no_value_is_refused_and_nothing_is_echoed(client, credentials_process, body):
    refused = client.put("/api/v1/vault/secret/widgets-token", headers=AUTH, json=body)

    assert refused.status_code == 400 and FIRST not in refused.text
    assert vault.LocalEncryptedStore().list(ROOM_SECRET_MOUNT) == ()


def test_a_body_that_is_not_an_object_is_refused_and_not_echoed(client, credentials_process):
    for raw in ('["' + FIRST + '"]', '"' + FIRST + '"'):
        refused = client.put("/api/v1/vault/secret/widgets-token", headers={**AUTH, "Content-Type": "application/json"}, content=raw)
        assert refused.status_code in (400, 422) and FIRST not in refused.text
    assert vault.LocalEncryptedStore().list(ROOM_SECRET_MOUNT) == ()


@pytest.mark.anonymous
def test_both_verbs_need_the_owners_bearer(client, credentials_process):
    bare = TestClient(client.app)
    assert bare.put("/api/v1/vault/secret/widgets-token", json={"value": FIRST}).status_code == 401
    assert bare.delete("/api/v1/vault/secret/widgets-token").status_code == 401
    assert vault.LocalEncryptedStore().list(ROOM_SECRET_MOUNT) == ()

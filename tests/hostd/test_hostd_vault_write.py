"""`POST /v1/vault` stores the two kinds that have a reader (a model key, and a secret a room is lent), in the shape that reader takes, and never answers with the value.

Driven through a real in-process hostd. Each refusal has its control: the same request, differently placed, is stored.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.security import vault, vault_audit
from core.security.admission import PROVIDER_MOUNT
from hostd import server
from hostd.routes import forward, roomsecrets
from hostd.secrets import BOX_SECRET_MOUNT, ROOM_SECRET_MOUNT

TOKEN = "vault-write-test-token-not-a-real-secret"
ENGINE_TOKEN = "vault-write-test-engine-token-not-a-real-secret"
SECRET = "sk-VALUE-THAT-MUST-NEVER-LEAVE-the-vault-0123456789"

pytestmark = pytest.mark.anonymous


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.delenv("OPENASSIST_VAULT_PASSPHRASE", raising=False)
    vault.named("", "", "")
    yield TestClient(server.create_app(token=TOKEN, engine_token=ENGINE_TOKEN), raise_server_exceptions=False)
    vault.named("", "", "")


def auth(token: str = TOKEN) -> dict:
    return {"Authorization": f"Bearer {token}"}


def put(client, **body):
    return client.post("/v1/vault", headers=auth(), json=body)


def test_a_secret_stored_from_the_screen_is_the_room_mount_entry_a_room_start_reads(client):
    answer = put(client, kind="secret", name="payroll", secret=SECRET)

    assert answer.status_code == 200, answer.text
    assert answer.json() == {"id": "secret:payroll", "kind": "secret", "service": "payroll", "stored": True, "version": 1}
    assert vault.LocalEncryptedStore().get(ROOM_SECRET_MOUNT, "payroll") == {"value": SECRET}, "the shape `roomsecrets._typed` reads"
    assert roomsecrets._typed("payroll")["value"] == SECRET
    assert vault.LocalEncryptedStore().list(BOX_SECRET_MOUNT) == (), "the screen no longer writes a box's credentials"
    listed = {e["id"]: e for e in client.get("/v1/vault", headers=auth()).json()["entries"]}
    assert listed["secret:payroll"]["scoped_to"] == ["room:payroll"]


def test_a_provider_key_stored_from_the_screen_is_what_the_forwarder_reads(client):
    answer = put(client, kind="api_key", name="custom", secret=f"  {SECRET}\n")

    assert answer.status_code == 200, answer.text
    assert answer.json()["id"] == "api_key:custom"
    assert forward._key_for("custom") == SECRET
    assert vault.LocalEncryptedStore().get(PROVIDER_MOUNT, "custom") == {"key": SECRET}


def test_the_secret_is_in_no_response_log_line_list_audit_row_or_error_body(client, tmp_path, caplog):
    caplog.set_level("DEBUG")
    bodies = [put(client, kind="api_key", name="custom", secret=SECRET),
              put(client, kind="secret", name="Bad Name", secret=SECRET),
              put(client, kind="password", name="owner", secret=SECRET),
              client.get("/v1/vault", headers=auth()), client.get("/v1/vault/audit?limit=50", headers=auth())]

    assert all(SECRET not in b.text for b in bodies)
    assert SECRET not in caplog.text
    trail = vault_audit.audit_path().read_text()
    assert "put" in trail and SECRET not in trail
    assert not any(SECRET in p.read_text(errors="ignore") for p in tmp_path.rglob("*.jsonl"))


@pytest.mark.parametrize("kind, door", [("oauth_token", "sign in"), ("password", "Settings")])
def test_a_kind_without_a_consumer_is_refused_naming_its_door(client, kind, door):
    refused = put(client, kind=kind, name="gmail", secret=SECRET)

    assert refused.status_code == 400 and door in refused.json()["detail"]
    assert vault.LocalEncryptedStore().list(PROVIDER_MOUNT) == ()
    assert put(client, kind="", name="x", secret="").status_code == 400
    assert put(client, kind="secret", name="gmail", secret="").status_code == 400, "an empty secret is refused"


def test_a_name_a_room_could_never_be_handed_is_refused_and_nothing_is_stored(client):
    for name in ("Payroll", "9lives", "has space", "a" * 65, "../x"):
        assert not roomsecrets.NAME.match(name)
        refused = put(client, kind="secret", name=name, secret=SECRET)
        assert refused.status_code == 400, name
    assert vault.LocalEncryptedStore().list(ROOM_SECRET_MOUNT) == ()
    assert put(client, kind="secret", name="a" * 64, secret=SECRET).status_code == 200, "the grammar's own limit is taken"


def test_a_log_that_will_not_write_refuses_the_write_and_stores_nothing(client, monkeypatch):
    # Only the trail's path is undone afterwards: `monkeypatch.undo()` also undoes the fixture's data dir and the suite's guards, and the read below then
    # lands in the real `~/.openassist`.
    with monkeypatch.context() as patched:
        patched.setattr(vault_audit, "audit_path", lambda: Path("/nonexistent-root/vault.jsonl"))
        refused = put(client, kind="secret", name="payroll", secret=SECRET)

    assert refused.status_code == 503 and refused.json() == {"detail": "vault-audit-unavailable"}
    assert vault.LocalEncryptedStore().list(ROOM_SECRET_MOUNT) == ()


def test_only_the_full_bearer_may_write(client):
    body = {"kind": "secret", "name": "payroll", "secret": SECRET}

    assert client.post("/v1/vault", json=body).status_code in (401, 403)
    assert client.post("/v1/vault", headers=auth(ENGINE_TOKEN), json=body).status_code in (401, 403)
    assert server.ROUTE_SCOPES[("POST", "/v1/vault")] == "full"
    assert client.post("/v1/vault", headers=auth(), json=body).status_code == 200

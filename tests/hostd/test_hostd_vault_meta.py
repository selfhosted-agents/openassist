"""`GET /v1/vault` answers what exists and what it is scoped to, never a value, and every vault
access hostd serves leaves a row naming the actor and the grant that opened the route.

Driven through a real in-process hostd, as `test_hostd_vault_audit.py` does. The refusals sit
beside controls: the same request, differently placed, that is answered.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.security import vault, vault_audit
from hostd import secrets as secrets_mod
from hostd import server

TOKEN = "vault-meta-test-token-not-a-real-secret"
ENGINE_TOKEN = "vault-meta-test-engine-token-not-a-real-secret"
SECRET = "sk-VALUE-THAT-MUST-NEVER-LEAVE-the-vault-0123456789"
REFRESH = "1//refresh-VALUE-THAT-MUST-NEVER-LEAVE"

pytestmark = pytest.mark.anonymous   # each request below carries the bearer it means to


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.delenv("OPENASSIST_VAULT_PASSPHRASE", raising=False)
    vault.named("", "", "")
    yield TestClient(server.create_app(token=TOKEN, engine_token=ENGINE_TOKEN),
                     raise_server_exceptions=False)
    vault.named("", "", "")


def auth(token: str = TOKEN) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _hold(client) -> None:
    """A provider key (through the route) and a connector token (straight to the store, as the
    consent callback does), then a revoked key, so the list has a held, a held and a revoked."""
    assert client.put("/v1/providers/custom/key", headers=auth(), json={"key": SECRET}).status_code == 200
    secrets_mod.provider().put(secrets_mod.CONNECTOR_MOUNT, "gmail", {"refresh_token": REFRESH})
    assert client.put("/v1/providers/anthropic/key", headers=auth(), json={"key": SECRET}).status_code == 200
    assert client.delete("/v1/providers/anthropic/key", headers=auth()).status_code == 200


def test_it_says_what_exists_and_its_scope_and_never_a_value(client):
    _hold(client)
    answer = client.get("/v1/vault", headers=auth())

    assert answer.status_code == 200, answer.text
    assert SECRET not in answer.text and REFRESH not in answer.text, "a value crossed the wire"
    by_id = {e["id"]: e for e in answer.json()["entries"]}
    assert set(by_id) == {"api_key:custom", "api_key:anthropic", "oauth_token:gmail"}
    assert by_id["api_key:custom"]["scoped_to"] == ["inference"]
    assert by_id["oauth_token:gmail"]["scoped_to"] == ["connector:gmail"]
    assert by_id["api_key:custom"]["state"] == "held"
    assert by_id["api_key:anthropic"]["state"] == "revoked", "a revoked name must not read as never stored"
    assert by_id["api_key:custom"]["version"] == 1 and by_id["api_key:custom"]["created_ms"]
    assert by_id["api_key:custom"]["last_used_ms"] is None, "nothing has read it out yet"
    allowed = {"id", "service", "kind", "scoped_to", "state", "version", "created_ms", "last_used_ms"}
    assert all(set(e) == allowed for e in by_id.values()), "an entry grew a field outside the allowlist"


def test_last_used_is_the_last_time_a_value_was_handed_out(client):
    _hold(client)
    vault.LocalEncryptedStore().get("providers", "custom")
    entry = next(e for e in client.get("/v1/vault", headers=auth()).json()["entries"]
                 if e["id"] == "api_key:custom")
    assert isinstance(entry["last_used_ms"], int) and entry["last_used_ms"] > 0


def test_the_read_is_itself_logged_by_name_actor_grant_and_outcome(client):
    _hold(client)
    vault_before = len(vault.audit_trail(limit=1000))
    assert client.get("/v1/vault", headers=auth()).status_code == 200

    rows = vault.audit_trail(limit=1000)[vault_before:]
    assert {r["action"] for r in rows} == {"list", "status"}
    assert {(r["mount"], r["path"]) for r in rows if r["action"] == "status"} == {
        ("providers", "custom"), ("providers", "anthropic"), (secrets_mod.CONNECTOR_MOUNT, "gmail")}
    for row in rows:
        assert row["by"] == "full:GET /v1/vault"
        assert row["actor"] and row["grant"] == "bearer:full", row
        assert row["outcome"] in ("ok", "missing")


def test_it_fails_closed_when_the_log_cannot_write_and_a_working_log_answers(client, monkeypatch):
    _hold(client)
    assert client.get("/v1/vault", headers=auth()).status_code == 200, "control: a writable log"

    monkeypatch.setattr(vault_audit, "audit_path", lambda: Path("/nonexistent-root/vault.jsonl"))
    refused = client.get("/v1/vault", headers=auth())
    assert refused.status_code == 503, refused.text
    assert refused.json() == {"detail": "vault-audit-unavailable"}
    assert "entries" not in refused.text, "a partial list went out beside the refusal"


def test_only_the_full_bearer_may_ask(client):
    _hold(client)
    assert client.get("/v1/vault", headers=auth()).status_code == 200, "control: the full bearer"
    assert client.get("/v1/vault", headers=auth(ENGINE_TOKEN)).status_code == 403
    assert client.get("/v1/vault").status_code == 401
    assert client.get("/v1/vault", headers=auth("wrong")).status_code == 401


def test_a_turn_capability_cannot_ask_the_vault_to_describe_itself(client, monkeypatch):
    monkeypatch.setattr("hostd.server.turn_mod.who_holds_turn",
                        lambda token, **_k: (True, "t-12345678", "svc:console"))
    refused = client.get("/v1/vault", headers=auth("a-live-capability"))
    assert refused.status_code == 401, "a turn's capability must not satisfy a `full` route"


def test_an_entry_that_will_not_parse_is_listed_as_unreadable_not_dropped(client, tmp_path):
    _hold(client)
    broken = tmp_path / "vault" / "providers" / "custom.json"
    broken.write_text("{ not json", encoding="utf-8")
    entries = {e["id"]: e for e in client.get("/v1/vault", headers=auth()).json()["entries"]}
    assert entries["api_key:custom"]["state"] == "unreadable"
    assert entries["oauth_token:gmail"]["state"] == "held"


def test_every_route_that_touches_the_vault_names_an_actor_and_a_grant(client, monkeypatch):
    """The census for hostd: drive the bearer routes and the public callback, then check that no
    row the vault wrote has a blank or `unnamed` actor or grant."""
    monkeypatch.setenv("OPENASSIST_GMAIL_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("OPENASSIST_GMAIL_CLIENT_SECRET", "csecret")
    _hold(client)
    client.get("/v1/providers", headers=auth())
    client.get("/v1/vault", headers=auth())
    client.post("/v1/connect/gmail/start", headers=auth())
    client.get("/healthz")

    rows = [r for r in vault.audit_trail(limit=1000) if "break_at" not in r]
    assert len(rows) > 6
    assert not [r for r in rows if r["by"] and (vault.UNNAMED in (r["actor"], r["grant"])
                                               or not r["actor"] or not r["grant"])], rows
    named = [r for r in rows if r["by"]]
    assert named and {r["grant"] for r in named} == {"bearer:full"}, "the request rows lost their grant"

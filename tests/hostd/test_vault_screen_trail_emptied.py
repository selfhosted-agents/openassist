"""A custody trail emptied in place under a running hostd is refused like a deleted one, on the Vault screen too.

`: > vault.jsonl` is the same cut as `rm`. The screen's load that writes no row reads `last_used_ms` out of the trail
(`vault_audit.last_reads`), and an emptied trail must not answer 200 with every credential shown as never used; a route
with a row to write must not write into it. Driven through a real in-process hostd on a temp filesystem, as
`test_vault_screen_trail_cut.py` does for the deleted trail.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.security import vault, vault_audit
from hostd import server

TOKEN = "vault-trail-emptied-token-not-a-real-secret"
ENGINE_TOKEN = "vault-trail-emptied-engine-token-not-a-real-secret"
SECRET = "sk-VALUE-THAT-MUST-NEVER-LEAVE-the-vault-0123456789"

pytestmark = pytest.mark.anonymous   # each request below carries the bearer it means to


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.delenv("OPENASSIST_VAULT_PASSPHRASE", raising=False)
    vault.named("", "", "")
    yield TestClient(server.create_app(token=TOKEN, engine_token=ENGINE_TOKEN), raise_server_exceptions=False)
    vault.named("", "", "")


def auth() -> dict:
    return {"Authorization": f"Bearer {TOKEN}"}


def _refused(answer) -> None:
    assert answer.status_code == 503, answer.text
    assert answer.json() == {"detail": "vault-audit-unavailable"}
    assert "entries" not in answer.text and SECRET not in answer.text


def _loaded_twice(client) -> list:
    """A held key handed out, then two loads: the second changes nothing, so it writes no row."""
    assert client.put("/v1/providers/custom/key", headers=auth(), json={"key": SECRET}).status_code == 200
    vault.LocalEncryptedStore().get("providers", "custom")
    shown = client.get("/v1/vault", headers=auth())
    assert shown.status_code == 200
    settled = vault_audit.trail_head()["lines"]
    again = client.get("/v1/vault", headers=auth())
    assert again.status_code == 200 and vault_audit.trail_head()["lines"] == settled, "the control load wrote a row"
    entries = again.json()["entries"]
    assert [isinstance(e["last_used_ms"], int) for e in entries] == [True], "control: the page shows when"
    return entries


def test_a_load_that_writes_no_row_is_a_503_for_a_trail_emptied_under_the_running_process(client):
    _loaded_twice(client)
    vault_audit.audit_path().write_text("", encoding="utf-8")
    _refused(client.get("/v1/vault", headers=auth()))
    assert vault_audit.audit_path().stat().st_size == 0, "the refused load wrote into the emptied trail"


def test_a_route_with_a_row_to_write_is_a_503_for_an_emptied_trail_and_stores_nothing(client):
    _loaded_twice(client)
    sealed = (vault.vault_root() / "providers" / "custom.json").read_bytes()
    vault_audit.audit_path().write_text("", encoding="utf-8")

    _refused(client.put("/v1/providers/custom/key", headers=auth(), json={"key": "sk-a-second-key"}))
    _refused(client.delete("/v1/providers/custom/key", headers=auth()))
    assert vault_audit.audit_path().stat().st_size == 0
    assert (vault.vault_root() / "providers" / "custom.json").read_bytes() == sealed, "an entry changed unrecorded"


def test_the_trail_put_back_after_it_was_emptied_answers_again_with_when_each_key_was_used(client):
    shown = _loaded_twice(client)
    kept = vault_audit.audit_path().read_text(encoding="utf-8")
    vault_audit.audit_path().write_text("", encoding="utf-8")
    _refused(client.get("/v1/vault", headers=auth()))

    vault_audit.audit_path().write_text(kept, encoding="utf-8")
    restored = client.get("/v1/vault", headers=auth())
    assert restored.status_code == 200 and restored.json()["entries"] == shown

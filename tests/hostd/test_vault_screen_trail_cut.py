"""hostd answers a cut custody trail with the fixed 503 and does not write a fresh chain over it.

Two walls, both driven through a real in-process hostd on a temp filesystem (as `test_vault_screen_custody.py` does):

* the Vault screen's check that the trail can take a row and its read of when each credential was last used are ONE
  open (`vault_audit.last_reads`), so a trail cut in the gap between them is a 503 and not a page that says "never";
* a route that has a row to write (`put`, `get`, `delete`) answers 503 `vault-audit-unavailable` for a trail that
  was deleted under the running process, stores nothing, and leaves the trail missing (`vault_audit.audit`).
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.security import vault, vault_audit
from hostd import server

TOKEN = "vault-trail-cut-token-not-a-real-secret"
ENGINE_TOKEN = "vault-trail-cut-engine-token-not-a-real-secret"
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


def _hold(client) -> None:
    assert client.put("/v1/providers/custom/key", headers=auth(), json={"key": SECRET}).status_code == 200


def _refused(answer) -> None:
    assert answer.status_code == 503, answer.text
    assert answer.json() == {"detail": "vault-audit-unavailable"}
    assert "entries" not in answer.text and SECRET not in answer.text


def test_a_trail_cut_between_the_screens_check_and_its_read_is_a_503_and_not_a_page_that_says_never(
        client, monkeypatch):
    _hold(client)
    vault.LocalEncryptedStore().get("providers", "custom")              # a credential handed out
    shown = client.get("/v1/vault", headers=auth())
    assert shown.status_code == 200 and isinstance(shown.json()["entries"][0]["last_used_ms"], int)

    # A separate check that passed just before the cut would change nothing: the read itself must refuse.
    monkeypatch.setattr(vault_audit, "writable", lambda: None)
    vault_audit.audit_path().unlink()
    _refused(client.get("/v1/vault", headers=auth()))
    assert not vault_audit.audit_path().exists()


def test_a_route_that_has_a_row_to_write_is_a_503_for_a_trail_deleted_under_the_running_process(client):
    _hold(client)
    sealed = (vault.vault_root() / "providers" / "custom.json").read_bytes()
    vault_audit.audit_path().unlink()

    _refused(client.put("/v1/providers/custom/key", headers=auth(), json={"key": "sk-a-second-key"}))
    _refused(client.delete("/v1/providers/custom/key", headers=auth()))
    assert not vault_audit.audit_path().exists(), "a refused write started a new chain from genesis"
    assert (vault.vault_root() / "providers" / "custom.json").read_bytes() == sealed, "an entry changed unrecorded"


def test_the_trail_put_back_takes_rows_again_on_the_chain_it_had(client):
    _hold(client)
    kept = vault_audit.audit_path().read_text(encoding="utf-8")
    vault_audit.audit_path().unlink()
    _refused(client.put("/v1/providers/custom/key", headers=auth(), json={"key": "sk-a-second-key"}))

    vault_audit.audit_path().write_text(kept, encoding="utf-8")
    assert client.put("/v1/providers/custom/key", headers=auth(), json={"key": "sk-a-second-key"}).status_code == 200
    assert vault_audit.trail_view(50)["break_at"] is None
    assert '"prev": "genesis"' not in vault_audit.audit_path().read_text(encoding="utf-8").splitlines()[-1]

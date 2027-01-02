"""`GET /v1/providers` writes custody rows when a key changes, not once per poll.

The Models page asks core for its rows and core asks hostd for what is held, once per catalog row, every few
seconds while the page is open. The route used to write a `list` row and a `status` row per held provider on every
call, which is how the trail reached 385k rows that each said somebody looked at a page. A real hand-over (`get`)
still leaves its row every time, and the chain over all of it stays whole.

Driven through a real in-process hostd on a temp filesystem, as `test_vault_screen_custody.py` does.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.security import vault, vault_audit
from hostd import server

TOKEN = "provider-list-custody-token-not-a-real-secret"
ENGINE_TOKEN = "provider-list-custody-engine-token-not-a-real-secret"
SECRET = "sk-VALUE-THAT-MUST-NEVER-LEAVE-the-vault-0123456789"
POLLS = 10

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
    for slug in ("custom", "openai", "freellmapi"):
        assert client.put(f"/v1/providers/{slug}/key", headers=auth(), json={"key": SECRET}).status_code == 200


def _poll(client, times: int = 1) -> dict:
    for _ in range(times):
        answer = client.get("/v1/providers", headers=auth())
        assert answer.status_code == 200, answer.text
    return answer.json()


def _lines() -> int:
    return vault_audit.trail_head()["lines"]


def _rows_since(lines: int) -> list[dict]:
    return [r for r in vault_audit.audit_trail(1_000_000) if "action" in r][lines:]


def _count(rows: list[dict], action: str, path: str | None = None) -> int:
    return len([r for r in rows if r["action"] == action and (path is None or r["path"] == path)])


def test_ten_polls_of_the_providers_write_at_most_one_status_row_each(client):
    _hold(client)

    before = _lines()
    first = _poll(client, POLLS)
    rows = _rows_since(before)
    for slug in ("custom", "openai", "freellmapi"):
        assert _count(rows, "status", slug) <= 1, f"{POLLS} polls wrote {_count(rows, 'status', slug)} status rows for {slug}"
    assert _count(rows, "list") <= 1, "the mount was listed once per poll"
    assert sorted(first["providers"]) == ["custom", "freellmapi", "openai"]
    assert all(p["enrolled"] and p["version"] == 1 for p in first["providers"].values())

    settled = _lines()
    assert _poll(client, 50) == first
    assert _lines() == settled, "polls of an unchanged vault went on writing rows"
    assert SECRET not in str(first)


def test_a_changed_key_is_described_again_once_and_a_revoked_one_reads_as_not_enrolled(client):
    _hold(client)
    _poll(client, 3)

    assert client.put("/v1/providers/custom/key", headers=auth(), json={"key": "sk-a-second-key"}).status_code == 200
    before = _lines()
    seen = _poll(client, POLLS)["providers"]
    assert [(r["action"], r["path"]) for r in _rows_since(before) if r["action"] != "put"] == [("status", "custom")]
    assert seen["custom"]["version"] == 2, "a poll served the version it had already described"

    assert client.delete("/v1/providers/openai/key", headers=auth()).status_code == 200
    seen = _poll(client, POLLS)["providers"]
    assert seen["openai"]["enrolled"] is False, "a revoked key must not read as held from a stale answer"


def test_a_key_handed_out_still_leaves_its_row_every_time(client):
    _hold(client)
    _poll(client, 3)

    before = _lines()
    store = vault.LocalEncryptedStore()
    for _ in range(3):
        store.get("providers", "custom")
        _poll(client)
    rows = _rows_since(before)
    assert _count(rows, "get", "custom") == 3
    assert _count(rows, "status") == 0
    assert vault_audit.trail_view(1_000_000)["break_at"] is None, "the chain over the rows is no longer whole"

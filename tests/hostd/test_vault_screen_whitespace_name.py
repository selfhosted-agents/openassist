"""A hand-placed ` x.json` is described once, not once per load of the Vault screen.

`revisions` lists a file by its stem, so ` x.json` is the entry ` x`; `status` looks the name up through
`_safe_segment`, which strips the space, and finds no `x.json`. An answer counts as missing only when the lookup was of
the listed file: for a name `_safe_segment` would change, the file is still there and the entry is one the store cannot
read by that name, shown as `unreadable` and remembered like any other until the file changes (a `missing` answer is
not remembered, so it would be described, and its row written, on every load).
"""

from __future__ import annotations

import shutil

import pytest
from fastapi.testclient import TestClient

from core.security import vault, vault_audit
from hostd import server

TOKEN = "vault-whitespace-name-token-not-a-real-secret"
ENGINE_TOKEN = "vault-whitespace-name-engine-token-not-a-real-secret"
SECRET = "sk-VALUE-THAT-MUST-NEVER-LEAVE-the-vault-0123456789"
LOADS = 25

pytestmark = pytest.mark.anonymous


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


def _load(client, times: int = 1) -> dict:
    for _ in range(times):
        answer = client.get("/v1/vault", headers=auth())
        assert answer.status_code == 200, answer.text
    return {e["id"]: e for e in answer.json()["entries"]}


def _rows(path: str) -> list[dict]:
    return [r for r in vault_audit.audit_trail(1_000_000) if r.get("path") == path]


def _place(tmp_path, name: str) -> None:
    """A copy of the held `custom` entry under a name `put` would never write."""
    shutil.copyfile(tmp_path / "vault" / "providers" / "custom.json", tmp_path / "vault" / "providers" / name)


def test_a_file_named_with_a_leading_space_is_described_once_and_not_once_per_load(client, tmp_path):
    assert client.put("/v1/providers/custom/key", headers=auth(), json={"key": SECRET}).status_code == 200
    _place(tmp_path, " x.json")
    first = _load(client)
    settled = vault_audit.trail_head()["lines"]
    again = _load(client, LOADS)
    assert vault_audit.trail_head()["lines"] == settled, (
        f"{LOADS} loads wrote {vault_audit.trail_head()['lines'] - settled} custody rows for a file that did not change")
    assert again == first
    assert len(_rows(" x")) == 1 and _rows(" x")[0]["action"] == "status", "described once, as the first load"
    assert first["api_key: x"]["state"] == "unreadable", "a file the store cannot open by its name is not 'held'"
    assert first["api_key:custom"]["state"] == "held"
    assert SECRET not in str(again)


@pytest.mark.parametrize("name", [" x.json", "x .json", "\tx.json"], ids=["leading", "trailing", "tab"])
def test_any_surrounding_whitespace_is_the_same_case(client, tmp_path, name):
    assert client.put("/v1/providers/custom/key", headers=auth(), json={"key": SECRET}).status_code == 200
    _place(tmp_path, name)
    _load(client)
    settled = vault_audit.trail_head()["lines"]
    _load(client, 10)
    assert vault_audit.trail_head()["lines"] == settled


def test_the_odd_file_changing_is_described_again_once(client, tmp_path):
    assert client.put("/v1/providers/custom/key", headers=auth(), json={"key": SECRET}).status_code == 200
    _place(tmp_path, " x.json")
    _load(client, 3)
    (tmp_path / "vault" / "providers" / " x.json").write_text("{ not json", encoding="utf-8")
    before = vault_audit.trail_head()["lines"]
    _load(client, 10)
    assert vault_audit.trail_head()["lines"] == before + 1, "a changed file is one more description and no more"


def test_a_file_that_is_really_gone_is_still_counted_as_missing_and_never_shown_as_held(client, tmp_path):
    """The control: the fix must not turn a vanished file into a remembered one."""
    assert client.put("/v1/providers/custom/key", headers=auth(), json={"key": SECRET}).status_code == 200
    entry = tmp_path / "vault" / "providers" / "custom.json"
    aside = entry.with_suffix(".aside")
    real = vault.LocalEncryptedStore.status

    def vanishing(self, mount, path):
        entry.rename(aside)
        try:
            return real(self, mount, path)
        finally:
            aside.rename(entry)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(vault.LocalEncryptedStore, "status", vanishing)
        _load(client)

    before = vault_audit.trail_head()["lines"]
    assert _load(client)["api_key:custom"]["state"] == "held"
    assert vault_audit.trail_head()["lines"] == before + 1, "described again, once, now that the file is back"


@pytest.mark.parametrize("name", ["%20custom", "custom%20", "%09custom"], ids=["leading", "trailing", "tab"])
def test_forgetting_or_replacing_a_name_with_surrounding_whitespace_is_refused_and_touches_no_other_entry(client, name):
    """The store strips such a name to the entry beside it, so the row of a hand-placed ` x.json` would have Forget delete `x`."""
    assert client.put("/v1/providers/custom/key", headers=auth(), json={"key": SECRET}).status_code == 200
    assert client.delete(f"/v1/vault/api_key/{name}", headers=auth()).status_code == 400
    assert client.put(f"/v1/vault/api_key/{name}", headers=auth(), json={"value": "sk-another-value-0123456789"}).status_code == 400
    assert _load(client)["api_key:custom"]["state"] == "held"

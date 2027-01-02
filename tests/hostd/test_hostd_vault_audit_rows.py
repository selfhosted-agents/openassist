"""`GET /v1/vault/audit` is the access log for the Vault screen: rows newest first, narrowed to one name, with the chain's
verdict, and never a value.

Driven through a real in-process hostd, as `test_hostd_vault_meta.py` does. Each wall sits beside its control: the same
log untouched reads intact, a tampered line marks itself and the rows after it.
"""

from __future__ import annotations

import json
import os

import pytest
from fastapi.testclient import TestClient

from core.security import vault, vault_audit
from hostd import secrets as secrets_mod
from hostd import server

TOKEN = "vault-audit-rows-test-token-not-a-real-secret"
ENGINE_TOKEN = "vault-audit-rows-test-engine-token-not-a-real-secret"
SECRET = "sk-VALUE-THAT-MUST-NEVER-LEAVE-the-vault-0123456789"
REFRESH = "1//refresh-VALUE-THAT-MUST-NEVER-LEAVE"

pytestmark = pytest.mark.anonymous   # each request below carries the bearer it means to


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


def _hold(client) -> None:
    assert client.put("/v1/providers/custom/key", headers=auth(), json={"key": SECRET}).status_code == 200
    secrets_mod.provider().put(secrets_mod.CONNECTOR_MOUNT, "gmail", {"refresh_token": REFRESH})
    vault.LocalEncryptedStore().get("providers", "custom")


def _rows(client, query: str = "limit=50") -> dict:
    answer = client.get(f"/v1/vault/audit?{query}", headers=auth())
    assert answer.status_code == 200, answer.text
    return answer.json()


def test_the_rows_name_actor_action_path_and_why_newest_first_and_never_a_value(client):
    _hold(client)
    raw = client.get("/v1/vault/audit?limit=50", headers=auth()).text
    assert SECRET not in raw and REFRESH not in raw, "a value crossed the wire"

    got = _rows(client)
    assert got["break_at"] is None and got["lines"] >= 3
    assert [r["at_ms"] for r in got["rows"]] == sorted((r["at_ms"] for r in got["rows"]), reverse=True)
    allowed = {"at_ms", "actor", "action", "path", "kind", "why", "outcome", "linked"}
    assert all(set(r) == allowed for r in got["rows"]), "a row grew a field outside the allowlist"
    read = next(r for r in got["rows"] if r["action"] == "get")
    assert read["path"] == "providers/custom" and read["kind"] == "api_key" and read["linked"] is True
    assert read["actor"] and read["why"], "a row nobody attributed is the finding, not an empty cell"


def test_one_name_narrows_to_its_own_rows_and_a_name_never_used_is_empty(client):
    _hold(client)
    only = _rows(client, "limit=50&name=gmail")
    assert only["rows"] and {r["path"] for r in only["rows"]} == {"connectors/gmail"}
    assert only["lines"] > len(only["rows"]), "the count is the whole log, the rows are the match"
    assert _rows(client, "limit=50&name=nobody-ever-used-this")["rows"] == []
    kind = _rows(client, "limit=50&name=gmail&kind=api_key")
    assert kind["rows"] == [], "a name under another kind is another credential"


def test_the_limit_is_the_callers_and_is_required(client):
    _hold(client)
    assert len(_rows(client, "limit=2")["rows"]) == 2
    for query in ("", "limit=0", "limit=-1"):
        assert client.get(f"/v1/vault/audit?{query}", headers=auth()).status_code == 400, query


def test_a_tampered_row_marks_itself_and_the_rows_after_it_and_an_untouched_log_reads_intact(client):
    _hold(client)
    control = _rows(client)
    assert control["break_at"] is None and all(r["linked"] for r in control["rows"]), "control"

    path = vault_audit.audit_path()
    lines = path.read_text().splitlines()
    doctored = json.loads(lines[1])
    doctored["actor"] = "someone-else"
    lines[1] = json.dumps(doctored)
    path.write_text("\n".join(lines) + "\n")

    broken = _rows(client)
    assert broken["break_at"] == 3, "the line after the edited one no longer follows its parent"
    oldest_first = broken["rows"][::-1]
    assert oldest_first[0]["linked"], "control: the row before the unconfirmed one still reads linked"
    assert not oldest_first[1]["linked"], "the edited row is not confirmed by its successor"
    assert not any(r["linked"] for r in oldest_first[1:]), "rows from the edited one on cannot be vouched for"


def test_a_blank_line_after_an_edited_row_does_not_make_it_read_linked(client):
    _hold(client)
    path = vault_audit.audit_path()
    lines = path.read_text().splitlines()
    doctored = json.loads(lines[1])
    doctored["actor"] = "someone-else"
    lines[1] = json.dumps(doctored)
    lines.insert(2, "")                          # one blank line right after the edited row
    path.write_text("\n".join(lines) + "\n")

    broken = _rows(client)
    assert broken["break_at"] == 4, "the file line of the first row whose prev fails"
    oldest_first = broken["rows"][::-1]
    assert oldest_first[0]["linked"], "control: the row before the edited one reads linked"
    assert not any(r["linked"] for r in oldest_first[1:]), "the edited row and all after it read unlinked"


def test_a_blank_line_in_an_untampered_log_leaves_every_row_linked(client):
    _hold(client)
    path = vault_audit.audit_path()
    lines = path.read_text().splitlines()
    lines.insert(2, "")
    path.write_text("\n".join(lines) + "\n\n")

    got = _rows(client)
    assert got["break_at"] is None and all(r["linked"] for r in got["rows"]), "control"


def test_reading_the_log_leaves_no_row_of_its_own(client):
    _hold(client)
    before = _rows(client)["lines"]
    _rows(client)
    assert _rows(client)["lines"] == before


@pytest.mark.parametrize("headers", [{}, auth("not-the-bearer"), auth(ENGINE_TOKEN)])
def test_only_the_full_bearer_reads_it(client, headers):
    assert client.get("/v1/vault/audit?limit=5", headers=auth()).status_code == 200, "control"
    assert client.get("/v1/vault/audit?limit=5", headers=headers).status_code in (401, 403)


def test_a_log_nobody_has_written_is_empty_and_unbroken(client):
    got = _rows(client)
    assert got == {"rows": [], "lines": 0, "break_at": None}


def _unreadable(path):
    path.chmod(0)
    if os.geteuid() == 0:
        path.chmod(0o600)
        pytest.skip("root reads a chmod 000 file")


def test_a_log_that_exists_but_cannot_be_read_is_a_503_and_not_an_empty_log(client):
    _hold(client)
    path = vault_audit.audit_path()
    assert _rows(client)["lines"] >= 3, "control: the same log, readable"
    _unreadable(path)
    try:
        with pytest.raises(vault.VaultAuditUnavailable):
            vault_audit.trail_view(50)
        refused = client.get("/v1/vault/audit?limit=5", headers=auth())
        assert refused.status_code == 503 and refused.json() == {"detail": "vault-audit-unavailable"}
    finally:
        path.chmod(0o600)


def test_a_missing_log_stays_empty_beside_the_unreadable_one(client):
    assert not vault_audit.audit_path().exists()
    assert vault_audit.trail_view(50) == {"rows": [], "lines": 0, "break_at": None}

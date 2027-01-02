"""The Vault screen writes custody rows when an entry changes, not once per load.

`GET /v1/vault` is read while the Vault screen is open. It used to write a `list` row per mount and a
`status` row per held entry on every call, so an open tab grew the custody trail by entries x loads, each row
saying somebody looked at a page. The trail's job is to record what the vault held at the moments it changed
and the credentials that went out; a repeat load of the same vault tells it nothing.

Driven through a real in-process hostd with a real store on a temp filesystem, as `test_hostd_vault_meta.py`
does. Every wall sits beside its control: the same vault, changed, still leaves exactly its rows.
"""

from __future__ import annotations

import contextlib
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.security import vault, vault_audit
from hostd import secrets as secrets_mod
from hostd import server
from hostd.routes import vaultmeta

TOKEN = "vault-screen-custody-token-not-a-real-secret"
ENGINE_TOKEN = "vault-screen-custody-engine-token-not-a-real-secret"
SECRET = "sk-VALUE-THAT-MUST-NEVER-LEAVE-the-vault-0123456789"
REFRESH = "1//refresh-VALUE-THAT-MUST-NEVER-LEAVE"
LOADS = 100
CONNECTOR = secrets_mod.CONNECTOR_MOUNT
BY = "full:GET /v1/vault"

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
    """Three entries in two mounts: a held provider key, a held connector token, a revoked provider key."""
    assert client.put("/v1/providers/custom/key", headers=auth(), json={"key": SECRET}).status_code == 200
    secrets_mod.provider().put(CONNECTOR, "gmail", {"refresh_token": REFRESH})
    assert client.put("/v1/providers/anthropic/key", headers=auth(), json={"key": SECRET}).status_code == 200
    assert client.delete("/v1/providers/anthropic/key", headers=auth()).status_code == 200


def _load(client, times: int = 1) -> dict:
    """The screen's list, `times` over; the entries keyed by id as the last answer gave them."""
    for _ in range(times):
        answer = client.get("/v1/vault", headers=auth())
        assert answer.status_code == 200, answer.text
    return {e["id"]: e for e in answer.json()["entries"]}


def _lines() -> int:
    return vault_audit.trail_head()["lines"]


def _rows_since(lines: int) -> list[dict]:
    return [r for r in vault_audit.audit_trail(1_000_000) if "action" in r][lines:]


def _shape(rows: list[dict]) -> list[tuple]:
    return sorted((r["action"], r["mount"], r["path"]) for r in rows)


@contextlib.contextmanager
def _break_the_log(monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(vault_audit, "audit_path", lambda: Path("/nonexistent-root/vault.jsonl"))
        yield


def test_a_hundred_loads_of_an_unchanged_vault_write_nothing_after_the_one_that_learns_it(client):
    _hold(client)

    before = _lines()
    first = _load(client)
    learned = _rows_since(before)
    assert _shape(learned) == sorted([
        ("list", "providers", ""), ("list", CONNECTOR, ""),
        ("status", "providers", "custom"), ("status", "providers", "anthropic"), ("status", CONNECTOR, "gmail")]), (
        "the first load of a process learns the vault: a list row per mount and a status row per entry")
    assert all(r["by"] == BY and r["actor"] and r["grant"] == "bearer:full" for r in learned), learned

    settled = _lines()
    again = _load(client, LOADS)
    assert _lines() == settled, f"{LOADS} loads of an unchanged vault wrote {_lines() - settled} custody rows"
    assert again == first, "a load answered something other than what the vault holds"
    assert SECRET not in str(again) and REFRESH not in str(again)


def test_changing_one_entry_adds_its_one_row_on_the_next_load_and_none_after(client):
    _hold(client)
    _load(client, 5)

    secrets_mod.provider().put("providers", "custom", {"key": "sk-a-second-key"})   # version 2; its own put row
    before = _lines()
    seen = _load(client, 30)
    assert [(r["action"], r["mount"], r["path"], r["by"]) for r in _rows_since(before)] == [
        ("status", "providers", "custom", BY)], "one changed entry, one row, and not one per load"
    assert seen["api_key:custom"]["version"] == 2, "a load served the version it had already described"
    assert seen["oauth_token:gmail"]["version"] == 1

    settled = _lines()
    _load(client, 30)
    assert _lines() == settled


def test_a_new_name_costs_its_status_and_its_mounts_list_and_a_revocation_costs_its_status(client):
    _hold(client)
    _load(client, 3)

    secrets_mod.provider().put("providers", "openai", {"key": "sk-a-third-key"})
    before = _lines()
    seen = _load(client, 10)
    assert _shape(_rows_since(before)) == [("list", "providers", ""), ("status", "providers", "openai")]
    assert seen["api_key:openai"]["state"] == "held"

    assert secrets_mod.provider().delete("providers", "openai") is True
    before = _lines()
    seen = _load(client, 10)
    assert _shape(_rows_since(before)) == [("status", "providers", "openai")]
    assert seen["api_key:openai"]["state"] == "revoked", "a revoked name must not read as held from a stale answer"


def test_a_value_handed_out_is_not_a_change_but_the_screen_still_shows_when(client):
    """`last_used_ms` comes from the trail's `get` rows, not from the entry's file, so it is read fresh on
    every load. The load that shows it writes nothing."""
    _hold(client)
    assert _load(client)["api_key:custom"]["last_used_ms"] is None

    vault.LocalEncryptedStore().get("providers", "custom")        # a real hand-over, with its own get row
    before = _lines()
    entry = _load(client, 20)["api_key:custom"]
    assert isinstance(entry["last_used_ms"], int) and entry["last_used_ms"] > 0
    assert _lines() == before


def test_a_restarted_hostd_learns_the_vault_once_and_no_more(client, monkeypatch):
    _hold(client)
    _load(client, 3)

    monkeypatch.setattr(vaultmeta, "_SEEN", {}, raising=False)      # hostd restarted
    before = _lines()
    _load(client, LOADS)
    assert len(_rows_since(before)) == 5, "two mounts and three entries, learned once"


def test_an_entry_that_will_not_parse_is_recorded_once_not_once_per_load(client, tmp_path):
    _hold(client)
    _load(client)
    entry = tmp_path / "vault" / "providers" / "custom.json"
    sound = entry.read_text(encoding="utf-8")
    entry.write_text("{ not json", encoding="utf-8")

    before = _lines()
    seen = _load(client, LOADS)
    assert seen["api_key:custom"]["state"] == "unreadable"
    assert [(r["action"], r["path"], r["outcome"]) for r in _rows_since(before)] == [
        ("status", "custom", "refused")], "the fault is recorded once, however long the screen stays open"

    entry.write_text(sound, encoding="utf-8")
    before = _lines()
    assert _load(client, 5)["api_key:custom"]["state"] == "held"
    assert [(r["action"], r["path"]) for r in _rows_since(before)] == [("status", "custom")]


def _refused(client) -> None:
    refused = client.get("/v1/vault", headers=auth())
    assert refused.status_code == 503, refused.text
    assert refused.json() == {"detail": "vault-audit-unavailable"}
    assert "entries" not in refused.text, "a partial list went out beside the refusal"


def test_a_load_fails_closed_when_the_log_cannot_take_a_row_whether_or_not_it_needs_one(client, monkeypatch):
    """An unchanged load writes no row, but it still answers from a trail it must be able to append to: the
    page's `last_used_ms` is read out of that trail, and a trail nobody could read must not look like one
    in which nothing was handed out."""
    _hold(client)
    first = _load(client)

    with _break_the_log(monkeypatch):
        _refused(client)                              # nothing changed, and the log is down
    assert _load(client, 5) == first, "control: the same vault, the log back, is answered"

    secrets_mod.provider().put("providers", "custom", {"key": "sk-a-second-key"})
    with _break_the_log(monkeypatch):
        _refused(client)                              # a change that needs its row

    # nothing was remembered from the refused load: the change is still unread, so the next load reads it
    before = _lines()
    seen = _load(client)
    assert [(r["action"], r["path"]) for r in _rows_since(before)] == [("status", "custom")]
    assert seen["api_key:custom"]["version"] == 2


@pytest.mark.parametrize("how", ["missing", "a directory in its place"])
def test_a_trail_that_cannot_be_read_is_a_503_and_not_a_list_that_says_nothing_was_used(
        client, monkeypatch, tmp_path, how):
    _hold(client)
    vault.LocalEncryptedStore().get("providers", "custom")        # a credential handed out
    shown = _load(client)
    assert isinstance(shown["api_key:custom"]["last_used_ms"], int), "control: the page shows when"

    before = _lines()
    gone = tmp_path / "no-such-root" / "vault.jsonl" if how == "missing" else tmp_path
    with monkeypatch.context() as patch:
        patch.setattr(vault_audit, "audit_path", lambda: gone)
        _refused(client)
    assert not (tmp_path / "no-such-root").exists(), "the check for a writable trail created one"

    assert _load(client) == shown, "the trail back, the same answer, with when it was used"
    assert _lines() == before


def test_a_vault_that_holds_nothing_has_no_use_to_report_and_needs_no_trail(client, tmp_path):
    assert not (tmp_path / "audit" / "vault.jsonl").exists()
    answer = client.get("/v1/vault", headers=auth())
    assert answer.status_code == 200 and answer.json() == {"entries": []}


def test_a_description_is_a_copy_so_a_caller_cannot_edit_what_the_next_load_remembers(client):
    _hold(client)
    store, root = vault.LocalEncryptedStore(), str(vault.vault_root())
    described = vaultmeta._described(store, root, "providers")
    described["custom"]["version"] = 99
    described["custom"].clear()
    assert vaultmeta._described(store, root, "providers")["custom"]["version"] == 1


def test_an_entry_whose_record_was_missing_when_read_is_described_again_not_remembered_as_revoked(
        client, monkeypatch, tmp_path):
    """A file taken away between the revisions and the read, then put back byte for byte, has the same revision
    it had. The answer read while it was gone must not be kept against that revision."""
    _hold(client)
    entry = tmp_path / "vault" / "providers" / "custom.json"
    aside = entry.with_suffix(".aside")
    real = vault.LocalEncryptedStore.status

    def vanishing(self, mount, path):
        if (mount, path) != ("providers", "custom"):
            return real(self, mount, path)
        entry.rename(aside)
        try:
            return real(self, mount, path)
        finally:
            aside.rename(entry)

    monkeypatch.setattr(vault.LocalEncryptedStore, "status", vanishing)
    _load(client)
    monkeypatch.setattr(vault.LocalEncryptedStore, "status", real)

    before = _lines()
    seen = _load(client)
    assert seen["api_key:custom"]["state"] == "held", "an entry that is on disk was shown as revoked"
    assert [(r["action"], r["path"], r["outcome"]) for r in _rows_since(before)] == [("status", "custom", "ok")]


def test_loads_at_a_change_write_one_set_of_rows_between_them(client, monkeypatch):
    """The screen, a second tab and the parity capture can all load at once. The lock covers the reads
    that leave the rows, so a change is recorded once however many loads arrive at it."""
    _hold(client)
    _load(client)
    secrets_mod.provider().put("providers", "custom", {"key": "sk-a-second-key"})

    real = vault.LocalEncryptedStore.status
    monkeypatch.setattr(vault.LocalEncryptedStore, "status",
                        lambda self, mount, path: (time.sleep(0.05), real(self, mount, path))[1])
    threads_n = 8
    gate = threading.Barrier(threads_n)
    answers: list = []
    failures: list = []

    def load() -> None:
        gate.wait()
        try:
            answers.append(vaultmeta.entries())
        except BaseException as exc:      # noqa: BLE001 - reported below, from the main thread
            failures.append(exc)

    before = _lines()
    workers = [threading.Thread(target=load) for _ in range(threads_n)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=30)
    assert not failures, failures
    assert len(answers) == threads_n and all(a == answers[0] for a in answers)
    assert [(r["action"], r["path"]) for r in _rows_since(before)] == [("status", "custom")], (
        f"{threads_n} loads at one change wrote more than the one row that records it")

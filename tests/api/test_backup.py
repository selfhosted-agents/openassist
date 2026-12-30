"""`/api/v1/backup`: the state of the folder the owner mounted."""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from tests.doubles import fresh_db

TOKEN = "the-owners-bearer-not-a-real-secret"
PASS = "a long enough passphrase"


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    for name in ("memory", "memwrite", "policy", "folder"):
        (tmp_path / name).mkdir()
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_MEMWRITE_DIR", str(tmp_path / "memwrite"))
    monkeypatch.setenv("OPENASSIST_POLICY_DIR", str(tmp_path / "policy"))
    monkeypatch.setenv("OPENASSIST_BACKUP_DIR", str(tmp_path / "folder"))
    monkeypatch.setenv("OPENASSIST_PROJECT", "demo")
    (tmp_path / "memory" / "MEMORY.md").write_text("I prefer short answers.\n")
    (tmp_path / "memwrite" / "memwrite-1.jsonl").write_text("{}\n")
    (tmp_path / "policy" / "policy-overlay.json").write_text("{}")
    db = tmp_path / "openassist.db"
    fresh_db(db).close()
    client = TestClient(create_app(db))
    client.headers.update({"Authorization": f"Bearer {TOKEN}"})
    client.tmp = tmp_path                       # type: ignore[attr-defined]
    return client


def back_up(api, passphrase=PASS, again=None):
    return api.post("/api/v1/backup", json={"passphrase": passphrase, "again": passphrase if again is None else again})


def test_the_routes_are_the_owners(api):
    for method, path in (("get", "/backup"), ("post", "/backup"), ("get", "/backup/restore"), ("post", "/backup/restore"), ("delete", "/backup/restore")):
        assert getattr(api, method)(f"/api/v1{path}", headers={"Authorization": ""}).status_code == 401, (method, path)


def test_the_state_says_the_folder_is_ready_what_a_backup_holds_and_leaves_out_and_the_files(api):
    got = api.get("/api/v1/backup").json()
    assert got["folder"] == {"ready": True, "says": None} and got["files"] == []
    assert got["holds"] == ["memory", "memwrite", "policy"]
    assert any("vault" in line.lower() for line in got["left_out"])
    assert got["left_out"][1] == "Connector skills: they come back when the connector is installed again (after a restore, remove it and add it).", "the screen draws the first two lines: the connector skills a backup does not carry are said, not assumed"
    assert any("file index" in line.lower() and "rebuilt" in line for line in got["left_out"])
    assert any("client tokens" in line.lower() and "revoked" in line for line in got["left_out"]), "what a restore will not bring back is said, not assumed"


def test_with_no_folder_set_up_the_state_says_so_in_words_and_a_backup_is_a_503_that_writes_nothing(api, monkeypatch):
    monkeypatch.delenv("OPENASSIST_BACKUP_DIR")
    got = api.get("/api/v1/backup").json()
    assert got["folder"]["ready"] is False and "No backup folder is set up" in got["folder"]["says"] and got["files"] == []
    refused = back_up(api)
    assert refused.status_code == 503 and "OPENASSIST_BACKUP_DIR" in refused.json()["detail"]


def test_a_backup_is_a_file_in_the_folder_named_for_the_project_and_the_state_lists_it(api):
    made = back_up(api)
    assert made.status_code == 200, made.text
    body = made.json()
    assert body["name"].startswith("demo-") and body["name"].endswith(".tar.enc") and body["files"] == {"memory": 1, "memwrite": 1, "policy": 1}
    assert (api.tmp / "folder" / body["name"]).stat().st_size == body["bytes"]
    assert [f["name"] for f in api.get("/api/v1/backup").json()["files"]] == [body["name"]]
    assert PASS not in made.text


@pytest.mark.parametrize("body,said", [
    ({"passphrase": "a long enough passphrase", "again": "another long passphrase"}, "not the same"),
    ({"passphrase": "short", "again": "short"}, "8 characters or more"),
    ({"passphrase": "a long enough passphrase"}, "not what a backup takes"),
    ({"passphrase": "a long enough passphrase", "again": "a long enough passphrase", "folder": "/tmp"}, "not what a backup takes"),
    ({"passphrase": 5, "again": 5}, "not what a backup takes")])
def test_a_passphrase_typed_once_wrong_short_or_with_other_fields_is_a_400_that_writes_nothing(api, body, said):
    refused = api.post("/api/v1/backup", json=body)
    assert refused.status_code == 400 and said in refused.json()["detail"]
    assert list((api.tmp / "folder").iterdir()) == []


def test_staging_reads_the_file_and_says_what_it_holds_and_changes_no_note(api):
    name = back_up(api).json()["name"]
    got = api.post("/api/v1/backup/restore", json={"file": name, "passphrase": PASS})
    assert got.status_code == 200, got.text
    staged = got.json()
    assert staged["staged"]["name"] == name and staged["staged"]["volumes"]["memory"]["files"] == 1
    assert staged["compared"] == {"checked": 1, "matched": 1, "missing": 0, "differ": 0, "already": 1}
    assert (api.tmp / "memory" / "MEMORY.md").read_text() == "I prefer short answers.\n"
    assert api.get("/api/v1/backup/restore").json()["staged"]["name"] == name


def test_the_comparison_is_the_evidence_a_note_changed_or_gone_since_is_counted_not_hidden(api):
    name = back_up(api).json()["name"]
    api.post("/api/v1/backup/restore", json={"file": name, "passphrase": PASS})
    (api.tmp / "memory" / "MEMORY.md").write_text("changed\n")
    assert api.get("/api/v1/backup/restore").json()["compared"] == {"checked": 1, "matched": 0, "missing": 0, "differ": 1, "already": 1}
    (api.tmp / "memory" / "MEMORY.md").unlink()
    assert api.get("/api/v1/backup/restore").json()["compared"] == {"checked": 1, "matched": 0, "missing": 1, "differ": 0, "already": 1}


def test_a_wrong_passphrase_is_refused_and_nothing_is_staged_or_changed(api):
    name = back_up(api).json()["name"]
    wrong = api.post("/api/v1/backup/restore", json={"file": name, "passphrase": "not the passphrase"})
    assert wrong.status_code == 400 and wrong.json()["error"] == "bad_restore" and "Nothing was changed" in wrong.json()["detail"]
    assert api.get("/api/v1/backup/restore").json() == {"staged": None}
    assert "not the passphrase" not in wrong.text


def test_a_name_that_is_not_a_backups_or_a_file_that_is_not_there_is_refused(api):
    assert api.post("/api/v1/backup/restore", json={"file": "../../etc/passwd", "passphrase": PASS}).status_code == 400
    gone = api.post("/api/v1/backup/restore", json={"file": "demo-20260101T000000Z.tar.enc", "passphrase": PASS})
    assert gone.status_code == 503 and "not in the folder" in gone.json()["detail"]


def test_whether_the_console_restarted_since_it_was_staged_is_said(api):
    name = back_up(api).json()["name"]
    api.post("/api/v1/backup/restore", json={"file": name, "passphrase": PASS})
    assert api.get("/api/v1/backup/restore").json()["restarted"] is False
    api.app.state.started_ms = int((os.path.getmtime(api.tmp / "folder" / ".restore-staged.json") + 10) * 1000)
    assert api.get("/api/v1/backup/restore").json()["restarted"] is True


def test_discarding_forgets_what_was_staged_and_nothing_else(api):
    name = back_up(api).json()["name"]
    api.post("/api/v1/backup/restore", json={"file": name, "passphrase": PASS})
    assert api.delete("/api/v1/backup/restore").json() == {"staged": None}
    assert api.get("/api/v1/backup/restore").json() == {"staged": None}
    assert (api.tmp / "folder" / name).exists()

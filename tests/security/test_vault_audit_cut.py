"""A custody trail that was cut while this process runs is never started again from genesis by the
next row.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from core.security import vault_audit

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _trail_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.delenv("OPENASSIST_VAULT_AUDIT_DIR", raising=False)
    vault_audit.named("", "", "")
    yield
    vault_audit.named("", "", "")


def _row(path: str = "custom") -> None:
    vault_audit.audit("get", "providers", path, by="t", who="t", because="t")


def _text() -> str:
    return vault_audit.audit_path().read_text(encoding="utf-8")


def _written_by_another_process() -> None:
    """A trail with one row that THIS process did not write: it has seen nothing of it until it reads it."""
    path = vault_audit.audit_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"ts": "2026-10-21T00:00:00Z", "action": "get", "mount": "providers", "path": "x",
                                "outcome": "ok", "by": "t", "actor": "t", "grant": "t",
                                "prev": vault_audit.CHAIN_GENESIS}) + "\n", encoding="utf-8")


def test_the_first_row_of_a_trail_that_never_existed_creates_it_from_genesis():
    assert not vault_audit.audit_path().parent.exists()
    _row()
    head = vault_audit.trail_head()
    assert head["lines"] == 1
    assert '"prev": "genesis"' in _text(), "a first-ever create starts the chain"
    _row("second")
    assert vault_audit.trail_head()["lines"] == 2 and vault_audit.trail_view(5)["break_at"] is None


def test_a_trail_deleted_after_rows_is_not_created_again_and_the_row_is_refused():
    for name in ("a", "b", "c"):
        _row(name)
    vault_audit.audit_path().unlink()

    with pytest.raises(vault_audit.VaultAuditUnavailable) as refused:
        _row("after-the-cut")
    assert "docs/running/README.md" in str(refused.value) and "A cut custody trail" in str(refused.value), "the refusal says where the recovery is written"
    assert not vault_audit.audit_path().exists(), "the refused row re-created the trail it was refused for"


def test_a_trail_whose_directory_was_removed_with_it_is_not_created_again_either():
    _row()
    shutil.rmtree(vault_audit.audit_path().parent)
    with pytest.raises(vault_audit.VaultAuditUnavailable):
        _row("after-the-cut")
    assert not vault_audit.audit_path().parent.exists(), "the refused row made the directory again"


def test_a_refusal_is_kept_for_every_row_after_it_and_the_trail_stays_cut():
    _row()
    vault_audit.audit_path().unlink()
    for _ in range(3):
        with pytest.raises(vault_audit.VaultAuditUnavailable):
            _row()
    assert not vault_audit.audit_path().exists()


def test_a_trail_emptied_in_place_is_a_cut_too_and_nothing_is_written_into_it():
    for name in ("a", "b"):
        _row(name)
    vault_audit.audit_path().write_text("", encoding="utf-8")
    with pytest.raises(vault_audit.VaultAuditUnavailable):
        _row("after-the-cut")
    assert vault_audit.audit_path().stat().st_size == 0, "a row was written into the emptied trail"


def test_a_trail_put_back_by_the_operator_is_continued_from_its_tail_not_restarted():
    for name in ("a", "b", "c"):
        _row(name)
    kept = _text()
    vault_audit.audit_path().unlink()
    with pytest.raises(vault_audit.VaultAuditUnavailable):
        _row("after-the-cut")

    vault_audit.audit_path().write_text(kept, encoding="utf-8")        # a copy of the trail comes back
    _row("after-the-restore")
    lines = _text().splitlines()
    assert len(lines) == 4 and vault_audit.trail_view(10)["break_at"] is None
    assert '"prev": "genesis"' not in lines[-1] and vault_audit.trail_head()["lines"] == 4


@pytest.mark.parametrize("reader", [
    lambda: vault_audit.trail_view(5),
    lambda: vault_audit.audit_trail(5),
    lambda: vault_audit.trail_head(),
    lambda: vault_audit.last_reads(),
], ids=["trail_view", "audit_trail", "trail_head", "last_reads"])
def test_a_trail_this_process_only_read_is_remembered_as_seen_too(reader):
    """hostd restarts, the console's fold reads the trail, and it is cut before hostd's first row of its own."""
    _written_by_another_process()
    reader()
    vault_audit.audit_path().unlink()
    with pytest.raises(vault_audit.VaultAuditUnavailable):
        _row("after-the-cut")
    assert not vault_audit.audit_path().exists()


def test_a_trail_this_process_never_saw_is_a_fresh_one_whatever_became_of_it():
    """The control for the rule: what is remembered is what was SEEN, so a process that saw nothing starts a chain."""
    _written_by_another_process()
    vault_audit.audit_path().unlink()
    _row("fresh")
    assert vault_audit.trail_head()["lines"] == 1 and '"prev": "genesis"' in _text()


def test_each_trail_path_is_its_own_case(tmp_path, monkeypatch):
    _row()
    vault_audit.audit_path().unlink()
    with pytest.raises(vault_audit.VaultAuditUnavailable):
        _row("cut")
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "another"))      # a different trail, never seen
    _row("first-of-another")
    assert vault_audit.trail_head()["lines"] == 1


def _in_a_new_process(script: str, audit_dir: Path) -> subprocess.CompletedProcess:
    env = {**os.environ, "OPENASSIST_AUDIT_DIR": str(audit_dir), "PYTHONPATH": str(REPO)}
    env.pop("OPENASSIST_VAULT_AUDIT_DIR", None)
    return subprocess.run([sys.executable, "-c", script], cwd=REPO, env=env, capture_output=True, text=True,
                          timeout=120, check=False)


ROW = "vault_audit.audit('get', 'providers', 'p', by='p', who='p', because='p')"


@pytest.mark.slow
def test_a_new_process_on_a_missing_trail_starts_a_chain_and_a_process_that_cut_it_continues_that_chain(tmp_path):
    """A restart forgets what it saw: the owner's way to start a fresh chain after a cut, and the 503 ends with it."""
    audit_dir = tmp_path / "audit"
    _row("a")
    _row("b")
    vault_audit.audit_path().unlink()
    with pytest.raises(vault_audit.VaultAuditUnavailable):
        _row("refused")

    restarted = _in_a_new_process(f"from core.security import vault_audit\n{ROW}\n", audit_dir)
    assert restarted.returncode == 0, restarted.stderr
    assert '"prev": "genesis"' in _text() and vault_audit.trail_head()["lines"] == 1

    _row("after-the-restart")             # this process opens the trail the new one made, and carries on
    assert vault_audit.trail_head()["lines"] == 2 and vault_audit.trail_view(5)["break_at"] is None


@pytest.mark.slow
def test_a_process_that_wrote_the_trail_refuses_after_a_cut_and_the_next_one_starts_it_again(tmp_path):
    audit_dir = tmp_path / "audit"
    script = ("from core.security import vault_audit\n"
              f"{ROW}\n{ROW}\n"
              "vault_audit.audit_path().unlink()\n"
              "try:\n"
              f"    {ROW}\n"
              "except vault_audit.VaultAuditUnavailable:\n"
              "    print('refused', vault_audit.audit_path().exists())\n")
    first = _in_a_new_process(script, audit_dir)
    assert first.returncode == 0, first.stderr
    assert first.stdout.split() == ["refused", "False"], first.stdout

    second = _in_a_new_process(f"from core.security import vault_audit\n{ROW}\n", audit_dir)
    assert second.returncode == 0, second.stderr
    assert vault_audit.trail_head()["lines"] == 1, "the restart's first row creates the trail"

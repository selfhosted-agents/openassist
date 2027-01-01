"""`last_reads()` opens the custody trail once, as `audit()` does, and that one open is both the
check and the read.
"""

from __future__ import annotations

import os

import pytest

from core.security import vault_audit

pytestmark = [pytest.mark.usefixtures("_trail_dir"),
              pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root opens any file")]


def _handed_out() -> None:
    vault_audit.audit("get", "providers", "custom", by="t", who="t", because="t")


def test_a_healthy_trail_still_answers_when_each_name_was_last_handed_out():
    _handed_out()
    vault_audit.audit("put", "providers", "other", by="t", who="t", because="t")
    assert set(vault_audit.last_reads()) == {("providers", "custom")}, "the control: the read still reads"


def test_a_trail_that_is_gone_is_refused_not_read_as_a_trail_in_which_nothing_was_used():
    _handed_out()
    vault_audit.audit_path().unlink()
    with pytest.raises(vault_audit.VaultAuditUnavailable):
        vault_audit.last_reads()
    assert not vault_audit.audit_path().exists(), "the read created the trail it could not find"


def test_a_trail_that_never_existed_is_refused_too():
    with pytest.raises(vault_audit.VaultAuditUnavailable):
        vault_audit.last_reads()
    assert not vault_audit.audit_path().parent.exists()


def test_a_directory_in_the_trails_place_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(vault_audit, "audit_path", lambda: tmp_path)
    with pytest.raises(vault_audit.VaultAuditUnavailable):
        vault_audit.last_reads()


@pytest.mark.parametrize("mode", [0o400, 0o200])
def test_a_trail_the_process_may_only_read_or_only_write_is_refused(mode):
    """Read-only is the case a plain read-open used to answer happily: `audit()` could not append to it."""
    _handed_out()
    vault_audit.audit_path().chmod(mode)
    try:
        with pytest.raises(vault_audit.VaultAuditUnavailable):
            vault_audit.last_reads()
    finally:
        vault_audit.audit_path().chmod(0o600)
    assert set(vault_audit.last_reads()) == {("providers", "custom")}     # CONTROL: the same file, restored


def test_the_check_and_the_read_are_one_open_of_the_trail_with_no_create(monkeypatch):
    _handed_out()
    trail = os.fspath(vault_audit.audit_path())
    opened: list[int] = []
    real = os.open

    def spy(path, flags, *args, **kwargs):
        if os.fspath(path) == trail:
            opened.append(flags)
        return real(path, flags, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "open", spy)
        assert set(vault_audit.last_reads()) == {("providers", "custom")}

    assert len(opened) == 1, f"the trail was opened {len(opened)} times for one read"
    assert opened[0] & os.O_RDWR and opened[0] & os.O_APPEND, "the open must be the one audit() makes"
    assert not opened[0] & os.O_CREAT, "a check that creates the trail hides the one that went missing"


def test_writable_is_the_same_open_and_writes_nothing():
    _handed_out()
    before = vault_audit.trail_head()
    vault_audit.writable()
    assert vault_audit.trail_head() == before
    vault_audit.audit_path().unlink()
    with pytest.raises(vault_audit.VaultAuditUnavailable):
        vault_audit.writable()

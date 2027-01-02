"""`vault_audit.writable()` says whether the custody trail could take a row right now, and writes
none.
"""

from __future__ import annotations

import os

import pytest

from core.security import vault_audit

pytestmark = pytest.mark.usefixtures("_trail_dir")


def test_a_trail_that_takes_rows_is_writable_and_the_check_leaves_none():
    vault_audit.audit("get", "providers", "custom", by="t", who="t", because="t")
    before = vault_audit.trail_head()
    for _ in range(50):
        vault_audit.writable()
    assert vault_audit.trail_head() == before, "asking whether a row could be written wrote one"
    vault_audit.audit("get", "providers", "custom", by="t", who="t", because="t")      # CONTROL: it really can
    assert vault_audit.trail_head()["lines"] == before["lines"] + 1


def test_a_trail_that_does_not_exist_is_not_writable_and_the_check_does_not_create_it(tmp_path):
    assert not vault_audit.audit_path().exists()
    with pytest.raises(vault_audit.VaultAuditUnavailable):
        vault_audit.writable()
    assert not vault_audit.audit_path().exists() and not vault_audit.audit_path().parent.exists(), (
        "a check that creates the trail would hide the one that went missing")


def test_a_directory_in_the_trails_place_is_not_writable(tmp_path, monkeypatch):
    monkeypatch.setattr(vault_audit, "audit_path", lambda: tmp_path)
    with pytest.raises(vault_audit.VaultAuditUnavailable):
        vault_audit.writable()


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root opens any file")
@pytest.mark.parametrize("mode", [0o400, 0o200])
def test_a_trail_the_process_may_only_read_or_only_write_is_not_writable(mode):
    """`audit()` opens the trail to read its last line and append to it, so it needs both; the screen reads it too."""
    vault_audit.audit("get", "providers", "custom", by="t", who="t", because="t")
    vault_audit.audit_path().chmod(mode)
    try:
        with pytest.raises(vault_audit.VaultAuditUnavailable):
            vault_audit.writable()
    finally:
        vault_audit.audit_path().chmod(0o600)
    vault_audit.writable()      # CONTROL: the same file, readable and writable again

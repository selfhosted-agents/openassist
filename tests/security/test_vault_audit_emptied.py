"""A trail emptied in place is a cut for every opener that would answer from it, not only for the
one that writes.
"""

from __future__ import annotations

import os

import pytest

from core.security import vault_audit

pytestmark = pytest.mark.usefixtures("_trail_dir")


def _row(path: str = "custom") -> None:
    vault_audit.audit("get", "providers", path, by="t", who="t", because="t")


@pytest.mark.parametrize("opener", [vault_audit.last_reads, vault_audit.writable], ids=["last_reads", "writable"])
def test_a_trail_emptied_after_rows_is_refused_by_the_openers_that_do_not_write(opener):
    _row()
    opener()                                               # control: with its rows in it, the trail opens
    vault_audit.audit_path().write_text("", encoding="utf-8")
    with pytest.raises(vault_audit.VaultAuditUnavailable) as refused:
        opener()
    assert "emptied" in str(refused.value)
    assert vault_audit.audit_path().stat().st_size == 0, "the check wrote into the emptied trail"


def test_a_refused_check_leaves_no_descriptor_open():
    _row()
    vault_audit.audit_path().write_text("", encoding="utf-8")
    before = len(os.listdir("/dev/fd"))
    for _ in range(20):
        with pytest.raises(vault_audit.VaultAuditUnavailable):
            vault_audit.writable()
    assert len(os.listdir("/dev/fd")) <= before, "a refused check leaked its descriptor"


def test_an_empty_trail_this_process_never_saw_with_rows_is_still_a_trail_that_takes_a_row():
    path = vault_audit.audit_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")                  # a fresh install that touched the file
    vault_audit.writable()                                  # nothing seen, nothing to compare against
    _row()
    assert vault_audit.trail_head()["lines"] == 1

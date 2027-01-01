"""`approval_detail`'s `editable`: the card offers the editor only where `prepare_amendment` would
accept the edit, so a newest checkpoint that disagrees with the row about which tool is waiting
(or names none) offers nothing.
"""

from __future__ import annotations

import pytest

from core.agent.loop import replay as replay_mod
from core.security.approvals import AmendmentRefused, approval_detail, prepare_amendment
from tests.doubles import fresh_db
from tests.security.test_edit_before_approve import _paused_run

ARGS = {"command": "git push origin main"}


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    c = fresh_db(tmp_path / "openassist.db")
    yield c
    c.close()


def _held_on(conn, checkpoint: dict, *, row_span: str | None, spooled: bool = False) -> int:
    approval_id = _paused_run(conn, held=spooled)
    conn.execute("UPDATE approvals SET span_id = ? WHERE id = ?", (row_span, approval_id))
    conn.commit()
    replay_mod.checkpoint(conn, "trace-edit", "pending_approval",
                          {**checkpoint, "approval_id": approval_id})
    return approval_id


def _refused(conn, approval_id) -> bool:
    row = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
    held = replay_mod.last_checkpoint(conn, "trace-edit", "pending_approval")
    try:
        prepare_amendment(row=row, checkpoint=held, amended=ARGS)
    except AmendmentRefused:
        return True
    return False


@pytest.mark.parametrize("checkpoint, row_span", [
    ({"tool": "Write", "span_id": "toolu_other", "arguments": {"path": "x"}}, None),
    ({"tool": "Write", "span_id": "toolu_edit", "arguments": {"path": "x"}}, "toolu_edit"),
    ({"tool": "", "span_id": "toolu_edit", "arguments": ARGS}, "toolu_edit"),
    ({"span_id": "toolu_edit", "arguments": ARGS}, "toolu_edit"),
], ids=["other-tool-other-span", "other-tool-same-span", "empty-tool", "no-tool"])
def test_a_checkpoint_the_endpoint_would_refuse_offers_no_editor(conn, checkpoint, row_span):
    approval_id = _held_on(conn, checkpoint, row_span=row_span)
    detail = approval_detail(conn, approval_id)
    assert _refused(conn, approval_id)
    assert detail["editable"] is False
    assert detail["arguments"] is None


def test_the_spooled_arguments_are_not_offered_past_a_checkpoint_that_disagrees(conn):
    approval_id = _held_on(conn, {"tool": "Write", "span_id": "toolu_edit"},
                           row_span="toolu_edit", spooled=True)
    detail = approval_detail(conn, approval_id)
    assert _refused(conn, approval_id)
    assert (detail["editable"], detail["arguments"]) == (False, None)


def test_a_passing_twin_proves_an_agreeing_checkpoint_still_offers_the_editor(conn):
    approval_id = _held_on(conn, {"tool": "Bash", "span_id": "toolu_edit", "arguments": ARGS},
                           row_span="toolu_edit")
    detail = approval_detail(conn, approval_id)
    assert not _refused(conn, approval_id)
    assert detail["editable"] is True
    assert detail["arguments"] == ARGS


@pytest.mark.parametrize("rule", ["PLUGIN:install", "PLUGIN:update", "PROVIDER:endpoint", "TASK:run", "MODEL:delete", "cloud-ask-needs-grant"])
def test_a_card_that_acts_on_the_tap_offers_no_editor_whatever_pause_the_agent_wrote_under_it(conn, rule):
    """A card that installs, grants an endpoint, starts a task, or is of a retired kind, holds no tool call."""
    approval_id = _held_on(conn, {"tool": "Bash", "span_id": "toolu_edit", "arguments": ARGS}, row_span="toolu_edit")
    conn.execute("UPDATE approvals SET rule = ? WHERE id = ?", (rule, approval_id))
    conn.commit()
    detail = approval_detail(conn, approval_id)
    assert _refused(conn, approval_id)
    assert (detail["editable"], detail["arguments"]) == (False, None)

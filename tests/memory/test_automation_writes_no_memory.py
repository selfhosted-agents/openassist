"""A conversation a machine started (a walk, a test, a bench) never writes the owner's memory (test chats once wrote lines into the owner's daily note, and curation then promoted fixture facts into area notes as
the owner's own)."""

from __future__ import annotations

import pytest

from core import chat as chat_mod
from core.memory.adapters import folder
from core.memory.adapters import looptools as memory_tools
from core.sessions import automation
from core.sessions import store as sessions_mod
from tests.doubles import parent_run


def _chat(conn, attribution: str | None) -> tuple[str, str]:
    session = sessions_mod.create(conn, title="c", attribution=attribution, overhead=attribution in ("smoke", "test_poke")).id
    return session, parent_run(conn, session)


def _today(conn) -> list:
    return folder.claims(f"memory/{folder.today()}.md")


@pytest.mark.parametrize("attribution", ["test_poke", "smoke"])
def test_a_machines_chat_writes_nothing_with_memory_write(mem, attribution):
    _, run = _chat(mem, attribution)
    said = memory_tools.handle("memory_write", {"text": "The owner's tea is oolong."}, conn=mem, trace_id=run)
    assert "Nothing was written" in said and "automation" in said, said
    assert _today(mem) == [] and mem.execute("SELECT COUNT(*) FROM memory_writes").fetchone()[0] == 0


def test_a_machines_chat_cannot_edit_the_head_either(mem):
    _, run = _chat(mem, "test_poke")
    said = memory_tools.handle("memory_edit_head", {"action": "append", "new_text": "The owner's tea is oolong."}, conn=mem, trace_id=run)
    assert "Nothing was written" in said, said
    assert mem.execute("SELECT COUNT(*) FROM memory_writes").fetchone()[0] == 0


def test_a_background_task_of_a_machines_chat_writes_nothing(mem):
    _, parent = _chat(mem, "test_poke")
    child = parent_run(mem)
    with mem:
        mem.execute("UPDATE runs SET parent_trace_id = ? WHERE trace_id = ?", (parent, child))
    said = memory_tools.handle("memory_write", {"text": "The owner's tea is oolong."}, conn=mem, trace_id=child)
    assert "Nothing was written" in said and _today(mem) == []


def test_remember_in_a_machines_chat_keeps_nothing_and_the_turn_is_told(mem):
    session, run = _chat(mem, "test_poke")
    said = chat_mod._do_what_was_asked(mem, "Remember this: the boat is called Falcon", trace_id=run, session_id=session)
    assert _today(mem) == [] and "nothing was kept" in said.lower(), said


def test_negative_control_an_unmarked_chat_still_writes(mem):
    session, run = _chat(mem, None)
    said = memory_tools.handle("memory_write", {"text": "The owner's tea is oolong."}, conn=mem, trace_id=run)
    assert said.startswith("Kept in"), said
    chat_mod._do_what_was_asked(mem, "Remember this: the boat is called Falcon", trace_id=run, session_id=session)
    assert len(_today(mem)) == 2


def test_a_run_with_no_conversation_is_not_taken_for_a_machines(mem):
    assert not automation.by_automation(mem, trace_id=parent_run(mem))
    assert not automation.by_automation(mem, trace_id="no-such-run")
    assert not automation.by_automation(mem, session_id="no-such-session")


def test_reads_still_work_in_a_machines_chat(mem):
    _, run = _chat(mem, "test_poke")
    said = memory_tools.handle("memory_search", {"query": "tea"}, conn=mem, trace_id=run)
    assert "automation" not in said, said

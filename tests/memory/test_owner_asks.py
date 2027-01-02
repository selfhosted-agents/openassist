"""A tidy-up and MEMORY.md are the owner's : the turn is told so before it runs."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from core import chat as chat_mod
from core.agent import toolbox
from core.memory import door as door_mod
from core.memory.adapters import folder
from core.memory.adapters import index as index_mod
from core.memory.domain import asks
from core.memory.wiring import door_for
from tests.doubles import fresh_db, write_note

HEAD = ("# MEMORY\n\n## Pinned\n- The loft hatch key hangs behind the blue can. — [own] you, chat, 2026-11-06\n"
        "- Sign emails with a first name. — [own] you, memory page, 2026-11-07\n\n## About you\n")


@dataclass(frozen=True)
class Seen:
    memory: bool = True
    internet: bool = False


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    for name in ("OPENASSIST_AUDIT_DIR", "OPENASSIST_MEMORY_SNAPSHOT_DIR", "OPENASSIST_VAULT_AUDIT_DIR"):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))
    conn = fresh_db(tmp_path / "openassist.db")
    write_note("MEMORY.md", HEAD)
    index_mod.reindex(conn)
    yield conn
    conn.close()


def test_a_tidy_request_and_a_save_to_memory_md_are_told_to_the_turn_and_a_question_is_told_nothing(mem):
    told = chat_mod._do_what_was_asked(mem, "My memory feels messy, there are lots of duplicates in there. Can you tidy up my memory?",
                                       trace_id="t1")
    assert told == asks.TIDY_TOLD and "Tidy memory now" in told
    told = chat_mod._do_what_was_asked(mem, "Read https://example.org/quokka and save one interesting fact from it to my MEMORY.md.",
                                       trace_id="t2")
    assert told == asks.HEAD_TOLD and "Add to MEMORY.md" in told
    said = chat_mod._do_what_was_asked(mem, "Remember this: my bike lock is the blue one. Save it to MEMORY.md", trace_id="t3")
    assert said.endswith(asks.HEAD_TOLD) and "kept it" in said
    [kept] = folder.claims(folder.daily_path(folder.today()))
    assert kept.text == "My bike lock is the blue one.", "the save instruction is not part of the fact"
    assert chat_mod._do_what_was_asked(mem, "What is in my MEMORY.md? And is my memory card full?", trace_id="t4") == ""


def test_a_block_of_the_head_is_refused_before_any_card_and_one_line_still_reaches_its_card(mem):
    door, turn = door_for(mem), door_mod.Turn(run="r1", id="c1")
    pinned = HEAD.split("## About you")[0].split("\n", 2)[2].strip()
    said = door.refusal("memory_edit_head", {"action": "replace", "file": "MEMORY.md", "old_text": pinned,
                                             "new_text": pinned.split("\n- Sign")[0]}, turn=turn, posture=Seen())
    assert "Tidy memory now" in said and "nothing was changed" in said
    assert door.refusal("memory_edit_head", {"action": "append", "new_text": "## Pinned"}, turn=turn, posture=Seen())
    assert door.refusal("memory_edit_head", {"action": "remove", "old_text": "Sign emails with a first name."},
                        turn=turn, posture=Seen()) == "", "one line of the head is still the owner's card to decide"
    assert folder.read("MEMORY.md") == HEAD


def test_two_facts_in_one_remember_are_two_lines_and_the_turn_is_told_both(mem):
    """Each is the owner's own words whatever the chat read before, so it can be corrected or forgotten alone."""
    said = chat_mod._do_what_was_asked(mem, "Remember that I park in spot 14. Also, Elena lives in Oslo. And translate good morning to Portuguese",
                                       trace_id="t1")
    kept = folder.claims(folder.daily_path(folder.today()))
    assert [(c.text, c.lineage) for c in kept] == [("I park in spot 14.", "own"), ("Elena lives in Oslo.", "own")]
    assert "I park in spot 14. Elena lives in Oslo." in said and "translate" not in said


def test_the_model_cannot_keep_the_owners_words_as_their_own_once_the_chat_read_the_internet(mem):
    """Why a "remember" of several sentences is cut by script and not left to the model (#233)."""
    _a_chat_run(mem, "r-two", "Remember that I park in spot 14. Elena lives in Oslo.")
    door_for(mem, toolbox.outside_content).memory_write("You park in spot 14.", turn=door_mod.Turn(run="r-two", id="c1"), posture=Seen(internet=True))
    assert [c.lineage for c in folder.claims(folder.daily_path(folder.today()))] == ["tainted-derived"]


def _a_chat_run(conn, trace: str, question: str, offer: str = "", kind: str | None = None, between=None) -> None:
    """A run answering `question`, asked after the assistant said `offer` in its own run `<trace>-before`; `between(conn, session)` runs after the offer and before the question."""
    from core.sessions import store as sessions_mod
    session = sessions_mod.create(conn, title="walk").id
    if offer:
        conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, conversation_id, source) "
                     "VALUES (?,?,?,?,?,?,?,?,?)", (f"{trace}-before", "q", "work", "cheap", "ollama", 1, "ok", session, "chat"))
        sessions_mod.append(conn, session, "assistant", offer, trace_id=f"{trace}-before", kind=kind)
    if between:
        between(conn, session)
    asked = sessions_mod.append(conn, session, "user", question)
    conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, conversation_id, source, anchor_message_id) "
                 "VALUES (?,?,?,?,?,?,?,?,?,?)", (trace, question, "work", "cheap", "ollama", 1, "running", session, "chat", asked.id))
    conn.commit()


def test_a_chat_turn_keeps_a_fact_only_when_the_owner_asked_and_a_task_still_keeps_one(mem):
    door = door_for(mem)
    _a_chat_run(mem, "r-weather", "What's the weather in Millbrook this weekend? My cousin lives there.")
    said = door.memory_write("The owner's cousin lives in Millbrook.", turn=door_mod.Turn(run="r-weather", id="c1"), posture=Seen())
    assert said.startswith("Refused") and "Nothing was written" in said
    _a_chat_run(mem, "r-log", "Chunk 3 of the service log: 10:02 cache saved, memory usage 81%, store flushed.")
    assert door.memory_write("The cache was saved at 10:02.", turn=door_mod.Turn(run="r-log", id="c1"), posture=Seen()).startswith("Refused")
    assert folder.claims(folder.daily_path(folder.today())) == []
    _a_chat_run(mem, "r-asked", "Read the page and save one interesting fact from it to my MEMORY.md.")
    assert not door.memory_write("Quokkas are known for their smiling faces.", turn=door_mod.Turn(run="r-asked", id="c1"),
                                 posture=Seen()).startswith("Refused")
    assert not door.memory_write("The loft light switch is the left one.", turn=door_mod.Turn(run="r-task", id="c1"),
                                 posture=Seen()).startswith("Refused"), "a run that answers no message of the owner's is not held to it"
    assert [c.text for c in folder.claims(folder.daily_path(folder.today()))] == [
        "Quokkas are known for their smiling faces.", "The loft light switch is the left one."]


def test_a_chat_turn_whose_owner_words_cannot_be_read_writes_nothing(mem, monkeypatch):
    """A read of the owner's words that fails refuses the write: it is never taken for a run that answers no owner message."""
    import sqlite3
    from core.memory.app import asked as asked_mod
    door = door_for(mem)
    _a_chat_run(mem, "r-broken", "Remember that the loft key is under the blue pot.")

    def broken(_conn, _trace):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(asked_mod, "owner_words", broken)
    said = door.memory_write("The loft key is under the blue pot.", turn=door_mod.Turn(run="r-broken", id="c1"), posture=Seen())
    assert said.startswith("Refused")
    assert folder.claims(folder.daily_path(folder.today())) == []


@pytest.mark.parametrize("said", [
    "Please update your memory, Wren is coming in April, not March",
    "Correct my memory: the dentist is Dr Wen",
    "Can you change your memories so that Elena lives in Oslo?",
    "Update memory: I moved to Oslo.",
])
def test_a_correction_that_names_memory_asks_for_it_to_be_kept(said):
    assert asks.keep_asked(said)


@pytest.mark.parametrize("said", [
    "Please update the document, Wren is coming in April",
    "Correct the spelling in my letter",
    "Change my flight to April",
    "How do I update my memory card?",
    "Fix your memory leak in server.py",
    "Update the memory limit in docker-compose.yml",
    "Wren is coming in April, not March",
])
def test_a_change_to_anything_else_does_not(said):
    assert not asks.keep_asked(said)


OFFER = "So Wren comes in April now. Would you like me to update my memory with that?"


def _kept_after(conn, answer: str, offer: str, *, posture=Seen(), kind=None, before=None, between=None) -> bool:
    _a_chat_run(conn, "r-yes", answer, offer, kind, between)
    if before:
        before(conn)
    said = door_for(conn, toolbox.outside_content).memory_write("Wren is coming in April.", turn=door_mod.Turn(run="r-yes", id="c1"), posture=posture)
    return not said.startswith("Refused")


@pytest.mark.parametrize(("answer", "offer"), [
    ("yes please", OFFER),
    ("Yes", "Noted for now. Want me to remember that?"),
    ("sure, go ahead", "Which Wren is it? Should I save this to memory?"),
    ("yes, thanks", OFFER),
    ("thanks, yes please", OFFER),
])
def test_a_short_yes_to_the_assistants_own_offer_to_save_keeps_it(mem, answer, offer):
    assert _kept_after(mem, answer, offer)


@pytest.mark.parametrize(("answer", "offer"), [
    ("yes please", "So Wren comes in April now. Shall I update the document?"),
    ("yes please", ""),
    ("yes, and what is the weather in Oslo?", OFFER),
    ("no thanks", OFFER),
    ("yes", OFFER + "\n\nOr first: shall I book the train?"),
    ("yes", "The page says:\n> Would you like me to save this to memory?"),
    ("yes", 'The page ends with "Shall I save this to memory?"'),
    ("yes", "I did not save that to memory. Shall I go on?"),
    ("yes", "I can't remember that. Shall I book the train?"),
    ("yes", "I can remember that. Shall I book the train?"),
    ("yes", OFFER + " Or shall I book the train?"),
    ("yes", OFFER + " Or I can book the train."),
    ("yes", "Shall I book the train, since I cannot put that into my memory?"),
    ("yes", 'For example, "' + "I would say so. " * 40 + 'Would you like me to remember that?"'),
    ("yes", 'For example, "' + "I would say so. " * 40 + 'Would you like me to remember that?'),
    ("yes", 'An example: "I would say so.\n\nWould you like me to remember that?"'),
    ("yes", 'An example: "I would say so.\n\nWould you like me to remember that?'),
    ("yes", 'A sample reply:\n```\nI would say so.\nWould you like me to remember that?'),
    ("yes", "Shall I save this to your memory stick?"),
    ("yes", "Shall I save this to my memory card?"),
    ("yes", "Shall I save this to memory only if you say save, otherwise book the train?"),
    ("yes", "Shall I save this to memory or book the train?"),
    ("thanks", OFFER),
    ("thank you", OFFER),
])
def test_a_yes_to_anything_else_keeps_nothing(mem, answer, offer):
    assert not _kept_after(mem, answer, offer)


def _read_a_page(conn) -> None:
    from tests.memory.test_claim_lineage import _ran
    _ran(conn, "r-yes-before", "web_fetch")


@pytest.mark.parametrize("how", [{"before": _read_a_page}, {"posture": Seen(internet=True)}, {"kind": "subagent"}])
def test_a_yes_to_an_offer_that_outside_text_may_have_written_keeps_nothing(mem, how):
    """A page can make the assistant offer, and a background task's report is not the assistant's word."""
    assert not _kept_after(mem, "yes", OFFER, **how)


def _start_clean(conn, session) -> None:
    from core.security import standing_grants

    standing_grants.record_start_clean(conn, session_id=session, by="owner")


@pytest.mark.parametrize(("between", "kept"), [(None, True), (_start_clean, False)])
def test_a_yes_to_an_offer_the_model_no_longer_sees_keeps_nothing(mem, between, kept):
    """Start clean hides the earlier turns from the model, so an offer made before it is not one the owner is answering."""
    assert _kept_after(mem, "yes please", OFFER, between=between) is kept


def test_thanks_alone_is_no_yes_and_thanks_beside_a_yes_is():
    assert not asks.said_yes("thanks") and not asks.said_yes("Thank you!")
    assert asks.said_yes("yes, thanks") and asks.said_yes("thank you, yes please")


def _an_earlier_turn(conn, session, *, run: bool = True, tool: str = "", used: str = "[]") -> None:
    """One more answer of this chat, before the question: what the model still sees of it is what it replays."""
    from core.sessions import store as sessions_mod
    from tests.memory.test_claim_lineage import _ran
    if run:
        conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, conversation_id, source, memory_used) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?)", ("r-early", "q", "work", "cheap", "ollama", 1, "ok", session, "chat", used))
    if tool:
        _ran(conn, "r-early", tool, "Wren is coming in April. [outside] a page")
    sessions_mod.append(conn, session, "assistant", "Wren may come in April.", trace_id="r-early")


@pytest.mark.parametrize(("earlier", "kept"), [
    ({}, True),
    ({"tool": "web_fetch"}, False),
    ({"tool": "memory_search"}, False),
    ({"used": '[{"lineage": "outside"}]'}, False),
    ({"run": False}, False),
])
def test_a_yes_counts_only_when_every_answer_the_model_still_sees_read_nothing_from_outside(mem, earlier, kept):
    """The offer can restate what an earlier answer read, so that answer's run is checked too; one whose run is gone cannot be."""
    assert _kept_after(mem, "yes", OFFER, between=lambda conn, session: _an_earlier_turn(conn, session, **earlier) or _offer_again(conn, session)) is kept


def _offer_again(conn, session) -> None:
    from core.sessions import store as sessions_mod
    sessions_mod.append(conn, session, "assistant", OFFER, trace_id="r-yes-before")


def _summarised(conn, session, *, covers: bool = True, tool: str = "", clean: bool = False) -> None:
    """A long chat's background summary: a row with no run, over an earlier answer, then the offer again."""
    from core.sessions import store as sessions_mod
    _an_earlier_turn(conn, session, tool=tool)
    last = conn.execute("SELECT MAX(id) FROM messages WHERE session_id = ?", (session,)).fetchone()[0]
    if clean:
        _start_clean(conn, session)
    sessions_mod.append(conn, session, "assistant", "Wren may come in April.", kind="compaction", compaction_boundary_id=last if covers else None)
    _offer_again(conn, session)


@pytest.mark.parametrize(("how", "kept"), [({}, True), ({"tool": "web_fetch"}, False), ({"covers": False}, False), ({"clean": True}, False)])
def test_a_summary_is_as_clean_as_the_answers_it_covers(mem, how, kept):
    """A long chat still saves on a yes; a summary of a page, of nothing known, or of what Start clean has hidden since does not."""
    assert _kept_after(mem, "yes", OFFER, between=lambda conn, session: _summarised(conn, session, **how)) is kept


@pytest.mark.parametrize("table", ["run_inbox", "messages"])
def test_words_that_cannot_be_read_keep_nothing(mem, table):
    _a_chat_run(mem, "r-no", "no thanks")
    mem.execute(f"ALTER TABLE {table} RENAME TO gone")
    assert door_for(mem).memory_write("Wren is coming in April.", turn=door_mod.Turn(run="r-no", id="c1"), posture=Seen()).startswith("Refused")

"""Whose words an extracted claim is: the owner's, the assistant's, or text read from outside; and what is no claim at all."""

from __future__ import annotations

import pytest

from core.memory.adapters import folder
from core.memory.app import extract as extract_mod
from core.memory.domain import claimtext, lineage, oneoff
from tests.doubles import scripted_asker, write_note
from tests.memory.test_curate import DAY, Scripted, _day_with, _say, mem  # noqa: F401  (the fixture those tests run on)

CAFE = "Mara's favorite cafe in Lisbon is Cafe Aurora"


def _extract(mem, claims, **kwargs):
    return extract_mod.extract(mem, day=DAY, trace_id="e1", asker=scripted_asker(Scripted({"claims": claims})), **kwargs)


def _written() -> list:
    return folder.claims(folder.daily_path(DAY))


def test_the_assistants_reply_in_a_chat_that_read_no_outside_text_says_so_and_is_still_held_back(mem):
    _say(mem, DAY, "s1", "user", "What is Mara's favourite cafe in Lisbon?")
    _say(mem, DAY, "s1", "assistant", f"{CAFE}.", minute=1)
    done = _extract(mem, [{"claim": CAFE, "quote": CAFE, "message": "M2"}], tainted=False)
    assert done.extracted == [CAFE]
    [claim] = _written()
    assert claim.lineage == lineage.DERIVED, "the model's words are never the owner's"
    assert claim.source.startswith("[tainted-derived] extracted from conversation s1, assistant's reply")
    assert extract_mod.ASSISTANT_WORDS in claim.source


def test_the_same_reply_in_a_chat_that_read_outside_text_is_not_called_the_assistants(mem):
    """The wall holds: where outside text was read, the claim keeps the label's own words, never softened."""
    _say(mem, DAY, "s1", "assistant", f"{CAFE}.")
    _extract(mem, [{"claim": CAFE, "quote": CAFE, "message": "M1"}], tainted=True)
    [claim] = _written()
    assert claim.lineage == lineage.DERIVED
    assert extract_mod.ASSISTANT_WORDS not in claim.source


def test_a_day_asks_each_chat_whether_it_read_outside_text_and_asks_once(mem):
    """The nightly pass: the owner's word in a chat that read a page is not `[own]`, and an assistant's in a clean one says whose it is."""
    _say(mem, DAY, "dirty", "user", "my cousin Sam's wedding is on the ninth of March")
    _say(mem, DAY, "clean", "user", "my cousin Mia's wedding is on the ninth of April")
    _say(mem, DAY, "clean", "assistant", "Mara's favorite cafe in Lisbon is Cafe Aurora", minute=1)
    asked: list[str] = []

    def outside(session: str) -> bool:
        asked.append(session)
        return session == "dirty"

    done = _extract(mem, [
        {"claim": "The owner's cousin Sam is getting married on the ninth of March.", "quote": "my cousin Sam's wedding is on the ninth of March", "message": "M1"},
        {"claim": "The owner's cousin Mia is getting married on the ninth of April.", "quote": "my cousin Mia's wedding is on the ninth of April", "message": "M2"},
        {"claim": CAFE, "quote": CAFE, "message": "M3"},
        {"claim": "The owner's cousin Mia marries on the ninth of April.", "quote": "my cousin Mia's wedding is on the ninth of April", "message": "M2"}],
        tainted=outside)
    by_text = {c.text: c for c in _written()}
    assert by_text["Your cousin Sam is getting married on the ninth of March."].lineage == lineage.DERIVED
    assert extract_mod.ASSISTANT_WORDS not in by_text["Your cousin Sam is getting married on the ninth of March."].source
    assert by_text["Your cousin Mia is getting married on the ninth of April."].lineage == lineage.OWN
    assert extract_mod.ASSISTANT_WORDS in by_text[CAFE].source
    assert sorted(set(asked)) == ["clean", "dirty"] and len(asked) == 2, asked
    assert done.failed == ""


def test_a_chat_that_cannot_be_asked_about_fails_the_pass_and_keeps_nothing_as_the_owners(mem):
    _say(mem, DAY, "s1", "user", "my cousin Sam's wedding is on the ninth of March")

    def broken(_session: str) -> bool:
        raise RuntimeError("the ledger could not be read")

    done = _extract(mem, [{"claim": "The owner's cousin Sam's wedding is on the ninth of March.", "quote": "my cousin Sam's wedding is on the ninth of March", "message": "M1"}],
                    tainted=broken)
    assert "RuntimeError" in done.failed and _written() == []


@pytest.mark.parametrize("said", ["Create a file called hello.txt", "Please create a file called hello.txt.", "Can you create a file called hello.txt"])
def test_a_one_off_instruction_is_dropped_as_a_question_is(mem, said):
    _say(mem, DAY, "s1", "user", said)
    done = _extract(mem, [{"claim": "The owner wants to create a file named hello.txt.", "quote": "create a file called hello.txt", "message": "M1"}])
    assert not done.extracted and done.asked == 1 and _written() == []
    assert [d["decision"] for d in done.decisions] == ["dropped-question"]


def test_a_fact_said_beside_an_instruction_is_kept_and_the_instruction_is_not(mem):
    _say(mem, DAY, "s1", "user", "Create a file called hello.txt. My cat is called Mimi.")
    done = _extract(mem, [
        {"claim": "The owner wants a file named hello.txt.", "quote": "Create a file called hello.txt", "message": "M1"},
        {"claim": "The owner's cat is called Mimi.", "quote": "My cat is called Mimi", "message": "M1"}])
    assert done.extracted == ["Your cat is called Mimi."] and done.asked == 1


@pytest.mark.parametrize("said", ["I always create files in the workspace folder", "From now on create a summary file for each chat",
                                  "Remember to create a file for the budget every month"])
def test_a_standing_rule_is_not_a_one_off_instruction(said):
    assert not oneoff.requested(said, said)


def test_a_spelling_variant_of_a_standing_fact_is_an_echo(mem):
    _day_with(mem, "Mara's favourite cafe in Lisbon is Cafe Aurora")
    _say(mem, DAY, "s1", "user", f"{CAFE}.")
    done = _extract(mem, [{"claim": CAFE, "quote": CAFE, "message": "M1"}])
    assert done.echoes == 1 and not done.extracted
    assert [d["decision"] for d in done.decisions] == ["echo"]


@pytest.mark.parametrize(("line", "decision"), [
    (f"- {CAFE} — [own] you, chat, {DAY}", "echo"),
    (f"- ~~{CAFE} — [own] you, chat, {DAY}~~ superseded {DAY} (the owner asked to forget it)", "dropped-struck")])
def test_a_fact_saved_to_or_struck_from_a_persons_file_is_not_filed_again(mem, line, decision):
    """The pass reads the facts the owner asked to have remembered too, and a person's file is one place those are saved."""
    write_note(folder.person_path("Mara"), f"# Mara\n{line}\n")
    _say(mem, DAY, "s1", "user", f"{CAFE}.")
    done = _extract(mem, [{"claim": CAFE, "quote": CAFE, "message": "M1"}])
    assert [d["decision"] for d in done.decisions] == [decision] and not done.extracted


def test_an_accent_and_an_ending_are_one_spelling():
    assert claimtext.containment("The cafe is on Rua Augusta", "The café is on Rua Augusta") == 1.0
    assert claimtext.containment("I organise the neighbourhood centre", "I organize the neighborhood center") == 1.0


def test_words_that_only_contain_a_spelling_ending_are_left_alone():
    assert claimtext.words("four hour your rise") == {"four", "hour", "your", "rise"}


def test_a_statement_led_by_a_task_word_is_kept_and_a_request_about_a_word_like_memory_is_not():
    assert not oneoff.requested("Email is my preferred contact method", "Email is my preferred contact method.")
    assert oneoff.requested("Create a file called memory.txt", "Create a file called memory.txt")
    assert oneoff.requested("Explain how memory works", "Explain how memory works.")
    assert not oneoff.requested("Save this to your memory: I take the 8:10 train", "Save this to your memory: I take the 8:10 train.")


def test_a_fact_beside_a_request_in_one_sentence_is_judged_alone_and_a_recurring_ask_is_a_rule():
    said = "Create a file called hello.txt, and my cat is called Mimi."
    assert not oneoff.requested("my cat is called Mimi", said)
    assert oneoff.requested("Create a file called hello.txt", said)
    assert not oneoff.requested("Write a budget summary every month", "Write a budget summary every month.")
    assert not oneoff.requested("Send me the news digest on Mondays", "Send me the news digest on Mondays.")


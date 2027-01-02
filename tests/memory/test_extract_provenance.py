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



TRIP = "I'm planning a 4 day trip to Oslo in May"
CHANGE = "actually 6 days, and Bergen, not Oslo"
BERGEN = "You are planning a 6 day trip to Bergen in May."


def _two_messages(mem, *, between: str | None = None, role: str = "user") -> None:
    _say(mem, DAY, "s1", "user", TRIP)
    if between:
        _say(mem, DAY, "s1", "assistant", between, minute=1)
    _say(mem, DAY, "s1", role, CHANGE, minute=2)


def _trip(message: str, **also) -> list[dict]:
    return [{"claim": BERGEN.rstrip("."), "quote": TRIP, "message": "M1",
             "also": [{"quote": CHANGE, "message": message}], **also}]


def test_a_fact_told_over_two_owner_messages_is_filed_as_theirs(mem):
    _two_messages(mem, between="Oslo in May is lovely. How many people?")
    done = _extract(mem, _trip("M3"), tainted=False)
    assert done.extracted == [BERGEN.rstrip(".")] and [d["decision"] for d in done.decisions] == ["extracted"]
    [claim] = _written()
    assert claim.lineage == lineage.OWN and claim.source.startswith("[own] extracted from conversation s1")


def test_the_same_fact_in_a_chat_that_read_outside_text_is_filed_as_doubtful(mem):
    _two_messages(mem)
    _extract(mem, _trip("M2"), tainted=True)
    assert [c.lineage for c in _written()] == [lineage.DERIVED]


def test_a_second_quote_taken_from_an_assistant_message_is_refused(mem):
    _say(mem, DAY, "s1", "user", TRIP)
    _say(mem, DAY, "s1", "assistant", CHANGE, minute=1)
    done = _extract(mem, _trip("M2"))
    assert not done.extracted and done.ungrounded == 1 and _written() == []
    assert [d["decision"] for d in done.decisions] == ["dropped-ungrounded"]


def test_a_claim_whose_first_quote_is_the_assistants_keeps_exactly_one_quote(mem):
    _say(mem, DAY, "s1", "assistant", TRIP)
    _say(mem, DAY, "s1", "user", CHANGE, minute=1)
    done = _extract(mem, _trip("M2"))
    assert not done.extracted and [d["decision"] for d in done.decisions] == ["dropped-ungrounded"]


def test_quotes_from_owner_messages_with_another_between_them_are_refused(mem):
    _say(mem, DAY, "s1", "user", TRIP)
    _say(mem, DAY, "s1", "user", "Can you recommend a good cafe near the fjord?", minute=1)
    _say(mem, DAY, "s1", "user", CHANGE, minute=2)
    done = _extract(mem, _trip("M3"))
    assert not done.extracted and [d["decision"] for d in done.decisions] == ["dropped-ungrounded"]


def test_quotes_from_two_conversations_are_refused(mem):
    _say(mem, DAY, "s1", "user", TRIP)
    _say(mem, DAY, "s2", "user", CHANGE, minute=1)
    assert [d["decision"] for d in _extract(mem, _trip("M2")).decisions] == ["dropped-ungrounded"]


def test_a_claim_the_joined_quotes_do_not_carry_is_still_refused(mem):
    _two_messages(mem)
    done = _extract(mem, [{"claim": "You are buying a house in Lisbon in October.", "quote": TRIP, "message": "M1",
                           "also": [{"quote": CHANGE, "message": "M2"}]}])
    assert not done.extracted and [d["decision"] for d in done.decisions] == ["dropped-ungrounded"]


def test_a_quote_that_is_not_in_its_own_message_is_refused(mem):
    _two_messages(mem)
    done = _extract(mem, [{"claim": BERGEN.rstrip("."), "quote": TRIP, "message": "M1",
                           "also": [{"quote": CHANGE, "message": "M1"}]}])
    assert not done.extracted and [d["decision"] for d in done.decisions] == ["dropped-ungrounded"]


def test_no_more_than_two_more_quotes_are_accepted(mem):
    _two_messages(mem)
    more = {"quote": CHANGE, "message": "M2"}
    done = _extract(mem, [{"claim": BERGEN.rstrip("."), "quote": TRIP, "message": "M1", "also": [more, more, more]}])
    assert not done.extracted


def _joined(mem, first: str, second: str, claim: str):
    _say(mem, DAY, "s1", "user", first)
    _say(mem, DAY, "s1", "user", second, minute=1)
    return _extract(mem, [{"claim": claim, "quote": first, "message": "M1", "also": [{"quote": second, "message": "M2"}]}])


@pytest.mark.parametrize(("first", "second", "claim"), [
    # two facts about two people, joined into a third the owner never said
    ("My sister is visiting next week.", "My boss lives in Paris.", "Your sister lives in Paris"),
    # a second message about something else that adds nothing to the claim
    (TRIP, "Bring an umbrella to the station.", "You are planning a 4 day trip to Oslo in May."),
    # related, and still adding nothing to the claim
    (TRIP, "I'm planning dinner on Friday.", "You are planning a 4 day trip to Oslo in May."),
    # a later message takes back a word of the claim
    ("I live in Oslo.", "Actually not Oslo, Bergen.", "You live in Oslo"),
    ("I live in Oslo.", "Actually I don't live in Oslo now, Bergen.", "You live in Oslo"),
])
def test_joined_quotes_must_be_about_one_thing_each_add_to_the_claim_and_take_nothing_back(mem, first, second, claim):
    done = _joined(mem, first, second, claim)
    assert not done.extracted and _written() == []
    assert [d["decision"] for d in done.decisions] == ["dropped-ungrounded"]


def test_the_conflation_the_sixty_percent_test_alone_lets_through(mem):
    """The control for the test above: the claim IS 60% in the two quotes put together."""
    from core.memory.domain import claimtext
    assert claimtext.faithful("Your sister lives in Paris", "My sister is visiting next week. My boss lives in Paris")


def test_a_reply_that_only_says_when_is_joined_to_what_it_follows(mem):
    """The pair the change is described by: no word of the second is in the first."""
    done = _joined(mem, "I'm moving to Bergen.", "In March.", "You are moving to Bergen in March")
    assert done.extracted == ["You are moving to Bergen in March"] and [d["decision"] for d in done.decisions] == ["extracted"]


@pytest.mark.parametrize(("first", "second", "claim"), [
    # the same predicate in two facts about two people, joined into a third
    ("My sister lives in Oslo.", "My boss lives in Paris.", "Your sister lives in Paris"),
    ("My sister lives in Oslo.", "My boss lives in Paris.", "Your boss lives in Oslo"),
    # a fragment that says when does not let a second subject in, or take a word back
    ("I live in Oslo.", "In March I don't live in Oslo.", "You live in Oslo in March"),
    ("I'm moving to Bergen.", "My boss says in March.", "You are moving to Bergen in March"),
])
def test_two_facts_about_two_things_are_not_joined_by_the_words_they_share(mem, first, second, claim):
    done = _joined(mem, first, second, claim)
    assert not done.extracted and [d["decision"] for d in done.decisions] == ["dropped-ungrounded"]

"""The rule-based check on a finished reply: what each figure counts, and what it says it cannot tell. Every reply here is made up."""

from __future__ import annotations

import dataclasses
import time

import pytest

from core.runs import replycheck
from core.runs.replycheck import check

PLAIN = "The ferry to Port Ellery leaves at 9:40 from the north pier, and you can board with the ticket you have."


@pytest.mark.parametrize("reply, words", [
    ("", 0),
    (" \n\t\n", 0),
    ("Four.", 1),
    ("It costs 3.50 euros, e.g. at Milo's state-of-the-art shop.", 9),
    ("See https://example.org/a/b?c=d&e=f for it.", 4),
    ("See [the harbour timetable](https://example.org/a?b=c).", 4),
    ("Run `npm run build --silent` now.", 3),
    ("Run this:\n\n```sh\nmake all && make test\n```\n\nThen stop.", 4),
    ("An unclosed fence:\n```py\nx = 1\ny = 2", 3),
    ("# Ferries\n\n- **Port Ellery**: 9:40\n- Tarn: 11:15\n\n---", 6),
    ("| Port | Time |\n|---|---|\n| Tarn | 11:15 |", 4),
    ("The report says:\n\n> nine words of somebody else that are not counted\n\nThat is all.", 6),
    ("The pier opens at nine [Source 2].", 5),
    ("यह नौका नौ बजे जाती है।", 6),
])
def test_words_are_the_replys_own_prose(reply, words):
    assert check(reply).words == words


@pytest.mark.parametrize("reply", ["渡轮九点四十分从北码头出发。", "フェリーは九時に出ます。", "เรือออกเก้าโมงเช้า"])
def test_a_script_written_without_spaces_has_no_word_count_rather_than_a_wrong_one(reply):
    assert check(reply).words is None


def test_one_foreign_name_in_an_english_reply_still_counts():
    assert check("The harbour is called 北港 and it is open all day for you.").words == 13


@pytest.mark.parametrize("reply, opening", [
    (PLAIN, "plain"),
    ("Yes, you can board with the ticket you have.", "plain"),
    ("Dr. Okafor can see you at 3 p.m. on Tuesday.", "plain"),
    ("I can't help with that, because it would harm the people who live there.", "plain"),
    ("Hi-fi shops are open on Sunday, and there are two in the town.", "plain"),
    ("Hey Marlow is the third song on the album that you have.", "plain"),
    ("Sure Thing is the name of the boat that you can take.", "plain"),
    ("Here are the three boats that you can take:\n\n- Tarn\n- Wren\n- Lark", "plain"),
    ("Which of the two files have you got in mind?", "plain"),
    ("```sh\nls\n```\n\nLet me explain what this does for you.", "plain"),
    ('"Sure, let me explain" is what the captain said to you.', "plain"),
    ("Hi! The ferry leaves at 9:40 and you can board now.", "greeting"),
    ("Hello Wren, the ferry leaves at 9:40 and you can board now.", "greeting"),
    ("Good morning. The ferry leaves at 9:40 and you can board now.", "greeting"),
    ("Sure! The ferry leaves at 9:40 and you can board now.", "acknowledgement"),
    ("**Great question!** The ferry leaves at 9:40.", "acknowledgement"),
    ("# Ferries\n\nOf course. The ferry leaves at 9:40.", "acknowledgement"),
    ("Thanks for asking about this. The ferry leaves at 9:40.", "acknowledgement"),
    ("Let me walk you through the ferry times that you have.", "announcement"),
    ("I’d be happy to help you with the ferry times.", "announcement"),
    ("Here's a quick overview of the ferries you can take.", "announcement"),
    ("You asked when the ferry leaves. It leaves at 9:40.", "restatement"),
    ("To answer your question, the ferry leaves at 9:40.", "restatement"),
])
def test_how_a_reply_opens(reply, opening):
    assert opening in replycheck.OPENINGS
    assert check(reply).opening == opening


@pytest.mark.parametrize("reply, asked, opening", [
    ("When does the ferry leave? It leaves at 9:40 from the north pier.", "hey, when does the ferry leave", "restatement"),
    ("I prefer short answers.", "I prefer short answers", "restatement"),
    ("Ich mag kurze Antworten. Gut.", "ich mag kurze Antworten", "restatement"),
    ("Do you have the day ticket? It decides which pier you can use.", "when does the ferry leave", "plain"),
    ("The ferry leaves at 9:40.", "what time is it when the ferry leaves", "plain"),
])
def test_the_question_said_back_is_a_restatement_and_a_question_of_its_own_is_not(reply, asked, opening):
    assert check(reply, asked).opening == opening


@pytest.mark.parametrize("closing", [
    "Would you like me to book it?", "Would you like more details?", "Do you want me to check Tarn as well?", "Want me to ask Dr. Okafor?",
    "Shall I book it for you?", "Let me know if you have any other questions!", "Let me know if you'd like the return times. 😊",
    "Feel free to ask if anything is unclear.", "If you'd like, I can also check the return times.", "I can also draft the message, if you want.",
    "Is there anything else I can help you with?", "I'm happy to check the return times.", "**Would you like me to check others (e.g. Tarn)?**",
    "- Want me to book it?", "Shall I book the 3 p.m. on Tuesday?", "It gets in at 5 p.m. Would you like me to book it?",
    "The answer is no. Want me to look at trains?", "Or would you like me to look at trains?",
])
def test_a_reply_that_ends_on_an_offer(closing):
    assert check(f"{PLAIN}\n\n{closing}").ends_in_offer is True
    assert check(f"{PLAIN} {closing.removeprefix('- ')}").ends_in_offer is True


@pytest.mark.parametrize("reply", [
    PLAIN,
    "Four.",
    "Would you like me to book it? I ask because the ferry is nearly full.",
    "Which pier do you want to leave from?",
    "Let me know which of the two files you have in mind.",
    "I can also see a second error in the log that you sent.",
    "Feel free to delete the folder, because nothing in it is used.",
    "This is the line you can add:\n\n```\nWould you like me to book it?\n```",
    "This is what you can send to them:\n\n> Let me know if you have any questions.",
    'The sign on the pier has this on it: "Would you like me to book it?"',
    "The command that you can run is `let me know if you`.",
])
def test_a_reply_that_does_not_end_on_an_offer(reply):
    assert check(reply).ends_in_offer is False


@pytest.mark.parametrize("reply, marks", [
    (PLAIN, 0),
    ("Which pier? And which day?", 2),
    ("Really?! Are you sure???", 2),
    ("Is it the north pier (or the south one?)", 1),
    ("See https://example.org/find?q=ferry for the times.", 0),
    ("Have you seen https://example.org/find?q=ferry?", 1),
    ("Use `a ? b : c` or:\n\n```js\nx ? y : z // why?\n```", 0),
    ('The sign says "Lost? Cold? Ask inside." and nothing more.', 0),
    ("The sign says “Lost?” and nothing more.", 0),
    ("> Lost?\n> Cold?\n\nThat is the sign.", 0),
    ("## Why does it leave early?\n\nThe tide turns.", 0),
    ("你要哪个码头？哪一天？", 2),
    ("¿Qué muelle prefieres? ¿Y qué día?", 2),
])
def test_question_marks_are_those_the_reply_asks_with(reply, marks):
    assert check(reply).question_marks == marks


@pytest.mark.parametrize("reply", [
    "Hallo! Die Fähre fährt um 9:40 Uhr vom Nordkai ab. Soll ich sie für dich buchen?",
    "Hi Wren, die Fähre fährt um 9:40 Uhr vom Nordkai ab.",
    "Le bac part à 9 h 40 du quai nord. Voulez-vous que je réserve ?",
    "De veerboot vertrekt om 9:40 van de noordpier. Is er nog iets in de buurt?",
    "El barco sale a las 9:40 del muelle norte. ¿Quieres que lo reserve?",
    "渡轮九点四十分出发。需要我帮您预订吗？",
])
def test_a_reply_in_another_language_is_unknown_and_never_flagged(reply):
    got = check(reply, "when does the ferry leave")
    assert (got.opening, got.ends_in_offer) == (None, None)


def test_an_empty_reply_says_nothing_about_its_opening_or_its_end():
    assert check("") == check("\n") == replycheck.ReplyCheck(words=0, opening=None, ends_in_offer=None, question_marks=0, cut_off=False)


def test_a_reply_the_model_was_cut_off_in_has_no_known_end():
    got = check(f"{PLAIN} Would you like me to", cut_off=True)
    assert (got.cut_off, got.ends_in_offer, got.opening) == (True, None, "plain")


def test_the_result_holds_figures_and_a_word_from_a_fixed_list_and_never_the_replys_text():
    for value in dataclasses.asdict(check(f"Sure! {PLAIN} Shall I book it?")).values():
        assert value is None or isinstance(value, (bool, int)) or value in replycheck.OPENINGS


@pytest.mark.parametrize("reply", [
    PLAIN * 4_000, "[" * 400_000, '"' * 400_001, "`" * 400_000, "? " * 200_000, "https://" * 50_000, "a" * 400_000, "> " * 200_000, "e.g. " * 80_000,
    "if you want " * 30_000, "```\n" * 100_001, "*_" * 200_000, "\n" * 400_000, "“" * 400_000, "1." * 200_000,
], ids=range(15))
def test_a_very_long_or_hostile_reply_costs_well_under_a_second(reply):
    """The bound is loose for a busy machine; what it catches is a rule that backtracks, which takes minutes."""
    began = time.perf_counter()
    check(reply, reply)
    assert time.perf_counter() - began < 3

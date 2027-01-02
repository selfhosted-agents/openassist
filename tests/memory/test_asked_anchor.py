"""The imperatives anchor at the start of the MESSAGE, not of any line in it."""

from __future__ import annotations

import time

import pytest

from core.memory.app.asked import FACTS_MAX, fact_in, facts_in, forget_in
from tests.memory.test_memory import DAY, mem  # noqa: F401  (the fixture those tests run on)


def test_asked_anchor_is_message_start():
    assert fact_in("some other text\nremember to buy milk") is None
    assert fact_in("remember to buy milk today") == "To buy milk today."
    assert forget_in("some other text\nforget the milk order") is None
    assert forget_in("forget the milk order") == "the milk order"


@pytest.mark.parametrize(("said", "kept"), [
    ("Also remember my sister Elena Voss has her birthday on March 14.", "My sister Elena Voss has her birthday on March 14."),
    ("And remember my sister Elena Voss has her birthday on March 14.", "My sister Elena Voss has her birthday on March 14."),
    ("Also, remember that my passport expires in March 2027", "My passport expires in March 2027."),
    ("And also remember I take warfarin every morning.", "I take warfarin every morning."),
    ("Oh, and remember my dentist is Dr Wen at Harbor Dental.", "My dentist is Dr Wen at Harbor Dental."),
    ("Please also remember I take warfarin every morning.", "I take warfarin every morning."),
    ("I am allergic to penicillin. Please remember that.", "I am allergic to penicillin."),
    ("I am allergic to penicillin. Remember this.", "I am allergic to penicillin."),
    ("I am allergic to penicillin, please remember that.", "I am allergic to penicillin."),
    ("I'm allergic to penicillin.\nPlease remember that!", "I'm allergic to penicillin."),
])
def test_an_instruction_after_a_conjunction_or_closing_a_fact_is_carried_out_as_one_at_the_start_is(said, kept):
    """#115: "Also remember ..." and "<fact>. Please remember that." were left to a model that often says "I've noted that" and writes nothing."""
    assert fact_in(said) == kept


@pytest.mark.parametrize("said", [
    "Also remember, what is my dentist's name?",
    "And remember what my sister's birthday is?",
    "What is my allergy? Please remember that.",
    "Do you remember my dentist?",
    "Can you remember that?",
    "Please remember that.",
    "Remember this.",
    "Also remember",
    "I am allergic to penicillin.",
    "I should also remember to call the dentist",
    "Here is the whole meeting summary:\n" + "We talked about the roadmap. " * 20 + "Please remember that.",
    "x" * 400 + ". Please remember that.",
])
def test_a_question_a_bare_instruction_and_a_pasted_text_keep_nothing(said):
    assert fact_in(said) is None


@pytest.mark.parametrize("said", [
    "Create todo.txt in my Projects folder with three tasks. Save it.",
    "Create todo.txt in my Projects folder with three tasks. Please save it.",
    "Write the three tasks to notes.md, and save it.",
    "Put the shopping list in groceries.txt. Just save it.",
    "Draft the budget in budget.md. Keep it in mind for the layout, and note it down.",
    "Draft the budget in budget.md. Store this.",
])
def test_a_file_instruction_that_ends_save_it_is_not_a_memory_fact(said):
    """#124 review: only an explicit "remember" closes a fact; "Save it." after a file task is that task's, and made it a memory write before the model ran."""
    assert fact_in(said) is None


@pytest.mark.parametrize(("said", "kept"), [
    ("I am allergic to penicillin. Please remember that for me.", "I am allergic to penicillin."),
    ("I am allergic to penicillin, and remember it", "I am allergic to penicillin."),
    ("I am allergic to penicillin.   \n  Remember that!  ", "I am allergic to penicillin."),
])
def test_a_closing_remember_may_carry_its_asides_and_odd_spacing(said, kept):
    assert fact_in(said) == kept


@pytest.mark.parametrize("said", [
    "What is the capital of France, please remember that",
    "What's my sister's birthday, remember that",
    "Can you check what I owe Ana. Remember that.",
    "Do you remember that I live in Oslo",
    "I live in Oslo now. Remember this?",
    "> I live in Oslo now. Please remember that.",
    "Ana wrote:\n> I live in Oslo now. Please remember that.",
])
def test_a_question_with_no_question_mark_and_an_instruction_inside_a_quoted_line_keep_nothing(said):
    """#115: people leave the "?" out, and a pasted "> ... remember that." is somebody else's instruction."""
    assert fact_in(said) is None


@pytest.mark.parametrize(("said", "kept"), [
    ("What I like most is green tea. Remember that.", "What I like most is green tea."),
    ("When I am in Oslo I stay with Ana. Please remember that.", "When I am in Oslo I stay with Ana."),
    ("Will is my brother in Oslo, remember that", "Will is my brother in Oslo."),
])
def test_a_fact_that_opens_like_a_question_is_still_kept(said, kept):
    assert fact_in(said) == kept


@pytest.mark.parametrize("build", [
    lambda gap: gap,
    lambda gap: "x" + gap,
    lambda gap: ",remember it" + gap,
    lambda gap: ", remember it" + gap + "x",
    lambda gap: "I am allergic to penicillin" + gap + ",remember it" + gap + "x",
    lambda gap: "a," + gap + "remember it" + gap,
    lambda gap: "Also" + gap + "remember",
    lambda gap: "Oh," + gap + "and" + gap + "remember" + gap,
    lambda gap: "remember" + gap + ":" + gap,
    lambda gap: "remember that I park in spot 14." + gap + "oh" + gap + "and" + gap + "x",
    lambda gap: "remember that I park in spot 14. that" + gap + "x. thank" + gap + "you so" + gap + "x",
    lambda gap: "remember that I park in spot 14. " + gap.replace(" ", "oh, and ") + "x",
    lambda gap: "remember that I park in spot 14. " + gap.replace(" ", "Dr. "),
    lambda gap: "Please" + gap + "also" + gap + "remember it",
])
def test_a_long_run_of_spaces_never_makes_the_instruction_readers_crawl(build):
    """CodeQL's polynomial-regex alert (#124): the closing-clause and lead-in patterns once cost quadratic time on 50,000 spaces (half a minute)."""
    text = build(" " * 50_000)
    began = time.perf_counter()
    facts_in(text)
    forget_in(text)
    assert time.perf_counter() - began < 1.0


@pytest.mark.parametrize(("said", "kept"), [
    ("Remember that I park in spot 14. Oh, and translate good morning to Portuguese", ["I park in spot 14."]),
    ("remember i park in spot 14. oh, and translate good morning to portuguese", ["I park in spot 14."]),
    ("remember i park in spot 14. translate good morning to portuguese", ["I park in spot 14."]),
    ("remember i park in spot 14. elena lives in oslo", ["I park in spot 14.", "Elena lives in oslo."]),
    ("Remember that I park in spot 14. What is the weather?", ["I park in spot 14."]),
    ("I park in spot 14. Elena lives in Oslo. What is the weather? Please remember that.", ["I park in spot 14.", "Elena lives in Oslo."]),
    ("Remember my sister is Elena. What is the capital of France? Also, my bike is blue and heavy.",
     ["My sister is Elena.", "My bike is blue and heavy."]),
    ("Remember that I park in spot 14. Also remember that Elena lives in Oslo.", ["I park in spot 14.", "Elena lives in Oslo."]),
    ("I park in spot 14. Elena lives in Oslo. Please remember that.", ["I park in spot 14.", "Elena lives in Oslo."]),
    ("Remember that I park in spot 14. What is the weather? This Friday Elena visits me.", ["I park in spot 14. This Friday Elena visits me."]),
    ("Remember that I park in spot 14. What is the weather? I am 44.", ["I park in spot 14. I am 44."]),
    ("Remember that I park in spot 14. That's on level 2.", ["I park in spot 14. That's on level 2."]),
    ("Remember that I park in spot 14. Thanks!", ["I park in spot 14."]),
    ("Remember: call Ada. Book the dentist.", ["Call Ada.", "Book the dentist."]),
    ("Remember to call Ada. Book the dentist on Monday.", ["To call Ada.", "Book the dentist on Monday."]),
])
def test_each_fact_of_a_remember_is_its_own_line_and_a_request_beside_it_is_none(said, kept):
    """#233: the whole message was one claim, its request included."""
    assert facts_in(said) == kept


@pytest.mark.parametrize("said", [
    "Remember that I park at St. Mary's",
    "remember: 1.5 litres of milk is what we use a week",
    "Remember my dentist is Dr. Wen at Harbor Dental",
    "Remember I see J. Voss at 5 p.m. on Mondays",
    "Remember the flat is approx. 90 square metres",
    "Remember my sites are example.org and wren.example.org",
    "Remember my dentist is Dr Wen. She is on 5th Street.",
    "Remember that Elena is 42. I am 44.",
    'Remember that Elena said "Bring tea. And bring milk." to me',
    "Remember: email Ana about the rent every month",
    "Remember to translate the menu",
    "Remember this: " + " ".join(f"Bill number {i} is due in May." for i in range(FACTS_MAX + 1)),
])
def test_a_single_sentence_and_what_cannot_be_cut_safely_is_kept_whole_as_before(said):
    assert facts_in(said) == [fact_in(said)]


@pytest.mark.parametrize("said", ["Remember this.", "Do you remember my dentist?", "Please update the document.",
                                  "Also remember, what is my dentist's name?"])
def test_no_ask_has_no_facts(said):
    assert facts_in(said) == []


def test_the_setup_steps_own_remember_example_is_found_from_the_next_chat(mem):
    """The example is kept as the owner's words at once and a question finds it, dated. A preference ("I prefer short answers") waits for the night's pass."""
    import re
    from pathlib import Path

    from core.memory.adapters import folder, index
    steps = (Path(__file__).resolve().parents[2] / "frontend/src/surfaces/welcome/Steps.tsx").read_text(encoding="utf-8")
    (said,) = re.findall(r'"(Remember [^"]+)"', re.search(r"^const TRY = .*$", steps, re.M).group(0))
    folder.append_claim(mem, DAY, fact_in(said), "you, chat one", actor="you", trace_id="t-one", lineage="own")
    hits = index.search_claims(mem, "When did I set up OpenAssist?", rare_pct=5)
    assert [(h.text, h.day) for h in hits] == [("I set up OpenAssist today.", DAY)]

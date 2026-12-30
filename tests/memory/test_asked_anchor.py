"""The imperatives anchor at the start of the MESSAGE, not of any line in it."""

from __future__ import annotations

import pytest

from core.memory.app.asked import fact_in, forget_in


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

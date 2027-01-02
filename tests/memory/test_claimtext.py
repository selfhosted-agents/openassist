"""The claimtext word tests (`core.memory.domain.claimtext`): `related` gates a supersede on a shared word or number."""

from __future__ import annotations

import time

import pytest

from core.memory.domain import claimtext, secondperson
from core.memory.domain.claimtext import _same_word, related


def test_related_refuses_a_year_and_its_prefix_extension():
    # "joined"/"rejoined" do not match, so the year is the only anchor.
    assert not related("joined in 2026", "rejoined in 20261")


def test_related_still_supersedes_on_the_same_number():
    assert related("joined in 2026", "rejoined in 2026")


def test_same_word_demands_exact_digits():
    assert _same_word("8080", "8080")
    assert not _same_word("8080", "80801")
    assert not _same_word("2026", "20261")


def test_same_word_still_allows_a_word_ending():
    assert _same_word("work", "works")


def test_same_word_refuses_a_digit_token_against_a_mixed_token():
    # The docstring's exactness is for a NUMBER, not for two digit-only words: "8080"
    # must not anchor against "8080x", whatever side the digits are on.
    assert not _same_word("8080", "8080x")
    assert not _same_word("8080x", "8080")


def test_related_refuses_a_port_and_its_lettered_extension():
    # "up"/"down" do not match, so the port is the only anchor — and "8080" is not
    # "8080x".
    assert not related("up 8080", "down 8080x")


def test_a_repeat_is_the_same_content_words_in_the_same_order_with_the_same_figures_and_negations():
    assert claimtext.repeats("Budget: ~£90/day (mostly food).", "Budget ~£90/day, mostly food")
    assert claimtext.repeats("Dana manages the lease for the flat", "The lease for the flat, Dana manages it.") is False, "another order is another sentence"
    assert claimtext.repeats("Dana manages the lease for the flat", "Dana manages the lease for the flat!")
    assert claimtext.repeats("Dana manages the lease for the flat", "Dana manages the lease for the flat now") is False, "an extra content word is a different claim"
    assert claimtext.repeats("The owner works at Bramblewood", "I work at Bramblewood"), "the third-person rewrite words and an ending do not make a new fact"


@pytest.mark.parametrize("held,newer", [
    ("Pick up the kids from school on Tuesday after the swim lesson.", "Pick up the kids from school on Thursday after the swim lesson."),
    ("Dana is allergic to peanuts and tree nuts at dinner parties.", "Dana is NOT allergic to peanuts and tree nuts at dinner parties."),
    ("Dana is allergic to peanuts and tree nuts at dinner parties.", "Dana isn't allergic to peanuts and tree nuts at dinner parties."),
    ("Dana is allergic to peanuts and tree nuts at dinner parties.", "Dana is allergic to peanuts and tree nuts at dinner parties never."),
    ("Dana manages Theo at the garage on Fridays after lunch.", "Theo manages Dana at the garage on Fridays after lunch."),
    ("The service is on the 24th at 9am for the car at the garage.", "The service is on the 25th at 9am for the car at the garage."),
    ("Rent for the flat is 1900 per month.", "Rent for the flat is 2000 per month."),
    ("", "")])
def test_a_changed_word_a_negation_or_a_figure_is_not_a_repeat_however_many_words_match(held, newer):
    assert claimtext.repeats(held, newer) is False


def test_a_one_letter_fact_is_a_change_not_a_repeat():
    from core.memory.domain.claimtext import repeats
    assert not repeats("Dana takes vitamin D every morning", "Dana takes vitamin E every morning")
    assert not repeats("Theo's blood type is A", "Theo's blood type is B")
    for held, newer in [("Fall back to plan b", "Fall back to plan c"), ("Option a is cheaper", "Option b is cheaper"),
                        ("Dana takes vitamin d", "Dana takes vitamin e"), ("A is my grade", "B is my grade")]:
        assert not repeats(held, newer), (held, newer)
    assert repeats("A dentist appointment on Thursday", "a dentist appointment on Thursday.")
    assert repeats("Dana takes vitamin D every morning", "Dana takes vitamin D every morning.")


def test_a_one_letter_fact_is_not_contained_in_the_fact_it_corrects():
    """The tokens `containment` counts keep a one-letter word, as `repeats` does."""
    d, e = "Dana takes vitamin D every morning", "Dana takes vitamin E every morning"
    assert claimtext.containment(e, d) < 0.9 and claimtext.containment(d, e) < 0.9
    assert claimtext.containment(d, d) == 1.0
    assert claimtext.containment("Fall back to plan b", "Fall back to plan c") < 0.9
    assert claimtext.containment("Theo's blood type is A", "Theo's blood type is B") < 0.9
    assert claimtext.containment("The meeting is in room 4", "The meeting is in room 5") < 0.9, "a single digit is a word too"


def test_the_pronoun_the_article_and_a_contraction_letter_are_not_words():
    assert claimtext.containment("I take vitamin D", "take vitamin D") == 1.0
    assert claimtext.containment("A dentist appointment on Thursday", "a dentist appointment on thursday") == 1.0
    assert claimtext.containment("Dana's lease is signed", "Dana lease is signed") == 1.0, "the s of a possessive is not a word"
    assert claimtext.containment("Dana isn't allergic", "Dana isn’t allergic") == 1.0
    assert claimtext.containment("I'm allergic to peanuts", "allergic to peanuts") == 1.0


def test_a_faithful_third_person_rewrite_still_clears_the_bar_with_a_possessive_in_it():
    # "owner's" must not cost the rewrite the letter s: faithful() counts the claim's words against the quote's.
    assert claimtext.faithful("The owner's NAS is at 10.0.0.5", "my NAS is at 10.0.0.5")
    assert claimtext.faithful("The owner takes vitamin D", "I take vitamin D")


def test_a_short_fact_that_differs_by_a_letter_is_added_beside_the_old_line_and_a_long_one_still_reads_as_restated():
    """`restates` reads the same words `containment` does."""
    from core.memory.app import curate  # noqa: F401  (the caps module the area rewrite reads is loaded with it)
    from core.memory.domain import caps as caps_mod

    pct = caps_mod.caps()["area_restate_pct"]
    assert not claimtext.restates("Theo's blood type is A", "Theo's blood type is B", pct)
    assert not claimtext.restates("Plan b is the fallback", "Plan c is the fallback", pct)
    assert claimtext.restates("Dana takes vitamin D every morning", "The owner takes vitamin D every morning", pct), "the same fact reworded still replaces"
    assert claimtext.restates("Rent for the flat is 1900 per month", "Rent for the flat is 2000 per month", pct), "a figure changing is still the update"


def test_a_figure_changing_is_the_update_whatever_the_case_of_the_words_around_it():
    """`_without_numbers` keeps case for `_words`, which reads it (the article `a` against the letter `A`); the two readings of a restated fact must still agree across it."""
    from core.memory.app import curate  # noqa: F401  (the caps module the area rewrite reads is loaded with it)
    from core.memory.domain import caps as caps_mod

    pct = caps_mod.caps()["area_restate_pct"]
    assert claimtext.restates("RENT for the flat is 1900 per MONTH", "rent for the flat is 2000 per month", pct)
    assert claimtext.restates("Rent For The Flat Is 1900 Per Month", "rent for the flat is 2000 per month", pct)
    assert not claimtext.restates("THEO'S BLOOD TYPE IS A", "theo's blood type is B", pct), "case does not make a one-letter change a restatement"


@pytest.mark.parametrize(("quote", "source"), [
    ("the quokka named Bartholomew that lives on my houseboat",
     "What colour is the quokka named Bartholomew that lives on my houseboat?"),
    ("quokka named Bartholomew", "what colour is the quokka named Bartholomew"),
    ("I have a houseboat. What colour", "I have a houseboat. What colour is it?"),
    ("my dentist Dr Marlowe", "Is my dentist Dr Marlowe?\nThanks"),
    ("quokka named Bartholomew, that lives", "What colour is the quokka named Bartholomew, that lives on my houseboat?"),
    ("my dog is Rex", "Did you know my dog is Rex? He is 4."),
    ("我住在北京", "我住在北京？"),
    ("my dentist Dr Marlowe", "(Is my dentist Dr Marlowe?)"),
    # an apostrophe inside a single-quoted question is no quote mark, so the closing one still closes the question.
    ("isn't it late", "'Isn't it late?'"),
    ("Dana's car is red", "'Dana's car is red?'"),
    ("don't know", "'Don't know?'"),
    # a question quoted or in an aside inside a statement is asked, whatever the clause around it says.
    ("my dentist Dr Marlowe", 'He asked "is my dentist Dr Marlowe?"'),
    ("is it late", 'He asked "is it late?", and left.'),
    ("my dentist Dr Marlowe", "She wondered 'is my dentist Dr Marlowe?' yesterday"),
    ("my dentist Dr Marlowe", "I work at Acme (is my dentist Dr Marlowe?)"),
    ("isn\u2019t it late", "He asked \u2018isn\u2019t it late?\u2019, and left."),
    # a clause that opens on the verb asks when its only question mark is in a trailing aside or quote.
    ("my dentist Dr Marlowe", "Is my dentist Dr Marlowe (right?)"),
    ("my dog is Rex", "Did you know my dog is Rex (right?)"),
    ("my dentist Dr Marlowe", 'Is my dentist Dr Marlowe "right?"'),
    # a yes/no question typed without its question mark.
    ("my dentist Dr Marlowe", "Is my dentist Dr Marlowe"),
    ("a houseboat", "Do I have a houseboat"),
    ("a houseboat", "Have I got a houseboat"),
    ("my flight Friday", "Is my flight Friday"),
    ("a houseboat", "I live in Rockford, do we have a houseboat"),
])
def test_asked_a_quote_only_found_in_a_question(quote, source):
    assert claimtext.asked(quote, source)


@pytest.mark.parametrize(("quote", "source"), [
    ("My quokka Bartholomew is grey", "My quokka Bartholomew is grey."),
    ("I have a houseboat", "I have a houseboat. What colour is it?"),
    ("I lived in Paris", "When I was young I lived in Paris"),
    ("the lease ends in May", "Is it late? the lease ends in May. Is the lease ending soon?"),
    ("not in the source at all", "My quokka is grey."),
    # A statement clause joined to a question in one sentence is said; only the clause that asks is asked.
    ("I'm vegetarian", "I'm vegetarian, what should I cook tonight?"),
    ("I have two kids", "I have two kids, what are good holiday spots?"),
    ("I'm vegetarian", "what should I cook tonight, I'm vegetarian"),
    ("My dog Rex is 4", "My dog Rex is 4, what should I feed him?"),
    ("since I'm vegetarian", "since I'm vegetarian, can you suggest a dinner?"),
    ("I work at Acme", "Where do I go for lunch, I work at Acme"),
    ("I work at Acme", "I work at Acme (right?) and need lunch."),
    ("He is 4", "Did you know my dog is Rex? He is 4."),
    ("我有一只狗", "我有一只狗。它叫什么？"),
    # a question mark in an aside or a quote does not end the clause around it.
    ("I work at Acme", "I work at Acme (right?), and need lunch."),
    ("I work at Acme", "I work at Acme (right?), and need lunch"),
    ("He asked", 'He asked "is it late?", and left.'),
    ("I work at Acme", "I work at Acme [is that the name?]; lunch is at noon"),
    # Statements that open on a verb stay said.
    ("my car serviced today", "Had my car serviced today"),
    ("my taxes yesterday", "Did my taxes yesterday"),
    ("it ready by Friday", "Have it ready by Friday"),
    ("Will Smith lives next door", "Will Smith lives next door"),
    ("Can openers are in the drawer", "Can openers are in the drawer"),
    ("Do not forget my dentist is Dr Marlowe", "Do not forget my dentist is Dr Marlowe"),
    ("my dentist is Dr Marlowe", "Is my dentist Dr Marlowe. Yes, my dentist is Dr Marlowe"),
    ("I have a houseboat", "Is it late? I have a houseboat"),
    ("Isabel is my dentist", "Isabel is my dentist"),
    ("Mayor Hill is my neighbour", "Mayor Hill is my neighbour"),
    ("Does are female deer", "Does are female deer"),
    # A request to save with no "?" is how a fact is told: kept.
    ("my wife is Petra", "Can you remember that my wife is Petra"),
    ("my wife is Petra", "Will you remember my wife is Petra"),
    ("I'm vegetarian", "Could you note that I'm vegetarian"),
    ("my flight is Friday", "Would you save that my flight is Friday"),
    ("my wife is Petra", "Would you mind remembering my wife is Petra"),
    ("my wife is vegan", "May I remind you my wife is vegan"),
    # the statement around a quoted question stays said, a curly apostrophe inside the quote included.
    ("He asked", 'He asked "is my dentist Dr Marlowe?"'),
    ("I work at Acme", "I work at Acme (is my dentist Dr Marlowe?)"),
    ("He asked", "He asked \u2018isn\u2019t it late?\u2019, and left."),
    ("He said", "He said \u2018Dana\u2019s car is red\u2019, didn\u2019t he?"),
    # only "is/are/am" and "do/does/did/have/has" before the owner, a person or a thing ask unmarked; a modal, "you" and a dropped subject stay said.
    ("my wife is Petra", "Can I tell you my wife is Petra"),
    ("my dog Rex", "Do you know my dog Rex"),
    ("my birthday yesterday", "Was my birthday yesterday"),
    ("my flight was Friday", "Had I known my flight was Friday I would have packed"),
    ("it myself yesterday", "Did it myself yesterday"),
    ("I live in Rockford", "I live in Rockford, do we have a houseboat"),
])
def test_said_a_quote_found_in_a_statement(quote, source):
    assert not claimtext.asked(quote, source)


@pytest.mark.parametrize(("quote", "source", "expected"), [
    ("Rex", "Rex? " * 200_000, True),                          # every place in a question: the case that was quadratic
    ("a, a", "a, " * 333_333, False),
    ("a" * 1000, "a" * 1_000_000, False),
    ("a", "a" + ")" * 1_000_000, False),                         # closers to peel, each with no opener: one pass, not one scan back each
    ("x", "x " + "(" * 500_000 + ")" * 500_000 + "?", True),
    ("x", "I said (x?) " * 100_000, True),                     # every place in an aside that asks
    ("x", "Is " + "(" * 500_000 + "x?" + ")" * 500_000, True),   # nested asides: one span each, not one scan back each
])
def test_asked_reads_a_megabyte_in_under_two_seconds(quote, source, expected):
    """The transcript is untrusted and uncapped: `asked` is a bisect per place found, never a scan of every clause."""
    started = time.thread_time()                                    # this thread's CPU time: a loaded machine slows the wall clock, not the work
    assert claimtext.asked(quote, source) is expected
    assert time.thread_time() - started < 2.0


@pytest.mark.parametrize("said,told", [
    ("The owner is allergic to penicillin.", "You are allergic to penicillin."),
    ("The owner's sister Elena Voss has her birthday on March 14.", "Your sister Elena Voss has her birthday on March 14."),
    ("The owner was born in 1980.", "You were born in 1980."),
    ("The owner has a sister named Elena.", "You have a sister named Elena."),
    ("The owner prefers short answers.", "You prefer short answers."),
    ("The owner lives in Rockford.", "You live in Rockford."),
    ("The owner goes to the gym on Mondays.", "You go to the gym on Mondays."),
    ("The owner tries to cycle to work.", "You try to cycle to work."),
    ("The owner watches the news at six.", "You watch the news at six."),
    ("The owner also likes tea.", "You also like tea."),
    ("The owner does not eat meat.", "You do not eat meat."),
    ("The owner isn't allowed peanuts.", "You aren't allowed peanuts."),
    ("The owner moved to Rockford last year.", "You moved to Rockford last year."),
    ("The owner can swim.", "You can swim."),
    ("The owner and Dana are married.", "You and Dana are married."),
    ("the owner's boat has a keel", "Your boat has a keel"),
    ("Elena is the owner's sister.", "Elena is the owner's sister."),
    ("The owner\u2019s dog is called Pip.", "Your dog is called Pip."),
])
def test_a_claim_about_the_owner_is_told_to_them(said, told):
    assert secondperson.second_person(said) == told


@pytest.mark.parametrize("claim", [
    "Dana is allergic to penicillin.", "You are allergic to penicillin.", "I am allergic to penicillin.", "The ownership of the boat moved.", "The owner, Dana, lives in Rockford.",
    "The owner", "The owner's", "The owner 42 times", ""])
def test_any_other_claim_is_left_as_it_was(claim):
    assert secondperson.second_person(claim) == claim


def test_an_owner_word_inside_the_claim_is_told_to_them_too():
    assert secondperson.second_person("The owner's sister visits the owner in May.") == "Your sister visits you in May."


def test_a_second_person_claim_clears_the_bar_a_third_person_one_does_and_is_the_same_fact():
    assert claimtext.faithful("You are allergic to penicillin.", "I am allergic to penicillin")
    assert claimtext.faithful("Your NAS is called wrenlow", "my NAS is called wrenlow")
    assert claimtext.repeats("The owner works at Bramblewood", "You work at Bramblewood"), "told in either person, one fact"


def test_the_owner_told_in_either_person_is_one_word_when_a_claim_is_weighed_against_what_is_kept():
    assert claimtext.containment("You are allergic to penicillin.", "The owner is allergic to penicillin.") == 1.0
    assert claimtext.containment("The owner is allergic to penicillin.", "You are allergic to penicillin.") == 1.0
    assert claimtext.containment("Your sister visits you in May.", "The owner's sister visits the owner in May.") == 1.0
    assert claimtext.containment("Dana is allergic to penicillin.", "You are allergic to penicillin.") < 0.9, "another person is not the owner"
    assert claimtext.containment("You are allergic to latex.", "The owner is allergic to penicillin.") < 0.9


@pytest.mark.parametrize(("quote", "claim", "denied"), [
    ("Actually not Oslo, Bergen.", "You live in Oslo", True),
    ("I don't live in Oslo now", "You live in Oslo", True),
    ("no longer in Oslo", "You live in Oslo", True),
    ("Oslo, not Bergen", "You live in Oslo", False),                  # the denied word is not the claim's
    ("I live in Oslo, and that is not a secret at all", "You live in Oslo", False),   # the negation is past its reach
    ("I live in Oslo", "You live in Oslo", False),
])
def test_a_quote_takes_back_a_word_of_a_claim_only_when_a_negation_stands_just_before_it(quote, claim, denied):
    assert claimtext.negates(quote, claim) is denied


def test_the_words_of_a_claim_a_text_carries():
    assert claimtext.carried("You are planning a 6 day trip to Bergen", "actually 6 days, and Bergen, not Oslo") == {"6", "bergen"}, "an ending counts from four letters"

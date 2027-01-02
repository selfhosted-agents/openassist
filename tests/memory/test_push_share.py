"""What a turn is PUSHED from memory (`retrieval.memory_parts`), not what the model asks for (`retrieval.search`, the `memory_search` tool): a claim that shares a word or two with a task about
something else is not handed over, and the claim a question is about still is. The bug bash saw a task to write a file pull in the owner's personal notes, at the lowest score a
hit can have (0.016, rank one of one arm), because "world" is a rare word in a small folder; the share is measured on the bench and on 52 unrelated task prompts (`rank.PUSH_SHARE`). Synthetic facts."""

from __future__ import annotations

import pytest

from core.memory.adapters import index as index_mod
from core.memory.app import rank, retrieval
from tests.doubles import write_note

TASK = "Create a file called test.txt in my workspace with the text hello world"
WORLD = "Marta keeps a world map on the study wall"
MORTGAGE = "The mortgage autopay runs on the third of the month"
ASK = "When does the mortgage autopay run?"


def notes(*, head: bool = True) -> None:
    if head:
        write_note("MEMORY.md", "# Memory\n\n- The owner prefers short answers — [own] you, chat, 2026-01-01")
    # Sixty claims that share no word with the questions below, so a word in one of the claims below is a rare one and would carry a hit alone (`index.search_claims`'s floor).
    write_note("memory/2026-10-01.md", "# 2026-10-01\n" + "".join(f"- Item {n} on the shelf is label{n} and weighs {n} grams — [own] you, chat, 2026-10-01\n" for n in range(60)))
    write_note("memory/2026-11-10.md", f"# 2026-11-10\n- {WORLD} — [own] you, chat, 2026-11-10\n- {MORTGAGE} — [own] you, chat, 2026-11-10\n")


def pushed(conn, query: str, **kw) -> list[str]:
    index_mod.reindex(conn)
    _, _, used, _hinted = retrieval.memory_parts(conn, query, limit=8, **kw)
    return [item["claim"] for item in used if item["reason"] == "hit"]


def named(conn, query: str, **kw) -> tuple[str, ...]:
    """The notes the turn's hint names in place of a claim too loose to hand over (`rank.loose`, `core.memory.app.hint`)."""
    index_mod.reindex(conn)
    return retrieval.memory_parts(conn, query, limit=8, **kw)[3]


def test_a_claim_that_shares_one_word_with_a_task_about_something_else_is_not_pushed_and_a_search_still_finds_it(mem):
    notes()
    assert pushed(mem, TASK) == []
    assert WORLD in [h.text for h in retrieval.search(mem, TASK, limit=8)], "the model's own memory_search is not held to the push's bar"


def test_the_claim_a_question_is_about_is_pushed(mem):
    notes()
    assert pushed(mem, ASK) == [MORTGAGE]


def test_a_question_with_one_word_in_three_on_a_claim_names_its_note(mem):
    notes()
    question = "When does the mortgage close or lapse?"
    assert index_mod.query_terms(question) == ["mortgage", "close", "lapse"]
    assert pushed(mem, question) == [], "one word of three is a third, past the share, and loose (`rank.loose`): no line is handed over"
    assert named(mem, question) == ("memory/2026-11-10.md",), "its note is named, for `memory_read` to open"


def test_a_one_word_claim_the_meaning_arm_found_too_is_named(mem):
    notes()
    index_mod.reindex(mem)
    world = next(h for h in index_mod.search_claims(mem, "world map", limit=3))
    filler = index_mod.search_claims(mem, "shelf label1", limit=2)
    semantic = retrieval.Semantic(lambda **kw: [(world, 0.9), *[(h, 0.4) for h in filler]])
    assert (pushed(mem, TASK, semantic=semantic), named(mem, TASK, semantic=semantic)) == ([], ("memory/2026-11-10.md",)), \
        "two arms found it, past the share, and one word of a long task is loose: its note is named"
    assert pushed(mem, TASK, semantic=retrieval.Semantic(lambda **kw: [])) == [], "a meaning arm that found nothing backs nothing"


@pytest.mark.parametrize("query", [TASK, "Zebra quartz?"])
def test_with_no_head_a_thin_match_or_no_match_hands_over_no_claim(mem, query):
    notes(head=False)
    index_mod.reindex(mem)
    framing, found, used, _hinted = retrieval.memory_parts(mem, query, limit=8)
    assert WORLD not in framing + found and "Item 59" not in framing and found == rank.NO_MATCH and used == []
    assert retrieval.EMPTY_MEMORY not in framing, "the folder holds claims, so it is never called empty"


def test_the_share_is_a_named_constant_over_a_third():
    assert 0.3 < rank.PUSH_SHARE < 0.34


MOVED = "The autopay will run on the fifth of the month"


def test_a_newer_doubtful_line_about_a_handed_own_line_is_handed_beside_it_and_not_only_named(mem):
    """A page said the opposite of what the owner said: the turn sees both, labelled, so the model can say which is which; it is not silently dropped to a name."""
    notes()
    write_note("memory/2026-11-12.md", f"# 2026-11-12\n- {MOVED} — [tainted-derived] extracted from conversation 1a2b3c4d, assistant's reply, 2026-11-12\n")
    assert pushed(mem, ASK) == [MORTGAGE, MOVED]


def test_a_doubtful_line_about_nothing_the_owner_said_is_still_held_to_the_question(mem):
    notes()
    write_note("memory/2026-11-12.md", "# 2026-11-12\n- The garden hose will run on the fifth of the month — [tainted-derived] extracted from conversation 1a2b3c4d, assistant's reply, 2026-11-12\n")
    assert pushed(mem, ASK) == [MORTGAGE]


def test_an_older_doubtful_line_is_not_exempt(mem):
    notes()
    write_note("memory/2026-10-05.md", f"# 2026-10-05\n- {MOVED} — [tainted-derived] extracted from conversation 1a2b3c4d, assistant's reply, 2026-10-05\n")
    assert pushed(mem, ASK) == [MORTGAGE]

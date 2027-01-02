"""What a turn is handed from memory leaves out a claim that says what another one it is handed already says."""

from __future__ import annotations

import pytest

from core.memory.adapters import index as index_mod
from core.memory.app import rank, retrieval
from tests.doubles import write_note

DAY = "2026-11-11"
TRIP_A = "Trip: Tuesday morning train to coast. Night 1: small guest house near harbour. Day 2: long cliff walk to village. Budget: ~£90/day (mostly food)."
TRIP_B = "Trip: Tuesday morning train to coast. Night 1: small guest house near harbour. Day 2: long cliff walk to village. Budget: ~£90/day, mostly food."
GREETING = "Say good morning in one short sentence."


def notes(*rows: tuple[str, str]) -> None:
    write_note("MEMORY.md", "# Memory\n\n- The owner prefers short answers — [own] you, chat, 2026-01-01")
    # Sixty claims that share no word with the questions below, so a word in two of them is a rare one and carries a hit alone (`index.search_claims`'s floor).
    write_note("memory/2026-10-01.md", "# 2026-10-01\n" + "".join(f"- Item {n} on the shelf is label{n} and weighs {n} grams — [own] you, chat, 2026-10-01\n" for n in range(60)))
    for n, (text, label) in enumerate(rows):
        write_note(f"memory/2026-11-{10 + n}.md", f"# 2026-11-{10 + n}\n- {text} — [{label}] web page, 2026-11-{10 + n}\n")


def handed(conn, query: str) -> list[str]:
    index_mod.reindex(conn)
    _, _, used, _hinted = retrieval.memory_parts(conn, query, limit=8)
    return [item["claim"] for item in used if item["reason"] == "hit"]


def test_a_claim_of_doubtful_origin_that_shares_one_word_with_the_question_is_not_handed_over(mem):
    notes((TRIP_A, "outside"), (TRIP_B, "outside"))
    assert handed(mem, GREETING) == []


def test_the_same_one_word_is_still_a_search_hit_for_a_claim_the_owner_said_but_a_turn_is_not_pushed_it(mem):
    notes((TRIP_A, "own"))
    index_mod.reindex(mem)
    assert TRIP_A in [h.text for h in retrieval.search(mem, GREETING)], "the model's own search: the floor lets one rare word carry what the owner said"
    assert handed(mem, GREETING) == [], "a push is held to a share of the question's words (`rank.PUSH_SHARE`)"


def test_a_doubtful_claim_that_matches_two_words_of_the_question_is_handed_over_once(mem):
    notes((TRIP_A, "outside"), (TRIP_B, "outside"))
    [only] = handed(mem, "Which morning train goes to the coast?")
    assert only in (TRIP_A, TRIP_B)


def test_a_question_of_one_word_is_not_asked_for_two(mem):
    notes((TRIP_A, "outside"))
    assert handed(mem, "harbour?") == [TRIP_A]


def test_two_claims_that_say_one_thing_are_handed_over_as_one(mem):
    notes((TRIP_A, "own"), (TRIP_B, "own"))
    got = handed(mem, "Which morning train goes to the coast?")
    assert len(got) == 1


@pytest.mark.parametrize("old,new", [
    ("Pick up the kids from school on Tuesday after the swim lesson.", "Pick up the kids from school on Thursday after the swim lesson."),
    ("Dana is allergic to peanuts and tree nuts at dinner parties.", "Dana is NOT allergic to peanuts and tree nuts at dinner parties.")])
def test_a_claim_that_changes_one_word_or_adds_a_not_is_handed_over_beside_the_better_ranked_one_it_corrects(mem, old, new):
    notes((old, "own"), (new, "own"))
    got = handed(mem, "Who picks up the kids from school after the swim lesson? Is Dana allergic to peanuts?")
    assert sorted(got) == sorted([old, new]), "a turn answering from the stale line is the loss"


def test_two_claims_that_differ_in_a_figure_are_both_handed_over(mem):
    notes(("Rent for the flat is 1900 per month.", "own"), ("Rent for the flat is 2000 per month.", "own"))
    assert sorted(handed(mem, "How much is the rent for the flat per month?")) == ["Rent for the flat is 1900 per month.", "Rent for the flat is 2000 per month."]


def test_a_claim_in_a_note_the_turn_may_not_read_never_stands_in_for_its_repeat_in_one_it_may(mem):
    notes((TRIP_A, "own"), (TRIP_B, "own"))
    index_mod.reindex(mem)
    _, _, used, _hinted = retrieval.memory_parts(mem, "Which morning train goes to the coast?", limit=8, readable=lambda path: path != "memory/2026-11-11.md")
    assert [item["claim"] for item in used if item["reason"] == "hit"] == [TRIP_A], "the readable repeat is handed; the closed note's is not, and does not hide it"


def test_rank_drops_a_thin_doubtful_hit_unless_the_meaning_arm_backs_it():
    from core.memory.adapters.index import ClaimHit

    def hit(line: int, source: str, terms: tuple[str, ...]) -> ClaimHit:
        return ClaimHit(path="memory/a.md", line_no=line, day="", text=f"t{line}", source=source, score=-1.0, title="", terms=terms, as_of="", stale=False, area="", fast=False)

    thin, full, owner = hit(1, "[outside] page", ("morning",)), hit(2, "[outside] page", ("morning", "train")), hit(3, "[own] you", ("morning",))
    assert rank.without_thin_doubtful([thin, full, owner], backed={(owner.path, 99)}, terms=3) == [full, owner]
    assert rank.without_thin_doubtful([thin, full, owner], backed={(thin.path, thin.line_no)}, terms=3) == [thin, full, owner]
    assert rank.without_thin_doubtful([thin, full, owner], backed=set(), terms=1) == [thin, full, owner], "a one-word question needs one word"

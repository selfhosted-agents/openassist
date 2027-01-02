"""A claim the day's note already says is not written again (`folder.append_claim`): the same words."""

from __future__ import annotations

import pytest

from core.memory.adapters import folder
from core.memory.domain import claimedit, lineage

DAY = "2026-11-11"
TRIP = ("Trip: Tuesday morning train to coast. Night 1: small guest house near harbour (owner prefers texts after 6pm). Day 2: long cliff walk to village "
        "(cafe + bakery closes noon-buy lunch early). Day 3: rest, laundry, market. Pack: rain jacket, 2 socks/day, paper map, battery pack, blue notebook, good pen. ")


def save(mem, text, *, day=DAY, person=None, label=lineage.OUTSIDE, area=""):
    source = claimedit.area_source("web page", area) if area else "web page"
    return folder.append_claim(mem, day, text, source, actor="assistant", trace_id="t-1", person=person, lineage=label)


def lines(day=DAY):
    return [line for line in folder.read(folder.daily_path(day)).splitlines() if line.startswith("- ")]


def test_the_same_fact_in_other_words_saved_again_is_one_line_and_says_where_it_stands(mem):
    first = save(mem, TRIP + "Budget: ~£90/day (mostly food).")
    again = save(mem, TRIP + "Budget: ~£90/day, mostly food.")
    third = save(mem, TRIP + "Budget ~£90/day mostly food")
    assert first.audit_id and not again.audit_id and not third.audit_id
    assert (again.path, again.line_no) == (first.path, first.line_no) == (third.path, third.line_no)
    assert len(lines()) == 1 and "(mostly food)" in lines()[0], "the line that stands keeps its own words"


def test_a_repeat_by_another_witness_is_its_own_line_and_never_rewrites_the_one_that_stands(mem):
    save(mem, "The dentist appointment is on Thursday at nine.", label=lineage.OWN)
    assert save(mem, "Dentist appointment on Thursday at nine!", label=lineage.DERIVED).audit_id
    assert [("[own]" in line, "[tainted-derived]" in line) for line in lines()] == [(True, False), (False, True)]


def test_the_owner_s_own_save_of_a_fact_a_page_had_said_is_still_written_as_theirs(mem):
    save(mem, "The dentist appointment is on Thursday at nine.", label=lineage.OUTSIDE)
    assert save(mem, "Dentist appointment on Thursday at nine!", label=lineage.OWN).audit_id
    assert [("[own]" in line, "[outside]" in line) for line in lines()] == [(False, True), (True, False)]


@pytest.mark.parametrize("first,second", [
    # five or more content words with ONE changed: most of the words match, and the fact is not the same (the owner's own correction is written, not dropped)
    ("Pick up the kids from school on Tuesday after the swim lesson.", "Pick up the kids from school on Thursday after the swim lesson."),
    ("Dana is allergic to peanuts and tree nuts at dinner parties.", "Dana is NOT allergic to peanuts and tree nuts at dinner parties."),
    ("Dana manages Theo at the garage on Fridays after lunch.", "Theo manages Dana at the garage on Fridays after lunch."),
    ("Dana is allergic to peanuts and tree nuts at dinner parties.", "Dana isn't allergic to peanuts and tree nuts at dinner parties."),
    ("Dana is not allergic to peanuts and tree nuts at dinner parties.", "Dana is allergic to peanuts and tree nuts at dinner parties."),
    ("The service for the car is booked at the garage on the 24th at 9am.", "The service for the car is booked at the garage on the 25th at 9am."),
    ("The service for the car is booked at the garage on Monday at 9am.", "The service for the car is booked at the garage on Monday at 9am sharp."),
    ("Rent is 1900 per month for the flat.", "Rent is 2000 per month for the flat."),
    ("The dentist appointment is on Thursday.", "The dentist appointment is on Friday."),
    ("Paid 40 for lunch with Dana.", "Paid 25 for lunch with Dana."),
    ("Nas01 keeps seven nightly backup copies.", "Nas01 keeps three weekly backup copies.")])
def test_a_fact_that_changed_a_number_a_word_or_a_not_is_a_new_line_not_a_repeat_even_from_the_owner(mem, first, second):
    save(mem, first, label=lineage.OWN)
    assert save(mem, second, label=lineage.OWN).audit_id
    assert len(lines()) == 2


def test_a_repeat_is_judged_inside_one_note_only(mem):
    save(mem, "The dentist appointment is on Thursday at nine.", day="2026-11-10")
    assert save(mem, "The dentist appointment is on Thursday at nine o'clock.", day="2026-11-11").audit_id
    assert len(lines("2026-11-10")) == 1 and len(lines("2026-11-11")) == 1


def test_a_struck_line_is_not_a_standing_one_so_a_claim_the_owner_forgot_can_be_saved_again(mem):
    saved = save(mem, "The dentist appointment is on Thursday at nine.")
    folder.supersede(mem, saved.path, saved.line_no, actor="owner", trace_id="t-2", expect="The dentist appointment is on Thursday at nine.")
    assert save(mem, "The dentist appointment is on Thursday at nine o'clock.").audit_id


def test_a_claim_said_from_another_space_s_area_is_filed_under_it_not_left_for_a_line_of_another_area(mem):
    """A line of a sealed area standing must not stand in for the same fact said from another space's chat: that one is filed under its own area, or the space never has it."""
    first = save(mem, "The dentist appointment is on Thursday at nine.", area="health")
    other = save(mem, "Dentist appointment on Thursday at nine!", area="work")
    none = save(mem, "Dentist appointment: Thursday at nine.")
    same = save(mem, "A dentist appointment on Thursday at nine?", area="work")
    assert first.audit_id and other.audit_id and none.audit_id, "each area, and none, is its own"
    assert not same.audit_id and same.line_no == other.line_no
    assert [claimedit.area_of_source(line.partition(" — ")[2]) for line in lines()] == ["health", "work", ""]


def test_a_person_s_file_holds_the_same_rule(mem):
    save(mem, "Dana manages the lease for the flat", person="Dana", label=lineage.OWN)
    again = save(mem, "Dana manages the lease for the flat.", person="Dana", label=lineage.OWN)
    assert not again.audit_id and again.path == folder.person_path("Dana")


def test_the_word_for_word_repeat_is_still_one_line(mem):
    save(mem, "Tea is green.")
    assert not save(mem, "tea is GREEN.").audit_id and len(lines()) == 1

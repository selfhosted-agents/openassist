"""The curation supersede step: a newer claim of the owner's strikes the line it makes false, wherever that line stands, and nothing doubtful ever does."""

from __future__ import annotations

import pytest

from core.memory.adapters import folder
from core.memory.adapters import index as index_mod
from core.memory.app import curate as curate_mod
from core.memory.domain import claimid, fate, lineage
from tests.doubles import scripted_asker, write_note
from tests.memory.test_curate import DAY, Scripted, mem  # noqa: F401  (the fixture those tests run on)

OLD_DAY = "2026-09-20"
TUESDAYS = "My climbing class is on Tuesdays"
FRIDAYS = "My climbing class is on Fridays now"
CHAT = "1a2b3c4d"


def _world(*, old_source: str = "[own] you, chat 9f8e7d6c", new_source: str = f"[own] you, chat {CHAT}", old_path: str = f"memory/{OLD_DAY}.md") -> None:
    if old_path.endswith(f"{OLD_DAY}.md"):
        write_note(old_path, f"# {OLD_DAY}\n- {TUESDAYS} — {old_source}, {OLD_DAY}\n")
    else:
        write_note(old_path, f"# Notes\n\n## Claims\n- {TUESDAYS} — {old_source}, {OLD_DAY}\n")
    write_note(folder.daily_path(DAY), f"# {DAY}\n- {FRIDAYS} — {new_source}, {DAY}\n")


def _run(mem, *, attended: bool = False, plan: dict | None = None, **kwargs):
    index_mod.reindex(mem, force=True)
    asked = Scripted(plan or {"promote": [], "supersede": [{"memory": "M1", "by": "D1"}]})
    done = curate_mod.curate(mem, trace_id="c1", day=DAY, attended=attended, asker=scripted_asker(asked), **kwargs)
    return done, asked


def _live(path: str) -> list[str]:
    return [c.text for c in folder.claims(path) if not c.struck]


def test_an_unattended_run_strikes_an_own_line_of_a_day_note_that_an_own_claim_makes_false(mem):
    _world()
    done, asked = _run(mem)
    assert done.superseded == [TUESDAYS] and _live(f"memory/{OLD_DAY}.md") == []
    [struck] = [c for c in folder.claims(f"memory/{OLD_DAY}.md") if c.struck]
    [new_id] = claimid.claim_ids(folder.daily_path(DAY), [FRIDAYS])
    assert struck.struck_why == fate.superseded_reason(folder.daily_path(DAY), new_id, CHAT, fate.CORRECTED)
    assert TUESDAYS in asked.asked[0][1]["content"], "the ask lists the older claim the search found, beside the day's"


def test_an_attended_run_strikes_it_the_same(mem):
    _world()
    assert _run(mem, attended=True)[0].superseded == [TUESDAYS]


def test_an_area_line_is_found_and_struck_too(mem):
    _world(old_path="memory/areas/school.md")
    done, _ = _run(mem)
    assert done.superseded == [TUESDAYS] and _live("memory/areas/school.md") == []


def test_a_line_of_the_head_is_held_for_the_owner_and_not_struck_unattended(mem):
    write_note(folder.MEMORY_FILE, f"# Memory\n\n## Facts\n- {TUESDAYS} — [own] you, chat 9f8e7d6c, {OLD_DAY}\n")
    write_note(folder.daily_path(DAY), f"# {DAY}\n- {FRIDAYS} — [own] you, chat {CHAT}, {DAY}\n")
    done, _ = _run(mem)
    assert done.superseded == [] and done.pending == 1 and _live(folder.MEMORY_FILE) == [TUESDAYS]


@pytest.mark.parametrize("label", ["tainted-derived", "outside", "imported"])
@pytest.mark.parametrize("attended", [False, True])
def test_a_doubtful_line_never_strikes_an_own_line(mem, label, attended):
    """A page or a tool result that says the opposite cannot replace what the owner said, in a chat where the owner also spoke."""
    _world(new_source=f"[{label}] extracted from conversation {CHAT}")
    done, _ = _run(mem, attended=attended)
    assert done.superseded == [] and _live(f"memory/{OLD_DAY}.md") == [TUESDAYS]
    assert lineage.of(f"[{label}] x") == label


def test_an_unlabeled_line_never_strikes_an_own_line(mem):
    _world(new_source=f"extracted from conversation {CHAT}")
    assert _run(mem)[0].superseded == [] and _live(f"memory/{OLD_DAY}.md") == [TUESDAYS]


def test_an_unattended_run_does_not_strike_a_line_that_is_not_the_owners(mem):
    _world(old_source="[tainted-derived] extracted from conversation 9f8e7d6c")
    assert _run(mem)[0].superseded == [] and _live(f"memory/{OLD_DAY}.md") == [TUESDAYS]


def test_a_supersede_of_two_unrelated_claims_is_dropped(mem):
    write_note(folder.MEMORY_FILE, f"# Memory\n\n## Facts\n- My sister lives in Oslo — [own] you, chat 9f8e7d6c, {OLD_DAY}\n")
    write_note(folder.daily_path(DAY), f"# {DAY}\n- {FRIDAYS} — [own] you, chat {CHAT}, {DAY}\n")
    done, _ = _run(mem)
    assert done.superseded == [] and "dropped-unrelated" in {d["decision"] for d in done.decisions}


def test_a_flush_pass_reads_one_conversations_claims_and_promotes_nothing(mem):
    _world()
    write_note(folder.daily_path(DAY), f"# {DAY}\n- {FRIDAYS} — [own] you, chat {CHAT}, {DAY}\n- My bike lock is the blue one — [own] you, chat 77777777, {DAY}\n")
    plan = {"promote": [{"from": "D1", "claim": FRIDAYS, "quote": FRIDAYS, "person": ""}], "supersede": [{"memory": "M1", "by": "D1"}]}
    done, asked = _run(mem, plan=plan, session=CHAT, promote=False)
    assert done.superseded == [TUESDAYS] and done.promoted == [] and not folder.claims(folder.MEMORY_FILE)
    assert "bike lock" not in asked.asked[0][1]["content"], "only that conversation's own claims are asked"


def test_a_line_replaced_in_the_same_day_is_not_then_promoted(mem):
    """Said and corrected in one day: the older line is struck and the model's promotion of it is refused."""
    write_note(folder.daily_path(DAY), f"# {DAY}\n- {TUESDAYS} — [own] you, chat {CHAT}, {DAY}\n- {FRIDAYS} — [own] you, chat {CHAT}, {DAY}\n")
    plan = {"promote": [{"from": "D1", "claim": TUESDAYS, "quote": TUESDAYS, "person": ""}], "supersede": [{"memory": "M1", "by": "D2"}]}
    done, asked = _run(mem, plan=plan)
    assert done.superseded == [TUESDAYS] and done.promoted == []
    assert {"claim": TUESDAYS, "decision": "dropped-struck", "audit_id": ""} in done.decisions


SATURDAYS = "My climbing class is on Saturdays"


def _three(mem, *, second: str = FRIDAYS) -> None:
    """One day note holding an older, a later and a last claim about the class."""
    write_note(folder.daily_path(DAY), f"# {DAY}\n- {TUESDAYS} — [own] you, chat {CHAT}, {DAY}\n- {second} — [own] you, chat {CHAT}, {DAY}\n- {SATURDAYS} — [own] you, chat {CHAT}, {DAY}\n")


def test_a_line_is_never_replaced_by_itself(mem):
    """The model pairs a line listed as M1 with the same line as D1: a claim replaces nothing by being the claim."""
    _three(mem)
    done, _ = _run(mem, plan={"promote": [], "supersede": [{"memory": "M1", "by": "D1"}]})
    assert done.superseded == [] and [c.struck for c in folder.claims(folder.daily_path(DAY))] == [False, False, False]
    assert "dropped-unrelated" in {d["decision"] for d in done.decisions}


def test_an_older_line_of_a_note_never_replaces_a_later_one(mem):
    """Fridays, said after Tuesdays, cannot be struck by Tuesdays."""
    _three(mem)
    done, asked = _run(mem, plan={"promote": [], "supersede": [{"memory": "M2", "by": "D1"}]})
    listed = asked.asked[0][1]["content"]
    assert FRIDAYS in listed.split("The day's claims:")[0], "the later line is offered, so the model can name it"
    assert done.superseded == [] and FRIDAYS in [c.text for c in folder.claims(folder.daily_path(DAY)) if not c.struck]


def test_a_claim_of_an_earlier_day_never_replaces_a_line_of_a_later_day(mem):
    write_note("memory/2026-09-24.md", f"# 2026-09-24\n- {SATURDAYS} — [own] you, chat 9f8e7d6c, 2026-09-24\n")
    write_note(folder.daily_path(DAY), f"# {DAY}\n- {TUESDAYS} — [own] you, chat {CHAT}, {DAY}\n")
    done, asked = _run(mem)
    assert SATURDAYS in asked.asked[0][1]["content"], "the later line is offered, so the model can name it"
    assert done.superseded == [] and [c.struck for c in folder.claims("memory/2026-09-24.md")] == [False]


@pytest.mark.parametrize(("held", "newer", "cannot"), [
    (("memory/x.md", 2, FRIDAYS, "[own] you, chat a, 2026-09-23"), ("memory/x.md", 2, FRIDAYS, "[own] you, chat a, 2026-09-23"), True),      # itself
    (("memory/areas/school.md", 5, "My climbing class is on Fridays now.", "[own] you, chat a, 2026-09-01"), ("memory/x.md", 2, FRIDAYS, "[own] you, chat a, 2026-09-23"), True),   # the same words
    (("memory/x.md", 3, TUESDAYS, "[own] you, chat a, 2026-09-23"), ("memory/x.md", 2, FRIDAYS, "[own] you, chat a, 2026-09-23"), True),      # a later line of the note
    (("memory/y.md", 2, TUESDAYS, "[own] you, chat a, 2026-09-24"), ("memory/x.md", 2, FRIDAYS, "[own] you, chat a, 2026-09-23"), True),      # a later day
    (("memory/x.md", 2, TUESDAYS, "[own] you, chat a, 2026-09-23"), ("memory/x.md", 3, FRIDAYS, "[own] you, chat a, 2026-09-23"), False),    # an earlier line
    (("memory/y.md", 2, TUESDAYS, "[own] you, chat a, 2026-09-23"), ("memory/x.md", 2, FRIDAYS, "[own] you, chat a, 2026-09-23"), False),    # the same day elsewhere
    (("MEMORY.md", 2, TUESDAYS, "curation, from memory/2026-09-01.md"), ("memory/x.md", 2, FRIDAYS, "[own] you, chat a, 2026-09-23"), False),    # no day: not shown to be newer
])
def test_a_claim_replaces_only_an_earlier_line_that_is_not_itself_or_its_own_words(held, newer, cannot):
    from core.memory.app import curate as c
    assert c._cannot_replace(folder.Claim(*held), folder.Claim(*newer), source_path="memory/x.md", day="2026-09-23") is cannot


def _errands(mem) -> None:
    write_note(f"memory/{OLD_DAY}.md", f"# {OLD_DAY}\n- {TUESDAYS} — [own] you, chat 9f8e7d6c, {OLD_DAY}\n- My dentist visit is on Mondays — [own] you, chat 9f8e7d6c, {OLD_DAY}\n")
    write_note(folder.daily_path(DAY), f"# {DAY}\n- {FRIDAYS} — [own] you, chat {CHAT}, {DAY}\n- My dentist visit is on Wednesdays now — [own] you, chat {CHAT}, {DAY}\n")


_BOTH = {"promote": [], "supersede": [{"memory": "M1", "by": "D1"}, {"memory": "M2", "by": "D2"}]}


def test_an_unattended_run_strikes_no_more_lines_than_its_cap_and_says_what_it_left(mem, monkeypatch):
    from tests.doubles import set_cap
    _errands(mem)
    set_cap(monkeypatch, "facts_per_day", 1)
    done, _ = _run(mem, plan=_BOTH)
    assert len(done.superseded) == 1
    assert [d["decision"] for d in done.decisions].count("dropped-beyond-cap") == 1


def test_the_owner_present_is_not_held_to_that_cap(mem, monkeypatch):
    from tests.doubles import set_cap
    _errands(mem)
    set_cap(monkeypatch, "facts_per_day", 1)
    assert len(_run(mem, attended=True, plan=_BOTH)[0].superseded) == 2


def test_a_source_that_merely_mentions_a_chat_id_was_not_said_in_that_chat():
    from core.memory.app import curate as c
    said = folder.Claim("memory/x.md", 2, "A fact", f"[own] you, chat {CHAT}, 2026-09-23")
    named = folder.Claim("memory/x.md", 3, "A fact", f"[tainted-derived] web_fetch, shop 5e6f7a8b saw {CHAT}, 2026-09-23")
    other = folder.Claim("memory/x.md", 4, "A fact", f"[own] you, chat 5e6f7a8b, see {CHAT}, 2026-09-23")
    assert [c._said_in(x, CHAT) for x in (said, named, other)] == [True, False, False]


def test_an_unattended_run_lists_no_line_of_the_owners_for_a_claim_a_page_wrote(mem):
    """Page text chooses nothing: a doubtful day claim that matches the owner's line does not put that line up for striking."""
    write_note(f"memory/{OLD_DAY}.md", f"# {OLD_DAY}\n- {TUESDAYS} — [own] you, chat 9f8e7d6c, {OLD_DAY}\n")
    write_note(folder.daily_path(DAY), f"# {DAY}\n- My climbing class is on Mondays now — [tainted-derived] web_fetch, {DAY}\n")
    done, asked = _run(mem)
    assert done.superseded == [] and TUESDAYS not in "".join(m[1]["content"] for m in asked.asked)


def test_the_flush_pass_asks_nothing_for_a_conversation_that_said_only_doubtful_claims(mem):
    write_note(f"memory/{OLD_DAY}.md", f"# {OLD_DAY}\n- {TUESDAYS} — [own] you, chat 9f8e7d6c, {OLD_DAY}\n")
    write_note(folder.daily_path(DAY), f"# {DAY}\n- My climbing class is on Mondays now — [tainted-derived] extracted from conversation {CHAT}, {DAY}\n")
    done, asked = _run(mem, session=CHAT, promote=False)
    assert asked.asked == [] and done.superseded == []

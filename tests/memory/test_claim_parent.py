"""A claim says which claim it was built on, and a forget follows it."""

from __future__ import annotations

import json

import pytest

from core.memory.adapters import folder
from core.memory.adapters import index as index_mod
from core.memory.adapters.claimrows import SqlClaims
from core.memory.app import curate as curate_mod
from core.memory.app import pending as pending_mod
from core.memory.app.list_claims import ListClaims
from core.memory.domain import claimedit, claimid
from core.memory.domain.claimview import Scope
from core.memory.factory import service as memory_service
from tests.doubles import fresh_db, scripted_asker, write_note
from tests.memory.test_curate import Scripted

DAY = "2026-09-23"
SAID = f"you, chat, {DAY}"
PARENT = "0123456789abcdef"


def test_a_source_names_its_parent_after_its_label_and_before_the_rest():
    stamped = claimedit.derived_source(f"[own] curation, from memory/{DAY}.md", PARENT)
    assert stamped == f"[own] built on {PARENT}, curation, from memory/{DAY}.md"
    assert claimedit.parent_of(stamped + f", {DAY}") == PARENT


def test_no_parent_leaves_the_source_alone_and_reads_back_as_none():
    assert claimedit.derived_source("curation, from x", "") == "curation, from x"
    assert claimedit.parent_of("[own] curation, from x, 2026-09-01") == ""
    assert claimedit.parent_of("") == ""


def test_a_pin_is_a_copy_and_never_a_parent_but_a_pin_of_a_derived_claim_stays_derived():
    pin = claimedit.pin_source(claimedit.derived_source("[own] curation, from x", PARENT), "fedcba9876543210")
    assert claimedit.pin_origin(pin) == "fedcba9876543210"
    assert claimedit.parent_of(pin) == PARENT
    assert claimedit.parent_of(claimedit.pin_source("[own] you, chat", "fedcba9876543210")) == ""


def test_an_id_that_is_not_sixteen_hex_digits_is_no_parent():
    assert claimedit.parent_of("built on nothing, curation") == ""
    assert claimedit.parent_of("built on 0123456789abcdeff, x") == ""


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    conn = fresh_db(tmp_path / "m.db")
    yield conn
    conn.close()


class Scripted:
    provider = "ollama-local"

    def __init__(self, answer: dict):
        self.answer = answer

    def chat(self, messages, **kwargs):
        from core.inference.model import ChatResult

        return ChatResult(text=json.dumps(self.answer), model="scripted", provider=self.provider,
                          tokens_in=10, tokens_out=10)


def _promoted(mem, claim="The NAS is called wrenlow.", **extra):
    write_note(folder.daily_path(DAY), f"# {DAY}\n- The NAS is called wrenlow, at home — {SAID}\n"
               f"- Marco Diaz runs the meetup — {SAID}\n- Marco Diaz has a switch — {SAID}")
    plan = {"promote": [{"from": "D1", "claim": claim, "quote": "The NAS is called wrenlow", **extra}],
            "supersede": []}
    curate_mod.curate(mem, trace_id="c1", day=DAY, asker=scripted_asker(Scripted(plan)))
    index_mod.reindex(mem)


def _by_text(mem, view, text):
    """Searched for: a day's line with a filed copy is listed only then."""
    return next(c for c in ListClaims(SqlClaims(mem))(view, text).claims if c.text == text)


def test_a_promoted_claim_is_built_on_the_day_claim_and_the_day_claim_counts_it(mem):
    _promoted(mem)
    day = _by_text(mem, "days", "The NAS is called wrenlow, at home")
    head = _by_text(mem, "head", "The NAS is called wrenlow.")
    assert head.parent == day.id == claimid.claim_id(folder.daily_path(DAY),
                                                     "The NAS is called wrenlow, at home", 0)
    assert (day.derived, head.derived, day.parent) == (1, 0, "")


def test_a_claim_filed_under_an_area_is_built_on_the_day_claim_too(mem, monkeypatch):
    monkeypatch.setattr("core.memory.app.areas.slug_of", lambda raw, conn=None: str(raw or "").strip() or "")
    _promoted(mem, area="home")
    day = _by_text(mem, "days", "The NAS is called wrenlow, at home")
    [filed] = ListClaims(SqlClaims(mem))("area:home").claims
    assert filed.parent == day.id and day.derived == 1


def test_a_claim_filed_under_a_person_is_built_on_the_day_claim_too(mem):
    write_note(folder.daily_path(DAY), f"# {DAY}\n- Marco Diaz runs the Saturday meetup — {SAID}\n"
               f"- Marco Diaz has a spare switch — {SAID}")
    plan = {"promote": [{"from": "D1", "claim": "Marco Diaz runs the Saturday meetup.",
                         "quote": "Marco Diaz runs the Saturday meetup", "person": "Marco Diaz"}],
            "supersede": []}
    curate_mod.curate(mem, trace_id="c1", day=DAY, asker=scripted_asker(Scripted(plan)))
    index_mod.reindex(mem)
    day = _by_text(mem, "days", "Marco Diaz runs the Saturday meetup")
    filed = ListClaims(SqlClaims(mem))("people").claims
    assert [c.parent for c in filed] == [day.id] and day.derived == 2


def test_forgetting_the_day_claim_strikes_what_was_built_on_it_under_one_trace(mem):
    _promoted(mem)
    memory = memory_service(mem)
    day = _by_text(mem, "days", "The NAS is called wrenlow, at home")
    done = memory.forget_claim(day.id, trace_id="t-forget")
    assert [c.text for c in done.also] == ["The NAS is called wrenlow."]
    index_mod.reindex(mem)
    live = {c.text for c in ListClaims(SqlClaims(mem))("recent").claims}
    assert "The NAS is called wrenlow." not in live and "The NAS is called wrenlow, at home" not in live
    memory.revert_trace("t-forget")
    index_mod.reindex(mem)
    live = {c.text for c in ListClaims(SqlClaims(mem))("recent").claims}
    assert {"The NAS is called wrenlow.", "The NAS is called wrenlow, at home"} <= live


def test_forgetting_the_built_claim_leaves_the_day_claim_it_came_from(mem):
    _promoted(mem)
    memory = memory_service(mem)
    head = _by_text(mem, "head", "The NAS is called wrenlow.")
    done = memory.forget_claim(head.id, trace_id="t-forget")
    assert done.also == ()
    index_mod.reindex(mem)
    assert _by_text(mem, "days", "The NAS is called wrenlow, at home").derived == 0


def test_a_pin_of_a_built_claim_goes_with_the_day_claim_it_stands_on(mem):
    _promoted(mem)
    memory = memory_service(mem)
    head = _by_text(mem, "head", "The NAS is called wrenlow.")
    pin = memory.pin_claim(head.id, trace_id="t-pin").claim
    index_mod.reindex(mem)
    assert pin.parent and _by_text(mem, "head", "The NAS is called wrenlow.").pin == pin.id
    day = _by_text(mem, "days", "The NAS is called wrenlow, at home")
    assert day.derived == 2
    done = memory.forget_claim(day.id, trace_id="t-forget")
    assert {c.text for c in done.also} == {"The NAS is called wrenlow."} and len(done.also) == 2


def test_a_claim_built_on_a_day_claim_that_was_edited_stands_on_its_own_again(mem):
    _promoted(mem)
    memory = memory_service(mem)
    day = _by_text(mem, "days", "The NAS is called wrenlow, at home")
    memory.edit_claim(day.id, "The NAS is called wrenlow, in the cupboard", day.sha256, trace_id="t-edit")
    index_mod.reindex(mem)
    reworded = _by_text(mem, "days", "The NAS is called wrenlow, in the cupboard")
    assert reworded.derived == 0
    assert memory.derived_claims(reworded.id) == []
    assert _by_text(mem, "head", "The NAS is called wrenlow.").parent == day.id


@pytest.fixture
def stored(mem):
    write_note("MEMORY.md", f"# MEMORY\n\n## Pinned\n- Sign emails Sam — [own] {SAID}\n\n## About you\n"
               f"- Lives in Unit 4B — [outside] mail, {DAY}\n- Old habit — {SAID}\n")
    write_note(f"memory/{DAY}.md", f"# {DAY}\n- Ran 5 km — [own] {SAID}\n- Read a page — [tainted-derived] web, {DAY}")
    write_note("memory/people/dana.md", f"# Dana\n- Dana manages the lease — [outside] mail, {DAY}")
    write_note("memory/areas/homelab.md", f"---\nas_of: {DAY}\n---\n## Claims\n- nas-backup is 3.8 TB — [own] x, {DAY}")
    write_note("memory/areas/money.md", f"---\nas_of: {DAY}\n---\n## Claims\n- Rent is 1900 — [own] x, {DAY}")
    index_mod.reindex(mem)
    return mem


def _texts(conn, view, scope=None):
    return [c.text for c in ListClaims(SqlClaims(conn))(view, "", None, 50, scope).claims]


def test_each_tier_has_its_own_view(stored):
    assert _texts(stored, "pinned") == ["Sign emails Sam"]
    assert sorted(_texts(stored, "head")) == ["Lives in Unit 4B", "Old habit"]
    assert _texts(stored, "people") == ["Dana manages the lease"]
    assert sorted(_texts(stored, "areas")) == ["Rent is 1900", "nas-backup is 3.8 TB"]
    assert sorted(_texts(stored, "days")) == ["Ran 5 km", "Read a page"]


def test_a_scope_keeps_the_claims_in_a_spaces_areas_or_everything_else(stored):
    homelab = Scope(("homelab",))
    assert _texts(stored, "recent", homelab) == ["nas-backup is 3.8 TB"]
    assert "nas-backup is 3.8 TB" not in _texts(stored, "recent", Scope(("homelab",), inside=False))
    assert "Sign emails Sam" in _texts(stored, "recent", Scope(("homelab",), inside=False))
    assert _texts(stored, "recent", Scope((), inside=True)) == []
    assert len(_texts(stored, "recent", Scope((), inside=False))) == len(_texts(stored, "recent"))
    assert _texts(stored, "areas", Scope(("money",))) == ["Rent is 1900"]


def test_a_query_and_a_scope_narrow_together(stored):
    page = ListClaims(SqlClaims(stored))("recent", "rent", None, 50, Scope(("money",)))
    assert [c.text for c in page.claims] == ["Rent is 1900"]
    assert ListClaims(SqlClaims(stored))("recent", "rent", None, 50, Scope(("homelab",))).claims == []


def test_the_totals_count_every_live_claim_by_its_label(stored):
    totals = SqlClaims(stored).totals()
    assert (totals.claims, totals.own, totals.outside, totals.tainted, totals.unlabeled) == (
        8, 4, 2, 1, 1)


def test_the_totals_follow_a_scope(stored):
    totals = SqlClaims(stored).totals(Scope(("homelab",)))
    assert (totals.claims, totals.own) == (1, 1)


def test_a_struck_claim_is_in_no_total(stored):
    memory = memory_service(stored)
    old = next(c for c in ListClaims(SqlClaims(stored))("head").claims if c.text == "Old habit")
    before = SqlClaims(stored).totals().claims
    memory.forget_claim(old.id, trace_id="t")
    index_mod.reindex(stored)
    assert SqlClaims(stored).totals().claims == before - 1


def _filed(conn, *notes: tuple[str, str]) -> None:
    """A day line, and each `(note, text)` curation filed from it."""
    write_note(f"memory/{DAY}.md", f"# {DAY}\n- The rent is 1900 a month — [own] {SAID}\n- Ran 5 km — [own] {SAID}")
    (day_id, _) = claimid.claim_ids(f"memory/{DAY}.md", ["The rent is 1900 a month", "Ran 5 km"])
    for path, text in notes:
        write_note(path, f"# X\n\n## Claims\n- {text} — [own] built on {day_id}, curation, from memory/{DAY}.md, {DAY}")
    index_mod.reindex(conn)


AREA = ("memory/areas/money.md", "Your rent is 1900 a month")


def test_a_filed_fact_is_one_row_and_one_count_and_search_still_finds_the_days_line(mem):
    """#234: the day's line and its filed copy were two rows and two counts."""
    _filed(mem)
    assert SqlClaims(mem).totals().claims == 2
    _filed(mem, AREA)
    totals = SqlClaims(mem).totals()
    assert (totals.claims, totals.own) == (2, 2)
    assert _texts(mem, "days") == ["Ran 5 km"] and _texts(mem, "areas") == [AREA[1]]
    assert "The rent is 1900 a month" in [c.text for c in ListClaims(SqlClaims(mem))("days", "rent").claims]


def test_a_fact_filed_in_memory_md_and_under_a_person_is_one_count(mem):
    _filed(mem, ("MEMORY.md", AREA[1]), ("memory/people/ana.md", AREA[1]))
    assert SqlClaims(mem).totals().claims == 2


def test_a_copy_in_another_spaces_area_never_hides_the_days_line_from_this_one(mem):
    """The row that is shown is the one this listing may show: a sealed area's copy is not in it."""
    _filed(mem, AREA)
    inside, outside = Scope(("money",)), Scope(("money",), inside=False)
    assert sorted(_texts(mem, "days", outside)) == ["Ran 5 km", "The rent is 1900 a month"]
    assert (SqlClaims(mem).totals(inside).claims, SqlClaims(mem).totals(outside).claims) == (1, 2)


def test_a_forgotten_copy_goes_with_its_day_line_and_undo_brings_back_one_row(mem):
    _filed(mem, AREA)
    memory = memory_service(mem)
    (copy,) = ListClaims(SqlClaims(mem))("areas").claims
    memory.forget_claim(copy.id, trace_id="t", origin=True)
    assert (SqlClaims(mem).totals().claims, _texts(mem, "days")) == (1, ["Ran 5 km"])
    memory.restore_claim([copy.id], trace_id="t2", why="undone")
    assert (SqlClaims(mem).totals().claims, _texts(mem, "areas")) == (2, [AREA[1]])


def test_forgetting_only_the_copy_leaves_its_source_and_says_so_by_listing_it(mem):
    """The sheet promises "Its source stays", and the line may hold another fact: while it stands in the notes, Recent shows it."""
    _filed(mem, AREA)
    (copy,) = ListClaims(SqlClaims(mem))("areas").claims
    memory_service(mem).forget_claim(copy.id, trace_id="t")
    assert (SqlClaims(mem).totals().claims, sorted(_texts(mem, "days"))) == (2, ["Ran 5 km", "The rent is 1900 a month"])


@pytest.mark.parametrize("person", ["", "Ana"])
def test_a_fact_the_tidy_held_and_the_owner_kept_is_one_row_and_one_count(mem, person):
    """The kept copy names the day's line, as one filed at once does."""
    facts = ["Ana has passport number X7731904", "Ana has a bike"]
    write_note(f"memory/{DAY}.md", f"# {DAY}\n" + "\n".join(f"- {f} — [own] {SAID}" for f in facts))
    curate_mod.curate(mem, trace_id="t", day=DAY, asker=scripted_asker(Scripted(
        {"supersede": [], "promote": [{"from": "D1", "claim": facts[0], "quote": facts[0], "person": person}]})))
    held = pending_mod.held()
    assert len(held) == (2 if person else 1)
    pending_mod.decide(mem, [{"line": h.line, "text": h.claim, "decision": "keep"} for h in held], trace_id="t2")
    index_mod.reindex(mem)
    assert (SqlClaims(mem).totals().claims, _texts(mem, "days")) == (2, [facts[1]])

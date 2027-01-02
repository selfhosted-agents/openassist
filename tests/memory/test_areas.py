"""Area notes: `memory/areas/<slug>.md`, filed and rewritten by curation, read over the API."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from tests.doubles import fresh_db
from core.memory.app import areas as areas_mod
from core.memory.app import curate as curate_mod
from core.memory.adapters import folder
from core.memory.app import pending as pending_mod
from core.memory.adapters import store
from tests.doubles import scripted_asker, set_cap, write_note
from tests.memory.test_curate import DAY, Scripted

TOKEN = "areas-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
MONEY = "memory/areas/money.md"


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    conn = fresh_db(tmp_path / "m.db")
    yield conn
    conn.close()


def _day(claims, day=DAY):
    write_note(folder.daily_path(day),
               f"# {day}\n" + "\n".join(f"- {c} — you, chat, {day}" for c in claims))


def _file(mem, text, quote, area="money", day=DAY, **kw):
    model = Scripted({"promote": [{"from": "D1", "claim": text, "quote": quote, "area": area}],
                      "supersede": []})
    return curate_mod.curate(mem, trace_id="t", day=day, asker=scripted_asker(model), **kw)


def test_a_mortgage_claim_lands_in_the_money_area_not_the_head(mem):
    _day(["The mortgage is 410000 at Crestline"])
    done = _file(mem, "The mortgage is 410000 at Crestline", "The mortgage is 410000")
    text = folder.read(MONEY)
    assert "The mortgage is 410000 at Crestline" in text
    assert text.startswith("---\n") and f"as_of: {DAY}" in text and "volatility: slow" in text
    assert "## Claims" in text and "question:" in text and "title: Money" in text
    assert not store.resolve(folder.MEMORY_FILE).exists()
    assert [d["decision"] for d in done.decisions] == ["area-file"] and done.decisions[0]["audit_id"]
    assert "The mortgage is 410000" in folder.read(folder.daily_path(DAY))


def test_a_second_claim_about_it_strikes_the_line_beneath_the_new_one_and_moves_as_of(mem):
    _day(["The mortgage is 410000 at Crestline"])
    _file(mem, "The mortgage is 410000 at Crestline", "The mortgage is 410000")
    later = "2026-09-24"
    _day(["The mortgage is 395000 at Crestline"], later)
    done = _file(mem, "The mortgage is 395000 at Crestline",
                 "The mortgage is 395000", day=later)
    text = folder.read(MONEY)
    assert f"as_of: {later}" in text and done.decisions[0]["decision"] == "area-rewrite"
    assert "410000" in folder.read(folder.daily_path(DAY))
    assert "395000" in folder.read(folder.daily_path(later))
    # The old line stays as the note's history, struck for the day claim that replaced it: it is what an Undo puts back.
    assert [(c.text, c.struck) for c in folder.claims(MONEY)] == [("The mortgage is 410000 at Crestline", True), ("The mortgage is 395000 at Crestline", False)]
    assert folder.claims(MONEY)[0].struck_why.startswith(f"superseded by {folder.daily_path(later)}, claim ")


def test_an_unlisted_area_files_nothing_there(mem):
    _day(["The mortgage is 410000 at Crestline"])
    _file(mem, "The mortgage is 410000 at Crestline", "The mortgage is 410000", area="pets")
    assert not store.resolve(MONEY).exists()
    assert "Crestline" in folder.read(folder.MEMORY_FILE)


def test_an_unattended_run_stages_an_area_write_like_a_head_edit(mem):
    _day(["The mortgage is 410000 at Crestline"])
    done = _file(mem, "The mortgage is 410000 at Crestline", "The mortgage is 410000",
                 attended=False)
    assert not store.resolve(MONEY).exists()
    assert done.pending == 1
    assert "area money: The mortgage is 410000" in folder.read(folder.PENDING_FILE)


def test_the_slug_list_is_config(mem, monkeypatch):
    from core.config import routing

    assert areas_mod.slugs() == list(areas_mod.DEFAULT_AREAS)
    monkeypatch.setattr(routing.Dial, "memory_areas", lambda self: ["pets"])
    assert areas_mod.slugs() == ["pets"] and areas_mod.slug_of("money") == ""


def test_the_tree_lists_areas_and_a_fast_note_carries_its_banner(mem):
    client = TestClient(create_app(None))
    write_note(MONEY, "---\ntitle: Money\nquestion: q\nas_of: 2026-10-01\nvolatility: fast\n---\n"
                      "Body\n\n## Claims\n- Rent is 2000 — you, chat, 2026-10-01\n")
    tree = client.get("/api/v1/memory/notes", headers=AUTH).json()["notes"]
    assert MONEY in [n["path"] for n in tree]
    for path in ("areas/money", MONEY):
        body = client.get(f"/api/v1/memory/notes/{path}", headers=AUTH).json()
        assert body["path"] == MONEY and body["area"]["banner"] == "last confirmed 2026-10-01"
        assert [c["text"] for c in body["claims"]] == ["Rent is 2000"]


def test_a_slow_note_has_no_banner():
    assert areas_mod.banner(MONEY, "---\nas_of: 2026-10-01\nvolatility: slow\n---\n") == ""
    assert json.dumps(areas_mod.meta_of("---\nas_of: 2026-10-01\n---\n")) == '{"as_of": "2026-10-01"}'


def test_two_different_money_facts_stand_side_by_side(mem):
    _day(["Rent is 2000 per month"])
    _file(mem, "Rent is 2000 per month", "Rent is 2000 per month")
    later = "2026-09-24"
    _day(["The electricity bill is 120 per month"], later)
    _file(mem, "The electricity bill is 120 per month", "The electricity bill is 120 per month", day=later)
    _day(["The mortgage is 410000 at Crestline"], "2026-09-25")
    _file(mem, "The mortgage is 410000 at Crestline", "The mortgage is 410000 at Crestline", day="2026-09-25")
    _day(["The checking account is at Crestline Bank"], "2026-09-26")
    _file(mem, "The checking account is at Crestline Bank", "The checking account is at Crestline Bank",
          day="2026-09-26")
    assert [c.text for c in folder.claims(MONEY)] == [
        "Rent is 2000 per month", "The electricity bill is 120 per month",
        "The mortgage is 410000 at Crestline", "The checking account is at Crestline Bank"]


def test_payments_sharing_a_verb_and_a_month_and_a_mortgage_rate_all_stand(mem):
    facts = ["The owner pays 2000 per month in rent", "The owner pays 120 per month for electricity",
             "The owner pays 90 per month for car insurance",
             "The mortgage is 410000 at Crestline", "The mortgage rate is 6.1 percent"]
    for n, fact in enumerate(facts):
        day = f"2026-09-{20 + n}"
        _day([fact], day)
        _file(mem, fact, fact, day=day)
    assert [c.text for c in folder.claims(MONEY)] == facts


def test_striking_the_source_claim_strikes_its_area_copy(mem):
    _day(["The mortgage is 410000 at Crestline"])
    _file(mem, "The mortgage is 410000 at Crestline", "The mortgage is 410000")
    assert [c.text for c in folder.claims(MONEY) if not c.struck]
    [claim] = folder.claims(folder.daily_path(DAY))
    folder.supersede(mem, claim.path, claim.line_no, actor="owner:chat", trace_id="f")
    curate_mod.curate(mem, trace_id="t", day=DAY, asker=None)
    assert not [c for c in folder.claims(MONEY) if not c.struck]


def _tagged_day(label, text):
    write_note(folder.daily_path(DAY), f"# {DAY}\n- {text} — [{label}] you, chat, {DAY}")


def test_an_own_claim_is_filed_unattended_and_a_derived_one_is_held_even_attended(mem):
    own = "The mortgage is 410000 at Crestline"
    _tagged_day("own", own)
    done = _file(mem, own, "The mortgage is 410000", attended=False)
    assert done.pending == 0
    assert own in " ".join(c.text for c in folder.claims(MONEY))

    derived = "The electricity bill is 120 per month"
    _tagged_day("tainted-derived", derived)
    done = _file(mem, derived, "The electricity bill is 120", attended=True)
    assert done.pending == 1
    assert derived not in " ".join(c.text for c in folder.claims(MONEY))
    assert "area money:" in folder.read(folder.PENDING_FILE)


def test_placing_the_same_claim_twice_books_an_already_present_decision(mem):
    from core.memory.domain import lineage as lineage_mod

    def _place(report):
        areas_mod.place(mem, report, slug="money",
                        claim="The mortgage is 410000 at Crestline",
                        label=lineage_mod.OWN, day=DAY,
                        source_path="2026-09-23.md", trace_id="t")

    first = curate_mod.Curated(day=DAY)
    _place(first)
    assert [d["decision"] for d in first.decisions] == ["area-file"]

    again = curate_mod.Curated(day=DAY)
    _place(again)
    assert [d["decision"] for d in again.decisions] == ["area-already-present"]
    assert again.decisions[0]["audit_id"] == ""


def test_an_attended_place_strikes_the_area_line_an_unattended_run_held(mem):
    from core.memory.domain import lineage as lineage_mod
    claim = "The mortgage is 410000 at Crestline"
    _day([claim])
    held = _file(mem, claim, "The mortgage is 410000", attended=False)
    assert held.pending == 1

    report = curate_mod.Curated(day=DAY)
    areas_mod.place(mem, report, slug="money", claim=claim, label=lineage_mod.OWN, day=DAY,
                    source_path=folder.daily_path(DAY), trace_id="t")
    pending = folder.claims(folder.PENDING_FILE)
    assert pending and all(c.struck for c in pending)


def test_an_attended_place_of_a_claim_already_standing_strikes_the_held_line(mem):
    from core.memory.domain import lineage as lineage_mod
    claim = "The mortgage is 410000 at Crestline"
    _day([claim])
    assert _file(mem, claim, "The mortgage is 410000", attended=False).pending == 1
    areas_mod.place(mem, curate_mod.Curated(day=DAY), slug="money", claim=claim,
                    label=lineage_mod.OWN, day=DAY, source_path=folder.daily_path(DAY),
                    trace_id="t")
    # the claim now stands with as_of == day; hold again, then place: the already-present branch
    pending_mod.hold(mem, kind="area money", claim=claim, day=DAY,
                     source_path=folder.daily_path(DAY), trace_id="t")
    assert [c for c in folder.claims(folder.PENDING_FILE) if not c.struck]
    report = curate_mod.Curated(day=DAY)
    areas_mod.place(mem, report, slug="money", claim=claim, label=lineage_mod.OWN, day=DAY,
                    source_path=folder.daily_path(DAY), trace_id="t")
    assert [d["decision"] for d in report.decisions] == ["area-already-present"]
    assert all(c.struck for c in folder.claims(folder.PENDING_FILE))


def _plan(*items) -> Scripted:
    """A plan filing each `(day line, area, claim)`; a bare claim is its own day line."""
    return Scripted({"supersede": [], "promote": [{"from": f"D{n}", "claim": claim, "quote": claim, "area": area}
                                                  for n, area, claim in items]})


def _tidy(mem, model, **kw):
    return curate_mod.curate(mem, trace_id="t", day=DAY, asker=scripted_asker(model), **kw)


def test_a_second_tidy_files_the_facts_the_first_left_and_no_run_files_more_than_the_cap(mem, monkeypatch):
    """#229: the facts already filed used up the run's places, so the ones after them were never reached."""
    set_cap(monkeypatch, "ask_claims", 1000)
    words = "ant bee cat dog elk fox gnu hen ibis jay koi lark mole newt owl pig quail rat seal toad".split()
    facts = [f"{word.title()} {word}house {word}field costs {i}" for i, word in enumerate(words, start=10)]
    _day(facts)
    model = _plan(*((i, "money", fact) for i, fact in enumerate(facts, start=1)))
    first, second, third = (_tidy(mem, model) for _ in range(3))
    made = [sum(d["decision"] in areas_mod.LANDED for d in run.decisions) for run in (first, second, third)]
    assert (made, [first.capped, second.capped, third.capped]) == ([12, 8, 0], [8, 0, 0])
    assert sorted(c.text for c in folder.claims(MONEY) if not c.struck) == facts


def test_a_fact_already_waiting_for_the_owner_takes_no_place_from_a_new_one(mem, monkeypatch):
    set_cap(monkeypatch, "ask_claims", 1000)
    set_cap(monkeypatch, "facts_per_day", 2)
    numbers = [f"My account number is {i}7731904" for i in range(1, 6)]
    _day(numbers)
    model = _plan(*((i, "money", claim) for i, claim in enumerate(numbers, start=1)))
    assert [(run.pending, run.capped) for run in (_tidy(mem, model) for _ in range(4))] == [(2, 3), (2, 1), (1, 0), (0, 0)]


def test_two_lines_of_a_day_that_restate_each_other_do_not_take_turns_at_every_tidy(mem):
    lines = ["The mortgage is 410000 at Crestline", "The mortgage is 395000 at Crestline"]
    _day(lines)
    model = _plan((1, "money", lines[0]), (2, "money", lines[1]))
    _tidy(mem, model)
    after = folder.read(MONEY)
    assert [d["decision"] for d in _tidy(mem, model).decisions] == ["area-already-present"] * 2
    assert folder.read(MONEY) == after and [c.text for c in folder.claims(MONEY) if not c.struck] == [lines[1]]


def _said(run) -> list[tuple[str, str]]:
    return [(d["decision"], d["claim"]) for d in run.decisions]


def _previewed_then_made(mem, model) -> tuple[list, list]:
    """What a preview says of a day and what the run then does, the preview having written nothing."""
    before = {e["path"]: folder.read(e["path"]) for e in folder.tree()}, folder.claims(folder.PENDING_FILE)
    told = _tidy(mem, model, preview=True)
    assert ({e["path"]: folder.read(e["path"]) for e in folder.tree()}, folder.claims(folder.PENDING_FILE)) == before, "the preview wrote"
    return _said(told), _said(_tidy(mem, model))


def test_a_preview_says_what_the_run_does_and_offers_nothing_that_already_stands(mem, monkeypatch):
    """#235: the preview offered to keep facts already filed, and called a reworded line new."""
    set_cap(monkeypatch, "ask_claims", 1000)
    lines = ["The mortgage is 410000 at Crestline", "Ana waters the ferns", "The mortgage is 395000 at Crestline",
             "My passport number is X7731904"]
    _day(lines)
    first = _plan((1, "money", lines[0]), (2, "home", lines[1]), (4, "documents", lines[3]))
    told, made = _previewed_then_made(mem, first)
    assert told == made == [("area-file", lines[0]), ("area-file", lines[1]), ("pending-head", lines[3])]
    second = _plan((1, "money", lines[0]), (2, "home", lines[1]), (3, "money", lines[2]), (4, "documents", lines[3]))
    told, made = _previewed_then_made(mem, second)
    assert told[:3] == made[:3] == [("area-already-present", lines[0]), ("area-already-present", lines[1]), ("area-rewrite", lines[2])]
    assert told[3] == ("echo", lines[3]), "it waits for the owner already, so the tidy would do nothing"


def test_a_preview_reads_a_line_against_the_ones_above_it_as_the_run_does(mem):
    lines = ["The mortgage is 410000 at Crestline", "The mortgage is 395000 at Crestline"]
    _day(lines)
    told, made = _previewed_then_made(mem, _plan((1, "money", lines[0]), (2, "money", lines[1])))
    assert told == made == [("area-file", lines[0]), ("area-rewrite", lines[1])]


def test_a_fact_told_again_on_a_later_day_is_not_called_new(mem):
    claim = "The mortgage is 410000 at Crestline"
    _day([claim], "2026-09-01")
    _file(mem, claim, claim, day="2026-09-01")
    _day([claim])
    told, made = _previewed_then_made(mem, _plan((1, "money", claim)))
    assert told == made == [("area-already-present", claim)]
    assert f"as_of: {DAY}" in folder.read(MONEY)


def test_a_preview_checks_what_already_stands_under_a_person(mem):
    lines = ["Ana waters the ferns", "Ana has a red bike"]
    _day(lines)
    write_note("memory/people/ana.md", f"# Ana\n- {lines[0]} — [own] you, chat, {DAY}\n")
    model = Scripted({"supersede": [], "promote": [{"from": "D1", "claim": lines[0], "quote": lines[0], "person": "Ana"}]})
    write_note(folder.daily_path(DAY), f"# {DAY}\n" + "\n".join(f"- {c} — [own] you, chat, {DAY}" for c in lines))
    told, made = _previewed_then_made(mem, model)
    assert told == made == [("promoted", lines[0]), ("person-already-present", lines[0])]


@pytest.mark.parametrize("claims", [["Ana waters the ferns", "The mortgage is 410000"], ["My passport number is X7731904", "My account number is 47731904"]])
def test_a_preview_counts_a_fact_told_twice_once_against_the_cap(mem, monkeypatch, claims):
    """What an earlier line of the preview would file or hold stands for the later ones, as it does in the run."""
    set_cap(monkeypatch, "ask_claims", 1000)
    set_cap(monkeypatch, "facts_per_day", 1)
    _day(claims)
    told, made = (_tidy(mem, _plan((1, "home", claims[0]), (1, "home", claims[0]), (2, "money", claims[1])), preview=p) for p in (True, False))
    assert told.capped == made.capped == 1
    beyond = [d["claim"] for d in told.decisions if d["decision"] == "dropped-beyond-cap"]
    assert beyond == [d["claim"] for d in made.decisions if d["decision"] == "dropped-beyond-cap"] == [claims[1]]


def test_a_hold_told_twice_leaves_room_for_the_next_in_the_preview_too(mem, monkeypatch):
    set_cap(monkeypatch, "ask_claims", 1000)
    set_cap(monkeypatch, "facts_per_day", 2)
    a, b = "My passport number is X7731904", "My account number is 47731904"
    _day([a, b])
    told, made = (_tidy(mem, _plan((1, "home", a), (1, "home", a), (2, "home", b)), preview=p) for p in (True, False))
    assert (told.pending, told.capped) == (made.pending, made.capped) == (2, 0)

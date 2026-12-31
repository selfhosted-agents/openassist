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
from tests.doubles import scripted_asker, write_note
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
                        source_path="2026-09-23.md", trace_id="t", attended=True)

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
                    source_path=folder.daily_path(DAY), trace_id="t", attended=True)
    pending = folder.claims(folder.PENDING_FILE)
    assert pending and all(c.struck for c in pending)


def test_an_attended_place_of_a_claim_already_standing_strikes_the_held_line(mem):
    from core.memory.domain import lineage as lineage_mod
    claim = "The mortgage is 410000 at Crestline"
    _day([claim])
    assert _file(mem, claim, "The mortgage is 410000", attended=False).pending == 1
    areas_mod.place(mem, curate_mod.Curated(day=DAY), slug="money", claim=claim,
                    label=lineage_mod.OWN, day=DAY, source_path=folder.daily_path(DAY),
                    trace_id="t", attended=True)
    # the claim now stands with as_of == day; hold again, then place: the already-present branch
    pending_mod.hold(mem, kind="area money", claim=claim, day=DAY,
                     source_path=folder.daily_path(DAY), trace_id="t")
    assert [c for c in folder.claims(folder.PENDING_FILE) if not c.struck]
    report = curate_mod.Curated(day=DAY)
    areas_mod.place(mem, report, slug="money", claim=claim, label=lineage_mod.OWN, day=DAY,
                    source_path=folder.daily_path(DAY), trace_id="t", attended=True)
    assert [d["decision"] for d in report.decisions] == ["area-already-present"]
    assert all(c.struck for c in folder.claims(folder.PENDING_FILE))

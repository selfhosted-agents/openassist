"""`GET /memory/claims`, `/memory/areas` and `/memory/people`: the owner's claims by view, a cursor page at a time."""

from __future__ import annotations

import pytest

from tests.doubles import fresh_db, write_note

CLAIMS = "/api/v1/memory/claims"
SAID = "you, chat, "
HEAD = f"""# MEMORY

## Pinned
- The tutor is Dr Marlowe — [own] {SAID}2026-09-20

## About you
- The NAS is called wrenlow — [own] {SAID}2026-09-23
- Budget is 1900 — [outside] mail, 2026-09-01
"""
NOTES = {
    "MEMORY.md": HEAD,
    "memory/2026-09-24.md": f"# 2026-09-24\n- Ran 5 km — {SAID}2026-09-24\n"
                            f"- Booked the tutor — [tainted-derived] {SAID}2026-09-24\n",
    "memory/areas/money.md": "---\nas_of: 2026-09-21\n---\n## Claims\n"
                             "- Budget is 2000 — curation, from memory/2026-09-21.md, 2026-09-21\n"
                             "- Reserve is 12000 — [own] curation, from memory/2026-09-20.md, "
                             "2026-09-20\n",
    "memory/areas/home.md": f"## Claims\n- The printer is serviced in May — {SAID}2026-09-10\n",
    "memory/people/dana.md": f"# Dana\n- Dana is the tutor's niece — {SAID}2026-09-22\n",
    "memory/people/dr-marlowe.md": f"# Dr Marlowe\n- Dr Marlowe works Fridays — {SAID}2026-09-18\n"
                                  f"- Dr Marlowe has a bike — {SAID}2026-09-19\n",
}


@pytest.fixture
def api(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from core.api import create_app

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "test-token-abc")
    monkeypatch.setenv("OPENASSIST_SCHEDULER", "1")
    db = tmp_path / "openassist.db"
    fresh_db(db).close()
    client = TestClient(create_app(db))
    client.headers.update({"Authorization": "Bearer test-token-abc"})
    return client


def _reindex(tmp_path):
    from core.db import migrate as migrations
    from core.memory.adapters import index as index_mod

    conn = migrations.connect(tmp_path / "openassist.db")
    index_mod.reindex(conn)
    conn.close()


@pytest.fixture
def seeded(api, tmp_path):
    """The notes as a person would leave them by hand (the owner's `PUT` refuses frontmatter), indexed by a rebuild."""
    for path, text in NOTES.items():
        write_note(path, text)
    _reindex(tmp_path)
    return api


def _texts(api, **params):
    answered = api.get(CLAIMS, params=params)
    assert answered.status_code == 200, answered.text
    return [c["text"] for c in answered.json()["claims"]]


def test_an_empty_folder_lists_nothing_in_every_view(api):
    for view in ("recent", "pinned", "head", "held", "area:money", "person:dana"):
        assert api.get(CLAIMS, params={"view": view}).json() == {"claims": [], "next": None}
    assert api.get("/api/v1/memory/areas").json() == {"areas": []}
    assert api.get("/api/v1/memory/people").json() == {"people": []}


def test_a_claim_is_the_shape_the_page_reads(seeded):
    [vet] = seeded.get(CLAIMS, params={"view": "pinned"}).json()["claims"]
    head = seeded.get("/api/v1/memory/notes/MEMORY.md").json()["sha256"]
    assert vet == {
        "id": vet["id"], "text": "The tutor is Dr Marlowe", "source": f"[own] {SAID}2026-09-20",
        "label": "own", "day": "2026-09-20", "kind": "head", "area": None, "person": None,
        "pinned": True, "state": "live", "tainted": False, "sha256": head,
        "parent": None, "derived": 0, "pin": None, "chat": None, "space": None}
    assert len(vet["id"]) == 16
    [rent] = [c for c in seeded.get(CLAIMS, params={"view": "head"}).json()["claims"]
              if c["text"] == "Budget is 1900"]
    assert (rent["label"], rent["tainted"], rent["pinned"]) == ("outside", True, False)
    [dana] = seeded.get(CLAIMS, params={"view": "person:dana"}).json()["claims"]
    assert (dana["kind"], dana["person"], dana["area"]) == ("person", "dana", None)


def test_the_default_view_is_recent_newest_day_first(seeded):
    assert _texts(seeded) == _texts(seeded, view="recent") == [
        "Booked the tutor", "Ran 5 km", "The NAS is called wrenlow", "Dana is the tutor's niece",
        "Budget is 2000", "Reserve is 12000", "The tutor is Dr Marlowe", "Dr Marlowe has a bike",
        "Dr Marlowe works Fridays", "The printer is serviced in May", "Budget is 1900"]


def test_each_view_lists_its_own_claims(seeded):
    assert _texts(seeded, view="pinned") == ["The tutor is Dr Marlowe"]
    assert _texts(seeded, view="head") == ["The NAS is called wrenlow", "Budget is 1900"]
    assert _texts(seeded, view="area:money") == ["Budget is 2000", "Reserve is 12000"]
    assert _texts(seeded, view="area:home") == ["The printer is serviced in May"]
    assert _texts(seeded, view="person:Dr Marlowe") == ["Dr Marlowe has a bike",
                                                       "Dr Marlowe works Fridays"]
    assert _texts(seeded, view="held") == []


def test_held_lists_the_pending_file(seeded):
    day = "2026-09-25"
    src = f"curation, from memory/{day}.md, {day}"
    for path, text in {
            f"memory/{day}.md": f"# {day}\n- The cat is Biscuit — [outside] mail, {day}\n",
            "PENDING-HEAD.md": f"# Pending head changes\n- promote: The cat is Biscuit. — {src}\n"
                               f"- promote (tainted-derived): Budget is 2100. — {src}\n"}.items():
        assert seeded.put(f"/api/v1/memory/notes/{path}", json={"text": text}).status_code == 200
    held = seeded.get(CLAIMS, params={"view": "held"}).json()["claims"]
    assert [(c["text"], c["state"], c["label"], c["tainted"], c["sha256"]) for c in held] == [
        ("Budget is 2100.", "held", "tainted-derived", True, ""),
        ("The cat is Biscuit.", "held", "outside", True, "")]
    assert "The cat is Biscuit." not in _texts(seeded, view="recent")


def test_a_search_narrows_the_view(seeded):
    assert _texts(seeded, q="tutor") == ["Booked the tutor", "Dana is the tutor's niece",
                                       "The tutor is Dr Marlowe"]
    assert _texts(seeded, view="area:money", q="budget") == ["Budget is 2000"]
    assert _texts(seeded, q="zebra") == []


def test_pages_chain_by_next_until_it_is_null_and_hold_every_claim_once(seeded):
    everything = _texts(seeded, limit=100)
    seen, cursor, pages = [], None, 0
    while True:
        params = {"limit": 4, **({"cursor": cursor} if cursor else {})}
        body = seeded.get(CLAIMS, params=params).json()
        assert 0 < len(body["claims"]) <= 4
        seen += [c["text"] for c in body["claims"]]
        pages += 1
        cursor = body["next"]
        if cursor is None:
            break
    assert seen == everything and pages == 3


def test_a_page_exactly_as_long_as_the_view_has_no_next(seeded):
    body = seeded.get(CLAIMS, params={"view": "area:money", "limit": 2}).json()
    assert len(body["claims"]) == 2 and body["next"] is None


@pytest.mark.parametrize("view", ["weekly", "pinned:x", "area:", "person:", "Head"])
def test_an_unknown_view_is_a_400_in_the_house_shape(seeded, view):
    answered = seeded.get(CLAIMS, params={"view": view})
    assert answered.status_code == 400
    body = answered.json()
    assert body["error"] == "bad_view" and view in body["detail"] and "area:<slug>" in body["hint"]


@pytest.mark.parametrize("cursor", ["", "not-a-cursor", "e30"])
def test_a_cursor_the_route_did_not_issue_is_a_400_and_never_restarts_the_listing(seeded, cursor):
    answered = seeded.get(CLAIMS, params={"cursor": cursor})
    assert answered.status_code == 400
    assert answered.json()["error"] == "bad_cursor"


@pytest.mark.parametrize("limit", [0, 101, -1])
def test_a_limit_outside_one_to_a_hundred_is_refused(seeded, limit):
    assert seeded.get(CLAIMS, params={"limit": limit}).status_code in (400, 422)


def test_areas_and_people_list_name_count_and_as_of(seeded):
    assert seeded.get("/api/v1/memory/areas").json() == {"areas": [
        {"name": "home", "count": 1, "as_of": "2026-09-10", "banner": "", "sealed": False, "space": None},
        {"name": "money", "count": 2, "as_of": "2026-09-21", "banner": "", "sealed": False, "space": None}]}
    assert seeded.get("/api/v1/memory/people").json() == {"people": [
        {"name": "dana", "count": 1, "as_of": "2026-09-22"},
        {"name": "dr-marlowe", "count": 2, "as_of": "2026-09-19"}]}


def test_a_fast_area_row_carries_its_banner_and_no_other_row_does(seeded, tmp_path):
    """The page reads the line off the row: the server words it, once, as the note's own does."""
    frontmatter = "---\ntitle: {0}\nquestion: q\nas_of: 2026-10-01\nvolatility: {1}\n---\n"
    claim = "## Claims\n- The {0} line — " + SAID + "2026-10-01\n"
    for slug, volatility in (("railway", "fast"), ("health", "slow"), ("work", "stable")):
        write_note(f"memory/areas/{slug}.md", frontmatter.format(slug, volatility) + claim.format(slug))
    write_note("memory/people/dana.md", frontmatter.format("Dana", "fast") + claim.format("Dana"))
    _reindex(tmp_path)
    areas = seeded.get("/api/v1/memory/areas").json()["areas"]
    assert {a["name"]: a["banner"] for a in areas} == {
        "railway": "last confirmed 2026-10-01", "health": "", "home": "", "money": "", "work": ""}
    assert seeded.get("/api/v1/memory/notes/areas/railway").json()["area"]["banner"] == \
        "last confirmed 2026-10-01"
    people = seeded.get("/api/v1/memory/people").json()["people"]
    assert [p["name"] for p in people] == ["dana", "dr-marlowe"] and all("banner" not in p for p in people)


def test_a_roster_name_is_what_its_view_takes(seeded):
    for entry in seeded.get("/api/v1/memory/people").json()["people"]:
        assert len(_texts(seeded, view=f"person:{entry['name']}")) == entry["count"]
    for entry in seeded.get("/api/v1/memory/areas").json()["areas"]:
        assert len(_texts(seeded, view=f"area:{entry['name']}")) == entry["count"]


def test_the_routes_need_the_bearer(seeded):
    anonymous = {"Authorization": ""}
    for path in (CLAIMS, "/api/v1/memory/areas", "/api/v1/memory/people"):
        assert seeded.get(path, headers=anonymous).status_code == 401


def test_each_tier_of_the_stored_page_is_a_view(seeded):
    assert _texts(seeded, view="people") == ["Dana is the tutor's niece", "Dr Marlowe has a bike",
                                             "Dr Marlowe works Fridays"]
    assert sorted(_texts(seeded, view="areas")) == [
        "Budget is 2000", "Reserve is 12000", "The printer is serviced in May"]
    assert sorted(_texts(seeded, view="days")) == ["Booked the tutor", "Ran 5 km"]


def test_the_totals_count_the_claims_by_label_and_the_held_lines(seeded):
    answered = seeded.get("/api/v1/memory/totals")
    assert answered.status_code == 200
    assert answered.json() == {"claims": 11, "own": 3, "outside": 1, "tainted": 1, "imported": 0,
                               "unlabeled": 6, "held": 0}


def test_a_space_cuts_the_list_and_the_totals_to_its_area(seeded, tmp_path):
    from core.db import migrate as migrations
    from core.spaces.adapters.store import SqliteSpaces
    from core.spaces.domain.manifest import parse
    from tests.spaces.test_manifest import MINIMAL

    store = SqliteSpaces(lambda: migrations.connect(tmp_path / "openassist.db"))
    store.save(parse({**MINIMAL, "name": "cash", "title": "Cash", "memory": {"area": "money"}}),
               "checked:cash")
    assert _texts(seeded, space="cash") == ["Budget is 2000", "Reserve is 12000"]
    assert "Budget is 2000" not in _texts(seeded, space="none")
    assert "The tutor is Dr Marlowe" in _texts(seeded, space="none")
    assert seeded.get("/api/v1/memory/totals", params={"space": "cash"}).json()["claims"] == 2
    [rent, _] = seeded.get(CLAIMS, params={"view": "area:money"}).json()["claims"]
    assert rent["space"] == "cash"
    [home] = seeded.get(CLAIMS, params={"view": "area:home"}).json()["claims"]
    assert home["space"] is None
    refused = seeded.get(CLAIMS, params={"space": "nowhere"})
    assert refused.status_code == 400 and refused.json()["error"] == "bad_space"


def test_a_claim_extracted_from_a_conversation_links_to_it(seeded, tmp_path):
    from core.db import migrate as migrations
    from core.memory.adapters import index as index_mod

    conn = migrations.connect(tmp_path / "openassist.db")
    conn.execute("INSERT INTO sessions (id, created_ms, updated_ms, title, attribution) "
                 "VALUES (?, 1, 1, ?, 'unverified')", ("1a2b3c4d5e6f70818293a4b5c6d7e8f9", "Meeting booking"))
    conn.commit()
    write_note("memory/2026-09-26.md", "# 2026-09-26\n- Meeting is Thursday — [own] extracted from "
               "conversation 1a2b3c4d, 2026-09-26\n- Gym is Friday — [own] extracted from conversation "
               "ffffffff, 2026-09-26\n- Tea is green — [own] you, chat 1a2b3c4d, 2026-09-26\n")
    index_mod.reindex(conn)
    conn.close()
    by = {c["text"]: c for c in seeded.get(CLAIMS, params={"view": "days"}).json()["claims"]}
    assert by["Meeting is Thursday"]["chat"] == {"id": "1a2b3c4d5e6f70818293a4b5c6d7e8f9",
                                                 "title": "Meeting booking"}
    assert by["Tea is green"]["chat"]["id"] == "1a2b3c4d5e6f70818293a4b5c6d7e8f9"
    assert by["Gym is Friday"]["chat"] is None


def test_forgetting_a_claim_names_those_taken_with_it_and_one_revert_brings_them_back(seeded, tmp_path):
    from core.db import migrate as migrations
    from core.memory.adapters import index as index_mod

    day, note = "2026-09-27", "memory/2026-09-27.md"
    write_note(note, f"# {day}\n- The printer is a Brother — [own] {SAID}{day}\n")
    from core.memory.domain import claimid
    parent = claimid.claim_id(note, "The printer is a Brother", 0)
    write_note("MEMORY.md", HEAD + f"- The printer is a Brother. — [own] built on {parent}, curation, "
               f"from {note}, {day}\n")
    conn = migrations.connect(tmp_path / "openassist.db")
    index_mod.reindex(conn)
    conn.close()
    [day_claim] = [c for c in seeded.get(CLAIMS, params={"view": "days", "q": "printer"}).json()["claims"]]
    assert day_claim["derived"] == 1
    built = seeded.get(f"{CLAIMS}/{day_claim['id']}/derived").json()["claims"]
    assert [c["text"] for c in built] == ["The printer is a Brother."] and built[0]["parent"] == day_claim["id"]
    done = seeded.post(f"{CLAIMS}/{day_claim['id']}/forget").json()
    assert [c["text"] for c in done["also"]] == ["The printer is a Brother."]
    assert "printer is a Brother" not in " ".join(_texts(seeded, q="Brother"))
    assert seeded.post(f"/api/v1/memory/changes/{done['trace_id']}/revert").status_code == 200
    assert len(_texts(seeded, q="Brother")) == 2
    # The page shows the filed copy alone, so forgetting that takes the day's line too: it would come back under Recent.
    assert "The printer is a Brother" not in _texts(seeded, view="days")
    [copy] = [c for c in seeded.get(CLAIMS, params={"view": "head", "q": "printer"}).json()["claims"]]
    done = seeded.post(f"{CLAIMS}/{copy['id']}/forget").json()
    assert _texts(seeded, q="Brother") == []
    assert seeded.post(f"/api/v1/memory/changes/{done['trace_id']}/revert").status_code == 200
    assert len(_texts(seeded, q="Brother")) == 2


def test_nothing_built_on_a_claim_lists_empty(seeded):
    [vet] = seeded.get(CLAIMS, params={"view": "pinned"}).json()["claims"]
    assert seeded.get(f"{CLAIMS}/{vet['id']}/derived").json() == {"claims": []}
    assert seeded.get(f"{CLAIMS}/0000000000000000/derived").json() == {"claims": []}


def test_a_fact_told_to_the_page_lands_in_todays_note_where_the_recent_tier_lists_it(api):
    made = api.post(CLAIMS, json={"text": "The spare laptop has 32 GB", "target": {"day": True}})
    assert made.status_code == 200, made.text
    claim = made.json()["claim"]
    assert (claim["kind"], claim["label"], claim["pinned"]) == ("day", "own", False)
    assert claim["source"].startswith("[own] you, memory page, ")
    assert _texts(api, view="days") == ["The spare laptop has 32 GB"]
    assert _texts(api, view="pinned") == []
    assert api.post(CLAIMS, json={"text": "x", "target": {"day": False}}).status_code == 400


def test_a_listed_row_carries_the_claims_built_on_it_so_the_page_can_nest_them(seeded, tmp_path):
    from core.db import migrate as migrations
    from core.memory.adapters import index as index_mod
    from core.memory.domain import claimid

    note = "memory/2026-09-28.md"
    write_note(note, f"# 2026-09-28\n- Meeting is Thursday — [own] {SAID}2026-09-28\n")
    parent = claimid.claim_id(note, "Meeting is Thursday", 0)
    write_note("memory/people/dr-marlowe.md", f"# Dr Marlowe\n- Dr Marlowe has a bike — {SAID}2026-09-19\n"
               f"- Meeting is Thursday. — [own] built on {parent}, curation, from {note}, 2026-09-28\n")
    conn = migrations.connect(tmp_path / "openassist.db")
    index_mod.reindex(conn)
    conn.close()
    [day] = seeded.get(CLAIMS, params={"view": "days", "q": "meeting"}).json()["claims"]
    assert day["derived"] == 1
    assert [(b["text"], b["kind"], b["parent"]) for b in day["built"]] == [
        ("Meeting is Thursday.", "person", day["id"])]
    [other] = [c for c in seeded.get(CLAIMS, params={"view": "pinned"}).json()["claims"]]
    assert "built" not in other


@pytest.mark.parametrize("method, path, body", [
    ("post", CLAIMS, {"text": "The spare laptop has 32 GB", "target": {"day": True}}),
    ("put", "/api/v1/memory/notes/memory/areas/home.md", {"body": "## Claims\n- x\n"}),
    ("put", "/api/v1/memory/persona", {"text": "Be brief."}),
    ("put", "/api/v1/memory/areas/preview", {"sealed": True}),
])
def test_a_request_that_declares_automation_writes_nothing_to_memory(api, method, path, body):
    refused = getattr(api, method)(path, json=body, headers={"X-OpenAssist-Automation": "test_poke"})
    assert refused.status_code == 403 and "automation" in refused.text, refused.text
    assert _texts(api, view="days") == []


def test_automation_still_reads_memory_and_the_declaration_cannot_say_owner(api):
    assert api.get(CLAIMS, params={"view": "days"}, headers={"X-OpenAssist-Automation": "test_poke"}).status_code == 200
    made = api.post(CLAIMS, json={"text": "The spare laptop has 32 GB", "target": {"day": True}}, headers={"X-OpenAssist-Automation": "owner"})
    assert made.status_code == 200, "owner is no machine: it moves nothing"

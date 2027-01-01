"""`POST /memory/claims` and `PATCH /memory/claims/{id}` and `POST .../pin|unpin|forget|move`."""

from __future__ import annotations

import json
import re

import pytest

from tests.doubles import fresh_db, set_cap, write_note

CLAIMS = "/api/v1/memory/claims"
NOTES = "/api/v1/memory/notes"
SAID = "you, chat, "
HEAD = (f"# MEMORY\n\n## Pinned\n- The tutor is Dr Marlowe — [own] {SAID}2026-09-20\n\n"
        f"## About you\n- The NAS is called wrenlow — [own] {SAID}2026-09-23\n")
SEEDED = {
    "MEMORY.md": HEAD,
    "memory/2026-09-24.md": f"# 2026-09-24\n- Ran 5 km — {SAID}2026-09-24\n"
                            f"- Booked the tutor — [tainted-derived] {SAID}2026-09-24\n",
    "memory/areas/money.md": "---\nas_of: 2026-09-21\n---\n## Claims\n"
                             "- Budget is 2000 — curation, from memory/2026-09-21.md, 2026-09-21\n"
                             "- Reserve is 12000 — [own] curation, from memory/2026-09-20.md, "
                             "2026-09-20\n",
    "memory/people/dr-marlowe.md": f"# Dr Marlowe\n- Dr Marlowe works Fridays — {SAID}2026-09-18\n",
}
STRUCK = r"- ~~{} — {}~~ superseded \d{{4}}-\d{{2}}-\d{{2}} \({}\)"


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


@pytest.fixture
def seeded(api, tmp_path):
    from core.db import migrate as migrations
    from core.memory.adapters import index as index_mod

    for path, text in SEEDED.items():
        write_note(path, text)
    conn = migrations.connect(tmp_path / "openassist.db")
    index_mod.reindex(conn)
    conn.close()
    return api


def _listed(api, view="recent", **params) -> list[dict]:
    answered = api.get(CLAIMS, params={"view": view, "limit": 100, **params})
    assert answered.status_code == 200, answered.text
    return answered.json()["claims"]


def _claim(api, text, view="recent") -> dict:
    [found] = [c for c in _listed(api, view) if c["text"] == text]
    return found


def _texts(api, view="recent") -> list[str]:
    return [c["text"] for c in _listed(api, view)]


def _note(api, path) -> dict:
    answered = api.get(f"{NOTES}/{path}")
    assert answered.status_code == 200, answered.text
    return answered.json()


def _act(api, claim, verb, **body):
    return api.post(f"{CLAIMS}/{claim['id']}/{verb}", json=body)


def _ok(answered) -> dict:
    assert answered.status_code == 200, answered.text
    return answered.json()["claim"]


def _writes(api, trace_id) -> list[dict]:
    return api.get("/api/v1/memory-writes", params={"trace_id": trace_id}).json()


def _create(api, text, **target):
    return api.post(CLAIMS, json={"text": text, "target": target})


def _written(api, done, text, **want):
    """The created claim: live, the owner's own, sourced to the page on a real day."""
    claim = _ok(done)
    found = re.fullmatch(r"\[own\] you, memory page, (\d{4}-\d{2}-\d{2})", claim["source"])
    assert found and claim["day"] == found.group(1)
    assert (claim["text"], claim["state"], claim["label"], claim["tainted"]) == (text, "live", "own", False)
    assert {k: claim[k] for k in want} == want
    return claim


@pytest.mark.parametrize("target,view,want", [
    ({"area": "money"}, "area:money", {"kind": "area", "area": "money"}),
    ({"area": "Health"}, "area:health", {"kind": "area", "area": "health"}),
    ({"person": "Dr Marlowe"}, "person:dr-marlowe", {"kind": "person", "person": "dr-marlowe"}),
    ({"person": "Maya"}, "person:maya", {"kind": "person", "person": "maya"}),
    ({"head": True}, "pinned", {"kind": "head", "pinned": True}),
])
def test_a_new_claim_is_one_line_the_owner_wrote_and_a_revert_takes_it_back(seeded, target, view, want):
    before, listed = _folder(seeded), (_texts(seeded), _texts(seeded, view))
    done = _create(seeded, "  Gas is   40 — monthly ", **target)
    claim = _written(seeded, done, "Gas is 40 - monthly", **want)
    assert f"\n- Gas is 40 - monthly — {claim['source']}\n" in _note(seeded, claim_path(seeded, claim))["text"]
    assert "Gas is 40 - monthly" in _texts(seeded, view) and "Gas is 40 - monthly" in _texts(seeded)
    assert [w["path"] for w in _writes(seeded, done.json()["trace_id"])] == [claim_path(seeded, claim)]
    assert seeded.post(f"/api/v1/memory/changes/{done.json()['trace_id']}/revert").status_code == 200
    assert _folder(seeded) == before
    assert (_texts(seeded), _texts(seeded, view)) == listed


def claim_path(api, claim) -> str:
    return {"head": "MEMORY.md", "area": f"memory/areas/{claim['area']}.md",
            "person": f"memory/people/{claim['person']}.md"}[claim["kind"]]


def test_a_new_head_claim_is_a_pin_the_claims_below_stay_out_of(seeded):
    claim = _written(seeded, _create(seeded, "Tea is green", head=True), "Tea is green")
    assert _texts(seeded, "pinned") == ["Tea is green", "The tutor is Dr Marlowe"]
    assert _texts(seeded, "head") == ["The NAS is called wrenlow"] and claim["pinned"] is True


def test_a_claim_standing_word_for_word_is_answered_and_not_written_twice(seeded):
    for target in ({"area": "money"}, {"head": True}, {"person": "Dr Marlowe"}):
        first = _create(seeded, "Gas is 40", **target)
        again = _create(seeded, "Gas is 40", **target)
        assert _ok(again)["id"] == _ok(first)["id"]
        assert isinstance(first.json()["trace_id"], str) and again.json()["trace_id"] is None
    assert _texts(seeded).count("Gas is 40") == 3


def test_a_new_claim_in_a_full_head_is_a_400_no_room_and_writes_nothing(seeded, monkeypatch):
    set_cap(monkeypatch, "memory_md_bytes", len(HEAD.encode()))
    before = _folder(seeded)
    full = _create(seeded, "Tea is green", head=True)
    assert full.status_code == 400 and full.json()["error"] == "no_room"
    assert _folder(seeded) == before
    assert _create(seeded, "Tea is green", area="money").status_code == 200   # only the head has a cap


def test_a_claim_and_a_name_have_a_length_to_stay_under_and_nothing_is_written_past_it(seeded):
    from core.memory.domain import caps

    limit = caps.caps()["claim_chars"]
    before = _folder(seeded)
    for target in ({"area": "money"}, {"person": "Dr Marlowe"}, {"head": True}):
        refused = _create(seeded, "a" * (limit + 1), **target)
        assert refused.status_code == 400 and refused.json()["error"] == "bad_value", target
    for target in ({"area": "m" * (limit + 1)}, {"person": "p" * (limit + 1)},
                   # under the claim cap and over what a file name holds: refused, not an OSError
                   {"area": "m" * 300}, {"person": "p" * 300}, {"person": "p " * 150}):
        refused = _create(seeded, "Gas is 40", **target)
        assert refused.status_code == 400 and refused.json()["error"] == "bad_value", list(target)
    assert _folder(seeded) == before
    longest = " ".join(["gas"] * 150)[:limit]
    assert _create(seeded, longest, area="money").status_code == 200


@pytest.mark.parametrize("target", [{"head": True}, {"area": "money"}, {"person": "Dr Marlowe"}])
def test_a_claim_shaped_like_a_secret_is_a_400_and_writes_nothing_as_chats_remember_refuses_it(
        seeded, target):
    before = _folder(seeded)
    for secret in ("The wifi password is hunter2", "api key: sk-live-9f8a7b6c5d4e3f2a1b0c"):
        refused = _create(seeded, secret, **target)
        assert refused.status_code == 400 and refused.json()["error"] == "bad_value", secret
        assert "secret" in refused.json()["detail"]
    assert _folder(seeded) == before


@pytest.mark.parametrize("body", [
    {}, {"text": "x"}, {"target": {"area": "money"}}, {"text": "  ", "target": {"area": "money"}},
    {"text": 5, "target": {"area": "money"}}, {"text": "x", "target": {}}, {"text": "x", "target": "money"},
    {"text": "x", "target": {"head": False}}, {"text": "x", "target": {"area": "money", "person": "Dana"}},
    {"text": "x", "target": {"area": ""}}, {"text": "x", "target": {"person": "  "}},
    {"text": "x", "target": {"area": 3}}, {"text": "x", "target": {"persona": True}},
    {"text": "x", "target": {"area": "Zebra Crossing"}}, {"text": "x", "target": {"area": "!!!"}},
])
def test_a_new_claim_needs_a_text_and_one_usable_target_and_writes_nothing_otherwise(seeded, body):
    before = _folder(seeded)
    refused = seeded.post(CLAIMS, json=body)
    assert refused.status_code == 400 and refused.json()["error"] == "bad_value"
    assert _folder(seeded) == before


def test_an_edit_strikes_the_line_and_writes_the_new_wording_under_it_in_one_write(seeded):
    rent = _claim(seeded, "Budget is 2000")
    done = seeded.patch(f"{CLAIMS}/{rent['id']}",
                        json={"text": "Budget is 2100", "expect_sha256": rent["sha256"]})
    body = done.json()
    assert done.status_code == 200, done.text
    new = body["claim"]
    assert (new["text"], new["state"], new["kind"], new["area"]) == (
        "Budget is 2100", "live", "area", "money")
    assert new["id"] != rent["id"] and new["source"] == rent["source"] and new["day"] == rent["day"]
    note = _note(seeded, "memory/areas/money.md")
    assert new["sha256"] == note["sha256"] != rent["sha256"]
    assert note["text"].startswith("---\nas_of: 2026-09-21\n---\n")
    lines = note["text"].split("\n")
    assert re.fullmatch(STRUCK.format("Budget is 2000", re.escape(rent["source"]),
                                      "edited by the owner"), lines[4])
    assert lines[5] == f"- Budget is 2100 — {rent['source']}"
    assert [w["path"] for w in _writes(seeded, body["trace_id"])] == ["memory/areas/money.md"]
    assert "Budget is 2000" not in _texts(seeded) and "Budget is 2100" in _texts(seeded, "area:money")
    gone = seeded.patch(f"{CLAIMS}/{rent['id']}",
                        json={"text": "Budget is 2200", "expect_sha256": note["sha256"]})
    assert gone.status_code == 404 and gone.json()["error"] == "gone"


def test_an_edit_that_changes_nothing_writes_nothing(seeded):
    rent = _claim(seeded, "Budget is 2000")
    done = seeded.patch(f"{CLAIMS}/{rent['id']}",
                        json={"text": "  Budget  is 2000 ", "expect_sha256": rent["sha256"]})
    assert _ok(done)["id"] == rent["id"] and done.json()["trace_id"] is None
    assert _note(seeded, "memory/areas/money.md")["sha256"] == rent["sha256"]


def test_an_edit_against_a_note_that_moved_is_a_409_changed_and_writes_nothing(seeded):
    rent = _claim(seeded, "Budget is 2000")
    before = _note(seeded, "memory/areas/money.md")["sha256"]
    for stale in ("0" * 64, "not a digest"):
        refused = seeded.patch(f"{CLAIMS}/{rent['id']}",
                               json={"text": "Budget is 2100", "expect_sha256": stale})
        assert refused.status_code == 409 and refused.json()["error"] == "changed"
        assert json.loads(refused.json()["hint"]) == {"expected_sha256": stale,
                                                      "found_sha256": before}
    assert _note(seeded, "memory/areas/money.md")["sha256"] == before
    other = _claim(seeded, "Reserve is 12000")
    assert seeded.put(f"{NOTES}/memory/areas/money.md", json={
        "text": _note(seeded, "memory/areas/money.md")["text"] + "- Gas is 40 — you, 2026-09-25\n"}
    ).status_code == 200
    moved = seeded.patch(f"{CLAIMS}/{other['id']}",
                         json={"text": "Reserve is 13000", "expect_sha256": other["sha256"]})
    assert moved.status_code == 409 and moved.json()["error"] == "changed"


def test_an_edit_to_wording_the_note_already_says_strikes_the_line_and_answers_that_claim(seeded):
    day, said = "memory/2026-09-25.md", f"{SAID}2026-09-25"
    seeded.put(f"{NOTES}/{day}", json={"text": f"# 2026-09-25\n- Water is 30 — {said}\n"
                                                f"- Gas is 40 — {said}\n- Water is 35 — {said}\n"})
    old, standing = _claim(seeded, "Water is 30"), _claim(seeded, "Water is 35")
    done = seeded.patch(f"{CLAIMS}/{old['id']}",
                        json={"text": "water is 35", "expect_sha256": old["sha256"]})
    assert _ok(done)["id"] == standing["id"]
    assert _texts(seeded).count("Water is 35") == 1 and "Water is 30" not in _texts(seeded)
    lines = _note(seeded, day)["text"].split("\n")
    assert lines[1].startswith("- ~~Water is 30") and lines[3] == f"- Water is 35 — {said}"
    assert len(lines) == 5 and [w["path"] for w in _writes(seeded, done.json()["trace_id"])] == [day]


def test_an_edit_after_a_change_outside_the_app_is_a_409_once_and_the_next_listing_is_right(seeded):
    rent = _claim(seeded, "Budget is 2000")
    path = "memory/areas/money.md"
    write_note(path, SEEDED[path] + "- Gas is 40 — you, chat, 2026-09-25\n")      # the owner's editor
    stale = {"text": "Budget is 2100", "expect_sha256": rent["sha256"]}
    assert seeded.patch(f"{CLAIMS}/{rent['id']}", json=stale).status_code == 409
    fresh = _claim(seeded, "Budget is 2000")
    assert fresh["sha256"] == _note(seeded, path)["sha256"] != rent["sha256"]
    assert "Gas is 40" in _texts(seeded, "area:money")
    assert seeded.patch(f"{CLAIMS}/{fresh['id']}", json={
        "text": "Budget is 2100", "expect_sha256": fresh["sha256"]}).status_code == 200


@pytest.mark.parametrize("body", [{}, {"text": "x"}, {"expect_sha256": "s"}, {"text": "  ",
                         "expect_sha256": "s"}, {"text": 5, "expect_sha256": "s"}])
def test_an_edit_needs_a_text_and_the_sha_it_was_read_at(seeded, body):
    rent = _claim(seeded, "Budget is 2000")
    refused = seeded.patch(f"{CLAIMS}/{rent['id']}", json=body)
    assert refused.status_code == 400 and refused.json()["error"] == "bad_value"


def test_an_edit_that_is_too_long_or_a_secret_is_a_400_as_a_create_is_and_changes_nothing(seeded):
    rent = _claim(seeded, "Budget is 2000")
    for text in ("a" * 601, "The wifi password is hunter2"):
        refused = seeded.patch(f"{CLAIMS}/{rent['id']}", json={"text": text, "expect_sha256": rent["sha256"]})
        assert refused.status_code == 400 and refused.json()["error"] == "bad_value", text[:20]
    assert _claim(seeded, "Budget is 2000")["id"] == rent["id"]


def test_a_pin_is_a_copy_in_the_head_with_its_own_id_that_carries_the_origins(seeded):
    savings = _claim(seeded, "Reserve is 12000")
    done = _act(seeded, savings, "pin")
    pin = _ok(done)
    assert (pin["text"], pin["pinned"], pin["kind"], pin["state"]) == (
        "Reserve is 12000", True, "head", "live")
    assert pin["id"] != savings["id"] and pin["label"] == "own" and pin["day"] == savings["day"]
    assert pin["source"] == (f"[own] pin of {savings['id']}, curation, from memory/2026-09-20.md, "
                             "2026-09-20")
    assert _texts(seeded, "pinned") == ["Reserve is 12000", "The tutor is Dr Marlowe"]
    assert _texts(seeded, "head") == ["The NAS is called wrenlow"]
    assert _claim(seeded, "Reserve is 12000", "area:money")["pinned"] is False
    assert [w["path"] for w in _writes(seeded, done.json()["trace_id"])] == ["MEMORY.md"]


def test_pinning_twice_or_pinning_a_pin_answers_the_pin_and_writes_nothing(seeded):
    savings = _claim(seeded, "Reserve is 12000")
    pin = _ok(_act(seeded, savings, "pin"))
    again = _act(seeded, savings, "pin")
    assert _ok(again)["id"] == pin["id"] and again.json()["trace_id"] is None
    vet = _claim(seeded, "The tutor is Dr Marlowe", "pinned")
    held = _act(seeded, vet, "pin")
    assert _ok(held)["id"] == vet["id"] and held.json()["trace_id"] is None
    assert _texts(seeded, "pinned").count("Reserve is 12000") == 1


def test_a_pin_of_a_head_claim_has_an_id_of_its_own_and_the_claim_keeps_its_id(seeded):
    nas = _claim(seeded, "The NAS is called wrenlow")
    pin = _ok(_act(seeded, nas, "pin"))
    assert pin["id"] != nas["id"] and pin["pinned"] is True
    assert [(c["id"], c["pinned"]) for c in _listed(seeded, "head")] == [(nas["id"], False)]
    again = _act(seeded, nas, "pin")
    assert _ok(again)["id"] == pin["id"] and again.json()["trace_id"] is None
    forgotten = _ok(_act(seeded, nas, "forget"))      # the id listed before the pin still names the line
    assert (forgotten["id"], forgotten["pinned"]) == (nas["id"], False)
    assert "The NAS is called wrenlow" in _texts(seeded, "pinned")


def test_a_pin_keeps_the_label_of_a_tainted_claim(seeded):
    booked = _claim(seeded, "Booked the tutor")
    pin = _ok(_act(seeded, booked, "pin"))
    assert (pin["label"], pin["tainted"]) == ("tainted-derived", True)


def test_a_head_without_a_pinned_section_gets_one_that_the_claims_below_stay_out_of(seeded):
    seeded.put(f"{NOTES}/MEMORY.md", json={"text": f"# MEMORY\n- Tea is green — [own] {SAID}2026-09-01\n"})
    ran = _claim(seeded, "Ran 5 km")
    pin = _ok(_act(seeded, ran, "pin"))
    assert pin["pinned"] is True
    assert _note(seeded, "MEMORY.md")["text"].split("\n")[:7] == [
        "# MEMORY", "", "## Pinned", f"- Ran 5 km — pin of {ran['id']}, {ran['source']}", "",
        "## About you", f"- Tea is green — [own] {SAID}2026-09-01"]
    assert _texts(seeded, "pinned") == ["Ran 5 km"] and _texts(seeded, "head") == ["Tea is green"]


def test_a_pin_makes_the_head_when_there_is_none(seeded):
    from core.memory.adapters import store

    store.resolve("MEMORY.md").unlink()
    ran = _claim(seeded, "Ran 5 km")
    assert _ok(_act(seeded, ran, "pin"))["pinned"] is True
    assert _note(seeded, "MEMORY.md")["text"].startswith("# MEMORY\n\n## Pinned\n- Ran 5 km")


def test_an_unpin_strikes_the_pin_and_leaves_what_it_copied(seeded):
    savings = _claim(seeded, "Reserve is 12000")
    pin = _ok(_act(seeded, savings, "pin"))
    undone = _act(seeded, pin, "unpin")
    struck = _ok(undone)
    assert (struck["id"], struck["state"]) == (pin["id"], "superseded")
    assert _texts(seeded, "pinned") == ["The tutor is Dr Marlowe"]
    assert "Reserve is 12000" in _texts(seeded, "area:money")
    assert "unpinned by the owner" in _note(seeded, "MEMORY.md")["text"]
    assert _act(seeded, pin, "unpin").status_code == 404     # struck: no live claim has the id


def test_an_unpin_of_a_live_claim_that_is_no_pin_is_a_409_not_pinned_and_writes_nothing(seeded):
    before = _folder(seeded)
    for claim in (_claim(seeded, "Reserve is 12000"), _claim(seeded, "The NAS is called wrenlow")):
        refused = _act(seeded, claim, "unpin")
        assert refused.status_code == 409 and refused.json()["error"] == "not_pinned", claim["text"]
    assert _folder(seeded) == before


def test_a_pin_into_a_full_head_is_a_400_no_room_and_writes_nothing(seeded, monkeypatch):
    set_cap(monkeypatch, "memory_md_bytes", len(HEAD.encode()))
    before = _note(seeded, "MEMORY.md")["sha256"]
    full = _act(seeded, _claim(seeded, "Reserve is 12000"), "pin")
    assert full.status_code == 400 and full.json()["error"] == "no_room"
    assert _note(seeded, "MEMORY.md")["sha256"] == before
    set_cap(monkeypatch, "memory_md_bytes", len(HEAD.encode()) + 400)
    assert _act(seeded, _claim(seeded, "Reserve is 12000"), "pin").status_code == 200


def test_a_forgotten_claim_is_in_no_view_and_in_the_change_log(seeded):
    rent = _claim(seeded, "Budget is 2000")
    done = _act(seeded, rent, "forget")
    struck = _ok(done)
    assert (struck["id"], struck["state"]) == (rent["id"], "superseded")
    for view in ("recent", "area:money"):
        assert "Budget is 2000" not in _texts(seeded, view)
    assert seeded.get("/api/v1/memory/areas").json()["areas"] == [
        {"name": "money", "count": 1, "as_of": "2026-09-21", "banner": "", "sealed": False, "space": None}]
    assert re.search(STRUCK.format("Budget is 2000", re.escape(rent["source"]),
                                   "forgotten by the owner"),
                     _note(seeded, "memory/areas/money.md")["text"])
    [write] = _writes(seeded, done.json()["trace_id"])
    detail = seeded.get(f"/api/v1/memory-writes/{write['audit_id']}").json()
    assert "~~Budget is 2000" in detail["diff"] and detail["diff_intact"]
    assert _act(seeded, rent, "forget").status_code == 404


def test_a_move_appends_to_a_made_area_note_strikes_the_old_line_and_answers_the_new_id(seeded):
    ran = _claim(seeded, "Ran 5 km")
    done = _act(seeded, ran, "move", area="Health")
    moved = _ok(done)
    assert (moved["kind"], moved["area"], moved["state"]) == ("area", "health", "live")
    assert moved["id"] != ran["id"] and moved["source"] == ran["source"]
    health = _note(seeded, "memory/areas/health.md")
    assert re.fullmatch(
        r"---\ntitle: Health\nquestion: What is currently true about health\?\n"
        r"as_of: \d{4}-\d{2}-\d{2}\nvolatility: slow\n---\n.*## Claims\n"
        + re.escape(f"- Ran 5 km — {ran['source']}\n"), health["text"], re.S)
    assert health["area"]["question"] == "What is currently true about health?"
    assert seeded.get("/api/v1/memory/areas").json()["areas"][0]["as_of"] == health["area"]["as_of"]
    assert re.search(STRUCK.format("Ran 5 km", re.escape(ran["source"]),
                                   "moved to memory/areas/health.md"),
                     _note(seeded, "memory/2026-09-24.md")["text"])
    assert _texts(seeded, "area:health") == ["Ran 5 km"] and _texts(seeded).count("Ran 5 km") == 1
    assert sorted(w["path"] for w in _writes(seeded, done.json()["trace_id"])) == [
        "memory/2026-09-24.md", "memory/areas/health.md"]
    assert _act(seeded, ran, "move", area="health").status_code == 404


def test_a_move_to_a_person_and_to_a_note_that_exists(seeded):
    booked = _claim(seeded, "Booked the tutor")
    person = _ok(_act(seeded, booked, "move", person="Dr Marlowe"))
    assert (person["kind"], person["person"], person["label"]) == (
        "person", "dr-marlowe", "tainted-derived")
    assert _texts(seeded, "person:dr-marlowe") == ["Booked the tutor", "Dr Marlowe works Fridays"]
    ran = _claim(seeded, "Ran 5 km")
    assert _ok(_act(seeded, ran, "move", area="money"))["area"] == "money"
    assert _note(seeded, "memory/areas/money.md")["text"].endswith(f"- Ran 5 km — {ran['source']}\n")


def test_a_move_to_where_the_claim_already_stands_writes_nothing(seeded):
    rent = _claim(seeded, "Budget is 2000")
    done = _act(seeded, rent, "move", area="money")
    assert _ok(done)["id"] == rent["id"] and done.json()["trace_id"] is None


def test_a_move_makes_an_area_note_only_for_a_configured_slug_or_one_that_exists(seeded):
    ran = _claim(seeded, "Ran 5 km")
    refused = _act(seeded, ran, "move", area="Zebra Crossing")
    assert refused.status_code == 400 and "zebra-crossing" in refused.json()["detail"]
    write_note("memory/areas/orchard.md", "## Claims\n- The pear tree is old — you, chat, 2026-09-01")
    assert _ok(_act(seeded, ran, "move", area="orchard"))["area"] == "orchard"


@pytest.mark.parametrize("body", [{}, {"area": "money", "person": "Dana"}, {"area": ""},
                                  {"area": 3}, {"area": "!!!"}, {"person": "  "}])
def test_a_move_names_one_usable_target(seeded, body):
    refused = _act(seeded, _claim(seeded, "Ran 5 km"), "move", **body)
    assert refused.status_code == 400 and refused.json()["error"] == "bad_value"
    assert _texts(seeded).count("Ran 5 km") == 1


@pytest.mark.parametrize("verb", ["pin", "unpin", "forget", "move", "edit"])
def test_an_id_that_names_no_live_claim_is_a_404_gone_for_every_verb(seeded, verb):
    struck = _claim(seeded, "Budget is 2000")["id"]
    assert _act(seeded, {"id": struck}, "forget").status_code == 200
    for claim_id in ("0" * 16, "no-such-claim", struck):
        url = f"{CLAIMS}/{claim_id}"
        answered = (seeded.patch(url, json={"text": "x", "expect_sha256": "y"}) if verb == "edit"
                    else seeded.post(f"{url}/{verb}", json={"area": "money"}))
        assert answered.status_code == 404 and answered.json()["error"] == "gone", claim_id


def _folder(api) -> dict[str, str]:
    """Every note, by path, with the digest it has now."""
    return {n["path"]: _note(api, n["path"])["sha256"] for n in api.get(NOTES).json()["notes"]}


def _verbs(api):
    savings, rent, ran = (_claim(api, t) for t in ("Reserve is 12000", "Budget is 2000", "Ran 5 km"))
    vet = _claim(api, "The tutor is Dr Marlowe", "pinned")
    return {
        "edit": lambda: api.patch(f"{CLAIMS}/{rent['id']}", json={
            "text": "Budget is 2100", "expect_sha256": rent["sha256"]}),
        "pin": lambda: _act(api, savings, "pin"),
        "unpin": lambda: _act(api, vet, "unpin"),
        "forget": lambda: _act(api, rent, "forget"),
        "move to a new area": lambda: _act(api, ran, "move", area="health"),
        "move to a person": lambda: _act(api, ran, "move", person="Dr Marlowe"),
    }


@pytest.mark.parametrize("verb", ["edit", "pin", "unpin", "forget", "move to a new area",
                                  "move to a person"])
def test_the_revert_of_each_verb_puts_every_note_and_the_index_back(seeded, verb):
    before, listed = _folder(seeded), (_texts(seeded), _texts(seeded, "pinned"))
    done = _verbs(seeded)[verb]()
    assert done.status_code == 200, done.text
    assert _folder(seeded) != before
    undone = seeded.post(f"/api/v1/memory/changes/{done.json()['trace_id']}/revert")
    assert undone.status_code == 200, undone.text
    assert _folder(seeded) == before
    assert (_texts(seeded), _texts(seeded, "pinned")) == listed


def test_an_edit_that_would_overfill_the_head_is_a_400_no_room_and_writes_nothing(seeded, monkeypatch):
    nas = _claim(seeded, "The NAS is called wrenlow")
    set_cap(monkeypatch, "memory_md_bytes", len(HEAD.encode()))
    before = _folder(seeded)
    longer = seeded.patch(f"{CLAIMS}/{nas['id']}", json={
        "text": "The NAS is called wrenlow and sits in the hall", "expect_sha256": nas["sha256"]})
    assert longer.status_code == 400 and longer.json()["error"] == "no_room"
    assert _folder(seeded) == before
    shorter = seeded.patch(f"{CLAIMS}/{nas['id']}", json={
        "text": "The NAS is wrenlow", "expect_sha256": nas["sha256"]})
    assert _ok(shorter)["text"] == "The NAS is wrenlow"


def test_a_write_the_index_did_not_follow_is_a_500_index_behind_and_the_trace_still_undoes_it(
        seeded, monkeypatch):
    from core.memory.adapters import index as index_mod

    rent = _claim(seeded, "Budget is 2000")
    before = _folder(seeded)

    def broken(*_args, **_kwargs):
        raise RuntimeError("database is locked")

    with monkeypatch.context() as down:
        down.setattr(index_mod, "upsert", broken)
        failed = seeded.patch(f"{CLAIMS}/{rent['id']}", json={
            "text": "Budget is 2100", "expect_sha256": rent["sha256"]})
    assert failed.status_code == 500 and failed.json()["error"] == "index_behind"
    assert "Budget is 2100" in _note(seeded, "memory/areas/money.md")["text"]
    [trace] = re.findall(r"trace (\S+) undoes", failed.json()["hint"])
    assert seeded.post(f"/api/v1/memory/changes/{trace}/revert").status_code == 200
    assert _folder(seeded) == before


def test_every_verb_needs_the_bearer(seeded):
    rent = _claim(seeded, "Budget is 2000")
    anonymous = {"Authorization": ""}
    url = f"{CLAIMS}/{rent['id']}"
    answers = [seeded.patch(url, json={}, headers=anonymous),
               seeded.post(CLAIMS, json={"text": "x", "target": {"head": True}}, headers=anonymous)] + [
        seeded.post(f"{url}/{verb}", json={}, headers=anonymous)
        for verb in ("pin", "unpin", "forget", "move")]
    assert [a.status_code for a in answers] == [401] * 6
    assert "Budget is 2000" in _texts(seeded) and "x" not in _texts(seeded)


def _plant(tmp_path, *said: str) -> None:
    """One chat per sentence, and a trace of two runs holding the budget's words in a call and a thought."""
    from core.db import migrate as migrations
    from core.sessions import store as sessions_mod

    conn = migrations.connect(tmp_path / "openassist.db")
    for words in said:
        sessions_mod.append(conn, sessions_mod.create(conn, title="planted").id, "user", words)
    with conn:
        conn.execute("INSERT INTO call_text (event_id, trace_id, ts, request) VALUES (1, 'tr-a', 0, ?)",
                     (json.dumps({"q": "so BUDGET IS 2000?"}),))
        conn.execute("INSERT INTO tool_outputs (event_id, span_id, trace_id, output) VALUES (2, 's1', 'tr-a', 'Budget is 2000')")
        conn.execute("INSERT INTO thinking (trace_id, span_id, seq, ts, text) VALUES ('tr-b', 's2', 0, 0, 'budget is 2000')")
    conn.close()


def test_a_forget_answers_where_the_owners_phrases_still_are_and_changes_none_of_them(seeded, tmp_path):
    """Forget strikes the line, then counts each store still holding a phrase the owner chose, literally and without case."""
    from core.memory.adapters import snapshot

    _plant(tmp_path, "remember that my budget is 2000 a month", "BUDGET IS 2000, yes", "the budget is due")
    snapshot.take("before the forget")
    before = seeded.post("/api/v1/memory/remains", json={"phrases": ["budget is 2000"]})
    assert before.status_code == 200, before.text
    assert {r["store"]: r["count"] for r in before.json()["held"]} == {
        "chats": 2, "index": 2, "traces": 2, "snapshots": 1, "undo log": 0}
    done = _act(seeded, _claim(seeded, "Budget is 2000"), "forget", phrases=["budget is 2000", "Budget  is 2000"])
    remains = done.json()["remains"]
    assert remains["phrases"] == ["budget is 2000"]
    assert {r["store"]: r["count"] for r in remains["held"]} == {
        "chats": 2, "index": 2, "traces": 2, "snapshots": 1, "undo log": 1}     # the forget's own diff, which Undo replays
    assert remains["untouched"] == ["backups", "the audit chain", "the model provider"]


def test_a_slow_store_reads_could_not_check_and_never_holds_or_fails_the_forget(seeded, tmp_path, monkeypatch):
    """The count runs under its budget: a store still counting at the deadline, and every store after it, read None; the strike stands."""
    import sqlite3
    import time

    from core.memory.app import claim_actions
    from core.sessions import store as sessions_mod

    _plant(tmp_path, "remember that my budget is 2000 a month")
    real = sessions_mod.holding

    def slow(conn):
        def traces(said, deadline):
            time.sleep(max(0.0, deadline - time.monotonic()) + 0.01)     # a month of call_text, scanned to the deadline
            raise sqlite3.OperationalError("interrupted")                 # as the progress handler ends it
        return {**real(conn), "traces": traces}

    monkeypatch.setattr(sessions_mod, "holding", slow)
    monkeypatch.setattr(claim_actions, "BUDGET_S", 0.3)
    began = time.monotonic()
    done = _act(seeded, _claim(seeded, "Budget is 2000"), "forget", phrases=["budget is 2000"])
    assert done.status_code == 200 and time.monotonic() - began < 5, done.text
    held = {r["store"]: r["count"] for r in done.json()["remains"]["held"]}
    assert held == {"chats": 1, "index": 1, "traces": None, "snapshots": None, "undo log": None}
    assert "Budget is 2000" not in _texts(seeded)
    sheet = seeded.post("/api/v1/memory/remains", json={"phrases": ["budget is 2000"]})
    assert sheet.status_code == 200 and {r["store"]: r["count"] for r in sheet.json()["held"]}["traces"] is None


def test_a_count_that_breaks_leaves_the_forget_answered_without_remains(seeded, monkeypatch):
    from core.sessions import store as sessions_mod

    monkeypatch.setattr(sessions_mod, "holding", lambda conn: 1 / 0)
    done = _act(seeded, _claim(seeded, "Budget is 2000"), "forget")
    assert done.status_code == 200 and "remains" not in done.json() and "Budget is 2000" not in _texts(seeded)


def test_a_trace_scan_past_its_deadline_is_interrupted_in_sqlite(tmp_path):
    import sqlite3
    import time

    from core.sessions import store as sessions_mod

    conn = fresh_db(tmp_path / "openassist.db")
    with conn:
        conn.executemany("INSERT INTO thinking (trace_id, span_id, seq, ts, text) VALUES (?, 's', ?, 0, 'words')",
                         [(f"t{i}", i) for i in range(20000)])
    with pytest.raises(sqlite3.OperationalError):
        sessions_mod.holding(conn)["traces"](("budget",), time.monotonic() - 1)
    assert sessions_mod.holding(conn)["traces"](("budget",), time.monotonic() + 30) == 0


def test_a_forget_with_no_phrase_counts_the_claims_own_words_and_a_bad_phrase_list_is_refused_before_anything_is_struck(seeded, tmp_path):
    _plant(tmp_path, "Budget is 2000.")
    rent = _claim(seeded, "Budget is 2000")
    for bad in ([], ["ab"], "Budget", [7], ["x" * 1001], ["budget"] * 11):
        refused = _act(seeded, rent, "forget", phrases=bad)
        assert refused.status_code == 400 and refused.json()["error"] == "bad_value", bad
    assert "Budget is 2000" in _texts(seeded)
    remains = _act(seeded, rent, "forget").json()["remains"]
    assert remains["phrases"] == ["Budget is 2000"] and remains["held"][0] == {"store": "chats", "count": 1}


def test_a_forgotten_claim_is_not_recalled_in_a_new_chat(seeded, tmp_path):
    """A new chat's reads of the note, of history and of past chats never hand back the words the owner forgot."""
    from core.db import migrate as migrations
    from core.memory.adapters import looptools

    _plant(tmp_path, "remember that Budget is 2000")
    _act(seeded, _claim(seeded, "Budget is 2000"), "forget")
    conn = migrations.connect(tmp_path / "openassist.db")
    try:
        read = looptools.handle("memory_read", {"path": "memory/areas/money.md"}, conn=conn, trace_id="new-chat")
        history = looptools.handle("memory_search", {"query": "budget 2000", "history": True}, conn=conn, trace_id="new-chat")
        chats = looptools.handle("memory_search", {"query": "budget 2000", "scope": "conversations"}, conn=conn, trace_id="new-chat")
    finally:
        conn.close()
    assert "Reserve is 12000" in read and "budget is 2000" not in read.casefold()
    assert "budget is 2000" not in history.casefold()
    assert "remember that [forgotten]" in chats and "budget is 2000" not in chats.casefold()

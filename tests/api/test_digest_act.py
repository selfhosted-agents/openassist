"""`GET /today/digest` and `POST /today/digest/act`: Undo and That's wrong on one line of the morning digest."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.memory.adapters import folder
from core.memory.adapters import index as index_mod
from core.memory import ports as memory_errors
from core.memory.app import curate as curate_mod
from core.memory.app.claim_actions import ForgetClaim
from core.memory.factory import service as memory_service
from core.views.reads import digest
from tests.doubles import fresh_db, scripted_asker, set_cap, write_note
from tests.night import DAY, NOW, Model, chat_wrote, clock_ran, curate_night, day_note, head, promote, record_run

DIGEST, ACT = "/api/v1/today/digest", "/api/v1/today/digest/act"
TOKEN = "the-owners-bearer-not-a-real-secret"
NAS, NAS_OLD = "The NAS is at 10.123.0.40", "The NAS is at 10.123.0.12"
JOB, JOB_OLD = "The owner works at Bramblewood Robotics", "The owner works at Bramblewood Robotics"
THEO = "Theo starts at the library on Monday"


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_POLICY_DIR", str(tmp_path / "policy"))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    monkeypatch.delenv("OPENASSIST_TZ", raising=False)      # the owner's zone is UTC here, as the reads ask for it
    monkeypatch.setattr("core.api.v1.today.now_ms", lambda: NOW)
    digest._AGREED.clear()
    conn = fresh_db(tmp_path / "openassist.db")
    client = TestClient(create_app(tmp_path / "openassist.db"))
    client.headers["Authorization"] = f"Bearer {TOKEN}"
    client.conn = conn
    yield client
    conn.close()


def a_night(api, plan: dict | None = None):
    """The clock's curate run on a day note: a replaced address (Updated), a dropped job (Let go), a new fact (Learned) and a person's copy of it."""
    head(NAS_OLD, JOB_OLD)
    day_note("The NAS moved to 10.123.0.40", "The owner now works for Acme Robotics", THEO, "Theo likes the library")
    curate_night(api.conn, plan or {
        "promote": [promote(1, NAS, "The NAS moved to 10.123.0.40"), promote(3, THEO, THEO, person="Theo")],
        "supersede": [{"memory": "M1", "by": "D1"}, {"memory": "M2", "by": "D2"}]})
    index_mod.reindex(api.conn)


def lines(api) -> dict[str, dict]:
    answered = api.get(DIGEST, params={"tz": "UTC"})
    assert answered.status_code == 200, answered.text
    return {f"{line['kind']}:{line['where']}": line for line in answered.json()["lines"]}


def act(api, line: dict, kind: str):
    return api.post(ACT, json={"line": line["id"], "act": kind})


def note_lines(path: str) -> list[folder.Claim]:
    return folder.claims(path)


def struck(path: str, text: str) -> folder.Claim | None:
    return next((c for c in note_lines(path) if c.struck and c.text == text), None)


def live(path: str, text: str) -> list[folder.Claim]:
    return [c for c in note_lines(path) if not c.struck and c.text == text]


def writes_of(api, trace: str) -> list[dict]:
    return memory_service(api.conn).memory_writes(trace_id=trace)


def test_the_read_answers_the_nights_lines_in_the_house_shape(api):
    a_night(api)
    got = api.get(DIGEST, params={"tz": "UTC"}).json()
    assert [line["kind"] for line in got["lines"]] == ["updated", "let_go", "learned", "learned"]
    assert got["more"] == 0 and got["held"] == 0 and got["night"]["to_ms"] - got["night"]["from_ms"] == 9 * 3_600_000
    assert got["agreement"] == {"days": 7, "learned": 3, "wrong": 0}, "the footer counts what the card shows: Updated and both Learned lines, the person's copy too"
    assert got["night"]["newest"] in {line["id"] for line in got["lines"]}
    assert set(got["lines"][0]) == {"id", "kind", "text", "was", "where", "by", "run", "claim_id", "state"}


def test_learned_undo_strikes_the_copy_and_leaves_the_day_notes_remark(api):
    a_night(api)
    line = lines(api)["learned:MEMORY.md"]
    answered = act(api, line, "undo")
    assert answered.status_code == 200, answered.text
    body = answered.json()
    assert body["line"]["state"] == "undone" and body["trace_id"] and "remains" not in body
    assert struck("MEMORY.md", THEO) and not live("MEMORY.md", THEO)
    assert live(folder.daily_path(DAY), THEO), "the day note keeps the remark"
    assert "forgotten by the owner: undone" in open(folder.store.resolve("MEMORY.md")).read()


def test_learned_wrong_strikes_the_day_origin_too_and_says_where_the_words_remain(api):
    a_night(api)
    body = act(api, lines(api)["learned:MEMORY.md"], "wrong").json()
    assert body["line"]["state"] == "wrong" and set(body["remains"]) == {"phrases", "held", "untouched"}
    assert struck("MEMORY.md", THEO) and struck(folder.daily_path(DAY), THEO)
    assert "forgotten by the owner: wrong" in open(folder.store.resolve(folder.daily_path(DAY))).read()


def test_acting_on_a_promotion_leaves_its_persons_copy(api):
    a_night(api)
    act(api, lines(api)["learned:MEMORY.md"], "undo")
    assert live("memory/people/theo.md", THEO)
    assert lines(api)["learned:memory/people/theo.md"]["state"] == "open"


def test_updated_undo_puts_the_old_line_back_with_its_source_and_strikes_the_new_one(api):
    a_night(api)
    line = lines(api)["updated:MEMORY.md"]
    body = act(api, line, "undo").json()
    assert body["line"]["state"] == "undone"
    [back] = live("MEMORY.md", NAS_OLD)
    assert back.source == "curation, from memory/2026-12-01.md, 2026-12-01"
    assert struck("MEMORY.md", NAS) and not live("MEMORY.md", NAS)
    assert len(writes_of(api, body["trace_id"])) == 1, "both in one write"


def test_updated_wrong_also_strikes_the_new_copys_day_origin(api):
    a_night(api)
    act(api, lines(api)["updated:MEMORY.md"], "wrong")
    assert struck(folder.daily_path(DAY), "The NAS moved to 10.123.0.40")
    assert live("MEMORY.md", NAS_OLD)


def test_a_merges_undo_puts_back_every_input_with_its_source_in_one_write(api):
    head("Tea is liked", "Tea is liked a lot", "Tea is the owner's drink")
    record_run(api.conn, "r1")
    report = curate_mod.Curated(day=DAY)
    curate_mod._merge(api.conn, folder.claims(folder.MEMORY_FILE), "The owner likes tea", "r1", report)
    from core.jobs import builtin
    builtin._write_decisions(api.conn, "r1", report.decisions)
    clock_ran(api.conn, "r1")
    index_mod.reindex(api.conn)
    body = act(api, lines(api)["updated:MEMORY.md"], "undo").json()
    for text in ("Tea is liked", "Tea is liked a lot", "Tea is the owner's drink"):
        [back] = live("MEMORY.md", text)
        assert back.source.startswith("curation, from memory/2026-12-01.md")
    assert struck("MEMORY.md", "The owner likes tea")
    assert len(writes_of(api, body["trace_id"])) == 1


def test_a_let_go_goes_back_either_way_and_wrong_is_written_as_the_digests_own_word(api):
    a_night(api)
    first = act(api, lines(api)["let_go:MEMORY.md"], "undo").json()
    assert first["line"]["state"] == "restored" and live("MEMORY.md", JOB)
    [write] = writes_of(api, first["trace_id"])
    assert write["actor"] == "owner:digest:undone"


def test_a_let_go_marked_wrong_is_written_by_owner_digest_wrong(api):
    a_night(api)
    body = act(api, lines(api)["let_go:MEMORY.md"], "wrong").json()
    assert body["line"]["state"] == "restored"
    assert [w["actor"] for w in writes_of(api, body["trace_id"])] == ["owner:digest:wrong"]


def test_wrong_counts_in_the_agreement_and_undo_does_not(api):
    a_night(api)
    act(api, lines(api)["learned:MEMORY.md"], "undo")
    memory = memory_service(api.conn)
    assert memory.agreement(days=7)["struck"]["wrong"] == 0 and memory.agreement(days=7)["struck"]["unstated"] == 1
    act(api, lines(api)["updated:MEMORY.md"], "wrong")
    found = memory.agreement(days=7)
    assert found["struck"]["wrong"] == 1 and found["restored"] == {"wrong": 1, "undone": 0, "total": 1}
    act(api, lines(api)["let_go:MEMORY.md"], "undo")
    assert memory.agreement(days=7)["restored"] == {"wrong": 1, "undone": 1, "total": 2}


def test_a_race_after_the_first_write_takes_it_back_and_acts_again_from_the_night_as_it_stands(api, monkeypatch):
    a_night(api)
    line = lines(api)["learned:MEMORY.md"]
    real, raced = ForgetClaim._struck_origins, []

    def racing(self, at, why, trace_id):
        if not raced:
            raced.append(trace_id)
            raise memory_errors.WriteConflict("the day note moved")
        return real(self, at, why, trace_id)

    monkeypatch.setattr(ForgetClaim, "_struck_origins", racing)
    answered = act(api, line, "wrong")
    body = answered.json()
    assert answered.status_code == 200 and body["line"]["state"] == "wrong"
    assert body["trace_id"] and body["trace_id"] != raced[0], "the answer holds the trace that wrote, so Undo that still works"
    assert struck("MEMORY.md", THEO) and struck(folder.daily_path(DAY), THEO)
    assert api.post(f"/api/v1/memory/changes/{body['trace_id']}/revert").status_code == 200
    assert lines(api)["learned:MEMORY.md"]["state"] == "open"


def test_a_race_whose_first_write_cannot_be_taken_back_answers_with_that_trace_so_undo_that_survives(api, monkeypatch):
    """The strike of MEMORY.md landed, the day note lost its race, and the owner's own edit of MEMORY.md since stops the take-back: the act is half done, and its undo is not lost."""
    a_night(api)
    line = lines(api)["learned:MEMORY.md"]
    raced = []

    def racing(self, at, why, trace_id):
        raced.append(trace_id)
        write_note("MEMORY.md", folder.read(folder.MEMORY_FILE) + "- Mara likes tea\n")
        raise memory_errors.WriteConflict("the day note moved")

    monkeypatch.setattr(ForgetClaim, "_struck_origins", racing)
    answered = act(api, line, "wrong")
    body = answered.json()
    assert answered.status_code == 200 and len(raced) == 1, "the act is not tried a second time over its own half-done write"
    assert body["trace_id"] == raced[0] and body["line"]["state"] == "wrong"
    assert struck("MEMORY.md", THEO) and not struck(folder.daily_path(DAY), THEO)
    assert api.post(f"/api/v1/memory/changes/{body['trace_id']}/revert").status_code >= 400, "MEMORY.md moved, so Undo that says so rather than throwing the edit away"


def test_a_race_that_keeps_winning_leaves_nothing_written_and_says_changed(api, monkeypatch):
    a_night(api)
    line, before = lines(api)["learned:MEMORY.md"], folder.read(folder.MEMORY_FILE)

    def racing(self, at, why, trace_id):
        raise memory_errors.WriteConflict("the day note moved")

    monkeypatch.setattr(ForgetClaim, "_struck_origins", racing)
    answered = act(api, line, "wrong")
    assert answered.status_code == 409 and answered.json()["error"] == "changed"
    assert folder.read(folder.MEMORY_FILE) == before and lines(api)["learned:MEMORY.md"]["state"] == "open"


def test_a_second_press_writes_nothing(api):
    a_night(api)
    line = lines(api)["learned:MEMORY.md"]
    act(api, line, "undo")
    before = len(memory_service(api.conn).memory_writes(limit=1000))
    again = act(api, line, "undo")
    assert again.status_code == 200 and again.json()["trace_id"] is None and again.json()["line"]["state"] == "undone"
    assert len(memory_service(api.conn).memory_writes(limit=1000)) == before


@pytest.mark.parametrize(("first", "then"), [("undo", "wrong"), ("wrong", "undo")])
def test_the_other_act_on_a_settled_line_is_a_409_changed_and_writes_nothing(api, first, then):
    a_night(api)
    line = lines(api)["learned:MEMORY.md"]
    assert act(api, line, first).status_code == 200
    before = len(memory_service(api.conn).memory_writes(limit=1000))
    answered = act(api, line, then)
    assert answered.status_code == 409 and answered.json()["error"] == "changed"
    assert len(memory_service(api.conn).memory_writes(limit=1000)) == before
    assert act(api, line, first).json()["trace_id"] is None, "the same act again is still the no-op"


def test_either_act_on_a_let_go_that_is_back_is_a_no_op(api):
    a_night(api)
    line = lines(api)["let_go:MEMORY.md"]
    assert act(api, line, "undo").json()["line"]["state"] == "restored"
    before = len(memory_service(api.conn).memory_writes(limit=1000))
    again = act(api, line, "wrong")
    assert again.status_code == 200 and again.json()["trace_id"] is None
    assert len(memory_service(api.conn).memory_writes(limit=1000)) == before


def test_a_claim_edited_since_is_a_409_changed_and_nothing_is_written(api):
    a_night(api)
    memory = memory_service(api.conn)
    line = lines(api)["learned:MEMORY.md"]
    memory.edit_claim(line["claim_id"], "Theo starts at the library on Tuesday", memory.read_for_write(folder.MEMORY_FILE)[0], trace_id="t-edit")
    assert lines(api)["learned:MEMORY.md"]["state"] == "changed"
    before = len(memory.memory_writes(limit=1000))
    answered = act(api, line, "undo")
    assert answered.status_code == 409 and answered.json()["error"] == "changed"
    assert len(memory.memory_writes(limit=1000)) == before


def test_a_restore_into_a_full_head_is_a_409_no_room(api, monkeypatch):
    a_night(api)
    line, before = lines(api)["let_go:MEMORY.md"], folder.read(folder.MEMORY_FILE)
    set_cap(monkeypatch, "memory_md_bytes", 10)
    answered = act(api, line, "undo")
    assert answered.status_code == 409 and answered.json()["error"] == "no_room"
    assert folder.read(folder.MEMORY_FILE) == before


def test_reverting_the_acts_trace_restores_the_nights_state(api):
    a_night(api)
    line = lines(api)["updated:MEMORY.md"]
    trace = act(api, line, "undo").json()["trace_id"]
    assert lines(api)["updated:MEMORY.md"]["state"] == "undone"
    assert api.post(f"/api/v1/memory/changes/{trace}/revert").status_code == 200
    assert lines(api)["updated:MEMORY.md"]["state"] == "open"
    assert live("MEMORY.md", NAS) and not live("MEMORY.md", NAS_OLD)


def test_a_line_the_night_does_not_have_is_a_404_and_a_bad_body_a_400(api):
    a_night(api)
    assert api.post(ACT, json={"line": "dg_0000000000000000", "act": "undo"}).status_code == 404
    assert api.post(ACT, json={"line": "dg_0000000000000000", "act": "nope"}).status_code == 400
    assert api.post(ACT, json={"act": "undo"}).status_code == 400
    for act_word in ([], {}, 7, None):
        assert api.post(ACT, json={"line": "dg_0000000000000000", "act": act_word}).status_code == 400


def test_a_stopped_line_has_nothing_to_undo(api):
    record_run(api.conn, "r1", "failed", "no job box: the sentinel answered HTTP 503")
    clock_ran(api.conn, "r1", status="failed")
    [line] = api.get(DIGEST, params={"tz": "UTC"}).json()["lines"]
    assert line["kind"] == "stopped" and act(api, line, "undo").status_code == 400


def test_an_unguarded_call_is_refused(api):
    a_night(api)
    line = lines(api)["learned:MEMORY.md"]
    nobody = {"Authorization": ""}
    assert api.post(ACT, json={"line": line["id"], "act": "undo"}, headers=nobody).status_code == 401
    assert api.get(DIGEST, headers=nobody).status_code == 401
    assert live("MEMORY.md", THEO)


MORTGAGE, MORTGAGE_NOW, MONEY = "The mortgage is 410000 at Crestline", "The mortgage is 395000 at Crestline", "memory/areas/money.md"


def filed_in_money(api, *, restating: bool = False) -> dict:
    """A night whose facts went to the money area note, never the head; with `restating`, the first of them was there a week before and this one restates it."""
    if restating:
        write_note(folder.daily_path("2026-12-01"), f"# 2026-12-01\n- {MORTGAGE} — you, chat, 2026-12-01")
        curate_mod.curate(api.conn, trace_id="r0", day="2026-12-01", attended=True,
                          asker=scripted_asker(Model({"promote": [promote(1, MORTGAGE, MORTGAGE, area="money")], "supersede": []})))
    day_note(MORTGAGE_NOW if restating else MORTGAGE)
    claim = MORTGAGE_NOW if restating else MORTGAGE
    curate_night(api.conn, {"promote": [promote(1, claim, claim, area="money")], "supersede": []})
    index_mod.reindex(api.conn)
    return lines(api)


def test_an_area_filing_is_undone_in_the_area_note_and_the_head_is_left_alone(api):
    line = filed_in_money(api)[f"learned:{MONEY}"]
    body = act(api, line, "undo").json()
    assert body["line"]["state"] == "undone" and struck(MONEY, MORTGAGE) and not live(MONEY, MORTGAGE)
    assert live(folder.daily_path(DAY), MORTGAGE), "the day note keeps the remark"
    assert act(api, line, "undo").json()["trace_id"] is None, "a second press writes nothing"


def test_an_area_filing_marked_wrong_strikes_its_day_origin_as_well(api):
    body = act(api, filed_in_money(api)[f"learned:{MONEY}"], "wrong").json()
    assert body["line"]["state"] == "wrong" and struck(MONEY, MORTGAGE) and struck(folder.daily_path(DAY), MORTGAGE)


def test_an_area_line_that_restated_one_undoes_to_the_old_line_in_one_write(api):
    line = filed_in_money(api, restating=True)[f"updated:{MONEY}"]
    assert line["was"] == MORTGAGE
    body = act(api, line, "undo").json()
    assert body["line"]["state"] == "undone"
    assert [c.text for c in note_lines(MONEY) if not c.struck] == [MORTGAGE]
    assert struck(MONEY, MORTGAGE_NOW) and len(writes_of(api, body["trace_id"])) == 1


def test_an_area_line_that_restated_one_marked_wrong_puts_the_old_back_and_strikes_the_new_ones_day_origin(api):
    act(api, filed_in_money(api, restating=True)[f"updated:{MONEY}"], "wrong")
    assert live(MONEY, MORTGAGE) and not live(MONEY, MORTGAGE_NOW) and struck(folder.daily_path(DAY), MORTGAGE_NOW)


def test_the_footers_wrong_count_is_every_marked_wrong_act_on_any_line_and_an_undo_that_takes_it_back(api):
    a_night(api)
    chat_wrote(api.conn, "t-chat", "assistant", "Mara likes tea")
    index_mod.reindex(api.conn)
    assert api.get(DIGEST, params={"tz": "UTC"}).json()["agreement"] == {"days": 7, "learned": 4, "wrong": 0}
    chat_line = lines(api)[f"learned:{folder.daily_path(DAY)}"]
    wrote = act(api, chat_line, "wrong").json()
    assert wrote["line"]["state"] == "wrong"
    assert act(api, lines(api)["let_go:MEMORY.md"], "wrong").status_code == 200
    assert api.get(DIGEST, params={"tz": "UTC"}).json()["agreement"]["wrong"] == 2
    assert api.post(f"/api/v1/memory/changes/{wrote['trace_id']}/revert").status_code == 200
    assert api.get(DIGEST, params={"tz": "UTC"}).json()["agreement"]["wrong"] == 1


def _wrong_marks(api) -> int:
    return api.get(DIGEST, params={"tz": "UTC"}).json()["agreement"]["wrong"]


def test_a_mark_wrong_stays_counted_when_the_undo_of_it_never_committed(api):
    a_night(api)
    wrote = act(api, lines(api)["learned:MEMORY.md"], "wrong").json()
    assert api.post(f"/api/v1/memory/changes/{wrote['trace_id']}/revert").status_code == 200
    assert _wrong_marks(api) == 0
    api.conn.execute("UPDATE memory_writes SET committed_ms = NULL WHERE reverts_audit_id IS NOT NULL")
    api.conn.commit()
    digest._AGREED.clear()
    assert _wrong_marks(api) == 1, "an undo that never committed took nothing back"


def test_a_mark_wrong_counts_again_when_the_undo_of_it_was_itself_undone(api):
    a_night(api)
    wrote = act(api, lines(api)["learned:MEMORY.md"], "wrong").json()
    assert api.post(f"/api/v1/memory/changes/{wrote['trace_id']}/revert").status_code == 200 and _wrong_marks(api) == 0
    api.conn.executescript(
        "CREATE TEMP TABLE redo AS SELECT * FROM memory_writes WHERE reverts_audit_id IS NOT NULL;"
        "UPDATE redo SET reverts_audit_id = audit_id, audit_id = 'redo-' || audit_id;"      # a committed write that took each undo back
        "INSERT INTO memory_writes SELECT * FROM redo;")
    digest._AGREED.clear()
    assert _wrong_marks(api) == 1, "the undo was undone, so the mark stands"

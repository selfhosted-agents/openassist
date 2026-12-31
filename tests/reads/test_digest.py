"""`digest.of_night`: what memory changed in the night, as ranked lines with the state each stands in now."""

from __future__ import annotations

from zoneinfo import ZoneInfo

import pytest

from core.jobs import builtin
from core.jobs.scheduler import queue as queue_mod
from core.memory.adapters import folder
from core.memory.app import curate as curate_mod
from core.memory.factory import service as memory_service
from core.views.reads import digest
from tests.doubles import fresh_db, scripted_asker, write_note
from tests.night import DAY, NOW, UTC, Model, at, chat_wrote, clock_ran, curate_night, day_note, head, promote, record_run

THEO = "Theo starts at the library on Monday"


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_POLICY_DIR", str(tmp_path / "policy"))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    conn = fresh_db(tmp_path / "m.db")
    digest._AGREED.clear()
    yield conn
    conn.close()


def night(conn, now: int = NOW, zone: ZoneInfo = UTC) -> digest.Night:
    return digest.of_night(conn, zone, now)


def lines_of(found: digest.Night) -> list[tuple[str, str]]:
    return [(line.kind, line.text) for line in found.lines]


def test_a_quiet_night_has_no_lines_and_no_card(mem):
    found = night(mem)
    assert found.lines == () and found.public()["lines"] == [] and found.public()["more"] == 0


def test_a_night_of_curation_gives_each_kind_its_line(mem):
    head("The NAS is at 10.123.0.12", "The owner works at Bramblewood Robotics")
    day_note("The NAS moved to 10.123.0.40", "The owner now works for Acme Robotics", "Theo starts at the library on Monday")
    curate_night(mem, {"promote": [promote(1, "The NAS is at 10.123.0.40", "The NAS moved to 10.123.0.40"),
                                   promote(3, "Theo starts at the library on Monday", "Theo starts at the library on Monday")],
                       "supersede": [{"memory": "M1", "by": "D1"}, {"memory": "M2", "by": "D2"}]})
    found = night(mem)
    assert lines_of(found) == [
        ("updated", "The NAS is at 10.123.0.40"),
        ("let_go", "The owner works at Bramblewood Robotics"),
        ("learned", "Theo starts at the library on Monday")]
    updated, let_go, learned = found.lines
    assert updated.was == "The NAS is at 10.123.0.12" and (updated.where, updated.by, updated.run) == ("MEMORY.md", "curator", "r1")
    assert (updated.state, let_go.state, learned.state) == ("open", "open", "open")
    assert all(line.claim_id and len(line.claim_id) == 16 for line in found.lines)
    assert found.public()["lines"][0]["was"] == "The NAS is at 10.123.0.12" and "was" not in found.public()["lines"][1]


def test_a_strike_pairs_only_with_the_promotion_built_on_its_day_claim(mem):
    """Control: a second promotion that shares the new line's words is no replacement for the old one; it stays Learned."""
    head("The NAS is at 10.123.0.12")
    day_note("The NAS moved to 10.123.0.40", "The backup disk at 10.123.0.40 is new")
    curate_night(mem, {"promote": [promote(1, "The NAS is at 10.123.0.40", "The NAS moved to 10.123.0.40"),
                                   promote(2, "The backup disk at 10.123.0.40 is new", "The backup disk at 10.123.0.40 is new")],
                       "supersede": [{"memory": "M1", "by": "D1"}]})
    assert lines_of(night(mem)) == [("updated", "The NAS is at 10.123.0.40"), ("learned", "The backup disk at 10.123.0.40 is new")]


def test_a_strike_whose_day_claim_nothing_was_promoted_from_is_a_let_go_beside_the_learned(mem):
    head("The NAS is at 10.123.0.12")
    day_note("The NAS moved to 10.123.0.40", "The NAS is now at 10.123.0.40")
    curate_night(mem, {"promote": [promote(2, "The NAS is at 10.123.0.40", "The NAS is now at 10.123.0.40")],
                       "supersede": [{"memory": "M1", "by": "D1"}]})
    assert lines_of(night(mem)) == [("let_go", "The NAS is at 10.123.0.12"), ("learned", "The NAS is at 10.123.0.40")]


def test_a_promotion_with_no_parent_never_pairs_with_a_strike_that_names_no_claim(mem):
    head("The NAS is at 10.123.0.12")
    day_note("The NAS moved to 10.123.0.40")
    record_run(mem, "r1")
    folder.supersede(mem, folder.MEMORY_FILE, 2, "superseded by memory/2026-12-13.md", actor="curation", trace_id="r1", expect="The NAS is at 10.123.0.12")
    folder.append_claim(mem, DAY, "The NAS is at 10.123.0.40", "curation, from " + folder.daily_path(DAY), actor="curation", trace_id="r1")
    audit = {row["path"]: row["audit_id"] for row in memory_service(mem).memory_writes(trace_id="r1")}
    builtin._write_decisions(mem, "r1", [{"claim": "The NAS is at 10.123.0.12", "decision": "struck", "audit_id": audit["MEMORY.md"]},
                                          {"claim": "The NAS is at 10.123.0.40", "decision": "promoted", "audit_id": audit[folder.daily_path(DAY)]}])
    clock_ran(mem, "r1")
    assert sorted(kind for kind, _ in lines_of(night(mem))) == ["learned", "let_go"]


def test_a_strike_that_names_no_day_claim_is_a_let_go(mem):
    head("The NAS is at 10.123.0.12")
    day_note("The NAS moved to 10.123.0.40")
    record_run(mem, "r1")
    written = folder.supersede(mem, folder.MEMORY_FILE, 2, "superseded by memory/2026-12-13.md", actor="curation", trace_id="r1", expect="The NAS is at 10.123.0.12")
    builtin._write_decisions(mem, "r1", [{"claim": "The NAS is at 10.123.0.12", "decision": "struck", "audit_id": written.audit_id}])
    clock_ran(mem, "r1")
    assert lines_of(night(mem)) == [("let_go", "The NAS is at 10.123.0.12")]


def test_a_three_line_merge_is_one_updated_line_that_was_its_inputs(mem):
    head("Tea is liked", "Tea is liked a lot", "Tea is the owner's drink")
    record_run(mem, "r1")
    report = curate_mod.Curated(day=DAY)
    curate_mod._merge(mem, folder.claims(folder.MEMORY_FILE), "The owner likes tea", "r1", report)
    builtin._write_decisions(mem, "r1", report.decisions)
    clock_ran(mem, "r1")
    [line] = night(mem).lines
    assert (line.kind, line.text, line.state) == ("updated", "The owner likes tea", "open")
    assert line.was == "Tea is liked; Tea is liked a lot; Tea is the owner's drink" and len(line.olds) == 3


def test_a_lone_merge_strike_is_a_let_go(mem):
    head("Tea is liked", "Tea is drunk")
    record_run(mem, "r1")
    report = curate_mod.Curated(day=DAY)
    curate_mod._strike(mem, folder.claims(folder.MEMORY_FILE)[0], "superseded during consolidation", "r1", report, decision="consolidated")
    builtin._write_decisions(mem, "r1", report.decisions)
    clock_ran(mem, "r1")
    assert lines_of(night(mem)) == [("let_go", "Tea is liked")]


def test_a_promotion_and_its_persons_copy_are_two_lines_with_two_ids(mem):
    day_note("Ada runs the payroll", "Ada is back from leave")
    curate_night(mem, {"promote": [promote(1, "Ada runs the payroll", "Ada runs the payroll", person="Ada")], "supersede": []})
    found = night(mem)
    assert lines_of(found) == [("learned", "Ada runs the payroll")] * 2
    assert sorted(line.where for line in found.lines) == ["MEMORY.md", "memory/people/ada.md"]
    assert len({line.id for line in found.lines}) == 2 and len({line.claim_id for line in found.lines}) == 2


def test_what_nothing_landed_is_no_line(mem):
    """`dropped-*` and `echo` decisions."""
    head("The NAS is at 10.123.0.12", "The tutor is Dr Marlowe")
    day_note("The NAS is at 10.123.0.12", "Something that cannot be grounded in anything")
    curate_night(mem, {"promote": [promote(2, "Something grounded nowhere", "words that are not in the note")], "supersede": []})
    assert {d for (d,) in mem.execute("SELECT decision FROM memory_decisions")} >= {"dropped-ungrounded"}
    assert night(mem).lines == ()


def test_a_claim_a_chat_added_in_the_night_is_learned_and_the_owners_own_is_not(mem):
    chat_wrote(mem, "t-chat", "assistant", "Mara likes tea")
    chat_wrote(mem, "t-owner", "owner:api", "Theo likes coffee")
    [line] = night(mem).lines
    assert (line.kind, line.text, line.by, line.run, line.state) == ("learned", "Mara likes tea", "assistant", "t-chat", "open")
    assert line.where == folder.daily_path(DAY)


def test_a_line_a_system_writer_held_for_a_yes_is_never_a_line(mem):
    """A held line is not a claim yet: only a count. A writer that is not the curator could not turn it into a line with Undo."""
    service = memory_service(mem)
    service.append_claim(DAY, "Mara likes tea", "you, chat, " + DAY, actor="assistant", trace_id="t-held")
    folder.append_line(mem, folder.PENDING_FILE, "promote: Mara likes tea", "curation, from " + folder.daily_path(DAY), heading="# Pending head changes", actor="assistant", trace_id="t-held")
    mem.execute("UPDATE memory_writes SET committed_ms = ?, intent_ms = ? WHERE trace_id = ?", (at(4), at(4), "t-held"))
    mem.commit()
    assert [(line.kind, line.where) for line in night(mem).lines] == [("learned", folder.daily_path(DAY))]


def test_a_chat_write_outside_the_night_is_no_line(mem):
    chat_wrote(mem, "t-chat", "assistant", "Mara likes tea", when=at(9))
    assert night(mem).lines == ()


def test_a_run_started_by_hand_is_not_the_nights(mem):
    day_note("Theo starts at the library on Monday")
    record_run(mem, "r1")
    done = curate_mod.curate(mem, trace_id="r1", day=DAY, asker=scripted_asker(Model({"promote": [promote(1, "Theo starts at the library on Monday", "Theo starts at the library on Monday")], "supersede": []})))
    builtin._write_decisions(mem, "r1", done.decisions)
    taken = queue_mod.claim(mem, "curate", at(3), queued=True, tapped=True)
    from core.security import jobledger
    assert jobledger.spend("curate", at(3)) is True
    queue_mod.finish(mem, taken, "ok", trace_id="r1")
    assert night(mem).lines == ()


def test_a_trace_already_reverted_gives_no_line(mem):
    day_note("Theo starts at the library on Monday")
    curate_night(mem, {"promote": [promote(1, "Theo starts at the library on Monday", "Theo starts at the library on Monday")], "supersede": []})
    assert len(night(mem).lines) == 1
    memory_service(mem).revert_trace("r1")
    assert night(mem).lines == ()


def test_a_strike_that_follows_the_owners_own_forget_is_left_out(mem):
    head("The NAS is at 10.123.0.12")
    record_run(mem, "r1")
    written = folder.supersede(mem, folder.MEMORY_FILE, 2, "struck in memory/2026-12-13.md", actor="curation", trace_id="r1", expect="The NAS is at 10.123.0.12")
    builtin._write_decisions(mem, "r1", [{"claim": "The NAS is at 10.123.0.12", "decision": "struck", "audit_id": written.audit_id}])
    clock_ran(mem, "r1")
    assert night(mem).lines == ()


def test_a_repeated_pin_struck_is_left_out(mem):
    write_note("MEMORY.md", "# MEMORY\n\n## Pinned\n- The tutor is Dr Marlowe — [own] you, chat, 2026-12-01\n- The tutor is Dr Marlowe — [own] you, chat, 2026-12-02\n")
    record_run(mem, "r1")
    report = curate_mod.Curated(day=DAY)
    curate_mod._strike(mem, folder.claims(folder.MEMORY_FILE)[1], curate_mod.REPEAT_PIN, "r1", report)
    builtin._write_decisions(mem, "r1", report.decisions)
    clock_ran(mem, "r1")
    assert night(mem).lines == ()


@pytest.mark.parametrize("zone", [UTC, ZoneInfo("America/Los_Angeles")])
@pytest.mark.parametrize(("minute", "inside"), [(59, False), (0, True)])
def test_a_run_at_21_59_is_out_and_one_at_22_00_is_in(mem, zone, minute, inside):
    day_note("Theo starts at the library on Monday")
    curate_night(mem, {"promote": [promote(1, "Theo starts at the library on Monday", "Theo starts at the library on Monday")], "supersede": []})
    mem.execute("DELETE FROM job_runs")
    mem.commit()
    clock_ran(mem, "r1", at(21 if minute else 22, minute, day=13, zone=zone))
    assert bool(night(mem, at(23, 30, day=13, zone=zone), zone).lines) is inside


def test_nine_changes_give_five_lines_with_one_of_each_kind_present_and_four_more(mem):
    head(*(f"The room {n} code is {n}000" for n in range(1, 4)), "The owner works at Bramblewood Robotics")
    day_note(*(f"The room {n} code changed to {n}111" for n in range(1, 4)), "The owner now works for Acme Robotics",
             *(f"Person{n} sat in room {n}" for n in range(1, 6)))
    curate_night(mem, {"promote": [promote(n, f"The room {n} code is {n}111", f"The room {n} code changed to {n}111") for n in range(1, 4)]
                                  + [promote(n + 4, f"Person{n} sat in room {n}", f"Person{n} sat in room {n}") for n in range(1, 6)],
                       "supersede": [{"memory": f"M{n}", "by": f"D{n}"} for n in range(1, 5)]})
    found = night(mem)
    shown = found.public()
    assert [line["kind"] for line in shown["lines"]] == ["updated", "updated", "updated", "let_go", "learned"]
    assert shown["more"] == 4 and len(found.lines) == 9


def test_a_chat_that_wrote_across_the_nights_edge_keeps_only_what_it_wrote_inside(mem):
    """Its trace is picked by any write inside the night, and each write is the night's by its own time."""
    service = memory_service(mem)
    for trace, first, second in (("t-late", at(21, 59, day=13), at(22, 1, day=13)), ("t-early", at(6, 59), at(7, 1))):
        for claim in (f"{trace} first", f"{trace} second"):
            service.append_claim(DAY, claim, "you, chat, " + DAY, actor="assistant", trace_id=trace)
        ids = [row[0] for row in mem.execute("SELECT audit_id FROM memory_writes WHERE trace_id = ? ORDER BY rowid", (trace,))]
        for audit_id, when in zip(ids, (first, second), strict=True):
            mem.execute("UPDATE memory_writes SET committed_ms = ?, intent_ms = ? WHERE audit_id = ?", (when, when, audit_id))
    mem.commit()
    assert sorted(text for _, text in lines_of(night(mem))) == ["t-early first", "t-late second"]


def test_an_updated_line_whose_old_input_is_gone_is_changed_and_so_is_not_acted_on(mem):
    head("Tea is liked", "Tea is liked a lot", "Tea is the owner's drink")
    record_run(mem, "r1")
    report = curate_mod.Curated(day=DAY)
    curate_mod._merge(mem, folder.claims(folder.MEMORY_FILE), "The owner likes tea", "r1", report)
    builtin._write_decisions(mem, "r1", report.decisions)
    clock_ran(mem, "r1")
    assert night(mem).lines[0].state == "open"
    kept = [line for line in folder.read(folder.MEMORY_FILE).splitlines() if "Tea is liked a lot" not in line]
    write_note("MEMORY.md", "\n".join(kept))
    [line] = night(mem).lines
    assert (line.kind, line.state) == ("updated", "changed")


def test_a_run_that_failed_after_curating_keeps_what_it_learned_beside_the_stopped_line(mem):
    """Extraction failing does not stop curation: the job writes its decisions, then fails."""
    day_note(THEO)
    record_run(mem, "r1", "failed", "extraction failed: the model is down")
    done = curate_mod.curate(mem, trace_id="r1", day=DAY, asker=scripted_asker(Model({"promote": [promote(1, THEO, THEO)], "supersede": []})), attended=True)
    builtin._write_decisions(mem, "r1", done.decisions)
    clock_ran(mem, "r1", status="failed")
    assert [kind for kind, _ in lines_of(night(mem))] == ["stopped", "learned"]


def test_a_run_that_did_not_finish_is_a_stopped_line_with_no_claim(mem):
    record_run(mem, "r1", "failed", "no job box: the sentinel answered HTTP 503")
    clock_ran(mem, "r1", status="failed")
    [line] = night(mem).lines
    assert (line.kind, line.text, line.claim_id, line.state) == ("stopped", "Memory upkeep did not finish: see Tasks", None, "open")
    assert "503" not in line.text and line.id.startswith("dg_")


def test_held_counts_only_the_holds_still_waiting(mem):
    day_note("The mortgage is fixed", "The visa runs to 2028")
    record_run(mem, "r1")
    report = curate_mod.Curated(day=DAY)
    for claim in ("The mortgage is fixed", "The visa runs to 2028"):
        curate_mod._hold_pending(mem, report, kind="promote", claim=claim, day=DAY, source_path=folder.daily_path(DAY), trace_id="r1")
    builtin._write_decisions(mem, "r1", report.decisions)
    clock_ran(mem, "r1")
    assert night(mem).held == 2
    memory = memory_service(mem)
    first = next(h for h in memory.held_claims() if h.claim == "The mortgage is fixed")
    memory.decide_held([{"line": first.line, "text": first.claim, "decision": "drop"}], trace_id="t-drop")
    assert night(mem).held == 1


def test_a_line_the_owner_changed_since_reads_changed_and_a_struck_let_go_that_stands_again_reads_restored(mem):
    head("The NAS is at 10.123.0.12", "The tutor is Dr Marlowe")
    day_note("The NAS moved to 10.123.0.40", "The tutor now is Dr Okafor", "Theo starts at the library on Monday")
    curate_night(mem, {"promote": [promote(1, "The NAS is at 10.123.0.40", "The NAS moved to 10.123.0.40"),
                                   promote(3, "Theo starts at the library on Monday", "Theo starts at the library on Monday")],
                       "supersede": [{"memory": "M2", "by": "D2"}]})
    memory = memory_service(mem)
    by = {line.kind: line for line in night(mem).lines}
    assert by["let_go"].state == "open"
    memory.edit_claim(by["learned"].claim_id, "Theo starts at the library on Tuesday", memory.read_for_write(folder.MEMORY_FILE)[0], trace_id="t-edit")
    memory.restore_claim([by["let_go"].claim_id], trace_id="t-back", why="undone")
    states = {line.kind: line.state for line in night(mem).lines}
    assert states == {"let_go": "restored", "learned": "changed"}


def test_the_footer_reads_the_week_and_is_drawn_only_when_something_was_learned(mem):
    assert night(mem).agreement is None
    day_note("Theo starts at the library on Monday")
    curate_night(mem, {"promote": [promote(1, "Theo starts at the library on Monday", "Theo starts at the library on Monday")], "supersede": []})
    assert night(mem).agreement == {"days": 7, "learned": 1, "wrong": 0}


MORTGAGE, MORTGAGE_NOW = "The mortgage is 410000 at Crestline", "The mortgage is 395000 at Crestline"
MONEY = "memory/areas/money.md"


def file_in_money(claim: str, day: str, trace: str) -> None:
    """A night before: curation filed `claim` into the money area, outside the night the tests read."""
    write_note(folder.daily_path(day), f"# {day}\n- {claim} — you, chat, {day}")
    curate_mod.curate(None, trace_id=trace, day=day, asker=scripted_asker(Model({"promote": [promote(1, claim, claim, area="money")], "supersede": []})), attended=True)


def test_a_fact_filed_into_an_area_note_is_a_learned_line_there_and_the_head_is_untouched(mem):
    """Curation sends most facts to an area note (`area-file`), never to MEMORY.md: they are most of what a night learned."""
    day_note(MORTGAGE)
    curate_night(mem, {"promote": [promote(1, MORTGAGE, MORTGAGE, area="money")], "supersede": []})
    [line] = night(mem).lines
    assert (line.kind, line.text, line.where, line.by, line.state) == ("learned", MORTGAGE, MONEY, "curator", "open")
    assert line.was == "" and line.claim_id and not folder.claims(folder.MEMORY_FILE)


def test_an_area_line_that_restated_one_is_an_updated_line_with_what_it_was(mem):
    file_in_money(MORTGAGE, "2026-12-01", "r0")
    day_note(MORTGAGE_NOW)
    curate_night(mem, {"promote": [promote(1, MORTGAGE_NOW, MORTGAGE_NOW, area="money")], "supersede": []})
    [line] = night(mem).lines
    assert (line.kind, line.text, line.where, line.state, line.was) == ("updated", MORTGAGE_NOW, MONEY, "open", MORTGAGE)
    assert len(line.olds) == 1 and [(c.text, c.struck) for c in folder.claims(MONEY)] == [(MORTGAGE, True), (MORTGAGE_NOW, False)]


def test_an_area_rewrite_whose_old_line_the_kept_diff_does_not_show_is_a_learned_line(mem):
    file_in_money(MORTGAGE, "2026-12-01", "r0")
    day_note(MORTGAGE_NOW)
    curate_night(mem, {"promote": [promote(1, MORTGAGE_NOW, MORTGAGE_NOW, area="money")], "supersede": []})
    mem.execute("UPDATE memory_writes SET diff_path = '/nonexistent.diff' WHERE trace_id = 'r1' AND path = ?", (MONEY,))
    mem.commit()
    [line] = night(mem).lines
    assert (line.kind, line.text, line.was) == ("learned", MORTGAGE_NOW, "")


def test_a_person_file_copy_and_an_area_filing_of_one_night_are_two_lines(mem):
    day_note("Ada pays the mortgage at Crestline", "Ada runs the payroll")
    curate_night(mem, {"promote": [promote(1, "Ada pays the mortgage at Crestline", "Ada pays the mortgage at Crestline", area="money"),
                                   promote(2, "Ada runs the payroll", "Ada runs the payroll", person="Ada")], "supersede": []})
    assert sorted(line.where for line in night(mem).lines) == ["MEMORY.md", MONEY, "memory/people/ada.md"]


def test_the_footer_counts_what_the_card_counts_over_the_week_whoever_wrote_the_line(mem):
    """Area filings and chat-written lines count, an earlier night within seven counts, one past it does not."""
    day_note(MORTGAGE)
    curate_night(mem, {"promote": [promote(1, MORTGAGE, MORTGAGE, area="money")], "supersede": []})
    chat_wrote(mem, "t-chat", "assistant", "Mara likes tea")
    chat_wrote(mem, "t-before", "assistant", "Mara likes coffee", when=at(4, day=11))
    chat_wrote(mem, "t-long-ago", "assistant", "Mara likes cake", when=at(4, day=5))
    assert night(mem).agreement == {"days": 7, "learned": 3, "wrong": 0}


def test_the_newest_line_is_the_one_made_last(mem):
    day_note(THEO)
    curate_night(mem, {"promote": [promote(1, THEO, THEO)], "supersede": []})
    mem.execute("UPDATE memory_writes SET committed_ms = ?, intent_ms = ? WHERE trace_id = 'r1'", (at(3), at(3)))        # the run's writes dated inside the night, as the clock's are
    mem.commit()
    first = night(mem)
    assert first.newest == first.lines[0].id and first.public()["night"]["newest"] == first.newest
    chat_wrote(mem, "t-chat", "assistant", "Mara likes tea", when=at(6))
    later = night(mem)
    assert later.newest != first.newest and later.newest in {line.id for line in later.lines}
    assert night(mem, at(8, day=15)).newest == "", "a night with no line has none"


OLD_DENTIST = "- Mira's dentist is Dr. Hale — [own] you, chat, 2026-12-01"


def test_a_held_supersede_of_the_owners_own_fact_counts_once_in_the_footer_and_is_a_row_with_a_yes(mem):
    write_note("MEMORY.md", "# MEMORY\n" + OLD_DENTIST)
    write_note(folder.daily_path(DAY), f"# {DAY}\n- Mira's dentist is now Dr. Park — [own] you, chat, {DAY}")
    curate_night(mem, {"promote": [], "supersede": [{"memory": "M1", "by": "D1"}]}, attended=False)
    [held] = memory_service(mem).held_claims()
    assert (held.kind, held.claim, held.by, held.lineage) == ("supersede", "Mira's dentist is Dr. Hale", "Mira's dentist is now Dr. Park", "own")
    assert night(mem).held == 1


def test_a_held_line_built_from_outside_has_no_yes_and_is_not_counted(mem):
    write_note("MEMORY.md", "# MEMORY\n" + OLD_DENTIST)
    write_note(folder.daily_path(DAY), f"# {DAY}\n- Alice's flight lands on Friday — [tainted-derived] mail, {DAY}")
    curate_night(mem, {"promote": [promote(1, "Alice's flight lands on Friday", "Alice's flight lands on Friday")], "supersede": []}, attended=False)
    assert [h.lineage for h in memory_service(mem).held_claims()] == ["tainted-derived"]
    assert night(mem).held == 0


def test_a_held_private_area_filing_has_no_keep_and_is_not_counted(mem):
    """`pending.decide` keeps a promotion, a replacement, a person's line and an import: an `area <slug>` hold is judged by upkeep, so the footer must not ask for its yes."""
    day_note("The mortgage is fixed", "The visa runs to 2028")
    record_run(mem, "r1")
    report = curate_mod.Curated(day=DAY)
    curate_mod._hold_pending(mem, report, kind="area money", claim="The mortgage is fixed", day=DAY, source_path=folder.daily_path(DAY), trace_id="r1")
    curate_mod._hold_pending(mem, report, kind="promote", claim="The visa runs to 2028", day=DAY, source_path=folder.daily_path(DAY), trace_id="r1")
    builtin._write_decisions(mem, "r1", report.decisions)
    clock_ran(mem, "r1")
    held = {h.kind: h for h in memory_service(mem).held_claims()}
    assert held["area money"].lineage != "tainted-derived", "an own-labelled hold, so the outside rule does not hide it"
    assert night(mem).held == 1, "only the promotion has a Keep that works"

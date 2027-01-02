"""`MemoryService`'s contract: every method runs, against both `InProcessMemoryService`."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from tests.doubles import fresh_db
from core.memory import ports as err
from core.memory import ports as t
from core.memory.adapters.inprocess import InProcessMemoryService
from core.memory.ports import MemoryService
from tests.memory.fakes import BrokenFakeMemoryService, FakeMemoryService

DAY = "2026-01-01"
OWNER = "owner:test"
NOW = datetime(2026, 3, 10, 12, 0, tzinfo=UTC)
STALE = "0" * 64  # a well-formed digest no note has


@pytest.fixture
def real(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    conn = fresh_db(tmp_path / "m.db")
    yield InProcessMemoryService(conn)
    conn.close()


@pytest.fixture(params=["real", "fake"])
def service(request, real):
    return real if request.param == "real" else FakeMemoryService()


def test_both_implementations_satisfy_the_protocol(real):
    assert isinstance(real, MemoryService)
    assert isinstance(FakeMemoryService(), MemoryService)


def test_isinstance_fails_for_a_fake_missing_one_method():
    assert not isinstance(BrokenFakeMemoryService(), MemoryService)


def test_list_claims_refuses_a_view_and_a_cursor_it_cannot_read(service):
    with pytest.raises(err.BadClaimQuery) as bad_view:
        service.list_claims("weekly")
    assert bad_view.value.field == "view"
    with pytest.raises(err.BadClaimQuery) as bad_cursor:
        service.list_claims("recent", cursor="")
    assert bad_cursor.value.field == "cursor"


def test_an_empty_folder_lists_no_claim_no_area_and_no_person(service):
    page = service.list_claims("recent")
    assert isinstance(page, t.ClaimPage) and page.claims == [] and page.next is None
    assert service.roster("area") == [] and service.roster("person") == []


def test_an_empty_folder_has_no_private_span(service):
    assert service.private_spans() == []


def test_the_mirrored_constants_match_core_memory():
    """`core.memory.ports` declares these apart from the modules that use them (`ports.py` imports only the domain)."""
    from core.memory.app import curate as curate_mod
    from core.memory.app import episodic as episodic_mod
    from core.memory.app import extract as extract_mod
    from core.memory.adapters import folder as folder_mod
    from core.memory.domain import origins as origins_mod
    from core.memory.adapters import safe_write as sw

    assert t.NEW_FILE == sw.NEW_FILE
    assert t.NO_MODEL_EXTRACT == extract_mod.NO_MODEL
    assert t.NO_MODEL_CURATE == curate_mod.NO_MODEL
    assert t.MEMORY_FULL == curate_mod.MEMORY_FULL
    assert t.RECIPE_REFUSED == curate_mod.RECIPE_REFUSED
    assert t.CONNECTOR_ORIGIN == origins_mod.CONNECTOR_ORIGIN
    assert t.SOURCES_DIR == origins_mod.SOURCES_DIR
    assert t.OUTSIDE_ROLE == episodic_mod.OUTSIDE_ROLE
    assert t.MEMORY_FILE == folder_mod.MEMORY_FILE
    assert t.PENDING_FILE == folder_mod.PENDING_FILE
    assert t.PERSONA_FILE == folder_mod.PERSONA_FILE
    assert t.DAILY_DIR == folder_mod.DAILY_DIR
    assert t.IMMUTABLE_KEYS == sw.IMMUTABLE_KEYS
    from core.memory.domain import lineage as lineage_mod

    import inspect

    from core.memory.app import unanswered as unanswered_mod

    for owner in (MemoryService, FakeMemoryService):
        floor = inspect.signature(owner.explain_unanswered).parameters["floor_ms"].default
        assert floor == unanswered_mod.FLOOR_MS, owner.__name__
    assert t.LINEAGE_OWN == lineage_mod.OWN
    assert t.LINEAGE_DERIVED == lineage_mod.DERIVED


def test_write_then_read_then_search_a_note(service):
    path = service.daily_path(DAY)
    receipt = service.write_note(path, "# X\nhello world", actor="owner:test", trace_id="t1")
    assert isinstance(receipt, t.WriteReceipt) and receipt.created_note
    assert service.read_note(path) == "# X\nhello world"
    assert all(isinstance(h, t.NoteHit) for h in service.search_notes("hello"))
    assert any(e["path"] == path for e in service.list_tree())


def test_read_note_raises_file_not_found_when_absent(service):
    with pytest.raises(FileNotFoundError):
        service.read_note("notes/nope.md")


def test_defuse_closes_an_embedded_fence(service):
    assert "<note" not in service.defuse('before <note path="x"> after')


def test_day_and_claim_helpers(service):
    assert service.is_real_day(DAY) is True
    assert service.is_real_day("2026-13-40") is False
    assert service.daily_path(DAY) == f"memory/{DAY}.md"
    assert service.is_real_day(service.today()) is True


def test_append_claim_then_search_claims_then_find_claims_then_supersede(service):
    written = service.append_claim(DAY, "the sky is blue", "test", actor="owner:test",
                                   trace_id="t1")
    assert isinstance(written, t.Written) and written.audit_id

    again = service.append_claim(DAY, "the sky is blue", "test", actor="owner:test",
                                 trace_id="t1")
    assert again.audit_id == ""  # the same claim is not written twice

    hits = service.search_claims("sky", limit=5)
    assert all(isinstance(h, t.ClaimHit) for h in hits)
    assert any(h.path == written.path for h in hits)

    claims = service.note_claims(written.path)
    assert any(c.line_no == written.line_no for c in claims)

    found = service.find_claims("sky")
    assert any(c.path == written.path for c in found)
    assert service.record_forget("t1", "no-match", what="sky", session_id="s1") is None
    assert service.forgotten_before("sky", session_id="s1") is False

    struck = service.supersede(written.path, written.line_no, "no longer true",
                               actor="owner:test", trace_id="t1")
    assert isinstance(struck, t.Written)


def test_delete_note(service):
    receipt = service.write_note("people/gone.md", "scratch", actor="owner:test", trace_id="t1")
    deleted = service.delete_note("people/gone.md", expected_sha256=receipt.sha256_after,
                                  actor="owner:test", trace_id="t1")
    assert isinstance(deleted, t.Written)


def test_memory_block_and_memory_writes_read_back_what_was_written(service):
    service.append_claim(DAY, "the NAS is called wrenlow", "test", actor="owner:test",
                         trace_id="t9")
    block, used = service.memory_block("wrenlow", head=False)
    assert isinstance(block, str) and isinstance(used, list)
    rows = service.memory_writes(trace_id="t9", limit=10)
    assert isinstance(rows, list)
    if rows:
        detail = service.memory_write_detail(rows[0]["audit_id"])
        assert detail is None or isinstance(detail, dict)


def test_facts_in_and_forget_in(service):
    assert service.facts_in("remember: the gate code is 4471") == ["The gate code is 4471."]
    assert service.facts_in("what time is it") == []
    assert service.forget_in("forget: the gate code") == "the gate code"
    assert service.forget_in("hello") is None


def test_note_identity_and_loadable_for_an_unknown_record(service):
    ns, line = service.note_identity("ns", "notes/does-not-exist.md")
    assert ns is None or isinstance(ns, str)
    assert service.loadable("not-a-real-audit-id") is None


def test_revert_refuses_an_unknown_audit_id(service):
    with pytest.raises(err.RevertRefused):
        service.revert("not-a-real-audit-id", trace_id="t1")


def test_revert_trace_refuses_a_trace_with_no_writes(service):
    with pytest.raises(err.RevertRefused):
        service.revert_trace("no-such-trace")


def test_revert_undoes_the_named_write(service):
    written = service.write_note("notes/undo-me.md", "v1", actor="owner:test", trace_id="rt1")
    reverted = service.revert(written.audit_id, trace_id="rt2")
    assert isinstance(reverted, t.Reverted)
    assert reverted.audit_id == written.audit_id


def test_memory_day_and_extract_and_curate_with_nothing_to_do(service):
    assert service.memory_day(days_ago=0) == service.today()
    extracted = service.extract(day=DAY, trace_id="e1")
    assert isinstance(extracted, t.ExtractionSummary) and extracted.day == DAY
    curated = service.curate(trace_id="c1", day=DAY)
    assert isinstance(curated, t.CurationSummary) and curated.day == DAY


def test_owner_tz_names_the_env_zone_on_both_implementations(service, monkeypatch):
    """`OPENASSIST_TZ` is the shared contract both implementations honour."""
    from zoneinfo import ZoneInfo
    monkeypatch.setenv("OPENASSIST_TZ", "America/Los_Angeles")
    assert str(service.owner_tz()) == "America/Los_Angeles"
    monkeypatch.delenv("OPENASSIST_TZ", raising=False)
    assert isinstance(service.owner_tz(), ZoneInfo)


def test_an_unknown_snapshot_is_refused_by_name_and_the_listing_is_a_list(service):
    from core.memory import ports as err
    assert isinstance(service.list_snapshots(), list)
    assert service.snapshot_before_curate("t") is None or isinstance(
        service.snapshot_before_curate("t"), str)
    with pytest.raises(err.SnapshotFailed):
        service.plan_restore("19990101T000000Z")
    with pytest.raises(err.SnapshotFailed):
        service.restore_snapshot("19990101T000000Z", trace_id="r1")


def test_a_folder_without_memory_md_is_refused_and_the_service_says_why(service, tmp_path):
    from core.memory import ports as err
    (tmp_path / "notes").mkdir()
    with pytest.raises(err.ImportRefused) as caught:
        service.import_folder(tmp_path / "notes")
    assert any("MEMORY.md" in why for why in caught.value.reasons)
    assert isinstance(caught.value, err.MemoryServiceError)


def test_caps_and_memory_root(service):
    caps = service.caps()
    assert "head_bytes" in caps and "lines_per_turn" in caps
    assert str(service.memory_root())


def test_index_maintenance_calls_run(service):
    written = service.write_note("people/idx.md", "# idx", actor="owner:test", trace_id="t1")
    assert isinstance(service.reindex_notes(), dict)
    assert service.upsert_note(written.path) is None
    assert isinstance(service.reindex_episodes(), int)
    assert isinstance(service.backfill_claims(), int)
    assert isinstance(service.ingest_memory_writes(), dict)
    assert service.prune_write_trail() == {"days": 0, "diffs": 0}
    assert isinstance(service.explain_unanswered(), list)


def test_the_memory_tools_are_named_and_specified(service):
    names = service.tool_names()
    assert names and all(isinstance(n, str) for n in names)
    assert [spec["function"]["name"] for spec in service.tool_specs()] == list(names)


def test_a_tool_call_answers_in_a_sentence(service):
    assert isinstance(service.handle_tool(service.tool_names()[0], {}, trace_id="t1"), str)


def test_a_run_with_no_trace_is_derived_not_own(service):
    assert service.lineage_of_run("", lambda tool, output: False) == t.LINEAGE_DERIVED


def test_parse_json_object_and_usable_list(service):
    assert service.parse_json_object('{"claims": []}') == {"claims": []}
    assert service.parse_json_object("not json at all") is None
    assert service.usable_list(None) == []
    assert service.usable_list([1]) == [1]
    assert service.usable_list("a string") is None


def test_append_claim_takes_a_lineage(service):
    written = service.append_claim(DAY, "tea is hot", "test", actor=OWNER, trace_id="t1",
                                   lineage=t.LINEAGE_OWN)
    assert isinstance(written, t.Written)


@pytest.mark.parametrize("call", [
    lambda s: s.read_note("../x.md"),
    lambda s: s.note_claims("../x.md"),
    lambda s: s.read_for_write("../x.md"),
    lambda s: s.upsert_note("../x.md"),
    lambda s: s.write_note("../x.md", "b", actor=OWNER, trace_id="t1"),
    lambda s: s.supersede("../x.md", 1, actor=OWNER, trace_id="t1"),
    lambda s: s.delete_note("../x.md", expected_sha256="0" * 64, actor=OWNER, trace_id="t1"),
    lambda s: s.move_note("../x.md", "y.md", actor=OWNER, trace_id="t1"),
    lambda s: s.move_note("x.md", "../y.md", actor=OWNER, trace_id="t1"),
], ids=["read_note", "note_claims", "read_for_write", "upsert_note", "write_note", "supersede",
        "delete_note", "move_note_from", "move_note_to"])
def test_a_path_outside_the_folder_is_the_seams_refusal(service, call):
    with pytest.raises(err.OutsideFolder):
        call(service)


def test_every_public_method_of_the_real_service_is_translated():
    """A new delegate that forgets `_translated()` is the leak this pins."""
    bare = [name for name in dir(InProcessMemoryService)
            if not name.startswith("_") and callable(getattr(InProcessMemoryService, name))
            and not hasattr(getattr(InProcessMemoryService, name), "__wrapped__")]
    assert bare == []


def test_a_file_that_is_not_utf8_never_leaks_a_core_exception(real):
    bad = real.memory_root() / "notes" / "bad.md"
    bad.parent.mkdir(parents=True, exist_ok=True)
    bad.write_bytes(b"\xff\xfe\x00bad")
    for call in (lambda: real.read_for_write("notes/bad.md"),
                 lambda: real.write_note("notes/bad.md", "x", actor=OWNER, trace_id="t1"),
                 lambda: real.note_claims("notes/bad.md"),
                 lambda: real.read_note("notes/bad.md"),
                 lambda: real.upsert_note("notes/bad.md")):
        try:
            call()
        except err.MemoryServiceError:
            pass  # the seam's own refusal; any other exception type fails the test


def test_read_for_write_of_a_non_utf8_file_is_notutf8(real):
    bad = real.memory_root() / "notes" / "bad.md"
    bad.parent.mkdir(parents=True, exist_ok=True)
    bad.write_bytes(b"\xff\xfe\x00bad")
    with pytest.raises(err.NotUTF8):
        real.read_for_write("notes/bad.md")


@pytest.mark.parametrize("actor", ["connector:evil", "model:turn", "stranger"])
@pytest.mark.parametrize("path", ["MEMORY.md", "memory.md"])
def test_memory_md_refuses_a_writer_that_is_not_the_owner_or_curation(service, path, actor):
    with pytest.raises(err.MemoryFileRefused):
        service.write_note(path, "x", trace_id="t1", actor=actor)


@pytest.mark.parametrize("actor", ["owner:test", "curation", "owner:approved"])
def test_memory_md_admits_the_owner_and_curation(service, actor):
    receipt = service.write_note("MEMORY.md", "- a claim — test\n", trace_id="t1", actor=actor)
    assert receipt.path == "MEMORY.md"


def test_memory_file_refused_is_a_seam_error():
    assert issubclass(err.MemoryFileRefused, err.MemoryServiceError)


def test_memory_md_is_never_deleted(service):
    receipt = service.write_note("MEMORY.md", "- a claim — test\n", actor=OWNER, trace_id="t1")
    with pytest.raises(err.MemoryFileRefused):
        service.delete_note("MEMORY.md", expected_sha256=receipt.sha256_after, actor=OWNER,
                            trace_id="t2")
    assert service.read_note("MEMORY.md") == "- a claim — test\n"


def test_supersede_of_a_line_that_is_not_there_is_a_write_conflict(service):
    written = service.append_claim(DAY, "the sky is blue", "test", actor=OWNER, trace_id="t1")
    with pytest.raises(err.WriteConflict):
        service.supersede(written.path, 99, "gone", actor=OWNER, trace_id="t2")


def test_supersede_of_a_line_that_is_not_a_claim_is_a_write_conflict(service):
    service.write_note("notes/plain.md", "# a heading\n- a claim — test\n", actor=OWNER,
                       trace_id="t1")
    with pytest.raises(err.WriteConflict):
        service.supersede("notes/plain.md", 1, "not a claim", actor=OWNER, trace_id="t2")


def test_supersede_of_a_missing_file_is_file_not_found(service):
    with pytest.raises(FileNotFoundError):
        service.supersede("notes/never.md", 1, actor=OWNER, trace_id="t1")


def test_a_stale_expected_sha_is_a_write_conflict_and_changes_nothing(service):
    first = service.write_note("notes/cas.md", "v1", actor=OWNER, trace_id="t1")
    assert first.sha256_before == t.NEW_FILE
    second = service.write_note("notes/cas.md", "v2", actor=OWNER, trace_id="t2",
                                expected_sha256=first.sha256_after)
    assert second.sha256_before == first.sha256_after != second.sha256_after
    assert (second.bytes_before, second.bytes_after) == (2, 2)
    with pytest.raises(err.WriteConflict):
        service.write_note("notes/cas.md", "v3", actor=OWNER, trace_id="t3",
                           expected_sha256=first.sha256_after)
    assert service.read_note("notes/cas.md") == "v2"


def test_a_new_file_written_against_a_stale_digest_is_a_write_conflict(service):
    with pytest.raises(err.WriteConflict):
        service.write_note("notes/fresh.md", "v1", actor=OWNER, trace_id="t1",
                           expected_sha256=STALE)
    with pytest.raises(FileNotFoundError):
        service.read_note("notes/fresh.md")


def test_read_for_write_returns_the_digest_the_last_write_reported(service):
    receipt = service.write_note("notes/rfw.md", "body", actor=OWNER, trace_id="t1")
    sha, _block, body = service.read_for_write("notes/rfw.md")
    assert sha == receipt.sha256_after and body == "body"
    assert len(sha) == 64
    other = service.write_note("notes/rfw.md", "body two", actor=OWNER, trace_id="t2")
    assert service.read_for_write("notes/rfw.md")[0] == other.sha256_after != sha


def test_delete_with_a_stale_digest_is_a_write_conflict_and_keeps_the_note(service):
    service.write_note("notes/keep.md", "keep me", actor=OWNER, trace_id="t1")
    with pytest.raises(err.WriteConflict):
        service.delete_note("notes/keep.md", expected_sha256=STALE, actor=OWNER, trace_id="t2")
    assert service.read_note("notes/keep.md") == "keep me"


def test_delete_of_a_missing_note_is_a_write_conflict(service):
    with pytest.raises(err.WriteConflict):
        service.delete_note("notes/never.md", expected_sha256=STALE, actor=OWNER,
                            trace_id="t1")


def test_delete_removes_the_note(service):
    receipt = service.write_note("notes/bye.md", "bye", actor=OWNER, trace_id="t1")
    service.delete_note("notes/bye.md", expected_sha256=receipt.sha256_after, actor=OWNER,
                        trace_id="t2")
    with pytest.raises(FileNotFoundError):
        service.read_note("notes/bye.md")


def test_move_renames_the_note_and_one_revert_trace_undoes_it(service):
    service.write_note("notes/a.md", "keep me", actor=OWNER, trace_id="t0")
    moved = service.move_note("notes/a.md", "notes/b.md", actor=OWNER, trace_id="tm")
    assert moved.path == "notes/b.md"
    assert service.read_note("notes/b.md") == "keep me"
    with pytest.raises(FileNotFoundError):
        service.read_note("notes/a.md")
    service.revert_trace("tm")
    assert service.read_note("notes/a.md") == "keep me"
    # The move's create side reverted unlinks the destination — it is gone, not emptied.
    with pytest.raises(FileNotFoundError):
        service.read_note("notes/b.md")


@pytest.mark.parametrize("source,dest,refusal", [
    ("MEMORY.md", "notes/x.md", err.MemoryFileRefused),
    ("notes/a.md", "PERSONA.md", err.MemoryFileRefused),
    ("sources/g/m.md", "notes/x.md", err.MemoryFileRefused),
    ("notes/a.md", "sources/g/x.md", err.MemoryFileRefused),
    ("notes/a.md", "notes/taken.md", err.WriteConflict),
    ("notes/a.md", "../x.md", err.OutsideFolder),
], ids=["head-source", "persona-dest", "sources-source", "sources-dest", "existing-dest",
        "outside"])
def test_move_refuses_and_changes_nothing(service, source, dest, refusal):
    service.write_note("notes/a.md", "keep me", actor=OWNER, trace_id="t0")
    service.write_note("notes/taken.md", "mine", actor=OWNER, trace_id="t0")
    service.write_note("MEMORY.md", "# MEMORY\n", actor="owner", trace_id="t0")
    service.write_note("sources/g/m.md", "mail", actor="product", trace_id="t0")
    with pytest.raises(refusal):
        service.move_note(source, dest, actor=OWNER, trace_id="tm")
    assert service.read_note("notes/a.md") == "keep me"
    assert service.read_note("notes/taken.md") == "mine"


def test_move_of_a_missing_note_is_file_not_found(service):
    with pytest.raises(FileNotFoundError):
        service.move_note("notes/never.md", "notes/x.md", actor=OWNER, trace_id="tm")


def test_memory_day_counts_back_from_now(service):
    assert service.memory_day(NOW) == "2026-03-09"  # the default is yesterday
    assert service.memory_day(NOW, days_ago=3) == "2026-03-07"
    assert service.memory_day(NOW, days_ago=0) == service.today(NOW) == "2026-03-10"


def test_memory_writes_come_back_newest_first(service):
    ids = [service.write_note(f"notes/o{i}.md", "x", actor=OWNER, trace_id="ord").audit_id
           for i in range(3)]
    service.ingest_memory_writes()
    assert [r["audit_id"] for r in service.memory_writes(trace_id="ord")] == ids[::-1]
    assert [r["audit_id"] for r in service.memory_writes(trace_id="ord", limit=2)] == ids[:0:-1]


def test_memory_writes_filter_by_actor(service):
    service.write_note("notes/a1.md", "x", actor="owner:a", trace_id="af")
    service.write_note("notes/a2.md", "x", actor="owner:b", trace_id="af")
    service.ingest_memory_writes()
    assert {r["path"] for r in service.memory_writes(trace_id="af", actor="owner:b")} \
        == {"notes/a2.md"}


REINDEX_KEYS = {"scanned", "added", "updated", "restamped", "removed", "unchanged", "refused"}


def test_reindex_summary_has_the_keys_the_cli_reads(service):
    service.write_note("notes/idx2.md", "# idx", actor=OWNER, trace_id="t1")
    summary = service.reindex_notes()
    assert set(summary) == REINDEX_KEYS
    assert summary["refused"] == [] and summary["scanned"] == 1


def test_revert_of_a_create_removes_the_note(service):
    """Gone, not emptied: a create's "before" is no note at all."""
    written = service.write_note("notes/made.md", "v1", actor=OWNER, trace_id="t1")
    reverted = service.revert(written.audit_id, trace_id="t2")
    assert reverted.removed is True
    with pytest.raises(FileNotFoundError):
        service.read_note("notes/made.md")


def test_revert_of_an_update_puts_the_prior_text_back(service):
    first = service.write_note("notes/upd.md", "v1", actor=OWNER, trace_id="t1")
    second = service.write_note("notes/upd.md", "v2", actor=OWNER, trace_id="t2",
                                expected_sha256=first.sha256_after)
    reverted = service.revert(second.audit_id, trace_id="t3")
    assert service.read_note("notes/upd.md") == "v1"
    assert reverted.restored_sha256 == first.sha256_after


def test_revert_trace_undoes_newest_first(service):
    ids = [service.write_note(f"notes/rt{i}.md", "x", actor=OWNER, trace_id="rtt").audit_id
           for i in range(3)]
    undone = service.revert_trace("rtt")
    assert [u.audit_id for u in undone] == ids[::-1]
    assert all(u.removed for u in undone)
    for i in range(3):
        with pytest.raises(FileNotFoundError):
            service.read_note(f"notes/rt{i}.md")


def test_reverted_renders_as_the_core_object_does():
    from core.memory.adapters import revert as revert_mod
    from core.memory.adapters.inprocess import _cast

    core = revert_mod.Reverted(audit_id="a1", path="notes/x.md", restored_sha256="ab" * 32,
                               new_audit_id="a2")
    assert _cast(t.Reverted, core).render() == core.render()


def test_extraction_summary_reads_as_the_core_object_does():
    from core.memory.app import extract as extract_mod
    from core.memory.adapters.inprocess import _cast

    cases = [
        extract_mod.Extracted(day=DAY, why=t.NO_MODEL_EXTRACT),
        extract_mod.Extracted(day=DAY, extracted=["a", "b"]),
        extract_mod.Extracted(day=DAY, extracted=["a"], ungrounded=2, echoes=1, asked=5, forgotten=3,
                              diverged=1, retried=2, capped=4, failed="boom"),
    ]
    for core in cases:
        assert _cast(t.ExtractionSummary, core).summary() == core.summary()


def test_curation_summary_reads_as_the_core_object_does():
    from core.memory.app import curate as curate_mod
    from core.memory.adapters.inprocess import _cast

    cases = [
        curate_mod.Curated(day=DAY, why=t.NO_MODEL_CURATE),
        curate_mod.Curated(day=DAY, promoted=["a"], superseded=["b", "c"]),
        curate_mod.Curated(day=DAY, promoted=["a"], people=["pete", "sam"], ungrounded=2,
                           echoes=1, forgotten=3, diverged=1, retried=2, held=4,
                           consolidated=5, capped=6, pending=7),
    ]
    for core in cases:
        assert _cast(t.CurationSummary, core).summary() == core.summary()


def test_supersede_of_memory_md_by_a_stranger_is_refused(service):
    with pytest.raises(err.MemoryFileRefused):
        service.supersede("MEMORY.md", 1, actor="connector:mail", trace_id="t1")


@pytest.mark.parametrize("path", ["", "notes"], ids=["the-folder-itself", "a-directory"])
def test_reading_a_path_that_is_not_a_note_is_the_seams_refusal(service, path):
    """The folder root and a directory are not notes: the seam says so with its own error."""
    service.write_note("notes/a.md", "a", actor=OWNER, trace_id="t1")
    with pytest.raises(err.MemoryServiceError):
        service.read_note(path)


def test_a_secret_shaped_claim_is_refused_not_written(service):
    with pytest.raises(err.SensitiveClaimRefused):
        service.append_claim(DAY, "my password is hunter2hunter2 sk-abcdefghijklmnopqrstuvwxyz0123",
                             "you, chat", actor=OWNER, trace_id="t1")


def test_delete_against_new_file_is_a_usage_error_not_a_conflict(service):
    """`NEW_FILE` means "nothing here yet", which no delete can expect."""
    with pytest.raises(err.MemoryServiceError) as caught:
        service.delete_note("notes/never.md", expected_sha256=t.NEW_FILE, actor=OWNER,
                            trace_id="t1")
    assert not isinstance(caught.value, err.WriteConflict)


@pytest.mark.parametrize("call", [
    lambda s: s.write_note("people/x.md", "b", actor=OWNER, trace_id="t1"),
    lambda s: s.append_claim(DAY, "a fact", "test", actor=OWNER, trace_id="t1"),
    lambda s: s.supersede("people/x.md", 1, actor=OWNER, trace_id="t1"),
    lambda s: s.delete_note("people/x.md", expected_sha256=STALE, actor=OWNER, trace_id="t1"),
    lambda s: s.move_note("people/x.md", "people/y.md", actor=OWNER, trace_id="t1"),
    lambda s: s.memory_block("q"),
    lambda s: s.revert("a1", trace_id="t1"),
    lambda s: s.curate(trace_id="t1", day=DAY),
    lambda s: s.search_notes("q"),
    lambda s: s.search_claims("q"),
    lambda s: s.memory_writes(trace_id="t1"),
    lambda s: s.memory_write_detail("a1"),
    lambda s: s.note_identity("ns", "notes/a.md"),
    lambda s: s.extract(day=DAY, trace_id="t1"),
    lambda s: s.reindex_notes(),
    lambda s: s.upsert_note("notes/a.md"),
    lambda s: s.reindex_episodes(),
    lambda s: s.backfill_claims(),
    lambda s: s.ingest_memory_writes(),
    lambda s: s.prune_write_trail(),
    lambda s: s.explain_unanswered(),
    lambda s: s.list_claims("recent"),
    lambda s: s.roster("area"),
    lambda s: s.embed_missing(),
], ids=["write_note", "append_claim", "supersede", "delete_note", "move_note",
        "memory_block", "revert", "curate", "search_notes", "search_claims",
        "memory_writes", "memory_write_detail", "note_identity", "extract",
        "reindex_notes", "upsert_note", "reindex_episodes", "backfill_claims",
        "ingest_memory_writes", "prune_write_trail", "explain_unanswered", "list_claims", "roster", "embed_missing"])
def test_a_service_without_a_connection_refuses_what_core_memory_would_silently_skip(
        tmp_path, monkeypatch, call):
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    with pytest.raises(err.MemoryServiceError, match="holds no database connection"):
        call(InProcessMemoryService())
    assert not (tmp_path / "memory").exists(), "the refused call still reached the folder"


def test_revert_trace_on_a_service_without_a_connection_is_a_service_error():
    with pytest.raises(err.MemoryServiceError, match="holds no database connection"):
        InProcessMemoryService().revert_trace("t")

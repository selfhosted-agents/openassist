"""The memory folder has snapshots: taken before curation writes, restorable by id."""

from __future__ import annotations

import os
import time
import unicodedata

import pytest

from tests.doubles import fresh_db
from core.memory.app import curate as curate_mod
from core.memory.adapters import folder
from core.memory.adapters import index as index_mod
from core.memory.app import retrieval
from core.memory.adapters import snapshot
from core.memory.adapters import store
from core.security import rails
from tests.doubles import write_note
from tests.memory.test_curate import Scripted
from tests.doubles import scripted_asker

DAY = "2026-09-23"


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_MEMORY_SNAPSHOT_DIR", str(tmp_path / "snaps"))
    conn = fresh_db(tmp_path / "m.db")
    yield conn
    conn.close()


def _bound(monkeypatch, n):
    real = rails.agent_optional_positive_int
    monkeypatch.setattr(rails, "agent_optional_positive_int",
                        lambda key: n if key == "max_memory_snapshots" else real(key))


def _seed():
    write_note("MEMORY.md", "# MEMORY\n- The NAS is called wrenlow — you, chat, 2026-09-01")
    write_note("PERSONA.md", "Be brief.")
    write_note("PENDING-HEAD.md", "- held claim")
    write_note("memory/2026-09-01.md", "# day\n- a thing")
    write_note("memory/people/ann.md", "# Ann\n- likes tea")
    write_note("sources/mail/one.md", "# mail\n- hello")


def _tree():
    root = store.root()
    return {p.relative_to(root).as_posix(): p.read_text()
            for p in sorted(root.rglob("*")) if p.is_file()}


def test_take_copies_the_folder_to_a_place_outside_it(mem, tmp_path):
    _seed()
    (store.root() / ".memwrite.tmp").write_text("x")
    (store.root() / "stale.lock").write_text("x")
    sid = snapshot.take("test")
    copy = snapshot.snapshots_dir() / sid / "memory"
    assert not snapshot.snapshots_dir().resolve().is_relative_to(store.root().resolve())
    assert {p.relative_to(copy).as_posix() for p in copy.rglob("*") if p.is_file()} == {
        "MEMORY.md", "PERSONA.md", "PENDING-HEAD.md", "memory/2026-09-01.md",
        "memory/people/ann.md", "sources/mail/one.md"}
    assert [s.id for s in snapshot.list_snapshots()] == [sid]


def test_a_snapshot_dir_inside_the_folder_is_refused(mem, monkeypatch):
    _seed()
    monkeypatch.setenv("OPENASSIST_MEMORY_SNAPSHOT_DIR", str(store.root() / "snaps"))
    with pytest.raises(snapshot.SnapshotError, match="inside the memory folder"):
        snapshot.take("test")


def test_pruning_keeps_exactly_the_bound_newest_first(mem, monkeypatch):
    _seed()
    _bound(monkeypatch, 3)
    ids = [snapshot.take(f"n{i}") for i in range(5)]
    kept = [s.id for s in snapshot.list_snapshots()]
    assert sorted(kept) == sorted(ids[-3:]) and len(kept) == 3
    assert ids == sorted(ids, key=snapshot._sort_key), "ids sort oldest first"


def test_the_default_bound_is_fourteen(mem):
    _seed()
    assert snapshot.max_snapshots() == 14


def test_restore_round_trips_and_snapshots_the_current_state_first(mem):
    _seed()
    before = _tree()
    sid = snapshot.take("keep")
    write_note("MEMORY.md", "# MEMORY\n- changed")
    write_note("memory/new.md", "# new")
    changed = _tree()
    undo = snapshot.restore(sid)
    assert _tree() == before
    # the state just before the restore can itself be restored
    snapshot.restore(undo.undo)
    assert _tree() == changed


def test_restore_of_an_unknown_id_names_the_ones_that_exist(mem):
    _seed()
    sid = snapshot.take("keep")
    with pytest.raises(snapshot.SnapshotError) as err:
        snapshot.restore("nope")
    assert sid in str(err.value) and "nope" in str(err.value)
    for hostile in ("../x", "a/b", ""):
        with pytest.raises(snapshot.SnapshotError):
            snapshot.restore(hostile)


def test_restore_keeps_hidden_symlinked_and_database_files_byte_for_byte(mem):
    _seed()
    root = store.root()
    (root / ".obsidian").mkdir()
    keep = {".obsidian/app.json": b'{"a":1}', ".hidden-note.md": b"# hidden", "journal.db": b"\x00db"}
    for rel, data in keep.items():
        (root / rel).write_bytes(data)
    (root / "link.md").symlink_to("MEMORY.md")
    sid = snapshot.take("keep")
    write_note("MEMORY.md", "# MEMORY\n- changed")
    write_note("memory/new.md", "# new")
    done = snapshot.restore(sid)
    assert not done.refused
    for rel, data in keep.items():
        assert (root / rel).read_bytes() == data
    assert (root / "link.md").is_symlink() and os.readlink(root / "link.md") == "MEMORY.md"
    assert "changed" not in (root / "MEMORY.md").read_text()
    assert not (root / "memory/new.md").exists()


def test_a_restore_writes_audit_rows_naming_the_snapshot(mem):
    _seed()
    sid = snapshot.take("keep")
    write_note("MEMORY.md", "# MEMORY\n- changed")
    write_note("memory/new.md", "# new")
    done = snapshot.restore(sid, trace_id="t-restore")
    assert done.written == ["MEMORY.md"] and done.deleted == ["memory/new.md"]
    from core.memory.adapters import writes
    writes.ingest_memory_writes(mem)
    rows = mem.execute("SELECT path, actor FROM memory_writes WHERE trace_id = 't-restore'"
                       ).fetchall()
    assert sorted(r[0] for r in rows) == ["MEMORY.md", "memory/new.md"]
    assert {r[1] for r in rows} == {f"owner:restore {sid}"}


def test_a_write_landing_after_the_undo_snapshot_is_refused_never_lost(mem, monkeypatch):
    _seed()
    sid = snapshot.take("keep")
    write_note("MEMORY.md", "# MEMORY\n- changed")
    write_note("memory/people/ann.md", "# Ann\n- changed too")
    real = snapshot.take

    def take_then_write(reason, **kw):
        out = real(reason, **kw)
        write_note("MEMORY.md", "# MEMORY\n- written mid restore")
        return out

    monkeypatch.setattr(snapshot, "take", take_then_write)
    done = snapshot.restore(sid)
    assert list(done.refused) == ["MEMORY.md"]
    assert "written mid restore" in store.resolve("MEMORY.md").read_text()
    assert "changed too" not in store.resolve("memory/people/ann.md").read_text()


def test_plan_names_what_a_restore_would_write_and_delete(mem):
    _seed()
    sid = snapshot.take("keep")
    write_note("MEMORY.md", "# MEMORY\n- changed")
    write_note("memory/new.md", "# new")
    todo = snapshot.plan(sid)
    assert todo.write == ["MEMORY.md"] and todo.delete == ["memory/new.md"]
    assert "changed" in store.resolve("MEMORY.md").read_text()


def _plant(name, body="PLANTED"):
    d = snapshot.snapshots_dir() / name
    (d / "memory").mkdir(parents=True)
    (d / "memory" / "MEMORY.md").write_text(body)
    (d / "meta.json").write_text('{"reason": "before curation", "files": 1}')
    return d


def test_a_future_dated_planted_snapshot_is_refused_and_evicts_nothing(mem, monkeypatch):
    _seed()
    _bound(monkeypatch, 2)
    _plant("20991231T000000Z")
    ids = [snapshot.take(f"n{i}") for i in range(4)]
    assert [s.id for s in snapshot.list_snapshots()] == ids[-2:]
    with pytest.raises(snapshot.SnapshotError):
        snapshot.restore("20991231T000000Z")
    assert "PLANTED" not in store.resolve("MEMORY.md").read_text()


def test_a_symlinked_snapshot_id_is_refused(mem, tmp_path):
    _seed()
    snapshot.take("keep")
    real = _plant("20000101T000000Z")
    link = snapshot.snapshots_dir() / "20000102T000000Z"
    link.symlink_to(real)
    assert "20000102T000000Z" not in [s.id for s in snapshot.list_snapshots()]
    with pytest.raises(snapshot.SnapshotError):
        snapshot.restore("20000102T000000Z")


def test_the_inside_refusal_holds_on_a_case_insensitive_name(mem, monkeypatch):
    _seed()
    upper = store.root().parent / store.root().name.upper()
    if not upper.exists():
        pytest.skip("case-sensitive filesystem: the upper-case name is a different directory")
    inside = upper / "snaps"
    monkeypatch.setenv("OPENASSIST_MEMORY_SNAPSHOT_DIR", str(inside))
    with pytest.raises(snapshot.SnapshotError, match="inside the memory folder"):
        snapshot.take("test")


def test_snapshots_are_invisible_to_the_index_and_search(mem):
    _seed()
    index_mod.reindex(mem)
    hits = len(retrieval.search(mem, "wrenlow"))
    assert hits
    snapshot.take("keep")
    index_mod.reindex(mem, force=True)
    assert len(retrieval.search(mem, "wrenlow")) == hits
    assert not any("snaps" in n.path for n in store.walk())


def _day(*claims):
    lines = "\n".join(f"- {t} — you, chat, {DAY}" for t in claims)
    write_note(folder.daily_path(DAY), f"# {DAY}\n{lines}")


def test_a_curate_pass_snapshots_the_folder_before_it_writes(mem):
    write_note("MEMORY.md", "# MEMORY\n- Old fact — you, chat, 2026-09-01")
    _day("The NAS is called wrenlow")
    model = Scripted({"promote": [{"from": "D1", "claim": "The NAS is called wrenlow.",
                                   "quote": "The NAS is called wrenlow"}], "supersede": []})
    done = curate_mod.curate(mem, trace_id="c1", day=DAY, asker=scripted_asker(model))
    assert done.promoted
    [snap] = snapshot.list_snapshots()
    old = (snapshot.snapshots_dir() / snap.id / "memory" / "MEMORY.md").read_text()
    assert "wrenlow" not in old and "Old fact" in old
    assert "wrenlow" in folder.read(folder.MEMORY_FILE)


def _job_fakes(monkeypatch):
    from core.jobs import builtin
    from core.memory.app import extract as extract_mod
    calls = {"curate": None}

    def fake_extract(conn, *, day, trace_id, **kw):
        write_note(folder.daily_path(day), f"# {day}\n- extracted by the model")
        return extract_mod.Extracted(day=day)

    def fake_curate(conn, **kw):
        calls["curate"] = kw
        return curate_mod.Curated(day=kw["day"])

    monkeypatch.setattr(extract_mod, "extract", fake_extract)
    monkeypatch.setattr(curate_mod, "curate", fake_curate)
    return builtin, calls


def test_the_nightly_pass_snapshots_before_extract_writes_and_only_once(mem, monkeypatch):
    builtin, calls = _job_fakes(monkeypatch)
    write_note("MEMORY.md", "# MEMORY\n- standing")
    builtin._extract_then_curate(mem, "t1", day=DAY, attended=False)
    [snap] = snapshot.list_snapshots()
    assert snap.reason == "nightly"
    assert not (snapshot.snapshots_dir() / snap.id / "memory" / folder.daily_path(DAY)).exists()
    assert store.resolve(folder.daily_path(DAY)).exists()
    assert calls["curate"]["snapshot"] is False


def test_a_failed_snapshot_stops_the_nightly_pass_before_extract(mem, monkeypatch):
    builtin, calls = _job_fakes(monkeypatch)
    write_note("MEMORY.md", "# MEMORY\n- standing")

    def boom(reason, **kw):
        raise snapshot.SnapshotError("disk full")

    monkeypatch.setattr(snapshot, "take", boom)
    with pytest.raises(builtin.Failed, match="disk full"):
        builtin._extract_then_curate(mem, "t1", day=DAY, attended=False)
    assert not store.resolve(folder.daily_path(DAY)).exists() and calls["curate"] is None


def test_a_failed_snapshot_stops_the_pass_before_any_write(mem, monkeypatch):
    _day("The NAS is called wrenlow")
    model = Scripted({"promote": [{"from": "D1", "claim": "The NAS is called wrenlow.",
                                   "quote": "The NAS is called wrenlow"}], "supersede": []})

    def boom(reason):
        raise snapshot.SnapshotError("disk full")

    monkeypatch.setattr(snapshot, "take", boom)
    done = curate_mod.curate(mem, trace_id="c1", day=DAY, asker=scripted_asker(model))
    assert done.failed and "disk full" in done.failed and "snapshot" in done.failed
    assert not model.asked
    assert not store.resolve(folder.MEMORY_FILE).exists()


def test_the_nightly_job_on_a_missing_memory_folder_lands_its_normal_outcome(mem, monkeypatch):
    builtin, calls = _job_fakes(monkeypatch)
    from core.memory.app import extract as extract_mod
    monkeypatch.setattr(extract_mod, "extract", lambda conn, *, day, trace_id, **kw:
                        extract_mod.Extracted(day=day))
    assert not store.root().exists()
    builtin._extract_then_curate(mem, "t1", day=DAY, attended=False)
    assert snapshot.list_snapshots() == [] and calls["curate"]["snapshot"] is False


def test_restoring_the_oldest_snapshot_at_the_bound_keeps_it_and_deletes_nothing_wrongly(
        mem, monkeypatch):
    _seed()
    _bound(monkeypatch, 3)
    oldest = snapshot.take("a")
    write_note("memory/extra.md", "# extra")
    snapshot.take("b")
    snapshot.take("c")
    done = snapshot.restore(oldest)
    assert oldest in [s.id for s in snapshot.list_snapshots()]
    assert not done.refused and done.deleted == ["memory/extra.md"]
    assert "wrenlow" in store.resolve("MEMORY.md").read_text()
    assert store.resolve("memory/people/ann.md").exists()


def test_a_case_only_rename_is_not_deleted_after_being_written(mem):
    _seed()
    write_note("memory/Note.md", "# one")
    sid = snapshot.take("keep")
    root = store.root()
    (root / "memory/Note.md").rename(root / "memory/tmp.md")
    (root / "memory/tmp.md").rename(root / "memory/note.md")
    if not (root / "memory/Note.md").exists():
        pytest.skip("case-sensitive filesystem: the two names are different files")
    snapshot.restore(sid)
    assert "# one" in (root / "memory/Note.md").read_text()


def test_a_restore_never_deletes_memory_md(mem):
    write_note("PERSONA.md", "Be brief.")
    sid = snapshot.take("before the first curate")
    write_note("MEMORY.md", "# MEMORY\n- later")
    todo = snapshot.plan(sid)
    assert todo.delete == [] and todo.keep == ["MEMORY.md"]
    done = snapshot.restore(sid)
    assert done.kept == ["MEMORY.md"] and "later" in store.resolve("MEMORY.md").read_text()


def test_a_prune_leaves_no_half_deleted_snapshot_and_sweeps_stale_dirs(mem, monkeypatch):
    _seed()
    _bound(monkeypatch, 1)
    stale = snapshot.snapshots_dir() / ".pruning-20000101T000000Z"
    (stale / "memory").mkdir(parents=True)
    snapshot.take("a")
    snapshot.take("b")
    assert not stale.exists()
    assert [p.name for p in snapshot.snapshots_dir().iterdir() if p.name.startswith(".")] == []


def test_a_restore_at_bound_one_keeps_its_undo_copy(mem, monkeypatch):
    _seed()
    _bound(monkeypatch, 1)
    sid = snapshot.take("before")
    done = snapshot.restore(sid)
    assert done.undo in [s.id for s in snapshot.list_snapshots()]


def test_before_curate_refuses_a_dangling_memory_link(mem, tmp_path, monkeypatch):
    dangling = tmp_path / "memory"
    dangling.symlink_to(tmp_path / "unmounted-drive")
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(dangling))
    refusal = snapshot.before_curate()
    assert refusal is not None and "dangling link" in refusal
    assert snapshot.list_snapshots() == []


def test_sweep_removes_a_dangling_building_link_instead_of_blocking(mem):
    _seed()
    snapshot.take("first")
    link = snapshot.snapshots_dir() / ".building-20000101T000000Z"
    link.symlink_to("unmounted-target")
    past = time.time() - 4000
    os.utime(link, (past, past), follow_symlinks=False)
    sid = snapshot.take("after the sweep")
    assert not os.path.lexists(link)
    assert sid in [s.id for s in snapshot.list_snapshots()]


def test_sweep_reads_the_shifted_clock_when_a_test_sets_it_ahead_of_real_time(mem, monkeypatch):
    """`OPENASSIST_TEST_CLOCK` can set the clock ahead of real time: the sweep reads the same clock as the link's age (#132)."""
    from tests import doubles

    doubles.shift_wall_clock(monkeypatch, 4 * 3600)
    test_sweep_removes_a_dangling_building_link_instead_of_blocking(mem)


def test_plan_neither_writes_nor_claims_to_keep_a_case_folded_live_file(mem):
    _seed()
    write_note("memory/caf\u00e9.md", "# caf\u00e9")
    sid = snapshot.take("keep")
    nfd = unicodedata.normalize("NFD", "memory/caf\u00e9.md")
    (store.root() / "memory/caf\u00e9.md").rename(store.root() / nfd)
    todo = snapshot.plan(sid)
    assert todo.write == [] and todo.delete == [] and todo.keep == []


@pytest.mark.parametrize("meta", ["not json", '{"files": "abc"}', "[]"])
def test_a_snapshot_with_a_corrupt_meta_is_skipped_not_raised(mem, meta):
    good = snapshot.take("good")
    bad = snapshot.snapshots_dir() / "20000101T000000Z"
    (bad / "memory").mkdir(parents=True)
    (bad / "meta.json").write_text(meta)
    assert [s.id for s in snapshot.list_snapshots()] == [good]


def _case_variant_with_other_bytes(sid):
    nfd = unicodedata.normalize("NFD", "memory/café.md")
    (store.root() / "memory/café.md").rename(store.root() / nfd)
    return nfd


def test_a_renamed_note_with_other_bytes_is_refused_and_left_alone(mem):
    _seed()
    write_note("memory/café.md", "# one")
    write_note("memory/same.md", "# same")
    sid = snapshot.take("keep")
    nfd = _case_variant_with_other_bytes(sid)
    live = store.root() / nfd
    live.write_text("# edited since")
    todo = snapshot.plan(sid)
    assert todo.write == [] and list(todo.refused) == ["memory/café.md"]
    assert nfd in todo.refused["memory/café.md"]
    done = snapshot.restore(sid)
    assert list(done.refused) == ["memory/café.md"] and nfd in done.refused["memory/café.md"]
    assert live.read_text() == "# edited since"
    assert "memory/same.md" not in done.refused


def test_a_renamed_note_with_identical_bytes_is_not_refused(mem):
    _seed()
    write_note("memory/café.md", "# one")
    sid = snapshot.take("keep")
    _case_variant_with_other_bytes(sid)
    assert snapshot.plan(sid).refused == {}
    assert snapshot.restore(sid).refused == {}

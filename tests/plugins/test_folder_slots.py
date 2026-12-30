"""A plugin may declare a folder slot (`many: true` on a declared file) and the owner adds folders to it one at a
time."""

from __future__ import annotations

import dataclasses
import json
from dataclasses import replace

import pytest

from core.plugins.adapters import checked, policystore
from core.plugins.app import pages, postures
from core.plugins.domain import canonical, entryspec, growth, installcard, origin, slots
from core.plugins.domain.settings import Folder, Settings
from core.plugins.domain.workload_spec import Capabilities, FsEntry, FsMode, WorkloadSpec
from core.plugins.ports import SettingsRefused
from core.workload.canonical import canonical as canonical_json
from core.workload.slots import MANY_MAX
from tests.plugins import widgets
from tests.plugins.shipped_store import CLOSURE, tools_of

SLOT = {"path": "/mnt", "mode": "rw", "many": True}


def spec_with(*files: dict) -> WorkloadSpec:
    return WorkloadSpec.from_dict({**widgets.spec_dict(), "capabilities": {"memory": "none", "files": list(files)}})


class Changes:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def record(self, plugin: str, says: str) -> None:
        self.lines.append(says)

    def recent(self, plugin: str, limit: int):
        return ()


@pytest.fixture
def store(tmp_path):
    return policystore.PolicyStore(tmp_path)


def install(store, *files: dict, rows: list[dict] | None = None, tier: str = "medium") -> None:
    spec = WorkloadSpec.from_dict({**widgets.spec_dict(), "tier": tier, "capabilities": {"memory": "none", "files": list(files)}})
    settings = {**widgets.SETTINGS, "files": rows or []}
    held = store.read("widgets")
    store.install(spec, widgets.TOOLS, Settings.from_dict(settings), rev=held.rev if held else None)


def held(store) -> list[tuple[str, str, str | None]]:
    return [(f.path, f.host_dir, f.mode and f.mode.value) for f in store.read("widgets").settings.files]


def test_a_declared_file_without_many_prints_as_it_always_did_so_every_digest_sealed_before_the_key_holds():
    entry = FsEntry.from_dict({"path": "/data", "mode": "ro"})
    assert entry == FsEntry("/data", FsMode.RO) and entry.many is False
    assert entry.to_dict() == {"path": "/data", "mode": "ro"}, "the key is written only when true"
    old = spec_with({"path": "/data", "mode": "ro"})
    assert old.to_dict()["capabilities"] == {"memory": "none", "files": [{"path": "/data", "mode": "ro"}]}
    sealed = canonical.seal(old)
    assert canonical.intact(sealed) and canonical.intact(WorkloadSpec.from_dict(json.loads(canonical_json(sealed.to_dict()))))


def test_a_slot_round_trips_with_the_key_and_has_a_digest_of_its_own():
    entry = FsEntry.from_dict(SLOT)
    assert entry.many is True and entry.to_dict() == SLOT
    plain, slotted = spec_with({"path": "/mnt", "mode": "rw"}), spec_with(SLOT)
    assert WorkloadSpec.from_dict(slotted.to_dict()) == slotted
    assert canonical.seal(plain).identity.digest != canonical.seal(slotted).identity.digest, "taking many folders is not the same acceptance as one"


@pytest.mark.parametrize("many", [False, 1, "true", None])
def test_many_is_written_only_when_true(many):
    with pytest.raises(ValueError, match=r"fs\.many"):
        FsEntry.from_dict({"path": "/mnt", "mode": "rw", "many": many})


@pytest.mark.parametrize(("files", "why"), [
    ([SLOT, {"path": "/other", "mode": "ro", "many": True}], "at most one"),
    ([{"path": "/", "mode": "rw", "many": True}], "plain, absolute and not /"),
    ([{"path": "/mnt/", "mode": "rw", "many": True}], "plain, absolute"),
    ([{"path": "/mnt//x", "mode": "rw", "many": True}], "plain, absolute"),
    ([SLOT, {"path": "/mnt", "mode": "ro"}], "no other path"),
    ([SLOT, {"path": "/mnt/docs", "mode": "ro"}], "no other path"),
    ([{"path": "/a/b", "mode": "rw", "many": True}, {"path": "/a", "mode": "ro"}], "no other path"),
])
def test_a_spec_whose_slot_would_make_a_rows_place_ambiguous_is_not_parsed(files, why):
    with pytest.raises(ValueError, match=why):
        Capabilities.from_dict({"memory": "none", "files": files})


def test_the_name_of_a_folder_is_one_clean_component_made_unique_in_the_slot():
    assert slots.name_for("/home/example/Documents", ()) == "documents"
    assert slots.name_for("/home/example/My Notes!/", ()) == "my-notes"
    assert slots.name_for("/home/example/Café Münz", ()) == "cafe-munz"
    assert slots.name_for("/home/example/文档", ()) == "folder", "nothing is left of a name with no letters or digits we can use"
    assert slots.name_for("/home/example/.hidden", ()) == "hidden"
    assert slots.name_for("/home/example/docs", {"docs"}) == "docs-2"
    assert slots.name_for("/home/example/docs", {"docs", "docs-2"}) == "docs-3"
    long = slots.name_for("/x/" + "a" * 100, ())
    assert long == "a" * 64 and slots.name_for("/x/" + "a" * 100, {long}) == "a" * 62 + "-2"
    for host in ("/a/B c", "/a/..x..", "/a/-", "/a/%2e%2e", "/"):
        assert slots.folder_name("/mnt", "/mnt/" + slots.name_for(host, ())) is not None, host


def test_a_slot_row_is_valid_only_directly_under_the_slot_as_one_clean_name(store):
    install(store, SLOT)
    ok = [{"path": "/mnt/docs", "host_dir": "/home/example/docs"}, {"path": "/mnt/notes.v2_a-b", "host_dir": "/home/example/notes", "mode": "ro"}]
    assert postures.set_files(store, "widgets", ok, changes=Changes()).settings.files == (
        Folder("/mnt/docs", "/home/example/docs", None), Folder("/mnt/notes.v2_a-b", "/home/example/notes", FsMode.RO))
    for path, code in [("/mnt", "slot_itself"), ("/mnt/", "slot_name"), ("/mnt/a/b", "slot_name"), ("/mnt/Docs", "slot_name"),
                       ("/mnt/do cs", "slot_name"), ("/mnt/..", "bad_files"), ("/mnt/" + "a" * 65, "slot_name"), ("/mnt//docs", "slot_name"),
                       ("/elsewhere/docs", "unknown_path"), ("/mnt2", "unknown_path"), ("/mntdocs", "unknown_path")]:
        before = held(store)
        with pytest.raises(postures.Refusal) as caught:
            postures.set_files(store, "widgets", [{"path": path, "host_dir": "/home/example/x"}], changes=Changes())
        assert caught.value.code == code, (path, caught.value)
        assert held(store) == before, "a refused save writes nothing"


def test_a_slot_takes_at_most_the_cap_and_one_more_is_a_conflict_of_state_not_a_bad_request(store):
    install(store, SLOT)
    rows = [{"path": f"/mnt/f{n}", "host_dir": f"/home/example/f{n}"} for n in range(MANY_MAX)]
    assert len(postures.set_files(store, "widgets", rows, changes=Changes()).settings.files) == MANY_MAX
    with pytest.raises(postures.Refusal) as caught:
        postures.set_files(store, "widgets", [*rows, {"path": "/mnt/more", "host_dir": "/home/example/more"}], changes=Changes())
    assert (caught.value.kind, caught.value.code) == ("state", "slot_full") and str(MANY_MAX) in str(caught.value)


def test_a_slot_folder_may_tighten_the_slots_mode_and_never_widen_it(store):
    install(store, {"path": "/mnt", "mode": "ro", "many": True})
    with pytest.raises(postures.Refusal) as caught:
        postures.set_files(store, "widgets", [{"path": "/mnt/docs", "host_dir": "/home/example/docs", "mode": "rw"}], changes=Changes())
    assert caught.value.code == "wider_than_declared" and "/mnt/docs" in str(caught.value)
    assert held(store) == []
    install(store, SLOT)
    saved = postures.set_files(store, "widgets", [{"path": "/mnt/docs", "host_dir": "/home/example/docs", "mode": "ro"}], changes=Changes())
    assert saved.settings.files[0].mode is FsMode.RO


def test_the_store_itself_refuses_a_write_of_a_row_that_breaks_the_slot_whoever_asks_and_still_reads_a_file_that_holds_one(store, tmp_path):
    """`flip` is the one writer every folder passes through: a caller that skips the use case meets the rule."""
    install(store, SLOT)
    plugin = store.read("widgets")
    bad = replace(plugin.settings, files=(Folder("/mnt/a/b", "/home/example/ab", None),))
    with pytest.raises(SettingsRefused, match="not one folder directly under /mnt"):
        store.flip("widgets", bad, rev=plugin.rev)
    over = replace(plugin.settings, files=tuple(Folder(f"/mnt/f{n}", f"/home/example/f{n}", None) for n in range(MANY_MAX + 1)))
    with pytest.raises(SettingsRefused, match=f"at most {MANY_MAX}"):
        store.flip("widgets", over, rev=plugin.rev)
    elsewhere = replace(plugin.settings, files=(Folder("/mnt", "/home/example/old", None),))
    with pytest.raises(SettingsRefused, match="not a folder itself"):
        store.flip("widgets", elsewhere, rev=plugin.rev)
    # a file the console did not write: sealed by hand, read whole
    folder = tmp_path / "widgets"
    body, _ = policystore.unseal(folder / "settings.json")
    body["files"] = [{"path": "/mnt/a/b", "host_dir": "/home/example/ab"}]
    (folder / "settings.json").write_text(policystore.seal(body)[0], encoding="utf-8")
    assert store.read("widgets").settings.files == (Folder("/mnt/a/b", "/home/example/ab", None),)


def test_a_high_tier_keeps_a_slots_folders_read_only(store):
    install(store, SLOT, tier="high")
    with pytest.raises(postures.Refusal, match="read-only") as caught:
        postures.set_files(store, "widgets", [{"path": "/mnt/docs", "host_dir": "/home/example/docs", "mode": "rw"}], changes=Changes())
    assert caught.value.code == "folder_refused"
    saved = postures.set_files(store, "widgets", [{"path": "/mnt/docs", "host_dir": "/home/example/docs"}], changes=Changes())
    assert saved.settings.files[0].mode is FsMode.RO, "a high tier writes the absent mode as ro"


def test_adding_a_folder_appends_one_row_under_the_slot_named_from_its_last_part_and_keeps_every_other_row(store):
    install(store, SLOT, rows=[{"path": "/mnt/docs", "host_dir": "/home/example/docs", "mode": "ro"}])
    plugin = postures.add_folder(store, "widgets", "/home/example/Documents", None, changes=Changes())
    assert held(store) == [("/mnt/docs", "/home/example/docs", "ro"), ("/mnt/documents", "/home/example/Documents", None)]
    assert plugin.settings.files[1].path == "/mnt/documents"
    postures.add_folder(store, "widgets", "/home/other/docs", "ro", changes=Changes())
    assert ("/mnt/docs-2", "/home/other/docs", "ro") in held(store), "a name that is taken takes -2"
    postures.add_folder(store, "widgets", "/home/third/docs", "rw", changes=Changes())
    assert ("/mnt/docs-3", "/home/third/docs", "rw") in held(store)


def test_a_folder_the_slot_already_holds_is_not_added_twice(store):
    install(store, SLOT, rows=[{"path": "/mnt/docs", "host_dir": "/home/example/docs"}])
    with pytest.raises(postures.Refusal) as caught:
        postures.add_folder(store, "widgets", "/home/example/docs", None, changes=Changes())
    assert (caught.value.kind, caught.value.code) == ("state", "already_added")
    assert len(held(store)) == 1


def test_a_full_slot_takes_no_more_until_one_is_taken_back(store):
    install(store, SLOT, rows=[{"path": f"/mnt/f{n}", "host_dir": f"/home/example/f{n}"} for n in range(MANY_MAX)])
    with pytest.raises(postures.Refusal) as caught:
        postures.add_folder(store, "widgets", "/home/example/ninth", None, changes=Changes())
    assert (caught.value.kind, caught.value.code) == ("state", "slot_full") and "at most 8" in str(caught.value)
    postures.remove_folder(store, "widgets", "/mnt/f3", changes=Changes())
    assert postures.add_folder(store, "widgets", "/home/example/ninth", None, changes=Changes()).settings.files[-1].path.startswith("/mnt/")


def test_a_plugin_without_a_slot_is_told_to_update_and_nothing_is_written(store):
    install(store, {"path": "/data", "mode": "rw"}, rows=[{"path": "/data", "host_dir": "/home/example/docs"}])
    before = held(store)
    for call in (lambda: postures.add_folder(store, "widgets", "/home/example/more", None, changes=Changes()),
                 lambda: postures.remove_folder(store, "widgets", "/data", changes=Changes())):
        with pytest.raises(postures.Refusal) as caught:
            call()
        assert (caught.value.kind, caught.value.code) == ("state", "no_folder_slot") and "Update it" in str(caught.value)
    assert held(store) == before


def test_adding_goes_through_the_same_rules_as_a_save_the_mode_the_ceiling_the_tier(store):
    install(store, {"path": "/mnt", "mode": "ro", "many": True})
    with pytest.raises(postures.Refusal) as caught:
        postures.add_folder(store, "widgets", "/home/example/docs", "rw", changes=Changes())
    assert caught.value.code == "wider_than_declared"
    with pytest.raises(postures.Refusal) as caught:
        postures.add_folder(store, "widgets", "/home/example/docs", "wide", changes=Changes())
    assert caught.value.code == "bad_mode"
    with pytest.raises(postures.Refusal) as caught:
        postures.add_folder(store, "widgets", "relative/dir", None, changes=Changes())
    assert caught.value.code == "bad_files"
    with pytest.raises(postures.Refusal) as caught:
        postures.add_folder(store, "widgets", 7, None, changes=Changes())
    assert caught.value.code == "bad_files"
    assert held(store) == []


def test_taking_a_folder_back_removes_that_row_alone_and_only_a_slot_folder_can_be_taken(store):
    install(store, SLOT, rows=[{"path": "/mnt/a", "host_dir": "/home/example/a"}, {"path": "/mnt/b", "host_dir": "/home/example/b", "mode": "ro"}])
    postures.remove_folder(store, "widgets", "/mnt/a", changes=Changes())
    assert held(store) == [("/mnt/b", "/home/example/b", "ro")]
    for path in ("/mnt/a", "/mnt", "/mnt/b/c", "/etc", None, 7):
        with pytest.raises(postures.Refusal) as caught:
            postures.remove_folder(store, "widgets", path, changes=Changes())
        assert (caught.value.kind, caught.value.code) == ("missing", "no_such_folder"), path
    assert held(store) == [("/mnt/b", "/home/example/b", "ro")]


def test_a_slot_beside_a_single_path_leaves_the_single_folder_alone(store):
    install(store, SLOT, {"path": "/notes", "mode": "ro"}, rows=[{"path": "/notes", "host_dir": "/home/example/notes"}])
    postures.add_folder(store, "widgets", "/home/example/docs", None, changes=Changes())
    assert held(store) == [("/mnt/docs", "/home/example/docs", None), ("/notes", "/home/example/notes", None)]
    postures.remove_folder(store, "widgets", "/mnt/docs", changes=Changes())
    assert held(store) == [("/notes", "/home/example/notes", None)]
    with pytest.raises(postures.Refusal) as caught:
        postures.remove_folder(store, "widgets", "/notes", changes=Changes())
    assert caught.value.code == "no_such_folder", "the single folder is changed on the connector's page, not taken back like a slot's"


def test_the_page_lists_a_slot_with_the_folders_in_it_and_says_it_can_take_more(store):
    install(store, SLOT, {"path": "/notes", "mode": "ro"},
            rows=[{"path": "/mnt/b", "host_dir": "/home/example/b", "mode": "ro"}, {"path": "/mnt/a", "host_dir": "/home/example/a"}])
    plugin = store.read("widgets")
    assert pages.folders(plugin.spec, plugin) == [
        {"path": "/mnt", "mode": "rw", "ceiling": "rw", "host_dir": None, "many": True, "max": MANY_MAX},
        {"path": "/mnt/a", "mode": "rw", "ceiling": "rw", "host_dir": "/home/example/a", "slot": "/mnt"},
        {"path": "/mnt/b", "mode": "ro", "ceiling": "rw", "host_dir": "/home/example/b", "slot": "/mnt"},
        {"path": "/notes", "mode": "ro", "ceiling": "ro", "host_dir": None}]


def test_a_row_that_is_not_one_clean_folder_of_the_slot_is_not_listed_as_one(store, tmp_path):
    install(store, SLOT)
    plugin = store.read("widgets")
    odd = replace(plugin, settings=replace(plugin.settings, files=(Folder("/mnt/a/b", "/home/example/ab", None), Folder("/mnt", "/home/example/old", None))))
    assert pages.folders(odd.spec, odd) == [{"path": "/mnt", "mode": "rw", "ceiling": "rw", "host_dir": None, "many": True, "max": MANY_MAX}]


def test_a_single_path_is_listed_exactly_as_before(store):
    install(store, {"path": "/data", "mode": "rw"}, rows=[{"path": "/data", "host_dir": "/home/example/docs", "mode": "ro"}])
    plugin = store.read("widgets")
    assert pages.folders(plugin.spec, plugin) == [{"path": "/data", "mode": "ro", "ceiling": "rw", "host_dir": "/home/example/docs"}]


def test_a_plugin_installed_before_the_slot_is_sent_to_update_for_it_and_one_that_has_it_is_not():
    listed = checked.load()
    entry = listed["filesystem"]
    proposed, _ = entryspec.propose(entry.entry, entry.source_digest, tools_of("mcp-filesystem-1.0.2"), CLOSURE, entry.entry.tier, origin.of("checked:filesystem"))
    assert slots.slot(proposed.capabilities.files) is not None
    assert pages.slot_on_offer(listed, "filesystem", proposed) is False, "it has the slot, and the pin is the list's"
    older = replace(proposed, capabilities=Capabilities(files=(FsEntry("/mnt", FsMode.RW),)), pins=replace(proposed.pins, manifest="00" * 32))
    assert pages.slot_on_offer(listed, "filesystem", older) is True
    assert pages.slot_on_offer(listed, "filesystem", replace(older, pins=replace(older.pins, manifest=entry.source_digest))) is False, "no update is on offer"
    assert pages.slot_on_offer(listed, "filesystem", replace(older, origin="registry:io.example/filesystem")) is False, "the list's word is not claimed for another source"
    assert pages.slot_on_offer({}, "filesystem", older) is False


def test_the_card_says_what_a_slot_lets_the_plugin_do_and_the_single_folder_wording_is_as_it_was():
    single = spec_with({"path": "/data", "mode": "ro"})
    many = spec_with(SLOT)
    both = spec_with(SLOT, {"path": "/notes", "mode": "ro"})
    directions = dict(single.directions)
    assert "read the folder you pick, shown to it as /data" in installcard.can(single, directions)
    assert "touch your files outside the folder you pick" in installcard.cant(single)
    assert installcard.can(many, directions)[-3] == ("read and write every file in each folder you add, up to 8 folders (none until you add one), "
                                                     "shown to it under /mnt")
    assert "touch your files outside the folders you add" in installcard.cant(many)
    assert "touch your files outside the folders you pick or add" in installcard.cant(both)
    assert "read the folder you pick, shown to it as /notes" in installcard.can(both, directions)
    ro = spec_with({"path": "/mnt", "mode": "ro", "many": True})
    assert any(line.startswith("read every file in each folder you add, up to 8 folders") for line in installcard.can(ro, directions))


def test_the_cards_text_names_a_slot_and_its_cap_in_the_files_line():
    card = {"name": "widgets", "version": "1.0", "source": "checked:widgets", "tier": "low", "tier_reason": "r", "inferred": [], "can": [], "cant": [],
            "tools": [], "secrets": [], "files": [{"path": "/mnt", "mode": "rw", "host_dir": None, "many": True}, {"path": "/n", "mode": "ro", "host_dir": None}],
            "spec_digest": "ab" * 32}
    assert "Files: /mnt (rw, up to 8 folders you add), /n (ro)" in installcard.text(card)


def test_an_update_that_makes_a_path_a_slot_says_so_and_carries_the_owners_one_folder_as_the_first_in_it():
    before = spec_with({"path": "/mnt", "mode": "rw"})
    after = spec_with(SLOT)
    assert growth.grown(before, after) == ("read and write every file in each of up to 8 folders you add, shown to it under /mnt",)
    assert growth.grown(after, after) == () and growth.grown(after, before) == (), "a slot kept, or given up, is no growth"
    settings = Settings.from_dict({**widgets.SETTINGS, "files": [{"path": "/mnt", "host_dir": "/home/example/Documents", "mode": "ro"}]})
    kept = growth.carried(before, settings, after, ())
    assert kept.files == (Folder("/mnt/documents", "/home/example/Documents", FsMode.RO),)


def test_an_update_keeps_a_slots_folders_cuts_them_to_a_narrower_ceiling_and_drops_the_ones_of_a_slot_given_up():
    after = spec_with({"path": "/mnt", "mode": "ro", "many": True})
    settings = Settings.from_dict({**widgets.SETTINGS, "files": [{"path": "/mnt/a", "host_dir": "/home/example/a", "mode": "rw"},
                                                                  {"path": "/mnt/b", "host_dir": "/home/example/b"}]})
    assert growth.carried(spec_with(SLOT), settings, after, ()).files == (
        Folder("/mnt/a", "/home/example/a", FsMode.RO), Folder("/mnt/b", "/home/example/b", None))
    gone = spec_with({"path": "/data", "mode": "rw"})
    assert growth.carried(spec_with(SLOT), settings, gone, ()).files == ()


def test_the_single_folder_of_an_older_install_is_the_first_of_the_slot_and_cannot_take_a_name_a_folder_already_has():
    after = spec_with(SLOT)
    settings = Settings.from_dict({**widgets.SETTINGS, "files": [{"path": "/mnt", "host_dir": "/home/other/docs"},
                                                                  {"path": "/mnt/docs", "host_dir": "/home/example/docs"}]})
    kept = growth.carried(spec_with({"path": "/mnt", "mode": "rw"}), settings, after, ())
    assert sorted((f.path, f.host_dir) for f in kept.files) == [("/mnt/docs", "/home/example/docs"), ("/mnt/docs-2", "/home/other/docs")]


def test_the_spec_an_update_writes_for_the_slot_installs_with_the_carried_folder_and_not_with_a_row_at_the_slot_itself(store):
    install(store, {"path": "/mnt", "mode": "rw"}, rows=[{"path": "/mnt", "host_dir": "/home/example/Documents"}])
    old = store.read("widgets")
    new = spec_with(SLOT)
    carried = dataclasses.replace(growth.carried(old.spec, old.settings, new, ()), tools=old.settings.tools)
    store.install(new, widgets.TOOLS, carried, rev=old.rev)
    assert held(store) == [("/mnt/documents", "/home/example/Documents", None)]
    with pytest.raises(SettingsRefused):
        store.install(new, widgets.TOOLS, old.settings, rev=store.read("widgets").rev)


def test_the_dataclass_replace_of_a_slot_entry_keeps_it_a_slot():
    entry = FsEntry("/mnt", FsMode.RW, many=True)
    assert dataclasses.replace(entry, mode=FsMode.RO).many is True

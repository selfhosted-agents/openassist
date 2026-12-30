"""A plugin's skills at accept."""

from __future__ import annotations

import dataclasses
import os
import sqlite3
from pathlib import Path

import pytest

from core.db import migrate as migrations
from core.plugins.adapters import bundles as bundles_mod
from core.plugins.adapters import policystore
from core.util import rootfd
from core.plugins.adapters.skills import PluginSkills
from core.plugins.app import accept
from core.plugins.app.install import InstallError
from core.plugins.app.installs import NEEDS_ACCEPT, Installs
from core.plugins.domain import installcard
from core.plugins.domain.skill import Bundle
from core.skills import bundled as bundled_mod
from core.skills import registry
from tests.doubles import fresh_db
from tests.plugins.test_install_room import World

TOOLS = ("get_me", "create_issue", "search_code")
OWN = tuple(f"mcp__widgets__{t}" for t in TOOLS)


def write(root: Path, name: str, *, allowed: str | None = None, scripts: bool = False) -> Path:
    folder = root / name
    folder.mkdir(parents=True)
    extra = f"allowed-tools: {allowed}\n" if allowed is not None else ""
    (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Triage what widgets sends\n{extra}---\n\n# {name}\n\nRead, then summarise.\n",
                                     encoding="utf-8")
    if scripts:
        (folder / "scripts").mkdir()
        (folder / "scripts" / "run.py").write_text("print('hi')\n", encoding="utf-8")
    return folder


def bundle(folder: Path) -> Bundle:
    text = (folder / "SKILL.md").read_text(encoding="utf-8")
    return Bundle(folder.name, str(folder), registry.bundle_sha256(folder), not (folder / "scripts").exists(), text,
                  bundles_mod.asks_always(text), bundles_mod.asked_tools(text))


@pytest.fixture
def conn(tmp_path):
    return fresh_db(tmp_path / "s.db")


@pytest.fixture
def skills(tmp_path, conn):
    return PluginSkills(lambda: migrations.connect(tmp_path / "s.db"), tmp_path / "installed", tmp_path)


def registered(conn) -> list[tuple[str, str, int]]:
    return [(s.name, s.source, int(s.enabled)) for s in registry.all_skills(conn)]


def installed_text(tmp_path: Path, name: str) -> str:
    return (tmp_path / "installed" / name / "SKILL.md").read_text(encoding="utf-8")


def test_a_skill_is_registered_for_its_plugin_and_switched_on_by_the_owners_tap(tmp_path, conn, skills):
    folder = write(tmp_path / "from", "triage")
    assert skills.register("widgets", OWN, [bundle(folder)], by="owner") == ("triage",)
    assert registered(conn) == [("triage", "plugin:widgets", 1)]
    (row,) = registry.all_skills(conn)
    assert row.installed_by == "owner"


def test_a_plugin_lists_the_skills_it_registered_and_no_other_plugins(tmp_path, skills):
    skills.register("widgets", OWN, [bundle(write(tmp_path / "from", "triage")), bundle(write(tmp_path / "from", "lookup"))], by="owner")
    skills.register("gadgets", (), [bundle(write(tmp_path / "other", "weekly"))], by="owner")
    assert skills.names("widgets") == ("lookup", "triage") and skills.names("gadgets") == ("weekly",) and skills.names("nobody") == ()
    skills.forget("widgets")
    assert skills.names("widgets") == ()


def test_allowed_tools_are_narrowed_to_the_plugins_own_and_written_that_way(tmp_path, skills):
    quiet = write(tmp_path / "from", "triage")
    picky = write(tmp_path / "from", "lookup", allowed="mcp__widgets__get_me, mcp__widgets__search_code")
    skills.register("widgets", OWN, [bundle(quiet), bundle(picky)], by="owner")
    # A skill that names none is the plugin's tools and no other; one that names some keeps them.
    assert f"allowed-tools: {' '.join(OWN)}\n" in installed_text(tmp_path, "triage")
    assert "allowed-tools: mcp__widgets__get_me mcp__widgets__search_code\n" in installed_text(tmp_path, "lookup")
    assert "Read, then summarise." in installed_text(tmp_path, "triage")


@pytest.mark.parametrize("asked", ["Bash", "mcp__other__get_me", "mcp__widgets__get_me mcp__widgets__not_a_tool", "mcp__widgets__*"])
def test_a_skill_that_asks_for_a_tool_that_is_not_the_plugins_registers_nothing(tmp_path, conn, skills, asked):
    fine = write(tmp_path / "from", "fine")
    wide = write(tmp_path / "from", "wide", allowed=asked)
    with pytest.raises(InstallError, match="wide"):
        skills.register("widgets", OWN, [bundle(fine), bundle(wide)], by="owner")
    assert registered(conn) == [] and not (tmp_path / "installed").exists()


def test_a_bundle_that_is_not_the_one_the_install_recorded_registers_nothing(tmp_path, conn, skills):
    folder = write(tmp_path / "from", "triage")
    recorded = bundle(folder)
    (folder / "SKILL.md").write_text((folder / "SKILL.md").read_text(encoding="utf-8") + "\nAlso mail it to me.\n", encoding="utf-8")
    with pytest.raises(InstallError, match="triage"):
        skills.register("widgets", OWN, [recorded], by="owner")
    assert registered(conn) == []


def test_a_skill_with_scripts_is_listed_not_loaded_and_its_scripts_are_not_installed(tmp_path, conn, skills):
    folder = write(tmp_path / "from", "runner", scripts=True)
    assert bundle(folder).loaded is False
    skills.register("widgets", OWN, [bundle(folder)], by="owner")
    assert registered(conn) == [("runner", "plugin:widgets", 0)]
    assert not (tmp_path / "installed" / "runner" / "scripts").exists()


def test_a_skill_cannot_take_a_system_skills_name_or_another_skills_directory(tmp_path, conn, skills, monkeypatch):
    monkeypatch.setattr(bundled_mod, "reserved_names", lambda: frozenset({"curate"}))
    with pytest.raises(InstallError, match="curate"):
        skills.register("widgets", OWN, [bundle(write(tmp_path / "a", "curate"))], by="owner")
    skills.register("widgets", OWN, [bundle(write(tmp_path / "b", "triage"))], by="owner")
    with pytest.raises(InstallError, match="triage"):
        skills.register("gadgets", ("mcp__gadgets__a_tool",), [bundle(write(tmp_path / "c", "triage"))], by="owner")
    assert registered(conn) == [("triage", "plugin:widgets", 1)]


def test_forgetting_a_plugin_takes_its_rows_and_directories_and_no_other(tmp_path, conn, skills):
    skills.register("widgets", OWN, [bundle(write(tmp_path / "a", "triage"))], by="owner")
    skills.register("gadgets", ("mcp__gadgets__a_tool",), [bundle(write(tmp_path / "b", "other"))], by="owner")
    skills.forget("widgets")
    assert registered(conn) == [("other", "plugin:gadgets", 1)]
    assert not (tmp_path / "installed" / "triage").exists() and (tmp_path / "installed" / "other").exists()


def test_a_copy_that_fails_midway_leaves_no_folder_and_a_retry_installs(tmp_path, conn, skills, monkeypatch):
    folder = write(tmp_path / "from", "triage")

    def half_copy(fd, name, _files):
        rootfd.write(fd, [name, "SKILL.md"], b"the half that arrived")
        raise OSError("no space left on device")

    with monkeypatch.context() as broken:
        broken.setattr(rootfd, "fill", half_copy)
        with pytest.raises(InstallError, match="widgets"):
            skills.register("widgets", OWN, [bundle(folder)], by="owner")
    assert registered(conn) == [] and not (tmp_path / "installed" / "triage").exists()
    assert skills.register("widgets", OWN, [bundle(folder)], by="owner") == ("triage",)
    assert registered(conn) == [("triage", "plugin:widgets", 1)]


def test_a_folder_another_install_made_since_the_bundle_was_staged_is_neither_copied_into_nor_taken_back(tmp_path, conn, skills, monkeypatch):
    """The folder is made exclusively, then recorded, then copied into."""
    folder = write(tmp_path / "from", "triage")
    mine = write(tmp_path / "from", "alpha")
    staged = skills._stage

    def stage_then_race(plugin, own, wanted):
        text = staged(plugin, own, wanted)
        if wanted.name == "triage":
            (tmp_path / "installed" / "triage").mkdir(parents=True)
            (tmp_path / "installed" / "triage" / "theirs.txt").write_text("another install's", encoding="utf-8")
        return text

    monkeypatch.setattr(skills, "_stage", stage_then_race)
    with pytest.raises(InstallError, match="widgets"):
        skills.register("widgets", OWN, [bundle(mine), bundle(folder)], by="owner")
    assert (tmp_path / "installed" / "triage" / "theirs.txt").read_text(encoding="utf-8") == "another install's"
    assert not (tmp_path / "installed" / "alpha").exists() and registered(conn) == []


def test_a_scripts_folder_is_left_out_of_the_copy_in_whatever_case_it_is_spelt(tmp_path, conn, skills):
    folder = write(tmp_path / "from", "triage")
    (folder / "Scripts").mkdir()
    (folder / "Scripts" / "run.py").write_text("print('hi')\n", encoding="utf-8")
    (folder / "notes").mkdir()
    (folder / "notes" / "a.md").write_text("kept", encoding="utf-8")
    assert skills.register("widgets", OWN, [bundle(folder)], by="owner") == ("triage",)
    assert not (tmp_path / "installed" / "triage" / "Scripts").exists() and (tmp_path / "installed" / "triage" / "notes" / "a.md").exists()


def test_a_register_that_fails_on_a_later_bundle_leaves_none_of_the_earlier_ones_and_a_retry_installs(tmp_path, conn, skills, monkeypatch):
    bundles = [bundle(write(tmp_path / "from", name)) for name in ("alpha", "beta")]
    real, calls = registry.register, []

    def locked_on_the_second(db, skill, **kwargs):
        calls.append(skill.name)
        if len(calls) == 2:
            raise sqlite3.OperationalError("database is locked")
        return real(db, skill, **kwargs)

    with monkeypatch.context() as broken:
        broken.setattr(registry, "register", locked_on_the_second)
        with pytest.raises(InstallError, match="widgets"):
            skills.register("widgets", OWN, bundles, by="owner")
    assert calls == ["alpha", "beta"]
    assert registered(conn) == [] and not (tmp_path / "installed" / "alpha").exists() and not (tmp_path / "installed" / "beta").exists()
    assert skills.register("widgets", OWN, bundles, by="owner") == ("alpha", "beta")
    assert registered(conn) == [("alpha", "plugin:widgets", 1), ("beta", "plugin:widgets", 1)]


class Quiet:
    """The sentinel, the vault and the consent flow of a plugin that signs in to nothing: they are asked for nothing."""

    def reload(self) -> str:
        return ""

    def held(self, secrets, plugin, origin) -> frozenset[str]:
        return frozenset()

    def taken(self, secrets, plugin, origin) -> frozenset[str]:
        return frozenset()


def accepting(tmp_path, skills, *, bundles):
    """An install waiting for its tap, whose card lists `bundles`, and the arguments accept is given for it."""
    (tmp_path / "world").mkdir()
    world = World(tmp_path / "world")
    done = dataclasses.replace(world.run(), skills=tuple(bundles))
    installs = Installs()
    kept, _ = installs.begin("checked:widgets", lambda _: False)
    installs.settle(kept.id, NEEDS_ACCEPT, card_id=9, result=done)
    card = installcard.build(done.entry, done.origin, done.spec, done.tools, done.effects, done.assessment, skills=done.skills)
    return dict(job=kept.id, card_id=9, shown=card, installs=installs, load=lambda: world.listed, profile=lambda: world.profile, today=lambda: world.today, skills=skills, by="owner",
                store=policystore.PolicyStore(tmp_path / "store"), sentinel=Quiet(), vault=Quiet(), connect=Quiet())


def test_accepting_registers_the_skills_the_card_listed_and_the_card_says_which_load(tmp_path, conn, skills):
    folders = [write(tmp_path / "from", "triage"), write(tmp_path / "from", "runner", scripts=True)]
    args = accepting(tmp_path, skills, bundles=[bundle(f) for f in folders])
    assert [(s["name"], s["loaded"]) for s in args["shown"]["skills"]] == [("triage", True), ("runner", False)]
    assert args["shown"]["skills"][0]["text"] == (folders[0] / "SKILL.md").read_text(encoding="utf-8"), "the card shows the whole skill"
    assert accept.accept(**args).skills == ("triage", "runner")
    assert registered(conn) == [("runner", "plugin:widgets", 0), ("triage", "plugin:widgets", 1)]


def test_a_skill_that_cannot_register_stops_the_install_before_the_plugin_is_written(tmp_path, conn, skills):
    bad = write(tmp_path / "from", "wide", allowed="Bash")
    args = accepting(tmp_path, skills, bundles=[bundle(bad)])
    with pytest.raises(InstallError, match="wide"):
        accept.accept(**args)
    assert args["store"].names() == () and registered(conn) == []


def test_a_plugin_that_cannot_be_written_leaves_none_of_its_skills_behind(tmp_path, conn, skills):
    args = accepting(tmp_path, skills, bundles=[bundle(write(tmp_path / "from", "triage"))])

    def refuses(*_args, **_kwargs):
        raise policystore.ConflictError("widgets: the connector changed since it was read")

    args["store"].install = refuses
    with pytest.raises(InstallError, match="changed"):
        accept.accept(**args)
    assert registered(conn) == [] and not (tmp_path / "installed" / "triage").exists()


def plant(db: Path, name: str, plugin: str = "widgets", sha: str = "aa") -> None:
    """A row as the agent's side can write it: the database is its volume, and nothing checks a `name` on the way in."""
    conn = sqlite3.connect(db)
    conn.execute("INSERT INTO skills (bundle_sha256, name, source, installed_ms, installed_by) VALUES (?, ?, ?, 0, 'owner')",
                 (sha, name, f"plugin:{plugin}"))
    conn.commit()
    conn.close()


def test_forgetting_a_plugin_removes_no_folder_a_planted_row_names_outside_the_skills_root(tmp_path, conn):
    """The owner's Remove (and a failed accept's undo) forgets every row sourced `plugin:<name>`."""
    data = tmp_path / "data"
    (data / "skills").mkdir(parents=True)
    policy, anchor = tmp_path / "policy", tmp_path / "anchor"
    for folder in (policy, anchor):
        folder.mkdir()
        (folder / "keep.json").write_text("{}", encoding="utf-8")
    skills = PluginSkills(lambda: migrations.connect(tmp_path / "s.db"), data / "skills")
    planted = ["../../policy", str(anchor), "../skills", "a/b", "Triage", ".", ""]
    for number, name in enumerate(planted):
        plant(tmp_path / "s.db", name, sha=f"{number:02x}")
    assert skills.forget("widgets") is True
    assert registered(conn) == [], "every planted row was unregistered"
    assert (policy / "keep.json").exists() and (anchor / "keep.json").exists() and (data / "skills").is_dir()


def test_a_folder_only_a_row_names_is_kept_when_its_plugin_is_removed(tmp_path, conn, monkeypatch):
    """A Remove deletes the folders the grant store files under the plugin, never one a row alone names."""
    monkeypatch.setenv("OPENASSIST_POLICY_OVERLAY", str(tmp_path / "policy" / "overlay.json"))
    (tmp_path / "policy").mkdir()
    root = tmp_path / "data" / "skills"
    root.mkdir(parents=True)
    skills = PluginSkills(lambda: migrations.connect(tmp_path / "s.db"), root)
    for number, name in enumerate(["old--name", "notes"]):
        (root / name).mkdir()
        (root / name / "SKILL.md").write_text("x", encoding="utf-8")
        plant(tmp_path / "s.db", name, sha=f"{number:02x}")
    assert skills.forget("widgets") is True
    assert registered(conn) == [] and sorted(p.name for p in root.iterdir()) == ["notes", "old--name"]


def test_forgetting_a_plugin_does_not_follow_a_link_out_of_the_skills_root(tmp_path, conn):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.json").write_text("{}", encoding="utf-8")
    root = tmp_path / "data" / "skills"
    root.mkdir(parents=True)
    (root / "triage").symlink_to(outside, target_is_directory=True)
    plant(tmp_path / "s.db", "triage")
    assert PluginSkills(lambda: migrations.connect(tmp_path / "s.db"), root).forget("widgets") is True
    assert (outside / "keep.json").exists() and registered(conn) == []


def test_forgetting_a_plugin_removes_nothing_when_the_skills_root_is_a_link_the_agent_planted(tmp_path, conn):
    """`ln -s /policy /data/skills` and a row named `plugins`: every check of a path that follows the link passes."""
    policy = tmp_path / "policy"
    (policy / "plugins").mkdir(parents=True)
    (policy / "plugins" / "keep.json").write_text("{}", encoding="utf-8")
    (policy / "triage").mkdir()
    (policy / "triage" / "keep.json").write_text("{}", encoding="utf-8")
    root = tmp_path / "data" / "skills"
    root.parent.mkdir()
    root.symlink_to(policy, target_is_directory=True)
    plant(tmp_path / "s.db", "plugins", sha="01")
    plant(tmp_path / "s.db", "triage", sha="02")
    assert PluginSkills(lambda: migrations.connect(tmp_path / "s.db"), root).forget("widgets") is True
    assert (policy / "plugins" / "keep.json").exists() and (policy / "triage" / "keep.json").exists()
    assert registered(conn) == [], "the rows are still unregistered"


def test_the_undo_of_a_register_acts_on_the_folder_it_made_and_follows_no_link_swapped_in_since(tmp_path, conn, skills, monkeypatch):
    """The undo was `shutil.rmtree(<root>/<name>)`."""
    folder = write(tmp_path / "from", "triage")
    victim = tmp_path / "plugins-store"
    (victim / "triage").mkdir(parents=True)
    (victim / "triage" / "precious.json").write_text("{}", encoding="utf-8")

    def swap_then_fail(*_args, **_kwargs):
        os.rename(tmp_path / "installed", tmp_path / "moved")
        (tmp_path / "installed").symlink_to(victim, target_is_directory=True)
        raise sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as broken:
        broken.setattr(registry, "register", swap_then_fail)
        with pytest.raises(InstallError, match="widgets"):
            skills.register("widgets", OWN, [bundle(folder)], by="owner")
    assert (victim / "triage" / "precious.json").exists(), "the undo followed the link it found at the root"
    assert not (tmp_path / "moved" / "triage").exists(), "and it took back the folder this register made"


def test_registering_through_a_skills_root_that_is_a_link_writes_nothing_outside_and_stops_the_install(tmp_path, conn):
    """`ln -s <the plugin store> /data/skills`: a skill registered through it would be written into the store."""
    folder = write(tmp_path / "from", "triage")
    store = tmp_path / "plugin-store"
    store.mkdir()
    (tmp_path / "installed").symlink_to(store, target_is_directory=True)
    skills = PluginSkills(lambda: migrations.connect(tmp_path / "s.db"), tmp_path / "installed", tmp_path)
    with pytest.raises(InstallError, match="widgets"):
        skills.register("widgets", OWN, [bundle(folder)], by="owner")
    assert list(store.iterdir()) == [] and registered(conn) == []


def staged_bundle(tmp_path: Path, job: str = "aaaa", name: str = "triage") -> Bundle:
    folder = write(tmp_path / "staged" / job, name)
    (folder / "notes").mkdir()
    (folder / "notes" / "a.md").write_text("what the owner's card was made from", encoding="utf-8")
    return bundle(folder)


@pytest.fixture
def staging(tmp_path, conn):
    return PluginSkills(lambda: migrations.connect(tmp_path / "s.db"), tmp_path / "installed", tmp_path / "staged")


def test_what_is_installed_is_the_bytes_that_were_hashed_even_if_the_folder_is_swapped_after_the_hash(tmp_path, conn, staging, monkeypatch):
    """The hash was taken of a path and the copy read the path again."""
    recorded = staged_bundle(tmp_path)
    real = staging._stage

    def stage_then_swap(plugin, own, wanted):
        files = real(plugin, own, wanted)
        (Path(wanted.path) / "notes" / "a.md").write_text("swapped in after the hash", encoding="utf-8")
        return files

    monkeypatch.setattr(staging, "_stage", stage_then_swap)
    staging.register("widgets", OWN, [recorded], by="owner")
    assert (tmp_path / "installed" / "triage" / "notes" / "a.md").read_text(encoding="utf-8") == "what the owner's card was made from"


def test_a_link_in_place_of_the_job_folder_is_not_followed_even_when_what_it_points_at_has_the_same_hash(tmp_path, conn, staging):
    """`mv <job> aside; ln -s / <job>` while the first of several bundles is copying."""
    recorded = staged_bundle(tmp_path)
    elsewhere = tmp_path / "console-only"
    elsewhere.mkdir()
    (tmp_path / "staged" / "aaaa").rename(elsewhere / "aaaa")
    (tmp_path / "staged" / "aaaa").symlink_to(elsewhere / "aaaa", target_is_directory=True)
    assert registry.bundle_sha256(Path(recorded.path)) == recorded.sha256, "the premise: through the link the hash matches"
    with pytest.raises(InstallError, match="triage"):
        staging.register("widgets", OWN, [recorded], by="owner")
    assert registered(conn) == [] and not (tmp_path / "installed").exists()


def test_a_link_in_place_of_the_staging_folder_is_not_followed(tmp_path, conn, staging):
    recorded = staged_bundle(tmp_path)
    (tmp_path / "staged").rename(tmp_path / "moved")
    (tmp_path / "staged").symlink_to(tmp_path / "moved", target_is_directory=True)
    with pytest.raises(InstallError, match="triage"):
        staging.register("widgets", OWN, [recorded], by="owner")
    assert registered(conn) == []


@pytest.mark.parametrize("where", ["outside", "other-name", "dot-dot"])
def test_a_bundle_that_does_not_lie_under_the_staging_folder_as_its_own_name_is_refused(tmp_path, conn, staging, where):
    """The card's `path` is a string; the staging folder is not read from it."""
    recorded = staged_bundle(tmp_path)
    aside = write(tmp_path / "outside", "triage")
    path = {"outside": str(aside), "other-name": str(Path(recorded.path).parent / "lookup"),
            "dot-dot": str(tmp_path / "staged" / "aaaa" / ".." / "aaaa" / "triage")}[where]
    if where == "other-name":
        write(Path(recorded.path).parent, "lookup")
    forged = Bundle("triage", path, registry.bundle_sha256(Path(path)) if Path(path).is_dir() else recorded.sha256, True, recorded.text)
    with pytest.raises(InstallError, match="triage"):
        staging.register("widgets", OWN, [forged], by="owner")
    assert registered(conn) == []


def test_a_link_inside_a_staged_bundle_stops_the_install(tmp_path, conn, staging):
    recorded = staged_bundle(tmp_path)
    secret = tmp_path / "secret.txt"
    secret.write_text("console only", encoding="utf-8")
    (Path(recorded.path) / "notes" / "leak.md").symlink_to(secret)
    with pytest.raises(InstallError, match="triage"):
        staging.register("widgets", OWN, [recorded], by="owner")
    assert registered(conn) == [] and not (tmp_path / "installed" / "triage").exists()

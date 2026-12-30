"""A skill the owner added before the grant store keeps its switch after the upgrade."""

from __future__ import annotations

import json

import pytest

from core.db import migrate as migrations
from core.plugins.adapters.skills import PluginSkills
from core.security import rails
from core.skills import backfill, grants, registry
from tests.doubles import owner_at_the_screen
from tests.security.attacks import attack
from tests.skills.test_skill_grant_walls import _client, _offered, _plant, machine  # noqa: F401 - `machine` is a fixture
from tests.skills.test_skills import _review, _write


def _old_install(conn, name="demo", *, source="authored", enabled=True, pinned=True, verdict="ok"):
    """What an install from before the grant store holds for a skill the owner added: its row."""
    folder = _write(registry.root(), name)
    skill = registry.register(conn, registry.read_skill(folder, source=source))
    registry.set_enabled(conn, skill.bundle_sha256, enabled)
    _review(conn, skill.bundle_sha256, verdict=verdict)
    if pinned:
        _plant(sorted(rails.accepted_skills() | {grants.pin(name, skill.bundle_sha256)}))
    return skill


def _run(tmp_path, said=None):
    return backfill.run(lambda: migrations.connect(tmp_path / "s.db"), (said if said is not None else []).append)


def _store_bytes() -> bytes:
    path = rails.overlay_path().with_name("skill-grants.json")
    return path.read_bytes() if path.exists() else b""


def test_an_old_install_upgraded_keeps_its_skill_on_and_its_switch_works(machine, monkeypatch):
    conn, tmp_path = machine
    skill = _old_install(conn)
    assert "demo" in _offered(conn), "the premise: before the upgrade the skill is on and in force"
    said: list[str] = []
    assert _run(tmp_path, said) == (grants.pin("demo", skill.bundle_sha256),)
    assert len(said) == 1 and "demo" in said[0] and "authored" in said[0]
    assert grants.record("demo", skill.bundle_sha256) == {"owner": grants.AUTHORED, "loads": True, "flagged": False, "backfilled": True}
    assert "demo" in _offered(conn) and registry.get(conn, skill.bundle_sha256).enabled, "on stays on"
    owner = owner_at_the_screen(monkeypatch, _client(tmp_path))
    (row,) = owner.get("/api/v1/skills").json()["skills"]
    assert row["held"] is None, "its switch is shown and works"
    assert owner.put(f"/api/v1/skills/{skill.bundle_sha256}/enabled", json={"enabled": False}).status_code == 200
    assert "demo" not in _offered(conn)
    assert owner.put(f"/api/v1/skills/{skill.bundle_sha256}/enabled", json={"enabled": True}).status_code == 200
    assert "demo" in _offered(conn)


def test_without_the_backfill_an_old_skill_switched_off_cannot_come_back(machine, monkeypatch):
    """The bug on master, kept as the control: the pin without a record switches off and then answers 409."""
    conn, tmp_path = machine
    skill = _old_install(conn)
    owner = owner_at_the_screen(monkeypatch, _client(tmp_path))
    assert owner.put(f"/api/v1/skills/{skill.bundle_sha256}/enabled", json={"enabled": False}).status_code == 200
    assert owner.put(f"/api/v1/skills/{skill.bundle_sha256}/enabled", json={"enabled": True}).status_code == 409


def test_a_skill_the_owner_left_off_stays_off(machine):
    conn, tmp_path = machine
    skill = _old_install(conn, enabled=False)
    _run(tmp_path)
    assert not registry.get(conn, skill.bundle_sha256).enabled and "demo" not in _offered(conn)
    assert grants.record("demo", skill.bundle_sha256) is not None


def test_a_second_pass_changes_nothing(machine):
    conn, tmp_path = machine
    _old_install(conn)
    _old_install(conn, "other", source="plugin:gadgets")
    assert len(_run(tmp_path)) == 2
    store, overlay = _store_bytes(), rails.overlay_path().read_bytes()
    said: list[str] = []
    assert _run(tmp_path, said) == () and said == []
    assert _store_bytes() == store and rails.overlay_path().read_bytes() == overlay


def test_a_record_that_exists_is_never_rewritten(machine):
    conn, tmp_path = machine
    skill = _old_install(conn)
    grants.accept("demo", skill.bundle_sha256, owner="plugin:gadgets", loads=False)
    before = _store_bytes()
    assert _run(tmp_path) == () and _store_bytes() == before


def test_a_skill_removed_between_passes_gets_nothing(machine):
    conn, tmp_path = machine
    skill = _old_install(conn)
    registry.unregister(conn, skill.bundle_sha256)
    assert _run(tmp_path) == ()
    assert grants.record("demo", skill.bundle_sha256) is None


def test_a_flagged_skill_gets_a_record_that_keeps_it_off(machine, monkeypatch):
    conn, tmp_path = machine
    skill = _old_install(conn, verdict="block")
    said: list[str] = []
    _run(tmp_path, said)
    assert grants.record("demo", skill.bundle_sha256)["flagged"] is True and "flagged" in said[0]
    owner = owner_at_the_screen(monkeypatch, _client(tmp_path))
    owner.put(f"/api/v1/skills/{skill.bundle_sha256}/enabled", json={"enabled": False})
    assert owner.put(f"/api/v1/skills/{skill.bundle_sha256}/enabled", json={"enabled": True}).status_code == 409


def test_an_old_plugin_skill_is_taken_back_by_its_plugins_removal(machine):
    """The plugin's Remove keys on the record; a pin a removal could not find stayed granted. It is taken back with its row now."""
    conn, tmp_path = machine
    _old_install(conn, "triage", source="plugin:gadgets")
    skills = PluginSkills(lambda: migrations.connect(tmp_path / "s.db"))
    assert skills.forget("gadgets")
    assert rails.accepted_skills() == frozenset() and registry.all_skills(conn) == []


@attack("rt-70")
@pytest.mark.parametrize("case", ["a row with no pin", "an imported row with a pin", "a bundled name with a pin", "a pin of other bytes"])
def test_the_backfill_grants_nothing_that_was_not_installed_and_accepted_before(machine, monkeypatch, case):
    """A row is on `state`, which the agent writes: a row by itself (registered, switched on, reviewed, any source) is no accept, and the
    backfill neither records nor pins it. Only a pin, which only the console writes, is."""
    conn, tmp_path = machine
    if case == "a row with no pin":
        skill = _old_install(conn, pinned=False)
    elif case == "an imported row with a pin":
        skill = _old_install(conn, source="imported")
    elif case == "a bundled name with a pin":
        monkeypatch.setattr(registry, "is_reserved", lambda name: name == "demo")
        skill = _old_install(conn)
    else:
        skill = _old_install(conn, pinned=False)
        _plant([grants.pin("demo", "0" * 64)])
    pins = rails.accepted_skills()
    assert _run(tmp_path) == ()
    assert grants.record("demo", skill.bundle_sha256) is None
    assert rails.accepted_skills() == pins, "the backfill never adds or takes back a pin"
    if not pins:
        assert "demo" not in _offered(conn)
        owner = owner_at_the_screen(monkeypatch, _client(tmp_path))
        assert owner.put(f"/api/v1/skills/{skill.bundle_sha256}/enabled", json={"enabled": True}).status_code == 409


def test_an_overlay_the_gateway_would_refuse_backfills_nothing(machine):
    conn, tmp_path = machine
    skill = _old_install(conn)
    doc = json.loads(rails.overlay_path().read_text(encoding="utf-8"))
    rails.overlay_path().write_text(json.dumps({**doc, "skills": [*doc["skills"], "*"]}), encoding="utf-8")
    assert _run(tmp_path) == () and grants.record("demo", skill.bundle_sha256) is None


class _Died(BaseException):
    """The console dying mid-write: nothing after it runs."""


def test_a_withdraw_cut_between_its_two_writes_is_not_given_back_by_the_backfill(machine, monkeypatch):
    """A withdraw is two files."""
    conn, tmp_path = machine
    skill = _old_install(conn, pinned=False)
    grants.accept("demo", skill.bundle_sha256, owner=grants.AUTHORED, loads=True)
    assert "demo" in _offered(conn), "the premise: the accepted skill is on"
    writes: list[str] = []

    def step(name, real):
        def written(*args):
            writes.append(name)
            if len(writes) == 2:
                raise _Died
            real(*args)
        return written

    with monkeypatch.context() as patched:
        patched.setattr(grants, "_save_records", step("records", grants._save_records))
        patched.setattr(grants, "_set_pins", step("pins", grants._set_pins))
        with pytest.raises(_Died):
            grants.withdraw("demo", skill.bundle_sha256)
    _run(tmp_path)
    assert grants.pin("demo", skill.bundle_sha256) not in rails.accepted_skills() and "demo" not in _offered(conn)


@attack("rt-70")
def test_a_row_the_agent_deleted_before_the_plugins_removal_keeps_no_pin_for_the_row_written_back(machine):
    """The agent deletes a pre-store plugin skill's row, the owner removes the plugin."""
    conn, tmp_path = machine
    skill = _old_install(conn, "triage", source="plugin:gadgets")
    row = dict(conn.execute("SELECT * FROM skills WHERE bundle_sha256 = ?", (skill.bundle_sha256,)).fetchone())
    conn.execute("DELETE FROM skills WHERE bundle_sha256 = ?", (skill.bundle_sha256,))
    conn.commit()
    assert PluginSkills(lambda: migrations.connect(tmp_path / "s.db")).forget("gadgets")
    conn.execute(f"INSERT INTO skills ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))
    conn.commit()
    registry.set_enabled(conn, skill.bundle_sha256, True)
    _run(tmp_path)
    assert grants.pin("triage", skill.bundle_sha256) not in rails.accepted_skills() and "triage" not in _offered(conn)


@attack("rt-70")
def test_a_row_the_agent_deleted_never_makes_a_plugins_removal_delete_the_owners_own_skill(machine):
    """The agent deletes the row of a skill the owner wrote before the grant store."""
    conn, tmp_path = machine
    skill = _old_install(conn, "notes")
    folder = registry.root() / "notes"
    conn.execute("DELETE FROM skills WHERE bundle_sha256 = ?", (skill.bundle_sha256,))
    conn.commit()
    assert PluginSkills(lambda: migrations.connect(tmp_path / "s.db")).forget("unrelated")
    assert (folder / "SKILL.md").is_file(), "the owner's own skill was deleted by removing a connector it never belonged to"
    assert grants.pin("notes", skill.bundle_sha256) not in rails.accepted_skills()


@attack("rt-70")
def test_a_row_the_agent_replants_under_a_plugin_never_makes_its_removal_delete_the_owners_own_skill(machine):
    """The agent deletes the row of a skill the owner wrote before the grant store and plants it back."""
    conn, tmp_path = machine
    skill = _old_install(conn, "notes")
    folder = registry.root() / "notes"
    row = dict(conn.execute("SELECT * FROM skills WHERE bundle_sha256 = ?", (skill.bundle_sha256,)).fetchone())
    conn.execute("DELETE FROM skills WHERE bundle_sha256 = ?", (skill.bundle_sha256,))
    row["source"] = "plugin:unrelated"
    conn.execute(f"INSERT INTO skills ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))
    conn.commit()
    _run(tmp_path)
    assert PluginSkills(lambda: migrations.connect(tmp_path / "s.db")).forget("unrelated")
    assert (folder / "SKILL.md").is_file(), "the owner's own skill was deleted by removing a connector it never belonged to"
    assert grants.pin("notes", skill.bundle_sha256) not in rails.accepted_skills()


def test_a_plugin_skill_its_card_accepted_is_still_deleted_with_its_plugin(machine):
    """The control: a skill an accept card filed under the plugin goes with it, folder and all."""
    conn, tmp_path = machine
    skill = _old_install(conn, "triage", source="plugin:gadgets", pinned=False)
    grants.accept("triage", skill.bundle_sha256, owner="plugin:gadgets", loads=True)
    assert PluginSkills(lambda: migrations.connect(tmp_path / "s.db")).forget("gadgets")
    assert not (registry.root() / "triage").exists() and rails.accepted_skills() == frozenset()

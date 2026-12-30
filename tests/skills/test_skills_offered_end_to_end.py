"""A skill the owner accepts is offered to the model."""

from __future__ import annotations

import contextlib
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.agent import skill_ops
from core.api import create_app
from core.agent.context import sources as sources_mod
from core.db import migrate as migrations
from core.jobs import security
from core.plugins.adapters import policystore
from core.plugins.adapters.skills import PluginSkills
from core.plugins.app import accept
from core.plugins.app.installs import NEEDS_ACCEPT, Installs
from core.proposals import proposals as proposals_mod
from core.security import rails
from core.skills import bundled as bundled_mod
from core.skills import learn as learn_mod
from core.skills import registry
from core.jobs.scheduler import schedule as schedule_mod
from tests.doubles import fresh_db, owner_at_the_screen
from tests.plugins.test_package_install import URL, files, source_of, tarball
from tests.plugins.test_install_room import World

ROOT = Path(__file__).resolve().parents[2]
TOKEN = "skills-offered-test-token"
NS = "memory"


@pytest.fixture()
def machine(tmp_path, monkeypatch):
    """A data root, a skills volume and a database, as the console has them."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    monkeypatch.setenv("OPENASSIST_SKILLS_DIR", str(tmp_path / "skills-volume"))
    conn = fresh_db(tmp_path / "openassist.db")
    yield conn
    conn.close()
    rails.forget()


def _reviewed(conn, monkeypatch) -> None:
    """The daily security review over the skills volume, as `core.jobs.builtin` runs it; the CVE feed and the live gateway are not asked."""
    monkeypatch.setattr(security, "recheck_cves", lambda *_a, **_k: ("skipped", [], 0))
    monkeypatch.setattr(security, "_check_live_gateway", lambda *_a, **_k: None)
    security.review_all(conn, security.collect_skills(registry.root()))


def _offered(conn) -> set[str]:
    return {s["name"] for s in sources_mod.resolve(conn, NS).skills}


LEARNED = "tidy-inbox-1a2b3c4d"
LEARNED_TEXT = (f"---\nname: {LEARNED}\ndescription: Learned from 3 successful runs of: tidy inbox.\n---\n\n# {LEARNED}\n\n"
                "## Procedure\n\n1. Search the inbox with memory_search.\n")


def _draft(conn) -> proposals_mod.Proposal:
    staged = proposals_mod.proposals_dir() / learn_mod.JOB / LEARNED
    staged.mkdir(parents=True)
    (staged / "SKILL.md").write_text(LEARNED_TEXT, encoding="utf-8")
    payload = {"name": LEARNED, "sha256": registry.bundle_sha256(staged), "tools": ["memory_search"], "trace_ids": ["t0", "t1", "t2"],
               "text": LEARNED_TEXT, "written_by": "model"}
    return proposals_mod.propose(conn, job=learn_mod.JOB, kind="skill", title="A skill for the task you keep repeating: tidy inbox",
                                 body="Held.", fingerprint=LEARNED, payload=payload)


def _owner(tmp_path, monkeypatch) -> TestClient:
    """The owner's browser on this page: the accept and the switch are the owner's at the screen (`owner_present`)."""
    return owner_at_the_screen(monkeypatch, TestClient(create_app(tmp_path / "openassist.db")))


def _accept(client, proposal_id):
    """Add it, as Today sends it: the digest of the text the card drew."""
    (card,) = [c for c in client.get("/api/v1/proposals").json()["proposals"] if c["id"] == proposal_id]
    assert card["body"] == LEARNED_TEXT, "the card shows the whole skill"
    return client.post(f"/api/v1/proposals/{proposal_id}/accept", json={"sha256": card["sha256"]})


def test_a_learned_skill_accepted_on_today_is_offered_and_loads(machine, tmp_path, monkeypatch):
    conn = machine
    made = _draft(conn)
    client = _owner(tmp_path, monkeypatch)
    answer = _accept(client, made.id)
    assert answer.status_code == 200, answer.text
    assert answer.json()["installed"]["enabled"] is True, "accepting a learned skill is the owner switching it on"
    assert "OPENASSIST_POLICY_PATH" not in os.environ and rails.policy_path() == ROOT / "config" / "policy.json", "the shipped policy"
    (row,) = registry.all_skills(conn)
    assert rails.accepted_skills() == {f"{LEARNED}@sha256:{row.bundle_sha256}"}, "the accept granted exactly these bytes"
    assert not rails.grants_skill(LEARNED), "and the shipped policy still grants no added skill by name"

    assert LEARNED in _offered(conn), "the safety check read it at the accept, so it waits for no scheduled job"
    assert conn.execute("SELECT verdict FROM artifact_reviews WHERE hash = ?", (row.bundle_sha256,)).fetchone()[0] == "ok"
    said = skill_ops.load_skill(conn, NS, {"name": LEARNED})
    assert "Search the inbox with memory_search." in said, said


def test_a_learned_skill_the_owner_switches_off_is_not_offered(machine, tmp_path, monkeypatch):
    conn = machine
    made = _draft(conn)
    client = _owner(tmp_path, monkeypatch)
    assert _accept(client, made.id).status_code == 200
    _reviewed(conn, monkeypatch)
    (row,) = registry.all_skills(conn)
    off = client.put(f"/api/v1/skills/{row.bundle_sha256}/enabled", json={"enabled": False})
    assert off.status_code == 200, off.text
    assert rails.accepted_skills() == frozenset(), "switching it off took the grant back"
    assert LEARNED not in _offered(conn)
    assert "not a skill this run may load" in skill_ops.load_skill(conn, NS, {"name": LEARNED})
    assert client.put(f"/api/v1/skills/{row.bundle_sha256}/enabled", json={"enabled": True}).json()["skill"]["waiting"] == []
    assert LEARNED in _offered(conn), "switching it on again grants it again"


class _Quiet:
    """The sentinel, the vault and the consent flow of a plugin whose secret the owner has not provided yet: asked for nothing."""

    def reload(self) -> str:
        return ""

    def held(self, secrets, plugin, origin) -> frozenset[str]:
        return frozenset()

    def taken(self, secrets, plugin, origin) -> frozenset[str]:
        return frozenset()


def _install_package(tmp_path: Path, conn) -> tuple[PluginSkills, World]:
    """`package:` with `skills/triage/SKILL.md` (instructions only), through the install room to its card and the owner's tap on it."""
    (tmp_path / "world").mkdir()
    world = World(tmp_path / "world")
    data = tarball(files(**{"skills/triage/scripts/run.py": None}))
    world.packages[URL] = data
    done = world.run(source_of(data))
    assert [b.name for b in done.skills] == ["triage"] and done.skills[0].loaded
    installs = Installs()
    kept, _ = installs.begin(source_of(data), lambda _: False)
    installs.settle(kept.id, NEEDS_ACCEPT, card_id=9, result=done)
    skills = PluginSkills(lambda: migrations.connect(tmp_path / "openassist.db"), staged=tmp_path / "world" / "staged-skills")
    accepted = accept.accept(job=kept.id, card_id=9, shown=done.card(), installs=installs, load=lambda: world.listed,
                             profile=lambda: world.profile, today=lambda: world.today, skills=skills, by="owner",
                             store=policystore.PolicyStore(tmp_path / "store"), sentinel=_Quiet(), vault=_Quiet(), connect=_Quiet())
    assert accepted.skills == ("triage",)
    return skills, world


def test_a_packages_skill_accepted_on_its_card_is_offered_and_loads_narrowed_and_removal_takes_it_back(machine, tmp_path, monkeypatch):
    conn = machine
    skills, _ = _install_package(tmp_path, conn)
    (row,) = registry.all_skills(conn)
    assert (row.name, row.source, row.enabled) == ("triage", "plugin:gadgets", True), "accepting the card is the owner switching its skills on"

    _reviewed(conn, monkeypatch)
    assert "triage" in _offered(conn), sources_mod.resolve(conn, NS).refusals
    said = skill_ops.load_skill(conn, NS, {"name": "triage"})
    assert "Read, then summarise." in said, said
    assert "allowed-tools: mcp__gadgets__" in said and "Bash" not in said, "the copy keeps `allowed-tools` narrowed to the connector's own tools"

    assert rails.accepted_skills() == {f"triage@sha256:{row.bundle_sha256}"}
    assert skills.forget("gadgets"), "the connector's Remove takes its skills out of the registry (`removal.Removal`)"
    assert registry.all_skills(conn) == [] and "triage" not in _offered(conn)
    assert rails.accepted_skills() == frozenset(), "and their grants out of the overlay"
    assert "not a skill this run may load" in skill_ops.load_skill(conn, NS, {"name": "triage"})


def test_a_packages_skill_with_scripts_is_registered_but_not_switched_on(machine, tmp_path, monkeypatch):
    """The card says `scripts listed, not loaded`; accepting it does not switch on what the card said would not load."""
    conn = machine
    (tmp_path / "world").mkdir()
    world = World(tmp_path / "world")
    data = tarball(files())
    world.packages[URL] = data
    done = world.run(source_of(data))
    assert not done.skills[0].loaded
    installs = Installs()
    kept, _ = installs.begin(source_of(data), lambda _: False)
    installs.settle(kept.id, NEEDS_ACCEPT, card_id=9, result=done)
    skills = PluginSkills(lambda: migrations.connect(tmp_path / "openassist.db"), staged=tmp_path / "world" / "staged-skills")
    accept.accept(job=kept.id, card_id=9, shown=done.card(), installs=installs, load=lambda: world.listed, profile=lambda: world.profile,
                  today=lambda: world.today, skills=skills, by="owner", store=policystore.PolicyStore(tmp_path / "store"),
                  sentinel=_Quiet(), vault=_Quiet(), connect=_Quiet())
    (row,) = registry.all_skills(conn)
    assert (row.name, row.enabled) == ("triage", False) and rails.accepted_skills() == frozenset()


def test_every_bundled_skill_that_is_on_is_offered_and_loads(machine):
    conn = machine
    rails.forget()
    on = {name for name in bundled_mod.reserved_names() if bundled_mod.is_on(bundled_mod.read(name))}
    assert on, "the shipped policy pins bundled skills that are on"
    assert on <= _offered(conn), sources_mod.resolve(conn, NS).refusals
    for name in sorted(on):
        with contextlib.suppress(Exception):
            skill_ops.forget("t")
        said = skill_ops.load_skill(conn, NS, {"name": name})
        assert said == bundled_mod.read(name).text, (name, said[:200])


def test_the_list_says_in_plain_words_that_a_skill_waits_for_the_safety_check_and_when_it_runs(machine, tmp_path, monkeypatch):
    """A skill whose verdict is not stored is on, granted and not offered; the row says so, and when. The accept stores one itself."""
    conn = machine
    made = _draft(conn)
    client = _owner(tmp_path, monkeypatch)
    assert _accept(client, made.id).json()["says"] == f"Added the skill {LEARNED} and switched it on."
    conn.execute("DELETE FROM artifact_reviews WHERE kind = 'skill'")
    conn.commit()
    (row,) = client.get("/api/v1/skills", params={"source": "authored"}).json()["skills"]
    job = next(j for j in schedule_mod.load_jobs() if j.name == "security-review")
    assert " It next runs " in row["waiting"][0] and f"at {job.at} ({job.tz} time)." in row["waiting"][0], "the time and zone are the job's own"
    assert (row["name"], row["source"], row["enabled"]) == (LEARNED, "authored", True)
    assert [why.split(",")[0] for why in row["waiting"]] == ["Waiting for the daily safety check"] and LEARNED not in _offered(conn)
    assert client.get("/api/v1/skills", params={"source": "plugin:gadgets"}).json() == {"skills": []}
    assert client.put(f"/api/v1/skills/{'0' * 64}/enabled", json={"enabled": True}).status_code == 404
    assert client.put(f"/api/v1/skills/{row['sha']}/enabled", json={"enabled": "yes"}).status_code == 422
    assert client.put(f"/api/v1/skills/{row['sha']}/enabled", json={"enabled": False}).json()["skill"]["enabled"] is False

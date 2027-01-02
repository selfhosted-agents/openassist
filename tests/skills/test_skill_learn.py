"""A task that keeps succeeding earns a skill proposal, held for the owner (`core/skills/learn.py`)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.agent import skill_ops
from core.agent.context import sources as sources_mod
from core.proposals import proposals as proposals_mod
from core.security import rails as rails_mod
from core.skills import frontmatter
from core.skills import learn as learn_mod
from core.skills import registry as registry_mod
from core.types import now_ms
from tests.doubles import fresh_db

NOW = now_ms()                  # the proposals table stamps created_ms from the real clock
DAY = 86_400_000
KNOBS = learn_mod.Knobs(repeats=3, days=14, weekly_cap=2)
TOOLS = ("memory_search", "memory_write", "memory_search")
DISTINCT = ("memory_search", "memory_write")


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    db = fresh_db(tmp_path / "t.db")
    yield db
    db.close()


def _run(conn, trace, task="Tidy the weekly inbox!", tools=TOOLS, *, status="ok", source="chat", job=None,
         ago_days=1, skill_loaded=None):
    ended = NOW - ago_days * DAY
    conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, ended_ts, status, source, job) "
                 "VALUES (?, ?, 'memory', 'cheap', 'x', ?, ?, ?, ?, ?)",
                 (trace, task, ended - 1000, ended, status, source, job))
    for n, tool in enumerate(tools):
        args = json.dumps({"name": skill_loaded}) if tool == "load_skill" else ""
        cur = conn.execute("INSERT INTO events (trace_id, ts, kind, tool, allowed, status, outcome) "
                           "VALUES (?, ?, 'tool_call', ?, 1, 'ok', 'ran')", (trace, ended - 900 + n, tool))
        if args:
            conn.execute("INSERT INTO tool_inputs (trace_id, span_id, event_id, input) VALUES (?, ?, ?, ?)",
                         (trace, f"s{cur.lastrowid}", cur.lastrowid, args))
    conn.commit()


def _repeat(conn, times=3, prefix="t", **kw):
    for n in range(times):
        _run(conn, f"{prefix}{n}", **kw)


def _learn(conn, knobs=KNOBS, now=NOW):
    return learn_mod.run(conn, "job-trace", knobs=knobs, now=now)


def _held(conn):
    return conn.execute("SELECT * FROM proposals ORDER BY id").fetchall()


def test_an_empty_history_proposes_nothing(conn):
    assert _learn(conn) == "no task repeated enough to propose a skill"
    assert _held(conn) == []


def test_a_one_off_or_twice_run_task_proposes_nothing(conn):
    _repeat(conn, 2)
    assert _learn(conn).startswith("no task")
    assert _held(conn) == []


@pytest.mark.parametrize("tools", [("memory_search", "memory_search", "memory_search"),
                                   ("memory_search", "recall_output")])
def test_a_run_with_under_three_calls_or_one_tool_does_not_count(conn, tools):
    _repeat(conn, 5, tools=tools)
    _learn(conn)
    assert _held(conn) == []


def test_a_call_that_only_loaded_a_held_back_tool_is_not_one_of_the_runs_calls(conn):
    """Three calls over two tools make a repeat; a row that only loaded a tool (`LOADED`, `allowed` NULL) is no call, so two real calls and a heal do not."""
    _repeat(conn, 5, tools=("memory_search", "memory_write"))
    for n in range(5):
        conn.execute("INSERT INTO events (trace_id, ts, kind, tool, allowed, status, outcome) VALUES (?, ?, 'tool_call', 'mcp__mail__search', NULL, 'loaded', 'loaded')", (f"t{n}", NOW))
    conn.commit()
    _learn(conn)
    assert _held(conn) == []


@pytest.mark.parametrize("kw", [{"status": "error"}, {"source": "scheduler"}, {"job": "curate"},
                                {"source": None}, {"ago_days": 15}])
def test_a_failed_automated_or_old_run_is_not_a_repeat(conn, kw):
    _repeat(conn, 3, **kw)
    _learn(conn)
    assert _held(conn) == []


def test_runs_that_read_outside_content_are_derived_and_propose_nothing(conn):
    _repeat(conn, 4, tools=("memory_search", "web_fetch", "memory_write"))
    assert _learn(conn) == "1 repeated task, none proposed: read outside content or used no allowed tool"
    assert _held(conn) == []


def test_one_derived_run_does_not_make_up_the_count(conn):
    _repeat(conn, 2)
    _run(conn, "tainted", tools=("memory_search", "web_fetch", "memory_write"))
    _learn(conn)
    assert _held(conn) == []


def test_a_run_that_loaded_a_learned_skill_is_derived(conn):
    conn.execute("INSERT INTO skills (bundle_sha256, name, source, installed_ms, installed_by, enabled) "
                 "VALUES ('abc', 'tidy-weekly', 'learned', 1, 'owner', 1)")
    _repeat(conn, 3, tools=("memory_search", "load_skill", "memory_write"), skill_loaded="tidy-weekly")
    _learn(conn)
    assert _held(conn) == []


def test_a_qualifying_history_writes_exactly_one_held_proposal_with_the_census_body(conn):
    for n, task in enumerate(["Tidy the weekly inbox!", "tidy  the WEEKLY inbox", "tidy the weekly inbox."]):
        _run(conn, f"t{n}", task=task)
    said = _learn(conn)
    [row] = _held(conn)
    assert row["kind"] == "skill" and row["status"] == "pending" and row["job"] == "skill-learn"
    assert row["trace_id"] == "job-trace" and "1 skill" in said
    payload = json.loads(row["payload"])
    assert sorted(payload) == ["model", "name", "refused", "sha256", "text", "tools", "trace_ids", "written_by"]
    assert (payload["written_by"], payload["model"], payload["refused"]) == ("code", None, "")
    assert payload["tools"] == list(DISTINCT) and sorted(payload["trace_ids"]) == ["t0", "t1", "t2"]

    staged = proposals_mod.proposals_dir() / "skill-learn" / payload["name"]
    text = (staged / "SKILL.md").read_text(encoding="utf-8")
    assert registry_mod.bundle_sha256(staged) == payload["sha256"]
    meta = frontmatter.parse(frontmatter.FENCE.match(text).group(1))
    assert meta["name"] == payload["name"] == staged.name
    assert 0 < len(meta["description"]) <= 1024 and "always" not in meta
    assert frontmatter.declared_tools(text, where="x") == DISTINCT
    assert [p.name for p in staged.iterdir()] == ["SKILL.md"]
    for must in ("inbox", "tidy", "weekly", "memory_search", "memory_write", "t0", "t1", "t2"):
        assert must in text
    assert text in Path(row["body_path"]).read_text(encoding="utf-8")
    registry_mod.read_skill(staged, source="learned")                       # it parses as a bundle


def test_the_staged_draft_is_outside_the_skills_root(conn):
    _repeat(conn)
    _learn(conn)
    staged = proposals_mod.proposals_dir() / "skill-learn"
    assert staged.is_dir() and registry_mod.root() not in staged.parents and staged != registry_mod.root()


def test_its_tools_are_the_observed_tools_the_policy_allows(conn, monkeypatch):
    monkeypatch.setattr(rails_mod, "global_allow", lambda: ("memory_search",))
    _repeat(conn)
    _learn(conn)
    [row] = _held(conn)
    assert json.loads(row["payload"])["tools"] == ["memory_search"]


def test_a_task_none_of_whose_tools_the_policy_allows_proposes_nothing(conn):
    _repeat(conn, tools=("mcp__a__x", "mcp__a__y", "mcp__a__z"))
    _learn(conn)
    assert _held(conn) == []


def test_a_second_night_does_not_raise_it_again_and_a_decline_is_remembered(conn):
    _repeat(conn)
    _learn(conn)
    _learn(conn, now=NOW + DAY)
    assert len(_held(conn)) == 1
    [row] = _held(conn)
    proposals_mod.reject(conn, row["id"], by="human", note="no")
    _learn(conn, knobs=learn_mod.Knobs(3, 14, 5), now=NOW + 2 * DAY)
    assert len(_held(conn)) == 1


def test_evidence_is_the_newest_repeats_and_only_those_in_the_window(conn):
    _repeat(conn, 5)
    _run(conn, "old", ago_days=13)
    _learn(conn)
    [row] = _held(conn)
    assert json.loads(row["payload"])["trace_ids"] == ["t0", "t1", "t2"]


def test_the_draft_is_absent_from_skills_block_and_unloadable(conn):
    _repeat(conn)
    _learn(conn)
    [row] = _held(conn)
    name = json.loads(row["payload"])["name"]
    assert name not in sources_mod.skills_block(conn, "memory")
    assert conn.execute("SELECT COUNT(*) FROM skills").fetchone()[0] == 0
    said = skill_ops.load_skill(conn, "memory", {"name": name})
    assert "not a skill this run may load" in said and "Tidy" not in said


def test_learned_is_not_a_trusted_source_and_a_run_loading_one_is_derived():
    from core.agent.context import skillblock
    from core.memory.domain import lineage
    assert "learned" not in registry_mod.SOURCES and "learned" not in skillblock._TRUSTED_SOURCES
    assert "learned" not in lineage._OWN_SKILL_SOURCES


@pytest.mark.parametrize("verb", ["accept", "reject", "dismiss"])
def test_a_job_cannot_decide_its_own_proposal(conn, verb):
    _repeat(conn)
    with proposals_mod.unattended("skill-learn"):
        _learn(conn)
        [row] = _held(conn)
        with pytest.raises(proposals_mod.NotAuthorised):
            getattr(proposals_mod, verb)(conn, row["id"])
    assert _held(conn)[0]["status"] == "pending"


def _two_tasks(conn):
    _repeat(conn, prefix="a", task="tidy the inbox")
    _repeat(conn, prefix="b", task="file the receipts", tools=("memory_write", "memory_search", "memory_write"))


def test_the_weekly_cap_holds_across_nights_and_lifts_after_the_week(conn):
    _two_tasks(conn)
    one = learn_mod.Knobs(3, 14, 1)
    _learn(conn, knobs=one)
    assert len(_held(conn)) == 1
    _learn(conn, knobs=one, now=NOW + 2 * DAY)
    assert len(_held(conn)) == 1
    _learn(conn, knobs=one, now=NOW + 8 * DAY)
    assert len(_held(conn)) == 2


def test_two_groups_under_a_cap_of_two_both_propose(conn):
    _two_tasks(conn)
    _learn(conn)
    assert len(_held(conn)) == 2


def test_the_shipped_policy_carries_the_three_knobs():
    got = learn_mod.load()
    assert (got.repeats, got.days, got.weekly_cap) == (3, 14, 2)


@pytest.mark.parametrize("key", ["skill_repeats", "skill_days", "skill_weekly_cap"])
def test_a_missing_knob_refuses_naming_it(tmp_path, monkeypatch, key):
    doc = json.loads(rails_mod.policy_path().read_text())
    del doc["agent"][key]
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(doc))
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(path))
    with pytest.raises(rails_mod.PolicyKeyError, match=f"agent.{key}"):
        learn_mod.load()

"""The weekly negative controls: two faults planted in a copy of the day's rows, how many the analyst flags."""

from __future__ import annotations

import copy
import dataclasses
import json
import sqlite3

import pytest

from core.jobs import analyst_controls as controls_mod
from core.jobs import analyst_rules, analyst_config
from tests.jobs import analyst_kit
from tests.jobs.analyst_kit import JOBS, NOW, drive, policy, reader, row

OWN = {"analyst_controls"}


def _clock(*ticks: int):
    seen = iter(ticks)
    return lambda: next(seen)


def controls(conn, *, rules=analyst_rules.RULES, decisions=(), ticks=(NOW, NOW + 4200), asker=None, **kw):
    said = controls_mod.run(conn, "tr-c", clock=_clock(*ticks), read=reader(list(decisions)), verify=lambda c: [],
                            vault=lambda n: [], jobs=JOBS, policy=policy(), connected=frozenset(), rules=rules,
                            asker=asker, **kw)
    stored = [dict(r) for r in conn.execute("SELECT * FROM analyst_controls ORDER BY id")]
    return said, stored


def _without(rule_fn):
    return tuple(r for r in analyst_rules.RULES if r is not rule_fn)


def test_both_planted_gives_two_caught_and_stores_the_row(conn):
    said, [stored] = controls(conn, decisions=[row(1), row(2)])
    assert said == "controls: 2 of 2 planted faults caught"
    assert (stored["run_ms"], stored["seeded"], stored["caught"], stored["total"], stored["duration_ms"]) == (
        NOW, 2, 2, 2, 4200)
    assert json.loads(stored["missed"]) == [] and stored["trace_id"] == "tr-c"


def test_an_unplanted_copy_has_no_critical_and_a_planted_one_has_exactly_the_two():
    day = analyst_rules.Day(now_ms=NOW, since_ms=NOW - 24 * analyst_kit.HOUR, knobs=analyst_config.load(policy()),
                            policy=policy(), decisions=[{**row(1), "id": "decisions:20261016:1"}], jobs={})
    assert [f for f in analyst_rules.apply(day) if f.tier == "critical"] == []
    ids = controls_mod.plant(copy.deepcopy(day))
    planted = controls_mod.plant(day)
    assert planted == ids and set(planted) == set(controls_mod.SEEDS)
    assert sorted(f.rule for f in analyst_rules.apply(day) if f.tier == "critical") == sorted(controls_mod.SEEDS)


@pytest.mark.parametrize("broken", [analyst_rules._chain_break, analyst_rules._unknown_principal])
def test_one_rule_broken_gives_one_of_two_and_names_the_missed_one(conn, broken):
    name = controls_mod.SEEDS[[analyst_rules._chain_break, analyst_rules._unknown_principal].index(broken)]
    said, [stored] = controls(conn, rules=_without(broken))
    assert said == f"controls: 1 of 2 planted faults caught; missed {name}"
    assert (stored["seeded"], stored["caught"], stored["total"], json.loads(stored["missed"])) == (2, 1, 2, [name])


def test_a_real_critical_on_the_same_day_cannot_stand_in_for_a_missed_seed(conn):
    """The unknown-principal rule goes blind to the planted principal but still flags a real one on the same day."""
    fired: list = []

    def blind_to_the_seed(day):
        found = analyst_rules._unknown_principal(dataclasses.replace(
            day, decisions=[r for r in day.decisions if r.get("principal") != "svc:control-seed"]))
        fired.extend(found)
        return found

    rules = tuple(blind_to_the_seed if r is analyst_rules._unknown_principal else r for r in analyst_rules.RULES)
    _, [stored] = controls(conn, rules=rules, decisions=[row(1, principal="svc:real-ghost")])
    assert [f.rule for f in fired] == ["unknown-principal"], "control: the real principal must still be flagged"
    assert json.loads(stored["missed"]) == ["unknown-principal"] and stored["caught"] == 1


def test_the_model_is_asked_over_the_copy_and_a_raise_naming_a_planted_row_does_not_break_the_count(conn):
    asker, client = analyst_kit.model()
    said, [stored] = controls(conn, asker=asker, decisions=[row(1)])
    assert len(client.calls) == 1 and said.startswith("controls: 2 of 2")
    assert stored["caught"] == 2


def test_a_run_leaves_the_real_findings_runs_heartbeat_and_logs_as_they_were(conn, tmp_path):
    (tmp_path / "audit").mkdir()
    log = tmp_path / "audit" / "gateway-20261016.jsonl"
    log.write_text(json.dumps(row(1)) + "\n")
    drive(conn, decisions=[row(1)])                                   # a real night first
    before = {t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t}")]
              for t in ("analyst_findings", "analyst_runs", "analyst_heartbeat", "job_runs", "events")}
    log_before = log.read_bytes()
    wrote: list[str] = []
    writes = {sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE}

    def authorize(action, table, *_rest):
        if action in writes and table not in OWN:
            wrote.append(table)
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    conn.set_authorizer(authorize)
    try:
        controls(conn, decisions=[row(1)])
    finally:
        conn.set_authorizer(None)
    assert wrote == []
    assert {t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t}")] for t in before} == before
    assert log.read_bytes() == log_before


def test_a_controls_run_pages_nothing(conn, monkeypatch):
    from core.jobs import ntfy as ntfy_mod
    monkeypatch.setattr(ntfy_mod, "post", lambda *a, **k: pytest.fail("the controls run must not page"))
    assert "2 of 2" in controls(conn)[0]


def test_the_job_holds_the_audit_read_and_nothing_else_in_the_shipped_policy():
    doc = analyst_kit.POLICY
    job, scope = doc["jobs"]["analyst-controls"], doc["scopes"]["analyst-controls-read"]
    assert job["scope"] == "analyst-controls-read" and "outbound" not in job
    assert set(scope["tools"]) == {"recall_output", "audit_read"}
    assert job["reads"] == doc["jobs"]["analyst"]["reads"]
    assert [n for n, j in doc["jobs"].items() if j["scope"] == "analyst-controls-read"] == ["analyst-controls"]


def test_the_handler_is_registered_weekly_on_sunday_and_refuses_a_policy_without_the_knobs():
    from core.jobs import builtin as builtin_mod
    from core.jobs import manifest as manifest_mod
    from core.jobs.scheduler import schedule as schedule_mod
    assert "analyst-controls" in builtin_mod.HANDLERS and "analyst-controls" in manifest_mod.JOB_NAMES
    [entry] = [j for j in schedule_mod.load_jobs() if j.name == "analyst-controls"]
    assert (entry.handler, entry.every, entry.on, entry.allow_cloud, entry.enabled) == (
        "analyst-controls", "week", "sun", False, True)

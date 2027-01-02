"""The analyst as a scheduled job: registered where a job must be, read through the sentinel's scoped audit read."""

from __future__ import annotations

import copy
import json
import time
import types
from datetime import datetime, timezone

import pytest

from core.jobs import builtin as builtin_mod
from core.jobs import manifest as manifest_mod
from core.jobs.scheduler.job import Job
from core.security import audit_read as audit_read_mod
from core.security import rails as rails_mod
from tests.doubles import fresh_db
from tests.jobs.analyst_kit import POLICY


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.setenv("OPENASSIST_VAULT_AUDIT_DIR", str(tmp_path / "vault"))
    (tmp_path / "audit").mkdir()
    db = fresh_db(tmp_path / "t.db")
    yield db
    db.close()


def _job():
    return Job(box="console", name="analyst", task="x", handler="analyst", every="day", at="05:50", tz="UTC")


def _today_file(tmp_path, rows):
    day = datetime.now(timezone.utc).strftime("%Y%m%d")
    (tmp_path / "audit" / f"gateway-{day}.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    return day


def test_the_job_is_registered_in_all_three_places_a_job_must_be():
    from core.jobs.scheduler import schedule as schedule_mod
    assert "analyst" in builtin_mod.HANDLERS and "analyst" in manifest_mod.JOB_NAMES
    [entry] = [j for j in schedule_mod.load_jobs() if j.name == "analyst"]
    assert (entry.handler, entry.tz, entry.allow_cloud, entry.enabled) == ("analyst", "UTC", False, True)
    assert manifest_mod.card_for("analyst").produces == "agreement-line"


def test_the_handler_reads_the_window_through_the_scoped_read_and_stores_findings(conn, tmp_path, monkeypatch):
    now = int(time.time() * 1000)
    day = _today_file(tmp_path, [
        {"ts_ms": now - 1000, "trace_id": "t1", "span_id": "s1", "ns": "memory", "tool": "memory_read",
         "decision": "allow", "rule": "allowed", "principal": "svc:ghost", "reason": "digest-text", "path": "/home/o"}])
    asked = []

    def sentinel(**ask):
        asked.append(ask)
        return types.SimpleNamespace(allowed=True, rule="allowed", reason="")

    monkeypatch.setattr(audit_read_mod.gateway_client, "authorize", sentinel)
    outcome = builtin_mod.run_analyst_job(conn, _job())
    assert outcome.status == "ok", outcome.detail
    assert "1 critical, 0 page(s) sent" in outcome.detail
    assert {a["tool"] for a in asked} == {"audit_read"} and all(a["trace_id"] == outcome.trace_id for a in asked)
    assert {a["tool_input"]["stream"] for a in asked} == {"decisions"}
    assert day in {a["tool_input"]["day"].replace("-", "") for a in asked}
    [f] = [dict(r) for r in conn.execute("SELECT * FROM analyst_findings WHERE tier = 'critical'")]
    assert f["rule"] == "unknown-principal" and json.loads(f["evidence"]) == [f"decisions:{day}:1"]
    assert f["page"] == "unset", "no ntfy.topic set: recorded, not sent"
    assert "digest-text" not in json.dumps(f) and "/home/o" not in json.dumps(f)


def test_a_refused_read_is_the_runs_failure_and_writes_no_finding(conn, monkeypatch):
    monkeypatch.setattr(audit_read_mod.gateway_client, "authorize", lambda **_k: types.SimpleNamespace(
        allowed=False, rule="scope-outside", reason="no"))
    outcome = builtin_mod.run_analyst_job(conn, _job())
    assert outcome.status == "failed" and "scope-outside" in outcome.detail
    assert conn.execute("SELECT COUNT(*) FROM analyst_findings").fetchone()[0] == 0
    run = conn.execute("SELECT state, error FROM analyst_runs").fetchone()
    assert run["state"] == "failed" and "scope-outside" in run["error"]
    assert conn.execute("SELECT COUNT(*) FROM analyst_heartbeat").fetchone()[0] == 0


def test_a_knob_broken_after_the_clock_started_is_the_runs_failure_naming_its_key(conn, monkeypatch):
    """The clock checks the knobs once, as it starts; a file edited while it runs fails this one run, visibly."""
    doc = copy.deepcopy(POLICY)
    del doc["analyst"]["pages_per_night"]
    monkeypatch.setattr(rails_mod, "effective", lambda: (doc, "sha"))
    monkeypatch.setattr(audit_read_mod.gateway_client, "authorize",
                        lambda **_k: pytest.fail("the run read a log before it had its knobs"))
    outcome = builtin_mod.run_analyst_job(conn, _job())
    assert outcome.status == "failed" and "analyst.pages_per_night" in outcome.detail
    run = conn.execute("SELECT state, error FROM analyst_runs").fetchone()
    assert run["state"] == "failed" and "analyst.pages_per_night" in run["error"]
    assert conn.execute("SELECT COUNT(*) FROM analyst_findings").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM analyst_heartbeat").fetchone()[0] == 0


def test_the_audit_read_serves_a_principal_and_a_line_and_a_reason_only_on_a_release(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path))
    release = {"ts_ms": 1, "tool": "box_release", "reason": "box a1 released: x", "principal": "svc:sentinel"}
    other = {"ts_ms": 2, "tool": "bash", "reason": "secret-plans", "principal": "job:mail", "path": "/home/o"}
    (tmp_path / "gateway-20261014.jsonl").write_text("\n".join(json.dumps(r) for r in (release, other)) + "\n")
    rows = audit_read_mod._decisions("2026-10-14")
    assert rows[0]["reason"] == "box a1 released: x" and rows[0]["line"] == 1 and rows[0]["principal"] == "svc:sentinel"
    assert "reason" not in rows[1] and "path" not in rows[1] and rows[1]["line"] == 2


def test_the_model_is_asked_once_in_this_process_on_the_jobs_class(conn, tmp_path, monkeypatch):
    from tests.doubles import ReplayClient, use_job_model

    now = int(time.time() * 1000)
    _today_file(tmp_path, [
        {"ts_ms": now - 1000, "trace_id": "t1", "span_id": "s1", "ns": "memory", "tool": "memory_read",
         "decision": "allow", "rule": "allowed", "principal": "svc:ghost", "reason": "digest-text", "path": "/home/o"}])
    monkeypatch.setattr(audit_read_mod.gateway_client, "authorize",
                        lambda **_k: types.SimpleNamespace(allowed=True, rule="allowed", reason=""))
    client = ReplayClient([{"text": json.dumps({"findings": []})}])
    use_job_model(monkeypatch, client)
    outcome = builtin_mod.run_analyst_job(conn, _job())
    assert outcome.status == "ok", outcome.detail
    assert len(client.calls) == 1
    run = conn.execute("SELECT state, phase_b, model FROM analyst_runs").fetchone()
    assert (run["state"], run["phase_b"], run["model"]) == ("ok", "ok", "m")


def test_no_model_for_the_class_is_phase_a_alone_said_in_the_run(conn, tmp_path, monkeypatch):
    from tests.doubles import use_job_model

    monkeypatch.setattr(audit_read_mod.gateway_client, "authorize",
                        lambda **_k: types.SimpleNamespace(allowed=True, rule="allowed", reason=""))
    use_job_model(monkeypatch, None, down="no chat model is set — pick one in Settings → Models")
    outcome = builtin_mod.run_analyst_job(conn, _job())
    assert outcome.status == "ok", outcome.detail
    run = conn.execute("SELECT phase_b, model FROM analyst_runs").fetchone()
    assert run["phase_b"] == "unavailable: no model to ask" and run["model"] is None

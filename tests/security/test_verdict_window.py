"""The staleness window for security verdicts is ONE bound in config/policy.json."""
from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from core.jobs import security as security_job
from core.security import rails
from core.skills import registry

ROOT = Path(__file__).resolve().parents[2]
POLICY = json.loads((ROOT / "config" / "policy.json").read_text())


def _policy_with(tmp_path, monkeypatch, security):
    doc = {k: v for k, v in POLICY.items() if k != "security"}
    if security is not None:
        doc["security"] = security
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(doc))
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(path))


def test_both_callers_read_the_one_bound():
    want = POLICY["security"]["verdict_max_age_secs"] * 1000
    assert registry.CVE_MAX_AGE_MS == want
    assert security_job.CVE_MAX_AGE_MS == want


def test_neither_module_spells_the_window_as_a_literal():
    for rel in ("core/skills/registry.py", "core/jobs/security.py"):
        tree = ast.parse((ROOT / rel).read_text())
        for node in tree.body:
            if isinstance(node, ast.Assign) and any(
                    getattr(t, "id", "") == "CVE_MAX_AGE_MS" for t in node.targets):
                literal = [n for n in ast.walk(node.value) if isinstance(n, ast.Constant)]
                assert not literal, f"{rel} spells CVE_MAX_AGE_MS as a number"


def test_the_daily_review_and_its_catch_up_land_inside_the_window():
    """Why the review is daily: a weekly one, with its grace, would leave every vetted row stale for the gap each week."""
    from core.jobs.scheduler import schedule as schedule_mod

    [job] = [j for j in schedule_mod.load_jobs() if j.name == "security-review"]
    period_ms = {"day": 86_400_000, "week": 7 * 86_400_000}[job.every]
    assert period_ms + job.catch_up_grace_min * 60_000 < POLICY["security"]["verdict_max_age_secs"] * 1000


def test_the_reader_follows_the_policy_file(tmp_path, monkeypatch):
    _policy_with(tmp_path, monkeypatch, {"verdict_max_age_secs": 3600})
    assert rails.verdict_max_age_ms() == 3_600_000


@pytest.mark.parametrize("bad", [None, {}, [], {"verdict_max_age_secs": 0},
                                 {"verdict_max_age_secs": True},
                                 {"verdict_max_age_secs": "7"}])
def test_a_missing_or_bad_bound_stops_the_process_naming_the_key(tmp_path, monkeypatch, bad):
    _policy_with(tmp_path, monkeypatch, bad)
    with pytest.raises(rails.PolicyKeyError, match=r"security\.verdict_max_age_secs"):
        rails.verdict_max_age_ms()

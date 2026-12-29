""".github/workflows/weekly.yml: the proof `check` cannot run in a PR's time runs on master each week, and a red run
reaches the one `ci-nightly` issue without closing the nightly's."""

from __future__ import annotations

from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"
DOC = yaml.safe_load((WORKFLOWS / "weekly.yml").read_text(encoding="utf-8"))
JOBS = DOC["jobs"]


def _runs(job: str) -> str:
    return "\n".join(str(step.get("run", "")) for step in JOBS[job].get("steps", []))


def test_it_runs_on_a_schedule_and_by_dispatch_with_no_secret():
    assert set(DOC[True]) == {"schedule", "workflow_dispatch"}, "no pull request event: nothing a stranger can start"
    assert "secrets." not in yaml.safe_dump(DOC)
    assert DOC["permissions"] == {"contents": "read"}


def test_each_proof_the_issue_names_runs():
    assert JOBS["journey"]["uses"] == "./.github/workflows/journey-full.yml" and JOBS["journey"]["with"] == {"ref": "${{ github.sha }}"}
    engine = _runs("engine")
    assert "docker build -q -f deploy/smokescreen.Dockerfile -t openassist-smokescreen:local ." in engine, "else the flood tests skip"
    assert engine.index("docker build") < engine.index("make test-engine") and "a real-engine test skipped" in engine
    assert "make ui-journeys" in _runs("ui")
    fuzz = _runs("fuzz")
    assert '-fuzz "^${name}\\$" -fuzztime "$FUZZ_TIME"' in fuzz and JOBS["fuzz"]["env"]["FUZZ_TIME"] == "10m", "fuzzed, not only seeds"
    leaks = _runs("leaks")
    assert "gitleaks\" git --no-banner --redact --exit-code 1 --log-opts=\"--full-history -m\" ." in leaks and "gitleaks\" dir --no-banner --redact --exit-code 1 ." in leaks


def test_the_journey_workflow_can_be_called_and_dispatched():
    journey = yaml.safe_load((WORKFLOWS / "journey-full.yml").read_text(encoding="utf-8"))
    assert set(journey[True]) == {"workflow_dispatch", "workflow_call"}
    assert journey[True]["workflow_call"]["inputs"]["ref"]["required"] is True


def test_only_the_report_may_write_and_it_reads_every_job():
    writes = {name for name, job in JOBS.items() if "write" in (job.get("permissions") or {}).values()}
    assert writes == {"report"} and JOBS["report"]["permissions"] == {"issues": "write"}
    assert set(JOBS["report"]["needs"]) == set(JOBS) - {"report"}, "a new proof must reach the report"
    assert JOBS["report"]["if"] == "always() && github.ref == 'refs/heads/master'"


def test_the_weekly_and_the_nightly_each_close_only_their_own_issue():
    weekly = _runs("report")
    nightly = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
    assert "--search 'in:title \"Weekly proof\"'" in weekly and '--title "Weekly proof on master is red"' in weekly
    assert nightly.count("--search 'in:title \"Nightly check\"'") == 2, "the nightly's green must not close the weekly's red"

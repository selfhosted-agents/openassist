""".github/workflows/weekly.yml: the proof `check` cannot run in a PR's time runs on master each week, and a red run
reaches the one `ci-nightly` issue without closing the nightly's."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / "deploy")]
import release_bundle as rb  # noqa: E402  (deploy/ is on the path above)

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


def test_the_leak_scans_of_a_pr_and_of_the_weekly_read_the_one_ignore_file():
    """gitleaks reads `.gitleaksignore` from the directory it is run in, and every scan here runs at the checkout's root over `.`, with no
    config, baseline or other ignore file of its own to say otherwise. A new real secret anywhere, in an excused file too, is not in that file."""
    scans = []
    for name in ("security-scan.yml", "weekly.yml"):
        doc = yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))
        for job in doc["jobs"].values():
            found = [(name, line.strip()) for step in job.get("steps", []) for line in str(step.get("run", "")).splitlines() if '/gitleaks" ' in line]
            scans += found
            if found:
                assert not (job.get("defaults") or {}).get("run", {}).get("working-directory"), name
                assert not any("working-directory" in step for step in job["steps"]), f"{name}: a gitleaks job that runs somewhere but the root"
    assert {n for n, _ in scans} == {"security-scan.yml", "weekly.yml"} and len(scans) == 4, scans
    for name, line in scans:
        assert re.search(r' \.$', line), f"{name}: a scan of anything but `.`: {line}"
        assert not re.search(r'(^|\s)(-c|--config|-i|--gitleaks-ignore-path|-b|--baseline-path|--source)\b', line), (name, line)
    assert (REPO / ".gitleaksignore").is_file() and not (REPO / ".gitleaks.toml").exists(), "one ignore file, no config that could widen it"


def test_the_upgrade_installs_the_previous_release_from_ghcr_before_ghcr_is_pointed_at_the_runner():
    upgrade = JOBS["upgrade"]
    steps = [(step.get("name", ""), str(step.get("run", ""))) for step in upgrade["steps"]]
    install = next(i for i, (_, run) in enumerate(steps) if "releases/download/v${FROM_VERSION}/install.sh\" | bash" in run)
    written = next(i for i, (_, run) in enumerate(steps) if "upgrade_proof.py write" in run)
    standin = next(i for i, (_, run) in enumerate(steps) if "/etc/hosts" in run)
    update = next(i for i, (_, run) in enumerate(steps) if "./install.sh update --now" in run)
    checked = next(i for i, (_, run) in enumerate(steps) if "upgrade_proof.py check" in run)
    images = next(i for i, (name, _) in enumerate(steps) if name.startswith("every container now runs this commit's images"))
    assert install < written < standin < update < images < checked, "the old release is pulled from the real registry, then written to, then updated"
    assert "set -euo pipefail" in steps[install][1], "`curl | bash` hides a failed curl without pipefail"
    assert steps[install][1].index('cd "$RUNNER_TEMP"') < steps[install][1].index("curl "), (
        "install.sh takes the directory it stands in for the install when that holds a compose file, before OPENASSIST_DIR: from this checkout it would build from source")
    assert "docker compose ps -q" in steps[images][1] and "{{.Config.Image}}" in steps[images][1] and "digest-$image.txt" in steps[images][1], (
        "the update is proved by what the containers run, by digest, not by what the installer says")
    assert 'OPENASSIST_RELEASE_BASE="file://$SERVE"' in steps[update][1] and 'OPENASSIST_VERSION="$TO_VERSION"' in steps[update][1]
    assert upgrade["env"]["FROM_VERSION"] == "0.2.0" and re.fullmatch(r"\d+\.\d+\.\d+(-rc\.\d+)?", upgrade["env"]["TO_VERSION"])
    assert {k: v for k, v in upgrade["permissions"].items()} == {"contents": "read"}


def test_the_upgrade_builds_and_pushes_exactly_the_images_the_compose_file_builds():
    built = rb.built_images((REPO / "docker-compose.yml").read_text(encoding="utf-8"))
    runs = _runs("upgrade")
    for image, dockerfile in built.items():
        assert "ghcr.io/selfhosted-agents/$image:upgrade" in runs
        assert f"{image}:{dockerfile.removeprefix('deploy/').removesuffix('.Dockerfile')}" in runs, (image, dockerfile)
    assert re.search(r"for image in " + " ".join(sorted(built, key=lambda n: ("openassist", "openassist-gateway", "openassist-smokescreen").index(n))), runs)
    assert rb.REGISTRY == "ghcr.io/selfhosted-agents", "the stand-in answers to the name the bundle's compose file pins"


def test_the_arm64_job_runs_on_the_arm_runner_and_asks_health():
    arm = JOBS["arm64"]
    assert arm["runs-on"] == "ubuntu-24.04-arm"
    runs = _runs("arm64")
    assert "aarch64" in runs and "./install.sh" in runs and "{{.Architecture}}" in runs and "api/v1/health" in runs
    assert 'h["status"] == "ok" and h["ready"] is True' in runs


def test_a_red_upgrade_or_arm64_reaches_the_report():
    assert {"upgrade", "arm64"} <= set(JOBS["report"]["needs"])

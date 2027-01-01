""".github/workflows/weekly.yml: the proof `check` cannot run in a PR's time runs on master each week, and a red run
reaches the one `ci-nightly` issue without closing the nightly's."""

from __future__ import annotations

import os
import re
import subprocess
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
    assert "docker compose ps --status running -q" in steps[images][1] and "{{.Config.Image}}" in steps[images][1] and "digest-$image.txt" in steps[images][1], (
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


#: A `docker` that answers from the environment: the compose file's services, the ones running, and what image each runs.
_FAKE_DOCKER = """#!/bin/sh
case "$*" in
  "compose config --services") printf '%s\\n' $FAKE_SERVICES ;;
  "compose ps --status running --format {{.Service}}") printf '%s\\n' $FAKE_RUNNING ;;
  "compose ps --status running -q") for service in $FAKE_RUNNING; do echo "id-$service"; done ;;
  "compose ps -a") echo "the full listing" ;;
  inspect*) echo "/oa-${4#id-} ghcr.io/selfhosted-agents/openassist@$(cat "$FAKE_DIGEST")" ;;
  *) echo "unexpected docker call: $*" >&2; exit 2 ;;
esac
"""
_SERVICES = "volume-init-room volume-init-rails console sentinel vault smokescreen"
_LONG_RUNNING = "console sentinel vault smokescreen"


def _the_digest_step(tmp_path, running, digest="a" * 64):
    """The `every container now runs this commit's images` step, run as the runner runs it, against a docker that has `running` up."""
    step = next(step for step in JOBS["upgrade"]["steps"] if step.get("name", "").startswith("every container now runs this commit's images"))
    fake = tmp_path / "bin" / "docker"
    fake.parent.mkdir(exist_ok=True)
    fake.write_text(_FAKE_DOCKER, encoding="utf-8")
    fake.chmod(0o755)
    digests = tmp_path / "digests"
    digests.mkdir(exist_ok=True)
    for image in ("openassist", "openassist-gateway", "openassist-smokescreen"):
        (digests / f"digest-{image}.txt").write_text("sha256:" + "a" * 64 + "\n", encoding="utf-8")
    (tmp_path / "dir").mkdir(exist_ok=True)
    (tmp_path / "found").write_text("sha256:" + digest, encoding="utf-8")
    env = {**os.environ, "PATH": f"{fake.parent}:{os.environ['PATH']}", "RUNNER_TEMP": str(tmp_path), "OPENASSIST_DIR": str(tmp_path / "dir"),
           "FAKE_SERVICES": _SERVICES, "FAKE_RUNNING": running, "FAKE_DIGEST": str(tmp_path / "found")}
    return subprocess.run(["bash", "-c", step["run"]], env=env, capture_output=True, text=True, check=False)


def test_the_upgrade_wants_every_service_running_and_names_the_one_that_is_not(tmp_path):
    """`ps -q` lists running containers only, so one that stopped after the installer's health wait used to vanish from the check."""
    done = _the_digest_step(tmp_path, _LONG_RUNNING)
    assert done.returncode == 0, done.stdout + done.stderr
    for gone in ("console", "vault", "smokescreen"):
        done = _the_digest_step(tmp_path, " ".join(name for name in _LONG_RUNNING.split() if name != gone))
        assert done.returncode == 1 and f"not running: {gone}" in done.stdout, (gone, done.stdout, done.stderr)
    done = _the_digest_step(tmp_path, "console")
    assert done.returncode == 1 and "not running: sentinel vault smokescreen" in done.stdout, "every stopped one, by name"
    assert "volume-init" not in done.stdout.split("::error::", 1)[1], "the two services that run once and exit are not expected to be up"


def test_the_upgrade_does_not_call_a_running_service_stopped_when_grep_leaves_early(tmp_path):
    """Under `pipefail`, `printf | grep -q` fails on a match when grep exits before printf has written the rest (SIGPIPE, 141). A list longer
    than a pipe holds makes that happen every time."""
    long = " ".join(f"another-service-{n}" for n in range(4000))
    done = _the_digest_step(tmp_path, f"console sentinel smokescreen {long}")
    assert done.returncode == 1 and done.stdout.rstrip().endswith("not running: vault"), done.stdout[-300:] + done.stderr[-300:]
    assert "| grep -q" not in _runs("upgrade"), "the image check reads its list the same way"


def test_the_upgrade_still_refuses_a_running_container_that_is_not_this_commits_image(tmp_path):
    done = _the_digest_step(tmp_path, _LONG_RUNNING, digest="b" * 64)
    assert done.returncode == 1 and "is not running an image of this commit" in done.stdout, done.stdout + done.stderr

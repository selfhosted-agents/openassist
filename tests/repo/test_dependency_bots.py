"""The repository's own supply-chain checks, as files: .github/dependabot.yml, dependency-review.yml, scorecard.yml and
security-scan.yml's CodeQL triggers and zizmor job. The hygiene wall (test_workflow_hygiene.py, test_workflow_pins.py) already holds each of
these workflows to the pin, permission, checkout and timeout rules; this file holds what is specific to them."""

from __future__ import annotations

import json
import re
import subprocess
import tomllib
from pathlib import Path

import pytest
import yaml

from tests.repo.test_workflow_hygiene import _on

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"

#: The lockfile each Dependabot ecosystem keeps up, and the directory it sits in.
LOCKFILES = {"uv": ("/", "uv.lock"), "npm": ("/frontend", "package-lock.json"), "gomod": ("/gateway", "go.sum")}
MANIFESTS = {"uv.lock": "uv", "package-lock.json": "npm", "go.mod": "gomod"}


def _workflow(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def _tracked() -> list[str]:
    return subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.splitlines()


def _updates() -> dict[str, dict]:
    doc = yaml.safe_load((ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8"))
    return {entry["package-ecosystem"]: entry for entry in doc["updates"]}


# --- dependabot.yml ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("ecosystem", sorted(LOCKFILES))
def test_each_lockfile_has_one_monthly_grouped_minor_and_patch_pull_request_limited_to_two(ecosystem):
    directory, lockfile = LOCKFILES[ecosystem]
    entry = _updates()[ecosystem]
    assert entry["directory"] == directory
    assert (ROOT / directory.lstrip("/") / lockfile).is_file(), f"{directory}/{lockfile} is what this entry keeps up"
    assert entry["schedule"]["interval"] == "monthly"
    assert entry["open-pull-requests-limit"] == 2
    assert len(entry["groups"]) == 1, "one group per ecosystem: one reviewable PR a month"
    assert next(iter(entry["groups"].values()))["update-types"] == ["minor", "patch"]
    assert {"dependency-name": "*", "update-types": ["version-update:semver-major"]} in entry["ignore"], "a major is a deliberate PR"


def test_the_actions_and_image_entries_stay():
    assert {"github-actions", "docker"} <= set(_updates())


def test_every_entry_holds_a_new_release_back_a_week_at_least():
    """A release from the last few days is the one a hijacked maintainer account ships (docs/maintainers/README.md, "Dependencies")."""
    assert [name for name, entry in _updates().items() if entry.get("cooldown", {}).get("default-days", 0) < 7] == []


def test_every_tracked_lockfile_sits_in_a_directory_dependabot_keeps_up():
    """A new lockfile in a new directory needs its entry, as a new Dockerfile does."""
    updates = _updates()
    unkept = []
    for path in _tracked():
        name, parent = Path(path).name, Path(path).parent.as_posix()
        if name in MANIFESTS and updates[MANIFESTS[name]]["directory"] != ("/" if parent == "." else f"/{parent}"):
            unkept.append(path)
    assert unkept == []


# --- dependency-review.yml --------------------------------------------------------------------------------------------


def _review() -> tuple[dict, dict]:
    doc = _workflow("dependency-review.yml")
    step = next(s for s in doc["jobs"]["dependency-review"]["steps"] if str(s.get("uses", "")).startswith("actions/dependency-review-action@"))
    return doc, step["with"]


def _list(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def test_dependency_review_runs_on_every_pull_request_so_the_required_check_always_reports():
    """The ruleset requires the job named `dependency-review`. A `paths:` filter would never start it for a PR that
    changes no lockfile, and a required check that never starts is "expected" forever."""
    doc = _workflow("dependency-review.yml")
    assert set(_on(doc)) == {"pull_request"} and not (_on(doc)["pull_request"] or {}).get("paths")
    assert list(doc["jobs"]) == ["dependency-review"]
    assert doc["jobs"]["dependency-review"]["permissions"] == {"contents": "read"}
    assert "secrets." not in yaml.safe_dump(doc)


def test_dependency_review_fails_on_a_high_advisory_in_every_scope():
    _, options = _review()
    assert options["fail-on-severity"] == "high"
    assert set(_list(options["fail-on-scopes"])) == {"runtime", "development", "unknown"}


def test_the_licence_list_is_simple_ids_that_are_mit_compatible_and_has_no_copyleft():
    _, options = _review()
    allowed = _list(options["allow-licenses"])
    assert {"MIT", "BSD-3-Clause", "Apache-2.0", "ISC", "0BSD", "PSF-2.0", "MPL-2.0", "Unlicense", "CC0-1.0"} <= set(allowed)
    assert not [lic for lic in allowed if re.search(r"GPL|SSPL|BUSL|CC-BY|proprietary", lic, re.I)], allowed
    assert not [lic for lic in allowed if " AND " in lic or " OR " in lic], "the action reads simple ids; it ignores an expression"
    assert len(set(allowed)) == len(allowed)


def _satisfies(expression: str, allowed: set[str]) -> bool:
    """Whether an SPDX expression holds under a list of allowed ids: `OR` needs either side, `AND` both, as the action reads it."""
    tokens = re.findall(r"[()]|[^\s()]+", expression)
    at = [0]

    def peek():
        return tokens[at[0]] if at[0] < len(tokens) else None

    def take():
        at[0] += 1
        return tokens[at[0] - 1]

    def atom() -> bool:
        token = take()
        if token == "(":
            inner = either()
            assert take() == ")"
            return inner
        return token in allowed

    def both() -> bool:
        value = atom()
        while peek() == "AND":
            take()
            value = atom() and value
        return value

    def either() -> bool:
        value = both()
        while peek() == "OR":
            take()
            value = both() or value
        return value

    result = either()
    assert at[0] == len(tokens), f"cannot read {expression!r}"
    return result


def test_the_spdx_reading_takes_either_side_of_or_and_both_of_and():
    allowed = {"MIT", "ISC"}
    assert _satisfies("MIT", allowed) and _satisfies("MIT AND ISC", allowed) and _satisfies("MIT OR GPL-3.0-only", allowed)
    assert not _satisfies("GPL-3.0-only", allowed) and not _satisfies("MIT AND GPL-3.0-only", allowed)
    assert _satisfies("(MIT AND ISC) OR GPL-3.0-only", allowed) and not _satisfies("MIT AND (ISC OR GPL-3.0-only) AND BSD", allowed)


def _exempt() -> list[tuple[str, str]]:
    _, options = _review()
    found = [re.fullmatch(r"pkg:(pypi|npm)/([^@/]+)", purl) for purl in _list(options["allow-dependencies-licenses"])]
    assert all(found), "an exemption is a `pkg:pypi/<name>` or `pkg:npm/<name>` with no version, so a bump keeps it"
    return [(m[1], m[2]) for m in found]


def test_every_licence_in_the_npm_lockfile_is_listed_or_its_package_is_exempt():
    """The npm lockfile declares a licence per package; uv.lock and go.sum declare none, so the Python and Go trees are read
    from GitHub's dependency graph (the reasons are in dependency-review.yml)."""
    _, options = _review()
    allowed, exempt = set(_list(options["allow-licenses"])), {name for eco, name in _exempt() if eco == "npm"}
    lock = json.loads((ROOT / "frontend" / "package-lock.json").read_text(encoding="utf-8"))["packages"]
    refused = {path.split("node_modules/")[-1]: meta["license"] for path, meta in lock.items()
               if path and "license" in meta and path.split("node_modules/")[-1] not in exempt
               and not _satisfies(str(meta["license"]), allowed)}
    assert refused == {}, "decide each in the PR that adds it: list the licence, or exempt the package in dependency-review.yml with its reason"


def test_an_exemption_names_a_package_the_lockfiles_still_hold():
    python = {re.sub(r"[-_.]+", "-", p["name"]).lower() for p in tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))["package"]}
    npm = {path.split("node_modules/")[-1] for path in json.loads((ROOT / "frontend" / "package-lock.json").read_text(encoding="utf-8"))["packages"]}
    stale = [f"{eco}/{name}" for eco, name in _exempt() if name not in (python if eco == "pypi" else npm)]
    assert stale == [], "a package that left the lock keeps no exemption"


def test_every_exemption_has_its_reason_in_the_workflows_header():
    text = (WORKFLOWS / "dependency-review.yml").read_text(encoding="utf-8")
    header = text[: text.index("\nname:")]
    assert [name for _, name in _exempt() if not re.search(rf"^#\s+{re.escape(name)}\s", header, re.M)] == []


# --- scorecard.yml ----------------------------------------------------------------------------------------------------


def test_scorecard_runs_weekly_and_on_master_and_nothing_a_stranger_causes():
    doc = _workflow("scorecard.yml")
    assert set(_on(doc)) == {"schedule", "push"}
    assert _on(doc)["push"] == {"branches": ["master"]}
    assert len(_on(doc)["schedule"]) == 1 and len(_on(doc)["schedule"][0]["cron"].split()) == 5
    assert re.fullmatch(r"\S+ \S+ \S+ \S+ [0-6]", _on(doc)["schedule"][0]["cron"]), "weekly: one day of the week, not every day"


def test_scorecard_job_holds_the_two_writes_scorecard_needs_and_nothing_else():
    doc = _workflow("scorecard.yml")
    assert doc["permissions"] == {}
    assert "env" not in doc and "defaults" not in doc, "Scorecard's publishing rules refuse a top-level env or defaults"
    job = doc["jobs"]["analysis"]
    assert job["permissions"] == {"security-events": "write", "id-token": "write"}
    assert "env" not in job and "defaults" not in job and "container" not in job and "services" not in job
    assert job["runs-on"] == "ubuntu-latest"


def test_scorecard_job_runs_only_the_four_actions_its_publishing_rules_allow_and_no_script():
    steps = _workflow("scorecard.yml")["jobs"]["analysis"]["steps"]
    assert all("run" not in step for step in steps), "a `run` step is refused in a job that publishes"
    assert {step["uses"].split("@")[0] for step in steps} == {
        "actions/checkout", "ossf/scorecard-action", "actions/upload-artifact", "github/codeql-action/upload-sarif"}
    scorecard = next(s for s in steps if s["uses"].startswith("ossf/scorecard-action@"))
    assert scorecard["with"]["results_format"] == "sarif" and scorecard["with"]["publish_results"] is True


# --- security-scan.yml ------------------------------------------------------------------------------------------------


def test_codeql_scans_master_on_each_push_and_weekly_as_well_as_each_pull_request():
    """A PR's scan reads only around what it changed; master's own scan is the baseline its alerts are compared with."""
    doc = _workflow("security-scan.yml")
    assert {"pull_request", "push", "schedule"} <= set(_on(doc))
    assert _on(doc)["push"] == {"branches": ["master"]}
    assert len(_on(doc)["schedule"]) == 1
    assert re.fullmatch(r"\S+ \S+ \S+ \S+ [0-6]", _on(doc)["schedule"][0]["cron"]), "weekly: one day of the week, not every day"
    assert "if" not in doc["jobs"]["codeql"] or "event_name" not in doc["jobs"]["codeql"]["if"], "the job runs on every trigger"
    assert doc["jobs"]["gitleaks"]["if"] == "github.event_name == 'pull_request'", "weekly.yml scans every commit; a push has no PR range"


def test_a_new_pull_request_cancels_its_own_older_scan_but_master_s_scan_runs_to_the_end():
    concurrency = _workflow("security-scan.yml")["concurrency"]
    assert "github.ref" in concurrency["group"]
    assert concurrency["cancel-in-progress"] == "${{ github.event_name == 'pull_request' }}", (
        "a cancelled master scan leaves the baseline one push behind")


def _holders(permission: str) -> set[tuple[str, str]]:
    found = set()
    for path in sorted(WORKFLOWS.glob("*.y*ml")):
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        for name, job in doc["jobs"].items():
            if isinstance(job.get("permissions"), dict) and job["permissions"].get(permission) == "write":
                found.add((path.name, name))
    return found


def test_the_jobs_that_may_upload_code_scanning_results_or_mint_an_oidc_token_are_named():
    """A new holder of either write is a decision, so it is a line here."""
    assert _holders("security-events") == {("security-scan.yml", "codeql"), ("scorecard.yml", "analysis")}
    assert _holders("id-token") == {("docs.yml", "deploy"), ("release.yml", "images"), ("release.yml", "bundle"), ("scorecard.yml", "analysis")}


# --- zizmor -----------------------------------------------------------------------------------------------------------


def test_zizmor_lints_the_workflows_in_security_scan_at_a_pinned_release_and_fails_on_high_only():
    job = _workflow("security-scan.yml")["jobs"]["zizmor"]
    assert job["permissions"] == {"contents": "read"} and job["runs-on"] == "ubuntu-latest"
    step = next(s for s in job["steps"] if str(s.get("uses", "")).startswith("zizmorcore/zizmor-action@"))
    options = step["with"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", options["version"]), "an exact release, never `latest`: a new audit arrives as a reviewed bump"
    assert options["min-severity"] == "high"
    assert options["advanced-security"] is False, "no SARIF, so no security-events write on this job"
    assert options["inputs"] == ".github"


# --- config/vendors.json and the interpreter floor ----------------------------------------------------------------------


def test_the_vendor_registry_carries_no_sweep_date_nothing_enforces():
    registry = json.loads((ROOT / "config" / "vendors.json").read_text(encoding="utf-8"))
    assert not {"swept", "sweep_interval_days"} & set(registry), "the monthly Dependabot PRs are the sweep"

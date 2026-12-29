""".github/workflows/deps-scan.yml and tools/deps_scan_summary.py: the scan runs hosted with a read-only token and no
secret, the summary counts findings (smoke), and a missing or cut report is never read as clean."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
DOC = yaml.safe_load((REPO / ".github" / "workflows" / "deps-scan.yml").read_text(encoding="utf-8"))
JOB = DOC["jobs"]["scan"]

_SPEC = importlib.util.spec_from_file_location("deps_scan_summary", REPO / "tools" / "deps_scan_summary.py")
summary = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(summary)


def test_it_runs_hosted_with_a_read_only_token_and_no_secret():
    assert JOB["runs-on"] == "ubuntu-latest"
    assert DOC["permissions"] == JOB["permissions"] == {"contents": "read"}
    assert "secrets." not in yaml.safe_dump(DOC)


def _reports(tmp_path: Path) -> Path:
    (tmp_path / "pip-audit.json").write_text(json.dumps({"dependencies": [
        {"name": "certifi", "version": "1", "vulns": [{"id": "PYSEC-1"}, {"id": "PYSEC-1"}]},
        {"name": "clean", "version": "1", "vulns": []}]}))
    (tmp_path / "npm-audit.json").write_text(json.dumps({"vulnerabilities": {"lodash": {"severity": "high"}}}))
    called = {"module": "stdlib", "package": "net/http", "function": "Do"}
    stream = [{"config": {}}, {"finding": {"osv": "GO-1", "trace": [{"module": "stdlib"}]}},
              {"finding": {"osv": "GO-1", "trace": [called]}}, {"finding": {"osv": "GO-2", "trace": [{"module": "m"}]}}]
    (tmp_path / "govulncheck.json").write_text("\n".join(json.dumps(m, indent=2) for m in stream))
    return tmp_path


def test_the_summary_counts_each_scanners_findings_once_and_totals_them(tmp_path):
    text = summary.summarize(_reports(tmp_path))
    assert "### Python (pip-audit, dev included): 1" in text and "- certifi 1: PYSEC-1" in text
    assert "### npm (npm audit, dev included): 1" in text and "- lodash: high" in text
    assert "### Go (govulncheck, called symbols): 1" in text and "- GO-1 in stdlib" in text  # GO-2 is not called
    assert "**Findings: 3**" in text


@pytest.mark.parametrize("body", ["", "not json", '{"dependencies": [', '{"config": {}}\n{"finding": {"osv": "GO-1", "tr'])
def test_a_missing_or_truncated_report_is_said_not_counted_as_clean(tmp_path, body):
    for name in ("pip-audit.json", "npm-audit.json", "govulncheck.json"):
        (tmp_path / name).write_text(body)
    assert summary.summarize(tmp_path).count("no usable report") == 3
    assert summary.summarize(tmp_path / "missing").count("no usable report") == 3


def test_fail_exits_1_on_a_finding_or_an_unreadable_report_and_0_on_clean_reports(tmp_path, capsys):
    for folder in ("found", "again"):
        (tmp_path / folder).mkdir()
    assert summary.main([str(_reports(tmp_path / "found")), "--fail"]) == 1
    assert summary.main([str(tmp_path / "missing"), "--fail"]) == 1, "no report is no evidence of clean"
    clean = tmp_path / "clean"
    clean.mkdir()
    (clean / "pip-audit.json").write_text(json.dumps({"dependencies": []}))
    (clean / "npm-audit.json").write_text(json.dumps({"vulnerabilities": {}}))
    (clean / "govulncheck.json").write_text(json.dumps({"config": {}}))
    assert summary.main([str(clean), "--fail"]) == 0
    assert summary.main([str(_reports(tmp_path / "again"))]) == 0, "without --fail it only reports"


@pytest.mark.parametrize("name, doc", [
    ("pip-audit.json", {"dependencies": None}),
    ("pip-audit.json", {"dependencies": [{"name": "x", "version": "1", "vulns": [None]}]}),
    ("pip-audit.json", {"dependencies": [{"name": "x", "version": "1", "vulns": None}]}),
    ("pip-audit.json", {"dependencies": ["x"]}),
    ("npm-audit.json", {"vulnerabilities": None}),
    ("npm-audit.json", {"vulnerabilities": {"lodash": None}}),
])
def test_a_report_of_another_shape_fails_the_run_instead_of_reading_as_clean(tmp_path, name, doc, capsys):
    (tmp_path / "pip-audit.json").write_text(json.dumps({"dependencies": []}))
    (tmp_path / "npm-audit.json").write_text(json.dumps({"vulnerabilities": {}}))
    (tmp_path / "govulncheck.json").write_text(json.dumps({"config": {}}))
    assert summary.main([str(tmp_path), "--fail"]) == 0
    (tmp_path / name).write_text(json.dumps(doc))
    assert summary.main([str(tmp_path), "--fail"]) == 1


def test_the_audits_cover_dev_tools_and_the_sboms_only_what_ships():
    runs = {step.get("name"): step.get("run", "") for step in JOB["steps"]}
    assert "--all-groups" in runs["Python"] and "--no-dev" not in runs["Python"]
    assert "--omit=dev" not in runs["npm"], "a dev advisory (@vitest/mocker, #10) must reach the maintainer"
    assert "--no-dev" in runs["Python SBOM"] and "--omit=dev" in runs["npm SBOM"]


def test_an_open_advisory_fails_every_run_but_a_pull_requests_after_the_reports_are_uploaded():
    steps = JOB["steps"]
    last = steps[-1]
    assert last["run"].strip().endswith("python3 tools/deps_scan_summary.py reports --fail > /dev/null")
    (go,) = [s for s in steps if s.get("name") == "Go"]
    assert go["id"] == "go" and last["env"]["GO_SCAN"] == "${{ steps.go.outcome }}"
    assert 'if [ "$GO_SCAN" != success ]; then' in last["run"], "govulncheck writes its config before it scans"
    assert last["if"] == "always() && github.event_name != 'pull_request'"
    assert all("continue-on-error" not in step for step in steps[-1:])
    assert [s.get("uses", "").split("@")[0] for s in steps[-3:-1]] == ["actions/upload-artifact"] * 2

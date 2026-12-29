"""`.github/CODEOWNERS` is the list of security paths `CONTRIBUTING.md` holds to a second review pass and a
rollback note."""

from __future__ import annotations

import fnmatch
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import repo_sets  # noqa: E402  (a script directory, not a package)

TEAM = "@selfhosted-agents/maintainers"
#: Security paths beyond the critical set: the workload broker, the attack catalogue, the workflows, the API contract, and
#: what judges or lands a PR or installs a release.
EXTRA = ("/core/workload/", "/security/", "/.github/", "/contracts/",
         "/tools/", "/Makefile", "/install.sh", "/deploy/no-identity.py")


def _rules(text: str) -> dict[str, list[str]]:
    rows = [line.split() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    return {row[0]: row[1:] for row in rows}


def _owned(path: str, patterns: list[str]) -> bool:
    for pattern in patterns:
        if pattern.endswith("/") and ("/" + path).startswith(pattern):
            return True
        target = "/" + path if pattern.startswith("/") else Path(path).name
        if fnmatch.fnmatchcase(target, pattern):
            return True
    return False


def _tracked() -> list[str]:
    return subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.splitlines()


def test_every_line_is_owned_by_the_team_and_names_something_tracked():
    rules = _rules((ROOT / ".github" / "CODEOWNERS").read_text(encoding="utf-8"))
    files = _tracked()
    for pattern, owners in rules.items():
        assert owners == [TEAM], pattern
        assert any(_owned(f, [pattern]) for f in files), f"{pattern} matches no tracked file"
    assert set(EXTRA) <= set(rules)


def test_every_critical_file_is_a_security_path():
    patterns = list(_rules((ROOT / ".github" / "CODEOWNERS").read_text(encoding="utf-8")))
    missed = [f for f in _tracked() if repo_sets.is_critical(f) and not _owned(f, patterns)]
    assert not missed, f"critical paths CODEOWNERS does not cover: {missed[:10]}"


def test_the_check_notices_a_missing_path():
    patterns = [p for p in _rules((ROOT / ".github" / "CODEOWNERS").read_text(encoding="utf-8")) if p != "/core/security/"]
    assert not _owned("core/security/approvals.py", patterns)                     # control: the cut line is felt
    assert _owned("deploy/gateway.Dockerfile", patterns) and _owned("docker-compose.yml", patterns)

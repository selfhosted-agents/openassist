"""`.gitleaksignore` excuses only the first commit's reviewed fixtures: a fingerprint names a commit, so a line for any other
commit would let a new secret through the weekly history scan and the PR scan alike."""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _first_commits() -> set[str]:
    out = subprocess.run(["git", "rev-list", "--max-parents=0", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True)
    return set(out.stdout.split())


def test_every_excused_finding_is_in_the_first_commit():
    lines = [ln for ln in (ROOT / ".gitleaksignore").read_text(encoding="utf-8").splitlines() if ln and not ln.startswith("#")]
    assert lines, "the first commit's fixtures are listed"
    first = _first_commits()
    stray = [ln for ln in lines if ln.split(":", 1)[0] not in first or ln.count(":") < 3]
    assert not stray, f"only the first commit's findings may be excused: {stray}"

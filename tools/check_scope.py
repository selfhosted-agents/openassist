#!/usr/bin/env python3
"""check_scope.py [--all] [--lanes]: the part of the Python suite `make check` leaves out for this change, as a pytest marker suffix.

Prints ` and not tooling and not bench`, part of it, or nothing, for the Makefile to append to `not real_engine`; says on
stderr why. The change is every path that differs from the merge base with origin/master, committed or not. In a PR check
that is the PR merged with master, so a PR touching tools/repo_sets.py runs the tooling tests. No merge
base, no git, `--all` or OPENASSIST_CHECK_ALL=1: nothing is left out. The sets are in tools/repo_sets.py. A crash prints
nothing, and nothing left out is the safe side. `--lanes` prints instead which of ci.yml's toolchain lanes a pull request
needs (`repo_sets.ci_lanes`), one `name=true|false` line each for $GITHUB_OUTPUT, then the PR tier's Python test paths
(`tests=`), their marker expression (`marks=`), whether the Go suite runs (`gosuite=`) and the journey (`journey=`).

CI RUNS `--lanes` FROM THE BASE BRANCH'S COPY of this file and repo_sets.py, in the PR's checkout: a PR cannot choose its
own lanes or tests by editing them.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import repo_sets  # noqa: E402  (a sibling module; this runs as a script, not from a package)

BASE = "origin/master"


def changed_paths(repo: Path, base: str = BASE) -> list[str] | None:
    """Every path changed since the merge base of `base` and HEAD, committed, staged, unstaged or untracked; both sides of
    a rename. None when there is no merge base (or no git)."""
    def git(*args: str) -> list[str]:
        out = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout
        return [p for p in out.split("\0") if p]
    try:
        merge_base = git("merge-base", base, "HEAD")[0].strip()
        return sorted({*git("diff", "--no-renames", "--name-only", "-z", merge_base, "HEAD"),
                       *git("diff", "--no-renames", "--name-only", "-z", "HEAD"),
                       *git("ls-files", "--others", "--exclude-standard", "-z")})
    except (subprocess.CalledProcessError, OSError, IndexError):
        return None


def lanes(argv: list[str]) -> int:
    """`--lanes`: ci.yml's lanes for this change, as `name=true|false` lines for $GITHUB_OUTPUT; says on stderr why."""
    forced = "--all" in argv or os.environ.get("OPENASSIST_CHECK_ALL") == "1"
    changed = None if forced else changed_paths(Path.cwd())
    chosen = repo_sets.ci_lanes(changed)
    off = [name for name, on in chosen.items() if not on]
    tests = repo_sets.pr_tests(changed, Path.cwd())
    print(f"check: {'every lane runs' if not off else 'left out, nothing changed needs them: ' + ', '.join(off)}; "
          f"python tests: {' '.join(tests)}", file=sys.stderr)
    print("".join(f"{name}={'true' if on else 'false'}\n" for name, on in chosen.items()), end="")
    print(f"tests={' '.join(tests)}\nmarks={repo_sets.pr_marks(changed)}\n"
          f"gosuite={'true' if repo_sets.pr_go_suite(changed) else 'false'}\n"
          f"journey={'true' if repo_sets.pr_journey(changed) else 'false'}")
    return 0


def main(argv: list[str]) -> int:
    if "--lanes" in argv:
        return lanes(argv)
    forced = "--all" in argv or os.environ.get("OPENASSIST_CHECK_ALL") == "1"
    changed = None if forced else changed_paths(Path.cwd())
    skips = repo_sets.check_skips(changed)
    if forced:
        why = "check-all: every test runs"
    elif changed is None:
        why = f"no merge base with {BASE}: every test runs"
    elif skips:
        why = (f"the {' and '.join(skips)} tests are left out: nothing changed since {BASE} touches their paths "
               f"(tools/repo_sets.py); `make check-all` runs them")
    else:
        why = "the change touches tooling or bench paths: every test runs"
    print(f"check: {why}", file=sys.stderr)
    print("".join(f" and not {marker}" for marker in skips))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

"""Every script under `tools/` and `deploy/` is run by something the repository keeps: a make target, a workflow, the
compose file or a Dockerfile, `install.sh`, another script, the product, or a test that drives it.

A script nothing runs is a one-off that outlived its task. It belongs in the author's scratch space, not here: an
untested script is a promise nobody keeps, and a reader cannot tell it from the ones that carry the build. A mention
in prose does not count, because docs describe callers rather than being one. Give the script a make target or a
test, or leave it out of the change.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIRS = ("tools", "deploy")
SCRIPT_SUFFIXES = (".py", ".sh", ".mjs", ".js", ".ts")
#: Where a caller lives. Not `docs/` or any `.md`: prose names callers, it is not one.
CALLERS = ("Makefile", ".github/workflows", "docker-compose.yml", "install.sh", "deploy", "tools", "tests", "core",
           "gateway", "hostd", "frontend/package.json")


def _tracked(*paths: str) -> list[str]:
    out = subprocess.run(["git", "-C", str(ROOT), "ls-files", "--", *paths], capture_output=True, text=True, check=True)
    return [line for line in out.stdout.splitlines() if line]


def is_entry_point(path: Path) -> bool:
    """A file someone runs, as against a module its siblings import."""
    if path.suffix == ".sh" or os.access(path, os.X_OK):
        return True
    return path.suffix == ".py" and "__main__" in path.read_text(encoding="utf-8", errors="replace")


def names_for(relative: str) -> tuple[str, ...]:
    """The ways a caller refers to a script: its path, its file name, or its dotted module path (`python -m`)."""
    stem = relative.rsplit(".", 1)[0]
    if stem.endswith("/__main__"):
        package = stem.rsplit("/", 1)[0]
        return (relative, package, package.replace("/", "."))
    return (relative, relative.rsplit("/", 1)[-1], stem.replace("/", "."))


def _callers_text() -> dict[str, str]:
    files = [f for f in _tracked(*CALLERS) if not f.endswith(".md")]
    return {f: (ROOT / f).read_text(encoding="utf-8", errors="replace") for f in files if (ROOT / f).is_file()}


def uncalled(scripts: list[str], texts: dict[str, str]) -> list[str]:
    return [s for s in scripts
            if not any(name in text for name in names_for(s) for caller, text in texts.items() if caller != s)]


def test_every_script_under_tools_and_deploy_has_a_caller():
    scripts = [f for f in _tracked(*SCRIPT_DIRS) if f.endswith(SCRIPT_SUFFIXES) and is_entry_point(ROOT / f)]
    assert scripts, "found no scripts: the walk is broken, not the tree clean"
    orphans = uncalled(scripts, _callers_text())
    assert not orphans, (f"nothing runs {orphans}: give each a make target or a test that drives it, or keep it out of "
                         "the repository (scratch space, not tools/)")


def test_a_script_only_prose_mentions_counts_as_uncalled():
    texts = {"Makefile": "test:\n\tpython3 tools/kept.py\n", "deploy/x.Dockerfile": "COPY deploy/served.sh /x\n"}
    assert uncalled(["tools/kept.py", "deploy/served.sh", "tools/once.py"], texts) == ["tools/once.py"]
    assert uncalled(["tools/self.py"], {"tools/self.py": "python tools/self.py"}) == ["tools/self.py"]
    assert names_for("tools/grid/__main__.py") == ("tools/grid/__main__.py", "tools/grid", "tools.grid")

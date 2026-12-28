"""Every script under `tools/` and `deploy/` is run by something the repository keeps: a make target, a workflow, the
compose file or a Dockerfile, `install.sh`, another script, the product, or a test that drives it.

A script nothing runs is a one-off that outlived its task. It belongs in the author's scratch space, not here: an
untested script is a promise nobody keeps, and a reader cannot tell it from the ones that carry the build. A mention
in prose does not count, because docs describe callers rather than being one. Give the script a make target or a
test, or leave it out of the change.
"""

from __future__ import annotations

import os
import re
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
    """The ways a caller anywhere refers to a script: its path, or its dotted module path (`python -m`)."""
    stem = relative.rsplit(".", 1)[0]
    if stem.endswith("/__main__"):
        package = stem.rsplit("/", 1)[0]
        return (relative, package, package.replace("/", "."))
    return (relative, stem.replace("/", "."))


_SLASH_COMMENTS = (".ts", ".tsx", ".js", ".mjs", ".go")


def code_of(caller: str, text: str) -> str:
    """The caller without its comments: a comment, like a help line, names a script but does not run it."""
    mark = r"//" if caller.endswith(_SLASH_COMMENTS) else r"#(?!!)"
    return "\n".join(re.sub(rf"(^|\s){mark}.*$", "", line) for line in text.splitlines())


def _callers_text() -> dict[str, str]:
    files = [f for f in _tracked(*CALLERS) if not f.endswith(".md")]
    return {f: code_of(f, (ROOT / f).read_text(encoding="utf-8", errors="replace")) for f in files if (ROOT / f).is_file()}


def _calls(script: str, caller: str, text: str) -> bool:
    if caller == script:
        return False
    if any(name in text for name in names_for(script)):
        return True
    # A bare file name is a sibling's call (`$(dirname "$0")/x.sh`); from anywhere else it may be another `x.sh`.
    folder, base = script.rsplit("/", 1)
    return caller.rsplit("/", 1)[0] == folder and re.search(rf"(?<![\w.-]){re.escape(base)}\b", text) is not None


def uncalled(scripts: list[str], texts: dict[str, str]) -> list[str]:
    return [s for s in scripts if not any(_calls(s, caller, text) for caller, text in texts.items())]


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


def test_a_help_line_or_comment_naming_a_script_is_not_a_caller():
    make = "bench-keys:  ## regenerate with tools/bench/keys.py\n# tools/bench/keys.py writes the fixture\n"
    assert uncalled(["tools/bench/keys.py"], {"Makefile": code_of("Makefile", make)}) == ["tools/bench/keys.py"]
    ts = "// see tools/gen.mjs\nconst x = 1;\n"
    assert uncalled(["tools/gen.mjs"], {"frontend/vite.config.ts": code_of("frontend/vite.config.ts", ts)}) == [
        "tools/gen.mjs"]
    assert code_of("install.sh", "#!/bin/sh\nrun tools/a.sh  # then tools/b.sh\n") == "#!/bin/sh\nrun tools/a.sh "


def test_a_bare_file_name_counts_only_from_the_same_folder():
    sibling = {"deploy/up.sh": 'exec "$(dirname "$0")/seed.sh"\n'}
    assert uncalled(["deploy/seed.sh"], sibling) == []
    elsewhere = {"tools/other/run.sh": "./seed.sh\n"}
    assert uncalled(["deploy/seed.sh"], elsewhere) == ["deploy/seed.sh"]
    assert uncalled(["deploy/seed.sh"], {"deploy/up.sh": "reseed.sh\n"}) == ["deploy/seed.sh"]

"""The path sets `make check` and the CODEOWNERS test agree on. One home, no copies."""
from __future__ import annotations

import fnmatch
import posixpath

#: The critical set: every path here is a security path in `.github/CODEOWNERS` (tests/repo/test_codeowners.py), so a change
#: touching one gets a second review pass at the same head (`docs/maintainers/README.md`, "Review"). Nothing enforces it: no
#: tool reads `is_critical`. Every entry must exist (tests/tools/test_repo_sets.py), so a path that leaves the tree leaves this list too.
CRITICAL_DIRS = (
    "gateway/", "hostd/", "core/security/", "core/sandbox/", "core/sandbox/runner/",
    "core/db/schema/", "core/rooms/",
    "core/plugins/", "config/plugins/", "core/rooms/bridge/", "core/spaces/",
)
#: Exact paths, or a `*` pattern.
CRITICAL_FILES = ("config/policy.json", "core/api/v1/plugins*.py", "core/api/v1/spaces.py", "config/risk-profile.json",
                  "core/api/v1/roomdoor*.py", "core/memory/adapters/remote.py")
#: Matched inside a file name anywhere in the tree (compose files, Dockerfiles).
CRITICAL_NAME_PARTS = ("docker-compose", "Dockerfile")

#: Derived files, never hand-edited: the exact path, or a directory ending in `/`, -> the
#: command that regenerates it.
GENERATED: dict[str, str] = {}


def covers(generated: str, path: str) -> bool:
    """Whether `path` is the generated path itself, or inside it when it is a directory."""
    return path == generated or (generated.endswith("/") and path.startswith(generated))


def is_generated(path: str) -> bool:
    return any(covers(g, path) for g in GENERATED)


def is_critical(path: str) -> bool:
    """Whether a change touching `path` (repo-relative, `/`-separated) is in the critical set."""
    return (path.startswith(CRITICAL_DIRS)
            or any(fnmatch.fnmatchcase(path, pattern) for pattern in CRITICAL_FILES)
            or any(part in posixpath.basename(path) for part in CRITICAL_NAME_PARTS))


#: The tests of this repository's own tooling: the soak, the benches and the workflows. tests/conftest.py marks them
#: `tooling`. They cover no product line,
#: so `make check` leaves them out unless the change touches TOOLING_PATHS; `make check-all` and the nightly (`make test`) run
#: them. A tooling test missing from this list just runs in every check. tests/tools/test_check_scope.py pins every entry.
TOOLING_TESTS = (
    "tests/repo/test_check_full_workflow.py", "tests/repo/test_deps_scan_workflow.py",
    "tests/repo/test_journey_full_workflow.py", "tests/repo/test_workflow_agents.py",
    "tests/repo/test_workflow_pins.py",
    "tests/tools/test_longchat.py", "tests/tools/test_soak_memory.py",
    "tests/tools/test_turn_bench.py",
)
#: A change touching one of these runs the tooling tests: their subjects, and the tests themselves. An entry ending in `/` is a
#: directory. A product change that breaks a tooling test (tools/soak_memory.py imports core/memory) is caught by the nightly.
TOOLING_PATHS = ("tools/", ".github/", "deploy/reset.sh", "deploy/restore.sh", "deploy/ui_journeys.py", *TOOLING_TESTS)

#: The memory recall bench's quality floors: minutes of index building (one test alone takes ~170 s). tests/conftest.py marks
#: them `bench`; `make check` leaves them out unless the change touches BENCH_PATHS, which include the retrieval they measure.
BENCH_TESTS = ("tests/memory/test_memory_bench.py", "tests/memory/test_memory_bench_hybrid.py")
BENCH_PATHS = ("tools/bench/", "tests/fixtures/memory-bench/", "core/memory/", "core/views/eval/memory_bench_baseline.json",
               *BENCH_TESTS)

#: A change to how the suite is chosen or run runs every test: the selection itself, pytest's config and the dependencies.
CHECK_ALL_PATHS = ("Makefile", "pyproject.toml", "uv.lock", "tests/conftest.py", "tools/repo_sets.py", "tools/check_scope.py")

#: The marker `make check` may leave out -> the paths whose change keeps it in.
CHECK_SKIPPABLE = {"tooling": TOOLING_PATHS, "bench": BENCH_PATHS}


def check_skips(changed: list[str] | None) -> tuple[str, ...]:
    """The markers `make check` leaves out for a change touching `changed` (repo-relative paths). None means the change is
    unknown (no merge base), and an unknown change leaves out nothing."""
    if changed is None or any(covers(p, path) for p in CHECK_ALL_PATHS for path in changed):
        return ()
    return tuple(marker for marker, paths in CHECK_SKIPPABLE.items()
                 if not any(covers(p, path) for p in paths for path in changed))


# ------------------------------------------------------------------------------------------------- CI lanes
#: A pull request's paths that are only prose: they need the identity sweep and the repository tests (the docs rules live in
#: tests/repo), never a toolchain. A file under .github/ other than a template is a workflow, so it is not prose.
DOCS_PREFIXES = ("docs/",)
DOCS_FILES = ("mkdocs.yml", "LICENSE")
FRONTEND_PREFIX = "frontend/"
GO_PREFIX = "gateway/"
CI_LANES = ("frontend", "go", "python")


def is_docs(path: str) -> bool:
    """Prose no toolchain reads: docs/, the issue and PR templates, and a `.md` at the root or under .github/. A `.md`
    anywhere else is an input (a bundled skill's SKILL.md is hashed and parsed by core/skills/bundled.py)."""
    if path.startswith((".github/ISSUE_TEMPLATE/", ".github/PULL_REQUEST_TEMPLATE")):
        return True
    if path.startswith(".github/"):
        return path.endswith(".md") and "/workflows/" not in path
    return path.startswith(DOCS_PREFIXES) or path in DOCS_FILES or (path.endswith(".md") and "/" not in path)


def ci_lanes(changed: list[str] | None) -> dict[str, bool]:
    """Which of ci.yml's toolchain lanes a pull request touching `changed` runs; the identity sweep and tests/repo always run.

    The frontend lane (npm, eslint, build, vitest) runs for frontend/ and for anything but prose and gateway/: a Python
    file's move has broken a frontend test. The Go lane runs for gateway/ and for anything but prose and frontend/. The
    Python lane (ruff, imports, openapi, the contract tests) runs for anything but prose and gateway/. None (the change
    cannot be read) runs every lane."""
    if changed is None:
        return dict.fromkeys(CI_LANES, True)
    code = [path for path in changed if not is_docs(path)]
    other = [path for path in code if not path.startswith((FRONTEND_PREFIX, GO_PREFIX))]
    frontend = any(path.startswith(FRONTEND_PREFIX) for path in code)
    go = any(path.startswith(GO_PREFIX) for path in code)
    return {"frontend": frontend or bool(other), "go": go or bool(other), "python": frontend or bool(other)}

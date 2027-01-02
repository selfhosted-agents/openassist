"""The path sets `make check` and the CODEOWNERS test agree on. One home, no copies."""
from __future__ import annotations

import ast
import fnmatch
import posixpath
import re
from pathlib import Path

#: The critical set: every path here is a security path in `.github/CODEOWNERS` (tests/repo/test_codeowners.py), so a change
#: touching one gets a second review pass at the same head (`docs/maintainers/README.md`, "Review"). Nothing enforces it: no
#: tool reads `is_critical`. Every entry must exist (tests/tools/test_repo_sets.py), so a path that leaves the tree leaves this list too.
CRITICAL_DIRS = (
    "gateway/", "hostd/", "core/security/", "core/sandbox/", "core/sandbox/runner/",
    "core/db/schema/", "core/rooms/",
    "core/plugins/", "config/plugins/", "core/rooms/bridge/", "core/spaces/", "core/db/backup/",
)
#: Exact paths, or a `*` pattern.
CRITICAL_FILES = ("config/policy.json", "core/api/v1/plugins*.py", "core/api/v1/spaces.py", "config/risk-profile.json",
                  "core/api/v1/roomdoor*.py", "core/memory/adapters/remote.py", "core/api/v1/approval*.py", "core/api/v1/backup.py",
                  "deploy/backup.sh", "deploy/restore.sh", "deploy/archive_members.py")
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


# ------------------------------------------------------------------------------------------- a pull request's tests
#: The Python tests every pull request runs, whatever it touches: the repository's rules (the docs guards among them), its
#: layering, its settings and its contracts (the Python-gateway broker test among them).
PR_TESTS = ("tests/architecture", "tests/contract", "tests/repo", "tests/settings")
#: The whole Python suite, for a change with no area of its own.
WHOLE_SUITE = ("tests",)
#: A path prefix -> the test folders a change under it runs beside PR_TESTS; `None` runs the whole suite. The default for
#: `core/<pkg>/` and `tests/<dir>/` is `tests/<pkg>` or `tests/<dir>` when that folder exists, else the whole suite; a path
#: matching nothing runs the whole suite too. The frontend is vitest's and the gateway Go's, so neither adds a folder.
AREA_TESTS: dict[str, tuple[str, ...] | None] = {
    "gateway/vocabulary/": None,  # core/vocabulary.py reads it; before `gateway/`, as the first match wins
    "frontend/": (), "gateway/": (), ".github/": (), "contracts/": (),
    "hostd/": ("tests/hostd",), "security/": ("tests/security",), "plugins/": ("tests/plugins",),
    "examples/": ("tests/examples",), "tools/": ("tests/tools",), "config/": ("tests/config",),
    "deploy/": ("tests/deploy",), "install.sh": ("tests/deploy",), "docker-compose.yml": ("tests/deploy",),
    ".env.example": ("tests/deploy",), ".dockerignore": ("tests/deploy",),
    ".editorconfig": (), ".gitattributes": (), ".gitignore": (), ".gitleaksignore": (),
    "tests/fixtures/": None,
}
#: A change under one of these runs the gateway's Go suite (`make test-go`) on its pull request: the gateway, and what its
#: tests read from outside it (the shipped policy and plugins, the contracts and their vectors, the uid table).
GO_SUITE_PATHS = ("gateway/", "config/", "contracts/", "deploy/uids.table")
#: A test folder's name that may go into a step's output and a pytest command line: no space, no line break.
_FOLDER = re.compile(r"[A-Za-z0-9_.-]+")
#: A dotted name as it is spelled in a string: `core.api.door._serve` in a `monkeypatch.setattr` or a `mock.patch`.
_DOTTED = re.compile(r"(?<!\w)[A-Za-z_]\w*(?:\.\w+)+")     # from a word's start only: inside a long word, each start would scan to its end
#: The test files a change may add beyond its areas' folders, for the tests that import what it changed (`_importers`). More
#: means the change reaches something most tests use (a base module, a package `__init__`), so the whole suite runs: the
#: PR tier would cost as much and miss less.
IMPORTER_LIMIT = 60


def _area(path: str, repo: Path) -> tuple[str, ...] | None:
    if any(covers(p, path) for p in CHECK_ALL_PATHS):
        return None
    for prefix, tests in AREA_TESTS.items():
        if covers(prefix, path):
            return tests
    parts = path.split("/")
    if len(parts) > 2 and parts[0] in ("core", "tests") and _FOLDER.fullmatch(parts[1]) and (repo / "tests" / parts[1]).is_dir():
        return (f"tests/{parts[1]}",)
    return None


def _bound(source: bytes) -> set[str] | None:
    """The names a module binds, at any depth: a function, a class, an import or an assignment. None when it cannot be parsed."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None
    bound: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(node.name)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            bound.update((alias.asname or alias.name).split(".")[0] for alias in node.names)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            bound.add(node.id)
    return bound


def _module(path: str, repo: Path) -> dict[str, frozenset[str]]:
    """The dotted modules a `.py` path is, each with the names in its folder when it is a package's `__init__.py`:
    `core/api/door.py` is `core.api.door`, and `core/api/__init__.py` is `core.api` holding `door`, `v1` and the rest, except
    a name the `__init__` binds itself (`from core.api.v1 import chat` is its function as much as `chat.py`). A file in a
    folder with no `__init__.py` outside `tests/` is also its bare name: a test puts that folder on `sys.path` (`tools/bench`)."""
    if not path.endswith(".py"):
        return {}
    parts = path[:-3].split("/")
    folder = (repo / path).parent
    if parts[-1] != "__init__":
        named = {".".join(parts): frozenset()}
        if len(parts) > 1 and parts[0] != "tests" and not (folder / "__init__.py").exists():
            named[parts[-1]] = frozenset()
        return named
    if len(parts) < 2:
        return {}
    inside = frozenset(p.stem if p.is_file() else p.name for p in folder.iterdir()) if folder.is_dir() else frozenset()
    try:
        bound = _bound((repo / path).read_bytes())
    except OSError:
        bound = None
    return {".".join(parts[:-1]): inside - bound if bound is not None else frozenset()}


def _names(source: bytes) -> set[str]:
    """Every dotted name a test file imports (`import a.b`, `from a.b import c` as `a.b.c`) or spells in a string
    (`patch("a.b.c")`)."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            names.update(_DOTTED.findall(node.value))
    return names


def _reaches(name: str, modules: dict[str, frozenset[str]]) -> bool:
    """Whether a dotted name is a changed module or something in it. A package is reached by its own name and what its
    `__init__` holds (`from core.api import create_app`), not through a module inside it, which is that file's own change."""
    parts = name.split(".")
    for end in range(1, len(parts) + 1):
        inside = modules.get(".".join(parts[:end]))
        if inside is not None and (end == len(parts) or parts[end] not in inside):
            return True
    return False


def _importers(modules: dict[str, frozenset[str]], repo: Path, folders: set[str]) -> set[str] | None:
    """The test files outside `folders` that import or name a changed module, so a rename that the folder mirroring the
    code cannot see still runs the test that calls it. None when they pass IMPORTER_LIMIT, a path is no safe word, or a test file
    is a link or no regular file. A test that reaches a module only through another module it imports is not found."""
    found: set[str] = set()
    if not modules:
        return found
    for test in sorted((repo / "tests").rglob("test_*.py")):
        path = test.relative_to(repo).as_posix()
        if path.startswith(tuple(f"{folder}/" for folder in folders)):
            continue
        if test.is_symlink() or not test.is_file():
            return None     # a link may point outside the checkout and a device may never end: read nothing, run everything
        try:
            names = _names(test.read_bytes())
        except (OSError, SyntaxError, ValueError):
            continue    # a file that cannot be read runs nowhere; its own change, if any, ran its folder
        if any(_reaches(name, modules) for name in names):
            found.add(path)
            if len(found) > IMPORTER_LIMIT or not all(_FOLDER.fullmatch(part) for part in path.split("/")):
                return None
    return found


def pr_tests(changed: list[str] | None, repo: Path) -> tuple[str, ...]:
    """The Python test paths a pull request touching `changed` runs in the PR tier: PR_TESTS, each changed area's folder
    (AREA_TESTS) and each test file elsewhere that imports or names a changed module, or the whole suite when a path has no
    area, too many tests import what changed, or the change cannot be read. `repo` is the checkout, whose `tests/` folders
    and files the defaults look for."""
    if changed is None:
        return WHOLE_SUITE
    paths = set(PR_TESTS)
    modules: dict[str, frozenset[str]] = {}
    for path in changed:
        if is_docs(path):
            continue
        area = _area(path, repo)
        if area is None:
            return WHOLE_SUITE
        paths.update(area)
        modules.update(_module(path, repo))
    importers = _importers(modules, repo, paths)
    return WHOLE_SUITE if importers is None else tuple(sorted(paths | importers))


def pr_marks(changed: list[str] | None) -> str:
    """The pytest `-m` expression the PR tier runs its tests with: `make test`'s, without the tests whose toolchain the
    lanes leave out (`needs_npm`, `needs_go`; tests/conftest.py marks them) and the tooling and bench tests `make check`
    leaves out (`check_skips`)."""
    lanes = ci_lanes(changed)
    off = [*(m for m in check_skips(changed)),
           *(["needs_npm"] if not lanes["frontend"] else []), *(["needs_go"] if not lanes["go"] else [])]
    return " and ".join(["not real_engine", *(f"not {m}" for m in off)])


#: A change to one of these runs the full-stack journey (`journey-full.yml`, the stub model, no secret) on its pull request:
#: what builds the images or wires the stack, the journey itself, the wire, and the locked dependencies a security bump
#: moves. A Dockerfile anywhere counts by its name. The weekly run on master covers every other change.
JOURNEY_PATHS = ("docker-compose.yml", "deploy/journey.py", "deploy/journey.override.yml", "deploy/uids.table",
                 "frontend/src/contract/wire.ts", "uv.lock", "frontend/package-lock.json", "gateway/go.mod", "gateway/go.sum")


def pr_journey(changed: list[str] | None) -> bool:
    """Whether a pull request touching `changed` runs the full-stack journey. None (the change cannot be read) runs it."""
    return changed is None or any(path.rsplit("/", 1)[-1].endswith("Dockerfile") or any(covers(p, path) for p in JOURNEY_PATHS)
                                  for path in changed)


def pr_go_suite(changed: list[str] | None) -> bool:
    """Whether a pull request touching `changed` runs the gateway's Go suite: it touches the gateway or how the suite runs."""
    return changed is None or any(covers(p, path) for p in (*GO_SUITE_PATHS, *CHECK_ALL_PATHS) for path in changed)

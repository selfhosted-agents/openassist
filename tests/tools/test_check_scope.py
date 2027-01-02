"""What `make check` leaves out (tools/check_scope.py, sets in tools/repo_sets.py): the `tooling` and `bench` tests."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))
import repo_sets  # noqa: E402  (a script directory, not a package)

_spec = importlib.util.spec_from_file_location("check_scope", REPO / "tools" / "check_scope.py")
scope = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(scope)

BOTH = ("tooling", "bench")


@pytest.mark.parametrize("changed, skipped", [
    (["core/agent/loop.py", "frontend/src/app.tsx", "docs/guide.md"], BOTH),
    ([], BOTH),
    (["tools/gen_docs.py"], ("bench",)),
    (["tools/gen_openapi.py", "core/agent/loop.py"], ("bench",)),
    ([".github/workflows/ci.yml"], ("bench",)),
    (["deploy/reset.sh"], ("bench",)),
    (["tests/tools/test_soak_memory.py"], ("bench",)),
    (["core/memory/app/rank.py"], ("tooling",)),
    (["tools/bench/memory_bench.py"], ()),          # tools/ and tools/bench/ both
    (["Makefile"], ()),
    (["tests/conftest.py"], ()),
    (["uv.lock"], ()),
    (["deploy/reset.sh.txt", "toolsx/a.py", "deploy/journey.py"], BOTH),   # a prefix is a directory, not a string prefix
])
def test_a_change_leaves_out_only_the_markers_whose_paths_it_does_not_touch(changed, skipped):
    assert repo_sets.check_skips(changed) == skipped


def test_an_unknown_change_leaves_out_nothing():
    assert repo_sets.check_skips(None) == ()


def test_every_listed_test_and_path_exists_and_each_test_is_in_its_own_paths():
    for path in (*repo_sets.TOOLING_TESTS, *repo_sets.BENCH_TESTS):
        assert (REPO / path).is_file(), path
        assert Path(path).name.startswith("test_") and path.endswith(".py"), path
    for path in (*repo_sets.TOOLING_PATHS, *repo_sets.BENCH_PATHS, *repo_sets.CHECK_ALL_PATHS):
        assert (REPO / path).is_dir() if path.endswith("/") else (REPO / path).is_file(), path
    assert set(repo_sets.TOOLING_TESTS) <= set(repo_sets.TOOLING_PATHS)
    assert set(repo_sets.BENCH_TESTS) <= set(repo_sets.BENCH_PATHS)
    assert not set(repo_sets.TOOLING_TESTS) & set(repo_sets.BENCH_TESTS)
    assert len(repo_sets.TOOLING_TESTS) == len(set(repo_sets.TOOLING_TESTS)) == 8


def test_the_conftest_marks_the_listed_files_and_nothing_else():
    files = ["tests/tools/test_soak_memory.py", "tests/memory/test_memory_bench.py", "tests/tools/test_repo_sets.py"]

    def collected(marks: str) -> set[str]:
        done = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-p", "no:cacheprovider", "-m", marks,
                               *files], cwd=REPO, capture_output=True, text=True, timeout=120)
        assert done.returncode in (0, 5), done.stdout + done.stderr
        return {line.split("::")[0] for line in done.stdout.splitlines() if "::" in line}

    assert collected("tooling") == {files[0]}
    assert collected("bench") == {files[1]}
    assert collected("not tooling and not bench") == {files[2]}


def _git(cwd: Path, *args: str) -> str:
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t"}
    return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout.strip()


def _commit(wt: Path, path: str, text: str = "x\n") -> None:
    (wt / path).parent.mkdir(parents=True, exist_ok=True)
    (wt / path).write_text(text)
    _git(wt, "add", "-A")
    _git(wt, "commit", "-qm", path)


@pytest.fixture
def moved_tree(tmp_path):
    """A bare origin whose master moved on (a tooling change) after the PR branched; the PR's clone."""
    origin, seed, wt = tmp_path / "origin.git", tmp_path / "seed", tmp_path / "wt"
    _git(tmp_path, "init", "-q", "--bare", "-b", "master", str(origin))
    _git(tmp_path, "clone", "-q", str(origin), str(seed))
    _git(seed, "checkout", "-q", "-b", "master")
    _commit(seed, "core/a.py")
    _git(seed, "push", "-q", "origin", "master")
    _git(tmp_path, "clone", "-q", str(origin), str(wt))
    _git(wt, "checkout", "-q", "-b", "pr")
    _commit(seed, "tools/gen_docs.py")                # master's own tooling change, landed after the PR branched
    _git(seed, "push", "-q", "origin", "master")
    return wt


def _merged_with_master(wt: Path) -> Path:
    """What a contributor does before `make check`: fetch, then `git merge origin/master` into the branch."""
    _git(wt, "fetch", "-q", "origin")
    _git(wt, "merge", "-q", "--no-edit", "origin/master")
    return wt


def test_a_core_only_pr_is_core_only_as_core_only_after_merging_master(moved_tree):
    _commit(moved_tree, "core/b.py")
    wt = _merged_with_master(moved_tree)
    assert scope.changed_paths(wt) == ["core/b.py"]       # master's tools/gen_docs.py is not the PR's change
    assert repo_sets.check_skips(scope.changed_paths(wt)) == BOTH


def test_the_tooling_tests_run_for_a_pr_that_changes_a_tool(moved_tree):
    _commit(moved_tree, "tools/gen_openapi.py")
    wt = _merged_with_master(moved_tree)
    assert "tools/gen_openapi.py" in scope.changed_paths(wt)
    assert "tooling" not in repo_sets.check_skips(scope.changed_paths(wt))


def test_an_uncommitted_or_untracked_tooling_file_counts(moved_tree):
    _commit(moved_tree, "core/b.py")
    (moved_tree / "tools").mkdir(exist_ok=True)
    (moved_tree / "tools" / "new.sh").write_text("x\n")
    assert "tools/new.sh" in scope.changed_paths(moved_tree)


def test_no_merge_base_runs_everything(tmp_path):
    _git(tmp_path, "init", "-q", "-b", "master")
    _commit(tmp_path, "core/a.py")
    assert scope.changed_paths(tmp_path) is None                  # no origin/master at all
    done = subprocess.run([sys.executable, str(REPO / "tools" / "check_scope.py")], cwd=tmp_path, capture_output=True, text=True)
    assert done.returncode == 0 and done.stdout.strip() == "" and "every test runs" in done.stderr


def test_check_all_and_its_environment_switch_leave_out_nothing(moved_tree):
    _commit(moved_tree, "core/b.py")
    script = [sys.executable, str(REPO / "tools" / "check_scope.py")]
    # The switch under test is cleared first: a `make check-all` that runs this suite exports it, and the plain run
    # would then leave out nothing and fail for the caller's environment rather than for the code.
    unset = {k: v for k, v in os.environ.items() if k != "OPENASSIST_CHECK_ALL"}
    plain = subprocess.run(script, cwd=moved_tree, env=unset, capture_output=True, text=True)
    assert plain.stdout == " and not tooling and not bench\n", plain.stderr
    assert subprocess.run([*script, "--all"], cwd=moved_tree, env=unset, capture_output=True, text=True).stdout.strip() == ""
    env = {**unset, "OPENASSIST_CHECK_ALL": "1"}
    assert subprocess.run(script, cwd=moved_tree, env=env, capture_output=True, text=True).stdout.strip() == ""


def _make_n(*args: str) -> str:
    env = {k: v for k, v in os.environ.items() if k not in ("MAKEFLAGS", "MFLAGS", "TEST_MARKS")}
    return subprocess.run(["make", "-n", *args], cwd=REPO, env={**env, "TEST_MARKS": "nothing"}, capture_output=True, text=True,
                          check=True).stdout


def test_make_test_runs_every_test_but_the_real_engine_ones_and_the_environment_cannot_narrow_it():
    assert '-m "not real_engine" ' in _make_n("test")


def test_make_check_narrows_through_check_scope_and_check_all_forces_everything():
    check, check_all = _make_n("check"), _make_n("check-all")
    assert 'TEST_MARKS="not real_engine$(python3 tools/check_scope.py )"' in check
    assert 'TEST_MARKS="not real_engine$(python3 tools/check_scope.py --all)"' in check_all
    assert '-m "not real_engine" ' in check_all


def test_the_nightly_runs_the_python_suite_through_make_test_so_it_runs_the_tooling_and_bench_tests():
    steps = yaml.safe_load((REPO / ".github" / "workflows" / "ci.yml").read_text())["jobs"]["check"]["steps"]
    suite = next(s for s in steps if s.get("name") == "the python suite")
    assert suite["run"] == "make test"


# ------------------------------------------------------------------------------------------------- CI lanes
NONE, ALL = {"frontend": False, "go": False, "python": False}, {"frontend": True, "go": True, "python": True}


@pytest.mark.parametrize("changed, lanes", [
    (["README.md", "docs/manual/chat.md", "docs/assets/screens/chat.png", "mkdocs.yml", "AGENTS.md"], NONE),
    ([".github/copilot-instructions.md", ".github/ISSUE_TEMPLATE/bug.yml"], NONE),
    (["gateway/cmd/main.go"], {"frontend": False, "go": True, "python": False}),
    (["gateway/cmd/main.go", "docs/x.md"], {"frontend": False, "go": True, "python": False}),
    (["frontend/src/app.tsx"], {"frontend": True, "go": False, "python": True}),
    (["core/agent/loop.py"], ALL),
    (["core/skills/bundled/analyst/SKILL.md"], ALL),   # a bundled skill is hashed and parsed, not prose
    (["examples/notes/README.md"], ALL),                # only a root, docs/ or .github/ .md is prose
    ([".github/workflows/ci.yml"], ALL),          # a workflow is not prose
    (["Makefile"], ALL),
    (["uv.lock", "README.md"], ALL),
    ([], NONE),
    (None, ALL),                                 # the change cannot be read: every lane
])
def test_a_pull_request_runs_only_the_toolchain_lanes_its_paths_need(changed, lanes):
    assert repo_sets.ci_lanes(changed) == lanes


@pytest.mark.parametrize("changed, journey", [
    (["deploy/openassist.Dockerfile"], True),
    (["config/plugins/npm.Dockerfile"], True),            # a Dockerfile anywhere, by its name
    (["docker-compose.yml"], True),
    (["uv.lock"], True), (["frontend/package-lock.json"], True), (["gateway/go.sum"], True),
    (["deploy/journey.py"], True), (["frontend/src/contract/wire.ts"], True),
    (["core/agent/loop.py", "README.md"], False),
    (["frontend/src/surfaces/chat/Turn.tsx"], False),
    (["docs/index.md"], False),
    ([], False),
    (None, True),                                         # the change cannot be read: run it
])
def test_a_pull_request_runs_the_journey_only_when_it_changes_how_the_stack_is_built(changed, journey):
    assert repo_sets.pr_journey(changed) is journey


def test_every_journey_path_exists():
    assert all((REPO / path).exists() for path in repo_sets.JOURNEY_PATHS)


def test_lanes_prints_one_github_output_line_a_lane_then_the_pr_tiers_tests(moved_tree):
    done = subprocess.run([sys.executable, "-I", str(REPO / "tools" / "check_scope.py"), "--lanes"], cwd=moved_tree,
                          capture_output=True, text=True, check=True)
    lines = dict(line.split("=", 1) for line in done.stdout.splitlines())
    assert list(lines) == [*repo_sets.CI_LANES, "tests", "marks", "gosuite", "journey"]
    assert all(lines[lane] in ("true", "false") for lane in (*repo_sets.CI_LANES, "gosuite", "journey"))
    assert set(repo_sets.PR_TESTS) <= set(lines["tests"].split()) and lines["marks"].startswith("not real_engine")


@pytest.mark.parametrize("changed, tests", [
    (["docs/guide.md", "README.md"], repo_sets.PR_TESTS),
    (["frontend/src/app.tsx", "gateway/policy/policy.go", ".github/workflows/ci.yml"], repo_sets.PR_TESTS),
    (["core/security/approvals.py"], (*repo_sets.PR_TESTS, "tests/security")),
    (["core/memory/store.py", "hostd/chosen.py", "tests/api/test_health_checks.py"],
     (*repo_sets.PR_TESTS, "tests/api", "tests/hostd", "tests/memory")),
    (["install.sh", "deploy/no-identity.py", "tools/premerge.py"], (*repo_sets.PR_TESTS, "tests/deploy", "tests/tools")),
    (["gateway/vocabulary/words.json"], ("tests",)),       # the console reads it too
    (["core/runtime.py"], ("tests",)),                     # no area of its own: the whole suite
    (["core/ui/static/app.css"], ("tests",)),              # an area with no test folder: the whole suite
    (["tests/fixtures/mail/one.eml"], ("tests",)),         # shared fixtures
    (["tests/doubles.py"], ("tests",)),
    (["tests/a b/test_x.py"], ("tests",)),               # a folder name that is no safe word: the whole suite, never split
    (["tests/a\nmarks=x/test_x.py"], ("tests",)),       # nor a line of the step's output
    (["Makefile"], ("tests",)),
    (None, ("tests",)),
])
def test_a_pull_request_runs_its_changed_areas_tests_or_the_whole_suite(changed, tests, tmp_path):
    """The area map alone: a tree of empty test folders, so no test file names a changed module."""
    for folder in ("api", "hostd", "memory", "security", "deploy", "tools"):
        (tmp_path / "tests" / folder).mkdir(parents=True)
    assert repo_sets.pr_tests(changed, tmp_path) == tuple(sorted(tests))


def _tree(root: Path, files: dict[str, str | bytes]) -> Path:
    for path, content in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_bytes(content if isinstance(content, bytes) else content.encode())
    return root


def _suite(*more: str) -> tuple[str, ...]:
    return tuple(sorted({*repo_sets.PR_TESTS, *more}))


#: Fictional. `tests/alpha` mirrors `core/alpha`, so a change to `core.alpha.door` runs it; the tests in `tests/zeta` are in
#: no folder such a change runs, and each of these names `core.alpha.door` in a form a test really uses.
NAMES_THE_DOOR = {
    "tests/zeta/test_import.py": "import core.alpha.door\n",
    "tests/zeta/test_import_as.py": "import core.alpha.door as door\n",
    "tests/zeta/test_from_module.py": "from core.alpha.door import serve\n",
    "tests/zeta/test_from_package.py": "from core.alpha import (\n    lamp,\n    door,\n)\n",
    "tests/zeta/test_patch_string.py": "def test_x(monkeypatch):\n    monkeypatch.setattr('core.alpha.door.serve', None)\n",
    "tests/zeta/test_patch_call.py": "from unittest import mock\nmock.patch(\"core.alpha.door._serve\")\n",
}
#: What a change to the package `core.alpha` itself reaches: the package, or a name its `__init__` holds.
NAMES_THE_PACKAGE = {
    "tests/zeta/test_package_import.py": "import core.alpha\n",
    "tests/zeta/test_package_from.py": "from core.alpha import build\n",
    "tests/zeta/test_package_patch.py": "def test_x(monkeypatch):\n    monkeypatch.setattr('core.alpha.build', None)\n",
}
#: Near misses: a sibling, a module whose name only starts the same, another package's `door`, a comment, a name not a test's.
NAMES_SOMETHING_ELSE = {
    "tests/zeta/test_sibling.py": "from core.alpha.lamp import shine\n",
    "tests/zeta/test_prefix.py": "import core.alpha.doorway\nx = 'core.alphadoor'\n",
    "tests/zeta/test_other_package.py": "import core.beta.door\nfrom core.beta import door\n",
    "tests/zeta/test_comment.py": "# core.alpha.door\n",
    "tests/zeta/helpers.py": "import core.alpha.door\n",
}


@pytest.fixture
def alpha(tmp_path):
    return _tree(tmp_path, {
        "core/alpha/__init__.py": "", "core/alpha/door.py": "", "core/alpha/doorway.py": "", "core/alpha/lamp.py": "",
        "core/alpha/unused.py": "",
        "tests/alpha/test_door.py": "import core.alpha.door\n", **NAMES_THE_DOOR, **NAMES_THE_PACKAGE, **NAMES_SOMETHING_ELSE,
    })


def test_a_module_s_change_runs_each_test_elsewhere_that_imports_or_names_it(alpha):
    """The failure behind it: a function renamed in the API's door module, a test in `tests/util` that calls it, and only `tests/api` ran."""
    assert repo_sets.pr_tests(["core/alpha/door.py"], alpha) == _suite("tests/alpha", *NAMES_THE_DOOR)


def test_a_module_nothing_imports_adds_no_test(alpha):
    assert repo_sets.pr_tests(["core/alpha/unused.py"], alpha) == _suite("tests/alpha")


def test_a_changed_package_init_is_its_package_and_what_it_holds_not_the_modules_inside_it(alpha):
    assert repo_sets.pr_tests(["core/alpha/__init__.py"], alpha) == _suite("tests/alpha", *NAMES_THE_PACKAGE)


def test_a_changed_test_module_runs_the_tests_that_import_it(alpha):
    _tree(alpha, {"tests/alpha/helpers.py": "", "tests/zeta/test_user.py": "from tests.alpha.helpers import make\n"})
    assert repo_sets.pr_tests(["tests/alpha/helpers.py"], alpha) == _suite("tests/alpha", "tests/zeta/test_user.py")


def test_prose_and_data_read_no_test_file(alpha, monkeypatch):
    monkeypatch.setattr(repo_sets, "_names", lambda source: pytest.fail("a test file was read"))
    assert repo_sets.pr_tests(["docs/guide.md", "core/alpha/data.json"], alpha) == _suite("tests/alpha")


def test_more_importers_than_the_limit_run_the_whole_suite_and_the_limit_itself_does_not(alpha, monkeypatch):
    monkeypatch.setattr(repo_sets, "IMPORTER_LIMIT", len(NAMES_THE_DOOR))
    assert repo_sets.pr_tests(["core/alpha/door.py"], alpha) == _suite("tests/alpha", *NAMES_THE_DOOR)
    _tree(alpha, {"tests/zeta/test_one_more.py": "import core.alpha.door\n"})
    assert repo_sets.pr_tests(["core/alpha/door.py"], alpha) == repo_sets.WHOLE_SUITE


def test_an_importer_no_command_line_can_carry_runs_the_whole_suite(alpha):
    _tree(alpha, {"tests/zeta/test_b c.py": "import core.alpha.door\n"})
    assert repo_sets.pr_tests(["core/alpha/door.py"], alpha) == repo_sets.WHOLE_SUITE


def test_a_test_file_that_cannot_be_read_is_passed_over(alpha):
    _tree(alpha, {"tests/zeta/test_broken.py": "def (:\n", "tests/zeta/test_binary.py": b"\xff\xfe import core.alpha.door"})
    assert repo_sets.pr_tests(["core/alpha/door.py"], alpha) == _suite("tests/alpha", *NAMES_THE_DOOR)


def test_a_long_word_in_a_test_is_read_in_linear_time(alpha):
    """Inline Base64 is one long word with no dot: a name pattern that starts at every letter scans to its end each time."""
    _tree(alpha, {"tests/zeta/test_blob.py": f"BLOB = '{'A' * 200_000}'\nimport core.alpha.door\n"})
    started = time.monotonic()
    assert "tests/zeta/test_blob.py" in repo_sets.pr_tests(["core/alpha/door.py"], alpha)
    assert time.monotonic() - started < 5


def test_a_module_in_a_folder_a_test_puts_on_the_path_is_found_by_its_bare_name(tmp_path):
    """`tools/bench` has no `__init__.py`: a test adds it to `sys.path` and imports `turn_bench`, not `tools.bench.turn_bench`."""
    _tree(tmp_path, {"tools/bench/turn_bench.py": "", "tests/api/test_compact.py": "import sys\nsys.path.insert(0, 'tools/bench')\nfrom turn_bench import x\n"})
    assert repo_sets.pr_tests(["tools/bench/turn_bench.py"], tmp_path) == _suite("tests/api/test_compact.py", "tests/tools")


def test_this_repository_s_bench_module_is_found_by_the_test_that_imports_it_by_its_bare_name():
    assert "tests/api/test_compact_route.py" in repo_sets.pr_tests(["tools/bench/turn_bench.py"], REPO)


def test_a_name_the_init_binds_and_a_module_of_the_same_name_are_both_reached(tmp_path):
    """`from core.gamma import chat` is the function when `__init__` defines one, and the module when it does not."""
    _tree(tmp_path, {
        "core/gamma/__init__.py": "def chat():\n    pass\n", "core/gamma/chat.py": "", "core/gamma/other.py": "", "tests/gamma/test_g.py": "",
        "tests/zeta/test_function.py": "from core.gamma import chat\n",
    })
    assert repo_sets.pr_tests(["core/gamma/__init__.py"], tmp_path) == _suite("tests/gamma", "tests/zeta/test_function.py")
    assert repo_sets.pr_tests(["core/gamma/chat.py"], tmp_path) == _suite("tests/gamma", "tests/zeta/test_function.py")
    assert repo_sets.pr_tests(["core/gamma/other.py"], tmp_path) == _suite("tests/gamma")


def test_a_test_with_a_byte_order_mark_or_a_declared_encoding_is_read(alpha):
    _tree(alpha, {
        "tests/zeta/test_bom.py": b"\xef\xbb\xbfimport core.alpha.door\n",
        "tests/zeta/test_latin.py": b"# -*- coding: latin-1 -*-\nimport core.alpha.door\nx = '\xe9'\n",
    })
    assert repo_sets.pr_tests(["core/alpha/door.py"], alpha) == _suite("tests/alpha", *NAMES_THE_DOOR, "tests/zeta/test_bom.py", "tests/zeta/test_latin.py")


def test_a_link_among_the_tests_runs_the_whole_suite_not_what_it_points_to(alpha, tmp_path_factory):
    outside = _tree(tmp_path_factory.mktemp("outside"), {"elsewhere.py": "import core.alpha.door\n"})
    (alpha / "tests/zeta/test_link.py").symlink_to(outside / "elsewhere.py")
    assert repo_sets.pr_tests(["core/alpha/door.py"], alpha) == repo_sets.WHOLE_SUITE


def test_this_repository_s_door_is_found_by_the_test_that_broke_in_240():
    """The scan reads this repository's own tests, not only the fixtures above: `from core.api import door`, then `door._serve`."""
    assert "tests/util/test_watchdog_wiring.py" in repo_sets.pr_tests(["core/api/door.py"], REPO)


def test_every_area_folder_exists_so_a_renamed_one_is_noticed():
    folders = {f for tests in repo_sets.AREA_TESTS.values() for f in (tests or ())} | set(repo_sets.PR_TESTS)
    assert all((REPO / f).is_dir() for f in folders), sorted(f for f in folders if not (REPO / f).is_dir())


@pytest.mark.parametrize("changed, marks, go", [
    (["gateway/policy/policy.go"], "not real_engine and not tooling and not bench and not needs_npm", True),
    (["docs/guide.md"], "not real_engine and not tooling and not bench and not needs_npm and not needs_go", False),
    (["frontend/src/app.tsx"], "not real_engine and not tooling and not bench and not needs_go", False),
    (["core/memory/store.py"], "not real_engine and not tooling", False),
    (["Makefile"], "not real_engine", True),
    (["config/policy.json"], "not real_engine and not tooling and not bench", True),     # the Go suite reads the shipped policy
    (["contracts/policy.schema.json"], "not real_engine and not tooling and not bench", True),
    (["deploy/uids.table"], "not real_engine and not tooling and not bench", True),
    (None, "not real_engine", True),
])
def test_the_pr_tier_leaves_out_only_the_tests_whose_toolchain_or_set_is_off(changed, marks, go):
    """A gateway-only PR keeps the tests that need the gateway binary: the Python-gateway broker test among them."""
    assert repo_sets.pr_marks(changed) == marks and repo_sets.pr_go_suite(changed) is go


def _check_steps(job: str = "check") -> list[dict]:
    workflow = yaml.safe_load((REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    return workflow["jobs"][job]["steps"]


def test_the_identity_sweep_and_the_repository_tests_run_on_every_pull_request_whatever_it_touches():
    steps = {step.get("id"): step for step in _check_steps()}
    assert "outputs." not in steps["identity"]["if"].replace("steps.mode.outputs.run", ""), "the sweep has no lane"
    assert "outputs." not in steps["prsuites"]["if"].replace("steps.mode.outputs.run", "").replace("steps.mode.outputs.full", "")
    assert steps["prsuites"]["env"]["TESTS"] == "${{ steps.mode.outputs.tests }}"      # PR_TESTS always among them
    assert steps["prsuites"]["env"]["MARKS"] == "${{ steps.mode.outputs.marks }}"
    assert '-m "${MARKS:-not real_engine}" ${TESTS:-tests}' in steps["prsuites"]["run"], "no output: the whole suite"
    assert "steps.mode.outputs.gosuite == 'true'" in steps["prgo"]["if"] and steps["prgo"]["run"] == "make test-go"


@pytest.mark.parametrize("job, step", [("check", "mode"), ("check-fork", "lanes")])
def test_the_lanes_are_the_base_branchs_rule_never_the_prs_own(job, step):
    run = {s.get("id"): s for s in _check_steps(job)}[step]
    assert run["env"]["BASE_SHA"] == "${{ github.event.pull_request.base.sha }}"
    assert 'git archive "$BASE_SHA" tools/check_scope.py tools/repo_sets.py | tar -x -C "$base"' in run["run"]
    assert 'python3 -I "$base/tools/check_scope.py" --lanes' in run["run"]
    assert "python3 tools/check_scope.py" not in run["run"]


def test_an_idle_nightly_skips_check_rather_than_passing_it_with_no_test_run():
    jobs = yaml.safe_load((REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))["jobs"]
    assert jobs["kick"]["if"] == "github.event_name == 'schedule'"
    assert "--since='25 hours ago'" in jobs["kick"]["steps"][-1]["run"] and "start=false" in jobs["kick"]["steps"][-1]["run"]
    assert jobs["check"]["needs"] == "kick"
    assert jobs["check"]["if"].startswith("!cancelled() && needs.kick.outputs.start != 'false' && ")
    assert "25 hours" not in str(jobs["check"]["steps"]), "the check job itself never decides to run nothing"


def test_a_dependabot_pull_request_runs_the_check_job():
    workflow = yaml.safe_load((REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    assert "dependabot" not in workflow["jobs"]["check"]["if"]


def test_every_toolchain_step_of_the_pr_tier_names_its_lane():
    lanes = {"lint": "python", "felint": "frontend", "imports": "python", "govet": "go", "openapi": "python",
             "schemas": "python", "build": "frontend", "prvitest": "frontend"}
    steps = {step.get("id"): step for step in _check_steps()}
    for step, lane in lanes.items():
        assert f"steps.mode.outputs.{lane} == 'true'" in steps[step]["if"], step


def test_a_fork_pull_request_runs_the_same_lanes_and_always_the_sweep_and_the_repository_tests():
    lanes = {"go": "go", "node": "frontend", "npm": "frontend", "lint": "python", "felint": "frontend",
             "imports": "python", "govet": "go", "openapi": "python", "schemas": "python", "build": "frontend",
             "gotest": "go", "vitest": "frontend", "python": "python"}
    steps = {step.get("id"): step for step in _check_steps("check-fork")}
    assert "--lanes" in steps["lanes"]["run"]
    for step, lane in lanes.items():
        assert steps[step]["if"] == f"steps.lanes.outputs.{lane} == 'true'", step
    assert "if" not in steps["identity"], "the sweep has no lane"
    assert steps["repo"]["if"] == "steps.lanes.outputs.python != 'true'" and '-m "${MARKS:-' in steps["repo"]["run"]
    for suite in ("tests/architecture", "tests/repo", "tests/settings", "tests/contract"):
        assert suite in steps["repo"]["run"], suite


def test_a_pr_without_the_python_lane_still_runs_the_docs_guards_and_leaves_out_only_toolchain_tests():
    done = subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "--collect-only", "-m",
                           repo_sets.pr_marks(["docs/guide.md"]),
                           "tests/architecture/test_seam_graph.py", "tests/architecture/test_data_map.py",
                           "tests/contract/test_frontend_bundle.py"], cwd=REPO, capture_output=True, text=True)
    collected = done.stdout
    assert "test_the_seam_graph_is_what_the_generator_writes_today" in collected
    assert "test_every_compose_volume_is_on_the_map" in collected
    assert "test_the_built_bundle_matches_the_source_it_claims" not in collected      # needs npm
    assert "test_every_source_file_the_bundle_hash_digests_is_tracked_by_git" in collected

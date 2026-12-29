"""`tools/release.py` against real throwaway git repositories (a bare origin and a checkout) and a stub `gh`.

`make release` pushes a tag that publishes images, so every refusal is held here, and so is the order: nothing is tagged
locally or on origin until the version, the tree, the identity, the changelog, the checks and the sweep have all passed.
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("release_tool", REPO / "tools" / "release.py")
rt = importlib.util.module_from_spec(_spec)
sys.modules["release_tool"] = rt
_spec.loader.exec_module(rt)

CHANGELOG = """\
# Changelog

All notable changes to this project are documented in this file.

## [Unreleased]
{unreleased}
## [0.2.0] - 2026-02-02

### Added
- Bob can share a note with Alice.

## [0.1.0] - 2026-01-01

### Added
- A first cut.

[Unreleased]: https://example.com/compare/v0.2.0...HEAD
[0.2.0]: https://example.com/compare/v0.1.0...v0.2.0
[0.1.0]: https://example.com/releases/tag/v0.1.0
"""
UNRELEASED = "\n### Fixed\n- A note with a long title no longer hides its tags.\n"
GH = """#!/bin/sh
echo "$@" >> "$FAKE_GH/calls"
case "$1" in
  api) case "$*" in *actions/runs/*) cat "$FAKE_GH/title" ;; *) cat "$FAKE_GH/runs" ;; esac ;;
  issue) cat "$FAKE_GH/issues" ;;
  *) echo "unexpected gh $*" >&2; exit 2 ;;
esac
"""
HANDLE = "alice"
EMAIL = HANDLE + rt.NOREPLY


def run(*args: str, cwd: Path, check: bool = True) -> str:
    done = subprocess.run(args, cwd=cwd, capture_output=True, text=True)
    assert not check or done.returncode == 0, f"{args}: {done.stderr}"
    return done.stdout.strip()


def git(cwd: Path, *args: str) -> str:
    return run("git", *args, cwd=cwd)


def check_run(name: str = "check", conclusion: str | None = "success", status: str = "completed", id: int = 1) -> dict:
    return {"id": id, "name": name, "status": status, "conclusion": conclusion}


class World:
    """A bare `origin`, the maintainer's `work` checkout of it on master, and a stub `gh` whose answers a test sets."""

    def __init__(self, root: Path):
        self.root = root
        self.origin = root / "origin.git"
        self.work = root / "work"
        self.fake = root / "fake-gh"
        self.fake.mkdir()
        (self.fake / "calls").write_text("")
        self.runs([check_run()])
        self.issues([])
        (root / "bin").mkdir()
        gh = root / "bin" / "gh"
        gh.write_text(GH)
        gh.chmod(0o755)
        run("git", "init", "-q", "--bare", "-b", "master", str(self.origin), cwd=root)
        run("git", "init", "-q", "-b", "master", str(self.work), cwd=root)
        git(self.work, "remote", "add", "origin", str(self.origin))
        self.identity(HANDLE, EMAIL)
        self.write_changelog(UNRELEASED)
        git(self.work, "add", "CHANGELOG.md")
        git(self.work, "commit", "-q", "-m", "[docs] The changelog starts")
        git(self.work, "push", "-q", "origin", "master")
        git(self.work, "fetch", "-q", "origin")
        git(self.work, "branch", "-q", "--set-upstream-to=origin/master", "master")
        self.tag("v0.1.0")
        self.tag("v0.2.0")

    def identity(self, name: str, email: str) -> None:
        git(self.work, "config", "user.name", name)
        git(self.work, "config", "user.email", email)

    def write_changelog(self, unreleased: str) -> None:
        (self.work / "CHANGELOG.md").write_text(CHANGELOG.format(unreleased=unreleased), encoding="utf-8")

    def commit(self, message: str = "[docs] A change", push: bool = True) -> str:
        git(self.work, "add", "-A")
        git(self.work, "commit", "-q", "-m", message)
        if push:
            git(self.work, "push", "-q", "origin", "master")
        return git(self.work, "rev-parse", "HEAD")

    def tag(self, name: str) -> None:
        git(self.work, "tag", "-a", name, "-m", name)
        git(self.work, "push", "-q", "origin", f"refs/tags/{name}")

    def runs(self, runs: list[dict]) -> None:
        (self.fake / "runs").write_text("".join(json.dumps(r) + "\n" for r in runs))

    def issues(self, issues: list[dict]) -> None:
        (self.fake / "issues").write_text(json.dumps(issues))

    def other_clone(self) -> Path:
        other = self.root / "other"
        run("git", "clone", "-q", str(self.origin), str(other), cwd=self.root)
        git(other, "config", "user.name", "bob")
        git(other, "config", "user.email", "bob" + rt.NOREPLY)
        return other

    def remote_tags(self) -> list[str]:
        return sorted(line.split("refs/tags/")[1] for line in git(self.work, "ls-remote", "--tags", "origin").splitlines() if "^{}" not in line)

    def local_tags(self) -> list[str]:
        return git(self.work, "tag", "--list").split()


@pytest.fixture
def world(tmp_path, monkeypatch) -> World:
    for var in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("TZ", "Asia/Kolkata")  # the tag and the commit must say UTC whatever the maintainer's clock says
    # A private term list that names an invented word: the real list never applies, and a hit proves the sweep ran.
    terms = tmp_path / "terms.txt"
    terms.write_text("zebracorn\n")
    monkeypatch.setenv("OPENASSIST_SCRUB_DENYLIST", str(terms))
    w = World(tmp_path)
    monkeypatch.setenv("PATH", f"{w.root / 'bin'}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH", str(w.fake))
    return w


@pytest.fixture
def dated(world) -> World:
    """master with a dated 0.3.0 section, as `make release-prep` leaves it once landed."""
    (world.work / "CHANGELOG.md").write_text((world.work / "CHANGELOG.md").read_text().replace(
        "## [0.2.0] - 2026-02-02", "## [0.3.0] - 2026-03-03\n\n### Fixed\n- A long title keeps its tags.\n\n## [0.2.0] - 2026-02-02"))
    world.commit()
    return world


def refused(call, *args, match: str, **kwargs) -> None:
    with pytest.raises(rt.Refused, match=match):
        call(*args, **kwargs)


# ------------------------------------------------------------------------------------------------ release: the happy path
def test_the_tag_is_annotated_utc_the_changelog_section_and_pushed(dated):
    world, head = dated, git(dated.work, "rev-parse", "HEAD")
    assert rt.release(world.work, "0.3.0") == "v0.3.0"
    assert "v0.3.0" in world.remote_tags()
    assert git(world.work, "cat-file", "-t", "v0.3.0") == "tag"
    assert git(world.work, "rev-parse", "v0.3.0^{commit}") == head == git(world.origin, "rev-parse", "v0.3.0^{commit}")
    tagger = git(world.work, "for-each-ref", "refs/tags/v0.3.0", "--format=%(taggername) <%(taggeremail:trim)> %(taggerdate:iso-strict)")
    assert tagger.startswith(f"{HANDLE} <{EMAIL}> ") and tagger.endswith(("Z", "+00:00"))
    message = git(world.work, "for-each-ref", "refs/tags/v0.3.0", "--format=%(contents)")
    assert message.startswith("OpenAssist 0.3.0\n\n### Fixed\n- A long title keeps its tags.")
    assert "Bob can share" not in message  # this release's section only, not the one before it
    asked = (world.fake / "calls").read_text()
    assert f"commits/{head}/check-runs" in asked and "ci-nightly" in asked


def test_a_release_candidate_of_a_released_version_cannot_follow_it_but_the_next_one_can(dated):
    refused(rt.release, dated.work, "0.2.0-rc.1", match="not greater than the newest tag, v0.2.0")
    (dated.work / "CHANGELOG.md").write_text((dated.work / "CHANGELOG.md").read_text().replace("## [0.3.0] -", "## [0.3.0-rc.1] -"))
    dated.commit()
    assert rt.release(dated.work, "0.3.0-rc.1") == "v0.3.0-rc.1"
    assert git(dated.work, "for-each-ref", "refs/tags/v0.3.0-rc.1", "--format=%(contents)").startswith("OpenAssist 0.3.0-rc.1\n\n### Fixed")


def test_the_first_release_has_no_tag_to_beat(world):
    for name in ("v0.1.0", "v0.2.0"):
        git(world.work, "push", "-q", "origin", f":refs/tags/{name}")
        git(world.work, "tag", "-d", name)
    assert rt.release(world.work, "0.2.0") == "v0.2.0"


# ------------------------------------------------------------------------------------------------- release: the refusals
def untouched(world: World) -> None:
    """A refusal leaves no tag behind, here or on origin."""
    assert world.local_tags() == ["v0.1.0", "v0.2.0"]
    assert world.remote_tags() == ["v0.1.0", "v0.2.0"]


@pytest.mark.parametrize("version", ["", "1.2", "v1.2.3", "01.2.3", "1.2.3-beta.1", "1.2.3+build.5", "latest"])
def test_a_version_that_is_not_semver_is_refused(world, version):
    refused(rt.release, world.work, version, match="not a version")
    untouched(world)


def test_a_version_that_exists_is_refused_and_a_tag_is_never_moved(world):
    refused(rt.release, world.work, "0.2.0", match="exists already")
    untouched(world)


def test_a_tag_that_only_origin_has_is_refused(world):
    other = world.other_clone()
    git(other, "tag", "-a", "v0.3.0", "-m", "v0.3.0")
    git(other, "push", "-q", "origin", "refs/tags/v0.3.0")
    refused(rt.release, world.work, "0.3.0", match="exists already")
    assert world.local_tags() == ["v0.1.0", "v0.2.0", "v0.3.0"]  # fetched to say so, never made here


def test_a_version_below_the_newest_tag_is_refused(world):
    refused(rt.release, world.work, "0.1.5", match="not greater than the newest tag, v0.2.0")
    untouched(world)


def test_a_release_candidate_of_a_released_version_is_refused(world):
    refused(rt.release, world.work, "0.2.0-rc.2", match="not greater than the newest tag, v0.2.0")
    untouched(world)


def test_a_branch_other_than_master_is_refused(world):
    git(world.work, "switch", "-q", "-c", "feature/x")
    refused(rt.release, world.work, "0.3.0", match="run from master at origin/master")
    untouched(world)


def test_a_head_behind_origin_is_refused(world):
    other = world.other_clone()
    (other / "NOTES.md").write_text("Alice's notes\n")
    git(other, "add", "-A")
    git(other, "commit", "-q", "-m", "[docs] Notes")
    git(other, "push", "-q", "origin", "master")
    refused(rt.release, world.work, "0.3.0", match="run from master at origin/master")
    untouched(world)


def test_a_head_ahead_of_origin_is_refused(world):
    (world.work / "NOTES.md").write_text("Unpushed\n")
    world.commit("[docs] Unpushed", push=False)
    refused(rt.release, world.work, "0.3.0", match="run from master at origin/master")
    untouched(world)


def test_a_changed_tracked_file_is_refused(world):
    (world.work / "CHANGELOG.md").write_text("changed\n")
    refused(rt.release, world.work, "0.3.0", match="uncommitted changes")
    untouched(world)


@pytest.mark.parametrize(("name", "email"), [
    ("Alice Example", EMAIL), ("", EMAIL), (HANDLE, "alice@example.com"), (HANDLE, ""),
])
def test_an_identity_that_is_not_a_handle_at_its_noreply_address_is_refused(world, name, email):
    git(world.work, "config", "user.name", name)
    git(world.work, "config", "user.email", email)
    refused(rt.release, world.work, "0.3.0", match="user.name")
    untouched(world)


def test_a_changelog_without_the_version_is_refused(world):
    refused(rt.release, world.work, "0.3.0", match="0.3.0")
    untouched(world)


def test_the_changelog_is_read_at_head_not_from_the_working_tree(world):
    (world.work / "CHANGELOG.md").write_text((world.work / "CHANGELOG.md").read_text().replace(
        "## [0.2.0] - 2026-02-02", "## [0.3.0] - 2026-03-03\n\n### Fixed\n- Not committed.\n\n## [0.2.0] - 2026-02-02"))
    refused(rt.release, world.work, "0.3.0", match="uncommitted changes")
    untouched(world)


def test_an_empty_section_is_refused(world):
    (world.work / "CHANGELOG.md").write_text((world.work / "CHANGELOG.md").read_text().replace(
        "## [0.2.0] - 2026-02-02", "## [0.3.0] - 2026-03-03\n\n## [0.2.0] - 2026-02-02"))
    world.commit()
    refused(rt.release, world.work, "0.3.0", match="0.3.0")
    untouched(world)


@pytest.mark.parametrize(("runs", "why"), [
    ([], "none of check or check-full"),
    ([check_run(conclusion=None, status="in_progress")], "still running on HEAD: check"),
    ([check_run(conclusion="failure")], "failed on HEAD: check"),
    ([check_run(conclusion="cancelled")], "failed on HEAD: check"),
    ([check_run(), check_run("gitleaks", "failure", id=2)], "failed on HEAD: gitleaks"),
    ([check_run(), check_run("pr-text", None, "queued", id=2)], "still running on HEAD: pr-text"),
    ([check_run("pr-text", "success")], "none of check or check-full"),
    ([check_run(id=1), check_run(conclusion="failure", id=2)], "failed on HEAD: check"),
])
def test_checks_that_are_not_green_on_head_are_refused(dated, runs, why):
    dated.runs(runs)
    refused(rt.release, dated.work, "0.3.0", match=why)
    untouched(dated)


def test_a_failure_the_next_run_replaced_does_not_count(dated):
    dated.runs([check_run(conclusion="failure", id=1), check_run(id=2)])
    assert rt.release(dated.work, "0.3.0") == "v0.3.0"


def test_the_full_check_alone_is_enough_and_report_only_scanning_never_blocks(dated):
    full = {**check_run("check-full"), "url": "https://github.com/o/r/actions/runs/5/job/9"}
    dated.runs([full, check_run("CodeQL / Analyze (go)", "failure", id=2), check_run("docs", "skipped", id=3)])
    (dated.fake / "title").write_text(f"check-full {git(dated.work, 'rev-parse', 'HEAD')}\n")
    assert rt.release(dated.work, "0.3.0") == "v0.3.0"


def test_an_open_nightly_failure_is_refused(dated):
    dated.issues([{"number": 7}])
    refused(rt.release, dated.work, "0.3.0", match="ci-nightly")
    untouched(dated)


def test_a_failing_gh_is_a_refusal_not_a_green_light(dated, monkeypatch):
    (dated.root / "bin" / "gh").write_text("#!/bin/sh\necho 'gh: not logged in' >&2\nexit 4\n")
    refused(rt.release, dated.work, "0.3.0", match="not logged in")
    untouched(dated)


def test_a_tag_message_the_sweep_refuses_makes_no_tag_and_prints_no_term(dated, capsys):
    (dated.work / "CHANGELOG.md").write_text((dated.work / "CHANGELOG.md").read_text().replace("A long title", "The zebracorn title"))
    dated.commit()
    refused(rt.release, dated.work, "0.3.0", match="tag message is NOT clean")
    untouched(dated)
    shown = capsys.readouterr()
    assert "zebracorn" not in shown.out + shown.err


@pytest.mark.parametrize("content", [b"", b"# only a comment\n\n", b"\xff\xfe not utf-8\n"])
def test_an_empty_or_unreadable_private_term_list_is_no_release(dated, monkeypatch, content):
    listed = dated.root / "empty-terms.txt"
    listed.write_bytes(content)
    monkeypatch.setenv("OPENASSIST_SCRUB_DENYLIST", str(listed))
    refused(rt.release, dated.work, "0.3.0", match="would apply no rule")
    assert "v0.3.0" not in dated.local_tags() and "v0.3.0" not in dated.remote_tags()


def test_no_private_term_list_is_no_release_and_no_tag(dated, monkeypatch):
    monkeypatch.setenv("OPENASSIST_SCRUB_DENYLIST", str(dated.root / "absent.txt"))
    refused(rt.release, dated.work, "0.3.0", match="no private term list")
    assert "v0.3.0" not in dated.local_tags() and "v0.3.0" not in dated.remote_tags()


def test_a_push_origin_refuses_leaves_the_local_tag_and_says_how_to_finish(dated):
    hook = dated.origin / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho 'the tag ruleset says no' >&2\nexit 1\n")
    hook.chmod(0o755)
    refused(rt.release, dated.work, "0.3.0", match=r"made here and not pushed.*git push origin refs/tags/v0.3.0")
    assert dated.remote_tags() == ["v0.1.0", "v0.2.0"] and "v0.3.0" in dated.local_tags()


def test_the_checks_come_before_the_sweep_and_the_sweep_before_the_tag(dated, monkeypatch):
    order: list[str] = []
    real_checks, real_sweep = rt._checks_green, rt._sweep
    monkeypatch.setattr(rt, "_checks_green", lambda *a: (order.append("checks"), real_checks(*a))[1])
    monkeypatch.setattr(rt, "_sweep", lambda *a: (order.append("sweep"), real_sweep(*a))[1])
    rt.release(dated.work, "0.3.0")
    assert order[:2] == ["checks", "sweep"]


# ------------------------------------------------------------------------------------------------ ci_problem
def test_ci_problem_takes_each_name_by_its_newest_run():
    assert rt.ci_problem([check_run(id=3), check_run(conclusion="failure", id=2)]) is None
    assert rt.ci_problem([check_run(id=2), check_run(conclusion="failure", id=3)]) == "failed on HEAD: check"
    assert rt.ci_problem([]).startswith("none of check or check-full ran green on HEAD")


def test_a_green_full_check_counts_only_when_it_checked_out_head_itself():
    full = check_run(name="check-full")
    assert rt.ci_problem([{**full, "title": "check-full abc123"}], "abc123") is None
    for title in ("check-full 0ld5ha", "check-full master", None):
        assert rt.ci_problem([{**full, "title": title}], "abc123").startswith("none of check or check-full ran green on HEAD")


def test_a_full_check_dispatched_for_another_commit_is_no_release(dated):
    head = git(dated.work, "rev-parse", "HEAD")
    run = {**check_run(name="check-full"), "url": "https://github.com/o/r/actions/runs/77/job/1"}
    (dated.fake / "runs").write_text(json.dumps(run) + "\n")
    (dated.fake / "title").write_text("check-full 0ld5ha\n")
    refused(rt.release, dated.work, "0.3.0", match=f"dispatched with ref={head}")
    assert "actions/runs/77" in (dated.fake / "calls").read_text() and "v0.3.0" not in dated.remote_tags()
    (dated.fake / "title").write_text(f"check-full {head}\n")
    assert rt.release(dated.work, "0.3.0") == "v0.3.0"


# ------------------------------------------------------------------------------------------------------------ promote
def test_promote_dates_the_unreleased_section_and_leaves_an_empty_one():
    out = rt.promote(CHANGELOG.format(unreleased=UNRELEASED), "0.3.0", "2026-03-03")
    assert "## [Unreleased]\n\n## [0.3.0] - 2026-03-03\n\n### Fixed\n- A note with a long title no longer hides its tags.\n\n## [0.2.0] - 2026-02-02" in out
    assert rt.rb.changelog_section(out, "Unreleased") == ""
    assert rt.rb.changelog_section(out, "0.3.0").startswith("### Fixed")
    assert rt.rb.changelog_section(out, "0.2.0") == rt.rb.changelog_section(CHANGELOG.format(unreleased=""), "0.2.0")
    assert out.endswith("\n") and not out.endswith("\n\n")


def test_promote_brings_the_compare_links_up_to_date():
    out = rt.promote(CHANGELOG.format(unreleased=UNRELEASED), "0.3.0", "2026-03-03")
    links = [line for line in out.splitlines() if line.startswith("[") and "]: " in line]
    assert links == [
        f"[Unreleased]: {rt.rb.REPO_URL}/compare/v0.3.0...HEAD",
        f"[0.3.0]: {rt.rb.REPO_URL}/compare/v0.2.0...v0.3.0",
        "[0.2.0]: https://example.com/compare/v0.1.0...v0.2.0",
        "[0.1.0]: https://example.com/releases/tag/v0.1.0",
    ]


def test_the_first_release_links_to_its_tag_and_a_changelog_without_links_gets_them():
    first = "# Changelog\n\nIntro.\n\n## [Unreleased]\n\n### Added\n- Everything.\n"
    out = rt.promote(first, "0.1.0", "2026-01-01")
    assert out == (
        "# Changelog\n\nIntro.\n\n## [Unreleased]\n\n## [0.1.0] - 2026-01-01\n\n### Added\n- Everything.\n\n"
        f"[Unreleased]: {rt.rb.REPO_URL}/compare/v0.1.0...HEAD\n[0.1.0]: {rt.rb.REPO_URL}/releases/tag/v0.1.0\n")


def test_promote_refuses_an_empty_missing_or_already_dated_section():
    refused(rt.promote, CHANGELOG.format(unreleased=""), "0.3.0", "2026-03-03", match="empty")
    refused(rt.promote, "# Changelog\n", "0.3.0", "2026-03-03", match="no `## \\[Unreleased\\]`")
    refused(rt.promote, CHANGELOG.format(unreleased=UNRELEASED), "0.2.0", "2026-03-03", match="has a section for 0.2.0 already")


# --------------------------------------------------------------------------------------------------------------- prep
def test_prep_makes_a_branch_with_the_dated_changelog_in_one_utc_commit_and_pushes_nothing(world):
    assert rt.prep(world.work, "0.3.0", today="2026-03-03") == "release/v0.3.0"
    assert git(world.work, "rev-parse", "--abbrev-ref", "HEAD") == "release/v0.3.0"
    assert git(world.work, "rev-list", "--count", "origin/master..HEAD") == "1"
    changelog = (world.work / "CHANGELOG.md").read_text()
    assert rt.rb.changelog_section(changelog, "0.3.0").startswith("### Fixed") and rt.rb.changelog_section(changelog, "Unreleased") == ""
    assert "[0.3.0]: " in changelog and git(world.work, "status", "--porcelain") == ""
    subject, author, committed = git(world.work, "log", "-1", "--format=%s%x1f%an <%ae>%x1f%cI").split("\x1f")
    assert subject.startswith("[chore] ") and author == f"{HANDLE} <{EMAIL}>" and committed.endswith(("Z", "+00:00"))
    assert git(world.work, "ls-remote", "--heads", "origin") == git(world.work, "ls-remote", "--heads", "origin", "master")
    assert world.remote_tags() == ["v0.1.0", "v0.2.0"] and world.local_tags() == ["v0.1.0", "v0.2.0"]


def test_prep_dates_the_section_today_in_utc_by_default(world):
    rt.prep(world.work, "0.3.0")
    import datetime
    today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    assert f"## [0.3.0] - {today}" in (world.work / "CHANGELOG.md").read_text()


def test_prep_then_landed_is_a_release_that_passes_every_check(world):
    rt.prep(world.work, "0.3.0", today="2026-03-03")
    git(world.work, "switch", "-q", "master")
    git(world.work, "merge", "-q", "--ff-only", "release/v0.3.0")
    git(world.work, "push", "-q", "origin", "master")
    assert rt.release(world.work, "0.3.0") == "v0.3.0"


@pytest.mark.parametrize("version", ["1.2", "v0.3.0", "0.3.0.1"])
def test_prep_refuses_what_is_not_semver(world, version):
    refused(rt.prep, world.work, version, match="not a version")


def test_prep_refuses_a_version_that_exists_or_is_not_greater_without_a_branch(world):
    refused(rt.prep, world.work, "0.2.0", match="exists already")
    refused(rt.prep, world.work, "0.1.9", match="not greater than the newest tag")
    assert git(world.work, "branch", "--list").split() == ["*", "master"]


def test_prep_refuses_an_empty_unreleased_section_and_leaves_master_as_it_was(world):
    world.write_changelog("")
    world.commit()
    refused(rt.prep, world.work, "0.3.0", match="empty")
    assert git(world.work, "rev-parse", "--abbrev-ref", "HEAD") == "master" and git(world.work, "branch", "--list").split() == ["*", "master"]


def test_prep_refuses_off_master_behind_origin_dirty_or_the_wrong_identity(world):
    git(world.work, "config", "user.email", "alice@example.com")
    refused(rt.prep, world.work, "0.3.0", match="user.name")
    git(world.work, "config", "user.email", EMAIL)
    (world.work / "CHANGELOG.md").write_text("changed\n")
    refused(rt.prep, world.work, "0.3.0", match="uncommitted changes")
    git(world.work, "checkout", "-q", "--", "CHANGELOG.md")
    git(world.work, "switch", "-q", "-c", "feature/x")
    refused(rt.prep, world.work, "0.3.0", match="run from master")


def test_prep_refuses_a_branch_that_exists(world):
    git(world.work, "branch", "release/v0.3.0")
    refused(rt.prep, world.work, "0.3.0", match="exists already")


def test_a_commit_that_fails_leaves_master_and_the_changelog_as_they_were(world):
    hook = world.work / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\necho 'hook says no' >&2\nexit 1\n")
    hook.chmod(0o755)
    before = (world.work / "CHANGELOG.md").read_text()
    refused(rt.prep, world.work, "0.3.0", match="hook says no")
    assert git(world.work, "rev-parse", "--abbrev-ref", "HEAD") == "master"
    assert git(world.work, "branch", "--list").split() == ["*", "master"]
    assert git(world.work, "status", "--porcelain") == "" and (world.work / "CHANGELOG.md").read_text() == before


# ---------------------------------------------------------------------------------------------------------------- main
def test_main_prints_the_next_steps_and_refusals_exit_nonzero(world, monkeypatch, capsys):
    monkeypatch.setattr(rt, "REPO", world.work)
    assert rt.main(["prep", "0.3.0"]) == 0
    assert "git push -u origin release/v0.3.0" in capsys.readouterr().out
    git(world.work, "switch", "-q", "master")
    assert rt.main(["release", "0.3.0"]) == 1  # the changelog on master is not dated yet
    assert "refused" in capsys.readouterr().err
    assert rt.main(["release"]) == 2 and rt.main(["tag", "0.3.0"]) == 2


def test_the_servers_guard_reads_only_the_required_checks_so_the_releases_own_jobs_do_not_stop_it(monkeypatch):
    """`green <sha>` runs inside the release workflow, whose own jobs are still running on the tag's commit."""
    own = [check_run(name="verify", conclusion=None, status="in_progress", id=9), check_run(name="scan", conclusion="failure", id=8)]
    monkeypatch.setattr(rt, "_check_runs", lambda repo, sha: [check_run(id=1), *own])
    rt.required_green(REPO, "abc123")
    for runs in ([], own, [check_run(conclusion="failure"), *own], [check_run(status="in_progress", conclusion=None)]):
        monkeypatch.setattr(rt, "_check_runs", lambda repo, sha, runs=runs: runs)
        with pytest.raises(rt.Refused, match="has not passed the check"):
            rt.required_green(REPO, "abc123")


def test_green_is_a_command_with_a_commit(monkeypatch, capsys):
    monkeypatch.setattr(rt, "_check_runs", lambda repo, sha: [])
    assert rt.main(["green", "abc123"]) == 1 and "has not passed the check" in capsys.readouterr().err
    assert rt.main(["green"]) == 2


def test_a_skipped_check_newer_than_a_green_one_is_no_release():
    """An idle nightly skips `check` on a commit an earlier run passed or failed: the newest run says nothing was tested."""
    assert rt.ci_problem([check_run(id=1), check_run(conclusion="skipped", id=2)]).startswith("none of check or check-full ran green")
    assert rt.ci_problem([check_run(conclusion="failure", id=1), check_run(conclusion="skipped", id=2)]).startswith("none of")

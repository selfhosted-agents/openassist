#!/usr/bin/env python3
"""`make release-prep VERSION=X.Y.Z` and `make release VERSION=X.Y.Z`: how the maintainer cuts a release (docs/maintainers/releasing.md).

`prep` branches `release/vX.Y.Z` from a clean, current master, moves CHANGELOG.md's Unreleased section under `## [X.Y.Z] - <today, UTC>`,
updates the compare links and commits it. The maintainer pushes the branch and lands it as any PR (`make merge PR=<n>`).

`release` tags master: an annotated `vX.Y.Z` whose message is the changelog section, made in UTC as this checkout's handle at its noreply
address, swept like every other published text (deploy/no-identity.py --message, with the private term list, whose contents are
never printed; no list, no release), and only then pushed. The push is what starts .github/workflows/release.yml. Nothing is ever force-pushed,
moved or deleted: the org's tag ruleset would refuse it, and so does this.

Refusals, each saying what to do, and none leaves a tag behind:
- the version is not SemVer (`X.Y.Z` or `X.Y.Z-rc.N`), is not greater than the newest `v*` tag, or its tag already exists;
- not on `master`, `HEAD` is not `origin/master`, or a tracked file is changed;
- (`release`) CHANGELOG.md at HEAD has no section for it, or an empty one;
- (`release`) the required checks are not green on HEAD (`gh`): `check` or `check-full` passed, nothing else failed or still runs
  (report-only CodeQL aside), and no `ci-nightly` issue is open, since that means master is red;
- git's identity is not one word and an `@users.noreply.github.com` address;
- the tag message does not pass the identity sweep.

`green <sha>` is the release workflow's own guard, on the server: it refuses a tag whose commit has no green `check` or
`check-full` (newest run of each), so a tag pushed by hand cannot publish untested code. It reads only those two names,
since the release's own jobs are still running on the commit.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "deploy"))
import release_bundle as rb  # noqa: E402  (a script directory, not a package)

SWEEP = REPO / "deploy" / "no-identity.py"
NOREPLY = "@users.noreply.github.com"
#: `check` is the PR tier and the nightly's whole check; `check-full` is the dispatched one. Either, green on HEAD, is the gate.
FULL_CHECK = "check-full"
REQUIRED_CHECKS = ("check", FULL_CHECK)
#: Conclusions that are not a failure; a check-run's own name beginning with a report-only prefix never blocks (CodeQL reports, it does not gate).
NOT_FAILED = frozenset({"success", "skipped", "neutral"})
REPORT_ONLY = ("codeql",)


class Refused(Exception):
    pass


def _run(args: list[str], cwd: Path, env: dict[str, str] | None = None, input: str | None = None) -> str:
    done = subprocess.run(args, cwd=cwd, capture_output=True, text=True, env=env, input=input)
    if done.returncode:
        raise Refused(f"{' '.join(args[:3])} failed: {done.stderr.strip()[:300]}")
    return done.stdout


def _git(repo: Path, *args: str, env: dict[str, str] | None = None, input: str | None = None) -> str:
    return _run(["git", "-C", str(repo), *args], repo, env=env, input=input).strip()


def _identity(repo: Path) -> tuple[str, str]:
    name, email = _git(repo, "config", "user.name"), _git(repo, "config", "user.email")
    if not name or " " in name or not email.endswith(NOREPLY):
        raise Refused("set this checkout's user.name to your GitHub handle and user.email to its noreply address")
    return name, email


def _clean_master(repo: Path) -> str:
    _git(repo, "fetch", "-q", "origin", "master")
    if _git(repo, "rev-parse", "--abbrev-ref", "HEAD") != "master" or _git(repo, "rev-parse", "HEAD") != _git(repo, "rev-parse", "origin/master"):
        raise Refused("run from master at origin/master (git switch master && git pull), so the release is of what is published")
    if _git(repo, "status", "--porcelain", "--untracked-files=no"):
        raise Refused("the checkout has uncommitted changes to tracked files: a release is of a commit, not of a working tree")
    return _git(repo, "rev-parse", "HEAD")


def _version(text: str) -> str:
    try:
        rb.parse_version(text)
    except rb.ReleaseError as why:
        raise Refused(str(why)) from None
    return text


def _tags(repo: Path) -> list[str]:
    """Every `vX.Y.Z[-rc.N]` tag this checkout and origin know, as versions (no v)."""
    _git(repo, "fetch", "-q", "--tags", "origin")
    names = _git(repo, "tag", "--list", "v*").split()
    return [n[1:] for n in names if rb.VERSION_RE.match(n[1:])]


def _check_new(repo: Path, version: str) -> str | None:
    """The version is free and greater than every tag. Returns the newest tag's version, or None for the first release."""
    known = _tags(repo)
    if version in known or _git(repo, "ls-remote", "--tags", "origin", f"refs/tags/v{version}"):
        raise Refused(f"v{version} exists already, and a tag is never moved or deleted: the next release is the next version")
    newest = max(known, key=rb.precedence, default=None)
    if newest is not None and rb.precedence(version) <= rb.precedence(newest):
        raise Refused(f"{version} is not greater than the newest tag, v{newest}")
    return newest


# ----------------------------------------------------------------------------------------------------- changelog
_LINK = re.compile(r"^\[([^\]]+)\]: (\S+)\s*$")


def promote(changelog: str, version: str, today: str) -> str:
    """CHANGELOG.md with `## [Unreleased]`'s content under `## [<version>] - <today>`, an empty Unreleased above it, and the compare links
    brought up to date (Keep a Changelog 1.1.0): `[Unreleased]` compares the new tag with HEAD, `[<version>]` the previous heading's tag with it."""
    if rb.changelog_section(changelog, version) is not None:
        raise Refused(f"CHANGELOG.md has a section for {version} already")
    body = rb.changelog_section(changelog, "Unreleased")
    if body is None:
        raise Refused("CHANGELOG.md has no `## [Unreleased]` section")
    if not body.strip():
        raise Refused("CHANGELOG.md's Unreleased section is empty: there is nothing to release")
    lines = changelog.splitlines()
    start = next(i for i, line in enumerate(lines) if line.strip() == "## [Unreleased]")
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## [") or _LINK.match(lines[i])), len(lines))
    links = {m[1]: m[2] for line in lines[end:] if (m := _LINK.match(line))}
    rest = [line for line in lines[end:] if not _LINK.match(line)]
    previous = next((m.group(1) for line in rest if (m := re.match(r"^## \[(\d[^\]]*)\]", line))), None)
    head = lines[:start + 1] + ["", f"## [{version}] - {today}", ""] + body.splitlines() + [""]
    text = "\n".join(head + rest).rstrip("\n")
    compare = f"{rb.REPO_URL}/compare/v{previous}...v{version}" if previous else f"{rb.REPO_URL}/releases/tag/v{version}"
    links = {"Unreleased": f"{rb.REPO_URL}/compare/v{version}...HEAD", version: compare,
             **{name: url for name, url in links.items() if name not in ("Unreleased", version)}}
    return text + "\n\n" + "\n".join(f"[{name}]: {url}" for name, url in links.items()) + "\n"


# -------------------------------------------------------------------------------------------------------- sweep
def _sweep_env(repo: Path) -> dict[str, str]:
    """The environment for deploy/no-identity.py: the private term list's path (never opened here). A tag message is public
    for good, so with no list there is no release: the built-in rules alone do not know the maintainer's private terms."""
    listed = Path(os.environ.get("OPENASSIST_SCRUB_DENYLIST") or repo / "scrub-denylist.txt")
    if not listed.is_file():
        raise Refused("no private term list (scrub-denylist.txt, or OPENASSIST_SCRUB_DENYLIST): a release is swept with it, as a merge is")
    # The sweep reads an unreadable or empty list as no rules and passes, so count its entries as it does (never printed).
    try:
        entries = [line for line in listed.read_text(encoding="utf-8").splitlines() if line.strip() and not line.strip().startswith("#")]
    except (OSError, UnicodeDecodeError):
        raise Refused("the private term list cannot be read as UTF-8 text, so it would apply no rule") from None
    if not entries:
        raise Refused("the private term list has no entries, so it would apply no rule")
    return {**os.environ, "OPENASSIST_SCRUB_DENYLIST": str(listed)}


def _sweep(text: str, what: str, repo: Path) -> None:
    if subprocess.run([sys.executable, "-I", str(SWEEP), "--message"], input=text, text=True, env=_sweep_env(repo)).returncode:
        raise Refused(f"{what} is NOT clean (above, categories only)")


# ------------------------------------------------------------------------------------------------------- checks
def ci_problem(runs: list[dict], sha: str = "") -> str | None:
    """Why HEAD's check-runs do not allow a release, or None. Each name counts by its newest run.

    A check-full run attaches to the commit it was dispatched from, not the `ref` input it checked out, so its success
    counts only when its run title (`check-full <ref>`) names `sha` itself."""
    newest: dict[str, dict] = {}
    for run in runs:
        if run["name"] not in newest or run["id"] > newest[run["name"]]["id"]:
            newest[run["name"]] = run
    running = sorted(name for name, run in newest.items() if run["status"] != "completed" and not name.lower().startswith(REPORT_ONLY))
    if running:
        return f"still running on HEAD: {', '.join(running)}"
    failed = sorted(name for name, run in newest.items() if run["conclusion"] not in NOT_FAILED and not name.lower().startswith(REPORT_ONLY))
    if failed:
        return f"failed on HEAD: {', '.join(failed)}"
    def tested_head(name: str) -> bool:
        run = newest.get(name, {})
        return run.get("conclusion") == "success" and (name != FULL_CHECK or run.get("title") == f"{FULL_CHECK} {sha}")

    if not any(map(tested_head, REQUIRED_CHECKS)):
        return f"none of {' or '.join(REQUIRED_CHECKS)} ran green on HEAD ({FULL_CHECK} counts only when dispatched with ref={sha})"
    return None


def _check_runs(repo: Path, sha: str) -> list[dict]:
    listed = _run(["gh", "api", "--paginate", f"repos/{{owner}}/{{repo}}/commits/{sha}/check-runs?per_page=100",
                   "--jq", ".check_runs[] | {id, name, status, conclusion, url: .details_url}"], repo)
    runs = [json.loads(line) for line in listed.splitlines() if line.strip()]
    for run in runs:
        if run["name"] == FULL_CHECK and (found := re.search(r"/actions/runs/(\d+)", run.get("url") or "")):
            run["title"] = _run(["gh", "api", f"repos/{{owner}}/{{repo}}/actions/runs/{found[1]}", "--jq", ".display_title"], repo).strip()
    return runs


def required_green(repo: Path, sha: str) -> None:
    """`green`: the required checks alone passed on `sha`, the tag's commit."""
    problem = ci_problem([run for run in _check_runs(repo, sha) if run["name"] in REQUIRED_CHECKS], sha)
    if problem:
        raise Refused(f"{sha[:12]} has not passed the check: {problem}")


def _checks_green(repo: Path, sha: str) -> None:
    runs = _check_runs(repo, sha)
    problem = ci_problem(runs, sha)
    if problem:
        raise Refused(f"the checks are not green: {problem}. Master's full check on HEAD: "
                      f"gh workflow run check-full.yml --ref master -f ref={sha}, then run this again when it passes")
    if json.loads(_run(["gh", "issue", "list", "--label", "ci-nightly", "--state", "open", "--json", "number"], repo)):
        raise Refused("a ci-nightly issue is open, which means master is red: fix it first")


# ---------------------------------------------------------------------------------------------------- commands
def prep(repo: Path, version: str, today: str | None = None) -> str:
    """Branch `release/v<version>` with the changelog moved; returns the branch name."""
    _version(version)
    _identity(repo)
    _clean_master(repo)
    _check_new(repo, version)
    branch = f"release/v{version}"
    if _git(repo, "branch", "--list", branch) or _git(repo, "ls-remote", "--heads", "origin", branch):
        raise Refused(f"the branch {branch} exists already: finish that release or delete the branch")
    today = today or datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    changelog = repo / "CHANGELOG.md"
    updated = promote(changelog.read_text(encoding="utf-8"), version, today)
    message = (f"[chore] OpenAssist {version}'s changelog section is dated, so the release can be tagged\n\n"
               f"Moves Unreleased under {version} ({today}) and updates the compare links. Once it is on master: make release VERSION={version}\n")
    _sweep(message, "the commit message", repo)
    _git(repo, "switch", "-q", "-c", branch)
    try:
        changelog.write_text(updated, encoding="utf-8")
        _git(repo, "add", "CHANGELOG.md")
        _git(repo, "commit", "-q", "-F", "-", input=message, env={**os.environ, "TZ": "UTC"})
    except BaseException:
        _git(repo, "checkout", "-q", "HEAD", "--", "CHANGELOG.md")
        _git(repo, "switch", "-q", "master")
        _git(repo, "branch", "-q", "-D", branch)
        raise
    return branch


def release(repo: Path, version: str) -> str:
    """Tag and push `v<version>`; returns the tag's name."""
    _version(version)
    name, email = _identity(repo)
    sha = _clean_master(repo)
    _check_new(repo, version)
    try:
        notes = rb.release_notes(_git(repo, "show", "HEAD:CHANGELOG.md"), version)
    except rb.ReleaseError as why:
        raise Refused(f"{why}; HEAD is {sha[:12]}") from None
    _checks_green(repo, sha)
    tag = f"v{version}"
    message = f"OpenAssist {version}\n\n{notes}"
    _sweep(message, "the tag message", repo)
    _git(repo, "tag", "-a", "--cleanup=verbatim", tag, "-F", "-", sha, input=message, env={**os.environ, "TZ": "UTC"})
    try:
        kind, who, mail, when, body = _git(repo, "for-each-ref", f"refs/tags/{tag}",
                                           "--format=%(objecttype)\x1f%(taggername)\x1f%(taggeremail)\x1f%(taggerdate:iso-strict)\x1f%(contents)").split("\x1f", 4)
        if kind != "tag" or who != name or mail != f"<{email}>" or not when.endswith(("Z", "+00:00")):  # git prints UTC as Z
            raise Refused(f"the tag was made as {who} {mail} at {when}, not as {name} in UTC")
        _sweep(body, "the tag as made", repo)
    except BaseException:
        _git(repo, "tag", "-d", tag)
        raise
    try:
        _git(repo, "push", "origin", f"refs/tags/{tag}")
    except Refused as why:
        raise Refused(f"{why}. The tag {tag} is made here and not pushed: push it with `git push origin refs/tags/{tag}`, "
                      f"or delete it with `git tag -d {tag}`") from None
    return tag


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] not in ("prep", "release", "green"):
        print("usage: make release-prep VERSION=X.Y.Z   |   make release VERSION=X.Y.Z", file=sys.stderr)
        return 2
    command, version = argv
    try:
        if command == "green":
            required_green(REPO, version)
            print(f"release: {version[:12]} passed {' or '.join(REQUIRED_CHECKS)}")
        elif command == "prep":
            branch = prep(REPO, version)
            print(f"release-prep: {branch} holds the changelog moved under {version}. Next:\n"
                  f"  git push -u origin {branch}   then open its PR and land it (make merge PR=<n>)\n"
                  f"  then, from master: make release VERSION={version}")
        else:
            tag = release(REPO, version)
            print(f"release: {tag} pushed. CI builds the images and publishes the release:\n"
                  f"  gh run watch   (or gh run list --workflow release.yml)\n"
                  f"  gh release view {tag}")
    except Refused as why:
        print(f"release: refused, {why}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

#!/usr/bin/env python3
"""`make premerge PR=<n>` sweeps a pull request with the local private term list; `make merge PR=<n>` then lands it.

pr-text.yml sweeps a PR in CI, but GitHub gives a fork's PR no secrets, so there the list is not applied. This applies it:
the PR's title and body (what the squash commit is made from), each commit's message, and the PR's files, swept by
master's `deploy/no-identity.py`. The PR's files are fetched and read, never run.

THE MAINTAINER NEVER USES GITHUB'S MERGE BUTTON (or `gh pr merge`): a squash made by GitHub takes the author's NAME from
their profile, whatever email is passed. `--merge` writes the commit here instead, as this checkout's `user.name` at its
GitHub noreply address, in UTC, and pushes it to master, where the pre-push hook checks it again. A PR that is one commit
already written that way, directly on master, is pushed as it is, so GitHub marks it merged; any other is squashed, its
authors kept as `Co-authored-by` handles at their noreply addresses, and the PR is closed with the commit it landed as.

Guards, each a refusal:
- run from a clean `master` equal to `origin/master`, so the sweep that judges the PR is master's and not the PR's;
- the sweep is bound to one head commit: the PR's head, title and body are read again after it and must be unchanged;
- `--merge` needs every check passed or skipped; only a fork's `pr-text` may fail, since it never had the list;
- `--merge` needs the review the ruleset asks for, which the bypass push would skip: a Copilot review of the PR (it
  reviews once, when the PR opens; fixes after it are not reviewed again, so review rounds stay capped), every review
  thread resolved, and every thread someone else opened answered in it. With no Copilot review it requests one and
  refuses; `--without-copilot=<reason>` lands without it and says why on the PR.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SWEEP = REPO / "deploy" / "no-identity.py"
NOREPLY = "@users.noreply.github.com"
#: Checks a fork's PR may fail: pr-text fails by design without the list, which this tool applies instead.
FORK_MAY_FAIL = frozenset({"pr-text"})


class Refused(Exception):
    pass


def _run(*args: str, env: dict[str, str] | None = None, input: str | None = None) -> str:
    done = subprocess.run(args, cwd=REPO, capture_output=True, text=True, env=env, input=input)
    if done.returncode:
        raise Refused(f"{' '.join(args[:3])} failed: {done.stderr.strip()[:300]}")
    return done.stdout


def _git(*args: str, env: dict[str, str] | None = None) -> str:
    return _run("git", "-C", str(REPO), *args, env=env).strip()


def _view(pr: str) -> dict:
    return json.loads(_run("gh", "pr", "view", pr, "--json",
                           "title,body,headRefOid,headRefName,baseRefName,state,isCrossRepository"))


def _sweep(text: str, what: str, env: dict[str, str]) -> bool:
    ok = subprocess.run([sys.executable, "-I", str(SWEEP), "--message"], input=text, text=True, env=env).returncode == 0
    if not ok:
        print(f"  ^ in {what}")
    return ok


def _clean_master() -> str:
    _git("fetch", "-q", "origin", "master")
    if _git("rev-parse", "--abbrev-ref", "HEAD") != "master" or _git("rev-parse", "HEAD") != _git("rev-parse", "origin/master"):
        raise Refused("run from master at origin/master (git switch master && git pull), so the sweep is master's own")
    if _git("status", "--porcelain", "--untracked-files=no"):
        raise Refused("the checkout has uncommitted changes to tracked files, so the sweep may not be master's own")
    return _git("rev-parse", "HEAD")


def _identity() -> tuple[str, str]:
    name, email = _git("config", "user.name"), _git("config", "user.email")
    if not name or " " in name or not email.endswith(NOREPLY):
        raise Refused("set this checkout's user.name to your GitHub handle and user.email to its noreply address")
    return name, email


def sweep(pr: str, env: dict[str, str]) -> tuple[dict, str]:
    """Sweep PR <pr> at one head commit; return the PR as read and that commit."""
    view = _view(pr)
    if view["state"] != "OPEN" or view["baseRefName"] != "master":
        raise Refused(f"PR #{pr} is {view['state'].lower()} against {view['baseRefName']}, not open against master")
    _git("fetch", "-q", "origin", f"pull/{pr}/head")
    head = _git("rev-parse", "FETCH_HEAD")
    if head != view["headRefOid"]:
        raise Refused(f"PR #{pr} moved while it was fetched; run it again")
    ok = _sweep(f"{view['title']}\n\n{view['body']}\n", "the PR's title or body", env)
    for n, sha in enumerate(_git("rev-list", "--reverse", f"origin/master..{head}").split(), 1):
        ok &= _sweep(_git("log", "-1", "--format=%B", sha), f"commit {n} of the PR", env)
    with tempfile.TemporaryDirectory(prefix="premerge.") as work:
        tree = Path(work) / "head"
        _git("worktree", "add", "-q", "--detach", str(tree), head)
        try:
            ok &= subprocess.run([sys.executable, "-I", str(SWEEP)], env={**env, "OPENASSIST_IDENTITY_TREE": str(tree)}).returncode == 0
        finally:
            subprocess.run(["git", "-C", str(REPO), "worktree", "remove", "--force", str(tree)], check=False)
    again = _view(pr)
    if (again["headRefOid"], again["title"], again["body"]) != (head, view["title"], view["body"]):
        raise Refused(f"PR #{pr}'s head, title or body changed during the sweep; run it again")
    if not ok:
        raise Refused(f"PR #{pr} at {head[:12]} is NOT clean (above, categories only)")
    return view, head


def _checks_pass(pr: str, fork: bool) -> None:
    checks = json.loads(_run("gh", "pr", "checks", pr, "--json", "name,bucket"))
    bad = [c["name"] for c in checks if c["bucket"] not in ("pass", "skipping")
           and not (fork and c["bucket"] == "fail" and c["name"] in FORK_MAY_FAIL)]
    if not checks or bad:
        raise Refused(f"PR #{pr}'s checks are not all green: {', '.join(bad) or 'none reported'}")


_REVIEWS = """query($owner: String!, $repo: String!, $pr: Int!) { repository(owner: $owner, name: $repo) {
  pullRequest(number: $pr) {
    reviews(last: 100) { totalCount nodes { author { __typename login } commit { oid } } }
    reviewThreads(first: 100) { totalCount nodes { isResolved path line
      comments(first: 100) { totalCount nodes { author { login } } } } }
  } } }"""
#: The one account whose review counts as Copilot's (GraphQL drops REST's `[bot]` suffix); a user named `copilot-x` is not it.
COPILOT_REVIEWER = "copilot-pull-request-reviewer"


def _is_copilot(author: dict | None) -> bool:
    return (author or {}).get("__typename") == "Bot" and (author or {}).get("login") == COPILOT_REVIEWER


def review_gaps(pull: dict, head: str, me: str) -> list[str]:
    """What stops a merge in the PR's reviews (GraphQL `pullRequest` above): an empty list lands. `me` is the handle
    landing it: a thread `me` opened needs no answer from someone else, only resolving."""
    reviews, threads = pull["reviews"], pull["reviewThreads"]
    partial = [what for what, conn in (("reviews", reviews), ("review threads", threads),
                                        *(("comments in one thread", t["comments"]) for t in threads["nodes"]))
               if conn.get("totalCount", 0) > len(conn["nodes"])]
    if partial:
        return [f"more {partial[0]} than one read returns: check this PR by hand"]
    gaps = []
    if not any(_is_copilot(r.get("author")) for r in reviews["nodes"]):
        gaps.append("no Copilot review of this PR")
    for thread in threads["nodes"]:
        authors = [(c.get("author") or {}).get("login") for c in thread["comments"]["nodes"]]
        where = f"{thread.get('path')}:{thread.get('line') or '-'}"
        if not thread["isResolved"]:
            gaps.append(f"an unresolved thread at {where}")
        elif authors and authors[0] != me and not any(a != authors[0] for a in authors[1:]):
            gaps.append(f"a thread at {where} resolved with no answer (reply with the fix's sha, or why it is declined)")
    return gaps


def _reviews(pr: str) -> dict:
    owner, repo = _run("gh", "repo", "view", "--json", "owner,name", "--jq", '.owner.login + " " + .name').split()
    data = json.loads(_run("gh", "api", "graphql", "-f", f"query={_REVIEWS}", "-F", f"owner={owner}", "-F", f"repo={repo}",
                           "-F", f"pr={pr}"))
    return data["data"]["repository"]["pullRequest"]


def _reviewed(pr: str, head: str, without_copilot: str | None, me: str, env: dict[str, str]) -> None:
    pull = _reviews(pr)
    gaps = review_gaps(pull, head, me)
    copilot_gap = [g for g in gaps if g.startswith("no Copilot review")]
    if copilot_gap and without_copilot:
        gaps.remove(copilot_gap[0])
    if copilot_gap and not without_copilot:
        _run("gh", "pr", "edit", pr, "--add-reviewer", "@copilot")
        gaps[gaps.index(copilot_gap[0])] += " (requested now: run again once it has reviewed)"
    if gaps:
        raise Refused(f"PR #{pr} is not reviewed: " + "; ".join(gaps))
    if without_copilot:
        waiver = f"Landing {head[:12]} without a Copilot review: {without_copilot}"
        if not _sweep(waiver, "the waiver's reason", env):  # it is posted on a public PR, like any other text
            raise Refused("the waiver's reason is not clean: say why without it")
        _run("gh", "pr", "comment", pr, "--body", waiver)


#: A `Co-authored-by` trailer in a PR's commit is kept only with a no-reply address, so a squash never publishes a mailbox.
NOREPLY_DOMAINS = ("users.noreply.github.com", "anthropic.com")
_TRAILER = re.compile(r"^co-authored-by:\s*([^<\n]+?)\s*<([^>\s]+@(?:" + "|".join(map(re.escape, NOREPLY_DOMAINS)) + r"))>\s*$", re.I | re.M)


def _co_authors(pr: str, name: str) -> list[str]:
    """Each other author of the PR's commits, and each no-reply co-author their messages name (an agent among them), as GitHub's
    squash keeps them."""
    pages = json.loads(_run("gh", "api", "--paginate", "--slurp", f"repos/{{owner}}/{{repo}}/pulls/{pr}/commits"))
    seen: dict[str, str] = {}
    for commit in (c for page in pages for c in page):
        user = commit.get("author") or {}
        if user.get("login") and user["login"] != name:
            seen[user["login"]] = f"Co-authored-by: {user['login']} <{user['id']}+{user['login']}{NOREPLY}>"
        for who, address in _TRAILER.findall((commit.get("commit") or {}).get("message") or ""):
            if who.strip() != name and address.lower() not in {line.split("<")[-1].rstrip(">").lower() for line in seen.values()}:
                seen[address.lower()] = f"Co-authored-by: {who.strip()} <{address}>"
    return list(seen.values())


def merge(pr: str, view: dict, head: str, master: str, env: dict[str, str], without_copilot: str | None = None) -> None:
    name, email = _identity()
    _checks_pass(pr, view["isCrossRepository"])
    _reviewed(pr, head, without_copilot, name, env)
    ident = {**env, "TZ": "UTC", "GIT_AUTHOR_NAME": name, "GIT_AUTHOR_EMAIL": email,
             "GIT_COMMITTER_NAME": name, "GIT_COMMITTER_EMAIL": email}
    commits = _git("rev-list", f"{master}..{head}").split()
    own = f"{name} <{email}>|{name} <{email}>"
    as_is = (len(commits) == 1 and _git("rev-parse", f"{head}^") == master
             and _git("log", "-1", "--format=%an <%ae>|%cn <%ce>", head) == own
             and _git("log", "-1", "--format=%ai|%ci", head).count("+0000") == 2)
    if as_is:
        landed = head
    else:
        message = "\n".join([f"{view['title']} (#{pr})", "", view["body"].strip(), "", *_co_authors(pr, name)]).strip() + "\n"
        if not _sweep(message, "the squash commit's message", env):
            raise Refused("the squash commit's message is not clean")
        with tempfile.TemporaryDirectory(prefix="merge.") as work:
            tree = Path(work) / "squash"
            _git("worktree", "add", "-q", "--detach", str(tree), master)
            try:
                done = subprocess.run(["git", "-C", str(tree), "merge", "--squash", "-q", head], capture_output=True, text=True)
                if done.returncode:
                    raise Refused(f"PR #{pr} does not apply cleanly on master: bring master into the branch first")
                subprocess.run(["git", "-C", str(tree), "commit", "-q", "--no-verify", "-F", "-"], input=message,
                               text=True, env=ident, check=True)
                landed = _git("-C", str(tree), "rev-parse", "HEAD")
            finally:
                subprocess.run(["git", "-C", str(REPO), "worktree", "remove", "--force", str(tree)], check=False)
    _git("push", "origin", f"{landed}:refs/heads/master")  # the pre-push hook checks identity, time zone and message
    if not as_is:
        # Landed already: closing and tidying cannot refuse it. The branch goes from origin only; a local one may be a worktree's.
        _run("gh", "pr", "close", pr, "--comment", f"Landed on master as {landed}, squashed.")
        if not view["isCrossRepository"]:
            subprocess.run(["git", "-C", str(REPO), "push", "-q", "origin", "--delete", view["headRefName"]], check=False)
    print(f"merge: PR #{pr} landed on master as {landed[:12]}" + ("" if as_is else ", squashed; the PR is closed with a link"))


def main() -> int:
    args = sys.argv[1:]
    do_merge = "--merge" in args
    without = [a.split("=", 1)[1].strip() for a in args if a.startswith("--without-copilot=")]
    args = [a for a in args if a != "--merge" and not a.startswith("--without-copilot=")]
    if len(args) != 1 or not args[0].isdigit() or (without and not all(without)) or (without and not do_merge):
        print("usage: make premerge PR=<number>   |   make merge PR=<number> [WITHOUT_COPILOT='<reason>']", file=sys.stderr)
        return 2
    pr = args[0]
    listed = Path(os.environ.get("OPENASSIST_SCRUB_DENYLIST") or REPO / "scrub-denylist.txt")
    if not listed.is_file() or not listed.read_text(encoding="utf-8").strip():
        print(f"premerge: no private term list at {listed}; nothing was checked", file=sys.stderr)
        return 1
    env = {**os.environ, "OPENASSIST_SCRUB_DENYLIST": str(listed)}
    try:
        master = _clean_master()
        view, head = sweep(pr, env)
        print(f"premerge: PR #{pr} at {head[:12]} is clean, with the private list applied")
        if do_merge:
            merge(pr, view, head, master, env, without[0] if without else None)
    except Refused as why:
        print(f"premerge: refused, {why}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

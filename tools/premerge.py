#!/usr/bin/env python3
"""`make premerge PR=<n>` sweeps a pull request with the local private term list; `make merge PR=<n>` then lands it.

pr-text.yml sweeps a PR in CI, but GitHub gives a fork's PR no secrets, so there the list is not applied. This applies it:
the PR's title and body (what the squash commit is made from), each commit's message, and the PR's files, swept by
master's `deploy/no-identity.py`. The PR's files are fetched and read, never run.

After the guards below, `--merge` has GitHub squash the PR (`gh pr merge --squash`, bound to the checked head commit),
so the PR shows as merged and `master` gets one commit per PR. The author is the maintainer; every `Co-authored-by` in
the PR's commits (Claude's included) is kept, at no-reply addresses only. GitHub's ruleset (green checks, threads
resolved, CodeQL) judges the merge too; only a fork's PR passes `--admin`, because its required pr-text fails by design
without the private list, which this tool applies instead.

Guards, each a refusal:
- run from a clean `master` equal to `origin/master`, with no untracked Python under tools/ or deploy/, so the sweep that
  judges the PR is master's and nothing beside it is imported in its place;
- the sweep is bound to one head commit: the PR's head, title and body are read again after it and must be unchanged;
- `--merge` lands only a head that already holds the current master, so the squash is that head's own tree, the one CI
  checked; a branch behind master is told to merge it in, which runs CI again;
- `--merge` reads the checks of that head commit itself: `check` (`check-fork` for a fork) passed, `gitleaks` and `pr-text`
  ran, every other check passed, and only the jobs that skip on a PR by design skipped; a fork's `pr-text` may fail,
  since it never had the list;
- `--merge` needs the review the ruleset asks for, which the bypass push would skip: a Copilot review of that head
  commit, no change still requested by a person, every review thread resolved, and every thread someone else opened
  answered in it. With no Copilot review at all it requests one and refuses. Copilot reviews once, when the PR opens, so
  review rounds stay capped: a head pushed after its review lands only with `--without-copilot=<what changed>`, which is
  posted on the PR with the commit Copilot did review.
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
#: The job that must have passed on the head: the same-repository PR tier, or a fork's.
GATE = {False: "check", True: "check-fork"}
#: Checks the master ruleset requires beside the gate, which must have run on the head as well.
REQUIRED = ("gitleaks", "pr-text")
#: Jobs that skip on a pull request by design: the other side's gate, the nightly's two jobs, the docs site's deploy, and
#: the journey on a PR that does not change how the stack is built (when it does, JOURNEY must have passed instead).
MAY_SKIP = frozenset({"check", "check-fork", "kick", "nightly", "deploy", "journey"})
#: The full-stack journey's check-run, as ci.yml's `journey` job calls journey-full.yml.
JOURNEY = "journey / journey-full"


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
                           "title,body,headRefOid,headRefName,baseRefName,state,isCrossRepository,author"))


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
    # Ignored files too: a gitignored tools/json.py would still be imported before the standard library's.
    shadows = [p for p in _git("ls-files", "--others", "-z", "--", "tools", "deploy").split("\0") if p.endswith(".py")]
    if shadows:
        raise Refused(f"untracked Python beside the tools could be imported in their place: {', '.join(shadows[:3])}; move it out")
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


def check_gaps(runs: list[dict], fork: bool, journey: bool = False) -> list[str]:
    """What stops a merge in the head commit's check-runs (`id`, `name`, `status`, `conclusion`); each name counts by its
    newest run. `journey`: the change needs the full-stack journey passed too. An empty list lands."""
    newest: dict[str, dict] = {}
    for run in runs:
        if run["name"] not in newest or run["id"] > newest[run["name"]]["id"]:
            newest[run["name"]] = run
    gate = GATE[fork]
    gaps = [] if (newest.get(gate) or {}).get("conclusion") == "success" else [f"`{gate}` has not passed on the head"]
    gaps += [f"`{name}` did not run on the head" for name in REQUIRED if name not in newest]
    if journey and JOURNEY not in newest:
        gaps.append(f"`{JOURNEY}` did not run on the head, and this change touches how the stack is built")
    for name, run in sorted(newest.items()):
        conclusion = run.get("conclusion")
        if name == gate or conclusion == "success" or (conclusion == "skipped" and name in MAY_SKIP):
            continue
        if fork and conclusion == "failure" and name in FORK_MAY_FAIL:
            continue
        gaps.append(f"{name} is {conclusion or run.get('status')}")
    return gaps


def _needs_journey(master: str, head: str) -> bool:
    """Whether the PR's change needs the full-stack journey, by this checkout's (master's) repo_sets, never the PR's."""
    sys.path.insert(0, str(REPO / "tools"))
    import repo_sets  # noqa: PLC0415  (a sibling module, read from master's checkout)
    return repo_sets.pr_journey([p for p in _git("diff", "--no-renames", "--name-only", "-z", f"{master}...{head}").split("\0") if p])


def _checks_pass(head: str, fork: bool, journey: bool = False) -> None:
    listed = _run("gh", "api", "--paginate", f"repos/{{owner}}/{{repo}}/commits/{head}/check-runs?per_page=100",
                  "--jq", ".check_runs[] | {id, name, status, conclusion}")
    gaps = check_gaps([json.loads(line) for line in listed.splitlines() if line.strip()], fork, journey)
    if gaps:
        raise Refused(f"the checks of {head[:12]} do not allow a merge: {'; '.join(gaps)}")


_REVIEWS = """query($owner: String!, $repo: String!, $pr: Int!) { repository(owner: $owner, name: $repo) {
  pullRequest(number: $pr) {
    reviews(last: 100) { totalCount nodes { author { __typename login } state commit { oid } } }
    reviewThreads(first: 100) { totalCount nodes { isResolved path line
      comments(first: 100) { totalCount nodes { author { login } } } } }
  } } }"""
#: The one account whose review counts as Copilot's (GraphQL drops REST's `[bot]` suffix); a user named `copilot-x` is not it.
COPILOT_REVIEWER = "copilot-pull-request-reviewer"
NO_COPILOT = "no Copilot review of this PR"
OLD_COPILOT = "no Copilot review of the head"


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
    copilot = [r for r in reviews["nodes"] if _is_copilot(r.get("author")) and r.get("state") != "DISMISSED"]
    if not copilot:
        gaps.append(NO_COPILOT)
    elif not any((r.get("commit") or {}).get("oid") == head for r in copilot):
        gaps.append(f"{OLD_COPILOT} {head[:12]}: it reviewed {((copilot[-1].get('commit') or {}).get('oid') or '?')[:12]}")
    standing: dict[str, str] = {}                     # each person's newest review that approves, asks or was dismissed
    for review in reviews["nodes"]:
        who = (review.get("author") or {}).get("login")
        if who and not _is_copilot(review.get("author")) and review.get("state") in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            standing[who] = review["state"]
    gaps += [f"{who} requested changes" for who, state in standing.items() if state == "CHANGES_REQUESTED"]
    for thread in threads["nodes"]:
        if not thread["isResolved"]:
            gaps.append(f"an unresolved thread at {_where(thread)}")
        elif _unanswered(thread, me):
            gaps.append(f"a thread at {_where(thread)} resolved with no answer (reply with the fix's sha, or why it is declined)")
    return gaps


def _where(thread: dict) -> str:
    """Where a thread sits. The PR names its paths and a CI log reads `::` and `##[` as commands, so only the characters
    of an ordinary path are printed, each other one as `?`."""
    return f"{re.sub(r'[^A-Za-z0-9._/@+-]', '?', str(thread.get('path')))}:{thread.get('line') or '-'}"


def _unanswered(thread: dict, me: str) -> bool:
    """A thread someone other than `me` opened, with no word yet from anyone but its opener. GraphQL names an app
    without REST's `[bot]` suffix, so `me` is compared without it."""
    authors = [(c.get("author") or {}).get("login") for c in thread["comments"]["nodes"]]
    return bool(authors) and authors[0] != me.removesuffix("[bot]") and not any(a != authors[0] for a in authors[1:])


def answer_gaps(pull: dict, author: str) -> list[str]:
    """What the `answered` check (review-threads.yml) fails on: each thread someone other than the PR's `author` opened
    (Copilot, code scanning, a person) that has no answer in it yet, open or resolved. GitHub's ruleset refuses a merge
    while a thread is open; this refuses one where a thread was resolved without a word."""
    threads = pull["reviewThreads"]
    if any(conn.get("totalCount", 0) > len(conn["nodes"]) for conn in (threads, *(t["comments"] for t in threads["nodes"]))):
        return ["more review threads or comments than one read returns: check this PR by hand"]
    return [f"a thread at {_where(t)} has no answer: reply with the fix's sha, or why it is declined, then resolve it"
            for t in threads["nodes"] if _unanswered(t, author)]


def _reviews(pr: str) -> dict:
    owner, repo = _run("gh", "repo", "view", "--json", "owner,name", "--jq", '.owner.login + " " + .name').split()
    data = json.loads(_run("gh", "api", "graphql", "-f", f"query={_REVIEWS}", "-F", f"owner={owner}", "-F", f"repo={repo}",
                           "-F", f"pr={pr}"))
    return data["data"]["repository"]["pullRequest"]


def _reviewed(pr: str, head: str, without_copilot: str | None, me: str, env: dict[str, str]) -> None:
    pull = _reviews(pr)
    gaps = review_gaps(pull, head, me)
    copilot_gap = [g for g in gaps if g.startswith((NO_COPILOT, OLD_COPILOT))]
    if copilot_gap and without_copilot:
        gaps.remove(copilot_gap[0])
    elif copilot_gap and copilot_gap[0] == NO_COPILOT:
        _run("gh", "pr", "edit", pr, "--add-reviewer", "@copilot")
        gaps[gaps.index(NO_COPILOT)] += " (requested now: run again once it has reviewed)"
    elif copilot_gap:                                # it reviews once: say what changed since, rather than ask again
        gaps[gaps.index(copilot_gap[0])] += " (answer its threads, then land with WITHOUT_COPILOT='<what changed since>')"
    if gaps:
        raise Refused(f"PR #{pr} is not reviewed: " + "; ".join(gaps))
    if without_copilot:
        reviewed = copilot_gap[0].split(": it reviewed ")[-1] if copilot_gap and ": it reviewed " in copilot_gap[0] else ""
        waiver = (f"Landing {head[:12]} without a Copilot review of it"
                  + (f" (Copilot reviewed {reviewed})" if reviewed else "") + f": {without_copilot}")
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


def _holds(master: str, head: str) -> bool:
    """Whether `master` is an ancestor of `head`: then squashing `head` onto `master` gives `head`'s own tree."""
    return subprocess.run(["git", "-C", str(REPO), "merge-base", "--is-ancestor", master, head]).returncode == 0


def merge(pr: str, view: dict, head: str, master: str, env: dict[str, str], without_copilot: str | None = None) -> None:
    if not _holds(master, head):
        raise Refused(f"PR #{pr} at {head[:12]} was checked without master {master[:12]}: bring master into the branch "
                      "(git merge origin/master, then push), which runs CI on the tree that would land, and merge again")
    name, _ = _identity()
    _checks_pass(head, view["isCrossRepository"], _needs_journey(master, head))
    _reviewed(pr, head, without_copilot, name, env)
    subject = f"{view['title']} (#{pr})"
    author = (view.get("author") or {}).get("login") or name   # the squash's author; everyone else is credited
    body = "\n".join([view["body"].strip(), "", *_co_authors(pr, author)]).strip() + "\n"
    if not _sweep(f"{subject}\n\n{body}", "the squash commit's message", env):
        raise Refused("the squash commit's message is not clean")
    # A fork's PR fails the required pr-text by design (no secret, so no private list), and this tool has applied the
    # list instead: only there does the merge pass --admin. A branch PR goes through GitHub's own gate.
    bypass = ["--admin"] if view["isCrossRepository"] else []
    _run("gh", "pr", "merge", pr, "--squash", *bypass, "--match-head-commit", head, "--subject", subject, "--body", body)
    landed = _run("gh", "pr", "view", pr, "--json", "mergeCommit", "--jq", ".mergeCommit.oid")
    print(f"merge: PR #{pr} (head {head[:12]}) squashed onto master as {landed[:12] or 'unknown: read the PR'}")


def main() -> int:
    args = sys.argv[1:]
    if args[:1] == ["--answered"]:                   # review-threads.yml: master's rule, read-only, no private list needed
        if len(args) != 3 or not args[1].isdigit() or not args[2]:
            print("usage: premerge.py --answered <pr> <author>", file=sys.stderr)
            return 2
        gaps = answer_gaps(_reviews(args[1]), args[2])
        for gap in gaps:                             # a path is the PR's to name: `_where` prints it safe
            print(f"  - {gap}")
        print(f"answered: PR #{args[1]}: " + (f"{len(gaps)} thread(s) with no answer" if gaps else "every review thread has an answer"))
        return 1 if gaps else 0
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

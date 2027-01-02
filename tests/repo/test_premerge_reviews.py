"""`make merge` lands by bypass, so it holds the review the ruleset would: a Copilot review of the head, no change a
person still requests, every thread resolved, and every thread someone else opened answered before it was resolved; and
the checks of that same head (tools/premerge.py)."""

from __future__ import annotations

import importlib.util
import sys

import pytest
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location("premerge", Path(__file__).resolve().parents[2] / "tools" / "premerge.py")
premerge = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(premerge)

HEAD = "a" * 40
COPILOT = "copilot-pull-request-reviewer"
ME = "maintainer"


def _author(who):
    return {"__typename": "Bot" if who == COPILOT else "User", "login": who}


def _pull(reviews, threads=()):
    """`reviews`: (who, sha) or (who, sha, state); a review's state is COMMENTED unless given."""
    return {"reviews": {"nodes": [{"author": _author(r[0]), "commit": {"oid": r[1]}, "state": r[2] if len(r) > 2 else "COMMENTED"}
                                  for r in reviews]},
            "reviewThreads": {"nodes": [{"isResolved": done, "path": "core/x.py", "line": 3,
                                         "comments": {"nodes": [{"author": {"login": a}} for a in authors]}}
                                        for done, authors in threads]}}


def test_a_copilot_review_of_the_head_with_every_thread_answered_and_resolved_lands():
    assert premerge.review_gaps(_pull([(COPILOT, HEAD)], [(True, [COPILOT, "maintainer"])]), HEAD, ME) == []


def test_no_copilot_review_or_one_of_an_older_commit_stops_the_merge():
    assert premerge.review_gaps(_pull([]), HEAD, ME) == ["no Copilot review of this PR"]
    assert premerge.review_gaps(_pull([("someone", HEAD)]), HEAD, ME) == ["no Copilot review of this PR"]
    assert premerge.review_gaps(_pull([(COPILOT, HEAD, "DISMISSED")]), HEAD, ME) == ["no Copilot review of this PR"]
    # A head pushed after the review (a rewrite as much as a fix) was not reviewed: it lands only with a stated waiver.
    assert premerge.review_gaps(_pull([(COPILOT, "b" * 40)]), HEAD, ME) == [
        f"no Copilot review of the head {HEAD[:12]}: it reviewed {'b' * 12}"]


def test_a_change_a_person_still_requests_stops_the_merge_until_they_approve_or_it_is_dismissed():
    asked = [(COPILOT, HEAD), ("reviewer", "b" * 40, "CHANGES_REQUESTED")]
    assert premerge.review_gaps(_pull(asked), HEAD, ME) == ["reviewer requested changes"]
    for after in ("APPROVED", "DISMISSED"):
        assert premerge.review_gaps(_pull([*asked, ("reviewer", HEAD, after)]), HEAD, ME) == []
    assert premerge.review_gaps(_pull([*asked, ("reviewer", HEAD, "COMMENTED")]), HEAD, ME) == ["reviewer requested changes"]


def test_an_open_thread_or_one_resolved_with_no_answer_stops_the_merge():
    gaps = premerge.review_gaps(_pull([(COPILOT, HEAD)], [(False, [COPILOT, "maintainer"]), (True, [COPILOT]),
                                                          (True, [COPILOT, COPILOT])]), HEAD, ME)
    assert gaps == ["an unresolved thread at core/x.py:3"] + [
        "a thread at core/x.py:3 resolved with no answer (reply with the fix's sha, or why it is declined)"] * 2


def test_without_copilot_needs_a_reason_and_a_merge(monkeypatch):
    for argv in (["7", "--merge", "--without-copilot="], ["7", "--without-copilot=quota spent"]):
        monkeypatch.setattr(sys, "argv", ["premerge.py", *argv])
        assert premerge.main() == 2



def test_only_the_copilot_bot_counts_not_a_user_whose_login_starts_with_copilot():
    lookalike = {"reviews": {"nodes": [{"author": {"__typename": "User", "login": "copilot-example-reviewer"},
                                        "commit": {"oid": HEAD}},
                                       {"author": {"__typename": "User", "login": COPILOT}, "commit": {"oid": HEAD}}]},
                 "reviewThreads": {"nodes": []}}
    assert premerge.review_gaps(lookalike, HEAD, ME) == ["no Copilot review of this PR"]


def test_a_thread_the_lander_opened_needs_resolving_but_no_second_voice():
    assert premerge.review_gaps(_pull([(COPILOT, HEAD)], [(True, [ME]), (True, [ME, ME])]), HEAD, ME) == []
    assert premerge.review_gaps(_pull([(COPILOT, HEAD)], [(False, [ME])]), HEAD, ME) == [
        "an unresolved thread at core/x.py:3"]


def test_more_reviews_threads_or_comments_than_one_read_returns_refuses_instead_of_guessing():
    for key in ("reviews", "reviewThreads"):
        pull = _pull([(COPILOT, HEAD)], [(True, [COPILOT, ME])])
        pull[key]["totalCount"] = 101
        assert premerge.review_gaps(pull, HEAD, ME) == [
            f"more {'reviews' if key == 'reviews' else 'review threads'} than one read returns: check this PR by hand"]
    pull = _pull([(COPILOT, HEAD)], [(True, [COPILOT, ME])])
    pull["reviewThreads"]["nodes"][0]["comments"]["totalCount"] = 101
    assert premerge.review_gaps(pull, HEAD, ME) == ["more comments in one thread than one read returns: check this PR by hand"]


class _Calls:
    """`merge()` with git and gh stubbed: what it ran, and a refusal if it tried to push."""

    def __init__(self, monkeypatch, pull, clean=True, holds=True):
        self.ran: list[tuple[str, ...]] = []
        monkeypatch.setattr(premerge, "_holds", lambda master, head: holds)
        monkeypatch.setattr(premerge, "_identity", lambda: (ME, f"1+{ME}{premerge.NOREPLY}"))
        monkeypatch.setattr(premerge, "_checks_pass", lambda head, fork, journey=False: None)
        monkeypatch.setattr(premerge, "_needs_journey", lambda master, head: False)
        monkeypatch.setattr(premerge, "_reviews", lambda pr: pull)
        monkeypatch.setattr(premerge, "_sweep", lambda text, what, env: clean)
        monkeypatch.setattr(premerge, "_run", lambda *args: self.ran.append(args) or "")
        monkeypatch.setattr(premerge, "_git", self._git)

    def _git(self, *args):
        self.ran.append(("git",) + args)
        if args[0] == "push":
            raise AssertionError("pushed")
        return ""

    def merge(self, without=None, author=None, fork=False):
        view = {"isCrossRepository": fork, "title": "t", "body": "b", "author": {"login": author} if author else None}
        premerge.merge("7", view, HEAD, "m" * 40, {}, without)

    def posted(self):
        return [c for c in self.ran if c[:3] == ("gh", "pr", "comment")]


def test_merge_refuses_before_any_push_without_a_review_or_with_an_open_thread(monkeypatch):
    for pull in (_pull([]), _pull([(COPILOT, HEAD)], [(False, [COPILOT])])):
        calls = _Calls(monkeypatch, pull)
        with pytest.raises(premerge.Refused, match="is not reviewed"):
            calls.merge()
        assert not any(c[:2] == ("git", "push") for c in calls.ran)


def test_a_head_without_the_current_master_is_refused_before_anything_else_and_one_with_it_goes_on(monkeypatch):
    """CI checked the PR merged with the master of its run; a squash onto a newer master lands a tree nobody checked."""
    calls = _Calls(monkeypatch, _pull([(COPILOT, HEAD)]), holds=False)
    with pytest.raises(premerge.Refused, match="bring master into the branch"):
        calls.merge()
    assert not calls.ran, "refused before any check, review read, post or push"
    calls = _Calls(monkeypatch, _pull([(COPILOT, HEAD)]))
    claude = "Co-authored-by: Claude <noreply" + "@" + premerge.NOREPLY_DOMAINS[1] + ">"   # spelled from the tool's own list
    monkeypatch.setattr(premerge, "_co_authors", lambda pr, name: [claude])
    calls.merge()                                                  # master has not moved: GitHub squashes that head
    merged = [c for c in calls.ran if c[:3] == ("gh", "pr", "merge")]
    assert merged == [("gh", "pr", "merge", "7", "--squash", "--match-head-commit", HEAD,
                       "--subject", "t (#7)", "--body", f"b\n\n{claude}\n")]
    assert not any(c[:2] == ("git", "push") for c in calls.ran), "GitHub lands it; nothing is pushed from here"


def test_only_a_forks_pr_merges_with_admin(monkeypatch):
    """A branch PR meets GitHub's own gate; a fork's fails the required pr-text by design, so only it is bypassed."""
    for fork, flags in ((False, ()), (True, ("--admin",))):
        calls = _Calls(monkeypatch, _pull([(COPILOT, HEAD)]))
        monkeypatch.setattr(premerge, "_co_authors", lambda pr, name: [])
        calls.merge(fork=fork)
        merged = [c for c in calls.ran if c[:3] == ("gh", "pr", "merge")]
        assert merged and merged[0][5:5 + len(flags)] == flags and ("--admin" in merged[0]) == fork


def test_holds_reads_ancestry_from_git(tmp_path, monkeypatch):
    import subprocess
    git = lambda *a: subprocess.run(["git", "-C", str(tmp_path), *a], check=True, capture_output=True, text=True).stdout.strip()
    git("init", "-q", "-b", "master")
    for who in ("a", "b"):
        (tmp_path / who).write_text(who)
        git("add", who)
        git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", who)
    old, new = git("rev-parse", "HEAD~1"), git("rev-parse", "HEAD")
    monkeypatch.setattr(premerge, "REPO", tmp_path)
    assert premerge._holds(old, new) and not premerge._holds(new, old)


def test_a_waiver_skips_only_the_copilot_review_and_is_swept_before_it_is_posted(monkeypatch):
    calls = _Calls(monkeypatch, _pull([], [(False, [ME])]))
    with pytest.raises(premerge.Refused, match="unresolved thread"):
        calls.merge(without="quota spent")
    assert not calls.posted(), "an open thread still stops a waived merge, before anything is posted"
    calls = _Calls(monkeypatch, _pull([]), clean=False)
    with pytest.raises(premerge.Refused, match="waiver's reason is not clean"):
        calls.merge(without="a private word")
    assert not calls.posted() and not any(c[:2] == ("git", "push") for c in calls.ran)


def test_the_squash_keeps_each_no_reply_co_author_and_never_a_mailbox(monkeypatch):
    agent = "noreply" + "@" + premerge.NOREPLY_DOMAINS[1]          # the model's no-reply trailer, spelled from the tool's own list
    commits = [{"author": {"login": ME, "id": 1}, "commit": {"message": f"x\n\nCo-Authored-By: Claude Opus 5.5 <{agent}>\n"}},
               {"author": {"login": ME, "id": 1}, "commit": {"message": f"y\n\nCo-authored-by: Claude Opus 5.5 <{agent}>\n"
                                                                        "Co-authored-by: Someone <someone@example.com>\n"}},
               {"author": {"login": "helper", "id": 7}, "commit": {"message": "z"}}]
    monkeypatch.setattr(premerge, "_run", lambda *argv: premerge.json.dumps([commits]))
    assert premerge._co_authors("1", ME) == [f"Co-authored-by: Claude Opus 5.5 <{agent}>",
                                              f"Co-authored-by: helper <7+helper{premerge.NOREPLY}>"]


def test_a_review_of_an_older_commit_is_not_asked_again_and_the_waiver_names_the_commit_it_did_review(monkeypatch):
    calls = _Calls(monkeypatch, _pull([(COPILOT, "b" * 40)]))
    with pytest.raises(premerge.Refused, match="WITHOUT_COPILOT='<what changed since>'"):
        calls.merge()
    assert not any(c[:3] == ("gh", "pr", "edit") for c in calls.ran), "Copilot reviews once: no second request"
    calls = _Calls(monkeypatch, _pull([(COPILOT, "b" * 40)]))
    monkeypatch.setattr(premerge, "_co_authors", lambda pr, name: [])
    calls.merge(without="the two threads' fixes")                  # past the review: the waiver is posted first
    assert calls.posted()[0][-1] == (f"Landing {HEAD[:12]} without a Copilot review of it (Copilot reviewed {'b' * 12}): "
                                     "the two threads' fixes")


def _run_of(name, conclusion="success", status="completed", id=1):
    return {"id": id, "name": name, "status": status, "conclusion": conclusion}


GREEN = [_run_of("check"), _run_of("check-fork", "skipped"), _run_of("nightly", "skipped"), _run_of("pr-text"),
         _run_of("gitleaks"), _run_of("deploy", "skipped")]


def test_the_checks_of_the_head_land_only_with_the_gate_passed_and_nothing_else_failed_or_skipped_unexpectedly():
    assert premerge.check_gaps(GREEN, fork=False) == []
    assert premerge.check_gaps([r for r in GREEN if r["name"] != "check"], fork=False) == ["`check` has not passed on the head"]
    skipped = [_run_of("check", "skipped") if r["name"] == "check" else r for r in GREEN]
    assert premerge.check_gaps(skipped, fork=False) == ["`check` has not passed on the head"]
    assert premerge.check_gaps([*GREEN, _run_of("gitleaks", "skipped", id=2)], fork=False) == ["gitleaks is skipped"]
    assert premerge.check_gaps([*GREEN, _run_of("codeql", None, "in_progress")], fork=False) == ["codeql is in_progress"]
    assert premerge.check_gaps([*GREEN, _run_of("check", "failure", id=2)], fork=False) == ["`check` has not passed on the head"]
    for required in premerge.REQUIRED:                     # the ruleset's other checks: absent is no pass
        assert premerge.check_gaps([r for r in GREEN if r["name"] != required], fork=False) == [f"`{required}` did not run on the head"]


def test_a_change_to_how_the_stack_is_built_lands_only_with_the_journey_passed():
    skipped = [*GREEN, _run_of("journey", "skipped")]
    assert premerge.check_gaps(skipped, fork=False) == []                    # no such change: the skipped call is fine
    assert premerge.check_gaps(skipped, fork=False, journey=True) == [
        f"`{premerge.JOURNEY}` did not run on the head, and this change touches how the stack is built"]
    assert premerge.check_gaps([*GREEN, _run_of(premerge.JOURNEY)], fork=False, journey=True) == []
    assert premerge.check_gaps([*GREEN, _run_of(premerge.JOURNEY, "failure")], fork=False, journey=True) == [
        f"{premerge.JOURNEY} is failure"]
    assert premerge.check_gaps([*GREEN, _run_of(premerge.JOURNEY, None, "in_progress")], fork=False, journey=True) == [
        f"{premerge.JOURNEY} is in_progress"]


def test_the_journey_merge_requires_is_the_one_ci_starts_from_the_base_branchs_scope():
    import yaml
    workflows = Path(__file__).resolve().parents[2] / ".github" / "workflows"
    job = yaml.safe_load((workflows / "ci.yml").read_text(encoding="utf-8"))["jobs"]["journey"]
    called = yaml.safe_load((workflows / "journey-full.yml").read_text(encoding="utf-8"))["jobs"]
    assert job["uses"] == "./.github/workflows/journey-full.yml" and job["needs"] == ["check", "check-fork"]
    assert job["if"].startswith("!cancelled() && github.event_name == 'pull_request'"), "a skipped kick must not skip it"
    assert "needs.check.outputs.journey == 'true'" in job["if"] and "needs.check-fork.outputs.journey == 'true'" in job["if"]
    assert premerge.JOURNEY == f"journey / {called['journey-full']['name']}"


def test_whether_a_merge_needs_the_journey_is_read_from_masters_paths_on_the_prs_diff(monkeypatch):
    asked = []
    monkeypatch.setattr(premerge, "_git", lambda *a: asked.append(a) or "deploy/openassist.Dockerfile\0README.md\0")
    assert premerge._needs_journey("m" * 40, HEAD) is True
    assert asked == [("diff", "--no-renames", "--name-only", "-z", f"{'m' * 40}...{HEAD}")]
    monkeypatch.setattr(premerge, "_git", lambda *a: "core/agent/loop.py\0README.md\0")
    assert premerge._needs_journey("m" * 40, HEAD) is False


def test_a_skipped_journey_lands_and_a_failed_or_running_one_does_not():
    assert premerge.check_gaps([*GREEN, _run_of("journey", "skipped")], fork=False) == []
    assert premerge.check_gaps([*GREEN, _run_of("journey", "failure")], fork=False) == ["journey is failure"]
    assert premerge.check_gaps([*GREEN, _run_of("journey", None, "in_progress")], fork=False) == ["journey is in_progress"]


def test_a_forks_head_needs_check_fork_and_may_fail_only_pr_text():
    fork = [_run_of("check", "skipped"), _run_of("check-fork"), _run_of("pr-text", "failure"), _run_of("nightly", "skipped"),
            _run_of("gitleaks")]
    assert premerge.check_gaps(fork, fork=True) == []
    assert premerge.check_gaps(fork, fork=False) == ["`check` has not passed on the head", "pr-text is failure"]
    assert premerge.check_gaps([r for r in fork if r["name"] != "check-fork"], fork=True) == ["`check-fork` has not passed on the head"]


def test_the_checks_read_are_the_swept_heads_not_the_prs_current_ones(monkeypatch):
    asked = []
    monkeypatch.setattr(premerge, "_run", lambda *argv: asked.append(argv) or "\n".join(map(premerge.json.dumps, GREEN)))
    premerge._checks_pass(HEAD, fork=False)
    assert f"repos/{{owner}}/{{repo}}/commits/{HEAD}/check-runs?per_page=100" in asked[0]


def test_untracked_python_beside_the_tools_refuses_before_the_sweep_runs(monkeypatch):
    answers = {("rev-parse", "--abbrev-ref", "HEAD"): "master", ("rev-parse", "HEAD"): HEAD, ("rev-parse", "origin/master"): HEAD,
               ("status", "--porcelain", "--untracked-files=no"): ""}
    for listed, refused in (("", False), ("tools/__pycache__/x.cpython-313.pyc", False), ("tools/json.py", True),
                            ("deploy/notes.txt\0deploy/re.py", True)):
        monkeypatch.setattr(premerge, "_git", lambda *a, listed=listed: listed if a[0] == "ls-files" else answers.get(a, ""))
        if refused:
            with pytest.raises(premerge.Refused, match="untracked Python beside the tools"):
                premerge._clean_master()
        else:
            assert premerge._clean_master() == HEAD


def test_a_contributor_pr_credits_everyone_but_its_author_and_the_maintainer_too(monkeypatch):
    calls = _Calls(monkeypatch, _pull([(COPILOT, HEAD)]))
    asked = []
    monkeypatch.setattr(premerge, "_co_authors", lambda pr, author: asked.append(author) or [])
    calls.merge(author="contributor")
    assert asked == ["contributor"], "the squash's author is the PR's author, so only they are left out of the credits"



def test_the_answered_check_fails_on_any_thread_someone_else_opened_with_no_answer_open_or_resolved():
    author = "alice"
    pull = _pull([], [(True, [COPILOT]), (False, ["github-advanced-security"]), (True, ["bob", author]),
                      (False, [author]), (True, [COPILOT, COPILOT])])
    gap = "a thread at core/x.py:3 has no answer: reply with the fix's sha, or why it is declined, then resolve it"
    assert premerge.answer_gaps(pull, author) == [gap, gap, gap]


def test_the_answered_check_reads_an_apps_rest_login_as_its_graphql_one():
    """The event names the author `quill[bot]`; GraphQL names the same app `quill`."""
    assert premerge.answer_gaps(_pull([], [(True, ["quill"])]), "quill[bot]") == []
    assert len(premerge.answer_gaps(_pull([], [(True, ["quill"])]), "quill")) == 0
    assert len(premerge.answer_gaps(_pull([], [(True, [COPILOT])]), "quill[bot]")) == 1


def test_the_answered_check_refuses_a_partial_read_and_escapes_a_path_it_prints(monkeypatch, capsys):
    pull = _pull([], [(True, [COPILOT])])
    pull["reviewThreads"]["totalCount"] = 101
    assert premerge.answer_gaps(pull, "alice") == ["more review threads or comments than one read returns: check this PR by hand"]
    for path in ("a\n::stop-commands::x", "core/##[error]forged.py", "core/%0A::add-mask::x"):
        crafted = _pull([], [(True, [COPILOT])])
        crafted["reviewThreads"]["nodes"][0]["path"] = path
        monkeypatch.setattr(premerge, "_reviews", lambda pr, crafted=crafted: crafted)
        monkeypatch.setattr(sys, "argv", ["premerge.py", "--answered", "7", "alice"])
        assert premerge.main() == 1
        out = capsys.readouterr().out
        assert "::" not in out and "##[" not in out and "%0A" not in out and "\n" not in out.split("  - ", 1)[1].split("\n")[0]
    for argv in (["--answered", "x", "alice"], ["--answered", "7"]):
        monkeypatch.setattr(sys, "argv", ["premerge.py", *argv])
        assert premerge.main() == 2

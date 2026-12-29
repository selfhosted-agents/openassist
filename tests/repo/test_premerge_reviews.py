"""`make merge` lands by bypass, so it holds the review the ruleset would: a Copilot review of the PR, every
thread resolved, and every thread someone else opened answered before it was resolved (tools/premerge.py)."""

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
    return {"reviews": {"nodes": [{"author": _author(who), "commit": {"oid": sha}} for who, sha in reviews]},
            "reviewThreads": {"nodes": [{"isResolved": done, "path": "core/x.py", "line": 3,
                                         "comments": {"nodes": [{"author": {"login": a}} for a in authors]}}
                                        for done, authors in threads]}}


def test_a_copilot_review_of_the_head_with_every_thread_answered_and_resolved_lands():
    assert premerge.review_gaps(_pull([(COPILOT, HEAD)], [(True, [COPILOT, "maintainer"])]), HEAD, ME) == []


def test_no_copilot_review_or_one_of_an_older_commit_stops_the_merge():
    assert premerge.review_gaps(_pull([]), HEAD, ME) == ["no Copilot review of this PR"]
    assert premerge.review_gaps(_pull([("someone", HEAD)]), HEAD, ME) == ["no Copilot review of this PR"]
    # Copilot reviews once, when the PR opens: the fixes pushed after that review are not reviewed again (round cap).
    assert premerge.review_gaps(_pull([(COPILOT, "b" * 40)]), HEAD, ME) == []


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

    def __init__(self, monkeypatch, pull, clean=True):
        self.ran: list[tuple[str, ...]] = []
        monkeypatch.setattr(premerge, "_identity", lambda: (ME, f"1+{ME}{premerge.NOREPLY}"))
        monkeypatch.setattr(premerge, "_checks_pass", lambda pr, fork: None)
        monkeypatch.setattr(premerge, "_reviews", lambda pr: pull)
        monkeypatch.setattr(premerge, "_sweep", lambda text, what, env: clean)
        monkeypatch.setattr(premerge, "_run", lambda *args: self.ran.append(args) or "")
        monkeypatch.setattr(premerge, "_git", self._git)

    def _git(self, *args):
        self.ran.append(("git",) + args)
        if args[0] == "push":
            raise AssertionError("pushed")
        return ""

    def merge(self, without=None):
        view = {"isCrossRepository": False, "title": "t", "body": "b"}
        premerge.merge("7", view, HEAD, "m" * 40, {}, without)

    def posted(self):
        return [c for c in self.ran if c[:3] == ("gh", "pr", "comment")]


def test_merge_refuses_before_any_push_without_a_review_or_with_an_open_thread(monkeypatch):
    for pull in (_pull([]), _pull([(COPILOT, HEAD)], [(False, [COPILOT])])):
        calls = _Calls(monkeypatch, pull)
        with pytest.raises(premerge.Refused, match="is not reviewed"):
            calls.merge()
        assert not any(c[:2] == ("git", "push") for c in calls.ran)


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

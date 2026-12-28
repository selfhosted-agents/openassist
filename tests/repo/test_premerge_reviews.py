"""`make merge` lands by bypass, so it holds the review the ruleset would: a Copilot review of the head commit, every
thread resolved, and every thread someone else opened answered before it was resolved (tools/premerge.py)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location("premerge", Path(__file__).resolve().parents[2] / "tools" / "premerge.py")
premerge = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(premerge)

HEAD = "a" * 40
COPILOT = "copilot-pull-request-reviewer"


def _pull(reviews, threads=()):
    return {"reviews": {"nodes": [{"author": {"login": who}, "commit": {"oid": sha}} for who, sha in reviews]},
            "reviewThreads": {"nodes": [{"isResolved": done, "path": "core/x.py", "line": 3,
                                         "comments": {"nodes": [{"author": {"login": a}} for a in authors]}}
                                        for done, authors in threads]}}


def test_a_copilot_review_of_the_head_with_every_thread_answered_and_resolved_lands():
    assert premerge.review_gaps(_pull([(COPILOT, HEAD)], [(True, [COPILOT, "maintainer"])]), HEAD) == []


def test_no_copilot_review_or_one_of_an_older_commit_stops_the_merge():
    assert premerge.review_gaps(_pull([]), HEAD) == [f"no Copilot review of the head commit {HEAD[:12]}"]
    assert premerge.review_gaps(_pull([(COPILOT, "b" * 40), ("someone", HEAD)]), HEAD) == [
        f"no Copilot review of the head commit {HEAD[:12]}"]


def test_an_open_thread_or_one_resolved_with_no_answer_stops_the_merge():
    gaps = premerge.review_gaps(_pull([(COPILOT, HEAD)], [(False, [COPILOT, "maintainer"]), (True, [COPILOT]),
                                                          (True, [COPILOT, COPILOT])]), HEAD)
    assert gaps == ["an unresolved thread at core/x.py:3"] + [
        "a thread at core/x.py:3 resolved with no answer (reply with the fix's sha, or why it is declined)"] * 2


def test_without_copilot_needs_a_reason_and_a_merge(monkeypatch):
    for argv in (["7", "--merge", "--without-copilot="], ["7", "--without-copilot=quota spent"]):
        monkeypatch.setattr(sys, "argv", ["premerge.py", *argv])
        assert premerge.main() == 2


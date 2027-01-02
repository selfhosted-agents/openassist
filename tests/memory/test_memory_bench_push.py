"""The push arm on the memory bench: what a turn is handed before the model speaks, through the door's own digest."""

from __future__ import annotations

import json

import pytest

pytestmark = pytest.mark.xdist_group("memory-bench-push")


@pytest.fixture(scope="module")
def push(mb, tmp_path_factory):
    questions = mb.load_questions(mb.FIXTURE / "questions.jsonl")
    root = mb.materialize(tmp_path_factory.mktemp("bench-push") / "memory")
    with mb.ARMS["push"]() as arm:
        arm.build(root)
        report, results = mb.measure(arm, questions, json.loads((mb.FIXTURE / "links.json").read_text("utf-8")))
    return report, results


def test_the_push_holds_its_floors(mb, push):
    report, _ = push
    assert mb.check_arm("push", report, json.loads(mb.BASELINE.read_text("utf-8"))["floors"]) == []
    print("\npush", json.dumps(report["classes"]["all"]), "abstain", report["classes"]["abstain"], "latency", report["latency_ms"])


def test_the_push_is_the_digest_a_turn_gets_at_most_its_lines_and_never_a_forgotten_fact(mb, push):
    from core.memory.domain import caps
    report, results = push
    assert all(len(r.hits) <= caps.caps()["lines_per_turn"] for r in results)
    assert report["classes"]["forgotten"]["intrusion_rate"] == 0.0
    assert all(not h.path.endswith("MEMORY.md") for r in results for h in r.hits), "the head rides whole and is never a hit"


def test_the_push_hands_no_words_of_past_chats_only_a_pointer_to_them(push):
    report, _ = push
    assert report["classes"]["said"]["recall_at_8"] == 0.0 and report["classes"]["preference"]["recall_at_8"] == 0.0, "no message's words are pushed"
    assert report["classes"]["said"]["conv_at_3"] >= 0.5, "the pointer names the chat the owner said it in"

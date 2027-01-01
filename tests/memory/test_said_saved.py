"""An answer that says it noted something, with nothing kept in the turn, says so underneath."""

from __future__ import annotations

import pytest

from core.chat import default_answer_text
from core.agent.loop.outcome import RunOutcome
from core.memory.adapters import access, folder
from core.memory.app import saidsaved
from tests.memory.test_memory import DAY, mem  # noqa: F401  (the fixture those tests run on)


@pytest.mark.parametrize("answer", [
    "I have noted that your favorite color is green. Is there anything else?",
    "I've noted your favourite colour.",
    "Noted. Anything else?",
    "Sure! I'll remember that your favourite colour is green.",
    "I will remember it from now on.",
    "I've made a note of that.",
    "Got it, I have saved that to memory.",
    "I added your favourite colour to my memory.",
    "Done: stored in your notes.",
    "Got it, I've noted that.",
    "Noted! I'll remember that.",
    "Okay, noted.",
    "Noted, thanks!",
    "Got it — I'll remember that.",
    "Got it - I'll remember that your favourite colour is green.",
    "I've noted that for you.",
    "I've noted that down.",
    "I've written down your favourite colour.",
    "I added your favourite colour to the notes.",
    "I've updated my record.",
    "Got it. I've updated my records: your dentist is now Dr. Park.",
    "Thanks, I have updated my notes.",
    "I've now updated my memory with that.",
    "I updated my notes to say so.",
])
def test_an_answer_that_says_it_kept_something_is_a_claim(answer):
    assert saidsaved.claims_saved(answer)


@pytest.mark.parametrize("answer", [
    "As I noted earlier, the port is 8080.",
    "As I've noted, the port is 8080.",
    "I noted that the disk is full.",
    "Say 'remember X' and I'll remember it.",
    "Noted: the API returns 404.",
    "Would you like me to remember that?",
    "I can note that down if you want.",
    "I remember you asked about the boiler.",
    "I saved the report to /workspace/report.md.",
    "The file was stored in the workspace and I have added the chart to it.",
    "Your favourite colour is green, as you said earlier.",
    "Footnote: the page was noted as updated in 2021.",
    "I've noted that the build fails because the cache is stale.",
    "I've written down the steps below:",
    "I added the exports to the notes folder.",
    "Noted, the API returns 404.",
    "I've updated your records.",
    "I've updated the record in the CRM.",
    "I'll keep that in mind.",
    "I've updated my notes.md with the steps.",
    "I've updated my notes file.",
    "As I've updated my record, the port is 8080.",
    "I haven't updated my record.",
    "Would you like it if I updated my notes?",
    "",
])
def test_an_answer_that_says_nothing_of_keeping_is_not(answer):
    assert not saidsaved.claims_saved(answer)


def outcome(trace: str, text: str, status: str = "ok") -> RunOutcome:
    return RunOutcome(trace_id=trace, status=status, output=text)


def test_a_claim_with_no_write_in_the_turn_gets_the_plain_note_under_it(mem):
    said = default_answer_text(mem, outcome("t-none", "I have noted that your favorite color is green."))
    assert said == f"I have noted that your favorite color is green.\n\n{saidsaved.NOTE}"


def test_a_claim_after_a_write_in_the_same_turn_is_left_alone(mem):
    folder.append_claim(mem, DAY, "Favourite colour is green", "assistant, chat", actor="assistant", trace_id="t-wrote")
    text = "I have noted that your favorite color is green."
    assert default_answer_text(mem, outcome("t-wrote", text)) == text


def test_a_write_in_another_turn_does_not_count(mem):
    folder.append_claim(mem, DAY, "Favourite colour is green", "assistant, chat", actor="assistant", trace_id="t-before")
    said = default_answer_text(mem, outcome("t-now", "Noted. I'll remember that."))
    assert said.endswith(saidsaved.NOTE)


def test_a_write_that_found_the_fact_already_kept_is_a_kept_turn_and_gets_no_note(mem):
    """"Already kept in …; nothing written" is the door's answer to a fact that stands: the turn did what was asked, so "I have noted that" is not false."""
    from core.memory.door import Turn
    from core.memory.wiring import door_for
    from tests.memory.test_space_scope import Seen

    folder.append_claim(mem, DAY, "Favourite colour is green", "assistant, chat", actor="assistant", trace_id="t-first")
    answer = door_for(mem).memory_write("Favourite colour is green", turn=Turn(run="t-again", id="w1"), posture=Seen())
    text = "I have noted that your favourite colour is green."
    assert "Already kept" in str(answer) or str(answer).startswith("Kept")
    assert default_answer_text(mem, outcome("t-again", text)) == text


def test_a_write_held_for_the_owner_counts_as_kept_for_the_answer(mem):
    access.record(mem, run="t-held", turn="c1", kind="held", tool="memory_write", posture=None, text="x")
    text = "I have noted that for you."
    assert default_answer_text(mem, outcome("t-held", text)) == text


def test_a_refused_write_is_not_a_kept_one(mem):
    access.record(mem, run="t-refused", turn="c1", kind="refused", tool="memory_write", posture=None, text="x")
    assert default_answer_text(mem, outcome("t-refused", "Noted!")).endswith(saidsaved.NOTE)


def test_only_a_finished_answer_is_judged(mem):
    text = "I have noted that."
    assert default_answer_text(mem, outcome("t-err", text, status="error")) == text


def test_an_answer_with_no_claim_is_the_text_unchanged(mem):
    assert default_answer_text(mem, outcome("t-plain", "It is green.")) == "It is green."

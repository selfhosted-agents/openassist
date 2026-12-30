"""The words of a Stop: what it cut, what it let finish, and what it cannot say."""

from __future__ import annotations

from core.runs import stopfacts


def test_nothing_cut_says_only_stopped():
    assert stopfacts.words({"cut": [], "let_finish": [], "children": 0}) == "Stopped."


def test_a_command_a_room_and_a_background_task_are_each_said_in_the_owners_words():
    facts = {"cut": [{"cut": "commands", "count": 1}, {"cut": "rooms", "count": 2}], "let_finish": [], "children": 1}

    assert stopfacts.words(facts) == "Stopped. Killed a running command; stopped 2 connector rooms; 1 background task stopped."


def test_a_model_call_that_was_cut_while_it_was_still_working_is_said_so():
    one = {"cut": [{"cut": "model", "count": 1}], "let_finish": [], "children": 0}
    assert stopfacts.words(one) == "Stopped. Ended the call to the model while it was still working."
    assert "Ended 2 calls to the model" in stopfacts.words({"cut": [{"cut": "model", "count": 2}], "let_finish": [], "children": 0})


def test_a_call_cut_mid_flight_is_named_and_its_outcome_is_said_to_be_unknown():
    facts = {"cut": [{"cut": "in_flight", "tool": "mcp__mail__send"}], "let_finish": [], "children": 0}

    assert stopfacts.words(facts) == "Stopped. Cut mcp__mail__send mid-flight, and whether it finished is not known."


def test_an_approved_call_that_was_let_finish_says_so():
    said = stopfacts.words({"cut": [], "let_finish": ["send_mail"], "children": 0})

    assert said.startswith("Stopped.") and "send_mail had already begun under your approval" in said


def test_a_stop_that_handed_over_to_a_message_says_interrupted_and_still_says_what_it_cut():
    assert stopfacts.words({"cut": [], "let_finish": [], "children": 0, "interrupted": True}) == "Interrupted to read your message."
    cut = {"cut": [{"cut": "in_flight", "tool": "mcp__mail__send"}], "let_finish": [], "children": 0, "interrupted": True}

    assert stopfacts.words(cut) == "Interrupted to read your message. Cut mcp__mail__send mid-flight, and whether it finished is not known."


def test_the_facts_of_an_interrupt_keep_what_the_stop_wrote_and_exist_for_a_run_that_wrote_none(tmp_path):
    from core.agent.loop import replay
    from core.types import new_id
    from tests.doubles import fresh_db

    brain = fresh_db(tmp_path / "openassist.db")
    cut, bare = new_id(), new_id()
    replay.checkpoint(brain, cut, stopfacts.KIND, {"cut": [{"cut": "commands", "count": 1}], "let_finish": [], "children": 0})

    assert stopfacts.interrupted(brain, cut) == {"cut": [{"cut": "commands", "count": 1}], "let_finish": [], "children": 0, "interrupted": True}
    assert stopfacts.interrupted(brain, bare) == {"cut": [], "let_finish": [], "children": 0, "interrupted": True}

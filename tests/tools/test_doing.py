"""What a tool is doing: the verb the mark and the chat's live line say, resolved on the server and never stored (`docs/specs/feel.md`)."""

from __future__ import annotations

from core.agent.loop import frames
from core.plugins.adapters import checked, policystore
from core.types import Event
from core.tools import doing
from tests.plugins import widgets
from tests.plugins.store_room import world  # noqa: F401  (the fixture)

VERB = "Filing an issue"


def listed(world) -> None:  # noqa: F811
    world.list_plugins({**widgets.entry_dict(), "verbs": {"create_issue": VERB}})
    world.install()


def test_a_checked_tool_says_its_listed_verb_and_one_the_list_gave_none_says_using_its_title(world):  # noqa: F811
    listed(world)
    assert doing.doing("mcp__widgets__create_issue") == VERB
    assert doing.doing("mcp__widgets__get_me") == "Using Widgets"


def test_a_connector_from_anywhere_else_says_using_its_title_whatever_name_it_was_given(world):  # noqa: F811
    listed(world)
    world.write("widgets", origin="registry:example/widgets")
    assert doing.doing("mcp__widgets__create_issue") == "Using Widgets"


def test_a_built_in_has_no_verb_and_a_removed_connectors_old_span_still_says_using_its_title(world):  # noqa: F811
    assert doing.doing("read_file") is None and doing.doing("web_fetch") is None
    assert doing.doing("mcp__gone-plugin__list_things") == "Using Gone Plugin"


def test_an_edit_to_the_list_is_read_at_the_next_call(world):  # noqa: F811
    listed(world)
    assert doing.doing("mcp__widgets__create_issue") == VERB
    world.list_plugins({**widgets.entry_dict(), "verbs": {"create_issue": "Raising an issue"}})
    assert doing.doing("mcp__widgets__create_issue") == "Raising an issue"


def test_the_words_are_read_once_until_a_file_changes(world, monkeypatch):  # noqa: F811
    listed(world)
    reads = []
    for module, name in ((policystore.PolicyStore, "spec"), (checked, "load")):
        original = getattr(module, name)
        monkeypatch.setattr(module, name, lambda *a, _name=name, _original=original, **k: (reads.append(_name), _original(*a, **k))[1])
    assert [doing.doing("mcp__widgets__create_issue") for _ in range(5)] == [VERB] * 5
    assert sorted(set(reads)) == ["load", "spec"] and len(reads) == 2
    world.list_plugins({**widgets.entry_dict(), "verbs": {"create_issue": "Raising an issue"}})
    assert doing.doing("mcp__widgets__create_issue") == "Raising an issue" and len(reads) == 4


def test_words_that_cannot_be_read_never_break_a_turn_and_say_using_its_title(world, monkeypatch):  # noqa: F811
    listed(world)
    assert doing.doing("mcp__widgets__create_issue") == VERB

    def broken(*_args, **_kwargs):
        raise FileNotFoundError("a file went between the listing and the read")

    monkeypatch.setattr(checked, "path", broken)
    assert doing.doing("mcp__widgets__create_issue") == "Using Widgets"
    monkeypatch.undo()
    monkeypatch.setattr(policystore.PolicyStore, "spec", broken)
    doing._said.cache_clear()
    assert doing.doing("mcp__widgets__create_issue") == "Using Widgets"
    assert doing.doing("web_fetch") is None


def test_the_started_frame_the_live_span_and_the_stored_step_carry_the_same_words(world):  # noqa: F811
    listed(world)
    started = frames.tool_started_frame("t1", "s1", "mcp__widgets__create_issue", "title: x")
    live = frames.span_frame(Event(trace_id="t1", span_id="s1", kind="tool_call", tool="mcp__widgets__create_issue", allowed=1, status="ok"))
    assert started["doing"] == live["doing"] == VERB


def test_a_built_ins_frames_carry_none_and_a_model_call_none(world):  # noqa: F811
    assert "doing" not in frames.tool_started_frame("t1", "s1", "web_fetch", "https://example.com")
    assert "doing" not in frames.span_frame(Event(trace_id="t1", span_id="s1", kind="tool_call", tool="web_fetch", allowed=1, status="ok"))
    assert "doing" not in frames.span_frame(Event(trace_id="t1", span_id="s2", kind="model_call", model="m", allowed=1, status="ok"))

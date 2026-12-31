"""The trigger reads one source: the provider's own count of the last call, grown by what was appended since."""

from __future__ import annotations

import json

import pytest

from core.agent.turn import AgentLoop
from core.compaction.adapters import loop as compaction_loop
from core.compaction.domain import numbers, units
from core.db.events import SqliteEventSink
from core.sessions import store as sessions_mod
from core.types import Caps, Context, Event, Task
from tests.agent.test_loop import ScriptedClient, brain, pytestmark  # noqa: F401 -- `brain` is a fixture; the host lane
from tests.compaction.fakes import ask, conversation, talk, tokens
from tests.doubles import write_note

TRIGGER = numbers.sizes(32_768, reserve=2_048).trigger


def test_the_size_is_the_providers_count_plus_what_was_appended_since():
    sent = talk(6, 1_000)
    measured = units.measure(9_000, sent)
    grown = [*sent, {"role": "user", "content": "x" * 4_000}]
    assert units.prompt_size(sent, measured=measured) == (9_000, "measured")
    assert units.prompt_size(grown, held=999, measured=measured) == (10_000, "measured"), "the schemas are in the count already: `held` is the estimate's alone"


def test_with_no_count_the_size_is_the_estimate():
    sent = talk(6, 1_000)
    assert units.measure(0, sent) is None, "a provider that reported no usage measured nothing"
    assert units.prompt_size(sent, held=500, measured=None) == (tokens(sent) + 500, "estimate")


def test_a_count_of_messages_that_were_rewritten_is_not_read():
    sent = talk(6, 1_000)
    measured = units.measure(30_000, sent)
    assert units.prompt_size([sent[0], {"role": "user", "content": "a checkpoint"}, *sent[3:]], measured=measured)[1] == "estimate"
    assert units.prompt_size(sent[:-1], measured=measured)[1] == "estimate"


def test_a_count_carried_from_an_earlier_run_grows_by_the_difference_of_the_estimates():
    messages = talk(6, 1_000)
    carried = units.carried(9_500, tokens(messages) - 2_500 + 300)
    assert units.prompt_size(messages, held=300, measured=carried) == (12_000, "measured"), "the provider's count then, plus what the estimate says grew since"
    assert carried.unchanged == 0, "nothing says the start of the prompt is the same bytes: the budget's unchanged-prefix estimate is for a call the loop measured itself"
    assert units.measure(9_000, messages).unchanged == 9_000


def test_a_carried_count_of_a_conversation_that_shrank_is_not_read():
    messages = talk(6, 1_000)
    assert units.prompt_size(messages, measured=units.carried(34_000, tokens(messages) + 1))[1] == "estimate", "a pass or an edit rewrote it since: the count describes another conversation"


def test_the_provider_s_count_fires_a_pass_where_the_estimate_alone_would_not_and_the_estimate_is_the_fallback():
    messages = conversation(14, 4_000)
    assert tokens(messages) < TRIGGER
    assert ask(messages)[0].record is None, "no count reported: the estimate is under the trigger"
    for measured in (units.measure(TRIGGER + 1_000, messages), units.carried(TRIGGER + 1_000, tokens(messages))):
        result, _ = ask(messages, measured=measured)
        assert result.record is not None and result.record.basis == "measured" and result.record.before == TRIGGER + 1_000


def test_a_count_past_what_one_request_can_be_is_read_as_the_most_it_can_be_and_fires_no_early_pass():
    """The plan shim reported five times the estimate for a 45,000-token chat (its agent's steps underneath, summed): read whole, that fired a pass at a fifth of a 200,000-token
    window. Twice the estimate and a gateway's harness prompt is the most one request is read as; a count under that is read as it is."""
    sent = talk(30, 3_000)
    estimate = tokens(sent)
    most = numbers.MEASURED_MAX_RATIO * estimate + numbers.MEASURED_SLACK
    assert units.measure(5 * estimate, sent).prompt == most and units.carried(5 * estimate, estimate).prompt == most
    assert units.measure(int(1.7 * estimate), sent).prompt == int(1.7 * estimate), "a one-step count, harness prompt and all, is the provider's own"
    assert 5 * estimate > numbers.sizes(200_000, reserve=2_048).trigger > most
    assert ask(sent, window=200_000, measured=units.measure(5 * estimate, sent))[0].record is None


def _notes(n: int = 5) -> None:
    for i in range(n):
        write_note(f"memory/dense{i}.md", f"note {i} " + str(i) * 3_000)


def _reads(n: int, usages: list[int]):
    from tests.agent.test_loop import turn
    return [turn("", (f"d{i}", "memory_read", {"path": f"memory/dense{i}.md"}), tokens_in=usages[i]) for i in range(n)]


def _run(brain, monkeypatch, usages: list[int]) -> AgentLoop:  # noqa: F811
    from tests.agent.test_loop import allow_all, drive, turn

    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: 11_000)
    client = ScriptedClient(*_reads(len(usages), usages), turn("done", tokens_in=0))
    loop = AgentLoop(brain, client=client)
    drive(loop, Task(prompt="read them", ns="memory"), Context(), Caps())
    return loop


def test_a_call_that_reports_no_usage_does_not_make_the_loop_forget_the_last_count(brain, monkeypatch):  # noqa: F811
    """Call 1 is counted by the provider a little under this window's trigger."""
    _notes()
    trigger = numbers.sizes(11_000, reserve=2_048).trigger
    counted = _run(brain, monkeypatch, [trigger - 1_000, 0, 0, 0, 0])
    assert counted.compactions and counted.compactions[0].basis == "measured", [r.line() for r in counted.compactions]
    assert counted.compactions[0].before > trigger


def test_with_no_call_ever_counted_the_loop_reads_the_estimate(brain, monkeypatch):  # noqa: F811
    _notes()
    silent = _run(brain, monkeypatch, [0, 0, 0, 0, 0])
    assert not silent.compactions, "chars/4 alone does not reach the trigger here"


def test_each_call_files_the_size_the_trigger_reads_and_its_row_keeps_the_provider_s_count(brain, monkeypatch):  # noqa: F811
    """The receipt drew a gateway's count of a call (its agent's steps summed, 205,452 tokens for a request estimated at 65,054) as 100% of the window while no pass ran.
    The call files the size the trigger reads (`timings.context_size`), and a call that reports no usage files the last count grown by what was appended, as the trigger reads it."""
    from tests.agent.test_loop import allow_all, drive, turn

    _notes(1)
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: 200_000)
    client = ScriptedClient(turn("", ("d0", "memory_read", {"path": "memory/dense0.md"}), tokens_in=120_000), turn("done", tokens_in=0))
    calls = [e for e in drive(AgentLoop(brain, client=client), Task(prompt="read it", ns="memory"), Context(), Caps()) if e.kind == "model_call"]
    first, second = (call.timings for call in calls)
    assert calls[0].tokens_in + calls[0].cache_read == 120_000, "the provider's count stays on its row: what it billed"
    assert first["context_size"] == units.plausible(120_000, sum(first["context_tokens"].values())) < 120_000
    assert second["context_size"] > first["context_size"]


def _model_call(conn, session, trace: str, span: str, *, usage: tuple[int, int], estimate: int, ts: int, model: str = "big", parent: str | None = None,
                record: bool = False, context: bool = True) -> None:
    """A run of the conversation and its one model call, as the loop files them."""
    conn.execute("INSERT OR IGNORE INTO runs (trace_id, conversation_id, parent_trace_id, started_ts, task, ns, tier, adapter, status, model) VALUES (?, ?, ?, ?, 'x', 'memory', 'mid', 'ollama', 'ok', ?)",
                 (trace, session.id, parent, ts, model))
    timings = {"context_tokens": {"persona": 0, "memory": 0, "system": 0, "history": estimate - 100, "results": 0, "schemas": 100}, "context_window": 32_768} if context else {}
    SqliteEventSink(conn).emit(Event(trace_id=trace, span_id=span, kind="model_call", provider="ollama", model="answered-as-another-name", tier="cheap", ns="memory", status="ok", ts=ts,
                                     tokens_in=usage[0], cache_read=usage[1], timings=timings))
    if record:
        conn.execute("INSERT INTO compaction_records (span_id, trace_id, record) VALUES (?, ?, ?)", (span, trace, json.dumps({"rung": "summary", "outcome": "summarised"})))
    conn.commit()


def _next_turn(brain, session, monkeypatch, *, trace: str = "t-9", parent: str | None = None, grown: int = 2_500, model: str = "big", shrunk: bool = False):
    """A new loop on the same conversation, handed a history whose estimate is the call's `grown` tokens larger than the one the earlier call sent (the schemas of the offered tools included)."""
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: 32_768)
    if parent:
        brain.execute("INSERT INTO runs (trace_id, conversation_id, started_ts, task, ns, tier, adapter, status, model) VALUES (?, ?, 1, 'x', 'memory', 'mid', 'ollama', 'ok', 'big')", (parent, session.id))
    brain.execute("INSERT INTO runs (trace_id, conversation_id, parent_trace_id, started_ts, task, ns, tier, adapter, status, model) VALUES (?, ?, ?, 99, 'x', 'memory', 'mid', 'ollama', 'running', ?)",
                  (trace, session.id, parent, model))
    brain.commit()
    loop = AgentLoop(brain, client=ScriptedClient(), model=model)
    messages = [{"role": "system", "content": "s"}, *talk(12, 2_000)[1:]]
    loop.messages = messages
    base = tokens(messages) + loop._schema_tokens(loop._offered([]))
    return loop, base - grown if not shrunk else base + grown


def _seed_and_check(loop: AgentLoop, trace: str = "t-9") -> AgentLoop:
    loop._seed_measured(trace)
    loop._compacted(Task(prompt="x", ns="memory"), Context(trace_id=trace), Caps(), tools=[])
    return loop


def test_a_new_turn_starts_from_the_providers_count_of_the_conversations_last_call(brain, monkeypatch):  # noqa: F811
    session = sessions_mod.create(brain, title="t")
    loop, earlier = _next_turn(brain, session, monkeypatch)
    _model_call(brain, session, "t-1", "s1", usage=(14_000, 9_444), estimate=earlier, ts=10)        # 23,444 counted for an estimate of about 9k: the provider counts 2.5 times
    assert tokens(loop.messages) < TRIGGER, "the estimate alone is under the trigger"
    _seed_and_check(loop)
    assert [r.basis for r in loop.compactions] == ["measured"]
    assert loop.compactions[0].before == 23_444 + 2_500


def test_without_a_call_that_reported_a_count_the_new_turn_reads_the_estimate(brain, monkeypatch):  # noqa: F811
    session = sessions_mod.create(brain, title="t")
    loop, earlier = _next_turn(brain, session, monkeypatch)
    _model_call(brain, session, "t-1", "s1", usage=(0, 0), estimate=earlier, ts=10)
    _seed_and_check(loop)
    assert not loop.compactions and loop._measured is None
    fresh, _ = _next_turn(brain, sessions_mod.create(brain, title="u"), monkeypatch, trace="t-8")
    assert _seed_and_check(fresh, "t-8").compactions == [] and fresh._measured is None, "a conversation with no earlier call has nothing to carry"


def test_a_call_that_reported_nothing_is_passed_over_for_the_one_before_it_unless_a_pass_stands_between(brain, monkeypatch):  # noqa: F811
    session = sessions_mod.create(brain, title="t")
    loop, earlier = _next_turn(brain, session, monkeypatch)
    _model_call(brain, session, "t-1", "s1", usage=(14_000, 9_444), estimate=earlier - 300, ts=10)
    _model_call(brain, session, "t-1", "s2", usage=(0, 0), estimate=earlier, ts=11)
    assert _seed_and_check(loop).compactions[0].before == 23_444 + 2_800, "the call before it, grown by what the estimate says came after"

    other = sessions_mod.create(brain, title="u")
    again, earlier = _next_turn(brain, other, monkeypatch, trace="t-8")
    _model_call(brain, other, "u-1", "v1", usage=(14_000, 9_444), estimate=earlier - 300, ts=10)
    _model_call(brain, other, "u-1", "v2", usage=(0, 0), estimate=earlier, ts=11, record=True)           # a pass came before this call, which reported nothing
    assert _seed_and_check(again, "t-8").compactions == [], "the count before the pass describes what the pass rewrote"


def test_a_run_of_another_model_in_between_ends_the_walk(brain, monkeypatch):  # noqa: F811
    """The conversation went to another model and back: what that run did to it (a pass among it) is not known from its calls, so the older count is not carried over it."""
    session = sessions_mod.create(brain, title="t")
    loop, earlier = _next_turn(brain, session, monkeypatch)
    _model_call(brain, session, "t-1", "s1", usage=(14_000, 9_444), estimate=earlier, ts=10)
    _model_call(brain, session, "t-2", "s2", usage=(0, 0), estimate=earlier, ts=11, model="other")
    _seed_and_check(loop)
    assert not loop.compactions and loop._measured is None


def test_a_pass_that_ended_its_run_before_any_call_is_a_boundary_the_count_before_it_is_not_carried_over(brain, monkeypatch):  # noqa: F811
    """The run's closing row carries the record when no call followed the pass, and it has no breakdown of its own."""
    session = sessions_mod.create(brain, title="t")
    loop, earlier = _next_turn(brain, session, monkeypatch)
    _model_call(brain, session, "t-1", "s1", usage=(14_000, 9_444), estimate=earlier, ts=10)
    _model_call(brain, session, "t-2", "s2", usage=(0, 0), estimate=0, ts=11, record=True, context=False)
    _seed_and_check(loop)
    assert not loop.compactions and loop._measured is None


def test_a_call_made_just_after_a_pass_is_a_good_baseline_because_it_counted_the_rewritten_conversation(brain, monkeypatch):  # noqa: F811
    session = sessions_mod.create(brain, title="t")
    loop, earlier = _next_turn(brain, session, monkeypatch)
    _model_call(brain, session, "t-1", "s1", usage=(14_000, 9_444), estimate=earlier + 8_000, ts=10)
    _model_call(brain, session, "t-1", "s2", usage=(15_000, 9_444), estimate=earlier, ts=11, record=True)
    assert _seed_and_check(loop).compactions[0].before == 24_444 + 2_500


@pytest.mark.parametrize("why", ["another model", "a subagent run", "a `/compact` since", "a call with no breakdown"])
def test_a_count_that_may_not_describe_this_conversation_is_not_carried(brain, monkeypatch, why):  # noqa: F811
    session = sessions_mod.create(brain, title="t")
    loop, earlier = _next_turn(brain, session, monkeypatch, model="other" if why == "another model" else "big",
                               parent="t-0" if why == "a subagent run" else None)
    _model_call(brain, session, "t-1", "s1", usage=(14_000, 9_444), estimate=earlier, ts=10, context=why != "a call with no breakdown")
    if why == "a `/compact` since":
        sessions_mod.append(brain, session.id, "assistant", "checkpoint", kind="compaction")             # the manual pass's divider has no run
        brain.execute("UPDATE messages SET created_ms = 20 WHERE kind = 'compaction'")
    brain.commit()
    _seed_and_check(loop)
    assert not loop.compactions and loop._measured is None, why


def test_a_conversation_that_is_shorter_than_the_counted_call_sent_is_read_by_estimate(brain, monkeypatch):  # noqa: F811
    """What a pass or an edit rewrote with no record to say so: the count is carried, and `prompt_size` refuses it because the estimate of the conversation is below the call's."""
    session = sessions_mod.create(brain, title="t")
    loop, earlier = _next_turn(brain, session, monkeypatch, shrunk=True)
    _model_call(brain, session, "t-1", "s1", usage=(14_000, 9_444), estimate=earlier, ts=10)
    _seed_and_check(loop)
    assert not loop.compactions
    assert units.prompt_size(loop.messages, held=loop._schema_tokens(loop._offered([])), measured=loop._measured)[1] == "estimate"


def test_a_divider_a_loop_wrote_for_its_own_pass_does_not_cancel_the_count(brain, monkeypatch):  # noqa: F811
    """The turn that made a pass leaves a divider row (with its run) after its last call: that is no `/compact`, and the call before it counted the rewritten conversation."""
    session = sessions_mod.create(brain, title="t")
    loop, earlier = _next_turn(brain, session, monkeypatch)
    _model_call(brain, session, "t-1", "s1", usage=(14_000, 9_444), estimate=earlier, ts=10, record=True)
    sessions_mod.append(brain, session.id, "assistant", "checkpoint", trace_id="t-1", kind="compaction")
    brain.execute("UPDATE messages SET created_ms = 20 WHERE kind = 'compaction'")
    brain.commit()
    assert _seed_and_check(loop).compactions[0].basis == "measured"


def test_a_carried_count_does_not_stand_in_for_the_unchanged_prefix_of_a_call(brain, monkeypatch):  # noqa: F811
    """On an unbilled provider the budget guesses the cached part of a call as the start of the prompt that did not change since the call before; a count from another run says no such thing."""
    session = sessions_mod.create(brain, title="t")
    loop, earlier = _next_turn(brain, session, monkeypatch)
    _model_call(brain, session, "t-1", "s1", usage=(14_000, 9_444), estimate=earlier, ts=10)
    loop._seed_measured("t-9")
    assert loop._measured is not None and loop._measured.unchanged == 0


def test_a_malformed_breakdown_is_read_as_no_count(brain, monkeypatch):  # noqa: F811
    session = sessions_mod.create(brain, title="t")
    loop, earlier = _next_turn(brain, session, monkeypatch)
    _model_call(brain, session, "t-1", "s1", usage=(14_000, 9_444), estimate=earlier, ts=10)
    brain.execute("UPDATE events SET timings = ?", ('{"context_tokens": {"history": "lots", "tools": null}}',))
    brain.commit()
    assert compaction_loop.last_measured(brain, session.id, "t-9", "big") is None
    brain.execute("UPDATE events SET timings = 'not json'")
    brain.commit()
    assert compaction_loop.last_measured(brain, session.id, "t-9", "big") is None


def test_the_estimate_a_call_is_measured_against_is_the_figure_its_own_row_says(brain, monkeypatch):  # noqa: F811
    """The tool schemas of a call are counted once."""
    from tests.agent.test_loop import allow_all, drive, turn

    _notes(1)
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: 32_768)
    loop = AgentLoop(brain, client=ScriptedClient(*_reads(1, [5_000]), turn("done", tokens_in=6_000)))
    events = drive(loop, Task(prompt="read it", ns="memory"), Context(), Caps())
    last = [e for e in events if e.kind == "model_call"][-1]
    assert loop._measured is not None and loop._measured.prompt == 6_000
    assert loop._measured.estimate == sum(last.timings["context_tokens"].values())

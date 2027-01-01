"""Stayed follows where the endpoint is, not the slug it is called by (the receipt's word for a model call)."""

from __future__ import annotations

import pytest

from core.cost.metering import event_for
from core.db.events import SqliteEventSink
from core.inference.model import ChatResult, ProviderClient
from core.agent.loop.frames import span_frame
from core.views.reads.trace import steps_of
from core.sessions import transcript as transcript_mod
from core.types import Caps, Event
from tests.agent.test_loop import brain  # noqa: F401
from tests.provider_replies import openai_completion

T0 = 1_000_000
TRACE = "t-locality"

#: (slug, what the gate measured, whether the row says `local`)
CASES = [
    ("ollama-local", True, True),
    ("ollama-local", False, False),     # re-pointed at another host: the slug says local and the endpoint is not
    ("ollama-local", None, False),      # nothing recorded: never Stayed
    ("custom", True, True),             # a loopback LM Studio under a slug that says nothing about it
    ("openai", False, False),
]


def _call(slug: str, on_machine: bool | None) -> Event:
    return Event(trace_id=TRACE, span_id="m1", kind="model_call", ts=T0 + 100, provider=slug, model="m", tokens_in=5, tokens_out=2,
                 on_machine=on_machine)


@pytest.mark.parametrize(("slug", "on_machine", "local"), CASES)
def test_the_live_frame_the_reloaded_thread_and_the_stored_trace_agree_on_the_recorded_fact(db, slug, on_machine, local):
    event = _call(slug, on_machine)
    sink = SqliteEventSink(db)
    sink.start_run(TRACE, "q", "work", "cheap", f"provider:{slug}", Caps(), T0, raw_prompt="q")
    sink.emit(event)

    live = span_frame(event)
    (line,) = transcript_mod.work_by_trace(db, [TRACE])[TRACE]
    (step,) = [s for s in steps_of(db, TRACE)["steps"] if s["kind"] == "model_call"]

    assert [live.get("local", False), line.get("local", False), step.get("local", False)] == [local] * 3
    sent = [x.get("local") for x in (live, line, step)]
    assert sent == [on_machine] * 3, "the three reads send the recorded fact: true, false, or nothing when nobody recorded it"


def test_a_failed_call_with_no_client_behind_it_records_nothing_and_so_is_not_stayed(db):
    """The synthetic row a turn writes when it ends before another call (`_terminal`) has a provider slug and no result to read the fact from."""
    sink = SqliteEventSink(db)
    sink.start_run(TRACE, "q", "work", "cheap", "provider:ollama-local", Caps(), T0, raw_prompt="q")
    sink.emit(Event(trace_id=TRACE, span_id="m1", kind="model_call", ts=T0 + 100, provider="ollama-local", model="m", status="error"))
    (line,) = transcript_mod.work_by_trace(db, [TRACE])[TRACE]
    assert "local" not in line


@pytest.mark.parametrize(("measured", "local"), [(True, True), (False, False)])
def test_the_client_carries_what_the_gate_measured_onto_the_result_and_the_row(fake_hostd, measured, local):
    fake_hostd.on("/v1/openai/ollama-local/chat/completions", openai_completion("ok", prompt=9, out=2))
    result = ProviderClient("ollama-local", on_machine=measured).chat([{"role": "user", "content": "hi"}], model="qwen3")
    assert result.on_machine is measured
    assert event_for(result, trace_id=TRACE).on_machine is measured
    assert span_frame(event_for(result, trace_id=TRACE)).get("local", False) is local


def test_a_producer_that_says_nothing_about_where_it_ran_makes_a_row_that_says_nothing():
    bare = ChatResult(text="", model="m", provider="ollama-local")
    assert bare.on_machine is None
    assert event_for(bare, trace_id=TRACE).on_machine is None


class _Measured:
    def __init__(self, on_machine) -> None:
        self.on_machine = on_machine


def test_a_chain_says_where_each_member_is_and_a_row_with_no_result_behind_it_records_the_answering_members_measure():
    from core.inference.chain import ChainClient, Member, skip_events

    here, away, unsaid = Member("ollama-local", "a"), Member("custom", "b"), Member("openai", "c")
    chain = ChainClient([(here, _Measured(False), None), (away, _Measured(True), None), (unsaid, object(), None)], fallback=True)

    assert (chain.on_machine_of(here), chain.on_machine_of(away), chain.on_machine_of(unsaid)) == (False, True, None)
    assert chain.on_machine_of(Member("nobody", "x")) is None
    assert chain.answering_on_machine() is False, "the first member answers until another does: re-pointed, `ollama-local` is not here"
    chain.answering = away
    assert chain.answering_on_machine() is True

    chain._skip(here, status=503, reason="down", until=None)
    chain._skip(unsaid, status=503, reason="down", until=None)
    assert [(e.provider, e.on_machine) for e in skip_events(chain, trace_id=TRACE, ns="work")] == [("ollama-local", False), ("openai", None)]


def test_a_turn_that_ends_before_another_call_writes_its_row_with_the_clients_measure_and_never_the_slugs(brain):
    from core.agent.turn import AgentLoop
    from core.inference.chain import ChainClient, Member
    from tests.agent.test_loop import ScriptedClient

    for measured in (False, True, None):
        client = ChainClient([(Member("ollama-local", "qwen"), _Measured(measured), None)], fallback=False)
        loop = AgentLoop(brain, client=ScriptedClient(), model="qwen")
        loop.client = client
        assert loop._on_machine() is measured

    assert AgentLoop(brain, client=ScriptedClient())._on_machine() is None, "a client that does not say records nothing"


class _Wire:
    """A chain member's client: `on_machine` is what the admission gate measured for its endpoint; `fails` is the status it answers with, else it answers."""

    def __init__(self, on_machine: bool | None, fails: int | None = None) -> None:
        self.on_machine, self.fails, self.asked = on_machine, fails, 0
        self.wait_budget_s = 60.0

    def chat(self, messages, *, model, **_kw):
        from core.inference.model import ModelUnavailable
        self.asked += 1
        if self.fails:
            raise ModelUnavailable("upstream failing", status=self.fails, human=f"failing ({self.fails})")
        return ChatResult(text="done", model=model, provider="x", tokens_in=5, tokens_out=2, on_machine=self.on_machine)


def _turn(brain, *members, cooling: tuple[str, ...] = ()):
    """One turn over a chain of `(slug, model, wire)`, the slugs in `cooling` cooling down: the events it yielded, and the chain."""
    from core.agent.turn import AgentLoop
    from core.inference import chain as chain_mod
    from core.types import Context, Task
    from tests.agent.test_loop import drive

    held = [(chain_mod.Member(slug, model), wire, None) for slug, model, wire in members]
    for member, _wire, _ in held:
        if member.slug in cooling:
            chain_mod.mark_failed(brain, member, reason="rate-limited", dead=False, retry_after_s=120.0, line="x")
    client = chain_mod.ChainClient(held, conn=brain, sleep=lambda _s: None)
    events = drive(AgentLoop(brain, client=client, model=members[0][1]), Task(prompt="q", ns="memory"), Context(trace_id=TRACE), Caps())
    return events, client


def _stored(brain, events) -> tuple[list[dict], list[dict]]:
    """The turn's rows as the stored trace and the reloaded thread read them back."""
    sink = SqliteEventSink(brain)
    sink.start_run(TRACE, "q", "memory", "cheap", "provider:ollama-local", Caps(), T0, raw_prompt="q")
    for event in events:
        sink.emit(event)
    return steps_of(brain, TRACE)["steps"], transcript_mod.work_by_trace(brain, [TRACE])[TRACE]


def test_a_failed_chain_whose_cloud_member_was_sent_the_prompt_does_not_read_as_stayed(brain):
    """Chain `[ollama-local, anthropic]`, `ollama-local` cooling: it is passed over unasked."""
    here, cloud = _Wire(True), _Wire(False, fails=500)
    events, _client = _turn(brain, ("ollama-local", "qwen", here), ("anthropic", "claude", cloud), cooling=("ollama-local",))

    assert (here.asked, cloud.asked) == (0, 1), "the premise: only the cloud member was sent the prompt"
    (ending,) = [e for e in events if e.kind == "model_call"]
    assert (ending.status, ending.provider) == ("error", "ollama-local"), "the premise: the ending names the first member"
    assert ending.on_machine is False, "the prompt went to the cloud and the row said it stayed"
    skips = {e.model: e for e in events if e.kind == "model_skip"}
    assert (skips["qwen"].status, skips["qwen"].on_machine) == ("skipped", True), "passed over unasked"
    assert (skips["claude"].status, skips["claude"].on_machine) == ("failed", False), "asked and failed: the row says it was sent"
    for rows in _stored(brain, events):
        assert not any(r.get("local") for r in rows if r["kind"] == "model_call"), "no stored row says Stayed for this turn"
        assert [r["status"] for r in rows if r["kind"] == "model_skip"] == ["skipped", "failed"]


def test_a_cloud_member_that_failed_before_a_local_one_answered_is_a_row_that_left(brain):
    """The answer came from this machine; the prompt had already been sent to the cloud first. Both are true, so both are rows."""
    cloud, here = _Wire(False, fails=503), _Wire(True)
    events, client = _turn(brain, ("anthropic", "claude", cloud), ("ollama-local", "qwen", here))

    assert (cloud.asked, here.asked) == (1, 1)
    assert [e.on_machine for e in events if e.kind == "model_call"] == [True], "the answer itself came from this machine"
    (skip,) = [e for e in events if e.kind == "model_skip"]
    assert (skip.provider, skip.status, skip.on_machine) == ("anthropic", "failed", False)
    assert client.reached_on_machine() is False


def test_a_chain_never_records_that_the_prompt_stayed_unless_every_member_sent_it_was_here(brain):
    both_here, _ = _turn(brain, ("ollama-local", "a", _Wire(True, fails=500)), ("custom", "b", _Wire(True, fails=500)))
    assert [e.on_machine for e in both_here if e.kind == "model_call"] == [True], "every member sent the prompt was on this machine"
    _events, client = _turn(brain, ("ollama-local", "a", _Wire(True, fails=500)), ("openai", "c", _Wire(None, fails=500)))
    assert client.reached_on_machine() is None, "a member nobody measured is not here"


def test_a_prompt_that_never_left_says_so_live_reloaded_and_stored(db):
    """The closing row of a turn whose proxy was down names a cloud model (`on_machine` 0). Without `sent: false` beside it every receipt read it as Left."""
    event = Event(trace_id=TRACE, span_id="m1", kind="model_call", ts=T0 + 100, provider="openai", model="m", status="model_unavailable",
                  on_machine=False, timings={"sent": False})
    sink = SqliteEventSink(db)
    sink.start_run(TRACE, "q", "work", "cheap", "provider:openai", Caps(), T0, raw_prompt="q")
    sink.emit(event)
    (line,) = transcript_mod.work_by_trace(db, [TRACE])[TRACE]
    (step,) = [s for s in steps_of(db, TRACE)["steps"] if s["kind"] == "model_call"]
    assert [x["timings"]["sent"] for x in (span_frame(event), line, step)] == [False] * 3

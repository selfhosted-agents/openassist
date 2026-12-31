"""The chain (`core/inference/chain.py`): the owner's ordered list, asked in order, every skip shown."""

from __future__ import annotations

import asyncio
import json
import pathlib
import re
import types

import pytest

from core.agent.context import persona as persona_mod
from core.inference import attempt as attempt_mod
from core.inference import chain as chain_mod
from core.inference import refusal as refusal_mod
from core.inference import unanswered
from core.inference.model import SLOW, ChatResult, ModelUnavailable
from core.types import PASSED_OVER_STATUS, SENT_STATUS, Caps, Context, Route, Task

A = chain_mod.Member("custom", "gpt-oss-120b")
B = chain_mod.Member("custom", "gemini-3.5-flash")
C = chain_mod.Member("custom", "gpt-oss-20b")

SYSTEM = ("You are Assistant.\nThis turn runs on gpt-oss-120b via custom: your router at "
          "host:3001, off this machine.\nRules: ...")


class Member:
    """One scripted member: raises the queued failures in order, then answers."""

    def __init__(self, name: str, *failures: ModelUnavailable):
        self.provider = "custom"
        self.name = name
        self.failures = list(failures)
        self.seen: list[list[dict]] = []
        self.wait_budget_s = 60.0

    def chat(self, messages, *, model, **_kw):
        self.seen.append(messages)
        if self.failures:
            raise self.failures.pop(0)
        return ChatResult(text=f"{model} answering", model=model, provider="custom",
                          tokens_in=5, tokens_out=3)


def busy(status=429, wait=None, text="", spoke=False, attempts=None) -> ModelUnavailable:
    return ModelUnavailable(f"the call did not complete: {text}", status=status,
                            retry_after_s=wait, human=f"did not answer ({status})",
                            spoke=spoke, attempts=attempts)


def chain(db, *members, fallback=True, clock=None, sleep=None, on_wait=None):
    """`sleep` defaults to taking no time, so a wait the chain meets is recorded, not sat through."""
    return chain_mod.ChainClient([(m, c, None) for m, c in members], conn=db,
                                 fallback=fallback, clock=clock,
                                 sleep=sleep if sleep is not None else (lambda _s: None),
                                 on_wait=on_wait, turn_line=persona_mod.this_turn_for)


def ask(client):
    return client.chat([{"role": "system", "content": SYSTEM},
                        {"role": "user", "content": "hi"}], model="ignored")


def test_a_wait_reads_in_the_unit_a_person_would_say_it_in():
    now = 1_000_000
    assert chain_mod._state("rate-limited", now + 57_200, now) == "rate-limited, retry in 58 s"
    assert chain_mod._state("failing (502)", now + 240_000, now) == \
        "failing (502), retry in 4 min"
    assert chain_mod._state("dead (503)", now + 3_480_000, now) == "dead (503), retry in 58 min"
    assert chain_mod._state("dead (404)", now + 3 * 3_600_000, now) == \
        "dead (404), retry in 3 h"
    assert chain_mod._state("slow", now - 1, now) == "slow", "a wait that is over is not shown"


def test_a_pick_refused_for_its_own_request_is_not_marked_down(db):
    """A 400 is the request's fault, not the model's: nothing is written, as for a chain member."""
    picked = Member("a", busy(400))
    with pytest.raises(ModelUnavailable):
        ask(chain(db, (A, picked), fallback=False))

    assert A.name not in chain_mod.health(db)


def test_words_already_streamed_are_never_finished_by_another_model(db):
    head, second = Member("a", busy(502, spoke=True)), Member("b")
    client = chain(db, (A, head), (B, second))
    with pytest.raises(ModelUnavailable) as caught:
        ask(client)
    assert second.seen == [], "a partial answer was handed to another model"
    assert caught.value.spoke
    assert caught.value.human == ("gpt-oss-120b stopped mid-answer (failing (502)); no other "
                                  "model was asked to finish it")
    assert client.drain() == []


def test_skips_become_model_skip_rows_naming_the_member(db):
    client = chain(db, (A, Member("a", busy(429, wait=5.0))), (B, Member("b")))
    ask(client)
    [event] = chain_mod.skip_events(client, trace_id="t1", ns="work")
    assert event.kind == "model_skip" and event.model == "gpt-oss-120b"
    said = json.loads(event.input_summary)
    assert set(said) == {"model", "status", "reason", "unavailable_until"}
    assert said["model"] == A.name and said["status"] == 429


@pytest.mark.parametrize("failure, status", [
    (ModelUnavailable("not a provider this build can call", human="x", before_send=True), PASSED_OVER_STATUS),
    (busy(503), SENT_STATUS),
])
def test_a_skip_row_says_sent_only_when_the_prompt_left_in_the_chain_and_in_a_jobs_record(db, failure, status):
    client = chain(db, (A, Member("a", failure)), (B, Member("b")))
    ask(client)
    [event] = chain_mod.skip_events(client, trace_id="t1", ns="work")
    assert event.status == status
    assert (A in client._asked) is (status == SENT_STATUS), "a member that was sent nothing is not one the prompt reached"

    unanswered.record(failure, client=Member("a"), model=A.model, purpose="topics", conn=db, trace_id="t2")
    [row] = db.execute("SELECT status FROM events WHERE trace_id = 't2' AND kind = 'model_skip'").fetchall()
    assert row["status"] == status


#: What the wire leaves on a 429 it did not ask again about: one try, no wait.
UNTRIED = [{"status": 429, "waited_s": 0.0}]


class Log:
    """The chain's two hooks into one ordered log: `on_wait` announces, `sleep` takes it."""

    def __init__(self):
        self.said: list[tuple] = []

    def on_wait(self, model, seconds, until_ms):
        self.said.append(("announced", model, seconds, until_ms))

    def sleep(self, seconds):
        self.said.append(("slept", seconds))

    @property
    def slept(self) -> list[float]:
        return [entry[1] for entry in self.said if entry[0] == "slept"]


def test_a_second_429_on_a_pick_ends_the_turn_in_a_line_naming_the_wait(db):
    picked = Member("a", busy(429, attempts=UNTRIED), busy(429, attempts=UNTRIED))
    log = Log()
    client = chain(db, (A, picked), fallback=False, sleep=log.sleep)
    with pytest.raises(ModelUnavailable) as caught:
        ask(client)
    assert log.slept == [30.0] and len(picked.seen) == 2
    assert caught.value.human == ("gpt-oss-120b did not answer: waited 30 s and asked again; "
                                  "still rate-limited")
    assert caught.value.status == 429
    assert caught.value.attempts[0] == {"status": 429, "waited_s": 30.0, "by": "chain"}
    assert client.drain() == []


def test_a_listener_that_raises_never_costs_the_turn(db):
    def broken(*_a):
        raise RuntimeError("the tab went away")

    result = ask(chain(db, (A, Member("a", busy(429, attempts=UNTRIED))), on_wait=broken))
    assert result.text == "gpt-oss-120b answering"


def test_a_gate_refused_member_is_not_available_and_never_answers_now(db):
    refused = "'custom' needs a key and none is enrolled"
    rows = chain_mod.status_of([A, B, C], db,
                               gate=lambda member: refused if member is A else None)
    assert [r["answers_now"] for r in rows] == [False, True, False]
    assert rows[0]["available"] is False
    assert rows[0]["reason"] == refused
    assert rows[0]["unavailable_until_ms"] is None


def fake_clock(monkeypatch) -> list[float]:
    now = [0.0]
    monkeypatch.setattr(chain_mod, "time", types.SimpleNamespace(
        monotonic=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s)))
    return now


class FakeSilent:

    provider = "custom"

    def __init__(self, now: list[float]):
        self.wait_budget_s = 60.0
        self.seen: list[float | None] = []
        self.now = now

    def chat(self, messages, *, model, first_token_s=None, **_kw):
        self.seen.append(first_token_s)
        self.now[0] += first_token_s or 0
        raise ModelUnavailable(f"{model} sent nothing for {first_token_s}s", status=SLOW,
                               human=f"{model} sent nothing for {round(first_token_s or 0)} s")


class Recorder:
    """A member that answers at once, remembering the `first_token_s` it was asked with."""

    provider = "custom"

    def __init__(self):
        self.wait_budget_s = 60.0
        self.seen: list[float | None] = []

    def chat(self, messages, *, model, first_token_s=None, **_kw):
        self.seen.append(first_token_s)
        return ChatResult(text=f"{model} answering", model=model, provider="custom")


def _tiny_pool(monkeypatch, *, pool: float, first: float, floor: float) -> None:
    monkeypatch.setenv("OPENASSIST_CHAIN_POOL_S", str(pool))
    monkeypatch.setenv("OPENASSIST_CHAIN_FIRST_S", str(first))
    monkeypatch.setenv("OPENASSIST_CHAIN_FLOOR_S", str(floor))
    # THE PER-ATTEMPT CAP OFF (equal to the pool) unless a test sets its own: these tests
    # pin the pool's arithmetic alone.
    monkeypatch.setenv("OPENASSIST_CHAIN_ATTEMPT_S", str(pool))


def test_the_executor_records_the_skip_and_stamps_the_model_that_answered(db, monkeypatch):
    from core.db.events import SqliteEventSink
    from core.agent.loop import executors
    from core.inference import model as model_mod

    members = {A.model: Member("a", busy(503)), B.model: Member("b")}
    monkeypatch.setattr(model_mod, "client_for",
                        lambda role="chat", *, provider=None, model="", **_kw: members[model])
    monkeypatch.setattr(executors, "ingest_quietly", lambda *a, **k: None)
    route = Route(adapter="provider:custom", ns="work", caps=Caps(), model=A.model,
                  chain=(A.name, B.name))
    sink = SqliteEventSink(db)
    sink.start_run("t-chain", "hi", "work", "", route.adapter, route.caps, 0, model=A.model)

    status, output, _ = asyncio.run(executors.execute_provider(
        Task(prompt="hi", ns="work"), route, Context(trace_id="t-chain"), sink,
        conn=db))

    assert status == "ok" and output == "gemini-3.5-flash answering"
    kinds = [r["kind"] for r in db.execute(
        "SELECT kind FROM events WHERE trace_id = 't-chain' ORDER BY id")]
    assert kinds[:2] == ["model_skip", "model_call"]
    row = db.execute("SELECT model, adapter FROM runs WHERE trace_id = 't-chain'").fetchone()
    assert row["model"] == "gemini-3.5-flash", "runs.model named who was asked, not who answered"


def test_a_stop_during_the_chains_wait_ends_it_within_a_slice_and_asks_nobody(db, monkeypatch):
    from core.db import migrate as migrations
    from core.db.events import SqliteEventSink
    from core.runs import cancel as cancel_mod
    from core.agent.loop import executors
    from core.inference import model as model_mod
    from core.types import now_ms

    monkeypatch.setenv("OPENASSIST_DEFAULT_WAIT_S", "30")
    head, second = Member("a", busy(429, attempts=UNTRIED)), Member("b")
    members = {A.model: head, B.model: second}
    monkeypatch.setattr(model_mod, "client_for",
                        lambda role="chat", *, provider=None, model="", **_kw: members[model])
    monkeypatch.setattr(executors, "ingest_quietly", lambda *a, **k: None)
    route = Route(adapter="provider:custom", ns="work", caps=Caps(), model=A.model,
                  chain=(A.name, B.name))
    sink = SqliteEventSink(db)
    sink.start_run("t-stop-wait", "hi", "work", "", route.adapter, route.caps, 0, model=A.model)
    path = db.execute("PRAGMA database_list").fetchone()[2]
    now = fake_clock(monkeypatch)
    slices: list[float] = []

    def sleep(seconds):
        slices.append(seconds)
        now[0] += seconds
        if len(slices) == 1:                    # the stop lands while the wait is being slept
            other = migrations.connect(path)
            try:
                cancel_mod.request(other, "t-stop-wait")
            finally:
                other.close()

    monkeypatch.setattr(chain_mod.time, "sleep", sleep)
    status, output, _ = asyncio.run(executors.execute_provider(
        Task(prompt="hi", ns="work"), route, Context(trace_id="t-stop-wait"), sink, conn=db))

    assert slices == [chain_mod._SLICE_S], f"the stop waited out {sum(slices):g}s of a 30 s wait"
    assert len(head.seen) == 1 and second.seen == [], "a model was asked after the stop"
    assert status == cancel_mod.STATUS, f"a stop during a wait settled {status!r}"
    assert sink.finish_run("t-stop-wait", status, now_ms(), output)[0] == cancel_mod.STATUS


def test_the_chain_lever_takes_an_ordered_list_of_offered_models():
    from core.tools.settingtypes import BadValue, Setting

    lever = Setting(key="models.chain", label="x", help="x", default=[], kind="list",
                    choices=(A.name, B.name), maximum=8)
    assert lever.coerce([B.name, A.name]) == [B.name, A.name], "order is the meaning"
    for bad in ([A.name, A.name], ["custom/unknown"], A.name, [3]):
        with pytest.raises(BadValue):
            lever.coerce(bad)


def test_the_boot_carry_turns_one_pinned_model_into_a_one_member_chain(tmp_path, monkeypatch):
    from core.cli.runs import _carry_chat_pin_into_chain

    overlay = tmp_path / "routing.json"
    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(overlay))
    overlay.write_text(json.dumps({"models": {"chat": "custom/gpt-oss-120b", "jobs": "x/y"}}))

    _carry_chat_pin_into_chain()
    assert json.loads(overlay.read_text())["models"] == {"chain": ["custom/gpt-oss-120b"],
                                                         "jobs": "x/y"}
    _carry_chat_pin_into_chain()
    assert json.loads(overlay.read_text())["models"]["chain"] == ["custom/gpt-oss-120b"]

    overlay.write_text(json.dumps({"models": {"chat": "custom/old", "chain": ["custom/new"]}}))
    _carry_chat_pin_into_chain()
    assert json.loads(overlay.read_text())["models"] == {"chain": ["custom/new"]}, (
        "a chain already written lost to a stale pin")


def test_a_walled_sibling_asks_no_further_member_once_reaped(db):
    stopper: list = []

    class WallSprings:
        wait_budget_s = 60.0

        def chat(self, messages, *, model, **_kw):
            stopper[0].wall_out()
            raise busy(status=None, text="timed out")

    second = Member("b")
    run = chain(db, (A, WallSprings()), (B, second))
    side = run.sibling()
    stopper.append(side)

    with pytest.raises(chain_mod.Stopped):
        ask(side)

    assert not second.seen, "no further member is asked once the wall has fired"
    assert A.name not in chain_mod.health(db), "the in-flight member's own timeout still costs it nothing"


def test_a_siblings_member_copy_keeps_containment(db):
    """`sibling()` copies each member's client; the copy must keep `local_only`, so containment holds."""
    from core.inference import model as model_mod

    contained = model_mod.ProviderClient("ollama-local", local_only=True)
    run = chain(db, (A, contained))
    side = run.sibling()

    [(_, copied, _)] = side.members
    assert copied.local_only is True
    assert copied is not contained, "a copy, not the object `chat()` would go on to mutate"


def _cap_chain(db, monkeypatch, *, attempt: float):
    _tiny_pool(monkeypatch, pool=0.9, first=0.9, floor=0.05)
    monkeypatch.setenv("OPENASSIST_CHAIN_ATTEMPT_S", str(attempt))
    now = fake_clock(monkeypatch)
    head, second = FakeSilent(now), Recorder()
    return chain(db, (A, head), (B, second)), head, second, now


def test_with_the_cap_equal_to_the_budget_the_old_failure_comes_back(db, monkeypatch):
    """Negative control: cap == pool, and the hung head takes all of it."""
    client, head, second, now = _cap_chain(db, monkeypatch, attempt=0.9)
    with pytest.raises(ModelUnavailable) as caught:
        ask(client)
    assert second.seen == [], "the second member must be skipped once the head spent the pool"
    assert "time budget ran out" in str(caught.value)


def test_the_policy_bound_clamps_the_cap_and_a_bad_bound_names_its_key(tmp_path, monkeypatch):
    import json
    shipped = json.loads((pathlib.Path(__file__).resolve().parents[2] / "config" /
                          "policy.json").read_text())
    path = tmp_path / "policy.json"
    path.write_text(json.dumps({**shipped, "agent": {**shipped["agent"],
                                                     "max_chain_attempt_seconds": 20}}))
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(path))
    monkeypatch.setenv("OPENASSIST_CHAIN_ATTEMPT_S", "45")
    assert attempt_mod.attempt_s() == 20.0
    path.write_text(json.dumps({**shipped, "agent": {**shipped["agent"],
                                                     "max_chain_attempt_seconds": 0}}))
    with pytest.raises(attempt_mod.ChainConfigError, match="agent.max_chain_attempt_seconds"):
        attempt_mod.attempt_s()


def _on(client, url):
    client.base_url = url
    return client


class Failing(Recorder):
    """Answers at once, but with an HTTP failure and a body: the endpoint is up."""

    def chat(self, messages, *, model, first_token_s=None, **_kw):
        self.seen.append(first_token_s)
        raise ModelUnavailable(f"{model} answered 502: bad gateway", status=502, human="502")


class Refused(Recorder):
    """The connection never lands: no HTTP reply at all."""

    def chat(self, messages, *, model, first_token_s=None, **_kw):
        self.seen.append(first_token_s)
        raise ModelUnavailable(f"{model}: connection refused", status=None, human="refused")


def test_a_refused_connection_skips_the_rest_of_that_endpoint(db, monkeypatch):
    _tiny_pool(monkeypatch, pool=0.9, first=0.9, floor=0.05)
    a, b, c = (_on(Refused(), "http://router"), _on(Recorder(), "http://router"),
               _on(Recorder(), "http://localhost:11434"))
    client = chain(db, (A, a), (B, b), (C, c))
    assert ask(client).text == f"{C.model} answering"
    assert b.seen == [], "a member on the endpoint that refused was asked"
    assert attempt_mod.ENDPOINT_DOWN in [s["reason"] for s in client.drain()]


def test_an_http_failure_with_a_body_does_not_mark_the_endpoint_down(db, monkeypatch):
    """Negative control: a 502 with a body is one model failing, not the endpoint."""
    _tiny_pool(monkeypatch, pool=0.9, first=0.9, floor=0.05)
    a, b = _on(Failing(), "http://router"), _on(Recorder(), "http://router")
    assert ask(chain(db, (A, a), (B, b))).text == f"{B.model} answering"
    assert b.seen


def test_a_cap_that_goes_bad_after_start_degrades_to_the_default_and_logs(monkeypatch, caplog):
    monkeypatch.setenv("OPENASSIST_CHAIN_POOL_S", "90")
    monkeypatch.setenv("OPENASSIST_CHAIN_ATTEMPT_S", "soon")
    with caplog.at_level("WARNING"):
        assert attempt_mod.deadline(True, False, 60.0, 90.0) == 30.0
    assert "OPENASSIST_CHAIN_ATTEMPT_S" in caplog.text
    from core.agent.loop import bootstrap
    with pytest.raises(ValueError, match="OPENASSIST_CHAIN_ATTEMPT_S"):
        bootstrap.validate_knobs()


def test_a_command_that_runs_the_loop_refuses_a_bad_knob_naming_it(monkeypatch, capsys):
    from core.cli import entry
    monkeypatch.setenv("OPENASSIST_CHAIN_ATTEMPT_S", "inf")
    assert entry.main(["run", "hello"]) == 2
    assert "OPENASSIST_CHAIN_ATTEMPT_S" in capsys.readouterr().err


class Local(Member):
    """A scripted member on this machine, recording the first-token deadline it was asked with."""

    on_machine = True

    def __init__(self, name: str, *failures: ModelUnavailable):
        super().__init__(name, *failures)
        self.asked_with: list[float] = []

    def chat(self, messages, *, model, **kw):
        self.asked_with.append(kw.get("first_token_s"))
        return super().chat(messages, model=model, **kw)


@pytest.fixture
def cold():
    from core.inference import cold as cold_mod
    for table in (cold_mod._WARM, cold_mod._LOADING, cold_mod._ASKING):
        table.clear()
    yield cold_mod
    for table in (cold_mod._WARM, cold_mod._LOADING, cold_mod._ASKING):
        table.clear()


# ------------------------------------------------- one slow turn must not shut the only model


def test_a_chains_only_member_that_is_slow_is_not_cooled_so_the_next_send_is_asked(db):
    slow = Member("a", ModelUnavailable("the provider sent nothing for 60 s", status=SLOW,
                                        human="gpt-oss-120b sent nothing for 60 s"))
    first = chain(db, (A, slow))
    with pytest.raises(ModelUnavailable) as caught:
        ask(first)
    assert "retry in" not in str(caught.value.human), "no wait is promised for a mark that was not written"
    assert A.name not in chain_mod.health(db), "the only member was marked slow for everyone"
    assert chain_mod.status_of([A], db)[0]["available"] is True
    assert ask(chain(db, (A, slow))).text == "gpt-oss-120b answering"


def test_a_member_with_no_admitted_neighbour_is_the_only_one_there_is_to_ask(db):
    """A second member the gate refused cannot answer, so the first has nobody to fall back to either."""
    slow = Member("a", ModelUnavailable("nothing for 60 s", status=SLOW, human="slow"))
    client = chain_mod.ChainClient([(A, slow, None), (B, None, "not admitted")], conn=db, fallback=True,
                                   sleep=lambda _s: None)
    with pytest.raises(ModelUnavailable):
        ask(client)
    assert A.name not in chain_mod.health(db)


def test_a_local_model_already_answering_another_chat_is_asked_with_the_load_deadline(db, monkeypatch, cold):
    """A second chat on a one-GPU model waits for the first one's whole answer: a queue, not a slow model."""
    monkeypatch.setenv("OPENASSIST_LOAD_FIRST_TOKEN_S", "240")
    cold._WARM[A.name] = chain_mod.time.monotonic()
    heard, inner = [], Local("inner")

    class Outer(Local):
        def chat(self, messages, *, model, **kw):
            ask(chain(db, (A, inner), on_wait=lambda *w: heard.append(w)))
            return super().chat(messages, model=model, **kw)

    outer = Outer("outer")
    ask(chain(db, (A, outer)))
    ordinary = min(chain_mod.runtime_mod.chain_first_s(), chain_mod.runtime_mod.chain_pool_s())    # a lone head has nobody behind it: no share of the pool
    assert outer.asked_with == [ordinary], "the first ask of a resident model keeps the ordinary deadline"
    assert inner.asked_with == [240.0]
    [(_model, seconds, _until, reason)] = heard
    assert seconds == 240.0 and "answering another chat first" in reason
    assert not cold.loading(), "waiting behind an answer is not a load"


def test_an_ask_that_never_settled_stops_counting_once_the_load_deadline_has_passed(cold, monkeypatch):
    monkeypatch.setenv("OPENASSIST_LOAD_FIRST_TOKEN_S", "100")
    local = Local("a")
    cold._ASKING[A.name] = [chain_mod.time.monotonic() - 101]
    assert cold.is_busy(A, local) is False
    cold._ASKING[A.name] = [chain_mod.time.monotonic() - 99]
    assert cold.is_busy(A, local) is True
    assert cold.is_busy(A, Member("remote")) is False, "a model off this machine is never queued behind this one"

# ------------------------------------------------------ a turn nobody answered is one plain sentence


def _say(*tried, now=1_000_000):
    return chain_mod.exhausted_say(list(tried), now=now)


# ------------------------------------------- where the prompt really went: every member it was sent to, whatever came of the call


class Measured(Member):
    """A scripted member whose endpoint the gate measured (`on_machine`)."""

    def __init__(self, name: str, on_machine: bool | None, *failures: ModelUnavailable):
        super().__init__(name, *failures)
        self.on_machine = on_machine


def test_a_refusal_that_ends_the_turn_still_leaves_the_prompt_with_the_member_that_refused_it(db):
    """A 400 falls through to nobody: the call raises on that member's own line, with no `model_skip` row, and the prompt went to it all the same."""
    client = chain(db, (A, Measured("a", False, busy(400))), (B, Measured("b", True)))
    with pytest.raises(ModelUnavailable):
        ask(client)
    assert client.reached_on_machine() is False


def test_a_chain_that_sent_the_prompt_nowhere_answers_with_the_first_members_measure(db):
    for member in (A, B):
        chain_mod.mark_failed(db, member, reason="rate-limited", dead=False, retry_after_s=120.0, line="x")
    client = chain(db, (A, Measured("a", True)), (B, Measured("b", False)))
    with pytest.raises(ModelUnavailable):
        ask(client)
    assert client._asked == [] and client.reached_on_machine() is client.answering_on_machine() is True


# ------------------------------------------------------ a refused key skips that provider, not the turn

AX, AY = chain_mod.Member("alpha", "x"), chain_mod.Member("alpha", "y")
BZ = chain_mod.Member("beta", "z")


@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_key_skips_the_rest_of_that_provider_and_the_next_provider_answers(db, status):
    refused, rest, other = Member("ax", busy(status)), Member("ay"), Member("bz")
    client = chain(db, (AX, refused), (AY, rest), (BZ, other))

    assert ask(client).text == "z answering"
    assert len(refused.seen) == 1 and rest.seen == [], "a model behind a refused key was asked"
    skips = client.drain()
    assert [(s["member"], s["status"], s["reason"], s["sent"]) for s in skips] == [
        (AX, status, "key refused", True), (AY, None, "key refused", False)]
    assert skips[0]["unavailable_until"] == skips[1]["unavailable_until"] > chain_mod.now_ms()
    marks = chain_mod.health(db)
    for member in (AX, AY):
        assert marks[member.name]["reason"] == "key refused"
        assert marks[member.name]["unavailable_until_ms"] - chain_mod.now_ms() > 3_599_000, "a wait of an hour, not for ever"
    assert marks[BZ.name]["reason"] is None


def test_a_pick_that_is_refused_ends_on_its_own_line_and_still_marks_the_provider(db):
    picked = Member("ax", busy(401))
    with pytest.raises(ModelUnavailable) as caught:
        ask(chain(db, (AX, picked), fallback=False))
    assert caught.value.status == 401 and caught.value.human == "did not answer (401)"

    assert chain_mod.health(db)[AX.name]["reason"] == "key refused"
    # The chain reads the pick's mark for the whole provider, though it was only written on the one model.
    rest = Member("ay")
    assert ask(chain(db, (AY, rest), (BZ, Member("bz")))).text == "z answering" and rest.seen == []
    # And the owner's pick is still asked next time, whatever the mark says.
    again = Member("ax")
    assert ask(chain(db, (AX, again), fallback=False)).text == "x answering" and len(again.seen) == 1


def test_every_provider_refusing_ends_the_turn_naming_who_to_fix(db):
    client = chain(db, (AX, Member("ax", busy(401))), (BZ, Member("bz", busy(403))))
    with pytest.raises(ModelUnavailable) as caught:
        ask(client)
    assert caught.value.human == "alpha and beta refused their keys. Replace them in Settings → Models."
    assert str(caught.value) == ("no model in the chain answered — x: key refused, retry in 60 min · z: key refused, retry in 60 min")


def test_the_chain_status_reads_a_refusal_whose_wait_is_over_as_available_again(db):
    ask(chain(db, (AX, Member("ax", busy(401))), (BZ, Member("bz"))))
    later = chain_mod.now_ms() + int(refusal_mod.REPROBE_S * 1000) + 1
    assert chain_mod.status_of([AX, BZ], db, now=later)[0]["available"] is True
    assert refusal_mod.standing(chain_mod.health(db), "alpha") == "refused", "the page still says so until something is accepted"


# ----------------------------------------- hostd's own 401 or 403 says nothing of the provider's key


def hostd_refused(status: int) -> ModelUnavailable:
    return ModelUnavailable(f"the call did not complete: the provider answered {status}", status=status,
                            human=f"the vault service refused the call ({status})", by_hostd=True)


@pytest.mark.parametrize("status", [401, 403])
def test_a_refusal_hostd_made_ends_the_turn_marks_nothing_and_asks_no_other_provider(db, status):
    """A lapsed capability (401) or a closed gate (403): the next provider would get the same, and nobody's key is at fault."""
    head, other = Member("ax", hostd_refused(status)), Member("bz")
    client = chain(db, (AX, head), (BZ, other))
    with pytest.raises(ModelUnavailable) as caught:
        ask(client)

    assert caught.value.status == status and caught.value.human == f"the vault service refused the call ({status})"
    assert other.seen == [] and client.drain() == []
    assert chain_mod.health(db) == {}, "a refusal that was not the provider's was written down"
    # The next turn asks the head again, as it would after any one-turn failure.
    assert ask(chain(db, (AX, Member("ax")), (BZ, Member("bz")))).text == "x answering"


def test_only_the_providers_own_refusal_is_a_refused_key():
    assert chain_mod.classify(401, "") == ("key refused", True, False)
    assert chain_mod.classify(403, "", by_hostd=False) == ("key refused", True, False)
    assert chain_mod.classify(401, "", by_hostd=True) == ("refused (401)", False, False)
    assert chain_mod.classify(403, "", by_hostd=True) == ("refused (403)", False, False)
    assert chain_mod.classify(429, "", by_hostd=True)[0] == "rate-limited"


# ----------------------------------- a 403 about one model is that model's, not the key's

VERIFY_ORG = ('{"error": {"message": "Your organization must be verified to use the model `o3`. Please go to: '
              'https://platform.openai.com/settings/organization/general and click on Verify Organization.", '
              '"type": "invalid_request_error", "param": null, "code": null}}')
#: Invented, not captured from Anthropic: wording made up to exercise the rule "a generic permission code beside the word model is one model's".
NO_PERMISSION = ('{"type": "error", "error": {"type": "permission_error", '
                 '"message": "Your API key does not have permission to use the specified model."}}')
GEMINI_DENIED = ('[{"error": {"code": 403, "message": "Permission denied on resource model gemini-2.5-pro.", '
                 '"status": "PERMISSION_DENIED"}}]')


def gemini(message: str, reason: str = "") -> str:
    """Gemini's 403 shape: the status first, the machine-readable reason (when it has one) after the message."""
    details = f', "details": [{{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": "{reason}"}}]' if reason else ""
    return f'[{{"error": {{"code": 403, "message": "{message}", "status": "PERMISSION_DENIED"{details}}}}}]'


@pytest.mark.parametrize("body", [VERIFY_ORG, NO_PERMISSION, GEMINI_DENIED], ids=["openai", "anthropic", "gemini"])
def test_a_model_the_key_may_not_use_leaves_the_providers_other_models_asked(db, body):
    """The key is fine: the model behind the next row of the same provider answers, and nothing marks the provider."""
    refused = Member("ax", busy(403, text=f"the provider answered 403: {body}"))
    rest = Member("ay")
    client = chain(db, (AX, refused), (AY, rest))

    assert ask(client).text == "y answering"
    assert len(refused.seen) == 1 and len(rest.seen) == 1
    assert [(s["member"], s["status"], s["reason"]) for s in client.drain()] == [(AX, 403, "no access (403)")]
    assert ask(chain(db, (AX, Member("ax")), (AY, Member("ay")))).text == "y answering", "the model the key may not use is not asked again inside the hour"
    marks = chain_mod.health(db)
    assert marks[AX.name]["reason"] == "no access (403)"
    assert marks[AX.name]["unavailable_until_ms"] - chain_mod.now_ms() > 3_599_000, "true until the owner acts at the provider: the hour a 404 gets"
    assert all(row["reason"] != "key refused" for row in marks.values())
    assert refusal_mod.standing(marks, "alpha") == "ok", "a provider that answered its other model is not 'refused'"


def test_a_pick_the_key_may_not_use_says_so_and_marks_only_that_model(db):
    picked = Member("ax", busy(403, text=f"the provider answered 403: {VERIFY_ORG}"))
    with pytest.raises(ModelUnavailable) as caught:
        ask(chain(db, (AX, picked), fallback=False))
    assert caught.value.status == 403
    assert all(row["reason"] != "key refused" for row in chain_mod.health(db).values())


def test_every_model_closed_to_the_key_ends_the_turn_without_blaming_the_key():
    both = _say((AX, "no access (403)", None), (AY, "no access (403)", None))[0]
    one = _say((AX, "no access (403)", None))[0]
    assert both == "None of these models are open to your keys."
    assert one == "This model is not open to your key."


# ----------------------------------- a 403 that names the host is the endpoint's word on this machine, not on the key

#: What openai-shim answers a container that reached it as host.docker.internal when it holds no API key.
HOST_REFUSED = ('the provider answered 403: {"detail":"Host host.docker.internal is not allowed. '
                'Without an API key this server only answers to localhost"}')


@pytest.mark.parametrize("said", [HOST_REFUSED, "the provider answered 403: Invalid Host header", "the provider answered 403: host 'box.lan' is not permitted"])
def test_a_403_that_names_the_host_is_the_endpoints_word_on_this_machine(said):
    assert refusal_mod.about_the_host(403, said)
    assert chain_mod.classify(403, said) == ("host refused", True, False)


@pytest.mark.parametrize("status, said", [
    (401, HOST_REFUSED), (500, HOST_REFUSED), (403, ""), (403, "the provider answered 403: Forbidden"),
    (403, f"the provider answered 403: {VERIFY_ORG}"), (403, 'the provider answered 403: {"error":"bad or missing bearer token"}')])
def test_a_refusal_that_does_not_name_the_host_is_not_the_hosts(status, said):
    assert not refusal_mod.about_the_host(status, said)
    assert chain_mod.classify(status, said)[0] != "host refused"


def test_a_host_refusal_falls_through_without_marking_the_key_and_the_provider_reads_not_answering(db):
    refused, rest, other = Member("ax", busy(403, text=HOST_REFUSED)), Member("ay"), Member("bz")
    client = chain(db, (AX, refused), (AY, rest), (BZ, other))

    assert ask(client).text == "y answering", "the next model of the same provider is asked: its key was never at fault"
    assert [(s["member"], s["status"], s["reason"]) for s in client.drain()] == [(AX, 403, "host refused")]
    marks = chain_mod.health(db)
    assert marks[AX.name]["reason"] == "host refused"
    assert all(row["reason"] != "key refused" for row in marks.values())
    assert refusal_mod.standing(marks, "alpha") == "ok"
    assert chain_mod.provider_trouble(marks, "alpha") is None, "the model that answered since is a working provider"
    assert chain_mod.provider_trouble({AX.name: marks[AX.name]}, "alpha")["reason"] == "host refused"


def test_every_member_refused_for_its_host_ends_the_turn_in_those_words():
    assert _say((AX, "host refused", None))[0] == "alpha refused this machine. Settings → Models says why."
    assert _say((AX, "host refused", None), (BZ, "host refused", None))[0] == "alpha and beta refused this machine. Settings → Models says why."
    assert "key" not in _say((AX, "host refused", None))[0]


def test_the_chain_read_names_a_host_refusal_in_the_owners_words():
    assert chain_mod._last_try("host refused") == "the endpoint refused this machine"


def test_the_chain_read_says_who_answers_and_why_the_first_choice_did_not(db, monkeypatch):
    from core.inference import resolve as resolve_mod

    monkeypatch.setattr(resolve_mod, "resolve", lambda role, **kw: resolve_mod.Resolved(
        (("custom", "claude/haiku"), ("custom", "qwen")), role, "", resolve_mod.RULE_ROLE_CHAIN))
    monkeypatch.setattr(chain_mod, "_endpoint_refusal", lambda member: None)
    chain_mod.mark_failed(db, chain_mod.Member("custom", "claude/haiku"), reason="failing (502)", dead=False, retry_after_s=None, line="x", now=1_000)
    seen = chain_mod.describe(db, now=1_000 + int(chain_mod.COOLDOWN_S * 1000) + 1)
    assert seen["answers_now"] == "custom/qwen"
    assert seen["note"] == "claude/haiku is asked first; its last try failed (502), so qwen answers if it fails again."
    # NAMES A PERSON READS beside the ids: the model that answers and the first choice, and a label on each member, so a screen never has to cut `<slug>/<model>` itself.
    assert (seen["answers_now_label"], seen["first_label"]) == ("qwen", "claude/haiku")
    assert [row["label"] for row in seen["chain"]] == ["claude/haiku", "qwen"]


def test_the_chain_read_says_when_the_last_try_failed_everywhere(db, monkeypatch):
    from core.inference import resolve as resolve_mod

    monkeypatch.setattr(resolve_mod, "resolve", lambda role, **kw: resolve_mod.Resolved(
        (("custom", "claude/haiku"),), role, "", resolve_mod.RULE_ROLE_CHAIN))
    monkeypatch.setattr(chain_mod, "_endpoint_refusal", lambda member: None)
    chain_mod.mark_failed(db, chain_mod.Member("custom", "claude/haiku"), reason="failing (502)", dead=False, retry_after_s=None, line="x", now=1_000)
    seen = chain_mod.describe(db, now=1_000 + int(chain_mod.COOLDOWN_S * 1000) + 1)
    assert seen["answers_now"] is None and seen["answers_now_label"] is None and seen["first_label"] == "claude/haiku"
    assert seen["note"].startswith("no model answered its last try")


# ------------------------------------------------------------------ a member whose window cannot hold the request


def _windows(monkeypatch, **by_model: int) -> None:
    monkeypatch.setattr(chain_mod.window_mod, "window_for", lambda model, provider=None: by_model.get(model))


def _chat_of(tokens: int) -> list[dict]:
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": "x" * (4 * tokens)}]


def test_when_no_member_can_hold_the_request_at_all_the_sentence_is_that_and_nothing_about_a_busy_provider(db, monkeypatch):
    _windows(monkeypatch, **{A.model: 32_768, B.model: 32_768})
    client = chain(db, (A, Member("a")), (B, Member("b")))
    with pytest.raises(ModelUnavailable) as raised:
        client.chat(_chat_of(100_000), model="ignored", max_tokens=2_048)
    said = raised.value.human
    assert said.startswith("This conversation is too long for") and "/compact" in said and "busy" not in said


def test_the_same_member_answers_when_the_conversation_fits_and_counts_the_tools_and_the_answers_room(db, monkeypatch):
    _windows(monkeypatch, **{A.model: 200_000, B.model: 32_768})
    head, small = Member("a", busy(502)), Member("b")
    client = chain(db, (A, head), (B, small))
    assert client.chat(_chat_of(10_000), model="ignored", max_tokens=2_048).text == "gemini-3.5-flash answering"

    head, small = Member("a", busy(502)), Member("b")
    client = chain(db, (A, head), (B, small))
    tools = [{"type": "function", "function": {"name": "t", "description": "d" * 4 * 15_000, "parameters": {"type": "object", "properties": {}}}}]
    with pytest.raises(ModelUnavailable):
        client.chat(_chat_of(15_000), model="ignored", max_tokens=4_000, tools=tools)       # 15k + 15k of tools + 4k of answer: 34k against 32,768
    assert small.seen == []


# ------------------------------------------------------------ a provider that cannot be reached is not "busy", and is not left reading green


def _hostd_502() -> ModelUnavailable:
    """hostd's own "ollama-local could not be reached" (`hostd/routes/forward.py`): the connection to the provider never opened."""
    return ModelUnavailable("the call did not complete: the provider answered 502", status=502, by_hostd=True, before_send=True,
                            human="m did not answer: the provider could not be reached")


def test_a_lone_member_that_cannot_be_reached_is_recorded_as_not_answering_without_a_cooldown(db):
    down = Member("a", _hostd_502())
    with pytest.raises(ModelUnavailable):
        ask(chain(db, (A, down)))
    row = chain_mod.health(db)[A.name]
    assert row["reason"] == "unreachable" and row["last_error"], row
    assert not (row["unavailable_until_ms"] or 0) > chain_mod.now_ms(), "a minute's refusal of the owner's next sends protects nothing here"
    assert chain_mod.provider_trouble(chain_mod.health(db), "custom")["reason"] == "unreachable"
    shown = chain_mod.status_of([A], db)[0]
    assert shown["last_failed"] == "unreachable" and shown["answers_now"] is False and shown["available"] is True
    assert ask(chain(db, (A, Member("a")))).text == "gpt-oss-120b answering"
    assert chain_mod.provider_trouble(chain_mod.health(db), "custom") is None, "an answer clears it"


def test_hostd_not_answering_is_recorded_without_a_wait_even_with_a_neighbour_so_the_next_send_is_not_refused_for_a_minute(db):
    """No HTTP reply at all is the vault being away, not the model: when it is back the very next message is asked. The old mark refused sends for 60 s after the vault answered."""
    gone = ModelUnavailable("hostd is not reachable", status=None, human="m did not answer: the provider could not be reached")
    ask(chain(db, (A, Member("a", gone)), (B, Member("b"))))
    row = chain_mod.health(db)[A.name]
    assert row["reason"] == "unreachable" and not (row["unavailable_until_ms"] or 0) > chain_mod.now_ms()
    assert ask(chain(db, (A, Member("a")), (B, Member("b")))).text == "gpt-oss-120b answering", "the head is asked again at once and answers"


def test_a_warm_local_model_given_a_long_read_says_so_for_the_answer_and_not_for_a_side_call(db, cold, monkeypatch):
    from core.security import metered

    monkeypatch.setenv("OPENASSIST_STREAM_IDLE_S", "180")
    heard = []
    local = Local("a")
    client = chain(db, (A, local), fallback=False, on_wait=lambda *w: heard.append(w))
    ask(client)                                                         # warm
    heard.clear()
    long = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": "log line " * 40_000}]
    with metered.streaming("compaction"):
        client.chat(long, model="ignored")
    assert heard == [], "a side call's wait is said by its own line"
    with metered.streaming(metered.ANSWER):
        client.chat(long, model="ignored")
    [(model, seconds, _until, reason)] = heard
    assert reason.startswith(f"{model} is reading a long request on this machine") and seconds > 180


# ----------------------------------- an expired sign-in is said, and nothing else is asked in its place

EXPIRED = '{"error": {"message": "OAuth session expired and could not be refreshed"}}'


def test_an_expired_sign_in_names_its_provider_says_where_to_sign_in_and_falls_back_to_nothing(db):
    expired, other = Member("ax", busy(500, text=EXPIRED)), Member("bz")
    with pytest.raises(ModelUnavailable) as caught:
        ask(chain(db, (AX, expired), (BZ, other)))
    assert other.seen == [], "another model answering in its place would be a silent swap"
    said = caught.value.human
    assert "alpha" in said and "sign-in has expired" in said and "Settings › Models" in said, said
    assert chain_mod.health(db)[AX.name]["reason"] == chain_mod.SIGN_IN_EXPIRED
    assert chain_mod.classify(500, EXPIRED) == (chain_mod.SIGN_IN_EXPIRED, False, False)
    assert chain_mod.classify(500, "upstream failed")[0] == "failing (500)"


@pytest.mark.parametrize("failure", [busy(429, wait=120.0), busy(404), busy(503, text="no upstream for this key")])
def test_a_providers_own_word_still_marks_the_only_member(db, failure):
    """A `retry-after` is the provider's own wait, and a dead route is a fact: both stay shared in `model_health`."""
    with pytest.raises(ModelUnavailable):
        ask(chain(db, (A, Member("a", failure, failure))))    # a 429 is waited out once, then fails again
    assert chain_mod.health(db)[A.name]["unavailable_until_ms"] is not None



WRAPPED = "the call to alpha/x did not complete: the provider answered 403: "

#: Replies that carry a generic permission code and are about the key, its project or its organization, whatever the model.
KEY_LEVEL = {
    "leaked": gemini("Your API key was reported as leaked. Please use another API key."),
    "service-blocked": gemini("Requests to this API generativelanguage.googleapis.com method are blocked.", "API_KEY_SERVICE_BLOCKED"),
    "suspended": gemini("Consumer 'api_key:AIza' has been suspended.", "CONSUMER_SUSPENDED"),
    "ip-blocked": gemini("Requests from this IP address are blocked.", "API_KEY_IP_ADDRESS_BLOCKED"),
    "referrer-blocked": gemini("Requests from this referer are blocked.", "API_KEY_HTTP_REFERRER_BLOCKED"),
    "project-denied": gemini("Your project has been denied access. Please contact support."),
    "service-disabled": gemini("Generative Language API has not been used in project 1 before or it is disabled.", "SERVICE_DISABLED"),
    "unregistered": gemini("Method doesn't allow unregistered callers (callers without established identity)."),
    "anthropic-org": '{"type": "error", "error": {"type": "permission_error", "message": "This organization has been disabled."}}',
    "anthropic-generic": ('{"type": "error", "error": {"type": "permission_error", '
                          '"message": "Your API key does not have permission to use the specified resource."}}'),
    # `sdk` keeps 1,000 characters of a body: a long message can cut the reason off and leave only the generic code.
    "cut-off": ('[{"error": {"code": 403, "message": "The caller does not have permission' + " and a long account" * 30
                + '", "status": "PERMISSION_DENIED", "details": [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "rea'),
    "bare-code": '[{"error": {"code": 403, "status": "PERMISSION_DENIED"}}]',
}


@pytest.mark.parametrize("status, body", [
    (403, ""), (403, '{"error": {"message": "Invalid API key"}}'),
    *[(403, body) for body in KEY_LEVEL.values()],
    (401, VERIFY_ORG), (401, NO_PERMISSION), (401, GEMINI_DENIED)],
    ids=["empty", "invalid", *KEY_LEVEL, "401-openai", "401-anthropic", "401-gemini"])
def test_a_refusal_of_the_key_itself_is_still_a_refused_key(status, body):
    assert chain_mod.classify(status, WRAPPED + body) == ("key refused", True, False)


# ------------------------------------------------- restored: checks no other test holds


def _no_cooldowns(db) -> None:
    with db:
        db.execute("DELETE FROM model_health")


def _shipped_knobs(monkeypatch) -> None:
    """The deadlines as a stack ships them: nothing set."""
    for name in ("OPENASSIST_CHAIN_POOL_S", "OPENASSIST_CHAIN_FIRST_S", "OPENASSIST_CHAIN_FLOOR_S", "OPENASSIST_CHAIN_ATTEMPT_S"):
        monkeypatch.delenv(name, raising=False)


def _streaming_provider_client(monkeypatch, fake_hostd, **stream):
    from core.inference import model as model_mod
    from tests.provider_replies import openai_stream

    monkeypatch.setattr(model_mod.metered_mod, "live_delta", lambda: (lambda *_a: None))
    fake_hostd.on("/v1/openai/custom/chat/completions", openai_stream(fail_after=True, **stream))
    return model_mod.ProviderClient("custom", base_url="http://stub", local_only=False)


def _waits(timings) -> dict:
    stamped = ("context_tokens", "context_window", "context_assumed", "context_size")
    return {k: v for k, v in json.loads(timings or "{}").items() if k not in stamped}


def around(model: str, said: str) -> ModelUnavailable:
    """What `ProviderClient.chat` raises: our sentence naming the model around the provider's own words."""
    return ModelUnavailable(f"the call to alpha/{model} did not complete: {said}", status=403, account=said)


def test_the_member_about_to_answer_is_the_one_the_persona_names(db):
    """The head's system prompt stays; a note at the end names the member answering instead."""
    head, second = Member("a", busy(503)), Member("b")
    ask(chain(db, (A, head), (B, second)))
    sent = second.seen[0]
    assert sent[0]["content"] == SYSTEM
    assert sent[-1]["content"].endswith(chain_mod.FALLBACK_NOTE.format(model="gemini-3.5-flash", slug="custom"))


def test_a_pick_is_sent_a_system_line_that_names_the_pick(db):
    """The persona line is built for the pick about to answer, not the route's first guess."""
    picked = Member("b")
    ask(chain(db, (B, picked), fallback=False))
    told = picked.seen[0][0]["content"]
    assert "This turn runs on gemini-3.5-flash via custom" in told and "gpt-oss-120b" not in told


def test_a_cooldown_that_has_expired_lets_the_head_answer_again(db):
    """A cooldown whose time is over lets the head answer and clears its mark."""
    chain_mod.mark_failed(db, A, reason="rate-limited", dead=False, retry_after_s=0.0,
                          line="x", now=1_000)
    head, second = Member("a"), Member("b")
    client = chain(db, (A, head), (B, second), clock=lambda: 2_000)
    assert ask(client).text == "gpt-oss-120b answering"
    assert second.seen == [] and client.drain() == []
    assert chain_mod.health(db)[A.name]["unavailable_until_ms"] is None


def test_every_member_failing_is_one_line_naming_each_and_no_answer(db):
    """One plain sentence for the chat; the per-member account, in relative waits, for Details."""
    client = chain(db, (A, Member("a", busy(429, wait=90.0), busy(429, wait=90.0))),
                   (B, Member("b", busy(404))),
                   (C, Member("c", busy(None, text="the provider did not answer: timed out"))))
    with pytest.raises(ModelUnavailable) as caught:
        ask(client)
    assert caught.value.human == "Every model is busy right now.", caught.value.human
    line = str(caught.value)
    assert line.startswith("no model in the chain answered — ")
    assert re.search(r"gpt-oss-120b: rate-limited, retry in (90 s|2 min) ·", line), line
    assert "gemini-3.5-flash: dead (404), retry in 60 min" in line
    assert re.search(r"gpt-oss-20b: timed out, retry in (59|60) s$", line), line
    assert not re.search(r"\b\d{1,2}:\d{2}\b", line), line
    assert len(client.drain()) == 3


def test_a_member_that_says_nothing_by_the_deadline_is_passed_over_for_a_minute(db):
    """A silent member with a neighbour falls through and cools for a minute."""
    head = Member("a", ModelUnavailable("the provider sent nothing for 60 s", status=SLOW,
                                        human="gpt-oss-120b sent nothing for 60 s"))
    client = chain(db, (A, head), (B, Member("b")))
    before = chain_mod.now_ms()
    assert ask(client).text == "gemini-3.5-flash answering"
    [skip] = client.drain()
    assert skip["member"] == A and skip["reason"] == "slow" and skip["status"] == SLOW
    row = chain_mod.health(db)[A.name]
    assert row["reason"] == "slow"
    assert 59_000 <= row["unavailable_until_ms"] - before <= 61_000


def test_a_member_with_a_neighbour_still_cools_for_a_minute_when_it_fails_without_saying_when(db):
    """A 502 with a neighbour to fall to still writes a cooldown."""
    ask(chain(db, (A, Member("a", busy(502))), (B, Member("b"))))
    row = chain_mod.health(db)[A.name]
    assert row["reason"] == "failing (502)" and row["unavailable_until_ms"] > chain_mod.now_ms()


def test_a_failure_that_is_not_a_transport_one_still_leaves_a_lone_member_unmarked(db):
    """A lone member's 502 is not written down, so the next send still asks it."""
    with pytest.raises(ModelUnavailable):
        ask(chain(db, (A, Member("a", busy(502)))))
    assert A.name not in chain_mod.health(db)


def test_a_404_is_dead_for_an_hour(db):
    """A 404 marks the member dead for an hour."""
    head, second = Member("a", busy(404)), Member("b")
    before = chain_mod.now_ms()
    ask(chain(db, (A, head), (B, second)))
    row = chain_mod.health(db)[A.name]
    assert row["reason"] == "dead (404)"
    assert row["unavailable_until_ms"] - before >= 3_599_000


def test_a_neighbour_that_is_dead_or_cooling_is_nobody_to_fall_back_to(db):
    """One slow turn must not cool the only member that can answer; with a healthy neighbour it cools."""
    chain_mod.mark_failed(db, B, reason="dead (404)", dead=True, retry_after_s=None, line="x")
    slow = Member("a", ModelUnavailable("nothing for 60 s", status=SLOW, human="slow"))
    with pytest.raises(ModelUnavailable):
        ask(chain(db, (A, slow), (B, Member("b"))))
    assert A.name not in chain_mod.health(db), "the only usable member was marked slow for everyone"
    chain_mod.mark_ok(db, B)
    ask(chain(db, (A, Member("a", ModelUnavailable("nothing for 60 s", status=SLOW, human="slow"))), (B, Member("b"))))
    assert chain_mod.health(db)[A.name]["unavailable_until_ms"] > chain_mod.now_ms()


def test_a_pick_in_cooldown_is_still_asked(db):
    """The owner's pick is asked whatever its health says."""
    chain_mod.mark_failed(db, A, reason="rate-limited", dead=False, retry_after_s=600.0,
                          line="x")
    picked = Member("a")
    assert ask(chain(db, (A, picked), fallback=False)).text == "gpt-oss-120b answering"


def test_a_failure_another_model_would_not_fix_ends_the_turn_on_its_own_line(db):
    """A 400 is the request's fault: no other member is asked."""
    head, second = Member("a", busy(400)), Member("b")
    with pytest.raises(ModelUnavailable) as caught:
        ask(chain(db, (A, head), (B, second)))
    assert caught.value.status == 400 and second.seen == []


def test_a_member_that_failed_mid_answer_hands_its_words_on_with_the_failure(db):
    """The words already streamed ride the failure, so the chat keeps them."""
    cut = ModelUnavailable("stream cut", status=None, spoke=True, partial="Paris is the", human="x")
    with pytest.raises(ModelUnavailable) as caught:
        ask(chain(db, (A, Member("a", cut)), (B, Member("b"))))
    assert caught.value.spoke and caught.value.partial == "Paris is the"


def test_thinking_then_a_failure_falls_through_with_a_model_skip(db, monkeypatch, fake_hostd):
    """Thinking aloud and then failing is an ordinary skip; only answer words stop the chain."""
    head = _streaming_provider_client(monkeypatch, fake_hostd, thinking="hmm, let me consider")
    second = Member("b")
    client = chain(db, (A, head), (B, second))
    assert ask(client).text == "gemini-3.5-flash answering"
    assert second.seen, "thinking alone must not stop the chain falling through"
    [skip] = client.drain()
    assert skip["member"] == A and skip["status"] == 502


def test_a_sibling_answers_on_the_same_members_and_leaves_the_run_as_it_was(db):
    """A side call never speaks as the run; the cooldown it writes is shared."""
    head, second = Member("a", busy(503)), Member("b")
    run = chain(db, (A, head), (B, second))
    side = run.sibling()
    assert ask(side).text == "gemini-3.5-flash answering"
    assert (side.answering, side.answered_as) == (B, "gemini-3.5-flash")
    assert (run.answering, run.answered_as, run.drain()) == (A, None, [])
    assert not any(mine is theirs for (_, mine, _), (_, theirs, _) in zip(side.members, run.members))
    assert (head.wait_budget_s, second.wait_budget_s) == (60.0, 60.0)
    assert chain_mod.health(db)[A.name]["unavailable_until_ms"], "the cooldown is shared"


# ------------------------------------------------- restored: rate-limit waits


def test_a_429_with_no_hint_is_waited_out_once_and_the_same_member_answers(db):
    """No hint: one default wait, said before it is slept, then the same member is asked again."""
    head, second = Member("a", busy(429, attempts=UNTRIED)), Member("b")
    log = Log()
    client = chain(db, (A, head), (B, second), sleep=log.sleep, on_wait=log.on_wait,
                   clock=lambda: 1_000_000)
    result = ask(client)
    assert result.text == "gpt-oss-120b answering" and len(head.seen) == 2
    assert second.seen == [] and client.drain() == [], "a wait that worked is not a skip"
    assert log.said == [("announced", "gpt-oss-120b", 30.0, 1_030_000), ("slept", 30.0)]
    assert result.timings == {"attempts": [{"status": 429, "waited_s": 30.0, "by": "chain"}]}
    assert client.waited_s == 30.0
    assert head.wait_budget_s == 30.0, "the retry's wire was offered the whole 60 s again"
    assert chain_mod.health(db)[A.name]["last_ok_ms"], "the member that answered is healthy"


def test_the_default_wait_is_an_env_knob(db, monkeypatch):
    """`OPENASSIST_DEFAULT_WAIT_S` sets the wait for a 429 with no hint."""
    monkeypatch.setenv("OPENASSIST_DEFAULT_WAIT_S", "2")
    log = Log()
    ask(chain(db, (A, Member("a", busy(429, attempts=UNTRIED))), sleep=log.sleep))
    assert log.slept == [2.0]


def test_a_hint_past_the_wire_s_own_cap_is_the_chain_s_to_wait(db):
    """A hint longer than the wire honours is waited by the chain, and recorded as the provider's hint."""
    log = Log()
    head = Member("a", busy(429, wait=45.0, attempts=UNTRIED))
    result = ask(chain(db, (A, head), (B, Member("b")), sleep=log.sleep))
    assert log.slept == [45.0] and len(head.seen) == 2
    assert result.timings == {"attempts": [
        {"status": 429, "waited_s": 45.0, "by": "chain", "hint_s": 45.0}]}


def test_a_hint_past_the_longest_wait_is_not_waited_on_and_a_spent_budget_waits_not_at_all(
        db, monkeypatch):
    """A hint past the longest wait, or past what is left of the turn's budget, is not waited on."""
    log = Log()
    head, second = Member("a", busy(429, wait=90.0, attempts=UNTRIED)), Member("b")
    assert ask(chain(db, (A, head), (B, second), sleep=log.sleep)).text == "gemini-3.5-flash answering"
    assert log.slept == [] and len(head.seen) == 1

    monkeypatch.setenv("OPENASSIST_MAX_WAIT_S", "3")
    log = Log()
    picked = Member("a", busy(429, wait=10.0, attempts=UNTRIED))
    with pytest.raises(ModelUnavailable) as caught:
        ask(chain(db, (A, picked), fallback=False, sleep=log.sleep))
    assert log.slept == [] and len(picked.seen) == 1 and caught.value.status == 429

    _no_cooldowns(db)
    log = Log()
    head, second = Member("a", busy(429, wait=45.0, attempts=UNTRIED)), Member("b")
    client = chain(db, (A, head), (B, second), sleep=log.sleep)
    client.waited_s = 30.0
    assert ask(client).text == "gemini-3.5-flash answering"
    assert log.slept == [] and len(head.seen) == 1


def test_the_wait_is_capped_by_what_is_left_of_the_turn_s_wait_budget(db):
    """The default wait shrinks to what is left of the turn's 60 s."""
    log = Log()
    client = chain(db, (A, Member("a", busy(429, attempts=UNTRIED))), sleep=log.sleep)
    client.waited_s = 50.0
    ask(client)
    assert log.slept == [10.0] and client.waited_s == 60.0


def test_the_wire_waits_count_against_one_ceiling_per_turn(db):
    """Waits the wire already took count against the turn's budget; the next member gets none."""
    head = Member("a", busy(429, attempts=[{"status": 429, "waited_s": 20.0}] * 3))
    second = Member("b")
    client = chain(db, (A, head), (B, second))
    ask(client)
    assert client.waited_s == 60.0
    assert second.wait_budget_s == 0.0, "the second member was allowed to wait past 60 s"


def test_a_hinted_429_the_wire_already_asked_again_is_not_waited_on_twice(db):
    """The wire already spent its tries: no chain wait on top, and its record rides the skip."""
    for tries in ([{"status": 429, "waited_s": 5.0}] * 3 + UNTRIED, UNTRIED * 4):
        log = Log()
        head, second = Member("a", busy(429, wait=5.0 if tries[0]["waited_s"] else 0.0,
                                        attempts=tries)), Member("b")
        client = chain(db, (A, head), (B, second), sleep=log.sleep)
        assert ask(client).text == "gemini-3.5-flash answering"
        assert log.said == [] and len(head.seen) == 1
        [skip] = client.drain()
        assert skip["attempts"] == tries
        _no_cooldowns(db)


def test_a_short_hint_the_wire_declined_for_want_of_budget_is_not_the_chain_s(db):
    """A hint the wire declined for want of budget is not waited by the chain."""
    log = Log()
    client = chain(db, (A, Member("a", busy(429, wait=12.0, attempts=UNTRIED))),
                   (B, Member("b")), sleep=log.sleep)
    client.waited_s = 55.0
    assert ask(client).text == "gemini-3.5-flash answering" and log.said == []


def test_only_a_rate_limit_is_waited_on(db):
    """A 502, 503, 404 or silence falls through without a wait."""
    for failure in (busy(502, attempts=[{"status": 502, "waited_s": 0.0}]), busy(503),
                    busy(404), ModelUnavailable("sent nothing", status=SLOW, human="slow")):
        log = Log()
        second = Member("b")
        assert ask(chain(db, (A, Member("a", failure)), (B, second),
                         sleep=log.sleep)).text == "gemini-3.5-flash answering"
        assert log.said == [], f"{failure.status} was waited on"
        _no_cooldowns(db)


def test_a_second_429_falls_through_after_one_wait_and_the_skip_carries_it(db):
    """One wait per member: a second 429 passes on, and the skip row carries both attempts."""
    head = Member("a", busy(429, attempts=UNTRIED), busy(429, attempts=UNTRIED))
    second = Member("b")
    log = Log()
    client = chain(db, (A, head), (B, second), sleep=log.sleep)
    assert ask(client).text == "gemini-3.5-flash answering"
    assert log.slept == [30.0] and len(head.seen) == 2, "never two waits for one member"
    [event] = chain_mod.skip_events(client, trace_id="t1", ns="work")
    assert event.model == "gpt-oss-120b"
    assert json.loads(event.input_summary)["reason"] == "rate-limited"
    assert event.timings == {"attempts": [{"status": 429, "waited_s": 30.0, "by": "chain"},
                                          {"status": 429, "waited_s": 0.0}]}
    assert chain_mod.health(db)[A.name]["reason"] == "rate-limited"


def test_the_wait_never_comes_off_the_pool(db, monkeypatch):
    """A rate-limit wait is not silence: the retry is asked at the ordinary first deadline."""
    _tiny_pool(monkeypatch, pool=0.25, first=0.2, floor=0.05)
    monkeypatch.setenv("OPENASSIST_DEFAULT_WAIT_S", "0.3")
    now = fake_clock(monkeypatch)

    class Once(Recorder):
        def chat(self, messages, *, model, first_token_s=None, **_kw):
            self.seen.append(first_token_s)
            if len(self.seen) == 1:
                raise busy(429, attempts=UNTRIED)
            return ChatResult(text=f"{model} answering", model=model, provider="custom")

    head = Once()
    result = ask(chain(db, (A, head), (B, Member("b")), sleep=chain_mod.time.sleep))
    assert result.text == "gpt-oss-120b answering"
    assert now[0] == pytest.approx(0.3) and head.seen == [0.2, 0.2], head.seen


def test_the_executor_hands_the_wait_to_the_chain_so_it_is_said_before_it_is_slept(
        db, monkeypatch):
    """`execute_provider` passes `on_wait` through, so the waiting frame names the model."""
    from core.db.events import SqliteEventSink
    from core.agent.loop import executors
    from core.inference import model as model_mod

    monkeypatch.setenv("OPENASSIST_DEFAULT_WAIT_S", "0.01")
    members = {A.model: Member("a", busy(429, attempts=UNTRIED)), B.model: Member("b")}
    monkeypatch.setattr(model_mod, "client_for",
                        lambda role="chat", *, provider=None, model="", **_kw: members[model])
    monkeypatch.setattr(executors, "ingest_quietly", lambda *a, **k: None)
    route = Route(adapter="provider:custom", ns="work", caps=Caps(), model=A.model,
                  chain=(A.name, B.name))
    sink = SqliteEventSink(db)
    sink.start_run("t-wait", "hi", "work", "", route.adapter, route.caps, 0, model=A.model)
    heard: list[tuple] = []
    status, output, _ = asyncio.run(executors.execute_provider(
        Task(prompt="hi", ns="work"), route, Context(trace_id="t-wait"), sink,
        conn=db, on_wait=lambda *wait: heard.append(wait)))
    assert status == "ok" and output == "gpt-oss-120b answering"
    assert [(model, seconds) for model, seconds, _until in heard] == [("gpt-oss-120b", 0.0)]
    rows = db.execute("SELECT kind, timings FROM events WHERE trace_id = 't-wait' "
                      "ORDER BY id").fetchall()
    assert [r["kind"] for r in rows][:1] == ["model_call"], "a wait that worked is not a skip"
    assert _waits(rows[0]["timings"]) == {
        "attempts": [{"status": 429, "waited_s": 0.0, "by": "chain"}]}


# ------------------------------------------------- restored: the time pool and the per-attempt cap


def test_the_pool_bounds_how_long_an_all_silent_chain_waits(db, monkeypatch):
    """One shared first-token pool bounds the whole fallthrough."""
    _tiny_pool(monkeypatch, pool=0.3, first=0.2, floor=0.02)
    now = fake_clock(monkeypatch)
    head, second = FakeSilent(now), FakeSilent(now)
    with pytest.raises(ModelUnavailable) as caught:
        ask(chain(db, (A, head), (B, second)))
    assert head.seen == [0.2] and second.seen == [pytest.approx(0.1)]
    assert now[0] == pytest.approx(0.3), f"the chain spent {now[0]:.2f}s — the pool did not bind it"
    assert caught.value.human == "Every model is busy right now."
    assert str(caught.value).startswith("no model in the chain answered — ")


def test_when_the_pool_falls_under_the_floor_untried_members_get_one_skip_each(
        db, monkeypatch):
    """Under the floor nobody else is asked; each untried member gets a skip saying why."""
    _tiny_pool(monkeypatch, pool=0.1, first=0.08, floor=0.05)
    head = FakeSilent(fake_clock(monkeypatch))
    second, third = Member("b"), Member("c")
    client = chain(db, (A, head), (B, second), (C, third))
    with pytest.raises(ModelUnavailable) as caught:
        ask(client)
    assert caught.value.human == "No model answered in time. Try again in a moment."
    assert "time budget ran out" in str(caught.value)
    assert second.seen == [] and third.seen == []
    skips = {s["member"]: s["reason"] for s in client.drain()}
    assert skips[B] == skips[C] == "the chain's time budget ran out"


def test_the_first_member_tried_is_capped_at_the_ordinary_first_token_deadline(
        db, monkeypatch):
    """The first member gets `min(CHAIN_FIRST_S, pool_left)`, never the whole pool."""
    _tiny_pool(monkeypatch, pool=100.0, first=0.05, floor=0.01)
    head = Recorder()
    ask(chain(db, (A, head)))
    assert head.seen == [0.05]


def test_a_later_member_may_get_more_than_the_ordinary_deadline_if_the_pool_still_has_it(
        db, monkeypatch):
    """A later member gets what is left of the pool, uncapped by `CHAIN_FIRST_S`."""
    _tiny_pool(monkeypatch, pool=10.0, first=0.02, floor=0.01)
    head, second = FakeSilent(fake_clock(monkeypatch)), Recorder()
    ask(chain(db, (A, head), (B, second)))
    assert head.seen == [0.02]
    assert second.seen and second.seen[0] > 0.02


def test_the_only_member_of_a_chain_is_asked_with_the_ordinary_deadline_not_a_third_of_the_pool(db, monkeypatch):
    """With nobody behind it, the only member gets the full first-token deadline."""
    _shipped_knobs(monkeypatch)
    only = Recorder()
    ask(chain(db, (A, only)))
    assert only.seen == [60.0]


def test_a_head_with_another_member_behind_it_keeps_the_cap_and_the_second_is_asked_when_it_stays_silent(db, monkeypatch):
    """A head with a neighbour gets a third of the pool, and so does the member asked after it."""
    _shipped_knobs(monkeypatch)
    head, second = FakeSilent(fake_clock(monkeypatch)), Recorder()
    ask(chain(db, (A, head), (B, second)))
    assert head.seen == [30.0] and second.seen == [30.0]


def test_a_member_that_says_nothing_for_the_ordinary_deadline_still_fails_the_turn_in_words(db, monkeypatch):
    """A lone silent member is waited on 60 s and then reported in a plain sentence."""
    _shipped_knobs(monkeypatch)
    now = fake_clock(monkeypatch)
    only = FakeSilent(now)
    with pytest.raises(ModelUnavailable) as caught:
        ask(chain(db, (A, only)))
    assert only.seen == [60.0] and now[0] == pytest.approx(60.0)
    assert caught.value.human == "This model took too long to answer. Try again."


def test_a_member_is_not_last_while_a_later_member_can_still_be_asked_and_is_when_the_rest_are_cooling_or_not_admitted(db, monkeypatch):
    """A head whose followers are cooling or not admitted is the last one and gets the full deadline."""
    _shipped_knobs(monkeypatch)
    only_one_left = Recorder()
    cooling = Member("b")
    chain_mod.mark_failed(db, B, reason="rate-limited", dead=False, retry_after_s=120.0, line="x")
    client = chain_mod.ChainClient([(A, only_one_left, None), (B, cooling, None), (C, None, "not admitted")], conn=db, fallback=True,
                                   sleep=lambda _s: None)
    ask(client)
    assert only_one_left.seen == [60.0]
    assert cooling.seen == []


def test_a_hung_member_hands_over_to_the_next_within_the_budget(db, monkeypatch):
    """The per-attempt cap ends a hung head so the next member answers inside the pool."""
    client, head, second, now = _cap_chain(db, monkeypatch, attempt=0.3)
    assert ask(client).text == f"{B.model} answering"
    assert head.seen == [pytest.approx(0.3)]
    assert second.seen and second.seen[0] == pytest.approx(0.3)
    assert now[0] == pytest.approx(0.3)


def test_a_pick_is_not_capped(db, monkeypatch):
    """The per-attempt cap applies to a chain, not to the owner's pick."""
    _tiny_pool(monkeypatch, pool=0.9, first=0.5, floor=0.05)
    monkeypatch.setenv("OPENASSIST_CHAIN_ATTEMPT_S", "0.1")
    pick = Recorder()
    ask(chain(db, (A, pick), fallback=False))
    assert pick.seen == [0.5]


@pytest.mark.parametrize("bad", ["0", "-3", "soon", "nan", "inf", "-inf"])
def test_a_bad_cap_refuses_naming_its_key(monkeypatch, bad):
    """A bad per-attempt cap refuses, naming its key."""
    monkeypatch.setenv("OPENASSIST_CHAIN_ATTEMPT_S", bad)
    with pytest.raises(attempt_mod.ChainConfigError, match="OPENASSIST_CHAIN_ATTEMPT_S"):
        attempt_mod.attempt_s()


# ------------------------------------------------- restored: a local model loading


def test_a_cold_local_pick_is_asked_with_the_load_deadline_and_says_it_is_loading(
        db, monkeypatch, cold):
    """A cold local pick is given the load deadline and the wait is said as loading."""
    monkeypatch.setenv("OPENASSIST_LOAD_FIRST_TOKEN_S", "240")
    heard = []
    local = Local("a")
    client = chain(db, (A, local), fallback=False, on_wait=lambda *w: heard.append(w))
    assert ask(client).text == "gpt-oss-120b answering"
    assert local.asked_with == [240.0]
    [(model, seconds, _until, reason)] = heard
    assert (model, seconds) == ("gpt-oss-120b", 240.0) and "loading" in reason
    assert not cold.loading()


def test_a_cold_local_head_of_a_fallback_chain_is_asked_with_the_load_deadline_and_says_it_is_loading(
        db, monkeypatch, cold):
    """A cold local head is not failed over at the chain's share while it loads."""
    monkeypatch.setenv("OPENASSIST_LOAD_FIRST_TOKEN_S", "240")
    heard = []
    local = Local("a")
    client = chain(db, (A, local), (B, Member("b")), fallback=True, on_wait=lambda *w: heard.append(w))
    assert ask(client).text == "gpt-oss-120b answering"
    assert local.asked_with == [240.0]
    [(_model, seconds, _until, reason)] = heard
    assert seconds == 240.0 and "loading" in reason


def test_a_cold_local_last_resort_says_it_is_loading_too_and_keeps_the_ordinary_deadline(db, cold):
    """Behind a failed member it keeps the ordinary deadline, and the notice promises only that."""
    heard = []
    late_local = Local("b")
    ask(chain(db, (A, Member("a", busy(502))), (B, late_local), fallback=True, on_wait=lambda *w: heard.append(w)))
    [(model, seconds, _until, reason)] = heard
    assert model == B.model and "is loading" in reason
    assert [seconds] == late_local.asked_with, "the notice promised a wait the member was not given"
    assert not cold.loading()


def test_only_a_chains_head_gets_the_load_deadline_a_later_or_remote_member_keeps_the_ordinary_one(db, cold):
    """A later local member or a remote one never gets the load deadline."""
    ordinary = min(60.0, chain_mod.runtime_mod.chain_pool_s() / 3)
    remote_head, late_local = Member("a", busy(502)), Local("b")
    ask(chain(db, (A, remote_head), (B, late_local), fallback=True))
    assert late_local.asked_with == [ordinary]
    assert cold.first_token(C, Member("c"), None, 60.0, head=True) == 60.0


def test_a_failed_load_is_not_left_marked_as_loading_and_the_pick_still_does_not_switch(
        db, cold):
    """A load that failed clears its loading mark."""
    local = Local("a", busy(502))
    with pytest.raises(ModelUnavailable):
        ask(chain(db, (A, local), (B, Member("b")), fallback=False))
    assert not cold.loading()


def test_a_local_model_nobody_else_is_asking_keeps_the_ordinary_deadline_once_warm(db, cold):
    """A warm local model is asked with the ordinary deadline, and an ended ask holds nothing."""
    local = Local("a")
    client = chain(db, (A, local))
    ask(client)
    ask(client)
    ask(client)
    ordinary = min(chain_mod.runtime_mod.chain_first_s(), chain_mod.runtime_mod.chain_pool_s())
    assert local.asked_with[1:] == [ordinary, ordinary]
    assert cold._ASKING == {}


def test_a_local_model_that_stalled_is_resident_and_is_not_announced_as_loading_when_asked_again(db, cold):
    """A model that stalled on a long read was resident: asked again, it is not said to be loading."""
    heard = []
    local = Local("a", busy(status=SLOW))
    client = chain(db, (A, local), fallback=False, on_wait=lambda *w: heard.append(w[3]))
    with pytest.raises(ModelUnavailable):
        ask(client)
    assert len(heard) == 1 and "is loading" in heard[0]
    heard.clear()
    ask(client)
    assert not any("is loading" in reason for reason in heard), heard


def test_a_cold_head_that_never_loaded_still_leaves_the_chain_its_pool_for_the_next_member(db, monkeypatch, cold):
    """The load deadline is not charged to the pool past the head's share; the next member is still asked."""
    now = fake_clock(monkeypatch)
    monkeypatch.setenv("OPENASSIST_LOAD_FIRST_TOKEN_S", "300")

    class SilentLocal(FakeSilent):
        on_machine = True
        name = "a"

    second = Recorder()
    client = chain_mod.ChainClient([(A, SilentLocal(now), None), (B, second, None)], conn=db, fallback=True,
                                   sleep=lambda _s: None)
    assert ask(client).text == "gemini-3.5-flash answering"
    assert now[0] == 300.0
    pool, share = chain_mod.runtime_mod.chain_pool_s(), attempt_mod.attempt_s()
    assert second.seen == [min(share, pool - share)]


# ------------------------------------------------- restored: what the owner reads


@pytest.mark.parametrize("tried, sentence", [
    ([(A, "slow", None)], "This model took too long to answer. Try again."),
    ([(A, "timed out", None), (B, "slow", None)], "Every model took too long to answer. Try again."),
    ([(A, "unreachable", None)], "This model could not be reached. Check that it is running."),
    ([(A, attempt_mod.ENDPOINT_DOWN, None)], "This model could not be reached. Check that it is running."),
    ([(A, "dead (404)", 1_000_000 + 3_600_000)], "This model is not available from its provider."),
    ([(A, "failing (502)", None), (B, "not admitted — a refusal", None)],
     "No model could answer just now."),
    ([(A, "failing (500)", None)], "This model could not answer just now."),
])
def test_the_sentence_names_what_the_owner_can_do_and_never_a_status_or_a_provider(tried, sentence):
    """Each failure class has its own sentence, with no status code or provider in it."""
    got, _detail = _say(*tried)
    assert got == sentence
    assert not re.search(r"\b(40\d|50\d)\b|custom|ollama", got)


def _proxy_down_502() -> ModelUnavailable:
    return ModelUnavailable("the call did not complete: the provider answered 502", status=502, by_hostd=True, before_send=True, proxy_down=True,
                            human="a did not answer: the vault's proxy is not answering, so no connection opened and nothing was sent")


def test_a_chain_whose_vault_proxy_is_down_blames_the_proxy_and_not_the_model(db):
    """The model was running; the vault's proxy was the part that failed. The line, and the account behind Why, say so."""
    with pytest.raises(ModelUnavailable) as caught:
        ask(chain(db, (A, Member("a", _proxy_down_502())), (B, Member("b", _proxy_down_502()))))
    said = caught.value
    assert said.proxy_down is True
    assert said.human.startswith("The vault's proxy is not answering, so no connection could be made and nothing was sent.")
    assert "./install.sh doctor" in said.human and "Check that it is running" not in said.human
    assert "the vault's proxy did not answer" in str(said), "the account behind Why says it too"
    assert "unreachable" in str(said), "and still names what happened to each member"


def test_a_proxy_that_failed_beside_a_member_that_was_sent_the_prompt_never_says_nothing_was_sent(db):
    """A sent request that failed, then a member the proxy did not take: "no connection opened and nothing was sent" is true of the second attempt alone."""
    sent_then_dropped = ModelUnavailable("the call did not complete: the connection closed", status=None, human="a did not answer: it could not be reached")
    client = chain(db, (A, Member("a", sent_then_dropped)), (B, Member("b", _proxy_down_502())))
    with pytest.raises(ModelUnavailable) as caught:
        ask(client)
    said = caught.value
    assert client.prompt_left() is True and said.before_send is False
    assert said.proxy_down is False, "the call did leave for the first member"
    for words in (said.human, str(said)):
        assert "nothing was sent" not in words and "no connection could be made" not in words
    assert "the vault's proxy did not answer for one attempt" in str(said), "and Why still says the proxy failed, of that attempt"
    assert not said.human.startswith("The vault's proxy is not answering")


def test_a_proxy_that_failed_for_every_member_still_says_nothing_was_sent(db):
    client = chain(db, (A, Member("a", _proxy_down_502())), (B, Member("b", _proxy_down_502())))
    with pytest.raises(ModelUnavailable) as caught:
        ask(client)
    assert client.prompt_left() is False and caught.value.before_send is True and caught.value.proxy_down is True
    assert "nothing was sent" in caught.value.human


def test_a_try_that_was_waited_out_and_sent_counts_as_the_prompt_leaving_though_the_retry_did_not(db):
    """A provider's 429 was sent; the try after the wait met a proxy that did not answer. The chain's whole call sent a request."""
    member = Member("a", busy(429, attempts=UNTRIED), _proxy_down_502())
    client = chain(db, (A, member), fallback=False)
    with pytest.raises(ModelUnavailable):
        ask(client)
    assert len(member.seen) == 2, "the member was asked again after the wait"
    assert client.prompt_left() is True


def test_an_unreachable_model_with_the_proxy_up_still_says_to_check_that_it_is_running(db):
    with pytest.raises(ModelUnavailable) as caught:
        ask(chain(db, (A, Member("a", _hostd_502()))))
    assert caught.value.proxy_down is False and "proxy" not in caught.value.human and "proxy" not in str(caught.value)


def test_a_chain_none_of_whose_members_can_be_reached_says_so_and_not_that_every_model_is_busy(db):
    """Every member unreachable reads as not reached, not as busy."""
    with pytest.raises(ModelUnavailable) as caught:
        ask(chain(db, (A, Member("a", _hostd_502())), (B, Member("b", _hostd_502()))))
    assert caught.value.human == "No model could be reached. Check that it is running."
    with pytest.raises(ModelUnavailable) as lone:
        ask(chain(db, (C, Member("c", _hostd_502()))))
    assert lone.value.human == "This model could not be reached. Check that it is running."


def test_when_every_member_behind_the_one_that_failed_is_too_small_the_turn_says_the_chat_is_too_long_and_suggests_compact(db, monkeypatch):
    """When only too-small members are left the sentence says the chat is too long."""
    _windows(monkeypatch, **{A.model: 200_000, B.model: 32_768})
    client = chain(db, (A, Member("a", busy(502))), (B, Member("b")))
    with pytest.raises(ModelUnavailable) as raised:
        client.chat(_chat_of(100_000), model="ignored", max_tokens=2_048)
    said = raised.value.human
    assert "/compact" in said and "too long" in said and "No model could answer just now" not in said


def test_a_member_too_small_is_a_hint_only_when_it_is_what_the_others_were_passed_over_for(db, monkeypatch):
    """`/compact` is suggested only when a member was passed over for size."""
    sentence, _detail = chain_mod.exhausted_say([(A, "failing (502)", None), (B, "slow", None)], now=1_000)
    assert "/compact" not in sentence
    sentence, _detail = chain_mod.exhausted_say([(A, "failing (502)", None), (B, chain_mod.TOO_SMALL + " (about 100,000 tokens against its 32,768)", None)], now=1_000)
    assert "/compact" in sentence and sentence.count(".") >= 2


def test_a_member_whose_window_nobody_knows_is_asked_as_before(db, monkeypatch):
    """An unknown window never blocks a member."""
    _windows(monkeypatch)
    head, second = Member("a", busy(502)), Member("b")
    assert chain(db, (A, head), (B, second)).chat(_chat_of(100_000), model="ignored", max_tokens=2_048).text == "gemini-3.5-flash answering"


def test_the_chain_status_says_who_would_answer_now(db):
    """A cooling member does not answer now; the next one does."""
    chain_mod.mark_failed(db, A, reason="rate-limited", dead=False, retry_after_s=300.0,
                          line="x")
    rows = chain_mod.status_of([A, B, C], db)
    assert [r["model"] for r in rows] == [A.name, B.name, C.name]
    assert [r["answers_now"] for r in rows] == [False, True, False]
    assert rows[0]["reason"] == "rate-limited" and rows[0]["unavailable_until_ms"]


def test_a_member_whose_last_try_failed_does_not_read_as_answering_when_its_wait_is_over(db):
    """After its cooldown a failed member is asked first again but not shown as answering."""
    chain_mod.mark_failed(db, A, reason="failing (502)", dead=False, retry_after_s=None, line="bad gateway", now=1_000)
    later = 1_000 + int(chain_mod.COOLDOWN_S * 1000) + 1
    rows = chain_mod.status_of([A, B, C], db, now=later)
    assert [r["available"] for r in rows] == [True, True, True]
    assert [r["answers_now"] for r in rows] == [False, True, False]
    assert rows[0]["last_failed"] == "failing (502)" and rows[1]["last_failed"] is None
    assert rows[0]["last_error"] == "bad gateway"


def test_a_member_that_answered_since_its_failure_reads_as_answering_again(db):
    """An answer after a failure clears the failure from the status."""
    chain_mod.mark_failed(db, A, reason="failing (502)", dead=False, retry_after_s=None, line="x", now=1_000)
    chain_mod.mark_ok(db, A, now=70_000)
    rows = chain_mod.status_of([A, B], db, now=71_000)
    assert [r["answers_now"] for r in rows] == [True, False]
    assert rows[0]["last_failed"] is None


def test_the_provider_that_failed_every_try_is_in_trouble_and_one_that_answered_since_is_not(db):
    """A provider is in trouble only while none of its models has answered since."""
    chain_mod.mark_failed(db, A, reason="failing (502)", dead=False, retry_after_s=None, line="bad gateway", now=1_000)
    chain_mod.mark_failed(db, B, reason="failing (502)", dead=False, retry_after_s=None, line="bad gateway", now=1_000)
    seen = chain_mod.health(db)
    assert chain_mod.provider_trouble(seen, "custom") == {"reason": "failing (502)", "said": "bad gateway"}
    chain_mod.mark_ok(db, B, now=2_000)
    assert chain_mod.provider_trouble(chain_mod.health(db), "custom") is None
    assert chain_mod.provider_trouble(seen, "other") is None


def test_a_model_no_role_asks_any_more_does_not_hold_its_provider_at_not_answering(db):
    """Only models a role still asks count toward a provider's trouble."""
    chain_mod.mark_failed(db, A, reason="failing (502)", dead=False, retry_after_s=None, line="bad gateway", now=1_000)
    seen = chain_mod.health(db)
    assert chain_mod.provider_trouble(seen, "custom", in_use={A.name}) == {"reason": "failing (502)", "said": "bad gateway"}
    assert chain_mod.provider_trouble(seen, "custom", in_use={B.name}) is None
    assert chain_mod.provider_trouble(seen, "custom", in_use=set()) is None


@pytest.mark.parametrize("reason", ["rate-limited", "dead (404)", "key refused", "no access (403)"])
def test_a_provider_is_not_in_trouble_for_a_busy_signal_or_a_fault_of_one_model_or_the_key(db, reason):
    """A rate limit, one model's 404 or 403, or a refused key is not provider trouble."""
    chain_mod.mark_failed(db, A, reason=reason, dead=False, retry_after_s=None, line="x", now=1_000)
    assert chain_mod.provider_trouble(chain_mod.health(db), "custom") is None


# ------------------------------------------------- restored: where the prompt went


def test_the_prompt_is_recorded_as_having_gone_to_every_member_it_was_sent_whatever_came_of_the_call(db):
    """A cloud member that failed was still sent the prompt."""
    cloud, here = Measured("a", False, busy(503)), Measured("b", True)
    client = chain(db, (A, cloud), (B, here))
    ask(client)
    assert client.reached_on_machine() is False
    assert client.answering_on_machine() is True
    assert [(s["member"], s["sent"]) for s in client.drain()] == [(A, True)]


def test_a_member_passed_over_unasked_was_sent_nothing(db):
    """A cooling member is passed over unasked, and the receipt says it was sent nothing."""
    chain_mod.mark_failed(db, A, reason="rate-limited", dead=False, retry_after_s=120.0, line="x")
    cloud, here = Measured("a", False), Measured("b", True)
    client = chain(db, (A, cloud), (B, here))
    ask(client)
    assert cloud.seen == []
    assert client.reached_on_machine() is True
    assert [(s["member"], s["sent"]) for s in client.drain()] == [(A, False)]


def test_a_member_asked_again_after_a_waited_out_rate_limit_is_one_member_sent_the_prompt(db):
    """A member retried after a wait is one member sent the prompt, not another."""
    client = chain(db, (A, Measured("a", True, busy(429, wait=30.0))), (B, Measured("b", False)))
    assert ask(client).text == "gpt-oss-120b answering"
    assert client._asked == [A]
    assert client.reached_on_machine() is True


# ------------------------------------------------- restored: refused keys


def test_the_next_call_skips_a_refused_provider_without_asking_and_the_status_says_so(db):
    """After a refused key, the next call asks none of that provider's models and the status shows it."""
    ask(chain(db, (AX, Member("ax", busy(401))), (AY, Member("ay")), (BZ, Member("bz"))))
    head, rest, other = Member("ax"), Member("ay"), Member("bz")
    assert ask(chain(db, (AX, head), (AY, rest), (BZ, other))).text == "z answering"
    assert head.seen == [] and rest.seen == []
    rows = chain_mod.status_of([AX, AY, BZ], db)
    assert [(r["model"], r["available"], r["reason"], r["answers_now"]) for r in rows] == [
        (AX.name, False, "key refused", False), (AY.name, False, "key refused", False), (BZ.name, True, None, True)]


def test_a_replaced_key_lifts_the_refusal_and_an_answer_does_too(db):
    """Replacing the key, or any model of the provider answering, clears the refusal."""
    ask(chain(db, (AX, Member("ax", busy(401))), (AY, Member("ay")), (BZ, Member("bz"))))
    refusal_mod.clear(db, "alpha")
    head = Member("ax")
    assert ask(chain(db, (AX, head), (BZ, Member("bz")))).text == "x answering" and len(head.seen) == 1
    assert all(r["reason"] is None for r in chain_mod.health(db).values())

    ask(chain(db, (AX, Member("ax", busy(401))), (AY, Member("ay")), (BZ, Member("bz"))))
    chain_mod.mark_ok(db, AY)
    assert chain_mod.health(db)[AX.name]["reason"] is None


def test_a_refused_provider_is_asked_again_when_the_wait_is_over_and_a_key_that_works_now_clears_it(db):
    """After the reprobe wait the provider is asked again; a refusal then marks a fresh wait."""
    ask(chain(db, (AX, Member("ax", busy(401))), (BZ, Member("bz"))))
    later = chain_mod.now_ms() + int(refusal_mod.REPROBE_S * 1000) + 1
    head = Member("ax")
    client = chain(db, (AX, head), (BZ, Member("bz")), clock=lambda: later)
    assert ask(client).text == "x answering" and len(head.seen) == 1
    assert chain_mod.health(db)[AX.name]["reason"] is None
    again = chain(db, (AX, Member("ax", busy(401))), (BZ, Member("bz")), clock=lambda: later + 10)
    ask(again)
    assert chain_mod.health(db)[AX.name]["unavailable_until_ms"] > later


def test_a_pick_hostd_refused_marks_nothing_either(db):
    """hostd's own 401 on a pick writes no mark against the provider."""
    with pytest.raises(ModelUnavailable):
        ask(chain(db, (AX, Member("ax", hostd_refused(401))), fallback=False))
    assert chain_mod.health(db) == {}


def test_what_the_provider_says_in_a_stream_error_is_still_read_for_one_model(db):
    """A one-model 403 inside a stream error marks only that model."""
    said = "the provider did not answer: " + VERIFY_ORG
    ask(chain(db, (AX, Member("ax", around("o3", said))), (AY, Member("ay"))))
    assert chain_mod.health(db)[AX.name]["reason"] == "no access (403)"
    assert chain_mod.health(db).get(AY.name, {}).get("reason") is None


def test_a_model_id_in_our_own_words_does_not_make_a_stream_errors_generic_refusal_the_models(db):
    """A model id in our own wrapper text does not turn a key refusal into one model's."""
    said = "the provider did not answer: PERMISSION_DENIED, request refused"
    ask(chain(db, (AX, Member("ax", around("my-model", said))), (BZ, Member("bz"))))
    assert chain_mod.health(db)[AX.name]["reason"] == "key refused"


WITH_A_PATH = {
    "docs-link": '{"type": "error", "error": {"type": "permission_error", "message": "Request not allowed. See https://docs.example.com/docs/models for help."}}',
    "resource-path": '[{"error": {"code": 403, "message": "Caller lacks access to /v1beta/models/example-pro", "status": "PERMISSION_DENIED"}}]',
    "resource-name": '[{"error": {"code": 403, "message": "Denied for models/example-pro:generateContent", "status": "PERMISSION_DENIED"}}]',
    "hyphenated-id": '{"type": "error", "error": {"type": "permission_error", "message": "Request not allowed for my-model."}}',
}


@pytest.mark.parametrize("body", WITH_A_PATH.values(), ids=WITH_A_PATH)
def test_a_link_or_path_that_contains_the_word_model_does_not_make_a_generic_refusal_the_models(body):
    """`model` inside a link, path or id does not make a generic refusal one model's."""
    assert chain_mod.classify(403, WRAPPED + body) == ("key refused", True, False)


def test_a_model_that_is_only_named_in_the_call_does_not_make_a_generic_refusal_the_models():
    """Only the provider's body is read: our wrapper naming the model does not count."""
    said = "the call to alpha/the-model did not complete: the provider answered 403: " + KEY_LEVEL["bare-code"]
    assert chain_mod.classify(403, said)[0] == "key refused"


def test_the_word_model_on_its_own_still_makes_a_generic_refusal_the_models():
    """The word `model` alone in the body still makes it that model's refusal."""
    said = '{"type": "error", "error": {"type": "permission_error", "message": "Not allowed to call this model."}}'
    assert chain_mod.classify(403, WRAPPED + said) == ("no access (403)", True, True)

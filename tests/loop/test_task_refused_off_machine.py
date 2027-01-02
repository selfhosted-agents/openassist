"""A task held to this machine (its `allow_cloud` is off, the default) whose model is not on it is refused with the way out, not the endpoint it answered at."""

from __future__ import annotations

import asyncio

from core.agent.loop import executors
from core.db.events import SqliteEventSink
from core.inference import model as model_mod
from core.jobs.scheduler import outcomes
from core.runs import refusal as refusal_mod
from core.security.admission import TASK_NOT_LOCAL, NotAdmitted, NotOnThisMachine
from core.types import Caps, Context, Route, Task

GATE = "this route is pinned to this machine and 'custom' answers at http://host.example/v1, which is not, so it was refused."


def _run(db, monkeypatch, refusal: Exception, *, unattended: bool):
    def client_for(*_a, **_k):
        raise refusal

    monkeypatch.setattr(model_mod, "client_for", client_for)
    route = Route(adapter="provider:custom", ns="memory", caps=Caps(), model="m", chain=("custom/m",), local_only=True)
    return asyncio.run(executors.execute_provider(Task(prompt="hi", ns="memory"), route, Context(trace_id="t-task"), SqliteEventSink(db), conn=db, unattended=unattended))


def test_a_task_refused_off_this_machine_is_told_how_to_fix_it(db, monkeypatch):
    status, said, _ = _run(db, monkeypatch, NotOnThisMachine(GATE), unattended=True)
    assert status == "refused" and said == TASK_NOT_LOCAL
    assert said == "This task may only use a model on this machine. Pick one for it in Tasks, or let it use cloud models."


def test_it_leaves_its_own_code_for_tasks_and_today_to_say_all_of_it(db, monkeypatch):
    """The words alone would be read as the first sentence; the refusal record is what gives the run its own code (`outcomes.code_of`)."""
    _run(db, monkeypatch, NotOnThisMachine(GATE), unattended=True)
    assert refusal_mod.read(db, "t-task") == {"reason": "not_on_this_machine"}
    assert outcomes.code_of("refused", TASK_NOT_LOCAL, refusal_mod.read(db, "t-task"), ran=True) == "not_on_this_machine"


def test_a_turn_someone_is_watching_leaves_no_such_record(db, monkeypatch):
    _run(db, monkeypatch, NotOnThisMachine(GATE), unattended=False)
    assert refusal_mod.read(db, "t-task") is None


def test_a_turn_someone_is_watching_keeps_the_gates_own_words(db, monkeypatch):
    assert _run(db, monkeypatch, NotOnThisMachine(GATE), unattended=False)[1] == GATE


def test_any_other_failure_of_a_task_keeps_its_own_words(db, monkeypatch):
    assert _run(db, monkeypatch, RuntimeError("boom"), unattended=True)[1] == "boom"


def test_a_gate_refusal_of_a_task_says_no_model_can_answer_and_keeps_the_gates_words_behind_it(db, monkeypatch):
    said = _run(db, monkeypatch, NotAdmitted("'openai' needs a key and none is enrolled."), unattended=True)[1]
    assert said.startswith("No model can answer yet") and said.endswith("m: 'openai' needs a key and none is enrolled.")

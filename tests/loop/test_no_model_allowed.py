"""A turn with no model the owner has allowed says so in plain words, with the gate's own account behind it, and leaves the fact the page links from."""

from __future__ import annotations

import asyncio

import pytest

from core.agent.loop import executors
from core.db.events import SqliteEventSink
from core.inference import model as model_mod
from core.runs import refusal as refusal_mod
from core.security.admission import NotAdmitted
from core.types import Caps, Context, Route, Task

NO_ENDPOINT = ("'custom' has no endpoint. The catalog row leaves `base_url` null on purpose — it comes from your own enrolment — "
               "so enrol one: that files an approval card showing the exact host, and nothing reaches it until somebody taps.")
NO_KEY = "'openai' needs a key and none is enrolled. Nothing is being guessed at: this gate reads whether a credential is PRESENT, never what it is."


def _run(db, monkeypatch, refusals: dict[str, Exception]):
    def client_for(_role, *, provider, **_k):
        raise refusals[provider]

    monkeypatch.setattr(model_mod, "client_for", client_for)
    chain = tuple(f"{slug}/m" for slug in refusals)
    route = Route(adapter=f"provider:{next(iter(refusals))}", ns="memory", caps=Caps(), model="m", chain=chain)
    return asyncio.run(executors.execute_provider(Task(prompt="hi", ns="memory"), route, Context(trace_id="t-chat"), SqliteEventSink(db), conn=db))


@pytest.mark.parametrize("refusals", [
    {"custom": NotAdmitted(NO_ENDPOINT)},
    {"custom": NotAdmitted(NO_ENDPOINT), "openai": NotAdmitted(NO_KEY)},
], ids=["one model", "a chain of two"])
def test_no_allowed_model_is_said_plainly_and_the_gates_account_follows_it(db, monkeypatch, refusals):
    status, said, _ = _run(db, monkeypatch, refusals)

    sentence, _, account = said.partition("\n\n")
    assert status == "refused"
    assert sentence == "No model can answer yet: none of the models you chose is allowed, so nothing was sent."
    assert "base_url" not in sentence and "admitted" not in sentence
    assert "base_url" in account, "what the gate said is kept, behind the page's Why"
    for refused in refusals.values():
        assert str(refused) in account, "each model's account is kept whole, the exact-host instructions included"


def test_it_leaves_the_fact_the_page_links_from(db, monkeypatch):
    _run(db, monkeypatch, {"custom": NotAdmitted(NO_ENDPOINT)})
    assert refusal_mod.read(db, "t-chat") == {"reason": "no_model_allowed"}


def test_a_failure_that_is_not_the_gates_refusal_is_not_called_that(db, monkeypatch):
    status, said, _ = _run(db, monkeypatch, {"custom": NotAdmitted(NO_ENDPOINT), "openai": RuntimeError("boom")})
    assert status == "refused" and not said.startswith("No model can answer yet")
    assert refusal_mod.read(db, "t-chat") is None

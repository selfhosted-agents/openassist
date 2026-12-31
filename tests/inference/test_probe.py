"""`providers test` is `ProviderClient.chat` on the turn path, with the smallest question that still has an answer."""

from __future__ import annotations

import json

import pytest

from core.clients import hostd as hostd_client
from core.inference import model as model_mod
from core.inference import probe
from core.inference.model import ModelUnavailable
from core.security import admission, hoststore
from hostd.routes.forward import how_priced
from tests.provider_replies import openai_completion, refusal


@pytest.fixture(autouse=True)
def held(tmp_path, monkeypatch):
    """A data root of its own, and a custodian that says a key is held for every row that wants one."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(model_mod, "_enrolled_through_credentials", lambda slug: (True, ""))


LOCAL = "/v1/openai/ollama-local/chat/completions"
PRICED = "claude-sonnet-5"


def test_the_probe_is_the_one_shared_question_and_budget_through_the_turn_path(fake_hostd):
    """The probe asks the shared question under the shared cap, with the capability."""
    fake_hostd.on(LOCAL, openai_completion("ok", model="qwen3.8", prompt=12, out=3))
    answer = probe.probe("ollama-local", "qwen3.8", contained=True)
    (sent,) = fake_hostd.sent(LOCAL)
    body = json.loads(sent.content)
    assert body["messages"] == hostd_client.PROBE_MESSAGES
    assert body["max_tokens"] == hostd_client.PROBE_MAX_TOKENS == 256
    assert sent.headers["authorization"] == f"Bearer {fake_hostd.capability}"
    assert answer == {"model": "qwen3.8", "wire": "openai-compat", "tokens_in": 12, "tokens_out": 3,
                      "latency_ms": answer["latency_ms"], "text": "ok", "priced": "on-machine"}


def test_a_rate_limit_is_reported_and_not_waited_out(fake_hostd):
    """A probe's 429 is reported at once with its wait, not slept."""
    fake_hostd.on(LOCAL, refusal(429, {"error": {"message": "slow down"}}, **{"retry-after": "12"}),
                  openai_completion("ok"))
    with pytest.raises(ModelUnavailable) as caught:
        probe.probe("ollama-local", "qwen3.8", contained=True)
    assert (caught.value.status, caught.value.retry_after_s) == (429, 12.0)
    assert fake_hostd.slept == [] and len(fake_hostd.sent(LOCAL)) == 1


def test_the_word_for_what_it_cost_is_the_gates_own_for_each_kind_of_endpoint(fake_hostd):
    free = "https://api.freellm.example/v1"
    hoststore.grant("custom", free, approval_id=1, by="test", free=True)
    fake_hostd.on(LOCAL, openai_completion("ok", model="qwen3.8"))
    fake_hostd.on("/v1/openai/custom/chat/completions", openai_completion("ok", model="anything"))
    fake_hostd.on("/v1/openai/openai/chat/completions", openai_completion("ok", model=PRICED))

    seen = {
        ("ollama-local", "http://127.0.0.1:11434/v1"): probe.probe("ollama-local", "qwen3.8", contained=True),
        ("custom", free): probe.probe("custom", "a-model-nobody-priced"),
        ("openai", "https://api.openai.com/v1"): probe.probe("openai", PRICED, budget_remaining_usd=10.0),
    }
    assert {key: answer["priced"] for key, answer in seen.items()} == {
        key: how_priced(*key) for key in seen} == {
        ("ollama-local", "http://127.0.0.1:11434/v1"): "on-machine",
        ("custom", free): "declared-free",
        ("openai", "https://api.openai.com/v1"): "book"}


@pytest.mark.parametrize("slug,model,kwargs,said", [
    ("openai", PRICED, {}, "was not established"),                        # a metered call with no budget established
    ("openai", PRICED, {"contained": True, "budget_remaining_usd": 10.0}, "pinned to this machine"),
    ("openai", "some-model-nobody-priced", {"budget_remaining_usd": 10.0}, "has no price for"),
    ("custom", "m", {}, "has no endpoint"),
])
def test_a_call_the_gate_refuses_sends_nothing_and_says_why(fake_hostd, slug, model, kwargs, said):
    with pytest.raises(admission.NotAdmitted) as caught:
        probe.probe(slug, model, **kwargs)
    assert said in str(caught.value)
    assert fake_hostd.requests == []


def test_a_provider_that_answers_an_error_is_a_model_unavailable_naming_its_status(fake_hostd):
    fake_hostd.on(LOCAL, refusal(404, {"error": {"message": "model 'nope' not found"}}))

    with pytest.raises(ModelUnavailable) as caught:
        probe.probe("ollama-local", "nope", contained=True)

    assert caught.value.status == 404 and "404" in str(caught.value)


def test_the_tool_test_offers_one_tool_that_does_nothing_and_reads_only_whether_a_call_came_back(fake_hostd):
    """A call in the answer is a model that can use tools; words are one that cannot. The tool is offered, never run."""
    fake_hostd.on(LOCAL, openai_completion("", calls=[("c1", "make_file", {"path": "hello.txt", "content": "hello"})]), openai_completion("Let me proceed with that."))
    assert probe.takes_tools("ollama-local", "qwen3.8", contained=True) is True
    assert probe.takes_tools("ollama-local", "qwen3.8", contained=True) is False
    first, second = (json.loads(sent.content) for sent in fake_hostd.sent(LOCAL))
    assert first["tools"] == second["tools"] == [probe.NOOP_TOOL] and first["messages"] == probe.TOOL_MESSAGES
    assert first["max_tokens"] == probe.TOOL_MAX_TOKENS > hostd_client.PROBE_MAX_TOKENS


def test_a_server_that_turns_the_tools_field_down_says_the_model_cannot_and_any_other_failure_says_nothing(fake_hostd):
    fake_hostd.on(LOCAL, refusal(400, {"error": {"message": "registry.ollama.ai/library/gemma2:2b does not support tools"}}),
                  refusal(429, {"error": {"message": "slow down"}}))
    assert probe.takes_tools("ollama-local", "gemma2:2b", contained=True) is False
    assert probe.takes_tools("ollama-local", "gemma2:2b", contained=True) is None


def test_the_tool_test_the_gate_refuses_sends_nothing_and_says_nothing_about_the_model(fake_hostd):
    with pytest.raises(admission.NotAdmitted):                      # the route reads it as None
        probe.takes_tools("openai", PRICED, budget_remaining_usd=10.0, contained=True)
    assert fake_hostd.requests == []


def test_an_unrelated_400_a_cut_off_answer_or_a_call_to_a_tool_never_offered_says_nothing_about_the_model(fake_hostd):
    fake_hostd.on(LOCAL, refusal(400, {"error": {"message": "max_tokens is too large for this model"}}),
                  refusal(422, {"error": {"message": "invalid request"}}),
                  openai_completion("Let me think about where", finish="length"),
                  openai_completion("", calls=[("c1", "write_file", {"path": "hello.txt"})]))
    assert [probe.takes_tools("ollama-local", "qwen3.8", contained=True) for _ in range(4)] == [None, None, None, None]

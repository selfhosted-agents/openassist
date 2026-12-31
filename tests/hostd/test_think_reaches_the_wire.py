"""`think=False` reaches the provider: the request each vendor receives, recorded.

`ModelClient.chat(think=...)` was accepted and dropped, so `metered.THINKING` and every
`think=False` call site were no-ops: a caller that turned thinking off to save tokens still
paid for it on a provider that thinks by default. These tests drive the whole path with only the
network replaced — `ProviderClient.chat` -> the provider SDK -> hostd's real forward route ->
a provider stub that records the body it was sent — so a field dropped at ANY hop shows up as
the stub's body not changing.

The stub records bodies and nothing more: what a vendor does with the field is the vendor's
docs, cited in `contracts/providers.schema.json` (`thinkControl`); this file pins that the field is
sent, to whom, and that it is NOT sent to a row with no control.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import httpx2
import pytest
from fastapi.testclient import TestClient

from core.clients import hostd as hostd_client
from core.inference import model as model_mod
from core.inference import sdk
from core.security import admission, hoststore, metered, vault
from hostd import server
from hostd.routes import forward
from tests.provider_replies import anthropic_stream, openai_completion, openai_stream
from tests.security.test_provider_wire import KEY, TURNS

TOKEN = "think-test-token-not-a-real-secret"
PRICED = "claude-sonnet-5"
LOCAL = "http://127.0.0.1:1234/v1"


class Provider:
    """The network, as hostd's forward routes see it: every request recorded, answered in its dialect."""

    def __init__(self) -> None:
        self.sent: list[SimpleNamespace] = []

    def forwarded(self, request: httpx.Request) -> httpx.Response:
        """What the provider SDK sent, answered in its dialect."""
        body = json.loads(request.content)
        self.sent.append(SimpleNamespace(url=str(request.url), body=body))
        if request.url.path.endswith("/v1/messages"):
            relayed = anthropic_stream("hi")
        else:
            relayed = (openai_stream if body.get("stream") else openai_completion)("hi", reservation=None)
        # A `stream=`, not `content=`: a response built from content is already read and cannot be relayed.
        return httpx.Response(relayed.status_code, headers=dict(relayed.headers),
                              stream=httpx.ByteStream(relayed.content))

    @property
    def body(self) -> dict:
        assert len(self.sent) == 1, f"expected one request, saw {len(self.sent)}"
        return self.sent[0].body


@pytest.fixture
def stack(tmp_path, monkeypatch):
    """A real hostd app behind `ProviderClient` (its SDK road), a key enrolled for every keyed row, and the provider stub
    in place of the network."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("OPENASSIST_VAULT_PASSPHRASE", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    app = TestClient(server.create_app(token=TOKEN), raise_server_exceptions=False)
    for slug in ("openai", "anthropic", "custom"):
        vault.LocalEncryptedStore().put("providers", slug, {"key": KEY})
    monkeypatch.setenv("OPENASSIST_METERED_BUDGET_USD_PER_DAY", "100")
    hoststore.grant("custom", LOCAL, approval_id=None, by="test")
    provider = Provider()
    monkeypatch.setattr(forward, "_client", lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(provider.forwarded), timeout=httpx.Timeout(5.0)))

    def into_hostd(request: httpx2.Request) -> httpx2.Response:
        """The SDK's road to hostd, ended at the in-process app: its answer, headers and all."""
        answer = app.request(request.method, request.url.raw_path.decode(), content=request.content,
                             headers=dict(request.headers))
        headers = {k: v for k, v in answer.headers.items()
                   if k.lower() not in ("content-length", "content-encoding", "transfer-encoding")}
        return httpx2.Response(answer.status_code, headers=headers, content=answer.content)

    monkeypatch.setattr(sdk, "_transport", lambda: httpx2.MockTransport(into_hostd))
    monkeypatch.setattr(hostd_client, "_token", lambda: TOKEN)

    return SimpleNamespace(app=app, provider=provider)


def client_for(slug: str) -> model_mod.ProviderClient:
    if slug == "ollama-local":
        return model_mod.ProviderClient(slug, local_only=True)
    if slug == "custom":
        return model_mod.ProviderClient(slug, base_url=LOCAL, local_only=False)
    return model_mod.ProviderClient(slug, local_only=False, metered=True,
                                    budget_remaining_usd=10.0)


def sent_body(stack, slug: str, model: str, **chat) -> dict:
    """What the provider received for one `ProviderClient.chat`, after the stub is emptied."""
    stack.provider.sent.clear()
    client_for(slug).chat(TURNS, model=model, max_tokens=64, **chat)
    return stack.provider.body


# What each row's control looks like on the wire. The three rows that have one, and the model
# ids are the ones the vendors' docs name; `custom` has none.
OFF = [
    pytest.param("ollama-local", "qwen3:8b", {"reasoning_effort": "none"}, id="ollama"),
    pytest.param("openai", PRICED, {"reasoning_effort": "none"}, id="openai"),
    pytest.param("anthropic", "claude-haiku-4-5", {"thinking": {"type": "disabled"}},
                 id="anthropic-disable"),
    pytest.param("anthropic", "claude-sonnet-5-5", {"thinking": {"type": "between_tools"}},
                 id="anthropic-between-tools"),
    pytest.param("anthropic", "claude-opus-5-5", {"output_config": {"effort": "low"}},
                 id="anthropic-always-thinks"),
    pytest.param("custom", "whatever", {"reasoning_effort": "none"}, id="custom"),
]


@pytest.mark.parametrize("slug, model, control", OFF)
def test_think_false_puts_the_providers_own_off_switch_on_the_wire(stack, slug, model, control):
    asked = sent_body(stack, slug, model, think=False)
    unasked = sent_body(stack, slug, model)

    for field, value in control.items():
        assert asked.get(field) == value, (
            f"think=False did not reach {slug}/{model}: the provider was sent {sorted(asked)}")
        assert field not in unasked, "the field is sent only when thinking was turned off"
    assert {k: v for k, v in asked.items() if k not in control} == unasked, (
        "think=False changes the control and nothing else in the request")


@pytest.mark.parametrize("slug, model, control", OFF)
@pytest.mark.parametrize("think", [None, True])
def test_think_none_and_true_send_nothing(stack, slug, model, control, think):
    """`None` is the model's own default and `True` is not forced on: every provider here that
    thinks does so by default, and forcing it on 400s a model that cannot (Ollama's own
    non-thinking models, Anthropic's `budget_tokens`)."""
    plain = sent_body(stack, slug, model)
    assert sent_body(stack, slug, model, think=think) == plain
    assert not set(control) & set(plain)


def test_the_custom_row_sends_none_for_a_reader_call_and_low_for_chat(stack):
    """`custom` and `freellmapi` speak the OpenAI-compatible `reasoning_effort`: the reader's job says none, the chat role's auto low."""
    stack.provider.sent.clear()
    metered.metered_chat(client_for("custom"), TURNS, purpose="reader", model="whatever", max_tokens=64)
    assert stack.provider.body["reasoning_effort"] == "none"
    chat = client_for("custom")
    chat.pick = "chat:auto"
    stack.provider.sent.clear()
    result = chat.chat(TURNS, model="whatever", max_tokens=64)
    assert stack.provider.body["reasoning_effort"] == "low"
    assert result.timings["effort"] == {"asked": "low", "sent": "low"}


def test_a_caller_supplied_base_url_has_no_path_to_a_request(stack):
    """The SDK's `base_url` is hostd's route; where the call goes is the endpoint hostd admits for the slug, which for
    `custom` is the one enrolled. A `base_url` handed to the client reaches neither hostd nor the provider."""
    stack.provider.sent.clear()
    model_mod.ProviderClient("custom", base_url="http://elsewhere.invalid/v1", local_only=False).chat(
        TURNS, model="whatever", max_tokens=64)
    assert [sent.url for sent in stack.provider.sent] == [f"{LOCAL}/chat/completions"]


def test_every_catalog_row_decides_whether_it_has_a_control():
    """The absence `metered.THINKING` was written to end, one table over: a row that says
    nothing is a row where `think=False` silently does nothing."""
    for row in admission.catalog():
        assert "think_control" in row, f"{row['slug']} does not say whether it has a control"


# ----------------------------------------------- metered.THINKING's callers reach the wire


@pytest.mark.parametrize("purpose", sorted(metered.THINKING))
def test_a_purposes_thinking_budget_reaches_the_provider(stack, purpose):
    """`metered_chat` fills in `think` from the table when the call site said nothing. For the
    local row that is `reasoning_effort: none` for exactly the purposes the table sets False."""
    stack.provider.sent.clear()
    metered.metered_chat(client_for("ollama-local"), TURNS, purpose=purpose,
                         model="qwen3:8b", max_tokens=64)
    if metered.THINKING[purpose] is False:
        assert stack.provider.body["reasoning_effort"] == "none", purpose
    else:
        assert "reasoning_effort" not in stack.provider.body, (
            f"{purpose} leaves thinking to the model, so nothing is sent")


def test_the_critic_turns_thinking_off_at_the_wire(stack, db):
    """A real call site, not the seam: the critic passes `think=False` by hand for a reason it
    measured (a 160-token verdict from a thinking model comes back empty)."""
    from core.security import critic

    stack.provider.sent.clear()
    critic.review({"tool": "Bash", "input_digest": "rm -rf ~/scratch", "reason": "irreversible"},
                  task="tidy", client=client_for("ollama-local"), model="qwen3:8b", conn=db)
    assert stack.provider.body["reasoning_effort"] == "none"


# --------------------------------------------- the shipped rules, model by model


DISABLED = {"thinking": {"type": "disabled"}}
LOW_EFFORT = {"output_config": {"effort": "low"}}
NONE = {"reasoning_effort": "none"}


@pytest.mark.parametrize("slug, model, sends", [
    ("ollama-local", "qwen3:8b", NONE),
    ("ollama-local", "gpt-oss:20b", NONE),
    ("openai", "gpt-5.1", NONE),
    ("openai", "gpt-4o", None),
    ("openai", "gpt-4.1-mini", None),
    ("openai", "gpt-3.5-turbo", None),
    ("openai", "chatgpt-4o-latest", None),
    ("anthropic", "claude-haiku-4-5", DISABLED),
    ("anthropic", "claude-haiku-5-5", DISABLED),
    ("anthropic", "claude-sonnet-4-6", DISABLED),
    ("anthropic", "claude-sonnet-5", DISABLED),
    ("anthropic", "claude-opus-4-8", DISABLED),
    ("anthropic", "claude-sonnet-5-5", {"thinking": {"type": "between_tools"}}),
    ("anthropic", "claude-opus-5", LOW_EFFORT),
    ("anthropic", "claude-opus-5-5", LOW_EFFORT),
    ("anthropic", "claude-fable-5", LOW_EFFORT),
    ("anthropic", "claude-fable-5-1", LOW_EFFORT),
    ("anthropic", "claude-mythos-5-1", LOW_EFFORT),
    ("anthropic", "claude-mythos-preview", LOW_EFFORT),
    ("anthropic", "anthropic.claude-opus-5-5", LOW_EFFORT),
    ("custom", "whatever", NONE),
    ("freellmapi", "whatever", NONE),
])
def test_the_shipped_rules_say_what_each_model_is_sent(slug, model, sends):
    """Opus 5 is on the low-effort side deliberately: `disabled` is accepted there, but with
    tools on the request (the loop's re-ask) Anthropic documents tool calls coming back as
    plain text. A prefixed id (Bedrock's `anthropic.claude-...`) is found anywhere in the id."""
    assert admission.think_off(admission.provider(slug), model) == sends


@pytest.mark.parametrize("slug, model, sends", [
    ("ollama-local", "qwen3:8b", {"reasoning_effort": "medium"}),
    ("openai", "gpt-5.1", {"reasoning_effort": "medium"}),
    ("openai", "gpt-4o", None),
    ("custom", "whatever", {"reasoning_effort": "medium"}),
    ("freellmapi", "whatever", {"reasoning_effort": "medium"}),
    ("anthropic", "claude-opus-5-5", {"output_config": {"effort": "medium"}}),
    ("anthropic", "claude-sonnet-5-5", {"output_config": {"effort": "medium"}}),
    ("anthropic", "claude-haiku-5-5", {"output_config": {"effort": "medium"}}),
    ("anthropic", "claude-fable-5-2", {"output_config": {"effort": "medium"}}),
    ("anthropic", "claude-opus-4-6", {"output_config": {"effort": "medium"}}),
    ("anthropic", "claude-haiku-4-5", None),
    ("anthropic", "claude-sonnet-4-5", None),
])
def test_a_level_is_sent_as_each_row_maps_it(slug, model, sends):
    """Anthropic's `output_config.effort` only where the model takes it; a `budget_tokens`-only model is unmapped, since that mode refuses the `temperature` these calls send."""
    assert admission.think_sent(admission.provider(slug), model, "medium") == sends
    assert admission.think_sent(admission.provider(slug), model, None) is None

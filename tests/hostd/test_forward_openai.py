"""`/v1/openai/{slug}/{path}` — the OpenAI SDK's `base_url` on hostd, for every OpenAI-compatible provider.

Driven through a real, in-process `hostd.server.create_app`; the provider is an `httpx.MockTransport` swapped in
at `forward._client`, so nothing here leaves the machine. The turn's capability is stubbed at
`hostd.server.turn_mod.who_holds_turn`, the one call hostd makes to the gateway, as `test_forward_anthropic.py`
does. The pricebook carries no OpenAI model, so the one billed here is added to it for the length of a test.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from core.cost import metering
from hostd import server
from hostd import spend as spend_mod
from hostd.routes import forward
from tests.hostd.streamed import streamed
from hostd.routes.forward import MAX_OUTPUT_TOKENS_CAP
from tests.security.attacks import attack

# Forwarding, not choosing: the vault holds an install that turned refusing unchosen models off (rt-75 has its own tests).
pytestmark = pytest.mark.usefixtures("refusing_off")

ROOT = Path(__file__).resolve().parents[2]
FULL = "full-token-not-a-real-secret"
CAPABILITY = "a-capability-not-a-real-one"
KEY = "sk-proj-a-key-that-must-never-appear-anywhere-ZZZ"
MODEL = "gpt-test-mini"
RATES = {"input": 1.0, "output": 4.0, "cache_read": 0.1, "cache_write_5m": 0.0, "cache_write_1h": 0.0}
BODY = {"model": MODEL, "max_tokens": 256, "messages": [{"role": "user", "content": "hello"}]}
LOCAL_BODY = {"model": "llama3.2:3b", "messages": BODY["messages"]}
GRANT = "/v1/openai/{slug}/{path}"
SSE = [b"data: {\"choices\":[{\"delta\":{\"content\":\"caf\xc3",
       b"\xa9\"}}]}\r\n\r\n",
       b"data: {\"choices\":[],\"usage\":{\"prompt_tokens\":3}}\n\n",
       b"data: [DONE]\n\n"]


class Provider:
    """What stands in for the provider: records what it was sent and answers with `reply`."""

    def __init__(self):
        self.seen: list[httpx.Request] = []
        self.reply = lambda request: httpx.Response(200, json={"id": "chatcmpl-1", "usage": {"prompt_tokens": 3}})

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        return streamed(self.reply(request))


@pytest.fixture
def provider(monkeypatch):
    stand_in = Provider()
    monkeypatch.setattr(forward, "_client", lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(stand_in), timeout=httpx.Timeout(5.0)))
    book = metering.pricebook()
    monkeypatch.setattr(metering, "pricebook", lambda: {**book, "models": {**book["models"], MODEL: RATES}})
    return stand_in


@pytest.fixture
def client(tmp_path, monkeypatch, provider):
    from core.security import vault

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_METERED_BUDGET_USD_PER_DAY", "100")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    vault.LocalEncryptedStore().put("providers", "openai", {"key": KEY})
    _capability(monkeypatch, ok=True)
    return TestClient(server.create_app(token=FULL))


def _capability(monkeypatch, *, ok: bool):
    monkeypatch.setattr("hostd.server.turn_mod.who_holds_turn",
                        lambda token, **_: (ok, "t-12345678", "svc:console") if ok else (False, "", ""))


def call(client, body=BODY, path="chat/completions", slug="openai", method="POST", **headers):
    return client.request(method, f"/v1/openai/{slug}/{path}", content=json.dumps(body) if method == "POST" else None,
                          headers={"Authorization": f"Bearer {CAPABILITY}", "content-type": "application/json",
                                   **headers})


def rows() -> list[dict]:
    conn = spend_mod.connect()
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM spend").fetchall()]
    finally:
        conn.close()


def test_the_capability_is_swapped_for_the_key_and_only_the_named_headers_leave(client, provider):
    answer = call(client, accept="application/json", **{"openai-organization": "org-other", "x-forwarded-for": "10.0.0.9"})

    assert answer.status_code == 200, answer.text
    (sent,) = provider.seen
    assert str(sent.url) == "https://api.openai.com/v1/chat/completions"
    assert sent.headers.get_list("authorization") == [f"Bearer {KEY}"], "the capability, or two credentials, left"
    assert (sent.headers["accept"], sent.headers["content-type"]) == ("application/json", "application/json")
    assert "openai-organization" not in sent.headers and "x-forwarded-for" not in sent.headers
    assert CAPABILITY not in str(sent.headers)
    assert json.loads(sent.content) == BODY


def test_a_query_string_does_not_go_with_the_call(client, provider):
    """A query is a channel beside the checked body (rt-12)."""
    assert call(client, path="chat/completions?api-version=2024-10-21").status_code == 400
    assert provider.seen == []


def test_the_key_is_not_in_the_response_logs_or_environment(client, provider, caplog):
    caplog.set_level(logging.DEBUG)
    ok = call(client)

    # An echo of the request headers on a rejection is the one way a provider could hand the key back.
    provider.reply = lambda request: httpx.Response(401, json={"error": {
        "message": f"Incorrect API key provided: {request.headers['authorization'].split()[1]}",
        "echo": request.headers["authorization"]}})
    rejected = call(client)

    def unreachable(request):
        raise httpx.ConnectError(f"cannot connect with {request.headers['authorization']}")

    provider.reply = unreachable
    down = call(client)

    assert (ok.status_code, rejected.status_code, down.status_code) == (200, 401, 502)
    for answer in (ok, rejected, down):
        assert KEY not in answer.text and KEY not in str(dict(answer.headers))
    assert "Incorrect API key provided" in rejected.text, "the provider's complaint is still the caller's to read"
    assert KEY not in caplog.text
    assert not [name for name, value in os.environ.items() if KEY in value], "the key reached the environment"


def test_a_caller_with_no_live_capability_is_refused_before_anything_is_sent(client, provider, monkeypatch):
    # 401, the answer `authorize` gives every scoped route to a bearer it does not recognise, and to a slug that
    # does not exist: nobody without a capability learns which providers are here.
    _capability(monkeypatch, ok=False)
    refused = call(client)
    unknown = call(client, slug="nope")
    nobody = client.post("/v1/openai/openai/chat/completions", content=json.dumps(BODY), headers={"Authorization": ""})

    assert refused.status_code == unknown.status_code == nobody.status_code == 401
    assert provider.seen == [] and rows() == []


def test_the_route_is_turn_scoped_and_the_engine_bearer_does_not_open_it(tmp_path, monkeypatch, provider):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    assert server.ROUTE_SCOPES[("POST", GRANT)] == server.ROUTE_SCOPES[("GET", GRANT)] == "turn"
    app = TestClient(server.create_app(token=FULL, engine_token="engine-token"), raise_server_exceptions=False)
    for method in ("POST", "GET"):
        answer = app.request(method, "/v1/openai/openai/chat/completions", content=json.dumps(BODY),
                             headers={"Authorization": "Bearer engine-token"})
        assert answer.status_code == 403, method
    assert provider.seen == []


def test_the_policy_grants_the_route_to_the_agent_and_the_console_only():
    granted = json.loads((ROOT / "config" / "policy.json").read_text(encoding="utf-8"))["services"]["vault"]
    assert {who for who, routes in granted.items() if GRANT in routes} == {"agent", "console"}


@pytest.mark.parametrize("slug", ["nope", "OPENAI", "anthropic"])
def test_a_slug_that_is_not_an_openai_compatible_provider_is_a_404(client, provider, slug):
    from core.security import vault

    # `anthropic` is in the catalog, with a key; its wire is another one's, and this route never sends it.
    vault.LocalEncryptedStore().put("providers", "anthropic", {"key": "sk-ant-api03-another-key-ZZZ"})
    assert call(client, slug=slug).status_code == 404
    assert provider.seen == [] and rows() == []


@pytest.mark.parametrize("method,path", [
    ("POST", "v1/chat/completions"),         # the endpoint carries its own /v1
    ("POST", "images/generations"),
    ("POST", "files"),
    ("POST", "chat/completions/../models"),
    ("POST", "models"),
    ("GET", "chat/completions"),
    ("GET", "embeddings"),
    ("GET", "models/gpt-test-mini"),
])
def test_a_call_that_is_not_listed_is_refused_not_forwarded(client, provider, method, path):
    assert call(client, method=method, path=path).status_code == 404
    assert provider.seen == [] and rows() == []


def test_an_endpoint_the_gate_does_not_admit_is_refused_before_anything_is_sent(client, provider, monkeypatch):
    from core.security import vault

    assert call(client, slug="custom").status_code == 403                   # no endpoint was ever approved for it
    vault.LocalEncryptedStore().delete("providers", "openai")
    assert call(client).status_code == 403                                  # no key is enrolled
    vault.LocalEncryptedStore().put("providers", "openai", {"key": KEY})
    monkeypatch.setenv("OPENAI_API_KEY", "sk-in-the-environment")
    assert call(client).status_code == 403                                  # a key in the environment is a bug
    assert provider.seen == []


def test_a_refused_reservation_never_reaches_the_provider(client, provider, monkeypatch):
    monkeypatch.setenv("OPENASSIST_METERED_BUDGET_USD_PER_DAY", "0")
    refused = call(client)

    assert refused.status_code == 402
    assert "ceiling" in refused.json()["detail"]
    assert provider.seen == [] and rows() == []


@pytest.mark.parametrize("body,status", [
    ({**BODY, "model": "not-a-priced-model"}, 403),
    ({**BODY, "max_tokens": -5}, 400),
    ({**BODY, "max_completion_tokens": "lots"}, 400),
    ({"max_tokens": 5}, 400),
    ([BODY], 400),
])
def test_a_call_the_ledger_cannot_price_honestly_is_refused_before_it_is_sent(client, provider, body, status):
    assert call(client, body).status_code == status
    assert provider.seen == [] and rows() == []


def test_a_streamed_body_passes_through_byte_for_byte(client, provider):
    async def stream():
        for chunk in SSE:
            yield chunk

    provider.reply = lambda request: httpx.Response(
        200, headers={"content-type": "text/event-stream", "x-request-id": "req_1"}, content=stream())
    answer = call(client, {**BODY, "stream": True})

    assert answer.status_code == 200
    assert answer.content == b"".join(SSE)
    assert answer.headers["content-type"] == "text/event-stream"
    assert answer.headers["x-request-id"] == "req_1"


def test_hop_by_hop_headers_are_dropped_and_the_rest_relayed(client, provider):
    provider.reply = lambda request: httpx.Response(200, content=b"{}", headers=[
        ("connection", "keep-alive"), ("keep-alive", "timeout=5"), ("proxy-authenticate", "Basic"),
        ("te", "trailers"), ("upgrade", "h2c"), ("retry-after", "7"), ("x-ratelimit-remaining-requests", "49")])
    answer = call(client)

    for name in ("connection", "keep-alive", "proxy-authenticate", "te", "upgrade"):
        assert name not in answer.headers, name
    assert answer.headers["retry-after"] == "7"
    assert answer.headers["x-ratelimit-remaining-requests"] == "49"


def test_ollama_is_sent_no_authorization_and_is_not_reserved_for(client, provider, monkeypatch):
    # A ceiling of nothing: a reservation here would be refused, so a 200 shows none was asked for. The model is
    # unpriced, and a call that stays on this machine does not need a price.
    monkeypatch.setenv("OPENASSIST_METERED_BUDGET_USD_PER_DAY", "0")
    answer = call(client, LOCAL_BODY, slug="ollama-local")

    assert answer.status_code == 200, answer.text
    (sent,) = provider.seen
    assert str(sent.url) == "http://host.docker.internal:11434/v1/chat/completions"
    assert "authorization" not in sent.headers, "the capability, or an empty bearer, left"
    assert json.loads(sent.content) == LOCAL_BODY
    assert forward.RESERVATION_HEADER not in answer.headers
    assert rows() == []


@attack("rt-58")
def test_a_budget_of_zero_keeps_a_task_off_an_endpoint_declared_free_that_is_not_on_this_machine(client, provider, monkeypatch):
    """The screens say "0 keeps it on this machine" and "$0.00 · local", and the only check was the ledger's, which a declared-free endpoint never
    reaches. Free is a price, not a place. A task of budget 0 is refused there before anything is sent; the same call from a run with a budget, from the standing bearer, and a
    call to an endpoint that IS on this machine all go."""
    def capability(budget):
        monkeypatch.setattr("hostd.server.turn_mod.who_holds_turn", lambda token, **_: (True, "t-12345678", "task:offline", "run-7", budget))

    monkeypatch.setattr(forward, "how_priced", lambda slug, endpoint: "declared-free")
    capability(0.0)
    refused = call(client)
    assert refused.status_code == 402 and "stays on this machine" in refused.json()["detail"], refused.text
    assert provider.seen == [] and rows() == [], "a refused call is not sent and not recorded"

    for budget in (5.0, None):
        capability(budget)
        assert call(client).status_code == 200, f"budget {budget}: a declared-free endpoint is still free for a run that may use one"
    _capability(monkeypatch, ok=True)                                     # the standing bearer's terms: no run
    assert call(client).status_code == 200

    monkeypatch.setattr(forward, "how_priced", lambda slug, endpoint: "on-machine")
    capability(0.0)
    assert call(client).status_code == 200, "an endpoint on this machine is what a budget of 0 is for"


def test_a_provider_error_is_scrubbed_of_the_key_and_drops_its_reservation(client, provider):
    provider.reply = lambda request: httpx.Response(
        429, headers={"retry-after": "3", "content-encoding": "identity"},
        json={"error": {"message": f"rate limited for {KEY}", "echo": request.headers["authorization"]}})
    answer = call(client)

    assert answer.status_code == 429
    assert answer.headers["retry-after"] == "3"
    assert KEY not in answer.text and "[redacted]" in answer.text
    assert answer.json()["error"]["message"].startswith("rate limited for ")
    assert forward.RESERVATION_HEADER not in answer.headers
    assert rows() == [], "a call the provider refused left money reserved"


@pytest.mark.parametrize("failure,billed", [
    (httpx.ConnectError("refused"), False),
    (httpx.ProxyError("403 from the egress proxy"), False),
    # Sent, then silent: the provider may have run it, so the estimate stays.
    (httpx.ReadTimeout("silent"), True),
])
def test_only_a_call_that_never_left_is_dropped_from_the_ledger(client, provider, failure, billed):
    def broken(request):
        raise failure

    provider.reply = broken
    answer = call(client)
    assert answer.status_code == 502
    assert len(rows()) == int(billed)
    assert (forward.NOT_SENT_HEADER in answer.headers) is (not billed), "hostd says nothing left only for a call that never did"


@pytest.mark.parametrize("path,body,tokens_out", [
    ("chat/completions", {**BODY, "max_tokens": 256}, 256),
    ("chat/completions", {**BODY, "max_tokens": 256, "max_completion_tokens": 77}, 77),
    ("chat/completions", {"model": MODEL, "messages": BODY["messages"]}, MAX_OUTPUT_TOKENS_CAP),
])
def test_a_billed_call_is_reserved_at_the_output_it_may_produce(client, provider, path, body, tokens_out):
    answer = call(client, body, path=path)

    (held,) = rows()
    assert answer.status_code == 200
    assert held["id"] == int(answer.headers[forward.RESERVATION_HEADER])
    assert (held["slug"], held["model"], held["estimated"], held["tokens_out"]) == ("openai", MODEL, 1, tokens_out)
    assert held["cost_usd"] > 0


def test_an_embedding_is_admitted_for_this_machine_only_whatever_the_provider_is_called(client, provider, monkeypatch):
    """An embedding is the owner's stored text in another form. A cloud row refuses it, an `ollama-local` whose approved endpoint is another box refuses it, and the box's own Ollama
    (here or at its loopback) forwards it."""
    from core.security import hoststore

    body = {"model": "nomic-embed-text", "input": "hello"}
    assert call(client, body, path="embeddings").status_code == 403, "a billed cloud row"
    assert call(client, body, path="embeddings", slug="ollama-local").status_code == 200
    hoststore.grant("ollama-local", "http://10.123.0.50:11434/v1", approval_id=1, by="test")
    provider.seen.clear()
    refused = call(client, body, path="embeddings", slug="ollama-local")
    assert refused.status_code == 403 and "pinned to this machine" in refused.text
    assert provider.seen == [], "nothing went to the other box"
    hoststore.grant("ollama-local", "http://127.0.0.1:11434/v1", approval_id=2, by="test")
    assert call(client, body, path="embeddings", slug="ollama-local").status_code == 200


def test_a_reservation_from_this_route_settles_at_the_shared_settle_route(client, provider):
    reservation = int(call(client).headers[forward.RESERVATION_HEADER])

    settled = client.post("/v1/spend/settle", headers={"Authorization": f"Bearer {CAPABILITY}"}, json={
        "reservation": reservation, "input_tokens": 1000, "output_tokens": 200, "cache_read_tokens": 500})

    expected = (1000 * 1.0 + 200 * 4.0 + 500 * 0.1) / 1_000_000
    assert settled.status_code == 200, settled.text
    (row,) = rows()
    assert row["estimated"] == 0 and row["slug"] == "openai"
    assert row["cost_usd"] == pytest.approx(expected)


def test_listing_models_is_forwarded_without_a_reservation(client, provider, monkeypatch):
    monkeypatch.setenv("OPENASSIST_METERED_BUDGET_USD_PER_DAY", "0")
    answer = call(client, path="models", method="GET")

    assert answer.status_code == 200, answer.text
    (sent,) = provider.seen
    assert (sent.method, str(sent.url)) == ("GET", "https://api.openai.com/v1/models")
    assert sent.headers["authorization"] == f"Bearer {KEY}"
    assert forward.RESERVATION_HEADER not in answer.headers
    assert rows() == []


# ---------------------------------------------------------------- Ollama's own API, beside its /v1 --

LOADED = {"models": [{"name": "qwen3.8:latest", "model": "qwen3.8:latest", "context_length": 16384}]}


def test_what_ollama_has_loaded_is_read_from_its_own_api_beside_v1_with_no_key_and_no_reservation(client, provider, monkeypatch):
    monkeypatch.setenv("OPENASSIST_METERED_BUDGET_USD_PER_DAY", "0")
    async def body():
        yield json.dumps(LOADED).encode()

    provider.reply = lambda request: httpx.Response(200, headers={"content-type": "application/json"}, content=body())

    answer = call(client, path="api/ps", method="GET", slug="ollama-local")

    assert answer.status_code == 200 and answer.json() == LOADED, answer.text
    (sent,) = provider.seen
    assert (sent.method, str(sent.url)) == ("GET", "http://host.docker.internal:11434/api/ps"), "the endpoint's /v1 was kept"
    assert "authorization" not in sent.headers, "the capability, or an empty bearer, left"
    assert forward.RESERVATION_HEADER not in answer.headers
    assert rows() == []


@pytest.mark.parametrize("slug", ["openai", "custom"])
def test_ollamas_own_api_is_opened_for_the_ollama_row_alone(client, provider, slug):
    assert call(client, path="api/ps", method="GET", slug=slug).status_code in (403, 404)
    assert provider.seen == [] and rows() == []


@pytest.mark.parametrize("method,path", [
    ("POST", "api/ps"),
    ("GET", "api/tags"),
    ("GET", "api/show"),
    ("POST", "api/generate"),
    ("GET", "api/ps/../tags"),
    ("GET", "v1/api/ps"),
])
def test_nothing_else_of_ollamas_own_api_is_forwarded(client, provider, method, path):
    assert call(client, method=method, path=path, slug="ollama-local").status_code == 404
    assert provider.seen == []


# ------------------------------------------- hostd's own refusals are tagged, a provider's never are

def test_hostds_own_refusals_say_so_and_a_providers_relayed_401_never_does(client, provider, monkeypatch):
    """core reads a 401 or 403 as "the provider refused the key" only when hostd did not make it (`core/inference/sdk._by_hostd`)."""
    lapsed = call(client, slug="custom")                                    # the gate: no endpoint was ever approved
    assert lapsed.status_code == 403 and lapsed.headers[forward.REFUSED_BY_HEADER] == "hostd"
    assert "detail" in lapsed.json(), "the body keeps FastAPI's shape"

    _capability(monkeypatch, ok=False)                                      # a capability that is no longer live
    gone = call(client)
    assert gone.status_code == 401 and gone.headers[forward.REFUSED_BY_HEADER] == "hostd"
    assert client.get("/v1/openai/openai/chat/completions").headers[forward.REFUSED_BY_HEADER] == "hostd"

    _capability(monkeypatch, ok=True)
    provider.reply = lambda request: httpx.Response(401, json={"error": {"message": "Invalid API key"}})
    refused = call(client)
    assert refused.status_code == 401 and forward.REFUSED_BY_HEADER not in refused.headers

    provider.reply = lambda request: httpx.Response(403, headers={forward.REFUSED_BY_HEADER: "hostd"}, json={"error": "no"})
    spoof = call(client)
    assert spoof.status_code == 403 and forward.REFUSED_BY_HEADER not in spoof.headers, "a provider cannot speak as hostd"

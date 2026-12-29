"""`/v1/anthropic/{path}` and `POST /v1/spend/settle` — the Anthropic SDK's `base_url` on hostd.

Driven through a real, in-process `hostd.server.create_app`; the provider is an `httpx.MockTransport`
swapped in at `forward._client`, so nothing here leaves the machine. The turn's capability is stubbed at
`hostd.server.turn_mod.who_holds_turn`, the one call hostd makes to the gateway
(`tests/hostd/test_hostd_scopes.py` does the same).
"""

from __future__ import annotations

import hashlib
import json
import logging

import httpx
import pytest
from fastapi.testclient import TestClient

from core.cost.metering import estimate_cost
from hostd import server
from hostd import spend as spend_mod
from hostd.routes import forward
from tests.hostd.streamed import streamed

# Forwarding, not choosing: the vault holds an install that turned refusing unchosen models off (rt-75 has its own tests).
pytestmark = pytest.mark.usefixtures("refusing_off")

FULL = "full-token-not-a-real-secret"
CAPABILITY = "a-capability-not-a-real-one"
OTHER = "another-turns-capability-not-a-real-one"
KEY = "sk-ant-api03-a-key-that-must-never-appear-anywhere-ZZZ"
MODEL = "claude-sonnet-5-5"
BODY = {"model": MODEL, "max_tokens": 256, "messages": [{"role": "user", "content": "hello"}]}
SSE = [b"event: message_start\r\ndata: {\"type\":\"message_start\"}\r\n\r\n",
       b"event: content_block_delta\ndata: {\"delta\":{\"text\":\"caf\xc3",
       b"\xa9\"}}\n\n",
       b"event: message_stop\ndata: {}\n\n"]


class Provider:
    """What stands in for api.anthropic.com: records what it was sent and answers with `reply`."""

    def __init__(self):
        self.seen: list[httpx.Request] = []
        self.reply = lambda request: httpx.Response(200, json={"id": "msg_1", "usage": {"input_tokens": 3}})

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        return streamed(self.reply(request))


@pytest.fixture
def provider(monkeypatch):
    stand_in = Provider()
    monkeypatch.setattr(forward, "_client", lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(stand_in), timeout=httpx.Timeout(5.0)))
    return stand_in


@pytest.fixture
def client(tmp_path, monkeypatch, provider):
    from core.security import vault

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    vault.LocalEncryptedStore().put("providers", "anthropic", {"key": KEY})
    _capability(monkeypatch, ok=True)
    return TestClient(server.create_app(token=FULL))


def _capability(monkeypatch, *, ok: bool):
    monkeypatch.setattr("hostd.server.turn_mod.who_holds_turn",
                        lambda token, **_: (ok, "t-12345678", "svc:console") if ok else (False, "", ""))


def call(client, body=BODY, path="v1/messages", method="POST", **headers):
    return client.request(method, f"/v1/anthropic/{path}", content=json.dumps(body) if method == "POST" else None,
                          headers={"Authorization": f"Bearer {CAPABILITY}", "content-type": "application/json",
                                   "anthropic-version": "2023-06-01", **headers})


def rows() -> list[dict]:
    conn = spend_mod.connect()
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM spend").fetchall()]
    finally:
        conn.close()


def test_the_capability_is_swapped_for_the_key_and_only_the_named_headers_leave(client, provider):
    answer = call(client, **{"anthropic-beta": "tools-2024-04-04", "x-api-key": "the-callers-own-key",
                             "x-forwarded-for": "10.0.0.9"})

    assert answer.status_code == 200, answer.text
    (sent,) = provider.seen
    assert str(sent.url) == "https://api.anthropic.com/v1/messages"
    assert sent.headers["x-api-key"] == KEY
    assert sent.headers["anthropic-version"] == "2023-06-01"
    assert "anthropic-beta" not in sent.headers, "a beta flag turns on provider-side tools (rt-12)"
    assert sent.headers["content-type"] == "application/json"
    assert "authorization" not in sent.headers, "the turn's capability was forwarded to the provider"
    assert "x-forwarded-for" not in sent.headers
    assert json.loads(sent.content) == BODY


def test_only_the_listings_limit_goes_with_a_call(client, provider):
    """A query is a channel beside the checked body (rt-12): a call carries none; the model listing carries its `limit`."""
    assert call(client, path="v1/messages?beta=true").status_code == 400
    call(client, path="v1/models?limit=100", method="GET")
    assert [str(r.url) for r in provider.seen] == ["https://api.anthropic.com/v1/models?limit=100"]


def test_the_key_is_not_in_the_response_or_any_log(client, provider, caplog):
    caplog.set_level(logging.DEBUG)
    provider.reply = lambda request: httpx.Response(200, json={"id": "msg_1"})
    ok = call(client)

    # An echo of the request headers on a rejection is the one way a provider could hand the key back.
    provider.reply = lambda request: httpx.Response(
        401, json={"error": {"message": f"invalid x-api-key {request.headers['x-api-key']}"}})
    rejected = call(client)

    def unreachable(request):
        raise httpx.ConnectError(f"cannot connect with {request.headers['x-api-key']}")

    provider.reply = unreachable
    down = call(client)

    assert (ok.status_code, rejected.status_code, down.status_code) == (200, 401, 502)
    for answer in (ok, rejected, down):
        assert KEY not in answer.text and KEY not in str(dict(answer.headers))
    assert "invalid x-api-key" in rejected.text, "the provider's complaint is still the caller's to read"
    assert KEY not in caplog.text


def test_a_caller_with_no_live_capability_is_refused_before_anything_is_sent(client, provider, monkeypatch):
    # 401, the answer `authorize` gives every scoped route to a bearer it does not recognise.
    _capability(monkeypatch, ok=False)
    refused = call(client)
    nobody = client.post("/v1/anthropic/v1/messages", content=json.dumps(BODY),
                         headers={"Authorization": ""})

    assert refused.status_code == nobody.status_code == 401
    assert provider.seen == [] and rows() == []


def test_the_route_is_turn_scoped_and_the_engine_bearer_does_not_open_it(tmp_path, monkeypatch, provider):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    assert server.ROUTE_SCOPES[("POST", "/v1/anthropic/{path}")] == "turn"
    assert server.ROUTE_SCOPES[("GET", "/v1/anthropic/{path}")] == "turn"
    assert server.ROUTE_SCOPES[("POST", "/v1/spend/settle")] == "turn"
    app = TestClient(server.create_app(token=FULL, engine_token="engine-token"), raise_server_exceptions=False)
    answer = app.post("/v1/anthropic/v1/messages", content=json.dumps(BODY),
                      headers={"Authorization": "Bearer engine-token"})
    assert answer.status_code == 403 and provider.seen == []


def test_a_refused_reservation_never_reaches_the_provider(client, provider, monkeypatch):
    monkeypatch.setenv("OPENASSIST_METERED_BUDGET_USD_PER_DAY", "0")
    refused = call(client)

    assert refused.status_code == 402
    assert "ceiling" in refused.json()["detail"]
    assert provider.seen == [] and rows() == []


@pytest.mark.parametrize("body,status", [
    ({**BODY, "model": "not-a-priced-model"}, 403),
    ({**BODY, "max_tokens": -5}, 400),
    ({**BODY, "max_tokens": "lots"}, 400),
    ({"max_tokens": 5}, 400),
])
def test_a_call_the_ledger_cannot_price_honestly_is_refused_before_it_is_sent(
        client, provider, body, status):
    assert call(client, body).status_code == status
    assert provider.seen == [] and rows() == []


def test_a_path_that_is_not_listed_is_refused_not_forwarded(client, provider):
    assert call(client, path="v1/organizations/api_keys").status_code == 404
    assert call(client, path="v1/messages/../organizations").status_code == 404
    assert provider.seen == []


def test_listing_models_is_forwarded_unbilled_and_the_method_is_part_of_the_path(client, provider):
    async def listing():
        yield json.dumps({"data": [{"id": MODEL}], "has_more": False}).encode()

    provider.reply = lambda request: httpx.Response(200, headers={"content-type": "application/json"}, content=listing())
    listed = call(client, path="v1/models?limit=100", method="GET")

    assert listed.status_code == 200, listed.text
    assert listed.json()["data"] == [{"id": MODEL}]
    (sent,) = provider.seen
    assert (sent.method, str(sent.url)) == ("GET", "https://api.anthropic.com/v1/models?limit=100")
    assert sent.headers["x-api-key"] == KEY and "authorization" not in sent.headers
    assert forward.RESERVATION_HEADER not in listed.headers and rows() == []

    # The other halves of the two lists: a read of the messages path, and a write to the models path.
    assert call(client, path="v1/messages", method="GET").status_code == 404
    assert call(client, {}, path="v1/models").status_code == 404
    assert len(provider.seen) == 1


def test_a_streamed_body_passes_through_unchanged(client, provider):
    async def stream():
        for chunk in SSE:
            yield chunk

    provider.reply = lambda request: httpx.Response(
        200, headers={"content-type": "text/event-stream", "request-id": "req_1"}, content=stream())
    answer = call(client, {**BODY, "stream": True})

    assert answer.status_code == 200
    assert answer.content == b"".join(SSE)
    assert answer.headers["content-type"] == "text/event-stream"
    assert answer.headers["request-id"] == "req_1"


def test_hop_by_hop_headers_are_dropped_and_the_rest_relayed(client, provider):
    provider.reply = lambda request: httpx.Response(200, content=b"{}", headers=[
        ("connection", "keep-alive"), ("keep-alive", "timeout=5"), ("proxy-authenticate", "Basic"),
        ("te", "trailers"), ("upgrade", "h2c"), ("retry-after", "7"),
        ("anthropic-ratelimit-requests-remaining", "49")])
    answer = call(client)

    for name in ("connection", "keep-alive", "proxy-authenticate", "te", "upgrade"):
        assert name not in answer.headers, name
    assert answer.headers["retry-after"] == "7"
    assert answer.headers["anthropic-ratelimit-requests-remaining"] == "49"


def test_a_provider_error_passes_through_and_is_not_billed(client, provider):
    provider.reply = lambda request: httpx.Response(
        429, headers={"retry-after": "3"}, json={"type": "error", "error": {"type": "rate_limit_error"}})
    answer = call(client)

    assert answer.status_code == 429
    assert answer.headers["retry-after"] == "3"
    assert answer.json()["error"]["type"] == "rate_limit_error"
    assert forward.RESERVATION_HEADER not in answer.headers
    assert rows() == [], "a call the provider refused left money reserved"


@pytest.mark.parametrize("failure,billed", [
    (httpx.ConnectError("refused"), False),
    (httpx.ConnectTimeout("slow"), False),
    (httpx.ProxyError("403 from the egress proxy"), False),
    # Sent, then silent: the provider may have run it, so the estimate stays.
    (httpx.ReadTimeout("silent"), True),
])
def test_only_a_call_that_never_left_is_dropped_from_the_ledger(client, provider, failure, billed):
    def broken(request):
        raise failure

    provider.reply = broken
    assert call(client).status_code == 502
    assert len(rows()) == int(billed)


def test_a_billed_call_carries_its_reservation_and_settling_updates_the_ledger(client, provider):
    answer = call(client)
    reservation = int(answer.headers[forward.RESERVATION_HEADER])

    (held,) = rows()
    assert held["id"] == reservation and held["estimated"] == 1 and held["model"] == MODEL
    assert held["cost_usd"] > 0

    settled = client.post("/v1/spend/settle", headers={"Authorization": f"Bearer {CAPABILITY}"}, json={
        "reservation": reservation, "input_tokens": 1000, "output_tokens": 200,
        "cache_read_tokens": 2000, "cache_write_tokens": 500})

    assert settled.status_code == 200, settled.text
    expected = (1000 * 2.0 + 200 * 10.0 + 2000 * 0.2 + 500 * 2.5) / 1_000_000
    (row,) = rows()
    assert row["estimated"] == 0
    assert (row["tokens_in"], row["tokens_out"], row["cached_in"]) == (1000, 200, 2000)
    assert row["cost_usd"] == pytest.approx(expected)
    assert settled.json() == {"reservation": reservation, "cost_usd": pytest.approx(expected)}
    assert expected < estimate_cost(MODEL, 1, 1) * 1e6, "control: the settled figure is not the estimate"


def test_a_settled_or_unknown_reservation_cannot_be_settled_again(client, provider):
    reservation = int(call(client).headers[forward.RESERVATION_HEADER])
    settle = lambda **usage: client.post(                                  # noqa: E731
        "/v1/spend/settle", headers={"Authorization": f"Bearer {CAPABILITY}"},
        json={"reservation": reservation, "output_tokens": 10, **usage})

    assert settle(input_tokens=10).status_code == 200
    before = rows()
    assert settle(input_tokens=0, output_tokens=0).status_code == 404
    assert client.post("/v1/spend/settle", headers={"Authorization": f"Bearer {CAPABILITY}"},
                       json={"reservation": 99999}).status_code == 404
    assert rows() == before, "a settled row was rewritten"


def _settle(client, reservation, bearer=CAPABILITY, **usage):
    return client.post("/v1/spend/settle", headers={"Authorization": f"Bearer {bearer}"},
                       json={"reservation": reservation, "output_tokens": 10, **usage})


def test_a_reservation_settles_only_for_the_capability_that_made_it(client, provider):
    mine = int(call(client).headers[forward.RESERVATION_HEADER])
    theirs = int(call(client, Authorization=f"Bearer {OTHER}").headers[forward.RESERVATION_HEADER])
    before = rows()

    # The same answer as a reservation that does not exist, so a probe learns nothing from the difference.
    foreign = [_settle(client, theirs), _settle(client, mine, OTHER), _settle(client, 99999)]

    assert [(a.status_code, a.json()) for a in foreign] == [
        (404, {"detail": f"no open reservation {n}."}) for n in (theirs, mine, 99999)]
    assert rows() == before, "a capability rewrote a reservation it did not make"
    assert _settle(client, mine).status_code == 200 and _settle(client, theirs, OTHER).status_code == 200
    assert {row["estimated"] for row in rows()} == {0}


def test_the_ledger_keeps_a_hash_of_the_holder_never_the_capability(client, provider):
    call(client)

    (held,) = rows()
    assert held["holder"] == hashlib.sha256(CAPABILITY.encode()).hexdigest()
    assert CAPABILITY not in json.dumps(held)


def test_two_settles_that_both_passed_the_check_close_the_row_once(client, provider, monkeypatch):
    reservation = int(call(client).headers[forward.RESERVATION_HEADER])
    # Two requests interleaving between the open check and the write both see an open row; this is that.
    monkeypatch.setattr(spend_mod, "open_model", lambda conn, row_id, holder: MODEL)

    assert _settle(client, reservation, input_tokens=10).status_code == 200
    (first,) = rows()
    assert _settle(client, reservation, input_tokens=0, output_tokens=0).status_code == 404
    assert rows() == [first], "the second settle overwrote the first"


@pytest.mark.parametrize("field", ["input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"])
def test_a_null_count_is_a_400_naming_the_field(client, provider, field):
    reservation = int(call(client).headers[forward.RESERVATION_HEADER])
    answer = _settle(client, reservation, **{field: None})

    assert answer.status_code == 400, answer.text
    assert repr(field) in answer.json()["detail"]
    assert [row["estimated"] for row in rows()] == [1]


@pytest.mark.parametrize("usage", [{}, {"reservation": "x"}, {"reservation": 1, "output_tokens": -1},
                                   {"reservation": 1, "input_tokens": 1.5}, {"reservation": True}])
def test_settle_refuses_what_is_not_a_usage_report(client, usage):
    answer = client.post("/v1/spend/settle", headers={"Authorization": f"Bearer {CAPABILITY}"}, json=usage)
    assert answer.status_code == 400, answer.text


def test_settle_needs_a_live_capability(client, monkeypatch):
    _capability(monkeypatch, ok=False)
    assert client.post("/v1/spend/settle", headers={"Authorization": f"Bearer {CAPABILITY}"},
                       json={"reservation": 1}).status_code == 401


def test_counting_tokens_is_forwarded_without_a_reservation(client, provider):
    answer = call(client, {"model": MODEL, "messages": BODY["messages"]}, path="v1/messages/count_tokens")

    assert answer.status_code == 200
    assert str(provider.seen[0].url) == "https://api.anthropic.com/v1/messages/count_tokens"
    assert forward.RESERVATION_HEADER not in answer.headers
    assert rows() == []


def test_the_real_client_reads_no_ambient_proxy_and_keeps_its_timeouts(monkeypatch):
    """The proxy the key may travel through is the declared one (`tests/deploy/test_smokescreen.py` drives it)."""
    monkeypatch.delenv(forward.PROXY_ENV, raising=False)
    for name in ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY"):
        monkeypatch.setenv(name, "http://127.0.0.1:3128")
    real = forward._client()

    assert real.timeout.connect == 10.0
    assert real.timeout.read == forward.READ_TIMEOUT_S
    assert not real._mounts, "an ambient proxy variable became a destination for the key"

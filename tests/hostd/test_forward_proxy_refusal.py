"""The vault's proxy refusing a model endpoint is told apart from a server that is down.

Smokescreen answers a CONNECT its list does not allow with `HTTP/1.1 407 Request Rejected by Proxy`; `_Tunnel._connect` raises `httpcore.ProxyError` on it, which
httpx hands up as `httpx.ProxyError`. hostd's 502 keeps its body, "<name> could not be reached." (the agent quotes it to the model), and adds `X-OA-Unreached`,
`proxy_refused <host>:<port>`, which carries the target and never the key, a header or the body of the call.
"""

from __future__ import annotations

import httpcore
import httpx
import pytest

from core.inference import proxy_refusal
from hostd.routes import forward
from tests.hostd.streamed import streamed
from tests.hostd.test_forward_record import BODY, CAPABILITY, KEY, _Wire, anthropic, client, provider  # noqa: F401  (fixtures)

# Forwarding, not choosing: the vault holds an install that turned refusing unchosen models off (rt-75 has its own tests).
pytestmark = pytest.mark.usefixtures("refusing_off")

REFUSED = b"HTTP/1.1 407 Request Rejected by Proxy\r\nX-Smokescreen-Error: host not allowed\r\n\r\n"
BAD_GATEWAY = b"HTTP/1.1 502 Bad Gateway\r\nX-Smokescreen-Error: could not resolve\r\n\r\n"


class _Proxy(httpx.AsyncBaseTransport):
    """The real CONNECT exchange against a scripted proxy, to the request's own host and port."""

    def __init__(self, says: bytes):
        self.says = says

    async def handle_async_request(self, request):
        try:
            await forward._Tunnel._connect(_Wire(self.says), f"{request.url.host}:{request.url.port or 443}", 5.0)
        except httpcore.ProxyError as exc:
            raise httpx.ProxyError(str(exc)) from exc
        return streamed(httpx.Response(200, json={"id": "msg_1"}))


def _serialized(answer: httpx.Response) -> str:
    return f"{answer.status_code}\n" + "\n".join(f"{k}: {v}" for k, v in answer.headers.items()) + "\n" + answer.text


def test_a_proxy_refusal_names_the_host_and_port_and_never_the_key_a_header_or_the_body(client, monkeypatch):
    monkeypatch.setattr(forward, "_client", lambda: httpx.AsyncClient(transport=_Proxy(REFUSED)))
    answer = anthropic(client)
    assert answer.status_code == 502 and answer.json() == {"detail": "Anthropic could not be reached."}
    assert answer.headers[proxy_refusal.HEADER] == "proxy_refused api.anthropic.com:443"
    assert proxy_refusal.parse(answer.headers[proxy_refusal.HEADER]) == {"host": "api.anthropic.com", "port": 443}
    whole = _serialized(answer)
    for secret in (KEY, CAPABILITY, "2023-06-01", BODY["messages"][0]["content"], "Smokescreen"):
        assert secret not in whole


def test_a_server_that_is_down_or_a_name_that_does_not_resolve_still_could_not_be_reached(client, provider, monkeypatch):
    monkeypatch.setattr(forward, "_client", lambda: httpx.AsyncClient(transport=_Proxy(BAD_GATEWAY)))
    answer = anthropic(client)
    assert answer.status_code == 502 and answer.json() == {"detail": "Anthropic could not be reached."}
    assert proxy_refusal.HEADER not in answer.headers

    def down(request):
        raise httpx.ConnectError("no route")
    provider.reply = down
    monkeypatch.setattr(forward, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(provider)))
    answer = anthropic(client)
    assert answer.status_code == 502 and proxy_refusal.HEADER not in answer.headers


def test_a_provider_cannot_speak_as_the_proxy(client, provider):
    provider.reply = lambda request: httpx.Response(502, headers={proxy_refusal.HEADER: "proxy_refused evil.example.com:443"}, json={})
    assert proxy_refusal.HEADER not in anthropic(client).headers


def _the_real_client(monkeypatch) -> None:
    """The fixture swaps `_client` for a mock provider; the real one (`forward._client`, the tunnel through `OPENASSIST_EGRESS_PROXY`) is what these tests are about."""
    monkeypatch.setattr(forward, "_client", lambda: httpx.AsyncClient(
        transport=forward._transport(), timeout=httpx.Timeout(forward.READ_TIMEOUT_S, connect=forward.CONNECT_TIMEOUT_S), trust_env=False))


def test_a_vault_proxy_that_does_not_answer_is_told_apart_from_a_model_that_is_down(client, monkeypatch):
    """The model may be running while the vault's proxy is not: hostd says which part did not take the connection, with no address, key or body in it."""
    import socket

    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        port = taken.getsockname()[1]
    monkeypatch.setenv(forward.PROXY_ENV, f"http://127.0.0.1:{port}")
    _the_real_client(monkeypatch)
    answer = anthropic(client)
    assert answer.status_code == 502 and answer.json() == {"detail": "Anthropic could not be reached."}
    assert answer.headers[proxy_refusal.DOWN_HEADER] == "1" and answer.headers[forward.NOT_SENT_HEADER] == "1"
    assert proxy_refusal.HEADER not in answer.headers, "a proxy that was never reached refused no host"
    whole = _serialized(answer)
    for secret in (KEY, CAPABILITY, str(port), BODY["messages"][0]["content"]):
        assert secret not in whole


def test_a_proxy_that_refused_a_host_or_a_server_that_is_down_does_not_say_the_proxy_is_down(client, provider, monkeypatch):
    monkeypatch.setattr(forward, "_client", lambda: httpx.AsyncClient(transport=_Proxy(REFUSED)))
    assert proxy_refusal.DOWN_HEADER not in anthropic(client).headers
    monkeypatch.setattr(forward, "_client", lambda: httpx.AsyncClient(transport=_Proxy(BAD_GATEWAY)))
    assert proxy_refusal.DOWN_HEADER not in anthropic(client).headers


def test_no_usable_proxy_is_the_proxy_failing_and_nothing_was_sent(client, monkeypatch):
    monkeypatch.setenv(forward.PROXY_ENV, "ftp://nowhere")
    _the_real_client(monkeypatch)
    answer = anthropic(client)
    assert answer.status_code == 502 and answer.headers[proxy_refusal.DOWN_HEADER] == "1" and answer.headers[forward.NOT_SENT_HEADER] == "1"


def test_a_provider_cannot_speak_as_the_proxy_being_down(client, provider):
    provider.reply = lambda request: httpx.Response(502, headers={proxy_refusal.DOWN_HEADER: "1"}, json={})
    assert proxy_refusal.DOWN_HEADER not in anthropic(client).headers

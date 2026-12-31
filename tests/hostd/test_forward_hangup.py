"""A caller that hangs up while hostd waits for the provider's first byte ends the call at once.

A model answered nothing until it had finished (a gateway holds its reply while tools are offered), and Stop on the agent's side closed its connection to hostd, but hostd was
inside `client.send` and only read the caller again when the provider answered: the call to the provider, and whatever the gateway ran for it, went on. The route now watches the
caller while it waits, cancels the call to the provider and closes its connection when the caller is gone, and records the end.

THE RESERVATION IS LEFT AT ITS ESTIMATE. The request had gone out, so the provider may bill it and nothing here knows what it did; the rule for a stream that was cut
(`hostd/restart.py`) holds for a call that was cut before it began: the estimate stays until a restart finds it never reached a provider, which a `pending` row does not say.
"""

from __future__ import annotations

import asyncio
import json
import time

import httpx
import pytest

from core.security import vault
from hostd import forwards, server
from hostd import spend as spend_mod
from hostd.routes import forward

# Forwarding, not choosing: the vault holds an install that turned refusing unchosen models off (rt-75 has its own tests).
pytestmark = pytest.mark.usefixtures("refusing_off")

FULL = "full-token-not-a-real-secret"
CAPABILITY = "a-capability-not-a-real-one"
KEY = "sk-ant-api03-a-key-that-must-never-appear-anywhere-ZZZ"
MODEL = "claude-sonnet-5-5"
BODY = {"model": MODEL, "max_tokens": 256, "messages": [{"role": "user", "content": "hello"}]}
SPAN = "0123456789abcdef0123456789abcdef"


class Stalled:
    """A provider that takes the request and answers nothing until it is cancelled, as a gateway that holds a reply does."""

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.cancelled = asyncio.Event()

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.started.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            self.cancelled.set()
            raise
        return httpx.Response(200, json={})


@pytest.fixture
def hostd(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(forwards, "_last_prune", 0.0)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    vault.LocalEncryptedStore().put("providers", "anthropic", {"key": KEY})
    monkeypatch.setattr("hostd.server.turn_mod.who_holds_turn", lambda token, **_: (True, "abcdefgh-the-trace", "svc:console"))
    monkeypatch.setenv("OPENASSIST_METERED_BUDGET_USD_PER_DAY", "100")
    return server.create_app(token=FULL)


def _scope() -> dict:
    return {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http", "path": "/v1/anthropic/v1/messages",
            "raw_path": b"/v1/anthropic/v1/messages", "query_string": b"", "root_path": "", "client": ("127.0.0.1", 50000), "server": ("hostd", 8787),
            "headers": [(b"host", b"hostd"), (b"authorization", f"Bearer {CAPABILITY}".encode()), (b"content-type", b"application/json"),
                        (b"anthropic-version", b"2023-06-01"), (forwards.SPAN_HEADER.lower().encode(), SPAN.encode())]}


async def _call_and_hang_up(app, provider: Stalled, *, after_start_s: float = 0.2) -> tuple[float, list[dict]]:
    """Send the request, wait until the provider has it, hang up, and wait for the route to end. Returns how long the route took after the hang-up, and what it sent."""
    body = json.dumps(BODY).encode()
    sent: list[dict] = []
    gone = asyncio.Event()
    delivered = False

    async def receive():
        nonlocal delivered
        if not delivered:
            delivered = True
            return {"type": "http.request", "body": body, "more_body": False}
        await gone.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    task = asyncio.ensure_future(app(_scope(), receive, send))
    await asyncio.wait_for(provider.started.wait(), 5)
    await asyncio.sleep(after_start_s)
    assert not task.done(), "the route answered before the provider did"
    hung_up = time.monotonic()
    gone.set()
    try:
        await asyncio.wait_for(task, 3)
    except asyncio.TimeoutError:
        task.cancel()
        pytest.fail("the route went on waiting for the provider after the caller hung up")
    return time.monotonic() - hung_up, sent


def _run(app, monkeypatch):
    provider = Stalled()
    result: dict = {}

    async def go():
        monkeypatch.setattr(forward, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(provider), timeout=httpx.Timeout(60.0)))
        result["took"], result["sent"] = await _call_and_hang_up(app, provider)
        result["cancelled"] = provider.cancelled.is_set()

    asyncio.run(go())
    return provider, result


def test_a_caller_that_hangs_up_before_the_providers_first_byte_cancels_the_call_to_the_provider(hostd, monkeypatch):
    _provider, result = _run(hostd, monkeypatch)
    assert result["cancelled"], "the call to the provider was left running, so whatever answers it went on working"
    assert result["took"] < 2.0


def test_the_forward_is_recorded_as_ended_and_the_reservation_keeps_its_estimate(hostd, monkeypatch):
    _run(hostd, monkeypatch)
    conn = forwards.connect()
    try:
        row = dict(conn.execute("SELECT * FROM forwards").fetchone())
    finally:
        conn.close()
    assert row["end_ms"] is not None, "the row of a call that was cut stayed open"
    assert row["status"] == forwards.PENDING, "no answer came, and the row says so rather than guess one"
    ledger = spend_mod.connect()
    try:
        held = [dict(r) for r in ledger.execute("SELECT * FROM spend").fetchall()]
    finally:
        ledger.close()
    assert [(r["id"], r["estimated"]) for r in held] == [(row["reservation"], 1)], "the reservation was dropped or settled for a call nobody can say was not billed"


def test_a_restart_does_not_release_the_reservation_of_a_call_that_was_cut(hostd, monkeypatch):
    """The row says `pending` with an end, not `unreachable` or a provider's refusal, so `settle_leftovers` finds nothing that proves the call never left."""
    from hostd import restart

    _run(hostd, monkeypatch)
    restart.settle_leftovers()
    ledger = spend_mod.connect()
    try:
        assert ledger.execute("SELECT COUNT(*) FROM spend WHERE estimated = 1").fetchone()[0] == 1
    finally:
        ledger.close()

"""hostd records each forward: the span the agent named, the proxy's answer, the provider's status and the timings.

The walls: `X-OA-Span` never reaches a provider; a row exists for every kind of call (billed, free, on this machine);
a malformed span is a 400 and a failed insert means nothing is sent; the custody `get` row names the span; no column
or answer holds a secret; the read route is `full` scope and writes no custody row of its own. Driven through a real
in-process `hostd.server.create_app`; the provider is an `httpx.MockTransport` at `forward._client`.
"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

import httpcore
import httpx
import pytest
from fastapi.testclient import TestClient

from core.security import vault
from hostd import forwards, server
from hostd import spend as spend_mod
from hostd.routes import forward
from tests.hostd.streamed import streamed

# Forwarding, not choosing: the vault holds an install that turned refusing unchosen models off (rt-75 has its own tests).
pytestmark = pytest.mark.usefixtures("refusing_off")

FULL = "full-token-not-a-real-secret"
CAPABILITY = "a-capability-not-a-real-one"
KEY = "sk-ant-api03-a-key-that-must-never-appear-anywhere-ZZZ"
OPENAI_KEY = "sk-proj-another-key-that-must-never-appear-anywhere-ZZZ"
MODEL = "claude-sonnet-5-5"
BODY = {"model": MODEL, "max_tokens": 256, "messages": [{"role": "user", "content": "the-body-text-never-in-a-row"}]}
LOCAL_BODY = {"model": "llama3.2:3b", "messages": BODY["messages"]}
TRACE = "abcdefgh-the-rest-of-the-trace"
SPAN = "0123456789abcdef0123456789abcdef"
OTHER_SPAN = "fedcba9876543210fedcba9876543210"
COLUMNS = {"fwd_id", "ts_ms", "trace", "span", "slug", "path", "reservation", "gate", "status", "head_ms", "end_ms"}
READ_FIELDS = {"fwd", "ts_ms", "trace", "span", "slug", "path", "reservation", "gate", "status", "head_ms", "end_ms"}


class Provider:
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
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(forwards, "_last_prune", 0.0)
    for name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    store = vault.LocalEncryptedStore()
    store.put("providers", "anthropic", {"key": KEY})
    store.put("providers", "openai", {"key": OPENAI_KEY})
    _capability(monkeypatch)
    return TestClient(server.create_app(token=FULL))


def _capability(monkeypatch, trace: str = TRACE):
    monkeypatch.setattr("hostd.server.turn_mod.who_holds_turn", lambda token, **_: (True, trace, "svc:console"))


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def anthropic(client, span: str | None = SPAN, body=BODY, **headers):
    sent = {**bearer(CAPABILITY), "content-type": "application/json", "anthropic-version": "2023-06-01", **headers}
    if span is not None:
        sent[forwards.SPAN_HEADER] = span
    return client.post("/v1/anthropic/v1/messages", content=json.dumps(body), headers=sent)


def openai(client, slug: str, path: str = "chat/completions", body=LOCAL_BODY, method: str = "POST", span: str | None = SPAN):
    sent = {**bearer(CAPABILITY), "content-type": "application/json", **({} if span is None else {forwards.SPAN_HEADER: span})}
    return client.request(method, f"/v1/openai/{slug}/{path}", content=json.dumps(body) if method == "POST" else None, headers=sent)


def table() -> list[dict]:
    conn = forwards.connect()
    try:
        return [dict(row) for row in conn.execute("SELECT * FROM forwards ORDER BY ts_ms, rowid").fetchall()]
    finally:
        conn.close()


def reservations() -> list[dict]:
    conn = spend_mod.connect()
    try:
        return [dict(row) for row in conn.execute("SELECT * FROM spend").fetchall()]
    finally:
        conn.close()


# ------------------------------------------------------------------ the header stops at hostd --


def test_the_span_header_never_reaches_a_provider(client, provider, monkeypatch):
    """Both routes forward only what `PASSED` and `OPENAI_PASSED` name, and the span is on neither list."""
    monkeypatch.setenv("OPENASSIST_METERED_BUDGET_USD_PER_DAY", "100")
    assert anthropic(client).status_code == 200
    assert openai(client, "ollama-local").status_code == 200
    assert openai(client, "ollama-local", path="api/ps", method="GET").status_code == 200

    assert len(provider.seen) == 3
    for sent in provider.seen:
        assert "x-oa-span" not in sent.headers, f"the span label left for {sent.url}"
        assert SPAN not in f"{dict(sent.headers)} {sent.url} {sent.content!r}"
    assert forwards.SPAN_HEADER.lower() not in forward.PASSED + forward.OPENAI_PASSED


# --------------------------------------------------------------- a row for every kind of call --


@pytest.mark.parametrize("call,slug,path,reserved", [
    (lambda c: anthropic(c), "anthropic", "v1/messages", True),
    (lambda c: c.get("/v1/anthropic/v1/models", headers={**bearer(CAPABILITY), forwards.SPAN_HEADER: SPAN}), "anthropic", "v1/models", False),
    (lambda c: openai(c, "ollama-local"), "ollama-local", "chat/completions", False),
    (lambda c: openai(c, "ollama-local", path="api/ps", method="GET"), "ollama-local", "api/ps", False),
])
def test_every_forward_leaves_a_row_free_and_local_calls_included(client, call, slug, path, reserved, monkeypatch):
    monkeypatch.setenv("OPENASSIST_METERED_BUDGET_USD_PER_DAY", "100")
    answer = call(client)
    assert answer.status_code == 200, answer.text

    (row,) = table()
    assert (row["trace"], row["span"], row["slug"], row["path"], row["status"]) == (TRACE, SPAN, slug, path, "200")
    assert (row["reservation"] is not None) is reserved
    assert row["gate"] is None, "no CONNECT was made by this stand-in transport, so none is claimed"
    assert isinstance(row["head_ms"], int) and isinstance(row["end_ms"], int) and 0 <= row["head_ms"] <= row["end_ms"]


def test_a_call_that_declares_itself_free_leaves_a_row_with_no_reservation(client, monkeypatch):
    monkeypatch.setattr(forward, "how_priced", lambda slug, endpoint: "declared-free")
    assert openai(client, "openai").status_code == 200
    (row,) = table()
    assert (row["slug"], row["reservation"], row["status"]) == ("openai", None, "200")


def test_a_call_with_no_span_runs_and_its_row_names_none(client, provider):
    assert anthropic(client, span=None).status_code == 200
    (row,) = table()
    assert row["span"] == "" and row["trace"] == TRACE and len(provider.seen) == 1


@pytest.mark.parametrize("span", ["", "not-a-span", SPAN.upper(), SPAN[:-1], SPAN + "0", f"{SPAN[:-1]}g", f" {SPAN}"])
def test_a_malformed_span_is_a_400_before_anything_is_reserved_or_sent(client, provider, span):
    answer = anthropic(client, span=span)
    assert answer.status_code == 400, answer.text
    assert provider.seen == [] and table() == [] and reservations() == []


def test_a_malformed_span_is_refused_after_the_bearer_not_before(client, provider):
    answer = client.post("/v1/anthropic/v1/messages", content=json.dumps(BODY),
                         headers={"Authorization": "Bearer ", forwards.SPAN_HEADER: "bad"})
    assert answer.status_code == 401


# ------------------------------------------------------------------------------ the outcomes --


def test_a_provider_error_is_recorded_with_its_status_and_the_reservation_dropped(client, provider):
    provider.reply = lambda request: httpx.Response(429, json={"error": "slow down"})
    assert anthropic(client).status_code == 429
    (row,) = table()
    assert (row["status"], row["span"]) == ("429", SPAN)
    assert row["head_ms"] is not None and row["end_ms"] is not None
    assert reservations() == []


def test_an_unreachable_provider_is_recorded_as_unreachable(client, provider):
    def down(request):
        raise httpx.ConnectError("no route")

    provider.reply = down
    assert anthropic(client).status_code == 502
    (row,) = table()
    assert (row["status"], row["head_ms"]) == (forwards.UNREACHABLE, None) and row["end_ms"] is not None


def test_a_streamed_answer_gets_its_end_when_the_stream_ends(client, provider):
    async def stream():
        yield b"event: message_start\ndata: {}\n\n"
        yield b"event: message_stop\ndata: {}\n\n"

    provider.reply = lambda request: httpx.Response(200, headers={"content-type": "text/event-stream"}, content=stream())
    assert anthropic(client).status_code == 200
    (row,) = table()
    assert row["status"] == "200" and row["end_ms"] >= row["head_ms"]


# ----------------------------------------------------------------- what the proxy answered --


class _Wire:
    """A stream that speaks a scripted proxy's answer to `_Tunnel._connect`, a byte at a time."""

    def __init__(self, answer: bytes):
        self.answer = answer

    async def write(self, data, timeout=None):
        return None

    async def read(self, size, timeout=None):
        piece, self.answer = self.answer[:size], self.answer[size:]
        return piece

    async def aclose(self):
        return None


class _ThroughTheTunnel(httpx.AsyncBaseTransport):
    """A provider that is reached only after the real CONNECT exchange `_Tunnel` runs, against a scripted proxy."""

    def __init__(self, proxy_says: bytes):
        self.proxy_says = proxy_says

    async def handle_async_request(self, request):
        try:
            await forward._Tunnel._connect(_Wire(self.proxy_says), "api.anthropic.com:443", 5.0)
        except httpcore.ProxyError as exc:
            raise httpx.ProxyError(str(exc)) from exc
        return streamed(httpx.Response(200, json={"id": "msg_1"}))


@pytest.mark.parametrize("says,gate,status,answered", [
    (b"HTTP/1.1 200 Connection established\r\n\r\n", 200, "200", 200),
    (b"HTTP/1.1 403 Forbidden\r\nX-Smokescreen-Error: host not allowed\r\n\r\n", 403, forwards.UNREACHABLE, 502),
    (b"", None, forwards.UNREACHABLE, 502),
])
def test_the_row_carries_the_proxys_answer_to_the_connect(client, monkeypatch, says, gate, status, answered):
    monkeypatch.setattr(forward, "_client", lambda: httpx.AsyncClient(transport=_ThroughTheTunnel(says)))
    assert anthropic(client).status_code == answered
    (row,) = table()
    assert (row["gate"], row["status"]) == (gate, status)


def test_one_calls_gate_is_not_the_next_calls(client, monkeypatch):
    for says, gate in ((b"HTTP/1.1 403 Forbidden\r\n\r\n", 403), (b"HTTP/1.1 200 Connection established\r\n\r\n", 200)):
        monkeypatch.setattr(forward, "_client", lambda says=says: httpx.AsyncClient(transport=_ThroughTheTunnel(says)))
        anthropic(client)
    assert [row["gate"] for row in table()] == [403, 200]


# ------------------------------------------------------------------------------ fail closed --


def _breaks_after(monkeypatch, good: int):
    """`forwards.connect` works `good` times, then the ledger is gone."""
    real, calls = forwards.connect, []

    def connect():
        calls.append(1)
        if len(calls) > good:
            raise sqlite3.OperationalError("disk I/O error")
        return real()

    monkeypatch.setattr(forwards, "connect", connect)
    return real


def test_a_row_that_cannot_be_written_means_nothing_is_sent_and_the_reservation_is_dropped(client, provider, monkeypatch):
    _breaks_after(monkeypatch, 0)
    answer = anthropic(client)
    assert answer.status_code == 503
    assert answer.headers.get(forward.REFUSED_BY_HEADER) == "hostd", "core must read this as hostd's refusal, not the provider's"
    assert provider.seen == [], "a call that left with no row is a key on the wire off the record"
    assert reservations() == []


def test_the_free_lane_is_refused_the_same_way(client, provider, monkeypatch):
    _breaks_after(monkeypatch, 0)
    assert openai(client, "ollama-local").status_code == 503
    assert provider.seen == []


def test_an_update_that_does_not_land_leaves_the_row_pending_and_the_call_answered(client, provider, monkeypatch):
    real = _breaks_after(monkeypatch, 1)          # the insert lands; the head's and the end's updates do not
    assert anthropic(client).status_code == 200 and len(provider.seen) == 1
    monkeypatch.setattr(forwards, "connect", real)
    (row,) = table()
    assert (row["status"], row["head_ms"], row["end_ms"]) == (forwards.PENDING, None, None)


# ---------------------------------------------------------------------------------- custody --


def _gets() -> list[dict]:
    return [row for row in vault.audit_trail(1_000_000) if row.get("action") == "get" and row.get("mount") == "providers"]


def test_the_custody_row_for_the_key_names_the_span(client):
    assert anthropic(client, span=SPAN).status_code == 200
    assert anthropic(client, span=OTHER_SPAN).status_code == 200
    assert anthropic(client, span=None).status_code == 200

    by = [row["by"] for row in _gets()]
    assert by == [f"turn:svc:console:abcdefgh:{SPAN[:8]}:POST /v1/anthropic/{{path}}",
                  f"turn:svc:console:abcdefgh:{OTHER_SPAN[:8]}:POST /v1/anthropic/{{path}}",
                  "turn:svc:console:abcdefgh:POST /v1/anthropic/{path}"], by
    assert len(table()) == len(by), "one row for every `get`"


def test_a_malformed_span_is_never_written_into_the_custody_trail(client):
    anthropic(client, span="x" * 40)
    assert not [row for row in _gets() if "xxxx" in row["by"]]


# --------------------------------------------------------------------------------- no secret --


def test_no_column_and_no_answer_holds_a_secret(client, provider, monkeypatch):
    """Every column of every row, and what the read route answers, against what a call carries: the key, the capability,
    a header the caller made up, a beta flag, the body, and the query string."""
    caller_header = "a-header-value-the-caller-chose"
    provider.reply = lambda request: httpx.Response(401, json={"error": {"message": f"invalid x-api-key {request.headers['x-api-key']}"}})
    anthropic(client, **{"anthropic-beta": caller_header, "x-api-key": "the-callers-own-key"})
    provider.reply = lambda request: httpx.Response(200, json={"id": "msg_1"})
    monkeypatch.setattr(forward, "how_priced", lambda slug, endpoint: "declared-free")
    client.get("/v1/anthropic/v1/models?limit=a-query-secret",          # a call carries no query; a listing carries its `limit`
               headers={**bearer(CAPABILITY), forwards.SPAN_HEADER: SPAN})
    openai(client, "openai", body={"model": "gpt-x", "messages": [{"role": "user", "content": "x"}]})

    conn = forwards.connect()
    try:
        assert {row[1] for row in conn.execute("PRAGMA table_info(forwards)")} == COLUMNS, "a column was added: say why it holds no secret"
    finally:
        conn.close()
    answer = client.get(f"/v1/forwards?trace={TRACE}", headers=bearer(FULL))
    everything = json.dumps(table()) + answer.text
    for secret in (KEY, OPENAI_KEY, CAPABILITY, FULL, caller_header, "the-callers-own-key", "a-query-secret", "the-body-text-never-in-a-row"):
        assert secret not in everything, secret
    assert len(table()) == 3


# ------------------------------------------------------------------------------ the read route --


def test_the_read_route_is_the_consoles_full_scope_and_a_turn_capability_does_not_open_it(client):
    anthropic(client)
    assert server.ROUTE_SCOPES[("GET", "/v1/forwards")] == "full"
    assert client.get(f"/v1/forwards?trace={TRACE}", headers=bearer(CAPABILITY)).status_code == 401
    assert client.get(f"/v1/forwards?trace={TRACE}", headers={"Authorization": ""}).status_code == 401
    assert client.get(f"/v1/forwards?trace={TRACE}", headers=bearer(FULL)).status_code == 200


def test_the_policy_grants_the_route_to_the_console_alone():
    grants = json.loads((Path(__file__).resolve().parents[2] / "config" / "policy.json").read_text())["services"]["vault"]
    assert "/v1/forwards" in grants["console"]
    assert not [name for name, routes in grants.items() if name != "console" and "/v1/forwards" in routes]


def test_the_read_answers_the_traces_rows_oldest_first_and_only_the_fields_picked(client, monkeypatch):
    anthropic(client, span=SPAN)
    anthropic(client, span=OTHER_SPAN)
    _capability(monkeypatch, trace="another-trace-entirely")
    anthropic(client, span=SPAN)

    answer = client.get(f"/v1/forwards?trace={TRACE}", headers=bearer(FULL)).json()
    assert [row["span"] for row in answer["forwards"]] == [SPAN, OTHER_SPAN]
    assert {frozenset(row) for row in answer["forwards"]} == {frozenset(READ_FIELDS)}
    assert {row["trace"] for row in answer["forwards"]} == {TRACE}
    assert answer["truncated"] is False
    assert client.get("/v1/forwards?trace=nothing-here", headers=bearer(FULL)).json() == {"forwards": [], "truncated": False}


def test_the_read_can_be_narrowed_to_one_span_and_a_bad_span_is_a_400(client):
    anthropic(client, span=SPAN)
    anthropic(client, span=OTHER_SPAN)
    anthropic(client, span=SPAN)
    narrowed = client.get(f"/v1/forwards?trace={TRACE}&span={SPAN}", headers=bearer(FULL)).json()
    assert [row["span"] for row in narrowed["forwards"]] == [SPAN, SPAN] and narrowed["truncated"] is False
    for bad in ("", "nope", SPAN.upper()):
        assert client.get(f"/v1/forwards?trace={TRACE}&span={bad}", headers=bearer(FULL)).status_code == 400, bad


def test_the_read_is_bounded_and_names_its_trace(client):
    for query, wanted in (("", 400), ("?trace=", 400), (f"?trace={TRACE}&limit=0", 400), (f"?trace={TRACE}&limit={forwards.ROWS_CEILING + 1}", 400),
                          (f"?trace={TRACE}&limit={forwards.ROWS_CEILING}", 200)):
        assert client.get(f"/v1/forwards{query}", headers=bearer(FULL)).status_code == wanted, query


def test_the_read_returns_at_most_the_ceiling_and_says_when_it_cut(client, monkeypatch):
    monkeypatch.setattr(forwards, "ROWS_CEILING", 3)
    for _ in range(4):
        anthropic(client)
    whole = client.get(f"/v1/forwards?trace={TRACE}", headers=bearer(FULL)).json()
    assert (len(whole["forwards"]), whole["truncated"]) == (3, True)
    anthropic(client)
    cut = client.get(f"/v1/forwards?trace={TRACE}&limit=2", headers=bearer(FULL)).json()
    assert (len(cut["forwards"]), cut["truncated"]) == (2, True)


def test_a_read_that_matches_exactly_the_ceiling_is_not_cut(client, monkeypatch):
    monkeypatch.setattr(forwards, "ROWS_CEILING", 3)
    for _ in range(3):
        anthropic(client)
    exact = client.get(f"/v1/forwards?trace={TRACE}", headers=bearer(FULL)).json()
    assert (len(exact["forwards"]), exact["truncated"]) == (3, False)


def test_reading_leaves_no_custody_row(client):
    anthropic(client)
    before = len(vault.audit_trail(1_000_000))
    assert client.get(f"/v1/forwards?trace={TRACE}", headers=bearer(FULL)).status_code == 200
    assert len(vault.audit_trail(1_000_000)) == before


def _at(ts_ms: int, fwd_id: str, trace: str = TRACE, span: str = SPAN):
    conn = forwards.connect()
    try:
        conn.execute("INSERT INTO forwards (fwd_id, ts_ms, trace, span, slug, path, status, gate, head_ms, end_ms) VALUES (?, ?, ?, ?, 'anthropic', 'v1/messages', '200', 200, 5, 9)",
                     (fwd_id, ts_ms, trace, span))
        conn.commit()
    finally:
        conn.close()


def test_the_read_can_ask_for_every_trace_since_a_time_and_gets_only_the_fields_picked(client):
    """The Overview reads the day, not a trace: rows of every trace at or after `since_ms`, oldest first."""
    for n, (at, trace) in enumerate(((1_000, "t-before"), (2_000, TRACE), (3_000, "t-other"), (4_000, TRACE))):
        _at(at, f"f{n}", trace)
    answer = client.get("/v1/forwards?since_ms=2000", headers=bearer(FULL)).json()
    assert [(row["ts_ms"], row["trace"]) for row in answer["forwards"]] == [(2_000, TRACE), (3_000, "t-other"), (4_000, TRACE)] and answer["truncated"] is False
    assert {frozenset(row) for row in answer["forwards"]} == {frozenset(READ_FIELDS)}
    assert client.get("/v1/forwards?since_ms=5000", headers=bearer(FULL)).json() == {"forwards": [], "truncated": False}


def test_a_window_read_that_is_cut_keeps_the_newest_rows_and_says_so(client, monkeypatch):
    monkeypatch.setattr(forwards, "ROWS_CEILING", 3)
    for n in range(5):
        _at(1_000 + n, f"f{n}")
    whole = client.get("/v1/forwards?since_ms=0", headers=bearer(FULL)).json()
    assert ([row["ts_ms"] for row in whole["forwards"]], whole["truncated"]) == ([1_002, 1_003, 1_004], True)
    cut = client.get("/v1/forwards?since_ms=0&limit=2", headers=bearer(FULL)).json()
    assert ([row["ts_ms"] for row in cut["forwards"]], cut["truncated"]) == ([1_003, 1_004], True)
    exact = client.get("/v1/forwards?since_ms=1002", headers=bearer(FULL)).json()
    assert (len(exact["forwards"]), exact["truncated"]) == (3, False)


def test_the_read_takes_one_trace_or_one_time_and_never_both_or_neither(client):
    for query, wanted in ((f"?trace={TRACE}&since_ms=0", 400), ("?trace=&since_ms=0", 400), ("", 400), ("?since_ms=-1", 422), ("?since_ms=soon", 422),
                          (f"?since_ms=0&span={SPAN}", 400), ("?since_ms=0&limit=0", 400), (f"?since_ms=0&limit={forwards.ROWS_CEILING + 1}", 400),
                          ("?since_ms=0", 200), (f"?trace={TRACE}", 200)):
        assert client.get(f"/v1/forwards{query}", headers=bearer(FULL)).status_code == wanted, query


def test_the_window_read_is_the_consoles_full_scope_too(client):
    assert client.get("/v1/forwards?since_ms=0", headers=bearer(CAPABILITY)).status_code == 401
    assert client.get("/v1/forwards?since_ms=0", headers=bearer(FULL)).status_code == 200


# ---------------------------------------------------------------------------------- retention --


def _aged(days: float, fwd_id: str):
    conn = forwards.connect()
    try:
        conn.execute("INSERT INTO forwards (fwd_id, ts_ms, trace, span, slug, path) VALUES (?, ?, 't', '', 'anthropic', 'v1/messages')",
                     (fwd_id, int((time.time() - days * 86_400) * 1000)))
        conn.commit()
    finally:
        conn.close()


def test_rows_older_than_ninety_days_go_on_the_next_insert_and_not_before(client, monkeypatch):
    _aged(forwards.RETENTION_DAYS + 1, "old")
    _aged(forwards.RETENTION_DAYS - 1, "young")
    anthropic(client)
    ids = {row["fwd_id"] for row in table()}
    assert "old" not in ids and "young" in ids and len(ids) == 2


def test_a_prune_that_fails_never_refuses_the_call(client, provider, monkeypatch):
    """Only the insert closes the gate: a busy lock on the DELETE is logged, and the call goes out with its row."""
    def locked(conn):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(forwards, "_prune", locked)
    assert anthropic(client).status_code == 200 and len(provider.seen) == 1
    assert [row["status"] for row in table()] == ["200"]


class _RetentionLocked:
    """A real ledger connection whose retention DELETE finds the database locked; each try is counted."""

    def __init__(self, real, tries: list):
        self.real, self.tries = real, tries

    def execute(self, sql, *args):
        if sql.startswith("DELETE"):
            self.tries.append(sql)
            raise sqlite3.OperationalError("database is locked")
        return self.real.execute(sql, *args)

    def __getattr__(self, name):
        return getattr(self.real, name)


def test_a_prune_that_fails_is_not_tried_again_for_the_hour(client, provider, monkeypatch):
    """A writer holding the lock makes each DELETE wait out the 30 s busy timeout before the call goes out: the try that failed spends the hour too."""
    tries: list = []
    real = forwards.connect
    with monkeypatch.context() as patched:
        patched.setattr(forwards, "connect", lambda: _RetentionLocked(real(), tries))
        assert anthropic(client).status_code == 200 and anthropic(client).status_code == 200
    assert len(tries) == 1 and len(provider.seen) == 2


def test_the_readme_keeps_what_the_record_holds_how_it_is_read_and_when_it_is_pruned():
    readme = (Path(forwards.__file__).parent / "README.md").read_text(encoding="utf-8")
    record = next(para for para in readme.split("\n\n") if para.startswith("**Every forward is recorded"))
    flat = " ".join(record.lower().split())
    for facts in (("slug",), ("/v1/forwards", "custody"), ("prune", "hour")):      # what it holds, how reading it is kept off the custody trail, when it is pruned: any honest wording has these words
        assert all(word in flat for word in facts), f"the README no longer says {facts}"
    assert max(len(line) for line in readme.splitlines()) < 200, "a long line is how a README gets under its line limit"


def test_the_prune_runs_at_most_once_an_hour(client):
    anthropic(client)                              # prunes, and sets the hour
    _aged(forwards.RETENTION_DAYS + 1, "old")
    anthropic(client)
    assert "old" in {row["fwd_id"] for row in table()}

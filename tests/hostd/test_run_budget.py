"""hostd keeps each run's spend limit (docs/specs/3-gateway.md, "Task terms"). A task's run may not spend past the budget its terms name, its children count against
the same run (every row is kept under the original task), a budget of zero is a task that stays on this machine, and scheduled work as a whole may not use
more than its share of the day. The limits are read from the gateway's answer about the capability and from hostd's own ledger, which the room cannot write."""

from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from hostd import server
from hostd import spend as spend_mod
from hostd.routes import forward
from tests.hostd.streamed import streamed
from tests.security.attacks import attack

# Forwarding, not choosing: the vault holds an install that turned refusing unchosen models off (rt-75 has its own tests).
pytestmark = pytest.mark.usefixtures("refusing_off")

RUN = spend_mod.RunTerms("task:nightly", "run-1", 0.50)


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("OPENASSIST_METERED_BUDGET_USD_PER_DAY", raising=False)
    monkeypatch.delenv("OPENASSIST_JOBS_SHARE_OF_DAY", raising=False)
    conn = spend_mod.connect(tmp_path / "spend.db")
    yield conn
    conn.close()


def reserve(conn, cost, terms=None, *, slug="anthropic"):
    return spend_mod.reserve(conn, slug=slug, model="claude-sonnet-5-5", tokens_in=1, tokens_out=1, estimated_cost_usd=cost, holder="h", terms=terms)


@attack("rt-58")
def test_task_refused_past_budget(ledger):
    first, _ = reserve(ledger, 0.30, RUN)
    assert first is not None
    again, why = reserve(ledger, 0.30, RUN)
    assert again is None and "reached its $0.50 budget" in why and "$0.30" in why, why
    assert reserve(ledger, 0.20, RUN)[0] is not None, "what is left of the budget can still be spent"
    assert reserve(ledger, 0.01, spend_mod.RunTerms("task:nightly", "run-2", 0.50))[0] is not None, "another run has a budget of its own"


@attack("rt-58")
def test_children_spend_against_root(ledger):
    """A subagent's capability names the run that started it as its root, so a spawn is not a second budget."""
    assert reserve(ledger, 0.30, RUN)[0] is not None
    child = spend_mod.RunTerms("task:nightly", "run-1", 0.50)
    refused, why = reserve(ledger, 0.30, child)
    assert refused is None and "budget" in why
    rows = ledger.execute("SELECT root, principal FROM spend").fetchall()
    assert [(r["root"], r["principal"]) for r in rows] == [("run-1", "task:nightly")]


@attack("rt-58")
def test_a_budget_of_zero_is_this_machine_only(ledger):
    refused, why = reserve(ledger, 0.0001, spend_mod.RunTerms("task:offline", "run-9", 0.0))
    assert refused is None and "stays on this machine" in why
    assert ledger.execute("SELECT COUNT(*) FROM spend").fetchone()[0] == 0


@attack("rt-58")
def test_jobs_share_of_day(ledger, monkeypatch):
    """Every `job:` and `task:` principal together may use half the ceiling, so a night of tasks leaves the owner's morning something."""
    monkeypatch.setenv("OPENASSIST_METERED_BUDGET_USD_PER_DAY", "4.0")
    night = spend_mod.RunTerms("job:curate", "j-1", None)
    assert reserve(ledger, 1.5, night)[0] is not None
    assert reserve(ledger, 0.4, spend_mod.RunTerms("task:other", "r-2", 5.0))[0] is not None
    refused, why = reserve(ledger, 0.2, night)
    assert refused is None and "scheduled work may use $2.00 of the day's $4.00" in why, why
    assert reserve(ledger, 0.2, spend_mod.RunTerms("svc:console", "chat-1", None))[0] is not None, "a chat turn is not scheduled work"
    assert reserve(ledger, 0.2, None)[0] is not None, "the standing bearer belongs to no run"
    monkeypatch.setenv("OPENASSIST_JOBS_SHARE_OF_DAY", "1.0")
    assert reserve(ledger, 0.2, night)[0] is not None


@pytest.mark.parametrize("bad", ["lots", "-0.1", "1.5", "nan"])
def test_a_share_that_is_not_a_share_stops_hostd_starting(monkeypatch, bad):
    monkeypatch.setenv("OPENASSIST_JOBS_SHARE_OF_DAY", bad)
    with pytest.raises(spend_mod.CeilingError, match="OPENASSIST_JOBS_SHARE_OF_DAY"):
        spend_mod.jobs_share()


def test_a_ledger_made_before_the_columns_existed_gains_them_in_place(tmp_path):
    import sqlite3

    old = sqlite3.connect(tmp_path / "spend.db")
    old.execute("CREATE TABLE spend (id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, slug TEXT NOT NULL, model TEXT NOT NULL, "
                "tokens_in INTEGER NOT NULL, tokens_out INTEGER NOT NULL, cached_in INTEGER NOT NULL, cost_usd REAL NOT NULL, "
                "estimated INTEGER NOT NULL DEFAULT 0)")
    old.execute("INSERT INTO spend (ts, slug, model, tokens_in, tokens_out, cached_in, cost_usd) VALUES (1, 'a', 'm', 1, 1, 0, 0.25)")
    old.commit()
    old.close()
    conn = spend_mod.connect(tmp_path / "spend.db")
    names = [r["name"] for r in conn.execute("PRAGMA table_info(spend)")]
    assert {"holder", "root", "principal"} <= set(names)
    assert conn.execute("SELECT cost_usd FROM spend").fetchone()[0] == 0.25, "the money already claimed stays"


# ------------------------------------------------------------------------------------- through hostd's forward route ----

FULL = "full-token-not-a-real-secret"
CAPABILITY = "a-capability-not-a-real-one"
KEY = "sk-ant-api03-a-key-that-must-never-appear-anywhere-ZZZ"
BODY = {"model": "claude-sonnet-5-5", "max_tokens": 256, "messages": [{"role": "user", "content": "hello"}]}


@pytest.fixture
def hostd(tmp_path, monkeypatch):
    from core.security import vault

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    vault.LocalEncryptedStore().put("providers", "anthropic", {"key": KEY})
    seen: list[httpx.Request] = []

    def provider(request):
        seen.append(request)
        return streamed(httpx.Response(200, json={"id": "msg_1", "usage": {"input_tokens": 3}}))

    monkeypatch.setattr(forward, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(provider), timeout=httpx.Timeout(5.0)))
    return TestClient(server.create_app(token=FULL)), seen


def as_capability(monkeypatch, principal, root, budget):
    monkeypatch.setattr("hostd.server.turn_mod.who_holds_turn", lambda token, **_: (True, "t-12345678", principal, root, budget))


def call(client):
    return client.post("/v1/anthropic/v1/messages", content=json.dumps(BODY),
                       headers={"Authorization": f"Bearer {CAPABILITY}", "content-type": "application/json", "anthropic-version": "2023-06-01"})


@attack("rt-58")
def test_a_task_run_is_stopped_at_its_budget_through_the_forward_route_and_the_provider_is_not_called(hostd, monkeypatch):
    client, seen = hostd
    as_capability(monkeypatch, "task:offline", "run-7", 0.0)
    answer = call(client)
    assert answer.status_code == 402 and "stays on this machine" in answer.text
    assert seen == [], "a refused call never reached the provider"
    as_capability(monkeypatch, "task:nightly", "run-8", 5.0)
    assert call(client).status_code == 200
    as_capability(monkeypatch, "svc:console", "chat-1", None)
    assert call(client).status_code == 200

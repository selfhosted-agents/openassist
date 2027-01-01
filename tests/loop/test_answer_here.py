"""Rung 3.5 — the third answer to a card that asks whether something may leave the machine."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from tests.doubles import fresh_db, wait_for_the_leg
from core.security import audit as audit_mod
from core.security import approvals as approvals_store
from core.types import now_ms

TOKEN = "answer-here-token"


@pytest.fixture
def wired(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    yield TestClient(create_app(db_path)), conn
    conn.close()


def _auth():
    return {"Authorization": f"Bearer {TOKEN}"}


def _card(conn, rule: str, *, trace: str = "tr-1", span: str = "route:cloud-ask") -> int:
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES (?,?,?,?,?,?,?)",
        (trace, "what is 2+2", "work", "hard", "claude_code", now_ms(), "needs_approval"))
    cur = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "input_digest) VALUES (?,?,?,?,?,?,?,?)",
        (trace, span, "work", None, rule, "a reason", now_ms(), "the card's sentence"))
    conn.commit()
    return int(cur.lastrowid)


@pytest.mark.parametrize("rule,offered", [
    ("cloud-ask-needs-grant", True),
    (audit_mod.SENSITIVE_ASK_RULE, True),
    # The historical spelling, with an internal number in front of the name.
    ("R13:cloud-ask-needs-grant", True),
    ("irreversible-needs-approval", False),
    ("PROVIDER:endpoint", False),
    ("", False),
])
def test_only_a_question_about_sending_has_a_second_way_to_be_answered(rule, offered):
    """A cloud ask files under TWO rules — one when the question is about the tier."""
    assert approvals_store.asks_about_sending(rule) is offered


def test_a_card_with_no_second_way_refuses_the_third_answer(wired):
    """Refused at the door rather than attempted, because there is nothing to attempt: `rm` has no local equivalent."""
    client, conn = wired
    card = _card(conn, "irreversible-needs-approval", trace="tr-shell", span="span-1")
    refused = client.post(f"/api/v1/approvals/{card}/decide",
                          json={"decision": "here"}, headers=_auth())
    assert refused.status_code == 400
    # The body is `{"error": …, "detail": …}` — this endpoint's own refusal shape, not
    # FastAPI's bare `{"detail": "…"}`, which is what the first draft of this line assumed.
    assert refused.json()["error"] == "no_local_answer"
    assert "no second way" in refused.json()["detail"]
    # AND THE CARD IS STILL PENDING. A refused decision must not have decided anything.
    assert conn.execute("SELECT decided_at FROM approvals WHERE id = ?",
                        (card,)).fetchone()["decided_at"] is None


def test_a_word_this_endpoint_does_not_know_is_still_refused(wired):
    """The vocabulary grew by one and did not become permissive."""
    client, conn = wired
    card = _card(conn, "cloud-ask-needs-grant")
    for word in ("yes", "local", "maybe", None):
        resp = client.post(f"/api/v1/approvals/{card}/decide",
                           json={"decision": word}, headers=_auth())
        assert resp.status_code == 400, word


def test_the_legacy_boolean_still_means_what_it_meant(wired):
    """`{"approve": false}` is this repo's own CLI, and it means DENY — not "answer here"."""
    client, conn = wired
    card = _card(conn, "cloud-ask-needs-grant")
    out = client.post(f"/api/v1/approvals/{card}/decide",
                      json={"approve": False}, headers=_auth())
    assert out.status_code == 200
    assert out.json()["decision"] == "denied"
    assert "answered" not in out.json(), "a plain deny reported answering something"


def test_the_send_is_refused_and_the_question_is_still_answered(wired, monkeypatch):
    """BOTH HALVES, which is the whole feature."""
    client, conn = wired
    card = _card(conn, audit_mod.SENSITIVE_ASK_RULE)

    from core.agent.loop import run as run_mod
    from tests.doubles import use_scripted_model

    use_scripted_model(monkeypatch, lambda: None)
    seen: dict = {}

    async def _capture(task, route, ctx, sink, **kw):
        seen["route"] = route
        return "ok", "4", 1

    monkeypatch.setattr(run_mod, "execute_provider", _capture)

    out = client.post(f"/api/v1/approvals/{card}/decide",
                      json={"decision": "here"}, headers=_auth())
    assert out.status_code == 200, out.text
    body = out.json()
    assert body["answered"] == "here" and body["resumed"] is True
    # The tap is answered when the leg is taken up; the person's answer is the leg's ending.
    wait_for_the_leg("tr-1")
    ended = conn.execute("SELECT status, output FROM runs WHERE trace_id = 'tr-1'").fetchone()
    assert (ended["status"], ended["output"]) == ("ok", "4")
    # THE STORED FACT IS TRUE: the question was "may this leave the machine" and the answer
    # was no. What changed is only what happened next.
    assert body["decision"] == "denied"
    assert conn.execute("SELECT decision FROM approvals WHERE id = ?",
                        (card,)).fetchone()["decision"] == "denied"

    assert seen["route"].adapter == "provider:ollama-local"
    assert seen["route"].local_only is True
    assert any(r.startswith("answered-here") for r in seen["route"].rules_fired), (
        "the run's own record does not say why it answered locally, so the run page cannot")


def test_a_resumed_leg_says_its_rate_limit_wait_on_the_bus(wired, monkeypatch):
    """A resume never goes through `runbus.launch`, so its chain is handed `on_wait` by `resume_run` itself."""
    client, conn = wired
    card = _card(conn, audit_mod.SENSITIVE_ASK_RULE, trace="tr-wait")

    from core.agent.loop import run as run_mod, runbus
    from tests.doubles import use_scripted_model

    use_scripted_model(monkeypatch, lambda: None)

    async def _capture(task, route, ctx, sink, **kw):
        kw["on_wait"]("qwen2.5:7b", 2.0, 1_760_000_002_000)
        return "ok", "4", 1

    monkeypatch.setattr(run_mod, "execute_provider", _capture)
    out = client.post(f"/api/v1/approvals/{card}/decide", json={"decision": "here"},
                      headers=_auth())
    assert out.status_code == 200, out.text
    wait_for_the_leg("tr-wait")
    assert [f for f in runbus.backlog_of("tr-wait") if f[0] == "waiting"] == [
        ("waiting", {"model": "qwen2.5:7b", "seconds": 2.0, "until_ms": 1_760_000_002_000,
                     "reason": "rate-limited"})]


def test_a_denied_gate_stops_being_an_obstacle_only_for_this_caller(tmp_path, monkeypatch):
    """`plan_resume` fails closed on a denied gate and must go on doing so."""
    from core.agent.loop import replay
    from core.security.audit import ROUTE_GATE_SPAN

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    conn = fresh_db(tmp_path / "openassist.db")
    try:
        conn.execute(
            "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
            "VALUES (?,?,?,?,?,?,?)",
            ("tr-x", "q", "work", "hard", "claude_code", now_ms(), "needs_approval"))
        conn.execute(
            "INSERT INTO approvals (trace_id, span_id, ns, rule, requested_at, decided_at, "
            "decision) VALUES (?,?,?,?,?,?,?)",
            ("tr-x", ROUTE_GATE_SPAN, "work", "cloud-ask-needs-grant", now_ms(), now_ms(),
             "denied"))
        conn.commit()

        assert replay.plan_resume(conn, "tr-x").resumable is False
        assert replay.plan_resume(conn, "tr-x", sending_refused=True).resumable is True
    finally:
        conn.close()


def test_nothing_local_to_answer_with_says_so_and_sends_nothing(wired, monkeypatch):
    """The honest failure."""
    client, conn = wired
    card = _card(conn, "cloud-ask-needs-grant")

    from core.agent.loop import resume as resume_mod
    from core.agent.loop import run as run_mod

    monkeypatch.setattr(resume_mod, "_local_route_for", lambda route: None)

    def _no_cloud(*a, **k):
        raise AssertionError("nothing local was available and it sent the turn anyway")

    monkeypatch.setattr(run_mod, "execute_provider", _no_cloud)

    out = client.post(f"/api/v1/approvals/{card}/decide",
                      json={"decision": "here"}, headers=_auth()).json()
    assert out["resumed"] is True
    wait_for_the_leg("tr-1")
    ended = conn.execute("SELECT status, output FROM runs WHERE trace_id = 'tr-1'").fetchone()
    assert ended["status"] == "refused"
    assert "Nothing was sent" in ended["output"]


def test_the_local_route_is_built_where_the_decision_is_made(monkeypatch):
    """The conversion lives in `resume.py`, where the person's answer arrives."""
    from core.types import Caps, Route

    from core.inference import modelcache
    from core.agent.loop import resume as resume_mod
    from core.inference import router as router_mod
    from tests.doubles import use_scripted_model

    use_scripted_model(monkeypatch, lambda: None, slug="openai", model="gpt-4o")
    monkeypatch.setattr(modelcache, "models_for",
                        lambda slug, *a, **k: ("qwen2.5:7b-instruct", "llama3.2:3b"))
    from core.inference import chosen as chosen_mod
    monkeypatch.setattr(chosen_mod, "held", lambda: {("ollama-local", "qwen2.5:7b-instruct"), ("ollama-local", "llama3.2:3b")})   # chosen
    route = Route(adapter=router_mod.provider_adapter("openai"), ns="work",
                  caps=Caps(), model="gpt-4o")

    here = resume_mod._local_route_for(route)
    assert here is not None
    assert here.adapter == "provider:ollama-local"
    assert here.local_only is True and here.allowed is True
    assert here.model == "llama3.2:3b"
    assert f"answered-here({here.model})" in here.rules_fired

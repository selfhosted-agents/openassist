"""The Usage page's two breakdowns: who spent it (`by_agent`) and which plugin put tokens back in front of the model (`by_plugin`)."""

from __future__ import annotations

from core.outcome import of as outcome_of
from core.views.reads import usage
from core.types import now_ms


def _run(db, trace, *, job=None, source="chat"):
    db.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, source, job) VALUES (?, 't', 'work', 'cheap', 'x', ?, 'ok', ?, ?)",
               (trace, now_ms(), source, job))


def _call(db, trace, *, tokens=100, out=10, cost=0.01, cache_read=0, purpose=None, ts=None, timings=None):
    db.execute("INSERT INTO events (trace_id, ts, kind, model, tokens_in, tokens_out, cache_read, cost, purpose, timings) VALUES (?, ?, 'model_call', 'm', ?, ?, ?, ?, ?, ?)",
               (trace, ts or now_ms(), tokens, out, cache_read, cost, purpose, timings))


def _tool(db, trace, tool, *, status="ok", allowed=1, said="x" * 400):
    cur = db.execute("INSERT INTO events (trace_id, ts, kind, tool, allowed, status, outcome) VALUES (?, ?, 'tool_call', ?, ?, ?, ?)", (trace, now_ms(), tool, allowed, status, outcome_of(allowed, status).value))
    db.execute("INSERT INTO tool_outputs (event_id, span_id, trace_id, output) VALUES (?, ?, ?, ?)", (cur.lastrowid, f"s{cur.lastrowid}", trace, said))


def test_spend_is_named_by_who_made_the_call(db):
    _run(db, "chat1")
    _run(db, "night", job="morning_brief", source="job")
    _run(db, "kid", source="subagent")
    _call(db, "chat1", cost=0.30, cache_read=300)
    _call(db, "night", cost=0.10)
    _call(db, "kid", cost=0.05)
    _call(db, "chat1", cost=0.02, purpose="critic")
    _call(db, "chat1", tokens=0, out=0, cost=0.0)                     # a closing row paid for nothing
    got = {row["agent"]: row for row in usage.by_agent(db, 0, now_ms() + 1000)}
    assert set(got) == {"chat", "job:morning_brief", "helpers", "purpose:critic"}
    assert got["chat"]["label"] == "Chat" and got["chat"]["cost"] == 0.30 and got["chat"]["calls"] == 1
    assert got["job:morning_brief"]["label"] == "Morning brief"
    assert got["purpose:critic"]["label"] == "Critic"
    assert got["chat"]["cache_efficiency"] == 300 / 400 and got["helpers"]["cache_efficiency"] == 0.0
    assert [r["agent"] for r in usage.by_agent(db, 0, now_ms() + 1000)][0] == "chat", "biggest spender first"


def test_each_agent_says_what_its_calls_thought_and_none_when_no_call_reported_it(db):
    _run(db, "chat1")
    _run(db, "night", job="morning_brief", source="job")
    _call(db, "chat1", out=1146, timings='{"thought_tokens": 1116}')
    _call(db, "chat1", out=40, timings='{"thought_tokens": null}')
    _call(db, "night", timings='{"thought_tokens": null}')
    got = {row["agent"]: row["thought"] for row in usage.by_agent(db, 0, now_ms() + 1000)}
    assert got == {"chat": 1116, "job:morning_brief": None}


def test_a_plugin_is_counted_by_its_calls_failures_and_the_tokens_its_answers_put_back(db):
    _run(db, "t")
    _tool(db, "t", "mcp__github__list_issues", said="y" * 4000)
    _tool(db, "t", "mcp__github__get_issue", said="y" * 400)
    _tool(db, "t", "mcp__filesystem__read_file", status="error", said="no such file")
    _tool(db, "t", "mcp__filesystem__write_file", allowed=0, status="denied", said="Denied by policy")
    _tool(db, "t", "memory_search")                           # not a plugin
    got = usage.by_plugin(db, 0, now_ms() + 1000)
    assert [g["plugin"] for g in got] == ["github", "filesystem"]
    assert got[0] == {"plugin": "github", "calls": 2, "failed": 0, "refused": 0, "tokens_back": 1100}
    assert (got[1]["calls"], got[1]["failed"], got[1]["refused"]) == (2, 1, 1)


def test_a_call_that_only_loaded_its_tool_is_no_call_of_the_plugin(db):
    _run(db, "t")
    _tool(db, "t", "mcp__github__get_issue", allowed=None, status="loaded", said="Loaded mcp__github__get_issue; call it again with the same arguments.")
    _tool(db, "t", "mcp__github__get_issue", said="y" * 400)
    got = usage.by_plugin(db, 0, now_ms() + 1000)
    assert got == [{"plugin": "github", "calls": 1, "failed": 0, "refused": 0, "tokens_back": 100}]


def test_the_ledger_read_carries_both(db):
    from core.views.reads.charts import ledger_dict
    data = ledger_dict(db, 0, now_ms() + 1000)
    assert data["by_agent"] == [] and data["by_plugin"] == []


def test_a_call_that_waits_is_neither_a_call_nor_a_refusal_and_one_asked_then_answered_counts_once(db):
    """The ask and its answer are two rows of one call (`core.outcome.WAITS`), and a wait writes `allowed = 0` too."""
    _run(db, "t")
    _tool(db, "t", "mcp__github__create_issue", allowed=0, status="needs_approval", said="")
    _tool(db, "t", "mcp__github__create_issue", said="y" * 400)
    got = usage.by_plugin(db, 0, now_ms() + 1000)
    assert got == [{"plugin": "github", "calls": 1, "failed": 0, "refused": 0, "tokens_back": 100}]
    _tool(db, "t", "mcp__github__create_issue", allowed=0, status="needs_approval", said="")
    _tool(db, "t", "mcp__github__create_issue", allowed=0, status="denied", said="")           # asked, and the owner said no: one refused call
    _tool(db, "t", "mcp__gmail__send", allowed=0, status="needs_approval", said="")
    _tool(db, "t", "mcp__gmail__send", allowed=0, status="parked", said="Parked for the morning.")
    got = usage.by_plugin(db, 0, now_ms() + 1000)
    assert got == [{"plugin": "github", "calls": 2, "failed": 0, "refused": 1, "tokens_back": 100}]

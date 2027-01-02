"""The names the world uses, and a log line that can find its run."""

from __future__ import annotations

import asyncio
import sqlite3


from core.obs import genai as genai_mod
from core.obs import log as obslog


def _row(**over) -> dict:
    base = {"kind": "model_call", "trace_id": "t1", "span_id": "s1", "parent_id": None,
            "ts": 1_700_000_000_000, "latency_ms": 250, "provider": "anthropic",
            "model": "claude-opus-5", "tier": "hard", "tokens_in": 100, "tokens_out": 40,
            "cache_read": 900, "cache_write": 12, "cost": 0.031,
            "tool": None, "ns": "work", "allowed": 1,
            "status": "ok"}
    base.update(over)
    return base


def test_our_units_map_onto_the_operations_the_spec_defines():
    """Including the two that are easy to miss, which are the interesting ones."""
    assert genai_mod.otel_name("run") == "invoke_workflow"
    assert genai_mod.otel_name("plan") == "plan"
    assert genai_mod.otel_name("model_call") == "chat"
    assert genai_mod.otel_name("agent") == "invoke_agent"
    assert genai_mod.otel_name("tool_call") == "execute_tool"


def test_a_span_with_a_target_is_named_operation_then_target():
    assert genai_mod.otel_name("tool_call", "Bash") == "execute_tool Bash"
    assert genai_mod.otel_name("model_call", "claude-opus-5") == "chat claude-opus-5"


def test_an_unknown_kind_renders_rather_than_raising():
    """A renderer that threw on an unrecognised row would take down a whole trace view to complain about one span."""
    assert genai_mod.otel_name("something_new") == "something_new"


def test_the_five_columns_with_no_convention_survive_under_our_prefix():
    """The novel pieces."""
    attrs = genai_mod.attributes(_row())
    # ONE COST ATTRIBUTE (migration 074). It was two — a marginal figure
    # and a market one — and the exporter carried both because both were columns.
    assert attrs["openassist.cost.usd"] == 0.031
    assert attrs["openassist.cache.read_tokens"] == 900
    assert attrs["openassist.cache.write_tokens"] == 12
    assert attrs["openassist.tier"] == "hard"
    assert attrs["openassist.namespace"] == "work"
    assert attrs["openassist.policy.allowed"] is True


def test_a_zero_cost_is_kept_because_zero_is_a_fact():
    """`cost = 0.0` is a LOCAL call, and it is the fact this product most wants to show."""
    attrs = genai_mod.attributes(_row(cost=0.0, tokens_out=0))
    assert "openassist.cost.usd" in attrs
    assert attrs["gen_ai.usage.output_tokens"] == 0


def test_the_standard_attributes_use_the_standard_names():
    attrs = genai_mod.attributes(_row())
    assert attrs["gen_ai.provider.name"] == "anthropic"
    assert attrs["gen_ai.usage.input_tokens"] == 100
    assert attrs["gen_ai.operation.name"] == "chat"


def test_the_resolved_model_goes_in_the_response_slot_not_the_request_slot():
    """"Pick one and say which"."""
    attrs = genai_mod.attributes(_row())
    assert attrs["gen_ai.response.model"] == "claude-opus-5"
    assert "gen_ai.request.model" not in attrs


def test_a_wider_status_vocabulary_is_mapped_and_never_truncated():
    """Ours includes `ok:rate_limited`, `thinking_only`, `needs_approval`."""
    ok = genai_mod.attributes(_row(status="ok"))
    assert "error.type" not in ok
    assert ok["openassist.status"] == "ok"

    rate_limited = genai_mod.attributes(_row(status="ok:rate_limited"))
    assert "error.type" not in rate_limited, "an ok-shaped status is not an error"
    assert rate_limited["openassist.status"] == "ok:rate_limited"

    held = genai_mod.attributes(_row(status="needs_approval"))
    assert held["error.type"] == "needs_approval", "verbatim, not bucketed"
    assert held["openassist.status"] == "needs_approval"


def test_an_absent_column_produces_no_attribute_rather_than_a_null():
    """A bag full of nulls makes every consumer write the same guard."""
    attrs = genai_mod.attributes(_row(tool=None, model=None))
    assert "gen_ai.tool.name" not in attrs
    assert "gen_ai.response.model" not in attrs


def test_a_span_carries_its_parent_and_its_window():
    span = genai_mod.span_of(_row(parent_id="p1"))
    assert span["parent_span_id"] == "p1"
    assert span["end_time_unix_ms"] == span["start_time_unix_ms"] + 250


def test_it_reads_a_sqlite_row_as_happily_as_a_dict():
    """The exporter case is a bulk `SELECT *`; the renderer case is one row."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE e (kind TEXT, trace_id TEXT, span_id TEXT, parent_id TEXT, "
                 "ts INTEGER, latency_ms INTEGER, provider TEXT, model TEXT, tier TEXT, "
                 "tokens_in INTEGER, tokens_out INTEGER, cache_read INTEGER, "
                 "cache_write INTEGER, cost REAL, tool TEXT, "
                 "ns TEXT, allowed INTEGER, status TEXT)")
    row = _row()
    conn.execute(f"INSERT INTO e VALUES ({','.join('?' * 18)})",
                 [row[k] for k in ("kind", "trace_id", "span_id", "parent_id", "ts",
                                   "latency_ms", "provider", "model", "tier", "tokens_in",
                                   "tokens_out", "cache_read", "cache_write",
                                   "cost", "tool", "ns", "allowed", "status")])
    fetched = conn.execute("SELECT * FROM e").fetchone()
    assert genai_mod.span_of(fetched)["name"] == "chat"
    assert genai_mod.attributes(fetched)["openassist.tier"] == "hard"
    conn.close()


def test_no_database_column_was_renamed_to_suit_a_development_spec():
    """The rail."""
    from pathlib import Path

    schema = (Path(__file__).resolve().parents[2] / "core" / "db" / "schema"
              / "001_init.sql").read_text(encoding="utf-8")
    for column in ("tokens_in", "tokens_out", "cache_read", "cache_write", "cost",
                   "cost", "tier", "ns", "allowed", "tool", "provider", "model"):
        assert column in schema, f'`{column}` is gone from the events schema. The OTel adoption is names only'


# The log carries a timestamp and a trace id on every line.


def test_two_concurrent_runs_do_not_borrow_each_others_trace():
    """The reason this is a ContextVar."""
    seen: list[str] = []

    async def one(trace: str, pause: float):
        with obslog.bound_trace(trace):
            await asyncio.sleep(pause)
            seen.append(obslog.current_trace())

    async def both():
        await asyncio.gather(one("aaa", 0.02), one("bbb", 0.01))

    asyncio.run(both())
    assert sorted(seen) == ["aaa", "bbb"]


def test_there_is_exactly_one_stamping_mechanism():
    """There is one stamping mechanism, not a duplicate."""
    for banned in ("configure", "Formatter", "TraceFilter"):
        assert not hasattr(obslog, banned), f'core.obs.log grew a {banned}.'
    # `tag` is the whole public surface, plus the two binders that set what it reads.
    assert set(obslog.__all__) == {"bound_trace", "bind", "current_trace", "tag"}


def test_the_run_pipeline_binds_before_the_first_line():
    """The other bug this nearly shipped."""
    import inspect

    from core.agent.loop import run as run_mod

    source = inspect.getsource(run_mod.execute_task)
    assert "bound_trace" in source
    assert "new_id()" in source, 'the trace must be minted before it is bound'

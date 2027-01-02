"""The OpenTelemetry GenAI vocabulary, adopted as names and nothing else.

Names, not the SDK: an exporter and its packages do not belong in the process that holds the vault, and with
the right names any collector is an exporter over existing rows (`config/vendors.json`, `otel-genai`).

No column is renamed: the GenAI agent spans are `Status: Development`, and a moving convention must never
require a migration in a schema three languages read. The mapping is a pure function over the row.

`cache_read` and `cache_write` have no stable equivalent and `cost`, `tier`, `ns` and `allowed` none at all;
they are emitted under `openassist.*` rather than dropped.
"""
from __future__ import annotations

import sqlite3
from typing import Any

__all__ = ["otel_name", "OPERATIONS", "attributes", "span_of",
           "OPENASSIST_PREFIX"]

#: Our extensions, namespaced so `cost` cannot collide with anybody's and reads as ours, not the spec's.
OPENASSIST_PREFIX = "openassist"

#: Our units of work, mapped to the spec's operation names: a run is `invoke_workflow` (the runbus unit that
#: outlives its request), and routing a request is `plan`.
OPERATIONS: dict[str, str] = {
    "run": "invoke_workflow",
    "plan": "plan",
    "model_call": "chat",
    "agent": "invoke_agent",
    "tool_call": "execute_tool",
}


def otel_name(kind: str, tool: str | None = None) -> str:
    """The span name for one of our rows: the spec's `{operation} {target}` (`execute_tool Bash`,
    `chat claude-opus-4`). `kind` is an `events.kind` (`model_call`, `tool_call`) or our unit (`run`, `plan`,
    `agent`). An unknown kind returns itself rather than raising, so one row cannot take down a trace view.
    """
    operation = OPERATIONS.get(kind, kind)
    target = (tool or "").strip()
    return f"{operation} {target}" if target else operation


def _put(out: dict[str, Any], key: str, value: Any) -> None:
    """Set an attribute only when there is one: None and "" are dropped, a zero is kept (it is a fact)."""
    if value is None or value == "":
        return
    out[key] = value


def attributes(row: sqlite3.Row | dict) -> dict[str, Any]:
    """One event row as GenAI attributes, plus ours under `openassist.*`. Takes a row, so it works over
    `SELECT *` in bulk.
    """
    get = row.get if isinstance(row, dict) else (lambda k, d=None: _col(row, k, d))
    out: dict[str, Any] = {}

    _put(out, "gen_ai.provider.name", get("provider"))
    # We store the resolved model, which is the spec's `response.model`; the request slot stays absent rather
    # than inventing a second fact.
    _put(out, "gen_ai.response.model", get("model"))
    _put(out, "gen_ai.usage.input_tokens", get("tokens_in"))
    _put(out, "gen_ai.usage.output_tokens", get("tokens_out"))
    _put(out, "gen_ai.tool.name", get("tool"))
    _put(out, "gen_ai.operation.name", OPERATIONS.get(str(get("kind") or ""), None))

    status = str(get("status") or "")
    # `error.type` maps, never truncates: any non-ok status becomes the error type verbatim, and the full
    # string is kept under ours.
    if status and not status.startswith("ok"):
        _put(out, "error.type", status)
    _put(out, f"{OPENASSIST_PREFIX}.status", status)

    # The five with no equivalent, kept in full under our prefix.
    _put(out, f"{OPENASSIST_PREFIX}.cost.usd", get("cost"))
    _put(out, f"{OPENASSIST_PREFIX}.cache.read_tokens", get("cache_read"))
    _put(out, f"{OPENASSIST_PREFIX}.cache.write_tokens", get("cache_write"))
    _put(out, f"{OPENASSIST_PREFIX}.tier", get("tier"))
    _put(out, f"{OPENASSIST_PREFIX}.namespace", get("ns"))
    allowed = get("allowed")
    if allowed is not None:
        out[f"{OPENASSIST_PREFIX}.policy.allowed"] = bool(allowed)
    return out


def _col(row: sqlite3.Row, key: str, default: Any = None) -> Any:
    try:
        return row[key]
    except (IndexError, KeyError):
        return default


def span_of(row: sqlite3.Row | dict) -> dict[str, Any]:
    """One row as a span-shaped document: the plain JSON an exporter would serialise from, not an OTLP
    protobuf or SDK span, so a test can assert the mapping without a collector.
    """
    get = row.get if isinstance(row, dict) else (lambda k, d=None: _col(row, k, d))
    kind = str(get("kind") or "")
    started = get("ts")
    latency = get("latency_ms") or 0
    return {
        "name": otel_name(kind, get("tool")),
        "trace_id": get("trace_id"),
        "span_id": get("span_id"),
        "parent_span_id": get("parent_id"),
        # Milliseconds, ours; OTLP's unix nanos are the exporter's conversion.
        "start_time_unix_ms": started,
        "end_time_unix_ms": (started + latency) if started is not None else None,
        "attributes": attributes(row),
    }

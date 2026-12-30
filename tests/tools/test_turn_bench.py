"""`tools/bench/turn_bench.py` (smoke): a lane runs every scenario on a stub stack. The bench itself needs a running dev stack."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "tools" / "bench" / "turn_bench.py"


@pytest.fixture
def bench():
    spec = importlib.util.spec_from_file_location("turn_bench", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["turn_bench"] = module
    spec.loader.exec_module(module)
    return module


class Stub:
    """A dev stack that answers every chat with one word and a trace of one search that loaded a tool, one plugin call and an answer."""

    def __init__(self):
        self.made = 0

    def json(self, method, path, body=None):
        if (method, path) == ("POST", "/api/v1/sessions"):
            self.made += 1
            return {"id": f"s{self.made}"}
        assert path.endswith("/trace"), path
        return {"steps": [
            {"kind": "model_call", "tokens_in": 100, "cache_read": 900, "latency_ms": 5},
            {"kind": "tool_call", "tool": "tool_search", "says": "- mcp__ledger__get_accounts: Accounts [loaded]"},
            {"kind": "tool_call", "tool": "mcp__ledger__get_accounts", "status": "ok"},
            {"kind": "answer", "text": "Done."}]}

    def call(self, method, path, body=None, timeout=900):
        lines = [b"event: accepted\n", b'data: {"trace_id": "t1"}\n', b"event: delta\n", b'data: {"label": "answer", "channel": "answer"}\n',
                 b"event: done\n", b'data: {"status": "ok"}\n']

        class Reply:
            status = 200

            def __iter__(self):
                return iter(lines)

        return Reply()


def test_a_lane_runs_every_scenario_and_scores_the_discovery_five(bench):
    kept: list[str] = []
    rows = bench.run_lane(Stub(), "local", "m", bench.SCENARIOS, kept, {"plugins": 6, "plugin_tools": 40, "off": []})

    assert [r["scenario"] for r in rows] == ["hi", "followup", "tool_read", "tool_write", "new_chat", *bench.ASKS, "long_history"]
    by = {r["scenario"]: r for r in rows}
    assert by["finance"]["accuracy"] == 1.0 and by["cross_plugin"]["accuracy"] == 0.5, "the stub called one of the two connectors the question needs"
    assert by["hi6"]["accuracy"] == 0.0 and by["unknown_capability"]["accuracy"] == 0.0, "a connector tool called where none was wanted"
    assert by["finance"]["searches"] == 1 and by["finance"]["empty_searches"] == 0 and by["finance"]["off_seen"] == []

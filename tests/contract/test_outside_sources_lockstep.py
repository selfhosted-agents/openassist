"""The tools core counts as reads of outside text when it decides whether a read-only folder's
notice may carry its button (`core.agent.gate.OUTSIDE_SOURCES`) are the ones the sentinel's
doctrine rule 8 counts (`taintSourceFor` in `gateway/internal/policy/taint.go`).
"""

from __future__ import annotations

import re
from pathlib import Path

from core.agent.gate import OUTSIDE_SOURCES

POLICY = Path(__file__).resolve().parent.parent.parent / "gateway" / "internal" / "policy"


def _constants() -> dict[str, str]:
    """Every `name = "value"` string constant of the policy package."""
    found: dict[str, str] = {}
    for source in POLICY.glob("*.go"):
        if not source.name.endswith("_test.go"):
            found.update(re.findall(r'^\s*(?:const\s+)?(\w+)\s*=\s*"([^"]*)"', source.read_text(encoding="utf-8"), re.MULTILINE))
    return found


def test_core_counts_the_sources_rule_8_counts():
    body = (POLICY / "taint.go").read_text(encoding="utf-8").split("func taintSourceFor(", 1)[1].split("\n}\n", 1)[0]
    constants = _constants()
    named: set[str] = set()
    for case in re.findall(r"^\s*case ([^:]+):", body, re.MULTILINE):
        for word in (w.strip() for w in case.split(",")):
            named.add(word.strip('"') if word.startswith('"') else constants[word])
    assert named == OUTSIDE_SOURCES
    assert "isPluginTool(c.Tool)" in body, "every connector tool is a source on both sides (`gate._outside_tool` counts `mcp__`)"


def test_the_turn_start_posture_is_raised_by_reads_alone_never_by_the_memory_head():
    turns = (POLICY.parent / "server" / "turns.go").read_text(encoding="utf-8")
    posture = (POLICY.parent / "server" / "posture.go").read_text(encoding="utf-8")
    reads = (POLICY / "taint_posture.go").read_text(encoding="utf-8")
    assert "Posture: postureOf(req.TraceID)" in turns
    assert "policy.SessionPostureOf(trace)" in posture.split("func postureOf(", 1)[1].split("\n}\n", 1)[0]
    assert re.search(r'var memoryTaintTools = map\[string\]bool\{"memory_read": true, "memory_search": true\}', reads)
    assert "if !memoryTaintTools[tool] {\n\t\treturn false, true\n\t}" in reads, "every other source is internet, none is memory"
    assert {"memory_read", "memory_search"} <= OUTSIDE_SOURCES


#: Every place in the policy package that records a taint, and where core mirrors it for `gate.outside_seen`. A new call site fails this test until core is taught it.
TAINT_SITES = {
    "taint.go": 3,          # `recordTaint` itself and `RecordRead` (the trace and its parent): the sources of `taintSourceFor`, mirrored as `gate.OUTSIDE_SOURCES` and `mcp__`
    "thread_origin.go": 3,  # an unvouched user row, an unvouched report, a report: `threadorigin.admit`, `events._take_steers`, `gate.THREAD_SOURCES` (`join`)
}


def test_every_place_the_sentinel_records_a_taint_is_one_core_mirrors():
    calls = {}
    for source in POLICY.glob("*.go"):
        if source.name.endswith("_test.go") or source.name == "testhooks.go":
            continue
        text = re.sub(r"func recordTaint(Legs)?\(", "", source.read_text(encoding="utf-8"))
        if found := len(re.findall(r"\brecordTaint(?:Legs)?\(", text)):
            calls[source.name] = found
    assert calls == TAINT_SITES

"""One Tool contract (`core.tools.registry`): a tool's traits are fields of its record, and the loop
branches on them, never on its name.
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

from core.agent import toolbox
from core.agent.loop import mode, toolflag
from core.tools import mcp as mcptools
from core.tools import registry

ROOT = Path(__file__).resolve().parents[2]
SCANNED = ("core/agent", "core/agent/loop")


def _strings(node: ast.AST) -> list[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return [elt.value for elt in node.elts if isinstance(elt, ast.Constant) and isinstance(elt.value, str)]
    return []


def name_comparisons(source: str, tools: frozenset[str]) -> list[tuple[int, str]]:
    """`(line, tool)` for each comparison in `source` of something against a literal naming one of `tools`."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Compare):
            continue
        sides = [node.left, *node.comparators]
        for side in sides:
            for value in _strings(side):
                if value in tools and any(not _strings(other) for other in sides if other is not side):
                    found.append((node.lineno, value))
    return found


def test_no_tool_name_is_compared_in_the_agent_or_the_loop():
    tools = registry.names()
    assert {"bash", "web_fetch", "memory_search", "load_skill", "join", "tool_search"} <= tools
    hits = [f"{path.relative_to(ROOT)}:{line}: {tool!r}"
            for folder in SCANNED for path in sorted((ROOT / folder).rglob("*.py"))
            for line, tool in name_comparisons(path.read_text(encoding="utf-8"), tools)]
    assert hits == [], "a tool's name is compared; read the trait off its record (core.tools.registry) instead:\n" + "\n".join(hits)


def test_the_check_goes_red_on_a_name_comparison():
    tools = frozenset({"bash", "web_search"})
    assert name_comparisons('if call.name == "bash":\n    pass\n', tools) == [(1, "bash")]
    assert name_comparisons('ok = "web_search" != tool\n', tools) == [(1, "web_search")]
    assert name_comparisons('ok = name in ("bash", "x")\n', tools) == [(1, "bash")]
    assert name_comparisons('ok = event == "span"\n', tools) == []


def test_perform_takes_at_most_three_parameters():
    assert len(inspect.signature(toolbox.perform).parameters) <= 3


def test_every_name_set_is_read_off_the_fields():
    assert toolbox.PARALLEL_SAFE == registry.names(parallel_safe=True)
    assert toolbox.PERFORMED_BY_THE_GATEWAY == registry.names(performed_by=registry.GATEWAY)
    assert mode.READ_ONLY == registry.names(read_only=True)
    assert toolflag.MEMORY_TOOLS == registry.names(read_only=True, performed_by=registry.MEMORY)
    assert registry.names(parallel_safe=True) <= registry.names(read_only=True) | registry.names(performed_by=registry.GATEWAY), \
        "a tool that runs beside others only reads, or is a read the gateway performs"


def test_every_tool_perform_answers_is_registered():
    """The names `perform` answered before the registry, each a record it still runs: the memory door's, the toolbox's and `recall_output`."""
    for name in [*toolbox.tool_names(), "get_settings", "set_setting", "recall_output"]:
        tool = registry.get(name)
        assert tool is not None and tool.performed_by in (registry.AGENT, registry.MEMORY, registry.RUNNER, registry.GATEWAY), name
    said = toolbox.perform("tool_search", {}, conn=None, ns="work", cwd=".")
    assert said.reason == "malformed_call"


class _Session:
    down = ""

    def __init__(self) -> None:
        self.calls = []

    def call(self, tool, arguments, *, ticket="", ns=""):
        self.calls.append((tool, arguments, ticket, ns))
        return "the connector's answer"


def test_a_plugin_tool_is_the_same_record(monkeypatch):
    monkeypatch.setattr(mcptools.turn_mod, "answered", lambda plugin, answer: None)
    monkeypatch.setattr(mcptools.turn_mod, "read_posted", lambda *a, **k: True)
    attached, session = mcptools.Attached(), _Session()
    attached._by_tool = {"mcp__fs__read_file": (session, "read_file"), "mcp__fs__write_file": (session, "write_file")}
    attached._reads = {"mcp__fs__read_file"}

    read = attached.tool("mcp__fs__read_file")
    assert isinstance(read, registry.Tool) and read.performed_by == registry.ROOM and read.read_only and not read.parallel_safe
    assert not attached.tool("mcp__fs__write_file").read_only
    assert attached.tool("mcp__other__x") is None and attached.tool(mcptools.SEARCH) is mcptools.SEARCH_TOOL
    assert registry.get(mcptools.SEARCH) is mcptools.SEARCH_TOOL

    result = read.run({"path": "a.md"}, registry.ToolContext(conn=None, ns="work", cwd=".", ticket="tk", span_id="c1"))
    assert result.text == "the connector's answer" and result.reason is None
    assert session.calls == [("read_file", {"path": "a.md"}, "tk", "work")]

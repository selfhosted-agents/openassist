"""What became of a tool call is said once (`core/outcome.py`) and read everywhere: no SQL in `core` asks the `allowed` column what a call came to."""

from __future__ import annotations

import ast
import re
from pathlib import Path

CORE = Path(__file__).resolve().parents[2] / "core"

#: The one derivation, and the one writer that moves `allowed` after the loop recorded a call (the audit fold, which restates `outcome` beside it).
ALLOWED = {"outcome.py", "security/audit.py"}

#: What reads `allowed` as a verdict: a comparison with 0 or 1, a sum or a default over it. `allowed IS NULL` is not one (a call nobody policed).
PREDICATE = re.compile(r"\ballowed\s*(=|!=|<>|<|>)\s*[01]\b|\b(SUM|COUNT|COALESCE|IFNULL)\s*\([^)]*\ballowed\b", re.IGNORECASE)


def _strings(tree: ast.AST):
    """Every string literal that is not a docstring."""
    docs = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            and n.body and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            yield node.lineno, node.value


def test_no_sql_in_core_reads_the_allowed_column_for_what_a_call_came_to():
    found = []
    for path in sorted(CORE.rglob("*.py")):
        relative = path.relative_to(CORE).as_posix()
        if relative in ALLOWED:
            continue
        found += [f"core/{relative}:{line}: {text.strip()[:80]}" for line, text in _strings(ast.parse(path.read_text(encoding="utf-8"))) if PREDICATE.search(text)]
    assert not found, "ask `core.outcome` (REFUSALS, WAITS, PERFORMED and `sql`), not `allowed`:\n" + "\n".join(found)


def test_the_check_sees_what_it_forbids():
    tree = ast.parse('"""allowed = 0 in a docstring"""\nA = "WHERE allowed = 0"\nB = f"x {a} COALESCE(e.allowed, 1) != 0"\nC = "allowed IS NULL"\n')
    assert sorted(text.strip() for _, text in _strings(tree) if PREDICATE.search(text)) == ["COALESCE(e.allowed, 1) != 0", "WHERE allowed = 0"]


def test_a_call_is_recorded_in_one_place_and_the_other_inserts_are_model_calls():
    """`SqliteEventSink.emit` is the one writer of a tool call (it will not write one with no outcome); the loop's two stamps on a resumed leg are model calls."""
    writers = {path.relative_to(CORE).as_posix(): path.read_text(encoding="utf-8").count("INSERT INTO events") for path in CORE.rglob("*.py") if "INSERT INTO events" in path.read_text(encoding="utf-8")}
    assert set(writers) == {"db/events.py", "agent/loop/replay.py"}
    replay = (CORE / "agent/loop/replay.py").read_text(encoding="utf-8")
    assert len(re.findall(r"INSERT INTO events[^;]{0,120}'model_call'", replay)) == replay.count("INSERT INTO events") == 2

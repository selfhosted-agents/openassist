"""What became of a tool call is said once (`core/outcome.py`) and read everywhere: nothing in `core` asks the `allowed` or `status` columns what a call came to."""

from __future__ import annotations

import ast
import re
from pathlib import Path

CORE = Path(__file__).resolve().parents[2] / "core"

#: The one derivation, and the one writer that moves `allowed` and `status` after the loop recorded a call (the audit fold, which restates `outcome` beside it).
DERIVES = {"outcome.py", "security/audit.py"}

#: What reads `allowed` as a verdict: a comparison with 0, 1 or a bound value, `IS 0`, `IN (1)`, `NOT allowed`, or a sum, count, default or extreme over it. `allowed IS NULL` is not one (a call nobody policed).
ALLOWED_SQL = re.compile(
    r"\ballowed\s*(=|!=|<>|<=|>=|<|>)\s*([01]\b|\?)|\ballowed\s+(IS|IS\s+NOT|IN|NOT\s+IN)\s+\(?\s*([01]\b|\?)"
    r"|(?-i:\bNOT)\s+(\w+\.)?allowed\b|\b(SUM|COUNT|COALESCE|IFNULL|MAX|MIN|AVG|TOTAL)\s*\([^)]*\ballowed\b", re.IGNORECASE)
#: The words a tool call's `status` names an outcome by. A comparison of `status` with one, in SQL, is a re-derivation of the call's outcome (a run's, a job's or a card's own `status` says the same words: see `OTHER_STATUS`).
STATUS_WORDS = ("loaded", "parked", "needs_approval", "challenged", "denied", "skipped")
STATUS_SQL = re.compile(rf"\bstatus\s*(=|!=|<>|IN|NOT\s+IN)\s*\(?\s*'({'|'.join(STATUS_WORDS)})'", re.IGNORECASE)

#: Files whose `status` is another table's or a turn's own (a run, a job run, a message, a result), which uses some of the same words: a run `needs_approval`, a job run `skipped`.
OTHER_STATUS = {
    "agent/loop/replay.py", "agent/loop/resume_retry.py", "agent/subagents/escalate.py", "api/v1/approvals.py", "api/v1/chat.py", "api/v1/openai_compat.py",
    "jobs/analyst_rules.py", "jobs/scheduler/daemon.py", "jobs/scheduler/queue.py", "security/approval_queue.py", "security/approvals.py", "sessions/rail.py", "sessions/thread.py",
}


def _strings(tree: ast.AST):
    """Every string literal that is not a docstring."""
    docs = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            and n.body and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            yield node.lineno, node.value


def _named(node: ast.AST, name: str) -> bool:
    """Is this `row["name"]`, `x.name` or `row.get("name")`?"""
    if isinstance(node, ast.Subscript):
        return isinstance(node.slice, ast.Constant) and node.slice.value == name
    if isinstance(node, ast.Attribute):
        return node.attr == name
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get"
            and bool(node.args) and isinstance(node.args[0], ast.Constant) and node.args[0].value == name)


def _constants(node: ast.AST) -> list[object]:
    if isinstance(node, ast.Constant):
        return [node.value]
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return [e.value for e in node.elts if isinstance(e, ast.Constant)]
    return []


def _compares(tree: ast.AST):
    """`(line, source)` of each comparison of a row's `allowed` with 0 or 1, and of a row's `status` with one of `STATUS_WORDS`."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.Compare):
            continue
        sides = [node.left, *node.comparators]
        values = [v for side in sides for v in _constants(side)]
        if any(_named(side, "allowed") for side in sides) and any(isinstance(v, int) and not isinstance(v, bool) and v in (0, 1) for v in values):
            yield node.lineno, "allowed", ast.unparse(node)
        if any(_named(side, "status") for side in sides) and any(v in STATUS_WORDS for v in values):
            yield node.lineno, "status", ast.unparse(node)


def _found(path: Path) -> list[str]:
    relative, tree, found = path.relative_to(CORE).as_posix(), ast.parse(path.read_text(encoding="utf-8")), []
    if relative not in DERIVES:
        found += [f"core/{relative}:{line}: {text.strip()[:80]}" for line, text in _strings(tree) if ALLOWED_SQL.search(text)]
        found += [f"core/{relative}:{line}: {source}" for line, column, source in _compares(tree) if column == "allowed"]
        if relative not in OTHER_STATUS:
            found += [f"core/{relative}:{line}: {text.strip()[:80]}" for line, text in _strings(tree) if STATUS_SQL.search(text)]
            found += [f"core/{relative}:{line}: {source}" for line, column, source in _compares(tree) if column == "status"]
    return found


def test_nothing_in_core_asks_allowed_or_status_what_a_call_came_to():
    found = [line for path in sorted(CORE.rglob("*.py")) for line in _found(path)]
    assert not found, "ask `core.outcome` (REFUSALS, WAITS, PERFORMED, `sql`, `performed`), not `allowed` or `status`:\n" + "\n".join(found)


def test_the_check_sees_what_it_forbids():
    sql = ast.parse('"""allowed = 0 in a docstring"""\nA = "WHERE allowed = 0"\nB = f"x {a} COALESCE(e.allowed, 1) != 0"\nC = "allowed IS NULL"\n'
                    'D = "allowed IN (0)"\nE = "allowed IS 0"\nF = "WHERE NOT allowed"\nG = "MAX(allowed)"\nH = "allowed = ?"\nI = "status = \'challenged\'"\nJ = "it is not allowed"\n')
    allowed = sorted(text.strip() for _, text in _strings(sql) if ALLOWED_SQL.search(text))
    assert allowed == ["COALESCE(e.allowed, 1) != 0", "MAX(allowed)", "WHERE NOT allowed", "WHERE allowed = 0", "allowed = ?", "allowed IN (0)", "allowed IS 0"]
    assert [text for _, text in _strings(sql) if STATUS_SQL.search(text)] == ["status = 'challenged'"]
    python = ast.parse('a = row["allowed"] == 0\nb = step.allowed != 1\nc = row.get("allowed") in (0, 1)\nd = row["allowed"] is None\ne = decision.allowed == True\n'
                       'f = row["status"] == "needs_approval"\ng = row["status"] in ("ok", "error")\nh = line.get("status") != "parked"\n')
    assert [(line, column) for line, column, _ in _compares(python)] == [(1, "allowed"), (2, "allowed"), (3, "allowed"), (6, "status"), (8, "status")]


def test_a_call_is_recorded_in_one_place_and_the_other_inserts_are_model_calls():
    """`SqliteEventSink.emit` is the one writer of a tool call (it will not write one whose outcome is not the one `allowed` and `status` come to); the loop's two stamps on a resumed leg are model calls."""
    writers = {path.relative_to(CORE).as_posix(): path.read_text(encoding="utf-8").count("INSERT INTO events") for path in CORE.rglob("*.py") if "INSERT INTO events" in path.read_text(encoding="utf-8")}
    assert set(writers) == {"db/events.py", "agent/loop/replay.py"}
    replay = (CORE / "agent/loop/replay.py").read_text(encoding="utf-8")
    assert len(re.findall(r"INSERT INTO events[^;]{0,120}'model_call'", replay)) == replay.count("INSERT INTO events") == 2

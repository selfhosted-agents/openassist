"""`core/` keeps no code that branches on one vendor's name."""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

#: The slugs the retired sync ran under. A literal equal to one, or a path or origin built on one, is a vendor branch.
RETIRED_SLUGS = ("gmail", "gcalendar")
_BRANCH = re.compile(r"(?:\A|[/:])(?:" + "|".join(RETIRED_SLUGS) + r")(?:/|\Z)")


def _docstrings(tree: ast.AST) -> set[int]:
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            first = node.body[0] if node.body else None
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                found.add(id(first.value))
    return found


def vendor_strings(source: str) -> list[tuple[int, str]]:
    """Every string constant of `source`, outside docstrings, that names a retired vendor slug as a whole name or a path or origin segment."""
    tree = ast.parse(source)
    skip = _docstrings(tree)
    return [(node.lineno, node.value) for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip
            and _BRANCH.search(node.value.strip().lower())]


def test_no_python_file_of_core_names_a_retired_vendor_slug_in_code():
    offenders = {}
    for path in sorted((ROOT / "core").rglob("*.py")):
        found = vendor_strings(path.read_text(encoding="utf-8"))
        if found:
            offenders[str(path.relative_to(ROOT))] = found
    assert offenders == {}, f'core/ names a vendor in code: {offenders}. A vendor is a consent manifest or a connector'


def test_the_check_fires_on_each_shape_of_branch_it_exists_for():
    """Positive controls, so the walk above cannot pass by finding nothing."""
    for code in ('if slug == "gmail":\n    pass', 'KINDS = ("gcalendar",)', 'PATH = "sources/gmail/"', 'ORIGIN = "connector:gcalendar"',
                 'x = {"gmail": 1}', 'run = connector_job("gmail")'):
        assert vendor_strings(code), code
    for code in ('"""A module that says Gmail in its docstring."""', 'def f():\n    """Reads gmail."""\n', 'x = "gmail.readonly"',
                 'name = "google"', '# gmail in a comment\nx = 1', 'x = "mailbox"'):
        assert vendor_strings(code) == [], code

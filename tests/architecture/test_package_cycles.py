"""The package graph's debt can only shrink, and no `core` package sits outside the layer contract."""

from __future__ import annotations

import ast
import tomllib
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIRST_PARTY = ("core", "hostd")
LAYERS_CONTRACT = "The six layers import only downward"

#: The packages of the largest strongly connected component (function-level imports included).
MAX_CYCLE_PACKAGES = 13
#: Import statements of `core` or `hostd` inside a function body: each one a dependency hidden from
#: a module-level read.
MAX_FUNCTION_LEVEL_IMPORTS = 155
#: The `ignore_imports` lines of every import-linter contract in `pyproject.toml` together (35 after architecture wave 3). A stale line
#: already fails `lint-imports`; this holds a new one to a lowered ceiling.
MAX_IGNORED_IMPORTS = 35
#: Directories under `core/` that hold no Python, so belong to no layer.
NOT_PYTHON = {"ui": "the console's static files"}


#: (importer, the first-party modules one import statement names, inside a function)
Import = tuple[str, list[str], bool]


def _module_name(path: Path) -> str:
    parts = list(path.relative_to(ROOT).with_suffix("").parts)
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def _is_module(name: str) -> bool:
    target = ROOT / name.replace(".", "/")
    return target.is_dir() or target.with_suffix(".py").is_file()


def _targets(node: ast.Import | ast.ImportFrom, module: str, is_package: bool) -> list[str]:
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    base = node.module or ""
    if node.level:
        parts = module.split(".") if is_package else module.split(".")[:-1]
        parts = parts[: len(parts) - (node.level - 1)]
        base = ".".join([*parts, *([node.module] if node.module else [])])
    # `from core import datadir` imports the module `core.datadir`, not the package `core`.
    return [f"{base}.{a.name}" if _is_module(f"{base}.{a.name}") else base for a in node.names]


def _imports() -> Iterator[Import]:
    """One `Import` per first-party import statement in `core` and `hostd`."""
    for top in FIRST_PARTY:
        for path in sorted((ROOT / top).rglob("*.py")):
            module, is_package = _module_name(path), path.name == "__init__.py"
            yield from _walk(ast.parse(path.read_text(encoding="utf-8")), module, is_package, False)


def _walk(node: ast.AST, module: str, is_package: bool, lazy: bool) -> Iterator[Import]:
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.Import | ast.ImportFrom):
            targets = [t for t in _targets(child, module, is_package)
                       if t.split(".")[0] in FIRST_PARTY]
            if targets:
                yield module, targets, lazy
        inner = lazy or isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef)
        yield from _walk(child, module, is_package, inner)


def _package(module: str) -> str:
    parts = module.split(".")
    return "hostd" if parts[0] == "hostd" else ".".join(parts[:2])


def _largest_cycle(edges: dict[str, set[str]]) -> list[str]:
    """Tarjan's strongly connected components, iteratively; the largest one, sorted."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    best: list[str] = []
    for start in sorted(edges):
        if start in index:
            continue
        work = [(start, iter(sorted(edges[start])))]
        index[start] = low[start] = len(index)
        stack.append(start)
        on_stack.add(start)
        while work:
            node, children = work[-1]
            child = next(children, None)
            if child is not None:
                if child not in index:
                    index[child] = low[child] = len(index)
                    stack.append(child)
                    on_stack.add(child)
                    work.append((child, iter(sorted(edges[child]))))
                elif child in on_stack:
                    low[node] = min(low[node], index[child])
                continue
            work.pop()
            if work:
                low[work[-1][0]] = min(low[work[-1][0]], low[node])
            if low[node] == index[node]:
                component = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    component.append(member)
                    if member == node:
                        break
                if len(component) > len(best):
                    best = sorted(component)
    return best


def _contracts() -> list[dict]:
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return config["tool"]["importlinter"]["contracts"]


def _layered() -> set[str]:
    contracts = _contracts()
    contract = next(c for c in contracts if c["name"] == LAYERS_CONTRACT)
    return {name.strip() for layer in contract["layers"]
            for group in layer.split("|") for name in group.split(":")}


def test_the_largest_import_cycle_does_not_grow():
    edges: dict[str, set[str]] = defaultdict(set)
    for importer, imported, _ in _imports():
        source = _package(importer)
        for target in map(_package, imported):
            if target != "core" and source != target:
                edges[source].add(target)
                edges[target]
    cycle = _largest_cycle(edges)
    assert len(cycle) <= MAX_CYCLE_PACKAGES, (
        f"the largest package cycle grew to {len(cycle)} (ceiling {MAX_CYCLE_PACKAGES}): {cycle}")


def test_function_level_imports_do_not_grow():
    lazy = sum(1 for _, _, inside in _imports() if inside)
    assert lazy <= MAX_FUNCTION_LEVEL_IMPORTS, (
        f"{lazy} first-party imports inside functions (ceiling {MAX_FUNCTION_LEVEL_IMPORTS}): "
        "import at module level, or break the cycle that made the import lazy")


def test_the_named_import_exceptions_do_not_grow():
    ignored = sum(len(contract.get("ignore_imports", [])) for contract in _contracts())
    assert ignored <= MAX_IGNORED_IMPORTS, (
        f"{ignored} ignore_imports lines in pyproject.toml (ceiling {MAX_IGNORED_IMPORTS}): point the import the right way, "
        "or give it a port, before naming it as an exception")


def test_every_core_package_is_in_a_layer():
    layered = _layered()
    names = {f"core.{p.stem}" for p in (ROOT / "core").glob("*.py") if p.stem != "__init__"}
    for path in (ROOT / "core").iterdir():
        if not path.is_dir() or path.name.startswith(("_", ".")):
            continue
        if path.name in NOT_PYTHON:
            assert not any(path.rglob("*.py")), f"core/{path.name} holds Python: put it in a layer"
            continue
        names.add(f"core.{path.name}")
    unlisted = sorted(names - layered)
    assert not unlisted, f"not in the layers contract of pyproject.toml: {unlisted}"

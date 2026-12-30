"""The phone is the console at a narrow width: no source asks what device it is on (`docs/specs/phone.md`, "One code path")."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "frontend" / "src"
SHELL = SRC / "kernel" / "shell"
API = ROOT / "core" / "api"

#: Each is a question about the device, not about the window's width. Only the shell may ask one (a width is a media query, and `kernel/lib/useNarrow.ts` asks that).
SNIFFS = re.compile(r"navigator\.userAgent|navigator\.standalone|display-mode|iphone", re.IGNORECASE)
#: A route path that names a device: the phone's door is the console's own, so nothing is mounted under a name for it.
DEVICE_PATH = re.compile(r"phone|mobile", re.IGNORECASE)
#: What a route declaration is: a decorator or call such as `@router.get("/x")` (FastAPI, Starlette), and a frontend row `path: "/x"` or `<Route path="x">`.
VERBS = {"get", "post", "put", "patch", "delete", "head", "options", "websocket", "route", "api_route", "add_api_route", "add_route", "mount"}
FRONTEND_PATH = re.compile(r"""\bpath(?:=\{?|:\s*)["'`]([^"'`]*)["'`]""")
TEXT = {".ts", ".tsx", ".js", ".jsx", ".css", ".py", ".md", ".html"}


def sniffs(text: str) -> list[str]:
    """Every device question `text` asks, spelled as found."""
    return [m.group(0) for m in SNIFFS.finditer(text)]


def _text_files(root: Path):
    return sorted(p for p in root.rglob("*") if p.is_file() and p.suffix in TEXT and "__pycache__" not in p.parts and "node_modules" not in p.parts)


def python_route_paths(source: str) -> list[str]:
    """The first string argument of every call named for an HTTP verb or a route mount: `@router.get("/x")`, `app.add_api_route("/x", ...)`."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in VERBS
                and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
            found.append(node.args[0].value)
    return found


def frontend_route_paths(source: str) -> list[str]:
    return FRONTEND_PATH.findall(source)


def test_the_console_asks_no_device_question_outside_its_shell():
    offenders = {}
    for path in _text_files(SRC):
        if SHELL in path.parents:
            continue
        found = sniffs(path.read_text(encoding="utf-8"))
        if found:
            offenders[str(path.relative_to(ROOT))] = found
    assert offenders == {}, f"frontend/src asks what device it is on outside kernel/shell/: {offenders}. Use a width (a `max-nav:` class, or `useNarrow`)"


def test_the_api_asks_no_device_question_anywhere():
    offenders = {}
    for path in _text_files(API):
        found = sniffs(path.read_text(encoding="utf-8"))
        if found:
            offenders[str(path.relative_to(ROOT))] = found
    assert offenders == {}, f"core/api asks what device it is on: {offenders}. No route, header or rule is keyed on one"


def test_no_route_path_names_a_device():
    paths = {f"openapi {p}" for p in json.loads((ROOT / "contracts" / "openapi.json").read_text(encoding="utf-8"))["paths"]}
    for path in sorted((ROOT / "core").rglob("*.py")):
        paths |= {f"{path.relative_to(ROOT)} {p}" for p in python_route_paths(path.read_text(encoding="utf-8"))}
    for path in _text_files(SRC):
        if path.suffix in {".ts", ".tsx"}:
            paths |= {f"{path.relative_to(ROOT)} {p}" for p in frontend_route_paths(path.read_text(encoding="utf-8"))}
    assert len(paths) > 100, "the walk found almost no routes, so it proves nothing"
    assert [p for p in sorted(paths) if DEVICE_PATH.search(p.split(" ", 1)[1])] == []


def test_the_checks_fire_on_each_shape_they_exist_for():
    """Positive controls, so the walks above cannot pass by finding nothing."""
    for code in ("const ios = /iPhone/.test(navigator.userAgent);", "if (navigator.standalone) {}", "@media (display-mode: standalone) { a { b: c } }", "// an IPHONE"):
        assert sniffs(code), code
    for code in ("const narrow = matchMedia('(width < 47.5rem)').matches;", "the phone's tab bar", "a user agent"):
        assert sniffs(code) == [], code
    assert python_route_paths('@router.get("/v1/phone/push")\ndef f(): ...') == ["/v1/phone/push"]
    assert python_route_paths('app.add_api_route("/mobile", f)') == ["/mobile"]
    assert python_route_paths('x = d.get("key")\nrouter.post("/v1/notes")') == ["key", "/v1/notes"]
    assert frontend_route_paths('{ id: "p", path: "/mobile", order: 1 }') == ["/mobile"]
    assert frontend_route_paths('<Route path="phone" element={x} />') == ["phone"]
    assert all(DEVICE_PATH.search(p) for p in ("/v1/phone/push", "/mobile", "phone", "/app/iPhone"))
    assert not any(DEVICE_PATH.search(p) for p in ("/v1/notes", "/memory/import", "/chat/{id}/watch"))

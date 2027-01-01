"""JSON state has one reader-and-writer: no module takes an `fcntl.flock` or calls `os.replace` itself.

`core/util/jsonstate.py` (the lock, the cache keyed on stat, the atomic replace) is where a file the instance keeps is read and written. Thirteen
modules had each written their own lock and temp-file dance, and the ones that read on every call opened the same file fifty times in a turn.
A module that needs a lock or a rename for something else says why in `EXCEPTIONS`; a row whose call is gone fails, so the list only shrinks.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCAN_ROOTS = ("core", "hostd", "deploy", "tools")
WATCHED = {"fcntl.flock", "os.replace"}

#: The helper itself: `JsonState`'s lock, and `atomic_write_bytes`, the one write every JSON file goes through.
THE_HELPER = {
    ("core/util/jsonstate.py", "fcntl.flock"): "the lock every read-modify-write takes (`file_lock`)",
    ("core/util/atomic.py", "os.replace"): "the temp file, fsync and rename `JsonState.write` is made of; the one place a file lands whole",
}

#: `(file, call)` -> why the call is not JSON state and so stays where it is.
EXCEPTIONS: dict[tuple[str, str], str] = {
    ("core/security/vault.py", "os.replace"): "the vault's own entry swap: its audit row is written between the temp file and the rename, and a refused row must leave the old entry whole",
    ("core/security/vault_audit.py", "fcntl.flock"): "the vault's hash-chained audit trail: an append-only log whose tail read and append hold the lock on the OPEN trail, not a file replaced whole",
    ("core/memory/adapters/safe_write.py", "fcntl.flock"): "a note's write lock, non-blocking with a timeout, on a descriptor opened relative to the notes root (no path is followed)",
    ("core/memory/adapters/safe_write.py", "os.replace"): "a note lands by a rename relative to a directory descriptor, after its sha was checked; not a JSON file and not by path",
    ("core/rooms/adapters/datalock.py", "fcntl.flock"): "one broker per data directory: a non-blocking lock held for the life of the process, never a read-modify-write",
    ("hostd/restart.py", "fcntl.flock"): "one hostd per spend ledger: a non-blocking lock held for the life of the process, never a read-modify-write",
    ("core/db/update.py", "os.replace"): "a SQLite backup lands under its final name once it is whole; a database, not JSON state",
    ("deploy/attack_rates.py", "os.replace"): "a report a script writes for a reader at the end of a run; no instance state, no second writer",
    ("tools/injection_grid/score.py", "os.replace"): "a report a script writes for a reader at the end of a run; no instance state, no second writer",
}


def uses(source: str) -> set[str]:
    """Which of `WATCHED` this source calls, under any spelling of the import (`import fcntl as f`, `from os import replace`)."""
    tree = ast.parse(source)
    modules: dict[str, str] = {}
    bare: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update({(a.asname or a.name): a.name for a in node.names if a.name in {"os", "fcntl"}})
        elif isinstance(node, ast.ImportFrom) and node.module in {"os", "fcntl"} and not node.level:
            bare.update({(a.asname or a.name): f"{node.module}.{a.name}" for a in node.names if f"{node.module}.{a.name}" in WATCHED})
    found: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id in modules:
            found.add(f"{modules[func.value.id]}.{func.attr}")
        elif isinstance(func, ast.Name) and func.id in bare:
            found.add(bare[func.id])
    return found & WATCHED


def calls() -> set[tuple[str, str]]:
    found = set()
    for base in SCAN_ROOTS:
        for path in sorted((ROOT / base).rglob("*.py")):
            if {".venv", "node_modules", "__pycache__"} & set(path.parts):
                continue
            found |= {(path.relative_to(ROOT).as_posix(), call) for call in uses(path.read_text(encoding="utf-8"))}
    return found


def test_no_module_takes_a_lock_or_replaces_a_file_itself_outside_the_helper_and_the_named_exceptions():
    stray = sorted(calls() - set(THE_HELPER) - set(EXCEPTIONS))
    assert not stray, (f"{stray} take a lock or rename a file by hand. Read and write a JSON file through `core.util.jsonstate.JsonState` "
                       "(`file_lock` for a lock alone); if the call is not JSON state, name it in EXCEPTIONS with the reason.")


def test_every_row_still_names_a_call_that_is_made():
    gone = sorted((set(THE_HELPER) | set(EXCEPTIONS)) - calls())
    assert not gone, f"{gone} no longer make that call: delete the row."


def test_the_scan_sees_every_spelling_of_the_calls():
    for source in ("import fcntl\nfcntl.flock(fd, fcntl.LOCK_EX)\n", "import os\nos.replace(a, b)\n", "import os as o\no.replace(a, b)\n",
                   "from os import replace\nreplace(a, b)\n", "from fcntl import flock as lock\nlock(fd, 2)\n",
                   "def f():\n    import fcntl\n    fcntl.flock(fd, 2)\n"):
        assert uses(source), source
    for source in ("import os\nos.rename(a, b)\n", "text.replace('a', 'b')\n", "from pathlib import Path\nPath(a).replace(b)\n",
                   "import fcntl\nfcntl.fcntl(fd, 1)\n", "import os\nos.environ.get('x')\n"):
        assert not uses(source), source

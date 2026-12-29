"""A delete in console or hostd code names where it is safe, or goes through `core/util/rootfd.py`."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCAN_ROOTS = ("core", "hostd")
_OS = {"unlink", "remove", "rmdir", "removedirs"}
_METHODS = {"unlink", "rmdir"}

_LEAF = ("a file directly under a volume root the agent cannot replace (`/data`, `/audit`) or one the operator named: `unlink` removes a link at "
         "the leaf and never follows it")
_PRIVATE_TMP = "the console's own `mkdtemp` under `/tmp`, a private tmpfs of a `read_only` container (compose): no mount of the agent's reaches it"
_OWN_TEMP = "the temporary name this call just made beside its target, removed by that name"
_CONSOLE_ONLY = "the `policy` volume, which the agent mounts read-only: only the console writes it"
_RUNNER_HOMES = ("a run's home under the runner's `/workspace`, a tmpfs of a `read_only` container with no volume: a link a run plants can reach "
                 "only that container's own files, and Linux's `rmtree` deletes relative to a folder handle")

#: `(file, function, call)` -> why the delete cannot be walked onto another volume by a link the agent planted.
_BACKUP_SCRATCH = "the snapshot's own scratch file, in a temporary folder this process made and no other process knows of"
JUSTIFIED: dict[tuple[str, str, str], str] = {
    ("core/db/backup/snapshot.py", "copy_database", "unlink"): _BACKUP_SCRATCH,
    ("core/db/backup/snapshot.py", "write", "unlink"): _BACKUP_SCRATCH,
    ("core/db/backup/snapshot.py", "settle", "unlink"): ("`deploy/restore.sh` with the stack down, in the four volumes it restores, none of "
                                                         "which the agent can write; a link is skipped, never followed"),
    ("core/skills/grants.py", "_set_pins", "unlink"): _CONSOLE_ONLY,
    ("core/sandbox/runner/protocol.py", "_fresh_dir", "unlink"): _RUNNER_HOMES + "; a link there is removed at the leaf, never followed",
    ("core/sandbox/runner/protocol.py", "_fresh_dir", "rmtree"): _RUNNER_HOMES + "; `rmtree` is reached only once the path is not a link",
    ("core/sandbox/runner/protocol.py", "run_home", "rmtree"): _RUNNER_HOMES + ": an idle run's home, by its digest name",
    ("core/sandbox/runner/server.py", "handle_put", "unlink"): _RUNNER_HOMES + "; a download that did not finish, a file in `sources/` whose own name and folder were "
                                                         "checked not to be links just before, and `unlink` removes a link at the leaf",
    ("core/sandbox/runner/unpack.py", "_unpack", "rmtree"): _RUNNER_HOMES + ": the `mkdtemp` folder this call just made beside `sources/`, removed when the unpack fails",
    ("core/sandbox/runner/unpack.py", "_unpack", "unlink"): _RUNNER_HOMES + "; the archive just unpacked, a file whose real path was checked under `sources/`",
    ("core/sandbox/runner/unpack.py", "_drop_links_out", "unlink"): _RUNNER_HOMES + "; a link this call made in its own `mkdtemp` folder, removed at the leaf",
    ("core/sandbox/host.py", "HostSandbox.put", "unlink"): ("the host lane's own run folder, where `fetch_source` just wrote this file; `unlink` removes a "
                                                            "link at the leaf and never follows it"),
    ("core/api/door.py", "_forget_the_bridge_token", "unlink"): _LEAF,
    ("core/api/v1/_base.py", "_forget_legacy", "unlink"): _LEAF,
    ("core/api/v1/notes.py", "_unpacked", "rmtree"): _PRIVATE_TMP,
    ("core/api/v1/notes.py", "_imported", "rmtree"): _PRIVATE_TMP,
    ("core/cli/memory_import.py", "run", "rmtree"): "the CLI's own `mkdtemp` scratch folder, made and removed by the same call",
    ("core/db/backup/folder.py", "MountedFolder.remove", "unlink"): "the backup folder, a volume the owner names and the agent does not mount",
    ("core/db/backup/folder.py", "MountedFolder.drop_note", "unlink"): "the backup folder, a volume the owner names and the agent does not mount",
    ("core/inference/modelcache.py", "_write", "unlink"): _OWN_TEMP + ", directly under the data root",
    ("core/plugins/adapters/pending.py", "PendingFiles.clear", "unlink"): _CONSOLE_ONLY,
    ("core/plugins/adapters/pending.py", "PendingFiles.clear_all", "unlink"): _CONSOLE_ONLY,
    ("core/plugins/adapters/policystore.py", "PolicyStore.forget_postures", "unlink"): _CONSOLE_ONLY,
    ("core/plugins/adapters/policystore.py", "PolicyStore.remove", "unlink"): _CONSOLE_ONLY,
    ("core/plugins/adapters/policystore.py", "PolicyStore.remove", "rmtree"): _CONSOLE_ONLY,
    ("core/security/previews.py", "_forget", "unlink"): "the held-action spool under `/audit`, a volume the agent does not mount",
    ("core/security/previews.py", "sweep_held", "unlink"): "the held-action spool under `/audit`, a volume the agent does not mount",
    ("core/security/vault.py", "LocalEncryptedStore._commit", "unlink"): _OWN_TEMP + " in the vault folder, which only hostd mounts",
    ("core/tools/overlay.py", "_clear_key", "unlink"): _CONSOLE_ONLY,
    ("core/tools/overlay.py", "_write_key", "unlink"): _CONSOLE_ONLY,
    ("core/tools/overlay.py", "set_aside_key", "unlink"): _CONSOLE_ONLY,
    ("core/util/atomic.py", "atomic_write_bytes", "unlink"): _OWN_TEMP,
    ("core/util/hops.py", "bind_over", "remove"): _OWN_TEMP + " (a socket) in the callee's own hop directory",
}


def deletes(source: str) -> set[tuple[str, str]]:
    """`(enclosing function, call)` for every delete in `source` that is not relative to a handle."""
    tree = ast.parse(source)
    names = _Names(tree)
    found: set[tuple[str, str]] = set()

    def visit(node: ast.AST, scope: tuple[str, ...]) -> None:
        for child in ast.iter_child_nodes(node):
            inner = scope + (child.name,) if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) else scope
            if isinstance(child, ast.Call) and (name := names.delete_of(child)) and not _relative_to_a_handle(child):
                found.add((".".join(scope), name))
            visit(child, inner)

    visit(tree, ())
    return found


def _relative_to_a_handle(call: ast.Call) -> bool:
    """`dir_fd=fd`: a name or an expression. `dir_fd=None` and `dir_fd=3` are not a handle that was opened without following a link."""
    return any(k.arg == "dir_fd" and not isinstance(k.value, ast.Constant) for k in call.keywords)


class _Names:
    """What this file calls `os`, `Path`, and the deletes it imported by name, from its own imports."""

    def __init__(self, tree: ast.AST) -> None:
        self.os, self.pathlib, self.path, self.bare = {"os"}, {"pathlib"}, {"Path"}, {"rmtree": "rmtree"}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    {"os": self.os, "pathlib": self.pathlib}.get(alias.name, set()).add(alias.asname or alias.name)
            elif isinstance(node, ast.ImportFrom) and node.module == "pathlib":
                self.path |= {a.asname or a.name for a in node.names if a.name == "Path"}
            elif isinstance(node, ast.ImportFrom) and node.module in ("os", "shutil"):
                wanted = _OS if node.module == "os" else {"rmtree"}
                self.bare |= {a.asname or a.name: a.name for a in node.names if a.name in wanted}

    def _is_path_class(self, node: ast.expr) -> bool:
        return (isinstance(node, ast.Name) and node.id in self.path) or (
            isinstance(node, ast.Attribute) and node.attr == "Path" and isinstance(node.value, ast.Name) and node.value.id in self.pathlib)

    def delete_of(self, call: ast.Call) -> str | None:
        func = call.func
        if isinstance(func, ast.Name):
            return self.bare.get(func.id)
        if not isinstance(func, ast.Attribute):
            return None
        if func.attr == "rmtree":
            return "rmtree"
        if isinstance(func.value, ast.Name) and func.value.id in self.os and func.attr in _OS:
            return func.attr
        if func.attr in _METHODS and (not call.args or self._is_path_class(func.value)):
            return func.attr
        return None


def found_in_tree() -> dict[tuple[str, str, str], None]:
    seen: dict[tuple[str, str, str], None] = {}
    for base in SCAN_ROOTS:
        for path in sorted((ROOT / base).rglob("*.py")):
            relative = path.relative_to(ROOT).as_posix()
            for scope, name in sorted(deletes(path.read_text(encoding="utf-8"))):
                seen[(relative, scope, name)] = None
    return seen


def test_every_delete_is_relative_to_a_handle_or_named_with_the_reason_it_is_safe():
    found = set(found_in_tree())
    unexplained = sorted(found - set(JUSTIFIED) - {key for key in found if key[0] == "core/util/rootfd.py"})
    assert not unexplained, (
        "a delete that follows a path: use `core/util/rootfd.py` (open the folder once, delete relative to the handle), or, if no agent-writable "
        f"folder is on the path, add a row to JUSTIFIED saying why: {unexplained}")


def test_a_justified_row_names_a_delete_that_is_still_there():
    stale = sorted(set(JUSTIFIED) - set(found_in_tree()))
    assert not stale, f"a row whose delete is gone: remove it ({stale})"
    assert all(len(why) > 20 for why in JUSTIFIED.values())


def test_the_scan_sees_every_spelling_of_a_delete():
    for source in ("import shutil\nshutil.rmtree(p)\n", "from shutil import rmtree\nrmtree(p)\n", "from shutil import rmtree as gone\ngone(p)\n",
                   "import os\nos.unlink(p)\n", "import os\nos.remove(p)\n", "import os\nos.rmdir(p)\n", "import os\nos.removedirs(p)\n",
                   "import os as _os\n_os.unlink(p)\n", "from os import unlink\nunlink(p)\n", "from os import remove as rm\nrm(p)\n",
                   "p.unlink()\n", "p.unlink(missing_ok=True)\n", "p.rmdir()\n", "(a / b).unlink()\n",
                   "import pathlib\npathlib.Path.unlink(p)\n", "import pathlib as pl\npl.Path.rmdir(p)\n", "from pathlib import Path\nPath.unlink(p)\n",
                   "from pathlib import Path as P\nP.unlink(p, missing_ok=True)\n",
                   "import os\nos.unlink(name, dir_fd=None)\n", "import os\nos.unlink(name, dir_fd=3)\n", "shutil.rmtree(name, dir_fd=None)\n"):
        assert deletes(source), source
    for source in ("import os\nos.unlink(name, dir_fd=fd)\n", "shutil.rmtree(name, dir_fd=fd)\n", "from os import unlink\nunlink(name, dir_fd=fd)\n",
                   "import os as _os\n_os.remove(name, dir_fd=below)\n", "goals.unlink(goal_id, session_id)\n", "items.remove(x)\n",
                   "import os\nos.path.exists(p)\n", "remove(x)\n", "unlink(x)\n"):
        assert not deletes(source), source


def test_the_scan_keys_a_delete_by_the_function_it_sits_in():
    assert deletes("class A:\n    def forget(self):\n        self.p.unlink()\n") == {("A.forget", "unlink")}
    assert deletes("def outer():\n    def inner():\n        os.remove(p)\n") == {("outer.inner", "remove")}

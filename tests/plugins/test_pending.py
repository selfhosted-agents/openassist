"""`<policy dir>/pending/<name>.json` (`docs/specs/plugins.md`): the source an install room is admitted from."""

from __future__ import annotations

import ast
import copy
from pathlib import Path

import pytest

from core import datadir
from core.plugins.adapters import checked, pending, policystore
from core.workload.canonical import sha256_of
from tests.plugins import widgets
from tests.plugins.test_policy_store import sealed
from tests.plugins.catalog import lay

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture
def staged(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_POLICY_DIR", str(tmp_path / "policy"))
    return pending.console_writer()


def file_of(staged_files: pending.PendingFiles, name: str = "widgets") -> Path:
    return staged_files.root / f"{name}.json"


def test_a_staged_source_reads_back_as_the_entry_and_the_digest_the_checked_list_would_give(staged, tmp_path):
    staged.stage("widgets", widgets.entry_dict())
    got = pending.read("widgets")
    listing = lay(tmp_path / "checked", widgets.entry_dict())
    assert got is not None and got == checked.load(listing)["widgets"]
    assert got.source_digest == sha256_of(widgets.entry_dict()), "the digest is the hash of the entry, so a room ticketed on it is the same room"


def test_a_bundled_entry_staged_reads_back_with_the_digest_the_list_gives_it_source_included(staged, tmp_path, monkeypatch):
    """The console and the broker are two processes with one shipped tree: both hash the entry and the bundled source it is built from, or a room ticketed on one would be refused by the other."""
    package = tmp_path / "plugins" / "widget-kit" / "widget_kit"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("VALUE = 1\n", encoding="utf-8")
    monkeypatch.setattr(datadir, "shipped_root", lambda: tmp_path)
    row = widgets.entry_dict()
    row["block"]["servers"]["widgets"]["image"] = {"kind": "bundled", "ref": "widget-kit", "extra": ["httpx==0.28.1"]}
    shipped = checked.load(lay(tmp_path / "checked", row), plugins=tmp_path / "plugins")["widgets"]
    staged.stage("widgets", dict(shipped.raw))
    got = pending.read("widgets")
    assert got is not None and got.source_digest == shipped.source_digest != sha256_of(shipped.raw)


def test_it_is_a_sealed_file_beside_the_plugin_store_and_not_in_it(staged):
    staged.stage("widgets", widgets.entry_dict())
    text = file_of(staged).read_text(encoding="utf-8")
    assert text == sealed({"version": 1, "entry": widgets.entry_dict()}), "the connector store's format: a body and the hash of its bytes"
    assert staged.root.parent == datadir.policy_dir() and staged.root.name == "pending"
    assert policystore.files().names() == (), "a source that is only staged is not a connector, off or on"


def test_a_source_is_read_again_at_every_call_and_gone_once_cleared(staged):
    staged.stage("widgets", widgets.entry_dict())
    moved = copy.deepcopy(widgets.entry_dict())
    moved["launch"]["mcpServers"]["widgets"]["args"] = ["--stdio", "--debug"]
    staged.stage("widgets", moved)
    assert pending.read("widgets").source_digest == sha256_of(moved)
    staged.clear("widgets")
    staged.clear("widgets")
    assert pending.read("widgets") is None and not file_of(staged).exists()


def test_clearing_all_removes_every_source_and_nothing_else(staged):
    staged.stage("widgets", widgets.entry_dict())
    staged.stage("gadgets", widgets.entry_dict("gadgets"))
    (staged.root / "notes.txt").write_text("kept")
    staged.clear_all()
    assert pending.read("widgets") is None and pending.read("gadgets") is None
    assert (staged.root / "notes.txt").read_text() == "kept"


@pytest.mark.parametrize("why, make", {
    "a torn file": lambda path: path.write_text("{torn"),
    "a file off its hash": lambda path: path.write_text(path.read_text().replace("widgets-mcp", "evil-mcp")),
    "an empty file": lambda path: path.write_text(""),
    "a body that is not an object": lambda path: path.write_text(sealed([widgets.entry_dict()])),
    "another version": lambda path: path.write_text(sealed({"version": 2, "entry": widgets.entry_dict()})),
    "a key it does not name": lambda path: path.write_text(sealed({"version": 1, "entry": widgets.entry_dict(), "tier": "low"})),
    "an entry that is not an entry": lambda path: path.write_text(sealed({"version": 1, "entry": {"name": "widgets"}})),
    "another connector's entry": lambda path: path.write_text(sealed({"version": 1, "entry": widgets.entry_dict("gadgets")})),
    "a hostile launch put under a whole hash": lambda path: path.write_text(sealed({"version": 1, "entry": {
        **widgets.entry_dict(), "launch": {"mcpServers": {"widgets": {"command": "sh", "args": ["-c", "x"]}}}}})),
}.items())
def test_a_source_that_is_not_whole_is_no_source_and_a_reader_never_raises(staged, why, make):
    staged.stage("widgets", widgets.entry_dict())
    make(file_of(staged))
    assert pending.read("widgets") is None, why


def test_a_source_nobody_staged_and_a_name_that_is_not_a_plugins_read_as_none(staged):
    assert pending.read("widgets") is None
    for name in ("../widgets", "vault", "", "Widgets", "a/b"):
        assert pending.read(name) is None


@pytest.mark.parametrize("name, raw", [("gadgets", widgets.entry_dict()), ("widgets", {"name": "widgets"}), ("../x", widgets.entry_dict("x")),
                                       ("vault", widgets.entry_dict("vault"))])
def test_the_console_stages_only_an_entry_of_the_name_it_is_staged_under(staged, name, raw):
    with pytest.raises(ValueError):
        staged.stage(name, raw)
    assert not staged.root.exists() or list(staged.root.glob("*")) == []


def test_the_writer_is_named_by_the_console_alone():
    """Nothing that reads a staged source can write one: hostd, the rooms broker."""
    named = set()
    for tree_root in ("core", "hostd"):
        for path in (REPO / tree_root).rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
            if used & {"PendingFiles", "console_writer"}:
                named.add(str(path.relative_to(REPO)))
    assert named == {"core/plugins/adapters/pending.py", "core/api/v1/plugins_install.py", "core/api/door.py"}

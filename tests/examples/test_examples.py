"""The three examples a plugin author copies (`examples/`): each validates clean through the CLI."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from pathlib import Path

import pytest

from core.cli import plugins as cli
from core.cli import plugins_author as author
from core.plugins.domain import tarball

ROOT = Path(__file__).resolve().parents[2] / "examples"
PINNED = {
    "hello-plugin": "a83823e50994c014a0bdcbfcca40959aeba3f156b8e652dea0f8546fbcc39590",
    "hello-skill": "2127e5edfa4e5524bc99d507bd3f1b2e618b8d4eafe91104b44a78572190fde7",
    "hello-space": "0531c081047091d66c01708a530ff0010997dc67ffa25c656126e62c44e6e8de",
}


def run(action: str, target: str, **more: object) -> int:
    return cli._cmd_plugins(argparse.Namespace(**{"action": action, "target": target, "out": None, "folder": None, "mode": None, "yes": False,
                                                  "json": False, **more}))


@pytest.mark.parametrize("name", sorted(PINNED))
def test_each_example_validates_clean_and_says_the_card(name, capsys):
    assert run("validate", str(ROOT / name)) == 0
    said = capsys.readouterr().out
    assert f"ok  sha256 {PINNED[name]}" in said and "The card the owner will see:" in said


@pytest.mark.parametrize("name", sorted(PINNED))
def test_each_example_packs_to_its_pinned_hash_and_only_the_files_the_format_defines(name, tmp_path, capsys):
    assert run("pack", str(ROOT / name), out=str(tmp_path)) == 0
    (made,) = tmp_path.glob("*.tgz")
    data = made.read_bytes()
    assert made.name == f"{name}-0.1.0.tgz" and hashlib.sha256(data).hexdigest() == PINNED[name]
    files = tarball.unpack(data, PINNED[name])
    assert not any(path.startswith((".vscode/", ".gitattributes")) for path in files) and "plugin.json" in files
    said = capsys.readouterr().out
    assert f"sha256 {PINNED[name]}" in said and f"{len(files['plugin.json']):>8}  plugin.json" in said, "the files and sizes are listed first"


@pytest.mark.parametrize("name", sorted(PINNED))
def test_pack_is_deterministic_across_two_runs(name):
    assert tarball.pack(author.collect(ROOT / name).files) == tarball.pack(author.collect(ROOT / name).files)


BROKEN = {
    "hello-plugin": ("io.openassist/permissions.json", lambda d: d["servers"]["everything"].update(hosts=["Not A Host"]),
                     "io.openassist/permissions.json: servers.everything.hosts: is not a bare host name"),
    "hello-skill": ("skills/greet/SKILL.md", None, "skills/greet/SKILL.md: name: is not the name of its folder (write name: greet"),
    "hello-space": ("io.openassist/space.json", lambda d: d.update(icon="Not An Icon"), "io.openassist/space.json: icon: is not a lowercase icon name (write a name such as user)"),
}


@pytest.mark.parametrize("name", sorted(BROKEN))
def test_a_broken_copy_of_each_example_names_the_file_and_the_field(name, tmp_path, capsys):
    copy = tmp_path / name
    shutil.copytree(ROOT / name, copy)
    path, change, line = BROKEN[name]
    if change is None:
        (copy / path).write_text("---\nname: hello\ndescription: Say hi.\n---\n")
    else:
        doc = json.loads((copy / path).read_text())
        change(doc)
        (copy / path).write_text(json.dumps(doc))
    assert run("validate", str(copy)) == 1
    lines = capsys.readouterr().out.splitlines()
    lines = [x for x in lines if not x.startswith("Not in the package")]
    assert lines[0] == "1 problem:" and lines[1].strip().startswith(line) and lines[1].endswith(")")
    assert run("pack", str(copy)) == 1, "a folder that does not validate is not packed"


def test_lint_is_validate_under_its_other_name(capsys):
    assert run("lint", str(ROOT / "hello-plugin")) == 0 and PINNED["hello-plugin"] in capsys.readouterr().out


def test_pin_downloads_validates_and_prints_the_source_line(monkeypatch, capsys):
    data = tarball.pack(author.collect(ROOT / "hello-plugin").files)
    url = "https://codeload.github.com/example/hello-plugin/tar.gz/refs/tags/v0.1.0"
    monkeypatch.setattr(author, "_download", lambda got: data if got == url else b"")
    assert run("pin", url) == 0
    assert f"package:{url}#sha256={PINNED['hello-plugin']}" in capsys.readouterr().out


@pytest.mark.parametrize("url, words", [
    ("http://example.org/x.tgz", "https://"),
    ("https://example.org/x.tgz?sig=1", "no port, query or userinfo"),
])
def test_pin_refuses_a_url_the_console_cannot_fetch_before_downloading(url, words, monkeypatch, capsys):
    monkeypatch.setattr(author, "_download", lambda got: pytest.fail("downloaded"))
    assert run("pin", url) == 1
    out = capsys.readouterr().out
    assert f"{url}: (url): " in out and words in out


def test_pin_says_a_redirect_is_not_followed_and_where_a_tags_tarball_is(monkeypatch, capsys):
    def redirected(url: str) -> bytes:
        raise ValueError(f"answers with a redirect (HTTP 302), and the console's fetch follows none (pin the address that answers 200; a GitHub tag's "
                         f"tarball does at {author._CODELOAD})")
    monkeypatch.setattr(author, "_download", redirected)
    assert run("pin", "https://github.com/example/x/releases/download/v1/x.tgz") == 1
    out = capsys.readouterr().out
    assert "(url): answers with a redirect (HTTP 302)" in out and "codeload.github.com" in out


def test_examples_name_no_host_secret_or_folder():
    for name in PINNED:
        for path in (ROOT / name).rglob("permissions.json"):
            server = json.loads(path.read_text())["servers"]["everything"]
            assert server["hosts"] == [] and "secrets" not in server and server["capabilities"] == {"memory": "none", "files": []}


@pytest.fixture
def folder(tmp_path):
    copy = tmp_path / "pkg"
    shutil.copytree(ROOT / "hello-skill", copy)
    return copy


def test_pack_leaves_out_every_file_the_format_does_not_define_and_says_which(folder, tmp_path, capsys):
    for name, body in ((".env", "TOKEN=x"), (".npmrc", "//registry/:_authToken=x"), ("id_rsa", "key"), ("notes.txt", "x")):
        (folder / name).write_text(body)
    (folder / "node_modules" / "x").mkdir(parents=True)
    (folder / "node_modules" / "x" / "index.js").write_text("x")
    (folder / ".git").mkdir()
    (folder / ".git" / "config").write_text("x")
    got = author.collect(folder)
    assert sorted(got.files) == ["README.md", "io.openassist/permissions.json", "mcp.json", "plugin.json", "skills/greet/SKILL.md"]
    assert {".env", ".npmrc", "id_rsa", "notes.txt", "node_modules/", ".git/"} <= set(got.left_out) and got.refused == ()
    assert run("pack", str(folder), out=str(tmp_path)) == 0
    assert hashlib.sha256(next(tmp_path.glob("*.tgz")).read_bytes()).hexdigest() == PINNED["hello-skill"]
    assert "Left out" in capsys.readouterr().out


@pytest.mark.parametrize("path", ["skills/greet/.env", "skills/greet/id_ed25519", "io.openassist/server.pem", "skills/greet/node_modules/x.js",
                                  "skills/greet/.git/config", "skills/greet/credentials.json", "io.openassist/.DS_Store"])
def test_pack_refuses_a_dotfile_or_a_secret_shaped_name_under_the_formats_paths(path, folder, tmp_path, capsys):
    (folder / path).parent.mkdir(parents=True, exist_ok=True)
    (folder / path).write_text("secret")
    assert run("pack", str(folder), out=str(tmp_path)) == 1 and list(tmp_path.glob("*.tgz")) == []
    out = capsys.readouterr().out
    assert "Not packed" in out and "which pack never ships" in out


def test_pack_never_follows_a_link(folder, tmp_path, capsys):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "SKILL.md").write_text("---\nname: away\ndescription: x\n---\n")
    (folder / "skills" / "away").symlink_to(outside, target_is_directory=True)
    (folder / "skills" / "greet" / "linked.md").symlink_to(outside / "SKILL.md")
    got = author.collect(folder)
    assert not any("away" in path or "linked" in path for path in got.files)
    assert sorted(p.file for p in got.refused) == ["skills/away", "skills/greet/linked.md"]
    assert run("pack", str(folder), out=str(tmp_path / "x")) == 1


def test_a_tgz_written_inside_the_folder_is_not_packed_again(folder):
    first = tarball.pack(author.collect(folder).files)
    (folder / "hello-skill-0.1.0.tgz").write_bytes(first)
    assert tarball.pack(author.collect(folder).files) == first


def test_validate_json_is_one_object_a_ci_reads(capsys, tmp_path):
    assert run("validate", str(ROOT / "hello-plugin"), json=True) == 0
    got = json.loads(capsys.readouterr().out)
    assert got["ok"] is True and got["sha256"] == PINNED["hello-plugin"] and got["problems"] == [] and got["card"]
    copy = tmp_path / "bad"
    shutil.copytree(ROOT / "hello-plugin", copy)
    (copy / "plugin.json").write_text("{")
    assert run("validate", str(copy), json=True) == 1
    got = json.loads(capsys.readouterr().out)
    assert got["ok"] is False and got["problems"][0]["file"] == "plugin.json" and got["card"] == []


def test_the_readme_says_how_the_owner_is_protected():
    said = (ROOT / "hello-plugin" / "README.md").read_text()
    assert "The manifest is read without running any connector code." in said
    assert "Listed is not audited: the checked list vouches for the pin and the declared reach, not for the server's code." in said


def test_pack_makes_a_missing_out_folder_and_says_plainly_when_it_cannot(tmp_path, capsys):
    assert run("pack", str(ROOT / "hello-plugin"), out=str(tmp_path / "dist" / "deep")) == 0
    assert (tmp_path / "dist" / "deep" / "hello-plugin-0.1.0.tgz").is_file()
    capsys.readouterr()
    blocker = tmp_path / "a-file"
    blocker.write_text("not a folder", encoding="utf-8")
    assert run("pack", str(ROOT / "hello-plugin"), out=str(blocker / "dist")) == 1
    said = capsys.readouterr().out
    assert "Not packed:" in said and "could not be written" in said and "Traceback" not in said

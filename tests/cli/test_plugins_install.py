"""`openassist plugins install <source>`: `seed` for any source the console installs from."""

from __future__ import annotations

import argparse
from typing import Any

import pytest

from core.cli import plugins as cli
from core.spaces.app.route import card
from core.spaces.domain.manifest import parse_entry

SOURCE = "package:https://downloads.example.org/gadgets-1.0.0.tgz#sha256=" + "ab" * 32
CARD = card(parse_entry({"name": "gadgets", "space": {"name": "gadgets", "title": "Gadgets", "icon": "box", "memory": {"area": "gadgets"}}}), SOURCE)


class Console:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any]] = []

    def __call__(self, method: str, path: str, bearer: str, body: dict[str, Any] | None = None) -> Any:
        self.calls.append((method, path, body))
        if path == "/plugins/install":
            return {"job": "j1"}
        if path == "/plugins/install/j1":
            return {"state": "needs_accept", "card_id": 7, "step": "card"}
        if path == "/approvals/7":
            return {"pending": True, "preview_verified": True, "content_sha256": "c" * 64, "preview": {"plugin": CARD}}
        if path == "/approvals/7/decide":
            return {"status": "installed", "output": "Each tool is set as its card showed."} if body and body["decision"] == "approve" else {}
        raise AssertionError(path)


@pytest.fixture
def console(monkeypatch) -> Console:
    fake = Console()
    monkeypatch.setattr(cli, "_call", fake)
    monkeypatch.setattr(cli, "api_token", lambda: "bearer")
    return fake


def run(source: str, *, yes: bool = False, folder: str | None = None, mode: str | None = None) -> int:
    return cli._cmd_plugins(argparse.Namespace(action="install", target=source, out=None, folder=folder, mode=mode, yes=yes, json=False))


class Terminal:
    def isatty(self) -> bool:
        return True


@pytest.fixture
def at_terminal(monkeypatch):
    monkeypatch.setattr(cli.sys, "stdin", Terminal())


def test_a_package_source_goes_through_the_card_and_the_owners_typed_yes(console, at_terminal, monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda _: "y")
    assert run(SOURCE) == cli.OK
    assert console.calls[0] == ("POST", "/plugins/install", {"source": SOURCE})
    assert console.calls[-1] == ("POST", "/approvals/7/decide", {"decision": "approve", "content_sha256": "c" * 64})
    out = capsys.readouterr().out
    assert "Install the space" in out
    assert "is installed. Each tool is set as its card showed." in out, "the console's line carries no subject now: the terminal names what was installed"


@pytest.mark.parametrize("source", [SOURCE, "registry:io.example/gadgets"])
def test_yes_never_answers_a_card_nobody_reviewed(source, console, at_terminal, monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("asked"))
    assert run(source, yes=True) == cli.REFUSED and console.calls == []
    assert "--yes answers only a checked connector's card" in capsys.readouterr().err


def test_without_a_terminal_nothing_is_started_and_the_approvals_page_is_named(console, monkeypatch, capsys):
    class Pipe:
        def isatty(self) -> bool:
            return False
    monkeypatch.setattr(cli.sys, "stdin", Pipe())
    assert run(SOURCE) == cli.REFUSED and console.calls == []
    assert "Approvals page" in capsys.readouterr().err


def test_a_card_for_another_source_is_denied(console, at_terminal, monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda _: "y")
    assert run(SOURCE.replace("ab" * 32, "cd" * 32)) == cli.REFUSED
    assert console.calls[-1] == ("POST", "/approvals/7/decide", {"decision": "deny"})


def test_a_no_denies_the_card_and_installs_nothing(console, at_terminal, monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda _: "n")
    assert run(SOURCE) == cli.DECLINED
    assert console.calls[-1] == ("POST", "/approvals/7/decide", {"decision": "deny"})
    assert "nothing was installed" in capsys.readouterr().out


def test_a_checked_source_is_seed_itself(monkeypatch):
    seen: list[str] = []
    monkeypatch.setattr(cli, "_seed", lambda args: seen.append(args.target) or 0)
    assert run("checked:widgets") == 0 and seen == ["widgets"]


@pytest.mark.parametrize("source", ["", "widgets", "https://downloads.example.org/x.tgz"])
def test_a_source_that_is_none_of_the_three_is_refused_with_the_usage(source, console, capsys):
    assert run(source) == cli.REFUSED and console.calls == []
    assert "checked:<name>|registry:<name>|package:<https url>#sha256=<hex>" in capsys.readouterr().err


def test_an_unknown_verb_names_the_verbs(capsys):
    assert cli._cmd_plugins(argparse.Namespace(action="publish", target=None)) == cli.REFUSED
    assert "validate, pack, pin, install, seed" in capsys.readouterr().err

"""The identity sweep fails closed: a private list it was told to use must apply, and only its two modes are accepted."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SWEEP = REPO / "deploy" / "no-identity.py"


def _sweep(*args: str, listing: Path | None, text: str = "") -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k != "OPENASSIST_SCRUB_DENYLIST"}
    if listing is not None:
        env["OPENASSIST_SCRUB_DENYLIST"] = str(listing)
    return subprocess.run([sys.executable, "-I", str(SWEEP), *args], input=text, text=True, capture_output=True, env=env, cwd=REPO)


@pytest.mark.parametrize(
    "content",
    [None, b"", b"# only a comment\n\n   \n", b"\xff\xfe not utf-8\n", b"name:\nhost:\nsubnet: not-a-network\n"],
    ids=["missing", "empty", "comments-only", "not-utf8", "labels-only"],
)
def test_a_named_list_that_gives_no_terms_fails_the_sweep(tmp_path: Path, content: bytes | None) -> None:
    listing = tmp_path / "list.txt"
    if content is not None:
        listing.write_bytes(content)
    done = _sweep("--message", listing=listing, text="an ordinary sentence\n")
    assert done.returncode == 2
    assert "OPENASSIST_SCRUB_DENYLIST" in done.stderr and len(done.stderr.splitlines()) == 1, done.stderr


def test_a_named_list_with_a_term_applies_it(tmp_path: Path) -> None:
    listing = tmp_path / "list.txt"
    listing.write_text("# a comment\nzorblequent\n", encoding="utf-8")
    assert _sweep("--message", listing=listing, text="an ordinary sentence\n").returncode == 0
    caught = _sweep("--message", listing=listing, text="it names Zorblequent here\n")
    assert caught.returncode == 1
    assert "zorblequent" not in caught.stdout.lower() + caught.stderr.lower()


def test_no_list_named_still_sweeps_with_the_shipped_rules() -> None:
    assert _sweep("--message", listing=None, text="an ordinary sentence\n").returncode == 0


@pytest.mark.parametrize("args", [("--message", "the text"), ("--msg",), ("extra",), ("--message", "--message")])
def test_any_other_arguments_are_refused_rather_than_sweeping_the_tree(args: tuple[str, ...]) -> None:
    done = _sweep(*args, listing=None)
    assert done.returncode == 2
    assert "usage" in done.stderr.lower()

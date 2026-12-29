"""The changelog names the two strict-decode refusals an upgrade can meet."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_the_changelog_names_the_cedar_key_refusal():
    assert "`cedar`" in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")


def test_the_changelog_names_the_vault_tcp_refusal():
    assert "`services.vault.tcp`" in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")

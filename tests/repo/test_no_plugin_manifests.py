"""A plugin is a source resolved at install, not a hand-written manifest beside the code."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CONSENTS = ["google.json"]
#: A tool connector's manifest (`server`, `declared_tools`) or a closed write map (`operations`): the shapes the old loader stepped over.
PLUGIN_FIELDS = ("server", "declared_tools", "operations", "launch", "pin", "command")


def test_the_connectors_directory_holds_the_consent_manifests_and_nothing_else():
    assert sorted(p.name for p in (ROOT / "config" / "connectors").iterdir()) == CONSENTS


@pytest.mark.parametrize("name", CONSENTS)
def test_a_consent_manifest_declares_no_plugin_field(name):
    raw = json.loads((ROOT / "config" / "connectors" / name).read_text(encoding="utf-8"))
    assert not [field for field in PLUGIN_FIELDS if field in raw], name


def test_no_make_target_locks_a_pip_closure_and_no_compose_service_builds_one():
    assert "room-lock" not in (ROOT / "Makefile").read_text(encoding="utf-8")
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "room-gmail-mcp" not in compose and "room.Dockerfile" not in compose
    assert "room-gmail-mcp" not in (ROOT / "deploy" / "uids.table").read_text(encoding="utf-8")


def test_the_policy_names_no_tool_of_a_manifest_lane():
    policy = json.loads((ROOT / "config" / "policy.json").read_text(encoding="utf-8"))
    names = {*policy["allow"], *policy["irreversible_tools"]}
    assert not [name for name in names if name.startswith("mcp__")], "a connector tool is decided by the connector store's posture"
    assert "bash" in names and "memory_edit_head" in names             # control: the lists are read

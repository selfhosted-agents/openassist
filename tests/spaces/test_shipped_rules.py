"""A watch rule of a space the build ships names only reads (`docs/specs/spaces.md`)."""

from __future__ import annotations

import copy
from collections.abc import Mapping

from core.plugins.adapters import checked as plugin_list
from core.plugins.domain import entryspec, origin
from core.plugins.domain.block import Listed
from core.plugins.domain.settings import Posture
from core.plugins.domain.workload_spec import Direction
from core.spaces.adapters import templates as template_list
from core.spaces.domain.manifest import Space, parse_entry
from tests.plugins.labfile import EXAMPLE
from tests.plugins.shipped_store import CLOSURE, VECTORS, tools_of

FILES = {
    "name": "files", "title": "Files", "icon": "folder", "memory": {"area": "files"},
    "watch": [{"id": "listing", "plugin": "filesystem", "tool": "list_directory", "args": {"path": "/mnt"}, "every": "15m"}],
}


def reads_of(plugins: Mapping[str, Listed]) -> dict[str, set[str]]:
    """Each listed plugin's tools that start as a read at Allow, over the list its server declares."""
    found = {}
    for name, listed in plugins.items():
        _, shown = entryspec.propose(listed.entry, listed.source_digest, tools_of(VECTORS[name]), CLOSURE, listed.entry.tier, origin.of(f"checked:{name}"))
        found[name] = {e.name for e in shown if e.direction is Direction.READ and e.default is Posture.ALLOW}
    return found


def not_reads(spaces: Mapping[str, Space], plugins: Mapping[str, Listed]) -> list[str]:
    """One line per watch rule of `spaces` that does not name a read of a listed plugin."""
    reads = reads_of(plugins)
    found = []
    for name, space in spaces.items():
        for rule in space.watch:
            if rule.plugin not in reads:
                found.append(f"{name}/{rule.id}: {rule.plugin} is not a connector of the checked list")
            elif rule.tool not in reads[rule.plugin]:
                found.append(f"{name}/{rule.id}: {rule.plugin}.{rule.tool} is not a read at Allow in the list its server declares")
    return found


def space(raw: dict) -> dict[str, Space]:
    return {raw["name"]: parse_entry({"name": raw["name"], "space": raw}).space}


def test_every_watch_rule_of_a_shipped_template_names_a_read_of_a_listed_plugin():
    templates = {t.id: t.space for t in template_list.load().values()}
    assert sum(len(s.watch) for s in templates.values()) >= 9, "the walls below read the templates' rules, and there are some"
    assert not_reads(templates, plugin_list.load(lab=EXAMPLE)) == []


def test_the_rules_this_checks_include_the_github_and_obsidian_ones_the_entries_do_not_list_by_name():
    reads = reads_of(plugin_list.load(lab=EXAMPLE))
    assert {"search_pull_requests", "search_issues"} <= reads["github"] and {"get_vault_stats", "list_directory"} <= reads["obsidian"]


def test_the_check_passes_a_rule_on_a_read_of_a_listed_plugin():
    assert "list_directory" in reads_of(plugin_list.load(lab=EXAMPLE))["filesystem"]
    assert not_reads(space(FILES), plugin_list.load(lab=EXAMPLE)) == []


def test_the_check_bites_on_a_write_a_tool_the_list_does_not_name_and_a_plugin_it_does_not_list():
    plugins = plugin_list.load(lab=EXAMPLE)
    assert "write_file" not in reads_of(plugins)["filesystem"]
    for tool, why in (("write_file", "not a read at Allow"), ("some_new_tool", "not a read at Allow")):
        raw = copy.deepcopy(FILES)
        raw["watch"][0]["tool"] = tool
        assert [line for line in not_reads(space(raw), plugins) if why in line], tool
    raw = copy.deepcopy(FILES)
    raw["watch"][0]["plugin"] = "registry-only"
    assert not_reads(space(raw), plugins) == ["files/listing: registry-only is not a connector of the checked list"]

"""A space template (`domain/templates.py`) and the manifest hue and template fields it relies on: parsed closed."""

from __future__ import annotations

import copy

import pytest

from core.spaces.domain.manifest import HUES, parse
from core.spaces.domain.templates import Kind, area_of, instance, parse_template, slug
from tests.spaces.test_manifest import HOMELAB, edited

TEMPLATE = {
    "id": "lab", "name": "Lab", "icon": "server", "blurb": "Servers and dashboards.", "widgets": "Hosts, alerts",
    "reads": {"label": "Host URL", "value": "Set on its card"},
    "picks": [{"name": "Proxmox", "kind": "package"}, {"name": "Grafana", "kind": "registry", "source": "registry:io.github.grafana/mcp-grafana"}],
    "space": {**HOMELAB, "name": "lab", "title": "Lab", "memory": {"area": "lab"}, "hue": "c2"}, "order": 3,
}


def test_a_template_parses_to_what_it_says():
    t = parse_template(TEMPLATE)
    assert (t.id, t.name, t.icon, t.reads_label, t.reads, t.folders, t.order) == ("lab", "Lab", "server", "Host URL", "Set on its card", False, 3)
    assert [(p.name, p.kind, p.source) for p in t.picks] == [("Proxmox", Kind.PACKAGE, ""), ("Grafana", Kind.REGISTRY, "registry:io.github.grafana/mcp-grafana")]
    assert t.space.hue == "c2" and t.to_dict()["picks"][1]["source"] == "registry:io.github.grafana/mcp-grafana"


@pytest.mark.parametrize("path,value", [
    ("colour", "red"), ("picks.0.kind", "binary"), ("picks.0.price", 5), ("picks.1.source", "checked:other"), ("reads.folders", "yes"), ("reads.extra", 1),
    ("id", "Lab"), ("icon", "../x"), ("blurb", "x" * 141), ("space.hue", "red"), ("space.template", "x" * 41),
    ("order", 0), ("order", 100), ("order", True), ("order", "1"), ("order", 1.5)])
def test_a_template_with_a_key_it_does_not_know_a_value_out_of_its_set_or_a_pick_the_manifest_does_not_suggest_is_refused(path, value):
    raw = copy.deepcopy(TEMPLATE)
    if path == "colour":
        raw["colour"] = value
    else:
        raw = edited(raw, path, value) if "." in path or path in raw else raw
    with pytest.raises(ValueError):
        parse_template(raw)


def test_a_template_that_names_a_pick_twice_or_has_too_many_is_refused():
    twice = copy.deepcopy(TEMPLATE)
    twice["picks"] = [{"name": "A", "kind": "package"}, {"name": "A", "kind": "package"}]
    with pytest.raises(ValueError, match="two with one name"):
        parse_template(twice)
    many = copy.deepcopy(TEMPLATE)
    many["picks"] = [{"name": f"P{i}", "kind": "package"} for i in range(9)]
    with pytest.raises(ValueError, match="at most 8"):
        parse_template(many)


def test_a_refusal_names_the_field_and_never_the_value():
    raw = edited(TEMPLATE, "picks.0.kind", "sk-live-1234567890")
    with pytest.raises(ValueError) as caught:
        parse_template(raw)
    assert "picks.kind" in str(caught.value) and "sk-live" not in str(caught.value)


def test_the_manifest_hue_is_one_of_the_six_series_tokens_and_a_template_name_is_one_line_and_both_are_written_back_only_when_set():
    assert parse(HOMELAB).hue == "" and "hue" not in parse(HOMELAB).to_dict() and "template" not in parse(HOMELAB).to_dict()
    for hue in HUES:
        assert parse({**HOMELAB, "hue": hue}).to_dict()["hue"] == hue
    with pytest.raises(ValueError, match="hue"):
        parse({**HOMELAB, "hue": "orange"})
    assert parse({**HOMELAB, "template": "Homelab"}).to_dict()["template"] == "Homelab"
    with pytest.raises(ValueError, match="template"):
        parse({**HOMELAB, "template": "a\nb"})
    assert parse(parse({**HOMELAB, "hue": "c3", "template": "T"}).to_dict()).hue == "c3"


def test_a_new_space_is_the_templates_manifest_under_the_owners_name_title_and_area_and_the_templates_name():
    made = instance(parse_template(TEMPLATE), "lab-2", "My rack", "lab-b")
    assert (made.name, made.title, made.area, made.template, made.hue) == ("lab-2", "My rack", "lab-b", "Lab", "c2")
    assert made.watch == parse(TEMPLATE["space"]).watch and made.asks == parse(TEMPLATE["space"]).asks
    with pytest.raises(ValueError):
        instance(parse_template(TEMPLATE), "Not A Name", "x", "lab")


@pytest.mark.parametrize("title,expected", [
    ("My Lab", "my-lab"), ("  Rack #2 — home  ", "rack-2-home"), ("!!", ""), ("x" * 60, "x" * 40), ("Ünïcode ñame", "n-code-ame"), ("a--b", "a-b")])
def test_a_title_becomes_a_name_of_lower_case_letters_digits_and_hyphens(title, expected):
    assert slug(title) == expected


def test_an_area_is_the_name_the_title_made_digits_included_or_the_templates_and_never_one_that_is_taken():
    assert area_of("rack", set(), "x") == "rack"
    assert area_of("rack-2", set(), "x") == "rack-2", "Rack 1 and Rack 2 are two areas, not one"
    assert area_of("rack-1", set(), "x") != area_of("rack-2", set(), "x")
    assert area_of("bash1115-test", set(), "x") == "bash1115-test"
    assert area_of("rack", {"rack"}, "x") == "rack-b"
    assert area_of("rack", {"rack", "rack-b"}, "x") == "rack-c"
    assert area_of("42", set(), "fallback") == "fallback", "an area starts with a letter"
    with pytest.raises(ValueError):
        area_of("rack", {"rack", *(f"rack-{c}" for c in "bcdefghijk")}, "x")


def test_the_area_grammar_takes_digits_after_the_first_letter():
    import re

    from core.spaces.domain.manifest import AREA
    assert re.fullmatch(AREA, "project-2") and re.fullmatch(AREA, "bash1115-test")
    assert not re.fullmatch(AREA, "2project") and not re.fullmatch(AREA, "Project")


def test_every_shipped_template_starts_a_space_with_its_blocks_and_the_ones_that_need_no_plugin_are_among_them():
    """A space made from a template is not an empty dashboard: it starts with the template's blocks."""
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[2] / "config" / "spaces" / "templates"
    shipped = {p.stem: parse_template(json.loads(p.read_text(encoding="utf-8"))) for p in sorted(root.glob("*.json"))}
    assert {"documents", "work", "personal"} <= set(shipped)
    assert all(shipped[n].space.blocks for n in ("documents", "work", "personal")), "none of the three starts as an empty dashboard"
    for name, template in shipped.items():
        made = instance(template, f"{name}-2", f"My {name}", f"{name}-b")
        assert [b.id for b in made.blocks] == [b.id for b in template.space.blocks], f"{name}: a new space keeps the template's blocks"
        if made.blocks:
            assert any(b.feed is not None for b in made.blocks), f"{name}: a block that needs no connector (the console's chats, tasks or memory, or the file index) is on from the first minute"
        for block in made.blocks:
            assert (block.waits is not None) or (block.feed is not None) or block.reads or block.app, f"{name}.{block.id}: a block has a source, or says what it waits on"


def test_every_shipped_tasks_block_lists_what_the_task_last_said():
    """The tasks feed carries `last_said` (`core/api/v1/spaces_feeds.py`), and a block draws only the columns its template names: a template that leaves it out never shows it."""
    from core.spaces.adapters import templates as shipped

    blocks = [(t.id, b) for t in shipped.load().values() for b in t.space.blocks if b.feed is not None and b.feed.value == "tasks"]
    assert blocks, "a shipped template has a tasks block"
    for template, block in blocks:
        assert block.columns[-1] == "last_said", f"{template}'s tasks block does not list last_said: {block.columns}"

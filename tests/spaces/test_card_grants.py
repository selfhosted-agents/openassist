"""Whatever a space is granted when it is kept is a line of its card, worded from the manifest the tap writes."""

from __future__ import annotations

import dataclasses

import pytest

from core.plugins.domain import installcard
from core.spaces.app import route
from core.spaces.domain.manifest import Entry, Space, parse

BASE = {"name": "gadgets", "title": "Gadgets", "icon": "box", "memory": {"area": "gadgets"}}
#: Each grant set alone on `BASE`, and a word its line must carry.
SET = {
    "area": ({"memory": {"area": "workbench"}}, "workbench"),
    "files": ({"files": "filesystem"}, "filesystem"),
    "watch": ({"watch": [{"id": "nodes", "plugin": "proxmox", "tool": "list_nodes", "args": {}, "every": "15m"}]}, "check 1 read"),
    "plugins": ({"plugins": ["checked:proxmox"]}, "suggest 1 connector"),
    "blocks": ({"blocks": [{"id": "door", "app": {"name": "Router", "open": "https://router.example.org/", "says": "the router's page"}}]},
               "https://router.example.org/"),
    "asks": ({"asks": ["What changed today?"]}, "quick question"),
}


def test_every_field_of_a_space_is_a_grant_the_card_shows_or_only_how_it_looks():
    fields = {field.name for field in dataclasses.fields(Space)}
    assert set(route.GRANTS) | set(route.LOOKS) == fields, 'a field of Space is neither a grant nor a look'
    assert not set(route.GRANTS) & set(route.LOOKS)
    assert set(SET) == set(route.GRANTS), "every grant has a case here"


@pytest.mark.parametrize("grant", route.GRANTS)
def test_each_grant_puts_a_line_on_the_card_and_in_the_review_text_the_cli_prints(grant):
    change, word = SET[grant]
    space = parse({**BASE, **change})
    assert getattr(space, grant) != getattr(parse(BASE), grant)
    for shown in (route.can(space, area=True), route.card(Entry(space.name, space), "package:x")["can"]):
        assert any(word in line for line in shown), (grant, shown)
    assert word in installcard.text(route.card(Entry(space.name, space)))


def test_a_space_that_indexes_a_plugins_folders_says_so_and_which_plugin():
    """A grant that was once missing: `files` turns on the indexing of a plugin's folders (`core.jobs.fileindex.plugins_of`)."""
    (line,) = [line for line in route.can(parse({**BASE, "files": "filesystem"})) if "index" in line]
    assert line == "index the files in the folders you give the connector filesystem, so its page and chats can search them"

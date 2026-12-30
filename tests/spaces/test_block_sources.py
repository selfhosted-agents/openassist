"""A block of a space has exactly one source (a watch rule, a feed the console holds, or a statement of what it
waits on), and the catalog of blocks a space can be given is the blocks the shipped templates carry
(`domain/manifest.py`, `domain/catalog.py`)."""

from __future__ import annotations

import copy

import pytest

from core.plugins.adapters import checked as plugin_list
from core.plugins.domain.workload_spec import Direction
from core.spaces.adapters import templates as shipped
from core.spaces.domain import catalog
from core.spaces.domain.manifest import DATA_FEEDS, FILE_FEEDS, MAX_BLOCKS, Feed, Kind, parse
from core.spaces.domain.templates import parse_template
from tests.spaces.test_manifest import HOMELAB, MINIMAL

CHATS = {"id": "chats", "feed": "chats", "kind": "list", "columns": ["title", "when"], "title": "Recent chats"}
WAITS = {"id": "hosts", "kind": "table", "waits": {"on": "Proxmox", "says": "Waits on Proxmox."}, "title": "Hosts"}
FILES = {"id": "files-folders", "feed": "files-folders", "title": "Folders"}


def with_blocks(*blocks: dict, **extra) -> dict:
    return {**MINIMAL, "blocks": list(blocks), **extra}


def test_a_block_of_a_feed_of_rows_parses_with_its_kind_columns_and_title():
    (block,) = parse(with_blocks(CHATS)).blocks
    assert (block.feed, block.kind, block.reads, block.columns, block.title, block.waits) == (Feed.CHATS, Kind.LIST, "", ("title", "when"), "Recent chats", None)


def test_a_feed_of_files_is_drawn_by_the_page_so_it_takes_no_kind_or_columns_and_needs_a_space_that_reads_folders():
    (block,) = parse(with_blocks(FILES, files="filesystem")).blocks
    assert (block.feed, block.kind, block.columns) == (Feed.FILES_FOLDERS, None, ())
    with pytest.raises(ValueError, match="^blocks.feed: a feed of files needs the space to read folders"):
        parse(with_blocks(FILES))
    for extra in ({"kind": "list"}, {"columns": ["a"]}):
        with pytest.raises(ValueError, match="takes neither a kind nor columns"):
            parse(with_blocks({**FILES, **extra}, files="filesystem"))


def test_a_block_that_waits_names_what_it_waits_on_and_reads_nothing():
    (block,) = parse(with_blocks(WAITS)).blocks
    assert (block.waits.on, block.waits.says, block.kind, block.reads, block.feed, block.columns) == ("Proxmox", "Waits on Proxmox.", Kind.TABLE, "", None, ())
    assert parse(with_blocks({k: v for k, v in WAITS.items() if k != "kind"})).blocks[0].kind is None


APP = {"id": "ledger", "app": {"name": "Ledger", "open": "https://10.123.0.244", "says": "Opens in a new tab."}, "title": "Ledger"}


def test_a_linked_app_names_where_it_opens_and_reads_nothing():
    (block,) = parse(with_blocks(APP)).blocks
    assert (block.app.name, block.app.open, block.app.says, block.kind, block.reads, block.feed, block.columns, block.waits) == (
        "Ledger", "https://10.123.0.244", "Opens in a new tab.", None, "", None, (), None)
    assert parse(parse(with_blocks(APP)).to_dict()) == parse(with_blocks(APP)), "written back, it reads back to the same space"
    assert parse(with_blocks(APP)).to_dict()["blocks"][0]["app"] == APP["app"]


@pytest.mark.parametrize("open_", ["javascript:alert(1)", "ftp://x.test/", "https://user:pw@x.test/", "https://x.test/?a=1", "https://x.test/#f", "//x.test", "https://", "x.test", "https://x.test/a b"])
def test_a_linked_app_opens_an_http_or_https_address_with_no_login_query_or_fragment(open_):
    with pytest.raises(ValueError, match="blocks.app.open"):
        parse(with_blocks({**APP, "app": {**APP["app"], "open": open_}}))


@pytest.mark.parametrize("change", [{"kind": "list"}, {"from": "x"}, {"feed": "chats"}, {"waits": {"on": "a", "says": "b"}}, {"columns": ["a"]}])
def test_a_linked_app_is_a_family_of_its_own_and_takes_no_other_source(change):
    with pytest.raises(ValueError, match="^blocks:"):
        parse(with_blocks({**APP, **change}))


def test_a_linked_app_row_is_closed_and_each_part_is_a_plain_line():
    for app in ({"name": "Ledger", "open": "https://x.test"}, {**APP["app"], "extra": 1}, {**APP["app"], "name": "x" * 41}, {**APP["app"], "says": "two\nlines"}):
        with pytest.raises(ValueError, match="blocks.app"):
            parse(with_blocks({**APP, "app": app}))


def test_the_blocks_route_says_a_linked_apps_name_address_and_line_and_no_source():
    from core.spaces.app import blocks as view

    class Nothing:
        def of(self, name):
            return {}

    class NoReads:
        def standing(self, plugin, tool):
            raise AssertionError("a linked app reads nothing")

    item = type("Item", (), {"space": parse(with_blocks(APP))})()
    body = view.view(item, Nothing(), NoReads())
    assert body["blocks"] == [{"id": "ledger", "columns": [], "today": False, "app": APP["app"], "title": "Ledger"}] and body["watch"] == []


def test_the_catalog_offers_a_linked_app_as_an_app_with_no_source():
    from core.spaces.app import arrange

    linked = parse_template({"id": "linked", "name": "Linked", "icon": "chart", "blurb": "A linked app.", "widgets": "An app",
                             "reads": {"label": "App", "value": "Its card"}, "picks": [],
                             "space": {"name": "linked", "title": "Linked", "icon": "chart", "memory": {"area": "linked"}, "blocks": [APP]}, "order": 7})
    item = type("Item", (), {"space": parse(with_blocks())})()
    rows = {row["id"]: row for row in arrange.offers(item, {**shipped.load(), "linked": linked}, set())["offers"]}
    assert rows["ledger"] == {"id": "ledger", "title": "Ledger", "app": True}


@pytest.mark.parametrize("raw", [
    {**CHATS, "from": "hosts"}, {**WAITS, "feed": "chats"}, {**WAITS, "from": "hosts"}, {**CHATS, "waits": {"on": "x", "says": "y"}},
])
def test_a_block_with_two_sources_is_refused(raw):
    with pytest.raises(ValueError, match="unknown"):
        parse({**HOMELAB, "blocks": [raw]})


@pytest.mark.parametrize(("raw", "field"), [
    ({**CHATS, "feed": "email"}, "blocks.feed"), ({**CHATS, "feed": 3}, "blocks.feed"), ({**CHATS, "kind": "chart"}, "blocks.kind"),
    ({**CHATS, "columns": []}, "blocks.columns"), ({**CHATS, "title": ""}, "blocks.title"), ({**CHATS, "title": "x" * 41}, "blocks.title"),
    ({**CHATS, "title": "two\nlines"}, "blocks.title"), ({**WAITS, "waits": {"on": "x"}}, "blocks.waits"), ({**WAITS, "waits": {"on": "", "says": "y"}}, "blocks.waits.on"),
    ({**WAITS, "waits": {"on": "x", "says": "y" * 201}}, "blocks.waits.says"), ({**WAITS, "waits": {"on": "x", "says": "a‮b"}}, "blocks.waits.says"),
    ({**WAITS, "waits": "soon"}, "blocks.waits"), ({**WAITS, "today": "yes"}, "blocks.today"),
])
def test_a_field_of_a_feed_or_waiting_block_off_its_form_is_refused_and_named(raw, field):
    with pytest.raises(ValueError, match=f"^{field}"):
        parse(with_blocks(raw))


def test_a_feed_of_rows_with_no_kind_or_columns_is_refused():
    for key in ("kind", "columns"):
        with pytest.raises(ValueError, match="a feed of rows has a kind and the columns it draws"):
            parse(with_blocks({k: v for k, v in CHATS.items() if k != key}))


def test_the_feeds_are_a_closed_list_split_into_rows_and_files():
    assert {f.value for f in Feed} == {"chats", "memory", "tasks", "files-ask", "files-folders", "files-types", "files-never", "files-attention", "files-recent"}
    assert DATA_FEEDS | FILE_FEEDS == set(Feed) and not DATA_FEEDS & FILE_FEEDS


def test_every_kind_of_block_is_written_back_to_an_equal_space():
    space = parse({**HOMELAB, "files": "filesystem", "blocks": [*HOMELAB["blocks"], CHATS, {**WAITS, "id": "backups"}, FILES]})
    assert parse(space.to_dict()) == space
    assert [b["id"] for b in space.to_dict()["blocks"]] == ["hosts", "chats", "backups", "files-folders"]


def test_a_block_of_a_rule_is_spelled_as_it_always_was_so_a_manifest_keeps_the_digest_it_had():
    assert parse(HOMELAB).to_dict()["blocks"] == [{"id": "hosts", "kind": "table", "from": "hosts", "columns": ["node", "status", "cpu", "mem"], "today": True}]


def test_a_manifest_of_the_most_blocks_with_every_field_stays_under_the_ceiling_the_store_relies_on():
    import json
    blocks = [{"id": f"w{n}", "kind": "table", "waits": {"on": "o" * 40, "says": "s" * 200}, "title": "t" * 40, "today": True} for n in range(MAX_BLOCKS)]
    assert len(json.dumps(parse({**MINIMAL, "blocks": blocks}).to_dict())) < 64 * 1024


def space(blocks=(), watch=(), **extra):
    return parse({**MINIMAL, "watch": list(watch), "blocks": list(blocks), **extra})


def template(id_, name, blocks, watch=(), **extra):
    return parse_template({
        "id": id_, "name": name, "icon": "server", "blurb": "b", "widgets": "w", "reads": {"label": "l", "value": "v"}, "picks": [], "order": 1,
        "space": {**MINIMAL, "name": id_, "title": name, "memory": {"area": id_}, "blocks": list(blocks), "watch": list(watch), **extra}})


RULE = {"id": "agenda", "plugin": "google-workspace", "tool": "get_events", "args": {"calendar_id": "primary"}, "every": "15m"}
AGENDA = {"id": "agenda", "kind": "list", "from": "agenda", "columns": ["text"], "title": "Agenda"}


def test_the_catalog_is_the_blocks_the_templates_carry_each_with_the_rule_it_reads():
    made = {"a": template("a", "A", [AGENDA, CHATS], [RULE]), "b": template("b", "B", [WAITS])}
    found = catalog.offers(made)
    assert list(found) == ["agenda", "chats", "hosts"]
    assert found["agenda"].rule is not None and found["agenda"].rule.tool == "get_events" and found["chats"].rule is None and found["hosts"].template == "b"


def test_two_templates_may_carry_one_block_only_if_they_mean_the_same_one():
    same = {"a": template("a", "A", [AGENDA], [RULE]), "b": template("b", "B", [AGENDA], [RULE])}
    assert list(catalog.offers(same)) == ["agenda"]
    other = {**RULE, "tool": "list_calendars"}
    with pytest.raises(ValueError, match="mean different ones"):
        catalog.offers({"a": template("a", "A", [AGENDA], [RULE]), "b": template("b", "B", [AGENDA], [other])})


def test_a_space_is_offered_what_it_does_not_have_and_a_waiting_block_only_of_its_own_template():
    made = {"a": template("a", "A", [AGENDA, CHATS], [RULE]), "b": template("b", "B", [WAITS])}
    found = catalog.offers(made)
    assert [o.block.id for o in catalog.offered(found, space(), "")] == ["agenda", "chats"]
    assert [o.block.id for o in catalog.offered(found, space(), "b")] == ["agenda", "chats", "hosts"]
    assert [o.block.id for o in catalog.offered(found, space([CHATS]), "a")] == ["agenda"]


def test_a_file_widget_is_offered_only_to_a_space_that_reads_folders():
    found = catalog.offers({"d": template("d", "D", [FILES], files="filesystem")})
    assert [o.block.id for o in catalog.offered(found, space(), "")] == []
    assert [o.block.id for o in catalog.offered(found, space(files="filesystem"), "")] == ["files-folders"]


def test_adding_a_block_brings_its_rule_and_a_rule_two_blocks_read_is_added_once():
    found = catalog.offers({"a": template("a", "A", [AGENDA, {**AGENDA, "id": "agenda-wide", "kind": "table"}], [RULE])})
    one = catalog.add(space(), found["agenda"])
    assert [b.id for b in one.blocks] == ["agenda"] and [w.id for w in one.watch] == ["agenda"]
    two = catalog.add(one, found["agenda-wide"])
    assert [b.id for b in two.blocks] == ["agenda", "agenda-wide"] and len(two.watch) == 1
    with pytest.raises(ValueError, match="already on this space's page"):
        catalog.add(two, found["agenda"])


def test_a_block_added_back_takes_the_slot_its_template_gave_it_and_any_other_block_goes_last():
    made = template("a", "A", [CHATS, AGENDA, {**CHATS, "id": "tasks", "feed": "tasks"}, {**CHATS, "id": "memory", "feed": "memory"}], [RULE])
    found = catalog.offers({"a": made})
    slots = [b.id for b in made.space.blocks]
    gone = catalog.remove(catalog.remove(made.space, "agenda"), "memory")
    assert [b.id for b in catalog.add(gone, found["agenda"], slots).blocks] == ["chats", "agenda", "tasks"]
    assert [b.id for b in catalog.add(gone, found["memory"], slots).blocks] == ["chats", "tasks", "memory"]
    assert [b.id for b in catalog.add(gone, found["agenda"]).blocks] == ["chats", "tasks", "agenda"], "with no slots it is the last block, as it was"
    moved = catalog.order(gone, ["tasks", "chats"])
    assert [b.id for b in catalog.add(moved, found["agenda"], slots).blocks] == ["agenda", "tasks", "chats"], "ahead of the first block its template ships after it"
    other = catalog.offers({"b": template("b", "B", [WAITS])})
    assert [b.id for b in catalog.add(gone, other["hosts"], slots).blocks] == ["chats", "tasks", "hosts"], "a block its template does not carry goes last"


def test_adding_a_block_whose_rule_name_means_another_rule_is_refused_and_the_limits_hold():
    found = catalog.offers({"a": template("a", "A", [AGENDA], [RULE])})
    other = space([{"id": "x", "kind": "list", "from": "agenda", "columns": ["a"]}], [{**RULE, "tool": "list_calendars"}])
    with pytest.raises(ValueError, match="already has a different rule called agenda"):
        catalog.add(other, found["agenda"])
    full = space([{"id": f"b{n}", "feed": "chats", "kind": "list", "columns": ["a"]} for n in range(MAX_BLOCKS)])
    with pytest.raises(ValueError, match=f"at most {MAX_BLOCKS} widgets"):
        catalog.add(full, catalog.offers({"a": template("a", "A", [CHATS])})["chats"])


def test_removing_a_block_takes_its_rule_when_nothing_else_reads_it():
    both = space([AGENDA, {**AGENDA, "id": "agenda-wide"}], [RULE])
    assert [w.id for w in catalog.remove(both, "agenda").watch] == ["agenda"]
    assert catalog.remove(catalog.remove(both, "agenda"), "agenda-wide").watch == ()
    with pytest.raises(ValueError, match="no widget nothing"):
        catalog.remove(both, "nothing")


def test_ordering_is_every_block_once_and_nothing_else():
    s = space([CHATS, {**CHATS, "id": "tasks", "feed": "tasks"}, {**CHATS, "id": "memory", "feed": "memory"}])
    assert [b.id for b in catalog.order(s, ["memory", "chats", "tasks"]).blocks] == ["memory", "chats", "tasks"]
    for bad in (["chats", "tasks"], ["chats", "tasks", "memory", "memory"], ["chats", "tasks", "nothing"], ["chats", "tasks", 3], []):
        with pytest.raises(ValueError, match="every widget of the space once"):
            catalog.order(s, bad)


def test_binding_a_plugin_names_it_once_by_its_source_and_unbinding_takes_it_off():
    s = catalog.bind(space(), "checked:github")
    assert s.plugins == ("checked:github",)
    with pytest.raises(ValueError, match="already uses"):
        catalog.bind(s, "checked:github")
    with pytest.raises(ValueError, match="named by its source"):
        catalog.bind(s, "https://example.test/p.tgz")
    assert catalog.unbind(s, "checked:github").plugins == ()
    with pytest.raises(ValueError, match="does not name"):
        catalog.unbind(s, "checked:other")


def test_the_shipped_templates_agree_about_every_block_they_share():
    found = catalog.offers(shipped.load())
    assert {"chats", "tasks", "memory", "agenda", "unread", "prs", "assigned", "files-ask"} <= set(found)


def test_every_shipped_template_names_blocks_a_space_of_it_can_draw_and_custom_starts_empty():
    made = shipped.load()
    assert made["custom"].space.blocks == ()
    for name in ("documents", "work", "personal"):
        assert made[name].space.blocks, name
    assert {b.feed for b in made["documents"].space.blocks if b.feed} == set(FILE_FEEDS)


def test_every_shipped_rule_names_a_plugin_of_the_checked_list_and_never_a_tool_the_list_seals_as_anything_but_a_read():
    plugins = plugin_list.load()
    seen = 0
    for template_ in shipped.load().values():
        for rule in template_.space.watch:
            seen += 1
            assert rule.plugin in plugins, f"{template_.id}/{rule.id}: {rule.plugin} is not a connector of the checked list"
            sealed = {t.name: t.direction for s in plugins[rule.plugin].entry.block.servers for t in s.tools}
            assert sealed.get(rule.tool, Direction.READ) is Direction.READ, f"{template_.id}/{rule.id}: {rule.tool} is sealed as a send or a write"
            assert rule.every_s >= 900, "a space is a glance, not a poll"
    assert seen >= 4


def test_the_checked_list_itself_seals_the_two_google_reads_a_shipped_rule_runs():
    sealed = {t.name: t.direction for s in plugin_list.load()["google-workspace"].entry.block.servers for t in s.tools}
    assert sealed["get_events"] is Direction.READ and sealed["search_gmail_messages"] is Direction.READ


def test_a_shipped_space_is_written_back_to_an_equal_space():
    for made in shipped.load().values():
        assert parse(copy.deepcopy(made.space.to_dict())) == made.space


def test_the_install_card_says_each_block_by_its_source_so_the_owner_reads_what_the_space_will_show():
    from core.plugins.domain import installcard
    from core.spaces.app.route import card
    from core.spaces.domain.manifest import Entry

    made = shipped.load()["work"].space
    text = installcard.text(card(Entry("work", made)))
    assert "  block chats (list) shows the chats of this space: title, when" in text
    work = installcard.text(card(Entry("work", shipped.load()["work"].space)))
    assert "  block agenda (list) reads agenda: text" in work and "  watch agenda: google-workspace get_events" in work
    docs = installcard.text(card(Entry("documents", shipped.load()["documents"].space)))
    assert "  block files-ask shows the files-ask of this space" in docs


def test_the_install_card_of_a_space_with_a_linked_app_says_where_the_button_goes_and_every_shipped_space_has_a_card_text():
    """A card's text (the thread's, Today's and the approvals row's) raised `KeyError: 'waits'` on a linked-app block, so the card could not be read and could only be denied."""
    from core.plugins.domain import installcard
    from core.spaces.app.route import card
    from core.spaces.domain.manifest import Entry, parse_entry

    for name, made in shipped.load().items():
        assert installcard.text(card(Entry(name, made.space))).endswith("]"), name
    linked = parse_entry({"name": "linked", "space": {"name": "linked", "title": "Linked", "icon": "chart", "memory": {"area": "linked"},
                                                      "blocks": [{**APP, "app": {**APP["app"], "open": "https://linked.example"}}]}}).space
    assert "  block ledger opens Ledger at https://linked.example in a new tab" in installcard.text(card(Entry("linked", linked)))

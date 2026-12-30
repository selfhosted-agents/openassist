"""A space's blocks drawn from what the console holds (chats, memory, tasks), and the owner arranging them."""

from __future__ import annotations

import contextlib

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.db import migrate as migrations
from core.jobs.scheduler import authored as authored_mod
from core.sessions import thread
from core.spaces.adapters import templates as shipped
from core.spaces.adapters.layouts import SqliteLayouts
from core.spaces.adapters.results import SqliteResults
from core.spaces.adapters.store import SqliteSpaces
from core.spaces.domain.manifest import Feed
from core.spaces.domain.templates import instance
from core.spaces.ports import Layout, Result
from tests.doubles import fresh_db, write_note

TOKEN = "the-owners-bearer-not-a-real-secret"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    path = tmp_path / "openassist.db"
    fresh_db(path).close()
    return path


@pytest.fixture()
def client(db):
    return TestClient(create_app(db))


def install(db, template: str, name: str | None = None) -> str:
    made = shipped.load()[template]
    space = instance(made, name or template, made.space.title, name or template)
    SqliteSpaces(lambda: migrations.connect(db)).save(space, f"checked:{space.name}")
    return space.name


def blocks(client, name):
    return client.get(f"/api/v1/spaces/{name}/blocks", headers=AUTH)


def ids(answer) -> list[str]:
    return [b["id"] for b in answer.json()["blocks"]]


def put(client, name, tail, body):
    return client.put(f"/api/v1/spaces/{name}/{tail}", json=body, headers=AUTH)


def test_a_work_space_names_its_blocks_and_the_rules_they_read_and_none_has_read_yet(client, db):
    install(db, "work")
    answer = blocks(client, "work")
    assert answer.status_code == 200
    assert ids(answer) == ["agenda", "unread", "prs", "assigned", "tasks", "chats"]
    agenda = answer.json()["blocks"][0]
    assert agenda == {"id": "agenda", "kind": "list", "from": "agenda", "columns": ["text"], "today": False, "title": "Agenda"}
    rules = {r["id"]: r for r in answer.json()["watch"]}
    assert set(rules) == {"agenda", "unread", "prs", "assigned"}
    assert rules["agenda"]["tool"] == "get_events" and rules["prs"]["tool"] == "search_pull_requests"
    assert all(r["state"] == "off" for r in rules.values()), "no connector is installed here, so no rule runs and each says why"
    assert answer.json()["missing"] == ["github", "google-workspace"], "and the page is told which connectors are not there at all, so it offers to add one and not to turn a position on"


def test_the_documents_space_names_each_widget_of_its_file_index_and_the_page_draws_them(client, db):
    install(db, "documents")
    got = blocks(client, "documents").json()["blocks"]
    assert [b["feed"] for b in got if "feed" in b] == ["files-ask", "files-folders", "files-types", "files-never", "files-attention", "files-recent"]
    assert all("kind" not in b and b["columns"] == [] for b in got if "feed" in b)
    assert "feeds" not in blocks(client, "documents").json(), "a file widget is read from the index by the page, so the blocks route carries no rows for it"


def test_a_custom_space_starts_with_no_block(client, db):
    install(db, "custom")
    assert {k: v for k, v in blocks(client, "custom").json().items() if k != "summary"} == {"name": "custom", "blocks": [], "watch": []}


def test_the_chats_feed_lists_the_chats_spoken_in_and_filed_under_the_space_newest_first_each_opening_its_chat(client, db):
    install(db, "work")
    install(db, "personal")
    made = [client.post("/api/v1/sessions", json={"space": "work"}, headers=AUTH).json()["id"] for _ in range(3)]
    elsewhere = client.post("/api/v1/sessions", json={"space": "personal"}, headers=AUTH).json()["id"]
    with contextlib.closing(migrations.connect(db)) as conn:
        for session in (*made[:2], elsewhere):
            thread.append(conn, session, "user", "hello")
        conn.commit()
    fed = blocks(client, "work").json()["feeds"]["chats"]
    assert fed["state"] == "ready" and fed["note"] == "2 chats filed here"
    rows = fed["data"]["chats"]
    assert {r["to"] for r in rows} == {f"/chat/{made[0]}", f"/chat/{made[1]}"}, "the two spoken in, not the empty one and not another space's"
    assert all(set(r) == {"title", "when", "to"} and isinstance(r["when"], int) for r in rows)


def test_the_chats_feed_of_a_space_with_none_is_ready_and_empty_never_failed(client, db):
    install(db, "work")
    fed = blocks(client, "work").json()["feeds"]["chats"]
    assert (fed["state"], fed["data"], fed["note"], fed["says"]) == ("ready", {"chats": []}, "", "")


def test_the_memory_feed_lists_the_newest_claims_of_the_spaces_own_area_and_counts_them(client, db, tmp_path):
    install(db, "personal")
    write_note("memory/areas/personal.md", "## Claims\n- The subscription renews on Dec 1 — curation, from memory/2026-09-21.md, 2026-09-21\n"
                                           "- The tutor is Dr Marlowe — [own] you, chat 0a0a0a0a, 2026-09-22\n")
    write_note("memory/areas/work.md", "## Claims\n- Standup is at nine — curation, from memory/2026-09-20.md, 2026-09-20\n")
    with contextlib.closing(migrations.connect(db)) as conn:
        from core.memory.adapters import index as index_mod
        index_mod.reindex(conn)
    fed = blocks(client, "personal").json()["feeds"]["memory"]
    assert fed["state"] == "ready" and fed["note"] == "2 claims in the personal area"
    assert {r["text"] for r in fed["data"]["claims"]} == {"The subscription renews on Dec 1", "The tutor is Dr Marlowe"}
    assert all(set(r) == {"text", "day"} for r in fed["data"]["claims"])


def test_the_tasks_feed_lists_the_tasks_the_owner_gave_the_space_and_says_which_are_off(client, db):
    install(db, "work")
    authored_mod.create(name="dependabot_sweep", task="Look at the open dependency pull requests", every="day", at="07:00", tz="UTC", space="work")
    authored_mod.create(name="other_space_task", task="Elsewhere", every="day", at="08:00", tz="UTC", space="personal")
    fed = blocks(client, "work").json()["feeds"]["tasks"]
    assert fed["note"] == "1 task run from here"
    (row,) = fed["data"]["tasks"]
    assert (row["name"], row["state"], row["to"]) == ("Dependabot sweep", "Off", "/tasks/dependabot_sweep")
    assert row["when"], "the clock as a person says it"


def test_a_feed_that_cannot_be_read_says_so_and_is_not_an_empty_list(client, db, monkeypatch):
    install(db, "work")
    from core.api.v1 import spaces_feeds

    def boom(self, conn, space):
        raise RuntimeError("the table is gone")

    monkeypatch.setattr(spaces_feeds.ConsoleFeeds, "_chats", boom)
    fed = blocks(client, "work").json()["feeds"]["chats"]
    assert (fed["state"], fed["data"]) == ("failed", None) and "could not be read" in fed["says"] and "RuntimeError" in fed["says"]
    assert "the table is gone" not in fed["says"]


def test_the_catalog_offers_what_the_space_does_not_have_and_marks_a_plugin_that_is_not_installed(client, db):
    install(db, "custom")
    answer = client.get("/api/v1/spaces/custom/blocks/catalog", headers=AUTH)
    assert answer.status_code == 200
    got = {o["id"]: o for o in answer.json()["offers"]}
    assert {"chats", "memory", "tasks", "agenda", "unread", "prs", "assigned", "journal", "bills", "obsidian-vault"} <= set(got)
    assert "files-ask" not in got, "a Custom space is not handed widgets of a file index it has not"
    assert got["agenda"] == {"id": "agenda", "title": "Agenda", "kind": "list", "plugin": "google-workspace", "installed": False}
    assert got["chats"] == {"id": "chats", "title": "Recent chats", "kind": "list", "feed": "chats"}


def test_a_space_is_offered_the_blocks_it_does_not_have_and_not_the_ones_it_has(client, db):
    install(db, "work")
    got = {o["id"] for o in client.get("/api/v1/spaces/work/blocks/catalog", headers=AUTH).json()["offers"]}
    assert "prs" not in got and "memory" in got and "journal" in got
    assert put(client, "work", "blocks", {"remove": "prs"}).status_code == 200
    assert "prs" in {o["id"] for o in client.get("/api/v1/spaces/work/blocks/catalog", headers=AUTH).json()["offers"]}


def test_a_custom_space_gains_a_block_that_reads_a_plugin_and_it_brings_its_rule(client, db):
    install(db, "custom")
    answer = put(client, "custom", "blocks", {"add": "agenda"})
    assert answer.status_code == 200
    assert ids(answer) == ["agenda"] and [r["id"] for r in answer.json()["watch"]] == ["agenda"]
    assert answer.json()["watch"][0]["state"] == "off", "the rule is the build's; whether it runs is still decided at the read"
    assert ids(blocks(client, "custom")) == ["agenda"], "kept: another read finds it"


def test_a_custom_space_gains_a_block_of_the_consoles_own_and_it_is_drawn_at_once(client, db):
    install(db, "custom")
    answer = put(client, "custom", "blocks", {"add": "chats"})
    assert ids(answer) == ["chats"] and answer.json()["feeds"]["chats"]["state"] == "ready"


def test_removing_a_block_takes_it_and_its_rule_and_a_hidden_mark_on_it_and_the_space_keeps_its_source_and_install_time(client, db):
    install(db, "work")
    before = client.get("/api/v1/spaces/work", headers=AUTH).json()
    SqliteLayouts(lambda: migrations.connect(db)).keep("work", Layout(("agenda", "prs"), "", False))
    answer = put(client, "work", "blocks", {"remove": "agenda"})
    assert answer.status_code == 200 and "agenda" not in ids(answer) and "agenda" not in {r["id"] for r in answer.json()["watch"]}
    after = client.get("/api/v1/spaces/work", headers=AUTH).json()
    assert (after["source"], after["installed_at"]) == (before["source"], before["installed_at"])
    assert after["layout"]["hide"] == ["prs"], "a switch the owner turned off for a block that is gone is forgotten, so the next save does not name it"


def test_a_block_taken_off_and_added_back_returns_to_its_slot_on_a_space_made_from_a_template(client, db):
    install(db, "work")
    before = ids(blocks(client, "work"))
    assert put(client, "work", "blocks", {"remove": "prs"}).status_code == 200
    assert ids(put(client, "work", "blocks", {"add": "prs"})) == before
    assert ids(blocks(client, "work")) == before, "kept: another read finds it"


def test_removing_a_block_keeps_the_result_of_a_rule_that_stays_and_drops_the_one_that_goes(client, db):
    install(db, "work")
    kept = SqliteResults(lambda: migrations.connect(db))
    for rule in ("agenda", "unread"):
        kept.keep("work", Result(rule, {"text": "x"}, "", 1_700_000_000_000, 1_700_000_000_000))
    put(client, "work", "blocks", {"remove": "agenda"})
    assert set(kept.of("work")) == {"unread"}


def test_blocks_are_ordered_by_the_list_the_owner_gives_and_it_is_kept(client, db):
    install(db, "work")
    order = ["chats", "tasks", "assigned", "prs", "unread", "agenda"]
    assert ids(put(client, "work", "blocks", {"order": order})) == order
    assert ids(blocks(client, "work")) == order


@pytest.mark.parametrize("body", [
    {}, {"add": "agenda", "remove": "prs"}, {"add": 3}, {"add": "nothing"}, {"add": "agenda"}, {"remove": "nothing"}, {"remove": 7},
    {"order": ["agenda"]}, {"order": "agenda"}, {"order": ["agenda", "unread", "prs", "assigned", "tasks", "tasks"]}, {"hide": ["agenda"]}, [], "agenda",
])
def test_an_arrangement_that_is_not_one_is_a_400_in_the_one_error_shape_and_changes_nothing(client, db, body):
    install(db, "work")
    before = blocks(client, "work").json()
    answer = put(client, "work", "blocks", body)
    assert answer.status_code == 400 and answer.json()["error"] == "bad_blocks" and answer.json()["detail"]
    after = blocks(client, "work").json()
    assert (after["blocks"], after["watch"]) == (before["blocks"], before["watch"])


def test_a_block_that_waits_for_another_template_or_a_file_widget_of_a_space_with_no_folders_is_refused(client, db):
    install(db, "custom")
    assert put(client, "custom", "blocks", {"add": "files-ask"}).status_code == 400


def test_a_space_that_is_not_installed_is_a_404_for_every_arrangement_route(client, db):
    assert client.get("/api/v1/spaces/nothing/blocks/catalog", headers=AUTH).status_code == 404
    assert put(client, "nothing", "blocks", {"add": "chats"}).status_code == 404
    assert put(client, "nothing", "plugins", {"add": "checked:github"}).status_code == 404


def test_the_arrangement_routes_are_the_owners(client, db):
    install(db, "custom")
    none = {"Authorization": ""}
    assert client.get("/api/v1/spaces/custom/blocks/catalog", headers=none).status_code == 401
    assert client.put("/api/v1/spaces/custom/blocks", json={"add": "chats"}, headers=none).status_code == 401
    assert client.put("/api/v1/spaces/custom/plugins", json={"add": "checked:github"}, headers=none).status_code == 401


def test_a_space_names_a_plugin_it_uses_and_takes_it_off_and_neither_installs_or_removes_the_plugin(client, db):
    install(db, "custom")
    row = put(client, "custom", "plugins", {"add": "checked:github"})
    assert row.status_code == 200 and row.json()["plugins"] == ["checked:github"]
    assert client.get("/api/v1/spaces/custom", headers=AUTH).json()["plugins"] == ["checked:github"]
    assert put(client, "custom", "plugins", {"add": "checked:github"}).status_code == 400
    assert put(client, "custom", "plugins", {"add": "https://example.test/p.tgz"}).status_code == 400
    assert put(client, "custom", "plugins", {"remove": "checked:github"}).json()["plugins"] == []
    assert put(client, "custom", "plugins", {"remove": "checked:github"}).status_code == 400


def test_the_chats_memory_and_tasks_feeds_are_the_only_rows_the_console_composes():
    from core.spaces.domain.manifest import DATA_FEEDS
    assert DATA_FEEDS == {Feed.CHATS, Feed.MEMORY, Feed.TASKS}

"""`GET /api/v1/spaces/{name}/blocks`: a space's blocks and the state and last result of each watch rule."""

from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.db import migrate as migrations
from core.spaces.adapters.results import SqliteResults
from core.spaces.adapters.store import SqliteSpaces
from core.spaces.domain.manifest import parse
from core.spaces.ports import Result
from tests.doubles import fresh_db
from tests.plugins import widgets
from tests.plugins.store_room import world  # noqa: F401  (the fixture)
from tests.spaces.test_manifest import HOMELAB, MINIMAL

TOKEN = "the-owners-bearer-not-a-real-secret"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
NODES = {"nodes": [{"node": "node1", "status": "online"}]}
#: One block per rule: the first rule reads a tool that stands and the second a tool that asks.
DESK = {
    "name": "desk", "title": "Desk", "icon": "desk", "memory": {"area": "desk"},
    "watch": [{"id": "me", "plugin": "widgets", "tool": "get_me", "args": {}, "every": "15m"},
              {"id": "issues", "plugin": "widgets", "tool": "create_issue", "args": {"title": "x"}, "every": "5m"}],
    "blocks": [{"id": "who", "kind": "stats", "from": "me", "columns": ["login"], "today": True},
               {"id": "filed", "kind": "list", "from": "issues", "columns": ["title"]}],
}


@pytest.fixture()
def db(world, monkeypatch):  # noqa: F811
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    world.install()
    path = world.root / "openassist.db"
    fresh_db(path).close()
    return path


@pytest.fixture()
def client(db):
    return TestClient(create_app(db))


def install(db, raw=DESK) -> None:
    SqliteSpaces(lambda: migrations.connect(db)).save(parse(raw), f"checked:{raw['name']}")


def keep(db, space: str, result: Result) -> None:
    SqliteResults(lambda: migrations.connect(db)).keep(space, result)


def good(rule: str, data: dict, at: int) -> Result:
    return Result(rule, data, "", at, at)


def blocks(client, name="desk"):
    return client.get(f"/api/v1/spaces/{name}/blocks", headers=AUTH)


def rule(answer, rule_id: str) -> dict:
    return next(r for r in answer.json()["watch"] if r["id"] == rule_id)


def test_the_route_is_the_owners_and_refuses_a_caller_with_no_credential(client):
    answer = client.get("/api/v1/spaces/desk/blocks", headers={"Authorization": ""})
    assert answer.status_code == 401 and answer.json()["error"] == "unauthorized"


def test_a_space_that_is_not_installed_is_a_404_in_the_one_error_shape(client):
    answer = blocks(client, "garage")
    assert answer.status_code == 404 and answer.json()["error"] == "no_such_space"


def test_a_rule_on_an_ask_tool_shows_as_off_with_its_reason_and_the_rule_on_a_read_at_allow_is_waiting_for_its_first_read(client, db):
    install(db)
    answer = blocks(client)
    assert answer.status_code == 200
    off = rule(answer, "issues")
    assert off["state"] == "off" and off["data"] is None and off["at"] is None
    assert "create_issue is not a read" in off["says"], "a send is not a read, whatever the position: the reason says so"
    waiting = rule(answer, "me")
    assert (waiting["state"], waiting["data"], waiting["at"], waiting["tried"]) == ("waiting", None, None, None)
    assert "not been read yet" in waiting["says"]


def test_the_blocks_name_the_rule_they_read_and_carry_what_the_manifest_gave_them(client, db):
    install(db)
    assert blocks(client).json()["blocks"] == [
        {"id": "who", "kind": "stats", "from": "me", "columns": ["login"], "today": True},
        {"id": "filed", "kind": "list", "from": "issues", "columns": ["title"], "today": False}]


def test_a_rule_that_was_read_carries_its_last_result_and_when(client, db):
    install(db)
    keep(db, "desk", good("me", {"login": "octocat"}, 1_700_000_000_000))
    ready = rule(blocks(client), "me")
    assert ready == {"id": "me", "plugin": "widgets", "tool": "get_me", "every": "15m", "state": "ready", "says": "",
                     "at": 1_700_000_000_000, "tried": 1_700_000_000_000, "data": {"login": "octocat"}}


def test_a_read_that_failed_with_nothing_before_it_says_so_and_carries_no_data(client, db):
    install(db)
    keep(db, "desk", Result("me", None, "get_me reported a failure: bad token", 1_700_000_000_000))
    failed = rule(blocks(client), "me")
    assert (failed["state"], failed["says"], failed["data"], failed["at"], failed["tried"]) == (
        "failed", "get_me reported a failure: bad token", None, None, 1_700_000_000_000)
    assert failed["why"] == "other", "a sentence that names no cause the owner can act on is `other`, and the page says only that it could not be read"


def test_a_failed_rule_the_owner_had_read_again_says_no_time_of_its_last_try_and_none_for_its_next(client, db):
    install(db)
    keep(db, "desk", Result("me", None, "get_me reported a failure: bad token", 1_700_000_000_000, None, 2))
    assert rule(blocks(client), "me")["retry_at"] is not None
    assert client.post("/api/v1/spaces/desk/rules/me/retry", headers=AUTH).json() == {"rule": "me", "retrying": True}
    again = rule(blocks(client), "me")
    assert (again["state"], again["tried"], again["retry_at"]) == ("failed", None, None), "read at the next pass: no 1970, no time to wait for"


def test_a_read_that_failed_after_a_good_one_is_stale_and_still_shows_the_last_good_data_with_when_it_was_read(client, db):
    install(db)
    keep(db, "desk", Result("me", {"login": "octocat"}, "get_me reported a failure: bad token", 1_700_000_900_000, 1_700_000_000_000))
    stale = rule(blocks(client), "me")
    assert (stale["state"], stale["says"], stale["data"], stale["at"], stale["tried"]) == (
        "stale", "get_me reported a failure: bad token", {"login": "octocat"}, 1_700_000_000_000, 1_700_000_900_000)
    assert stale["why"] == "other"


#: The sentences two plugins can leave on a Work space: a Google room whose sign-in the vault does not hold, and GitHub's own refusal of its token.
GOOGLE_SIGNED_OUT = "google-workspace: its room could not be started: the vault refused: secret google is not held"
GITHUB_REFUSED = "search_pull_requests reported a failure: failed to search pull requests: GET [link removed]: 401 Bad credentials []"


@pytest.mark.parametrize(("sentence", "why"), [(GOOGLE_SIGNED_OUT, "signed_out"), (GITHUB_REFUSED, "refused")])
def test_a_failed_rule_names_the_cause_the_owner_can_act_on_beside_the_sentence_it_keeps(client, db, sentence, why):
    install(db)
    keep(db, "desk", Result("me", None, sentence, 1_700_000_000_000))
    failed = rule(blocks(client), "me")
    assert (failed["state"], failed["why"], failed["says"]) == ("failed", why, sentence)


def test_a_rule_whose_room_would_not_start_carries_the_brokers_own_words_as_its_reason_and_any_other_failure_carries_none(client, db):
    install(db)
    sentence = "widgets: its room could not be started: node1.home.arpa: 192.0.2.31 is inside 192.0.2.0/24, the container engine's network egress_net, where its host and its other containers are"
    keep(db, "desk", Result("me", None, sentence, 1_700_000_000_000))
    failed = rule(blocks(client), "me")
    assert (failed["why"], failed["reason"]) == ("not_started", sentence.split("started: ", 1)[1])
    keep(db, "desk", Result("me", None, GITHUB_REFUSED, 1_700_000_000_000))
    assert "reason" not in rule(blocks(client), "me")


def test_a_stale_rule_names_its_cause_too_and_a_rule_that_read_well_carries_none(client, db):
    install(db)
    keep(db, "desk", Result("me", {"login": "octocat"}, GITHUB_REFUSED, 1_700_000_900_000, 1_700_000_000_000))
    assert rule(blocks(client), "me")["why"] == "refused"
    keep(db, "desk", good("me", {"login": "octocat"}, 1_700_001_000_000))
    assert "why" not in rule(blocks(client), "me")


def test_a_result_an_earlier_run_left_is_withheld_once_the_owner_took_the_read_back(client, db, world):  # noqa: F811
    """State is worked out at the read from the plugin's files as they are then."""
    install(db)
    keep(db, "desk", good("me", {"login": "octocat"}, 1_700_000_000_000))
    assert rule(blocks(client), "me")["state"] == "ready"
    world.install(settings={**widgets.SETTINGS, "tools": {"get_me": "ask", "create_issue": "ask", "search_code": "off"}, "files": []})
    taken = rule(blocks(client), "me")
    assert taken["state"] == "off" and taken["data"] is None and taken["at"] is None and taken["tried"] is None and "set to Ask" in taken["says"]


def test_a_rule_on_a_plugin_that_is_not_installed_is_off_and_says_so(client, db):
    install(db, HOMELAB)
    (hosts,) = blocks(client, "homelab").json()["watch"]
    assert hosts["state"] == "off" and "proxmox is not installed, or its files are not whole" in hosts["says"]


def test_a_space_with_no_rules_has_no_blocks_to_feed(client, db):
    install(db, MINIMAL)
    assert {k: v for k, v in blocks(client, "notes").json().items() if k != "summary"} == {"name": "notes", "blocks": [], "watch": []}
    assert blocks(client, "notes").json()["summary"] == {"widgets": 0, "states": {}, "alerts": 0, "says": None, "unfed": []}


def test_a_result_that_cannot_be_read_is_a_503_and_not_a_block_with_nothing_in_it(client, db):
    install(db)
    keep(db, "desk", good("me", {"login": "octocat"}, 1_700_000_000_000))
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE space_watch_results SET result = 'not json'")
    answer = blocks(client)
    assert answer.status_code == 503 and answer.json()["error"] == "spaces_unreadable" and "desk/me" in answer.json()["detail"]


def test_a_rule_on_a_plugin_that_is_installed_leaves_no_plugin_missing_however_its_tool_stands(client, db):
    install(db)
    assert "missing" not in blocks(client).json(), "the rules read the installed widgets connector, one tool at Allow and one at Ask"


def test_a_failing_rule_says_when_it_is_read_next_and_the_wait_doubles_with_each_failure(client, db):
    install(db)
    at = 1_700_000_000_000
    keep(db, "desk", Result("me", None, "get_me reported a failure: bad token", at, None, 1))
    assert rule(blocks(client), "me")["retry_at"] == at + 2 * 15 * 60_000, "a 15 minute rule that failed once waits 30 minutes"
    keep(db, "desk", Result("me", {"login": "octocat"}, "get_me reported a failure: bad token", at, at, 3))
    assert rule(blocks(client), "me")["retry_at"] == at + 8 * 15 * 60_000
    keep(db, "desk", good("me", {"login": "octocat"}, at))
    assert "retry_at" not in rule(blocks(client), "me"), "a read that worked has nothing to retry"


def summary_of(client, name="desk"):
    return next(row for row in client.get("/api/v1/spaces/summary", headers=AUTH).json() if row["name"] == name)["summary"]


def test_the_blocks_carry_the_numbers_the_pages_say_and_a_failed_or_stale_block_is_an_alert(client, db):
    install(db)
    keep(db, "desk", Result("me", None, "get_me reported a failure: bad token", 1_700_000_000_000))
    summary = blocks(client).json()["summary"]
    assert summary["widgets"] == 2 and summary["alerts"] == 1
    assert summary["states"] == {"failed": 1, "off": 1}, "the rule on an Ask tool is off, the one that failed has nothing to show"
    keep(db, "desk", good("me", {"login": "octocat"}, 1_700_000_000_000))
    assert blocks(client).json()["summary"]["alerts"] == 0


def test_the_list_of_spaces_says_the_same_numbers_as_the_space_itself(client, db):
    install(db)
    install(db, MINIMAL)
    keep(db, "desk", Result("me", None, "get_me reported a failure: bad token", 1_700_000_000_000))
    answer = client.get("/api/v1/spaces/summary", headers=AUTH)
    assert answer.status_code == 200
    assert {row["name"] for row in answer.json()} == {"desk", MINIMAL["name"]}
    assert summary_of(client) == blocks(client).json()["summary"]


def test_a_block_the_owner_hid_is_in_no_number_on_either_route(client, db):
    install(db)
    keep(db, "desk", Result("me", None, "get_me reported a failure: bad token", 1_700_000_000_000))
    assert client.put("/api/v1/spaces/desk/layout", headers=AUTH, json={"hide": ["who"]}).status_code == 200
    summary = blocks(client).json()["summary"]
    assert summary["widgets"] == 1 and summary["alerts"] == 0
    assert summary_of(client) == summary


def test_a_space_whose_blocks_cannot_be_read_has_no_numbers_and_the_others_still_do(client, db, monkeypatch):
    from core.spaces.ports import StoreError

    install(db)
    install(db, MINIMAL)
    real = SqliteResults.of

    def of(self, space):
        if space == "desk":
            raise StoreError("the results could not be read")
        return real(self, space)

    monkeypatch.setattr(SqliteResults, "of", of)
    rows = {row["name"]: row["summary"] for row in client.get("/api/v1/spaces/summary", headers=AUTH).json()}
    assert rows["desk"] is None and rows[MINIMAL["name"]] is not None


@pytest.mark.parametrize("fault", [ValueError("a result that is not JSON"), KeyError("title"), sqlite3.OperationalError("database is locked")])
def test_a_space_that_fails_in_a_way_that_is_not_a_store_error_has_no_numbers_and_does_not_fail_the_list(client, db, monkeypatch, fault):
    install(db)
    install(db, MINIMAL)
    real = SqliteResults.of

    def of(self, space):
        if space == "desk":
            raise fault
        return real(self, space)

    monkeypatch.setattr(SqliteResults, "of", of)
    answer = client.get("/api/v1/spaces/summary", headers=AUTH)
    assert answer.status_code == 200
    rows = {row["name"]: row["summary"] for row in answer.json()}
    assert rows["desk"] is None and rows[MINIMAL["name"]] is not None


def test_the_summary_route_is_the_owners(client):
    answer = client.get("/api/v1/spaces/summary", headers={"Authorization": ""})
    assert answer.status_code == 401 and answer.json()["error"] == "unauthorized"


def test_a_space_installed_as_summary_before_the_name_was_reserved_is_still_listed_and_has_its_blocks_but_its_row_is_the_list(client, db):
    """`GET /spaces/summary` is the numbers of every space, so the row of a space that wears that name cannot be read by name; its blocks, layout and the list of spaces still answer."""
    install(db, {**MINIMAL, "name": "summary", "title": "Summary"})
    assert "summary" in [row["name"] for row in client.get("/api/v1/spaces", headers=AUTH).json()]
    assert isinstance(client.get("/api/v1/spaces/summary", headers=AUTH).json(), list), "the route is the numbers, not the space"
    assert blocks(client, "summary").status_code == 200
    assert summary_of(client, "summary") is not None

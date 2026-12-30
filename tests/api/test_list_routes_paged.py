"""Every list the console serves is paged, and its cost follows the page, not the table (a
list that passed every test on a few rows met hundreds of thousands on a long-lived install)."""

from __future__ import annotations

import json
import sqlite3

import pytest

from tests.doubles import fresh_db

V1 = "/api/v1"

#: route -> the query parameter that walks to the next page. `/audit` is read by time window: `until` is the oldest row's moment.
PAGED = {
    "/approvals": "cursor", "/audit": "until", "/memory/access": "cursor", "/memory/claims": "cursor",
    "/memory/turns": "before", "/plugin-changes": "cursor",
}
#: route -> why it has no cursor yet. Each has a `limit` with a ceiling, so a read is never the whole table.
OWED = {
    "/events": "core/api/v1/runs.py belongs to the run-recovery branch",
    "/runs": "core/api/v1/runs.py belongs to the run-recovery branch",
    "/sessions": "core/api/v1/chat.py belongs to the run-recovery branch",
    "/memory-writes": "a bare list: a cursor changes the wire's shape, so the Memory page moves with it",
    "/memory/changes": "two sources merged by time (curation runs and the owner's writes): one cursor has to name a place in both",
}
#: route -> what keeps it small without a page.
BOUNDED = {
    "/chat-folders": "folders the owner made by hand", "/models/roles": "the fixed roles", "/models/resolved": "the fixed roles",
    "/plugins": "connectors the owner installed",
    "/plugins/checked": "the checked list the build ships", "/rooms": "the rooms that are running now", "/spaces": "spaces the owner made",
    "/spaces/presets": "the presets the build ships", "/spaces/summary": "one row for each space the owner made", "/spaces/templates": "the templates the build ships", "/tokens": "tokens the owner made by hand",
    "/memory/search": "the best few matches of one query: `limit` is its whole answer",
    "/waiting/plans": "the plans the owner has not answered: one per run held at its plan, and a new turn in that conversation closes it",
}


@pytest.fixture
def api(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from core.api import create_app

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "test-token-abc")
    monkeypatch.setenv("OPENASSIST_SCHEDULER", "1")
    db = tmp_path / "openassist.db"
    fresh_db(db).close()
    client = TestClient(create_app(db))
    client.headers.update({"Authorization": "Bearer test-token-abc"})
    client.db = db
    return client


def lists(client) -> dict[str, dict]:
    """GET routes under /api/v1 that answer an array or take a `limit`: path -> its query parameters by name."""
    found = {}
    for path, ops in client.app.openapi()["paths"].items():
        get = ops.get("get")
        if not get or not path.startswith(V1 + "/") or "{" in path:
            continue
        params = {p["name"]: p for p in get.get("parameters", []) if p["in"] == "query"}
        schema = get.get("responses", {}).get("200", {}).get("content", {}).get("application/json", {}).get("schema", {})
        if schema.get("type") == "array" or "limit" in params:
            found[path[len(V1):]] = params
    return found


def test_every_list_route_is_paged_owed_or_bounded_and_a_new_one_must_say_which(api):
    found = lists(api)
    named = [*PAGED, *OWED, *BOUNDED]
    assert len(named) == len(set(named)), "a route is in two tables"
    assert sorted(set(found) - set(named)) == [], "a list route with no entry: page it, or say what bounds it"
    assert sorted(set(named) - set(found)) == [], "an entry whose route is not a list any more"


def test_a_paged_route_has_a_cursor_an_owed_one_has_none_and_both_refuse_a_page_of_a_million(api):
    found = lists(api)
    for route, cursor in PAGED.items():
        assert cursor in found[route], f"{route} has no {cursor}"
    for route in OWED:
        assert not {"cursor", "before", "until"} & set(found[route]), f"{route} has a cursor now: move it to PAGED"
    for route in [*PAGED, *OWED]:
        refused = api.get(V1 + route, params={"limit": 1_000_000})
        assert refused.status_code in (400, 422), f"{route} answered a page of a million rows with {refused.status_code}"


def grow(db, table_rows):
    conn = sqlite3.connect(db)
    with conn:
        for sql, rows in table_rows:
            conn.executemany(sql, rows)
    conn.close()


def planned(api, call) -> list[str]:
    """The query plan of every SELECT the request ran against `runs` or `plugin_changes`, as SQLite expanded each with its bound values."""
    seen: list[str] = []
    real = api.app.state.openassist_conn

    def traced():
        conn = real()
        conn.set_trace_callback(lambda sql: seen.append(sql) if sql.lstrip().upper().startswith("SELECT") and ("FROM runs" in sql or "FROM plugin_changes" in sql) else None)
        return conn

    api.app.state.openassist_conn = traced
    try:
        call()
    finally:
        api.app.state.openassist_conn = real
    plan: list[str] = []
    conn = sqlite3.connect(api.db)
    try:
        for sql in seen:
            plan += [row[-1] for row in conn.execute(f"EXPLAIN QUERY PLAN {sql}")]
    finally:
        conn.close()
    return plan


def reads_a_page(plan: list[str]) -> list[str]:
    """The lines of a plan that make a page cost the table: a full sort (a partial one, of the rows that share a sort key, is not) and a scan of `runs` that uses no index."""
    return [line for line in plan if "TEMP B-TREE FOR ORDER BY" in line or ("SCAN runs" in line and "INDEX" not in line)]


def test_the_changes_page_walks_an_index_or_the_rowid_and_sorts_nothing(api):
    grow(api.db, [("INSERT INTO plugin_changes (plugin, at, says) VALUES (?, ?, ?)", [("github", n, f"change {n}") for n in range(20)])])
    for params in ({"limit": 5}, {"limit": 5, "plugin": "github"}, {"limit": 5, "plugin": "github", "cursor": 10, "since": 3}):
        plan = planned(api, lambda params=params: api.get(f"{V1}/plugin-changes", params=params))
        assert plan, params
        assert reads_a_page(plan) == [], (params, plan)


def test_the_memory_turns_page_walks_the_started_index_and_sorts_only_runs_that_share_a_millisecond(api):
    used = json.dumps([{"path": "MEMORY.md", "line_no": 0, "claim": "", "bytes": 400, "reason": "head"}])
    insert = ("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, conversation_id, memory_used) "
              "VALUES (?, 't', 'memory', 'local', 'x', ?, 'ok', ?, ?)")
    grow(api.db, [(insert, [(f"r{n}", n, f"s{n % 4}", used) for n in range(1, 30)])])
    for params in ({"limit": 5}, {"limit": 5, "before": "20:r20"}):
        plan = planned(api, lambda params=params: api.get(f"{V1}/memory/turns", params=params))
        assert any("idx_runs_started" in line for line in plan), (params, plan)
        assert reads_a_page(plan) == [], (params, plan)

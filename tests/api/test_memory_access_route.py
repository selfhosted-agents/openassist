"""`GET /memory/access`: the memory door's log, newest first, with its filters and its pages."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from core.memory.adapters import access
from core.memory.wiring import door_for
from tests.doubles import write_note

ACCESS = "/api/v1/memory/access"
CARD = "The library card renews on the first of March; notice is due sixty days before"


@dataclass(frozen=True)
class Seen:
    memory: bool = False
    internet: bool = False


@pytest.fixture
def conn(api, tmp_path):
    from core.db import migrate as migrations

    c = migrations.connect(tmp_path / "openassist.db")
    yield c
    c.close()


@pytest.fixture
def logged(api, conn):
    """Two runs: `r1` digests, reads and searches under an internet posture; `r2` writes."""
    from core.memory.adapters import index as index_mod
    from core.memory.door import Turn

    write_note("MEMORY.md", "# Memory\n\n- The owner lives in Springfield — you, chat, 2026-01-01")
    write_note("memory/areas/home.md",
               "---\ntitle: Home\nquestion: What is currently true about the library card renewal "
               f"window?\nas_of: 2026-02-01\n---\n\n## Claims\n- {CARD} — you, chat, 2026-02-01")
    index_mod.reindex(conn)
    door, web = door_for(conn), Seen(memory=True, internet=True)
    door.digest(Turn(run="r1", words="library card renewal window", depth=8), web)
    door.memory_read("MEMORY.md", turn=Turn(run="r1", id="c1"), posture=web)
    door.memory_search("library", turn=Turn(run="r1", id="c2"), posture=web)
    door.memory_write("The ferry leaves at nine", turn=Turn(run="r2", id="c3"), posture=Seen())
    door.memory_edit_head("append", None, "The owner likes tea", turn=Turn(run="r2", id="c4"),
                          posture=Seen())
    door.digest(Turn(run="r2"), None)
    return api


def _rows(api, **params) -> list[dict]:
    answered = api.get(ACCESS, params=params)
    assert answered.status_code == 200, answered.text
    return answered.json()["rows"]


def test_an_empty_log_is_an_empty_page(api):
    assert api.get(ACCESS).json() == {"rows": [], "next": None}


def test_the_log_is_newest_first_and_a_row_has_the_declared_shape(logged):
    rows = _rows(logged)

    assert [(r["run"], r["call"], r["tool"]) for r in rows] == [
        ("r2", "", "digest"), ("r2", "c4", "memory_edit_head"), ("r2", "c3", "memory_write"),
        ("r1", "c2", "memory_search"), ("r1", "c1", "memory_read"), ("r1", "", "digest")]
    assert [r["at"] for r in rows] == sorted((r["at"] for r in rows), reverse=True)
    read = rows[4]
    assert read == {"at": read["at"], "run": "r1", "call": "c1", "tool": "memory_read",
                    "posture": {"memory": True, "internet": True}, "namespace": "head",
                    "path": "MEMORY.md", "bytes": read["bytes"]} and read["bytes"] > 0
    assert rows[2]["namespace"] == "days" and rows[2]["path"].startswith("memory/")
    assert rows[1]["path"] == "MEMORY.md" and rows[1]["posture"] == {
        "memory": False, "internet": False}


def test_a_posture_the_sentinel_never_gave_is_null_and_not_clean(logged):
    digest = _rows(logged, run="r2", tool="digest")[0]

    assert digest["posture"] is None
    assert _rows(logged, tool="memory_write")[0]["posture"] == {"memory": False, "internet": False}


def test_a_digest_and_a_search_say_which_notes_they_handed_over(logged):
    digest = _rows(logged, run="r1", tool="digest")[0]
    search = _rows(logged, tool="memory_search")[0]

    assert "path" not in digest and digest["paths"] == [
        "INDEX.md", "MEMORY.md", "memory/areas/home.md"]
    assert search["paths"] == ["memory/areas/home.md"]
    assert "paths" not in _rows(logged, tool="memory_read")[0]


def test_run_and_tool_keep_their_rows(logged):
    assert {r["run"] for r in _rows(logged, run="r1")} == {"r1"} and len(_rows(logged, run="r1")) == 3
    assert [r["tool"] for r in _rows(logged, tool="digest")] == ["digest", "digest"]
    assert [r["call"] for r in _rows(logged, run="r2", tool="memory_write")] == ["c3"]
    assert _rows(logged, run="nobody") == [] and _rows(logged, tool="web_fetch") == []


def test_since_keeps_the_rows_from_that_moment_on(logged, conn):
    for stamp, row_id in enumerate(range(1, 7), start=1000):
        conn.execute("UPDATE memory_access SET ts = ? WHERE id = ?", (stamp, row_id))
    conn.commit()

    assert len(_rows(logged, since=1000)) == 6
    assert [r["at"] for r in _rows(logged, since=1003)] == [1005, 1004, 1003]
    assert _rows(logged, since=1006) == []
    assert logged.get(ACCESS, params={"since": -1}).status_code == 422


def test_a_cursor_walks_the_log_once_a_page_at_a_time(logged):
    seen, cursor = [], 0
    while True:
        answered = logged.get(ACCESS, params={"limit": 4, "cursor": cursor}).json()
        seen.append([(r["run"], r["call"], r["tool"]) for r in answered["rows"]])
        if answered["next"] is None:
            break
        cursor = answered["next"]

    assert [len(page) for page in seen] == [4, 2]
    whole = [(r["run"], r["call"], r["tool"]) for r in _rows(logged)]
    assert [row for page in seen for row in page] == whole


def test_a_page_holds_at_most_two_hundred_rows(api, conn):
    for i in range(205):
        access.record(conn, run=f"run-{i}", turn="", kind="digest", tool="digest", posture=None)

    page = api.get(ACCESS, params={"limit": 200}).json()
    assert len(page["rows"]) == 200 and page["next"] is not None
    assert api.get(ACCESS, params={"limit": 201}).status_code == 422
    assert api.get(ACCESS, params={"limit": 0}).status_code == 422
    rest = api.get(ACCESS, params={"limit": 200, "cursor": page["next"]}).json()
    assert len(rest["rows"]) == 5 and rest["next"] is None
    assert len(api.get(ACCESS).json()["rows"]) == 50


def test_the_route_needs_the_bearer(logged):
    assert logged.get(ACCESS, headers={"Authorization": "Bearer wrong"}).status_code == 401

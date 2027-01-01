"""WHAT THE ROOM'S DOOR RECORDS IS IN A FILE THE ROOM OWNS ."""

from __future__ import annotations

import contextlib
import sqlite3
from pathlib import Path

import pytest

from core import runtime
from core.db import migrate as migrations
from core.jobs import builtin as builtin_mod
from core.memory import door as door_mod
from core.memory.adapters import access, folder
from core.memory.adapters import index as index_mod
from core.memory.adapters.inprocess import InProcessMemoryService
from core.memory.ownerlog import AccessLog
from core.memory.wiring import door_for
from core.types import now_ms
from tests.doubles import fresh_db, write_note
from tests.memory.conftest import Seen

DAY = 86_400_000


@pytest.fixture
def home(tmp_path, monkeypatch):
    """The console's database and a folder with a head and a note; `room(...)` runs the door as the room builds it."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_MEMWRITE_DIR", str(tmp_path / "no-such-trail"))
    conn = fresh_db(tmp_path / "openassist.db")
    write_note("MEMORY.md", "# Memory\n\n- The owner lives in Avalon — you, chat, 2026-01-01")
    folder.append_claim(conn, "2026-09-23", "The NAS is called wrenlow", "you, chat", actor="owner:chat", trace_id="t")
    index_mod.reindex(conn)
    yield conn
    conn.close()


@pytest.fixture
def room(monkeypatch):
    """Make this process the room: its door's rows are the room's."""
    monkeypatch.setattr(runtime, "_role", "agent")


def agent_file(conn: sqlite3.Connection) -> Path:
    return access.agent_file(conn)


def reads(conn: sqlite3.Connection, where: str = "1") -> list[sqlite3.Row]:
    with contextlib.closing(migrations.read_only(agent_file(conn))) as agent:
        return agent.execute(f"SELECT * FROM memory_reads WHERE {where} ORDER BY id").fetchall()


def console_rows(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM memory_access ORDER BY id").fetchall()


def test_a_digest_a_read_a_search_and_a_refusal_in_the_room_are_rows_of_the_rooms_file(home, room):
    door = door_for(home)
    door.digest(door_mod.Turn(run="r1", words="wrenlow", depth=8), Seen())
    door.memory_read("MEMORY.md", turn=door_mod.Turn(run="r1", id="c1"), posture=Seen(memory=True))
    door.memory_search("wrenlow", turn=door_mod.Turn(run="r1", id="c2"), posture=Seen())
    door.refusal("delete_note", {"path": "MEMORY.md"}, turn=door_mod.Turn(run="r1", id="c3"), posture=Seen(internet=True))

    assert [(r["tool"], r["kind"]) for r in reads(home)] == [("digest", "digest"), ("memory_read", "read"), ("memory_search", "search"), ("delete_note", "refused")]
    assert console_rows(home) == [], "the room wrote the console's table"
    assert agent_file(home) == Path(home.execute("PRAGMA database_list").fetchone()[2]).with_name("agent.db")


def test_the_consoles_door_keeps_its_rows_in_the_consoles_table(home):
    """No role: the process that owns `openassist.db` is the one writing it, as the console does for a change the room asked for."""
    door = door_for(home)
    door.memory_write("The ferry leaves at nine", turn=door_mod.Turn(run="r2", id="c1"), posture=Seen())
    door.memory_search("wrenlow", turn=door_mod.Turn(run="r2", id="c2"), posture=Seen())
    assert [r["kind"] for r in console_rows(home)] == ["write", "search"]
    assert not agent_file(home).exists()


def test_a_row_that_cannot_be_written_in_the_rooms_file_does_not_fail_the_call(home, room, monkeypatch):
    monkeypatch.setattr(migrations, "connect", lambda *_a, **_k: (_ for _ in ()).throw(sqlite3.OperationalError("disk full")))
    assert "wrenlow" in door_for(home).memory_search("wrenlow", turn=door_mod.Turn(run="r1"), posture=None)


def test_the_rooms_file_keeps_ninety_days_and_the_room_sweeps_it_itself(home, room, monkeypatch):
    access.record(home, run="old", turn="", kind="digest", tool="digest", posture=None, room=True)
    with contextlib.closing(migrations.connect(agent_file(home))) as agent:
        agent.execute("UPDATE memory_reads SET ts = ?", (now_ms() - 91 * DAY,))
        agent.commit()
    monkeypatch.setattr(access, "_swept_at", 0)
    access.record(home, run="new", turn="", kind="digest", tool="digest", posture=None, room=True)
    assert [r["run"] for r in reads(home)] == ["new"]
    assert access.RETENTION_DAYS == builtin_mod.ACCESS_RETENTION_DAYS == 90


def test_the_rooms_file_holds_reads_and_refusals_and_no_other_kind(home, room):
    access.record(home, run="r", turn="", kind="digest", tool="digest", posture=None, room=True)
    access.record(home, run="r", turn="", kind="write", tool="memory_write", posture=None, room=True)      # refused by the table, logged, the call goes on
    assert [r["kind"] for r in reads(home)] == ["digest"]


@pytest.fixture
def both(home, monkeypatch):
    """One run's reads in the rooms file and its change in the console's, in a known order: a clock that only moves forward."""
    clock = iter(range(1_000_000, 2_000_000))
    monkeypatch.setattr(access, "now_ms", lambda: next(clock))
    for kind, tool, room_wrote in (("digest", "digest", True), ("read", "memory_read", True), ("write", "memory_write", False),
                                   ("search", "memory_search", True), ("held", "memory_write", False), ("digest", "digest", True)):
        access.record(home, run="r1", turn="", kind=kind, tool=tool, posture=Seen(), room=room_wrote)
    return home


def test_the_owners_log_reads_both_files_newest_first(both):
    owner = InProcessMemoryService(both)
    assert isinstance(owner, AccessLog)
    assert [(r.tool, r.kind) for r in owner.access_log()] == [("digest", "digest"), ("memory_write", "held"), ("memory_search", "search"),
                                                              ("memory_write", "write"), ("memory_read", "read"), ("digest", "digest")]
    assert [r.at for r in owner.access_log()] == sorted((r.at for r in owner.access_log()), reverse=True)
    assert [r.tool for r in owner.access_log(tool="memory_write")] == ["memory_write", "memory_write"]
    newest = owner.access_log()
    assert [r.kind for r in owner.access_log(since=newest[2].at)] == ["digest", "held", "search"]


def test_one_cursor_walks_both_files_once_a_page_at_a_time(both):
    owner = InProcessMemoryService(both)
    seen, cursor = [], 0
    while True:
        page = owner.access_log(before=cursor, limit=3)
        seen += [(r.tool, r.kind) for r in page[:2]]
        if len(page) < 3:
            seen += [(r.tool, r.kind) for r in page[2:]]
            break
        cursor = page[1].id
    assert seen == [(r.tool, r.kind) for r in owner.access_log()]
    assert len({r.id for r in owner.access_log()}) == 6, "a row's id is its own across both files"


def test_a_log_with_no_room_file_is_the_consoles_rows_alone_and_reading_it_creates_nothing(home):
    access.record(home, run="r1", turn="", kind="write", tool="memory_write", posture=Seen())
    assert [r.kind for r in InProcessMemoryService(home).access_log()] == ["write"]
    assert not agent_file(home).exists(), "reading the log made the room's file"


def test_the_console_reads_the_rooms_file_and_never_writes_it(home, room):
    access.record(home, run="r1", turn="", kind="digest", tool="digest", posture=Seen(), room=True)
    before = agent_file(home).read_bytes()
    InProcessMemoryService(home).access_log()
    with contextlib.closing(migrations.read_only(agent_file(home))) as agent:
        with pytest.raises(sqlite3.OperationalError):
            agent.execute("DELETE FROM memory_reads")
    assert agent_file(home).read_bytes() == before


def test_a_row_is_stamped_later_than_the_one_before_it_in_its_own_file(home, monkeypatch):
    """The clock reads the same millisecond twice, and the rows still order: a cursor needs a time that names one row."""
    monkeypatch.setattr(access, "now_ms", lambda: 5_000)
    for _ in range(4):
        access.record(home, run="r", turn="", kind="digest", tool="digest", posture=None)
    assert [r["ts"] for r in console_rows(home)] == [5_000, 5_001, 5_002, 5_003]

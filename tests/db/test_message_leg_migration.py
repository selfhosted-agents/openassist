"""Migration 139: a background task's thread rows carry the leg they report."""

from __future__ import annotations

import shutil
import sqlite3
import threading

import pytest

from core.db import migrate as migrations
from core.sessions import store as sessions_mod
from tests import doubles

CATCH_UP = "subagent-catch-up"


def _row(conn, session_id, seq, trace, kind):
    conn.execute("INSERT INTO messages (session_id, seq, role, content, trace_id, status, created_ms, kind) "
                 "VALUES (?, ?, 'assistant', 'x', ?, 'ok', 1, ?)", (session_id, seq, trace, kind))


def _old_session(conn):
    """A conversation as a build before 139 wrote it: its own columns only (`sessions_mod.create` writes the later ones)."""
    conn.execute("INSERT INTO sessions (id, created_ms, updated_ms, title, source, attribution) VALUES ('s-old', 1, 1, 'c', 'api', 'unverified')")
    return type("Session", (), {"id": "s-old"})()


def test_rows_written_before_the_column_are_numbered_in_the_order_they_were_written(tmp_path, monkeypatch):
    real = migrations.discover
    monkeypatch.setattr(migrations, "discover", lambda: [m for m in real() if m[0] < 139])
    conn = migrations.connect(tmp_path / "old.db")
    migrations.migrate(conn)
    session = _old_session(conn)
    for seq, (trace, kind) in enumerate([("a", "subagent"), ("b", "subagent"), ("a", "subagent"), ("a", None)]):
        _row(conn, session.id, seq, trace, kind)
    conn.commit()

    monkeypatch.setattr(migrations, "discover", real)
    assert migrations.migrate(conn) == [v for v, _, _ in real() if v >= 139]
    got = [tuple(r) for r in conn.execute("SELECT trace_id, leg FROM messages ORDER BY id")]
    assert got == [("a", 0), ("b", 0), ("a", 1), ("a", None)]


def test_one_row_per_leg_is_a_constraint_for_a_task_and_not_for_other_rows(tmp_path):
    conn = migrations.connect(tmp_path / "t.db")
    migrations.migrate(conn)
    session = sessions_mod.create(conn, title="c")
    sessions_mod.append(conn, session.id, "assistant", "one", trace_id="t", kind="subagent", leg=0)
    sessions_mod.append(conn, session.id, "assistant", "two", trace_id="t", kind="subagent", leg=1)
    with pytest.raises(sqlite3.IntegrityError):
        sessions_mod.append(conn, session.id, "assistant", "again", trace_id="t", kind="subagent", leg=1)
    # An ordinary turn has no leg, and a run's pause bubble and its answer share a trace.
    sessions_mod.append(conn, session.id, "assistant", "a", trace_id="u", status="needs_approval")
    sessions_mod.append(conn, session.id, "assistant", "b", trace_id="u", status="ok")


def _old_task(tmp_path, monkeypatch, *, resumed, status, ended, rows):
    """A database as it stood before 139: a task run `resumed` times that ended `status` at `ended`."""
    from core.db.events import SqliteEventSink
    from core.types import Caps

    real = migrations.discover
    monkeypatch.setattr(migrations, "discover", lambda: [m for m in real() if m[0] < 139])
    conn = migrations.connect(tmp_path / "old.db")
    migrations.migrate(conn)
    conn.execute("ALTER TABLE events ADD COLUMN outcome TEXT")   # the sink writes today's columns: this database is behind 169 only in what the test is about
    session = _old_session(conn)
    sink = SqliteEventSink(conn)
    sink.start_run("parent", "ask", "work", "cheap", "claude_code", Caps(), ended - 10_000)
    sink.start_run("task", "go", "work", "cheap", "claude_code", Caps(), ended - 9_000)
    sink.finish_run("task", status, ended, "the answer")
    conn.execute("UPDATE runs SET parent_trace_id = 'parent', conversation_id = ?, resumed_count = ? WHERE trace_id = 'task'",
                 (session.id, resumed))
    for seq, (said, created) in enumerate(rows):
        conn.execute("INSERT INTO messages (session_id, seq, role, content, trace_id, status, created_ms, kind) "
                     "VALUES (?, ?, 'assistant', 'x', 'task', ?, ?, 'subagent')", (session.id, seq, said, created))
    conn.commit()
    monkeypatch.setattr(migrations, "discover", real)
    migrations.migrate(conn)
    return conn


def _owed(conn):
    """What the door's boot finds owed. The catch-up it starts opens its own connection on the test's database, so it is joined here, before the test's tmp dir can be removed under it."""
    from core.agent.subagents import follower

    before = set(threading.enumerate())
    owed = follower.on_door_boot(conn, db_path=conn.execute("PRAGMA database_list").fetchone()["file"])["owed"]
    doubles.join_threads_started_since(before, named=(CATCH_UP,))
    return owed


def test_a_task_that_lost_an_earlier_leg_is_not_owed_its_last_report_again(tmp_path, monkeypatch):
    """Leg 0's card was never written, so leg 1's report is the task's only row and write order calls it leg 0."""
    from core.types import now_ms

    ended = now_ms() - 3_600_000
    conn = _old_task(tmp_path, monkeypatch, resumed=1, status="ok", ended=ended, rows=[("ok", ended + 5)])
    assert conn.execute("SELECT leg FROM messages WHERE trace_id = 'task'").fetchone()["leg"] == 1
    assert _owed(conn) == []


@pytest.mark.parametrize("said", ["needs_approval", "cancelled"])
def test_a_task_whose_last_leg_was_never_written_is_still_owed_it(tmp_path, monkeypatch, said):
    """The catch-up's own case, and the control for the anchor: the one row is leg 0's card (or its stop)."""
    from core.types import now_ms

    ended = now_ms() - 3_600_000
    conn = _old_task(tmp_path, monkeypatch, resumed=1, status="ok", ended=ended, rows=[(said, ended - 5_000)])
    assert conn.execute("SELECT leg FROM messages WHERE trace_id = 'task'").fetchone()["leg"] == 0
    assert _owed(conn) == ["task"]


def test_a_task_with_every_leg_written_keeps_the_order_it_was_written_in(tmp_path, monkeypatch):
    from core.types import now_ms

    ended = now_ms() - 3_600_000
    conn = _old_task(tmp_path, monkeypatch, resumed=1, status="ok", ended=ended,
                     rows=[("needs_approval", ended - 5_000), ("ok", ended + 5)])
    assert [r["leg"] for r in conn.execute("SELECT leg FROM messages WHERE trace_id = 'task' ORDER BY id")] == [0, 1]
    assert _owed(conn) == []


def test_a_catch_up_that_loses_its_database_stops_and_says_so_instead_of_crashing_its_thread(tmp_path, monkeypatch, caplog):
    """The catch-up the door starts to deliver what is owed opens a connection of its own."""
    from core.agent.subagents import follower
    from core.types import now_ms

    ended = now_ms() - 3_600_000
    conn = _old_task(tmp_path, monkeypatch, resumed=1, status="ok", ended=ended, rows=[("needs_approval", ended - 5_000)])
    opened, gone = threading.Event(), threading.Event()
    real = migrations.shared_file.create_group_writable

    def held(target, *args, **kwargs):
        made = real(target, *args, **kwargs)
        if threading.current_thread().name == CATCH_UP:                    # between making the file and opening it: the instant a removal can land in
            opened.set()
            assert gone.wait(10)
        return made

    monkeypatch.setattr(migrations.shared_file, "create_group_writable", held)
    unhandled: list = []
    monkeypatch.setattr(threading, "excepthook", unhandled.append)
    before = set(threading.enumerate())
    with caplog.at_level("WARNING", logger=follower.__name__):
        owed = follower.on_door_boot(conn, db_path=conn.execute("PRAGMA database_list").fetchone()["file"])["owed"]
        assert owed == ["task"] and opened.wait(10)
        shutil.rmtree(tmp_path)
        gone.set()
        doubles.join_threads_started_since(before, named=(CATCH_UP,))
    tmp_path.mkdir()                                                       # so the fixture's own removal finds what it made
    assert unhandled == [], unhandled
    assert "could not open the database" in caplog.text and "next boot" in caplog.text

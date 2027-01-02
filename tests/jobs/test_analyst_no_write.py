"""The analyst writes nothing but findings."""

from __future__ import annotations

import sqlite3

import pytest

from tests.jobs import analyst_kit
from tests.jobs.analyst_kit import POLICY, drive, row

#: Every tool the policy lets a caller change state with, by the word of its name; none may be in the scope.
WRITERS = {"memory_write", "memory_edit_head", "write_file", "delete_note", "move_note", "promote",
           "create_standing_task", "spawn", "request_box_host", "bash", "Bash", "Write", "Edit",
           "load_skill", "join"}
OWN = {"analyst_runs", "analyst_findings", "analyst_heartbeat"}


def test_the_scope_the_analyst_holds_names_no_tool_that_writes():
    scope = POLICY["scopes"][POLICY["jobs"]["analyst"]["scope"]]
    assert POLICY["jobs"]["analyst"]["scope"] == "analyst-read"
    assert set(scope["tools"]) == {"recall_output", "audit_read", "ntfy_post"}
    assert not set(scope["tools"]) & WRITERS and "connectors" not in scope


def test_its_one_outbound_is_the_ntfy_post_and_its_one_read_is_the_audit_read():
    job = POLICY["jobs"]["analyst"]
    assert job["outbound"] == [{"tool": "ntfy_post", "method": "POST"}]
    assert [(r["tool"], r["streams"]) for r in job["reads"]] == [("audit_read", ["decisions"])]
    assert POLICY["tool_hosts"]["ntfy_post"] == "ntfy.sh"


def test_no_other_job_holds_its_scope_and_it_holds_no_other():
    assert [n for n, j in POLICY["jobs"].items() if j["scope"] == "analyst-read"] == ["analyst"]


def _only_its_own(wrote: list[str]):
    writes = {sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE}

    def authorize(action, table, *_rest):
        if action in writes and table not in OWN:
            wrote.append(table)
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK
    return authorize


def test_a_whole_run_writes_to_no_table_but_its_own(conn):
    for n in range(3):
        conn.execute("INSERT INTO job_runs (job, scheduled_for, started_ts, status) VALUES ('curate', ?, ?, 'ok')",
                     (analyst_kit.NOW - n * 1000 - 1, analyst_kit.NOW - n * 1000 - 1))
    conn.commit()
    analyst_kit.set_topic(conn, analyst_kit.TOPIC)              # the owner's setting, written before the run
    wrote: list[str] = []
    conn.set_authorizer(_only_its_own(wrote))
    try:
        _, found, ntfy = drive(conn, breaks=["x:1: broken"], decisions=[row(1, principal="svc:ghost"), row(2)])
    finally:
        conn.set_authorizer(None)
    assert wrote == [], f"the analyst tried to write {wrote}"
    assert [f["tier"] for f in found if f["tier"] == "critical"] and len(ntfy.sent) == 2


def test_control_the_authorizer_refuses_a_write_outside_the_analysts_tables(conn):
    wrote: list[str] = []
    conn.set_authorizer(_only_its_own(wrote))
    try:
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute("INSERT INTO job_runs (job, scheduled_for, status) VALUES ('curate', 1, 'ok')")
    finally:
        conn.set_authorizer(None)
    assert wrote == ["job_runs"]

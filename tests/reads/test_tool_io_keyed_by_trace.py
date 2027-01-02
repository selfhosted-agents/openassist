"""Migrations 088 and 094: a tool call's kept arguments and output belong to the call that made them."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from core.api import create_app
from core.db import migrate as migrations
from core.db.events import SqliteEventSink
from core.compaction.adapters import outputs as recall
from core.agent.loop import replay
from core.agent.subagents import tasks as subagents_loop
from core.views.reads import subagent_tree
from core.views.reads.runs import run_tree
from core.views.reads.trace import steps_of
from core.types import Caps, Event
from tests.doubles import fresh_db


def _run_with_a_call(sink: SqliteEventSink, trace: str, query: str, found: str) -> None:
    sink.start_run(trace, "find it", "work", "cheap", "provider:custom", Caps(), 1000)
    sink.emit(Event(trace_id=trace, span_id=f"{trace}-turn", kind="model_call", ts=1100))
    sink.emit(Event(trace_id=trace, span_id="call_0", parent_id=f"{trace}-turn",
                    kind="tool_call", ts=1200, tool="memory_search",
                    tool_input={"query": query}, says=found))
    sink.finish_run(trace, "ok", 1300, "done")


def _tool_row(tree: list[dict]) -> dict:
    for node in tree:
        if node["kind"] == "tool_call":
            return node
        found = _tool_row(node.get("children") or [])
        if found:
            return found
    return {}


def test_two_runs_that_reuse_a_call_id_each_keep_their_own_input_and_output(tmp_path,
                                                                           monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    path = tmp_path / "openassist.db"
    conn = fresh_db(path)
    sink = SqliteEventSink(conn)
    _run_with_a_call(sink, "run-a", "boats", "a's answer")
    _run_with_a_call(sink, "run-b", "trains", "b's answer")

    for trace, query, found in (("run-a", "boats", "a's answer"),
                                ("run-b", "trains", "b's answer")):
        tool = next(s for s in steps_of(conn, trace)["steps"] if s["kind"] == "tool_call")
        assert (tool["input"], tool["says"]) == ({"query": query}, found), f"{trace}'s trace reads another run's call_0"
    conn.close()

    client = TestClient(create_app(path))
    for trace, query, found in (("run-a", "boats", "a's answer"),
                                ("run-b", "trains", "b's answer")):
        tool = _tool_row(client.get(f"/api/v1/runs/{trace}").json()["tree"])
        assert (tool.get("input"), tool.get("says")) == ({"query": query}, found), (
            f"/runs/{trace} reads another run's call_0")


def test_a_resumed_leg_keeps_its_own_step_when_its_reply_remints_an_earlier_call_id(db):
    """The wall."""
    sink = SqliteEventSink(db)
    sink.start_run("run-r", "find it", "work", "cheap", "provider:custom", Caps(), 1000)
    sink.emit(Event(trace_id="run-r", span_id="run-r-turn1", kind="model_call", ts=1100))
    sink.emit(Event(trace_id="run-r", span_id="call_0", parent_id="run-r-turn1",
                    kind="tool_call", ts=1200, tool="memory_search",
                    tool_input={"query": "boats"}, says="a's answer"))
    sink.finish_run("run-r", "needs_approval", 1300, "Waiting for you to approve it.")

    plan = replay.plan_resume(db, "run-r")
    assert replay.claim_resume(db, plan)

    sink.emit(Event(trace_id="run-r", span_id="run-r-turn2", kind="model_call", ts=1400))
    sink.emit(Event(trace_id="run-r", span_id="call_0", parent_id="run-r-turn2",
                    kind="tool_call", ts=1500, tool="web_fetch",
                    tool_input={"url": "https://x"}, says="b's answer"))
    sink.finish_run("run-r", "ok", 1600, "done")

    calls = [s for s in steps_of(db, "run-r")["steps"] if s["kind"] == "tool_call"]
    assert len(calls) == 2, "a resumed leg's reused call id must not erase the earlier one"
    assert (calls[0]["tool"], calls[0]["input"], calls[0]["says"]) == (
        "memory_search", {"query": "boats"}, "a's answer"), (
        "leg one's own step now reads leg two's collision")
    assert (calls[1]["tool"], calls[1]["input"], calls[1]["says"]) == (
        "web_fetch", {"url": "https://x"}, "b's answer")

    tree = run_tree(db, "run-r")["tree"]

    def _flatten(nodes):
        for node in nodes:
            yield node
            yield from _flatten(node["children"])

    tools = sorted((n for n in _flatten(tree) if n["kind"] == "tool_call"),
                   key=lambda n: n["id"])
    assert len(tools) == 2
    assert (tools[0]["tool"], tools[0]["input"], tools[0]["says"]) == (
        "memory_search", {"query": "boats"}, "a's answer"), (
        "run_tree reads leg two's collision onto leg one's row")
    assert (tools[1]["tool"], tools[1]["input"], tools[1]["says"]) == (
        "web_fetch", {"url": "https://x"}, "b's answer")


def test_a_paused_call_replayed_by_its_own_resume_still_reads_as_one_step(db):
    """The paused call and its resumed execution share run and id: two rows now."""
    sink = SqliteEventSink(db)
    sink.start_run("run-p", "x", "work", "cheap", "provider:custom", Caps(), 1000)
    for says in ("", "what it returned"):
        sink.emit(Event(trace_id="run-p", span_id="call_0", kind="tool_call", ts=1200,
                        tool="memory_search", tool_input={"query": "q"}, says=says))

    calls = [s for s in steps_of(db, "run-p")["steps"] if s["kind"] == "tool_call"]
    assert len(calls) == 2
    assert (calls[0]["input"], calls[0]["says"]) == ({"query": "q"}, "")
    assert (calls[1]["input"], calls[1]["says"]) == ({"query": "q"}, "what it returned")


def test_a_colliding_spawn_span_does_not_multiply__tree_sqls_spend(db):
    """`core.views.reads.subagents._TREE_SQL` used to LEFT JOIN `tool_outputs` by `(trace_id, span_id)` to find the
    spawn's own answer."""
    sink = SqliteEventSink(db)
    sink.start_run("t-parent", "look into the boat", "work", "cheap", "provider:custom",
                   Caps(), 1000, model="stub-large")
    child = subagents_loop.create_row(db, "t-parent", "call-spawn", title="boat name",
                                      effort="light", route_why="effort=light → background models",
                                      task="find: boat name")
    sink.emit(Event(trace_id="t-parent", span_id="call-spawn", kind="tool_call", ts=1020,
                    tool="spawn", status="ok", latency_ms=4,
                    tool_input={"task": "find the boat's name", "title": "boat name"},
                    says=json.dumps({"subagent": child, "title": "boat name",
                                     "status": "queued", "model": "custom/stub-small",
                                     "why": "effort=light → background models"})))
    # A second, unrelated call reusing the spawn's own span within the SAME trace — the collision
    # precondition: a second `tool_outputs` row now shares (trace_id, span_id) with the spawn's.
    sink.emit(Event(trace_id="t-parent", span_id="call-spawn", parent_id="run-r-turn1",
                    kind="tool_call", ts=1030, tool="memory_search",
                    tool_input={"query": "boats"}, says=json.dumps({"unrelated": True})))
    sink.emit(Event(trace_id=child, span_id=f"{child}-m1", kind="model_call", ts=1100,
                    provider="custom", model="stub-small", tier="cheap", tokens_in=120,
                    tokens_out=30, cost=0.002, latency_ms=90))

    tree = subagent_tree(db, "t-parent")
    node = next(n for n in tree["subagents"] if n["trace_id"] == child)
    assert (node["tokens_in"], node["tokens_out"], node["cost"]) == (120, 30, 0.002), (
        "a colliding span row doubled the child's summed spend")


def test_rows_written_before_088_survive_the_rebuild(tmp_path, monkeypatch):
    """A database that stopped at 087, brought forward by the real runner: every row is copied."""
    every = migrations.discover()
    monkeypatch.setattr(migrations, "discover", lambda: [m for m in every if m[0] <= 87])
    conn = migrations.connect(tmp_path / "old.db")
    migrations.migrate(conn)
    assert migrations.applied_version(conn) == 87
    monkeypatch.setattr(migrations, "discover", lambda: every)
    conn.execute("INSERT INTO tool_outputs (span_id, trace_id, output) VALUES "
                 "('call_0', 'run-old', 'kept')")
    conn.execute("INSERT INTO tool_inputs (span_id, trace_id, input) VALUES "
                 "('call_0', 'run-old', '{\"q\": 1}')")
    conn.commit()

    assert 88 in migrations.migrate(conn)
    assert [tuple(r) for r in conn.execute("SELECT span_id, trace_id, output FROM tool_outputs")
            ] == [("call_0", "run-old", "kept")]
    assert [tuple(r) for r in conn.execute("SELECT span_id, trace_id, input FROM tool_inputs")
            ] == [("call_0", "run-old", '{"q": 1}')]
    for table in ("tool_outputs", "tool_inputs"):
        key = sorted((r["pk"], r["name"]) for r in conn.execute(f"PRAGMA table_info({table})")
                     if r["pk"])
        assert key == [(1, "trace_id"), (2, "event_id")], f"{table} is keyed by {key}"
    conn.close()


def test_the_094_backfill_is_correct_on_pre_094_data_and_every_reader_agrees(tmp_path,
                                                                             monkeypatch):
    """Migrate to 93 by the real runner, plant pre-094 rows exactly as 088 left them."""
    every = migrations.discover()
    monkeypatch.setattr(migrations, "discover", lambda: [m for m in every if m[0] <= 93])
    conn = migrations.connect(tmp_path / "pre094.db")
    migrations.migrate(conn)
    assert migrations.applied_version(conn) == 93
    conn.execute("ALTER TABLE events ADD COLUMN outcome TEXT")   # the sink writes today's columns: this database is behind 170 only in what the test is about

    def _event_id(trace: str, ts: int) -> int:
        return conn.execute("SELECT id FROM events WHERE trace_id = ? AND ts = ?",
                            (trace, ts)).fetchone()[0]

    sink = SqliteEventSink(conn)

    # run-pr: a pause, then its own resumed execution, sharing "call_0" — the pair 088's own
    # key already protected. Only the resume ever wrote an output.
    sink.start_run("run-pr", "find it", "work", "cheap", "provider:custom", Caps(), 1000)
    sink.emit(Event(trace_id="run-pr", span_id="call_0", kind="tool_call", ts=1100,
                    status="needs_approval", tool="memory_search", ns="memory"))
    pause_id = _event_id("run-pr", 1100)
    sink.emit(Event(trace_id="run-pr", span_id="call_0", kind="tool_call", ts=1200,
                    status="ok", tool="memory_search", ns="memory"))
    resume_id = _event_id("run-pr", 1200)
    sink.finish_run("run-pr", "ok", 1300, "done")
    conn.execute("INSERT OR REPLACE INTO tool_outputs (span_id, trace_id, output) VALUES "
                 "('call_0', 'run-pr', 'what it returned')")
    conn.execute("INSERT OR REPLACE INTO tool_inputs (span_id, trace_id, input) VALUES "
                 "('call_0', 'run-pr', '{\"query\": \"boats\"}')")

    # run-x: two genuinely DIFFERENT calls that collided on a re-minted "call_0" — the
    # collision 088's key did not scope to. 088's INSERT OR REPLACE let leg two's write
    # erase leg one's outright, so only leg two's row survived to 093.
    sink.start_run("run-x", "find it", "work", "cheap", "provider:custom", Caps(), 2000)
    sink.emit(Event(trace_id="run-x", span_id="call_0", kind="tool_call", ts=2100,
                    status="ok", tool="memory_search", ns="memory"))
    leg1_id = _event_id("run-x", 2100)
    sink.emit(Event(trace_id="run-x", span_id="call_0", kind="tool_call", ts=2200,
                    status="ok", tool="web_fetch", ns="memory"))
    leg2_id = _event_id("run-x", 2200)
    sink.finish_run("run-x", "ok", 2300, "done")
    conn.execute("INSERT OR REPLACE INTO tool_outputs (span_id, trace_id, output) VALUES "
                 "('call_0', 'run-x', 'b page')")
    conn.execute("INSERT OR REPLACE INTO tool_inputs (span_id, trace_id, input) VALUES "
                 "('call_0', 'run-x', '{\"url\": \"https://b\"}')")

    # An orphan side row with no matching event at all — a defensive guard, not a day-to-day
    # path.
    conn.execute("INSERT INTO tool_outputs (span_id, trace_id, output) VALUES "
                 "('gone', 'run-x', 'orphaned output')")
    conn.execute("INSERT INTO tool_inputs (span_id, trace_id, input) VALUES "
                 "('gone', 'run-x', '{\"orphan\": true}')")
    conn.commit()

    monkeypatch.setattr(migrations, "discover", lambda: every)
    assert 94 in migrations.migrate(conn)

    # THE BACKFILL: outputs credited to the LATEST matching event, inputs to EVERY matching
    # one, an orphan given its own negative id.
    assert dict(conn.execute(
        "SELECT event_id, output FROM tool_outputs WHERE trace_id = 'run-pr'")) == {
        resume_id: "what it returned"}
    assert dict(conn.execute(
        "SELECT event_id, input FROM tool_inputs WHERE trace_id = 'run-pr'")) == {
        pause_id: '{"query": "boats"}', resume_id: '{"query": "boats"}'}

    assert dict(conn.execute(
        "SELECT event_id, output FROM tool_outputs WHERE trace_id = 'run-x' "
        "AND span_id = 'call_0'")) == {leg2_id: "b page"}, (
        "the output must land on the LATER of the two colliding calls")
    assert dict(conn.execute(
        "SELECT event_id, input FROM tool_inputs WHERE trace_id = 'run-x' "
        "AND span_id = 'call_0'")) == {leg1_id: '{"url": "https://b"}',
                                       leg2_id: '{"url": "https://b"}'}, (
        "the one surviving input string must ride onto every matching event, the same "
        "display the pre-094 reader already gave")

    orphan_out, orphan_in = (conn.execute(
        f"SELECT event_id FROM tool_{kind} WHERE trace_id = 'run-x' AND span_id = 'gone'"
        ).fetchone()[0] for kind in ("outputs", "inputs"))
    assert orphan_out < 0 and orphan_in < 0, "an orphan row gets its own negative id, never 0"

    # WHAT steps_of AND run_tree SHOW for this history, now that it has migrated.
    pr_steps = [s for s in steps_of(conn, "run-pr")["steps"] if s["kind"] == "tool_call"]
    assert [s["says"] for s in pr_steps] == ["", "what it returned"], 'the pause step must say nothing'
    assert [s["input"] for s in pr_steps] == [{"query": "boats"}, {"query": "boats"}]

    x_steps = [s for s in steps_of(conn, "run-x")["steps"] if s["kind"] == "tool_call"]
    assert [s["tool"] for s in x_steps] == ["memory_search", "web_fetch"]
    assert [s["says"] for s in x_steps] == ["", "b page"], "leg one's own step must not read leg two's output"
    assert [s["input"] for s in x_steps] == [{"url": "https://b"}, {"url": "https://b"}]

    def _flatten(nodes):
        for node in nodes:
            yield node
            yield from _flatten(node["children"])

    tools = sorted((n for n in _flatten(run_tree(conn, "run-x")["tree"])
                    if n["kind"] == "tool_call"), key=lambda n: n["id"])
    assert [(t["tool"], t["says"]) for t in tools] == [
        ("memory_search", None), ("web_fetch", "b page")], (
        "run_tree must not read leg two's collision onto leg one's row")

    # A NATIVE row, written after the migration, reusing "call_0" a third time on run-x —
    # the exact re-mint 094 now survives instead of erasing anything.
    sink.emit(Event(trace_id="run-x", span_id="call_0", kind="tool_call", ts=2400,
                    status="ok", tool="web_fetch", ns="memory", says="fresher page",
                    tool_input={"url": "https://c"}))
    leg3_id = _event_id("run-x", 2400)
    assert leg3_id > leg2_id

    # recall._RECORDED: newest wins under a ref reused by more than one physical row.
    assert recall.recorded_output(conn, trace_id="run-x", ns="memory", ref="call_0") == (
        "fresher page"), "recall must pick the newest row under a reused ref, not any older one"

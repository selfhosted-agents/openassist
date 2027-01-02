"""Background tasks: the parent link, the stop walk, the slots, and who writes the thread."""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import threading
import time

import pytest

from core import runtime
from core.db import migrate as migrations
from core.db.events import SqliteEventSink
from core.runs import cancel as cancel_mod
from core.agent.loop import runbus
from core.agent.subagents import tasks as subagents
from core.agent.subagents import delivery as delivery_mod
from core.agent.subagents import followup as subagents_followup
from core.agent.subagents import slots as slots_mod
from core.agent.loop.outcome import RunOutcome, RunRequest
from core.sessions import store as sessions_mod
from core.types import Caps, new_id, now_ms
from tests.doubles import answered_parent, fresh_db, join_threads_started_since, parent_run


class Script:
    """What each fake run does, keyed by the request's text: wait on a gate (reading the stop
    as it waits), then end with a status. Anything not named answers at once."""

    def __init__(self):
        self.gates: dict[str, threading.Event] = {}
        self.endings: dict[str, str] = {}
        self.started: list[str] = []

    def hold(self, text: str) -> threading.Event:
        self.gates[text] = threading.Event()
        return self.gates[text]

    async def execute(self, conn, request, **hooks):
        sink = SqliteEventSink(conn)
        sink.start_run(request.trace_id, request.text, "work", "auto", "fake", Caps(),
                       now_ms(), source=request.source)
        self.started.append(request.text)
        gate = self.gates.get(request.text)
        while gate is not None and not gate.is_set():
            if cancel_mod.requested(conn, request.trace_id):
                status, out = sink.finish_run(request.trace_id, "cancelled", now_ms(),
                                              f"stopped: {request.text}")
                return RunOutcome(request.trace_id, status, out)
            await asyncio.sleep(0.02)
        ending = self.endings.get(request.text, "ok")
        status, out = sink.finish_run(request.trace_id, ending, now_ms(),
                                      f"answer to {request.text}")
        return RunOutcome(request.trace_id, status, out)


@pytest.fixture
def room(tmp_path, monkeypatch):
    """A database, scripted runs and two slots for one test."""
    from core.agent.loop import run as run_mod

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_WORKSPACE", str(tmp_path / "workspace"))
    monkeypatch.delenv("OPENASSIST_CELL_URL", raising=False)
    (tmp_path / "workspace").mkdir()
    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    runbus._reset_for_tests()
    script = Script()
    monkeypatch.setattr(run_mod, "execute_task", script.execute)
    # core.agent.subagents.slots owns SLOTS; core.agent.subagents.tasks only re-exports a reference
    # fixed at import time, so patching it here would leave the real gate untouched.
    monkeypatch.setattr(slots_mod, "SLOTS", subagents.SubagentSlots(2))
    monkeypatch.setattr(delivery_mod, "_DEFER_POLL_S", 0.02)
    # NO FOLLOW-UP TURN unless a test asks for one (`core.agent.subagents.followup`): it is a foreground turn, which defers every report after it.
    monkeypatch.setattr(delivery_mod, "_after_report", None)
    already_running = set(threading.enumerate())
    yield db_path, conn, script
    for gate in script.gates.values():
        gate.set()
    # The test is over, and what waits on a run waits for nothing now: a report deferred behind
    # a foreground turn polls until that turn is over (a `parent_run` left `running` never is),
    # and a follower, a relay or a slot waits on the row of a run that was never going to end.
    monkeypatch.setattr(delivery_mod, "foreground_busy", lambda *_a, **_k: False)
    with conn:
        conn.execute("UPDATE runs SET status = 'cancelled', ended_ts = ? WHERE status IN "
                     f"({','.join('?' * len(cancel_mod.UNSETTLED))})",
                     (now_ms(), *cancel_mod.UNSETTLED))
    # Joined while this test's own patches are still in force; a thread that will not end fails
    # this test by name (`tests.doubles.join_threads_started_since` says why it must).
    join_threads_started_since(already_running)
    conn.close()


def _wait(predicate, timeout_s: float = 60.0, what: str = "condition") -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError(f"timed out waiting for {what}")


def _status(conn, trace_id: str) -> str:
    return conn.execute("SELECT status FROM runs WHERE trace_id = ?",
                        (trace_id,)).fetchone()["status"]


def _conversation(conn, title: str = "c") -> str:
    return sessions_mod.create(conn, title=title).id


def _foreground(db_path, script, conversation: str, text: str, *, hold: bool = True):
    """A foreground turn the ordinary way: runbus.launch with the conversation lock."""
    gate = script.hold(text) if hold else None
    trace_id = new_id()

    def bookkeeping(conn, outcome):
        # What `core/chat.turn`'s own finish does: the answer row, by the run's trace.
        with contextlib.suppress(Exception):
            sessions_mod.append(conn, conversation, "assistant", outcome.output,
                                trace_id=outcome.trace_id, status=outcome.status)
        return {}

    future = runbus.launch(db_path, RunRequest(text=text, trace_id=trace_id, source="chat"),
                           conversation_id=conversation, finish=bookkeeping)
    return trace_id, future, gate


def _spawn(db_path, conn, script, parent: str, text: str, *, hold: bool = True,
           finish=subagents.deliver_leg, title: str | None = None):
    gate = script.hold(text) if hold else None
    child = subagents.create_row(conn, parent, "span-1", title=title or text, task=text)
    # The conversation is passed as a spawn will pass it: the row keeps it, and the lock
    # must still not be taken for it.
    conversation = conn.execute("SELECT conversation_id FROM runs WHERE trace_id = ?",
                                (child,)).fetchone()[0]
    future = runbus.launch(db_path, RunRequest(text=text, trace_id=child, source="subagent"),
                           kind="subagent", finish=finish, conversation_id=conversation)
    return child, future, gate


def _subagent_rows(conn, trace_id: str) -> list:
    return conn.execute("SELECT content, status, leg FROM messages WHERE trace_id = ? "
                        "AND kind = 'subagent' ORDER BY id", (trace_id,)).fetchall()


def _no_database_locked(*traces: str) -> None:
    for trace_id in traces:
        for _name, payload in runbus.backlog_of(trace_id):
            assert "database is locked" not in str(payload), (trace_id, payload)


def test_migration_092_adds_the_parent_link_and_the_row_kind(room):
    _db, conn, _script = room
    runs = {r["name"]: r for r in conn.execute("PRAGMA table_info(runs)")}
    for column in ("parent_trace_id", "parent_span_id", "depth", "title", "effort",
                   "route_why", "began_ms"):
        assert column in runs, column
    assert runs["depth"]["notnull"] == 1 and runs["depth"]["dflt_value"] == "0"
    assert "kind" in {r["name"] for r in conn.execute("PRAGMA table_info(messages)")}
    indexes = {r["name"] for r in conn.execute("PRAGMA index_list(runs)")}
    assert "idx_runs_parent" in indexes


def test_a_spawn_inherits_the_conversation_and_sits_one_level_down(room):
    db_path, conn, script = room
    conversation = _conversation(conn)
    parent, future, gate = _foreground(db_path, script, conversation, "Q1")
    _wait(lambda: _status(conn, parent) == "running", what="the parent to run")
    child = subagents.create_row(conn, parent, "span-9", title="research X",
                                 effort="light", route_why="effort=light", task="look it up")
    row = conn.execute("SELECT * FROM runs WHERE trace_id = ?", (child,)).fetchone()
    assert row["status"] == "queued" and row["depth"] == 1
    assert row["conversation_id"] == conversation and row["parent_trace_id"] == parent
    assert (row["parent_span_id"], row["title"], row["effort"], row["route_why"]) == (
        "span-9", "research X", "light", "effort=light")
    assert row["began_ms"] is None
    gate.set()
    future.result(timeout=60)


def test_a_spawn_after_the_stop_is_refused(room):
    db_path, conn, script = room
    parent, future, gate = _foreground(db_path, script, _conversation(conn), "Q1")
    _wait(lambda: _status(conn, parent) == "running", what="the parent to run")
    cancel_mod.request(conn, parent)
    with pytest.raises(subagents.SpawnRefused) as refused:
        subagents.create_row(conn, parent, "s", title="too late")
    assert refused.value.code == "spawn-stopped"
    assert conn.execute("SELECT COUNT(*) FROM runs WHERE parent_trace_id = ?",
                        (parent,)).fetchone()[0] == 0
    future.result(timeout=60)


def test_a_subagent_cannot_start_another(room):
    db_path, conn, script = room
    parent, future, gate = _foreground(db_path, script, _conversation(conn), "Q1")
    _wait(lambda: _status(conn, parent) == "running", what="the parent to run")
    child = subagents.create_row(conn, parent, "s", title="child")
    with pytest.raises(subagents.SpawnRefused) as refused:
        subagents.create_row(conn, child, "s2", title="grandchild")
    assert refused.value.code == "spawn-nested"
    gate.set()
    future.result(timeout=60)


def test_launch_refuses_a_subagent_with_no_spawn_row(room):
    db_path, _conn, _script = room
    with pytest.raises(ValueError):
        runbus.launch(db_path, RunRequest(text="x", trace_id=new_id()), kind="subagent")


def test_the_slot_gate_waits_narrows_widens_and_gives_up_on_a_stop():
    slots = subagents.SubagentSlots(2)
    assert slots.acquire() and slots.acquire()
    stop = threading.Event()
    got: list[bool] = []
    waiter = threading.Thread(target=lambda: got.append(
        slots.acquire(stop.is_set, slice_s=0.02)))
    waiter.start()
    time.sleep(0.1)
    assert not got, "a third holder got a slot past a full gate"
    slots.narrow()
    slots.release()
    time.sleep(0.1)
    assert not got, "narrowed to one with one held, a waiter still got in"
    slots.widen()
    waiter.join(timeout=60)
    assert got == [True]
    assert slots.held == 2

    stop.set()
    assert slots.acquire(stop.is_set, slice_s=0.02) is False
    assert slots.held == 2, "a stopped waiter must hold nothing"


def test_begin_releases_the_exact_gate_it_acquired(room):
    """The latent nit `runbus.py`'s release closed."""
    conn = room[1]
    parent = new_id()
    runbus.queue_run(conn, RunRequest(text="Q1", trace_id=parent, source="chat"), parent)
    with conn:
        conn.execute("UPDATE runs SET status = 'running' WHERE trace_id = ?", (parent,))
    child = subagents.create_row(conn, parent, "s", title="t", task="t")
    gate = subagents.SubagentSlots(1)

    won = subagents.begin(conn, child, slots=gate)

    assert won is gate, "begin() must hand back the exact gate it acquired from"
    assert gate.held == 1 and slots_mod.SLOTS.held == 0, 'an explicit gate holds the slot'
    won.release()
    assert gate.held == 0, "the caller releases the gate begin() actually used"


def test_a_foreground_turn_is_not_held_behind_two_running_subagents(room):
    """The lock skip."""
    db_path, conn, script = room
    conversation = _conversation(conn)
    parent, first, gate = _foreground(db_path, script, conversation, "Q1")
    _wait(lambda: _status(conn, parent) == "running", what="the parent to run")
    a, fa, ga = _spawn(db_path, conn, script, parent, "task a")
    b, fb, gb = _spawn(db_path, conn, script, parent, "task b")
    _wait(lambda: _status(conn, a) == "running" and _status(conn, b) == "running",
          what="two subagents running")
    # Spawning it alongside a and b and then waiting for "a and b running" assumed spawn order is slot-
    # acquisition order — on a slow box, c's worker can reach `begin()` before b's does and take the second
    # slot itself, so b never runs and the wait above hangs.
    c, fc, gc = _spawn(db_path, conn, script, parent, "task c", hold=False)
    gate.set()
    first.result(timeout=60)

    started = time.monotonic()
    second, future, _ = _foreground(db_path, script, conversation, "Q2", hold=False)
    outcome = future.result(timeout=60)
    took = time.monotonic() - started
    assert outcome.status == "ok" and took < 3.0, took
    assert "queued" not in [name for name, _ in runbus.backlog_of(second)], (
        "the foreground turn waited behind a background task")

    time.sleep(0.2)
    row = conn.execute("SELECT status, began_ms FROM runs WHERE trace_id = ?", (c,)).fetchone()
    assert row["status"] == "queued" and row["began_ms"] is None, 'a third subagent started past two full slots'
    ga.set()
    assert fc.result(timeout=60).status == "ok"
    gb.set()
    fa.result(timeout=60)
    fb.result(timeout=60)
    assert slots_mod.SLOTS.held == 0
    _no_database_locked(parent, second, a, b, c)


def test_the_thread_reads_q1_a1_q2_a2_then_the_report(room, monkeypatch):
    """Delivery defers behind a live foreground turn."""
    from core import chat as chat_mod

    db_path, conn, script = room
    monkeypatch.setattr(delivery_mod, "_after_report", subagents_followup.after_a_report)
    session = sessions_mod.get(conn, _conversation(conn))

    def ask(text: str):
        gate = script.hold(text)
        turn = chat_mod.turn(conn, db_path, session, text, picked={},
                             source="chat", kind="chat", label=text)
        return turn, gate

    t1, g1 = ask("Q1")
    _wait(lambda: _status(conn, t1.trace_id) == "running", what="Q1 to run")
    child, fchild, gchild = _spawn(db_path, conn, script, t1.trace_id, "research X")
    g1.set()
    t1.future.result(timeout=60)

    t2, g2 = ask("Q2")
    _wait(lambda: _status(conn, t2.trace_id) == "running", what="Q2 to run")
    gchild.set()
    # The task's own ending is not held behind Q2 — only its row in the thread is.
    assert fchild.result(timeout=60).status == "ok"
    assert runbus.terminal_frame(child) is not None
    time.sleep(0.3)
    assert not _subagent_rows(conn, child), "the report landed while Q2 was being answered"
    g2.set()
    t2.future.result(timeout=60)
    _wait(lambda: len(_subagent_rows(conn, child)) == 1, what="the deferred report")

    # AND THEN THE PARENT ANSWERS ONCE, in a turn of its own that reads the report (`core.agent.subagents.followup`): its question is the system's line, never the owner's.
    _wait(lambda: len(sessions_mod.messages_of(conn, session.id)) == 7, what="the follow-up turn's answer")
    said = [(m.role, m.content.split("\n")[0], m.kind)
            for m in sessions_mod.messages_of(conn, session.id)]
    assert [s[1] for s in said[:5]] == ["Q1", "answer to Q1", "Q2", "answer to Q2",
                                        "Background · research X · ok"], said
    assert said[4][2] == "subagent"
    assert said[5] == ("user", subagents_followup.FOLLOWUP_TEXT, "followup") and said[6] == ("assistant", f"answer to {subagents_followup.FOLLOWUP_TEXT}", None)
    assert subagents_followup.told(conn, t1.trace_id) == {child}
    answered_by = conn.execute("SELECT trace_id FROM messages WHERE session_id = ? AND role = 'assistant' AND kind IS NULL ORDER BY id DESC LIMIT 1",
                               (session.id,)).fetchone()[0]
    assert not {"spawn", "join", "create_standing_task"} & subagents.offered(conn, answered_by), "a follow-up starts no task"
    # A late second delivery of the same report starts nothing more.
    subagents_followup.after_a_report(conn, child)
    time.sleep(0.3)
    assert len(sessions_mod.messages_of(conn, session.id)) == 7
    _no_database_locked(t1.trace_id, t2.trace_id, child)


def test_a_follow_up_is_claimed_once_every_task_s_report_is_in_the_thread_and_never_for_a_stop_alone(room):
    """A task whose run ended while its report was still held behind another turn was claimed with the first one's, and the follow-up
    answered without it. A task is done when its report is in the thread; a stop the owner pressed starts no turn; a follow-up is never followed up."""
    _db, conn, _script = room
    conversation = _conversation(conn)

    def turn(*titles: str, asked: int | None = None) -> tuple[str, list[str]]:
        parent = parent_run(conn, conversation)
        kids = [subagents.create_row(conn, parent, "s", title=t, task=t) for t in titles]
        with conn:
            conn.execute("UPDATE runs SET status = 'ok', ended_ts = ?, anchor_message_id = ? WHERE trace_id = ?", (now_ms(), asked, parent))
        return parent, kids

    clock = iter(range(now_ms(), now_ms() + 100_000, 1_000))

    def ended(child: str, *, stopped: bool = False, report: bool = True) -> None:
        with conn:
            conn.execute("UPDATE runs SET status = ?, ended_ts = ?, cancel_requested_ms = ? WHERE trace_id = ?",
                         ("cancelled" if stopped else "ok", next(clock), now_ms() if stopped else None, child))
        if report:
            delivery_mod._deliver_now(conn, conversation, RunOutcome(child, "ok", ""))

    parent, (a, b, c) = turn("A", "B", "C")
    ended(b, report=False)
    ended(a)
    assert subagents_followup.claim(conn, parent) is None, "B ended but its report is not in the thread: it is still going"
    delivery_mod._deliver_now(conn, conversation, RunOutcome(b, "ok", ""))
    assert subagents_followup.claim(conn, parent) is None, "C is still running"
    ended(c, stopped=True)
    assert subagents_followup.claim(conn, parent) == (conversation, [b, a, c]), "in the order they ended; a stopped task is answered beside the ones that ended on their own"
    assert subagents_followup.claim(conn, parent) is None, "claimed once"

    alone, (d,) = turn("D")
    ended(d, stopped=True)
    assert subagents_followup.claim(conn, alone) is None, "the owner's stop of the last task starts no turn"

    asked = sessions_mod.append(conn, conversation, "user", subagents_followup.FOLLOWUP_TEXT, kind=subagents_followup.FOLLOWUP)
    follow_up, (e,) = turn("E", asked=asked.id)
    ended(e)
    assert subagents_followup.claim(conn, follow_up) is None, "a follow-up's own tasks start no further turn"


def test_a_follow_up_owed_while_another_turn_waits_on_a_card_starts_once_the_chat_is_free(room, monkeypatch):
    from core.security import approvals as approvals_mod

    db_path, conn, _script = room
    started: list[str] = []

    def turn(conn_, path, session, text, **_kw):
        started.append(session.id)
        return type("Started", (), {"trace_id": new_id()})()

    monkeypatch.setattr(subagents_followup, "_turn", turn)

    def a_chat_held_by_a_card() -> tuple[str, str, str]:
        """A parent that answered, its one task's report in the thread, and then another turn of the chat parked on a card."""
        conversation = _conversation(conn)
        parent = parent_run(conn, conversation)
        child = subagents.create_row(conn, parent, "s", title="T", task="T")
        answered_parent(conn, conversation, parent)
        held = parent_run(conn, conversation, status="needs_approval")
        sessions_mod.append(conn, conversation, "assistant", "Paused: this needs your one-tap grant.", trace_id=held, status="needs_approval")
        with conn:
            conn.execute("UPDATE runs SET status = 'ok', ended_ts = ? WHERE trace_id = ?", (now_ms(), child))
        delivery_mod._deliver_now(conn, conversation, RunOutcome(child, "ok", ""))
        assert subagents_followup.claim(conn, parent) is None, "a new turn now would close the card"
        assert subagents_followup.claim(conn, parent) is None
        return conversation, parent, held

    def settled() -> None:
        _wait(lambda: not any(t.name.startswith("followup-") for t in threading.enumerate()), what="the follow-up threads")

    # THE CARD IS DENIED: its close frees the chat, and the follow-up starts once.
    denied, denied_parent, held = a_chat_held_by_a_card()
    assert subagents_followup.at_the_door_boot(conn, db_path) == [denied], "a restart still holding the card finds it waiting"
    settled()
    assert started == [], "the card still holds the chat"
    approvals_mod.close_paused_run(conn, held, "Denied.", "refused")
    _wait(lambda: started == [denied], what="the follow-up once the card closed")

    # THE CHAT FREED WHILE NO PROCESS HEARD IT: the door's boot starts it.
    restarted, restarted_parent, held = a_chat_held_by_a_card()
    with conn:
        conn.execute("UPDATE messages SET status = 'refused' WHERE trace_id = ?", (held,))
        conn.execute("UPDATE runs SET status = 'refused', ended_ts = ? WHERE trace_id = ?", (now_ms(), held))
    assert subagents_followup.at_the_door_boot(conn, db_path) == [restarted]
    _wait(lambda: started == [denied, restarted], what="the follow-up at the boot")

    # Nothing starts either one twice: a second boot, a late close, a turn letting go of the chat.
    subagents_followup.after_a_turn(conn, held)
    subagents_followup.when_free(db_path, denied)
    assert subagents_followup.at_the_door_boot(conn, db_path) == []
    settled()
    assert started == [denied, restarted]
    assert subagents_followup.told(conn, denied_parent) and subagents_followup.told(conn, restarted_parent)


def test_reports_held_behind_a_turn_land_in_the_order_their_tasks_ended(room):
    """The reports held behind the parent's answer landed in whichever order their waiting threads woke, newest first."""
    db_path, conn, script = room
    conversation = _conversation(conn)
    parent, fparent, gparent = _foreground(db_path, script, conversation, "Q1")
    _wait(lambda: _status(conn, parent) == "running", what="the parent to run")
    kids = [_spawn(db_path, conn, script, parent, f"task {name}") for name in ("a", "b", "c")]
    for child, future, gate in kids:
        gate.set()
        future.result(timeout=60)
        time.sleep(0.02)
    gparent.set()
    fparent.result(timeout=60)
    _wait(lambda: conn.execute("SELECT COUNT(*) FROM messages WHERE kind = 'subagent'").fetchone()[0] == 3, what="the three reports")
    landed = [r["trace_id"] for r in conn.execute("SELECT trace_id FROM messages WHERE kind = 'subagent' ORDER BY id")]
    assert landed == [child for child, _, _ in kids]


def test_a_report_during_a_queued_turn_lands_in_either_order(room):
    """The weaker guarantee, pinned as a set: a turn that is only QUEUED is not waited for."""
    db_path, conn, script = room
    conversation = _conversation(conn)
    parent, first, gate = _foreground(db_path, script, conversation, "Q1")
    _wait(lambda: _status(conn, parent) == "running", what="Q1 to run")
    child, fchild, _ = _spawn(db_path, conn, script, parent, "quick", hold=False)
    queued_trace = new_id()
    with contextlib.closing(migrations.connect(db_path)) as other:
        runbus.queue_run(other, RunRequest(text="Q2", trace_id=queued_trace), queued_trace,
                         conversation_id=conversation)
    gate.set()
    first.result(timeout=60)
    fchild.result(timeout=60)
    _wait(lambda: len(_subagent_rows(conn, child)) == 1, what="the report")
    time.sleep(0.2)
    assert len(_subagent_rows(conn, child)) == 1


def _stop_again_is_idempotent(conn, trace_id: str) -> None:
    """A second `cancel_mod.request` right after the first."""
    try:
        result = cancel_mod.request(conn, trace_id)
    except cancel_mod.CancelRefused:
        assert _status(conn, trace_id) == "cancelled", (
            "the second stop was refused for a reason other than already being cancelled")
    else:
        assert result["already"] is True


def test_a_stop_walks_every_child_in_every_state(room, monkeypatch):
    """Parked → closed through `_end_parked`; running → flagged, and it stops itself."""
    db_path, conn, script = room
    monkeypatch.setattr(slots_mod, "SLOTS", subagents.SubagentSlots(1))
    conversation = _conversation(conn)
    parent, fparent, gparent = _foreground(db_path, script, conversation, "Q1")
    _wait(lambda: _status(conn, parent) == "running", what="the parent to run")

    script.endings["parks"] = "needs_approval"
    parked, fparked, _ = _spawn(db_path, conn, script, parent, "parks", hold=False)
    # Its card bubble waits for the parent's answer (the deferral), so the status is read.
    _wait(lambda: _status(conn, parked) == "needs_approval", what="the child to park")
    running, frunning, _ = _spawn(db_path, conn, script, parent, "runs")
    _wait(lambda: _status(conn, running) == "running", what="the running child")
    queued, fqueued, _ = _spawn(db_path, conn, script, parent, "waits")
    time.sleep(0.2)
    assert _status(conn, queued) == "queued"

    cancel_mod.request(conn, parent)
    assert _status(conn, parked) == "cancelled"
    # THE RACE: the walk flags `running`; its worker notices between polls and settles,
    # freeing the single slot; `begin()` can then promote `queued` — writing `began_ms` — before the walk's
    # own `settle_unstarted` CAS (`status='queued' AND began_ms IS NULL`) reaches it, so that CAS correctly
    # touches nothing and the promoted child, carrying the stop flag in, settles `cancelled` on its own next
    # poll instead.
    _wait(lambda: _status(conn, queued) == "cancelled", what="the queued child to stop")
    # Idempotent either way it lands — see `_stop_again_is_idempotent`.
    _stop_again_is_idempotent(conn, parent)
    fparent.result(timeout=60)
    fparked.result(timeout=60)
    frunning.result(timeout=60)
    fqueued.result(timeout=60)
    for child in (parked, running, queued):
        assert _status(conn, child) == "cancelled", child
    row = conn.execute("SELECT began_ms, output FROM runs WHERE trace_id = ?",
                       (queued,)).fetchone()
    # Whichever side of the race above won leaves a different, still-checkable trace of the
    # same fact — no work done — rather than one shared shape, so each is asserted on its own
    # branch instead of loosening this to "either string appears".
    if row["began_ms"] is None:
        # settle_unstarted's CAS won: no slot ever reached it, so execute_task never ran.
        assert "before it started" in row["output"]
        assert "waits" not in script.started, "a stopped queued child reached execute_task"
    else:
        # begin() won: it was dispatched but read the stop flag the walk had already set on
        # its own first poll and stopped there, never reaching the task's "ok" ending.
        assert "stopped: waits" in row["output"]
        assert "waits" in script.started

    for child in (parked, running, queued):
        _wait(lambda: len(_subagent_rows(conn, child)) >= 1, what=f"{child}'s report")
    time.sleep(0.2)
    for child in (parked, running, queued):
        rows = _subagent_rows(conn, child)
        assert len(rows) == 1, (child, rows)
        assert rows[0]["status"] == "cancelled", rows[0]["status"]

    _no_database_locked(parent, parked, running, queued)


def test_a_stop_before_the_thread_begins_is_not_resurrected_by_start_run(room):
    """a queued subagent flagged before its worker gets going never reaches `start_run`'s UPSERT."""
    db_path, conn, script = room
    parent, fparent, gparent = _foreground(db_path, script, _conversation(conn), "Q1")
    _wait(lambda: _status(conn, parent) == "running", what="the parent to run")
    child = subagents.create_row(conn, parent, "s", title="stopped early", task="never")
    with conn:
        conn.execute("UPDATE runs SET cancel_requested_ms = ? WHERE trace_id = ?",
                     (now_ms(), child))
    future = runbus.launch(db_path, RunRequest(text="never", trace_id=child), kind="subagent",
                           finish=subagents.deliver_leg)
    _wait(lambda: _status(conn, child) == "cancelled", what="the child to settle")
    gparent.set()
    fparent.result(timeout=60)
    future.result(timeout=60)
    assert _status(conn, child) == "cancelled"
    assert "never" not in script.started


def test_deleting_the_conversation_stops_a_child_whose_parent_already_ended(room):
    db_path, conn, script = room
    conversation = _conversation(conn)
    parent, fparent, gparent = _foreground(db_path, script, conversation, "Q1")
    _wait(lambda: _status(conn, parent) == "running", what="the parent to run")
    child, fchild, _ = _spawn(db_path, conn, script, parent, "long job")
    gparent.set()
    fparent.result(timeout=60)
    _wait(lambda: _status(conn, child) == "running", what="the child to run")
    assert _status(conn, parent) == "ok"

    sessions_mod.delete(conn, conversation)
    fchild.result(timeout=60)
    assert _status(conn, child) == "cancelled"
    assert conn.execute("SELECT COUNT(*) FROM messages WHERE session_id = ?",
                        (conversation,)).fetchone()[0] == 0


def test_a_parked_leg_is_a_card_bubble_the_existing_deny_rewrites(room):
    from core.security import approvals as approvals_mod

    db_path, conn, script = room
    parent, fparent, gparent = _foreground(db_path, script, _conversation(conn), "Q2")
    _wait(lambda: _status(conn, parent) == "running", what="the parent to run")
    script.endings["asks"] = "needs_approval"
    child, fchild, _ = _spawn(db_path, conn, script, parent, "asks", hold=False,
                              title="needs a card")
    gparent.set()
    fparent.result(timeout=60)
    fchild.result(timeout=60)
    _wait(lambda: len(_subagent_rows(conn, child)) == 1, what="the card bubble")
    rows = _subagent_rows(conn, child)
    assert len(rows) == 1 and rows[0]["status"] == "needs_approval"
    assert rows[0]["content"].startswith("Background · needs a card · needs_approval")

    approvals_mod.close_paused_run(conn, child, "Denied by you.", "error")
    rows = _subagent_rows(conn, child)
    assert len(rows) == 1 and rows[0]["status"] == "error"
    assert rows[0]["content"] == "Denied by you."


def test_a_stop_between_a_cards_read_and_its_write_leaves_a_closed_card_not_an_open_one(
        room, monkeypatch):
    """A parked leg's card is written from a READ of its run, and the owner's stop can close the run in the gap."""
    db_path, conn, script = room
    parent, fparent, gparent = _foreground(db_path, script, _conversation(conn), "Q1")
    _wait(lambda: _status(conn, parent) == "running", what="the parent to run")
    script.endings["parks"] = "needs_approval"
    child, fchild, _ = _spawn(db_path, conn, script, parent, "parks", hold=False, finish=None)
    fchild.result(timeout=60)
    assert _status(conn, child) == "needs_approval" and _subagent_rows(conn, child) == []

    real_text, stops, retries = delivery_mod.report_text, [], []
    other = migrations.connect(db_path)

    def text_then_stop(*args, **kwargs):
        text = real_text(*args, **kwargs)           # the leg has been read as parked
        if not stops:                               # and the stop lands before its card is written
            stops.append(cancel_mod.request(other, child))
        return text

    monkeypatch.setattr(delivery_mod, "report_text", text_then_stop)
    monkeypatch.setattr(delivery_mod, "foreground_busy", lambda *_a, **_k: False)
    monkeypatch.setattr(delivery_mod, "_stuck_line_beside_the_report",
                        lambda *args: retries.append(args))
    try:
        subagents.deliver_leg(conn, RunOutcome(child, "needs_approval", ""))
    finally:
        other.close()

    assert stops, "the stop never landed in the gap, so nothing was tested"
    assert _status(conn, child) == "cancelled"
    rows = _subagent_rows(conn, child)
    assert len(rows) == 1 and rows[0]["status"] == "cancelled", rows
    # THE SENTENCE THE STOP'S OWN REWRITE LEAVES (`settle_turn`), so the two orders of the same end read
    # alike, and a leg closed underneath is not a finished one: no sources and no retry of a stuck task.
    said = conn.execute("SELECT output FROM runs WHERE trace_id = ?", (child,)).fetchone()["output"]
    assert rows[0]["content"] == said, rows[0]["content"]
    assert retries == [], "a leg closed under its card started a stuck-task retry"
    gparent.set()
    fparent.result(timeout=60)


@pytest.mark.parametrize(("then", "said"), [("needs_approval", "second pause"), ("ok", "the answer")])
def test_a_resume_landing_between_a_legs_read_and_its_write_still_leaves_one_row_per_leg(
        room, monkeypatch, then, said):
    """A resume that lands in the gap between leg 0's read and its write moves `resumed_count` but closes nothing
    under leg 0: its card is still the right row to write, as it is when no resume lands."""
    db_path, conn, script = room
    parent, fparent, gparent = _foreground(db_path, script, _conversation(conn), "Q1")
    _wait(lambda: _status(conn, parent) == "running", what="the parent to run")
    script.endings["parks"] = "needs_approval"
    child, fchild, _ = _spawn(db_path, conn, script, parent, "parks", hold=False, finish=None)
    fchild.result(timeout=60)
    with conn:
        conn.execute("UPDATE runs SET output = 'first pause' WHERE trace_id = ?", (child,))

    real_text, resumed = delivery_mod.report_text, []
    other = migrations.connect(db_path)

    def text_then_resume(*args, **kwargs):
        text = real_text(*args, **kwargs)           # leg 0 has been read as parked
        if not resumed:                             # and a resume claims it, and leg 1 ends, before its card
            with other:
                other.execute("UPDATE runs SET resumed_count = 1, status = ?, output = ? "
                              "WHERE trace_id = ?", (then, said, child))
            resumed.append(True)
        return text

    monkeypatch.setattr(delivery_mod, "report_text", text_then_resume)
    monkeypatch.setattr(delivery_mod, "foreground_busy", lambda *_a, **_k: False)
    try:
        subagents.deliver_leg(conn, RunOutcome(child, "needs_approval", ""))      # leg 0
    finally:
        other.close()
    assert resumed, "the resume never landed in the gap, so nothing was tested"
    subagents.deliver_leg(conn, RunOutcome(child, then, said))                     # leg 1
    subagents.deliver_leg(conn, RunOutcome(child, then, said))                     # leg 1 again

    rows = _subagent_rows(conn, child)
    assert [r["status"] for r in rows] == ["needs_approval", then], [dict(r) for r in rows]
    assert "first pause" in rows[0]["content"] and said in rows[1]["content"], [r["content"] for r in rows]
    gparent.set()
    fparent.result(timeout=60)


def test_a_leg_whose_predecessor_was_never_written_is_still_delivered_once(room):
    """A leg is keyed by its number, not by how many rows the task already has."""
    db_path, conn, script = room
    conversation = _conversation(conn)
    parent, fparent, gparent = _foreground(db_path, script, conversation, "Q1")
    _wait(lambda: _status(conn, parent) == "running", what="the parent to run")
    child = subagents.create_row(conn, parent, "s", title="resumed once")
    gparent.set()
    fparent.result(timeout=60)
    with conn:
        conn.execute("UPDATE runs SET status = 'ok', ended_ts = ?, output = 'the answer', "
                     "resumed_count = 1 WHERE trace_id = ?", (now_ms(), child))
    outcome = RunOutcome(child, "ok", "the answer")
    assert subagents.deliver_leg(conn, outcome) == {"delivered": True}
    assert subagents.deliver_leg(conn, outcome) == {"delivered": False}
    rows = _subagent_rows(conn, child)
    assert len(rows) == 1 and rows[0]["leg"] == 1, [dict(r) for r in rows]


def test_the_database_refuses_a_second_row_for_one_leg(room):
    """The backstop under `_append_once`'s read: one row per `(trace_id, leg)`, whoever writes."""
    import sqlite3

    db_path, conn, _script = room
    conversation = _conversation(conn)
    sessions_mod.append(conn, conversation, "assistant", "one", trace_id="t", status="ok",
                        kind="subagent", leg=0)
    with pytest.raises(sqlite3.IntegrityError):
        sessions_mod.append(conn, conversation, "assistant", "two", trace_id="t", status="ok",
                            kind="subagent", leg=0)


def test_delivery_is_idempotent_per_leg_and_caps_the_report(room):
    db_path, conn, script = room
    conversation = _conversation(conn)
    parent, fparent, gparent = _foreground(db_path, script, conversation, "Q1")
    _wait(lambda: _status(conn, parent) == "running", what="the parent to run")
    child = subagents.create_row(conn, parent, "s", title="long report")
    gparent.set()
    fparent.result(timeout=60)
    with conn:
        conn.execute("UPDATE runs SET status = 'ok', ended_ts = ?, output = ? "
                     "WHERE trace_id = ?", (now_ms(), "word " * 3000, child))
    outcome = RunOutcome(child, "ok", "word " * 3000)
    assert subagents.deliver_leg(conn, outcome) == {"delivered": True}
    assert subagents.deliver_leg(conn, outcome) == {"delivered": False}
    rows = _subagent_rows(conn, child)
    assert len(rows) == 1
    assert rows[0]["content"].endswith("(cut; full report in the trace)")
    assert len(rows[0]["content"]) < subagents.REPORT_CAP_TOKENS * 4 + 200

    # A second leg (the resume) is owed exactly one more row.
    with conn:
        conn.execute("UPDATE runs SET resumed_count = 1 WHERE trace_id = ?", (child,))
    assert subagents.deliver_leg(conn, outcome) == {"delivered": True}
    assert subagents.deliver_leg(conn, outcome) == {"delivered": False}
    assert len(_subagent_rows(conn, child)) == 2


def test_a_report_for_a_deleted_conversation_is_dropped(room, monkeypatch):
    """The race `chat.bookkeeping` already handles."""
    db_path, conn, script = room
    conversation = _conversation(conn)
    parent, fparent, gparent = _foreground(db_path, script, conversation, "Q1")
    _wait(lambda: _status(conn, parent) == "running", what="the parent to run")
    child = subagents.create_row(conn, parent, "s", title="orphan")
    gparent.set()
    fparent.result(timeout=60)
    with conn:
        conn.execute("UPDATE runs SET status = 'ok', ended_ts = ? WHERE trace_id = ?",
                     (now_ms(), child))
    finished = threading.Event()

    def deleted_while_waiting(c, conv, *_a, **_k):
        sessions_mod.delete(c, conv)

    real = subagents._deliver_now

    def and_then(*args):
        try:
            return real(*args)
        finally:
            finished.set()

    monkeypatch.setattr(delivery_mod, "foreground_busy", lambda *_a: True)
    monkeypatch.setattr(delivery_mod, "_wait_out_the_foreground", deleted_while_waiting)
    monkeypatch.setattr(delivery_mod, "_deliver_now", and_then)
    assert subagents.deliver_leg(conn, RunOutcome(child, "ok", "found it")) == {
        "deferred": True}
    assert finished.wait(10)
    assert conn.execute("SELECT COUNT(*) FROM messages WHERE trace_id = ?",
                        (child,)).fetchone()[0] == 0


def _make_child(db_path, conn, script, conversation, status: str, title: str) -> str:
    parent, fparent, gparent = _foreground(db_path, script, conversation, f"P-{title}")
    _wait(lambda: _status(conn, parent) == "running", what="the parent to run")
    child = subagents.create_row(conn, parent, "s", title=title)
    gparent.set()
    fparent.result(timeout=60)
    with conn:
        conn.execute("UPDATE runs SET status = ?, began_ms = ? WHERE trace_id = ?",
                     (status, now_ms(), child))
    return child


def test_the_door_reattaches_one_follower_and_delivers_one_report(room, monkeypatch):
    """Door restart mid-subagent: the boot re-attaches a follower to the running task — once."""
    from core.clients import cell as cell_client

    db_path, conn, script = room
    conversation = _conversation(conn)
    child = _make_child(db_path, conn, script, conversation, "running", "survives")
    released = threading.Event()
    streams: list[str] = []

    async def fake_stream(trace_id, **_kw):
        streams.append(trace_id)
        yield "span", {"trace_id": trace_id, "kind": "model_call"}
        yield runbus.THE_LIVE_EDGE, {"replayed": 1}
        while not released.is_set():
            await asyncio.sleep(0.02)
        with contextlib.closing(migrations.connect(db_path)) as other, other:
            other.execute("UPDATE runs SET status = 'ok', ended_ts = ?, output = ? "
                          "WHERE trace_id = ?", (now_ms(), "the finding", trace_id))
        yield "done", {"trace_id": trace_id, "status": "ok", "output": "the finding"}

    monkeypatch.setenv("OPENASSIST_CELL_URL", "http://room.invalid")
    monkeypatch.setattr(cell_client, "stream_turn", fake_stream)
    first = subagents.on_door_boot(conn, db_path)
    second = subagents.on_door_boot(conn, db_path)
    assert first["followed"] == [child] and second["followed"] == []
    assert subagents.follow_in_the_room(db_path, child) is False, (
        "a relayed frame for a task already followed started a second follower")
    released.set()
    _wait(lambda: len(_subagent_rows(conn, child)) == 1, what="the report")
    time.sleep(0.3)
    rows = _subagent_rows(conn, child)
    assert len(rows) == 1 and "the finding" in rows[0]["content"]
    assert streams == [child]
    assert subagents.on_door_boot(conn, db_path)["owed"] == []


def test_an_abandoned_task_reports_it_was_lost_once(room):
    db_path, conn, script = room
    conversation = _conversation(conn)
    child = _make_child(db_path, conn, script, conversation, "abandoned", "gone")
    subagents.on_door_boot(conn, db_path)
    _wait(lambda: len(_subagent_rows(conn, child)) == 1, what="the lost report")
    subagents.on_door_boot(conn, db_path)
    time.sleep(0.3)
    rows = _subagent_rows(conn, child)
    assert len(rows) == 1
    assert rows[0]["content"] == "Background task 'gone' was lost when the assistant restarted."


def test_the_room_boot_reaps_its_subagents_and_nothing_else(room, monkeypatch):
    """Role-scoped, subagent rows only — a queued one too."""
    from core.agent.loop import reap as activity_mod

    db_path, conn, script = room
    monkeypatch.setattr(runtime, "_role", "agent")
    conversation = _conversation(conn)
    foreground = new_id()
    running = _make_child(db_path, conn, script, conversation, "running", "was running")
    queued = _make_child(db_path, conn, script, conversation, "queued", "was queued")
    parent_of_queued = conn.execute("SELECT parent_trace_id FROM runs WHERE trace_id = ?",
                                    (queued,)).fetchone()[0]
    past = now_ms() - 60_000
    with conn:
        conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, "
                     "status, conversation_id) VALUES (?, 'fg', 'work', 'auto', 'x', ?, "
                     "'running', ?)", (foreground, past, conversation))
        conn.execute("DELETE FROM operations")
        for trace_id in (running, foreground, parent_of_queued):
            conn.execute("INSERT INTO operations (kind, label, started_ms, status, pid, "
                         "updated_ms, trace_id, writer) VALUES ('chat', 'x', ?, 'running', "
                         "1, ?, ?, 'agent')", (past, past, trace_id))
    monkeypatch.setattr(runtime, "_started_ms", now_ms())
    before = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]

    reaped = activity_mod.reap_orphans(conn, subagents_only=True)
    assert sorted(reaped) == sorted([running, queued])
    assert _status(conn, running) == "abandoned" and _status(conn, queued) == "abandoned"
    assert _status(conn, foreground) == "running"
    assert conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == before


def test_the_relay_starts_a_follower_on_a_subagent_frame(room, monkeypatch):
    from core.clients import cell as cell_client
    from core.agent.loop import relay

    db_path, _conn, _script = room
    followed: list[str] = []

    async def fake_stream(trace_id, **_kw):
        yield "accepted", {"trace_id": trace_id}
        yield "subagent", {"subagent": "child-trace", "title": "t", "status": "queued",
                           "model": None, "why": None}
        yield "done", {"trace_id": trace_id, "status": "ok", "output": "fine"}

    monkeypatch.setattr(cell_client, "stream_turn", fake_stream)
    monkeypatch.setattr(subagents, "follow_in_the_room",
                        lambda path, trace_id, **_kw: followed.append(trace_id) or True)
    runbus.register("parent-trace")
    future: concurrent.futures.Future = concurrent.futures.Future()
    asyncio.run(relay._relay(db_path, "parent-trace", None, future))
    assert followed == ["child-trace"]
    assert "subagent" in [name for name, _ in runbus.backlog_of("parent-trace")]


def test_launch_announces_the_subagent_on_the_parents_topic(room):
    db_path, conn, script = room
    parent, fparent, gparent = _foreground(db_path, script, _conversation(conn), "Q1")
    _wait(lambda: _status(conn, parent) == "running", what="the parent to run")
    child, fchild, _ = _spawn(db_path, conn, script, parent, "announce me", hold=False)
    frames = [p for n, p in runbus.backlog_of(parent) if n == "subagent"]
    assert frames == [{"subagent": child, "title": "announce me", "status": "queued",
                       "model": None, "why": None}]
    gparent.set()
    fparent.result(timeout=60)
    fchild.result(timeout=60)


def test_launch_hands_the_parent_trace_to_enter_for_launch(room, monkeypatch):
    """Taint follows lineage only if the launch NAMES the parent: a spawn's row says whose child it is."""
    from core.security import capability as capability_mod
    from core.security import turn as turn_mod

    db_path, conn, script = room
    parent, fparent, gparent = _foreground(db_path, script, _conversation(conn), "Q1")
    _wait(lambda: _status(conn, parent) == "running", what="the parent to run")
    asked: list[dict] = []

    def spy(trace_id, parent_trace_id="", owner_text="", session_id="", **_mode):
        asked.append({"trace_id": trace_id, "parent_trace_id": parent_trace_id})
        return capability_mod.snapshot_with(""), (lambda: None)

    monkeypatch.setattr(turn_mod, "enter_for_launch", spy)
    child, fchild, _ = _spawn(db_path, conn, script, parent, "named", hold=False)
    fchild.result(timeout=60)
    assert {"trace_id": child, "parent_trace_id": parent} in asked
    gparent.set()
    fparent.result(timeout=60)


def test_a_refused_child_capability_never_falls_back_to_turns_begin(room, monkeypatch):
    """The gateway's refusal of `/turns/child` (depth ceiling, unknown parent, a taint copy that could not be
    written) is final: the task does not run, `/turns/begin` is never asked, and the run says why."""
    from core.security import capability as capability_mod
    from core.security import turn as turn_mod
    from core.agent.subagents import _shared

    db_path, conn, script = room
    parent, fparent, gparent = _foreground(db_path, script, _conversation(conn), "Q1")
    _wait(lambda: _status(conn, parent) == "running", what="the parent to run")
    posted: list[str] = []

    def refusing(path, body, *, bearer, timeout_s=5.0):
        posted.append(path)
        if path == "/turns/child":
            return {"version": 5, "error": "a child capability cannot mint a child: depth 1 "
                                           "is the ceiling"}
        return {"version": 5, "capability": "minted-through-the-trusted-door"}

    monkeypatch.setattr(turn_mod, "_post", refusing)
    child = subagents.create_row(conn, parent, "span-1", title="refused", task="refused")
    with capability_mod.use("the-parents-capability"):
        future = _shared._start_on_this_process(db_path, RunRequest(
            text="refused", trace_id=child, source="subagent"), label="refused",
            conversation_id=None)
    with pytest.raises(turn_mod.LaunchRefused, match="depth 1 is the ceiling"):
        future.result(timeout=60)

    assert posted == ["/turns/child"], posted
    assert "refused" not in script.started
    _wait(lambda: _status(conn, child) == "error", what="the refused run to settle")
    output = conn.execute("SELECT output FROM runs WHERE trace_id = ?", (child,)).fetchone()[0]
    assert "depth 1 is the ceiling" in output
    # AND WHERE THE RUN'S OUTCOME IS PUBLISHED: the operation row and the error frame.
    detail = conn.execute("SELECT detail FROM operations WHERE detail LIKE ?",
                          (f"%{child}%",)).fetchone()
    assert detail is not None and "depth 1 is the ceiling" in detail[0]
    error = [p for n, p in runbus.backlog_of(child) if n == "error"]
    assert error and "depth 1 is the ceiling" in error[0]["error"]
    gparent.set()
    fparent.result(timeout=60)


def test_the_door_stream_falls_back_to_the_room_for_a_trace_it_never_launched(room,
                                                                               monkeypatch):
    from fastapi.testclient import TestClient

    from core.api import create_app
    from core.clients import cell as cell_client

    db_path, conn, _script = room
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "t")
    monkeypatch.setenv("OPENASSIST_CELL_URL", "http://room.invalid")
    trace_id = new_id()
    runbus.queue_run(conn, RunRequest(text="bg", trace_id=trace_id), trace_id)

    async def fake_stream(asked, **_kw):
        yield "accepted", {"trace_id": asked}
        yield runbus.THE_LIVE_EDGE, {"replayed": 0}
        yield "span", {"trace_id": asked, "kind": "thinking", "text": "from the room"}
        yield "done", {"trace_id": asked, "status": "ok", "output": "done in the room"}

    monkeypatch.setattr(cell_client, "stream_turn", fake_stream)
    client = TestClient(create_app(db_path))
    client.headers.update({"Authorization": "Bearer t"})
    body = client.get(f"/api/v1/runs/{trace_id}/stream").text
    assert "from the room" in body and "done in the room" in body
    assert body.count("event: accepted") == 1
    assert "event: live" not in body


def _door_with_a_slow_room(db_path, monkeypatch, *, first_frame_after_s: float | None):
    """The door, pointed at a room whose stream takes `first_frame_after_s` to open, or, with `None`."""
    from fastapi.testclient import TestClient

    from core.api import create_app
    from core.clients import cell as cell_client

    monkeypatch.setenv("OPENASSIST_API_TOKEN", "t")
    monkeypatch.setenv("OPENASSIST_CELL_URL", "http://room.invalid")
    asked_about: list[str] = []

    async def slow_stream(asked, **_kw):
        asked_about.append(asked)
        if first_frame_after_s is None:
            raise ConnectionError("unreachable")
        await asyncio.sleep(first_frame_after_s)
        yield "accepted", {"trace_id": asked}
        yield "done", {"trace_id": asked, "status": "ok", "output": "late from the room"}

    monkeypatch.setattr(cell_client, "stream_turn", slow_stream)
    client = TestClient(create_app(db_path))
    client.headers.update({"Authorization": "Bearer t"})
    return client, asked_about


@pytest.mark.parametrize("status", ["ok", "error", "cancelled"])
def test_a_settled_run_the_ring_forgot_answers_from_the_row_without_the_room(
        room, monkeypatch, status):
    """Reopening an old run must not wait on the room."""
    db_path, conn, _script = room
    trace_id = new_id()
    runbus.queue_run(conn, RunRequest(text="old", trace_id=trace_id), trace_id)
    conn.execute("UPDATE runs SET status = ?, output = 'from the row' WHERE trace_id = ?",
                 (status, trace_id))
    conn.commit()
    client, asked_about = _door_with_a_slow_room(db_path, monkeypatch, first_frame_after_s=None)

    body = client.get(f"/api/v1/runs/{trace_id}/stream").text

    assert asked_about == [], f"a {status} row still asked the room: {asked_about}"
    assert '"from_store": true' in body and "from the row" in body and status in body


def test_a_parked_run_asks_the_room_and_streams_its_real_outcome(room, monkeypatch):
    """A PARKED row (`needs_approval`) is not necessarily idle."""
    from fastapi.testclient import TestClient

    from core.api import create_app
    from core.clients import cell as cell_client

    db_path, conn, _script = room
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "t")
    monkeypatch.setenv("OPENASSIST_CELL_URL", "http://room.invalid")
    trace_id = new_id()
    runbus.queue_run(conn, RunRequest(text="bg", trace_id=trace_id), trace_id)
    conn.execute("UPDATE runs SET status = 'needs_approval', output = NULL "
                 "WHERE trace_id = ?", (trace_id,))
    conn.commit()
    asked_about: list[str] = []

    async def fake_stream(asked, **_kw):
        asked_about.append(asked)
        yield "accepted", {"trace_id": asked}
        yield "done", {"trace_id": asked, "status": "ok", "output": "resumed for real"}

    monkeypatch.setattr(cell_client, "stream_turn", fake_stream)
    client = TestClient(create_app(db_path))
    client.headers.update({"Authorization": "Bearer t"})
    body = client.get(f"/api/v1/runs/{trace_id}/stream").text

    assert asked_about == [trace_id], "a parked row never asked the room"
    assert "resumed for real" in body
    assert '"status": "needs_approval"' not in body


def test_a_parked_run_with_a_room_that_never_opens_answers_from_the_row_bounded(
        room, monkeypatch):
    """The bound on the parked case is the same one the unsettled case gets."""
    from core.api.v1 import runs as runs_api

    db_path, conn, _script = room
    trace_id = new_id()
    runbus.queue_run(conn, RunRequest(text="bg", trace_id=trace_id), trace_id)
    conn.execute("UPDATE runs SET status = 'needs_approval', output = NULL "
                 "WHERE trace_id = ?", (trace_id,))
    conn.commit()
    monkeypatch.setattr(runs_api, "ROOM_PATIENCE_S", 0.3)
    client, asked_about = _door_with_a_slow_room(db_path, monkeypatch, first_frame_after_s=60)

    started = time.monotonic()
    body = client.get(f"/api/v1/runs/{trace_id}/stream").text
    took = time.monotonic() - started

    assert asked_about == [trace_id], "a parked row never asked the room"
    assert took < 3.0 + 1.0, f"a room that never opened held the stream {took:.1f}s"
    assert "late from the room" not in body
    assert '"from_store": true' in body and '"status": "needs_approval"' in body


def test_an_unsettled_run_asks_the_room_and_a_room_that_does_not_open_gives_way_to_the_row(
        room, monkeypatch):
    """The room is asked for a row still `queued`/`running` — and only for as long as `ROOM_PATIENCE_S`."""
    from core.api.v1 import runs as runs_api

    db_path, conn, _script = room
    trace_id = new_id()
    runbus.queue_run(conn, RunRequest(text="bg", trace_id=trace_id), trace_id)
    monkeypatch.setattr(runs_api, "ROOM_PATIENCE_S", 0.3)
    client, asked_about = _door_with_a_slow_room(db_path, monkeypatch, first_frame_after_s=60)

    started = time.monotonic()
    body = client.get(f"/api/v1/runs/{trace_id}/stream").text
    took = time.monotonic() - started

    assert asked_about == [trace_id], "an unsettled row did not ask the room"
    assert took < 3.0, f"a room that never opened held the stream {took:.1f}s"
    assert "late from the room" not in body
    assert '"from_store": true' in body and '"status": "queued"' in body
    assert body.count("event: accepted") == 1


def test_a_room_that_opens_inside_its_patience_is_streamed(room, monkeypatch):
    """The negative control on the bound: a room that opens a little late, inside `ROOM_PATIENCE_S`."""
    from core.api.v1 import runs as runs_api

    db_path, conn, _script = room
    trace_id = new_id()
    runbus.queue_run(conn, RunRequest(text="bg", trace_id=trace_id), trace_id)
    monkeypatch.setattr(runs_api, "ROOM_PATIENCE_S", 2.0)
    client, asked_about = _door_with_a_slow_room(db_path, monkeypatch, first_frame_after_s=0.3)

    body = client.get(f"/api/v1/runs/{trace_id}/stream").text

    assert asked_about == [trace_id]
    assert "late from the room" in body
    assert "from_store" not in body


def test_two_subagents_writing_one_filename_get_two_files(room, monkeypatch):
    monkeypatch.setenv("OPENASSIST_SANDBOX_DRIVER", "host")  # the host lane is opt-in
    monkeypatch.setattr("core.sandbox.registry.in_container", lambda: False)
    from core.agent import toolbox as tools_mod

    db_path, conn, script = room
    parent, fparent, gparent = _foreground(db_path, script, _conversation(conn), "Q1")
    _wait(lambda: _status(conn, parent) == "running", what="the parent to run")
    one = subagents.create_row(conn, parent, "s1", title="one")
    two = subagents.create_row(conn, parent, "s2", title="two")
    root = tools_mod.workspace()
    for trace_id, word in ((one, "first"), (two, "second"), (parent, "parent")):
        said = tools_mod.execute("bash", {"command": f"echo {word} > same.txt"}, conn=conn,
                                 ns="work", cwd=root, trace_id=trace_id)
        assert said.startswith("exit 0"), said
    assert (root / "runs" / one[:8] / "same.txt").read_text().strip() == "first"
    assert (root / "runs" / two[:8] / "same.txt").read_text().strip() == "second"
    assert (root / "same.txt").read_text().strip() == "parent"
    gparent.set()
    fparent.result(timeout=60)


def _thread_with_a_subagent(db_path, conn, script, status: str = "running"):
    conversation = _conversation(conn, title="")
    parent, fparent, gparent = _foreground(db_path, script, conversation, "Q1")
    _wait(lambda: _status(conn, parent) == "running", what="the parent to run")
    child = subagents.create_row(conn, parent, "s", title="bg")
    gparent.set()
    fparent.result(timeout=60)
    with conn:
        conn.execute("UPDATE runs SET status = ?, adapter = 'provider:x' WHERE trace_id = ?",
                     (status, child))
    return conversation, parent, child


def test_inflight_reads_parents_only(room):
    from core.runs import inflight

    db_path, conn, script = room
    conversation, _parent, child = _thread_with_a_subagent(db_path, conn, script)
    assert inflight.live_run(conn, conversation) is None
    assert inflight.live_by_session(conn, [conversation]) == {}
    sessions_mod.append(conn, conversation, "assistant", "Background · bg · needs_approval",
                        trace_id=child, status="needs_approval", kind="subagent")
    assert inflight.live_run(conn, conversation) is None, (
        "a parked background task made the conversation read as paused")
    assert inflight.live_by_session(conn, [conversation]) == {}


def test_history_keeps_a_subagent_row_whatever_its_status(room):
    db_path, conn, script = room
    conversation, _parent, child = _thread_with_a_subagent(db_path, conn, script, "error")
    sessions_mod.append(conn, conversation, "assistant", "a plain failure", trace_id="x",
                        status="error")
    sessions_mod.append(conn, conversation, "assistant", "Background · bg · error\n\nno luck",
                        trace_id=child, status="error", kind="subagent")
    history = sessions_mod.history(conn, conversation)
    said = [turn["content"] for turn in history]
    assert [t["role"] for t in history if "no luck" in t["content"]] == ["tool"], "the report is handed over as the result of a call"
    assert "a plain failure" not in said


def test_a_report_names_no_conversation_and_places_no_question(room):
    db_path, conn, script = room
    conversation = sessions_mod.create(conn, title="").id
    sessions_mod.append(conn, conversation, "assistant", "Background · bg · ok\n\nx",
                        trace_id=None, status="ok", kind="subagent")
    assert sessions_mod.get(conn, conversation).title == ""
    assert sessions_mod.messages_of(conn, conversation)[0].to_dict()["kind"] == "subagent"


def test_an_unanswered_question_is_not_hidden_by_a_later_report(room):
    from core.memory.app import unanswered

    db_path, conn, script = room
    conversation = sessions_mod.create(conn, title="u").id
    sessions_mod.append(conn, conversation, "user", "did you ever answer this?")
    sessions_mod.append(conn, conversation, "assistant", "Background · bg · ok",
                        trace_id="t-bg", status="ok", kind="subagent")
    with conn:
        conn.execute("UPDATE messages SET created_ms = 1 WHERE session_id = ?",
                     (conversation,))
    assert unanswered.explain_unanswered(conn) == [conversation]


def test_the_owners_words_readers_leave_reports_out_or_label_them(room):
    from core.memory.app import episodic, extract

    db_path, conn, script = room
    conversation = sessions_mod.create(conn, title="w").id
    sessions_mod.append(conn, conversation, "user", "tell me about zebrafish")
    sessions_mod.append(conn, conversation, "assistant",
                        "Background · bg · ok\n\nzebrafish regrow fins, says a web page",
                        trace_id="t-bg", status="ok", kind="subagent")
    day = extract._day_messages(conn, 0, now_ms() + 1000)
    assert [m["role"] for m in day] == ["user"], "a report was read as the owner's words"

    hits = episodic.search(conn, "zebrafish")
    roles = sorted(hit.role for hit in hits)
    assert roles == sorted(["user", episodic.OUTSIDE_ROLE])


def test_cost_counts_a_subagents_spend_as_the_conversations(room):
    from core.types import Event

    db_path, conn, script = room
    conversation, parent, child = _thread_with_a_subagent(db_path, conn, script, "ok")
    sink = SqliteEventSink(conn)
    for trace_id, cost in ((parent, 0.25), (child, 0.5)):
        sink.emit(Event(trace_id=trace_id, span_id=new_id(), kind="model_call",
                        provider="p", model="m", tokens_in=1, tokens_out=1, cost=cost))
    assert sessions_mod.cost_of(conn, conversation)["cost"] == pytest.approx(0.75)


def _load_stub():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parent.parent.parent / "deploy" / "stub_provider.py"
    spec = importlib.util.spec_from_file_location("stub_for_subagents", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_stub_answers_a_brief_with_its_report_and_keeps_its_global_hold():
    import json
    import urllib.request
    from http.server import ThreadingHTTPServer

    stub = _load_stub()
    server = ThreadingHTTPServer(("127.0.0.1", 0), stub.Stub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def post(path: str, body: dict, timeout: float = 10.0) -> dict:
        request = urllib.request.Request(
            f"{base}{path}", data=json.dumps(body).encode(), method="POST",
            headers={"Authorization": f"Bearer {stub.KEY}",
                     "Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=timeout) as answer:
            return json.loads(answer.read())

    def chat(text: str, model: str = "stub-large") -> dict:
        return post("/v1/chat/completions", {"model": model, "messages": [
            {"role": "user", "content": text}]})

    try:
        said = chat("background brief: find three facts")["choices"][0]["message"]
        assert "tool_calls" not in said
        assert "SUBAGENT-REPORT: find three facts" in said["content"]

        seen = post("/_hold", {})
        assert seen["hold"] is True, "the global one-shot hold stopped arming"
        post("/_release", {})
        assert chat("after the global release")["choices"]
    finally:
        server.shutdown()


def _turn(chat_mod, conn, db_path, script, session, text: str):
    gate = script.hold(text)
    turn = chat_mod.turn(conn, db_path, session, text, picked={},
                         source="chat", kind="chat", label=text)
    return turn, gate


def _two_turns_and_a_task(room):
    """Q1 (which spawns), A1, Q2, A2 — with the task still held. Returns the pieces."""
    from core import chat as chat_mod

    db_path, conn, script = room
    session = sessions_mod.get(conn, _conversation(conn))
    t1, g1 = _turn(chat_mod, conn, db_path, script, session, "Q1")
    _wait(lambda: _status(conn, t1.trace_id) == "running", what="Q1 to run")
    child, fchild, gchild = _spawn(db_path, conn, script, t1.trace_id, "research X")
    g1.set()
    t1.future.result(timeout=60)
    t2, g2 = _turn(chat_mod, conn, db_path, script, session, "Q2")
    g2.set()
    t2.future.result(timeout=60)
    return session, t1, t2, child, fchild, gchild


def _row(conn, message_id: int):
    return conn.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()


def _answer_to(conn, trace_id: str):
    return conn.execute("SELECT * FROM messages WHERE trace_id = ? AND role = 'assistant' "
                        "AND kind IS NULL", (trace_id,)).fetchone()


def test_a_report_lands_on_its_branch_tip_and_leaves_the_owners_view_alone(room):
    """the owner walked back to A1 while the task ran."""
    db_path, conn, script = room
    session, t1, t2, child, fchild, gchild = _two_turns_and_a_task(room)
    a1, a2 = _answer_to(conn, t1.trace_id), _answer_to(conn, t2.trace_id)
    assert sessions_mod.set_head(conn, session.id, a1["id"])
    children_of_a1 = conn.execute("SELECT COUNT(*) FROM messages WHERE parent_id = ?",
                                  (a1["id"],)).fetchone()[0]

    gchild.set()
    fchild.result(timeout=60)
    _wait(lambda: len(_subagent_rows(conn, child)) == 1, what="the report")
    report = conn.execute("SELECT * FROM messages WHERE trace_id = ? AND kind = 'subagent'",
                          (child,)).fetchone()
    assert report["parent_id"] == a2["id"], "the report is not on its branch's tip"
    assert conn.execute("SELECT COUNT(*) FROM messages WHERE parent_id = ?",
                        (a1["id"],)).fetchone()[0] == children_of_a1, (
        "the report forked the tree at the node the owner was looking at")
    assert sessions_mod.get(conn, session.id).head_id == a1["id"], "the report moved the owner's view"


def test_a_report_on_the_branch_being_viewed_becomes_the_head(room):
    """The ordinary case: Q1, A1, Q2, A2, then the report, and the head is on it."""
    db_path, conn, script = room
    session, t1, t2, child, fchild, gchild = _two_turns_and_a_task(room)
    gchild.set()
    fchild.result(timeout=60)
    _wait(lambda: len(_subagent_rows(conn, child)) == 1, what="the report")
    said = [m.content.split("\n")[0] for m in sessions_mod.messages_of(conn, session.id)]
    assert said == ["Q1", "answer to Q1", "Q2", "answer to Q2",
                    "Background · research X · ok"], said
    report = conn.execute("SELECT id, parent_id FROM messages WHERE trace_id = ? "
                          "AND kind = 'subagent'", (child,)).fetchone()
    assert report["parent_id"] == _answer_to(conn, t2.trace_id)["id"]
    assert sessions_mod.get(conn, session.id).head_id == report["id"]


def test_history_skips_a_parked_subagent_card_and_keeps_its_ended_reports(room):
    """a card bubble is a pause sentence, not something anybody said to the model."""
    db_path, conn, script = room
    conversation = sessions_mod.create(conn, title="h").id
    sessions_mod.append(conn, conversation, "user", "go")
    for status, text in (("needs_approval", "Background · a · needs_approval\n\nwaiting"),
                         ("error", "Background · b · error\n\nno luck"),
                         ("cancelled", "Background · c · cancelled\n\nstopped")):
        sessions_mod.append(conn, conversation, "assistant", text, trace_id=f"t-{status}",
                            status=status, kind="subagent")
    said = [turn["content"] for turn in sessions_mod.history(conn, conversation)]
    assert not any("needs_approval" in s for s in said), said
    assert any("Background · b · error" in s for s in said)
    assert any("Background · c · cancelled" in s for s in said)


def test_a_turn_settled_past_the_old_grace_with_no_answer_row_is_still_busy(room):
    """the answer row can sit behind SQLite's 30 s busy timeout; 31 s is not enough."""
    db_path, conn, script = room
    conversation = _conversation(conn)
    trace_id = new_id()
    with conn:
        conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, "
                     "ended_ts, status, conversation_id) VALUES (?, 'q', 'work', 'auto', "
                     "'x', ?, ?, 'ok', ?)",
                     (trace_id, now_ms() - 40_000, now_ms() - 31_000, conversation))
    assert subagents.foreground_busy(conn, conversation) is True
    sessions_mod.append(conn, conversation, "assistant", "the answer", trace_id=trace_id,
                        status="ok")
    assert subagents.foreground_busy(conn, conversation) is False


def test_a_resumed_turn_answered_in_its_pause_bubble_is_not_busy(room):
    """A resumed run's answer takes its pause bubble's place and keeps that bubble's older stamp, so the chat is free once the bubble says how the run ended."""
    db_path, conn, script = room
    conversation = _conversation(conn)
    trace_id = new_id()
    with conn:
        conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, ended_ts, status, conversation_id, resumed_count) "
                     "VALUES (?, 'q', 'work', 'auto', 'x', ?, ?, 'ok', ?, 1)",
                     (trace_id, now_ms() - 90_000, now_ms() - 1_000, conversation))
        conn.execute("INSERT INTO messages (session_id, seq, role, content, trace_id, status, created_ms) "
                     "VALUES (?, 99, 'assistant', 'waiting on a card', ?, 'needs_approval', ?)",
                     (conversation, trace_id, now_ms() - 60_000))
    assert subagents.foreground_busy(conn, conversation) is True, "the bubble still parked: its answer is not written yet"
    assert sessions_mod.answer_in_place(conn, trace_id, "done", "ok") is not None
    assert subagents.foreground_busy(conn, conversation) is False


def test_a_database_behind_092_still_runs_a_turn_and_a_command(tmp_path, monkeypatch):
    """a room serving this build before the door has migrated 092."""
    monkeypatch.setenv("OPENASSIST_SANDBOX_DRIVER", "host")  # the host lane is opt-in
    monkeypatch.setattr("core.sandbox.registry.in_container", lambda: False)
    from core.agent import toolbox as tools_mod
    from core.agent.loop import run as run_mod

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_WORKSPACE", str(tmp_path / "workspace"))
    (tmp_path / "workspace").mkdir()
    before = [m for m in migrations.discover() if m[0] < 92]
    monkeypatch.setattr(migrations, "discover", lambda: before)
    db_path = tmp_path / "old.db"
    conn = migrations.connect(db_path)
    migrations.migrate(conn)
    conn.execute("ALTER TABLE events ADD COLUMN outcome TEXT")   # the sink writes today's columns: this database is behind 170 only in what the test is about
    assert "parent_trace_id" not in {r["name"] for r in conn.execute("PRAGMA table_info(runs)")}
    runbus._reset_for_tests()
    script = Script()
    monkeypatch.setattr(run_mod, "execute_task", script.execute)

    trace_id = new_id()
    outcome = runbus.launch(db_path, RunRequest(text="hello", trace_id=trace_id)).result(
        timeout=10)
    assert outcome.status == "ok", outcome
    said = tools_mod.execute("bash", {"command": "echo here > where.txt"}, conn=conn,
                             ns="work", cwd=tools_mod.workspace(), trace_id=trace_id)
    assert said.startswith("exit 0"), said
    assert (tmp_path / "workspace" / "where.txt").exists()
    conn.close()

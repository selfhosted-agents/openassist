"""WHY AN OCCURRENCE FAILED, as a code (`core/jobs/scheduler/outcomes.py`)."""

from __future__ import annotations

import asyncio
import json

import pytest

from core.views import reads as reads_mod
from core.agent.loop import relay
from core.db.events import SqliteEventSink
from core.jobs.scheduler import outcomes, queue as queue_mod
from core.security import turn as turn_mod
from core.types import Caps, now_ms
from tests.doubles import fresh_db

#: A model that writes the console's sentence has no refusal record behind it ("parrot"): the code is the record's, not the words'.
PINNED = "This task may only use a model on this machine. Pick one for it in Tasks, or let it use cloud models."
MODEL_SAYS = "I could not get a capability from the sentinel, so I wrote the note by hand and the sentinel said nothing."


@pytest.mark.parametrize(("failure", "sentence", "code"), [
    (turn_mod.MintRefused("the policy would not allow it"), outcomes.NOT_STARTED, "refused"),
    (turn_mod.MintUnavailable("the gateway could not be asked"), outcomes.NOT_REACHED, "unreachable"),
])
def test_a_task_run_whose_mint_fails_in_the_room_lane_raises_it_so_the_daemons_own_sentence_and_its_retry_follow(tmp_path, monkeypatch, failure, sentence, code):
    """The room lane raises the failure it met and never gives the occurrence a sentence of its own."""
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    fresh_db(tmp_path / "openassist.db").close()

    def mint(*args, **kwargs):
        raise failure

    monkeypatch.setattr(turn_mod, "begin_turn", mint)
    with pytest.raises(type(failure)) as raised:
        asyncio.run(relay.run_job_in_the_room("morning_brief", "task-leg:1"))
    assert raised.value is failure and outcomes.code_of("failed", sentence) == code
    monkeypatch.setattr(turn_mod, "begin_turn", lambda *a, **k: "cap")
    monkeypatch.setattr(relay.cell_client, "post_job", lambda *a, **k: (_ for _ in ()).throw(relay.cell_client.CellUnavailable("no route")))
    done = asyncio.run(relay.run_job_in_the_room("morning_brief", "task-leg:2"))
    assert done.status == "error" and "did not take" in done.output, "control: a room that was never reached is an outcome, as it was"


def test_a_jobs_row_carries_the_code_of_its_last_occurrence(tmp_path, monkeypatch):
    """Rows are written the way the daemon writes them: the trace is attached before the mint."""
    schedule = tmp_path / "schedule.json"
    names = ("denied", "outage", "chatty", "windowed", "fine", "echo", "shipped", "pinned", "parrot")
    schedule.write_text(json.dumps({"jobs": [{"name": n, "task": "x", "every": "day", "at": "03:00", "tz": "UTC", "box": "console", "ns": "work", "enabled": True} for n in names]}), encoding="utf-8")
    monkeypatch.setenv("OPENASSIST_SCHEDULE_PATH", str(schedule))
    conn = fresh_db(tmp_path / "t.db")
    ended = {"denied": ("failed", outcomes.NOT_STARTED, False), "outage": ("failed", outcomes.NOT_REACHED, False), "chatty": ("failed", MODEL_SAYS, True),
             "windowed": ("failed", "GitHub's tools fill this model's window, so nothing was sent.", True), "fine": ("ok", MODEL_SAYS, True),
             "echo": ("failed", outcomes.NOT_STARTED, True), "shipped": ("ok", "Emptied the text of 12 calls.", True),
             "pinned": ("failed", PINNED, True), "parrot": ("failed", PINNED, True)}
    for at, (name, (status, reason, ran)) in enumerate(ended.items(), start=1):
        # A SHIPPED JOB'S TRACE IS NO TASK LEG: it carries no tool call by design, so it has no count and reads "Finished", never "Answered".
        run, trace = queue_mod.claim(conn, name, at), (f"job:{name}" if name == "shipped" else f"task-leg:{name}")
        queue_mod.attach_trace(conn, run, trace)
        if ran:
            sink = SqliteEventSink(conn)
            sink.start_run(trace, "x", "work", "cheap", "claude_code", Caps(), now_ms())
            sink.finish_run(trace, "error", now_ms(), reason)
        queue_mod.finish(conn, run, status, trace_id=trace if ran else None, reason=reason)
    conn.execute("INSERT INTO checkpoints (trace_id, seq, kind, payload, ts) VALUES ('task-leg:windowed', 1, 'refusal', ?, 1)",
                 (json.dumps({"reason": "tools_fill_window", "plugin": "github", "model": "m", "window": 8192, "tools": 10251}),))
    conn.execute("INSERT INTO checkpoints (trace_id, seq, kind, payload, ts) VALUES ('task-leg:pinned', 1, 'refusal', ?, 1)", (json.dumps({"reason": "not_on_this_machine"}),))
    conn.commit()
    assert conn.execute("SELECT trace_id FROM job_runs WHERE job = 'denied'").fetchone()[0] == "task-leg:denied", "control: the failed mint kept the trace it was given"
    read = reads_mod.schedule_dict(conn)
    rows = {j["name"]: j for j in read["jobs"]}
    conn.close()
    assert {name: row["last_code"] for name, row in rows.items()} == {"denied": "refused", "outage": "unreachable", "chatty": None, "windowed": "tools_fill_window", "fine": None, "echo": None,
                                                                      "shipped": None, "pinned": "not_on_this_machine", "parrot": None}
    assert {name: row["last_plugin"] for name, row in rows.items()} == {"denied": None, "outage": None, "chatty": None, "windowed": "github", "fine": None, "echo": None, "shipped": None, "pinned": None, "parrot": None}
    assert rows["fine"]["last_tool_calls"] == 0 and rows["shipped"]["last_tool_calls"] is None
    # HISTORY SAYS WHAT THE LIST SAYS: the same code, the same plugin and the same count.
    history = {h["job"]: h for h in read["history"]}
    assert (history["windowed"]["code"], history["windowed"]["plugin"]) == ("tools_fill_window", "github")
    assert history["fine"]["tool_calls"] == 0 and history["shipped"]["tool_calls"] is None

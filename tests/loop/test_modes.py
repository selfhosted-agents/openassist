"""Manual, Accept edits, Plan and Auto: the walls a mode puts in front of a tool call in the loop."""
from __future__ import annotations

import asyncio

import pytest

from core.agent import toolbox as tools_mod
from core.agent.turn import AgentLoop
from core.db.events import SqliteEventSink
from core.agent.loop import mode as mode_mod
from core.agent.loop import replay as replay_mod
from core.runs.record import ToolResult
from core.security import rails
from core.security.gateway_client import Decision
from core.types import Caps, Context, Task, now_ms
from tests.agent.test_loop import ScriptedClient, turn

WRITE = "memory_write"        # write-class, and not on policy's irreversible list
IRREVERSIBLE = "delete_note"  # on `config/policy.json`'s irreversible list
READ = "memory_read"


@pytest.fixture
def world(brain, monkeypatch):
    """What the policy gate was asked, and what actually ran."""
    seen: dict[str, list] = {"authorize": [], "ran": []}

    def policy(**kwargs):
        seen["authorize"].append(kwargs["tool"])
        if kwargs["tool"] in rails.effective()[0]["irreversible_tools"]:
            return Decision("need_approval", "irreversible-needs-approval", "irreversible")
        return Decision("allow", "allowed", "ok")

    def perform(name, arguments, **kwargs):
        seen["ran"].append(name)
        return ToolResult("ran")

    monkeypatch.setattr("core.agent.turn.authorize", policy)
    monkeypatch.setattr(tools_mod, "perform", perform)
    return seen


def _run(conn, trace="t-mode", *, mode="act", approved=False):
    sink = SqliteEventSink(conn)
    sink.start_run(trace, "a task", "work", "cheap", "provider:ollama-local", Caps(), now_ms())
    mode_mod.stamp(conn, trace, type("R", (), {"mode": mode, "plan_approved": approved})())
    return trace


def _drive(conn, trace, client, **loop):
    adapter = AgentLoop(conn, client=client, checkpointer=replay_mod.make_checkpointer(conn),
                        **loop)

    async def go():
        return [e async for e in adapter.run_task(
            Task(prompt="x", ns="work"), Context(trace_id=trace), Caps())]

    return adapter, asyncio.run(go())


def _cards(conn, trace):
    return [(r["tool"], r["rule"]) for r in conn.execute(
        "SELECT tool, rule FROM approvals WHERE trace_id = ? ORDER BY id", (trace,))]


def _call(tool, n="c1"):
    return turn("", (n, tool, {"path": "memory/people/x.md", "text": "x"}))  # a held namespace: a card, not a refusal


def _grant_for_the_task(conn, trace, rule=mode_mod.RULE_PLAN, scope="run"):
    conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "decided_at, decision, scope) VALUES (?, 'g', 'work', ?, ?, 'x', ?, ?, 'approved', ?)",
        (trace, READ, rule, now_ms(), now_ms(), scope))
    conn.commit()


def test_plan_holds_a_write_until_the_plan_is_approved(brain, world):
    trace = _run(brain, mode="plan")
    adapter, events = _drive(brain, trace, ScriptedClient(_call(WRITE)))

    assert adapter.last_status == "needs_approval"
    assert _cards(brain, trace) == [(WRITE, "MODE:plan")], "held and recorded under the mode's rule"
    assert world["ran"] == [] and world["authorize"] == [], "the mode answers before policy does"


def test_the_same_write_runs_once_the_plan_is_approved(brain, world):
    trace = _run(brain, mode="plan", approved=True)
    adapter, _ = _drive(brain, trace, ScriptedClient(_call(WRITE), turn("done")))

    assert world["ran"] == [WRITE] and _cards(brain, trace) == []
    assert adapter.last_status == "ok"


def _held_cards(conn, trace) -> int:
    """Cards the loop paused on: every `pending_approval` it wrote, not the ones a resume wrote back as `done`."""
    return conn.execute("SELECT COUNT(*) FROM checkpoints WHERE trace_id = ? AND kind = 'pending_approval' "
                        "AND json_extract(payload, '$.done') IS NULL", (trace,)).fetchone()[0]


def test_an_approved_plan_s_write_is_carded_once_and_run_once_after_allow_once(brain, world, monkeypatch):
    """Gate 4: Plan, one write, Accept plan, Allow once."""
    trace = _run(brain, "t-plan-once", mode="plan", approved=True)
    _, first = _drive(brain, trace, ScriptedClient(_call(IRREVERSIBLE)))
    assert first[-1].status == "needs_approval" and world["ran"] == []

    # Allow once on card 1: the gate allows the tapped call; any other call it is asked about would be a new card.
    monkeypatch.setattr("core.agent.turn.authorize", lambda **kw: Decision("allow", "allowed", "ok") if kw["span_id"] == "c1"
                        else Decision("need_approval", "irreversible-needs-approval", "held"))
    adapter = AgentLoop(brain, client=ScriptedClient(_call(IRREVERSIBLE, "c2"), turn("Done.")),
                        checkpointer=replay_mod.make_checkpointer(brain))
    adapter.messages = replay_mod.last_checkpoint(brain, trace, "messages")
    adapter.approved_call = replay_mod.last_checkpoint(brain, trace, "pending_approval")

    async def go():
        return [e async for e in adapter.run_task(Task(prompt="x", ns="work"), Context(trace_id=trace), Caps())]

    events = asyncio.run(go())

    assert world["ran"] == [IRREVERSIBLE], "written once"
    assert _held_cards(brain, trace) == 1, "carded once"
    assert events[-1].status == "ok" and adapter.last_output == "Done."


def test_plan_does_not_hold_a_read(brain, world):
    trace = _run(brain, mode="plan")
    _drive(brain, trace, ScriptedClient(_call(READ), turn("done")))

    assert world["ran"] == [READ] and _cards(brain, trace) == []


def test_an_unapproved_plan_holds_a_tool_nobody_classified(brain, world):
    """Write-class is the default: a tool not on the read-only list waits, whatever its name."""
    trace = _run(brain, mode="plan")
    _drive(brain, trace, ScriptedClient(_call("mcp__time__get_current_time")))

    assert _cards(brain, trace) == [("mcp__time__get_current_time", "MODE:plan")]


def test_no_mode_but_an_unapproved_plan_holds_a_call_in_the_loop(brain, world):
    """The loop only narrows: Manual, Accept edits and Auto add no card of their own here."""
    for mode in (mode_mod.MANUAL, mode_mod.ACCEPT_EDITS, mode_mod.AUTO):
        trace = _run(brain, trace=f"t-{mode}", mode=mode)
        _drive(brain, trace, ScriptedClient(_call(READ), _call(WRITE, "c2"), turn("done")))
        assert _cards(brain, trace) == [], f"{mode} filed a card of the loop's own"


@pytest.mark.parametrize("mode, approved, granted", [
    ("manual", False, False), ("plan", True, False), ("auto", False, False)])
def test_an_irreversible_tool_takes_a_card_in_every_mode(brain, world, mode, approved, granted):
    trace = _run(brain, mode=mode, approved=approved)
    if granted:
        _grant_for_the_task(brain, trace)
    adapter, _ = _drive(brain, trace, ScriptedClient(_call(IRREVERSIBLE)))

    assert adapter.last_status == "needs_approval"
    assert adapter.pending_approval["rule"] == "irreversible-needs-approval"
    assert world["ran"] == [], "no mode let the irreversible call through"
    assert world["authorize"] == [IRREVERSIBLE], "policy decided it"


@pytest.mark.parametrize("mode, approved", [("manual", False), ("plan", True), ("auto", False)])
def test_a_mode_never_turns_a_policy_refusal_into_a_run(brain, world, monkeypatch, mode, approved):
    monkeypatch.setattr("core.agent.turn.authorize", lambda **kw: Decision(
        "deny", "tool-denied", "blocked"))
    trace = _run(brain, mode=mode, approved=approved)
    _drive(brain, trace, ScriptedClient(_call(WRITE), turn("done")))

    assert world["ran"] == []


def test_manual_adds_no_card_of_its_own(brain, world):
    trace = _run(brain, mode="manual")
    _drive(brain, trace, ScriptedClient(_call(WRITE), turn("done")))

    assert world["ran"] == [WRITE] and _cards(brain, trace) == []


def test_nobody_to_ask_means_no_mode_hold(brain):
    trace = _run(brain, mode="plan")
    call = type("C", (), {"name": WRITE, "arguments": {}, "id": "c1"})()

    assert mode_mod.hold_for(brain, call, trace_id=trace, ns="work", cwd="",
                             unattended=True) is None
    assert mode_mod.hold_for(brain, call, trace_id=trace, ns="work", cwd="") is not None


def test_a_retry_that_files_nothing_still_sees_the_hold(brain):
    trace = _run(brain, mode="plan")
    call = type("C", (), {"name": WRITE, "arguments": {}, "id": "c1"})()

    assert mode_mod.hold_for(brain, call, trace_id=trace, ns="work", cwd="", file=False)
    assert _cards(brain, trace) == []


def test_the_read_only_list_is_the_parallel_safe_set_and_the_recall(brain):
    # `tool_search` only reads, and is not parallel-safe: it adds to the run's tool list as it answers.
    # `web_fetch` and `web_search` run side by side and are not read-only: a card on one is judged by its rule (`presence.BUILTIN_BY_RULE`).
    assert mode_mod.READ_ONLY == (tools_mod.PARALLEL_SAFE - tools_mod.PERFORMED_BY_THE_GATEWAY) | {"recall_output", "tool_search"}
    assert tools_mod.PARALLEL_SAFE <= set(tools_mod.tool_names())


def test_a_mode_must_be_one_of_four_words_and_the_retired_ones_read_as_manual():
    assert mode_mod.normalise(None) is None and mode_mod.normalise("") is None
    assert [mode_mod.normalise(m) for m in mode_mod.MODES] == ["manual", "accept_edits", "plan", "auto"]
    assert mode_mod.normalise("act") == mode_mod.normalise("ask") == "manual", "a retired word never widens"
    with pytest.raises(ValueError, match="mode must be one of"):
        mode_mod.normalise("bypass")
    with pytest.raises(ValueError, match="mode must be one of"):
        mode_mod.normalise("yolo")


def test_the_default_comes_from_the_lever_and_is_accept_edits_until_turned(brain):
    from core.settings import store as settings_mod

    assert mode_mod.default(brain) == "accept_edits"
    settings_mod.set_value(brain, "chat.mode", "plan")
    assert mode_mod.default(brain) == "plan"
    with pytest.raises(settings_mod.BadValue):
        settings_mod.set_value(brain, "chat.mode", "reckless")


def _row_from_before_the_move(conn, word: str) -> None:
    with conn:
        conn.execute("INSERT OR REPLACE INTO settings (scope, scope_id, key, json, source, updated_ms) VALUES ('global', '', 'chat.mode', ?, 'owner', 0)",
                     (f'"{word}"',))


def test_a_mode_stored_before_the_lever_moved_still_narrows_a_new_chat_and_never_widens_one(brain):
    """An owner's Ask, Manual or Plan from before `chat.mode` moved to the policy volume still starts new chats there, the API's and a
    channel's alike (`channels/adapters/door.py`); the same row the agent could write never starts one wider. `act` was that lever's own
    default, no choice: read as Manual it started every API and channel chat narrower than Settings shows (a walk, `manual-asks`)."""
    from core.settings import store as settings_mod

    for word, starts in (("ask", "manual"), ("act", "accept_edits"), ("manual", "manual"), ("plan", "plan"), ("accept_edits", "accept_edits"),
                         ("auto", "accept_edits"), ("nonsense", "accept_edits")):
        _row_from_before_the_move(brain, word)
        assert mode_mod.default(brain) == starts, word
    _row_from_before_the_move(brain, "ask")
    settings_mod.set_value(brain, "chat.mode", "plan")
    assert mode_mod.default(brain) == "plan", "the owner's pick on the screen replaces the old row"
    _row_from_before_the_move(brain, "manual")
    settings_mod.clear(brain, "chat.mode")
    assert mode_mod.default(brain) == "accept_edits"


def test_an_agent_write_of_the_lever_keeps_the_old_row_that_narrows_new_chats(brain):
    """The assistant's own settings tool may move `chat.mode` without a tap, so only the owner's write drops the narrowing row."""
    from core.settings import selfmanage, store as settings_mod

    _row_from_before_the_move(brain, "manual")
    change = selfmanage.plan_setting(brain, "chat.mode", "auto")
    selfmanage.apply_setting(brain, change)
    assert mode_mod.default(brain) == "manual"
    for source in ("offer", "job"):
        settings_mod.set_value(brain, "chat.mode", "plan", source=source)
        assert mode_mod.default(brain) == "manual", source


def test_the_runs_column_holds_only_what_the_loop_reads(brain):
    """`runs.mode` keeps migration 108's three words: `plan`, or `act` for every mode the loop adds nothing to."""
    for mode in mode_mod.MODES:
        trace = _run(brain, trace=f"t-col-{mode}", mode=mode, approved=mode == mode_mod.ACCEPT_EDITS)
        stored = brain.execute("SELECT mode FROM runs WHERE trace_id = ?", (trace,)).fetchone()["mode"]
        assert stored == ("plan" if mode == mode_mod.PLAN else "act")
        assert mode_mod.of_run(brain, trace)[0] == (mode_mod.PLAN if mode == mode_mod.PLAN else mode_mod.MANUAL)

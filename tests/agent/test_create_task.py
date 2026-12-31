"""`create_standing_task`: the owner's zone, an honest answer, and a name checked before the approval card."""

from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from core.agent import toolbox
from core.jobs.scheduler import authored as authored_mod


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_TZ", "America/Los_Angeles")
    return tmp_path


def _create(**over):
    args = {"name": "walkthrough_check",
            "instructions": "Check the walkthrough results.",
            "every": "day", "at": "09:00"}
    args.update(over)
    return toolbox.create_task("work", args)


def test_the_create_answer_reports_the_task_as_off_not_scheduled(data_dir) -> None:
    """The answer must report the real state: written but switched off, so it will not run."""
    text = str(_create()).lower()
    assert "not scheduled" in text
    assert "will not run" in text
    assert "switched off" in text


def test_a_name_no_one_could_file_is_refused_before_the_approval_card() -> None:
    """A name with no letter or digit in it can become no key: the gate never asks about it, and the answer says what to do."""
    for raw in ("!!!", "", "   ", "___", "日本語"):
        refused = toolbox.refused_whatever_the_decision("create_standing_task", {"name": raw}, "work")
        assert refused is not None and "at least one letter or digit" in refused and "no approval was asked" in refused
    assert "'!!!'" in str(toolbox.refused_whatever_the_decision("create_standing_task", {"name": "!!!"}, "work"))
    assert toolbox.refused_whatever_the_decision(
        "create_standing_task", {"name": "good_name"}, "work") is None
    assert toolbox.refused_whatever_the_decision(
        "bash", {"command": "true"}, "work") is None


@pytest.mark.parametrize("raw, filed", [
    ("Daily Summary", "daily_summary"),
    ("  Weekly   Plan  ", "weekly_plan"),
    ("Bad Name!", "bad_name"),
    ("morning-digest", "morning_digest"),
    ("Café Menu", "cafe_menu"),
    ("7am digest", "task_7am_digest"),
    ("good_name", "good_name"),
    ("A" * 60, "a" * 40),
    ("x" * 39 + " tail", "x" * 39),
])
def test_a_name_with_spaces_or_capitals_is_filed_as_its_slug_as_the_new_task_sheet_does(raw, filed) -> None:
    assert authored_mod.as_name(raw) == filed
    assert authored_mod.NAME_GRAMMAR.match(filed)
    assert toolbox.refused_whatever_the_decision("create_standing_task", {"name": raw}, "work") is None


def test_a_task_made_in_chat_under_a_spoken_name_is_stored_and_named_in_the_answer_by_its_slug(data_dir) -> None:
    text = str(_create(name="Daily Summary"))
    assert "'daily_summary'" in text
    assert [t["name"] for t in authored_mod.read()] == ["daily_summary"]


def test_a_task_made_in_chat_shows_the_owners_zone_and_keeps_it_when_no_zone_is_set(data_dir, monkeypatch) -> None:
    """The line a new task carries says the zone the owner's times are read in: the setting, else `OPENASSIST_TZ`, else UTC."""
    assert "America/Los_Angeles" in str(_create(name="zone_check"))
    (entry,) = [t for t in authored_mod.read() if t["name"] == "zone_check"]
    assert entry["tz"] == "America/Los_Angeles"
    monkeypatch.delenv("OPENASSIST_TZ")
    assert "UTC" in str(_create(name="zone_default"))


def test_a_one_off_from_chat_carries_its_date(data_dir, monkeypatch) -> None:
    # The date check reads the patchable clock, so today is pinned: the 2000-01-02
    # date below stays in the future whatever the wall date is when this runs.
    pinned = int(datetime(2000, 1, 1, tzinfo=ZoneInfo("America/Los_Angeles")).timestamp() * 1000)
    monkeypatch.setattr(authored_mod, "now_ms", lambda: pinned)
    assert "once_check" in str(_create(name="once_check", every="once 2000-01-02"))
    (entry,) = [t for t in authored_mod.read() if t["name"] == "once_check"]
    assert (entry["every"], entry["on"]) == ("once", "2000-01-02")
    refused = _create(name="dateless_check", every="once")
    assert "once YYYY-MM-DD" in str(refused)
    assert [t for t in authored_mod.read() if t["name"] == "dateless_check"] == []


# ---- a call that carries a word its schema does not declare ------------------------------------------------------------------------------------


#: The call a small local model made when the owner asked it to file a task from chat (`create_standing_task(at, every, instructions, name, scope)`):
#: `scope` is `spawn`'s word, borrowed. The sentinel holds a call whose arguments it cannot read, so the owner met "this machine can't tell what it does" and
#: "effect unknown · asks first" in place of the card that turns the task on.
FOREIGN_WORD_CALL = {"at": "09:00", "every": "monday", "instructions": "Remind me to put the bins out.", "name": "put_out_bins_reminder", "scope": "task"}


def test_a_filed_task_call_reaches_the_sentinel_with_only_the_arguments_its_schema_declares_and_the_card_that_turns_it_on_is_the_one_the_owner_meets(data_dir, monkeypatch, tmp_path) -> None:
    import asyncio

    from core.agent.turn import AgentLoop
    from core.security.gateway_client import Decision
    from core.types import Caps, Context, Task
    from tests.agent.test_loop import ScriptedClient, turn
    from tests.doubles import fresh_db

    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    asked: list[dict] = []

    def sentinel(**kwargs):
        asked.append(kwargs)
        return Decision("allow", "allowed", "ok")

    monkeypatch.setattr("core.agent.turn.authorize", sentinel)
    conn = fresh_db(tmp_path / "m.db")
    client = ScriptedClient(turn("", ("c1", "create_standing_task", dict(FOREIGN_WORD_CALL))), turn("Filed. It is off until you turn it on."))

    async def go():
        return [event async for event in AgentLoop(conn, client=client).run_task(Task(prompt="file it as a task", ns="work"), Context(), Caps())]

    events = asyncio.run(go())
    assert [a["tool"] for a in asked] == ["create_standing_task"]
    assert asked[0]["tool_input"] == {k: v for k, v in FOREIGN_WORD_CALL.items() if k != "scope"}, "the sentinel was shown a key the tool does not declare"
    call = next(e for e in events if e.kind == "tool_call")
    assert call.status == "ok" and call.allowed == 1, (call.status, call.allowed)
    told_back = [m for m in client.seen[-1] if m.get("role") == "assistant" and m.get("tool_calls")]
    assert told_back and "scope" not in json.dumps(told_back), "the history still holds the call the sentinel never judged"
    (entry,) = [t for t in authored_mod.read() if t["name"] == "put_out_bins_reminder"]
    assert entry["task"] == FOREIGN_WORD_CALL["instructions"] and entry["every"] == "week", entry
    waiting = conn.execute("SELECT rule, decided_at FROM approvals").fetchall()
    assert [(r["rule"], r["decided_at"]) for r in waiting] == [("TASK:create", None)], "the one card waiting is the one that turns the task on"


def test_only_a_console_tool_picked_by_name_loses_an_undeclared_argument() -> None:
    """Only a console tool's undeclared arguments are dropped, and the model's call is not edited."""
    from core.inference.model import ToolCall

    clean = ToolCall(id="a", name="create_standing_task", arguments={"name": "x", "instructions": "y", "every": "day", "at": "09:00", "max_attempts": 2})
    shell = ToolCall(id="b", name="bash", arguments={"command": "rm -rf build", "cwd": "/"})
    plugin = ToolCall(id="c", name="mcp__filesystem__write_file", arguments={"path": "/a", "content": "b", "overwrite": True})
    dirty = ToolCall(id="d", name="create_standing_task", arguments=dict(FOREIGN_WORD_CALL))
    out = toolbox.declared_calls((clean, shell, plugin, dirty))
    assert out[0] is clean and out[1] is shell and out[2] is plugin
    assert out[3].arguments == {k: v for k, v in FOREIGN_WORD_CALL.items() if k != "scope"} and out[3].id == "d"
    assert dirty.arguments == FOREIGN_WORD_CALL, "the model's own call is not edited in place"

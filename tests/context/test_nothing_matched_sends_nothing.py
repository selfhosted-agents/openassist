"""A turn is sent the memory claims its question matched, and none when it matched nothing."""

from __future__ import annotations

import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from core.agent.loop import contextpin as contextpin_mod
from core.agent.loop import run as run_mod
from core.agent.loop.run import RunRequest
from core.memory.adapters import index as index_mod
from core.sessions import store as sessions_mod
from tests.doubles import fresh_db

PAYROLL = "The quarterly payroll reconciliation runs on the fifteenth; Dana signs it off."
MATTRESS = "The air mattress lives in the attic rafters and needs a new foot pump."
SHUTTLE = "The shuttle to the airport leaves at nine on Saturdays."
CLAIMS = (PAYROLL, MATTRESS, SHUTTLE)

BILLED = ("openai", "gpt-4o")


@pytest.fixture()
def brain(tmp_path, monkeypatch):
    """No durable claim in `MEMORY.md` and three in the daily notes: the shape the newest-claims fallback fired on."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    notes = tmp_path / "memory" / "memory"
    notes.mkdir(parents=True)
    (tmp_path / "memory" / "MEMORY.md").write_text("# Memory\n", encoding="utf-8")
    (notes / "2026-11-10.md").write_text(
        "# 2026-11-10\n" + "".join(f"- {claim} — [own] you, chat, 2026-11-10\n" for claim in CLAIMS), encoding="utf-8")
    conn = fresh_db(tmp_path / "t.db")
    index_mod.reindex(conn)
    yield conn
    conn.close()


@pytest.fixture()
def sent(monkeypatch):
    """Everything each turn's model call was given. Only the model call is a double."""
    seen: list[str] = []

    async def fake_provider(task, route, ctx, sink, *, conn=None, on_event=None, on_wait=None,
                            messages=None, approved_call=None, prior=(),
                            budget_remaining_usd=None, unattended=False, influenced_by=()):
        seen.append("\n".join(str(part or "") for part in (ctx.system_prompt, task.prompt, task.context, messages)))
        return "ok", "answered", 1

    monkeypatch.setattr(run_mod, "execute_provider", fake_provider)
    return seen


def ask(conn, text: str, session: str | None = None) -> None:
    session = session or sessions_mod.create(conn, ns="work").id
    asyncio.run(run_mod.execute_task(conn, RunRequest(
        text=text, ns="work", interactive=True, source="chat", provider=BILLED, workdir_key=session)))


def test_a_question_nothing_matches_sends_no_memory_claim(brain, sent):
    ask(brain, "What is the capital of Mongolia?")

    (prompt,) = sent
    assert [claim for claim in CLAIMS if claim in prompt] == [], "a turn that matched nothing was handed unrelated notes"


def test_a_question_that_matches_sends_only_the_claims_it_matched(brain, sent):
    ask(brain, "When does the payroll reconciliation run?")

    (prompt,) = sent
    assert [claim for claim in CLAIMS if claim in prompt] == [PAYROLL]


def test_every_turn_is_told_the_owners_local_time_after_the_question_and_never_in_the_cached_prefix(brain, monkeypatch):
    calls = []

    async def fake_provider(task, route, ctx, sink, **_):
        calls.append((ctx.system_prompt, task.prompt, task.context))
        return "ok", "answered", 1

    monkeypatch.setattr(run_mod, "execute_provider", fake_provider)
    monkeypatch.setenv("OPENASSIST_TZ", "America/Los_Angeles")
    session = sessions_mod.create(brain, ns="work").id
    for minute in (0, 7):
        monkeypatch.setattr(run_mod.tz_mod, "now", lambda minute=minute: datetime(2026, 11, 6, 10, minute, tzinfo=ZoneInfo("America/Los_Angeles")))
        ask(brain, "What is the capital of Mongolia?", session)

    assert [context.split("\n\n")[-1] for *_, context in calls] == [
        f"The user's local time as this turn began: Friday 2026-11-06 10:0{minute} (America/Los_Angeles)." for minute in (0, 7)]
    (first, question, _), (second, *_) = calls
    assert first == second and "10:0" not in first and "10:0" not in question


def test_a_conversation_pinned_with_the_old_digest_sends_none_of_its_claims_and_drops_the_pin(brain, sent):
    """A pin made before the fix replays its block byte for byte, unmatched claims included, on every later turn of the conversation."""
    session = sessions_mod.create(brain, ns="work").id
    old = ("## From your memory folder\n\nMEMORY.md has nothing durable saved yet; here are the newest claims from your daily notes:\n\n"
           '<note path="memory/2026-11-10.md">\n' + "".join(f"- {claim} — [own] you, chat, 2026-11-10\n" for claim in CLAIMS) + "</note>")
    contextpin_mod.pin_context(brain, session, old, [{"path": "memory/2026-11-10.md", "line_no": 2}], "work")

    ask(brain, "What is the capital of Mongolia?", session)

    (prompt,) = sent
    assert [claim for claim in CLAIMS if claim in prompt] == []
    block = brain.execute("SELECT context_block FROM sessions WHERE id = ?", (session,)).fetchone()["context_block"] or ""
    assert contextpin_mod.RETIRED_DIGEST not in block and not any(claim in block for claim in CLAIMS)

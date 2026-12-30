"""Which plugins a chat sees: its space's (a Personal chat must not call another space's tools)."""

from __future__ import annotations

import logging

import pytest

from core.agent.context import context as context_mod
from core.agent.context import sources
from core.db import migrate as migrations
from core.agent.loop.outcome import RunRequest
from core.sessions import store as sessions_mod
from core.spaces.adapters.reach import SqliteEverywhere
from core.spaces.adapters.store import SqliteSpaces
from core.spaces.domain.manifest import parse
from core.agent.subagents import tasks as subagents
from core.types import Context
from tests.doubles import fresh_db, parent_run
from tests.plugins.store_room import world  # noqa: F401  (the fixture)

FILES = {"name": "files", "title": "Files", "icon": "folder", "memory": {"area": "files"}, "plugins": ["checked:filesystem", "registry:io.github.acme/notes"]}
PROJECTS = {"name": "projects", "title": "Projects", "icon": "folder", "memory": {"area": "projects"}, "plugins": ["checked:ledger", "checked:filesystem", "checked:widgets"]}
BARE = {"name": "bare", "title": "Bare", "icon": "folder", "memory": {"area": "bare"}}


@pytest.fixture
def path(tmp_path):
    made = tmp_path / "s.db"
    fresh_db(made).close()
    store = SqliteSpaces(lambda: migrations.connect(made))
    for manifest in (FILES, PROJECTS, BARE):
        store.save(parse(manifest), f"checked:{manifest['name']}")
    return made


@pytest.fixture
def conn(path):
    return migrations.connect(path)


def chat_in(conn, space: str | None, *, job: str | None = None) -> str:
    session = sessions_mod.create(conn, title="t").id
    if space:
        with conn:
            conn.execute("UPDATE sessions SET space = ? WHERE id = ?", (space, session))
    return parent_run(conn, session, job=job)


def test_a_chat_sees_its_spaces_plugins_and_the_every_chat_ones_and_another_spaces_plugin_is_away(conn, path):
    files = sources.reach_of_run(conn, chat_in(conn, "files"))
    assert files.here("checked:filesystem") and files.here("registry:io.github.acme/notes") and files.here("checked:gatus"), "a connector no space names is everyone's"
    assert not files.here("checked:ledger") and files.away("checked:ledger") == ("Projects",)
    assert files.own("checked:filesystem") and not files.own("checked:gatus")

    plain = sources.reach_of_run(conn, chat_in(conn, None))
    assert plain.here("checked:gatus") and not plain.here("checked:filesystem") and plain.away("checked:filesystem") == ("Files", "Projects")
    assert sources.reach_of_run(conn, None).space is None, "a new chat's first turn is a chat in no space"

    SqliteEverywhere(lambda: migrations.connect(path)).mark("checked:ledger", True)
    assert sources.reach_of_run(conn, chat_in(conn, None)).here("checked:ledger"), "the owner set it for every chat"
    assert sources.reach_of_run(conn, chat_in(conn, None, job="nightly")) is None, "a scheduled task's run is no chat: it keeps every connector"


def test_a_space_that_does_not_read_leaves_the_chat_no_plugin_and_says_so(conn, monkeypatch, caplog):
    trace = chat_in(conn, "files")
    with conn:
        conn.execute("UPDATE spaces SET manifest = ? WHERE name = 'projects'", ('{"plugins": "checked:ledger"}',))
    monkeypatch.setattr(sources.mcptools, "attach", lambda **kw: pytest.fail("attached on a guess"))
    with caplog.at_level(logging.WARNING, logger=sources.__name__):
        attached = sources.attach_mcp(conn, trace)
    assert attached.specs == [] and "could not be read" in caplog.text, "the composer says it too: GET /chat-plugins answers 503"


def test_a_scheduled_tasks_prompt_and_a_task_it_spawns_name_every_plugin_before_any_row_says_job(conn, world):  # noqa: F811
    """A job's prompt is built before `runs.job` is written (`core.agent.loop.run`)."""
    world.install()                                    # widgets, which the Projects space names
    queued = parent_run(conn)                          # the row `runbus.launch` queues: no job on it yet
    job = context_mod._turn_plugins(conn, RunRequest(text="x", trace_id=queued, job="nightly"), Context(trace_id=queued))
    assert job == {"widgets": ("get_me", "create_issue")}, "the job's prompt names the connectors its loop is offered"
    chat = context_mod._turn_plugins(conn, RunRequest(text="x", trace_id=queued), Context(trace_id=queued))
    assert chat == {} and chat.away, "the same row asked as a chat in no space: Projects' connector is only found"

    child = subagents.create_row(conn, parent_run(conn, job="nightly"), "span-1", title="read the notes")
    task = context_mod._turn_plugins(conn, RunRequest(text="x", trace_id=child, source=subagents.KIND), Context(trace_id=child))
    assert task == {"widgets": ("get_me", "create_issue")}, "a task the job spawned is the job's: no card waits on it overnight"
    assert sources.reach_of_run(conn, child) is None


def test_attach_mcp_hands_the_chats_reach_to_attach(conn, monkeypatch):
    seen = {}
    monkeypatch.setattr(sources.mcptools, "attach", lambda **kw: seen.update(kw) or "attached")
    assert sources.attach_mcp(conn, chat_in(conn, "projects")) == "attached"
    assert seen["reach"].space == "projects" and seen["reach"].here("checked:ledger")

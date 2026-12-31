"""What the Chats pane asks of a conversation beyond its row: the line under its name, pinning."""

from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.runs import kept as kept_mod
from core.runs import markup
from core.security import gateway_client
from core.sessions import moderecord as moderecord_mod
from core.sessions import rail as rail_mod
from core.sessions import store as sessions_mod
from tests.doubles import fresh_db

TOKEN = "session-rail-test-token"


@pytest.fixture()
def wired(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    conn = fresh_db(tmp_path / "openassist.db")
    client = TestClient(create_app(tmp_path / "openassist.db"))
    client.headers.update({"Authorization": f"Bearer {TOKEN}"})
    yield client, conn
    conn.close()


def _chat(conn, title="chat", turns=2):
    """A conversation of `turns` question-and-answer pairs; returns (session id, message ids in order)."""
    session = sessions_mod.create(conn, title=title).id
    ids = []
    for i in range(turns):
        ids.append(sessions_mod.append(conn, session, "user", f"question {i}").id)
        ids.append(sessions_mod.append(conn, session, "assistant", f"answer {i}", trace_id=f"t-{session}-{i}",
                                       status="ok").id)
    conn.commit()
    return session, ids


@pytest.mark.parametrize("text, snippet", [
    ("One line.", "One line."),
    ("First.\n\nThe **last** line, with `code` [Source 2] and [3].", "The last line, with code and ."),
    ("It is mild today.\n</thinking>", "It is mild today."),
    ("Made the task friday_print_order_reminder, and _it_ is __on__.", "Made the task friday_print_order_reminder, and it is on."),
    ("Open daily_summary or `weekly_plan_2`.", "Open daily_summary or weekly_plan_2."),
    ("", None),
    ("   \n\n", None),
    ("x" * 300, "x" * 139 + "…"),
])
def test_the_snippet_is_the_last_line_as_plain_words(text, snippet):
    assert rail_mod.snippet_of(text) == snippet


def test_the_list_carries_the_last_settled_answers_line_and_nothing_for_a_failed_or_empty_one(wired):
    client, conn = wired
    said, _ = _chat(conn, "said")
    failed, ids = _chat(conn, "failed", turns=1)
    conn.execute("UPDATE messages SET status = 'error' WHERE id = ?", (ids[-1],))
    quiet = sessions_mod.create(conn, title="quiet").id
    conn.commit()

    rows = {r["id"]: r for r in client.get("/api/v1/sessions").json()}

    assert rows[said]["snippet"] == "answer 1"
    assert rows[failed]["snippet"] is None, "an error is not quoted as the conversation's last word"
    assert rows[quiet]["snippet"] is None


def _said(conn, session: str, role: str, text: str, **more) -> int:
    made = sessions_mod.append(conn, session, role, text, **more).id
    conn.commit()
    return made


def test_a_search_says_the_words_it_found_and_a_list_with_no_search_says_none(wired):
    client, conn = wired
    one = sessions_mod.create(conn, title="Backups").id
    _said(conn, one, "user", "How do I restore the nightly backup of the media volume if the server is down for a day, and what do I tell the team while it is gone?")
    _said(conn, one, "assistant", "Last line of the answer.", trace_id="t-1", status="ok")

    found = {r["id"]: r for r in client.get("/api/v1/sessions", params={"q": "media volume"}).json()}
    plain = {r["id"]: r for r in client.get("/api/v1/sessions").json()}

    assert "media volume" in found[one]["match"] and found[one]["match"].endswith("…") and found[one]["match"].startswith("…")
    assert len(found[one]["match"]) < 120
    assert found[one]["snippet"] == "Last line of the answer.", "the last line is still the row's own"
    assert plain[one]["match"] is None


def test_the_words_are_the_newest_message_that_has_them_in_the_case_it_was_written_and_plain(wired):
    client, conn = wired
    one = sessions_mod.create(conn, title="x").id
    _said(conn, one, "user", "an older mention of the **Router** here")
    _said(conn, one, "assistant", "The router is [Source 1] at `10.123.0.1`.", trace_id="t-1", status="ok")
    got = client.get("/api/v1/sessions", params={"q": "ROUTER"}).json()[0]["match"]
    assert got == "The router is at 10.123.0.1."


def test_a_search_that_only_a_title_matches_says_no_words_and_a_tool_row_is_never_quoted(wired):
    client, conn = wired
    titled = sessions_mod.create(conn, title="Quarterly plan").id
    _said(conn, titled, "user", "hello")
    tooled = sessions_mod.create(conn, title="other").id
    _said(conn, tooled, "user", "hello")
    _said(conn, tooled, "assistant", "the secret-looking tool output mentions quarterly", kind="tool_result")
    rows = {r["id"]: r for r in client.get("/api/v1/sessions", params={"q": "quarterly"}).json()}
    assert rows[titled]["match"] is None, "the title matched and no message did"
    assert tooled not in rows or rows[tooled]["match"] is None


def test_an_answer_stored_with_the_models_markup_is_read_listed_and_quoted_without_it(wired):
    """A row stored before the loop took the model's markup out, and a failed turn's words."""
    client, conn = wired
    one = sessions_mod.create(conn, title="x").id
    _said(conn, one, "user", "how warm is the attic?")
    _said(conn, one, "assistant", kept_mod.kept_ending("The model stopped.", "Half an answer.\n</m>"), trace_id="t-0", status="error")
    _said(conn, one, "assistant", 'tool_call: {"name":"bash","arguments":{"command":"cat attic.log"}}\n</m>\nThe attic is warm.\n</thinking>',
          trace_id="t-1", status="ok")

    failed, answered = client.get(f"/api/v1/sessions/{one}").json()["messages"][-2:]
    assert failed["kept"] == "Half an answer."
    assert answered["content"] == markup.NOTICE_STEPS.format(steps="bash `cat attic.log`") + "\n\nThe attic is warm."
    row = {r["id"]: r for r in client.get("/api/v1/sessions", params={"q": "attic is warm"}).json()}[one]
    assert row["snippet"] == "The attic is warm."
    assert "attic is warm" in row["match"] and not any(mark in row["match"] for mark in ("tool_call", "</m", "</thinking"))


@pytest.mark.parametrize("role", ["system", "tool"])
def test_a_row_of_the_machine_with_no_kind_is_not_quoted_as_what_the_owner_or_the_assistant_said(wired, role):
    """A system or tool row can hold the words and carry no `kind`: the search finds the conversation by them, and the quote is the newest of what a person or the assistant wrote."""
    client, conn = wired
    one = sessions_mod.create(conn, title="x").id
    _said(conn, one, "user", "my router is the grey one")
    _said(conn, one, role, "router table: 10.0.0.1 via eth0")
    row = {r["id"]: r for r in client.get("/api/v1/sessions", params={"q": "router"}).json()}[one]
    assert row["match"] == "my router is the grey one"
    lone = sessions_mod.create(conn, title="y").id
    _said(conn, lone, role, "router table: 10.0.0.1 via eth0")
    assert {r["id"]: r for r in client.get("/api/v1/sessions", params={"q": "router"}).json()}[lone]["match"] is None


def test_pinning_is_a_write_about_the_conversation_and_survives_a_second_pin(wired):
    client, conn = wired
    session, _ = _chat(conn)
    before = sessions_mod.get(conn, session).updated_ms

    first = client.patch(f"/api/v1/sessions/{session}", json={"pinned": True}).json()["pinned_at"]
    again = client.patch(f"/api/v1/sessions/{session}", json={"pinned": True}).json()["pinned_at"]

    assert first and again == first, "a second pin keeps the time of the first"
    assert sessions_mod.get(conn, session).updated_ms == before, "pinning is not speaking in the conversation"
    assert client.patch(f"/api/v1/sessions/{session}", json={"pinned": False}).json()["pinned_at"] is None


def test_pinned_must_be_a_boolean_and_the_conversation_must_exist(wired):
    client, conn = wired
    session, _ = _chat(conn)
    assert client.patch(f"/api/v1/sessions/{session}", json={"pinned": "yes"}).status_code == 422
    assert client.patch("/api/v1/sessions/nope", json={"pinned": True}).status_code == 404


def test_a_pinned_chat_older_than_the_newest_page_is_still_listed_as_pinned(wired):
    client, conn = wired
    old, _ = _chat(conn, "Morning triage", turns=1)
    assert client.patch(f"/api/v1/sessions/{old}", json={"pinned": True}).status_code == 200
    conn.execute("UPDATE sessions SET updated_ms = 1 WHERE id = ?", (old,))
    newer = [_chat(conn, f"newer {n}", turns=1)[0] for n in range(51)]
    conn.commit()

    page = [r["id"] for r in client.get("/api/v1/sessions?spoken_in=true&overhead=false").json()]
    assert len(page) == 50 and old not in page, "the newest page is the newest fifty"
    pinned = client.get("/api/v1/sessions?spoken_in=true&overhead=false&pinned=true").json()
    assert [r["id"] for r in pinned] == [old] and pinned[0]["pinned_at"]
    assert client.get("/api/v1/sessions?pinned=false&limit=200").json().__len__() == len(newer) + 1, "pinned=false is no filter"


def test_a_pinned_chat_past_the_newest_page_is_listed_with_its_forks(wired):
    """The forks drawn under a pinned chat came from the newest page only, so a pinned chat past fifty showed 0 of its 9."""
    client, conn = wired
    old, _ = _chat(conn, "Morning triage", turns=1)
    assert client.patch(f"/api/v1/sessions/{old}", json={"pinned": True}).status_code == 200
    fork, _ = _chat(conn, "Fork of Morning triage", turns=1)
    deeper, _ = _chat(conn, "Fork of the fork", turns=1)
    stray, _ = _chat(conn, "Fork of an unpinned chat", turns=1)
    conn.execute("UPDATE sessions SET forked_from = ? WHERE id = ?", (old, fork))
    conn.execute("UPDATE sessions SET forked_from = ? WHERE id = ?", (fork, deeper))
    conn.execute("UPDATE sessions SET forked_from = ? WHERE id = ?", (deeper, old))   # a cycle ends the walk
    conn.execute("UPDATE sessions SET forked_from = 'gone' WHERE id = ?", (stray,))
    conn.execute("UPDATE sessions SET updated_ms = 1 WHERE id IN (?, ?, ?, ?)", (old, fork, deeper, stray))
    for n in range(51):
        _chat(conn, f"newer {n}", turns=1)
    conn.commit()

    page = {r["id"] for r in client.get("/api/v1/sessions?spoken_in=true&overhead=false").json()}
    assert not page & {old, fork, deeper}, "all three are past the newest fifty"
    held = client.get("/api/v1/sessions?spoken_in=true&overhead=false&pinned=true").json()
    assert sorted(r["id"] for r in held) == sorted([old, fork, deeper]), "the pinned chat and every fork under it, and no other"
    assert [r["id"] for r in held if r["pinned_at"]] == [old], "a fork is listed under its pinned parent, not pinned itself"


def test_the_pinned_read_cuts_forks_before_a_pinned_chat_and_an_archived_pinned_chat_brings_no_forks(wired):
    """Forks counted toward the pinned read's limit."""
    client, conn = wired
    pins = [_chat(conn, f"pin {n}", turns=1)[0] for n in range(2)]
    for pin in pins:
        assert client.patch(f"/api/v1/sessions/{pin}", json={"pinned": True}).status_code == 200
    forks = [_chat(conn, f"fork {n}", turns=1)[0] for n in range(3)]
    for fork in forks:
        conn.execute("UPDATE sessions SET forked_from = ? WHERE id = ?", (pins[0], fork))
    conn.execute("UPDATE sessions SET updated_ms = 1 WHERE id IN (?, ?)", tuple(pins))
    conn.commit()
    held = [r["id"] for r in client.get("/api/v1/sessions?spoken_in=true&overhead=false&pinned=true&limit=2").json()]
    assert sorted(held) == sorted(pins), "the limit cuts the newer forks, never a pinned chat"

    gone, _ = _chat(conn, "archived pin", turns=1)
    kid, _ = _chat(conn, "fork of the archived pin", turns=1)
    assert client.patch(f"/api/v1/sessions/{gone}", json={"pinned": True}).status_code == 200
    conn.execute("UPDATE sessions SET forked_from = ? WHERE id = ?", (gone, kid))
    conn.execute("UPDATE sessions SET archived = 1 WHERE id = ?", (gone,))
    conn.commit()
    listed = {r["id"] for r in client.get("/api/v1/sessions?spoken_in=true&overhead=false&pinned=true").json()}
    assert gone not in listed and kid not in listed, "an archived pinned chat brings no fork under it"
    assert set(pins) | set(forks) <= listed


def test_on_a_fresh_database_three_chats_a_person_started_are_in_the_chats_and_trace_lists(wired):
    """A stranger's three chats were missing from the Chats list and the Trace card."""
    client, conn = wired
    made = []
    for n in range(3):
        row = client.post("/api/v1/sessions", json={"attribution": "owner"})
        assert row.status_code == 201, row.text
        made.append(row.json()["id"])
        sessions_mod.append(conn, made[-1], "user", f"hi {n}")
    driven = client.post("/api/v1/sessions", json={"attribution": "test_poke"}).json()["id"]
    sessions_mod.append(conn, driven, "user", "hi from a driven browser")
    conn.commit()

    chats = [r["id"] for r in client.get("/api/v1/sessions?spoken_in=true&overhead=false").json()]
    assert sorted(chats) == sorted(made), "the Chats pane lists every chat a person started, and no driven one"
    trace = client.get("/api/v1/sessions?spoken_in=true&overhead=false&limit=1").json()
    assert [r["id"] for r in trace] == [made[-1]], "the Trace card opens on the newest of them"
    machine = [r["id"] for r in client.get("/api/v1/sessions?spoken_in=true&overhead=true&limit=1").json()]
    assert machine == [driven], "the driven one is kept, where the empty pane's hint points"


def _install_space(conn, name="homelab"):
    conn.execute("INSERT INTO spaces (name, manifest, source, installed_at) VALUES (?, '{}', 'checked:x', 1)", (name,))
    conn.commit()


def test_a_conversation_is_filed_under_an_installed_space_and_listed_by_it(wired):
    client, conn = wired
    _install_space(conn)
    inside, _ = _chat(conn, "inside")
    outside, _ = _chat(conn, "outside")

    moved = client.patch(f"/api/v1/sessions/{inside}", json={"space": "homelab"})

    assert moved.status_code == 200 and moved.json()["space"] == "homelab"
    assert [r["id"] for r in client.get("/api/v1/sessions?space=homelab").json()] == [inside]
    assert client.get(f"/api/v1/sessions/{outside}").json()["space"] is None
    assert client.patch(f"/api/v1/sessions/{inside}", json={"space": None}).json()["space"] is None


def test_a_space_that_is_not_installed_is_a_404_and_a_non_name_is_a_422(wired):
    client, conn = wired
    session, _ = _chat(conn)
    assert client.patch(f"/api/v1/sessions/{session}", json={"space": "nowhere"}).status_code == 404
    assert client.patch(f"/api/v1/sessions/{session}", json={"space": 7}).status_code == 422
    assert sessions_mod.get(conn, session).space is None


def test_a_new_conversation_can_start_in_a_space(wired):
    client, conn = wired
    _install_space(conn)
    made = client.post("/api/v1/sessions", json={"space": "homelab"})
    assert made.status_code == 201 and made.json()["space"] == "homelab"
    assert client.post("/api/v1/sessions", json={"space": "nowhere"}).status_code == 404


def test_a_new_conversation_in_a_space_that_is_not_installed_stores_nothing(wired):
    """A 404 for the space is refused before the row is made: no empty conversation, however often it is retried."""
    client, conn = wired
    before = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
    for _ in range(4):
        assert client.post("/api/v1/sessions", json={"space": "nowhere"}).status_code == 404
    assert client.post("/api/v1/sessions", json={"space": 7}).status_code == 422
    assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == before


def test_removing_a_space_unfiles_its_conversations_and_filing_changes_no_scope(wired):
    client, conn = wired
    _install_space(conn)
    session, _ = _chat(conn)
    before = sessions_mod.get(conn, session)
    client.patch(f"/api/v1/sessions/{session}", json={"space": "homelab"})
    moved = sessions_mod.get(conn, session)
    assert (moved.ns, moved.tier, moved.mode, moved.model) == (before.ns, before.tier, before.mode, before.model), (
        "a move changes only the label, never what the conversation may read")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("DELETE FROM spaces WHERE name = 'homelab'")
    conn.commit()
    assert sessions_mod.get(conn, session).space is None


def test_a_fork_has_the_history_to_that_message_and_names_where_it_came_from(wired, monkeypatch):
    client, conn = wired
    told = []
    monkeypatch.setattr(gateway_client, "inherit_posture", lambda a, b, **kw: told.append((a, b)) or "")
    session, ids = _chat(conn, "parent", turns=3)
    moderecord_mod.record(session, "accept_edits")

    made = client.post(f"/api/v1/sessions/{session}/fork", json={"message_id": ids[3]})

    assert made.status_code == 201
    fork = made.json()
    assert fork["forked_from"] == session and fork["forked_at_message"] == ids[3]
    assert fork["title"] == "Fork of parent" and fork["mode"] == "accept_edits"
    copied = client.get(f"/api/v1/sessions/{fork['id']}").json()["messages"]
    assert [m["content"] for m in copied] == ["question 0", "answer 0", "question 1", "answer 1"]
    assert copied[1]["trace_id"] == f"t-{session}-0", "the fork reads each answer's run as the parent did"
    assert [m["parent_id"] for m in copied][1:] == [copied[0]["id"], copied[1]["id"], copied[2]["id"]]
    assert len(client.get(f"/api/v1/sessions/{session}").json()["messages"]) == 6, "the parent is untouched"
    assert told == [(f"session:{session}", f"session:{fork['id']}")]


def test_a_fork_keeps_its_parents_posture_and_asks_the_sentinel_before_any_row_is_written(wired, monkeypatch):
    client, conn = wired
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    seen_rows = []

    def sentinel(a, b, **kw):          # the route runs in its own thread, so it reads through its own handle
        with sqlite3.connect(path) as own:
            seen_rows.append(own.execute("SELECT COUNT(*) FROM sessions").fetchone()[0])
        return ""

    monkeypatch.setattr(gateway_client, "inherit_posture", sentinel)
    session, ids = _chat(conn)
    client.post(f"/api/v1/sessions/{session}/fork", json={"message_id": ids[1]})
    assert seen_rows == [1], "the posture was carried over before the fork existed"


def test_when_the_sentinel_does_not_carry_the_posture_over_there_is_no_fork(wired, monkeypatch):
    client, conn = wired
    monkeypatch.setattr(gateway_client, "inherit_posture", lambda a, b, **kw: "the gateway is down")
    session, ids = _chat(conn)

    refused = client.post(f"/api/v1/sessions/{session}/fork", json={"message_id": ids[1]})

    assert refused.status_code == 502 and "none was made" in refused.json()["detail"]
    assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 1, "a fork without its posture would be a way round it"


def test_a_fork_takes_no_grants_and_only_the_posture_is_sent(wired, monkeypatch):
    client, conn = wired
    sent = []
    monkeypatch.setattr(gateway_client, "inherit_posture", lambda a, b, **kw: sent.append(("inherit", a, b)) or "")
    monkeypatch.setattr(gateway_client, "release_grants", lambda *a, **kw: sent.append(("release",)) or (0, ""))
    session, ids = _chat(conn)
    conn.execute("INSERT INTO approvals (rule, trace_id, input_digest, decision, decided_via, decided_by, decided_at, requested_at) "
                 "VALUES ('SESSION:mark', ?, 'd', 'approved', 'tap', 'owner', 1, 1)", (f"session:{session}",))
    conn.commit()
    before = conn.execute("SELECT COUNT(*) FROM approvals").fetchone()[0]

    fork = client.post(f"/api/v1/sessions/{session}/fork", json={"message_id": ids[1]}).json()

    assert [entry[0] for entry in sent] == ["inherit"], "nothing but the posture crossed to the sentinel"
    assert conn.execute("SELECT COUNT(*) FROM approvals").fetchone()[0] == before
    assert conn.execute("SELECT COUNT(*) FROM approvals WHERE trace_id = ?", (f"session:{fork['id']}",)).fetchone()[0] == 0, (
        "no grant is keyed to the fork")


@pytest.mark.parametrize("body, code", [({}, 422), ({"message_id": "1"}, 422), ({"message_id": True}, 422), ({"message_id": 999999}, 404)])
def test_a_fork_needs_a_message_of_that_conversation(wired, monkeypatch, body, code):
    client, conn = wired
    monkeypatch.setattr(gateway_client, "inherit_posture", lambda a, b, **kw: "")
    session, _ = _chat(conn)
    assert client.post(f"/api/v1/sessions/{session}/fork", json=body).status_code == code
    assert client.post("/api/v1/sessions/nope/fork", json={"message_id": 1}).status_code == 404


def test_a_message_of_another_conversation_cannot_be_forked_from_this_one(wired, monkeypatch):
    client, conn = wired
    monkeypatch.setattr(gateway_client, "inherit_posture", lambda a, b, **kw: "")
    mine, _ = _chat(conn, "mine")
    _, theirs = _chat(conn, "theirs")
    assert client.post(f"/api/v1/sessions/{mine}/fork", json={"message_id": theirs[0]}).status_code == 404


def test_a_fork_carries_only_the_branch_it_was_made_on(wired, monkeypatch):
    client, conn = wired
    monkeypatch.setattr(gateway_client, "inherit_posture", lambda a, b, **kw: "")
    session, ids = _chat(conn, "branchy", turns=1)
    edited = sessions_mod.append(conn, session, "user", "question 0 again", parent_id=None, replaces_id=ids[0])
    conn.commit()

    fork = client.post(f"/api/v1/sessions/{session}/fork", json={"message_id": edited.id}).json()

    assert [m["content"] for m in client.get(f"/api/v1/sessions/{fork['id']}").json()["messages"]] == ["question 0 again"]


def test_children_lists_the_forks_and_the_tasks_a_conversation_started(wired, monkeypatch):
    client, conn = wired
    monkeypatch.setattr(gateway_client, "inherit_posture", lambda a, b, **kw: "")
    session, ids = _chat(conn, "parent", turns=1)
    fork = client.post(f"/api/v1/sessions/{session}/fork", json={"message_id": ids[1]}).json()
    trace = f"t-{session}-0"
    conn.execute("INSERT INTO runs (trace_id, conversation_id, status, started_ts, task, ns, tier, adapter) "
                 "VALUES (?, ?, 'ok', 1, 't', 'work', 'auto', '')", (trace, session))
    conn.execute("INSERT INTO runs (trace_id, status, parent_trace_id, started_ts, task, ns, tier, adapter, title) "
                 "VALUES ('t-kid', 'needs_approval', ?, 2, 't', 'work', 'auto', '', 'Check the backups')", (trace,))
    conn.commit()

    got = client.get(f"/api/v1/sessions/{session}/children").json()

    assert [f["id"] for f in got["forks"]] == [fork["id"]] and got["forks"][0]["forked_at_message"] == ids[1]
    assert got["forks"][0]["snippet"] == "answer 0" and got["forks"][0]["live"] is None
    assert [(t["trace_id"], t["title"], t["status"], t["waiting"]) for t in got["tasks"]] == [
        ("t-kid", "Check the backups", "needs_approval", True)], "a task is named by its own title, not the chat's"
    assert client.get("/api/v1/sessions/nope/children").status_code == 404


def _task_run(conn, parent, trace, status, started, title="a task", ended=None):
    conn.execute("INSERT INTO runs (trace_id, status, parent_trace_id, conversation_id, started_ts, ended_ts, task, ns, tier, adapter, "
                 "title) VALUES (?, ?, ?, (SELECT conversation_id FROM runs WHERE trace_id = ?), ?, ?, 't', 'work', 'auto', '', ?)",
                 (trace, status, parent, parent, started, ended, title))


def test_the_list_carries_the_tasks_a_row_started_that_are_going_or_just_over(wired):
    client, conn = wired
    now = rail_mod.now_ms()
    quiet, _ = _chat(conn, "quiet", turns=1)
    busy, _ = _chat(conn, "busy", turns=1)
    parent = f"t-{busy}-0"
    conn.execute("INSERT INTO runs (trace_id, conversation_id, status, started_ts, task, ns, tier, adapter) "
                 "VALUES (?, ?, 'ok', 1, 't', 'work', 'auto', '')", (parent, busy))
    _task_run(conn, parent, "k-old", "ok", now - 3 * 86_400_000, "Old", ended=now - 3 * 86_400_000)
    _task_run(conn, parent, "k-done", "ok", now - 3_600_000, "Done today", ended=now - 3_000_000)
    _task_run(conn, parent, "k-run", "running", now - 1000, "Running now")
    _task_run(conn, parent, "k-wait", "needs_approval", now - 500, "Waiting")
    conn.commit()

    rows = {r["id"]: r for r in client.get("/api/v1/sessions?spoken_in=true&overhead=false").json()}

    assert rows[quiet]["tasks"] == []
    assert [(t["title"], t["status"], t["waiting"]) for t in rows[busy]["tasks"]] == [
        ("Done today", "ok", False), ("Running now", "running", False), ("Waiting", "needs_approval", True)], \
        "an old finished task is not on the row; the Watch page holds it"


def test_a_row_carries_at_most_four_tasks_the_newest(wired):
    client, conn = wired
    now = rail_mod.now_ms()
    busy, _ = _chat(conn, "busy", turns=1)
    parent = f"t-{busy}-0"
    conn.execute("INSERT INTO runs (trace_id, conversation_id, status, started_ts, task, ns, tier, adapter) "
                 "VALUES (?, ?, 'ok', 1, 't', 'work', 'auto', '')", (parent, busy))
    for n in range(6):
        _task_run(conn, parent, f"k{n}", "running", now - 1000 + n, f"task {n}")
    conn.commit()

    row = next(r for r in client.get("/api/v1/sessions?spoken_in=true&overhead=false").json() if r["id"] == busy)

    assert [t["title"] for t in row["tasks"]] == ["task 2", "task 3", "task 4", "task 5"]

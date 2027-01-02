"""The nights of the standing tasks a conversation made, under that conversation."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.jobs.scheduler import authored
from core.sessions import rail as rail_mod
from core.sessions import store as sessions_mod
from core.types import now_ms
from tests.doubles import fresh_db

TURN = "a-live-turn-capability-not-a-real-secret"
API_BEARER = "the-owners-bearer-not-a-real-secret"
OWNER = {"Authorization": f"Bearer {API_BEARER}"}
ROOM = {"Authorization": f"Bearer {TURN}"}
NIGHT = "task-leg:night-1"


class World:
    def __init__(self, tmp_path, monkeypatch):
        state, policy, audit = tmp_path / "state", tmp_path / "policy", tmp_path / "audit"
        for d in (state, policy, audit / "parked"):
            d.mkdir(parents=True)
        for key, value in {"OPENASSIST_DATA_DIR": state, "OPENASSIST_POLICY_DIR": policy, "OPENASSIST_DB": state / "openassist.db",
                           "OPENASSIST_API_TOKEN": API_BEARER, "OPENASSIST_CELL_TOKEN": "the-cell-token-not-real",
                           "OPENASSIST_BRAINS_DIR": tmp_path / "brains", "OPENASSIST_AUDIT_DIR": audit}.items():
            monkeypatch.setenv(key, str(value))
        self.turn_trace = "t-chat-turn"
        monkeypatch.setattr("core.security.turn.check_turn", lambda token, **_kw: (token == TURN, self.turn_trace))
        self.conn = fresh_db(state / "openassist.db")
        self.client = TestClient(create_app(state / "openassist.db"))
        self.parked = audit / "parked"

    def chat(self, title="Backup retention fix", trace="t-chat-turn") -> str:
        session = sessions_mod.create(self.conn, title=title).id
        sessions_mod.append(self.conn, session, "user", "hello")
        self.conn.execute("INSERT INTO runs (trace_id, conversation_id, status, started_ts, task, ns, tier, adapter) "
                          "VALUES (?, ?, 'ok', 1, 't', 'work', 'auto', '')", (trace, session))
        self.conn.commit()
        return session

    def task(self, name="nightly", session: str | None = None, **over) -> None:
        entry = {"name": name, "task": "check the backups", "every": "day", "at": "03:10", "tz": "America/Los_Angeles", "ns": "work", **over}
        if session is not None:
            entry["made_in_session"] = session
        authored.create(**entry)

    def night(self, job="nightly", trace=NIGHT, status="ok", started=None, **over) -> None:
        self.conn.execute("INSERT INTO runs (trace_id, job, status, started_ts, ended_ts, task, ns, tier, adapter) "
                          "VALUES (?, ?, ?, ?, ?, 't', 'work', 'auto', '')",
                          (trace, job, status, started or now_ms() - 7_200_000, (started or now_ms() - 7_200_000) + 60_000))
        self.conn.commit()

    def park_file(self, trace=NIGHT, n=1) -> None:
        for i in range(n):
            pid = f"park-{i:020x}"
            now = now_ms()
            (self.parked / f"{pid}.json").write_text(json.dumps({
                "id": pid, "task": "nightly", "trace_id": trace, "span_id": f"toolu_{i}", "ns": "work", "tool": "mcp__proxmox__start_vm",
                "cwd": "/data", "input_sha256": f"{i:064x}", "rule": "irreversible-needs-approval", "reason": "asks first", "action": "start_vm",
                "preview_mac": "", "input": {}, "sources": [], "read_memory": False, "read_internet": False,
                "ts_ms": now - 3_600_000, "expires_ms": now + 3_600_000 * 60}))

    def children(self, session: str) -> dict:
        got = self.client.get(f"/api/v1/sessions/{session}/children", headers=OWNER)
        assert got.status_code == 200, got.text
        return got.json()

    def rows(self) -> dict:
        return {r["id"]: r for r in self.client.get("/api/v1/sessions?spoken_in=true&overhead=false", headers=OWNER).json()}


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    yield w
    w.conn.close()


@pytest.mark.parametrize("bad", ["../etc", "a b", "x" * 65, "a/b", "über", "id;drop", 7, ["a"], {"a": 1}])
def test_a_session_id_that_is_not_one_is_refused(world, bad):
    with pytest.raises(authored.TaskRefused):
        world.task(session=bad)


def test_a_task_made_in_no_chat_carries_no_link_and_a_blank_one_is_dropped(world):
    world.task("plain")
    world.task("blank", session="   ")
    assert all("made_in_session" not in e for e in authored.read())
    assert "made_in_session" not in authored.about(authored.read()[0]), "the link is for the chat's children, not the task's own page"


def test_the_door_stamps_the_chat_from_the_turn_the_gateway_named_and_the_room_cannot_say_it(world):
    chat = world.chat("Backup retention fix")
    body = {"name": "nightly", "task": "check the backups", "every": "day", "at": "03:10", "tz": "America/Los_Angeles", "ns": "work"}
    said = world.client.post("/api/v1/courier/task", json={**body, "made_in_session": "somebody-elses-chat"}, headers=ROOM)
    assert said.status_code == 400 and "made_in_session" in json.dumps(said.json()), "the room may not choose the chat"
    assert authored.read() == []
    filed = world.client.post("/api/v1/courier/task", json=body, headers=ROOM)
    assert filed.status_code == 201, filed.text
    entry = authored.read()[0]
    assert entry["made_in_session"] == chat
    assert entry["made_in"].startswith("Backup retention fix · "), entry["made_in"]


def test_a_task_filed_by_a_turn_in_no_chat_links_nowhere(world):
    world.turn_trace = "task-leg:some-other-night"          # a task's own occurrence has no conversation
    world.conn.execute("INSERT INTO runs (trace_id, status, started_ts, task, ns, tier, adapter) VALUES ('task-leg:some-other-night', 'running', 1, 't', 'work', 'auto', '')")
    world.conn.commit()
    body = {"name": "nightly", "task": "check the backups", "every": "day", "at": "03:10", "tz": "America/Los_Angeles", "ns": "work"}
    assert world.client.post("/api/v1/courier/task", json=body, headers=ROOM).status_code == 201
    assert "made_in_session" not in authored.read()[0] and not authored.read()[0].get("made_in")
    world.turn_trace = "a-trace-nobody-has-a-row-for"
    assert world.client.post("/api/v1/courier/task", json={**body, "name": "second"}, headers=ROOM).status_code == 201
    assert all("made_in_session" not in e for e in authored.read())


def test_the_nights_of_a_task_show_under_the_chat_that_made_it_and_under_no_other(world):
    chat, other = world.chat("Backup retention fix"), world.chat("Something else", trace="t-other")
    world.task("nightly", session=chat)
    world.task("elsewhere")                                   # made in no chat
    world.night("nightly", "task-leg:a")
    world.night("elsewhere", "task-leg:b")
    mine = world.children(chat)["task_runs"]
    assert [(r["trace_id"], r["task"]) for r in mine] == [("task-leg:a", "nightly")]
    assert world.children(other)["task_runs"] == []
    assert [r["trace_id"] for r in world.rows()[chat]["task_runs"]] == ["task-leg:a"] and world.rows()[other]["task_runs"] == []


def test_only_an_occurrence_of_the_task_counts(world):
    chat = world.chat()
    world.task("nightly", session=chat)
    world.night("nightly", "task-leg:real")
    world.night("nightly", "t-a-chat-turn-that-says-it-is-the-job")          # not named task-leg:
    world.night("nightly-twin", "task-leg:twin")                            # another job's occurrence
    assert [r["trace_id"] for r in world.children(chat)["task_runs"]] == ["task-leg:real"]


def test_a_forged_task_entry_names_a_chat_for_display_only(world):
    """The store is the console's file, but suppose an entry names a chat that did not make it."""
    victim = world.chat("Not mine")
    world.task("forged", session=victim)
    world.night("forged", "task-leg:forged")
    world.park_file("task-leg:forged")
    got = world.children(victim)["task_runs"]
    assert [r["trace_id"] for r in got] == ["task-leg:forged"]
    assert set(got[0]) == {"trace_id", "task", "status", "started", "ended", "cost", "waiting", "parked"}, "nothing a tap could use rides on it"
    assert set(got[0]["parked"]) == {"open", "total"}
    assert world.client.get("/api/v1/sessions/no-such-chat/children", headers=OWNER).status_code == 404


def test_the_cards_waiting_are_the_sentinels_files_and_a_forged_log_cannot_raise_them(world):
    chat = world.chat()
    world.task("nightly", session=chat)
    world.night("nightly", NIGHT)
    for n in range(3):                                       # the agent's own log says it parked three times: no file says so
        world.conn.execute("INSERT INTO events (trace_id, ts, kind, status, outcome) VALUES (?, ?, 'tool_call', 'parked', 'parked')", (NIGHT, now_ms() + n))
    world.conn.commit()
    quiet = world.children(chat)["task_runs"][0]
    assert quiet["parked"] == {"open": 0, "total": 3} and quiet["waiting"] is False, "a log can raise what is past, never what waits"
    world.park_file(NIGHT, n=2)
    loud = world.children(chat)["task_runs"][0]
    assert loud["parked"] == {"open": 2, "total": 3} and loud["waiting"] is True


def test_a_list_row_carries_the_newest_night_while_it_is_going_waiting_or_just_over_and_the_watch_page_the_rest(world):
    chat = world.chat()
    world.task("nightly", session=chat)
    day = 86_400_000
    for n in range(8):
        world.night("nightly", f"task-leg:n{n}", started=now_ms() - (n + 3) * day)
    assert world.rows()[chat]["task_runs"] == [], "nights over a day old are not on the row"
    assert len(world.children(chat)["task_runs"]) == rail_mod.RUNS_PER_TASK
    world.park_file("task-leg:n6")                           # an old night with a card still waiting is never lost
    assert "task-leg:n6" in [r["trace_id"] for r in world.children(chat)["task_runs"]]
    assert [r["trace_id"] for r in world.rows()[chat]["task_runs"]] == ["task-leg:n6"]
    world.night("nightly", "task-leg:fresh", started=now_ms() - 3_600_000)
    assert [r["trace_id"] for r in world.rows()[chat]["task_runs"]] == ["task-leg:n6", "task-leg:fresh"]


def test_a_list_page_keeps_each_chats_nights_apart(world):
    """Two chats on one page, each with a task of its own: the one query that serves the page must not hand a night to the wrong row."""
    first, second = world.chat("First", trace="t-first"), world.chat("Second", trace="t-second")
    world.task("nightly", session=first)
    world.task("weekly", session=second)
    world.night("nightly", "task-leg:one")
    world.night("weekly", "task-leg:two")
    got = rail_mod.task_runs_of(world.conn, [first, second])
    assert {sid: [r["trace_id"] for r in runs] for sid, runs in got.items()} == {first: ["task-leg:one"], second: ["task-leg:two"]}
    assert set(rail_mod.task_runs_of(world.conn, [first])) == {first}, "a chat that was not asked about has no key"
    rows = world.rows()
    assert [r["trace_id"] for r in rows[first]["task_runs"]] == ["task-leg:one"]
    assert [r["trace_id"] for r in rows[second]["task_runs"]] == ["task-leg:two"]


def test_where_this_process_is_the_door_the_task_made_in_a_chat_links_to_it_and_one_made_elsewhere_does_not(world, monkeypatch):
    """The in-process path (a host with no separate agent) reads the chat the way the door reads it, from the turn's own run row."""
    from core.agent import toolbox
    from core import runtime

    monkeypatch.setattr(runtime, "service_role", lambda: "console")
    chat = world.chat("Backup retention fix", trace="t-in-process")
    args = {"name": "nightly", "instructions": "check the backups", "every": "day", "at": "03:10"}
    toolbox.create_task("work", args, conn=world.conn, trace_id="t-in-process")
    toolbox.create_task("work", {**args, "name": "orphan"}, conn=world.conn, trace_id="a-trace-with-no-chat")
    toolbox.create_task("work", {**args, "name": "no_trace"}, conn=world.conn)
    by_name = {e["name"]: e for e in authored.read()}
    assert by_name["nightly"]["made_in_session"] == chat and by_name["nightly"]["made_in"].startswith("Backup retention fix · ")
    assert "made_in_session" not in by_name["orphan"] and "made_in_session" not in by_name["no_trace"]

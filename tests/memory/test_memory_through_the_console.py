"""The room reads the notes and the console writes them."""

from __future__ import annotations

import os
import shutil
import stat

import pytest
from fastapi.testclient import TestClient

from core import runtime
from core.api import create_app
from core.clients import web as web_client
from core.memory import door as door_mod
from core.memory.adapters import folder, index as index_mod
from core.memory.adapters.door import MemoryDoorAdapter
from core.memory.adapters.remote import WritesThroughTheConsole
from core.memory.wiring import door_for
from core.security import gateway_client
from core.security import posture as posture_mod
from core.types import FailedAnswer
from tests.doubles import fresh_db, write_note
from tests.memory.conftest import Seen

CELL_TOKEN = "the-shared-cell-bearer-not-a-real-secret"
DAY = "2026-09-23"


def turn(**fields) -> door_mod.Turn:
    return door_mod.Turn(run="r-1", id="call-1", **fields)


@pytest.fixture
def room(monkeypatch, tmp_path):
    """The memory door as the room builds it, and what it asked of the console: `asked` collects `(call, fields)`, `answers` is what the console answers next."""
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_MEMWRITE_DIR", str(tmp_path / "no-such-trail"))
    monkeypatch.setattr(runtime, "_role", "agent")
    asked: list[tuple[str, dict]] = []
    answers: list = [{"answer": "Kept."}]

    def memory_call(call, fields, **_kw):
        asked.append((call, fields))
        got = answers[0]
        if isinstance(got, Exception):
            raise got
        return got

    monkeypatch.setattr(web_client, "memory_call", memory_call)
    conn = fresh_db(tmp_path / "room.db")
    yield door_for(conn), asked, answers
    conn.close()


def test_the_door_the_room_builds_is_the_wrapped_one_and_a_host_gets_the_plain_one(room, monkeypatch, tmp_path):
    door, _asked, _answers = room
    assert isinstance(door, WritesThroughTheConsole)
    monkeypatch.setattr(runtime, "_role", None)
    assert isinstance(door_for(fresh_db(tmp_path / "host.db")), MemoryDoorAdapter)


def test_a_write_in_the_room_is_asked_of_the_console_with_the_run_left_to_the_capability(room, tmp_path):
    door, asked, _ = room
    assert door.memory_write("The NAS is called wrenlow", "ana", turn=turn(), posture=Seen(memory=True)) == "Kept."
    assert asked == [("memory_write", {"arguments": {"text": "The NAS is called wrenlow", "person": "ana"}, "id": "call-1",
                                       "posture": {"memory": True, "internet": False}})], "no `trace_id`: the run is the capability's"
    assert not (tmp_path / "memory").exists() and not (tmp_path / "no-such-trail").exists(), "the room wrote a file"


@pytest.mark.parametrize("name, args, wire", [
    ("memory_edit_head", ("replace", "old", "new", "MEMORY.md"), {"action": "replace", "old_text": "old", "new_text": "new", "file": "MEMORY.md"}),
    ("delete_note", ("memory/areas/home.md", "stale"), {"path": "memory/areas/home.md", "why": "stale"}),
    ("move_note", ("a.md", "b.md", "areas", "tidy"), {"path": "a.md", "to_path": "b.md", "to_ns": "areas", "why": "tidy"}),
])
def test_each_tool_that_writes_names_its_declared_arguments_on_the_wire(room, name, args, wire):
    door, asked, _ = room
    getattr(door, name)(*args, turn=turn(), posture=None)
    assert asked == [(name, {"arguments": wire, "id": "call-1", "posture": None})]
    assert set(wire) == set(door_mod.TOOLS[name]), "an argument the door declares was left off the wire"


def test_a_change_the_owner_taps_for_carries_the_id_of_the_tap_and_the_others_carry_none(room):
    """The three tools that change a whole note or the head are asked with the card they were resumed under; `memory_write` needs none, and is sent none."""
    door, asked, _ = room
    carded = door_mod.Turn(run="r-1", id="call-1", approval_id="7")
    door.delete_note("a.md", "stale", turn=carded, posture=None)
    door.move_note("a.md", "b.md", turn=carded, posture=None)
    door.memory_edit_head("append", new_text="x", turn=carded, posture=None)
    door.memory_write("x", turn=carded, posture=None)
    assert [(call, fields.get("approval_id")) for call, fields in asked] == [("delete_note", "7"), ("move_note", "7"), ("memory_edit_head", "7"), ("memory_write", None)]
    door.delete_note("a.md", turn=turn(), posture=None)
    assert "approval_id" not in asked[-1][1], "a call with no card says none"


def test_the_loop_hands_the_card_a_resumed_call_runs_under_to_the_door(room, tmp_path):
    """`toolbox.perform` is where a resumed leg runs a memory tool, with the approval it was resumed under; a first leg's call has none."""
    from core.agent import toolbox

    door, asked, _ = room
    conn = fresh_db(tmp_path / "loop.db")
    for approval_id in ("7", None):
        toolbox.perform("delete_note", {"path": "memory/areas/home.md", "why": "stale"}, conn=conn, ns="memory", cwd=tmp_path, trace_id="r-1", span_id="call-1", approval_id=approval_id)
    conn.close()
    assert [fields.get("approval_id") for _call, fields in asked] == ["7", None]


def test_the_rooms_own_open_transaction_is_committed_before_the_console_is_asked_to_write(room, tmp_path, monkeypatch):
    """A write the room left uncommitted would hold the database against the console, whose write is in the same file, until its wait ran out."""
    from core.db import migrate as migrations

    conn = fresh_db(tmp_path / "held.db")
    conn.execute("INSERT INTO settings (scope, scope_id, key, json, source, updated_ms) VALUES ('global', '', 'journey.x', '1', 'cli', 0)")
    assert conn.in_transaction
    state = []
    monkeypatch.setattr(web_client, "memory_call", lambda call, fields, **_kw: state.append(conn.in_transaction) or {"answer": "Kept."})
    WritesThroughTheConsole(door_for(conn), conn).memory_write("x", turn=turn(), posture=None)
    assert state == [False]
    assert migrations.connect(tmp_path / "held.db").execute("SELECT json FROM settings WHERE key = 'journey.x'").fetchone()[0] == "1"


def test_a_refusal_keeps_the_reason_the_console_gave_it(room):
    door, _, answers = room
    answers[0] = {"answer": "Refused: nothing was changed.", "reason": "not_run"}
    said = door.delete_note("a.md", turn=turn(), posture=None)
    assert isinstance(said, FailedAnswer) and said.reason == "not_run" and said == "Refused: nothing was changed."


def test_a_console_that_refuses_or_cannot_be_reached_changes_nothing_and_says_so(room):
    door, _, answers = room
    answers[0] = web_client.WebRefused("the door answered 500 to the memory write", status=500)
    refused = door.memory_write("x", turn=turn(), posture=None)
    assert isinstance(refused, FailedAnswer) and refused.reason == "not_run" and "Nothing was changed" in refused
    answers[0] = web_client.WebUnavailable("the door is not answering")
    gone = door.memory_edit_head("append", new_text="x", turn=turn(), posture=None)
    assert isinstance(gone, FailedAnswer) and gone.reason == "not_run" and "could not be reached" in gone


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes through a read-only mode, so there is nothing to prove")
def test_the_whole_read_side_of_the_room_door_works_on_a_folder_and_a_trail_nothing_can_write(room, tmp_path):
    """The room's mounts: the notes read-only, and no trail anywhere. Every call a turn makes that is not a change must work, and must write nothing there."""
    door, asked, _ = room
    write_note("PERSONA.md", "Answer like a ship's captain.")
    write_note("MEMORY.md", "# Memory\n\n- The owner lives in Avalon — you, chat, 2026-01-01")
    write_note("memory/areas/home.md", "---\ntitle: Home\nquestion: Where is the lease?\nas_of: 2026-02-01\n---\n\n## Claims\n- The lease renews in March — you, chat, 2026-02-01")
    folder.append_claim(fresh_db(tmp_path / "w.db"), DAY, "The NAS is called wrenlow", "you, chat", actor="owner:chat", trace_id="t")
    index_mod.reindex(fresh_db(tmp_path / "room.db"))
    shutil.rmtree(tmp_path / "no-such-trail")           # the set-up above wrote its own trail: the room has none
    root = tmp_path / "memory"
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    modes = {p: stat.S_IMODE(p.stat().st_mode) for p in [root, *root.rglob("*")]}
    for p in [root, *root.rglob("*")]:
        p.chmod(0o555 if p.is_dir() else 0o444)
    try:
        seen = Seen()
        digest = door.digest(door_mod.Turn(run="r-1", words="lease renews", depth=8, persona_bytes=1500), seen)
        assert "Avalon" in digest.head and "ship's captain" in digest.persona
        assert "lease" in door.memory_search("lease", turn=turn(), posture=seen)
        assert "Avalon" in door.memory_read("MEMORY.md", turn=turn(), posture=seen)
        assert door.persona(1500).text and door.has_claims() and door.owner_tz()
        assert isinstance(door.refusal("delete_note", {"path": "memory/areas/home.md"}, turn=turn(), posture=seen), str)
        door.note_identity("memory", "MEMORY.md")
    finally:
        for p, mode in modes.items():
            p.chmod(mode)
    assert {p: p.read_bytes() for p in root.rglob("*") if p.is_file()} == before and not (tmp_path / "no-such-trail").exists()
    assert asked == [], "a read asked the console for a change"


@pytest.fixture
def console(tmp_path, monkeypatch):
    for key, value in {"OPENASSIST_DATA_DIR": tmp_path, "OPENASSIST_DB": tmp_path / "openassist.db", "OPENASSIST_CELL_TOKEN": CELL_TOKEN,
                       "OPENASSIST_API_TOKEN": "the-owners-bearer-not-a-real-secret", "OPENASSIST_BRAINS_DIR": tmp_path / "brains",
                       "OPENASSIST_BRIDGE_TOKEN_FILE": tmp_path / "bridge_token", "OPENASSIST_AUDIT_DIR": tmp_path / "audit",
                       "OPENASSIST_MEMORY_DIR": tmp_path / "memory", "OPENASSIST_MEMWRITE_DIR": tmp_path / "memwrite"}.items():
        monkeypatch.setenv(key, str(value))
    (tmp_path / "audit").mkdir()
    monkeypatch.setattr(runtime, "_role", None)
    monkeypatch.setattr("core.security.turn.check_turn", lambda token, **_kw: (token == CELL_TOKEN, "t-1" if token == CELL_TOKEN else ""))
    monkeypatch.setattr(gateway_client, "read_posture", lambda trace_id, **_kw: posture_mod.Posture(False, False))      # a sentinel that holds nothing against the session
    conn = fresh_db(tmp_path / "openassist.db")
    conn.close()
    return TestClient(create_app(tmp_path / "openassist.db"))


def post(client, body, bearer=CELL_TOKEN):
    return client.post("/api/v1/courier/memory", json=body, headers={"Authorization": f"Bearer {bearer}"})


def test_the_console_writes_the_claim_for_the_run_the_capability_names(console, tmp_path):
    answer = post(console, {"call": "memory_write", "arguments": {"text": "The NAS is called wrenlow"}, "id": "call-9", "posture": {"memory": False, "internet": False}})
    assert answer.status_code == 200, answer.text
    assert answer.json()["reason"] is None and "wrenlow" in answer.json()["answer"]
    day = next((tmp_path / "memory" / "memory").glob("*.md"))
    assert "The NAS is called wrenlow" in day.read_text()
    assert list((tmp_path / "memwrite").glob("memwrite-*.jsonl")), "the console keeps the trail"
    from core.db import migrate as migrations

    conn = migrations.connect(tmp_path / "openassist.db")
    try:
        row = conn.execute("SELECT run, kind FROM memory_access WHERE kind = 'write'").fetchone()
        wrote = conn.execute("SELECT trace_id FROM memory_writes").fetchone()
    finally:
        conn.close()
    assert row is not None and row["run"] == "t-1", "the access row names the capability's run"
    assert wrote is None or wrote["trace_id"] == "t-1"


def test_the_run_posture_and_call_id_come_as_the_door_takes_them(console, monkeypatch):
    """The run is the capability's whatever the body says; a posture left off, or one that is not a plain yes or no, is read as tainted (both flags). The door gets the room's word joined with the sentinel's, which is clean here."""
    seen: list[dict] = []

    class Spy:
        def memory_write(self, text, person=None, *, turn, posture):
            seen.append({"run": turn.run, "id": turn.id, "posture": posture})
            return "ok"

    monkeypatch.setattr("core.memory.wiring.door_for", lambda *_a, **_k: Spy())
    tainted = posture_mod.Posture(True, True)
    for posture, want in ((None, tainted), ({"memory": False, "internet": False}, posture_mod.Posture(False, False)),
                          ({"memory": "no", "internet": False}, posture_mod.Posture(True, False)), ("clean", tainted)):
        assert post(console, {"call": "memory_write", "arguments": {"text": "x"}, "id": "c" * 300, "posture": posture}).status_code == 200
        assert seen[-1] == {"run": "t-1", "id": "c" * 200, "posture": want}


def test_the_console_takes_only_what_it_names_and_refuses_the_rest(console, tmp_path):
    named = {"call": "memory_write", "arguments": {"text": "x"}}
    assert post(console, {**named, "trace_id": "someone-elses"}).status_code == 400, "the run is not the body's to name"
    assert post(console, {"call": "memory_read", "arguments": {"path": "MEMORY.md"}}).status_code == 400, "a read is not a change"
    assert post(console, {"call": "curate", "arguments": {}}).status_code == 400
    assert post(console, {"call": "memory_write", "arguments": {"text": "x", "path": "../../etc/x"}}).status_code == 422, "an argument the tool does not declare"
    assert post(console, {"call": "memory_write", "arguments": "x"}).status_code == 422
    assert post(console, {"call": "offer", "arguments": {"ns": "memory", "outputs": [], "facts": []}}).status_code == 400, "the compaction handoff is gone"
    assert post(console, {}).status_code == 400
    assert not (tmp_path / "memory").exists(), "a refused call wrote a note"


def test_the_memory_route_takes_a_turn_capability_and_no_other_bearer(console):
    body = {"call": "memory_write", "arguments": {"text": "x"}}
    assert console.post("/api/v1/courier/memory", json=body).status_code == 401
    assert post(console, body, bearer="the-owners-bearer-not-a-real-secret").status_code == 401
    assert post(console, body, bearer="an-ended-capability").status_code == 401


def test_a_note_cannot_be_written_in_the_room_even_by_the_door_it_holds(room, tmp_path):
    """The room's door has no write of its own: its inner door is the plain one, but the four changes are not delegated to it."""
    door, _asked, _ = room
    for name in ("memory_write", "memory_edit_head", "delete_note", "move_note"):
        assert name in vars(WritesThroughTheConsole), f"{name} falls through to the plain door, which would write the folder"

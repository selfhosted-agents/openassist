"""The memory door: the digest's three parts, the six tools, and the row each call leaves."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from types import SimpleNamespace

import pytest

from core.agent import parallel as loopreads
from core.agent import toolbox
from core.agent.context import persona as persona_mod
from core.db import migrate as migrations
from core.db.events import SqliteEventSink
from core.memory import door as door_mod
from core.memory.adapters import folder
from core.memory.adapters import index as index_mod
from core.memory.adapters.inprocess import InProcessMemoryService
from core.memory.adapters import looptools as memory_tools
from core.memory.app import retrieval
from core.memory.door import Turn
from core.memory.ownerlog import AccessLog
from core.memory.wiring import door_for
from core.runs import record as looprecord
from core.types import Caps, Context, Task
from tests.doubles import set_cap, write_note
from tests.memory import test_memory as existing
from tests.memory.conftest import Seen
from tests.memory.test_memory import mem  # noqa: F401  (the fixture those tests run on)

DAY = "2026-09-23"
RUN = "run-1"
LEASE = "The lease renews on the first of March; notice is due sixty days before"


def _rows(conn, **where) -> list[sqlite3.Row]:
    clause = " AND ".join(f"{k} = ?" for k in where) or "1"
    conn.row_factory = sqlite3.Row
    return conn.execute(f"SELECT * FROM memory_access WHERE {clause} ORDER BY id",
                        tuple(where.values())).fetchall()


@pytest.fixture
def home(mem):                                                            # noqa: F811
    """A folder with a persona, a head, an area note whose question the lease words match, and a day note."""
    write_note("PERSONA.md", "Answer like a ship's captain.")
    write_note("MEMORY.md", "# Memory\n\n- The owner lives in Avalon — you, chat, 2026-01-01")
    write_note("memory/areas/home.md",
               "---\ntitle: Home\nquestion: What is currently true about the lease renewal "
               f"window?\nas_of: 2026-02-01\n---\n\n## Claims\n- {LEASE} — you, chat, 2026-02-01")
    folder.append_claim(mem, DAY, "The NAS is called wrenlow", "you, chat", actor="owner:chat",
                        trace_id="t")
    index_mod.reindex(mem)
    return mem


def turn(**fields) -> Turn:
    return Turn(run=RUN, **fields)


def test_the_digest_is_the_block_a_turn_was_always_given_in_its_three_parts(home):
    ask = turn(words="lease renewal window", depth=8, persona_bytes=1500)
    digest = door_for(home).digest(ask, None)

    block, used = retrieval.memory_block(home, ask.words, limit=8)
    assert digest.block == block and list(digest.used) == used
    assert digest.persona == persona_mod.persona_note()
    assert LEASE in digest.hits and LEASE not in digest.head
    assert "Avalon" in digest.head and "Avalon" not in digest.hits


def test_the_head_is_the_same_bytes_whatever_the_words_and_the_hits_are_not(home):
    door = door_for(home)
    lease = door.digest(turn(words="lease renewal window", depth=8), None)
    nas = door.digest(turn(words="wrenlow", depth=8), None)

    assert lease.head == nas.head and lease.hits != nas.hits and "wrenlow" in nas.hits


def test_the_suffix_is_the_hits_under_their_data_banner_and_nothing_when_none_matched(home):
    door = door_for(home)
    lease = door.digest(turn(words="lease renewal window", depth=8), None)
    quiet = door.digest(turn(depth=8), None)

    assert lease.suffix == f"{retrieval.RETRIEVED_HEADING}\n\n{retrieval.UNTRUSTED_BANNER}\n\n{lease.hits}"
    assert LEASE in lease.suffix and "Avalon" not in lease.suffix
    assert quiet.suffix == ""


def test_no_words_is_no_hits_and_a_switched_off_memory_is_the_persona_alone(home):
    door = door_for(home)
    quiet = door.digest(turn(depth=8, persona_bytes=1500), None)
    off = door.digest(turn(words="lease", depth=8, persona_bytes=1500, memory=False), None)

    assert quiet.hits == "" and "Avalon" in quiet.head and quiet.persona
    assert (off.head, off.hits, off.used) == ("", "", ()) and off.persona == quiet.persona


def test_the_digest_bytes_are_taken_from_the_hits_and_never_from_the_persona_or_the_head(
        home, monkeypatch):
    for i in range(6):
        folder.append_claim(home, DAY, f"Budget probe {i} " + "x" * 200, "you, chat",
                            actor="owner:chat", trace_id=f"b{i}")
    ask = turn(words="Budget probe", depth=8, persona_bytes=1500)
    whole = door_for(home).digest(ask, None)
    ceiling = len((whole.persona + whole.head).encode()) + 600
    set_cap(monkeypatch, "digest_bytes", ceiling)
    cut = door_for(home).digest(ask, None)

    assert (cut.persona, cut.head) == (whole.persona, whole.head)
    kept = [u for u in cut.used if u["reason"] == "hit"]
    assert 0 < len(kept) < len([u for u in whole.used if u["reason"] == "hit"])
    assert len((cut.persona + cut.block).encode()) <= ceiling
    set_cap(monkeypatch, "digest_bytes", 1)
    nothing = door_for(home).digest(ask, None)
    assert nothing.hits == "" and nothing.head == whole.head


def test_the_hits_are_cut_once_from_the_ranked_list_to_what_the_old_loop_kept(home, monkeypatch):
    for i in range(6):
        folder.append_claim(home, DAY, f"Budget probe {i} " + "x" * 200, "you, chat",
                            actor="owner:chat", trace_id=f"b{i}", lineage="own")
    ask = turn(words="Budget probe", depth=8, persona_bytes=1500)
    whole = door_for(home).digest(ask, None)
    ceiling = len((whole.persona + whole.head).encode()) + 600
    set_cap(monkeypatch, "digest_bytes", ceiling)

    # What retrying the whole retrieval with one hit fewer until it fits keeps.
    for limit in range(8, -1, -1):
        head, hits, used, _hinted = retrieval.memory_parts(home, ask.words, hits=limit > 0, limit=limit)
        if len((whole.persona + head + hits).encode()) <= ceiling:
            break
    searches = []
    real = retrieval.search
    monkeypatch.setattr(retrieval, "search", lambda *a, **k: searches.append(k) or real(*a, **k))
    cut = door_for(home).digest(ask, None)

    assert 0 < limit < 6 and (cut.head, cut.hits, list(cut.used)) == (head, hits, used)
    assert len(searches) == 1, "one search, whatever the number of hits the budget drops"


def test_an_index_that_cannot_be_read_is_an_empty_digest_beside_the_persona(home, monkeypatch):
    def broken(*_a, **_k):
        raise sqlite3.OperationalError("no such table: claims")

    monkeypatch.setattr(retrieval, "memory_parts", broken)
    digest = door_for(home).digest(turn(words="lease", depth=8, persona_bytes=1500), None)

    assert (digest.head, digest.hits, digest.used) == ("", "", ())
    assert digest.persona == "Answer like a ship's captain."


@pytest.mark.parametrize("posture, text", [
    (None, ""), (Seen(), "clean"), (Seen(memory=True), "memory"),
    (Seen(internet=True), "internet"), (Seen(memory=True, internet=True), "memory+internet")])
def test_each_call_leaves_one_row_with_the_posture_it_was_given(home, posture, text):
    """A head edit is the owner's own: a session that has read the internet, or none the sentinel measured."""
    write_note("memory/people/ada.md", "# Ada\n- Ada runs the pilot — you, chat, 2026-09-21\n")
    write_note("memory/people/bob.md", "# Bob\n- Bob keeps the books — you, chat, 2026-09-21\n")
    door = door_for(home)
    door.digest(turn(words="lease", depth=8), posture)
    door.memory_read("MEMORY.md", turn=turn(id="c1"), posture=posture)
    door.memory_search("wrenlow", turn=turn(id="c2"), posture=posture)
    door.memory_write("The ferry leaves at nine", turn=turn(id="c3"), posture=posture)
    door.memory_edit_head("append", None, "The owner has a cat", turn=turn(id="c4"),
                          posture=posture)
    door.delete_note("memory/people/ada.md", "duplicate", turn=turn(id="c5"), posture=posture)
    door.move_note("memory/people/bob.md", "memory/people/robert.md", turn=turn(id="c6"),
                   posture=posture)

    rows = _rows(home, run=RUN)
    assert [(r["tool"], r["kind"], r["turn"], r["posture"]) for r in rows] == [
        ("digest", "digest", "", text), ("memory_read", "read", "c1", text),
        ("memory_search", "search", "c2", text), ("memory_write", "write", "c3", text),
        ("memory_edit_head", "refused" if "internet" in text or not text else "write", "c4", text),
        ("delete_note", "write", "c5", text), ("move_note", "write", "c6", text)]


def test_the_door_writes_the_log_and_the_owners_service_reads_it(home):
    """`AccessLog` is the owner's seam (`InProcessMemoryService`): the loop's door reads no row."""
    door = door_for(home)
    door.memory_read("MEMORY.md", turn=turn(id="c1"), posture=Seen(internet=True))
    door.memory_search("wrenlow", turn=turn(id="c2"), posture=Seen())

    owner = InProcessMemoryService(home)
    assert isinstance(owner, AccessLog)
    assert not hasattr(door, "access_log") and not hasattr(door_mod.MemoryDoor, "access_log")
    assert [(r.call, r.tool, r.kind, r.posture) for r in owner.access_log(run=RUN)] == [
        ("c2", "memory_search", "search", "clean"), ("c1", "memory_read", "read", "internet")]
    assert [r.call for r in owner.access_log(tool="memory_read")] == ["c1"]


def test_the_head_edit_the_delete_and_the_move_name_the_note_they_changed(home):
    write_note("memory/people/ada.md", "# Ada\n- Ada runs the pilot — you, chat, 2026-09-21\n")
    write_note("memory/people/bob.md", "# Bob\n- Bob keeps the books — you, chat, 2026-09-21\n")
    door, clean = door_for(home), Seen()
    door.memory_edit_head("append", None, "The owner has a cat", turn=turn(), posture=clean)
    door.memory_edit_head("remove", "Answer like a ship's captain.", None, "PERSONA.md",
                          turn=turn(), posture=clean)
    door.delete_note("memory/people/ada.md", turn=turn(), posture=clean)
    door.move_note("memory/people/bob.md", "memory/people/robert.md", turn=turn(), posture=clean)

    head, persona, deleted, moved = _rows(home, kind="write")
    assert (head["path"], head["namespace"]) == ("MEMORY.md", "head")
    assert (persona["path"], persona["namespace"]) == ("PERSONA.md", "persona")
    assert (deleted["path"], deleted["namespace"]) == ("memory/people/ada.md", "people")
    assert (moved["path"], moved["namespace"]) == ("memory/people/bob.md", "people")
    assert all(r["bytes"] > 0 and r["text_hash"] for r in (head, deleted, moved))


def test_a_head_edit_is_labelled_by_the_run_it_was_made_in(home):
    unknown = door_for(home).memory_edit_head("append", None, "The owner has a cat", turn=turn(),
                                              posture=Seen())
    known = door_for(home, lambda tool, output: False).memory_edit_head(
        "append", None, "The owner has a dog", turn=turn(), posture=Seen())

    assert "[tainted-derived]" in unknown, "a door told nothing of the run labels it doubtful"
    assert "[tainted-derived]" not in known and "[own]" in known


def test_a_search_and_a_digest_name_the_notes_they_handed_over(home):
    door = door_for(home)
    door.digest(turn(words="lease renewal window", depth=8), None)
    door.memory_search("lease", turn=turn(id="c2"), posture=None)
    door.memory_search("nothing matches this at all", turn=turn(id="c3"), posture=None)

    digest, found, none = _rows(home)
    assert json.loads(digest["paths"]) == ["INDEX.md", "MEMORY.md", "memory/areas/home.md"]
    assert json.loads(found["paths"]) == ["memory/areas/home.md"]
    assert none["paths"] == ""


def test_a_read_names_the_file_and_the_namespace_it_opened(home):
    door_for(home).memory_read("./MEMORY.md", turn=turn(), posture=None)
    door_for(home).memory_read(f"memory/{DAY}.md", 2, 1, turn=turn(), posture=None)

    head, day = _rows(home, kind="read")
    assert (head["path"], head["namespace"], head["line"]) == ("./MEMORY.md", "head", 0)
    assert (day["path"], day["namespace"], day["line"]) == (f"memory/{DAY}.md", "days", 2)
    assert head["bytes"] > 0 and head["text_hash"]


def test_a_write_row_carries_the_claim_it_kept(home):
    text = "The ferry leaves at nine"
    answer = door_for(home).memory_write(text, turn=turn(id="c3"), posture=None)

    [row] = _rows(home, kind="write")
    claim_id = home.execute("SELECT claim_id FROM claims WHERE text = ?", (text,)).fetchone()[0]
    assert answer.startswith(f"Kept in {row['path']}, line {row['line']}:")
    assert (row["namespace"], row["claim_id"]) == ("days", claim_id) and claim_id
    assert row["text_hash"] == hashlib.sha256(text.encode()).hexdigest()[:16]


def test_a_row_keeps_a_hash_and_never_the_text(home):
    secret_ish = "The ferry leaves at nine"
    door_for(home).memory_write(secret_ish, turn=turn(), posture=None)
    door_for(home).memory_search("ferry", turn=turn(), posture=None)

    for row in _rows(home):
        assert secret_ish not in "|".join(str(v) for v in tuple(row))


def test_a_refused_claim_is_logged_without_a_hash_of_it(home):
    door_for(home).memory_write("the API key is sk-abc123def456ghi789", turn=turn(), posture=None)

    [row] = _rows(home, kind="write")
    assert (row["text_hash"], row["claim_id"], row["bytes"]) == ("", "", 0)


def test_a_call_that_fails_still_leaves_its_row_and_handed_over_nothing(home):
    answer = door_for(home).memory_read("../x.md", turn=turn(), posture=None)

    [row] = _rows(home)
    assert answer.startswith("Denied") and (row["kind"], row["bytes"]) == ("read", 0)


def test_a_call_with_no_run_is_nobodys_access_and_leaves_no_row(home):
    door = door_for(home)
    door.digest(Turn(run="", persona_bytes=1500), None)
    door.memory_search("wrenlow", turn=Turn(run=""), posture=None)

    assert _rows(home) == []


def test_a_row_that_cannot_be_written_does_not_fail_the_call(home):
    home.execute("DROP TABLE memory_access")
    assert "wrenlow" in door_for(home).memory_search("wrenlow", turn=turn(), posture=None)


def test_a_write_is_labelled_by_the_run_it_was_made_in(home):
    unknown = door_for(home).memory_write("One claim", turn=turn(), posture=Seen())
    known = door_for(home, lambda tool, output: False).memory_write(
        "Another claim", turn=turn(), posture=Seen())

    assert "[tainted-derived]" in unknown, "a door told nothing of the run labels it doubtful"
    assert "[tainted-derived]" not in known and "[own]" in known


def test_the_toolbox_reaches_every_memory_tool_through_the_door(home, tmp_path):
    write_note("memory/people/ada.md", "# Ada\n- Ada runs the pilot — you, chat, 2026-09-21\n")
    write_note("memory/people/bob.md", "# Bob\n- Bob keeps the books — you, chat, 2026-09-21\n")

    def call(name, **arguments):
        return toolbox.perform(name, arguments, conn=home, ns="work", cwd=tmp_path,
                               trace_id=RUN, span_id=f"call-{name}")

    assert "wrenlow" in call("memory_search", query="wrenlow").text
    assert "Avalon" in call("memory_read", path="MEMORY.md").text
    assert call("memory_write", text="The ferry leaves at nine").text.startswith("Kept in")
    # No posture was passed (the sentinel's answer had none): the door reads the turn as tainted.
    assert call("memory_edit_head", action="append", new_text="The owner has a cat").reason == "not_run"
    assert not call("delete_note", path="memory/people/ada.md", why="duplicate").reason
    assert not call("move_note", path="memory/people/bob.md",
                    to_path="memory/people/robert.md").reason
    call("get_settings")

    assert [(r["tool"], r["turn"]) for r in _rows(home)] == [
        (name, f"call-{name}") for name in
        ("memory_search", "memory_read", "memory_write", "memory_edit_head", "delete_note",
         "move_note")]


def test_a_tool_that_failed_still_leaves_its_row(home, tmp_path):
    answered = toolbox.perform("memory_edit_head", {"action": "bogus"}, conn=home, ns="work",
                               cwd=tmp_path, trace_id=RUN, span_id="c1")

    [row] = _rows(home)
    assert answered.reason and (row["tool"], row["turn"], row["bytes"]) == (
        "memory_edit_head", "c1", 0)


def test_a_note_or_line_that_is_not_there_is_recorded_as_a_failure_and_never_raises(home,
                                                                                   tmp_path):
    """A path to delete that does not exist."""
    write_note("MEMORY.md", "# Memory\n- The ferry leaves at nine — you, chat, 2026-01-01\n"
                            "- The ferry leaves at nine — you, chat, 2026-01-02\n"
                            "- The owner lives in Avalon — you, chat, 2026-01-01\n")
    sink = SqliteEventSink(home)
    sink.start_run("t-miss", "tidy", "work", "cheap", "provider:custom", Caps(), 1)
    task, ctx = Task(prompt="tidy", ns="work"), Context(trace_id="t-miss")
    calls = (("c-gone", "delete_note", {"path": "memory/people/nobody.md"}),
             ("c-nowhere", "memory_edit_head", {"action": "remove", "old_text": "The dog"}),
             ("c-twice", "memory_edit_head",
              {"action": "remove", "old_text": "The ferry leaves at nine"}),
             ("c-once", "memory_edit_head",
              {"action": "remove", "old_text": "The owner lives in Avalon"}))

    for cid, name, arguments in calls:
        result = toolbox.perform(name, arguments, conn=home, ns="work", cwd=tmp_path,
                                 trace_id="t-miss", span_id=cid, posture=Seen())
        sink.emit(looprecord.tool_event(
            SimpleNamespace(name=name, arguments=arguments, id=cid), task, ctx, "turn",
            time.monotonic(), allowed=1, provider="ollama", model="m", tier="cheap",
            **looprecord.recorded(result)))

    kept = {span: (status, reason) for span, status, reason in home.execute(
        "SELECT e.span_id, e.status, o.reason FROM events e JOIN tool_outputs o "
        "USING (trace_id, span_id) WHERE e.trace_id = 't-miss' AND e.kind = 'tool_call'")}
    assert kept == {"c-gone": ("error", "not_found"), "c-nowhere": ("error", "not_found"),
                    "c-twice": ("error", "ambiguous"), "c-once": ("ok", None)}


def test_reads_run_together_in_one_response_each_log_their_own_call_id(home, monkeypatch):
    path = home.execute("PRAGMA database_list").fetchone()[2]
    real = migrations.connect
    monkeypatch.setattr(migrations, "connect", lambda *a, **k: real(path))
    home.commit()
    calls = [SimpleNamespace(name="memory_search", arguments={"query": "wrenlow"}, id="call-a"),
             SimpleNamespace(name="memory_read", arguments={"path": "MEMORY.md"}, id="call-b")]

    done = loopreads.run_together(
        calls, SimpleNamespace(ns="work"), SimpleNamespace(trace_id=RUN), "/tmp", wall=30.0,
        client=None, model=None, conversation="")

    assert set(done) == {"call-a", "call-b"}
    assert sorted((r["kind"], r["turn"]) for r in _rows(home, run=RUN)) == [
        ("read", "call-b"), ("search", "call-a")]


def test_the_door_is_the_declared_protocol():
    """The door answers every tool the memory layer declares, with the arguments it declares."""
    declared = {s["function"]["name"]: list(s["function"]["parameters"]["properties"])
                for s in memory_tools.SPECS}
    assert {name: list(args) for name, args in door_mod.TOOLS.items()} == declared
    assert door_for().tool_specs() == memory_tools.SPECS


@pytest.fixture
def through_the_door(monkeypatch):
    """`looptools.handle` for the tools answered by the door, so the tests written against `handle` run against it."""
    real, inside = memory_tools.handle, []

    def handle(name, args, **kwargs):
        if inside or name not in door_mod.TOOLS:
            return real(name, args, **kwargs)
        inside.append(name)
        try:
            args, door = args or {}, door_for(kwargs["conn"])
            return getattr(door, name)(*(args.get(a) for a in door_mod.TOOLS[name]),
                                       turn=Turn(run=kwargs.get("trace_id", "")), posture=None)
        finally:
            inside.pop()

    monkeypatch.setattr(memory_tools, "handle", handle)


REUSED = [
    existing.test_memory_write_puts_a_dated_claim_in_todays_note_and_never_in_memory_md,
    existing.test_memory_write_refuses_a_claim_shaped_like_a_secret,
    existing.test_memory_write_accepts_a_claim_naming_an_ordinary_path,
    existing.test_memory_read_and_search_answer_from_the_folder,
    existing.test_memory_search_names_the_line_not_the_files_opening_bytes,
    existing.test_memory_search_notes_scope_is_fenced_and_bannered,
    existing.test_memory_search_notes_holds_the_whole_reply_to_the_budget,
    existing.test_a_searched_note_cannot_close_the_fence_it_is_inside,
    existing.test_memory_search_never_returns_a_struck_claim,
]


@pytest.mark.parametrize("original", REUSED, ids=lambda test: test.__name__)
def test_the_tools_still_answer_what_the_looptools_tests_say(original, mem,  # noqa: F811
                                                                   through_the_door):
    original(mem)

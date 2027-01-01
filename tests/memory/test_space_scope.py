"""A space is a lens over one memory (`app/spacescope.py`)."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

import pytest

from core.db import migrate as migrations
from core.memory.adapters import folder
from core.memory.adapters import index as index_mod
from core.memory.app import spacescope
from core.memory.domain import claimid
from core.memory.app import areas
from core.memory.door import Turn
from core.memory.wiring import door_for
from core.sessions import store as sessions_mod
from core.spaces.adapters.layouts import SqliteLayouts
from core.spaces.adapters.store import SqliteSpaces
from core.spaces.domain.manifest import parse
from core.spaces.ports import Layout
from tests.doubles import parent_run, write_note
from tests.security.attacks import attack
from tests.memory.test_memory import mem  # noqa: F401  (the fixture those tests run on)

HOMELAB = {"name": "homelab", "title": "Homelab", "icon": "server", "memory": {"area": "homelab"}}
WORK = {"name": "work", "title": "Work", "icon": "briefcase", "memory": {"area": "work"}}
NAS = "The nas01 backup runs at 02:40 and keeps seven nightly copies"
PRINTER = "The office printer lives on the second floor"
PINNED = "The owner prefers short answers in plain words"


@dataclass(frozen=True)
class Seen:
    memory: bool = False
    internet: bool = False


@pytest.fixture
def home(mem, tmp_path):                                                      # noqa: F811
    """A migrated database file under `mem` is not reachable by path, so the spaces are kept through connections to this one's file."""
    path = tmp_path / "m.db"
    connect = lambda: migrations.connect(path)                                # noqa: E731
    store = SqliteSpaces(connect)
    store.save(parse(HOMELAB), "checked:homelab")
    store.save(parse(WORK), "checked:work")
    SqliteLayouts(connect).keep("homelab", Layout(sealed=True))
    write_note("MEMORY.md", f"# Memory\n\n- {PINNED} — you, chat, 2026-01-01")
    write_note("memory/areas/homelab.md", f"## Claims\n- {NAS} — you, chat, 2026-02-01")
    write_note("memory/areas/work.md", f"## Claims\n- {PRINTER} — you, chat, 2026-02-02")
    index_mod.reindex(mem)
    return mem, connect


def chat_in(conn, space: str | None) -> str:
    """A run of a conversation the owner filed under `space` through the console (`rail.set_space`, which writes the console's record too)."""
    from core.sessions import rail as rail_mod

    session = sessions_mod.create(conn, title="t").id
    if space:
        assert rail_mod.set_space(conn, session, space)
    return parent_run(conn, session)


def digest(conn, trace: str, words: str) -> str:
    return door_for(conn).digest(Turn(run=trace, words=words, depth=8), Seen()).block


def test_a_sealed_area_is_read_by_a_turn_in_that_space_and_by_no_other(home):
    conn, _ = home
    in_homelab, in_work, nowhere = chat_in(conn, "homelab"), chat_in(conn, "work"), chat_in(conn, None)
    assert "nas01" in digest(conn, in_homelab, "nas01 backup")
    assert "nas01" not in digest(conn, in_work, "nas01 backup")
    assert "nas01" not in digest(conn, nowhere, "nas01 backup")
    assert "printer" in digest(conn, in_work, "office printer")


def test_the_head_is_read_in_every_space_and_out_of_all_of_them(home):
    conn, _ = home
    for space in ("homelab", "work", None):
        assert PINNED in digest(conn, chat_in(conn, space), "anything at all")


def test_an_area_is_open_to_every_turn_until_the_owner_seals_it(home):
    conn, connect = home
    SqliteLayouts(connect).keep("homelab", Layout(sealed=False))
    for space in ("homelab", "work", None):
        assert "nas01" in digest(conn, chat_in(conn, space), "nas01 backup"), "a turn in no space finds a space's area"
    assert "printer" in digest(conn, chat_in(conn, "homelab"), "office printer"), "and a turn in homelab finds work's"
    SqliteLayouts(connect).keep("work", Layout(sealed=True))
    assert "printer" not in digest(conn, chat_in(conn, "homelab"), "office printer")
    assert "printer" in digest(conn, chat_in(conn, "work"), "office printer")


def test_the_lens_is_the_area_of_the_space_the_chat_is_filed_under_and_none_for_a_chat_in_no_space(home):
    conn, _ = home
    assert spacescope.boosted_area(conn, chat_in(conn, "homelab")) == "homelab"
    assert spacescope.boosted_area(conn, chat_in(conn, "work")) == "work"
    assert spacescope.boosted_area(conn, chat_in(conn, None)) is None and spacescope.boosted_area(conn, "") is None
    with conn:
        conn.execute("UPDATE spaces SET manifest = '{}' WHERE name = 'work'")
    assert spacescope.boosted_area(conn, chat_in(conn, "work")) is None, "no lens is better than a guessed one"


def test_the_head_and_the_prefix_are_the_same_bytes_in_every_space_whatever_the_lens(home):
    conn, connect = home
    SqliteLayouts(connect).keep("homelab", Layout(sealed=False))
    heads = {space: door_for(conn).digest(Turn(run=chat_in(conn, space), words="nas01 backup", depth=8), Seen()).head for space in ("homelab", "work", None)}
    assert len(set(heads.values())) == 1 and PINNED in heads["work"]


def test_the_search_tool_and_the_read_tool_keep_a_sealed_area_shut(home):
    conn, _ = home
    door = door_for(conn)
    elsewhere = Turn(run=chat_in(conn, "work"), id="c1")
    here = Turn(run=chat_in(conn, "homelab"), id="c2")
    assert "nightly" not in door.memory_search("nas01 backup", turn=elsewhere, posture=Seen())
    assert "nightly" in door.memory_search("nas01 backup", turn=here, posture=Seen())
    refused = door.memory_read("memory/areas/homelab.md", turn=elsewhere, posture=Seen())
    assert str(refused).startswith("Refused") and "nightly" not in str(refused)
    assert "nightly" in door.memory_read("memory/areas/homelab.md", turn=here, posture=Seen())
    assert "nightly" in door.memory_read("memory/areas/./homelab.md", turn=here, posture=Seen())
    assert str(door.memory_read("memory/areas/./homelab.md", turn=elsewhere, posture=Seen())).startswith("Refused")


def test_a_forget_strikes_a_sealed_line_the_index_never_saw_and_never_quotes_it_to_the_turn(home):
    from core import chat as chat_mod

    conn, _ = home
    write_note("memory/areas/homelab.md", f"## Claims\n- {NAS} — you, chat, 2026-02-01\n- The attic key is under the blue pot — [own] you, chat, 2026-02-01")
    said = chat_mod._do_what_was_asked(conn, "Forget the attic key", trace_id="t1")
    assert "superseded 1 claim" in said and "blue pot" not in said


def test_a_sealed_area_cannot_be_moved_or_deleted_either_and_is_refused_before_any_card(home):
    """A read of another space's area note was refused, but a move to `notes/`."""
    conn, _ = home
    door = door_for(conn)
    elsewhere = Turn(run=chat_in(conn, "work"), id="c1")
    here = Turn(run=chat_in(conn, "homelab"), id="c2")
    shut = "memory/areas/homelab.md is the memory area of a space this conversation is not in"

    for name, arguments in {
        "move_note": {"path": "memory/areas/homelab.md", "to_path": "notes/nas.md"},
        "delete_note": {"path": "memory/areas/./homelab.md"},
    }.items():
        said = door.refusal(name, arguments, turn=elsewhere, posture=Seen())
        assert shut in said and "Nothing was changed" in said, (name, said)
        assert shut not in door.refusal(name, arguments, turn=here, posture=Seen()), "the space's own conversation is not refused by this wall"
    into = door.refusal("move_note", {"path": "notes/x.md", "to_path": "memory/areas/homelab.md"}, turn=elsewhere, posture=Seen())
    assert shut in into, "a move onto another space's area note is refused too"
    assert shut in str(door.move_note("memory/areas/homelab.md", "notes/nas.md", turn=elsewhere, posture=Seen()))
    assert shut in str(door.delete_note("memory/areas/homelab.md", turn=elsewhere, posture=Seen()))
    assert "nightly" in door.memory_read("memory/areas/homelab.md", turn=here, posture=Seen()), "nothing moved or went"


def test_a_database_that_cannot_say_which_area_is_sealed_changes_no_area_either(home, monkeypatch):
    conn, _ = home
    turn = Turn(run=chat_in(conn, "homelab"), id="c1")

    def broken(_conn, _trace):
        raise spacescope.ScopeUnreadable("the manifest of the space homelab does not name its memory area")

    monkeypatch.setattr(spacescope, "sealed_from", broken)
    said = door_for(conn).refusal("move_note", {"path": "memory/areas/homelab.md", "to_path": "notes/nas.md"}, turn=turn, posture=Seen())
    assert said.startswith("Refused") and "no area is changed" in said


def test_a_sealed_area_cannot_use_up_the_hits_that_the_open_notes_would_have_had(home):
    conn, _ = home
    write_note("memory/areas/homelab.md", "## Claims\n" + "".join(f"- nas01 backup copy {i} — you, chat, 2026-02-03\n" for i in range(30)))
    write_note("memory/2026-02-04.md", "# 2026-02-04\n- The nas01 backup was checked on Tuesday — you, chat, 2026-02-04\n")
    index_mod.reindex(conn)
    found = door_for(conn).memory_search("nas01 backup", limit=3, turn=Turn(run=chat_in(conn, None), id="c1"), posture=Seen())
    assert "checked on Tuesday" in found and "copy 1" not in found


def test_a_database_that_cannot_say_which_area_is_sealed_reads_no_area(home, monkeypatch):
    conn, _ = home
    trace = chat_in(conn, "homelab")

    def broken(_conn, _trace):
        raise spacescope.ScopeUnreadable("the manifest of the space homelab does not name its memory area")

    monkeypatch.setattr(spacescope, "sealed_from", broken)
    assert digest(conn, trace, "nas01 backup") == ""
    turn = Turn(run=trace, id="c1")
    assert str(door_for(conn).memory_search("nas01 backup", turn=turn, posture=Seen())).startswith("Refused")
    assert str(door_for(conn).memory_read("memory/areas/homelab.md", turn=turn, posture=Seen())).startswith("Refused")


def test_a_manifest_that_does_not_name_its_area_is_unreadable_for_a_seal_and_never_a_guess(home):
    conn, _ = home
    with conn:
        conn.execute("UPDATE spaces SET manifest = '{}' WHERE name = 'work'")
    with pytest.raises(spacescope.ScopeUnreadable):
        spacescope.sealed_from(conn, "")
    assert isinstance(spacescope.ScopeUnreadable("x"), sqlite3.Error)


def test_a_space_s_area_is_on_the_list_a_claim_may_be_filed_under_for_as_long_as_the_space_is_installed(home):
    conn, connect = home
    assert "homelab" in areas.slugs(conn) and "homelab" not in areas.slugs()
    assert areas.slug_of("Homelab", conn) == "homelab" and areas.slug_of("homelab") == ""
    assert areas.slugs(conn).count("work") == 1, "an area the config already names is not listed twice"
    SqliteSpaces(connect).remove("homelab")
    assert "homelab" in areas.slugs(conn), "the space was sealed, its removal kept the seal, and a sealed area is on the list for as long as it is sealed"
    spacescope.seal_area(conn, "homelab", False)
    assert "homelab" not in areas.slugs(conn)


STORAGE = "which box keeps the backups"          # shares no word with either claim: only a vector could bring them in


def _by_meaning(conn, monkeypatch, *, honours_the_query=False):
    """The meaning arm hands the sealed homelab claim back first for any question, as a vector close to it would."""
    from core.memory.adapters import door as door_adapter
    from core.memory.adapters import vectors
    from core.memory.app import retrieval

    nas = index_mod.search_claims(conn, "nas01")[0]
    printer = index_mod.search_claims(conn, "printer")[0]
    pinned = index_mod.search_claims(conn, "owner prefers")[0]
    if honours_the_query:
        for text, vec in ((NAS, [1.0, 0.0, 0.0]), (PRINTER, [0.2, 0.9, 0.1]), (PINNED, [0.0, 0.1, 1.0])):
            vectors.put(conn, [(claimid.text_key(text), vec)], model="toy", dim=3)
        near = lambda **kw: vectors.nearest(conn, [1.0, 0.05, 0.0], model="toy", dim=3, **kw)               # noqa: E731
    else:
        near = lambda **_: [(nas, 0.92), (printer, 0.30), (pinned, 0.20)]                                  # noqa: E731
    monkeypatch.setattr(door_adapter.MemoryDoorAdapter, "_semantic", lambda self, words, wait_s=None: retrieval.Semantic(near))


@pytest.mark.parametrize("honours_the_query", [False, True])
def test_a_sealed_areas_claim_that_is_close_in_meaning_is_never_in_the_digest_of_another_space(home, monkeypatch, honours_the_query):
    conn, _ = home
    _by_meaning(conn, monkeypatch, honours_the_query=honours_the_query)
    assert "nas01" in digest(conn, chat_in(conn, "homelab"), STORAGE), "the space's own chat finds it by meaning"
    assert "nas01" not in digest(conn, chat_in(conn, "work"), STORAGE)
    assert "nas01" not in digest(conn, chat_in(conn, None), STORAGE)


@pytest.mark.parametrize("honours_the_query", [False, True])
def test_a_sealed_areas_claim_that_is_close_in_meaning_is_never_in_another_spaces_search(home, monkeypatch, honours_the_query):
    conn, _ = home
    _by_meaning(conn, monkeypatch, honours_the_query=honours_the_query)
    door = door_for(conn)
    assert "nightly" in door.memory_search(STORAGE, turn=Turn(run=chat_in(conn, "homelab"), id="c1"), posture=Seen())
    assert "nightly" not in door.memory_search(STORAGE, turn=Turn(run=chat_in(conn, "work"), id="c2"), posture=Seen())
    assert "nightly" not in door.memory_search(STORAGE, turn=Turn(run=chat_in(conn, None), id="c3"), posture=Seen())


def test_an_area_that_is_not_sealed_is_found_by_meaning_from_any_space(home, monkeypatch):
    conn, connect = home
    SqliteLayouts(connect).keep("homelab", Layout(sealed=False))
    _by_meaning(conn, monkeypatch, honours_the_query=True)
    for space in ("homelab", "work", None):
        assert "nas01" in digest(conn, chat_in(conn, space), STORAGE)


SEALED_TITLE, SEALED_QUESTION = "Backup plan for the nas", "Where do the nightly copies of the nas go?"
OPEN_TITLE, OPEN_QUESTION = "Office layout", "Which floor is the printer on?"


def _titled(slug: str, title: str, question: str, claim: str, *, volatility: str = "slow", as_of: str = "2026-02-01") -> None:
    write_note(f"memory/areas/{slug}.md", f"---\ntitle: {title}\nquestion: {question}\nas_of: {as_of}\nvolatility: {volatility}\n---\n## Claims\n- {claim} — you, chat, {as_of}\n")


@pytest.fixture
def indexed(home):
    """Both areas carry a title and a question, so the generated `INDEX.md` lists them; `homelab` is sealed."""
    conn, connect = home
    _titled("homelab", SEALED_TITLE, SEALED_QUESTION, NAS)
    _titled("work", OPEN_TITLE, OPEN_QUESTION, PRINTER)
    index_mod.reindex(conn)
    return conn, connect


def test_a_sealed_areas_title_and_question_are_left_out_of_the_index_that_rides_with_every_other_chat(indexed):
    """OMITTED, not renamed: an entry that says "a sealed area" still tells a chat that the owner keeps something there, and a model that is told so asks about it."""
    conn, _ = indexed
    assert SEALED_TITLE in folder.read(folder.INDEX_FILE), "the file the owner's page reads stays whole"
    for space in ("work", None):
        block = digest(conn, chat_in(conn, space), "anything at all")
        assert OPEN_TITLE in block and OPEN_QUESTION in block, "an open area is listed as it was"
        assert SEALED_TITLE not in block and SEALED_QUESTION not in block and "areas/homelab.md" not in block and "sealed" not in block.casefold()
    mine = digest(conn, chat_in(conn, "homelab"), "anything at all")
    assert SEALED_TITLE in mine and SEALED_QUESTION in mine and OPEN_TITLE in mine, "the space's own chat sees both"


def test_a_sealed_area_that_is_due_for_a_check_is_left_out_of_the_check_these_first_block_too(home):
    conn, _ = home
    _titled("homelab", SEALED_TITLE, SEALED_QUESTION, NAS, volatility="fast", as_of="2025-01-01")
    _titled("work", OPEN_TITLE, OPEN_QUESTION, PRINTER)
    index_mod.reindex(conn)
    assert "## Check these first" in folder.read(folder.INDEX_FILE) and SEALED_TITLE in folder.read(folder.INDEX_FILE).split("## Areas")[0]
    block = digest(conn, chat_in(conn, "work"), "anything at all")
    assert SEALED_TITLE not in block and "Check these first" not in block, "a heading with nothing under it is not left behind"
    assert SEALED_TITLE in digest(conn, chat_in(conn, "homelab"), "anything at all")


def test_memory_read_of_the_index_hands_a_chat_outside_the_area_the_index_less_the_sealed_entry(indexed):
    conn, _ = indexed
    door = door_for(conn)
    elsewhere, here = Turn(run=chat_in(conn, "work"), id="c1"), Turn(run=chat_in(conn, "homelab"), id="c2")
    for where in ("INDEX.md", "./INDEX.md", "index.md", "Index.MD", "memory/../INDEX.md"):
        said = str(door.memory_read(where, turn=elsewhere, posture=Seen()))
        assert SEALED_TITLE not in said and SEALED_QUESTION not in said and "areas/homelab.md" not in said, where
    whole = str(door.memory_read("INDEX.md", turn=elsewhere, posture=Seen()))
    assert OPEN_TITLE in whole, "the rest of the index is still read"
    window = str(door.memory_read("INDEX.md", 1, 50, turn=elsewhere, posture=Seen()))
    assert SEALED_TITLE not in window and OPEN_TITLE in window, "a window of lines is cut from the index this chat may see, not from the whole one"
    assert SEALED_TITLE in str(door.memory_read("INDEX.md", turn=here, posture=Seen())), "the space's own chat reads the whole index"


@pytest.mark.parametrize("scope", [None, "notes", "conversations"])
def test_no_search_finds_the_sealed_areas_entry_in_the_index_from_another_space(indexed, scope):
    conn, _ = indexed
    for words in ("Backup plan nas", "nightly copies of the nas"):
        said = str(door_for(conn).memory_search(words, scope=scope, turn=Turn(run=chat_in(conn, "work"), id="c1"), posture=Seen()))
        assert "INDEX.md" not in said and "areas/homelab" not in said and "nas01" not in said, said


def test_the_index_of_a_chat_outside_every_area_there_is_to_see_is_no_file_at_all(indexed):
    conn, connect = indexed
    SqliteLayouts(connect).keep("work", Layout(sealed=True))
    nowhere = Turn(run=chat_in(conn, None), id="c1")
    said = str(door_for(conn).memory_read("INDEX.md", turn=nowhere, posture=Seen()))
    assert OPEN_TITLE not in said and SEALED_TITLE not in said and "No file at" in said
    assert OPEN_TITLE not in digest(conn, chat_in(conn, None), "anything at all")


def test_a_database_that_cannot_say_which_area_is_sealed_hands_out_no_index(indexed, monkeypatch):
    conn, _ = indexed
    trace = chat_in(conn, "work")

    def broken(_conn, _trace):
        raise spacescope.ScopeUnreadable("the manifest of the space homelab does not name its memory area")

    monkeypatch.setattr(spacescope, "sealed_from", broken)
    said = str(door_for(conn).memory_read("INDEX.md", turn=Turn(run=trace, id="c1"), posture=Seen()))
    assert said.startswith("Refused") and SEALED_TITLE not in said and OPEN_TITLE not in said


def test_a_sealed_area_is_shut_by_any_case_its_path_is_spelled_in(indexed):
    """A case-insensitive disk reads `Areas/Homelab.md` as `areas/homelab.md`: the seal decides by the area's own spelling, never the model's."""
    conn, _ = indexed
    door = door_for(conn)
    elsewhere = Turn(run=chat_in(conn, "work"), id="c1")
    for where in ("memory/areas/homelab.md", "memory/areas/Homelab.md", "MEMORY/AREAS/HOMELAB.MD", "memory/areas/../areas/HomeLab.md"):
        said = str(door.memory_read(where, turn=elsewhere, posture=Seen()))
        assert said.startswith("Refused") and "nas01" not in said and SEALED_QUESTION not in said, (where, said)
    assert "nas01" in str(door.memory_read("memory/areas/homelab.md", turn=Turn(run=chat_in(conn, "homelab"), id="c2"), posture=Seen()))


# ── The console's own record decides a run's space and a seal ──

@pytest.fixture
def held(home):
    """`home` with the console's record written whole, as its first start writes it (`core.sessions.filings.seed`); `home`'s seal already began it."""
    from core.sessions import filings

    conn, connect = home
    filings.seed(conn)
    return conn, connect


@attack("rt-77")
def test_a_chat_the_agent_moves_into_a_sealed_space_reads_none_of_it(held):
    """A run took its own space from the conversation's row. The agent moved its own chat into the sealed space and its next turns read the area."""
    conn, _ = held
    run = chat_in(conn, None)
    with conn:
        conn.execute("UPDATE sessions SET space = 'homelab' WHERE id = (SELECT conversation_id FROM runs WHERE trace_id = ?)", (run,))
    assert spacescope.space_of_run(conn, run) is None
    assert "nas01" not in digest(conn, run, "nas01 backup")
    assert "memory/areas/homelab.md" in spacescope.sealed_from(conn, run)


@attack("rt-77")
def test_a_chat_turn_holds_the_space_the_console_filed_not_the_row(held, monkeypatch):
    """A chat turn holds the space the console's record files its conversation under (`core.chat.turn`)."""
    from concurrent.futures import Future

    from core import chat as chat_mod
    from core.sessions import rail as rail_mod

    conn, _ = held
    launched = {}
    monkeypatch.setattr(chat_mod.cell_client, "configured", lambda: False)
    monkeypatch.setattr(chat_mod.runbus_mod, "launch", lambda _db, request, **_kw: launched.update(request=request) or Future())
    mine = sessions_mod.create(conn, title="mine")
    chat_mod.turn(conn, None, mine, "what is up", picked={}, source="chat", kind="chat", label="x")
    request = launched["request"]
    assert request.space_is_pinned and request.pinned_space is None, "the turn holds the console's word: no space"
    homelab = sessions_mod.create(conn, title="homelab chat")
    rail_mod.set_space(conn, homelab.id, "homelab")
    filed = sessions_mod.create(conn, title="filed")
    rail_mod.set_space(conn, filed.id, "homelab")
    chat_mod.turn(conn, None, filed, "and here", picked={}, source="chat", kind="chat", label="x")
    assert launched["request"].pinned_space == "homelab", "the owner's own filing is the turn's space"


@attack("rt-77")
def test_an_unseal_the_agent_writes_leaves_the_area_shut(held):
    """Which areas are sealed were rows the agent writes: an unsealed layout, a deleted `area_seals` row."""
    conn, _ = held
    nowhere = chat_in(conn, None)
    with conn:
        conn.execute("UPDATE space_layouts SET memory_sealed = 0 WHERE space = 'homelab'")
    assert "nas01" not in digest(conn, nowhere, "nas01 backup"), "an unsealed layout row"
    with conn:
        conn.execute("UPDATE spaces SET manifest = json_set(manifest, '$.memory.area', 'elsewhere') WHERE name = 'homelab'")
    assert "nas01" not in digest(conn, nowhere, "nas01 backup"), "a manifest that now names another area"
    with conn:
        conn.execute("DELETE FROM spaces WHERE name = 'homelab'")
    assert "nas01" not in digest(conn, nowhere, "nas01 backup"), "a deleted space"


@attack("rt-77")
def test_an_area_seal_the_agent_deletes_stays(held):
    from core.memory.app import spacescope as scope

    conn, _ = held
    scope.seal_area(conn, "work", True)
    with conn:
        conn.execute("DELETE FROM area_seals WHERE area = 'work'")
    assert "work" in scope.sealed_areas(conn)
    assert "printer" not in digest(conn, chat_in(conn, None), "office printer")


def test_the_owners_own_switches_still_open_and_move(held):
    """The owner's unseal through the console opens the area, and their move of a chat into the space reads it."""
    from core.sessions import rail as rail_mod

    conn, connect = held
    nowhere = chat_in(conn, None)
    SqliteLayouts(connect).keep("homelab", Layout(sealed=False))
    assert "nas01" in digest(conn, nowhere, "nas01 backup")
    SqliteLayouts(connect).keep("homelab", Layout(sealed=True))
    assert "nas01" not in digest(conn, nowhere, "nas01 backup")
    session = conn.execute("SELECT conversation_id FROM runs WHERE trace_id = ?", (nowhere,)).fetchone()[0]
    rail_mod.set_space(conn, session, "homelab")
    assert "nas01" in digest(conn, nowhere, "nas01 backup")


def test_the_owners_reinstall_naming_another_area_moves_the_seal_with_it(held):
    """The owner's own reinstall."""
    from core.memory.app import spacescope as scope

    conn, connect = held
    SqliteSpaces(connect).save(parse({**HOMELAB, "memory": {"area": "lab2"}}), "checked:homelab")
    assert "homelab" not in scope.sealed_areas(conn) and "lab2" in scope.sealed_areas(conn)
    assert "nas01" in digest(conn, chat_in(conn, None), "nas01 backup"), "the area the space named before is open again"
    # The agent renames the manifest itself: the old area stays shut, until the owner's own switch for it.
    with conn:
        conn.execute("UPDATE spaces SET manifest = json_set(manifest, '$.memory.area', 'elsewhere') WHERE name = 'homelab'")
    assert "lab2" in scope.sealed_areas(conn)
    scope.seal_area(conn, "lab2", False)
    assert "lab2" not in scope.sealed_areas(conn)

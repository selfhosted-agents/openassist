"""History (`index.search_claims(history=True)`, a `Before` question, `memory_search(history=true)`)."""

from __future__ import annotations

import pytest

from core.memory.adapters import folder
from core.memory.adapters import index as index_mod
from core.memory.adapters import looptools
from core.memory.app import retrieval
from core.memory.domain import fate
from tests.doubles import fresh_db, write_note

TODAY = "2026-11-10"
OLD = "Mara lives on Linden Street in Harlow"
NEW = "Mara lives on Kestrel Lane in Marrowick since September"
FORGOTTEN = "The alarm code for the Harlow flat was 4417"
AREA = f"""# Home

## Claims
- ~~{OLD} — [own] curation, from memory/2025-11-02.md, 2025-11-02~~ superseded 2026-09-14 (superseded by memory/2026-09-14.md)
- ~~{FORGOTTEN} — [own] curation, from memory/2025-11-02.md, 2025-11-02~~ superseded 2026-09-15 (forgotten by the owner)
- {NEW} — [own] curation, from memory/2026-09-14.md, 2026-09-14
"""


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setattr(folder, "today", lambda now=None: TODAY)
    conn = fresh_db(tmp_path / "m.db")
    write_note("memory/areas/home.md", AREA)
    write_note("memory/2026-11-01.md", "# 2026-11-01\n" + "".join(f"- Shelf item {n} weighs {n} grams — [own] you, chat, 2026-11-01\n" for n in range(40)))
    index_mod.reindex(conn)
    yield conn
    conn.close()


@pytest.mark.parametrize(("why", "fated"), [
    ("superseded by memory/2026-09-14.md", fate.SUPERSEDED),
    ("replaced by a newer claim", fate.SUPERSEDED),
    ("replaced by an edit", fate.SUPERSEDED),
    ("edited by the owner", fate.SUPERSEDED),
    ("merged by curation", fate.SUPERSEDED),
    ("superseded during consolidation", fate.SUPERSEDED),
    ("forgotten by the owner", fate.GONE),
    ("forgotten by the owner: undone", fate.GONE),
    ("forgotten by the owner: wrong", fate.GONE),
    ("superseded by memory/2026-09-14.md, claim 3f9a1c0e7b2d4a61", fate.SUPERSEDED),
    ("the owner asked to forget it", fate.GONE),
    ("forgotten with the claim it was built on (superseded by memory/2026-01-01.md)", fate.GONE),
    ("struck in memory/2026-09-14.md", fate.GONE),
    ("moved to memory/areas/home.md", fate.GONE),
    ("unpinned by the owner", fate.GONE),
    ("", fate.GONE),
    ("whatever a hand wrote", fate.GONE),
])
def test_only_a_replacement_is_history_and_a_reason_not_known_is_not(why, fated):
    assert fate.of(why) == fated


def test_the_digests_two_words_and_the_day_claim_a_strike_names_read_back_whole():
    assert fate.owner_word(fate.forgot(fate.UNDONE)) == fate.UNDONE and fate.owner_word(fate.forgot(fate.WRONG)) == fate.WRONG
    assert fate.owner_word("forgotten by the owner") == "" and fate.owner_word("forgotten by the owner: whatever") == ""
    assert fate.superseded_by(fate.superseded_reason("memory/2026-09-14.md", "3f9a1c0e7b2d4a61")) == "3f9a1c0e7b2d4a61"
    assert fate.superseded_by("superseded by memory/2026-09-14.md") == ""


def test_the_index_keeps_each_strikes_day_and_fate(mem):
    rows = {r[0]: r[1:] for r in mem.execute("SELECT text, struck_on, fate FROM claims WHERE path = 'memory/areas/home.md'")}
    assert rows == {OLD: ("2026-09-14", fate.SUPERSEDED), FORGOTTEN: ("2026-09-15", fate.GONE), NEW: (None, "")}


def test_a_search_for_history_finds_the_replaced_claim_with_its_successor_and_never_the_forgotten_one(mem):
    assert [h.text for h in index_mod.search_claims(mem, "Linden Street Harlow alarm code", limit=8)] == [], "no history: a struck claim never hits"
    found = {h.text: h for h in index_mod.search_claims(mem, "Linden Street Harlow alarm code", limit=8, history=True)}
    assert set(found) == {OLD}
    assert (found[OLD].struck_on, found[OLD].successor, found[OLD].successor_path) == ("2026-09-14", NEW, "memory/areas/home.md")


def test_a_replaced_claim_whose_successor_cannot_be_named_is_not_history(mem):
    write_note("memory/areas/home.md", AREA.replace(f"- {NEW}", "- The boiler is serviced by Heatwise"))
    index_mod.reindex(mem)
    assert index_mod.search_claims(mem, "Linden Street Harlow", limit=8, history=True) == []


def test_a_successor_in_a_note_the_turn_may_not_read_is_never_named(mem):
    write_note("memory/areas/home.md", AREA.replace(f"- {NEW} — [own] curation, from memory/2026-09-14.md, 2026-09-14\n", ""))
    write_note("memory/areas/private.md", f"# Private\n\n## Claims\n- {NEW} — [own] you, chat, 2026-09-14\n")
    index_mod.reindex(mem)
    assert [h.successor for h in index_mod.search_claims(mem, "Linden Street Harlow", limit=8, history=True)] == [NEW]
    assert index_mod.search_claims(mem, "Linden Street Harlow", limit=8, history=True, exclude_paths=("memory/areas/private.md",)) == []


def test_a_successor_of_doubtful_origin_is_never_named(mem):
    write_note("memory/areas/home.md", AREA.replace("[own] curation, from memory/2026-09-14.md, 2026-09-14", "[outside] gmail, 2026-09-14"))
    index_mod.reindex(mem)
    assert index_mod.search_claims(mem, "Linden Street Harlow", limit=8, history=True) == []


def test_a_question_about_before_a_change_is_pushed_the_old_claim_marked_with_what_replaced_it(mem):
    _, found, used, _hinted = retrieval.memory_parts(mem, "Where did Mara live before Marrowick?", limit=8)
    assert f"- {OLD} — [own] curation, from memory/2025-11-02.md, 2025-11-02 (superseded 2026-09-14 by: {NEW})" in found
    assert FORGOTTEN not in found and "4417" not in found
    _, found, _, _hinted = retrieval.memory_parts(mem, "Where does Mara live?", limit=8)
    assert OLD not in found, "a question about now is never handed a replaced claim"


def test_the_push_leaves_out_a_replaced_claim_whose_successors_note_it_may_not_read(mem):
    _, found, _, _hinted = retrieval.memory_parts(mem, "Where did Mara live before Marrowick?", limit=8, readable=lambda path: True)
    assert OLD in found
    write_note("memory/areas/home.md", AREA.replace(f"- {NEW} — [own] curation, from memory/2026-09-14.md, 2026-09-14\n", ""))
    write_note("memory/people/mara.md", f"# Mara\n\n- {NEW} — [own] you, chat, 2026-09-14\n")
    index_mod.reindex(mem)
    _, found, _, _hinted = retrieval.memory_parts(mem, "Where did Mara live before Marrowick?", limit=8, readable=lambda path: path != "memory/people/mara.md")
    assert OLD not in found and NEW not in found


def test_memory_search_takes_history_and_a_window_and_refuses_a_day_that_is_not_one(mem):
    shown = looptools.handle("memory_search", {"query": "Linden Street Harlow", "history": True}, conn=mem)
    assert f"{OLD} — [own] curation, from memory/2025-11-02.md, 2025-11-02 (superseded 2026-09-14 by: {NEW})" in shown and FORGOTTEN not in shown
    assert "Nothing in the memory folder" in looptools.handle("memory_search", {"query": "Linden Street Harlow"}, conn=mem)
    assert "4417" not in looptools.handle("memory_search", {"query": "alarm code Harlow flat", "history": True}, conn=mem), "a forgotten claim is never history"
    refused = looptools.handle("memory_search", {"query": "shelf", "since": "last week"}, conn=mem)
    assert refused.startswith("memory_search: since is a day") and refused.reason == "malformed_call"
    windowed = looptools.handle("memory_search", {"query": "shelf item weighs grams", "since": "2026-11-01", "until": "2026-11-01", "limit": 3}, conn=mem)
    assert windowed.count("Shelf item") == 3


SAID = "Mara lives on Kestrel Lane in Marrowick now"


def _changed(tmp_path):
    from core.memory.domain import claimid
    day = "memory/2026-09-14.md"
    write_note(day, f"# 2026-09-14\n- {SAID} — [own] you, chat 1a2b3c4d, 2026-09-14\n")
    (claim_id,) = claimid.claim_ids(day, [SAID])
    why = fate.superseded_reason(day, claim_id, chat="1a2b3c4d", why=fate.CORRECTED)
    write_note("memory/areas/home.md", f"# Home\n\n## Claims\n- ~~{OLD} — [own] you, chat 9f8e7d6c, 2026-06-02~~ superseded 2026-09-14 ({why})\n")
    return why


def test_a_strike_names_the_chat_and_whether_the_owner_corrected_the_line(mem, tmp_path):
    why = _changed(tmp_path)
    assert why.endswith(", chat 1a2b3c4d: corrected") and fate.of(why) == fate.SUPERSEDED
    assert fate.superseded_parts(why)[1:] == ("1a2b3c4d", fate.CORRECTED) and len(fate.superseded_by(why)) == 16
    assert fate.superseded_by("superseded by memory/2026-09-14.md, claim 3f9a1c0e7b2d4a61") == "3f9a1c0e7b2d4a61", "an older reason still parses"
    assert fate.change_of("[own] you, chat 1a2b3c4d, 2026-09-14") == ("1a2b3c4d", fate.CORRECTED)
    assert fate.change_of("[tainted-derived] extracted from conversation 1a2b3c4d, 2026-09-14") == ("1a2b3c4d", fate.NEWER)
    assert fate.change_of("[own] extracted from conversation 1a2b3c4d, 2026-09-14") == ("1a2b3c4d", fate.NEWER)
    assert fate.change_of("[own] assistant, chat, 2026-09-14") == ("", "")
    index_mod.reindex(mem, force=True)
    assert mem.execute("SELECT successor_id != '', changed_in, change_why FROM claims WHERE text = ?", (OLD,)).fetchone()[:] == (1, "1a2b3c4d", fate.CORRECTED)


def test_a_live_claim_that_replaced_another_hands_over_what_it_replaced_and_when_and_where(mem, tmp_path):
    _changed(tmp_path)
    index_mod.reindex(mem, force=True)
    [hit] = index_mod.search_claims(mem, "Kestrel Lane Marrowick", limit=3)
    assert (hit.replaces, hit.changed_on, hit.changed_in) == (OLD, "2026-09-14", "1a2b3c4d")
    line, _ = retrieval._claim_line(hit)
    assert f'(replaces "{OLD}", changed 2026-09-14 in chat 1a2b3c4d)' in line and len(line.encode()) <= retrieval.CLAIM_BYTES
    [past] = [h for h in index_mod.search_claims(mem, "Linden Street Harlow", limit=3, history=True)]
    assert past.successor == SAID and retrieval.fate(past) == f" (superseded 2026-09-14 by: {SAID})"
    assert [h.replaces for h in index_mod.search_claims(mem, "Kestrel Lane", limit=3, exclude_paths=["memory/areas/home.md"])] == [""], "a sealed note's old words are never handed over"


@pytest.mark.parametrize(("label", "handed"), [("[own] ", True), ("", True), ("[imported] ", True), ("[tainted-derived] ", False), ("[outside] ", False)])
def test_a_struck_line_from_a_page_is_not_repeated_under_the_line_that_replaced_it(mem, label, handed):
    """`(replaces "...")` carries old words into an `[own]` line with no label of their own: only words that were the owner's or unlabeled may ride there."""
    from core.memory.domain import claimid
    day = "memory/2026-09-14.md"
    write_note(day, f"# 2026-09-14\n- {SAID} — [own] you, chat 1a2b3c4d, 2026-09-14\n")
    (claim_id,) = claimid.claim_ids(day, [SAID])
    why = fate.superseded_reason(day, claim_id, chat="1a2b3c4d", why=fate.CORRECTED)
    write_note("memory/areas/home.md", f"# Home\n\n## Claims\n- ~~{OLD} — {label}you, chat 9f8e7d6c, 2026-06-02~~ superseded 2026-09-14 ({why})\n")
    index_mod.reindex(mem, force=True)
    [hit] = index_mod.search_claims(mem, "Kestrel Lane Marrowick", limit=3)
    assert hit.replaces == (OLD if handed else "")
    assert ("(replaces" in retrieval._claim_line(hit)[0]) is handed


def test_every_way_a_claim_is_found_says_what_it_replaced(mem, tmp_path):
    """By words, by meaning, by date and by an explicit search: the line says the same whichever found it."""
    from core.memory.adapters import vectors

    _changed(tmp_path)
    index_mod.reindex(mem, force=True)
    key = {text: k for k, text in vectors.missing(mem, model="toy", dim=3, limit=50)}[SAID]
    vectors.put(mem, [(key, [1.0, 0.0, 0.0])], model="toy", dim=3)
    [(near, _)] = vectors.nearest(mem, [1.0, 0.0, 0.0], model="toy", dim=3, limit=1)
    assert (near.replaces, near.changed_on, near.changed_in) == (OLD, "2026-09-14", "1a2b3c4d")
    assert [(h.replaces, h.changed_on) for h in index_mod.newest_claims(mem, limit=1, since="2026-09-14", until="2026-09-14")] == [(OLD, "2026-09-14")]
    shown = looptools.handle("memory_search", {"query": "Kestrel Lane Marrowick"}, conn=mem)
    assert f'(replaces "{OLD}", changed 2026-09-14 in chat 1a2b3c4d)' in shown
    assert index_mod.newest_claims(mem, limit=1, since="2026-09-14", until="2026-09-14", exclude_paths=["memory/areas/home.md"])[0].replaces == ""


def test_a_successor_the_reader_may_not_see_is_not_guessed_in_place(mem, tmp_path):
    """The strike names its replacement; where that is sealed, the history hit goes, and no other line stands in for it."""
    _changed(tmp_path)
    write_note("memory/areas/work.md", "# Work\n\n## Claims\n- Mara lives on Linden Street in Harlow on weekdays — [own] you, chat, 2026-09-10\n")
    index_mod.reindex(mem, force=True)
    seen = index_mod.search_claims(mem, "Linden Street Harlow", limit=5, history=True)
    assert OLD in [h.text for h in seen] and next(h for h in seen if h.text == OLD).successor == SAID
    sealed = index_mod.search_claims(mem, "Linden Street Harlow", limit=5, history=True, exclude_paths=["memory/2026-09-14.md"])
    assert OLD not in [h.text for h in sealed] and not [h for h in sealed if h.successor]

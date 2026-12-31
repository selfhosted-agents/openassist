"""The generated registry (gh-1121): `INDEX.md` lists the area notes and people."""

from __future__ import annotations

import pytest

from tests.doubles import fresh_db
from core.memory.domain import caps as caps_mod
from core.memory.adapters import folder
from core.memory.adapters import index as index_mod
from core.memory.adapters import registry
from core.memory.app import retrieval
from tests.doubles import write_note

TODAY = "2026-10-14"


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setattr(folder, "today", lambda now=None: TODAY)
    conn = fresh_db(tmp_path / "m.db")
    yield conn
    conn.close()


def _area(slug, *, as_of="2026-10-10", volatility="slow", question=""):
    q = f"question: {question or f'What is true about {slug}?'}\n"
    write_note(f"memory/areas/{slug}.md",
               f"---\ntitle: {slug.title()}\n{q}as_of: {as_of}\nvolatility: {volatility}\n---\n"
               f"## Claims\n- x — curation, from memory/{as_of}.md, {as_of}\n")


def _head(conn):
    return retrieval.memory_block(conn, "", hits=False)[0]


def test_a_new_area_note_is_in_the_next_turns_registry(mem):
    write_note("MEMORY.md", "- Dana is the owner — owner, 2026-10-01")
    index_mod.reindex(mem)
    assert "Money" not in _head(mem)
    _area("money", question="What does the household spend?")
    index_mod.upsert(mem, "memory/areas/money.md")
    block = _head(mem)
    assert "[Money](memory/areas/money.md) — What does the household spend?" in block
    assert "as_of 2026-10-10 · slow" in block and "Dana is the owner" in block


def test_a_stale_fast_note_is_in_the_check_these_first_block(mem):
    _area("work", as_of="2026-07-01", volatility="fast")
    _area("home", as_of="2026-07-01", volatility="slow")
    index_mod.reindex(mem)
    text = folder.read(folder.INDEX_FILE)
    first, rest = text.split("## Areas")
    assert "[Work]" in first and "last confirmed 2026-07-01" in first and "[Home]" not in first
    assert "[Home]" in rest


def test_an_over_cap_registry_is_cut_on_a_line_with_a_note(mem, monkeypatch):
    for slug in ("a", "b", "c", "d", "e", "f"):
        _area(slug)
    index_mod.reindex(mem)
    total = len(folder.read(folder.INDEX_FILE).rstrip().split("\n"))
    monkeypatch.setattr(caps_mod, "caps", lambda: {**caps_mod.DEFAULTS, "registry_lines": 7})
    block = _head(mem)
    assert f"(registry cut at 7 of {total} lines;" in block
    assert block.count("](memory/areas/") < 6
    monkeypatch.setattr(caps_mod, "caps", lambda: {**caps_mod.DEFAULTS, "registry_lines": 500,
                                                   "head_bytes": 300})
    tight = registry.head(500, 300)
    assert "registry cut at" in tight and len(tight.encode()) <= 300
    whole = set(folder.read(folder.INDEX_FILE).split("\n"))
    *kept, note = tight.split("\n")
    assert note.startswith("(registry cut at") and kept and all(line in whole for line in kept)


def test_head_never_exceeds_max_bytes_even_when_the_note_cannot_fit(mem):
    for slug in ("a", "b", "c"):
        _area(slug)
    index_mod.reindex(mem)
    for max_lines, max_bytes in ((8, 0), (54, 18)):
        out = registry.head(max_lines, max_bytes)
        assert out == "" and len(out.encode()) <= max_bytes


def test_the_registry_shares_head_bytes_with_the_memory_head(mem, monkeypatch):
    write_note("MEMORY.md", "\n".join(f"- fact {i} " + "w" * 40 for i in range(80)))
    _area("money")
    index_mod.reindex(mem)
    block = _head(mem)
    body = block.split("\n", 2)[2]
    # The banner rides in the body, so the allowance is the head's bytes, the banner and a hundred or so for the cut note and fences.
    assert len(body.encode()) <= caps_mod.caps()["head_bytes"] + len(retrieval.UNTRUSTED_BANNER.encode()) + 130
    assert "first " in block and "bytes of MEMORY.md" in block


def test_registry_is_not_indexed_and_a_hand_edit_is_refused(mem):
    _area("money")
    index_mod.reindex(mem)
    assert mem.execute("SELECT COUNT(*) FROM notes WHERE path = 'INDEX.md'").fetchone()[0] == 0
    for actor in ("owner", "curation", "owner:approved", "agent"):
        with pytest.raises(folder.MemoryFileRefused):
            folder.write(mem, folder.INDEX_FILE, "mine", actor=actor, trace_id="t")
    assert folder.plain_note_refusal(folder.INDEX_FILE)
    assert "mine" not in folder.read(folder.INDEX_FILE)


def test_a_long_registry_never_starves_memory_md_or_fakes_an_empty_one(mem, monkeypatch):
    monkeypatch.setattr(caps_mod, "caps", lambda: {**caps_mod.DEFAULTS, "registry_lines": 200})
    write_note("MEMORY.md", "\n".join(f"- fact {i} — owner, 2026-10-01" for i in range(10)))
    for i in range(60):
        _area(f"area{i}")
    index_mod.reindex(mem)
    block = retrieval.memory_block(mem, "", hits=False)[0]
    assert 'path="MEMORY.md"' in block and "fact 0" in block
    assert retrieval.EMPTY_MEMORY not in block
    assert len(block.split("\n", 2)[2].encode()) <= caps_mod.caps()["head_bytes"] + 300


def test_the_entries_of_closed_notes_are_left_out_of_the_head_and_the_cut_counts_only_what_is_left(mem, monkeypatch):
    """`closed` is the notes a turn may not read (a sealed area of another space): their entries go before the cut, so the note's "N of M lines" cannot give their number away."""
    for slug in ("a", "b", "c"):
        _area(slug)
    _area("secret", as_of="2025-01-01", volatility="fast")
    write_note("memory/people/dana.md", "---\ntitle: Dana\n---\n- Dana is a friend — owner, 2026-10-01\n")
    index_mod.reindex(mem)
    whole = folder.read(folder.INDEX_FILE)
    assert "[Secret]" in whole.split("## Areas")[0], "due for a check, so it is listed twice"
    shown = registry.head(500, 4000, closed=["memory/areas/secret.md"])
    assert "Secret" not in shown and "secret.md" not in shown and "Check these first" not in shown
    assert all(f"[{t}]" in shown for t in ("A", "B", "C", "Dana"))
    monkeypatch.setattr(caps_mod, "caps", lambda: {**caps_mod.DEFAULTS, "registry_lines": 7})
    cut = registry.head(7, 4000, closed=["memory/areas/secret.md"])
    left = len(registry.without(whole, ["memory/areas/secret.md"]).rstrip().split("\n"))
    assert f"(registry cut at 7 of {left} lines;" in cut, cut


def test_without_drops_a_section_left_empty_and_the_whole_registry_when_nothing_is_left():
    text = ("# Memory index\n\nGenerated from the folder; edit the notes, not this file.\n\n## Check these first\n- [Money](memory/areas/money.md) — q (last confirmed 2025-01-01)\n\n"
            "## Areas\n- [Money](memory/areas/money.md) — q\n- [Work](memory/areas/work.md) — q\n\n## People\n- [Dana](memory/people/dana.md) — q\n")
    out = registry.without(text, ["memory/areas/money.md"])
    assert "Money" not in out and "Check these first" not in out and "## Areas\n- [Work]" in out and "## People\n- [Dana]" in out
    assert registry.without(text, ["MEMORY/AREAS/MONEY.MD"]) == out, "matched case-folded: a spelling that differs from the manifest's still leaves the entry out"
    assert registry.without(text, []) == text
    assert registry.without(text, ["memory/areas/money.md", "memory/areas/work.md", "memory/people/dana.md"]) == ""
    assert "[Work]" in registry.without(text, ["memory/areas/mon.md"]), "a path that is only part of another's is not it"

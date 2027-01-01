"""Every memory cap as a setting (`core/memory/domain/caps.py`)."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

import pytest

from tests.doubles import fresh_db
from core.config import routing as dial_mod
from core.memory.domain import caps as caps_mod
from core.memory.adapters import clock as clock_mod
from core.memory.app import curate as curate_mod
from core.memory.app import extract as extract_mod
from core.memory.adapters import folder
from core.memory.adapters import index as index_mod
from core.memory.app import retrieval as retrieval_mod
from tests.doubles import write_note
from tests.doubles import scripted_asker, set_cap

DAY = "2026-09-23"


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    conn = fresh_db(tmp_path / "m.db")
    yield conn
    conn.close()


@pytest.fixture
def overlay(tmp_path, monkeypatch):
    """Point the dial at a scratch config + overlay."""
    config = tmp_path / "routing.json"
    overlay_path = tmp_path / "overlay.json"
    config.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("OPENASSIST_ROUTING_PATH", str(config))
    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(overlay_path))

    def write(values: dict) -> None:
        dial_mod._read.cache_clear()
        overlay_path.write_text(json.dumps({"memory": {"caps": values}}), encoding="utf-8")

    return write


class Scripted:
    """The utility model's answer, scripted — same shape `tests/memory/test_curate.py` uses."""

    provider = "ollama-local"

    def __init__(self, answer: dict):
        self.answer = answer

    def chat(self, messages, **kwargs):
        from core.inference.model import ChatResult

        return ChatResult(text=json.dumps(self.answer), model="scripted",
                          provider=self.provider, tokens_in=10, tokens_out=10)


def _say(mem, day: str, session: str, role: str, content: str, *, minute: int = 0) -> None:
    """One message, timestamped inside `day`'s own window — `tests/inference/test_curate_outcomes.py`'s `_say`."""
    start_ms, _end_ms = clock_mod.day_window(day)
    with mem:
        mem.execute(
            "INSERT OR IGNORE INTO sessions (id, created_ms, updated_ms, title, source, "
            "attribution, overhead) VALUES (?, ?, ?, 'a chat', 'api', 'unverified', 0)",
            (session, start_ms, start_ms))
        mem.execute(
            "INSERT INTO messages (session_id, seq, role, content, created_ms) "
            "VALUES (?, (SELECT COALESCE(MAX(seq), 0) + 1 FROM messages WHERE session_id = ?), "
            "?, ?, ?)",
            (session, session, role, content, start_ms + minute * 60_000))


def test_the_shipped_defaults_match_every_modules_own_constant():
    """With no overlay `caps()` must answer exactly what each module's own constant says."""
    assert caps_mod.caps() == {
        "facts_per_day": curate_mod.MAX_PROMOTIONS,
        "extract_chars": extract_mod.MAX_TRANSCRIPT_CHARS,
        "head_bytes": retrieval_mod.MEMORY_HEAD_BYTES,
        "lines_per_turn": retrieval_mod.CLAIMS_LIMIT,
        "digest_bytes": 6144,
        "memory_md_bytes": curate_mod.MEMORY_CAP_BYTES,
        "provider_sync_chars": 450,
        "limit_ceiling": 100,
        "default_limit": 10,
        "provider_prefetch_secs": 8,
        "provider_mirror_secs": 5,
        "provider_drain_secs": 5,
        "provider_init_secs": 8,
        "provider_compress_secs": 5,
        "provider_tool_secs": 30,
        "provider_spill_chars": 10000,
        "provider_spill_keep": 500,
        # Caps with no module constant have their shipped numbers pinned here: the curation
        # asks (`core.memory.adapters.asker`, `proposal`'s bounds), the meaning arm
        # (`core.memory.adapters.embedder`), the flush (`core.jobs.flush`) and the import
        # (`core.memory.app.importer`).
        "claim_chars": 600,
        "id_chars": 12,
        "quote_chars": 2000,
        "ask_tokens": 1200,
        "ask_secs": 180,
        "ask_claims": 2,
        "embed_dim": 768,
        "embed_wait_ms": 300,
        "floor_rare_pct": 5,
        "area_restate_pct": 80,
        "keys_weight": 2,
        "fast_days": 30,
        "registry_lines": 8,
        "registry_pct": 50,
        "flush_idle_minutes": 10,
        "flush_batch": 2,
        "flush_lookback_hours": 24,
        "flush_retry_minutes": 60,
        "import_files": 500,
        "import_file_bytes": 262144,
        "import_tar_bytes": 16777216,
        "import_conflicts_listed": 50,
        "import_held": 50,
    }
    assert extract_mod.MAX_EXTRACTED == curate_mod.MAX_PROMOTIONS, (
        "facts_per_day answers both MAX_PROMOTIONS and MAX_EXTRACTED; the two must still "
        "agree with no overlay set")


def test_every_default_the_memory_doc_states_in_its_caps_table_is_the_shipped_one():
    """`docs/specs/5-memory.md` tells an owner what to turn up: a default it states wrongly sends them to the wrong number."""
    doc = (Path(__file__).resolve().parents[2] / "docs" / "specs" / "5-memory.md").read_text(encoding="utf-8")
    rows = {key: int(value.replace(",", "")) for key, value in re.findall(r"^\| `(\w+)` \| ([\d,]+) \|", doc, re.MULTILINE)}
    assert len(rows) >= 15, "the table scanner narrowed"
    assert {key: value for key, value in rows.items() if key in caps_mod.DEFAULTS and caps_mod.DEFAULTS[key] != value} == {}
    assert set(rows) <= set(caps_mod.DEFAULTS), "a row for a cap that does not exist"
    assert set(caps_mod.DEFAULTS) <= set(rows), f"caps the doc does not state: {sorted(set(caps_mod.DEFAULTS) - set(rows))}"


def test_an_unknown_key_is_dropped_and_a_non_int_is_dropped_and_logged(overlay, caplog):
    overlay({"lines_per_turn": 3, "not_a_real_cap": 99, "head_bytes": "big", "facts_per_day": 2.5})
    with caplog.at_level(logging.WARNING, logger="core.config.routing"):
        caps = caps_mod.caps()
    assert caps["lines_per_turn"] == 3
    assert "not_a_real_cap" not in caps
    assert caps["head_bytes"] == caps_mod.DEFAULTS["head_bytes"], "a string overrode an int cap"
    assert caps["facts_per_day"] == caps_mod.DEFAULTS["facts_per_day"], "a float overrode an int cap"
    logged = " ".join(r.message for r in caplog.records)
    assert "head_bytes" in logged and "facts_per_day" in logged


def test_a_cap_overlay_does_not_disturb_the_memory_provider_key(overlay):
    overlay({"lines_per_turn": 3})
    assert dial_mod.current().memory_provider() == ""


def test_lines_per_turn_bounds_a_turns_block(mem, overlay):
    for i in range(6):
        folder.append_claim(mem, DAY, f"CODEWORD-LINES fact number {i}", "you, chat",
                            actor="owner:chat", trace_id=f"t{i}", lineage="own")
    index_mod.reindex(mem)
    overlay({"lines_per_turn": 3})
    _block, used = retrieval_mod.memory_block(mem, "CODEWORD-LINES")
    hits = [u for u in used if u["reason"] == "hit"]
    assert len(hits) == 3, "the overlay's lines_per_turn did not bound the turn's claim lines"


def test_head_bytes_cuts_the_head_at_its_own_cap(mem, overlay):
    lines = "\n".join(f"- Durable claim number {i} about CODEWORD-HEAD, padded to take real "
                      f"room on the page — curation, from memory/2026-01-01.md"
                      for i in range(40))
    write_note("MEMORY.md", f"# MEMORY\n{lines}")
    overlay({"head_bytes": 512})
    block, used = retrieval_mod.memory_block(mem, "nothing this query matches")
    assert "first 512 bytes of MEMORY.md" in block
    [head_item] = [u for u in used if u["reason"] == "head"]
    assert head_item["bytes"] <= 512


#: Distinct content words: three claims that differ only by a trailing digit read as the SAME
#: fact (`containment`'s stopword-length filter throws the digit away) and the second is
#: dropped as an echo, which would prove nothing about the cap.
_WORDS = ("ALPHA", "BRAVO", "CHARLIE")


def test_facts_per_day_caps_extraction_and_names_the_third_fact_dropped(mem, overlay):
    for i, word in enumerate(_WORDS):
        _say(mem, DAY, "s1", "user", f"CODEWORD-FACT-{word} is a fact said in passing",
             minute=i)
    overlay({"facts_per_day": 2})
    model = Scripted({"claims": [
        {"claim": f"CODEWORD-FACT-{word} is a fact",
         "quote": f"CODEWORD-FACT-{word} is a fact", "message": f"M{i + 1}"}
        for i, word in enumerate(_WORDS)]})
    done = extract_mod.extract(mem, day=DAY, trace_id="t1", asker=scripted_asker(model))
    assert len(done.extracted) == 2
    assert done.decisions[2]["decision"] == "dropped-beyond-cap"
    assert done.decisions[2]["claim"] == "CODEWORD-FACT-CHARLIE is a fact"
    assert done.capped == 1


def test_facts_per_day_caps_promotion_too(mem, overlay, monkeypatch):
    set_cap(monkeypatch, "ask_claims", 1000)
    claims = [f"CODEWORD-PROMO-{word} is a fact" for word in _WORDS]
    write_note(folder.daily_path(DAY),
              "# " + DAY + "\n"
              + "\n".join(f"- {c} — you, chat, {DAY}" for c in claims))
    overlay({"facts_per_day": 2})
    promote = [{"from": f"D{i + 1}", "claim": c, "quote": c} for i, c in enumerate(claims)]
    model = Scripted({"promote": promote, "supersede": []})
    done = curate_mod.curate(mem, trace_id="c1", day=DAY, asker=scripted_asker(model))
    assert len(done.promoted) == 2
    beyond = [d for d in done.decisions if d["decision"] == "dropped-beyond-cap"]
    assert beyond == [{"claim": claims[-1], "decision": "dropped-beyond-cap", "audit_id": ""}]


def test_extract_chars_truncates_the_transcript_handed_to_the_model(mem, overlay):
    captured: list[str] = []

    class Capturing(Scripted):
        def chat(self, messages, **kwargs):
            captured.append(messages[-1]["content"])
            return super().chat(messages, **kwargs)

    _say(mem, DAY, "s1", "user", "CODEWORD-CHARS " + ("x" * 5000))
    overlay({"extract_chars": 200})
    model = Capturing({"claims": []})
    extract_mod.extract(mem, day=DAY, trace_id="t1", asker=scripted_asker(model))
    assert len(captured) == 1
    assert len(captured[0]) <= 200 + len("\n[...truncated...]")
    assert "[...truncated...]" in captured[0]


def test_memory_md_bytes_overlay_makes_the_cap_logic_engage(mem, overlay):
    """With no overlay this handful of lines is far below the shipped 32 KB."""
    lines = "\n".join(f"- An old claim number {i} padded to take real room on the page "
                      f"— curation, from memory/2026-01-01.md" for i in range(50))
    write_note("MEMORY.md", f"# MEMORY\n{lines}")
    assert not curate_mod._over_cap(), "fixture: must start under the shipped default cap"
    overlay({"memory_md_bytes": 512})
    assert curate_mod._over_cap(), "the overlay's memory_md_bytes did not make the cap engage"
    before = folder.read(folder.MEMORY_FILE)
    report = curate_mod.Curated(day=DAY)
    curate_mod._consolidate_or_block(mem, "c1", report, asker=None)
    assert folder.read(folder.MEMORY_FILE) == before, "no local model: nothing should be written"
    assert report.why == curate_mod.MEMORY_FULL


def test_would_exceed_cap_counts_the_lineage_stamp_promote_adds(mem, monkeypatch):
    from core.memory.domain import lineage as lineage_mod
    from core.memory.domain import memcap
    claim, src, day = "the cap test claim", folder.daily_path("2026-09-23"), "2026-09-23"
    write_note("MEMORY.md", "# MEMORY\n")
    unstamped = len(f"# MEMORY\n- {claim} — curation, from {src}, {day}".encode())
    monkeypatch.setattr(memcap.caps_mod, "caps",
                        lambda: dict(memcap.caps_mod.DEFAULTS, memory_md_bytes=unstamped))
    assert memcap.would_exceed_cap(claim, src, day) is False
    assert memcap.would_exceed_cap(claim, src, day, label=lineage_mod.OWN) is True
    curate_mod._promote(mem, day, claim, src, "t", None, lineage_mod.OWN)
    assert memcap.over_cap(), "the real stamped write is over the cap the check predicted"

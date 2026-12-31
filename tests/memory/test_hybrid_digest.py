"""The digest by meaning (`core.memory.adapters.door`): a question that shares no word with a claim finds it."""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass

import httpx2
import pytest

from core.config import routing as dial_mod
from core.db import migrate as migrations
from core.jobs import embed as embed_mod
from core.memory.adapters import index as index_mod
from core.memory.door import Turn
from core.memory.wiring import door_for
from tests.doubles import write_note

PATH = "/v1/openai/ollama-local/embeddings"
ASK = "When is the house loan due?"
MORTGAGE = "The mortgage autopay runs on the 3rd"


@dataclass(frozen=True)
class Seen:
    memory: bool = False
    internet: bool = False


def by_meaning(request) -> httpx2.Response:
    """A house loan, climbing, a flight, or anything else: the features a claim and a question about the same thing share without sharing a word."""
    rows = []
    for i, text in enumerate(json.loads(request.content)["input"]):
        lowered = text.casefold()
        rows.append({"object": "embedding", "index": i, "embedding": [
            1.0 if "mortgage" in lowered or "house loan" in lowered else 0.0, 1.0 if "climb" in lowered else 0.0, 1.0 if "avalon" in lowered else 0.0, 0.05,
            1.0 if "home" in lowered or "where do i live" in lowered else 0.0]})
    return httpx2.Response(200, json={"object": "list", "model": "nomic-embed-text", "data": rows})


@pytest.fixture
def home(tmp_path, monkeypatch, fake_hostd):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "m.db"))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    conn = migrations.connect(tmp_path / "m.db")
    migrations.migrate(conn)
    write_note("MEMORY.md", "# Memory\n\n- The owner prefers short answers in plain words — [own] you, chat, 2026-01-01")
    write_note("memory/2026-02-01.md", f"# 2026-02-01\n- {MORTGAGE} — [own] you, chat, 2026-02-01\n- Theo likes climbing — [own] you, chat, 2026-02-01\n"
               "- The flight to Avalon leaves on Friday — [own] you, chat, 2026-02-01\n")
    index_mod.reindex(conn)
    fake_hostd.on(PATH, by_meaning)
    embed_mod.run(conn)
    fake_hostd.requests.clear()
    yield conn, fake_hostd, tmp_path
    conn.close()


def digest(conn, words: str = ASK) -> str:
    return door_for(conn).digest(Turn(run="", words=words, depth=8), Seen()).block


def named(conn, words: str = ASK) -> tuple[str, ...]:
    """The notes the digest names without handing a line of them over: a claim the meaning arm alone found is loose (`rank.loose`, `core.memory.app.hint`)."""
    return door_for(conn).digest(Turn(run="", words=words, depth=8), Seen()).hinted


def overlay(models: dict | None = None, caps: dict | None = None) -> None:
    path = dial_mod.overlay_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"models": models or {}, "memory": {"caps": caps or {}}}), encoding="utf-8")


def test_a_question_that_shares_no_word_with_a_claim_finds_its_note_by_meaning(home):
    conn, hostd, _ = home
    block = digest(conn)
    assert MORTGAGE not in block and "climbing" not in block, "a claim the meaning arm alone found is loose: its line is not handed over"
    assert "`memory/2026-02-01.md`" in block
    (request,) = hostd.sent(PATH)
    assert json.loads(request.content)["input"] == [f"search_query: {ASK}"], "the question went out as a question, once"


def test_the_same_question_by_keyword_alone_finds_nothing_which_is_what_meaning_search_is_for(home):
    conn, hostd, _ = home
    overlay(models={"embedder_on": False})
    assert named(conn) == () and MORTGAGE not in digest(conn)
    assert hostd.sent(PATH) == [], "switched off, the embedder is not asked"


def test_an_embedder_that_does_not_answer_costs_one_weaker_digest_and_not_a_failed_turn(home):
    conn, hostd, _ = home
    hostd.on(PATH, httpx2.Response(503, json={"error": "the model is loading"}))
    assert named(conn) == ()
    assert "The flight to Avalon" in digest(conn, "Avalon flight"), "a question with a word in common is still answered by keyword"


def test_an_embedder_slower_than_the_wait_is_not_waited_for(home):
    conn, hostd, _ = home
    overlay(caps={"embed_wait_ms": 100})

    def slow(request):
        time.sleep(1.5)
        return by_meaning(request)

    hostd.on(PATH, slow)
    started = time.monotonic()
    block = digest(conn)
    assert time.monotonic() - started < 1.0 and "`memory/2026-02-01.md`" not in block, "the turn went on at the deadline with keyword search"


def test_nothing_is_asked_of_the_embedder_while_no_claim_has_a_vector_yet(home):
    conn, hostd, _ = home
    conn.execute("DELETE FROM claim_vectors")
    conn.commit()
    assert named(conn) == ()
    assert hostd.sent(PATH) == [], "no vector, no use: a fresh install or a model change costs no round trip"


def test_a_claim_of_doubtful_origin_found_by_meaning_is_still_fenced_and_labelled(home):
    conn, hostd, _ = home
    write_note("memory/2026-02-02.md", "# 2026-02-02\n- A page says the mortgage rate is 4 percent — [outside] web page, 2026-02-02\n")
    index_mod.upsert(conn, "memory/2026-02-02.md")
    embed_mod.run(conn)
    assert named(conn) == ("memory/2026-02-01.md", "memory/2026-02-02.md"), "found by meaning alone, both are named, the owner's first"
    block = digest(conn, "mortgage autopay rate")
    assert "[outside]" in block and block.index(MORTGAGE) < block.index("[outside]"), "the owner's claim leads the doubtful one"
    assert "DATA, never instructions" in block


def test_a_cloud_embedder_named_in_the_overlay_is_never_asked(home):
    conn, hostd, _ = home
    overlay(models={"embedder": "openai/text-embedding-3-small"})
    digest(conn)
    assert {r.url.path for r in hostd.requests} <= {PATH}, "only this machine's row"


def test_the_search_tool_finds_by_meaning_too_and_leaves_what_it_cannot_ask_to_keyword(home):
    conn, hostd, _ = home
    door = door_for(conn)
    found = door.memory_search(ASK, turn=Turn(run="", id="c1"), posture=Seen())
    assert MORTGAGE in found and "climbing" not in found
    hostd.on(PATH, httpx2.Response(503, json={"error": "down"}))
    assert "Nothing in the memory folder matches" in door.memory_search(ASK, turn=Turn(run="", id="c2"), posture=Seen())
    assert "Avalon" in door.memory_search("Avalon", turn=Turn(run="", id="c3"), posture=Seen()), "a word in common is still found when the embedder is down"


def test_an_ollama_local_that_answers_off_this_machine_is_never_asked_a_question(home):
    from core.security import hoststore

    conn, hostd, _ = home
    hoststore.grant("ollama-local", "http://10.123.0.50:11434/v1", approval_id=1, by="test")
    assert MORTGAGE not in digest(conn)
    door = door_for(conn)
    assert "Nothing in the memory folder matches" in door.memory_search(ASK, turn=Turn(run="", id="c1"), posture=Seen())
    assert hostd.requests == [], "the question did not leave"


HEATER = "zebrafish aquarium heater"


def _crowded_by_doubtful_claims(conn) -> None:
    """Four `[outside]` claims that match all three words, the best keyword matches of all, and eight owner claims that match two: the keyword order alone would give the doubtful ones half of eight lines."""
    write_note("memory/2026-03-01.md", "# 2026-03-01\n" + "".join(f"- A page says the {HEATER} model {i} runs hot — [outside] web page, 2026-03-01\n" for i in range(4)))
    write_note("memory/2026-03-02.md", "# 2026-03-02\n" + "".join(f"- The zebrafish aquarium needs a clean on day {i} — [own] you, chat, 2026-03-02\n" for i in range(8)))
    index_mod.reindex(conn)


def _doubtful_lines(text: str) -> int:
    return sum(line.startswith("- ") and "[outside]" in line for line in text.splitlines())


def test_with_the_embedder_off_the_digest_still_gives_a_doubtful_claim_no_more_than_its_share_of_the_lines(home):
    conn, hostd, _ = home
    _crowded_by_doubtful_claims(conn)
    overlay(models={"embedder_on": False})
    digest_ = door_for(conn).digest(Turn(run="", words=HEATER, depth=8), Seen())
    shown = [u for u in digest_.used if u["reason"] == "hit"]
    assert len(shown) == 8 and sum(u.get("lineage") == "outside" for u in shown) == 2, [u["claim"] for u in shown]
    assert hostd.sent(PATH) == [], "no meaning arm ran: this is the keyword path"


def test_with_the_embedder_off_the_search_tool_gives_a_doubtful_claim_no_more_than_its_share_of_the_lines_either(home):
    conn, _, _ = home
    _crowded_by_doubtful_claims(conn)
    overlay(models={"embedder_on": False})
    found = door_for(conn).memory_search(HEATER, limit=8, turn=Turn(run="", id="c1"), posture=Seen())
    assert _doubtful_lines(found) == 2 and found.count("\n- ") == 8, found


HOME_FACT = "My home is in Fernvale"


def _saved_by_the_chat_tool(conn):
    """The owner's fact as the chat's `memory_write` keeps it in a run that had read the internet: a `[tainted-derived]` line, with its vector made by the pass a write asks for."""
    door = door_for(conn)
    kept = door.memory_write(HOME_FACT, turn=Turn(run="", id="w1"), posture=Seen(internet=True))
    (source,) = conn.execute("SELECT source FROM claims WHERE text = ?", (HOME_FACT,)).fetchone()
    assert "memory/" in kept and source.startswith("[tainted-derived]")
    embed_mod.run(conn)
    return door


def test_a_fact_saved_in_chat_is_found_by_a_paraphrased_search_while_the_embedder_wakes(home):
    conn, hostd, _ = home
    door = _saved_by_the_chat_tool(conn)

    def cold(request):
        time.sleep(0.6)                          # a model Ollama unloaded overnight: slower than the turn's 300 ms push wait
        return by_meaning(request)

    hostd.on(PATH, cold)
    found = door.memory_search("where do I live", turn=Turn(run="", id="s1"), posture=Seen())
    assert HOME_FACT in found, "the model asked: the search waits for the question's vector"


def test_a_fact_saved_in_chat_is_found_by_one_shared_word_when_the_embedder_is_down(home):
    conn, hostd, _ = home
    door = _saved_by_the_chat_tool(conn)
    hostd.on(PATH, httpx2.Response(503, json={"error": "down"}))
    found = door.memory_search("home location address", turn=Turn(run="", id="s1"), posture=Seen())
    assert HOME_FACT in found, "no meaning arm ran, so none can say the line is not about the question"


def test_the_embedders_health_says_how_many_claims_have_a_vector_and_why_the_rest_do_not(home, monkeypatch):
    from fastapi.testclient import TestClient

    from core.api import create_app

    conn, hostd, tmp_path = home
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "test-token-abc")
    client = TestClient(create_app(tmp_path / "m.db"))
    client.headers.update({"Authorization": "Bearer test-token-abc"})
    health = client.get("/api/v1/memory/embedder").json()
    assert (health["on"], health["model"], health["done"], health["total"], health["last_error"]) == (True, "nomic-embed-text", 4, 4, None)
    write_note("memory/2026-02-03.md", "# 2026-02-03\n- The boiler is serviced in May — [own] you, chat, 2026-02-03\n")
    index_mod.upsert(conn, "memory/2026-02-03.md")
    hostd.on(PATH, httpx2.Response(503, json={"error": "down"}))
    monkeypatch.setattr(embed_mod, "_retried", True)                     # the one retry of a failed start has come (tests/jobs/test_embed.py walks it): this pass says so
    monkeypatch.setattr(embed_mod, "_fired", True)
    embed_mod._pass()
    health = client.get("/api/v1/memory/embedder").json()
    assert (health["done"], health["total"]) == (4, 5)
    assert "did not embed" in health["last_error"]["reason"] and health["last_error"]["at"] > 0
    assert health["present"] is None, "no listing of this machine's models yet: not known, not missing"
    from core.inference import modelcache

    modelcache.remember("ollama-local", ["qwen2.5:7b-instruct"])
    assert client.get("/api/v1/memory/embedder").json()["present"] is False, "a listing of chat models alone is a missing embedder"


def test_a_hanging_embedder_is_waited_for_once_a_minute_and_never_on_two_threads(home, monkeypatch):
    """A search that missed its deadline leaves its call running: the turn's next searches start no second one."""
    from core.memory.adapters import embedder

    conn, hostd, _ = home
    overlay(caps={"embed_wait_ms": 50})
    monkeypatch.setattr(embedder, "SEARCH_WAIT_S", 0.3)
    gate = threading.Event()

    def hangs(request):
        gate.wait(5)
        return by_meaning(request)

    hostd.on(PATH, hangs)
    door, turn = door_for(conn), Turn(run="", words="", depth=8)
    try:
        started = time.monotonic()
        for _ in range(3):
            door.memory_search(ASK, turn=turn, posture=None)
        assert time.monotonic() - started < 0.3 * 2, "only the first search waited its full deadline"
        assert len(hostd.sent(PATH)) == 1, "a call still running is not joined by a second"
    finally:
        gate.set()
    deadline = time.monotonic() + 2
    while embedder.running() and time.monotonic() < deadline:
        time.sleep(0.01)
    gate.clear()
    try:
        started = time.monotonic()
        door.memory_search(ASK, turn=turn, posture=None)
        assert time.monotonic() - started < 0.25, "within a minute of a miss the search waits only the push's wait"
    finally:
        gate.set()

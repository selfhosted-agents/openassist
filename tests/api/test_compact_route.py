"""`POST /api/v1/sessions/{id}/compact`: the owner's `/compact` calls the same engine the loop does."""

from __future__ import annotations

import json

import pytest

from core.compaction.adapters import route as route_mod
from core.compaction.domain import checkpoint
from core.inference import model as model_mod
from core.sessions import blocks as blocks_mod
from core.sessions import store as sessions_mod
from tests.compaction.fakes import Stub

FILLER = "and some more detail about the matter at hand " * 80


class _Client:
    """A `ModelClient` that answers every request with one checkpoint and records what it was sent."""

    provider = "stub"

    def __init__(self, text="## Objective\nthe owner's reports\n## Done\n1. ran bash [tool: bash]"):
        self.text, self.sent = text, []

    def chat(self, messages, **kwargs):
        self.sent.append((list(messages), kwargs))
        return model_mod.ChatResult(text=self.text, model="stub-small", provider="stub", tokens_in=40, tokens_out=12)


def _chat(conn, session_id: str, turns: int, *, tools: bool = True, start: int = 0) -> None:
    """`turns` questions the way the console and a run write them: the thread rows, and the run's blocks (the question, a tool round, the answer), each with its codeword."""
    for i in range(start, start + turns):
        trace = f"t-{i}"
        asked = sessions_mod.append(conn, session_id, "user", f"remember CODEWORD-{i} {FILLER}")
        keeper = blocks_mod.Keeper(conn, session_id, trace, asked.id)
        keeper.add({"role": "user", "content": f"remember CODEWORD-{i} {FILLER}"})
        if tools:
            keeper.add({"role": "assistant", "content": "", "tool_calls": [{"id": f"call_{i}", "type": "function", "function": {"name": "bash", "arguments": json.dumps({"command": f"grep CODEWORD-{i}"})}}]})
            keeper.add({"role": "tool", "tool_call_id": f"call_{i}", "name": "bash", "content": f"found CODEWORD-{i} {FILLER}"})
        keeper.add({"role": "assistant", "content": f"noted CODEWORD-{i} {FILLER}"})
        sessions_mod.append(conn, session_id, "assistant", f"noted CODEWORD-{i} {FILLER}", trace_id=trace, status="ok")


def _model(conn, monkeypatch, client):
    monkeypatch.setattr(model_mod, "client_for", lambda role="chat", **kw: client)
    monkeypatch.setattr(model_mod, "chat_model", lambda: ("stub", "stub-small"))


@pytest.mark.parametrize("status", ["running", "queued", "needs_approval", "needs_spec"])
def test_a_live_or_parked_run_refuses_the_compaction(wired, status):
    """A resume rewrites its pause bubble IN PLACE, and drawing the divider now could bury that bubble inside the folded span before the answer ever lands in it."""
    client, conn = wired
    session_id = sessions_mod.create(conn, title="compact test").id
    _chat(conn, session_id, 10)
    conn.execute("INSERT INTO runs (trace_id, conversation_id, started_ts, task, ns, tier, adapter, status) VALUES ('busy-run', ?, 1, 'x', 'work', 'mid', 'ollama', ?)", (session_id, status))
    conn.commit()

    resp = client.post(f"/api/v1/sessions/{session_id}/compact")
    assert resp.status_code == 409 and resp.json()["error"] == "busy" and "current turn" in resp.json()["detail"]
    assert conn.execute("SELECT COUNT(*) FROM compaction_records").fetchone()[0] == 0


def test_no_such_session_is_a_404(wired):
    assert wired[0].post("/api/v1/sessions/nope/compact").status_code == 404


def test_a_short_chat_reports_nothing_to_compact_and_writes_nothing(wired, monkeypatch):
    client, conn = wired
    _model(conn, monkeypatch, _Client())
    session_id = sessions_mod.create(conn, title="compact test").id
    _chat(conn, session_id, 1, tools=False)
    rows = len(sessions_mod.messages_of(conn, session_id))

    body = client.post(f"/api/v1/sessions/{session_id}/compact").json()
    assert body["compacted"] is False and body["reason"] == "nothing to compact" and body["trigger"] == "manual" and body["before"] == body["after"] and "trace_id" not in body
    assert len(sessions_mod.messages_of(conn, session_id)) == rows
    assert conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0 and conn.execute("SELECT COUNT(*) FROM run_blocks WHERE kind = 'snapshot'").fetchone()[0] == 0


def test_a_chat_too_short_for_a_smaller_summary_says_so_with_its_size_and_asks_nobody(wired, monkeypatch):
    """A codename and eight notes of about 145 tokens each. The owner's rows stay whole, so a summary would replace about nothing and could not
    be smaller: /compact answers "too short" with what it would replace, before any run or model call."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "bench"))
    try:
        from turn_bench import _PASSAGE
    finally:
        sys.path.pop(0)
    client, conn = wired
    stub = _Client()
    _model(conn, monkeypatch, stub)
    session_id = sessions_mod.create(conn, title="compact test").id
    for n, said in enumerate(["For this chat only: the project codename is Bluefinch. Reply ok.", *(_PASSAGE.format(n=n) for n in range(1, 9))]):
        sessions_mod.append(conn, session_id, "user", said)
        sessions_mod.append(conn, session_id, "assistant", "ok", trace_id=f"t-{n}", status="ok")

    body = client.post(f"/api/v1/sessions/{session_id}/compact", json={"instructions": "keep the project codename"}).json()
    assert body["compacted"] is False and body["reason"] == "too short" and 0 <= body["folded"] < 2_000 and "trace_id" not in body
    assert not stub.sent and conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0


def test_with_no_model_to_ask_it_says_so_and_changes_nothing(wired, monkeypatch):
    client, conn = wired

    def none(*a, **k):
        raise model_mod.ModelUnavailable("no model")

    monkeypatch.setattr(model_mod, "client_for", none)
    session_id = sessions_mod.create(conn, title="compact test").id
    _chat(conn, session_id, 10)
    body = client.post(f"/api/v1/sessions/{session_id}/compact").json()
    assert body["compacted"] is False and body["reason"] == "no summariser"


def test_a_tool_heavy_chat_is_compacted_by_the_engine_with_the_tool_calls_in_the_request_one_snapshot_one_divider_and_one_record(wired, monkeypatch):
    client, conn = wired
    stub = _Client()
    _model(conn, monkeypatch, stub)
    session_id = sessions_mod.create(conn, title="compact test").id
    _chat(conn, session_id, 12)

    resp = client.post(f"/api/v1/sessions/{session_id}/compact")
    body = resp.json()
    assert resp.status_code == 200 and body["compacted"] is True and body["trigger"] == "manual" and body["before"] > body["after"] and body["trace_id"] and "message_id" in body

    request = stub.sent[0][0]
    assert any(c["function"]["name"] == "bash" for m in request if m.get("tool_calls") for c in m["tool_calls"]), "the summariser sees the tool calls, which the old route's words-only input never did"
    assert request[-1]["role"] == "user" and request[-1]["content"].startswith("Stop here.")

    run = conn.execute("SELECT status, adapter FROM runs WHERE trace_id = ?", (body["trace_id"],)).fetchone()
    assert run["status"] == "ok" and run["adapter"] == "compact"
    record = json.loads(conn.execute("SELECT record FROM compaction_records").fetchone()["record"])
    assert (record["rung"], record["caller"], record["outcome"]) == ("summary", "manual", "summarised") and record["after"] < record["before"]
    assert conn.execute("SELECT COUNT(*) FROM events WHERE trace_id = ? AND kind = 'model_call'", (body["trace_id"],)).fetchone()[0] == 1, "one model call, one row"
    assert conn.execute("SELECT units FROM events WHERE trace_id = ? AND kind = 'model_call'", (body["trace_id"],)).fetchone()["units"] > 0

    divider = sessions_mod.message(conn, session_id, body["message_id"])
    assert divider.kind == "compaction" and divider.role == "assistant" and divider.compaction_boundary_id and "the owner's reports" in divider.content

    seen = " ".join(str(m["content"]) for m in sessions_mod.history_without(conn, session_id, None))
    assert seen.count(checkpoint.SUMMARY_OPEN) == 1 and "the owner's reports" in seen, "the replay starts from the snapshot; the divider is not replayed beside it"
    assert "CODEWORD-11" in seen and "noted CODEWORD-2 " not in seen and "found CODEWORD-2 " not in seen, "the newest turn is whole, a middle one's answer and tool output are folded"
    assert "remember CODEWORD-10 " in seen, "the owner's own rows stay real rows, as many as the budget holds"
    assert seen.count("noted CODEWORD-11") == 1, "the anchor run's own answer row is not replayed beside the snapshot that holds it"


def test_a_second_compaction_after_more_turns_updates_the_one_checkpoint_instead_of_stacking(wired, monkeypatch):
    client, conn = wired
    stub = _Client()
    _model(conn, monkeypatch, stub)
    session_id = sessions_mod.create(conn, title="compact twice").id
    _chat(conn, session_id, 12)
    assert client.post(f"/api/v1/sessions/{session_id}/compact").json()["compacted"] is True
    _chat(conn, session_id, 12, start=12)
    assert client.post(f"/api/v1/sessions/{session_id}/compact").json()["compacted"] is True

    assert "An earlier checkpoint is above. Update it" in stub.sent[1][0][-1]["content"]
    seen = " ".join(str(m["content"]) for m in sessions_mod.history_without(conn, session_id, None))
    assert seen.count(checkpoint.SUMMARY_OPEN) == 1 and "CODEWORD-23" in seen and "noted CODEWORD-12 " not in seen
    assert conn.execute("SELECT COUNT(*) FROM messages WHERE session_id = ? AND kind = 'compaction'", (session_id,)).fetchone()[0] == 2


def test_the_owners_words_after_compact_are_the_focus_of_the_one_request_and_are_stored_nowhere(wired):
    _, conn = wired
    session_id = sessions_mod.create(conn, title="compact test").id
    _chat(conn, session_id, 12)
    stub = Stub()
    done = route_mod.compact(conn, session_id, system={"role": "system", "content": "s"}, reserve=2_048, instructions="keep the report numbers", summariser=stub)
    assert done["compacted"] is True
    assert "FOCUS" in stub.requests[0][-1]["content"] and "keep the report numbers" in stub.requests[0][-1]["content"]
    stored = json.dumps([dict(r) for r in conn.execute("SELECT block FROM run_blocks")]) + " ".join(m.content for m in sessions_mod.messages_of(conn, session_id))
    assert "keep the report numbers" not in stored


def test_a_summary_that_does_not_come_out_smaller_is_told_in_the_slug_the_page_has_words_for(wired, monkeypatch):
    client, conn = wired
    _model(conn, monkeypatch, _Client(text="x" * 400_000))
    session_id = sessions_mod.create(conn, title="compact test").id
    _chat(conn, session_id, 12)
    body = client.post(f"/api/v1/sessions/{session_id}/compact").json()
    assert body["compacted"] is False and body["reason"] == "not-smaller"


def test_the_owners_words_after_slash_compact_ride_the_request_as_the_focus_and_are_stored_nowhere(wired, monkeypatch):
    """Over the wire: `POST .../compact` takes the words after `/compact` in its body ("/compact" in the LLD). They are in the one request and in no row of the conversation."""
    client, conn = wired
    stub = _Client()
    _model(conn, monkeypatch, stub)
    session_id = sessions_mod.create(conn, title="compact test").id
    _chat(conn, session_id, 12)

    body = client.post(f"/api/v1/sessions/{session_id}/compact", json={"instructions": "  keep the report numbers  "}).json()
    assert body["compacted"] is True
    last = stub.sent[0][0][-1]["content"]
    assert "FOCUS" in last and "keep the report numbers" in last
    stored = json.dumps([dict(r) for r in conn.execute("SELECT block FROM run_blocks")]) + " ".join(m.content for m in sessions_mod.messages_of(conn, session_id) if m.role == "user")
    assert "keep the report numbers" not in stored, "never the owner's words in the conversation: it is a note to the summariser"


def test_no_body_and_an_empty_one_are_a_plain_compact_and_a_focus_that_is_not_text_or_is_huge_is_refused(wired, monkeypatch):
    client, conn = wired
    stub = _Client()
    _model(conn, monkeypatch, stub)
    session_id = sessions_mod.create(conn, title="compact test").id
    _chat(conn, session_id, 12)
    assert client.post(f"/api/v1/sessions/{session_id}/compact", json={}).json()["compacted"] is True
    assert "FOCUS" not in stub.sent[0][0][-1]["content"]
    assert client.post(f"/api/v1/sessions/{session_id}/compact", json={"instructions": ["a list"]}).status_code == 422
    assert client.post(f"/api/v1/sessions/{session_id}/compact", json={"instructions": "x" * 5_000}).status_code == 422
    assert len(stub.sent) == 1, "a refused body asked nobody"


def test_the_manual_request_carries_the_conversations_own_tool_list_and_think_so_it_reads_the_cache_a_turn_wrote(wired, monkeypatch):
    """The summary request repeats the last normal call's tools and `think` and sets no `tool_choice`."""
    client, conn = wired
    stub = _Client()
    _model(conn, monkeypatch, stub)
    session_id = sessions_mod.create(conn, title="compact test").id
    _chat(conn, session_id, 12)
    assert client.post(f"/api/v1/sessions/{session_id}/compact").json()["compacted"] is True

    _, kwargs = stub.sent[0]
    names = [t["function"]["name"] for t in kwargs["tools"]]
    assert "bash" in names and names[-1] == "recall_output" and kwargs["think"] is None and "tool_choice" not in kwargs
    from core.agent import specs as toolspecs
    from core.agent import toolbox as tools_mod
    assert kwargs["tools"] == [*tools_mod.offered_specs(None), toolspecs.RECALL_SPEC]


def _held_request(conn, session_id: str, trace: str, *, tools, think=None, system="THE SYSTEM MESSAGE OF THE LAST CALL", parent=None, started=100) -> None:
    conn.execute("INSERT INTO runs (trace_id, conversation_id, parent_trace_id, started_ts, task, ns, tier, adapter, status) VALUES (?, ?, ?, ?, 'x', 'memory', 'mid', 'ollama', 'ok')",
                 (trace, session_id, parent, started))
    conn.execute("INSERT INTO checkpoints (trace_id, seq, kind, payload, ts) VALUES (?, 1, 'request', ?, 1)", (trace, json.dumps({"system": system, "tools": tools, "think": think})))
    conn.commit()


def test_the_manual_request_repeats_the_last_calls_system_message_tools_plugins_included_and_think(wired, monkeypatch):
    """A foreground turn offers the registry, `recall_output` and the plugins it loaded, and `think=False` on a retry; the summary request carries what the last call carried, or it misses the cache ("/compact" in the LLD)."""
    client, conn = wired
    stub = _Client()
    _model(conn, monkeypatch, stub)
    session_id = sessions_mod.create(conn, title="compact test").id
    _chat(conn, session_id, 12)
    plugin = {"type": "function", "function": {"name": "mcp__notes__read", "description": "read", "parameters": {"type": "object", "properties": {}}}}
    from core.agent import specs as toolspecs
    from core.agent import toolbox as tools_mod
    listed = [*tools_mod.offered_specs(None), toolspecs.RECALL_SPEC, plugin]
    _held_request(conn, session_id, "t-last", tools=listed, think=False)
    _held_request(conn, session_id, "t-child", tools=[plugin], think=None, parent="t-last", started=200)      # a reader fork's request is not the chat's

    assert client.post(f"/api/v1/sessions/{session_id}/compact").json()["compacted"] is True
    sent, kwargs = stub.sent[0]
    assert kwargs["tools"] == listed and kwargs["think"] is False and sent[0] == {"role": "system", "content": "THE SYSTEM MESSAGE OF THE LAST CALL"}


def test_a_conversation_with_no_recorded_request_is_asked_with_the_registry_and_the_cheap_system_message(wired, monkeypatch):
    client, conn = wired
    stub = _Client()
    _model(conn, monkeypatch, stub)
    session_id = sessions_mod.create(conn, title="compact test").id
    _chat(conn, session_id, 12)
    assert client.post(f"/api/v1/sessions/{session_id}/compact").json()["compacted"] is True
    _, kwargs = stub.sent[0]
    assert kwargs["think"] is None and [t["function"]["name"] for t in kwargs["tools"]][-1] == "recall_output"


def test_a_pass_that_wrote_no_checkpoint_leaves_no_divider_even_when_an_earlier_one_is_in_the_conversation(wired, monkeypatch):
    """The divider is the checkpoint a pass WROTE."""
    from core.compaction.app import engine
    from core.compaction.domain.record import CompactionRecord

    _, conn = wired
    session_id = sessions_mod.create(conn, title="compact twice").id
    _chat(conn, session_id, 12)
    old = checkpoint.summary_message("## Objective\nOLD-CHECKPOINT", "", sentinel=False)
    cleared = CompactionRecord(rung="clear", outcome="cleared", caller="manual", trigger=23_040, window=32_768, basis="estimate", before=9_000, after=4_000, freed=5_000)
    monkeypatch.setattr(route_mod.engine, "run", lambda request, summariser, prefix=None: engine.Result([request.messages[0], old, request.messages[-1]], cleared))

    done = route_mod.compact(conn, session_id, system={"role": "system", "content": "s"}, reserve=2_048, summariser=Stub())

    assert done["compacted"] is True and done["before"] > done["after"] and "message_id" not in done
    assert conn.execute("SELECT COUNT(*) FROM messages WHERE session_id = ? AND kind = 'compaction'", (session_id,)).fetchone()[0] == 0


def test_the_summariser_the_owner_chose_is_built_with_the_budget_so_a_metered_pick_can_run(wired, monkeypatch):
    """`admission` refuses a metered provider whose budget is not established, which would leave the role naming a model that never runs."""
    from core.compaction.adapters import loop as loop_adapter
    from core.settings.budget import budget_remaining

    client, conn = wired
    stub, built = _Client(), []
    monkeypatch.setattr(model_mod, "chat_model", lambda: ("stub", "stub-small"))
    monkeypatch.setattr(model_mod, "client_for", lambda role="chat", **kw: built.append((role, kw)) or stub)
    monkeypatch.setattr(loop_adapter.dial_mod, "current", lambda: type("D", (), {"summariser": lambda self: ("anthropic", "claude-small")})())
    session_id = sessions_mod.create(conn, title="compact budget").id
    _chat(conn, session_id, 12)

    assert client.post(f"/api/v1/sessions/{session_id}/compact").json()["compacted"] is True
    assert ("chat", {}) in built and ("chat", {"provider": "anthropic", "model": "claude-small", "budget_remaining_usd": budget_remaining(conn)}) in built

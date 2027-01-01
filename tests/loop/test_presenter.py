"""The presenter: a pure function of the record, never a model, never a forward."""

from __future__ import annotations

import json
import pytest

from core.agent.loop import presenter
from core.memory.door import FORGET_TOOL, NO_MATCH_ROW


def test_composing_takes_no_client_and_can_take_none():
    """Structural, and worth a test of its own: if `compose_run` ever grows a `client` argument."""
    import inspect

    params = set(inspect.signature(presenter.compose_run).parameters)
    assert "client" not in params and "model" not in params, 'compose_run can reach a model'


def test_a_paused_run_says_it_paused_before_it_says_anything_else():
    """A run that stopped for a human is the one state where the first six words matter."""
    out = presenter.compose_run({
        "status": "needs_approval", "model": "claude-sonnet-5", "adapter": "claude_code",
        "totals": {"events": 3, "model_calls": 2, "tool_calls": 1,
                   "cost": 0.033},
    })
    assert out.tldr.startswith("Paused for you")
    assert out.facts["status"] == "needs_approval"


def test_a_local_run_says_it_never_left_the_machine():
    out = presenter.compose_run({
        "status": "ok", "model": "qwen2.5:7b-instruct", "adapter": "provider:ollama-local",
        "calls_local": True,
        "totals": {"events": 1, "model_calls": 1, "tool_calls": 0,
                   "cost": 0.0007},
    })
    assert "without leaving this machine" in out.tldr
    assert out.facts["local_only"] is True


def test_an_adapter_that_looks_local_says_nothing_until_a_call_does():
    """The name `ollama-local` can be re-pointed at another host: with no recorded call the run is unsaid, never Local."""
    out = presenter.compose_run({
        "status": "ok", "model": "qwen2.5:7b-instruct", "adapter": "provider:ollama-local",
        "totals": {"events": 1, "model_calls": 1, "tool_calls": 0, "cost": 0.0007},
    })
    assert "without leaving this machine" not in out.tldr
    assert "through the plan" not in out.tldr
    assert out.facts["local_only"] is None


def test_a_run_whose_locality_is_unknown_does_not_claim_a_cloud_route():
    """No recorded calls and no adapter: nothing establishes where it went."""
    for run in ({"status": "ok", "calls_local": None},
                {"status": "ok", "adapter": "", "totals": {}}):
        out = presenter.compose_run(run)
        assert "through the plan" not in out.tldr
        assert "without leaving this machine" not in out.tldr
        assert out.facts["local_only"] is None
        assert out.tldr == "Answered by no model — nothing."


def _seed_mixed_run(db, trace_id: str):
    """A cloud call that failed over to the local model: `runs.adapter` names the last answering member."""
    db.execute(
        "INSERT INTO runs (trace_id, task, adapter, started_ts, status, ns, tier)"
        " VALUES (?, 'q', 'provider:ollama-local', 1, 'ok', 'work', 'cheap')",
        (trace_id,))
    for span_id, provider, model, status, on_machine in (
            ("s-cloud", "anthropic", "claude-sonnet-5", "error", 0),
            ("s-local", "ollama-local", "qwen2.5:7b-instruct", "ok", 1)):
        db.execute(
            "INSERT INTO events (trace_id, span_id, kind, ts, provider, model, status, on_machine)"
            " VALUES (?, ?, 'model_call', 2, ?, ?, ?, ?)",
            (trace_id, span_id, provider, model, status, on_machine))
    db.commit()


def test_a_cloud_call_then_a_local_fallback_is_not_called_local(db):
    """The calls' own providers beat the row's stamped adapter."""
    from core.views.reads import run_tree

    _seed_mixed_run(db, "t-mixed")
    out = presenter.compose_run(run_tree(db, "t-mixed"))
    assert out.facts["local_only"] is False
    assert "without leaving this machine" not in out.tldr


@pytest.mark.parametrize("on_machine,local_only", [
    (1, True),
    (0, False),       # `ollama-local` re-pointed at another host: every name reads local, the call left
    (None, None),     # a call nobody recorded leaves the run unsaid, not local
])
def test_a_run_is_local_only_by_what_its_recorded_calls_say(db, on_machine, local_only):
    from core.views.reads import run_tree

    _one_call_run(db, "t", on_machine)
    out = presenter.compose_run(run_tree(db, "t"))
    assert out.facts["local_only"] is local_only
    assert ("without leaving this machine" in out.tldr) is bool(local_only)


def _one_call_run(db, trace_id: str, on_machine: int | None):
    db.execute(
        "INSERT INTO runs (trace_id, task, adapter, started_ts, status, ns, tier)"
        " VALUES (?, 'q', 'provider:ollama-local', 1, 'ok', 'work', 'cheap')", (trace_id,))
    db.execute(
        "INSERT INTO events (trace_id, span_id, kind, ts, provider, model, status, on_machine)"
        " VALUES (?, 's1', 'model_call', 2, 'ollama-local', 'qwen2.5:7b-instruct', 'ok', ?)",
        (trace_id, on_machine))
    db.commit()


def test_the_routing_rule_identifiers_stay_in_the_detail():
    """`tier-from-spec(cheap)` is exactly the build vocabulary the owner asked not to be shown as an explanation."""
    out = presenter.compose_run({
        "status": "ok", "model": "haiku", "adapter": "claude_code",
        "reason": "personal at tier cheap via the claude CLI (haiku)",
        "rules_fired": ["tier-from-spec(cheap)", "cloud-model(haiku)"],
        "totals": {"events": 3, "model_calls": 3, "tool_calls": 0,
                   "cost": 0.033},
    })
    shown = out.tldr + " " + " ".join(c.body for c in out.sections)
    assert "tier-from-spec(" not in shown and "cloud-model(" not in shown
    assert "tier-from-spec(cheap)" in " ".join(c.detail for c in out.sections)


def _seed_memory_run(conn, trace_id: str, memory_used: list[dict], model: str | None = None) -> None:
    conn.execute(
        "INSERT INTO runs (trace_id, task, adapter, started_ts, status, ns, tier, memory_used, model)"
        " VALUES (?, 'q', 'claude', 1, 'ok', 'work', 'cheap', ?, ?)",
        (trace_id, json.dumps(memory_used), model))
    conn.commit()


def test_did_lines_counts_claims_and_distinct_files_separately(db):
    """`runs.memory_used` is one item per claim LINE, several of which can share one file."""
    _seed_memory_run(db, "t-claims", [
        {"path": "memory/2026-09-01.md", "line_no": 3, "claim": "a fact", "bytes": 20,
         "reason": "hit"},
        {"path": "memory/2026-09-01.md", "line_no": 5, "claim": "another fact", "bytes": 15,
         "reason": "hit"},
        {"path": "memory/2026-08-30.md", "line_no": 1, "claim": "a third fact", "bytes": 10,
         "reason": "hit"},
    ])
    assert presenter.did_lines(db, "t-claims") == ["sent 3 claims from 2 notes"]


def test_did_lines_does_not_count_the_head_cut_as_a_claim(db):
    """The `reason: "head"` item is `MEMORY.md`'s own byte prefix, not a claim line."""
    _seed_memory_run(db, "t-head", [
        {"path": "MEMORY.md", "line_no": 0, "claim": "", "bytes": 900, "reason": "head"},
        {"path": "memory/2026-09-01.md", "line_no": 2, "claim": "a fact", "bytes": 12,
         "reason": "hit"},
    ])
    assert presenter.did_lines(db, "t-head") == ["sent MEMORY.md and 1 claim from 1 note"]


def test_did_lines_on_the_head_alone_names_no_claim(db):
    _seed_memory_run(db, "t-head-only", [
        {"path": "MEMORY.md", "line_no": 0, "claim": "", "bytes": 900, "reason": "head"},
    ])
    assert presenter.did_lines(db, "t-head-only") == ["sent MEMORY.md"]


def test_did_lines_reads_one_claim_from_one_note_in_the_singular(db):
    _seed_memory_run(db, "t-one", [
        {"path": "memory/2026-09-01.md", "line_no": 2, "claim": "a fact", "bytes": 12,
         "reason": "hit"},
    ])
    assert presenter.did_lines(db, "t-one") == ["sent 1 claim from 1 note"]


def test_did_lines_names_the_model_the_memory_block_was_sent_to(db):
    _seed_memory_run(db, "t-model", [
        {"path": "memory/2026-09-01.md", "line_no": 2, "claim": "a fact", "bytes": 12,
         "reason": "hit"},
    ], model="unit-test-model")
    assert presenter.did_lines(db, "t-model") == ["sent 1 claim from 1 note to unit-test-model"]



def _seen_by_the_door(conn, trace_id: str, kind: str, *, namespace: str = "", paths: tuple[str, ...] = (), size: int = 10) -> None:
    """A `memory_access` row as the door writes it (`core.memory.adapters.access.record`)."""
    conn.execute("INSERT INTO memory_access (ts, run, turn, kind, tool, namespace, path, paths, line, text_hash, claim_id, bytes, posture) "
                 "VALUES (1, ?, 'c1', ?, ?, ?, '', ?, 0, '', '', ?, 'clean')",
                 (trace_id, kind, "digest" if kind == "digest" else "memory_search", namespace, json.dumps(list(paths)) if paths else "", size))
    conn.commit()


def _a_search(conn, trace_id: str) -> None:
    conn.execute("INSERT INTO events (trace_id, span_id, kind, ts, tool, status, allowed) VALUES (?, 'c1', 'tool_call', 1, 'memory_search', 'ok', 1)", (trace_id,))
    conn.commit()


def test_the_receipt_reads_the_mark_the_memory_door_writes():
    assert presenter._NO_MATCH_ROW == NO_MATCH_ROW
    assert presenter._FORGET_TOOL == FORGET_TOOL


def test_an_answer_that_searched_memory_and_found_nothing_says_so(db):
    """The turn's own search of the owner's words matched no note: the receipt says it looked, not nothing at all."""
    _seed_memory_run(db, "t-miss", [])
    _seen_by_the_door(db, "t-miss", "digest", namespace="no-match")
    assert presenter.did_lines(db, "t-miss") == ["searched your memory, nothing matched"]


@pytest.mark.parametrize("outcome, said", [("struck 1 standing 0 unread 0", []), ("no-match", ["Nothing matched; nothing was forgotten."]),
                                           ("struck 2 standing 1 unread 2", ["1 matching line could not be struck and still stands.",
                                                                             "2 matching lines could not be struck or read again."])])
def test_a_forget_is_never_answered_by_the_search_that_ran_after_the_strike(db, outcome, said):
    """The struck line is gone by the time the turn searches: "nothing matched" under "Forgot: …" would deny it."""
    from core.memory.factory import service

    _seed_memory_run(db, "t-forget", [])
    service(db).record_forget("t-forget", outcome, what="the boat", session_id="s1")
    _seen_by_the_door(db, "t-forget", "digest", namespace="no-match")
    assert presenter.did_lines(db, "t-forget") == said


def test_nothing_matched_follows_what_was_sent_and_a_run_with_no_row_says_nothing(db):
    _seed_memory_run(db, "t-head", [{"path": "MEMORY.md", "line_no": 0, "claim": "", "bytes": 900, "reason": "head"}])
    _seen_by_the_door(db, "t-head", "digest", namespace="no-match")
    assert presenter.did_lines(db, "t-head") == ["sent MEMORY.md", "searched your memory, nothing matched"]
    _seed_memory_run(db, "t-skip", [])
    _seen_by_the_door(db, "t-skip", "digest")                     # the turn did not search
    assert presenter.did_lines(db, "t-skip") == []


def test_a_memory_search_the_model_made_that_found_nothing_says_so_on_its_own_line(db):
    _seed_memory_run(db, "t-tool", [])
    _a_search(db, "t-tool")
    _seen_by_the_door(db, "t-tool", "search", size=40, namespace="no-match")
    assert presenter.did_lines(db, "t-tool") == ["searched your memory, nothing matched"]


def test_a_search_of_past_conversations_that_found_some_is_never_nothing_matched(db):
    """Conversation hits come back as `<note source="conversations">`, with no path: only the door's own mark says a search found nothing."""
    _seed_memory_run(db, "t-conv", [])
    _a_search(db, "t-conv")
    _seen_by_the_door(db, "t-conv", "search", size=400)
    assert not any("nothing matched" in line for line in presenter.did_lines(db, "t-conv"))


@pytest.mark.parametrize("why, rows, used", [
    ("a search handed a note over", [("search", {"paths": ("memory/2026-09-01.md",), "size": 300})], []),
    ("a search that failed said nothing", [("search", {"size": 0})], []),
    ("the digest handed a hit and the model's search was empty", [("search", {"size": 40})], [{"path": "memory/2026-09-01.md", "line_no": 2, "claim": "a fact", "bytes": 12, "reason": "hit"}]),
])
def test_it_never_says_nothing_matched_when_a_note_was_handed_over_or_the_search_said_nothing(db, why, rows, used):
    _seed_memory_run(db, "t-x", used)
    _a_search(db, "t-x")
    for kind, extra in rows:
        _seen_by_the_door(db, "t-x", kind, **extra)
    assert not any("nothing matched" in line for line in presenter.did_lines(db, "t-x")), why


def test_did_lines_say_how_many_of_a_tools_runs_failed_and_count_only_what_ran(db):
    """The footer is the ledger's: three shell runs, one failed, and a refused call that never ran is not counted."""
    for span, status, allowed in (("c1", "ok", 1), ("c2", "error", 1), ("c3", "ok", 1), ("c4", "denied", 0)):
        db.execute("INSERT INTO events (trace_id, span_id, kind, ts, tool, status, allowed) VALUES ('t-did', ?, 'tool_call', 1, 'bash', ?, ?)",
                   (span, status, allowed))
    db.commit()
    assert presenter.did_lines(db, "t-did") == ["ran a shell command ×3, 1 failed"]
    assert presenter.did_by_trace(db, ["t-did", "t-none"]) == {"t-did": ["ran a shell command ×3, 1 failed"]}


def _seed_failed_run(conn, trace_id: str, *, status: str = "error") -> None:
    conn.execute(
        "INSERT INTO runs (trace_id, task, adapter, started_ts, status, ns, tier, memory_used, model)"
        " VALUES (?, 'q', 'provider:ollama-local', 1, ?, 'work', 'cheap', ?, 'qwen3:4b')",
        (trace_id, status, json.dumps([{"path": "MEMORY.md", "reason": "head"}])))
    conn.commit()


@pytest.mark.parametrize("status", ["error", "refused"])
def test_a_turn_that_ended_before_any_request_left_does_not_say_it_sent_memory(db, status):
    """The doctor said "no connection opened; nothing was sent" while the thread said "sent MEMORY.md to qwen3:4b": the line is for a request that left."""
    _seed_failed_run(db, "t-never-left", status=status)
    assert presenter.did_lines(db, "t-never-left") == []


def test_a_failed_turn_whose_prompt_did_leave_still_says_what_it_sent(db):
    """A chain member that was sent the prompt and failed is a call that left (`SENT_STATUS`); a member passed over unasked is not."""
    _seed_failed_run(db, "t-left")
    db.execute("INSERT INTO events (trace_id, span_id, kind, ts, status, provider, model) VALUES ('t-left', 's1', 'model_skip', 1, 'failed', 'ollama-local', 'qwen3:4b')")
    _seed_failed_run(db, "t-passed")
    db.execute("INSERT INTO events (trace_id, span_id, kind, ts, status, provider, model) VALUES ('t-passed', 's2', 'model_skip', 1, 'skipped', 'ollama-local', 'qwen3:4b')")
    db.commit()
    assert presenter.did_lines(db, "t-left") == ["sent MEMORY.md to qwen3:4b"]
    assert presenter.did_lines(db, "t-passed") == []


def test_a_turn_that_ended_in_error_after_a_model_answered_still_says_what_it_sent(db):
    _seed_failed_run(db, "t-answered-then-failed")
    db.execute("INSERT INTO events (trace_id, span_id, kind, ts, status, provider, model) VALUES ('t-answered-then-failed', 's3', 'model_call', 1, 'ok', 'ollama-local', 'qwen3:4b')")
    db.commit()
    assert presenter.did_lines(db, "t-answered-then-failed") == ["sent MEMORY.md to qwen3:4b"]


def _closing_row(conn, trace_id: str, *, status: str = "error", timings: str | None = None) -> None:
    """The `model_call` row `AgentLoop._terminal` writes to close a run: no tokens, the run's ending as its status."""
    conn.execute("INSERT INTO events (trace_id, span_id, kind, ts, status, provider, model, on_machine, timings) VALUES (?, ?, 'model_call', 2, ?, 'ollama-local', 'qwen3:4b', 1, ?)",
                 (trace_id, f"end-{trace_id}", status, timings))
    conn.commit()


def test_the_row_that_closes_a_failed_turn_is_not_a_call_that_left_when_it_says_the_prompt_never_did(db):
    """Every failed turn ends on a `model_call` row of status `error`, so counting that row as a call said "sent MEMORY.md" over a request that never left."""
    _seed_failed_run(db, "t-closed-unsent")
    _closing_row(db, "t-closed-unsent", timings='{"sent":false}')
    _seed_failed_run(db, "t-closed-sent")
    _closing_row(db, "t-closed-sent")                                    # a lone model that failed after it was sent the prompt: its ending is the only record
    _seed_failed_run(db, "t-closed-odd")
    _closing_row(db, "t-closed-odd", timings="not json")                  # a row nobody can read says nothing, so it stays a call, as it was
    assert presenter.did_lines(db, "t-closed-unsent") == []
    assert presenter.did_lines(db, "t-closed-sent") == ["sent MEMORY.md to qwen3:4b"]
    assert presenter.did_lines(db, "t-closed-odd") == ["sent MEMORY.md to qwen3:4b"]


def test_a_member_that_was_sent_the_prompt_still_says_it_when_the_ending_says_nothing_left(db):
    """The ending is bookkeeping: a member the chain sent the prompt to is its own row, and the sentence counts it."""
    _seed_failed_run(db, "t-mixed")
    db.execute("INSERT INTO events (trace_id, span_id, kind, ts, status, provider, model) VALUES ('t-mixed', 's9', 'model_skip', 1, 'failed', 'ollama-local', 'qwen3:4b')")
    _closing_row(db, "t-mixed", timings='{"sent":false}')
    assert presenter.did_lines(db, "t-mixed") == ["sent MEMORY.md to qwen3:4b"]


def test_a_connectors_tool_is_named_by_its_connectors_title_and_never_by_its_wire_name(db):
    for span, tool in (("c1", "mcp__filesystem__read_text_file"), ("c2", "mcp__filesystem__read_text_file"), ("c3", "mcp__google-workspace__get_message"), ("c4", "frobnicate")):
        db.execute("INSERT INTO events (trace_id, span_id, kind, ts, tool, status, allowed) VALUES ('t-mcp', ?, 'tool_call', 1, ?, 'ok', 1)", (span, tool))
    db.commit()
    lines = presenter.did_lines(db, "t-mcp")
    assert lines == ["used Filesystem: read text file ×2", "used Google Workspace: get message", "used frobnicate"]
    assert "mcp__" not in " ".join(lines)

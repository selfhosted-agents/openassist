"""What a conversation you came back to still knows about itself."""

from __future__ import annotations

import json

import pytest

from tests.doubles import fresh_db
from core.outcome import of as outcome_of
from core.sessions import transcript as mod


@pytest.fixture()
def db(tmp_path):
    conn = fresh_db(tmp_path / "openassist.db")
    yield conn
    conn.close()


def _span(conn, trace_id: str, *, ts: int, kind: str = "tool_call", tool: str = "Bash",
          model: str | None = None, provider: str = "ollama-local", allowed: int = 1,
          latency_ms: int = 12, span_id: str | None = None,
          input_summary: str | None = None, on_machine: int | None = None) -> None:
    conn.execute(
        "INSERT INTO events (trace_id, span_id, ts, kind, provider, model, tool, allowed, outcome, "
        "latency_ms, tokens_in, tokens_out, input_summary, on_machine) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (trace_id, span_id or f"s{ts}", ts, kind, provider, model, tool, allowed,
         outcome_of(allowed, None).value if kind == "tool_call" else None,
         latency_ms, 10, 3, input_summary, on_machine))
    conn.commit()


def test_a_turn_with_no_work_is_an_empty_answer_not_a_missing_key(db):
    assert mod.work_by_trace(db, []) == {}
    assert mod.work_by_trace(db, ["never-ran"]) == {}


def test_the_steps_come_back_in_the_order_they_happened(db):
    """The timestamp is the whole point."""
    _span(db, "t1", ts=300, tool="Write")
    _span(db, "t1", ts=100, tool="Read")
    _span(db, "t1", ts=200, tool="Grep")

    got = mod.work_by_trace(db, ["t1"])["t1"]
    assert [line["tool"] for line in got] == ["Read", "Grep", "Write"]
    assert [line["ts"] for line in got] == [100, 200, 300]


def test_two_conversations_do_not_pour_into_each_other(db):
    _span(db, "t1", ts=100, tool="Read")
    _span(db, "t2", ts=110, tool="Write")

    got = mod.work_by_trace(db, ["t1", "t2"])
    assert [line["tool"] for line in got["t1"]] == ["Read"]
    assert [line["tool"] for line in got["t2"]] == ["Write"]


def test_where_it_ran_is_derived_here_and_not_in_the_browser(db):
    """`local` is a routing fact the server recorded on the row (`events.on_machine`, what the admission gate
    measured)."""
    _span(db, "t1", ts=100, kind="model_call", tool=None, model="qwen2.5:7b",
          provider="ollama-local", on_machine=1)
    _span(db, "t1", ts=200, kind="model_call", tool=None, model="opus", provider="anthropic", on_machine=0)
    _span(db, "t1", ts=300, kind="model_call", tool=None, model="qwen2.5:7b", provider="ollama-local")

    got = mod.work_by_trace(db, ["t1"])["t1"]
    assert got[0].get("local") is True
    assert "local" not in got[2], "a row that recorded nothing is not Stayed, whatever its slug says"
    assert got[1].get("local") is False, 'a call that recorded it left says `local: false`'


def test_a_calls_first_word_survives_the_reload_where_a_live_span_and_a_stored_step_keep_it(db):
    """`timings.ttft_ms` is what the receipt's "First word" line reads, so a reloaded turn says the same as the one watched."""
    _span(db, "t1", ts=100, kind="model_call", tool=None, model="qwen2.5:7b")
    _span(db, "t1", ts=200, kind="model_call", tool=None, model="qwen2.5:7b")
    _span(db, "t1", ts=300, kind="model_call", tool=None, model="qwen2.5:7b")
    db.execute("UPDATE events SET timings = ? WHERE ts = 100", (json.dumps({"ttft_ms": 1800, "context_tokens": {"tools": 5}}),))
    db.execute("UPDATE events SET timings = ? WHERE ts = 200", ("not json",))
    db.commit()

    got = mod.work_by_trace(db, ["t1"])["t1"]
    assert got[0]["timings"] == {"ttft_ms": 1800}, "only the first word, not the rest of the row's timings"
    assert "timings" not in got[1] and "timings" not in got[2], "an unreadable or absent figure is no figure"


def test_the_receipts_context_and_rebuilds_survive_the_reload(db):
    """"Context 65% · 1 rebuild" is read off the turn's model calls: the window each call recorded."""
    _span(db, "t1", ts=100, kind="model_call", tool=None, model="qwen2.5:7b", span_id="a")
    _span(db, "t1", ts=200, kind="model_call", tool=None, model="qwen2.5:7b", span_id="b")
    _span(db, "t1", ts=300, kind="model_call", tool=None, model="qwen2.5:7b", span_id="c")
    db.execute("UPDATE events SET timings = ? WHERE span_id = 'a'", (json.dumps({"ttft_ms": 1800, "context_window": 32_768, "context_tokens": {"tools": 5}}),))
    db.execute("UPDATE events SET timings = ? WHERE span_id = 'b'", (json.dumps({"context_window": "wide"}),))
    record = {"rung": "summary", "outcome": "summarised", "caller": "auto", "trigger": 23_040, "window": 32_768, "before": 24_000, "after": 16_000, "freed": 8_000, "summary": "SECRET WORDS " * 500,
              "summariser": {"model": "m"}}
    db.execute("INSERT INTO compaction_records (span_id, trace_id, record) VALUES ('b', 't1', ?)", (json.dumps(record),))
    db.execute("INSERT INTO compaction_records (span_id, trace_id, record) VALUES ('c', 't1', 'not json')")
    db.commit()

    a, b, c = mod.work_by_trace(db, ["t1"])["t1"]
    assert a["timings"] == {"ttft_ms": 1800, "context_window": 32_768, "context_size": 10}, "the first word, the window and the size, not the rest of the row's timings"
    assert "timings" not in b and "timings" not in c, "a window that is not a number is no figure"
    assert b["compaction"] == {"rung": "summary", "outcome": "summarised", "caller": "auto", "trigger": 23_040, "window": 32_768, "before": 24_000, "after": 16_000, "freed": 8_000}
    assert "compaction" not in a and "compaction" not in c, "no pass, and a record that does not read, are none"


def test_the_context_share_is_of_the_size_the_trigger_read_after_the_reload_too(db):
    """"Context" is the request's size as the compaction trigger read it (`timings.context_size`)."""
    for span in "ab":
        _span(db, "t1", ts=100, kind="model_call", tool=None, model="m", span_id=span)
    db.execute("UPDATE events SET tokens_in = 205452, cache_read = 6471")
    for span, filed in (("a", {"context_size": 140_108}), ("b", {})):
        db.execute("UPDATE events SET timings = ? WHERE span_id = ?", (json.dumps({"context_window": 200_000, "context_tokens": {"history": 65_054}, **filed}), span))
    db.commit()
    a, b = mod.work_by_trace(db, ["t1"])["t1"]
    assert a["timings"] == b["timings"] == {"context_window": 200_000, "context_size": 2 * 65_054 + 10_000}


def test_what_was_sent_by_section_survives_the_reload_whole_or_not_at_all(db):
    """The receipt's "What was sent" reads the call's own breakdown (`timings.context_tokens`); one with a part that is not a count is none."""
    for span in "ab":
        _span(db, "t1", ts=100, kind="model_call", tool=None, model="m", span_id=span)
    sent = {"persona": 800, "memory": 120, "system": 300, "history": 40, "results": 0, "schemas": 1900}
    for span, parts in (("a", sent), ("b", {**sent, "memory": "lots"})):
        db.execute("UPDATE events SET timings = ? WHERE span_id = ?", (json.dumps({"context_window": 32_768, "context_size": 3_160, "context_tokens": parts}), span))
    db.commit()
    a, b = mod.work_by_trace(db, ["t1"])["t1"]
    assert a["timings"]["context_tokens"] == sent and "context_tokens" not in b["timings"]
    from types import SimpleNamespace

    from core.agent.context.sections import tokens_by_section
    assert tuple(tokens_by_section([], SimpleNamespace(persona="", memory=""))) == mod.SECTIONS


def test_a_window_that_was_assumed_says_so_after_the_reload_and_only_on_the_exact_claim(db):
    """The receipt draws no share of a window nobody knew: the reloaded turn keeps `context_assumed: true` and nothing a text could pass off as it."""
    for span in "abcd":
        _span(db, "t1", ts=100, kind="model_call", tool=None, model="m", span_id=span)
    for span, timings in (("a", {"context_window": 32_768, "context_assumed": True}), ("b", {"context_window": 32_768, "context_assumed": 1}),
                          ("c", {"context_window": 32_768, "context_assumed": "true"}), ("d", {"context_window": 200_000, "context_assumed": False})):
        db.execute("UPDATE events SET timings = ? WHERE span_id = ?", (json.dumps(timings), span))
    db.commit()
    a, b, c, d = mod.work_by_trace(db, ["t1"])["t1"]
    assert a["timings"] == {"context_window": 32_768, "context_assumed": True}
    assert b["timings"] == {"context_window": 32_768} and c["timings"] == {"context_window": 32_768} and d["timings"] == {"context_window": 200_000}


def test_a_call_that_reported_no_usage_says_so_after_the_reload_and_only_on_the_exact_claim(db):
    """The receipt's "usage not reported" and the cache-miss count leave a call out only on `usage_reported: false`: a reloaded turn keeps that and nothing a text could pass off as it."""
    for span in "abcd":
        _span(db, "t1", ts=100, kind="model_call", tool=None, model="m", span_id=span)
    for span, timings in (("a", {"usage_reported": False, "ttft_ms": 30}), ("b", {"usage_reported": True}), ("c", {"usage_reported": 0}), ("d", {"usage_reported": "false"})):
        db.execute("UPDATE events SET timings = ? WHERE span_id = ?", (json.dumps(timings), span))
    db.commit()
    a, b, c, d = mod.work_by_trace(db, ["t1"])["t1"]
    assert a["timings"] == {"ttft_ms": 30, "usage_reported": False}
    assert "timings" not in b and "timings" not in c and "timings" not in d


def test_a_calls_thinking_count_survives_the_reload_and_not_reported_stays_null(db):
    """The receipt's "of it thinking" reads `thought_tokens`: a count, or null for a provider that gave none; anything else is dropped."""
    for span in "abc":
        _span(db, "t1", ts=100, kind="model_call", tool=None, model="m", span_id=span)
    for span, timings in (("a", {"thought_tokens": 1116}), ("b", {"thought_tokens": None}), ("c", {"thought_tokens": "9"})):
        db.execute("UPDATE events SET timings = ? WHERE span_id = ?", (json.dumps(timings), span))
    db.commit()
    a, b, c = mod.work_by_trace(db, ["t1"])["t1"]
    assert a["timings"] == {"thought_tokens": 1116} and b["timings"] == {"thought_tokens": None} and "timings" not in c


def test_a_refusal_survives_the_round_trip(db):
    """`allowed = 0` is what turns the line red and appends DENIED."""
    _span(db, "t1", ts=100, tool="WebFetch", allowed=0)

    assert mod.work_by_trace(db, ["t1"])["t1"][0]["allowed"] == 0


def test_a_call_held_on_a_card_reloads_as_held_and_not_as_a_refusal(db):
    """`allowed = 0` is both a refusal and a pause; the status is what tells them apart."""
    db.execute("INSERT INTO events (trace_id, span_id, ts, kind, tool, allowed, status, outcome, latency_ms, tokens_in, tokens_out) "
               "VALUES ('t1','c1',100,'tool_call','mcp__mail__send_mail',0,'needs_approval','held',5,0,0), "
               "('t1','c2',200,'tool_call','mcp__mail__send_mail',0,'denied','refused',5,0,0)")
    db.commit()
    assert [line["status"] for line in mod.work_by_trace(db, ["t1"])["t1"]] == ["needs_approval", "denied"]


#: Every key a rehydrated work line may carry.
WORK_LINE_KEYS = {"kind", "tool", "model", "provider", "tokens_in", "tokens_out", "cache_read", "cost",
                  "latency_ms", "allowed", "status", "outcome", "ts", "local", "span_id", "parent_id",
                  "input_summary", "summary_unkept", "hosts"}


def test_the_summary_is_carried_and_the_raw_arguments_still_are_not(db):
    """THE LIMIT MOVED ONCE, AND THIS IS WHERE IT IS NOW."""
    _span(db, "t1", ts=100, tool="Bash", input_summary="ls -la ~/notes")

    line = mod.work_by_trace(db, ["t1"])["t1"][0]
    assert line["input_summary"] == "ls -la ~/notes", 'the summary is stored and not carried'
    assert "tool_input" not in line and "arguments" not in line, 'the RAW arguments reached a rehydrated line'
    assert set(line) <= WORK_LINE_KEYS, f"the work row grew a field: {sorted(line)}"


def test_a_row_written_before_the_summary_was_kept_says_so_rather_than_reading_empty(db):
    """The backfill is impossible, so the THIRD state has to be on the wire."""
    _span(db, "old", ts=100, tool="Bash")                       # NULL: nobody kept it
    _span(db, "new", ts=101, tool="Bash", input_summary="")     # "": nothing to say

    older = mod.work_by_trace(db, ["old"])["old"][0]
    assert older.get("summary_unkept") is True, 'a pre-075 row does not say the summary was never kept'
    assert "input_summary" not in older

    newer = mod.work_by_trace(db, ["new"])["new"][0]
    assert "input_summary" not in newer, "an empty summary is not worth a key"
    assert "summary_unkept" not in newer, 'the summariser looked and found nothing'


# The reasoning's ORDER is pinned in `tests/loop/test_trace.py`
# (`test_reasoning_reloads_in_the_order_it_was_thought`), beside the trace that shares its rule.


def test_an_empty_thought_is_dropped_rather_than_rendered_as_a_blank_fold(db):
    db.execute(
        "INSERT INTO thinking (trace_id, span_id, seq, text, ts) VALUES ('t1','a',0,'   ',1)")
    db.commit()

    assert mod.reasoning_by_trace(db, ["t1"]) == {}


def test_a_cloud_call_s_provider_survives_the_reload(db):
    """A reloaded turn's receipt answers "what left this machine" from the run's recorded egress."""
    _span(db, "t1", ts=100, kind="model_call", tool=None, model="gemini-3.5-flash",
          provider="custom")

    line = mod.work_by_trace(db, ["t1"])["t1"][0]
    assert line["provider"] == "custom"
    assert "local" not in line

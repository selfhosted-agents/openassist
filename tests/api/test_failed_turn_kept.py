"""A turn whose stream broke after it had written words keeps them, and the wire carries them as their own field."""

from __future__ import annotations

import json

from core.inference.model import ModelUnavailable
from core.runs import kept as kept_mod
from tests.doubles import use_scripted_model

REASON = "stopped mid-answer (unreachable); no other model was asked to finish it"


class _ACutStream:
    provider = "ollama"

    def __init__(self, partial: str):
        self.partial = partial

    def chat(self, messages, **_kw):
        raise ModelUnavailable("the stream broke", status=None, spoke=bool(self.partial), partial=self.partial, human=REASON)


def _turn(client, partial: str) -> tuple[dict, dict]:
    made = client.post("/api/v1/sessions", json={}).json()
    with client.stream("POST", f"/api/v1/sessions/{made['id']}/chat", json={"content": "capital of France?"}) as response:
        frames = "".join(response.iter_text())
    done = json.loads(frames.split("event: done\ndata: ")[1].split("\n")[0])
    answer = [m for m in client.get(f"/api/v1/sessions/{made['id']}").json()["messages"] if m["role"] == "assistant"][-1]
    return done, answer


def test_the_words_it_had_written_ride_their_own_field_live_and_after_a_reload(wired, monkeypatch):
    client, _conn = wired
    use_scripted_model(monkeypatch, lambda: _ACutStream("The capital of France is Pa"))
    done, answer = _turn(client, "x")
    assert done["status"] == "error"
    assert done["kept"] == "The capital of France is Pa" and REASON in done["output"] and kept_mod.KEPT_WORDS not in done["output"]
    assert answer["status"] == "error" and answer["kept"] == "The capital of France is Pa"
    assert REASON in answer["content"] and kept_mod.KEPT_WORDS not in answer["content"]


def test_a_failure_before_any_word_carries_no_kept_field(wired, monkeypatch):
    client, _conn = wired
    use_scripted_model(monkeypatch, lambda: _ACutStream(""))
    done, answer = _turn(client, "")
    assert "kept" not in done and "kept" not in answer
    assert kept_mod.KEPT_WORDS not in done["output"]


def _the_done_frame(frames: str) -> dict:
    return json.loads(frames.split("event: done\ndata: ")[1].split("\n")[0])


def _reconnect(client, trace_id: str) -> dict:
    with client.stream("GET", f"/api/v1/runs/{trace_id}/stream") as response:
        return _the_done_frame("".join(response.iter_text()))


def test_a_reconnected_tab_is_shown_what_the_live_stream_showed_from_the_ring_and_from_the_row(wired, monkeypatch):
    """A tab that reconnects after the ring is gone is answered from the `runs` row, which holds the text whole. It must split it as the live frame did."""
    from core.agent.loop import runbus

    client, _conn = wired
    use_scripted_model(monkeypatch, lambda: _ACutStream("The capital of France is Pa"))
    live, _answer = _turn(client, "x")
    from_the_ring = _reconnect(client, live["trace_id"])
    runbus._reset_for_tests()
    from_the_row = _reconnect(client, live["trace_id"])
    assert from_the_row.get("from_store") is True
    for replayed in (from_the_ring, from_the_row):
        assert replayed["status"] == "error"
        assert (replayed["output"], replayed.get("kept")) == (live["output"], live["kept"]), replayed


def _a_failed_row(conn, trace_id: str, status: str = "error") -> str:
    output = kept_mod.kept_ending(REASON, "The capital of France is Pa")
    conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, output) VALUES (?, 'q', 'work', 'cheap', 'x', 0, ?, ?)",
                 (trace_id, status, output))
    conn.commit()
    return output


def _split_as_live(frame: dict) -> None:
    assert frame["kept"] == "The capital of France is Pa", frame
    assert REASON in frame["output"] and kept_mod.KEPT_WORDS not in frame["output"] and "Pa" not in frame["output"].split(REASON)[-1], frame


def test_every_ending_built_from_the_row_splits_a_failed_turn_as_the_live_frame_does(wired):
    """The room's durable fallback, a reconcile from the row and a topic nobody runs any more: each read the row's text whole."""
    import concurrent.futures

    from core.cell import api as cell_api
    from core.db import migrate as migrations
    from core.agent.loop import relay as relay_mod
    from core.agent.loop import runbus

    _client, conn = wired
    runbus._reset_for_tests()

    _a_failed_row(conn, "t-durable")
    _split_as_live(cell_api._from_the_durable_row("t-durable"))

    runbus.register("t-reconciled")
    _a_failed_row(conn, "t-reconciled")
    future: concurrent.futures.Future = concurrent.futures.Future()
    relay_mod._reconcile(migrations.db_path(), "t-reconciled", None, future, "the room's stream ended", patience_s=0)
    _split_as_live([p for f, p in runbus.backlog_of("t-reconciled") if f == "done"][-1])
    assert kept_mod.KEPT_WORDS in future.result().output, "the outcome keeps the row's text whole: the transcript splits it on the way out"

    runbus.register("t-nobody")
    _a_failed_row(conn, "t-nobody")
    relay_mod._close_a_topic_nobody_runs(conn, "t-nobody")
    _split_as_live([p for f, p in runbus.backlog_of("t-nobody") if f == "done"][-1])


def test_a_row_that_did_not_fail_is_replayed_whole(wired):
    from core.cell import api as cell_api

    _client, conn = wired
    output = _a_failed_row(conn, "t-ok", status="ok")
    frame = cell_api._from_the_durable_row("t-ok")
    assert frame["output"] == output and "kept" not in frame

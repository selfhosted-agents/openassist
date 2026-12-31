"""Words arrive as words: the token stream from the model seam to the run's bus."""

from __future__ import annotations

from pathlib import Path

import pytest

from core.agent.loop import runbus
from core.runs import markup
from core.security import metered as metered_mod
from tests.doubles import wait_until


@pytest.fixture
def watched(monkeypatch):
    """A run with a live trace and a watcher, so `live_delta()` hands out a callback."""
    seen: list[tuple] = []
    monkeypatch.setattr(metered_mod, "_LIVE_DELTA",
                        lambda *args: seen.append(args), raising=False)
    from core.obs import log as obslog

    token = obslog.bind("trace-abc")
    try:
        yield seen
    finally:
        obslog._TRACE.reset(token)


def test_live_delta_is_none_without_a_label():
    """An unlabelled call on a live trace still streams nothing."""
    from core.obs import log as obslog

    token = obslog.bind("trace-abc")
    try:
        assert metered_mod.live_delta() is None
    finally:
        obslog._TRACE.reset(token)


def test_live_delta_is_none_without_a_trace(monkeypatch):
    """Overhead with no run — a scheduled compile, an eval — has no watcher to publish to."""
    monkeypatch.setattr(metered_mod, "_LIVE_DELTA", lambda *args: None, raising=False)
    with metered_mod.streaming("intent"):
        assert metered_mod.live_delta() is None


def test_each_call_gets_its_own_block(watched):
    """Two model calls inside one millisecond must not share a block id."""
    with metered_mod.streaming(metered_mod.ANSWER):
        first, second = metered_mod.live_delta(), metered_mod.live_delta()
    first("answer", "a")
    second("answer", "b")
    assert watched[0][3] != watched[1][3]


def test_every_purpose_has_words_a_person_can_read():
    """A purpose with no entry in `PURPOSE_WORDS` shows a reader its internal name."""
    missing = sorted(set(metered_mod.PURPOSES) - set(metered_mod.PURPOSE_WORDS))
    assert missing == []


def test_the_ring_merges_a_block_and_the_watchers_still_get_every_chunk():
    """One frame per block in the replay, every chunk on the wire."""
    runbus._reset_for_tests()
    runbus.register("trace-ring")
    for piece in ("for", "ty ", "two"):
        runbus.publish("trace-ring", "delta",
                       runbus.delta_frame("answer", "answer", "b1", piece))
    ring = runbus.backlog_of("trace-ring")
    assert len(ring) == 1
    assert ring[0][1]["text"] == "forty two"


def test_a_span_between_two_deltas_ends_the_merge():
    """Order is the thing being protected, not frame count."""
    runbus._reset_for_tests()
    runbus.register("trace-order")
    runbus.publish("trace-order", "delta", runbus.delta_frame("answer", "answer", "b1", "one"))
    runbus.publish("trace-order", "span", {"kind": "tool_call", "tool": "bash"})
    runbus.publish("trace-order", "delta", runbus.delta_frame("answer", "answer", "b1", "two"))
    assert [name for name, _payload in runbus.backlog_of("trace-order")] == [
        "delta", "span", "delta"]


def test_blocks_and_channels_never_merge_into_each_other():
    """Reasoning is not the answer and one call's words are not the next one's."""
    runbus._reset_for_tests()
    runbus.register("trace-split")
    runbus.publish("trace-split", "delta", runbus.delta_frame("answer", "thinking", "b1", "hm"))
    runbus.publish("trace-split", "delta", runbus.delta_frame("answer", "answer", "b1", "yes"))
    runbus.publish("trace-split", "delta", runbus.delta_frame("answer", "answer", "b2", "no"))
    assert [(f["channel"], f["block"], f["text"])
            for _name, f in runbus.backlog_of("trace-split")] == [
        ("thinking", "b1", "hm"), ("answer", "b1", "yes"), ("answer", "b2", "no")]


def test_the_control_plane_says_what_it_is_doing_and_the_answer_does_not():
    """`says` is a caption for machinery, and the answer needs no caption — it IS the words."""
    assert runbus.delta_frame("critic", "answer", "b", "{")["says"] == "checking this before it runs"
    assert "says" not in runbus.delta_frame("answer", "answer", "b", "hello")


def test_a_cloud_text_event_reaches_the_answer_channel(tmp_path):
    """The CLI runs outside core's model client, so it cannot feed `metered.live_delta()`."""
    from tests.doubles import fresh_db
    from core.db.events import SqliteEventSink
    from core.types import Event

    event = Event(trace_id="trace-cloud", span_id="span-1", kind="answer_text",
                  provider="anthropic", model="claude-opus", tier="hard", ns="work",
                  text="narrating")

    runbus._reset_for_tests()
    runbus.register("trace-cloud")
    runbus.publish("trace-cloud", *runbus.frame_for_event(event))
    [(name, frame)] = runbus.backlog_of("trace-cloud")
    assert name == "delta"
    assert frame["label"] == metered_mod.ANSWER
    assert frame["channel"] == "answer"
    assert frame["text"] == "narrating"
    assert "says" not in frame  # the answer needs no caption — see the test above

    # `SqliteEventSink.emit` skips `answer_text` the same way it already skips `thinking`, so the twenty-
    # column table stays at the two kinds it prices.
    conn = fresh_db(tmp_path / "t.db")
    SqliteEventSink(conn).emit(event)
    assert conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0


def test_two_cloud_text_events_get_two_blocks():
    """Each Event here is already a WHOLE block — the CLI sends one per block, never a fragment."""
    from core.types import Event

    first = Event(trace_id="trace-two", span_id="s1", kind="answer_text", text="one")
    second = Event(trace_id="trace-two", span_id="s2", kind="answer_text", text="two")
    _, frame_a = runbus.frame_for_event(first)
    _, frame_b = runbus.frame_for_event(second)
    assert frame_a["block"] != frame_b["block"]


def test_a_local_models_words_reach_a_watcher_of_the_run_piece_by_piece_while_the_run_is_still_open(fake_hostd):
    """The whole path in one test: the model's stream (the chat-completions wire a local model speaks, through the real SDK and `ProviderClient`)
    is cut into pieces, each piece is a `delta` frame on the run's bus, and the watcher has them before `done` is published. A buffer anywhere
    between (the SDK reading the stream whole, the bus merging for a live watcher, a callback fed once at the end) would hand over one frame."""
    import asyncio

    from core.inference.model import ProviderClient
    from core.obs import log as obslog
    from tests.provider_replies import openai_stream

    fake_hostd.on("/v1/openai/ollama-local/chat/completions", openai_stream("Hello there"))
    runbus._reset_for_tests()
    runbus.register("trace-live")

    async def watch() -> list[tuple]:
        return [frame async for frame in runbus.follow("trace-live")]

    def answer() -> None:
        token = obslog.bind("trace-live")
        try:
            with metered_mod.streaming(metered_mod.ANSWER):
                ProviderClient("ollama-local", on_machine=True, metered=True).chat(
                    [{"role": "user", "content": "hi"}], model="qwen3.8")
            runbus.publish("trace-live", "done", {"status": "ok"})
        finally:
            obslog._TRACE.reset(token)

    async def go() -> list[tuple]:
        watcher = asyncio.create_task(watch())
        await wait_until(lambda: runbus._TOPICS["trace-live"].subs)      # the watcher is subscribed before the first piece
        await asyncio.to_thread(answer)
        return await asyncio.wait_for(watcher, timeout=5)

    frames = asyncio.run(go())
    names = [name for name, _ in frames]
    words = [payload["text"] for name, payload in frames if name == "delta" and payload["channel"] == "answer"]
    assert len(words) > 1 and "".join(words) == "Hello there", "the words came in pieces, and all of them"
    assert names.index("done") > max(i for i, name in enumerate(names) if name == "delta"), "every piece before the end"


#: a wrapping endpoint's streamed answer and the same answer written again into its structured tool, which it adds after a blank line.
_SAID_AGAIN = Path(__file__).resolve().parents[1] / "fixtures" / "said-again"


def _streamed(watched, pieces, *, before=""):
    """The answer's words the screen was shown when a call streams `pieces` under the loop's screen (`markup.Screen`)."""
    with metered_mod.streaming(metered_mod.ANSWER, shown=lambda: markup.Screen(before)):
        emit = metered_mod.live_delta()
        for piece in pieces:
            emit("answer", piece)
    return "".join(args[4] for args in watched if args[2] == "answer")


def _paragraphs(text):
    """`text` as a model streams it: a paragraph at a time, each with the line end in front of it."""
    first, *rest = text.split("\n\n")
    return [first, *(f"\n\n{one}" for one in rest)]


def test_a_second_write_an_endpoint_adds_at_the_end_is_never_on_screen(watched):
    """The text froze, then jumped to two copies of the answer."""
    first, again = ((_SAID_AGAIN / f"https.{which}.md").read_text(encoding="utf-8").strip() for which in ("first", "again"))
    assert _streamed(watched, [*_paragraphs(first), f"\n\n{again}"]) == first


def test_a_continued_answer_written_again_after_its_addition_is_never_on_screen(watched):
    """A message sent while the answer was written: the next call continues it (`AgentLoop._folded`)."""
    first = (_SAID_AGAIN / "https.first.md").read_text(encoding="utf-8").strip()
    summary = "In short: the chain must reach a trusted root, nothing in it may be revoked, and it must carry valid SCTs."
    assert _streamed(watched, [summary, f"\n\n{first}\n\n{summary}"], before=first) == summary


def test_an_answer_written_once_streams_whole(watched):
    first = (_SAID_AGAIN / "https.first.md").read_text(encoding="utf-8").strip()
    summary = "In short: the chain must reach a trusted root, nothing in it may be revoked, and it must carry valid SCTs."
    assert _streamed(watched, _paragraphs(first)) == first
    watched.clear()
    assert _streamed(watched, [summary], before=first) == summary, "a closing addition to a continued answer is shown"


def test_a_screen_that_fails_shows_every_piece(watched):
    def broken():
        raise RuntimeError("no screen")
    with metered_mod.streaming(metered_mod.ANSWER, shown=broken):
        metered_mod.live_delta()("answer", "words")
    assert [args[4] for args in watched] == ["words"]

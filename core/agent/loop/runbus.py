"""Detached runs: the work outlives the request that asked for it.

A run is a daemon thread opening its own connection in `_work`. Frames live on a bus of per-run topics
with a replay ring, so the tab is a subscriber and a returning tab catches up. The ring is memory, not an
event log; progress frames stay out of `events`.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import json
import logging
import os
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from core.agent.loop.frames import (
    REASONING_OMITTED, TURN_CONTRACT, TURN_FRAMES, delta_frame, frame_for_event, reasoning_visibility,
    resumed_frame, routed_frame, span_frame, sse, steer_taken_frame, steered_frame, finishing_frame, compacting_frame, subagent_frame, tool_settled_frame,
    tool_started_frame, tool_progress_frame, waiting_frame, reports_taken_frame,
)
from core.security import metered as metered_mod
from core.security import turn as turn_mod
from core.agent.loop import nudge as nudge_mod
from core.agent.loop import presenter as presenter_mod
from core import runtime
from core.types import now_ms
from core.agent.subagents import tasks as subagents_mod
from core.db import migrate as migrations
from core.agent.loop.outcome import RunOutcome
from core.runs import cancel as cancel_mod
from core.agent.loop import compacting as compacting_mod
from core.agent.loop import opstatus as opstatus_mod
from core.sessions import store as sessions_mod

_log = logging.getLogger(__name__)

#: Frame shapers live in `core.agent.loop.frames` and are re-exported here.
__all__ = [
    "launch", "follow", "publish", "did_by_trace", "reopen", "backlog_of", "is_live", "live_topics", "terminal_frame", "mark_stalled", "is_answering",
    "register", "queue_run", "settle_run", "publish_the_end", "publish_a_gap",
    "routed_frame", "span_frame", "sse", "delta_frame", "frame_for_event",
    "reasoning_visibility", "REASONING_OMITTED", "TURN_CONTRACT", "TURN_FRAMES", "TERMINAL",
    "ACCEPTED", "THE_END", "RESUMED", "THE_LIVE_EDGE", "waiting_frame",
    "SUBAGENT", "publish_subagent", "subagent_frame", "resumed_frame", "wait", "publish_tool_started", "tool_started_frame", "publish_tool_settled", "tool_settled_frame",
    "publish_tool_progress", "tool_progress_frame",
    "publish_steered", "publish_steer_taken", "publish_finishing", "publish_compacting", "steered_frame", "steer_taken_frame", "finishing_frame", "compacting_frame", "hold_conversation", "STOPPED_IN_QUEUE",
    "publish_reports_taken", "reports_taken_frame",
    "DRAIN_S", "STOP_S", "begin_drain", "draining", "in_flight", "drain",
]

#: The first and last frames a client may see, for a relay to compare; publish sites keep the literal for
#: the frame census (`test_stream_frame_lockstep.py`).
ACCEPTED = "accepted"
THE_END = "done"
#: The boundary between two legs of one trace. Everything before it is settled.
RESUMED = "resumed"
SUBAGENT = "subagent"

#: Not a frame: yielded once on request where replayed history ends.
THE_LIVE_EDGE = "live"

# A frame in `TERMINAL` ends the stream; `error` is its own frame so an exception never reads as the model's answer.
TERMINAL = (THE_END, "error")

# 4,000 frames covers the 80-call cap; beyond it the oldest spans go and the first frame (`routed`) stays.
_RING = 4000

# Finished topics stay 15 minutes (at most 64); a later tab reads the stored answer.
_TOPIC_TTL_MS = 15 * 60 * 1000
_MAX_FINISHED = 64


@dataclass
class _Topic:
    trace_id: str
    frames: list[tuple[str, Any]] = field(default_factory=list)
    subs: list[tuple[Any, "asyncio.Queue"]] = field(default_factory=list)
    finished_ms: int | None = None
    dropped: int = 0
    #: Counts what `max_tool_calls` counts, carried on the frame so a replay shows the number it had.
    steps: int = 0
    #: The room stopped answering: the stream the door reads it by dropped and the run is not known to be over. Nothing is reading its inbox until it is settled.
    stalled: bool = False


_LOCK = threading.RLock()
_TOPICS: dict[str, _Topic] = {}


def _merge_delta(last: tuple[str, Any] | None,
                 frame: tuple[str, Any]) -> tuple[str, Any] | None:
    """Two consecutive deltas of one block merged as one ring frame, else `None`; anything between ends the merge."""
    if frame[0] != "delta" or last is None or last[0] != "delta":
        return None
    before, after = last[1], frame[1]
    if not isinstance(before, dict) or not isinstance(after, dict):
        return None
    if before.get("block") != after.get("block") or before.get("channel") != after.get("channel"):
        return None
    return ("delta", {**after, "text": f"{before.get('text', '')}{after.get('text', '')}"})


def _drop_progress(topic: _Topic, span_id: Any) -> None:
    """The ring keeps only the newest `tool_progress` per call, none once it ends, so long commands do not evict spans."""
    for at in range(len(topic.frames) - 1, -1, -1):
        name, payload = topic.frames[at]
        if name == "tool_progress" and isinstance(payload, dict) and payload.get("span_id") == span_id:
            del topic.frames[at]
            return


def _topic(trace_id: str) -> _Topic:
    with _LOCK:
        found = _TOPICS.get(trace_id)
        if found is None:
            found = _TOPICS[trace_id] = _Topic(trace_id)
        return found


def register(trace_id: str) -> None:
    """Declare that this process will produce frames for `trace_id`; `follow` never creates a topic, so register first."""
    _topic(trace_id)


def reopen(trace_id: str, steps_so_far: int = 0, *, decision: dict | None = None) -> None:
    """A stopped run starts a second leg on the same trace: recreate the topic, clear `finished_ms`, and ring a
    `resumed` frame carrying `decision` (None for crash recovery)."""
    _topic(trace_id)                      # creates on miss; takes and releases the lock
    with _LOCK:
        topic = _TOPICS.get(trace_id)
        if topic is not None:
            topic.finished_ms = None
            topic.stalled = False
            # `max`, not assignment: a caller that passes nothing must not rewind a warm topic's count.
            topic.steps = max(topic.steps, int(steps_so_far or 0))
    publish(trace_id, "resumed", resumed_frame(trace_id, decision))


def publish(trace_id: str, name: str, payload: Any) -> None:
    """Record a frame and hand it to every watcher; thread-safe, and a closed subscriber is dropped."""
    with _LOCK:
        topic = _topic(trace_id)
        # Ordinals are assigned under the append lock; a frame already numbered keeps its number. Only a
        # `tool_call` advances it. A new dict: the caller owns its own.
        if name == "span" and isinstance(payload, dict) and payload.get("kind") == "tool_call":
            numbered = payload.get("step")
            if isinstance(numbered, int) and numbered > 0:
                topic.steps = max(topic.steps, numbered)
            else:
                topic.steps += 1
                payload = {**payload, "step": topic.steps}
        frame = (name, payload)
        # The ring keeps one merged frame per block, or a long answer would evict the spans.
        if name in ("tool_progress", "span", "tool_settled") and isinstance(payload, dict):
            _drop_progress(topic, payload.get("span_id"))
        merged = _merge_delta(topic.frames[-1] if topic.frames else None, frame)
        if merged is not None:
            topic.frames[-1] = merged
        else:
            topic.frames.append(frame)
        if len(topic.frames) > _RING:
            topic.dropped += len(topic.frames) - _RING
            topic.frames = topic.frames[:1] + topic.frames[-(_RING - 1):]
        if name in TERMINAL:
            topic.finished_ms = now_ms()
        subs = list(topic.subs)
    gone = []
    for loop, queue in subs:
        try:
            loop.call_soon_threadsafe(queue.put_nowait, frame)
        except RuntimeError:
            gone.append(queue)
    with _LOCK:
        topic.subs = [pair for pair in topic.subs if pair[1] not in gone]
    if name in TERMINAL:
        _gc()


def backlog_of(trace_id: str) -> list[tuple[str, Any]]:
    with _LOCK:
        found = _TOPICS.get(trace_id)
        return list(found.frames) if found else []


def mark_stalled(trace_id: str) -> None:
    """Say the room stopped answering this run (the door's stream to it dropped before the run ended)."""
    with _LOCK:
        found = _TOPICS.get(trace_id)
        if found is not None:
            found.stalled = True


def is_answering(trace_id: str) -> bool:
    """Is this run live here and answering? A message put in the inbox of one that is not would wait for the reaper."""
    with _LOCK:
        found = _TOPICS.get(trace_id)
        return found is not None and found.finished_ms is None and not found.stalled


def is_live(trace_id: str) -> bool:
    with _LOCK:
        found = _TOPICS.get(trace_id)
        return found is not None and found.finished_ms is None


def _tool_in_flight(frames: list[tuple[str, Any]]) -> dict[str, Any] | None:
    """The tool call a run has begun and not finished, reading back to the first `routed`, `delta` or `waiting`."""
    ended: set[Any] = set()
    for name, payload in reversed(frames):
        if not isinstance(payload, dict):
            continue
        if (name == "span" and payload.get("kind") == "tool_call") or name == "tool_settled":
            ended.add(payload.get("span_id"))
        elif name == "tool_started":
            return None if payload.get("span_id") in ended else payload
        elif name in ("routed", "delta", "waiting"):
            return None
    return None


def live_topics() -> list[dict[str, Any]]:
    """Every run still going, with its last frame's kind, latest model, and current tool call, for the
    Overview: no stored row can say a call is in progress."""
    out: list[dict[str, Any]] = []
    with _LOCK:
        for topic in _TOPICS.values():
            if topic.finished_ms is not None:
                continue
            tool = _tool_in_flight(topic.frames) or {}
            last = next((frame[0] for frame in reversed(topic.frames) if frame[0] != "tool_progress"), None)   # a tail is not a kind the Overview draws
            out.append({"trace_id": topic.trace_id, "last": last,
                        "model": next((frame[1].get("model") for frame in reversed(topic.frames)
                                       if frame[0] == "routed" and isinstance(frame[1], dict)), None),
                        "tool": tool.get("tool"), "plugin": tool.get("plugin"), "tool_span": tool.get("span_id"), "tool_ts": tool.get("ts")})
    return out


def terminal_frame(trace_id: str) -> tuple[str, Any] | None:
    for name, payload in reversed(backlog_of(trace_id)):
        if name in TERMINAL:
            return (name, payload)
    return None


async def follow(trace_id: str, *, mark_the_live_edge: bool = False):
    """Yield `(name, payload)` for a run until it ends, from wherever it has got to.

    Late subscribers get the ring then the live feed, handed over under the lock. Whether the run is over is
    `finished_ms`, not a terminal frame mid-history. An unknown run yields nothing at once, so the caller's
    database fallback is reachable.
    """
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()
    with _LOCK:
        topic = _TOPICS.get(trace_id)
        if topic is None:
            return
        history = list(topic.frames)
        already_finished = topic.finished_ms is not None
        dropped = topic.dropped
        topic.subs.append((loop, queue))
    try:
        for position, frame in enumerate(history):
            yield frame
            # After `routed`, so the client knows the model before it is told the middle is missing.
            if position == 0 and dropped:
                yield ("lost", {"frames": dropped, "reason": "the replay ring rolled"})
        if mark_the_live_edge:
            yield (THE_LIVE_EDGE, {"replayed": len(history)})
        if already_finished:
            return
        while True:
            frame = await queue.get()
            yield frame
            if frame[0] in TERMINAL:
                return
    finally:
        with _LOCK:
            topic.subs = [pair for pair in topic.subs if pair[1] is not queue]


def _gc() -> None:
    """Forget finished runs once nobody could still be arriving for them."""
    cutoff = now_ms() - _TOPIC_TTL_MS
    with _LOCK:
        finished = [t for t in _TOPICS.values() if t.finished_ms is not None and not t.subs]
        stale = [t for t in finished if t.finished_ms and t.finished_ms < cutoff]
        if len(finished) - len(stale) > _MAX_FINISHED:
            by_age = sorted((t for t in finished if t not in stale),
                            key=lambda t: t.finished_ms or 0)
            stale += by_age[:len(finished) - len(stale) - _MAX_FINISHED]
        for topic in stale:
            _TOPICS.pop(topic.trace_id, None)


def _reset_for_tests() -> None:
    with _LOCK:
        _TOPICS.clear()
    _DRAINING.clear()


#: THE AGENT'S DRAIN, on its stop signal (`core.cell.app`): running work is waited for this long, then stopped as Stop does and given
#: `STOP_S` to reach a step boundary. Their sum, with the server's own close (`core.cell.app.CLOSE_S`), stays under the agent's
#: `stop_grace_period` in `docker-compose.yml` (`tests/agent/test_drain.py`).
DRAIN_S = 60.0
STOP_S = 8.0
_DRAIN_POLL_S = 0.25
_DRAINING = threading.Event()


def begin_drain() -> None:
    """From now on this process takes no new turn, task or resume (`core.cell.api` refuses them as `restarting`)."""
    _DRAINING.set()


def draining() -> bool:
    return _DRAINING.is_set()


def in_flight() -> list[str]:
    """Every run this process is still running: its turns, tasks, subagents and resumed legs, each a topic with no ending yet."""
    with _LOCK:
        return [topic.trace_id for topic in _TOPICS.values() if topic.finished_ms is None]


def drain(db_path=None, *, wait_s: float = DRAIN_S, stop_s: float = STOP_S,
          clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], Any] = time.sleep) -> dict[str, list[str]]:
    """Refuse new work, wait up to `wait_s` for what runs, then stop what is left as Stop does (`cancel.stop_for_restart`: its own
    sentence, a parked run untouched) and wait up to `stop_s` for those to end. Returns `stopped` and `left`: a run still going when this
    returns ends with the process, and the next boot's sweep closes it `cancelled` with the restart's sentence (`cancel.settle_orphaned_stop`).
    """
    begin_drain()

    def _wait(for_s: float) -> list[str]:
        until = clock() + for_s
        while in_flight() and clock() < until:
            sleep(_DRAIN_POLL_S)
        return in_flight()

    left, stopped = _wait(wait_s), []
    if left:
        with contextlib.closing(migrations.connect(db_path)) as conn:
            for trace_id in left:
                try:
                    if cancel_mod.stop_for_restart(conn, trace_id):
                        stopped.append(trace_id)
                except sqlite3.Error as exc:
                    _log.warning("the drain could not stop run %s: %s", trace_id, exc)
        left = _wait(stop_s)
    return {"stopped": stopped, "left": left}


def did_by_trace(conn: sqlite3.Connection, traces: list[str]) -> dict[str, list[str]]:
    """`presenter.did_by_trace`, guarded: the `done` frame and a reloaded thread say the same lines, and a failed read
    says none rather than failing the run or the thread."""
    try:
        return presenter_mod.did_by_trace(conn, traces)
    except Exception:                                                      # noqa: BLE001
        return {}


def _open_operation(conn: sqlite3.Connection, kind: str, label: str, trace_id: str) -> int:
    """The durable handle: a pid-stamped in-flight row, written directly since the run ends on another thread."""
    started = now_ms()
    env = None
    cursor = conn.execute(
        "INSERT INTO operations (kind, label, started_ms, status, pid, host_env, "
        "updated_ms, trace_id, writer) VALUES (?,?,?,?,?,?,?,?,?)",
        (kind, label[:200], started, "running", os.getpid(), env, started, trace_id,
         runtime.service_role()),
    )
    conn.commit()
    return int(cursor.lastrowid)


def queue_run(conn: sqlite3.Connection, request, trace_id: str, *,
               conversation_id: str | None = None,
               anchor_message_id: int | None = None) -> None:
    """Write the run row the moment the run is named, so `GET /runs/{id}` never 404s on the `accepted` id.

    `start_run` must not use INSERT OR REPLACE, which would null `conversation_id`.
    """
    with contextlib.suppress(sqlite3.Error):
        with conn:
            conn.execute(
                "INSERT OR IGNORE INTO runs (trace_id, task, ns, tier, adapter, "
                "started_ts, status, source, conversation_id) "
                "VALUES (?, ?, ?, ?, '', ?, 'queued', ?, ?)",
                (trace_id, (getattr(request, "text", "") or "")[:4000],
                 getattr(request, "ns", None) or "work",
                 getattr(request, "tier", None) or "auto",
                 now_ms(), getattr(request, "source", None), conversation_id))
    # Its own statement, only where the column exists, so a schema skew never loses the queue row.
    if anchor_message_id is not None:
        if subagents_mod.schema_ready(conn):
            try:
                with conn:
                    conn.execute("UPDATE runs SET anchor_message_id = ? WHERE trace_id = ?",
                                 (anchor_message_id, trace_id))
            except sqlite3.Error as exc:
                _log.warning("run %s was queued without its question link (%s): a held plan loses its question and a tab that never heard the answer cannot find its run",
                             trace_id, exc)


def settle_run(conn: sqlite3.Connection, trace_id: str, status: str,
                output: str | None) -> None:
    """Make the run row agree with the outcome given, for paths that return before the router."""
    with contextlib.suppress(sqlite3.Error):
        with conn:
            conn.execute(
                "UPDATE runs SET status = ?, ended_ts = COALESCE(ended_ts, ?), "
                "output = COALESCE(NULLIF(?, ''), output) "
                "WHERE trace_id = ? AND status IN ('queued', 'running')",
                (status, now_ms(), output, trace_id))


def _close_operation(conn: sqlite3.Connection, operation_id: int, status: str,
                     detail: dict) -> None:
    ended = now_ms()
    mapped = opstatus_mod.operation_status(status)
    if mapped != "ok":
        detail = opstatus_mod.with_a_reason(status, detail)
    with contextlib.suppress(sqlite3.Error):
        conn.execute(
            "UPDATE operations SET ended_ms = ?, status = ?, updated_ms = ?, detail = ? "
            "WHERE id = ?",
            (ended, mapped, ended,
             json.dumps(detail, default=str)[:20000], operation_id),
        )
        conn.commit()


#: One lock per conversation, minted under a guard so two threads get the same lock; never pruned.
_CONVERSATION_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def _conversation_lock(conversation_id: str) -> threading.Lock:
    with _LOCKS_GUARD:
        return _CONVERSATION_LOCKS.setdefault(conversation_id, threading.Lock())


STOPPED_IN_QUEUE: Any = object()


def _hold_conversation(conversation_id: str | None, trace_id: str,
                       stopped: Callable[[], bool] = lambda: False):
    """Take this conversation's turn, waiting for the one in front, so two questions never share a history.

    Never refuses; no conversation takes no lock; a stop while waiting returns `STOPPED_IN_QUEUE`.
    """
    if not conversation_id:
        return None
    lock = _conversation_lock(conversation_id)
    if lock.acquire(blocking=False):
        return lock
    publish(trace_id, "queued", {
        "trace_id": trace_id, "ts": now_ms(),
        "reason": "turn_in_front", "note": "waiting for the answer in front of this one"})
    while not lock.acquire(timeout=subagents_mod.SLICE_S):
        if stopped():
            return STOPPED_IN_QUEUE
    return lock


#: `_hold_conversation` for a caller outside this module: a resumed leg takes its conversation's turn as a first leg does (`core.agent.loop.resume`).
hold_conversation = _hold_conversation


def _after_the_pass(held, conversation_id: str | None, trace_id: str, conn: sqlite3.Connection):
    """The turn, held further while the post-answer pass writes its checkpoint (`compacting` frame); a stop then is a stop in the queue."""
    if held is None or held is STOPPED_IN_QUEUE:
        return held
    said = compacting_mod.hold(conversation_id, stopped=lambda: cancel_mod.requested(conn, trace_id),
                               say=lambda done: publish_compacting(trace_id, done))
    if said == compacting_mod.STOPPED:
        held.release()
        return STOPPED_IN_QUEUE
    return held


def publish_subagent(trace_id: str, payload: dict) -> None:
    """Announce a background task on its parent's topic, only if this process has it (a minted one would read live for ever)."""
    with _LOCK:
        known = trace_id in _TOPICS
    if known:
        publish(trace_id, "subagent", payload)


def publish_tool_started(trace_id: str, payload: dict) -> None:
    """Say a tool call began on its run's topic, only if this process has it."""
    with _LOCK:
        known = trace_id in _TOPICS
    if known:
        publish(trace_id, "tool_started", payload)


def publish_tool_settled(trace_id: str, payload: dict) -> None:
    """Take back a tool start on its run's topic, only where this process already has the topic (as `publish_tool_started`)."""
    with _LOCK:
        known = trace_id in _TOPICS
    if known:
        publish(trace_id, "tool_settled", payload)


def publish_tool_progress(trace_id: str, payload: dict) -> None:
    """A running call's live tail, on its run's topic, only where this process already has the topic (as `publish_tool_started`)."""
    with _LOCK:
        known = trace_id in _TOPICS
    if known:
        publish(trace_id, "tool_progress", payload)


def publish_steered(trace_id: str, message_id: int | None, client_msg_id: str | None = None, trusted: bool = True,
                    text: str = "") -> None:
    """Say the door took a mid-run message, on the run's own topic. Only where this process has the topic (as `publish_tool_started`)."""
    with _LOCK:
        known = trace_id in _TOPICS
    if known:
        publish(trace_id, "steered", steered_frame(trace_id, message_id, client_msg_id, trusted, text))


def publish_steer_taken(trace_id: str, message_ids: list, skipped_calls: list, answered: bool = False) -> None:
    """Say the loop read the mid-run messages, on the run's own topic. Only where this process has the topic."""
    with _LOCK:
        known = trace_id in _TOPICS
    if known:
        publish(trace_id, "steer_taken", steer_taken_frame(trace_id, message_ids, skipped_calls, answered))


def publish_reports_taken(trace_id: str, tasks: list, answered: bool = False) -> None:
    """Say the loop was handed its background tasks' reports, on the run's own topic. Only where this process has the topic."""
    with _LOCK:
        known = trace_id in _TOPICS
    if known:
        publish(trace_id, "reports_taken", reports_taken_frame(trace_id, tasks, answered))


def publish_finishing(trace_id: str, tool: str) -> None:
    """Say a stop is letting an approved call finish, on the run's own topic. Only where this process has the topic."""
    with _LOCK:
        known = trace_id in _TOPICS
    if known:
        publish(trace_id, "finishing", finishing_frame(trace_id, tool))


def publish_compacting(trace_id: str, done: bool, **facts) -> None:
    """Say the loop is writing a checkpoint (or has finished), on the run's own topic, with `frames.compacting_frame`'s facts. Only where this process has the topic."""
    with _LOCK:
        known = trace_id in _TOPICS
    if known:
        publish(trace_id, "compacting", compacting_frame(trace_id, done, **facts))


def launch(
    db_path,
    request,
    *,
    kind: str = "chat",
    label: str | None = None,
    finish: Callable[[sqlite3.Connection, Any], dict | None] | None = None,
    after: Callable[[], None] | None = None,
    conversation_id: str | None = None,
    anchor_message_id: int | None = None,
    owner_text: str = "",
    mode: str = "",
    plan_approved: bool = False,
) -> concurrent.futures.Future:
    """Start `execute_task` on its own thread and return a future for its outcome.

    `request.trace_id` must be set. `finish(conn, outcome)` runs on the worker thread with its connection,
    after the run and before `done` (its dict merges into that frame): the transcript is written even with
    nobody listening. `conversation_id` is linked before the work, for the reaper.
    """
    from core.agent.loop.run import execute_task

    trace_id = getattr(request, "trace_id", None)
    if not trace_id:
        raise ValueError("launch() needs request.trace_id — name the run before you start it")

    future: concurrent.futures.Future = concurrent.futures.Future()
    text = getattr(request, "text", "") or ""
    line = label or (text.strip().splitlines()[0][:120] if text.strip() else "a question")

    with contextlib.closing(migrations.connect(db_path)) as opening:
        queue_run(opening, request, trace_id, conversation_id=conversation_id,
                  anchor_message_id=anchor_message_id)
        # A subagent's row exists already (the spawn's compare-and-swap); read back so no launch skips it.
        parent = opening.execute(
            "SELECT parent_trace_id, title, route_why FROM runs WHERE trace_id = ?",
            (trace_id,)).fetchone() if subagents_mod.schema_ready(opening) else None
    if parent is not None and not parent["parent_trace_id"]:
        parent = None
    if kind == "subagent" and parent is None:
        raise ValueError("launch(kind='subagent') needs the row `subagents.create_row` writes")

    register(trace_id)
    if parent is not None:
        provider = getattr(request, "provider", None)
        publish_subagent(parent["parent_trace_id"], subagent_frame(
            trace_id, parent["title"] or "", "queued",
            "/".join(provider) if provider else None, parent["route_why"]))

    # Mints only when nobody did, never for a parented row.
    ctx, end_this_turn = turn_mod.enter_for_launch(
        trace_id, parent_trace_id=parent["parent_trace_id"] if parent is not None else "",
        owner_text=owner_text, session_id=conversation_id or "", mode=mode, plan_approved=plan_approved)

    def _work() -> None:
        own = migrations.connect(db_path)
        operation_id: int | None = None
        slot: subagents_mod.SubagentSlots | None = None
        legs = subagents_mod.LegWaits(parent is not None)
        # One turn per conversation for the whole run; a subagent takes none, or it would queue the owner.
        held = None
        try:
            if parent is None:
                held = _after_the_pass(_hold_conversation(
                    conversation_id, trace_id, lambda: cancel_mod.requested(own, trace_id)), conversation_id, trace_id, own)
            with contextlib.suppress(sqlite3.Error):
                operation_id = _open_operation(own, kind, line, trace_id)
            turn_mod.stop_if_refused(trace_id)
            outcome = None
            if held is STOPPED_IN_QUEUE:
                held = None
                outcome = RunOutcome(trace_id, "cancelled", cancel_mod.stopped_before_it_started())
            elif parent is not None:
                # Stop and slot first: `start_run` would overwrite a stop with `running`.
                slot = subagents_mod.begin(own, trace_id)
                if slot is None:
                    ended = own.execute("SELECT status, output FROM runs WHERE trace_id = ?",
                                        (trace_id,)).fetchone()
                    outcome = RunOutcome(trace_id, (ended["status"] if ended else "")
                                         or "cancelled", (ended["output"] if ended else "")
                                         or "")
            if outcome is None:
                outcome = asyncio.run(execute_task(
                    own, request,
                    # One publish call per line: the frame census reads names with a regex.
                    on_plan=lambda s, r, t, m: publish(trace_id, "routed",
                                                       routed_frame(s, r, t, memory=m)),
                    on_event=lambda event: publish(trace_id, *frame_for_event(event)),
                    on_wait=legs.hook(lambda *wait: publish(trace_id, "waiting", waiting_frame(*wait))),
                ))
            legs.ended()
            if slot is not None:
                slot.release()
                slot = None
            settle_run(own, trace_id, outcome.status, outcome.output)
            extra: dict = {}
            if finish is not None:
                try:
                    extra = finish(own, outcome) or {}
                except Exception as exc:      # bookkeeping must not eat the answer
                    extra = {"bookkeeping_error": f"{type(exc).__name__}: {exc}"}
            took_ms = _wall_ms(own, trace_id)
            payload = {
                "trace_id": outcome.trace_id, "status": outcome.status,
                "output": outcome.output, "events": outcome.events,
                "report": getattr(outcome, "report", "") or "",
                "did": did_by_trace(own, [trace_id]).get(trace_id, []),
                "model": _answered_by(own, trace_id),
                # The badge's number is the run's wall time, as on the receipt.
                **({"took_ms": took_ms} if took_ms is not None else {}),
                **extra,
            }
            if operation_id is not None:
                _close_operation(own, operation_id, outcome.status, payload)
            if str(outcome.status).startswith("needs_"):
                with contextlib.suppress(Exception):
                    nudge_mod.about_pause(own, trace_id)
            elif str(outcome.status).startswith("ok"):
                # A task that FINISHED with calls parked for the owner: nothing paused, but something waits (the card in the morning).
                with contextlib.suppress(Exception):
                    nudge_mod.about_parks(own, trace_id)
            publish(trace_id, "done", payload)
            if not future.done():
                future.set_result(outcome)
        except BaseException as exc:          # noqa: BLE001 — a broken turn must still speak
            # A REFUSAL IS NOT A CRASH (`turn.how_a_turn_broke`), and its `finish` runs.
            reason, said, kept = turn_mod.how_a_turn_broke(exc)
            detail = {"trace_id": trace_id, "error": f"{type(exc).__name__}: {exc}"}
            settle_run(own, trace_id, "error", kept)
            with contextlib.suppress(Exception):
                sessions_mod.strand_steers(own, trace_id)       # a message sent to a run that crashed is never left as "Sent"
            if operation_id is not None:
                _close_operation(own, operation_id, "error", detail)
            if reason == "refused" and parent is not None:
                subagents_mod.report_a_refusal(own, trace_id, said, finish)
            # `reason` and `output` on the frame only (`wire.ts`'s `ErrorFrame`).
            publish(trace_id, "error", {**detail, "reason": reason, "output": said})
            if not future.done():
                future.set_exception(exc)
        finally:
            if held is not None:
                held.release()
            if slot is not None:
                slot.release()
            legs.ended()
            own.close()
            end_this_turn()
            if after is not None:
                with contextlib.suppress(Exception):
                    after()

    threading.Thread(target=lambda: ctx.run(_work), daemon=True, name=f"run:{trace_id[:8]}").start()
    return future


def _answered_by(conn, trace_id: str) -> str | None:
    try:
        row = conn.execute("SELECT model FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
    except Exception:                                                     # noqa: BLE001
        return None
    return (row["model"] if row is not None else None) or None


def _wall_ms(conn, trace_id: str) -> int | None:
    """The run's wall time from its row (`runs.duration_ms`), or None before it settled."""
    try:
        row = conn.execute("SELECT started_ts, ended_ts FROM runs WHERE trace_id = ?",
                           (trace_id,)).fetchone()
    except Exception:                                                     # noqa: BLE001
        return None
    if row is None or row["started_ts"] is None or row["ended_ts"] is None:
        return None
    return max(int(row["ended_ts"]) - int(row["started_ts"]), 0)


#: The two frames a relay decides; here because the frame census reads only this source.


def publish_the_end(trace_id: str, payload: dict) -> None:
    """The terminal frame for a turn another process ran; `settle_run` is not called, the room wrote the row."""
    publish(trace_id, "done", payload)


def publish_a_gap(trace_id: str, reason: str) -> None:
    """Frames happened that this process did not see, and the reader is owed the admission."""
    publish(trace_id, "lost", {"trace_id": trace_id, "reason": reason})


async def wait(future: concurrent.futures.Future):
    """Await a launched run from an async endpoint without owning it; cancelling leaves the thread running."""
    return await asyncio.wrap_future(future)


# Every model call through `metered.record` for a live run lands on its topic as a span. Wired here to
# avoid an import cycle; the parameter is `trace_id` because the frame census matches it.
metered_mod.wire_live_publisher(
    lambda trace_id, event, purpose=None:
        publish(trace_id, "span", span_frame(event, purpose)))

metered_mod.wire_live_tool(
    lambda trace_id, span_id, tool, summary:
        publish_tool_started(trace_id, tool_started_frame(trace_id, span_id, tool, summary)))

metered_mod.wire_live_settle(
    lambda trace_id, span_id:
        publish_tool_settled(trace_id, tool_settled_frame(trace_id, span_id)))

metered_mod.wire_live_progress(
    lambda trace_id, span_id, tail, lines, nbytes:
        publish_tool_progress(trace_id, tool_progress_frame(trace_id, span_id, tail, lines, nbytes)))

metered_mod.wire_live_delta(
    lambda trace_id, label, channel, block, text:
        publish(trace_id, "delta", delta_frame(label, channel, block, text)))

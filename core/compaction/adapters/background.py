"""The pass after an answer: a long conversation is summarised while the owner reads, so the turn that would have crossed the trigger finds the checkpoint written.

Pattern from Hermes Agent (MIT, `gateway/run_turn_hygiene.py`): a summary that runs detached, a turn held for it no longer than a cap, a late summary adopted at a fenced commit,
no second pass while one runs. This one runs after the answer, from `numbers.EARLY_PERCENT` of the trigger, so a turn seldom waits at all.

`run` is the whole pass, on the caller's thread and connection. The thread, the one-at-a-time rule and the hold of the next turn are the loop's (`core.agent.loop.compacting`): this package
keeps no state. It runs in the console, as `/compact` does (`route.py`): a finished turn's capability is gone, and the console reaches the models on its own bearer.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from core.compaction.adapters import loop as loop_adapter
from core.compaction.adapters import route as route_adapter
from core.compaction.adapters.summariser import ModelSummariser
from core.compaction.app import engine
from core.compaction.domain import numbers, units
from core.compaction.domain.record import CompactionRecord
from core.compaction.domain.units import Msg
from core.db.events import SqliteEventSink
from core.inference import model as model_mod
from core.inference.window import trigger_window_for, window_for
from core.sessions import blocks as blocks_mod
from core.sessions import store as sessions_mod
from core.settings.budget import budget_remaining
from core.types import MEMORY_NS, Caps, new_id, now_ms

__all__ = ["Done", "run"]

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Done:
    """What a pass came to. `outcome` is its record's (`summarised`, `fallback`, `cleared`), `held` (no smaller: the conversation waits for its prompt to grow), `dropped` (a newer
    snapshot was written first), `broke`, or why it did not run (`not due`, or the engine's reason). `trace_id` is the pass's own run, "" when it asked no model."""

    outcome: str
    trace_id: str = ""


@dataclass(frozen=True)
class _Turn:
    """The run the pass comes after: its id, the question it answered, what `runs.model` says answered (`last_measured` matches it), and the system message, tools and
    `think` of its last call (`ContextOpsMixin._note_request`), so a cloud summary call reads the cache that call wrote."""

    trace_id: str
    anchor: int
    model: str
    system: Msg
    tools: list[Msg]
    think: bool | None


@dataclass(frozen=True)
class _Models:
    """The conversation's model and the one that writes the checkpoint (the owner's `summariser` role, else the same)."""

    client: Any
    model: str
    writer: Any
    writes: str


@dataclass(frozen=True)
class _Due:
    """A pass that is due: the request the engine is asked, the thread row each message came from (`None` for the system message), and the transcript's newest number when
    the conversation was read."""

    request: engine.Request
    rows: list[int | None]
    mark: int


def run(conn: sqlite3.Connection, session_id: str, trace_id: str, *, pinned: tuple[str, str] | None, reserve: int, vouch: route_adapter.Vouch | None = None,
        fits: Callable[[bool], None] | None = None) -> Done:
    """The pass after run `trace_id` answered in `session_id`. `pinned` is the `(provider, model)` the turn was asked on, None for the chat role; `reserve` the tokens kept back
    for the answer; `vouch` asks the sentinel to sign the checkpoint, as for `/compact`. `fits(bool)` is told, as soon as it is known, whether the conversation fits under the
    trigger without the pass: a message held for the pass is held longer when it does not (`core.agent.loop.compacting.hold`). No client is built before a pass is due."""
    turn = _turn(conn, session_id, trace_id)
    named = pinned or _chat_model()
    if turn is None or named is None or sessions_mod.is_busy(conn, session_id):
        return Done("not due")                 # a turn in front, a card, a task: it reads the conversation itself, and a pass now would race it
    due = _due(conn, session_id, turn, named, reserve, fits)
    models = _models(conn, named) if due is not None else None
    if due is None or models is None:
        return Done("not due")
    return _summarised(conn, session_id, turn, models, due, vouch)


def _turn(conn: sqlite3.Connection, session_id: str, trace_id: str) -> _Turn | None:
    row = conn.execute("SELECT anchor_message_id, model FROM runs WHERE trace_id = ? AND conversation_id = ?", (trace_id, session_id)).fetchone()
    held = conn.execute("SELECT payload FROM checkpoints WHERE trace_id = ? AND kind = 'request' ORDER BY seq DESC LIMIT 1", (trace_id,)).fetchone()
    try:
        asked = json.loads(held[0]) if held is not None else None
    except (ValueError, TypeError):
        asked = None
    if row is None or row[0] is None or not isinstance(asked, dict) or not isinstance(asked.get("system"), str) or not isinstance(asked.get("tools"), list):
        return None
    think = asked.get("think")
    return _Turn(trace_id, int(row[0]), str(row[1] or ""), {"role": "system", "content": asked["system"]}, asked["tools"], think if isinstance(think, bool) else None)


def _chat_model() -> tuple[str, str] | None:
    try:
        return model_mod.chat_model()
    except model_mod.ModelUnavailable:
        return None


def _models(conn: sqlite3.Connection, named: tuple[str, str]) -> _Models | None:
    """The clients, or None when none can be built: the pass does not run, and the turn's own pass covers it."""
    budget = budget_remaining(conn)
    try:
        client = model_mod.client_for(provider=named[0], model=named[1], budget_remaining_usd=budget)
        writer, writes = loop_adapter.chosen(client, named[1], budget=budget)
    except Exception as exc:                                              # noqa: BLE001 -- no model is an expected outcome, said once
        log.info("no pass after the answer: no model to write the checkpoint (%s)", type(exc).__name__)
        return None
    return _Models(client, named[1], writer, writes)


def _due(conn: sqlite3.Connection, session_id: str, turn: _Turn, named: tuple[str, str], reserve: int, fits: Callable[[bool], None] | None) -> _Due | None:
    """The engine's request when the next request has reached `numbers.EARLY_PERCENT` of the trigger, past any `held` wait, automatic passes not stopped; else None.

    THE TRANSCRIPT'S NEWEST NUMBER IS READ BEFORE THE CONVERSATION: a snapshot numbered past it was written after the read, and the commit refuses to cover it (`_commit`).
    The conversation is the replay the next turn is handed, up to the last message of the run the pass comes after: a task's report that landed since replays after the
    checkpoint, and would replay twice were it folded into it too."""
    mark = int(conn.execute("SELECT COALESCE(MAX(seq), -1) FROM run_blocks WHERE session_id = ?", (session_id,)).fetchone()[0])
    entries = sessions_mod.history_entries(conn, session_id)
    # ITS OWN ROWS COUNT TOO: a run with no blocks replays its answer as a row, and the snapshot written under that run is what a replay then reads in its place.
    ours = {turn.anchor, *(int(r[0]) for r in conn.execute("SELECT id FROM messages WHERE session_id = ? AND trace_id = ?", (session_id, turn.trace_id)))}
    ends = [at for at, (_, row) in enumerate(entries) if row in ours]
    if not ends:
        return None                                                       # its question is not on the branch the owner is on
    kept = entries[:ends[-1] + 1]
    messages, rows = [turn.system, *(m for m, _ in kept)], [None, *(r for _, r in kept)]
    policy = loop_adapter.policy()
    window = trigger_window_for(named[1], provider=named[0], listed=window_for(named[1], provider=named[0]))
    held = units.schema_tokens(turn.tools)
    measured = loop_adapter.last_measured(conn, session_id, turn.trace_id, turn.model)
    sizes = numbers.sizes(window, reserve=reserve, percent=policy.percent, max_prompt=policy.max_prompt)
    size, _ = units.prompt_size(messages, held=held, measured=measured)
    if fits is not None:
        fits(size <= sizes.trigger)
    stopped, _ = loop_adapter.stopped(conn, session_id)
    hold = loop_adapter.held_at(conn, session_id)
    if stopped or size <= engine.starts_at(sizes, "background") or size < hold:
        return None
    request = engine.Request(messages=messages, window=window, reserve=reserve, held=held, measured=measured, caller="background", hold=hold, percent=policy.percent,
                             max_prompt=policy.max_prompt, cap_percent=policy.cap_percent, redact=loop_adapter.redact)
    return _Due(request, rows, mark)


def _summarised(conn: sqlite3.Connection, session_id: str, turn: _Turn, models: _Models, due: _Due, vouch: route_adapter.Vouch | None) -> Done:
    """Run the engine and keep what it made. THE PASS IS A RUN OF ITS OWN, opened only when a checkpoint is asked for, as `/compact`'s is (source `compact`): its summary call is
    the owner's spend, and naming no conversation it is never taken for the conversation's live turn."""
    trace_id, sink = new_id(), SqliteEventSink(conn)
    opened: list[float] = []
    session = sessions_mod.get(conn, session_id)
    tier = (session.tier if session else "") or ""

    def begin() -> None:
        if not opened:
            opened.append(time.monotonic())
            sink.start_run(trace_id, f"compact {session_id} after an answer", MEMORY_NS, tier, "compact", Caps(), now_ms(), model=models.writes, source="compact")

    window = window_for(models.writes, provider=getattr(models.writer, "provider", None)) if models.writes != models.model else None
    summariser = ModelSummariser(models.writer, models.writes, ns=MEMORY_NS, trace_id=trace_id, tools=turn.tools, think=turn.think, timeout_s=loop_adapter.policy().seconds,
                                 thinking=due.request.reserve, window=window, cache_key=session_id, conn=conn, on_start=begin)
    record: CompactionRecord | None = None
    status, done = "error", Done("broke")
    try:
        result = engine.run(due.request, summariser)
        record = result.record
        done = _kept(conn, session_id, turn, due, result, vouch, trace_id)
        status = "ok"
    except Exception:                                                     # noqa: BLE001 -- housekeeping: losing it costs the next turn a pass of its own
        log.warning("the pass after run %s broke; the next turn's own pass covers it", turn.trace_id, exc_info=True)
    finally:
        if opened:
            _close(conn, sink, trace_id, _dropped(record) if done.outcome == "dropped" else record, status)
    return Done(done.outcome, trace_id if opened else "")


def _kept(conn: sqlite3.Connection, session_id: str, turn: _Turn, due: _Due, result: engine.Result, vouch: route_adapter.Vouch | None, trace_id: str) -> Done:
    """Commit what the engine made, or file the wait of a pass that changed nothing on the turn's run, where `held_at` reads it for the conversation."""
    record = result.record
    if record is None:
        if result.hold:
            loop_adapter.keep_hold(conn, turn.trace_id, hold=result.hold, caller="background", cut=result.cut)
            return Done("held")
        return Done(result.reason or "not due")
    messages = route_adapter._signed(result, list(due.request.messages), vouch, session_id, trace_id) if record.rung == "summary" else result.messages
    if not _commit(conn, session_id, turn, messages, due, record, result.tail):
        log.info("the pass after run %s was dropped: a newer checkpoint was written first", turn.trace_id)
        return Done("dropped")
    loop_adapter.keep_pass(conn, turn.trace_id, record)
    log.info("%s", record.line())
    return Done(record.outcome)


def _commit(conn: sqlite3.Connection, session_id: str, turn: _Turn, messages: list[Msg], due: _Due, record: CompactionRecord, tail: int) -> bool:
    """The snapshot and its divider in one transaction, or nothing. THE FENCED COMMIT: refused when a snapshot was written since the pass read the conversation (this one
    describes a conversation that has moved on) or the conversation is gone. A turn that went on without the checkpoint wrote no snapshot, so this one is still the newest, and
    the replay reads it first and that turn's messages after it. Anchored on the turn's question, under its run, as `/compact` anchors on the newest question."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        newer = conn.execute("SELECT 1 FROM run_blocks WHERE session_id = ? AND kind = 'snapshot' AND seq > ? LIMIT 1", (session_id, due.mark)).fetchone()
        gone = conn.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone() is None
        if newer is not None or gone:
            conn.rollback()
            return False
        keeper = blocks_mod.Keeper(conn, session_id, turn.trace_id, turn.anchor)
        keeper.snapshot(messages)
        if keeper.lost:
            conn.rollback()
            return False
        if record.rung == "summary":
            _divide(conn, session_id, turn.trace_id, record.summary, route_adapter._boundary(due.rows, tail))
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise
    if conn.in_transaction:
        conn.commit()
    return True


def _divide(conn: sqlite3.Connection, session_id: str, trace_id: str, text: str, boundary: int | None) -> None:
    """The divider, right after the last row of run `trace_id` on the branch the owner is on: appended when nothing came since, else in front of what did, so it never parts a
    question from its answer; none when that run is no longer on the branch. Inside the caller's transaction, which the write commits. No run of its own, as `/compact`'s: a
    divider with none tells the next turn the conversation was rewritten (`loop.last_measured`)."""
    path = sessions_mod.head_path(conn, session_id)
    ours = [at for at, row in enumerate(path) if row["trace_id"] == trace_id]
    if not ours:
        return
    if ours[-1] == len(path) - 1:
        sessions_mod.append(conn, session_id, "assistant", text, kind="compaction", compaction_boundary_id=boundary)
    else:
        sessions_mod.append_before(conn, session_id, int(path[ours[-1] + 1]["id"]), "assistant", text, kind="compaction", compaction_boundary_id=boundary)


def _dropped(record: CompactionRecord | None) -> CompactionRecord | None:
    return None if record is None else dataclasses.replace(record, extra={**record.extra, "dropped": "a newer checkpoint was written first"})


def _close(conn: sqlite3.Connection, sink: SqliteEventSink, trace_id: str, record: CompactionRecord | None, status: str) -> None:
    """The pass's own run: its record rides its summary call's row, as `/compact`'s does (`route._file`), and the run ends."""
    try:
        span = conn.execute("SELECT span_id FROM events WHERE trace_id = ? AND kind = 'model_call' ORDER BY id DESC LIMIT 1", (trace_id,)).fetchone() if record else None
        if span is not None and record is not None:
            with conn:
                conn.execute("INSERT OR REPLACE INTO compaction_records (span_id, trace_id, record) VALUES (?, ?, ?)",
                             (span[0], trace_id, json.dumps(dataclasses.asdict(record), separators=(",", ":"))))
    except sqlite3.Error:
        log.warning("the record of pass %s was not filed", trace_id, exc_info=True)
    finally:
        sink.finish_run(trace_id, status, now_ms(), None)

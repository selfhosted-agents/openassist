"""Where events go to be persisted: `SqliteEventSink`, the one sink every emitter writes through
(SQLite is single-writer).
"""

from __future__ import annotations

import json
import logging
import sqlite3

from core import outcome as outcome_mod
from core.db import call_text
from core.db.run_stop import (PARKED, STATUS, close_cards, stopped_while_waiting,
                              withdraw_ended)
from core.db.tool_input import kept_hosts, redacted_tool_input, redacted_tool_output
from core.types import Caps, Event
from core.util import parkfiles

_EVENT_COLUMNS = (
    "trace_id, span_id, parent_id, ts, kind, provider, model, tier, "
    "tokens_in, tokens_out, cache_read, cache_write, cost, "
    # The rollback mirror, deleted with these two columns: `baseline_cost` repeats `cost` and `actual_cost`
    # is 0.0, so the previous release reads correct figures from this database.
    "baseline_cost, actual_cost, "
    "tool, ns, allowed, latency_ms, status, "
    # 075. What the call was asked to do, one capped and redacted line. NULL ("not kept") differs from ""
    # ("nothing worth summarising").
    "input_summary, "
    # 077. Where the wait went, as compact JSON. NULL when not reported, never `{}`.
    "timings"
)
#: 170. What a tool call came to (`core.outcome`), written on a `tool_call` row only.
_OUTCOME = "outcome"
#: 136. Whether the call ran on this machine as the admission gate measured it, 1 or 0; NULL when unrecorded,
#: never the slug's guess.
_ON_MACHINE = "on_machine"
#: 149. What the call weighs against the run's budget (`core.cost.metering.units_of`); NULL means the old
#: `tokens_in + cache_read + tokens_out`.
_UNITS = "units"


def units_sum(alias: str = "") -> str:
    """The one SQL for what `model_call` rows weigh in units, summed: `units`, or an older row's token sum. `alias` is the events table's."""
    e = f"{alias}." if alias else ""
    return f"COALESCE(SUM(COALESCE({e}{_UNITS}, {e}tokens_in + {e}cache_read + {e}tokens_out)), 0)"


def _can_judge_the_cards(trace_id: str) -> bool:
    """Whether this process can tell a parked call's card from a stale one. A task run ends in the agent,
    which has no `/audit` mount, so it leaves a task leg's cards to the console; any other trace has no
    park."""
    return not trace_id.startswith(parkfiles.TASK_LEG_PREFIX) or parkfiles.visible()


def _the_reapers_word(trace_id: str, row) -> tuple[str, str | None]:
    """What `finish_run` reports for a run the reaper closed: the row's own word, logged."""
    logging.getLogger(__name__).info(
        "finish_run: trace %s is abandoned; keeping the reaper's row", trace_id)
    return row["status"], row["output"]


def fill_missing_outcomes(conn: sqlite3.Connection) -> int:
    """Give every `tool_call` row that has no outcome the one `allowed`, `status` and failure reason come to (`core.outcome.CASE_SQL`, the rule migration 170 ran), and say how many. A build from before
    170 writes none to a migrated database and nothing re-runs the migration, so the door's boot does this; it changes nothing on a database where every row has one."""
    with conn:
        return conn.execute(f"UPDATE events SET outcome = {outcome_mod.CASE_SQL} WHERE kind = 'tool_call' AND outcome IS NULL").rowcount


class SqliteEventSink:
    """SQLite-backed sink. Also owns the trace-level `runs` rows."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def emit(self, event: Event) -> None:
        # A thought is not a metered event: it goes to its own table, never to `events`.
        if event.kind == "thinking":
            self._emit_thinking(event)
            return
        # The model's words are kept whole in the run's output, so no durable row is needed here.
        if event.kind == "answer_text":
            return
        if event.kind == "tool_call" and event.outcome != (said := outcome_mod.of(event.allowed, event.status, event.reason)).value:
            raise ValueError(f"a tool_call row is written with the outcome `allowed`, `status` and `reason` come to, {said.value!r} (core.outcome), not {event.outcome!r}: {event.span_id}")
        columns, extra = _EVENT_COLUMNS, ()
        if event.kind == "tool_call":
            columns, extra = f"{columns}, {_OUTCOME}", (event.outcome,)
        if event.on_machine is not None:
            columns, extra = f"{columns}, {_ON_MACHINE}", (*extra, int(event.on_machine))
        if event.units is not None:
            columns, extra = f"{columns}, {_UNITS}", (*extra, int(event.units))
        placeholders = ", ".join("?" * len(columns.split(", ")))
        with self.conn:
            cur = self.conn.execute(
                f"INSERT INTO events ({columns}) VALUES ({placeholders})",
                (
                    event.trace_id,
                    event.span_id,
                    event.parent_id,
                    event.ts,
                    event.kind,
                    event.provider,
                    event.model,
                    event.tier,
                    event.tokens_in,
                    event.tokens_out,
                    event.cache_read,
                    event.cache_write,
                    event.cost,
                    event.cost,
                    0.0,
                    event.tool,
                    event.ns,
                    event.allowed,
                    event.latency_ms,
                    event.status,
                    event.input_summary or None,
                    json.dumps(event.timings, separators=(",", ":")) if event.timings
                    else None,
                    *extra,
                ),
            )
            # The row this call's side-table writes belong to (migration 094): always fresh, unlike `span_id`,
            # which a local server can re-mint.
            event_id = cur.lastrowid
            # What the tool gave back goes beside the row in `tool_outputs` (085), redacted here, the table's
            # only INSERT; appended by `event_id` so calls sharing a span id keep their own rows. Also the
            # failure reason (096), a plugin call's reachable hosts (122), the result's source number
            # (123), and its exit code and run time (167).
            hosts = getattr(event, "hosts", None)
            source = getattr(event, "source", None)
            ran_ms = getattr(event, "ran_ms", None)
            # A reason is kept whatever else there is: the outcome is derived from it (`core.outcome.of`), and what a backfill or the audit fold re-derives reads it here.
            if event.kind == "tool_call" and (getattr(event, "says", "") or hosts is not None
                                              or source is not None or ran_ms is not None or event.reason is not None):
                isolated = getattr(event, "isolated", None)
                self.conn.execute(
                    "INSERT INTO tool_outputs (event_id, span_id, trace_id, output, reason, "
                    "isolated, box, hosts, source, exit_code, ran_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (event_id, event.span_id, event.trace_id,
                     redacted_tool_output(getattr(event, "says", "")),
                     getattr(event, "reason", None),
                     None if isolated is None else int(isolated),
                     getattr(event, "box", None),
                     kept_hosts(hosts), source, getattr(event, "exit", None), ran_ms))
            # What the tool was asked to do it with (086): `redacted_tool_input` redacts, digests and caps, so
            # this and the live `span` frame compute the same string. `is not None`: `{}` is still a call.
            if event.kind == "tool_call" and event.tool_input is not None:
                self.conn.execute(
                    "INSERT INTO tool_inputs (event_id, span_id, trace_id, input) "
                    "VALUES (?, ?, ?, ?)",
                    (event_id, event.span_id, event.trace_id,
                     redacted_tool_input(event.tool_input)))
            # The compaction pass before this call (091), an open JSON object. Keyed by `span_id`: a
            # `model_call` span is always a fresh `new_id()`.
            if event.kind == "model_call" and event.compaction is not None:
                self.conn.execute(
                    "INSERT OR REPLACE INTO compaction_records (span_id, trace_id, record) "
                    "VALUES (?, ?, ?)",
                    (event.span_id, event.trace_id,
                     json.dumps(event.compaction, separators=(",", ":"))))
            # The call's words, while the owner keeps text (109, `core/db/call_text.py`); redacted on the way
            # in.
            if event.kind == "model_call" and event.call_text:
                call_text.keep(self.conn, event_id, event.trace_id, event.ts, event.call_text)

    def _emit_thinking(self, event: Event) -> None:
        """One reasoning block, filed against the assistant turn (`parent_id`) that produced it; `seq` is the
        arrival order within the turn. A duplicate is silently ignored (`UNIQUE (span_id, seq)`).
        """
        span = event.parent_id or event.span_id
        with self.conn:
            row = self.conn.execute(
                "SELECT COALESCE(MAX(seq), -1) + 1 AS next FROM thinking WHERE span_id = ?",
                (span,)).fetchone()
            self.conn.execute(
                "INSERT OR IGNORE INTO thinking (trace_id, span_id, seq, ts, text) "
                "VALUES (?, ?, ?, ?, ?)",
                (event.trace_id, span, int(row["next"]), event.ts, event.text or ""))

    def start_run(
        self,
        trace_id: str,
        task: str,
        ns: str,
        tier: str,
        adapter: str,
        caps: Caps,
        started_ts: int,
        raw_prompt: str | None = None,
        compiled_spec: str | None = None,
        route: str | None = None,
        model: str | None = None,
        source: str | None = None,
    ) -> bool:
        """Open a run; False when the row had already ended, and then nothing runs against it. `task` is what
        was executed, `raw_prompt` what was said; the other columns are optional.

        An upsert, not INSERT OR REPLACE: REPLACE resets every column this does not name, and the row usually
        exists already (`runbus.queue_run` writes `conversation_id` up front). An ended row is not reopened:
        the door may have closed it (`reap.close_run`).
        """
        with self.conn:
            opened = self.conn.execute(
                "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, "
                "status, cap_max_tokens, cap_max_tool_calls, cap_max_wall_s, "
                "raw_prompt, compiled_spec, route, model, source) "
                "VALUES (?, ?, ?, ?, ?, ?, 'running', ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(trace_id) DO UPDATE SET "
                "task=excluded.task, ns=excluded.ns, tier=excluded.tier, "
                "adapter=excluded.adapter, started_ts=excluded.started_ts, "
                "status='running', cap_max_tokens=excluded.cap_max_tokens, "
                "cap_max_tool_calls=excluded.cap_max_tool_calls, "
                "cap_max_wall_s=excluded.cap_max_wall_s, raw_prompt=excluded.raw_prompt, "
                "compiled_spec=excluded.compiled_spec, route=excluded.route, "
                "model=excluded.model, "
                "source=excluded.source WHERE runs.status IN ('queued', 'running')",
                (
                    trace_id,
                    task,
                    ns,
                    tier,
                    adapter,
                    started_ts,
                    caps.max_tokens,
                    caps.max_tool_calls,
                    caps.max_wall_clock_s,
                    raw_prompt,
                    compiled_spec,
                    route,
                    model,
                    source,
                ),
            ).rowcount
        return opened > 0

    def finish_run(self, trace_id: str, status: str, ended_ts: int,
                   output: str | None) -> tuple[str, str | None]:
        """Settle the run row. Returns the `(status, output)` recorded, which a stop can change: a caller that
        reports the outcome onward reports these."""
        with self.conn:
            # A run the owner stopped never records itself as fine; this is the one writer every lane goes
            # through. The output is kept as it arrived: it was paid for.
            asked = self.conn.execute(
                "SELECT cancel_requested_ms, cancel_requested_by, status, output "
                "FROM runs WHERE trace_id = ?",
                (trace_id,),
            ).fetchone()
            if asked is not None and asked["status"] == "abandoned":
                # A reaper-closed run stays closed: a late finish must not flip `abandoned` back to `ok`.
                return _the_reapers_word(trace_id, asked)
            stopped = bool(asked and asked["cancel_requested_ms"])
            parked_after_the_stop = stopped and status in PARKED
            if stopped and status.startswith("ok"):
                status = STATUS
            elif parked_after_the_stop:
                # Nor as waiting: a stop on the way to a pause leaves it stopped, and its filed cards close
                # with it below. A card folded in later is moot (`approvals.expire_stale`).
                status = STATUS
                output = stopped_while_waiting()
            # The write carries the guard too: the reaper can close the run between the read and this update.
            written = self.conn.execute(
                "UPDATE runs SET status = ?, ended_ts = ?, output = ? "
                "WHERE trace_id = ? AND status != 'abandoned'",
                (status, ended_ts, output, trace_id),
            )
            if asked is not None and not written.rowcount:
                now = self.conn.execute("SELECT status, output FROM runs WHERE trace_id = ?",
                                        (trace_id,)).fetchone()
                if now is not None:
                    return _the_reapers_word(trace_id, now)
            if parked_after_the_stop:
                # Before the withdraw, so the stop's own word is written, not "the run ended".
                close_cards(self.conn, trace_id,
                           by=asked["cancel_requested_by"] or "owner",
                           said=output, stamp=ended_ts)
            if status not in PARKED and _can_judge_the_cards(trace_id):
                # The run's end withdraws its own cards: none can be answered now.
                withdraw_ended(self.conn, trace_id, stamp=ended_ts, spare=parkfiles.open_spans(trace_id))
            # Constrained: completed after being denied a tool, computed from the event log so there is one
            # definition. `startswith` covers composite statuses (`ok:rate_limited`). A pause the run got past
            # is not a constraint: its later row under the span (resumed call or refusal) decides.
            if status.startswith("ok"):
                self.conn.execute(
                    "UPDATE runs SET constrained = 1 WHERE trace_id = ? AND EXISTS ("
                    "  SELECT 1 FROM events WHERE events.trace_id = runs.trace_id "
                    "    AND events.kind = 'tool_call' "
                    f"    AND {outcome_mod.sql((*outcome_mod.REFUSALS, *outcome_mod.WAITS), 'events')}"
                    f"    AND NOT ({outcome_mod.sql(outcome_mod.Outcome.HELD, 'events')} AND EXISTS ("
                    "      SELECT 1 FROM events later WHERE later.trace_id = events.trace_id "
                    "        AND later.span_id = events.span_id AND later.kind = 'tool_call' "
                    "        AND later.id > events.id)))",
                    (trace_id,),
                )
        return status, output

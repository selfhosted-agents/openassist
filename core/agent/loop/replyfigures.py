"""Keeps a finished reply's figures (`core.runs.replycheck`) beside its run, for a later reader to add up per model.

One `reply_check` checkpoint a reply, holding figures and the model that wrote it, never the reply's text. It
goes with the run's trace when log retention prunes it. An ending that is not a whole reply (a stop, a pause,
a refusal, an error) keeps none, and neither does a job, a background task or a one-shot run.
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import asdict

from core.agent.loop import replay
from core.runs import replycheck

__all__ = ["record"]

log = logging.getLogger(__name__)


def record(conn: sqlite3.Connection, trace_id: str, status: str, reply: str | None) -> None:
    """Measure `reply` and keep the figures. Called where a leg's ending is settled, as a stop can still turn an `ok` into `cancelled` there. Never raises: figures are
    not worth a turn."""
    if status != "ok":
        return
    try:
        asked = conn.execute("SELECT raw_prompt FROM runs WHERE trace_id = ? AND conversation_id IS NOT NULL AND job IS NULL AND parent_trace_id IS NULL",
                             (trace_id,)).fetchone()
        if asked is None:
            return
        wrote = conn.execute("SELECT provider, model, status FROM events WHERE trace_id = ? AND kind = 'model_call' AND COALESCE(purpose, '') = '' "
                             "AND status IN ('ok', 'truncated') ORDER BY id DESC LIMIT 1", (trace_id,)).fetchone()
        provider, model, ended = wrote if wrote is not None else (None, None, "")
        found = replycheck.check(reply or "", asked[0] or "", cut_off=ended == "truncated")
        replay.checkpoint(conn, trace_id, replycheck.KIND, {"rules": replycheck.RULES, "provider": provider, "model": model, **asdict(found)})
    except Exception as exc:                                              # noqa: BLE001
        # The type alone: a fault's own words can quote the reply.
        log.warning("the reply figures of run %s were not kept: %s", trace_id, type(exc).__name__)

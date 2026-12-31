"""One night of memory work, for the tests of the morning digest: the clock's curate run made for real on a day note, and the claims a chat or the owner added in the dark."""

from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from core.inference.model import ChatResult
from core.jobs import builtin
from core.jobs.scheduler import queue as queue_mod
from core.memory.adapters import folder
from core.memory.app import curate as curate_mod
from core.memory.factory import service as memory_service
from tests.doubles import scripted_asker, write_note

UTC = ZoneInfo("UTC")
DAY = "2026-12-13"
OLD = "- {} — curation, from memory/2026-12-01.md, 2026-12-01"


def at(hour: int, minute: int = 0, *, day: int = 14, zone: ZoneInfo = UTC) -> int:
    return int(datetime(2026, 12, day, hour, minute, tzinfo=zone).timestamp() * 1000)


NOW = at(8)         # the morning after the night of 13 to 14 December


class Model:
    """The utility model's answer, scripted: the digest is judged on what curation then did."""

    provider = "ollama-local"

    def __init__(self, answer: dict):
        self.answer = answer

    def chat(self, messages, **kwargs):
        return ChatResult(text=json.dumps(self.answer), model="scripted", provider=self.provider,
                          tokens_in=10, tokens_out=10)


def head(*claims: str) -> None:
    write_note("MEMORY.md", "# MEMORY\n" + "\n".join(OLD.format(c) for c in claims))


def day_note(*claims: str) -> None:
    write_note(folder.daily_path(DAY), f"# {DAY}\n" + "\n".join(f"- {c} — you, chat, {DAY}" for c in claims))


def record_run(conn, trace: str, status: str = "ok", output: str = "") -> None:
    conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, ended_ts, status, job, output) "
                 "VALUES (?, 'curate', 'memory', 'local', 'x', ?, ?, ?, 'curate', ?)", (trace, at(3), at(3, 5), status, output))
    conn.commit()


def clock_ran(conn, trace: str, when: int = at(3), status: str = "ok") -> None:
    taken = queue_mod.claim(conn, "curate", when)
    assert taken is not None
    queue_mod.finish(conn, taken, status, trace_id=trace)


def curate_night(conn, plan: dict, trace: str = "r1", *, attended: bool = True) -> curate_mod.Curated:
    """The nightly run, for real: curation on the day note, its decisions kept as the job keeps them, and the clock's claim for it."""
    record_run(conn, trace)
    done = curate_mod.curate(conn, trace_id=trace, day=DAY, asker=scripted_asker(Model(plan)), attended=attended)
    builtin._write_decisions(conn, trace, done.decisions)
    clock_ran(conn, trace)
    return done


def promote(index: int, claim: str, quote: str, **more) -> dict:
    return {"from": f"D{index}", "claim": claim, "quote": quote, **more}


def chat_wrote(conn, trace: str, actor: str, claim: str, when: int = at(4)) -> None:
    """One claim added to the day's note by `actor`, the write dated inside the night."""
    memory_service(conn).append_claim(DAY, claim, "you, chat, " + DAY, actor=actor, trace_id=trace)
    conn.execute("UPDATE memory_writes SET committed_ms = ?, intent_ms = ? WHERE trace_id = ?", (when, when, trace))
    conn.commit()

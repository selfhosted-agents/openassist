"""What a Stop did, as facts the screen words and a reload can draw again.

What was cut: commands and rooms the watcher took (`core.runs.stopwatch`), calls cut mid-flight with unknown
outcome, approved calls let finish under their tap, and background tasks stopped with it. The loop writes them
as a checkpoint (`collect`); the door puts them on the `done` frame (`read`) with the sentence composed here.
"""

from __future__ import annotations

import json
import sqlite3

from core.runs.cancel import BY_RESTART, RESTARTED
from core.runs.replay_rows import last_checkpoint

__all__ = ["KIND", "collect", "interrupted", "read", "read_many", "words"]

KIND = "stopped"

#: What a cutter's name says it took, in the owner's words, singular and plural.
_CUT = {"commands": ("killed a running command", "killed {n} running commands"), "rooms": ("stopped a connector's room", "stopped {n} connector rooms"),
        "model": ("ended the call to the model while it was still working", "ended {n} calls to the model while they were still working")}


def collect(conn: sqlite3.Connection | None, trace_id: str, *, cut: list[dict], let_finish: list[str]) -> dict:
    """The facts of one stop. `children` counts the background tasks this run started that were stopped with it; `restart` is a stop the
    agent's drain made for an update (`cancel.BY_RESTART`), not the owner's."""
    children, restart = 0, False
    if conn is not None:
        try:
            children = int(conn.execute("SELECT COUNT(*) FROM runs WHERE parent_trace_id = ? AND cancel_requested_ms IS NOT NULL",
                                        (trace_id,)).fetchone()[0])
            by = conn.execute("SELECT cancel_requested_by FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
            restart = by is not None and by[0] == BY_RESTART
        except sqlite3.Error:
            children = 0
    return {"cut": cut, "let_finish": let_finish, "children": children, **({"restart": True} if restart else {})}


def interrupted(conn: sqlite3.Connection, trace_id: str) -> dict:
    """The facts of a Stop that handed over to the next run, because the owner had sent a message the run had not read: the run's own facts (or none, for a run that was cut before it
    wrote any) with `interrupted` set. The door writes them back as the run's newest `stopped` checkpoint, so the thread row of the stopped run says so and a reload draws what the tab drew."""
    found = last_checkpoint(conn, trace_id, KIND)
    return {**(found if isinstance(found, dict) else {"cut": [], "let_finish": [], "children": 0}), "interrupted": True}


def words(facts: dict) -> str:
    """One sentence for the run's last row: `Stopped. Killed a running command; 1 background task stopped. bash was let finish.` Nothing cut says only `Stopped.`. A run that was interrupted
    to read a message says `Interrupted to read your message.` in place of `Stopped.`, and what it cut follows the same way (nothing, usually): the flow did not stop, but a call cut mid-flight is still said."""
    parts: list[str] = []
    for entry in facts.get("cut") or []:
        if entry.get("cut") == "in_flight":
            # A call that was neither approved by a tap nor read-only-and-quick is cut at once, so whether it did its work is not known.
            parts.append(f"cut {entry.get('tool') or 'a call'} mid-flight, and whether it finished is not known")
            continue
        one, many = _CUT.get(str(entry.get("cut")), (f"cut {entry.get('cut')}", f"cut {entry.get('cut')} x{{n}}"))
        parts.append((one if int(entry.get("count") or 0) == 1 else many).format(n=entry.get("count")))
    if facts.get("children"):
        parts.append(f"{facts['children']} background task{'s' if facts['children'] != 1 else ''} stopped")
    joined = "; ".join(parts)
    opening = "Interrupted to read your message." if facts.get("interrupted") else RESTARTED if facts.get("restart") else "Stopped."
    text = opening + (f" {joined[0].upper() + joined[1:]}." if parts else "")
    if facts.get("let_finish"):
        text += f" {', '.join(facts['let_finish'])} had already begun under your approval, so it was let finish and its result is recorded."
    return text


def read_many(conn: sqlite3.Connection, trace_ids: list[str]) -> dict[str, dict]:
    """`read` for a conversation's worth of runs in one query: `{trace_id: facts}` for those that were stopped by this path. The thread row carries them, so a reload, a
    second tab and a phone draw the Stop summary the tab that pressed Stop did."""
    if not trace_ids:
        return {}
    marks = ",".join("?" * len(trace_ids))
    out: dict[str, dict] = {}
    for row in conn.execute(f"SELECT trace_id, payload FROM checkpoints WHERE kind = ? AND trace_id IN ({marks}) ORDER BY seq", [KIND, *trace_ids]):
        try:
            found = json.loads(row["payload"])
        except (TypeError, ValueError):
            continue
        if isinstance(found, dict):
            out[row["trace_id"]] = {**found, "says": words(found)}
    return out


def read(conn: sqlite3.Connection, trace_id: str) -> dict | None:
    """The facts a stopped run wrote, with their words, or None when the run was not stopped by this path."""
    found = last_checkpoint(conn, trace_id, KIND)
    return {**found, "says": words(found)} if isinstance(found, dict) else None

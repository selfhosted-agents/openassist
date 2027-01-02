"""The stuck path: when a `light` subagent's own weak model earns it one re-run on `chat`.

Separate from routing (`route`): this asks, after a run ended weak, whether a bigger model can fix it.
A run stopped by a denial would be denied again, so every exclusion must clear, in order:

1. the run asked for `effort=light`;
2. it ended stuck (`budget_exceeded` or `error`);
3. its final leg (events since its last resume) carries no gateway deny and no refused tool call, the
   predicate `core/db/events.py`'s `constrained` uses, scoped to the leg (an earlier approved-past denial
   is not why it is stuck);
4. the row was not settled as a denial and is not marked `constrained` (checked directly too);
5. the light chain's first pick differs from the chat chain's.

This answers yes or no with the reason and writes the words (the report's "stuck: <reason>" line and the
retry's paragraph); it launches nothing. `core/agent/subagents/tasks.escalate_if_stuck` runs the retry, once
per delivered terminal leg.
"""

from __future__ import annotations

import sqlite3

from core import outcome as outcome_mod
from core.config import routing as dial_mod
from core.inference import resolve as resolve_mod

__all__ = ["should_escalate", "ended_stuck_on_light", "stuck_line", "tried_paragraph",
           "STUCK_STATUSES", "RETRYING"]

#: The two ways a `light` run reads as "the model could not do it" rather than "it is still
#: going" or "it was refused before it could try". Anything else (`ok`, `refused`,
#: `cancelled`, `abandoned`, `needs_approval`, `running`) is not a stuck run to retry.
STUCK_STATUSES = ("budget_exceeded", "error")

#: What each stuck status says in a sentence, in the report and in the retry's brief.
_STUCK_WORDS = {"budget_exceeded": "ran out of budget", "error": "ended in an error"}

#: The report's tail when the retry started. Pinned words: the owner reads them in the thread,
#: and the tree's "retry of <title>" node is where the owner sees it happen.
RETRYING = "retrying once on your chat models"

#: How much of the stuck attempt's last words ride into the retry's brief. A paragraph, not a
#: transcript: enough to say what it had, never enough to crowd out the task itself.
TRIED_CAP_CHARS = 600

#: ONE SHAPE OF "DENIED A TOOL" for the escalate decision: a gateway deny, an unattended
#: refusal and an owner's "refused by you" are refusals, and a card left held or a call parked
#: at the leg's end is the same kind of stop for this purpose (`outcome.REFUSALS`, `outcome.WAITS`) —
#: none of them is the model's fault. NOT the same question as `core/db/events.py`'s
#: `finish_run` writes to `runs.constrained`: that one ALSO excludes a held row
#: answered later under the same span ("A PAUSE THE RUN GOT PAST IS NOT A CONSTRAINT"), and
#: `core/security/audit.py` keys the column on the gateway's post-run ingest decision
#: (`decision != "allow"`), not on this shape at all. This query is scoped to the final leg
#: by `_final_leg_boundary` — do not carry it to `finish_run`, and do not merge the two.
_DENIED_TOOL_CALL_SQL = f"kind = 'tool_call' AND {outcome_mod.sql((*outcome_mod.REFUSALS, *outcome_mod.WAITS))}"


def _final_leg_boundary(conn: sqlite3.Connection, trace_id: str) -> int:
    """The `ts` the run's current leg began at, or 0 for a run that was never resumed.

    `core.agent.loop.replay.claim_resume` stamps a zero-latency `model_call` row,
    `status='resumed'`, at every leg boundary (`replay._stamp_the_resume`) — the same marker
    `replay.record_crash_terminal` reads to find a leg's own span. The latest one is where
    THIS leg started; anything before it belongs to a leg that already got its own decision.
    """
    row = conn.execute(
        "SELECT MAX(ts) AS ts FROM events WHERE trace_id = ? AND kind = 'model_call' "
        "AND status = 'resumed'", (trace_id,)).fetchone()
    return int(row["ts"]) if row and row["ts"] is not None else 0


def _final_leg_was_denied(conn: sqlite3.Connection, trace_id: str) -> bool:
    boundary = _final_leg_boundary(conn, trace_id)
    return conn.execute(
        f"SELECT 1 FROM events WHERE trace_id = ? AND ts >= ? AND {_DENIED_TOOL_CALL_SQL} "
        "LIMIT 1",
        (trace_id, boundary)).fetchone() is not None


def should_escalate(conn: sqlite3.Connection, trace_id: str) -> tuple[bool, str]:
    """Whether this `light` subagent's terminal leg earns one automatic re-run on `chat`.

    `True` only when every exclusion in the module docstring clears; otherwise `False` with
    the reason a caller's "stuck: <reason>" report names either way — including the `True`
    case, where the reason says which two models are involved rather than just that a retry
    is coming.
    """
    row = conn.execute(
        "SELECT status, effort, constrained, began_ms FROM runs WHERE trace_id = ?",
        (trace_id,)).fetchone()
    if row is None:
        return False, "no such run"
    if row["effort"] != "light":
        return False, "not effort=light"
    if row["status"] not in STUCK_STATUSES:
        return False, f"ended {row['status']}, not stuck"
    # A TASK THAT NEVER BEGAN (`began_ms` is stamped by `subagents.begin`): refused
    # (`runbus.launch`'s `stop_if_refused`, the agent's up-front 403) or failed to start
    # (`spawn._never_started`). The model never got to try, so a bigger one is not the cure, and
    # a refusal's retry mint would state a lineage the refusal was ruling out.
    if row["began_ms"] is None:
        return False, "it never started, so a bigger model is not the cure"
    if row["status"] == "denied" or row["constrained"]:
        return False, "denied a tool call, not weak"
    if _final_leg_was_denied(conn, trace_id):
        return False, "denied a tool call, not weak"

    dial = dial_mod.current()
    light = resolve_mod.resolve("background", dial=dial)
    light_chain = light.members if light.rule == resolve_mod.RULE_ROLE_CHAIN else ()
    chat_chain = resolve_mod.resolve("chat", dial=dial).members
    if not light_chain:
        return False, "no background model set"
    if light.pinned_here:
        # The owner kept the background models on this machine; a retry on the chat chain would read the task's pages and plugin output elsewhere.
        return False, "the background models are set to stay on this machine"
    if not chat_chain:
        # Distinct from the check below on purpose: "there is no chat model to escalate
        # to" and "light and chat already resolve to the same model" are different facts,
        # and collapsing them cost the owner-facing "stuck: <reason>" message its truth —
        # it named a chat model that does not exist.
        return False, "no chat model set"
    if light_chain[0] == chat_chain[0]:
        return False, "light already answers on the chat model"

    # THE REASON IS WHY IT IS STUCK, never that a retry is coming: the report's line is
    # "stuck: <reason> — retrying once on your chat models", and the chat model is named on
    # the retry's own node rather than said twice in one sentence.
    return True, f"{_STUCK_WORDS[row['status']]} on {'/'.join(light_chain[0])}"


def ended_stuck_on_light(conn: sqlite3.Connection, trace_id: str) -> bool:
    """Is this an `effort=light` run that ended stuck? The only kind whose report carries a
    "stuck:" line at all — a `standard` task that ran out of budget says so in its status,
    and has nothing bigger to be retried on."""
    row = conn.execute("SELECT status, effort FROM runs WHERE trace_id = ?",
                       (trace_id,)).fetchone()
    return row is not None and row["effort"] == "light" and row["status"] in STUCK_STATUSES


def stuck_line(reason: str, *, retrying: bool) -> str:
    """The line under a stuck light task's report header."""
    return f"stuck: {reason} — {RETRYING}" if retrying else f"stuck: {reason}"


def tried_paragraph(status: str, output: str | None) -> str:
    """The one paragraph a retry is handed about the attempt that got stuck.

    The stuck run's final words, capped and flattened to one line: what it had found is worth
    not re-finding, and a whole transcript would bury the task it was asked. Text a model wrote
    from pages it read, so it rides in as the brief's context, exactly as the task itself does.
    """
    said = " ".join((output or "").split())
    if len(said) > TRIED_CAP_CHARS:
        said = said[:TRIED_CAP_CHARS].rstrip() + "…"
    what = _STUCK_WORDS.get(status, f"ended {status}")
    had = f"What it had when it stopped: {said}" if said else "It left no answer."
    return (f"An earlier attempt at this task on a lighter model {what} before it finished. "
            f"{had} Use whatever of that helps, and finish the task.")

"""The per-turn trace: what one run did, as one ordered and versioned list of steps.

`steps_of` is the STORED half of a pair. The live half is the `span` frames the bus publishes
while the run happens (`core/agent/loop/frames.span_frame`), and a step here carries that frame's
fields for the same event — so a turn watched live and the same turn reopened are one account,
not two. `frontend/tests/fixtures/wire/turn-trace.json` holds both halves of one canonical run
side by side; `deploy/wire-contract.py` writes it and `tests/loop/test_trace.py` fails when it is
stale.

`TRACE_CONTRACT` follows the rule `core/agent/loop/frames.py` states beside `TURN_CONTRACT`: one
integer, bumped only when a field is removed or its meaning changes — never for an addition.
A KIND IS NOT A FIELD, though: an older reader has no arm for a step kind it has never seen
and would misdraw it (a client that predates `memory` folds it in with `answer`, the last
arm it knows), so `STEP_KINDS` growing bumped the contract to 2. `STEP_KINDS` names what a
trace step can be; `frontend/src/contract/wire.ts`'s `TraceStepKind` is the same seven names.

THE ORDERING RULE (`trace/2`):

1. `prompt` first: what was said (`runs.raw_prompt`), else the task the run executed.
2. Then `memory`, when the run recorded reading any: ONE step, built from `runs.memory_used`
   — the same list `core/agent/loop/frames.routed_frame` puts on the live `routed` frame — never
   from a second read of the notes table. Absent when the column is null, an empty list, or
   unparseable (an older row's comma-separated string): a step that could not be read back
   honestly is not drawn as one that read nothing.
3. Then every `events` row of the trace in `id` order. Id order matches live publish order
   because every writer — the loop's own sink and each metered purpose (`critic`, `compaction`,
   `presenter`, `curate`) alike — runs inline on the run's own thread, where `sink.emit` always
   precedes `on_event` (`core/agent/loop/executors.py`); a writer publishing from another thread after
   a later commit would break it. `ts` is not the order: two spans can share a millisecond.
4. A model call's thinking immediately after that model call, in `seq` order. `thinking` rows
   are filed under the PARENT model call's span (`core/db/events._emit_thinking`) and live in
   their own table, so their ids say nothing about where they sit among the events.
5. Thinking whose model call is not in the trace (a killed stream, a partial write) goes by its
   own `ts`, after every step stamped at or before it. Never dropped.
6. `answer` last, and only once the run has settled (status neither `queued` nor `running`). A
   resumed run is `running` again and has no answer until it ends.

A SPAWN STEP NAMES ONLY THE TASK IT STARTED: the `tool_call` of `spawn` carries `subagents`,
`[{trace_id, title, status, effort, model, why, outside, scope}]` (`scope` is None when the
child kept its parent's), present only on the row that RAN (`status`
`ok`) and has its own answer — `[]` on every other row under the same span, since migration
094 gives a pause, a critic challenge and an AskedAgain refusal their own `says` too, so `said`
alone no longer marks the row that ran. The candidates come from the child's
`runs.parent_trace_id` and `parent_span_id` — the run AND the call, because a local server
numbers its calls per reply and two runs, or two distinct spawns in one run, can share
`call_0` — narrowed to the trace id the row's OWN answer names (`answered["subagent"]`), plus
that child's escalation retry when one shares the call (`create_escalation_row` copies the
stuck task's `parent_span_id`). A field, not a kind, so `TRACE_CONTRACT` stays where it is;
stored-only, because the live `span` frame never carries it — the parent's `subagent` frame is
the live half. No other step has the key, and a trace with no spawn asks nothing more of the
store.

Overhead calls and skipped chain members are steps, flagged exactly as `span_frame` flags them.
An approval pause is the `tool_call` whose status is `needs_approval`; a resumed leg's rows
follow in id order. The one row left out is `replay.claim_resume`'s boundary stamp (a
`model_call` with status `resumed`): a clock marker for the crash sweep that no model answered
and the bus never published.

A DECIDED PAUSE CARRIES THE DECISION THAT ANSWERED IT: `approval_id, decision,
decided_at, decided_by, decided_via, scope`, the same six fields `frames.resumed_frame`
carries live and `DecideResult` carries on a deny that closes the run — one account of
"what was decided" on every side of the wire. Joined from `approvals` by SPAN and paired to
the n-th pause on that span by the window between it and the next pause there (a re-carded
span holds several, one per ask); absent, never null, on a pause nobody has decided yet. A
SEVENTH FIELD, `decision_verified`, says whether the row's tag verifies here
(`decision_mac.vouches`): the room can write the `approvals` table, so a row nothing signed is
shown as unverified — never as the owner's tap, and never ahead of a row that is. A field, not
a kind, so `TRACE_CONTRACT` stays where it is.

A pure read, like everything in this package.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable

from core import outcome as outcome_mod
from core.agent import toolbox
from core.config import fence
from core.agent.loop import frames as frames_mod
from core.views.reads import toolwhere
from core.runs import record as looprecord
from core.runs.cancel import UNSETTLED
from core.security import decision_mac
from core.security import metered as metered_mod
from core.security import posture as posture_mod
from core.sessions import transcript as transcript_mod
from core.tools import doing as doing_mod

#: `{trace: scope}` for child runs — `core.views.reads.subagents.scopes_of`, injected by the caller.
ScopesOf = Callable[[sqlite3.Connection, list[str]], dict[str, dict | None]]

__all__ = ["TRACE_CONTRACT", "STEP_KINDS", "steps_of", "read_outside"]

#: Bumped when a step changes shape or the ordering rule above changes — a KIND counts (see
#: the module docstring): 2 is `memory` joining the vocabulary. The client refuses a
#: contract it does not know rather than drawing it wrong.
TRACE_CONTRACT = 2
STEP_KINDS = ("prompt", "memory", "model_call", "model_skip", "thinking", "tool_call", "answer")

#: `replay.claim_resume`'s row. Not a step: see the module docstring.
_RESUME_MARK = "resumed"

#: The tool a turn starts a background task with (`core/agent/specs.py`). Its step names
#: the subagents it started — see the module docstring.
_SPAWN = "spawn"

#: A run's children by the call that spawned them, in the order they were spawned. `model` is
#: empty until a child starts; `_spawned` fills it from the spawn's own answer until then.
_CHILDREN = ("SELECT trace_id, parent_span_id, title, status, effort, route_why, "
             "escalated_from, NULLIF(model, '') AS model "
             "FROM runs WHERE parent_trace_id = ? ORDER BY rowid")

#: The calls that ran, one row per run and tool: the only record of what a run read itself.
_RAN = ("SELECT DISTINCT trace_id, tool FROM events WHERE kind = 'tool_call' AND " + outcome_mod.performed()
        + " AND tool IS NOT NULL AND trace_id IN ({marks})")

_EVENTS = ("SELECT id, span_id, parent_id, ts, kind, provider, model, tier, tool, tokens_in, "
           "tokens_out, cache_read, cost, allowed, latency_ms, status, outcome, input_summary, purpose, "
           "timings, on_machine "
           "FROM events WHERE trace_id = ? ORDER BY id")


#: A refusal the policy made before any card, in the sentence the loop hands the model (`core.agent.dispatch`: "Denied by policy [<rule>]: <reason>"): the
#: one record of that rule and reason, read back for the step's `rule` and `why`.
_POLICY_REFUSAL = re.compile(r"^Denied by policy \[([^\]\n]{1,120})\]: ([^\n]+)")


def _wall(rule: str | None, why: str | None) -> dict:
    """`rule` and `why` for a step a wall stopped, each only when it is there."""
    return {key: value for key, value in (("rule", rule), ("why", why)) if value}


#: What a step says when no text was kept for it, and when the prune has since emptied it.
_NOT_STORED = "retention off: text not stored"
_PRUNED = "text no longer kept"
# The statuses `_terminal` gives its synthetic model_call (a pause, a stop, a cap, a refusal, a
# failure): no model answered, so no text was ever stored for it and none is owed.
_TERMINAL = ("needs_approval", "cancelled", "error", "budget_exceeded", "refused")


def _kept(row, fields: tuple[str, ...]) -> dict:
    """The words kept for a call (`call_text`, migration 109), `{retention: line}` when none are:
    a call that was never kept, or one the prune has emptied. A request is returned as the JSON
    the writer stored."""
    if row is None:
        return {"retention": _NOT_STORED}
    if row["pruned_ms"] is not None:
        return {"retention": _PRUNED}
    return {name: row[name] for name in fields if row[name] is not None}


def _call_step(row, *, compaction: str | None) -> dict:
    """A `model_call` or `model_skip` row, in `span_frame`'s fields for that event."""
    step = {"kind": row["kind"], "ts": row["ts"], "span_id": row["span_id"],
            "parent_id": row["parent_id"], "provider": row["provider"],
            "model": row["model"], "tier": row["tier"], "tokens_in": row["tokens_in"],
            "tokens_out": row["tokens_out"], "cache_read": row["cache_read"],
            "cost": row["cost"], "allowed": row["allowed"],
            "latency_ms": row["latency_ms"], "status": row["status"]}
    # Omitted rather than sent empty or false, for the reasons `span_frame` gives for each.
    if row["input_summary"]:
        step["input_summary"] = row["input_summary"]
    # WHERE IT RAN is the fact the row recorded (migration 136), never the slug: `ollama-local` can be re-pointed. True it stayed, false it did not, absent when nobody said
    # (the live frame says the same, so a reopened turn reads as the watched one did).
    if row["on_machine"] is not None:
        step["local"] = bool(row["on_machine"])
    # THE PASS THAT MADE ROOM FOR THIS CALL (migration 091): joined the same way
    # `tool_outputs` joins onto a `tool_call` row, never onto `model_skip` — a skipped
    # member made no room for anything. An open JSON object, never enumerated here: new
    # fields may still be added to it, and this reader's only job is to hand the blob back.
    if compaction is not None and row["kind"] == "model_call":
        try:
            step["compaction"] = json.loads(compaction)
        except (ValueError, TypeError):
            pass
    # THE RECORDED WAITS (migration 077), exactly as `run_tree`'s `SELECT *` already carries
    # them and `SpanFrame.timings` now carries live too — this reader has its own line
    # anyway because a reopened trace has no live `Event` to read, only this row's raw TEXT.
    # Parsed here, not passed through: `span_frame` puts the plain object on the wire, and a
    # step read back after a reload must carry the identical shape or the two disagree on a
    # key both declare (`tests/loop/test_trace.py`'s field-parity test).
    if row["timings"]:
        # THE ROOM WRITES THIS ROW, and the room is untrusted: a corrupt `timings` TEXT
        # value must lose only this key, not 500 the whole trace (tests/loop/test_trace.py).
        try:
            step["timings"] = json.loads(row["timings"])
        except (ValueError, TypeError):
            pass
    # THE SAME TEST `span_frame` MAKES, on the column `metered.record` stamps: a purpose that
    # is ours (or unknown) is overhead; a purpose done FOR the owner is the owner's work, unflagged.
    purpose = row["purpose"]
    if purpose and metered_mod.PURPOSES.get(purpose, True):
        step.update(purpose=purpose, overhead=True, says=metered_mod.says_for(purpose))
    elif purpose == metered_mod.READER:
        # THE PAGE READER'S CALL is the owner's own work, not overhead, but the trace page draws it as the step the web path goes through.
        step["purpose"] = purpose
    return step


def _tool_step(row, *, given, says: str, step: int, ran=None) -> dict:
    """A `tool_call` row. `input` is `parsed_tool_input` over the redacted, capped string the
    sink kept in `tool_inputs` — the one the live frame computes from the same `tool_input` —
    and `None` when nothing was kept (a row older than migration 086)."""
    out = {"kind": "tool_call", "ts": row["ts"], "span_id": row["span_id"],
           "parent_id": row["parent_id"], "tool": row["tool"],
           "input": looprecord.parsed_tool_input(given), "says": says,
           "allowed": row["allowed"], "status": row["status"], "outcome": row["outcome"],
           "latency_ms": row["latency_ms"], "step": step}
    if row["input_summary"]:
        out["input_summary"] = row["input_summary"]
    if verb := doing_mod.doing(row["tool"] or ""):
        out["doing"] = verb
    if (code := looprecord.exit_of(row["tool"], says, ran["exit_code"] if ran else None)) is not None:
        out["exit"] = code
    if ran and ran["ran_ms"] is not None:
        out["ran_ms"] = ran["ran_ms"]
    return out


def read_outside(conn: sqlite3.Connection, traces: list[str]) -> set[str]:
    """The runs among `traces` that took in outside text THEMSELVES: one of their own calls ran
    and its tool's output arrives from outside (`toolbox.outside_content`).

    This is what "this task read outside text" means, so it is not `runs.posture_internet`: since
    the sentinel's answers carry the session's posture, that column is raised on every run of a
    session that read a page, including a run that read nothing. A child's reads are shown on
    the child, never on its parent. A call that ended in error counts: the sentinel taints on
    the allow, so a failed fetch may still have brought text in."""
    if not traces:
        return set()
    marks = ", ".join("?" for _ in traces)
    return {row["trace_id"] for row in conn.execute(_RAN.format(marks=marks), traces)
            if toolbox.outside_content(row["tool"])}


def _children_by_call(conn: sqlite3.Connection, trace_id: str) -> dict[str, list]:
    """The run's subagents keyed by the spawn call that started each. Empty on a database
    behind migration 092, which has no parent link to join on and so no subagents."""
    try:
        rows = conn.execute(_CHILDREN, (trace_id,)).fetchall()
    except sqlite3.OperationalError as exc:
        # Only a missing column is a store behind a migration; a locked or broken database
        # is not a spawn that started nothing, and says so as itself.
        if "no such column" not in str(exc):
            raise
        return {}
    children: dict[str, list] = {}
    for row in rows:
        children.setdefault(row["parent_span_id"], []).append(row)
    return children


def _spawned(conn: sqlite3.Connection, children: list, said: str,
             scopes_of: ScopesOf | None) -> list[dict]:
    """A spawn step's `subagents`: the child THIS row's own answer names, plus that child's
    escalation retry if the candidates share one (`escalated_from` points back at it) — never
    a sibling that merely shares the call id, which a re-minted `call_0` can hand to a second,
    unrelated spawn. A child that has not started has no `runs.model` yet, so the model its
    spawn answered with stands in — the one the node will run on."""
    answered: dict = {}
    if said:
        try:
            parsed = json.loads(said)
        except (ValueError, TypeError):
            parsed = None
        answered = parsed if isinstance(parsed, dict) else {}
    named = answered.get("subagent")
    wanted = ([row for row in children
              if row["trace_id"] == named or row["escalated_from"] == named] if named else [])
    scopes = scopes_of(conn, [row["trace_id"] for row in wanted]) if scopes_of and wanted else {}
    read = read_outside(conn, [row["trace_id"] for row in wanted])
    return [{"trace_id": row["trace_id"], "title": row["title"], "status": row["status"],
             "effort": row["effort"],
             "model": row["model"] or (answered.get("model")
                                       if row["trace_id"] == named else None),
             "why": row["route_why"], "outside": row["trace_id"] in read,
             "scope": scopes.get(row["trace_id"])} for row in wanted]


def _memory_items(raw: str | None) -> list[dict] | None:
    """`runs.memory_used`, parsed back to the list `retrieval.memory_block` handed the run —
    `None` for anything that is not a non-empty JSON list, so a legacy comma-separated
    string (predating the JSON rows) yields no step rather than a crash or a fabricated
    one."""
    if not raw:
        return None
    try:
        items = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not isinstance(items, list) or not items:
        return None
    return [item for item in items if isinstance(item, dict)] or None


def _memory_step(items: list[dict], ts) -> dict:
    """The one `memory` step, right after `prompt` — `bytes` summed over what each item
    actually carries, `None` rather than 0 when NOTHING in the list is sized (a legacy
    pinned item may have none), the same rule `core/views/reads/runs.py`'s `memory_bytes` follows
    so the two never disagree about whether anything was sized at all. Never re-read from a
    table."""
    sized = [item.get("bytes") for item in items if item.get("bytes") is not None]
    return {"kind": "memory", "ts": ts, "items": items,
            "bytes": sum(sized) if sized else None, "count": len(items)}


def _stamp(value) -> int:
    """A stamp the room may have written as anything; 0 when it is not an integer."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def steps_of(conn: sqlite3.Connection, trace_id: str, *,
             scopes_of: ScopesOf | None = None) -> dict | None:
    """One run as `trace/2`, or `None` for a run this store has never seen.

    `scopes_of` is the reader of a spawned child's scope, handed in by the caller
    (`core.views.reads.subagents.steps_of` binds it) because this module does not import
    `core.views.reads.subagents`. Without it every spawn step's `scope` is None."""
    run = conn.execute(
        "SELECT trace_id, task, raw_prompt, status, started_ts, ended_ts, model, output, "
        "memory_used, posture_memory, posture_internet FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
    if run is None:
        return None

    rows = [r for r in conn.execute(_EVENTS, (trace_id,)).fetchall()
            if not (r["kind"] == "model_call" and r["status"] == _RESUME_MARK)]
    # BOTH SIDE TABLES ARE KEYED BY THE WRITING EVENT'S OWN ROW (migration 094): a paused call
    # emitted twice under one id — the pause, then the resumed execution — is two different
    # event rows, and each keeps only what IT wrote. No "last row wins" pick is needed: the
    # pause's row never had an output to begin with, and the resume's row can never be read as
    # anyone else's.
    kept = conn.execute(
        "SELECT event_id, output, reason, isolated, box, hosts, exit_code, ran_ms FROM tool_outputs WHERE trace_id = ?",
        (trace_id,)).fetchall()
    outputs = {row["event_id"]: row["output"] for row in kept}
    # THE EXIT CODE AND RUN TIME RECORDED WITH THE ROW (167); an older row's exit is parsed back (`exit_of`).
    ran = {row["event_id"]: row for row in kept}
    # WHY A CALL FAILED rides its output's row (migration 096); a call that worked has none,
    # and its step omits the key exactly as the live `span` frame does.
    reasons = {row["event_id"]: row["reason"] for row in kept if row["reason"]}
    wheres = {row["event_id"]: toolwhere.ran_where(row["isolated"], row["box"], row["hosts"])
              for row in kept}
    inputs = dict(conn.execute(
        "SELECT event_id, input FROM tool_inputs WHERE trace_id = ?", (trace_id,)).fetchall())
    compactions = dict(conn.execute(
        "SELECT span_id, record FROM compaction_records WHERE trace_id = ?",
        (trace_id,)).fetchall())
    texts = {row["event_id"]: row for row in conn.execute(
        "SELECT event_id, system, request, response, pruned_ms FROM call_text "
        "WHERE trace_id = ?", (trace_id,)).fetchall()}
    spawned = any(r["kind"] == "tool_call" and r["tool"] == _SPAWN for r in rows)
    children = _children_by_call(conn, trace_id) if spawned else {}
    reach = transcript_mod.reach_of_children(conn, [trace_id]) if spawned else {}
    unfinished = transcript_mod.unfinished_children(conn, [trace_id]) if spawned else {}

    # THE DECISIONS THIS TRACE HAS — a separate read from `outputs`/`inputs` above,
    # so the sibling's own edit to that block and this one apply cleanly on top of each
    # other. Only DECIDED rows: `decided_at IS NOT NULL` is `decide()`'s and
    # `close_denied_run`'s own test for "acted on", and a pending approval has nothing to
    # attach. Each comes back with `verified` (`decision_mac.vouches`): the cell mounts this
    # database read-write, so a row is the owner's tap only when its tag says so.
    decisions: dict[str, list] = {}
    for decided_row in decision_mac.decided_rows(conn, trace_id):
        decisions.setdefault(decided_row["span_id"], []).append(decided_row)
    # Each pause's WINDOW: from its own stamp to the next pause on the same span — a re-carded
    # span asks again only after the leg the first tap lifted, so its first decision was
    # stamped in between. `decided_at` is bound into the tag, so a verified row cannot be
    # moved into another pause's window, and a deleted row leaves its pause undecided rather
    # than handing the next pause's decision to it.
    # THE WALL THAT HELD EACH PAUSE, AND WHY: the card's own row, a span's nth row for its nth pause, as `_answer` pairs decisions. Pending or decided alike:
    # a card nobody has answered yet held its call under a rule too.
    walls: dict[str, list] = {}
    for held_row in conn.execute("SELECT span_id, rule, reason FROM approvals WHERE trace_id = ? ORDER BY id", (trace_id,)):
        walls.setdefault(held_row["span_id"], []).append(held_row)
    paused_at: dict[str, list[int]] = {}
    for row in rows:
        if row["kind"] == "tool_call" and row["outcome"] == outcome_mod.Outcome.HELD:
            paused_at.setdefault(row["span_id"], []).append(_stamp(row["ts"]))

    def _answer(span_id, nth: int) -> dict | None:
        """The decision that answered the `nth` pause on `span_id`, taken off its queue: the
        first row in id order inside the pause's window that verifies, else the first that
        does not — shown as unverified, never ahead of a row that verifies."""
        queue = decisions.get(span_id) or []
        stamps = paused_at.get(span_id) or []
        since = stamps[nth] if nth < len(stamps) else 0
        until = stamps[nth + 1] if nth + 1 < len(stamps) else None
        inside = [d for d in queue if _stamp(d["decided_at"]) >= since
                  and (until is None or _stamp(d["decided_at"]) < until)]
        pick = next((d for d in inside if d["verified"]), inside[0] if inside else None)
        if pick is not None:
            queue.remove(pick)
        return pick

    thoughts: dict[str, list] = {}
    for row in conn.execute(
            "SELECT id, span_id, seq, ts, text FROM thinking WHERE trace_id = ? "
            "ORDER BY seq, id", (trace_id,)).fetchall():
        thoughts.setdefault(row["span_id"], []).append(row)

    def thought(row) -> dict:
        return {"kind": "thinking", "ts": row["ts"], "parent_id": row["span_id"],
                "text": row["text"], "index": row["seq"]}

    body: list[dict] = [{"kind": "prompt", "ts": run["started_ts"],
                         "text": run["raw_prompt"] if run["raw_prompt"] is not None
                         else run["task"]}]
    # THE COMPOSED PROMPT is the first kept call's system text; a run with no model call has
    # nothing to say about it yet.
    turns = [r["id"] for r in rows if r["kind"] == "model_call" and not r["purpose"]
             and r["status"] not in _TERMINAL]
    if turns:
        body[0].update(_kept(texts.get(turns[0]), ("system",)))
    memory_items = _memory_items(run["memory_used"])
    if memory_items:
        body.append(_memory_step(memory_items, run["started_ts"]))
    # The running count `runbus.publish` stamps on each live `tool_call` frame — and that a
    # resume seeds from `COUNT(*)` of these same rows — so a step reads the same number either
    # way.
    tool_calls = 0
    pauses_seen: dict[str, int] = {}
    for row in rows:
        if row["kind"] == "tool_call":
            tool_calls += 1
            said = outputs.get(row["id"]) or ""
            step = _tool_step(row, given=inputs.get(row["id"]), says=said,
                              step=tool_calls, ran=ran.get(row["id"]))
            if fence.ignored(said):
                step["ignored"] = True
            if row["id"] in reasons:
                step["reason"] = reasons[row["id"]]
                if notice := frames_mod.notice_for(row["tool"] or "", reasons[row["id"]], step.get("input")):
                    step["notice"] = notice
            step.update(wheres.get(row["id"], {}))
            if row["tool"] == _SPAWN:
                step["subagents"] = (_spawned(conn, children.get(row["span_id"], []), said, scopes_of)
                                     if said and row["status"] == "ok" else [])
                # WHERE THEIR CALLS WENT, for the receipt and the Left and Stayed blocks: absent when the call started nothing. AND HOW MANY OF THEM ARE NOT
                # OVER, even none, on every spawn that ran: the receipt is partial while it is above 0 (`work_by_trace` says the same of the thread's lines).
                if step["subagents"] and (trace_id, row["span_id"]) in reach:
                    step["reach"] = reach[(trace_id, row["span_id"])]
                if row["outcome"] != outcome_mod.Outcome.HELD:
                    step["unfinished"] = unfinished.get((trace_id, row["span_id"]), 0)
            # THE DECISION THAT ANSWERED THIS PAUSE, folded onto the step after the
            # fact — same pattern as `subagents` above — rather than threaded through
            # `_tool_step` itself, which the sibling also edits (its `tool_outputs` query).
            if row["outcome"] == outcome_mod.Outcome.HELD:
                nth = pauses_seen.get(row["span_id"], 0)
                pauses_seen[row["span_id"]] = nth + 1
                decided = _answer(row["span_id"], nth)
                if decided is not None:
                    step.update(decision_mac.shown(decided))
                if held := walls.get(row["span_id"]):
                    card = held[min(nth, len(held) - 1)]
                    step.update(_wall(card["rule"], card["reason"]))
            elif row["outcome"] == outcome_mod.Outcome.REFUSED and (refused := _POLICY_REFUSAL.match(said)):
                step.update(_wall(refused[1], refused[2]))
            body.append(step)
        else:
            step = _call_step(row, compaction=compactions.get(row["span_id"]))
            if (row["kind"] == "model_call" and not row["purpose"]
                    and row["status"] not in _TERMINAL):
                step.update(_kept(texts.get(row["id"]), ("request", "response")))
            body.append(step)
        body.extend(thought(t) for t in thoughts.pop(row["span_id"], []))

    # After the LAST step stamped at or before it, so one out-of-order stamp earlier in the
    # run cannot pull it ahead of work that happened first; and never in front of the prompt.
    for orphan in sorted((t for group in thoughts.values() for t in group),
                         key=lambda t: (t["ts"] or 0, t["id"])):
        when = orphan["ts"] or 0
        at = 1 + max((i for i, step in enumerate(body) if (step["ts"] or 0) <= when),
                     default=0)
        body.insert(at, thought(orphan))

    # A run still going has not settled, so its trace has no `answer` step yet.
    if run["status"] not in UNSETTLED:
        body.append({"kind": "answer", "ts": run["ended_ts"], "text": run["output"],
                     "status": run["status"]})

    return {"contract": f"trace/{TRACE_CONTRACT}", "trace_id": run["trace_id"],
            "status": run["status"], "started_ts": run["started_ts"],
            "ended_ts": run["ended_ts"], "model": run["model"],
            # The SESSION's posture as the run's sentinel answers last carried it (migration
            # 102), additive on trace/2: `"both read"` or null. It is what the memory rule ran
            # under, not what this run read, so a run that read nothing in a tainted session
            # says it; `read_outside` is the per-run read. Never derived here from the steps.
            "posture": {"memory_and_web": posture_mod.memory_and_web(
                run["posture_memory"], run["posture_internet"])},
            "steps": [{"seq": n, **step} for n, step in enumerate(body)]}

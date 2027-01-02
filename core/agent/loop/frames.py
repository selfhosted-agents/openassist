"""What a client learns, as frames: the shaping half of the detached-run bus.

Frames are shaped once, here, so every subscriber gets the same ones; nothing here knows about the bus's
topics or replay ring (`runbus` re-exports every name).
"""

from __future__ import annotations

import json
from dataclasses import asdict, is_dataclass

from core.compaction.domain.record import receipt_facts
from core import outcome as outcome_mod
from core.config import fence
from core.rooms.domain.ticket import plugin_of
from core.runs import notices as notices_mod
from core.runs import toolrefused
from core.runs.record import exit_of, parsed_tool_input, redacted_tool_input
from core.security import metered as metered_mod
from core.tools import doing as doing_mod
from core.tools import folders as folders_mod
from core.types import now_ms

__all__ = ["sse", "routed_frame", "span_frame", "delta_frame", "waiting_frame", "subagent_frame", "tool_started_frame", "tool_settled_frame", "tool_progress_frame",
           "steered_frame", "steer_taken_frame", "reports_taken_frame", "finishing_frame", "compacting_frame",
           "resumed_frame", "frame_for_event", "reasoning_visibility", "REASONING_OMITTED",
           "TURN_CONTRACT", "TURN_FRAMES"]

#: One integer per wire shape (`turn`, `trace`, `approval`): adding a field does not bump it, removing or
#: changing one does. A browser seeing a mismatch on `hello` reloads; other consumers refuse a higher number
#: (`frontend/src/contract/wire.ts` states the same rule).
TURN_CONTRACT = 1

#: The turn-frame vocabulary in reading order, to compare against (`test_wire_contract.py`, `wire.ts`); publish
#: sites keep their literals for the frame census. A new name is additive.
TURN_FRAMES = ("accepted", "queued", "routed", "span", "delta", "waiting", "done", "error",
               "lost", "resumed", "subagent", "tool_started", "tool_settled", "ping", "steered", "steer_taken", "reports_taken", "finishing", "compacting",
               "tool_progress")


def routed_frame(spec, route, started_ts: int | None = None,
                 steps_before: int = 0, memory: list | None = None) -> dict:
    """What the client learns once the router decided: the denominators ("step 18 of 75"), `started_ts`,
    where this leg's numbering starts, and the run's `memory_used` (None for none).
    """
    # Lazy: the trace path keeps its module-level imports to a short list, and the router is not on it.
    from core.inference.router import route_words

    caps = getattr(route, "caps", None)
    return {
        "goal": spec.goal, "ns": route.ns, "adapter": route.adapter,
        "model": route.model, "rules_fired": list(route.rules_fired),
        "cap_max_tokens": getattr(caps, "max_tokens", None),
        "cap_max_tool_calls": getattr(caps, "max_tool_calls", None),
        "cap_max_wall_s": getattr(caps, "max_wall_clock_s", None),
        "started_ts": started_ts,
        "steps_before": steps_before,
        "route_words": route_words(route.rules_fired),
        "allowed": route.allowed, "reason": route.reason,
        "local_only": route.local_only,
        "memory": list(memory) if memory else None,
        "reasoning": reasoning_visibility(route.model),
    }


#: Models returning encrypted reasoning (empty `thinking` beside a signature); `test_frames.py` pins only this tuple.
REASONING_OMITTED = ("opus", "sonnet", "fable", "mythos")


def reasoning_visibility(model: str | None) -> str:
    """`"private"` when the model will not send its reasoning, else `"shown"`; a substring match, as ids vary."""
    name = (model or "").lower()
    return "private" if any(family in name for family in REASONING_OMITTED) else "shown"


def waiting_frame(model: str, seconds: float, until_ms: int,
                  reason: str = "rate-limited") -> dict:
    """A chain wait about to start: a status line, not a step (the next call's attempt entry records it)."""
    return {"model": model, "seconds": seconds, "until_ms": until_ms, "reason": reason}


def subagent_frame(subagent: str, title: str, status: str, model: str | None,
                   why: str | None) -> dict:
    """A background task this turn started, on the parent's topic; `subagent` is the child's trace."""
    return {"subagent": subagent, "title": title, "status": status, "model": model,
            "why": why}


def tool_started_frame(trace_id: str, span_id: str, tool: str, summary: str = "") -> dict:
    """A tool call has begun: the one live fact a stored span cannot say. Ring-only; its `span` frame ends it.

    `plugin` is its room (null for built-ins); `summary` its redacted one-liner, so a helper shows what it runs; `doing` is what the mark and the live line say while it runs (`core.tools.doing`), absent for a built-in."""
    return {"trace_id": trace_id, "span_id": span_id, "tool": tool, "plugin": plugin_of(tool), "summary": summary, "ts": now_ms(),
            **({"doing": verb} if (verb := doing_mod.doing(tool)) else {})}


def tool_settled_frame(trace_id: str, span_id: str) -> dict:
    """A `tool_started` call that will not run (held, refused, or sent back), taken back; its `span` still lands."""
    return {"trace_id": trace_id, "span_id": span_id, "ts": now_ms()}


def tool_progress_frame(trace_id: str, span_id: str, tail: list[str], lines: int, nbytes: int) -> dict:
    """A running call's last lines (`livetail`) with lines and bytes printed so far; ring keeps the newest, the model never reads it."""
    return {"trace_id": trace_id, "span_id": span_id, "tail": list(tail), "lines": lines, "bytes": nbytes, "ts": now_ms()}


def steered_frame(trace_id: str, message_id: int | None, client_msg_id: str | None = None, trusted: bool = True,
                  text: str = "") -> dict:
    """The door accepted a mid-run message: `message_id` and `text` let other tabs draw it. `trusted` false
    means the sentinel did not confirm it; the model reads it, and an outbound string quoting it asks."""
    return {"trace_id": trace_id, "message_id": message_id, "client_msg_id": client_msg_id, "trusted": trusted,
            "text": text, "ts": now_ms()}


def steer_taken_frame(trace_id: str, message_ids: list, skipped_calls: list, answered: bool = False) -> dict:
    """The loop read those messages. `skipped_calls` were overtaken and told "Not run". `answered`: the run
    had answered and the next words continue that one answer."""
    return {"trace_id": trace_id, "message_ids": list(message_ids), "skipped_calls": list(skipped_calls), "answered": bool(answered), "ts": now_ms()}


def reports_taken_frame(trace_id: str, tasks: list, answered: bool = False) -> dict:
    """The loop was handed those tasks' reports at a step boundary; `answered`: it rewrites its answer with them, replacing the old."""
    return {"trace_id": trace_id, "tasks": list(tasks), "answered": bool(answered), "ts": now_ms()}


def finishing_frame(trace_id: str, tool: str) -> dict:
    """A stop landed during an approved call, which is let finish; said once so the screen is not silent."""
    return {"trace_id": trace_id, "tool": tool, "ts": now_ms()}


def compacting_frame(trace_id: str, done: bool, *, on_machine: bool | None = None, budget_s: int | None = None, trimmed: bool | None = None) -> dict:
    """The loop is writing a conversation checkpoint (`done` false) or finished (`done` true), so the wait has a
    name; a pass says `on_machine` and `budget_s` at start and `trimmed` at end."""
    facts = {"on_machine": on_machine, "budget_s": budget_s, "trimmed": trimmed}
    return {"trace_id": trace_id, "done": bool(done), **{k: v for k, v in facts.items() if v is not None}, "ts": now_ms()}


def notice_for(tool: str, reason: str | None, arguments) -> dict | None:
    """`notices.notice_of`, naming a read-only folder from the server's record (`refused_folder`), never the model's words.

    Live frames ask the raw arguments; a reopened step the capped ones, which may not name a folder."""
    return notices_mod.notice_of(tool, reason, folders_mod.noticed(tool, reason, arguments))


def span_frame(event, purpose: str | None = None) -> dict:
    """One ledger row as it lands, with its `purpose`, so a pinned helper call is not read as the answer's first step."""
    says = metered_mod.says_for(purpose)
    return {
        "kind": event.kind, "span_id": event.span_id, "parent_id": event.parent_id,
        # The Stop button needs to name the run; before `done` this is where the client learns it.
        "trace_id": event.trace_id,
        "ts": event.ts,
        "provider": event.provider, "model": event.model, "tier": event.tier,
        "tool": event.tool, "tokens_in": event.tokens_in, "tokens_out": event.tokens_out,
        "cache_read": event.cache_read, "cost": event.cost,
        "allowed": event.allowed,
        "latency_ms": event.latency_ms, "status": event.status,
        # WHAT A TOOL CALL CAME TO (`core.outcome`), the one word every screen reads it by; the same on a reopened turn.
        **({"outcome": event.outcome} if event.kind == "tool_call" and getattr(event, "outcome", None) else {}),
        **({"text": event.text} if getattr(event, "text", None) else {}),
        **({"input_summary": event.input_summary}
           if getattr(event, "input_summary", "") else {}),
        # Arguments parsed back from the stored redacted string, so live and reopened turns agree.
        **({"input": parsed_tool_input(redacted_tool_input(event.tool_input))}
           if event.kind == "tool_call" and event.tool_input is not None else {}),
        # The tool's output as the model saw it, on a tool_call only; untrusted, rendered as text.
        **({"says": event.says}
           if event.kind == "tool_call" and getattr(event, "says", "") else {}),
        # WHY A REFUSED CALL DID NOT RUN, in the words the model was given without the rule's id (`core.runs.toolrefused`): the row's reason, the same on a reopened turn.
        **({"why": reason} if event.kind == "tool_call" and getattr(event, "outcome", None) in outcome_mod.REFUSALS and (reason := toolrefused.why(getattr(event, "says", ""))) else {}),
        # What the mark and the live line said while the call ran (`core.tools.doing`), so the stored span agrees; none for a built-in.
        **({"doing": verb} if event.kind == "tool_call" and event.tool and (verb := doing_mod.doing(event.tool)) else {}),
        **({"reason": event.reason}
           if event.kind == "tool_call" and getattr(event, "reason", None) else {}),
        # A shell call's exit code and how long the tool ran, as recorded, so its row reads "Failed · exit 1 · 0.4s" whatever the model says of it.
        **({"exit": code} if event.kind == "tool_call" and (code := exit_of(event.tool, getattr(event, "says", ""), getattr(event, "exit", None))) is not None else {}),
        **({"ran_ms": event.ran_ms} if event.kind == "tool_call" and getattr(event, "ran_ms", None) is not None else {}),
        # A PAGE THAT HELD INSTRUCTIONS FOR AN ASSISTANT, in the platform's words before its fence (`fence.ignored`): the thread says so in one quiet line.
        **({"ignored": True}
           if event.kind == "tool_call" and fence.ignored(str(getattr(event, "says", "") or "")) else {}),
        # A plugin's sign-in or folder failure, said by the platform (`core.runs.notices`): what failed and the tap that fixes it, which a page draws as a system notice.
        **({"notice": notice}
           if event.kind == "tool_call" and (notice := notice_for(event.tool or "", getattr(event, "reason", None), event.tool_input)) else {}),
        # Whether a `bash` call ran behind a real boundary (`core.sandbox`): `false` on the compose lane.
        **({"isolated": event.isolated}
           if event.kind == "tool_call" and getattr(event, "isolated", None) is not None
           else {}),
        **({"box": event.box}
           if event.kind == "tool_call" and getattr(event, "box", None) else {}),
        # The hosts a plugin room could reach: `[]` is no network, absent is no claim.
        **({"hosts": list(event.hosts)}
           if event.kind == "tool_call" and getattr(event, "hosts", None) is not None else {}),
        # Where the call ran, as recorded (`Event.on_machine`): absent when unmeasured, never guessed.
        **({"local": bool(event.on_machine)} if getattr(event, "on_machine", None) is not None else {}),
        **({"timings": event.timings} if event.timings else {}),
        # THE PASS THAT MADE ROOM FOR THIS CALL, as the facts a receipt reads ("1 rebuild"): the same keys a reopened turn's line carries (`core.sessions.transcript`), never the checkpoint's words.
        **({"compaction": receipt_facts(event.compaction)} if event.kind == "model_call" and getattr(event, "compaction", None) else {}),
        **({"purpose": purpose, "overhead": True,
            **({} if event.kind == "tool_call" and getattr(event, "says", "") else {"says": says})}
           if purpose and metered_mod.PURPOSES.get(purpose, True) else {}),
        # The page reader's call is the owner's work (no `overhead`), named so the trace can draw the path a web page took.
        **({"purpose": purpose} if purpose == metered_mod.READER else {}),
    }


def delta_frame(label: str, channel: str, block: str, text: str) -> dict:
    """A piece of model output for whoever waits: `label` `answer`, or the metering purpose; `block` changes
    per call. Not an `events` row, so streaming never touches the efficiency denominator.
    """
    frame = {"label": label, "channel": channel, "block": block, "text": text}
    if label != metered_mod.ANSWER:
        frame["says"] = metered_mod.PURPOSE_WORDS.get(label, label)
    return frame


#: `decision_mac.SHOWN`, spelled here (`test_trace.py::test_live_and_stored_agree_on_the_decision`).
_DECISION_SHOWN = ("approval_id", "decision", "decided_at", "decided_by", "decided_via",
                   "scope", "decision_verified")


def resumed_frame(trace_id: str, decision: dict | None = None) -> dict:
    """The `resumed` frame for a second leg, with the lifting decision when given, so a live tab learns it."""
    return {
        "trace_id": trace_id, "ts": now_ms(),
        **({key: decision[key] for key in _DECISION_SHOWN if key in decision}
           if decision else {}),
    }


def frame_for_event(event) -> tuple[str, dict]:
    """The bus frame for one loop event: `delta` for answer words, `span` for the rest; shared with `resume.py`."""
    if event.kind == "answer_text":
        # A fresh block id per event, so separate blocks never merge.
        block = f"{event.trace_id[:8]}-{metered_mod._next_block()}"
        return "delta", delta_frame(metered_mod.ANSWER, "answer", block, event.text or "")
    return "span", span_frame(event)


def sse(event: str, payload) -> bytes:
    """The one SSE encoder; `default=str` so a stray datetime cannot 500 a stream."""
    if is_dataclass(payload) and not isinstance(payload, type):
        payload = asdict(payload)
    return f"event: {event}\ndata: {json.dumps(payload, default=str)}\n\n".encode()

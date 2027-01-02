"""The local agent's toolbox (DESIGN C4, C8): the full set the owner chose, writes and shell included.

The guardrails that make it defensible:

* every call is authorised by the gateway before this module is reached;
* memory verbs live in the memory layer and are reached through the memory door, which logs each call;
* `web_fetch` is performed by the gateway, and the main model sees only the reader model's answer;
* `bash` runs in the runner's `/workspace` over a socket, capped and timed to what the run has left;
* bare writes and irreversible commands stop for approval;
* `system_state` takes no arguments and reads only this machine's probes.

Each tool answers in a sentence (`perform` returns a `ToolResult`); an error is a sentence, never a traceback.
"""

from __future__ import annotations

import contextlib
import functools
import json
import sqlite3
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import urlsplit

from core import runtime
from core.clients import web as web_client
from core.jobs.scheduler import authored as authored_mod, schedule as schedule_mod, sentence as sentence_mod
from core.agent.bash import (DEFAULT_WORKSPACE, MAX_OUTPUT_BYTES,
                             WORKSPACE_ENV, _bash, _bash_cwd, workspace)
from core.security import gateway_client, taskcard
# Module level: neither closes a cycle, and `deferred_imports` has no headroom.
from core.compaction.adapters import outputs as recall_mod
from core.memory import door as door_mod
from core.proposals import reports as reports_mod
from core.memory import wiring
from core.agent import skill_ops
from core.agent import fetchsource as fetchsource_mod, offline as offline_mod, pagereader, specs as toolspecs
from core.runs.record import ToolResult, conversation_of
from core.agent.web import cache as pagecache
from core.sessions import rail as rail_mod
from core.sessions import clean as clean_mod
from core.types import FailedAnswer
# Re-exported from `toolrender`, what a model is shown of a gateway call.
from core.agent.render import (DATA_BANNER, FETCH_SOURCE_HEAD, PAGE_NOT_KEPT,
                                      _approval_fields, _render_fetch, _render_search,
                                      approval_fields, gateway_result, not_run_sentence,
                                      plugin_data, reader_data, tool_listing)
from core.agent import history as history_mod
from core.agent import selfstate as selfstate_mod
from core.settings import selfmanage as selfmanage_mod
from core.tools import coerce as coerce_mod
from core.tools import mcp as mcp_tools
from core.tools import registry

__all__ = ["TOOL_SPECS", "PARALLEL_SAFE", "PER_HOST_FETCHES", "PERFORMED_BY_THE_GATEWAY", "READ_ONLY", "MEMORY_READS", "LOAD_SKILL",
           "offered_specs", "DATA_BANNER",
           "FETCH_SOURCE_HEAD", "PAGE_NOT_KEPT",
           "WORKSPACE_ENV", "DEFAULT_WORKSPACE", "MAX_OUTPUT_BYTES",
           "workspace",
           "outside_content", "Approval",
           "refused_whatever_the_decision", "unreadable", "declared_calls",
           "perform", "execute", "run_through_the_gateway", "not_run_sentence", "tool_names",
           "approval_fields", "gateway_result", "plugin_data", "tool_listing", "reader_data",
           "create_task"]

@dataclass(frozen=True)
class Approval:
    """A tap the owner already gave, as the gateway wants it presented.

    All four or none: the id says a human decided; tool and fingerprint say it was about this call. The
    gateway recomputes the fingerprint, so a resumed call differing from the card does not match.
    """

    approval_id: str
    tool: str
    digest: str
    sha256: str
    #: The door's tag and time for the decision, which the guard recomputes (`decision_mac`); empty
    #: without a key and on rows decided before 081.
    decided_at: str = ""
    mac: str = ""
    #: 'run' when the owner chose "Allow for this task"; empty for once. Signed in the tag.
    scope: str = ""


#: A fetch's own ceiling, the gateway's too; a search is one fetch.
FETCH_TIMEOUT_S = 20.0


#: Everything a local model may be offered: the memory layer's tools, then the toolbox's.
TOOL_SPECS: list[dict] = [*wiring.door_for().tool_specs(), *toolspecs.TOOL_SPECS]


def offered_specs(offered=None) -> list[dict]:
    """The registry's schemas a model is shown: those in `offered` when it is given."""
    return [s for s in TOOL_SPECS if offered is None or s["function"]["name"] in offered]


def tool_names(offered=None) -> list[str]:
    """The registry's names in its own order — only those in `offered` when it is given."""
    names = [spec["function"]["name"] for spec in TOOL_SPECS]
    return names if offered is None else [n for n in names if n in offered]


def outside_content(name: str, output: str | None = None) -> bool:
    """Did this tool's output arrive from outside the machine? Gateway-performed tools, MCP tools,
    `recall_output`, and a `memory_search` that returned a background task's report (`OUTSIDE_ROLE`)."""
    label = _REPORT_LABELS.get(name)
    if label and output and label in output:
        return True
    return registry.performer(name) == registry.GATEWAY or name not in tool_names()


#: The tools whose answer can carry a background task's report, with the label it is marked by.
_REPORT_LABELS = {"memory_search": door_mod.OUTSIDE_ROLE}


def _through_the_door(conn: sqlite3.Connection, name: str, arguments: dict, trace_id: str,
                      span_id: str, posture: door_mod.Posture | None = None,
                      approval_id: str | None = None) -> str:
    """One memory tool through the door, with the model's arguments. `posture` is this call's own
    `/authorize` answer; `approval_id` is the card a resumed call runs under, checked by the console."""
    args = arguments or {}
    return getattr(wiring.door_for(conn, outside_content), name)(
        *(args.get(declared) for declared in door_mod.TOOLS[name]),
        turn=door_mod.Turn(run=trace_id, id=span_id, approval_id=approval_id or ""), posture=posture)


def refused_by_the_door(name: str, arguments: dict, conn: sqlite3.Connection, trace_id: str,
                        span_id: str, posture: door_mod.Posture | None) -> str:
    """The memory door's refusal of a tool about to be carded, or `""`; a call refused here is never a card."""
    if name not in door_mod.TOOLS:
        return ""
    return wiring.door_for(conn).refusal(name, arguments or {},
                                         turn=door_mod.Turn(run=trace_id, id=span_id),
                                         posture=posture)


def perform(name: str, arguments: dict, **context) -> ToolResult:
    """Run one already-authorised tool call: what the model should see, and why it failed.

    `context` is the call's `ToolContext`. `trace_id` and `approval_id` are threaded so a write is
    attributed and the audit names which tap authorised it. `wall_s` is what is left of the run's wall
    clock: a long tool takes the smaller of its timeout and this. Plugin tools and `tool_search` belong to
    the run's `Attached`. The result carries how long the tool ran (`ran_ms`), the gate's decision before it excluded.
    """
    tool = registry.get(name)
    if tool is None or tool.performed_by not in _PERFORMED_HERE:
        return ToolResult(f"Unknown tool {name!r}. Available: {', '.join(tool_names())}",
                          "malformed_call")
    began = time.monotonic()
    result = tool.run(arguments, registry.ToolContext(**context))
    return replace(result, ran_ms=int((time.monotonic() - began) * 1000))


#: Who performs a tool: this process, the memory door, the runner, or the gateway (a resumed call).
_PERFORMED_HERE = frozenset({registry.AGENT, registry.MEMORY, registry.RUNNER, registry.GATEWAY})


def _caught(name: str, run: Callable[[dict, registry.ToolContext], ToolResult]):
    """`run`, with a failure as a result; the memory door and `recall_output` never raise, so are not wrapped."""
    def caught(arguments: dict, ctx: registry.ToolContext) -> ToolResult:
        try:
            return run(arguments, ctx)
        except Exception as exc:  # a tool failure is a result, never a crashed run
            return ToolResult(f"Tool {name} failed: {type(exc).__name__}: {exc}", "exception")
    return caught


def _door(name: str):
    """A memory tool, with the model's arguments as sent; a failure's sentence says why as a value (`FailedAnswer`)."""
    def run(arguments: dict, ctx: registry.ToolContext) -> ToolResult:
        return _answered(_through_the_door(ctx.conn, name, arguments, ctx.trace_id, ctx.span_id,
                                           ctx.posture, ctx.approval_id))
    return run


def _recall(arguments: dict, ctx: registry.ToolContext) -> ToolResult:
    """THE CONVERSATION'S OWN RECORD, by the run, the brain and the chat it is already handed: any turn reads what an earlier one kept (`core.compaction.adapters.outputs`)."""
    return _answered(recall_mod.handle(ctx.conn, trace_id=ctx.trace_id, ns=ctx.ns,
                                       conversation=ctx.conversation, arguments=arguments))


def _shell(arguments: dict, ctx: registry.ToolContext) -> ToolResult:
    return _bash(arguments, wall_s=ctx.wall_s, where=_bash_cwd(ctx.conn, ctx.trace_id),
                 trace_id=ctx.trace_id, span_id=ctx.span_id, ticket=ctx.ticket,
                 reauthorize=ctx.reauthorize)


def _starts(name: str, *, timed: bool = False):
    """`spawn` or `heavy`: each starts background runs (a Heavy group's, several) and returns at once; their reports reach the thread later."""
    def run(arguments: dict, ctx: registry.ToolContext) -> ToolResult:
        # Lazy: `core.agent.subagents.tasks` imports back into this package.
        from core.agent.subagents import tasks as subagents_mod

        # `timed`: a Heavy group's helpers end inside what the join will wait (`heavy.helper_wall`), so it is told the turn's time left.
        extra = {"wall_s": ctx.wall_s} if timed else {}
        return _spawn_result(getattr(subagents_mod, name)(ctx.conn, arguments, trace_id=ctx.trace_id, span_id=ctx.span_id, **extra))
    return run


def _join(arguments: dict, ctx: registry.ToolContext) -> ToolResult:
    from core.runs import cancel as cancel_mod
    from core.agent.subagents import tasks as subagents_mod

    # Waits on the wall clock; the owner's stop is read at each poll.
    text, reason, reports = subagents_mod.join_answer_with_reports(
        ctx.conn, ctx.trace_id, arguments, seconds_left=ctx.wall_s,
        stopped=lambda: cancel_mod.requested(ctx.conn, ctx.trace_id))
    # The reports ride beside the text so the loop can tell the sentinel of them before the model is shown it (`core.agent.reads`).
    return ToolResult(text, reason, reports=reports)


def _through_the_gateway(name: str):
    """A tool this process does not perform: here only for a resumed call with a tap, or a caller wanting the sentence."""
    def run(arguments: dict, ctx: registry.ToolContext) -> ToolResult:
        ran, rendered = run_through_the_gateway(
            name, arguments, ns=ctx.ns, cwd=ctx.cwd, wall_s=ctx.wall_s, conn=ctx.conn,
            trace_id=ctx.trace_id or "", span_id=ctx.span_id or "", approval=ctx.approval)
        return gateway_result(name, ran, rendered)
    return run


def _system_state(arguments: dict, ctx: registry.ToolContext) -> ToolResult:
    # No arguments are read, so a model has nothing to steer. It reports the loop's own model.
    answering = getattr(ctx.client, "answering", None)
    slug = getattr(answering, "slug", None) or getattr(ctx.client, "provider", None)
    model = getattr(answering, "model", None) or ctx.model
    return ToolResult(selfstate_mod.describe(
        ctx.conn, trace_id=ctx.trace_id or "",
        answering=(str(slug or ""), str(model)) if model else None))


def _history_read(arguments: dict, ctx: registry.ToolContext) -> ToolResult:
    # Two dates and nothing else: no row, file or namespace is named by the model (`core.agent.history`).
    return ToolResult(history_mod.describe(ctx.conn, arguments, ctx.trace_id or ""))


def _save_report(arguments: dict, ctx: registry.ToolContext) -> ToolResult:
    """Keep the model's HTML page in this chat's report store; in the agent the door writes it (`POST /courier/page`)."""
    fields = {"title": arguments.get("title"), "html": arguments.get("html")}
    try:
        if runtime.service_role() == "agent":
            kept = web_client.file_page(fields)
        else:
            chat, _ = rail_mod.chat_of(ctx.conn, ctx.trace_id) if ctx.conn is not None else ("", "")
            kept = reports_mod.save_page(chat=chat, trace_id=ctx.trace_id, **fields)
    except (reports_mod.PageRefused, web_client.WebRefused) as exc:
        return ToolResult(f"Not saved: {exc}.", "not_run")
    except web_client.WebUnavailable as exc:
        return ToolResult(f"Not saved: the console could not be reached ({exc}).", "not_run")
    return ToolResult(f"Saved the report {kept['title']!r} ({max(1, int(kept['bytes']) // 1024)} KB) in this chat; the user opens it from the line "
                      f"under your answer. Do not repeat the HTML in your answer.")


def _answered(text: str) -> ToolResult:
    """An in-process tool's sentence as a result: failed with its reason when a `FailedAnswer`, else worked."""
    return ToolResult(str(text), getattr(text, "reason", None))


#: A refused spawn's `error` code as its step's reason: `spawn-failed` and `spawn-invalid` are failures;
#: every other refusal is a well-formed call this run may not make, so `not_run`.
_SPAWN_REASONS = {"spawn-failed": "exception", "spawn-invalid": "malformed_call"}


def _spawn_result(text: str) -> ToolResult:
    """`spawn`'s answer and why it failed, read back from the `{"error": ..., "is_error": true}` in its text."""
    try:
        answer = json.loads(text)
    except (TypeError, ValueError):
        return ToolResult(text)
    if not (isinstance(answer, dict) and answer.get("is_error")):
        return ToolResult(text)
    return ToolResult(text, _SPAWN_REASONS.get(str(answer.get("error") or ""), "not_run"))


def execute(name: str, arguments: dict, **kwargs) -> str:
    """`perform`'s sentence alone, for a caller outside the loop that records nothing."""
    return perform(name, arguments, **kwargs).text


def create_task(ns: str, arguments: dict, *, conn: sqlite3.Connection | None = None, trace_id: str | None = None) -> str:
    """The conversation's exit: a standing or one-off task, created off, with the one card that turns it on.

    `ns` is the run's, never the model's. Arguments are picked by name, so a smuggled `allow_cloud`,
    `handler` or `tier` never reaches the store, which trusts its callers about form fields. `on` is
    never taken from the call: a one-off's date rides in `every` ("once YYYY-MM-DD"), or is read here from
    the owner's words in `at` ("in 20 minutes", counted from this call and not from the tap on the card).
    """
    instructions = str(arguments.get("instructions") or "").strip()
    if not instructions:
        return FailedAnswer(
            "create_standing_task needs the instructions, in the user's own words.",
            "malformed_call")
    every_raw, at = str(arguments.get("every") or "day"), str(arguments.get("at") or "08:00")
    # The owner's zone, not the box's.
    tz = wiring.door_for().owner_tz()
    if every_raw.strip().lower() == "once":
        try:
            said = sentence_mod.read(f"{at}: run it", tz=tz)
        except sentence_mod.Unclear as exc:
            said, why = None, f" ({exc})"
        if said is None or (said.every, said.rest) != ("once", "Run it"):
            return FailedAnswer(
                "a one-off needs its date: pass `every` as \"once YYYY-MM-DD\" with `at` as HH:MM, or `every` as \"once\" with `at` in the user's words, like "
                f"\"in 20 minutes\" or \"tomorrow at 9\".{why if said is None else ''}",
                "malformed_call")
        every_raw, at = f"once {said.on}", said.at
    fields = dict(
        # "Daily Summary" is filed as `daily_summary`: the name is a key the queue uses, not a label (`authored.as_name`).
        name=authored_mod.as_name(arguments.get("name")) or str(arguments.get("name") or ""),
        task=instructions,
        every=every_raw,
        at=at,
        tz=tz,
        ns=ns,
    )
    if arguments.get("max_attempts") is not None:
        # Bounded by the store, not trusted from here — see `authored.MAX_ATTEMPTS`.
        fields["max_attempts"] = arguments.get("max_attempts")
    # A SCRIPT (instructions opening `#!`) is the one other kind a model may file: it is born off and its card shows the whole script. A reminder is born on
    # with no card, so it is the owner's to write (the New task sheet) and never a model's, whatever the call says.
    if instructions.startswith("#!"):
        if offline := offline_mod.needs_network(instructions):
            return FailedAnswer(f"Refused: a script task runs with no network. {offline} Make it an ordinary task instead.", "not_run")
        fields["kind"] = "script"
    once = every_raw.strip().lower().startswith("once")
    if once and (twin := schedule_mod.one_off_ahead(instructions)) is not None:
        return FailedAnswer(f"Not filed: the task {twin.name!r} already has these instructions, to run {twin.when_text}. Tell them that time; if it is wrong, they change it on "
                            "the task's page in Tasks. If they asked for both, give each its own instructions.", "not_run")
    try:
        job = _file_the_task(fields, conn, trace_id)
    except authored_mod.TaskRefused as exc:
        return FailedAnswer(f"Refused: {exc}", "not_run")
    retries = (f", retrying up to {job['max_attempts'] - 1} more time"
               f"{'s' if job['max_attempts'] > 2 else ''} if it fails"
               if job["max_attempts"] > 1 else "")
    runs_on = "as a script with no model" if job.get("kind") == "script" else "local model only"
    return (f"Wrote the task {job['name']!r}, to run {job['when_text']}{retries}, {runs_on}. "
            f"Tell them that schedule in exactly those words. It is NOT scheduled and will NOT run: it is switched off, "
            f"and one card is waiting for the tap of the person you work for (on Today and in Approvals) that shows its "
            f"instructions and turns it on. Nothing happens until they approve it. "
            f"Report that state plainly — never tell them it is scheduled. To pause or remove it later they open Tasks, then the task, and use "
            f"its On switch or Delete: say that, never a tool name or command."
            + (" If that time is wrong, do not file it again: they change it on the task's page." if once else ""))


def _file_the_task(fields: dict, conn: sqlite3.Connection | None = None, trace_id: str | None = None) -> dict:
    """Write the task where the room cannot: in the agent the door writes it (`POST /courier/task`, new and off)."""
    if runtime.service_role() == "agent":
        try:
            return web_client.file_standing_task(fields)
        except web_client.WebRefused as exc:
            raise authored_mod.TaskRefused(str(exc)) from None
        except web_client.WebUnavailable as exc:
            raise authored_mod.TaskRefused(f"the console could not be reached to write it ({exc})") from None
    # Where this process is the door, the chat is read the way the door reads it: from the turn's own run row, for a display link and nothing more.
    chat, title = rail_mod.chat_of(conn, trace_id or "") if conn is not None else ("", "")
    link = {"made_in_session": chat, "made_in": rail_mod.made_in_words(title, str(fields.get("tz") or ""))} if chat else {}
    job = authored_mod.create(**fields, **link)
    card = None
    if conn is not None:
        entry = next((e for e in authored_mod.entries() if str(e.get("name")) == job.name), None)
        card = taskcard.file(conn, entry, by="assistant") if entry is not None else None
    return {"name": job.name, "when_text": job.when_text, "max_attempts": job.max_attempts, "kind": job.kind, "approval": card}


#: Console tools whose handler takes arguments by name and ignores other keys, so an undeclared key a small
#: model borrowed from another schema changes nothing and need not be held by the sentinel.
_PICKED_BY_NAME = ("create_standing_task",)


def declared_calls(calls: Sequence) -> tuple:
    """The model's calls, with each tool above reduced to its declared arguments before anything judges or runs it.

    So the call decided, carded, ticketed and run is one call. Other tools keep undeclared keys (a shell
    `cwd` could change what runs), and the sentinel holds them."""
    declared = {spec["function"]["name"]: set(spec["function"]["parameters"]["properties"]) for spec in toolspecs.TOOL_SPECS
                if spec["function"]["name"] in _PICKED_BY_NAME}
    out = []
    for call in calls:
        keep = declared.get(call.name)
        if keep is None or set(call.arguments) <= keep:
            out.append(call)
        else:
            out.append(replace(call, arguments={key: value for key, value in call.arguments.items() if key in keep}))
    return tuple(out)


_SEARCH_AS_PLUGIN = f"mcp__{mcp_tools.SEARCH}"


def typed_calls(calls: Sequence) -> tuple:
    """The model's calls, each console tool's unwrapped from a nested call and its text-written lists and
    numbers typed (`core.tools.coerce`), before anything judges or runs it. `mcp__tool_search`, a name no
    plugin's tool can have, is the search."""
    schemas = {spec["function"]["name"]: spec["function"]["parameters"] for spec in TOOL_SPECS}
    out = []
    for call in calls:
        if call.name == _SEARCH_AS_PLUGIN:
            call = replace(call, name=mcp_tools.SEARCH)
        schema = schemas.get(call.name)
        fixed = (coerce_mod.numbers(coerce_mod.lists(coerce_mod.unwrapped(call.arguments, schema, call.name), schema), schema)
                 if schema is not None else call.arguments)
        out.append(call if fixed == call.arguments else replace(call, arguments=fixed))
    return tuple(out)


def refused_whatever_the_decision(name: str, arguments: dict, ns: str) -> str | None:
    """A call no decision could make performable, answered before the gate.

    So the owner never taps yes on a create (a bad task name, say) that cannot happen.
    """
    check = _REFUSED_BEFORE_THE_GATE.get(name)
    return check(arguments or {}) if check is not None else None


#: The key a call's arguments are kept under when they were not JSON (`core.inference.model._parse_tool_calls`).
UNPARSED = "_raw"


def unreadable(name: str, arguments: dict) -> str | None:
    """What the model is told when its call cannot be read, or None: non-JSON arguments on any tool, or a
    console tool call missing a required argument.

    Told here, before any card, so the sentinel does not hold an unreadable call as a card allowing nothing."""
    if UNPARSED in arguments:
        return (f"{name} was not run and nobody was asked: its arguments were not valid JSON. Call {name} again with its arguments as one JSON "
                f"object of its own parameters, with no markup in them.")
    spec = _SPECS.get(name)
    if spec is None or name in PERFORMED_BY_THE_GATEWAY:
        return None
    required = [str(key) for key in spec["function"]["parameters"].get("required", ())]
    missing = [key for key in required if arguments.get(key) is None]
    if not missing:
        return None
    got = ", ".join(f'"{key}"' for key in arguments) or "nothing"
    return (f"{name} was not run and nobody was asked: its arguments carry {got} and leave out {', '.join(missing)}, which it needs. "
            f"Call {name} again with its arguments as one JSON object of its own parameters ({', '.join(required)}), with no markup in them.")


def _task_name_refused(arguments: dict) -> str | None:
    """A task name no one could file: "Daily Summary" is filed as `daily_summary` (`authored.as_name`, as the New task sheet names a task from its words),
    so only a name with no letter or digit in it is refused here, before any card."""
    raw = str(arguments.get("name") or "")
    if not authored_mod.as_name(raw):
        return (f"create_standing_task cannot run with the name {raw!r}: a task name needs at least one letter or digit, like "
                f"\"daily_summary\". Give it a name and call again — no approval was asked.")
    return None


#: The tools with a check no decision could make pass, by name.
_REFUSED_BEFORE_THE_GATE = {"create_standing_task": _task_name_refused}


def _get_settings(conn, arguments: dict) -> str:
    """The levers, as a table the model can read back to the owner."""

    rows = selfmanage_mod.read_settings(conn, group=str(arguments.get("group") or ""))
    if not rows:
        return f"no levers in group {arguments.get('group')!r}"
    lines = []
    for row in rows:
        note = "" if row["changeable"] else "  (you cannot change this one)"
        if row["needs_approval_to_raise"]:
            note = "  (raising this needs the tap of the person you work for)"
        chosen = "set" if row["source"] == "set" else "default"
        lines.append(f"{row['key']} = {row['value']!r} ({chosen}){note}")
    return "\n".join(lines)


def _set_setting(conn, arguments: dict) -> str:
    """Move one lever, or say why not.

    The pause is not decided here: raising a cap becomes an approval through the ordinary gateway path, so
    there is one chokepoint.
    """

    change = selfmanage_mod.plan_setting(
        conn, str(arguments.get("key") or ""), arguments.get("value"))
    if change.verdict == "refuse":
        return FailedAnswer(f"refused: {change.why}", "not_run")
    if change.verdict == "pause":
        return (f"That one needs the tap of the person you work for: {change.why} Tell them what you want to "
                f"change and why, and let them do it from Settings — do not try again.")
    return selfmanage_mod.apply_setting(conn, change)


def run_through_the_gateway(name: str, arguments: dict, *, ns: str, cwd: Path,
                            wall_s: float | None, trace_id: str, span_id: str,
                            approval: "Approval | None" = None,
                            unattended: bool = False,
                            influenced_by: Sequence[str] = (),
                            lineage: dict | None = None,
                            declared_tools: Sequence[str] | None = None,
                            conn: sqlite3.Connection | None = None):
    """Decide and perform one call in one round trip, and hand back both halves.

    The component that decides is the one that forks or opens the socket, so nothing can skip a step, and
    its containment rules read the same grant. One round trip, because a resumed call asked twice would
    lose its approval on the second ask.

    Returns `(ran, rendered)`: `rendered` is None whenever the call did not run; a malformed call is
    `(None, <sentence>)` without reaching the gateway. `unattended` turns a pause into a refusal.
    `conn` is for the page reader (`web_fetch` only). `lineage` and `declared_tools` let the guard admit a
    background task's reads under the web allowed on its spawn.
    """
    performs = _GATEWAY_CALLS.get(name)
    if performs is None:
        return None, f"{name} is not a tool this gateway performs."
    return performs(arguments, ns=ns, cwd=cwd, wall_s=wall_s, trace_id=trace_id, span_id=span_id,
                    unattended=unattended, influenced_by=influenced_by, conn=conn,
                    fields={**_approval_fields(approval), **(lineage or {}), "declared_tools": declared_tools})


def _fetch(arguments: dict, *, ns: str, cwd: Path, wall_s: float | None, trace_id: str, span_id: str,
           unattended: bool, influenced_by: Sequence[str], conn, fields: dict):
    url = str(arguments.get("url") or "").strip()
    prompt = str(arguments.get("prompt") or "").strip()
    if not url:
        return None, "web_fetch needs a url."
    if not prompt:
        return None, "web_fetch needs a prompt: what you want to know from the page."
    # The reader is found first: with nobody to read it the page is not fetched (which would taint for nothing).
    reader = pagereader.reader_for(conn, trace_id)
    if isinstance(reader, FailedAnswer):
        return None, reader
    budget, started = _budget(wall_s, FETCH_TIMEOUT_S), time.monotonic()
    # A page this chat fetched in the last 15 minutes is reread from cache, but the sentinel still decides;
    # a call carrying a tap always goes to the gateway.
    chat = _chat_of(conn, trace_id)
    kept = None if fields.get("approval_id") or not chat else pagecache.PAGES.get(chat, url)
    if kept is not None:
        decision = gateway_client.authorize(
            trace_id=trace_id, span_id=span_id, ns=ns, tool="web_fetch", tool_input={"url": url}, cwd=str(cwd),
            unattended=unattended, influenced_by=influenced_by, **fields)
        ran = replace(kept, decision=decision, ran=decision.allowed and not decision.needs_approval)
    else:
        with _host_slot(url):
            ran = gateway_client.execute(
                trace_id=trace_id, span_id=span_id, ns=ns, tool="web_fetch",
                tool_input={"url": url}, cwd=str(cwd),
                unattended=unattended, influenced_by=influenced_by,
                timeout_s=budget, **fields)
        if chat and ran.ran and not ran.timed_out and not (ran.status and ran.status >= 400):
            pagecache.PAGES.put(chat, url, ran)
    if not ran.ran:
        return ran, None
    if ran.decision.posture_private:
        reader = pagereader.for_private(reader, conn, trace_id, ran.final_url or url)   # the chat's words go only where it already went
        if isinstance(reader, FailedAnswer):
            return ran, reader
    left = None if wall_s is None else wall_s - (time.monotonic() - started)
    return ran, _render_fetch(ran, url, budget, functools.partial(
        reader.read, prompt=prompt, url=url, timeout_s=_budget(left, pagereader.READ_TIMEOUT_S)))


def _chat_of(conn, trace_id: str) -> str:
    """The chat a page is kept for (`core/agent/web/cache.py`): the run's conversation since its latest Start clean; "" for a run in none (a job), which keeps nothing."""
    try:
        chat = conversation_of(conn, trace_id) if conn is not None else ""
        return f"{chat}@{clean_mod.since(conn, chat)}" if chat else ""
    except Exception:                                                     # noqa: BLE001
        return ""


#: Pages fetched from one host at once (four at once is how a site starts answering 429).
PER_HOST_FETCHES = 2
_HOSTS: dict[str, threading.BoundedSemaphore] = {}
_HOSTS_LOCK = threading.Lock()


@contextlib.contextmanager
def _host_slot(url: str):
    host = (urlsplit(url).hostname or "").lower()
    with _HOSTS_LOCK:
        slot = _HOSTS.setdefault(host, threading.BoundedSemaphore(PER_HOST_FETCHES))
    with slot:
        yield


def _search(arguments: dict, *, ns: str, cwd: Path, wall_s: float | None, trace_id: str, span_id: str,
            unattended: bool, influenced_by: Sequence[str], conn, fields: dict):
    # Only the query travels: anything else would be cargo the card never showed.
    query = str(arguments.get("query") or "").strip()
    if not query:
        return None, "web_search needs a query."
    budget = _budget(wall_s, FETCH_TIMEOUT_S)
    ran = gateway_client.execute(
        trace_id=trace_id, span_id=span_id, ns=ns, tool="web_search",
        tool_input={"query": query}, cwd=str(cwd),
        unattended=unattended, influenced_by=influenced_by,
        timeout_s=budget, **fields)
    return ran, (_render_search(ran, budget) if ran.ran else None)


#: What the gateway performs, and how this process asks it to.
_GATEWAY_CALLS = {"web_fetch": _fetch, "web_search": _search, "fetch_source": fetchsource_mod.perform}


def _budget(wall_s: float | None, ceiling: float) -> float:
    """A tool's ceiling capped at the run's remaining wall clock, floored at 1.0s."""
    return ceiling if wall_s is None else max(min(ceiling, wall_s), 1.0)


# The built-ins. Each tool's traits are declared on its record, never derived from its name.
# `parallel_safe` is opt-in: does running it twice, or beside something else, mean anything different? An
# MCP tool is never marked: it is a stranger's program.

_SPECS = {spec["function"]["name"]: spec for spec in TOOL_SPECS}


def _builtin(name: str, run, *, parallel_safe: bool = False, read_only: bool = False,
             performed_by: str = registry.AGENT, spec: dict | None = None) -> registry.Tool:
    return registry.register(registry.Tool(name, spec or _SPECS.get(name), run, parallel_safe=parallel_safe,
                                           read_only=read_only, performed_by=performed_by))


# The memory door's tools: its two reads, then every verb that writes.
_builtin("memory_search", _door("memory_search"), parallel_safe=True, read_only=True, performed_by=registry.MEMORY)
_builtin("memory_read", _door("memory_read"), parallel_safe=True, read_only=True, performed_by=registry.MEMORY)
for _verb in door_mod.TOOLS:
    if registry.get(_verb) is None:
        _builtin(_verb, _door(_verb), performed_by=registry.MEMORY)
# Rides every call and reads this run's own kept outputs; not parallel-safe, because the concurrent path never sees the run's store.
_builtin(recall_mod.NAME, _recall, read_only=True, spec=toolspecs.RECALL_SPEC)
_builtin("get_settings", _caught("get_settings", lambda arguments, ctx: ToolResult(_get_settings(ctx.conn, arguments))))
_builtin("set_setting", _caught("set_setting", lambda arguments, ctx: _answered(_set_setting(ctx.conn, arguments))))
_builtin("create_standing_task", _caught("create_standing_task", lambda arguments, ctx: _answered(
    create_task(ctx.ns, arguments, conn=ctx.conn, trace_id=ctx.trace_id))))
#: Reads a bundle off disk; its load narrows later calls, so a turn's group never holds it.
LOAD_SKILL = _builtin("load_skill", _caught("load_skill", lambda arguments, ctx: _answered(
    skill_ops.load_skill(ctx.conn, ctx.ns, arguments, trace_id=ctx.trace_id))), parallel_safe=True, read_only=True)
# `bash` is decided by the gateway and run in the runner's room, on the ticket the decision minted.
_builtin("bash", _caught("bash", _shell), performed_by=registry.RUNNER)
_builtin("spawn", _caught("spawn", _starts("spawn")))
_builtin("heavy", _caught("heavy", _starts("heavy", timed=True)))
_builtin("join", _caught("join", _join))
# The gateway decides and performs these, since they open a socket. Pages and searches run side by side,
# each decided on its own; a download writes to the workspace.
_SIDE_BY_SIDE = {"web_fetch": True, "web_search": True, "fetch_source": False}
for _name in _GATEWAY_CALLS:
    _builtin(_name, _caught(_name, _through_the_gateway(_name)), performed_by=registry.GATEWAY, parallel_safe=_SIDE_BY_SIDE[_name])
_builtin("system_state", _caught("system_state", _system_state), parallel_safe=True, read_only=True)
_builtin("history_read", _caught("history_read", _history_read), parallel_safe=True, read_only=True)
# Writes only the console's report store, which nothing outside the machine reads: not read-only, so an unapproved plan holds it.
_builtin("save_report", _caught("save_report", _save_report))
# The plugins' own search, defined beside `Attached.find`: it reads the catalogue and loads what it found.
registry.register(mcp_tools.SEARCH_TOOL)

#: The tools the gateway performs; `bash` is decided by the gateway and run by the runner.
PERFORMED_BY_THE_GATEWAY: frozenset[str] = registry.names(performed_by=registry.GATEWAY)
#: Which tools may run at the same time as each other (`core.agent.parallel`).
PARALLEL_SAFE: frozenset[str] = registry.names(parallel_safe=True)
#: The tools that only read and return (`core.agent.loop.mode.READ_ONLY`).
READ_ONLY: frozenset[str] = registry.names(read_only=True)
#: The memory door's reads, which a `tools=memory` turn is offered (`core.agent.loop.toolflag.MEMORY_TOOLS`).
MEMORY_READS: frozenset[str] = registry.names(read_only=True, performed_by=registry.MEMORY)

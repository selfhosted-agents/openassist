"""Which answer decides one tool call, and where it came from.

Four sources for one verdict, asked in order; the loop branches on the verdict the same way whichever
answered:

0. What this process will not do whatever anybody decides (a path outside the brain, an empty call, an
   unknown tool): first, so a call that cannot run never reaches the approvals queue.
1. A verdict already taken for this turn's group: asking again would audit two decisions for one call.
2. The gateway deciding and performing in one round trip (shell, fetch), so obedience is not left to this
   process and the decider sees the outcome.
3. The ordinary gate: this process performs the call, the gateway says whether it may.
"""

from __future__ import annotations

import difflib
import logging
import sqlite3
from pathlib import Path
from typing import Sequence

from core import outcome as outcome_mod
from core.agent import toolbox as tools_mod
from core.tools import catalog as catalog_mod
from core.runs import notices as notices_mod
from core.runs.record import ToolResult
from core.agent.loop import mode as mode_mod
from core.agent.loop import toolflag
from core.agent import offline as offline_mod, runnerpath as runnerpath_mod, specs as toolspecs
from core import sandbox
from core.memory import door as memory_door
from core.agent import skill_ops
from core.agent import spacehold
from core.agent.subagents import reader as reader_mod
from core.agent.subagents import tasks as subagents_mod
from core.tools import mcp as mcp_tools
from core.tools import registry
from core.tools.mcp_session import McpUnavailable
from core.security import audit as audit_mod
from core.security import posture as posture_mod
from core.security.gateway_client import authorize
from core.types import Context, Task
import json
from core.agent.loop import replay as replay_mod

log = logging.getLogger(__name__)

__all__ = ["at_the_gateway", "decide", "guard_refuses_the_resume", "perform_through_the_guard", "AskedAgain",
           "asks_again", "ASKED_AGAIN_RULE", "MALFORMED_CALL",
           "declared_for", "reader_reads"]

#: The guard's rule for a tap that does not verify over this exact call (`RuleApprovalUnverified`).
ASKED_AGAIN_RULE = "approval-unverified"

#: The sentinel's rule for an Ask call missing an argument its card must show; the tap did not fail.
ARGUMENT_MISSING_RULE = "plugin-argument-missing"

#: The sentinel's rule for a plugin call in a run with no room for it, as after the sentinel restarts.
ROOM_UNNAMED_RULE = "room-tool-unnamed"


class AskedAgain(Exception):
    """The guard would not verify the owner's tap for this exact call and asked again.

    A re-ask, not a refusal: the tap may be real but predate content binding, and refusing would strand
    a run the owner approved. The loop parks it as a fresh question (`ask_again`).
    """

    def __init__(self, verdict) -> None:
        super().__init__(getattr(verdict, "reason", ""))
        self.verdict = verdict


def asks_again(decision) -> bool:
    return (bool(getattr(decision, "needs_approval", False))
            and getattr(decision, "rule", "") == ASKED_AGAIN_RULE)


class _MalformedCall:
    """A call that never reached the gateway because it had nothing to decide (`bash` with no command).

    Allowed, not denied: nothing ran, and a denial would audit a rule that never ran and tell the model
    it hit policy when it left an argument out.
    """

    needs_approval = False
    allowed = True
    rule = "allowed"
    reason = "the call carried no argument to decide, so nothing was asked and nothing ran"


class _RefusedOutright:
    """A call this process will not perform whatever anybody decides.

    Denied, not paused, so no card is filed for a call that would be refused anyway; `allowed=False`
    still emits the denied event, putting the attempt on record.
    """

    needs_approval = False
    allowed = False
    rule = "confinement"

    def __init__(self, reason: str) -> None:
        self.reason = reason


class _Offline(_RefusedOutright):
    """A shell line needing a network in the runner, which has none: refused before a card, naming fetch_source."""

    rule = "no-network"


class _MovesOut(_RefusedOutright):
    """A shell line that first moves outside the runner's workspace: refused before a card."""

    rule = "outside-workspace"


class _RoomDown(_RefusedOutright):
    """A plugin call whose room could not start: refused before the sentinel, so no approval is spent."""

    rule = "room-down"

    def __init__(self, reason: str, *, transport: bool = False) -> None:
        super().__init__(reason)
        #: The broker could not be spoken to or failed after taking the request: an outage, which the record calls an error and not a refusal of the policy.
        self.transport = transport


class _NotOffered(_RefusedOutright):
    """A registry tool this run was not offered (`tasks.offered`), refused under its own rule."""

    rule = "not-offered"


class _MemoryOnly(_RefusedOutright):
    """A call outside a `tools=memory` turn's two memory readers, under its own rule."""

    rule = "tools-memory"


class _Narrowed(_RefusedOutright):
    """A tool a loaded skill took away (`skill_ops.refusal`); the offered list is unchanged, the sentence names the skill."""

    rule = "skill-narrowed"


class _OnFolders(_RefusedOutright):
    """A call that cannot work on a plugin's granted folders (`Attached.refusal_of`): a write to a read-only one,
    or a shell command naming one.

    A read-only refusal carries `failure` (`FOLDER_READ_ONLY`, or `_OUTSIDE` after outside text), from which
    the console draws the owner's "Allow changes" notice."""

    def __init__(self, rule: str, reason: str, *, outside: bool = True) -> None:
        super().__init__(reason)
        self.rule = rule
        self.failure = (notices_mod.FOLDER_NOT_GIVEN if rule == "folder-not-given" else None if rule != "folder-read-only" else
                        notices_mod.FOLDER_READ_ONLY_OUTSIDE if outside else notices_mod.FOLDER_READ_ONLY)


#: The tools the sentinel's rule 8 counts as outside reads (`taintSourceFor`), besides every plugin tool.
#: Mirrored from Go; `tests/contract/test_outside_sources_lockstep.py` keeps them equal.
OUTSIDE_SOURCES = frozenset({"web_fetch", "WebFetch", "fetch_source", "web_search", "WebSearch", "recall_output", "bash", "Bash", "load_skill", "memory_read", "memory_search"})

#: The run's own calls that ran.
_RAN = f"SELECT DISTINCT tool FROM events WHERE trace_id = ? AND kind = 'tool_call' AND {outcome_mod.sql(outcome_mod.PERFORMED)} AND tool IS NOT NULL"


#: The sentinel's other sources (`thread_origin.go`): an in-run `join`, even one with no report. Thread rows
#: raise the run's flag where core presents them.
THREAD_SOURCES = frozenset({"join"})


def _outside_tool(tool: str) -> bool:
    """A call rule 8 counts as an outside read: `OUTSIDE_SOURCES`, a plugin's, or a join; no wider than the sentinel."""
    return tool in OUTSIDE_SOURCES or tool in THREAD_SOURCES or tool.startswith("mcp__")


def outside_seen(conn, trace_id: str) -> bool:
    """Whether text the owner did not write may have steered this run (rule 8), so a read-only folder's
    notice carries a warning.

    Yes when the turn-start posture says memory or internet (or nothing), the run's internet flag is up,
    the memory head held a doubtful claim, a run call is an outside source, or the run is a background
    task. Fails closed. This is integrity, so it ignores `runs.posture_memory` (confidentiality): the head
    is the owner's words unless an item says otherwise; the lockstep test pins both halves."""
    at = posture_mod.at_turn_start()
    if at is None or at.internet or at.memory or conn is None:
        return True
    try:
        if subagents_mod.lineage_of(conn, trace_id):
            return True
        row = conn.execute("SELECT posture_internet, memory_used FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
        if row is not None and (row[0] or memory_door.handed_a_doubtful_claim(row[1])):
            return True
        return any(_outside_tool(tool) for (tool,) in conn.execute(_RAN, (trace_id,)).fetchall())
    except sqlite3.Error:
        return True


class _UnknownTool(_RefusedOutright):
    """A name in no catalogue, refused as such, never as `tool-not-allowed` (which tells the owner to edit policy)."""

    rule = "unknown-tool"


def unknown_tool(name: str, rooms=None) -> str | None:
    """`no tool is called X; the nearest is Y` (or just the first half), or None. A plugin name is sent on as it is, but for one the run's
    plugins (`rooms`) do not hold that ends in one of theirs (a gateway's prefix kept: `mcp__mcp__browser__x`): that one is named."""
    # `recall_output` is known through `catalog.WORDS`; a test pins every offered spec as known.
    known = set(tools_mod.tool_names()) | set(catalog_mod.WORDS) | registry.names(performed_by=registry.GATEWAY)
    if name in known:
        return None
    if name.startswith("mcp__"):
        meant = [wire for spec in getattr(rooms, "specs", ()) if name.endswith(f"__{(wire := spec['function']['name']).removeprefix('mcp__')}")]
        if not meant or rooms.handles(name):
            return None
        known = set(meant)
    near = difflib.get_close_matches(name, sorted(known), n=1)
    tail = f"; the nearest is {near[0]}" if near else ""
    return (f"No tool is called {name!r}{tail}. This is a wrong name, not a policy decision: "
            f"nothing in the policy file needs changing. Call a tool by one of the names you were offered.")


def narrowed(trace_id: str, name: str, offered) -> str | None:
    """The sentence for a call a loaded skill narrowed away, or None; asked of every tool."""
    return skill_ops.refusal(
        trace_id, name, tools_mod.tool_names() if offered is None else offered)


def not_offered(name: str, offered) -> str | None:
    """The sentence for a registry tool outside `offered`, or None (`offered` None is the whole registry)."""
    if toolflag.memory_only(offered):
        # The flag's wall covers every name, MCP tools included; `recall_output` reads only the run's own.
        if name in offered or name == toolspecs.RECALL_SPEC["function"]["name"]:
            return None
        return (f"{name} is not available: this turn was asked with tools=memory, so it may only "
                f"read and search your memory")
    if offered is None or name not in tools_mod.tool_names() or name in offered:
        return None
    return f"{name} is not available to this run"


def declared_for(name: str, offered, lineage: dict, reads: frozenset[str] | None = None) -> dict:
    """`{"declared_tools": [...]}` for a background task's call, or nothing.

    The room's offered set goes to the guard, so the guard enforces and audits the withheld tools, read
    as `not_offered` reads it. A reader is declared only its plugin's reads (`reader_reads`), so any other
    call is refused by the guard too. Only for a task (`lineage` non-empty).
    """
    if not lineage or offered is None:
        return {}
    names = set(offered)
    if reads is not None:
        return {"declared_tools": sorted(names | reads)}
    if name not in tools_mod.tool_names():
        names.add(name)
    return {"declared_tools": sorted(names)}


def reader_reads(conn, trace_id: str, lineage: dict) -> frozenset[str] | None:
    """The plugin reads a reader run may be told it has; None for a non-reader, empty if its plugin is unreadable."""
    if not lineage:
        return None
    plugin = reader_mod.plugin_of(conn, trace_id)
    return None if plugin is None else mcp_tools.reader_offer(plugin)


MALFORMED_CALL = _MalformedCall()


def _runner_boot_for(tool: str, *, refresh: bool = False, trace_id: str = "") -> dict:
    """`{"runner_boot": ...}` for a `bash` call, binding its ticket to the runner that will verify it.

    The boot id is cached per process and refreshed after a `wrong_boot`. `refresh=True` is for a resume:
    a runner restart while a card waited leaves the cache stale, and a ticket against it would spend the
    one-shot tap on a command that can never run."""
    if registry.performer(tool) != registry.RUNNER:
        return {}
    return {"runner_boot": sandbox.current(allow_host=False).boot_id(refresh=refresh, trace_id=trace_id)}


def _runner_is_expected() -> bool:
    """True wherever `bash` runs outside this process (every sandbox driver but `host`)."""
    return sandbox.runner_expected()


class _RunnerDown(_RefusedOutright):
    """A `bash` call whose runner did not answer: refused before the gateway, so no approval is spent."""

    rule = "runner-down"


def _runner_down(tool: str, runner_boot: dict, *, trace_id: str, span_id: str) -> str | None:
    """The sentence for a `bash` call whose runner gave no boot id, or None; logged with trace and span."""
    if registry.performer(tool) != registry.RUNNER or not _runner_is_expected() or runner_boot.get("runner_boot"):
        return None
    log.warning("runner-down: bash refused before the gateway was asked (trace=%s span=%s)",
                trace_id, span_id)
    return ("Refused: the runner that runs shell commands did not answer, so this "
            "command was not started and the approval was not spent. Ask for it again once the "
            "runner is back.")


def _asked_in_its_room(rooms, tool: str, ask):
    """The verdict on a plugin call, asked with the boot id of the plugin's room (`ask(runner_boot)`).

    The room starts on the first call, before the question, since the ticket binds to its boot id; a room
    that cannot start refuses without asking. After a sentinel restart (`room-tool-unnamed`) the room is
    restarted, which tells the sentinel again, and the question is asked once more."""
    for attempt in (1, 2):
        try:
            boot = rooms.boot_id(tool)
        except McpUnavailable as exc:
            if exc.transport:
                # THE START MAY HAVE REACHED A ROOM: only the call is known not to have been sent, and it is not known whether the room took the start.
                return _RoomDown(f"Refused: {exc}. The call was not sent to the connector, but it is not known whether its room took the start.", transport=True)
            return _RoomDown(f"Refused: {exc}. Nothing was asked of the connector.")
        verdict = ask({"runner_boot": boot})
        if getattr(verdict, "rule", "") != ROOM_UNNAMED_RULE or attempt == 2:
            return verdict
        rooms.forget(tool)


def decide(call, *, conn, ctx: Context, **rest):
    """`_decide`'s verdict, with the sentinel's per-run posture kept on the run, whichever source answered."""
    verdict = _decide(call, conn=conn, ctx=ctx, **rest)
    posture_mod.record(conn, ctx.trace_id, verdict)
    return verdict


def _decide(call, *, conn, task: Task, ctx: Context, workdir: Path,
            decided: dict, done: dict, wall_s: float,
            unattended: bool = False, influenced_by: Sequence[str] = (),
            authorize=authorize, offered=None, consume_hold: bool = True, rooms=None):
    """The verdict for one call, from whichever of the four sources answers it.

    `decided` is the group gate's verdicts, read only. `done` gets the result of a call the gateway also
    performed, the one side effect. `authorize` is passed in because tests patch it on the adapter module.
    `unattended` reaches both doors. A background task's calls carry its lineage and offered set.
    `consume_hold=False` is the bash re-authorise path: it answers the hold without filing a second card.
    `rooms` is the run's `Attached`; a plugin call is asked with its room's boot id.
    """
    # First: a call that cannot be performed never reaches the queue.
    confined = tools_mod.refused_whatever_the_decision(
        call.name, call.arguments or {}, task.ns)
    if confined:
        return _RefusedOutright(confined)
    # A NAME NO CATALOGUE HOLDS is another source-0 refusal: a wrong name, never a policy decision.
    nameless = unknown_tool(call.name, rooms)
    if nameless:
        return _UnknownTool(nameless)
    # A registry tool this run was not offered is refused before the guard: the offered set is this process's rule.
    withheld = not_offered(call.name, offered)
    if withheld:
        return (_MemoryOnly if toolflag.memory_only(offered) else _NotOffered)(withheld)
    # A loaded skill can only tighten: what it did not name is refused for the rest of the run.
    narrowed_away = narrowed(ctx.trace_id, call.name, offered)
    if narrowed_away:
        return _Narrowed(narrowed_away)
    # A CALL THAT LEAVES OUT WHAT ITS TOOL NEEDS has nothing to decide: the model is told, and no card is filed (`MALFORMED_CALL`).
    if unread := tools_mod.unreadable(call.name, call.arguments or {}):
        done[call.id] = ToolResult(unread, "malformed_call")
        return MALFORMED_CALL
    # Refused before a card: a write to a read-only folder, or a shell command on a folder the runner
    # never holds (except on the host lane).
    refusal_of = getattr(rooms, "refusal_of", None)         # `rooms` is None for a run with no plugins, and a stand-in for it knows no folders
    if refusal_of is not None and (registry.performer(call.name) != registry.RUNNER or sandbox.runner_expected()):
        if on_folders := refusal_of(call.name, call.arguments or {}):
            return _OnFolders(*on_folders, outside=on_folders[0] == "folder-read-only" and outside_seen(conn, ctx.trace_id))
    # A shell command runs at `_bash_cwd`, never `workdir` (the loop's scratch, which the runner never
    # sees): binding a ticket to `workdir` would fail every fingerprint.
    effective_cwd = (tools_mod._bash_cwd(conn, ctx.trace_id)
                     if registry.performer(call.name) == registry.RUNNER and conn is not None else workdir)

    # A shell line the runner cannot make work (no network, no folder outside its workspace), refused before a card.
    if registry.performer(call.name) == registry.RUNNER and sandbox.runner_expected():
        command = str((call.arguments or {}).get("command") or "")
        if offline := offline_mod.needs_network(command):
            return _Offline(offline)
        if elsewhere := runnerpath_mod.moves_out(command, str(effective_cwd), str(tools_mod.workspace())):
            return _MovesOut(elsewhere)

    # A PLUGIN WHOSE ROOM IS KNOWN DOWN THIS TURN (drift, a stop, a refused start) is refused before any card: a tap could allow nothing.
    if rooms is not None and rooms.handles(call.name) and (down := getattr(rooms, "down_of", lambda _: "")(call.name)):
        return _RoomDown(f"Refused: {down}. Nothing was asked of the connector.")

    # Another space's plugin asks first, naming the space; a tapped call resumes through the sentinel.
    elsewhere = spacehold.hold_for(conn, call, rooms=rooms, trace_id=ctx.trace_id, ns=task.ns, cwd=str(effective_cwd),
                                   unattended=unattended, file=consume_hold)
    if elsewhere is not None:
        return elsewhere

    # The conversation's mode can only add a card, never take one away.
    held = mode_mod.hold_for(conn, call, trace_id=ctx.trace_id, ns=task.ns,
                             cwd=str(effective_cwd), unattended=unattended, file=consume_hold)
    if held is not None:
        return held

    if call.id in decided:
        return decided[call.id]

    # A background task's call names its turn and spawn span, so the guard finds the web allowed on that spawn.
    lineage = subagents_mod.lineage_of(conn, ctx.trace_id)
    declared = declared_for(call.name, offered, lineage, reader_reads(conn, ctx.trace_id, lineage))

    if registry.performer(call.name) == registry.GATEWAY:
        return at_the_gateway(call, conn=conn, ns=task.ns, trace_id=ctx.trace_id, workdir=workdir, done=done, wall_s=wall_s,
                              unattended=unattended, influenced_by=influenced_by, lineage=lineage, declared=declared)

    # The gate, before the tool runs. A down runner is refused first so no approval is spent.
    def ask(boot: dict) -> object:
        return authorize(
            trace_id=ctx.trace_id, span_id=call.id, ns=task.ns, tool=call.name,
            tool_input=call.arguments, cwd=str(effective_cwd),
            unattended=unattended, influenced_by=influenced_by, **lineage, **declared,
            **boot)

    if rooms is not None and rooms.handles(call.name):
        return _asked_in_its_room(rooms, call.name, ask)
    runner_boot = _runner_boot_for(call.name, trace_id=ctx.trace_id)
    if (down := _runner_down(call.name, runner_boot, trace_id=ctx.trace_id, span_id=call.id)):
        return _RunnerDown(down)
    return ask(runner_boot)


def at_the_gateway(call, *, conn, ns: str, trace_id: str, workdir: Path, done: dict, wall_s: float, unattended: bool,
                   influenced_by: Sequence[str], lineage: dict, declared: dict):
    """A call the gateway decides and performs in one round trip: its decision, the result put in `done` when it ran."""
    ran, rendered = tools_mod.run_through_the_gateway(
        call.name, call.arguments, ns=ns, cwd=workdir,
        trace_id=trace_id, span_id=call.id, wall_s=wall_s, unattended=unattended,
        influenced_by=influenced_by, lineage=lineage, conn=conn,
        declared_tools=declared.get("declared_tools"))
    if ran is None or ran.decision.allowed:
        # Allowed and performed, so already done; an allow it did not perform carries the reason, so it is
        # reported, not run twice.
        done[call.id] = tools_mod.gateway_result(call.name, ran, rendered)
    return MALFORMED_CALL if ran is None else ran.decision


def guard_refuses_the_resume(call: dict, approval, *, ns: str, workdir: Path,
                             trace_id: str, authorize=authorize, conn=None,
                             ticket_out: dict | None = None, rooms=None) -> str | None:
    """Re-present an approved call to the guard before this process performs it.

    The room's own tap check is advisory (it has no key); the guard holds the key, recomputes the tag over
    this exact call and spends it once. This is that proof for tools this process runs itself (`bash`, a
    memory write). None when allowed, else the sentence for the model. Raises `AskedAgain` when the tag
    does not verify; any other pause is a refusal, since asking again would file a second card.
    `conn` reads a task's lineage; `rooms` restarts a plugin's room for a resumed call.
    """
    if registry.performer(str(call.get("tool") or "")) == registry.GATEWAY:
        return None
    lineage, declared = _resumed_lineage(conn, trace_id, str(call.get("tool") or ""))
    resumed_tool = str(call.get("tool") or "")

    def ask(boot: dict) -> object:
        return authorize(
            trace_id=trace_id, span_id=str(call.get("span_id") or ""),
            ns=str(call.get("ns") or ns), tool=resumed_tool,
            tool_input=call.get("arguments") or {}, cwd=str(call.get("cwd") or workdir),
            **tools_mod.approval_fields(approval), **lineage, **declared,
            # Fresh, never the cache: a tap that waited on a person is spent here once.
            **boot)

    if rooms is not None and rooms.handles(resumed_tool):
        verdict = _asked_in_its_room(rooms, resumed_tool, ask)
        if isinstance(verdict, _RoomDown):
            return f"[{_RoomDown.rule}] {verdict.reason}"
    else:
        # The runner must be up before the tap is spent: `authorize` burns it, and the ticket needs the
        # runner's boot id. An empty fresh id on a runner lane means down: refuse, sentinel unasked.
        runner_boot = _runner_boot_for(resumed_tool, refresh=True, trace_id=trace_id)
        if (down := _runner_down(resumed_tool, runner_boot, trace_id=trace_id,
                                 span_id=str(call.get("span_id") or ""))):
            return f"[{_RunnerDown.rule}] {down}"
        verdict = ask(runner_boot)
    posture_mod.record(conn, trace_id, verdict)
    if verdict.allowed:
        # A resume is decided again and gets a fresh exec ticket, read back through `ticket_out` so the
        # return stays "None means allowed".
        if ticket_out is not None:
            ticket_out["ticket"] = getattr(verdict, "exec_ticket", "") or ""
            ticket_out["posture"] = getattr(verdict, "posture", None)
        return None
    if asks_again(verdict):
        raise AskedAgain(verdict)
    if verdict.rule == ARGUMENT_MISSING_RULE:
        return f"Refused by the guard [{verdict.rule}]: {verdict.reason}".strip()
    return (f"Refused by the guard [{verdict.rule}]: it could not verify your approval for "
            f"this exact call, so it did not run. {verdict.reason}").strip()


def perform_through_the_guard(call: dict, approval, *, ns: str, workdir: Path,
                              trace_id: str, conn=None) -> ToolResult:
    """A resumed call the gateway performs, presented with the tap, and what the model sees.

    A refused approved call is recorded as a failure. A tap that does not verify raises `AskedAgain`.
    """
    tool = str(call.get("tool") or "")
    try:
        lineage, declared = _resumed_lineage(conn, trace_id, tool)
        ran, rendered = tools_mod.run_through_the_gateway(
            tool, call.get("arguments") or {}, ns=ns, cwd=workdir,
            wall_s=None, trace_id=trace_id, span_id=str(call.get("span_id") or ""),
            approval=approval, lineage=lineage, conn=conn,
            declared_tools=declared.get("declared_tools"))
    except Exception as exc:  # a tool failure is a result, as it is in `toolbox.perform`
        return ToolResult(f"Tool {tool} failed: {type(exc).__name__}: {exc}", "exception")
    if ran is not None:
        posture_mod.record(conn, trace_id, ran.decision)
    if ran is not None and asks_again(ran.decision):
        raise AskedAgain(ran.decision)
    return tools_mod.gateway_result(tool, ran, rendered)


def _resumed_lineage(conn, trace_id: str, tool: str) -> tuple[dict, dict]:
    """A resumed call's lineage and declared tools, read from the run's row; empty for non-tasks or no connection."""
    lineage = subagents_mod.lineage_of(conn, trace_id)
    if not lineage:
        return {}, {}
    return lineage, declared_for(tool, subagents_mod.offered(conn, trace_id), lineage,
                                 reader_reads(conn, trace_id, lineage))


def ask_again(conn, call: dict, *, trace_id: str) -> tuple[dict, str]:
    """Park a resumed call whose tap the guard would not verify, as a fresh question.

    Returns the `pending_approval` checkpoint and the line the person reads. The card copies the one shown
    (`audit.file_asked_again`) with the arguments the guard held, not the owner's earlier edit.
    """

    prior = replay_mod.approval_for(conn, trace_id, str(call.get("span_id") or "")) or {}
    arguments = call.get("arguments") or {}
    if prior.get("amended_json") and prior.get("arguments"):
        try:
            arguments = json.loads(prior["arguments"])
        except ValueError:
            pass
    asked = audit_mod.file_asked_again(conn, prior_id=int(prior["id"])) if prior.get("id") else 0
    pending = {key: value for key, value in call.items()
               if key not in ("done", "skipped", "refused", "amended", "executed_ms")}
    pending.update(arguments=arguments, input_sha256=prior.get("input_sha256") or "",
                   approval_id=asked or None)
    told = (f"Approval #{prior.get('id') or '?'} does not verify for this exact action — an "
            f"approval given before approvals were tied to what a call contains no longer "
            f"counts — so it is asked again, and the same action is waiting in Approvals.")
    return pending, told

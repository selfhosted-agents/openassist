"""The `spawn` tool: offered to a foreground chat turn and nothing else, starts one
background task, and returns at once.

Split out of `core/agent/subagents/tasks.py` past its 600-line ceiling
(the module-size limit). `finish_here` (from
`core.agent.subagents.delivery`) and `core.agent.loop.runbus` are imported lazily inside
`_never_started`, the one place this module needs them, so this file does not have to load
`core.agent.subagents.delivery` (which itself needs `core.agent.subagents.retry` and
`core.agent.subagents.slots`) or `core.agent.loop.runbus` (which reaches back into this package) just to
define the spawn tool.
"""

from __future__ import annotations

import contextlib
import contextvars
import difflib
import json
import sqlite3
import threading
from dataclasses import dataclass

from core.runs.subagent_rows import SCHEMA_VERSION, schema_ready, is_subagent
from core.agent.subagents._shared import (
    KIND, HEAVY_TOOL, WITHHELD, TASK_MAKING, FOREGROUND_ONLY, FOLLOWUP_KIND, NO_THREAD_SOURCES, CAPS, WAIT_BUDGET_S,
    SPEC_CHECKPOINT, spec_payload, BRIEF_FRAME, NOTE, SpawnRefused, create_row, _db_path_of,
    _deliver_from_the_row, _start_on_this_process, kept_scope,
)
from core.types import Caps
from core.agent.subagents import reader as reader_mod
from core.agent.subagents import route as subagentroute
from core.agent import toolbox as tools_mod
from core.db import migrate as migrations
from core.agent.loop.outcome import RunRequest
from core.inference import chain as chain_mod
from core.inference import resolve as resolve_mod
from core.config import routing as dial_mod
from core.agent.loop import replay as replay_mod
from core.agent.loop import toolflag
from core.security import rails as rails_mod
from core.security.turn import MintRefused
from core.sessions import rail as rail_mod
from core.agent.loop.frames import subagent_frame

#: The scope whose task is handed the head of `MEMORY.md` (`config/policy.json` `scopes`).
MEMORY_SCOPE = "memory-read"

__all__ = ["SubagentSpec", "offered", "scoped_tools", "plugins_withheld", "as_parent", "parent_request", "request_for", "spawn"]


@dataclass(frozen=True)
class SubagentSpec:
    """One background task as the code states it, every field the model's `spawn` call's. It
    names no tools: a task is offered every registry tool but `WITHHELD` (`offered`)."""

    task: str
    title: str
    effort: str = "standard"
    web: bool = False
    scope: str = ""
    kind: str = "task"
    plugin: str = ""

    @classmethod
    def from_arguments(cls, arguments: dict | None) -> "SubagentSpec":
        """The spec a `spawn` call asks for. Raises `SpawnRefused('spawn-invalid')` for a call
        with no task or no title — a task nobody can name cannot be shown in the thread."""

        args = arguments if isinstance(arguments, dict) else {}
        task = str(args.get("task") or "").strip()
        title = " ".join(str(args.get("title") or "").split())
        if not task or not title:
            raise SpawnRefused("spawn-invalid", "spawn needs a task and a title")
        kind = str(args.get("kind") or "task").strip().lower()
        if kind not in ("task", reader_mod.KIND):
            raise SpawnRefused("spawn-invalid", f"kind is task or {reader_mod.KIND}, not {kind!r}")
        effort = str(args.get("effort") or "").strip().lower()
        web = args.get("web")
        scope = str(args.get("scope") or "").strip()
        if scope and scope not in rails_mod.scope_names():
            raise SpawnRefused(
                "spawn-invalid",
                f"scope {scope!r} is not one the policy defines; the scopes are: "
                f"{', '.join(rails_mod.scope_names()) or 'none'}"
                + "".join(f"; did you mean {near!r}?" for near in difflib.get_close_matches(
                    scope, rails_mod.scope_names(), n=1, cutoff=0.5)))
        plugin = str(args.get("plugin") or "").strip()
        if kind == reader_mod.KIND:
            # No web, no scope, no light retry: a reader holds nothing a retry or a grant widens. It reads ONE plugin.
            return cls(task=task, title=title[:200], kind=kind, plugin=reader_mod.chosen_plugin(plugin))
        if plugin:
            raise SpawnRefused("spawn-invalid", f"plugin is for a {reader_mod.KIND} (kind={reader_mod.KIND}): "
                               f"a task is not tied to one connector")
        return cls(task=task, title=title[:200],
                   effort=effort if effort in subagentroute.EFFORTS
                   else subagentroute.DEFAULT_EFFORT,
                   web=web is True or str(web).strip().lower() == "true", scope=scope)


def offered(conn: sqlite3.Connection | None, trace_id: str | None, *,
            not_yet_written: bool = False) -> frozenset[str]:
    """The registry's names this run is offered, read from its own row, then narrowed to the
    memory readers when the turn carries `tools=memory` (`core.agent.loop.toolflag`): the flag can
    only take names away, so it is an intersection and never a grant. A reader fork is offered
    `reader.TOOLS` and nothing a role would add."""
    if reader_mod.is_reader(conn, trace_id):
        return reader_mod.TOOLS
    base = _offered_by_role(conn, trace_id, not_yet_written=not_yet_written)
    try:
        flagged = conn is not None and bool(trace_id) and toolflag.of_run(conn, trace_id)
    except sqlite3.Error:
        # FAILS CLOSED, as `_offered_by_role` does: a flag that cannot be read might be set, and
        # an unreadable row must not hand a memory-only turn the role's full set.
        flagged = True
    return toolflag.narrowed(base, toolflag.MEMORY if flagged else None)


def _offered_by_role(conn: sqlite3.Connection | None, trace_id: str | None, *,
                     not_yet_written: bool = False) -> frozenset[str]:
    """What the run's role is offered: a task, a foreground turn, or any other run.

    A BACKGROUND TASK: everything but `WITHHELD`, cut to its scope when it was spawned with one (`scoped_tools`). A FOREGROUND CHAT TURN — a conversation, no
    parent, no job, a source with a thread someone reads — everything but `heavy` unless the owner flagged it Heavy (`toolflag.HEAVY`),
    and a parent's follow-up (`FOLLOWUP_KIND`) starts no task. A JOB: everything but `FOREGROUND_ONLY` and `TASK_MAKING`. ANY OTHER
    RUN (`openassist run`, a database behind 092): everything but `FOREGROUND_ONLY`.

    IT FAILS CLOSED. A row that cannot be read, a run with no row, no connection or no trace
    might be a background task, so it is offered what one is: never `spawn`, never
    `memory_write`. `not_yet_written` is the one exception, for the prompt a run opens with:
    it is assembled before `start_run` writes the row of a run nobody queued (`openassist
    run`, a scheduled job), and the caller states the run is not a background task — whose
    row its spawn writes before it launches — so a row not found there reads as any other
    run's. A read that FAILS still fails closed.

    From the row rather than the request, so a resumed leg — which has no request — is offered
    exactly what its first leg was, in whichever process resumes it. An MCP server a namespace
    attaches is not in the registry, and not this function's to offer or hold back.
    """

    every = frozenset(tools_mod.tool_names())
    ordinary = every - FOREGROUND_ONLY
    safe = every - WITHHELD
    if conn is None or not trace_id:
        return safe
    try:
        # BEHIND 092 THERE ARE NO BACKGROUND TASKS, and that is asked strictly: `schema_ready`
        # answers False on a read error too, which here must not read as "behind".
        if not schema_ready(conn) and migrations.applied_version(conn) < SCHEMA_VERSION:
            return ordinary
        row = conn.execute(
            "SELECT r.conversation_id, r.parent_trace_id, r.job, r.source, m.kind AS asked_kind FROM runs r "
            "LEFT JOIN messages m ON m.id = r.anchor_message_id WHERE r.trace_id = ?", (trace_id,)).fetchone()
        if row is None:
            return ordinary if not_yet_written else safe
        if row["parent_trace_id"]:
            return safe & scoped_tools(conn, trace_id, every)
    except sqlite3.Error:
        return safe
    if row["job"]:
        return ordinary - TASK_MAKING                    # a scheduled task's run writes no task: it is not offered the tool that would
    if row["conversation_id"] and row["source"] not in NO_THREAD_SOURCES:
        # A PARENT'S FOLLOW-UP TURN answers its tasks' reports and starts nothing (`FOLLOWUP_KIND`).
        if row["asked_kind"] == FOLLOWUP_KIND:
            return ordinary - TASK_MAKING
        return every if toolflag.heavy_of_run(conn, trace_id) else every - {HEAVY_TOOL}
    return ordinary


def scoped_tools(conn: sqlite3.Connection, trace_id: str, every: frozenset[str]) -> frozenset[str]:
    """What a task's scope lets it call of `every`: all of it for a task spawned with no scope, the scope's own tools for one that was (`spawn(scope=...)`), and
    nothing for a scope the policy does not define or a spec that cannot be read. THE GATEWAY REFUSES A SCOPED CAPABILITY ANY OTHER TOOL (`scope-outside`), so a tool
    offered past its scope is one the model is told it has and is then refused."""
    try:
        name = kept_scope(conn, trace_id)
    except MintRefused:
        return frozenset()
    if not name:
        return every
    grant = rails_mod.scope_grant(name)
    return every & frozenset(grant["tools"]) if grant is not None else frozenset()


def plugins_withheld(conn: sqlite3.Connection | None, trace_id: str | None) -> bool:
    """Whether a run is offered no plugin at all: a task whose scope admits no plugin read (every scope but one that says `plugin_reads`), so a plugin's tool
    would be refused `scope-outside`. A spec that cannot be read withholds them too."""
    if conn is None or not trace_id or not is_subagent(conn, trace_id):
        return False
    try:
        name = kept_scope(conn, trace_id)
    except MintRefused:
        return True
    grant = rails_mod.scope_grant(name) if name else None
    return bool(name) and not (grant or {}).get("plugin_reads")


def is_task_run(conn: sqlite3.Connection, trace_id: str) -> bool:
    """Whether `trace_id` is a task's run: a scheduled job's, or a background task a chat started. The door asks it before it writes a task for a room, because a task
    cannot create another. A run that cannot be read might be one, so it reads as one."""
    try:
        row = conn.execute("SELECT job, parent_trace_id FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
    except sqlite3.Error:
        return True
    return bool(row and (row[0] or row[1]))


#: The turn a spawn is running inside, set by `run.execute_task` for its whole run. A spawn
#: reads the parent's reach and budget from it; a resumed leg has none and reads the row.
_PARENT: contextvars.ContextVar = contextvars.ContextVar("subagent_parent", default=None)


@contextlib.contextmanager
def as_parent(request):
    """Make `request` the one a spawn inside this run reads (`parent_request`)."""
    token = _PARENT.set(request)
    try:
        yield
    finally:
        _PARENT.reset(token)


def parent_request(conn: sqlite3.Connection, trace_id: str):
    """The request of the run `trace_id`, as far as a spawn needs it.

    The live one when this run is the one executing here. Otherwise — a resumed leg, which
    has no request — rebuilt from the row: its namespace and tier, `allow_cloud` from the
    route it was pinned to, the caps it recorded, and the space it reads in. Nothing is ever
    wider than what the run itself had.
    """

    live = _PARENT.get()
    if live is not None and getattr(live, "trace_id", None) == trace_id:
        return live
    row = conn.execute("SELECT ns, tier, route, cap_max_tokens, cap_max_tool_calls, "
                       "cap_max_wall_s FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
    route: dict = {}
    if row is not None and row["route"]:
        with contextlib.suppress(ValueError, TypeError, AttributeError):
            route = json.loads(row["route"]) or {}
        route = route if isinstance(route, dict) else {}
    stored = {} if row is None else {k: v for k, v in (
        ("max_tokens", row["cap_max_tokens"]), ("max_tool_calls", row["cap_max_tool_calls"]),
        ("max_wall_clock_s", row["cap_max_wall_s"])) if v is not None}
    # A route that cannot be read is treated as pinned here: the one direction that cannot
    # send a task somewhere its parent could not go.
    without = toolflag.without_of_run(conn, trace_id)
    # THE SPACE IT READS IN, as its own reads take it: the pin this process holds for it, else the space the console's record files its
    # conversation under (`rail.space_of_run`), held for the task's life so a flip during it reads nothing more. A record that does not read pins
    # nothing: the task's own reads of it then fail closed.
    try:
        pinned, space = True, rail_mod.space_of_run(conn, trace_id)
    except sqlite3.Error:
        pinned, space = False, None
    return RunRequest(text="", trace_id=trace_id, caps=Caps(**stored),
                      tools=f"{toolflag.WITHOUT}{without}" if without else None,
                      ns=row["ns"] if row is not None else None,
                      tier=row["tier"] if row is not None else None,
                      allow_cloud=bool(route) and not route.get("local_only", True),
                      provider=_pick_of(route), pinned_space=space, space_is_pinned=pinned)


def _pick_of(route: dict) -> tuple[str, str] | None:
    """The `(slug, model)` the owner picked for the run this stored route belongs to: the one `provider-explicit(<slug>/<model>)` rule
    the router fired for it (`core.inference.router.route`), which a chain run never carries. The slug ends at the first slash; a
    model name may hold more."""
    for rule in route.get("rules_fired") or ():
        if isinstance(rule, str) and rule.startswith("provider-explicit(") and rule.endswith(")"):
            slug, _, model = rule[len("provider-explicit("):-1].partition("/")
            if slug and model:
                return slug, model
    return None


def request_for(spec: SubagentSpec, parent, route, *, trace_id: str):
    """The background task's request, stated once.

    `interactive=False` — nobody is watching, so the watched-turn floors do not apply — but
    `unattended=False`: the owner is there to be asked, and `unattended=True` would turn every
    card this task raises into a silent deny at the guard. `job=None`: it was asked for by a
    person. The role is the route's; `allow_cloud` is the parent's and never wider; the
    budget is whichever of the parent's and the default is tighter. History is empty: the
    brief is all it is given. A PARENT SENT `without:<plugin>` SPAWNS A CHILD SENT WITHOUT IT (`tools`): the flag only narrows, so the child
    is never offered what its parent was not. THE MODEL IS THE ROUTE'S PICK when the chat has one
    (`route.provider`, `core.agent.subagents.route.inherited_pick`): a task of a chat pinned to a local model never sees the chain.
    """

    parent_caps = getattr(parent, "caps", None) or Caps()
    budgets = [b for b in (parent_caps.max_budget_usd, Caps().max_budget_usd) if b is not None]
    caps = Caps(max_tokens=CAPS.max_tokens, max_tool_calls=CAPS.max_tool_calls,
                max_wall_clock_s=CAPS.max_wall_clock_s, max_model_calls=CAPS.max_model_calls,
                max_budget_usd=min(budgets) if budgets else None)
    carried = str(getattr(parent, "tools", None))
    carried = carried if carried.startswith(toolflag.WITHOUT) else None
    return RunRequest(
        text=(reader_mod.FRAME if spec.kind == reader_mod.KIND else BRIEF_FRAME).format(
            title=spec.title, task=spec.task),
        ns=getattr(parent, "ns", None), tier=getattr(parent, "tier", None),
        caps=caps, allow_cloud=bool(getattr(parent, "allow_cloud", False)), provider=getattr(route, "provider", None),
        # A READER IS HANDED NO MEMORY: the notes would ride in its prompt, one plugin answer from a second plugin call that carries them out
        # (`core.agent.context.context._digest_turn`). A task gets the head of `MEMORY.md` only when its scope is the notes (`memory-read`); `memory_search` is offered either way.
        memory=spec.kind != reader_mod.KIND and spec.scope == MEMORY_SCOPE,
        trace_id=trace_id, job=None, interactive=False, unattended=False,
        history=(), source=KIND, role=route.role, wait_budget_s=WAIT_BUDGET_S,
        tools=carried,
        # A task of a run the console pinned to a space reads in that space too (`core.runs.spacepin`).
        pinned_space=getattr(parent, "pinned_space", None), space_is_pinned=bool(getattr(parent, "space_is_pinned", False)))


def _refused(exc: SpawnRefused) -> str:
    """A spawn that did not happen, as the tool result the model reads. There is no error
    channel beside a tool's text, so the flag rides in it."""
    return json.dumps({"error": exc.code, "is_error": True, "message": str(exc)})


def spawn(conn: sqlite3.Connection, arguments: dict | None, *, trace_id: str,
          span_id: str = "") -> str:
    """The `spawn` tool. Starts one background task under run `trace_id`; returns at once.

    Refusals come back as the tool's answer, `{"error": "spawn-…", "is_error": true}`:
    `spawn-nested` from a background task, `spawn-limit` past `spawn_limit()`, `spawn-stopped`
    for a parent that is over or was stopped, `spawn-no-route` when the role has no model,
    `spawn-invalid` for a call with no task or title or a reader naming no plugin it can read, and
    `spawn-failed` for a task whose row was written and whose launch raised (`_never_started`). The spec is checkpointed on the
    child before it launches, so a retry of it asks for what it asked (`escalate_if_stuck`).
    """

    try:
        if not trace_id or not schema_ready(conn):
            raise SpawnRefused("spawn-stopped", "this run cannot start background tasks")
        if is_subagent(conn, trace_id):
            raise SpawnRefused("spawn-nested", "a background task cannot start another")
        spec = SubagentSpec.from_arguments(arguments)
        parent = parent_request(conn, trace_id)
        dial = dial_mod.current()
        route = subagentroute.resolve(spec, parent, dial=dial)
        chain = None if route.provider else resolve_mod.task_chain(route.role, dial=dial)
        members = (route.provider,) if route.provider else chain.members
        if not members:
            raise SpawnRefused("spawn-no-route",
                               f"{chain.why}, so the task has nothing to run on ({route.why})" if chain.pinned_here
                               else f"no model is set for {route.role!r}, so the task has nothing to run on ({route.why})")
        child = create_row(conn, trace_id, span_id or None, title=spec.title,
                           effort=spec.effort, route_why=route.why, task=spec.task)
    except SpawnRefused as exc:
        return _refused(exc)
    try:
        replay_mod.checkpoint(conn, child, SPEC_CHECKPOINT,
                              spec_payload(spec.effort, spec.web, spec.scope, spec.kind, spec.plugin))
        conversation = conn.execute("SELECT conversation_id FROM runs WHERE trace_id = ?",
                                    (child,)).fetchone()["conversation_id"]
        _start_on_this_process(_db_path_of(conn),
                               request_for(spec, parent, route, trace_id=child),
                               label=f"background: {spec.title}"[:120],
                               conversation_id=conversation)
    except Exception as exc:                                              # noqa: BLE001
        return _never_started(conn, trace_id, child, exc)
    slug, model = members[0]
    return json.dumps({"subagent": child, "title": spec.title, "status": "queued",
                       "model": chain_mod.spell(slug, model), "why": route.why, "model_calls": CAPS.max_model_calls,
                       "note": NOTE})


#: The longest slice of an exception's own message let through `_exc_summary` — long past a
#: type name, short of a request body or a stack frame's worth of path.
_EXC_MESSAGE_CAP = 200


def _exc_summary(exc: Exception) -> str:
    """`exc` reduced to what may reach the model: its type name plus a capped first line of
    its message — never the rest of `str(exc)`, which for a launch failure can be a gateway's
    or a provider's own exception carrying request detail (a url's query string, a header, a
    body fragment) that has no business riding a tool refusal back into the conversation."""
    first_line = str(exc).splitlines()[0].strip() if str(exc) else ""
    capped = first_line[:_EXC_MESSAGE_CAP]
    return f"{type(exc).__name__}: {capped}" if capped else type(exc).__name__


def _never_started(conn: sqlite3.Connection, parent_trace_id: str, child: str,
                   exc: Exception) -> str:
    """A spawn whose row was written and whose task was never launched: ended, reported once,
    and refused to the model. `spawn`'s failure path past `create_row`.

    THE ROW EXISTS, so a failure after it — the spec's checkpoint, the launch itself — would
    otherwise leave a task reading "queued" that nothing runs until a restart reaps it. So the
    row is settled `error` naming what was raised, and the model is told the spawn failed
    rather than handed a trace to wait on. `_launch_escalation` ends a retry that could not
    start the same way.

    `exc`'s own detail must never reach the model through this path: `reason` carries only
    `_exc_summary(exc)` — the type name and a capped first line — never the raw `str(exc)`,
    which both the row (read back into the thread) and `_refused` (read by the model at once)
    would otherwise repeat verbatim.

    ITS ONE REPORT IS DELIVERED WHERE THIS PROCESS'S LEGS ARE (`finish_here`). On a host,
    here, on a thread of its own as the retry's is — the turn that spawned is still going, so
    the report waits for its answer anyway. In the room, which never writes the thread, the
    task is announced on the turn's topic exactly as a launch announces one: the door's relay
    starts the follower that reads the settled row and delivers it (`follow_in_the_room`). A
    launch that got as far as announcing it already costs nothing more: the door follows a
    trace once.
    """
    from core.agent.loop import runbus as runbus_mod
    from core.agent.subagents.delivery import finish_here

    reason = f"the background task could not start: {_exc_summary(exc)}"
    runbus_mod.settle_run(conn, child, "error", reason)
    if finish_here() is not None:
        threading.Thread(target=_deliver_from_the_row, args=(_db_path_of(conn), child),
                         name=f"deliver-{child[:8]}", daemon=True).start()
    else:
        row = conn.execute("SELECT title, route_why FROM runs WHERE trace_id = ?",
                           (child,)).fetchone()
        runbus_mod.publish_subagent(parent_trace_id, subagent_frame(
            child, (row["title"] if row else "") or "", "error", None,
            row["route_why"] if row else None))
    return _refused(SpawnRefused("spawn-failed", reason))

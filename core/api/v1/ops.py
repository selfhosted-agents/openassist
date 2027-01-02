
from __future__ import annotations

import contextlib
import shutil
import time

from fastapi import Body, Request

from core.types import now_ms
from core import datadir, version as version_mod
from core.api.v1 import client_errors as client_errors_mod
from core.agent import toolbox as toolbox_mod
from core.agent.context.sources import attach_mcp
from core.agent.loop import toolflag as toolflag_mod
from core.runs import offered as offered_mod
from core.agent.subagents import spawn as spawn_mod
from core.tools import mcp as mcp_tools
from core.api.v1._base import _conn, _writable, guarded, public, router
from core.views import reads
from core.api.v1.runs import contract_versions
from core.jobs import chainstate as chainstate_mod
from core.jobs.scheduler import liveness as liveness_mod
from core.security import metered as metered_mod
from core.util import stack
from core import runtime as runtime_mod
from core.jobs.scheduler import ready as ready_mod
from core.obs import api_store as client_errors_store
from core.api.v1.channels import channels as held_channels
from core.jobs import modelswatch
from core.clients import hostd as hostd_client
from core.api.v1.notes import memory_embedder
from core.api.v1.plugins_pages import _activity as plugin_activity_of, _pages as plugin_pages, collaborators as plugin_collaborators
from core.inference import chain as chain_mod
from core.inference import chosen as chosen_mod
from core.inference import taskmodel as taskmodel_mod
from core.api.v1.backup import last_backup_at


@public.get("/health")
def health(request: Request) -> dict:
    """Status, and which instance and build is answering. `build_hash` fingerprints the UI files
    this process LOADED, not the disk's (Python imports once), so comparing the two turns "stale
    process" into a query. `status` is `degraded` while anything the console works with does not answer it, and `reachable` names which: the sentinel and the vault,
    and where the deployment has them the agent, the runner (as the agent reports it) and the rooms broker. The HTTP status stays 200, because Settings (`version`)
    and Audit (`verify_chain`) read other fields of this answer, so a down service must not turn them into errors. The pages draw a banner from `reachable`
    (`kernel/lib/services.ts`). The console's own container check reads `ready`, not `status` (docker-compose.yml): `ready` follows only the two the console cannot work
    without (`ready.NEEDED`), because the agent starts after that check passes and a check that waited for the agent could never turn healthy on a first start."""
    with contextlib.closing(_conn(request)) as c:
        version = reads.schema_version(c)
        opened = reads.opened_file(c)
        # THE SCHEDULED CHAIN CHECK, read through its one reader (`core/jobs/chainstate.py`):
        # `None` until the job has run once, never an empty check.
        verify_chain = chainstate_mod.state(c)
        # HOW THE CLOCK'S TICKS ARE GOING, as a count and a time and never the sentence (this route answers without a
        # bearer): an uptime monitor can page on a run of failed ticks.
        ticks = liveness_mod.ticks(c)
    # WHAT THE CONSOLE WORKS WITH, asked after the connection is closed so a slow answer holds no database handle.
    reachable = ready_mod.boundary()
    return {"status": "ok" if all(reachable.values()) else "degraded",
            "ready": all(reachable[name] for name in ready_mod.NEEDED), "reachable": reachable,
            "schema_version": version, "ts": now_ms(),
            # WHICH STACK IS ANSWERING, empty unless the deployment named itself. A port is not an
            # identity: `deploy/journey.py` checks this before it enrols a key or destroys a volume.
            "instance": runtime_mod.instance(),
            **version_mod.identity(), "db": opened,
            "verify_chain": verify_chain,
            "scheduler": ticks and {"failed_ticks": ticks["failed_ticks"], "last_ok_ms": ticks["last_ok_ms"]},
            # PROCESS-LOCAL: model calls whose ledger row could not be written
            # (`core/security/metered.py`), a number that means something only for the instance
            # answering. A count with no cause is a second unreadable indicator, so the exception
            # class rides beside it.
            "unmetered": metered_mod.unmetered(),
            "unmetered_cause": metered_mod.unmetered_cause(),
            # THE WIRE'S OWN VERSIONS, beside the build's — a hotfix can bump a contract
            # number with no bundle rebuild, which `build_hash` alone would miss.
            "contract": contract_versions(),
            "auth": "bearer token required for anything that writes or spends"}


#: A check's states. `unknown` is one that could not run from here: never counted as `ok`. `unset` is a choice nobody made, which is the owner's to make and no fault.
OK, WARN, FAIL, UNKNOWN, UNSET = "ok", "warn", "fail", "unknown", "unset"
_SERVICES = {"sentinel": "Sentinel", "vault": "Vault", "agent": "Agent", "runner": "Runner", "rooms": "Connector rooms", "channels": "Chat channels service"}
_OFF = {"files_not_whole": "a file of it is missing or not whole", "spec_refused": "the safety check refuses its spec or tool list",
        "settings_refused": "its settings are not what the console writes", "host_not_admitted": "it reaches a host this machine does not admit",
        "reload_pending": "it waits for the safety check to reload"}


def _check(id_: str, name: str, state: str, sentence: str, fix: str = "", to: str = "") -> dict:
    """A row. `to` is where the Health page opens the fix, an address in the app (`/models#memory-search`); the CLI prints `fix` alone.
    Every command in `fix` names this stack (`stack.named`), so a check writes a plain `docker compose`."""
    return {"id": id_, "name": name, "state": state, "sentence": sentence, **({"fix": stack.named(fix), **({"to": to} if to else {})} if fix and state != OK else {})}


def _read(id_: str, name: str, read) -> list[dict]:
    """`read()`'s rows, or one `unknown` row naming why its source could not be asked."""
    try:
        rows = read()
    except Exception as exc:                                              # noqa: BLE001
        detail = getattr(exc, "detail", None)
        said = detail.get("hint") or detail.get("detail") if isinstance(detail, dict) else detail
        return [_check(id_, name, UNKNOWN, f"could not be asked: {said or type(exc).__name__}")]
    return rows if isinstance(rows, list) else [rows]


def service_checks(reachable: dict[str, bool]) -> list[dict]:
    """The runner is asked through the agent (`ready.boundary`): behind a silent one it is not known, and the agent's row has the fix."""
    rows = []
    for name, up in reachable.items():
        if name == "runner" and not up and reachable.get("agent") is False:
            rows.append(_check("service:runner", _SERVICES[name], UNKNOWN, "can only be asked through the agent, which is not answering"))
            continue
        rows.append(_check(f"service:{name}", _SERVICES.get(name, name), OK if up else FAIL, "answers" if up else "is not answering",
                           f"docker compose up -d --wait {name}, then: docker compose logs --tail 50 {name}"))
    return rows


GIB = 1024 ** 3
#: Free space on the data folder's disk: below the first the database's next writes can fail, below the second it is time to make room.
DISK_FAIL_BYTES, DISK_WARN_BYTES = 1 * GIB, 5 * GIB
#: A newest backup this many days old or older is a `warn`.
BACKUP_WARN_DAYS = 7


def disk_check(free: int) -> dict:
    state = FAIL if free < DISK_FAIL_BYTES else WARN if free < DISK_WARN_BYTES else OK
    return _check("disk", "Disk", state, f"{free / GIB:.1f} GiB free on the disk that holds the data folder",
                  "make room on that disk; with Docker: docker system prune (stopped containers and unused images; never add --volumes)")


def backup_check(at: float | None, now: float) -> dict:
    """The newest backup's age, from `core.db.backup.backup.last_at`; none is a `warn` that says so."""
    fix = ("Settings › Data: Back up, or in the install folder: "
           f"OPENASSIST_PROJECT={stack.project()} bash deploy/backup.sh < passphrase.txt (the passphrase on standard input)")
    if at is None:
        return _check("backup", "Last backup", WARN, "no backup yet", fix)
    days = int(max(now - at, 0) // 86_400)
    said = "made today" if days == 0 else f"made {days} day{'s' if days > 1 else ''} ago"
    return _check("backup", "Last backup", WARN if days >= BACKUP_WARN_DAYS else OK, said, fix)


def scheduler_check(state: dict, on: int = 0) -> dict:
    """`on` is how many of the owner's tasks are switched on: a scheduler that is off by design is no fault until something waits on it."""
    name, fix = "Scheduler", "docker compose logs --tail 50 console, then: docker compose restart console"
    if state.get("by_design"):
        if on:
            return _check("scheduler", name, WARN, f"{state['detail']}, and {on} task{'s' if on > 1 else ''} switched on will not run",
                          "set OPENASSIST_SCHEDULER=1 on the instance that owns the clock, then restart it")
        return _check("scheduler", name, OK, state["detail"])
    if state.get("alive") is None:
        return _check("scheduler", name, UNKNOWN, state.get("detail") or "its pulse could not be read")
    if not state["alive"]:
        return _check("scheduler", name, FAIL, state["detail"], fix)
    if failed := state.get("failed_ticks"):
        return _check("scheduler", name, FAIL, f"its last {failed} ticks failed: {state.get('tick_error') or 'no error kept'}", fix)
    return _check("scheduler", name, OK, state["detail"])


def tasks_check(on: list[dict]) -> dict:
    """The tasks the owner wrote that are switched on (`reads.tasks_on`): green only while a model is able to run each (`taskmodel.why_not`); none on is nothing to run."""
    stuck = [(task["name"], why) for task in on if (why := taskmodel_mod.why_not(task))]
    if stuck:
        return _check("tasks", "Tasks", WARN, f"{len(stuck)} of your {len(on)} switched-on tasks cannot run: {stuck[0][0]}. {stuck[0][1]}",
                      "Models: choose one, or pick a model for the task", "/models")
    if not on:
        return _check("tasks", "Tasks", OK, "none of your tasks is switched on")
    return _check("tasks", "Tasks", OK, f"{len(on)} of your tasks {'is' if len(on) == 1 else 'are'} switched on, and a model can run {'it' if len(on) == 1 else 'each'}")


def model_rows(roles: list[tuple[str, str, list[dict]]], refused: dict[str, str] | None = None) -> list[dict]:
    """`(role, name, members)` per role. Each role with a model keeps its own `<name> model` row, a FAIL when the vault refuses its model (`refused`, role to model: rt-75) or it
    does not answer (`model_check`). A role with none is no fault where nobody chose one: on a first run, where no role has a model, one WARN row names them all (choosing is the
    next step); after that a helper with none is one `unset` row (its job then has no model of its own), and only chat with none is a FAIL, since nothing can be asked."""
    none = [(role, name[0].lower() + name[1:]) for role, name, members in roles if not members]
    rows = [_check(f"model:{role}", f"{name} model", FAIL, f"{refused[role]} is not on your list of models, so the vault refuses its calls",
                   "Settings › Models: choose it, or pick another model for this job")
            if role in (refused or {}) else model_check(role, f"{name} model", members) for role, name, members in roles if members]

    def said(pairs: list[tuple[str, str]]) -> str:
        names = [name for _role, name in pairs]
        return f"no model is chosen for {names[0] if len(names) == 1 else ', '.join(names[:-1]) + ' and ' + names[-1]}"

    if not none:
        return rows
    if not rows:
        return [_check("model:unchosen", "Models", WARN, said(none), "Settings › Models: choose one")]
    chat = [pair for pair in none if pair[0] == "chat"]
    helpers = [pair for pair in none if pair[0] != "chat"]
    return [*([_check("model:unchosen", "Models", FAIL, said(chat), "Settings › Models: choose one")] if chat else []),
            *([_check("model:unset", "Job models", UNSET, said(helpers), "Settings › Models: choose one, if you want a job to have its own")] if helpers else []),
            *rows]


def _key_not_known(members: list[dict]) -> bool:
    """No member can answer, and for one of them only because the vault did not say: the job is not known to be broken."""
    return not any(m["available"] for m in members) and any(m["reason"] == chain_mod.KEY_NOT_KNOWN for m in members)


def model_check(role: str, label: str, members: list[dict]) -> dict:
    """A role answers when a member answered its last try; one nobody asked is not known to answer. `members` is never empty: `model_rows`."""
    id_, fix = f"model:{role}", "Settings › Models: check its key or endpoint, or pick another model"
    answered = next((m for m in members if m["available"] and m["last_ok_ms"] and not m["last_failed"]), None)
    if answered is not None:
        return _check(id_, label, OK, f"{answered['model']} answered its last call")
    unasked = next((m for m in members if m["available"] and not m["last_ok_ms"] and not m["last_failed"]), None)
    if unasked is not None:
        return _check(id_, label, UNKNOWN, f"{unasked['model']} has not been asked yet", "send a message, then look again")
    if _key_not_known(members):
        return _check(id_, label, UNKNOWN, chain_mod.KEY_NOT_KNOWN, "look again once the vault answers")
    first = members[0]
    said = first["reason"] or first["last_failed"] or "is not answering"
    return _check(id_, label, FAIL, f"{first['model']}: {said}" + (f" ({first['last_error']})" if first.get("last_error") else ""), fix)


def embedder_check(e: dict) -> dict:
    name, model = "Memory search", e.get("model")
    if not e.get("on"):
        return _check("embedder", name, OK, "off: memory is searched by its words only")
    if e.get("present") is False:
        return _check("embedder", name, FAIL, f"{model} is not on this machine's Ollama", f"ollama pull {model}")
    if e.get("last_error"):
        return _check("embedder", name, WARN, f"its last pass failed: {e['last_error']['reason']}", "Settings › Models › Memory search", "/models#memory-search")
    if e.get("present") is None:
        return _check("embedder", name, UNKNOWN, f"whether {model} is on this machine is not known until its models are listed",
                      "open Settings › Models, which lists them")
    return _check("embedder", name, OK, f"{e['done']} of {e['total']} memories can be found by meaning")


def plugin_check(page: dict, outcomes: dict[str, int]) -> dict:
    """A plugin's row: the sentinel's word, its key and grants, the room's last refusal, and its last tool call that worked or failed."""
    name, title = page["name"], page.get("title") or page["name"]
    id_, fix = f"plugin:{name}", f"Connectors › {title}"
    if page.get("sentinel") == "unreachable":
        return _check(id_, title, UNKNOWN, "the safety check did not answer, so whether it runs is not known")
    if page["state"] == "off":
        return _check(id_, title, FAIL, f"off: {_OFF.get(page.get('code', ''), page.get('code') or 'no reason given')}", f"{fix}: reinstall or remove it")
    if page.get("key_refused"):
        return _check(id_, title, FAIL, "its key was refused on its last call", f"{fix}: enter its key again")
    if page["state"] == "needs_reconnect":
        return _check(id_, title, FAIL, "its sign-in lapsed or lacks a grant", f"{fix}: reconnect")
    worked, failed = outcomes.get("ok"), outcomes.get("error")
    refusal = page.get("last_refusal")
    if refusal and refusal["at"] > (worked or 0):
        return _check(id_, title, FAIL, f"its room would not start: {refusal['sentence']}", fix)
    stuck = [t["name"] for t in page.get("tools", []) if t.get("posture") != "off" and (t.get("refused_by") or t.get("not_granted"))]
    if stuck:
        return _check(id_, title, WARN, f"on but cannot run: {', '.join(stuck)}", f"{fix}: grant it, or turn the lever off")
    if failed and failed > (worked or 0):
        return _check(id_, title, WARN, "its last tool call failed", f"{fix}: open the trace of that call")
    return _check(id_, title, OK, "a tool call worked" if worked else "on; no tool call has worked yet")


def channel_checks(held: dict) -> list[dict]:
    if held.get("unavailable"):
        return [_check("channels", "Chat channels", OK, "not deployed on this lane: they run only in the compose deployment")]
    return [_check(f"channel:{p}", p.title(), OK if c["connected"] else FAIL, "connected" if c["connected"] else f"not connected: {c.get('closed') or 'no reason kept'}",
                   "Settings › Notifications › Chat channels: Check") for c in held.get("channels", []) if (p := c["binding"]["platform"])]


def _plugin_checks(request: Request) -> list[dict]:
    wired = plugin_collaborators(request.app.state.openassist_db)
    names = wired["store"].names()
    pages, activity = plugin_pages(request, wired), plugin_activity_of(request, set(names))
    with contextlib.closing(_conn(request)) as c:
        by_plugin = reads.plugin_tool_outcomes(c)
    return [plugin_check(page, by_plugin.get(name, {})) for name in names if (page := pages.one(name, activity))]


def refused_jobs(jobs: dict[str, list[dict]], enforce: bool, held: set[tuple[str, str]]) -> dict[str, str]:
    """Each job whose model the vault refuses now: refusing is on and the member the chain asks first (the first available one, else
    the head; `chain.status_of` rows) is not on the list, exact or a dated release of it (`chosen.is_chosen`)."""
    if not enforce:
        return {}
    refused = {}
    for role, members in jobs.items():
        asked = next((m for m in members if m["available"]), members[0] if members else None)
        if asked is not None and not chosen_mod.is_chosen(*asked["model"].split("/", 1), held):
            refused[role] = asked["model"]
    return refused


def _model_checks(request: Request) -> list[dict]:
    """A vault that cannot say which models are chosen adds an `unknown` row, never a silent OK. The jobs that wait on it for a key are
    named in that row and have none of their own; the other job rows stay."""
    with contextlib.closing(_conn(request)) as c:
        jobs = [(role, modelswatch.JOBS.get(role, role), chain_mod.status_of(
                    [chain_mod.Member(*pair) for pair in pairs], c, gate=chain_mod._endpoint_refusal))
                for role, pairs in modelswatch.role_pairs().items() if role != "embedder"]
    try:
        vault = hostd_client.models_chosen(timeout=5.0)
    except Exception as exc:                                                # noqa: BLE001
        waiting = {f"model:{role}": name for role, name, members in jobs if members and _key_not_known(members)}
        keys = f"whether it holds the keys for {', '.join(waiting.values())}, and " if waiting else ""
        return [*(row for row in model_rows(jobs) if row["id"] not in waiting), _check("model:refusing", "Models", UNKNOWN,
                f"the vault could not be asked {keys}whether it refuses a job's model: {type(exc).__name__}", "look again once the vault answers")]
    held = {(row["slug"], row["model"]) for row in vault.pairs if isinstance(row, dict) and row.get("slug") and row.get("model")}
    return model_rows(jobs, refused_jobs({role: members for role, _name, members in jobs}, vault.enforce, held))


@guarded.get("/health/checks")
def health_checks(request: Request) -> dict:
    """One row per thing the owner relies on: `{id, name, state, sentence, fix?, to?}`, each from its own live source.
    A source that cannot be asked is an `unknown` row, never an `ok` one. `openassist doctor` prints these."""
    with contextlib.closing(_conn(request)) as c:
        clock = liveness_mod.state(c)
    try:
        on = reads.tasks_on()
    except Exception:                                                   # noqa: BLE001  (the Tasks row below says so)
        on = []
    rows = [*service_checks(ready_mod.boundary()), scheduler_check(clock, len(on)),
            *_read("tasks", "Tasks", lambda: tasks_check(reads.tasks_on())),
            *_read("models", "Models", lambda: _model_checks(request)),
            *_read("embedder", "Memory search", lambda: embedder_check(memory_embedder(request))),
            *_read("plugins", "Connectors", lambda: _plugin_checks(request)),
            *_read("channels", "Chat channels", lambda: channel_checks(held_channels())),
            *_read("disk", "Disk", lambda: disk_check(shutil.disk_usage(datadir.data_root()).free)),
            *_read("backup", "Last backup", lambda: backup_check(last_backup_at(), time.time()))]
    return {"rows": rows}


@router.get("/tools")
def tools(request: Request, trace: str | None = None) -> dict:
    """The tools a turn can be offered, by name: what a screen checks a model's reply against before it says the model tried to call one. `builtin` is the
    registry's, `plugins` the plugins' tools by wire name (`mcp__<plugin>__<tool>`). Given a `trace`, `builtin` is what THAT turn was offered (its role, `tools=memory`), so a
    built-in the turn was never shown is not one the model tried to call, and `plugins` is the list the loop stored on the run when its leg began (`core.runs.offered`), so a plugin
    installed or removed since is not read into it. `plugins_from` says which: `turn` (the run's own list, or a `tools=memory` turn's none), `installed` (no trace: the installed set is
    the question) or `installed_fallback` (a trace whose run stored no list, an older run: the installed set now, narrowed only by the turn's `tools=memory` and `without:<plugin>`).
    The installed set is every plugin, whichever space names it (`attach_mcp(every=True)`): another space's plugin is one a chat can call, after a tap."""
    with contextlib.closing(_conn(request)) as c:
        offered = spawn_mod.offered(c, trace) if trace else frozenset(toolbox_mod.tool_names())
        stored = offered_mod.of_run(c, trace) if trace else None
        if toolflag_mod.memory_only(offered):
            plugins, source = [], "turn"
        elif stored is not None:
            plugins, source = list(stored), "turn"
        else:
            plugins, source = _plugin_tools(attach_mcp(c, trace, every=True)), "installed_fallback" if trace else "installed"
    return {"builtin": [*(name for name in toolbox_mod.tool_names() if name in offered), "recall_output"], "plugins": plugins, "plugins_from": source}


def _plugin_tools(attached) -> list[str]:
    """The wire names of the tools an attach offers, in the attach's order."""
    try:
        return mcp_tools.plugin_tool_names(attached.specs)
    finally:
        attached.close()


@guarded.post("/client-errors")
def record_client_error(request: Request, body: dict = Body(default={})) -> dict:
    """Store one browser-side error report, behind the bearer (an open write would let anything on
    loopback fill the table). Never fails over CONTENT: a malformed report is clipped and stored."""
    lim = client_errors_mod.limits()
    at = now_ms()
    # Bounded on this side too: the page's own cap is one the client chooses for itself.
    client_errors_mod.admit(request, now=at, lim=lim)
    started = getattr(request.app.state, "started_ms", None)
    fields = {
        "kind": str(body.get("kind") or "unknown")[:32],
        "message": str(body.get("message") or "")[:2000],
        "stack": str(body.get("stack") or "")[:4000],
        "where_at": str(body.get("where") or "")[:200],
        "component_stack": str(body.get("component_stack") or "")[:4000],
        "url": str(body.get("url") or "")[:500],
        # THE AGENT IS THE SERVER'S FACT, NOT THE CALLER'S CLAIM: it comes from the header, not the
        # body. The body's value is DROPPED, not a fallback: two writers for one column is how a
        # column stops meaning anything.
        "user_agent": str(request.headers.get("user-agent") or "")[:300],
    }
    with contextlib.closing(_writable(request)) as c:
        # NULL rather than zero when this process cannot say: "recorded before the server said" and
        # "the server had just started" are different facts.
        client_errors_store.store_client_error(
            c, fields, at=at, uptime_ms=None if started is None else max(at - int(started), 0),
            build_hash=version_mod.build_hash(), rows_max=lim.rows_max, days_max=lim.days_max)
        c.commit()
    return {"recorded": True}

"""`PUT /api/v1/plugins/{name}/tools/{tool}`, `PUT .../tools`, `PUT .../switch` and `PUT .../settings`, and `POST .../restart` and `POST .../try-now`: the owner's switch for
one tool, for a whole direction of them, for the whole plugin, the folders behind a plugin's declared paths, Settings › Advanced's overrides, and the Room
card's Restart and Try now (`docs/specs/plugins.md`).

All are the owner's: the agent holds no bearer that opens them (`tests/api/test_the_agents_hop_writes_nothing.py` walks every mutating route). The direction
route only narrows (`off`, or `default`: every Off tool back on, at Ask) and has no word for Allow, which stays the single tool's, with its warning and its
second tap. The plugin's switch takes `{on}`: Off writes every tool `off`, keeps where each stood and stops the idle rooms; On puts them back (`app/switch.py`),
taking the owner's standing No back, so it asks for the password (rt-31). A write is one rename of the plugin's `settings.json`, live for the sentinel at its
next decision and for the broker at the next start. A folder newly named in `files` is judged by its spelling (`foldercheck.spelling`); whether it exists and
what the broker's mount rules say of it is `GET /folders/check` and the add route's (`plugins_slot`), and the broker judges every folder again at the start.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from fastapi import Body, HTTPException, Request

from core.api.v1._base import guarded
from core.api.v1.account import require_presence
from core.security import presenceacts
from core.api.v1 import plugins_pages
from core.api.v1.spaces import rearm_rules_of
from core.plugins.app import pages, postures, restart, switch, widening
from core.plugins.app.overrides import set_overrides
from core.plugins.domain import effects
from core.plugins.domain.settings import Posture
from core.plugins.domain.workload_spec import Direction

__all__ = ["put_plugin_direction", "put_plugin_settings", "put_plugin_switch", "put_plugin_tool", "refused", "restart_plugin", "try_plugin_now"]

_log = logging.getLogger(__name__)

_STATUS = {"invalid": 400, "missing": 404, "state": 409}


def refused(exc: postures.Refusal) -> HTTPException:
    return HTTPException(_STATUS[exc.kind], {"error": exc.code, "detail": str(exc)})


class _Proved:
    """The plugin's activity log, asking `prove` before it keeps a line: a write keeps its line before its rename, so a refusal here writes
    nothing (`postures.set_posture`)."""

    def __init__(self, inner: Any, prove: Callable[[], None]) -> None:
        self._inner, self._prove = inner, prove

    def record(self, plugin: str, says: str) -> None:
        self._prove()
        self._inner.record(plugin, says)

    def recent(self, plugin: str, limit: int) -> Any:
        return self._inner.recent(plugin, limit)


def _bad(error: str, detail: str) -> HTTPException:
    return HTTPException(400, {"error": error, "detail": detail})


@guarded.put("/plugins/{name}/tools/{tool}")
def put_plugin_tool(name: str, tool: str, request: Request, body: Any = Body(default=None)) -> dict:
    body = body if isinstance(body, dict) else {}
    try:
        posture = Posture(body["posture"]) if isinstance(body.get("posture"), str) else None
    except ValueError:
        posture = None
    if posture is None:
        raise _bad("bad_posture", "posture is allow, ask or off")
    confirm = body.get("confirm", False)
    if not isinstance(confirm, bool):
        raise _bad("bad_confirm", "confirm is true or false")
    wired = plugins_pages.collaborators(request.app.state.openassist_db)
    try:
        # AN ALLOW IS A STANDING PERMISSION: proved by the password from anything but the bearer, once it is about to be written, past its
        # warning (rt-31). The write keeps its activity line first, so that is where the proof is asked.
        # A TOOL AT OFF PUT BACK TO ASK is the owner's standing No taken back: asked for before anything is read further. Ask and Off
        # from Allow never ask.
        held = wired["store"].read(name)
        if posture is Posture.ASK and held is not None and dict(held.settings.tools).get(tool) is Posture.OFF:
            require_presence(request, high_stakes=True, act=presenceacts.tool_on(name, tool))
        changes = _Proved(wired["changes"], lambda: require_presence(request, high_stakes=True, act=presenceacts.tool_allow(name, tool))) \
            if posture is Posture.ALLOW else wired["changes"]
        done = postures.set_posture(wired["store"], lambda: plugins_pages.listed_of(wired), name, tool, posture, confirm=confirm,
                                    changes=changes)
    except postures.Refusal as exc:
        raise refused(exc) from None
    return {"posture": done.posture.value, **({"warning": {"reason": done.warning}} if done.warning else {})}


@guarded.put("/plugins/{name}/tools")
def put_plugin_direction(name: str, request: Request, body: Any = Body(default=None)) -> dict:
    body = body if isinstance(body, dict) else {}
    # A GROUP IS A DIRECTION, or (`does`) one of the four groups the plugin's page draws its tools in (`effects.DOES`: read, change, send, run).
    how: Direction | str | None = (body["does"] if body.get("does") in effects.DOES
                                   else next((d for d in Direction if d.value == body.get("direction")), None))
    if how is None:
        raise _bad("bad_direction", "direction is read, write or send; or does is read, change, send or run")
    if body.get("posture") not in postures.GROUP_POSTURES:
        raise _bad("bad_posture", "posture is off or default")
    # `default` PUTS THE TOOLS AT OFF BACK TO ASK: taking back the owner's standing No asks for the password (rt-31). Off never does.
    require_presence(request, high_stakes=body["posture"] == "default", act=presenceacts.tool_on(name))
    wired = plugins_pages.collaborators(request.app.state.openassist_db)
    try:
        moved = postures.set_group(wired["store"], wired["changes"], name, how, body["posture"])
    except postures.Refusal as exc:
        raise refused(exc) from None
    return {**({"direction": how.value} if isinstance(how, Direction) else {"does": how}), "tools": {tool: posture.value for tool, posture in moved.items()}}


def _rooms_stopped(name: str, rooms: Any) -> str:
    """The plugin's idle rooms stopped after a switch off, and what the owner is told if one could not be: the write stands whatever this finds, since
    the sentinel refuses every tool at its next decision. A stack with no broker named has no room to stop."""
    if not rooms.configured():
        return ""
    try:
        return restart.stop_idle(name, rooms).says()
    except (restart.Unavailable, OSError) as exc:
        _log.warning("plugin %s: its rooms were not stopped after the switch off (%s)", name, exc)
        return "Its tools are off. Its rooms could not be reached, so one that is running stops when it idles."


@guarded.put("/plugins/{name}/switch")
def put_plugin_switch(name: str, request: Request, body: Any = Body(default=None)) -> dict:
    body = body if isinstance(body, dict) else {}
    if not isinstance(body.get("on"), bool):
        raise _bad("bad_switch", "on is true or false")
    wired = plugins_pages.collaborators(request.app.state.openassist_db)
    try:
        if not body["on"]:
            moved = switch.switch_off(wired["store"], wired["changes"], name)
            return {"on": False, "tools": {tool: posture.value for tool, posture in moved.items()}, "says": _rooms_stopped(name, request.app.state.plugin_rooms)}
        # ON TAKES THE OWNER'S STANDING NO BACK, and may put an Allow back: it asks for the password when it would move anything (rt-31), before anything is written.
        # A plugin that is on already moves nothing and asks nothing. Off never asks.
        if switch.restored_by_on(wired["store"], name):
            require_presence(request, high_stakes=True, act=presenceacts.tool_on(name))
        back = switch.switch_on(wired["store"], wired["changes"], name)
    except postures.Refusal as exc:
        raise refused(exc) from None
    return {"on": True, "tools": {tool: posture.value for tool, posture in back.items()}, "says": ""}


def _installed(request: Request, name: str) -> Any:
    """The console's door to the broker, for a plugin that is installed: 404 for one that is not."""
    if plugins_pages.collaborators(request.app.state.openassist_db)["store"].read(name) is None:
        raise HTTPException(404, {"error": "no_such_plugin", "detail": "No connector by that name."})
    return request.app.state.plugin_rooms


@guarded.post("/plugins/{name}/restart")
def restart_plugin(name: str, request: Request) -> dict[str, object]:
    """Restart on the Room card: the plugin's idle rooms stopped through the broker's own stop (the next call starts a fresh one), a room with a call
    running left to finish. Neither a permission nor a rest: it never lifts one (`try_plugin_now`)."""
    rooms = _installed(request, name)
    if not rooms.configured():
        return {"stopped": 0, "busy": 0, "says": ""}
    try:
        done = restart.stop_idle(name, rooms)
    except (restart.Unavailable, OSError) as exc:
        raise HTTPException(503, {"error": "rooms_unreachable", "detail": f"The rooms broker could not be asked to stop its rooms: {exc}"}) from None
    return {"stopped": done.stopped, "busy": done.busy, "says": done.says()}


@guarded.post("/plugins/{name}/try-now")
def try_plugin_now(name: str, request: Request) -> dict[str, bool]:
    """Try now on a refusal that is a rest: the broker begins counting the plugin's failed starts again, so the next start is tried. The owner's alone:
    a route at the broker only the console's hop reaches (`core/rooms/domain/grants.py`)."""
    rooms = _installed(request, name)
    if not rooms.configured():
        return {"lifted": False}
    try:
        return {"lifted": rooms.try_now(name)}
    except (restart.Unavailable, OSError) as exc:
        raise HTTPException(503, {"error": "rooms_unreachable", "detail": f"The rooms broker could not be asked to try again: {exc}"}) from None


@guarded.put("/plugins/{name}/settings")
def put_plugin_settings(name: str, request: Request, body: Any = Body(default=None)) -> dict:
    overrides = isinstance(body, dict) and bool(body) and set(body) <= {"tier_override", "runtime"}
    if not (overrides or (isinstance(body, dict) and set(body) == {"files"})):
        raise _bad("bad_settings", "send {files: [{path, host_dir, mode?}]} or {tier_override?, runtime?}, one kind at a time")
    wired = plugins_pages.collaborators(request.app.state.openassist_db)
    try:
        # LOOSENING ASKS FOR THE PASSWORD (rt-31): any override (a tier or a runtime can move either way), and folders that add or widen.
        widens = not overrides and widening.files_widen(wired["store"], name, body["files"])
        require_presence(request, high_stakes=overrides or widens,
                         act=presenceacts.overrides(name, body) if overrides else _files_act(wired["store"], name, body["files"]))
        if overrides:
            now = set_overrides(wired["store"], wired["changes"], name, body)
            return {"tier_override": now.tier_override.value if now.tier_override else None, "runtime": now.runtime.value if now.runtime else None}
        plugin = postures.set_files(wired["store"], name, body["files"], changes=wired["changes"])
    except postures.Refusal as exc:
        raise refused(exc) from None
    if widens:
        rearm_rules_of(request.app.state.openassist_db, name)    # a folder given mends a watch that failed for want of it (`rearm_rules_of`)
    return {"files": pages.folders(plugin.spec, plugin)}


def _files_act(store, name: str, files: object) -> str | None:
    """The folders a files write adds or widens, each named with its access; the ones already held as they are are not. None when none."""
    given = widening.files_loosened(store, name, files)
    return presenceacts.folders(name, given) if given else None

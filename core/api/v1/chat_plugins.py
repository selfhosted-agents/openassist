"""`GET /api/v1/chat-plugins?space=<name>` and `PUT /api/v1/chat-plugins/{name}`: which plugins a chat sees, and the owner's switch that sets a plugin for
every chat.

The rule is `core.spaces.domain.reach`, read by `core.spaces.adapters.reach.read` exactly as a chat's run reads it (`core.agent.context.sources.attach_mcp`), so the
composer's line and a space's Plugins tab say what a chat in that space is offered. No `space` is a chat in no space. A plugin whose files are not whole is
offered in no chat and is in neither list. The switch is the owner's: the agent holds no bearer that opens it, and it is no permission (each call still meets
its tool's Allow, Ask or Off), so it asks for no password (`core.security.presence.ROUTES`).
"""

from __future__ import annotations

import contextlib
from typing import Any

from fastapi import Body, HTTPException, Request

from core.api.v1._base import _conn, _writable, guarded
from core.plugins.adapters import policystore
from core.plugins.domain import origin
from core.spaces.adapters.reach import SqliteEverywhere, read
from core.spaces.ports import StoreError
from core.types import plugin_title

__all__ = ["chat_plugins", "set_every_chat"]


def _unreadable(exc: StoreError) -> HTTPException:
    return HTTPException(503, {"error": "spaces_unreadable", "detail": str(exc)})


@guarded.get("/chat-plugins")
def chat_plugins(request: Request, space: str | None = None) -> dict[str, Any]:
    """`{space, title, here, away}`: `here` the plugins a chat in `space` sees, each with `own` (its space names it) and `every_chat` (every chat sees it:
    no space names it, or `set`, the owner set it so); `away` another space's plugins, each with the titles of its `spaces`."""
    try:
        with contextlib.closing(_conn(request)) as conn:
            reach = read(conn, space or None)
    except StoreError as exc:
        raise _unreadable(exc) from None
    store = policystore.files()
    here: list[dict[str, Any]] = []
    away: list[dict[str, Any]] = []
    for name in store.names():
        held = store.read(name)
        if held is None:
            continue
        source = origin.recorded(held.spec.origin, name).text
        row = {"name": name, "title": plugin_title(name)}
        if reach.here(source):
            here.append({**row, "own": reach.own(source), "every_chat": reach.every_chat(source), "set": source in reach.everywhere})
        else:
            away.append({**row, "spaces": list(reach.away(source))})
    return {"space": reach.space, "title": reach.title_of(reach.space) or None, "here": here, "away": away}


@guarded.put("/chat-plugins/{name}")
def set_every_chat(name: str, request: Request, body: object = Body(...)) -> dict[str, Any]:
    """`{"every_chat": true}` sets an installed plugin for every chat; `false` gives it back to its spaces' chats. Answers `{name, every_chat}`."""
    if not isinstance(body, dict) or set(body) != {"every_chat"} or not isinstance(body["every_chat"], bool):
        raise HTTPException(400, {"error": "bad_body", "detail": 'Send {"every_chat": true} or {"every_chat": false}.'})
    store = policystore.files()
    held = store.read(name) if name in store.names() else None
    if held is None:
        raise HTTPException(404, {"error": "no_such_plugin", "detail": "No connector by that name is installed and whole."})
    try:
        SqliteEverywhere(lambda: _writable(request)).mark(origin.recorded(held.spec.origin, name).text, body["every_chat"])
    except StoreError as exc:
        raise _unreadable(exc) from None
    return {"name": name, "every_chat": body["every_chat"]}

"""`/api/v1/channels`: the chat channels (Discord first) as Settings shows them, relayed to the channels service
(`core/channels/service.py`), which runs the platform's client with the token hostd lends it. And `pump_for`, the console's pump the lifespan starts.

| Route | Does |
|---|---|
| `GET /channels` | `unavailable` alone where no channels service is deployed (the host lane); else what is enrolled: the owner binding as ids, whether the bot is live and who it is, the drop counts; and `available`, each platform the service runs as its registry row draws it (title, card, manual, the enrol form's field descriptors). Never a token |
| `PUT /channels/{platform}` | enrols the bot's token, or with `pair` the account that sent the pairing code, **owner-present only** (`owner_present`) |
| `POST /channels/{platform}/check`, `.../pair` | connects with what is enrolled and answers who the bot is; a one-time code for the owner to send the bot, owner-present only, binding nothing by itself |
| `DELETE /channels/{platform}` | forgets the enrolment and obeys nobody at once; a reply still streaming to the chat finishes first (`Pump.forget`); withdrawing reach is never gated |

**THE ENROLMENT SAYS WHO THE OWNER IS:** whoever writes `owner_id` makes their own account the one the bot obeys. So the PUT takes a signed-in
browser session on this very page and nothing else: never the API bearer (the CLI, a script, a token made in Settings), and never anything
the agent can call. And the body must say the owner read the card (`understood`): every answer in a channel is sent to the platform.
The token is in the request and in the one call to the service, never in an answer, a log line or a file here (rt-69, `tests/api/test_channels_api.py`).
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from fastapi import Body, Depends, HTTPException, Request

from core.api.v1._base import cookie_proves_it, guarded, resolve_model, same_origin, supplied_token
from core.api.v1.account import presence_always
from core.api.v1.connect import _hostd
from core.channels.adapters.clock import SystemClock
from core.channels.adapters.door import ChatDoor
from core.channels.adapters.client import RemoteChannel, ServiceHost, deployed, fetch
from core.channels.adapters.threads import SqliteThreads
from core.channels.app.pump import Pump
from core.channels.registry import CHANNELS, available
from core.util import stack

__all__ = ["channel_check", "channel_enrol", "channel_forget", "channel_pair", "channels", "owner_present", "pump_for"]

#: A check waits for the platform's login and its gateway's READY (`discord_sdk.READY_S`), so it may take longer than a plain call.
CHECK_S = 75.0

_DOWN = ("the channels service is not answering, so the chat channels cannot be read or changed. "
         "Start the vault, then restart the channels service: docker compose restart channels")
NOT_DEPLOYED = "Chat channels run only in the compose deployment (docker compose up); this one has no channels service."

NOT_PRESENT = ("Enrolling a chat channel names who the bot obeys, so you do it in the browser, signed in, from this page. "
               "A bearer token cannot do it.")


def owner_present(request: Request) -> None:
    """A signed-in browser session on this very page, and no bearer: the owner at the screen, not a script and not the agent."""
    if supplied_token(request) or not cookie_proves_it(request) or not same_origin(request):
        raise HTTPException(403, {"error": "owner_not_present", "detail": NOT_PRESENT})


def _path(platform: str) -> str:
    if not platform.isascii() or not platform.isalnum() or len(platform) > 32:
        raise HTTPException(404, f"no chat channel is called {platform!r}")
    return f"/v1/channels/{platform}"


def _ask(path: str, **kw: Any) -> dict:
    if not deployed():
        raise HTTPException(409, {"error": "not_deployed", "hint": NOT_DEPLOYED})
    return _hostd(lambda: fetch(path, **kw), unreachable=stack.named(_DOWN))


@guarded.get("/channels")
def channels() -> dict:
    if not deployed():
        return {"platforms": [], "channels": [], "drops": {}, "available": [], "unavailable": NOT_DEPLOYED}
    held = _ask("/v1/channels")
    runs = set(held.get("platforms") or ())
    return {**held, "available": [available(row) for row in CHANNELS if row.platform in runs]}


def _pump(request: Request) -> Pump | None:
    """The console's pump, which the lifespan keeps on the app (`core/api/door.py`); None where there is none, as in a test that runs no lifespan."""
    return getattr(request.app.state, "channel_pump", None)


@guarded.put("/channels/{platform}", dependencies=[Depends(owner_present), Depends(presence_always)])
def channel_enrol(request: Request, platform: str, body: Any = Body(default=None)) -> dict:
    """The bot's token and the owner's ids, to the vault through the service. Answers that it is held, never the token; Check connects it."""
    if not isinstance(body, dict) or body.get("understood") is not True:
        raise HTTPException(400, {"error": "not_understood",
                                  "hint": "send understood: true once you have read that every answer in this channel is sent to the platform"})
    entry = {k: body[k] for k in ("token", "owner_id", "scope_id", "channel_ids", "dm", "pair") if k in body}
    held = _ask(_path(platform), method="PUT", body=entry)
    if (pump := _pump(request)) is not None:
        pump.restored(platform)
    return held


@guarded.post("/channels/{platform}/check")
def channel_check(platform: str) -> dict:
    return _ask(f"{_path(platform)}/check", method="POST", timeout=CHECK_S)


@guarded.post("/channels/{platform}/pair", dependencies=[Depends(owner_present)])
def channel_pair(platform: str) -> dict:
    return _ask(f"{_path(platform)}/pair", method="POST")


@guarded.delete("/channels/{platform}")
async def channel_forget(request: Request, platform: str) -> dict:
    """Obeys nobody from now. A reply still streaming to the chat finishes first: the service keeps the client for it, up to its own limit."""
    path = _path(platform)

    async def remove(draining: bool) -> dict:
        return await asyncio.to_thread(_ask, f"{path}?drain=true" if draining else path, method="DELETE")

    pump = _pump(request)
    return await (pump.forget(platform, remove) if pump is not None else remove(False))


def pump_for(db_path: Path | str) -> Pump | None:
    """The console's pump: the service's events into this console's chat door and database, each answer streamed back through it. None with no
    channels service deployed."""
    if not deployed():
        return None
    host = ServiceHost()
    return Pump(host, ChatDoor(db_path, resolve_model), SqliteThreads(db_path), SystemClock(), lambda enrolled: RemoteChannel(host, enrolled))

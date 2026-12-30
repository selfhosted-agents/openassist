"""`POST /api/v1/plugins/{name}/folders {host_dir, mode?}` and `DELETE /api/v1/plugins/{name}/folders?path=`: the owner adds one folder to the
plugin's folder slot (`core.plugins.domain.slots`), and takes one back.

Both are the owner's writes, behind the bearer like `PUT /plugins/{name}/settings`, which is the one writer of a plugin's folders: these are the same
rules and the same rename (`postures.add_folder`, `remove_folder`), asked for one folder at a time, so there is no second path that skips the
ceiling, the tier's read-only rule or the slot's cap. The folder's name in the room is the console's to work out from `host_dir` and is answered
with the plugin's folders as its page lists them; whether the broker will mount the folder is the broker's, at the next start. A plugin whose accepted
spec declares no slot is a 409 that says to update it, a full slot a 409 that says so, a folder already added a 409, a path that is not one of the
slot's folders a 404.

A folder is asked of the rooms broker before it is saved, as the folder picker lists it (`core/plugins/app/foldercheck.py`): one that is not there, or that its mount rules
refuse, is a 400 in the broker's own code (`not_found` for a missing one) and its sentence, and nothing is saved. The spelling rules (a full path, not the disk, not a place the
system keeps, not a whole home) are `postures`' and answer `bad_files` with a plain sentence. A broker that cannot be asked does not stop the save: the start judges every folder again.
"""

from __future__ import annotations

from typing import Any

from fastapi import Body, HTTPException, Query, Request

from core.api.v1 import plugins_pages
from core.api.v1._base import guarded
from core.api.v1.account import require_presence
from core.security import presenceacts
from core.api.v1.plugins_settings import refused
from core.api.v1.spaces import rearm_rules_of
from core.plugins.adapters.folders import BrokerFolders
from core.plugins.app import foldercheck, pages, postures
from core.plugins.domain.workload_spec import FsMode

__all__ = ["add_plugin_folder", "take_back_plugin_folder"]


@guarded.post("/plugins/{name}/folders")
def add_plugin_folder(name: str, request: Request, body: Any = Body(default=None)) -> dict:
    if not isinstance(body, dict) or "host_dir" not in body or not set(body) <= {"host_dir", "mode"}:
        raise HTTPException(400, {"error": "bad_folder", "detail": "send {host_dir, mode?}: the full path of a folder on this machine, and ro or rw"})
    # THE MODE IS CHECKED FIRST (rt-31): one that is not `ro` or `rw` is refused here, so the sheet never names it as read-only access.
    try:
        mode = None if body.get("mode") is None else FsMode(body["mode"]) if isinstance(body["mode"], str) else FsMode("")
    except ValueError:
        raise HTTPException(400, {"error": "bad_mode", "detail": "mode is one of ro, rw, or null for none."}) from None
    wired = plugins_pages.collaborators(request.app.state.openassist_db)
    plain, bad = foldercheck.spelling(body["host_dir"])
    if bad is not None:
        raise HTTPException(400, {"error": "bad_files", "detail": bad.says})
    # THE BROKER IS ASKED ONLY ABOUT A PATH THAT PASSES THE SPELLING, and a verdict that did not look (a broker that could not be asked) is no refusal.
    said = foldercheck.check(plain, BrokerFolders().list)
    if not said.ok:
        raise HTTPException(400, {"error": said.code, "detail": said.says})
    # THE PASSWORD IS ASKED AFTER THE CHECKS (rt-31): a folder that is not there, or one the mount rules refuse, says so before the owner types
    # it; that answer is what the folder picker already lists to a cookie, so it tells a cookie holder nothing new.
    require_presence(request, high_stakes=True, act=presenceacts.folder(name, plain,
                                                                       writes=None if mode is None else mode is FsMode.RW))
    try:
        plugin = postures.add_folder(wired["store"], name, body["host_dir"], body.get("mode"), changes=wired["changes"])
    except postures.Refusal as exc:
        raise refused(exc) from None
    # A FOLDER GIVEN MENDS A WATCH THAT FAILED FOR WANT OF IT: the plugin's failing rules are read at the next pass, not after their backoff.
    rearm_rules_of(request.app.state.openassist_db, name)
    return {"files": pages.folders(plugin.spec, plugin)}


@guarded.delete("/plugins/{name}/folders")
def take_back_plugin_folder(name: str, request: Request, path: str = Query(..., max_length=4096)) -> dict:
    wired = plugins_pages.collaborators(request.app.state.openassist_db)
    try:
        plugin = postures.remove_folder(wired["store"], name, path, changes=wired["changes"])
    except postures.Refusal as exc:
        raise refused(exc) from None
    return {"files": pages.folders(plugin.spec, plugin)}

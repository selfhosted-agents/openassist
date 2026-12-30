"""What the owner changed on any plugin, for Activity: `GET /plugin-changes`.

A plugin's page reads its own lines (`PluginChanges.recent`); Activity draws every plugin's beside the calls they changed, so this is the same
table (`plugin_changes`, migration 120) read newest first in pages. It keeps no second copy: the table is the owner's history and outlives the plugin.
"""

from __future__ import annotations

import contextlib
import re

from fastapi import HTTPException, Query, Request

from core.api.v1._base import _conn, router
from core.views import reads
from core.workload.spec import NAME

_NAME = re.compile(NAME)

#: The most lines a page holds.
PAGE_MAX = 200


@router.get("/plugin-changes")
def plugin_changes(request: Request, plugin: str | None = Query(None, max_length=64), since: int = Query(0, ge=0), cursor: int = Query(0, ge=0),
                   limit: int = Query(50, ge=1, le=PAGE_MAX)) -> dict:
    """`{items: [{id, plugin, at, says}], next}`, newest first. `plugin` keeps one plugin's lines, `since` (epoch ms) the lines from that moment on, `cursor` is the `next`
    of the page before, and `next` is null on the last page."""
    if plugin is not None and not _NAME.fullmatch(plugin):
        raise HTTPException(400, {"error": "bad_plugin", "detail": "plugin must be a connector's name"})
    with contextlib.closing(_conn(request)) as conn:
        rows = reads.plugin_change_rows(conn, plugin=plugin, since=since, cursor=cursor, limit=limit + 1)
    more = len(rows) > limit
    page = [{"id": int(r[0]), "plugin": str(r[1]), "at": int(r[2]), "says": str(r[3])} for r in rows[:limit]]
    return {"items": page, "next": page[-1]["id"] if more else None}

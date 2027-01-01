"""What the page shows of the index: the folders and how far each is, the kinds of file, what is never indexed, what changed since the first listing, and what needs the owner.

Every figure is read from the index at the moment of asking, and a folder the plugin was given that the index has not listed yet is `waiting`, never absent or zero. A tool that
is not a read at Allow, a listing that failed and a file that could not be read are each said in a sentence: an index that cannot do its work does not look done.
Each item of `attention` carries one `cause` (`tool_off`, `not_listed`, `too_large`, `unreadable`), so the page can group the files one failure skipped.
"""

from __future__ import annotations

import re
from typing import Any

from core.fileindex.domain.exclude import DEFAULTS, MAX_OWN
from core.fileindex.domain.model import LIST_TOOL, READ_TOOL, Kind
from core.fileindex.ports import Files, Folders, Index

__all__ = ["KINDS", "RECENT", "TOO_LARGE", "view"]

RECENT = 8
#: How a kind is told on the page, and in what order.
KINDS: tuple[tuple[str, str], ...] = ((Kind.PDF.value, "PDF"), (Kind.MARKDOWN.value, "Markdown"), (Kind.TEXT.value, "Text"), (Kind.IMAGE.value, "Images"),
                                      (Kind.OFFICE.value, "Office"), (Kind.OTHER.value, "Other"))


TOO_LARGE = "This file was too large to read."
#: The broker's words for an answer over the bridge's cap (`core/rooms/app/bridgewords.py`), now and as files skipped before it said them plainly keep them.
_FLOOD = re.compile(r"answer was too large to read|sent more than it may")


def _file(host: str, rel: str, says: str) -> dict[str, str]:
    big = bool(_FLOOD.search(says))
    return {"kind": "file", "title": f"{host}/{rel}", "says": TOO_LARGE if big else says or "It could not be read.", "cause": "too_large" if big else "unreadable"}


def _percent(done: int, files: int) -> int | None:
    return None if not files else (100 if done >= files else done * 100 // files)


def view(plugin: str, folders: Folders, files: Files, index: Index) -> dict[str, Any]:
    """The index of `plugin` as the page reads it. `StoreError` when the folders or the index cannot be read."""
    given = folders.given(plugin)
    index.sync(plugin, given)
    kept = {row.folder.key: row for row in index.folders(plugin)}
    tools = {"list": files.standing(LIST_TOOL), "read": files.standing(READ_TOOL)}
    rows: list[dict[str, Any]] = []
    for folder in given:
        row = kept.get(folder.key)
        n, done = (row.files, row.done) if row else (0, 0)
        listed = row is not None and row.tree_ms is not None and not row.says
        state = ("blocked" if tools["list"] else "failed" if row is not None and row.says else "waiting" if not listed
                 else "indexed" if done >= n and not tools["read"] else "indexing")
        rows.append({"path": folder.host_dir, "mode": folder.mode, "files": n, "done": done, "percent": _percent(done, n) if listed else None,
                     "state": state, "says": (tools["list"] or (row.says if row else "")) if state in ("blocked", "failed") else ""})
    total, done_all = sum(r["files"] for r in rows), sum(r["done"] for r in rows)
    counts = index.counts(plugin)
    attention: list[dict[str, str]] = []
    for tool, says in tools.items():
        if says:
            attention.append({"kind": "tool", "title": f"Files cannot {'list' if tool == 'list' else 'read'} your folders", "says": says, "cause": "tool_off"})
    attention += [{"kind": "folder", "title": r["path"], "says": r["says"], "cause": "not_listed"} for r in rows if r["state"] == "failed"]
    attention += [_file(host, rel, says) for host, rel, says in counts.skipped]
    mine = index.own_patterns()
    return {
        "plugin": plugin, "folders": rows, "files": total, "done": done_all,
        "percent": _percent(done_all, total) if rows and all(r["percent"] is not None for r in rows) else None,
        "indexing": any(r["state"] in ("waiting", "indexing") for r in rows) and not any(tools.values()),
        "types": [{"kind": kind, "label": label, "count": counts.by_kind[kind]} for kind, label in KINDS if counts.by_kind.get(kind)],
        "never": {"shipped": list(DEFAULTS), "own": mine, "max": MAX_OWN},
        "recent": [{"path": f"{r.folder}/{r.rel}", "what": r.what, "at": r.at_ms} for r in index.recent(plugin, RECENT)],
        "attention": attention,
    }

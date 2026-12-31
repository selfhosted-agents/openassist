"""A plugin tool that failed on a credential or a folder, said by the platform, not narrated by the model.

The loop files the failure under a reason (`CREDENTIAL_MISSING`, `CREDENTIAL_REFUSED`, `FOLDER_MISSING`,
`FOLDER_NOT_ALLOWED`, in `core.runs.record.TOOL_FAILURES`), hands the model one fixed sentence
(`for_the_model`), and the console draws a notice from the reason (`notice_of`;
`frontend/src/contract/wire.ts`, `Notice`): `kind`, `code`, `plugin`, `tool`, `what` and a `fix` linking to
the exact place. A read-only folder (`FOLDER_READ_ONLY`) may offer "Allow changes in <host_dir>", performed
only on the owner's click behind the password (rt-31); after outside text, with `OUTSIDE_WARNING`. SECURITY: a
notice is built from the reason, the tool's wire name and the server's folder record, never the plugin's text.
Causes come from `core.spaces.domain.failure.why` and the folder patterns here; a built-in tool's failure is
the loop's own.
"""

from __future__ import annotations

import json
import posixpath
import re
import sqlite3
from urllib.parse import quote
from collections.abc import Callable, Collection, Mapping
from typing import Any

from core.rooms.domain.ticket import plugin_of
from core.settings import tz as tz_mod
from core.spaces.domain.failure import REFUSED, SIGNED_OUT, why
from core.types import now_ms

__all__ = ["CREDENTIAL_MISSING", "CREDENTIAL_REFUSED", "FOLDER_ELSEWHERE", "FOLDER_MISSING", "FOLDER_NOT_ALLOWED", "FOLDER_NOT_GIVEN", "FOLDER_READ_ONLY", "FOLDER_READ_ONLY_OUTSIDE", "OUTSIDE_WARNING", "OWNER_NOTICE", "REASONS",
           "classify", "tell_owner", "bare_hint", "elsewhere_hint", "for_the_model", "granted_at", "hint_for", "notice_of"]

CREDENTIAL_MISSING, CREDENTIAL_REFUSED = "credential_missing", "credential_refused"
FOLDER_MISSING, FOLDER_NOT_ALLOWED = "folder_missing", "folder_not_allowed"
#: A write refused because its folder is read-only; `_OUTSIDE` after outside text, so the trace keeps the
#: taint and the button carries `OUTSIDE_WARNING`.
FOLDER_READ_ONLY, FOLDER_READ_ONLY_OUTSIDE = "folder_read_only", "folder_read_only_outside"

#: What a read-only folder's notice says beside its button when the run had read outside text first. The server's words, fixed: never the model's.
OUTSIDE_WARNING = ("This chat had read text from outside (a web page, a command's output, or a note saved from one) before it tried this. "
                   "Allow only if you asked for this change.")
#: A write the gate refused before any card because the path it names is in no folder the plugin was given (`core.tools.folders.outside_every`).
FOLDER_NOT_GIVEN = "folder_not_given"
REASONS = (CREDENTIAL_MISSING, CREDENTIAL_REFUSED, FOLDER_MISSING, FOLDER_NOT_ALLOWED, FOLDER_READ_ONLY, FOLDER_READ_ONLY_OUTSIDE, FOLDER_NOT_GIVEN)

#: What the filesystem and the common file servers say when a path is outside what they were given, before they say it is missing.
_NOT_ALLOWED = re.compile(r"outside (?:of )?(?:the )?allowed (?:directories|paths|folders)|not within the allowed (?:directories|paths|folders)|"
                          r"access denied.{0,40}outside|not in (?:one of )?the allowed (?:directories|paths|folders)", re.IGNORECASE)
_MISSING = re.compile(r"\bENOENT\b|no such file or directory|(?:directory|folder|path|file) (?:does not exist|doesn't exist|not found|is missing|was not found)|"
                      r"cannot find the (?:path|file|directory)", re.IGNORECASE)


#: The path a server names as the one it did not find: quoted (`open '/mnt/notes/a.md'`) or bare (`Directory does not exist: /mnt/notes`).
_PATH = re.compile(r"""['"`](/[^'"`]+)['"`]|(?<![\w.])(/[\w.@+~-]+(?:/[\w.@+~-]+)*)""")

#: What the model is told after the plugin's own words when a path was not found and no notice is drawn: that is a file or a folder under a folder the owner gave, which the model can look for.
NOT_FOUND = ("That path was not found. List the folder it should be in and try the nearest name; "
             "if you read a different file than the one asked for, say so plainly.")


def _missing_root(text: str, roots: Collection[str]) -> bool:
    """Whether the path the failure names is one of the plugin's granted `roots`: the folder itself is gone, not a file or a folder inside it."""
    found = _PATH.search(text)
    named = next((g for g in found.groups() if g), "") if found else ""
    return bool(named) and posixpath.normpath(named) in {posixpath.normpath(root) for root in roots}


#: A path refused as outside the folders that names a given folder by its own name (`/Downloads` for
#: `/mnt/downloads`), or that has no folder in front of it (`todo.txt`, `bare_hint`): the model's spelling. No notice is drawn (not in
#: `REASONS`); the model is told the path.
FOLDER_ELSEWHERE = "folder_elsewhere"


def granted_at(tool: str, text: str, roots: Callable[[], Collection[str]] = lambda: ()) -> str:
    """The plugin's folder in its room (`roots()`) that the path a not-allowed failure names stands for by its own name, compared without regard to case:
    `/mnt/downloads` for "/Downloads not in /mnt". "" for any other failure, a path that names no folder given, or a tool that is not a plugin's."""
    if plugin_of(tool) is None or not _NOT_ALLOWED.search(text):
        return ""
    found = _PATH.search(text)
    named = next((g for g in found.groups() if g), "") if found else ""
    parts = [p.lower() for p in posixpath.normpath(named).split("/") if p and p != "~"] if named else []
    if not parts:
        return ""
    by_name: dict[str, str] = {}
    for root in roots():
        by_name.setdefault(posixpath.basename(posixpath.normpath(root)).lower(), posixpath.normpath(root))
    return next((by_name[part] for part in (parts[0], parts[-1]) if part in by_name), "")


def elsewhere_hint(root: str) -> str:
    """What the model is told after the plugin's words when the folder it named is given at `root` (`granted_at`). The platform's words."""
    return (f"That folder is given to this connector at {root}. Call again with a path under {root}; "
            "do not ask the user to add the folder.")


#: Most of a connector's folders a hint names, so a long list does not fill the model's context.
HINT_ROOTS = 4


def bare_hint(roots: Collection[str]) -> str:
    """What the model is told after the plugin's words when the path it wrote had no folder in front (`core.tools.folders.only_bare`) and the room refused it as outside the
    folders: the folders in the room it may use (`roots`). The platform's words; the owner is shown no notice, as a path under a folder was never theirs to fix."""
    given = sorted(dict.fromkeys(posixpath.normpath(root) for root in roots))
    where = ", ".join(given[:HINT_ROOTS]) + (f" and {len(given) - HINT_ROOTS} more" if len(given) > HINT_ROOTS else "")
    return (f"That name has no folder in front of it, so it points outside the folders given to this connector. Call again with a full path under {where}; "
            "do not ask the user to add a folder.")


def classify(tool: str, text: str, roots: Callable[[], Collection[str]] = lambda: ()) -> str | None:
    """The reason a plugin tool's failure names, one of `REASONS`, or None (neither a credential nor a folder,
    or not a plugin's tool).

    A missing path is a missing folder only when it is one the owner gave the plugin (`roots()`, asked only
    then); otherwise it is the plugin's own error (`hint_for`), so a misspelt file is not a lost folder."""
    if plugin_of(tool) is None:
        return None
    if _NOT_ALLOWED.search(text):
        return None if granted_at(tool, text, roots) else FOLDER_NOT_ALLOWED
    cause = why(text)
    if cause == SIGNED_OUT:
        return CREDENTIAL_MISSING
    if cause == REFUSED:
        return CREDENTIAL_REFUSED
    if _MISSING.search(text) and _missing_root(text, roots()):
        return FOLDER_MISSING
    return None


#: A browser ref the page no longer has (Playwright's "Ref e55 not found"): the page changed since the snapshot the model read it from.
_STALE_REF, STALE_REF = re.compile(r"\bRef \S+ not found\b"), "That ref is from an older page: call browser_snapshot and use a ref from its answer."


def hint_for(tool: str, text: str) -> str:
    """`STALE_REF` or `NOT_FOUND` for a plugin tool's failure that names a ref the page lost or a missing path, else "". The platform's words, set after
    the plugin's own and outside its data."""
    if plugin_of(tool) is None:
        return ""
    if plugin_of(tool) == "browser" and _STALE_REF.search(text):
        return STALE_REF
    return NOT_FOUND if _MISSING.search(text) else ""


#: A refused key or sign-in is fixed in the vault, on the plugin key's row: the same word and place as the
#: chat's tool row and the Plugins pages (`frontend/src/kernel/lib/keyRefused.ts`), so the chat never offers
#: two.
_FOLDERS, _ADD_FOLDER = "/plugins/{plugin}#plugin-files", "/plugins/{plugin}?pick=folder#plugin-files"
_WORDS = {
    CREDENTIAL_MISSING: ("credential", "{plugin} is not signed in, so this could not run.", "Sign in", "/plugins/{plugin}#plugin-sign-in"),
    CREDENTIAL_REFUSED: ("credential", "{plugin} rejected its key or sign-in: it may have expired or been taken back, so this could not run.", "Replace",
                         "/vault?replace={plugin}"),
    FOLDER_MISSING: ("folder", "A folder {plugin} was asked to read is not there, so this could not run.", "Choose a folder", _ADD_FOLDER),
    FOLDER_NOT_ALLOWED: ("folder", "{plugin} may not read that folder: it is outside the folders you gave it, so this could not run.", "Choose folders",
                         _ADD_FOLDER),
}


def notice_of(tool: str, reason: str | None, folder: Mapping[str, Any] | str | None = None) -> dict | None:
    """The notice for a plugin tool's failure `reason`, or None when it is not in `REASONS` or not a plugin's.

    A read-only folder's reason takes `folder` (`core.tools.folders.refused_folder`): a mapping with `path`
    names it, one with only `tool` guesses none, `WIDENED` says nothing. SECURITY: `what` is the server's
    words only; what was tried rides apart as `tried` (`{tool, file?}`), drawn escaped, since the arguments
    may be a page's words. `folder` is set only when `offer` is true, and on `FOLDER_READ_ONLY_OUTSIDE` comes
    with `warning`."""
    plugin = plugin_of(tool)
    if plugin is None:
        return None
    if reason in (FOLDER_READ_ONLY, FOLDER_READ_ONLY_OUTSIDE):
        if isinstance(folder, str):
            return None
        named = bool(folder) and "path" in folder
        offer = named and bool(folder.get("offer"))
        what = (f"{folder['host_dir']} is read-only for {plugin}, so nothing was written; it stays read-only until you change it." if named else
                f"A folder is read-only for {plugin}, so nothing was written; it stays read-only until you change it.")
        tried = {"tool": str(folder["tool"]), **({"file": str(folder["file"])} if folder.get("file") else {})} if folder and folder.get("tool") else None
        return {"kind": "folder", "code": reason, "plugin": plugin, "tool": tool.split("__", 2)[2], "what": what,
                "fix": {"label": f"Allow changes in {folder['host_dir']}" if offer else "Open folders", "href": _FOLDERS.format(plugin=quote(plugin, safe=""))},
                **({"tried": tried} if tried else {}),
                **({"folder": {"path": str(folder["path"]), "host_dir": str(folder["host_dir"])}} if offer else {}),
                **({"warning": OUTSIDE_WARNING} if offer and reason == FOLDER_READ_ONLY_OUTSIDE else {})}
    if reason == FOLDER_NOT_GIVEN:
        tried = {"tool": str(folder["tool"]), **({"file": str(folder["file"])} if folder.get("file") else {})} if isinstance(folder, Mapping) and folder.get("tool") else None
        return {"kind": "folder", "code": reason, "plugin": plugin, "tool": tool.split("__", 2)[2],
                "what": f"That folder is not one {plugin} was given, so nothing was written and no approval was asked.",
                "fix": {"label": "Add a folder", "href": _ADD_FOLDER.format(plugin=quote(plugin, safe=""))}, **({"tried": tried} if tried else {})}
    if reason not in _WORDS:
        return None
    kind, what, label, href = _WORDS[reason]
    return {"kind": kind, "code": reason, "plugin": plugin, "tool": tool.split("__", 2)[2],
            "what": what.format(plugin=plugin), "fix": {"label": label, "href": href.format(plugin=quote(plugin, safe=""))}}


def for_the_model(notice: dict) -> str:
    """The one sentence the model is handed in place of the plugin's words. It says what happened and that the owner has been shown the way out, and asks the model not to explain it."""
    return (f"{notice['what']} The user has already been shown what to do about it. Do not explain this error or guess at its cause; "
            "carry on with anything that does not need it, or say plainly that you are waiting on them.")


#: The `operations.kind` of a notice told to the owner (`tell_owner`); the row's `phase` holds the key it is deduped on.
OWNER_NOTICE = "notice"


def tell_owner(conn: sqlite3.Connection, key: str, title: str, said: str, *, where: str | None = None, act: str | None = None,
               since_ms: int | None = None) -> bool:
    """Tell the owner, once per `key` per day on their clock (or since `since_ms`), that something went wrong or can be done: an `operations`
    row the bell draws with `said`, a link to `where` and Dismiss, and `act` as the link's label when it offers a step rather than reports
    a failure (`core.views.surfaces.activity.operations._failed`). In the caller's transaction if open, else committed. True when told now;
    never raises."""
    day = int(tz_mod.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000)
    try:
        if conn.execute("SELECT 1 FROM operations WHERE kind = ? AND phase = ? AND started_ms >= ?",
                        (OWNER_NOTICE, key, day if since_ms is None else since_ms)).fetchone():
            return False
        at, mine = now_ms(), not conn.in_transaction
        conn.execute("INSERT INTO operations (kind, label, started_ms, ended_ms, status, phase, updated_ms, detail) VALUES (?, ?, ?, ?, 'failed', ?, ?, ?)",
                     (OWNER_NOTICE, title, at, at, key, at, json.dumps({"detail": said, "where": where} | ({"act": act} if act else {}))))
        if mine:
            conn.commit()
        return True
    except sqlite3.Error:
        return False

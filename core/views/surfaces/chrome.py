"""What the first byte of HTML is stamped with: the owner's saved look and the assistant's name and mark.

ONE READ for both served pages (the app shell and the sign-in form), so the two cannot
drift. A failed read is the default look, never the page.

THE THEME IS NOT HERE. Light, dark or the system's is each browser's own (`localStorage`, key `THEME_KEY`, read by the one line `THEME_SCRIPT` that both pages carry
before their first paint), because a phone that follows a dark OS must not be turned light by a tap on a laptop. The server keeps no theme and stamps none.
"""

from __future__ import annotations

import json
from typing import NamedTuple

from core.settings import store as settings_mod

#: The closed set of every look pref, written by `PUT /ui/layout` and stamped by `stamp`.
CHROME: dict[str, tuple[str, ...]] = {
    "density": ("comfortable", "compact"),
    "motion": ("normal", "reduced"),
}


#: The browser's own theme: `light` or `dark`; absent follows the system. Kept in the browser and never sent to the server.
THEME_KEY = "oa.theme"
#: The line both pages carry in their head, before the stylesheet: the browser's saved theme on `<html>` before first paint, so there is no flash and no round trip.
#: The body is its own constant because the console's Content-Security-Policy allows this inline script by its hash (`core/views/surfaces/ui.SCRIPT_HASHES`).
THEME_JS = ('try{var t=localStorage.getItem("' + THEME_KEY + '");'
            'if(t==="light"||t==="dark"){document.documentElement.setAttribute("data-theme",t);'
            'var c=t==="dark"?"#0C0C0E":"#F5F5F7",m=document.querySelectorAll("meta[name=theme-color]");'
            'for(var i=0;i<m.length;i++)m[i].content=c}}catch(e){}')
THEME_SCRIPT = "<script>" + THEME_JS + "</script>"


class Chrome(NamedTuple):
    density: str | None = None
    motion: str | None = None
    name: str = "Assistant"
    avatar: str = "mark"


def read(conn) -> Chrome:
    """The saved chrome off an open connection; the defaults where a read fails."""
    try:
        marks = ",".join("?" * len(CHROME))
        rows = conn.execute(f"SELECT key, json FROM ui_prefs WHERE key IN ({marks})",
                            tuple(CHROME)).fetchall()
        found = {row["key"]: json.loads(row["json"]) for row in rows}
        look = {key: found[key] if found.get(key) in CHROME[key] else None for key in CHROME}
    except Exception:                                            # noqa: BLE001
        look = dict.fromkeys(CHROME)
    try:
        name, avatar = (str(settings_mod.get(conn, key))
                        for key in ("assistant.name", "assistant.avatar"))
    except Exception:                                            # noqa: BLE001
        name, avatar = "Assistant", "mark"
    return Chrome(**look, name=name, avatar=avatar)


def stamp(chrome: Chrome) -> str:
    """The `<html>` attributes both pages carry. Each is a CSS selector, so only the closed
    set is written; absent means the default (comfortable, normal)."""
    out = ""
    for key, default in (("density", "comfortable"), ("motion", "normal")):
        value = getattr(chrome, key)
        if value in CHROME[key] and value != default:
            out += f' data-{key}="{value}"'
    return out

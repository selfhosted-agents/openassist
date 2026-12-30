"""Another space's plugin called from a chat that does not see it: the call waits for the owner's tap, and the card names the space.

Another space's plugin is held out of a chat's list and only found through `tool_search`. A call to one is
held here, ahead of the mode's card and the sentinel, with Allow once and Deny (and on a read, "Allow
{Plugin} reads in this chat"). A yes lets the rest of the turn read that plugin; a change or send asks
every time. With nobody to ask, it is refused. A chat in no space reads any space's plugin without a card,
since it crosses nothing; its changes still ask. The hold is this process's; the sentinel knows no spaces.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from core.inference.toolsummary import summarise
from core.rooms.domain.ticket import plugin_of
from core.security import modehold
from core.sessions import clean as clean_mod
from core.types import plugin_title
from core.util import fingerprint as fingerprint_mod

__all__ = ["REFUSED_RULE", "RULE", "Held", "Refused", "hold_for"]

#: The card's rule: the console's own word, filed before the sentinel sees the call, like a mode's (`core.agent.loop.mode.OWN_RULES`).
RULE = "SPACE:elsewhere"
#: The rule of the refusal when nobody can be asked.
REFUSED_RULE = "space-elsewhere"


class Held:
    """The call waits for the owner's tap on the card this filed."""

    needs_approval = True
    allowed = False

    def __init__(self, reason: str) -> None:
        self.rule, self.reason = RULE, reason


class Refused:
    """Nobody is there to tap: the call did not run."""

    needs_approval = False
    allowed = False
    rule = REFUSED_RULE

    def __init__(self, reason: str) -> None:
        self.reason = reason


def _whose(plugin: str, spaces: tuple[str, ...], here: str) -> str:
    where = f"in {here}" if here else "in no space"
    return f"{plugin_title(plugin)} is a connector of your {' and '.join(spaces)} space{'s' if len(spaces) > 1 else ''}, and this chat is {where}."


def _granted(conn: sqlite3.Connection, trace_id: str, plugin: str) -> bool:
    """Whether the owner already allowed this plugin's reads in this turn, or in this chat since its last Start clean (`scope = 'chat'`).

    Asked only for a read; a change or send asks each time."""
    rows = conn.execute("SELECT tool FROM approvals WHERE trace_id = ? AND rule = ? AND decision = 'approved'", (trace_id, RULE)).fetchall()
    if any(plugin_of(str(row[0] or "")) == plugin for row in rows):
        return True
    chat = conn.execute("SELECT conversation_id FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
    if chat is None or not chat[0]:
        return False
    clean = conn.execute("SELECT MAX(COALESCE(decided_at, requested_at)) FROM approvals WHERE trace_id = ? AND rule = ?",
                         (f"session:{chat[0]}", clean_mod.RULE)).fetchone()[0] or 0
    rows = conn.execute("SELECT a.tool FROM approvals a JOIN runs r ON r.trace_id = a.trace_id WHERE r.conversation_id = ? AND a.rule = ? "
                        "AND a.decision = 'approved' AND a.scope = 'chat' AND a.decided_at > ?", (chat[0], RULE, clean)).fetchall()
    return any(plugin_of(str(row[0] or "")) == plugin for row in rows)


def hold_for(conn: sqlite3.Connection | None, call: Any, *, rooms: Any, trace_id: str, ns: str, cwd: str, unattended: bool = False,
             file: bool = True) -> Held | Refused | None:
    """The hold on a call to another space's plugin (filing its card when `file`); None otherwise or for an allowed read."""
    away = getattr(rooms, "away_of", None)
    spaces: tuple[str, ...] = away(call.name) if away is not None else ()
    if not spaces:
        return None
    plugin = plugin_of(call.name) or call.name
    reach = getattr(rooms, "reach", None)
    # A READ is what one yes covers for the rest of the turn (the spec seals it one, `Attached.reads`); a change or a send asks each time.
    read = call.name in getattr(rooms, "reads", ())
    if read and reach is not None and reach.space is None:
        return None                                   # a chat in no space crosses no line the owner drew between spaces by reading
    said = _whose(plugin, spaces, reach.title_of(reach.space) if reach is not None else "")
    if conn is None or unattended:
        return Refused(f"{said} A chat asks before it uses another space's connector, and nobody is here to ask, so it did not run.")
    try:
        if read and _granted(conn, trace_id, plugin):
            return None
    except sqlite3.Error:
        pass                                          # unknown: ask
    held = Held(f"{said} {'A yes lets this turn read it; a change or a send asks again.' if read else 'A yes is for this one call.'}")
    if file:
        arguments = call.arguments or {}
        modehold.file_mode_hold(conn, rule=RULE, reason=held.reason, trace_id=trace_id, span_id=call.id, ns=ns, tool=call.name,
                                input_digest=summarise(call.name, arguments),
                                input_sha256=fingerprint_mod.input_sha256(call.name, arguments, ns, cwd), cwd=cwd)
    return held

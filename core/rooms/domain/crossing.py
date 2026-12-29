"""What a room's smokescreen says it did, read into the broker's egress rows.

Smokescreen (pinned) writes logrus JSON lines to its own stderr, which no room can write. `CANONICAL-PROXY-DECISION`
and `CANONICAL-PROXY-CN-CLOSE` are crossings; all else is talk (`tests/fixtures/smokescreen/v1.0.1.stderr.jsonl`).
Values come from the room's request, so each is bounded; the `trace_id` header is never read, a call owns the
connections opened in its window. Smokescreen copies headers unbounded, so see `LONG_LINE`.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any

__all__ = ["Call", "Close", "Crossing", "Crossings", "Decision", "HOST_MAX", "LINE_MAX", "LONG_LINE", "Skipped", "Watched", "begins_the_log", "outlived", "read"]

DECISION, CLOSE = "CANONICAL-PROXY-DECISION", "CANONICAL-PROXY-CN-CLOSE"
#: What a stored host, reason and error are cut to. A refused request's host is whatever the room sent.
HOST_MAX, REASON_MAX, ERROR_MAX, ID_MAX = 260, 200, 300, 64
#: An honest request's line length: longer lines are read if they parse, but the room reads unwitnessed
#: (`gap:unreadable`); splices across a rotation can parse at the wrong length.
LONG_LINE = 64 << 10
#: Lines past this are not read or held: a room's header can make a 6 MB line, no honest request does.
LINE_MAX = 1 << 20
#: goproxy's own plain `WARN` lines about rude clients: talk, not unreadable. Other levels stay unreadable.
PLAIN = re.compile(rb"\d{4}/\d\d/\d\d \d\d:\d\d:\d\d \[\d+\] WARN: ")
#: The first thing smokescreen writes (`Loading egress ACL from <path>`): a whole log begins with it.
FIRST = "Loading egress ACL"
#: sqlite's integers are signed 64-bit, and a byte count is an unsigned one.
COUNT_MAX = 1 << 62


class Skipped(Enum):
    """A line that is no crossing: proxy talk (`TALK`) or not smokescreen's shape (`UNREADABLE`, counted on the room)."""

    TALK = "talk"
    UNREADABLE = "unreadable"


@dataclass(frozen=True)
class Decision:
    """The proxy's decision on one request; refusals, dial failures and plain http close at once, tunnels at their close."""

    conn: str
    host: str
    allow: bool
    reason: str
    error: str
    opened_ms: int
    closed_ms: int | None
    bytes_in: int | None
    bytes_out: int | None


@dataclass(frozen=True)
class Close:
    """An allowed tunnel's end, with the bytes counted from the remote (`bytes_in`) and to it (`bytes_out`)."""

    conn: str
    host: str
    opened_ms: int
    closed_ms: int
    bytes_in: int
    bytes_out: int
    error: str


@dataclass(frozen=True)
class Call:
    """One call's window into a room: the ticket's span, the tool, when it ran, and the call's own trace."""

    span: str
    tool: str
    started_ms: int
    ended_ms: int | None
    trace: str


@dataclass(frozen=True)
class Crossing:
    """One egress row: `conn`, or `gap` with its `reason`; `call` held `opened_ms` (none between calls); `None` bytes are unknown."""

    room: str
    conn: str
    kind: str
    host: str
    allow: bool
    reason: str
    opened_ms: int
    closed_ms: int | None
    bytes_in: int | None
    bytes_out: int | None
    error: str
    call: Call | None


@dataclass(frozen=True)
class Watched:
    """A plugin room that a trace started, with how many of its proxy's lines could not be read and whether it has a `gap` row."""

    room: str
    plugin: str
    unreadable: int
    gap: bool


@dataclass(frozen=True)
class Crossings:
    rooms: tuple[Watched, ...] = ()
    rows: tuple[Crossing, ...] = ()
    truncated: bool = False


def outlived(call: Call | None, closed_ms: int | None) -> bool:
    """A connection that was still open after its call returned (or is open now): the tunnel a plugin's client kept for a later call."""
    return call is not None and call.ended_ms is not None and (closed_ms is None or closed_ms > call.ended_ms)


def _text(found: dict[str, Any], key: str, cap: int, *, required: bool = False) -> str | None:
    value = found.get(key, None if required else "")
    return value[:cap] if isinstance(value, str) and (value or not required) else None


def _ms(found: dict[str, Any], key: str) -> int | None:
    """The time as milliseconds since the epoch; a time with no zone is not read (it would be taken as the broker's own)."""
    value = found.get(key)
    try:
        moment = datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None
    return int(moment.timestamp() * 1000) if moment is not None and moment.tzinfo is not None else None


def _count(found: dict[str, Any], key: str) -> int | None:
    value = found.get(key)
    return min(value, COUNT_MAX) if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _decision(found: dict[str, Any]) -> Decision | None:
    conn, host, error = _text(found, "id", ID_MAX, required=True), _text(found, "requested_host", HOST_MAX, required=True), _text(found, "error", ERROR_MAX)
    reason, kind, opened = _text(found, "decision_reason", REASON_MAX), _text(found, "proxy_type", 16), _ms(found, "start_time")
    allow = found.get("allow", False)                           # no decision at all (an unparseable host) is a refusal
    if conn is None or host is None or error is None or reason is None or kind is None or opened is None or not isinstance(allow, bool):
        return None
    said = found.get("content_length")      # a remote server's own header, as large as it likes
    length = min(said, COUNT_MAX) if isinstance(said, int) and not isinstance(said, bool) and said >= 0 else None
    if not allow or error:                                       # nothing opened, so nothing crossed
        return Decision(conn, host, allow, reason or error, error, opened, opened, 0, 0)
    if kind != "connect":                                        # plain http is never closed: the reply's length is all that is said
        return Decision(conn, host, allow, reason, error, opened, opened, length, None)
    return Decision(conn, host, allow, reason, error, opened, None, None, None)


def _close(found: dict[str, Any]) -> Close | None:
    conn, host, error = _text(found, "id", ID_MAX, required=True), _text(found, "requested_host", HOST_MAX, required=True), _text(found, "error", ERROR_MAX)
    opened, closed, bytes_in, bytes_out = _ms(found, "start_time"), _ms(found, "end_time"), _count(found, "bytes_in"), _count(found, "bytes_out")
    if conn is None or host is None or error is None or opened is None or closed is None or bytes_in is None or bytes_out is None:
        return None
    return Close(conn, host, opened, closed, bytes_in, bytes_out, error)


def begins_the_log(log: bytes) -> bool:
    """Whether a log read from its start begins where smokescreen's own does. One that does not has had its start rotated away, and so may have lost lines no reader got to."""
    try:
        first = json.loads(log.split(b"\n", 1)[0])
    except (ValueError, RecursionError):
        return False
    return isinstance(first, dict) and isinstance(first.get("msg"), str) and first["msg"].startswith(FIRST)


def read(line: bytes) -> Decision | Close | Skipped:
    """One line of the proxy's stderr."""
    if len(line) > LINE_MAX:
        return Skipped.UNREADABLE
    if PLAIN.match(line):
        return Skipped.TALK
    try:
        found = json.loads(line)
    except (ValueError, RecursionError):
        return Skipped.UNREADABLE
    msg = found.get("msg") if isinstance(found, dict) else None
    if not isinstance(msg, str):
        return Skipped.UNREADABLE
    if msg not in (DECISION, CLOSE):
        return Skipped.TALK
    return (_decision(found) if msg == DECISION else _close(found)) or Skipped.UNREADABLE

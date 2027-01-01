"""The mode each conversation runs in, kept where the agent cannot write.

SECURITY: `sessions.permission_mode` is on a volume the agent writes, so one `UPDATE` would move a chat to
Auto; a turn is never minted under it. This record (`{conversation id: mode}`) is on the console-only `policy`
volume (`core.datadir.policy_dir`), written wherever the console sets a mode and dropped with the
conversation. It is the mode `GET /sessions` serves (Manual with no entry). `core.chat.turn` states it at the
mint when the turn names none; with no entry or an unreadable record it states none, and the sentinel keeps
the last, else Manual.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from pathlib import Path

from core import datadir
from core.util import jsonstate

__all__ = ["FILE", "path", "of", "every", "record", "forget"]

FILE = "chat-modes.json"
#: The four modes (`core.agent.loop.mode.MODES`) and the retired words, read as Manual (`core.agent.loop.mode.LEGACY`).
_MODES = ("manual", "accept_edits", "plan", "auto")
_RETIRED = {"ask": "manual", "act": "manual"}


def path() -> Path:
    return datadir.policy_dir() / FILE


_STATE = jsonstate.JsonState(lambda: path(), compact=True, sort_keys=True)


def _read() -> dict[str, str]:
    """The record, SHARED with every other reader (`_locked` copies it); a file that is missing, does not read, or holds anything but the four modes is none at all.
    On the path of every turn's mint and every `GET /sessions`, and a mode is what lets an action run unasked: a `stat` per read, never a timer (`core.util.jsonstate`)."""
    try:
        raw = _STATE.view({})
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict) or not all(isinstance(k, str) and v in _MODES for k, v in raw.items()):
        return {}
    return raw


def of(conversation_id: str | None) -> str:
    """The mode the console set for the conversation, or "" for none."""
    return _read().get(conversation_id or "", "") if conversation_id else ""


def every() -> dict[str, str]:
    """The whole record, read once for a list of conversations; a copy."""
    return dict(_read())


@contextlib.contextmanager
def _locked() -> Iterator[dict[str, str]]:
    with _STATE.locked():
        found = dict(_read())
        yield found
        _STATE.write(found)


def record(conversation_id: str, mode: str) -> None:
    """The console set the conversation's mode: a retired word is Manual, and any other word is refused."""
    mode = _RETIRED.get(mode, mode)
    if mode not in _MODES:
        raise ValueError(f"mode must be one of {_MODES}, got {mode!r}")
    with _locked() as found:
        found[conversation_id] = mode


def forget(conversation_id: str) -> None:
    """The conversation is gone: its entry goes with it."""
    with _locked() as found:
        found.pop(conversation_id, None)

"""What a tool was asked to do, in one short redacted line, for the live trace's collapsed row.
Not a security control (redaction is best-effort); nothing here is persisted."""

from __future__ import annotations

import re

from core.util.redact import own as _redact
from core.vocabulary import WORDS

__all__ = ["MAX_SUMMARY", "NO_ARGUMENTS", "ADDRESS_FIELDS", "LEAD_KEYS", "SEND_KEYS", "address_text", "fold_key", "summarise"]

#: The card and approval digest of a call with no arguments: `digest.NoArguments`, pinned by
#: `gateway/testdata/decision-mac.json`. `summarise` still returns `""` for such a call.
NO_ARGUMENTS = "(no arguments)"

#: One line in a trace panel: long enough for a real shell command, short enough to stay a list of statuses.
MAX_SUMMARY = 160

#: Most to least informative, first hit wins; the same order as `gateway/internal/digest.Of`.
_KEYS = ("command", "cmd", "url", "file_path", "path", "notebook_path",
         "query", "queries", "pattern", "prompt", "content", "text")

#: Secret shapes live in `core/util/redact`; `own_bearers()` is subtracted, since a shell call can read this
#: process's bearer.

_WS = re.compile(r"\s+")
#: Where a shell line's consequence starts: a redirect, pipe or next command. What follows one is never elided.
_OPERATOR = re.compile(r">|\||;|&&")
#: The least of a long line's head kept beside its tail.
_HEAD = 40


def _clip(clean: str) -> str:
    """`clean` within `MAX_SUMMARY`, its MIDDLE elided: a cut tail hid `>> notes.txt`. The tail is the most that fits from an
    operator on, else the end; the head is the rest of the room."""
    if len(clean) <= MAX_SUMMARY:
        return clean
    room = MAX_SUMMARY - 1 - _HEAD
    starts = [m.start() for m in _OPERATOR.finditer(clean, _HEAD) if len(clean) - m.start() <= room]
    tail = clean[starts[0]:] if starts else clean[-(room if _OPERATOR.search(clean, _HEAD) else MAX_SUMMARY // 3):]
    return clean[:MAX_SUMMARY - 1 - len(tail)] + "…" + tail

#: `digest.SendKeys`, `digest.LeadKeys`, `digest.addressFields` and `digest.maxRecipientDepth`.
SEND_KEYS, LEAD_KEYS, ADDRESS_FIELDS = WORDS["recipient_keys"], WORDS["bare_recipient_keys"], WORDS["address_fields"]
_ADDRESS_DEPTH = 16


def fold_key(key: str) -> str:
    """`digest.FoldKey`: lowercased, `_` and `-` dropped. Lowercased one character at a time, first character
    of each, as Go's `strings.ToLower` does (`str.lower` maps `İ` to two characters)."""
    return "".join(ch.lower()[0] for ch in key).replace("_", "").replace("-", "")
_SUBJECT_KEYS = ("subject", "title")
#: A call setting one of these answers a message; its server writes the subject, so the line says whose it
#: will be.
_REPLY_KEYS = ("reply_to_message_id", "in_reply_to")
_REPLY_SUBJECT = "Re: (the original's subject)"
_BODY_KEYS = ("body", "text", "message", "content", "html")


def _first(tool_input: dict, keys: tuple[str, ...]) -> str:
    """The first key present as a non-empty string, joining a list rather than counting it: the risky
    recipient is the one nobody noticed, and `2 recipients` hides it (the approval card renders the same)."""
    for key in keys:
        value = tool_input.get(key)
        if isinstance(value, str) and value.strip():
            return value
        if isinstance(value, (list, tuple)):
            parts = [v for v in value if isinstance(v, str) and v.strip()]
            if parts:
                return ", ".join(parts)
    return ""


def address_text(value: object, depth: int = 0) -> str:
    """`digest.AddressText`: a recipient argument's addresses (strings, lists, object `ADDRESS_FIELDS`) to
    `_ADDRESS_DEPTH`, joined with ", ". Numbers, flags and address-less objects say nothing."""
    if depth > _ADDRESS_DEPTH:
        return ""
    if isinstance(value, str):
        return value if value.strip() else ""
    if isinstance(value, list):
        items = (address_text(item, depth + 1) for item in value)
    elif isinstance(value, dict):
        items = (address_text(value[field], depth + 1) for field in sorted(value) if fold_key(field) in ADDRESS_FIELDS)
    else:
        return ""
    return ", ".join(item for item in items if item)


def _recipients(tool_input: dict) -> str:
    """`digest.auditRecipients`: every recipient argument of `SEND_KEYS` in any spelling, in that list's order and by name within it; the
    first to-class one said bare and each other by its own name (`a@x, cc: b@y, bccRecipients: e@z`). Its addresses, as `address_text` reads them."""
    found = [(name, value, folded in LEAD_KEYS) for folded in SEND_KEYS for name in sorted(tool_input)
             if fold_key(name) == folded and (value := address_text(tool_input[name]))]
    lead = next((i for i, (_, _, to) in enumerate(found) if to), None)
    parts = [found[lead][1]] if lead is not None else []
    return ", ".join(parts + [f"{name}: {value}" for i, (name, value, _) in enumerate(found) if i != lead])


def _send_shaped(tool_input: dict) -> str:
    """An outbound message rendered as the message, or `""`. The recipient makes a call send-shaped; a body
    with no addressee (a draft, a file write) must not render as a send."""
    to = _recipients(tool_input)
    if not to:
        return ""
    out = f"to {to}"
    subject = _first(tool_input, _SUBJECT_KEYS) or (_REPLY_SUBJECT if _first(tool_input, _REPLY_KEYS) else "")
    if subject:
        out += f" — {subject}"
    body = _first(tool_input, _BODY_KEYS)
    if body:
        out += f": {body}"
    return out


def summarise(tool: str | None, tool_input: dict | None) -> str:
    """One line, or `""`; never raises, never guesses. Empty when nothing is recognised (`Bash · (no summary)`
    says less than `Bash`); keys are named only when none match."""
    if not tool_input or not isinstance(tool_input, dict):
        return ""
    try:
        shaped = _send_shaped(tool_input)
        if shaped:
            return _clip(_redact(_WS.sub(" ", shaped).strip()))
        recognised = False
        for key in _KEYS:
            if key not in tool_input:
                continue
            recognised = True
            value = tool_input.get(key)
            if key == "queries" and isinstance(value, list):            # `tool_search`'s searches, said one after another
                value = "; ".join(v for v in value if isinstance(v, str) and v.strip())
            if isinstance(value, str) and value.strip():
                return _clip(_redact(_WS.sub(" ", value).strip()))
        # A recognised key that was blank: say nothing rather than `(command)`.
        if recognised:
            return ""
        named = ", ".join(sorted(str(k) for k in tool_input)[:4])
        return f"({named})"[:MAX_SUMMARY] if named else ""
    except Exception:                                                      # noqa: BLE001
        # A summary that cannot be computed must never fail the run it describes.
        return ""

"""What each tool of a server does and where it starts: one function answers for the spec and the card.

Server annotations are hints: a label picks a default the owner can tighten and never lowers a direction the
list set; an unlabelled tool is a write. A `readOnlyHint` makes a read only where the checked list vouches for the server
(`vouched`); anywhere else the tool is a write that may send, so it starts at Ask, asks in a tainted chat and is no reader's.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from core.plugins.domain.block import ToolRule
from core.plugins.domain.settings import Posture
from core.plugins.domain.workload_spec import Direction, Tier

__all__ = ["CHANGE", "DOES", "Effect", "READ", "RUN", "SEND", "UNCHECKED_READ", "chosen", "direction", "does", "effects", "label", "sends", "start"]

#: Where a read-only label came from when nothing vouches for it: the card and the page say so.
UNCHECKED_READ = "server says read-only; not checked"
#: What a tool does, in the four words a person sorts tools by: it only reads, it changes something, it sends something to people, or it runs commands.
READ, CHANGE, SEND, RUN = "read", "change", "send", "run"
DOES = (READ, CHANGE, SEND, RUN)
#: Group reach, lowest first: a name raises a tool's group, never lowers it, so a sealed send stays a send.
_REACH = (CHANGE, SEND, RUN)
#: Name words for the last three groups. A shell word counts only as the first word; otherwise a send word anywhere makes a send (`_says_send`).
#: A name never makes a tool a read. gateway/internal/policy/sendwords.go holds the same lists and rule (`test_send_words_parity.py`).
_RUNS = frozenset({"run", "exec", "execute", "shell", "command", "cmd", "bash", "sh", "ssh", "script", "eval", "spawn"})
_SENDS = frozenset({"send", "post", "publish", "share", "notify", "invite", "reply", "comment", "email", "mail", "message", "forward", "broadcast"})
#: Send words that are also what a read fetches: `get_sms` and `get_dispatch_status` read, so after a verb of `_READS` they say nothing.
_SENDS_UNLESS_READ = frozenset({"dm", "sms", "dispatch", "deliver"})
#: `text` is mostly a noun (`get_text`, `replace_text`, `text_to_speech`): it sends only in front of one of these, after no other verb, or alone.
_PEOPLE = frozenset({"me", "user", "users", "contact", "contacts", "customer", "customers", "client", "clients", "person", "people", "someone", "everyone",
                     "member", "members", "number", "numbers", "phone", "group", "team", "owner", "friend", "friends"})
_READS = frozenset({"get", "list", "read", "search", "find", "fetch", "view", "show", "count", "query", "check", "lookup", "export", "download", "extract"})
_CHANGES = frozenset({"create", "update", "delete", "remove", "edit", "write", "put", "move", "rename", "merge", "push", "fork", "set", "add", "draft",
                      "assign", "close", "reopen", "archive", "upload", "apply", "patch", "insert", "modify", "copy", "save", "replace", "append",
                      "clear", "reset", "enable", "disable", "start", "stop", "restart", "mark", "label", "tag", "star", "unstar"})
_WORDS = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+")


@dataclass(frozen=True)
class Effect:
    name: str
    direction: Direction
    #: `allow` for a read, else `ask` (always on a high tier or where the block tightens); `off` only for `off_only` tools.
    default: Posture
    #: Where the direction came from, as the card prints it (`server: read-only`, `checked list: read`, ...).
    source: str
    #: The tool is held at Ask for good: the checked list says so (`ToolRule.ask_only`), or it sends to people (`sends`). An Allow is never written for it.
    ask_only: bool = False
    #: The checked list holds the tool Off for good (`ToolRule.off_only`): it starts Off and nothing is ever written for it but Off.
    off_only: bool = False


def label(tool: Mapping[str, Any]) -> str:
    """`read-only`, `destructive` or `unlabelled` from the annotations; claiming both is destructive (the stricter reading)."""
    hints = tool.get("annotations")
    hints = hints if isinstance(hints, Mapping) else {}
    if hints.get("destructiveHint") is True:
        return "destructive"
    return "read-only" if hints.get("readOnlyHint") is True else "unlabelled"


def direction(tool: Mapping[str, Any], rule: ToolRule, ruled_by: str = "checked list", *, vouched: bool = False) -> tuple[Direction, str]:
    """What the tool does and where that came from: a rule outranks a label (`ruled_by`), and unlabelled is a write. A read-only label is a
    read only when the checked list `vouched` for the server; otherwise a write (`UNCHECKED_READ`). Tier-independent."""
    seen = label(tool)
    if rule.direction:
        return rule.direction, f"{ruled_by}: {rule.direction.value}"
    if seen == "read-only" and not vouched:
        return Direction.WRITE, UNCHECKED_READ
    return (Direction.READ if seen == "read-only" else Direction.WRITE), f"server: {seen}"


def _says_send(words: Sequence[str]) -> bool:
    """Whether a name's words say it sends: a change word in front never hides a send word, and `draft` in front of one does."""
    verb = ""
    for at, word in enumerate(words):
        if word == "draft":
            return False
        if word in _SENDS or (word in _SENDS_UNLESS_READ and verb not in _READS):
            return True
        if word == "text" and (len(words) == 1 or (not verb and at + 1 < len(words) and words[at + 1] in _PEOPLE)):
            return True
        if word in _READS or word in _CHANGES:
            verb = word
    return False


def does(name: str, how: Direction) -> str:
    """Which of `DOES` a tool is for its page's groups: a sealed read is `read`, else its direction's group raised by its
    name's verb, never lowered. It groups a page and, for a send (`sends`), is written into the spec's `ask_only` when the install is built: the
    sentinel and cards read the sealed `directions` and `ask_only`, never a name (`test_shipped_entries.py` pins every shipped tool)."""
    if how is Direction.READ:
        return READ
    sealed = SEND if how is Direction.SEND else CHANGE
    words = [found.lower() for found in _WORDS.findall(name)]
    said = RUN if words and words[0] in _RUNS else SEND if _says_send(words) else CHANGE
    return max(sealed, said, key=_REACH.index)


def sends(name: str, how: Direction) -> bool:
    """Whether a tool sends to people, so it can only ever be Ask or Off: its sealed direction is a send, or it is not a read and its name says
    one (`_says_send`: send, post, comment, email...). A draft is a write, not a send."""
    return how is Direction.SEND or does(name, how) == SEND


def start(how: Direction, tier: Tier, tightened: bool = False) -> Posture:
    """Where a tool starts: `allow` for a read, else `ask`, and `ask` for every tool of a high tier or one the block tightened."""
    return Posture.ASK if tier is Tier.HIGH or tightened or how is not Direction.READ else Posture.ALLOW


def effects(tools: Sequence[Mapping[str, Any]], rules: Sequence[ToolRule], tier: Tier, ruled_by: str = "checked list", *,
            vouched: bool = False) -> tuple[Effect, ...]:
    """One `Effect` for each advertised tool, in the order the server listed them. A rule's `direction` outranks the label; a read-only
    label counts only where `vouched` (`direction`)."""
    ruled = {rule.name: rule for rule in rules}
    found = []
    for tool in tools:
        name = str(tool["name"])
        rule = ruled.get(name, ToolRule(name))
        how, source = direction(tool, rule, ruled_by, vouched=vouched)
        held = not rule.off_only and (rule.ask_only or sends(name, how))
        found.append(Effect(name, how, Posture.OFF if rule.off_only else start(how, tier, rule.default == "ask"), source, held, rule.off_only))
    return tuple(found)


def chosen(found: Sequence[Effect], tools: Sequence[Mapping[str, Any]], asked: Mapping[str, tuple[Posture, bool]]
           ) -> tuple[tuple[tuple[str, Posture], ...], tuple[str, ...]]:
    """Where each tool is written after the owner chose positions on the card: `(tool, position)` sorted, and the
    held-back Allows.

    Unchosen tools start as shown; Off and Ask are taken. An Allow above the start is taken for a plain read,
    and for anything else only `confirmed`. `ask_only` tools never reach Allow; `off_only` stay Off.
    `ValueError` for an unlisted tool."""
    known = {effect.name for effect in found}
    if stranger := sorted(set(asked) - known):
        raise ValueError(f"{stranger[0]} is not a tool this server listed")
    labelled = {str(tool["name"]): label(tool) for tool in tools}
    written, held = [], []
    for effect in sorted(found, key=lambda e: e.name):
        position, confirmed = asked.get(effect.name, (effect.default, False))
        if effect.off_only:
            if position is not Posture.OFF:
                held.append(effect.name)
            written.append((effect.name, Posture.OFF))
            continue
        plain = effect.direction is Direction.READ and labelled.get(effect.name) != "destructive"
        if position is Posture.ALLOW and (effect.ask_only or (effect.default is not Posture.ALLOW and not plain and not confirmed)):
            position = effect.default
            held.append(effect.name)
        written.append((effect.name, position))
    return tuple(written), tuple(held)

"""Rung 1: tool results older than the tail become one-line stubs. No model is asked, the call keeps its name and arguments, and only a result's words change, so
every id and every signed thinking part is untouched.

What the system looked up for a turn and a background task's report have no stored output to read back: each is stubbed only once a later question stands after it (an
earlier turn's), and its stub promises no `recall_output`. A report's stub keeps the line naming the task and how it ended, which a checkpoint's task list reads (`tasks`).

A browser page snapshot goes as soon as a newer one stands after it (`old_snapshots`): the page has moved on, and each later call would re-read both."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from core.compaction.domain import inline, tasks, units
from core.compaction.domain.units import Msg
from core.config import fence
from core.types import CONTEXT_CALL, REPORT_CALL

__all__ = ["RECALL", "STUB_OPEN", "PAGES", "is_stub", "stub_chars", "said", "stub", "Cleared", "clear", "read_pages", "old_snapshots"]

#: The tool a stub points at (`core.compaction.adapters.outputs`, whose name this is).
RECALL = "recall_output"
STUB_OPEN = "[cleared:"
_SAID_BY = ("url", "command", "query", "path", "ref", "name", "job")
#: What the web sent back: stubbed once a later question stands after it, its turn answered (`read_pages`).
PAGES = frozenset({"web_search", "web_fetch"})
_SAID_CHARS = 160
#: A search's result line (`gateway/internal/broker/search.go`: `title · url · snippet`, a datamarked space being any one character): its title and address.
_RESULT = re.compile(r"^(?P<title>.*?).?·.?(?P<url>https?://\S+?)(?=.?·|\s*$)", re.MULTILINE)
#: How much of a search's results its stub keeps: enough for "open the second result".
_RESULTS_CHARS = 600
#: A browser tool's answer holding a page (Playwright MCP's `### Snapshot`), its address and its title; a datamarked space is any one character.
_SNAPSHOT = re.compile(r"^###.Snapshot$", re.MULTILINE)
_PAGE = re.compile(r"^-.Page.URL:.(?P<url>\S+)(?:\n-.Page.Title:.(?P<title>[^\n]*))?", re.MULTILINE)
#: The read a browser call's answer may carry after its own (`inline.THEN`), whose words have their own ref.
_SNAPSHOT_TOOL = "browser_snapshot"


def is_stub(content: Any) -> bool:
    return isinstance(content, str) and content.startswith(STUB_OPEN)


def _same(text: str) -> str:
    return text


_STUB_SIZE = re.compile(r"returned (\d[\d,]*) characters\. " + RECALL + r"\(")


def stub_chars(content: str) -> int:
    """How long the output a stub stands for was (what `stub` wrote), 0 for a text that is no stub. The LAST such phrase counts: what ran is quoted before it and may spell one."""
    found = _STUB_SIZE.findall(content) if is_stub(content) else []
    return int(found[-1].replace(",", "")) if found else 0


def said(arguments: dict[str, Any], redact: Callable[[str], str] = _same) -> str:
    """The input a stub quotes: the url or command where there is one. `redact` runs on the whole of it BEFORE it is cut to 160 characters, so a key the cut would have split
    in two is taken out whole and not left as a prefix no pattern recognises."""
    for key in _SAID_BY:
        if arguments.get(key):
            return " " + redact(json.dumps({key: arguments[key]}))[:_SAID_CHARS]
    return (" " + redact(json.dumps(arguments, sort_keys=True))[:_SAID_CHARS]) if arguments else ""


def stub(tool: str, arguments: dict[str, Any], chars: int, ref: str, content: str = "") -> str:
    """What replaces a result: what ran, how big the output was and how to get it back. A search's keeps its results' titles and URLs (`_results`), a browser page its own (`_page`)."""
    kept = _results(content) if tool == "web_search" else _page(content) if _browser(tool) else ""
    return f'{STUB_OPEN} {tool or "a tool"}{said(arguments)}{kept} returned {chars:,} characters. {RECALL}("{ref}") reads it back.]'


def _browser(tool: str) -> bool:
    plugin, _, name = tool.removeprefix("mcp__").partition("__")
    return tool.startswith("mcp__") and bool(plugin) and name.startswith("browser_")


def _page(content: str) -> str:
    """` stale page {"url", "title"}` of the newest page a browser answer holds, as ASCII JSON (no bidi or zero-width character a page planted) with fence tags defused; "" when it holds no snapshot."""
    found = list(_PAGE.finditer(content)) if _SNAPSHOT.search(content) else []
    if not found:
        return ""
    page = {"url": found[-1]["url"][:300], "title": (found[-1]["title"] or "").strip()[:120]}
    return " stale page " + fence.escape(json.dumps(page, ensure_ascii=True))


def _then(tool: str, content: str) -> int:
    """Where the page a browser call's answer carries after its own begins (`inline.THEN`, kept under its own ref), else -1."""
    if not _browser(tool) or tool.endswith(f"__{_SNAPSHOT_TOOL}"):
        return -1
    return max(content.rfind("\n" + label) for label in fence.plugin_labels(f"{tool.rpartition('__')[0]}__{_SNAPSHOT_TOOL}"))


def _results(content: str) -> str:
    """` results [[title, url], ...]` of a search's listing, as JSON with fence tags defused, up to `_RESULTS_CHARS`; "" when it holds none."""
    kept: list[list[str]] = []
    for found in _RESULT.finditer(content):
        pair = [found["title"].strip()[:120], found["url"]]
        if len(json.dumps([*kept, pair], ensure_ascii=True)) > _RESULTS_CHARS:
            break
        kept.append(pair)
    return " results " + fence.escape(json.dumps(kept, ensure_ascii=True)) if kept else ""


def _unread(name: str, content: str) -> str:
    """The stub of an earlier turn's looked-up notes or of a task's report: what it was and how long, with no ref, since nothing stores it to be read back."""
    if name == CONTEXT_CALL:
        return f"{STUB_OPEN} what the system looked up for that turn, {len(content):,} characters. memory_search finds the notes again.]"
    ended = tasks.ending(content)
    return f"{STUB_OPEN} a background task's report, {len(content):,} characters, read on the turn after it.]" + (f"\n{ended}" if ended else "")


@dataclass(frozen=True)
class Cleared:
    messages: list[Msg]
    #: Tokens freed, at the estimate.
    freed: int
    count: int


def clear(messages: Sequence[Msg], tail: int, only: Callable[[int, str], bool] | None = None) -> Cleared:
    """`messages` with every tool result before index `tail` replaced by its stub, where the stub is shorter. A result already a stub and a recalled one stay, and so do what the
    system looked up and a report until a later question stands after them. `only(index, tool)` narrows which results are cut."""
    calls = units.calls_by_id(messages)
    out = list(messages)
    freed = count = 0
    asked = max((at for at, m in enumerate(messages) if m.get("role") == "user"), default=-1)
    for at in range(1, min(tail, len(messages))):
        message = messages[at]
        content = message.get("content")
        if message.get("role") != "tool" or not isinstance(content, str) or is_stub(content):
            continue
        call_id = str(message.get("tool_call_id") or f"output-{at}")
        ref = str(message.get("ref") or call_id)               # the loop names the run on a result it appends (`inline.ref_of`); an older one is the bare id
        name, arguments = calls.get(call_id, (str(message.get("name") or ""), {}))
        said_as = str(message.get("name") or name)
        if said_as == RECALL or (said_as in (CONTEXT_CALL, REPORT_CALL) and at > asked):
            continue                    # a recalled page is never cut again, and the newest turn keeps what it was handed
        if only is not None and not only(at, said_as):
            continue
        then = _then(said_as, content)
        ref += inline.THEN if then >= 0 else ""
        text = (_unread(said_as, content) if said_as in (CONTEXT_CALL, REPORT_CALL)
                else stub(said_as, arguments, inline.whole_length(content[then + 1:] if then >= 0 else content), ref, content))
        if len(text) >= len(content):
            continue
        out[at] = {**message, "content": text, **({"ref": ref} if then >= 0 else {})}
        freed += units.estimate_tokens([message]) - units.estimate_tokens([out[at]])
        count += 1
    return Cleared(out, freed, count)


def read_pages(messages: Sequence[Msg]) -> Cleared:
    """`messages` with each web result an answer has followed, before the newest question, and each browser page a newer one stands after (`old_snapshots`), replaced
    by its stub (`PAGES`). `recall_output` reads it back;
    nothing else changes, so it runs below the trigger before every call. A result of this turn stays whole, and so does one a message sent mid-run
    (a steer) stands after: no answer has been made from it yet."""
    asked = units.turns_tail(messages, 1)
    answered = max((at for at, m in enumerate(messages[:asked]) if m.get("role") == "assistant" and not m.get("tool_calls") and str(m.get("content") or "").strip()),
                   default=0)
    read = clear(messages, answered, only=lambda _at, name: name in PAGES)
    older = old_snapshots(read.messages)
    return Cleared(older.messages, read.freed + older.freed, read.count + older.count)


def old_snapshots(messages: Sequence[Msg]) -> Cleared:
    """`messages` with every browser page snapshot but the newest replaced by its stub; `recall_output` reads it back. Each is cut on the first call a newer page stands after
    it, so the cached prefix breaks once per new snapshot."""
    held = [at for at, m in enumerate(messages) if m.get("role") == "tool" and _browser(str(m.get("name") or "")) and isinstance(m.get("content"), str)
            and not is_stub(m["content"]) and _SNAPSHOT.search(m["content"])]
    older = frozenset(held[:-1])
    return clear(messages, len(messages), only=lambda at, _name: at in older) if older else Cleared(list(messages), 0, 0)

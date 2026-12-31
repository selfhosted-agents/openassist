"""How a model finds the plugin tool it needs when there are more than it can carry.

A deferred run offers `tool_search`, pins and what searches loaded; the plugin is found from the catalogue
in `tool_search`'s description, the tool by search (`Shelf`, `bm25.py`).
- The catalogue is never in the prompt (a plugin's words there are an injection surface), and every word is
  cleaned (`summary_of`, `_NAME_OK`). It is the same bytes per install and space, or the cache breaks.
- Another space's plugin is marked (`away_mark`), never pinned, and its calls wait for the owner's tap.
- The tool list only grows at its end: registry tools, `recall_output`, `tool_search`, pins, what the chat's
  earlier runs loaded or called (`pinned`), this run's loads. A tool the run cannot load still goes on to the sentinel.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from core.config.compaction import CHARS_PER_TOKEN
from core.workload import describe
from core.tools import bm25

__all__ = ["SEARCH", "SPACE_TOKENS", "Tool", "Shelf", "away_mark", "budget_of", "catalogue", "deferred", "loaded_in", "pinned", "queries_of", "schema_tokens",
           "search_function", "summary_of"]

#: The tool that finds the rest.
SEARCH = "tool_search"

#: A run defers its plugin tools at this many, or when their schemas exceed `DEFER_TOKENS` or a twentieth of
#: the model's window, whichever is less.
DEFER_TOOLS = 15
DEFER_TOKENS = 2000
#: The space's own plugins are sent whole while their schemas come to at most this many tokens; more, and they
#: are held back behind `tool_search` like every other plugin.
SPACE_TOKENS = 4000
#: The catalogue takes at most this many tokens, or a twentieth of the window if that is less.
CATALOGUE_TOKENS = 1500
WINDOW_SHARE = 20
#: The only pins: a plugin that holds the owner's folders pins its first read starting with each of these, so
#: a model can list, find and read a file without `bash` (which cannot see the folders) or a search. A pin is
#: paid on every call, so only these earn it; every other tool is reached by search or by name.
FOLDER_VERBS = ("list", "search", "read")
#: And a plugin the owner gave a folder to read AND WRITE pins one write, the first starting with the first of these that any write does (`write_file`):
#: "Create todo.txt in my Projects folder" is the connector's own example ask, and a model never shown a write says it did one (`#115`). Not a read-only folder's.
FOLDER_WRITE_VERBS = ("write", "create")
#: The most a run's searches and calls add (Anthropic: keep 3 to 5 loaded; here 10), and what one query loads.
FOUND_CAP = 10
PER_QUERY = 5
#: What a chat carries into a run beyond the pins: at most `CARRY_CAP` tools its runs called and, apart, `CARRY_CAP` that a search loaded
#: and nobody called. Past either cap `CARRY_STEP` leave together at a run's start (the least recently called; the oldest hits), so the
#: list's head changes once per `CARRY_STEP` new tools, not every turn.
CARRY_CAP = FOUND_CAP
CARRY_STEP = 5
MAX_QUERIES = 3
QUERY_CHARS = 400
SUMMARY_CHARS = 100
#: A catalogue line names this many tools, then counts the rest.
LINE_NAMES = 12
#: A plugin that matched alone names this many of its tools.
PLUGIN_LINES = 12
#: The most of one space's title the mark says.
TITLE_CHARS = 40

_NAME_OK = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}")
_HOW = ("Find tools and add them to your tool list. Give up to 3 short searches, each as service + action + object, such as \"gmail search inbox\". "
        "The connectors and their tools are listed below. A search that matches a connector and no tool adds nothing: search again by a tool's exact name.")
_STATE = {"loaded": "loaded", "already": "already in your tool list", "full": f"not added: {FOUND_CAP} found tools are in your list this run; call it by this name"}


@dataclass(frozen=True)
class Tool:
    """One tool a deferred run can find: its wire name, plugin, bare name, the server's description, its argument names and whether its spec seals it as a read or as a write."""

    wire: str
    plugin: str
    name: str
    description: str
    params: tuple[str, ...] = ()
    read: bool = False
    write: bool = False


def schema_tokens(specs: Sequence[Mapping[str, Any]]) -> int:
    """What the tool schemas cost inside a request, at the estimator's rate (`core.config.compaction`)."""
    return len(json.dumps(list(specs))) // CHARS_PER_TOKEN


def deferred(tools: int, tokens: int, window: int | None) -> bool:
    """Whether `tools` plugin tools whose schemas come to `tokens` are too many to offer whole to a model with `window`."""
    return tools >= DEFER_TOOLS or tokens > (min(DEFER_TOKENS, window // WINDOW_SHARE) if window else DEFER_TOKENS)


def budget_of(window: int | None) -> int:
    """The tokens the catalogue may take."""
    return min(CATALOGUE_TOKENS, window // WINDOW_SHARE) if window else CATALOGUE_TOKENS


def summary_of(text: str) -> str:
    """One plugin's one line, as the catalogue says it: `describe.one_line` (a hidden variation selector dropped, control, format and line-break characters made spaces), `SUMMARY_CHARS` at most."""
    return describe.one_line(text)[:SUMMARY_CHARS].rstrip()


def away_mark(spaces: Sequence[str]) -> str:
    """What marks another space's plugin: `Finance space, asks the user first`. The titles are cleaned like a summary (`summary_of`) and cut at `TITLE_CHARS`."""
    titles = [title for title in (summary_of(space)[:TITLE_CHARS].rstrip() for space in spaces) if title]
    return f"{' and '.join(titles) or 'another'} space{'s' if len(titles) > 1 else ''}, asks the user first"


def _line(plugin: str, names: Sequence[str], summary: str, level: int, mark: str = "") -> str:
    """`plugin (N tools): a, b, +K more — summary` at level 0, without the summary at 1, and `plugin (N tools)` at 2. A name that is not a plain identifier is counted and never said.
    Another space's plugin carries its `mark` in the head, which every level keeps: `plugin (N tools; Finance space, asks the user first)`."""
    head, summary = f"{plugin} ({len(names)} tool{'' if len(names) == 1 else 's'}{f'; {mark}' if mark else ''})", summary_of(summary)
    said = [name for name in names if _NAME_OK.fullmatch(name)]
    if level >= 2 or not said:
        return head
    more = f", +{len(said) - LINE_NAMES} more" if len(said) > LINE_NAMES else ""
    line = f"{head}: {', '.join(said[:LINE_NAMES])}{more}"
    return line if level == 1 or not summary else f"{line} — {summary}"


def _tokens(text: str) -> int:
    return len(text) // CHARS_PER_TOKEN


def catalogue(plugins: Mapping[str, tuple[Sequence[str], str]], budget: int, marks: Mapping[str, str] | None = None) -> str:
    """One line per plugin, sorted by name, within `budget` tokens; `marks` maps another space's plugin to its
    `away_mark`.

    While over budget the largest line gives up its summary, then its names, down to `name (N tools)`; past
    that floor plugins drop from the end and the line says how many."""
    names = sorted(plugins)
    level = dict.fromkeys(names, 0)
    marks = marks or {}

    def lines() -> list[str]:
        return [_line(name, *plugins[name], level[name], marks.get(name, "")) for name in names]

    while _tokens("\n".join(lines())) > budget:
        movable = [name for name in names if level[name] < 2]
        if not movable:
            break
        level[max(movable, key=lambda name: (len(_line(name, *plugins[name], level[name], marks.get(name, ""))), name))] += 1
    rows, dropped = lines(), 0

    def whole() -> str:
        return "\n".join([*rows, *([f"+{dropped} more connectors"] if dropped else [])])

    while len(rows) > 1 and _tokens(whole()) > budget:
        rows.pop()
        dropped += 1
    return whole()


def search_function(listing: str) -> dict[str, Any]:
    """`tool_search`'s function spec, with the catalogue `listing` in its description."""
    return {"name": SEARCH, "description": f"{_HOW}\n{listing}" if listing else _HOW, "parameters": {
        "type": "object", "required": ["queries"],
        "properties": {"queries": {"type": "array", "items": {"type": "string"}, "maxItems": MAX_QUERIES,
                                   "description": "up to 3 searches, each service + action + object, such as: gmail search inbox"}}}}


def queries_of(arguments: Mapping[str, Any] | None) -> list[str]:
    """The searches in a call's arguments: `queries`, a list or a bare string, or `query`, the name an older conversation and other harnesses use, each cut to one
    line, at most `MAX_QUERIES`."""
    given = arguments or {}
    raw = given.get("queries") or given.get("query")
    items = [raw] if isinstance(raw, str) else raw if isinstance(raw, list) else []
    return [" ".join(item.split())[:QUERY_CHARS] for item in items if isinstance(item, str) and item.strip()][:MAX_QUERIES]


def pinned(trail: Sequence[Sequence[tuple[str, bool]]], tools: Sequence[Tool], folders: Collection[str] = (),
           writable: Collection[str] = ()) -> tuple[list[str], list[str]]:
    """`(pins, carried)`, wire names. The pins are the same bytes for the same install: for each plugin in
    `folders`, its first read named for each of `FOLDER_VERBS`, and, for each of them also in `writable` (one of its folders is
    read and write), its first write named for `FOLDER_WRITE_VERBS`; never one marked `DEPRECATED:`
    (`tests/tools/test_hi_budget.py` holds them). `trail` is each run of the chat, this one last, with the
    tools it loaded or called in that order, each `(wire, called)`; `carried` is the list they built: a run appends what is new to it, and
    at each run's start `_evict` trims it. A tool keeps its place, so a run's list starts with the last run's (`test_tool_search`), and a
    resumed leg's with its own."""
    held = {tool.wire for tool in tools}
    live = [tool for tool in tools if tool.read and "deprecated:" not in tool.description.lower()]
    first = [next((tool for tool in live if tool.plugin == plugin and tool.name.lower().startswith(verb)), None)
             for plugin in sorted(set(folders)) for verb in FOLDER_VERBS]
    pins = list(dict.fromkeys(tool.wire for tool in first if tool is not None))
    for plugin in sorted(set(folders) & set(writable)):
        if (write := _first_write(tools, plugin)) is not None and write.wire not in pins:
            pins.append(write.wire)
    carried: list[str] = []
    last_called: dict[str, int] = {}
    for at, run in enumerate(trail):
        _evict(carried, last_called)
        for wire, called in run:
            if wire not in held or wire in pins:
                continue
            if wire not in carried:
                carried.append(wire)
            if called:
                last_called[wire] = at
    return pins, carried


def _first_write(tools: Sequence[Tool], plugin: str) -> Tool | None:
    """`plugin`'s write the folder pins carry: the first one named for the first of `FOLDER_WRITE_VERBS` that any of its writes starts with, never one marked `DEPRECATED:`."""
    live = [tool for tool in tools if tool.plugin == plugin and tool.write and "deprecated:" not in tool.description.lower()]
    return next((tool for verb in FOLDER_WRITE_VERBS for tool in live if tool.name.lower().startswith(verb)), None)


def _evict(carried: list[str], last_called: dict[str, int]) -> None:
    """Past `CARRY_CAP` called tools, the `CARRY_STEP` least recently called leave; past `CARRY_CAP` hits nobody called, the oldest
    `CARRY_STEP` of them. A tool that leaves is forgotten, and comes back as new."""
    for pool, order in ((lambda wire: wire in last_called, lambda wire: (last_called[wire], carried.index(wire))),
                        (lambda wire: wire not in last_called, carried.index)):
        while len(members := [wire for wire in carried if pool(wire)]) > CARRY_CAP:
            for wire in sorted(members, key=order)[:CARRY_STEP]:
                carried.remove(wire)
                last_called.pop(wire, None)


def _sentence(description: str) -> str:
    one = " ".join(description.split())
    cut = one.find(". ")
    return (one if cut < 0 else one[:cut + 1])[:160]


class Shelf:
    """The tools a deferred run can find, searched by name, description and argument names beside their plugin's name, summary and, for another space's plugin,
    its space's titles (`homes`). Built once, read-only."""

    def __init__(self, tools: Sequence[Tool], summaries: Mapping[str, str], homes: Mapping[str, Sequence[str]] | None = None) -> None:
        self.tools = sorted(tools, key=lambda tool: tool.plugin)
        self._by_wire = {tool.wire: tool for tool in self.tools}
        self._summaries = summaries
        self._marks = {plugin: away_mark(spaces) for plugin, spaces in (homes or {}).items() if spaces}
        self._index = bm25.Index({tool.wire: (bm25.weighted((tool.name, 3), (tool.description, 1), (" ".join(tool.params), 1)),
                                              bm25.weighted((tool.plugin, 2), (summaries.get(tool.plugin, ""), 1), (" ".join((homes or {}).get(tool.plugin, ())), 1)))
                                  for tool in self.tools}, {tool.wire: tool.plugin for tool in self.tools})

    def listing(self, budget: int) -> str:
        """The catalogue (`catalogue`) of these tools."""
        found: dict[str, list[str]] = {}
        for tool in self.tools:
            found.setdefault(tool.plugin, []).append(tool.name)
        return catalogue({plugin: (names, self._summaries.get(plugin, "")) for plugin, names in found.items()}, budget, self._marks)

    def _marked(self, plugin: str) -> str:
        return f"; {self._marks[plugin]}" if plugin in self._marks else ""

    def _plugins(self) -> str:
        counts: dict[str, int] = {}
        for tool in self.tools:
            counts[tool.plugin] = counts.get(tool.plugin, 0) + 1
        return ", ".join(f"{plugin} ({n} tool{'' if n == 1 else 's'}{self._marked(plugin)})" for plugin, n in list(counts.items())[:30])

    def _find(self, query: str) -> tuple[list[Tool], list[str]]:
        """`(the tools it asks for, the plugins that matched without a tool)`. A query that is a tool's own name asks for that tool alone."""
        exact = " ".join(query.lower().split())
        named = [tool for tool in self.tools if exact in (tool.wire.lower(), tool.name.lower())]
        if named:
            return named[:PER_QUERY], []
        found = self._index.search(query)
        return ([self._by_wire[key] for key in found.hits[:PER_QUERY]],
                list(dict.fromkeys(self._by_wire[key].plugin for key in found.outer)))

    def answer(self, queries: Sequence[str], load: Callable[[str], str]) -> str:
        """The words for each search, loading what it finds through `load(wire)` (`loaded`, `already` or
        `full`).

        A tool hit is loaded (up to `PER_QUERY`). A plugin that matched with no tool is only named; a search
        that matched nothing lists the plugins. Another space's tool says so in its brackets."""
        out = []
        for query in queries:
            tools, plugins = self._find(query)
            head = json.dumps(query[:80])
            if tools:
                out.append(head + "\n" + "\n".join(f"- {tool.wire}: {_sentence(tool.description)} [{_STATE[load(tool.wire)]}{self._marked(tool.plugin)}]"
                                                   for tool in tools))
            elif plugins:
                rows = []
                for plugin in plugins:
                    mine = [tool for tool in self.tools if tool.plugin == plugin]
                    rows += [f"- {tool.wire}: {_sentence(tool.description)}" for tool in mine[:PLUGIN_LINES]]
                    rows += [f"  (+{len(mine) - PLUGIN_LINES} more in {plugin})"] if len(mine) > PLUGIN_LINES else []
                named = ", ".join(f"{plugin} ({self._marks[plugin]})" if plugin in self._marks else plugin for plugin in plugins)
                out.append(f"{head} matched {named} and no tool. Nothing was loaded. Search by a tool's exact name to load it:\n" + "\n".join(rows))
            else:
                out.append(f"{head} matched nothing. The connectors are: {self._plugins()}. Try the service and the action, such as \"gmail search inbox\".")
        return "\n\n".join(out)


#: A line of `Shelf.answer` for a tool it loaded; the state in the last brackets is the product's, the description before it the server's.
_LOADED = re.compile(rf"^- (mcp__\S+?): .*\[{_STATE['loaded']}(?:; [^\[\]]*)?\]$", re.M)


def loaded_in(said: str) -> list[str]:
    """The wire names a `SEARCH` answer (`Shelf.answer`) loaded, in load order: what a later run carries (`pinned`)."""
    return _LOADED.findall(said or "")

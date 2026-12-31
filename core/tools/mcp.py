"""The plugins of the store, as tools the owned loop can offer and call.

Offered from the console's files (`core.plugins.adapters.policystore`): every tool the room offers minus those
turned off, with the server's own description and schema, plus `required` for card arguments.
Nothing here decides: the sentinel does, asked in `core.agent.gate` under `mcp__<plugin>__<tool>`. This module
offers, starts a room for the gate's boot id, and runs a call on its ticket. A plugin that will not start
costs its own tools only.
"""

from __future__ import annotations

import contextlib
import difflib
import functools
import threading
from collections.abc import Collection, Mapping, Sequence
from dataclasses import replace
from typing import Any

import jsonschema

from core.plugins.adapters import checked
from core.plugins.adapters import hostd as hostd_doors
from core.plugins.adapters import policystore
from core.plugins.adapters.policystore import Plugin, PolicyStore
from core.plugins.domain import accountarg, block, origin
from core.plugins.domain.canonical import SpecError
from core.plugins.domain.settings import Posture
from core.plugins.domain.workload_spec import SESSION_CHAT, Direction
from core.plugins.ports import StoreError
from core.rooms.domain.ticket import wire_name
from core.runs.record import ToolResult
from core.sandbox.rooms import RoomsBroker
from core.security import capability
from core.security import turn as turn_mod
from core.spaces.domain.reach import Reach
from core.tools import coerce, discovery, folders, registry
from core.tools.mcp_session import Failure, McpUnavailable, NotRecorded, RoomSession
from core.workload import describe, invisible

__all__ = ["Attached", "attach", "SPEC_SOURCE", "SEARCH", "SEARCH_SPEC", "SEARCH_TOOL", "reads_by_plugin", "reader_offer", "offered_schema", "plugin_tool_names", "WHOLE_DISK"]

#: `function.description` for a tool advertised without one: a model told the name is all there is asks, not
#: guesses.
NO_DESCRIPTION = "(this server advertises no description for this tool)"
#: How a `bash-no-folders` refusal of a whole-disk `find /` says it named no folder: the chat's note (`OffNote.tsx`, `WHOLE_DISK`) reads it.
WHOLE_DISK = "a search of the whole disk"

#: Where a spec in the loop's tool list came from, for a reader of the assembled list.
SPEC_SOURCE = "mcp"

#: The tool that finds the rest, offered only while the run holds some back (`Attached.defer`). Its
#: description carries the catalogue (`core.tools.discovery`); this spec is the one without it.
SEARCH = discovery.SEARCH
SEARCH_SPEC: dict[str, Any] = {"type": "function", "source": SPEC_SOURCE, "function": discovery.search_function("")}


def _search(arguments: dict, ctx: registry.ToolContext) -> ToolResult:
    """`SEARCH`, answered by the run's plugins (`ctx.rooms`, `Attached.find`). Nothing to cite: it answers with tool names."""
    return ToolResult(ctx.rooms.find(arguments))


#: `SEARCH` as the loop's tool record: it only reads, and is not parallel-safe, because it adds to the run's tool list as it answers.
SEARCH_TOOL = registry.Tool(SEARCH, SEARCH_SPEC, _search, read_only=True, performed_by=registry.CATALOG)


#: A wire name a gateway's prefix doubled (`mcp__shim__mcp__browser__x` written without `shim__`).
_DOUBLED = "mcp__mcp__"


class Attached:
    """Every plugin this run is offered, the tools they offer, and how to call one.

    One object so the specs, the wire-name routing and one `close()` travel together through a `finally`."""

    def __init__(self) -> None:
        self.refusals: list[str] = []
        self._by_tool: dict[str, tuple[RoomSession, str]] = {}
        self._specs: dict[str, dict[str, Any]] = {}
        #: Wire names the spec seals as reads. Only these may have an answer withheld (`call`); no direction
        #: counts as a send.
        self._reads: set[str] = set()
        #: Those of them the owner has set to Allow. A read at Ask is a card whatever the tool does (the sentinel's rule), so it is not one that runs unasked.
        self._unasked: set[str] = set()
        #: Wire names a deferred run offers, in first-offered order. Only appended to, so each call's tool
        #: list starts with the last one's (`defer`). None while every tool is offered.
        self._shown: list[str] | None = None
        #: How many of `_shown` are the pins and the tools carried from earlier runs; the rest are what this run loaded, which `discovery.FOUND_CAP` bounds.
        self._pinned = 0
        self._shelf: discovery.Shelf | None = None
        self._search: dict[str, Any] = SEARCH_SPEC
        #: Each plugin's one line for the catalogue, where the product knows one: sealed in its spec at install (a registry or package plugin's) or the checked list's (`_blurbs`).
        #: A checked entry's notes for the model are on their tools instead (`_notes`).
        self._summaries: dict[str, str] = {}
        self._listed: set[str] = set()
        #: The plugins the conversation's space names (`attach(direct=...)`): offered whole, outside the
        #: catalogue, and not counted toward holding the others back.
        self._direct: set[str] = set()
        #: Plugins whose room is kept for this chat (`"session": "chat"`), and the start a load began for each (`_warm`).
        self._keeps: set[str] = set()
        self._warming: dict[str, threading.Thread] = {}
        #: Another space's plugins, only ever found (`attach(reach=...)`): never pinned, listed with their
        #: space by `SEARCH`, and every call held for the owner's tap (`core.agent.spacehold`). `_homes` is
        #: each one's space titles.
        self._away: dict[str, dict[str, Any]] = {}
        self._homes: dict[str, tuple[str, ...]] = {}
        #: Which plugins this run's chat sees (`core.spaces.domain.reach`); None for a run that keeps every plugin.
        self.reach: Reach | None = None
        #: A reader is offered its plugin's reads whole: its declaration to the sentinel names those and nothing else, `SEARCH` included.
        self.reader = False
        #: The folders the owner gave each plugin of this run (`core.tools.folders`), and the wire names of the tools its spec seals as writes.
        self._grants: dict[str, tuple[folders.Grant, ...]] = {}
        self._writes: set[str] = set()
        #: Each plugin whose room refused to start this turn, and what it said (`down_of`).
        self._refused: dict[str, str] = {}
        #: By wire name, from the checked entry: the tools a load brings with it (`load_with`), and the read run after a call (`then`, `then_of`).
        self._with: dict[str, tuple[str, ...]] = {}
        self._then: dict[str, str] = {}

    @property
    def reads(self) -> frozenset[str]:
        """The wire names of the tools the plugin's spec seals as reads, whatever the owner's position for them."""
        return frozenset(self._reads)

    @property
    def unasked_reads(self) -> frozenset[str]:
        """The wire names of the tools that only read AND stand at Allow: what runs with no card from the tool's own position. A read at Ask is
        not among them, and neither is a tool with no direction (the sentinel counts it a send)."""
        return frozenset(self._unasked)

    def tool(self, name: str) -> registry.Tool | None:
        """`name` as the loop's tool record (`core.tools.registry.Tool`): a plugin tool run in its room on the
        call's ticket, read-only when sealed a read; `SEARCH_TOOL` for `SEARCH`; else None. Never
        parallel-safe: a stranger's program."""
        if name == SEARCH:
            return SEARCH_TOOL
        if name not in self._by_tool:
            return None
        return registry.Tool(name, self._specs.get(name) or self._away.get(name), functools.partial(self._in_its_room, name),
                             read_only=name in self._reads, performed_by=registry.ROOM)

    def _spec(self, name: str) -> dict[str, Any]:
        """The spec of a tool this run offers or shelves: its own chat's, or another space's (`_away`)."""
        return self._specs.get(name) or self._away[name]

    def away_of(self, name: str) -> tuple[str, ...]:
        """The titles of the spaces whose plugin `name` is, when this run's chat does not see that plugin; empty for every other name. A call to such a tool is
        held for the owner's one tap (`core.agent.spacehold`)."""
        held = self._by_tool.get(name)
        return self._homes.get(held[0].plugin, ()) if held else ()

    @property
    def away_plugins(self) -> frozenset[str]:
        """Another space's plugins this run holds and can start a room for: `SEARCH` lists them (`defer`), and the persona says so (`core.agent.context.persona.Deferred`)."""
        return frozenset(session.plugin for wire, (session, _) in self._by_tool.items() if wire in self._away and not session.down)

    def _in_its_room(self, name: str, arguments: dict, ctx: registry.ToolContext) -> ToolResult:
        """One call of `name`, on the ticket the sentinel minted for it (`call`); a failure is a failed call, and a read the sentinel was not told of is `unrecorded`."""
        answer = self.call(name, arguments, ticket=ctx.ticket, ns=ctx.ns, span=ctx.span_id)
        return ToolResult(answer, ("unrecorded" if isinstance(answer, NotRecorded) else "exception") if isinstance(answer, Failure) else None)

    @property
    def specs(self) -> list[dict[str, Any]]:
        """The tool specs to send, but not those of a plugin that can start no room this turn: a model shown a tool it cannot
        use calls it. A deferred run sends `SEARCH` and the tools it has shown so far."""
        names = self._specs if self._shown is None else self._shown
        specs = [self._spec(name) for name in names if not self._by_tool[name][0].down]
        return specs if self._shown is None else [self._search, *specs]

    def _held_back(self) -> list[str]:
        """The wire names a deferred run could hold back: every tool of a plugin that can start a room, but those of the plugins the space names (`_direct`)."""
        return [wire for wire, (session, _) in self._by_tool.items() if wire in self._specs and not session.down and session.plugin not in self._direct]

    @property
    def space_plugins(self) -> frozenset[str]:
        """The plugins the conversation's space names (`attach(direct=...)`): offered whole, whatever else the run holds back."""
        return frozenset(self._direct)

    def fit_space(self) -> None:
        """Hold the space's plugins back with every other plugin when their schemas come to more than `discovery.SPACE_TOKENS`: a whole list is paid on every call."""
        spaced = [spec for wire, spec in self._specs.items() if self._by_tool[wire][0].plugin in self._direct]
        if discovery.schema_tokens(spaced) > discovery.SPACE_TOKENS:
            self._direct.clear()

    def should_defer(self, window: int | None) -> bool:
        """Whether the plugin tools beyond the active space's are too many to offer whole to a model with `window` (`discovery.deferred`). Never for a reader. The space's
        own plugins are offered directly and are not counted: a run whose only plugins are the space's has no `tool_search`."""
        specs = [self._specs[wire] for wire in self._held_back()]
        return not self.reader and discovery.deferred(len(specs), discovery.schema_tokens(specs), window)

    def defer(self, trail: Sequence[Sequence[tuple[str, bool]]] = (), window: int | None = None, *, hold: bool = True) -> None:
        """Offer `SEARCH`, the pins and what is loaded instead of every tool; the active space's tools lead
        the list whole.

        What the chat's runs loaded or called (`trail`) follows the pins (`discovery.pinned`), so every leg
        starts the list as the last one did. Every other tool stays callable by name. An Off tool or a plugin with no room is in none of
        this. Another space's plugins are only ever found and never pinned, so a run that holds any offers
        `SEARCH`; `hold=False` is a run whose own plugins fit, and it keeps them all whole."""
        if self.reader:
            return
        hold = hold and not (self._direct and not self.should_defer(window))   # with the space's plugins, the loop's count over every tool is only a first look: the others decide
        away = [wire for wire, (session, _) in self._by_tool.items() if wire in self._away and not session.down]
        if not hold and not away:
            return
        mine = [(wire, session.plugin) for wire, (session, _) in self._by_tool.items() if wire in self._specs and not session.down]
        held = {wire for wire, plugin in mine if hold and plugin not in self._direct}
        self._summaries = {**_blurbs(self._listed), **self._summaries}
        self._shelf = discovery.Shelf([self._shelved(wire) for wire in (*(wire for wire, _ in mine if wire in held), *away)], self._summaries, self._homes)
        self._search = {"type": "function", "source": SPEC_SOURCE, "function": discovery.search_function(self._shelf.listing(discovery.budget_of(window)))}
        folded = set(self._grants) - set(self._homes)
        pins, carried = discovery.pinned(trail, self._shelf.tools, folders=folded,
                                         writable={plugin for plugin in folded if any(not grant.read_only for grant in self._grants[plugin])})
        shelved = {tool.wire for tool in self._shelf.tools}
        carried = [wire for wire in dict.fromkeys(w for found in carried for w in (found, *self._with.get(found, ()))) if wire in shelved and wire not in pins]
        # the tools not held back (the space's, or all of the run's own when they fit) lead the list, and are not what a run found
        self._shown = [*(wire for wire, _ in mine if wire not in held), *pins, *carried]
        self._pinned = len(self._shown)

    def _shelved(self, wire: str) -> discovery.Tool:
        session, tool = self._by_tool[wire]
        spec = self._spec(wire)["function"]
        return discovery.Tool(wire, session.plugin, tool, str(spec["description"]), _params(spec["parameters"]), wire in self._reads, wire in self._writes)

    def _load(self, wire: str) -> str:
        """Append `wire` to a deferred run's list: `loaded`, `already` there, or `full` when `discovery.FOUND_CAP` tools are loaded in this run already (nothing leaves the list
        mid-run, and the pins and the tools carried from earlier calls are not this run's)."""
        if wire in self._shown:
            return "already"
        if len(self._shown) - self._pinned >= discovery.FOUND_CAP:
            return "full"
        self._shown.append(wire)
        self._warm(wire)
        for other in self._with.get(wire, ()):
            if other in self._specs or other in self._away:
                self._load(other)
        return "loaded"

    def _warm(self, wire: str) -> None:
        """A kept plugin's room starts when its first tool is loaded, while the model writes the call: one cold start a chat, early. A start that
        fails here is asked again, and said, by the call (`boot_id`). It is asked as the turn (its capability, carried into the thread), never as
        the standing bearer, so a turn with none starts nothing early; and another space's plugin starts only at its call, after the owner's tap
        (`core.agent.spacehold`), never on a search hit."""
        session, _ = self._by_tool[wire]
        turn = capability.current()
        if (not turn or self.away_of(wire) or session.plugin not in self._keeps or session.running or session.down
                or session.plugin in self._warming):
            return
        def start() -> None:
            with contextlib.suppress(Exception):
                session.boot_id()
                if session.down:                    # a Stop came while it started
                    session.release()
        self._warming[session.plugin] = thread = threading.Thread(target=capability.snapshot_with(turn).run, args=(start,), daemon=True,
                                                                  name=f"room-warm-{session.plugin}")
        thread.start()

    def wait_warm(self, name: str) -> None:
        """Wait for the start a load began for `name`'s plugin, so a call never starts a second room beside it."""
        if (thread := self._warming.get(self._by_tool[name][0].plugin)) is not None:
            thread.join()

    def find(self, arguments: dict) -> str:
        """`SEARCH`'s answer: each search's best tools (`discovery.Shelf.answer`), loaded into the list. A plugin that matched alone loads nothing. Only the tools
        this run is offered can match, so one the owner turned Off never does."""
        if self._shown is None or self._shelf is None:
            return "Every connector tool is already in your tool list."
        queries = discovery.queries_of(arguments)
        if not queries:
            return 'tool_search needs 1 to 3 short searches in `queries`, such as "gmail search inbox".'
        return self._shelf.answer(queries, self._load)

    def heal(self, name: str, arguments: object = None) -> str:
        """The words for a call to a held tool this deferred run has not listed, after loading it, when its `arguments` do not fit the schema
        just loaded (`_fits`); "" otherwise or when full, and the call goes on to the sentinel. A call that cannot be listed is not refused
        here. Another space's tool loads the same way; its call waits for the tap."""
        if (self._shown is None or name in self._shown or (name not in self._specs and name not in self._away) or self._by_tool[name][0].down
                or self._load(name) != "loaded"):
            return ""
        schema = self._spec(name)["function"]["parameters"]
        if unknown := _unknown(name, schema, arguments):
            return f"Loaded {name}; {unknown}"
        return "" if _fits(schema, arguments) else f"Loaded {name}; call it again with arguments that fit its schema."

    def then_of(self, name: str) -> str:
        """The read the checked entry runs after `name` (`then`) when this run may run it unasked: offered in this chat's space, sealed a read and at Allow; "" otherwise."""
        follow = self._then.get(name, "")
        return follow if follow in self._unasked and follow in self._specs and not self.down_of(follow) else ""

    @property
    def offered(self) -> dict[str, tuple[str, ...]]:
        """Each offered plugin with the bare names of its tools, in `specs` order: what the persona says the
        model has (`core.agent.context.persona`). Read by the same rules as `attach`, so it matches the tool
        list."""
        found: dict[str, list[str]] = {}
        for wire, (session, tool) in self._by_tool.items():
            if wire in self._specs and not session.down:
                found.setdefault(session.plugin, []).append(tool)
        return {plugin: tuple(tools) for plugin, tools in found.items()}

    def handles(self, name: str) -> bool:
        return name in self._by_tool

    def roots_of(self, name: str) -> tuple[str, ...]:
        """The folders of `name`'s plugin as its room sees them, `/mnt/notes`: none for a plugin the owner gave no folder, and for a tool this run does not hold."""
        held = self._by_tool.get(name)
        return tuple(grant.path for grant in self._grants.get(held[0].plugin, ())) if held else ()

    def spelled_bare(self, name: str, arguments: Any) -> bool:
        """Whether a call of `name` names a path with no folder in front, the others (if any) inside the folders its plugin was given (`folders.only_bare`): a refusal of it is
        the model's spelling. False for a plugin the owner gave no folders."""
        held = self._by_tool.get(name)
        given = self._grants.get(held[0].plugin, ()) if held else ()
        return bool(given) and folders.only_bare(arguments, given)

    def refusal_of(self, name: str, arguments: Mapping[str, Any]) -> tuple[str, str] | None:
        """`(rule, sentence)` for a call that names an argument its tool does not take, or cannot work on the folders this run holds,
        else None. The sentinel is not asked.

        `unknown-argument`: an argument name the tool's schema does not claim, with the nearest one (`_unknown`).
        `folder-read-only`: a sealed write naming a read-only folder (EROFS after the tap).
        `folder-not-given`: a path in no folder (`folders.outside_every`). `bash-no-folders`: a `bash` command
        naming a plugin's folder, or a `find` over the whole disk; the runner holds none of them.
        """
        if name == "bash":
            # THE CHAT'S OWN PLUGINS FIRST: a folder another space's plugin also holds is pointed at the plugin this chat has.
            given = sorted((g for held in self._grants.values() for g in held), key=lambda g: g.plugin in self._homes)
            command = str(arguments.get("command") or "")
            hit = folders.named_in(given, command)
            disk = hit is None and bool(given) and folders.searches_disk(command)
            if disk:      # `find /` searches the runner's disk, which holds none of them
                hit = given[0], ", ".join(g.path for g in given)
            if hit is None:
                return None
            grant, spot = hit
            # WHERE THE PLUGIN HOLDS IT, when the command named it any other way (`/notes`, the folder on the machine): the model's next call names the path that works.
            there = f"; {grant.plugin} holds that folder at {grant.path}" if spot not in (grant.path.rstrip("/"), grant.slot.rstrip("/")) else ""
            # A WHOLE-DISK SEARCH NAMED NO FOLDER, and says so (`WHOLE_DISK`): the chat's note under it reads this to say what the command did.
            seen = f"bash cannot see your folders, so {WHOLE_DISK} finds nothing in them ({spot})" if disk else f"bash cannot see your folders ({spot})"
            # ANOTHER SPACE'S PLUGIN is found the same way (`defer`), and the model is told its call waits for the owner (`core.agent.spacehold`).
            away = (f" It is a connector of the user's {' and '.join(self._homes[grant.plugin])} space, so a call to it waits until the user allows it."
                    if grant.plugin in self._homes else "")
            return ("bash-no-folders",
                    f"{seen}: it runs in a separate box that holds only its own /workspace. "
                    f"Use {grant.plugin}'s tools, named mcp__{grant.plugin}__..., to read or write them{there} (tool_search loads them if your list lacks them).{away}")
        held = self._by_tool.get(name)
        if held is not None and (unknown := _unknown(name, self._spec(name)["function"]["parameters"], arguments)):
            return ("unknown-argument", unknown)
        if held is None or name not in self._writes:
            return None
        given = self._grants.get(held[0].plugin, ())
        grant = folders.read_only_hit(given, arguments)
        if grant is None:
            if not (place := folders.outside_every(given, arguments)):
                return None
            plugin = held[0].plugin
            return ("folder-not-given",
                    f"{place} is in no folder {plugin} was given, so nothing was written and no approval was asked; its room holds only "
                    f"{', '.join(g.path for g in given)}. Write inside one of those, or say in one sentence that the user can give {plugin} that "
                    f"folder (Connectors, {plugin}, Access, Folders). Do not create the folder or look for another way to write it.")
        # The way out is the one the notice shows (`core.runs.notices.notice_of`, same `Grant.offered`): a
        # button when the owner may widen the folder, else the Folders setting. A path the plugin declared
        # read-only has none.
        if grant.offered:
            shown = ("Under your answer the user has been shown a button to allow changes in that folder; whether to press it is theirs to decide. Say in one "
                     "sentence that it is read-only and that the button under your answer can allow changes; do not send them to Settings")
        elif not grant.widenable:
            shown = (f"{grant.plugin} itself declared that folder read-only, so it cannot be made writable in Settings. Say in one sentence that it is "
                     f"read-only because the connector declared it so; do not send them to Settings")
        else:
            shown = (f"The user has been shown, under your answer, how to allow changes in that folder (Connectors, {grant.plugin}, Access, Folders). Say in one "
                     f"sentence that it is read-only")
        return ("folder-read-only",
                f"{grant.path} is read-only for {grant.plugin}, so nothing was written there and no approval was asked. "
                f"{shown}; do not look for another way to write it. If they allow it and ask again, try the write again.")

    def coerced(self, calls: Sequence[Any]) -> tuple[Any, ...]:
        """The model's calls, each plugin tool's unwrapped, its numbers typed and a snapshot line made its ref (`core.tools.coerce`), a
        bare-name `search_files` made recursive (`folders.recursive_pattern`) and a top-level folder name made
        the room path (`folders.into_room`), BEFORE the sentinel decides, the card shows, the ticket binds and
        the room runs it. `mcp__mcp__<plugin>__<tool>` (a gateway's own prefix, half dropped) is the tool it names when this run holds that one, another space's
        included: the renamed call meets every hold by its real name."""
        out = []
        for call in calls:
            if call.name.startswith(_DOUBLED) and call.name not in self._by_tool and (named := f"mcp__{call.name[len(_DOUBLED):]}") in self._by_tool:
                call = replace(call, name=named)
            spec = self._specs.get(call.name) or self._away.get(call.name)
            fixed = call.arguments
            if spec:
                schema = spec["function"]["parameters"]
                fixed = coerce.refs(coerce.numbers(coerce.unwrapped(fixed, schema, call.name), schema), schema)
                if self._by_tool.get(call.name, (None, ""))[1] == "search_files" and isinstance(fixed, Mapping) and "pattern" in fixed:
                    fixed = {**fixed, "pattern": folders.recursive_pattern(fixed["pattern"])}
            if (held := self._by_tool.get(call.name)) is not None:
                fixed = folders.into_room(self._grants.get(getattr(held[0], "plugin", ""), ()), fixed)
            out.append(call if fixed == call.arguments else replace(call, arguments=fixed))
        return tuple(out)

    def hosts_of(self, name: str) -> tuple[str, ...] | None:
        """The hosts the room that took the latest call of `name`'s plugin could reach, per its spec: `()` for
        no network, None when no room took the call. Ask after the call: a room is built at its first call.
        Where it could go, not what it sent."""
        held = self._by_tool.get(name)
        return held[0].reach if held else None

    def boot_id(self, name: str) -> str:
        """The boot id the room of `name`'s plugin is called by, starting the room on the first call. `McpUnavailable` says why not."""
        self.wait_warm(name)
        session, _ = self._by_tool[name]
        try:
            boot = session.boot_id()
        except McpUnavailable as exc:
            if session.down and str(exc) not in self.refusals:
                self.refusals.append(str(exc))
            if not exc.transport:
                self._refused[session.plugin] = str(exc)
            raise
        self._refused.pop(session.plugin, None)
        return boot

    def kept_room(self, name: str) -> str:
        """The kept room of `name`'s plugin this turn holds, which a pause records for its resume (`expect`); "" for any other."""
        held = self._by_tool.get(name)
        return held[0].kept_room if held else ""

    def expect(self, name: str, room: str) -> None:
        """A resumed step of `name` was approved in kept `room`: its start joins that room or starts nothing."""
        if (held := self._by_tool.get(name)) is not None and room:
            held[0].expect(room)

    def down_of(self, name: str) -> str:
        """Why `name`'s plugin cannot run a call this turn, as said when its room drifted, was stopped or refused to start; "" while it may."""
        held = self._by_tool.get(name)
        return (held[0].down or self._refused.get(held[0].plugin, "")) if held else ""

    def forget(self, name: str) -> None:
        """Let go of the room of `name`'s plugin: the sentinel no longer knows it, so the next call starts another."""
        self._by_tool[name][0].release()

    def call(self, name: str, arguments: dict, *, ticket: str = "", ns: str = "", span: str = "") -> str:
        """Run `name` on `ticket`, the sentinel's for exactly this call, in namespace `ns`; `span` is the
        call's id.

        The sentinel is told the plugin's answer before the model sees it: its strings (best effort) and its
        words. For a READ the words are not best effort: a read the sentinel was not told is withheld as
        `NotRecorded`. A non-read is shown regardless, since a send reported as failed would be sent again. A
        failure answers the span with no words. No span, no post."""
        session, tool = self._by_tool[name]
        answer = session.call(tool, arguments, ticket=ticket, ns=ns)
        plugin = name.removeprefix("mcp__").removesuffix(f"__{tool}")
        if isinstance(answer, Failure):
            if span:
                turn_mod.read_posted("plugin", "", span=span, plugin=plugin)
            return answer
        # The sentinel learns which strings are this plugin's own (E2b), under the plugin's name, which the wire name carries.
        turn_mod.answered(plugin, answer)
        if span and not turn_mod.read_posted("plugin", answer, span=span, plugin=plugin) and name in self._reads:
            return NotRecorded(turn_mod.NOT_RECORDED)
        return answer

    def stop(self) -> int:
        """A Stop: stop every room now and start none for the rest of the run. Calls after it are told so, not
        crashed. Thread-safe and idempotent. Answers how many rooms were running."""
        stopped = 0
        for session in {id(session): session for session, _ in list(self._by_tool.values())}.values():
            session.down = session.down or "the user stopped this run"
            stopped += 1 if session.running else 0
            session.release()
        return stopped

    def close(self) -> None:
        """Let every room go (a kept one runs on for its chat, any other stops) and forget every plugin. Safe twice, and from a `finally`."""
        for session in {id(session): session for session, _ in self._by_tool.values()}.values():
            session.close()
        self._by_tool, self._specs, self._away = {}, {}, {}


def plugin_tool_names(specs: Sequence[Mapping[str, Any]]) -> list[str]:
    """The wire names of the plugin tools among `specs`, in the order they are sent: what a turn was offered, by the one rule the loop's stored list (`core.runs.offered`) and `GET /tools`
    share. Ask it of an `Attached.specs` that is not deferred: a deferred run's specs are the search and the tools shown so far, and every held-back tool is still callable by name."""
    return [spec["function"]["name"] for spec in specs if spec.get("source") == SPEC_SOURCE]


def offered_schema(tool: Mapping[str, Any], requires: tuple[str, ...] | list[str] = ()) -> Mapping[str, Any]:
    """The `inputSchema` offered for `tool`: the server's own, with `requires` (the spec's `card_requires`)
    added to `required`, and without an argument whose default is the account placeholder
    (`core.plugins.domain.accountarg`). An Ask call missing one is refused before any card
    (`rulePluginArgumentMissing`), so the model must be told. Every one is an argument the tool takes, so the
    server accepts nothing new. A non-object schema is offered as the empty object."""
    schema = tool.get("inputSchema")
    if not isinstance(schema, Mapping) or not schema:      # a server's schema is a stranger's: only an object is passed on
        schema = {"type": "object", "properties": {}}
    schema = accountarg.without_account(schema)          # an argument the room fills with the owner's account is not the model's to give
    if not requires:
        return schema
    named = schema.get("required")
    named = [str(name) for name in named] if isinstance(named, list) else []
    return {**schema, "required": [*named, *(name for name in requires if name not in named)]}


def _offered(held: Plugin) -> tuple[list[Mapping[str, Any]], str]:
    """`(the advertised tools of `held` its room offers, "")`, or `([], why)` for a plugin whose files make no
    room.

    `roomspec.stored_room` decides (hostd re-derives it): a spec off its digest, naming an unadvertised tool
    or with none on makes no room. A tool needing a scope the owner's grant lacks is left out
    (`hostd_doors.room_of`)."""
    try:
        room = hostd_doors.room_of(held)
    except SpecError as exc:
        return [], str(exc)
    if not room.tools:
        return [], "what its sign-in was granted covers none of its tools that are on"
    advertised = {str(tool["name"]): tool for tool in held.tools}
    return [advertised[name] for name in room.tools], ""


def _reads(tools: list[Mapping[str, Any]], held: Plugin) -> frozenset[str]:
    """The bare names of the offered `tools` whose direction the spec seals as a read. A tool with no direction is not one: the
    sentinel counts it a send."""
    direction = dict(held.spec.directions or ())
    return frozenset(str(tool["name"]) for tool in tools if direction.get(str(tool["name"])) is Direction.READ)


def _at_allow(names: frozenset[str], held: Plugin) -> frozenset[str]:
    """Those of the bare tool `names` the owner's position for this plugin is Allow for."""
    allowed = {name for name, posture in held.settings.tools if posture is Posture.ALLOW}
    return frozenset(name for name in names if name in allowed)


def reads_by_plugin(store: PolicyStore | None = None) -> dict[str, frozenset[str]]:
    """Every plugin of the store that is whole, with the wire names of the reads it offers (none for a plugin that only writes
    or sends)."""
    store = store or policystore.files()
    found: dict[str, frozenset[str]] = {}
    for name in store.names():
        if (held := store.read(name)) is not None:
            found[name] = frozenset(wire_name(name, tool) for tool in _reads(_offered(held)[0], held))
    return found


def reader_offer(plugin: str, *, store: PolicyStore | None = None) -> frozenset[str]:
    """A reader's offer for `plugin`, by wire name: the reads it offers (an Off tool is not one); empty for a
    plugin not whole. The gate tells the sentinel the same set (`core.agent.gate.declared_for`), so shown and
    callable cannot differ."""
    return reads_by_plugin(store).get(plugin, frozenset())


def _fits(schema: object, arguments: object) -> bool:
    """Whether `arguments` is valid under the tool's own JSON Schema, read as the server wrote it (open unless it says
    `additionalProperties: false`). A schema the validator cannot read fits anything: the server is the judge of its own call."""
    try:
        validator = jsonschema.validators.validator_for(schema)
        validator.check_schema(schema)
        return validator(schema).is_valid(arguments)
    except Exception:                                                     # noqa: BLE001 — a stranger's schema never fails the turn
        return True


def _unknown(name: str, schema: object, arguments: object) -> str:
    """What the model is told of a call naming an argument the tool's schema does not claim, with the nearest name it does; "" when every name is
    claimed, or the schema takes names it does not list: as `_fits` reads it, open unless it says `additionalProperties: false`, and a
    `patternProperties` may claim any name. NAMES ONLY, never the whole schema: a stranger's schema is often wrong about types, and the server
    judges its own call."""
    if not (isinstance(schema, Mapping) and isinstance(arguments, Mapping) and isinstance(claimed := schema.get("properties"), Mapping)):
        return ""
    if schema.get("additionalProperties") is not False or schema.get("patternProperties"):
        return ""
    stranger = next((str(key) for key in arguments if key not in claimed), None)
    if stranger is None:
        return ""
    names = [str(key) for key in claimed]
    near = difflib.get_close_matches(stranger, names, n=1, cutoff=0.6)
    hint = f"; did you mean `{near[0]}`?" if near else (f"; it takes {', '.join(f'`{n}`' for n in names)}." if names else "; it takes none.")
    return f"{name} was not run and nobody was asked: no argument `{stranger}`{hint} Call it again with only the arguments its schema names."


def _params(schema: Mapping[str, Any]) -> tuple[str, ...]:
    """The argument names of a tool's schema, which a server wrote: none for a `properties` that is not an object."""
    found = schema.get("properties") if isinstance(schema, Mapping) else None
    return tuple(str(name) for name in found) if isinstance(found, Mapping) else ()


def _blurbs(names: set[str]) -> dict[str, str]:
    """The checked list's line for each of `names` that has one. A plugin from the registry or a package has its own,
    sealed at install. A list that cannot be read gives none, costing only the summary."""
    if not names:
        return {}
    try:
        return {name: found.entry.blurb for name, found in checked.load().items() if name in names and found.entry.blurb}
    except StoreError:
        return {}


def _entries() -> dict[str, block.CheckedEntry]:
    """The checked list's entries by plugin: their notes for the model ride each tool's description (`attach`), never the catalogue, which cuts a
    summary at `discovery.SUMMARY_CHARS`, drops it when tight, and is not drawn at all for a run whose plugins fit. A list that cannot be read gives none."""
    try:
        return {name: found.entry for name, found in checked.load().items()}
    except StoreError:
        return {}


def attach(*, store: PolicyStore | None = None, broker: RoomsBroker | None = None, trace_id: str = "",
           only: str | None = None, lineage: dict | None = None, without: str | None = None, direct: Collection[str] = (),
           reach: Reach | None = None, chat: str = "") -> Attached:
    """The plugins of the store this run is offered. Nothing starts until a plugin's first call.

    `only` is a READER's door: that plugin's sealed reads only (`reader_offer`); `""` offers nothing.
    `lineage` is a subagent's, sent with each room start. `without` is the plugin a turn is sent without.
    `direct` is the space's own plugins, offered whole up to `discovery.SPACE_TOKENS`. `reach` is what the chat
    sees (`core.spaces.domain.reach`): another space's plugin is only found through `SEARCH`, and every call
    to it waits for the owner's tap (`Attached.away_of`). None keeps every plugin. `chat` is set on a chat's own
    turn alone: a plugin whose spec keeps its room joins that chat's (`RoomSession`).
    """
    attached = Attached()
    attached.reader = only is not None
    attached.reach = reach
    store = store or policystore.files()
    broker = broker or RoomsBroker()
    names = tuple(name for name in store.names() if name != without)
    entries = _entries() if names else {}
    if only is not None:
        if only not in names:
            attached.refusals.append(f"{only}: not a connector this machine has, so this reader has no tools" if only
                                     else "this reader names no connector, so it has no tools")
        names = tuple(name for name in names if name == only)
    for name in names:
        held = store.read(name)
        if held is None:
            attached.refusals.append(f"{name}: it is off, because its files in the connector store are missing, torn or not from one "
                                     f"install, so none of its tools is offered")
            continue
        tools, why = _offered(held)
        reads = _reads(tools, held)
        at_allow = _at_allow(reads, held)
        tools = [tool for tool in tools if only is None or tool["name"] in reads]
        if not tools:
            attached.refusals.append(f"{name}: {why or 'none of its tools is one a reader may be offered'}, so this run is offered nothing from it")
            continue
        session = RoomSession(name, store=store, broker=broker, trace_id=trace_id, lineage=lineage, chat=chat)
        if chat and held.spec.session == SESSION_CHAT:
            attached._keeps.add(name)
        if given := folders.grants_of(name, held.spec, held.settings):
            attached._grants[name] = given
        note: dict[str, str] = {}
        if origin.recorded(held.spec.origin, name).checked:
            attached._listed.add(name)
            if (entry := entries.get(name)) is not None:
                note = dict(entry.notes)
                attached._with.update({wire_name(name, tool): tuple(wire_name(name, other) for other in others) for tool, others in entry.load_with})
                attached._then.update({wire_name(name, tool): wire_name(name, follow) for tool, follow in entry.then})
        elif held.spec.summary:
            attached._summaries[name] = held.spec.summary
        requires = dict(held.spec.card_requires or ())
        source = origin.recorded(held.spec.origin, name).text
        if source in direct or (reach is not None and reach.own(source)):
            attached._direct.add(name)
        away = reach.away(source) if reach is not None else ()
        if away:
            attached._homes[name] = away
        for tool in tools:
            wire = wire_name(name, str(tool["name"]))
            attached._by_tool[wire] = (session, str(tool["name"]))
            if dict(held.spec.directions or ()).get(str(tool["name"])) is Direction.WRITE:
                attached._writes.add(wire)
            if str(tool["name"]) in reads:
                attached._reads.add(wire)
                if str(tool["name"]) in at_allow:
                    attached._unasked.add(wire)
            (attached._away if away and only is None else attached._specs)[wire] = {
                "type": "function",
                "source": SPEC_SOURCE,
                "function": {
                    "name": wire,
                    # A listing tool of a plugin given folders names them (`folders.described`), so the model
                    # writes the room path, not the machine's. Listing tools only, so a plain turn does not
                    # pay for it.
                    # The server's words lose the invisible set and the filler (`describe.listed`); its schema the invisible set alone.
                    "description": " ".join(filter(None, (describe.listed(str(tool.get("description") or "")).strip() or NO_DESCRIPTION,
                                                          folders.described(given) if given and str(tool["name"]).startswith("list") else "",
                                                          note.get(str(tool["name"]), "")))),
                    # The server's own schema, passed through: this file cannot know what a stranger's tool
                    # accepts. The one addition is `required` (`offered_schema`).
                    "parameters": invisible.cleaned(offered_schema(tool, requires.get(str(tool["name"]), ()))),
                },
            }
    attached.fit_space()
    return attached

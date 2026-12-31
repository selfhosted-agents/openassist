"""The console's start-up migration of installed connectors to the rule that a tool that sends to people always asks (`effects.sends`).

For each whole connector this adds every send tool missing from the spec's `ask_only` (re-sealed), turns an Allow on any tool the spec now holds at Ask
back to Ask, and writes the three files again with every other position kept, one activity line per tool: "<tool> now always asks: it sends to people".

ORDER AGAINST THE SENTINEL: it runs at the console's start, after `unvouched` (whose writes a name can make sends) and ahead of any request, and the caller
then asks the sentinel to reload. A sentinel that reads first holds every `send` direction at Ask itself (`pluginfile.go`), so an Allow on one turns the
connector off with its reason; one that loaded the old spec finds settings sealed to the new one and holds the connector off (`reload_pending`) until the
reload. Neither reads an Allow as one. Idempotent: nothing to move writes and says nothing; a connector whose files are off is left as it is.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import TYPE_CHECKING

from core.plugins.domain.canonical import seal
from core.plugins.domain.effects import sends
from core.plugins.domain.settings import Posture
from core.plugins.domain.workload_spec import Direction
from core.plugins.ports import ConflictError, StoreError

if TYPE_CHECKING:
    from core.plugins.adapters.policystore import PolicyStore
    from core.plugins.ports import Changes

__all__ = ["DRAFTS", "line", "migrate"]

#: Tools a checked entry sealed as a send before drafting was a write (0.3), by the origin that sealed them: re-sealed as writes, their positions kept,
#: so an owner's Allow on drafting stays. Only these exact tools of these exact entries: a name alone never lowers a direction.
DRAFTS: Mapping[str, frozenset[str]] = MappingProxyType({"checked:google-workspace": frozenset({"draft_gmail_message"})})


def line(tool: str) -> str:
    """The line of a connector's activity for a tool that now always asks."""
    return f"{tool} now always asks: it sends to people"


def migrate(store: PolicyStore, changes: Changes, say: Callable[[str], None]) -> tuple[str, ...]:
    """The connectors that were rewritten, sorted; `say` gets a line for each, and for each that could not be."""
    done = []
    for name in store.names():
        held = store.read(name)
        if held is None or held.spec.directions is None:
            continue
        drafts = {tool for tool, how in held.spec.directions if how is Direction.SEND and tool in DRAFTS.get(held.spec.origin or "", ())}
        directions = tuple((tool, Direction.WRITE if tool in drafts else how) for tool, how in held.spec.directions)
        asked, off = set(held.spec.ask_only or ()) - drafts, set(held.spec.off_only or ())
        missing = {tool for tool, how in directions if sends(tool, how) and tool not in asked and tool not in off}
        lowered = {tool for tool, posture in held.settings.tools if posture is Posture.ALLOW and tool in asked | missing}
        if not missing and not lowered and not drafts:
            continue
        spec = dataclasses.replace(held.spec, directions=directions, ask_only=tuple(sorted(asked | missing)))
        settings = dataclasses.replace(held.settings, tools=tuple((tool, Posture.ASK if tool in lowered else posture) for tool, posture in held.settings.tools))
        lines = [*(f"{tool} is a write now: drafting never sends" for tool in sorted(drafts)), *(line(tool) for tool in sorted(missing | lowered))]
        try:
            for said in lines:                          # kept before the rename they are about: a line with no change does no harm, a change with no line does
                changes.record(name, said)
            store.install(seal(spec), held.tools, settings, rev=held.rev)
        except (ConflictError, StoreError, ValueError, OSError) as exc:
            say(f"plugins: {name}'s tools that send to people ({', '.join(sorted(missing | lowered))}) were not set to always ask: {type(exc).__name__}: {exc}")
            continue
        done.append(name)
        say(f"plugins: {name}: {', '.join(sorted(missing | lowered))} now always ask, because they send to people; every other position is kept")
    return tuple(done)

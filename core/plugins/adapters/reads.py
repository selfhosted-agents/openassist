"""Whether a plugin's tool may be read on a clock for a space's watch rule: `standing`, from the plugin's files.

The first wall for "read only": a watch rule runs a tool only if it is a read at Allow, judged from the files as they
are now. Any doubt is off with a sentence: a broken plugin, an unoffered tool, an unsealed or unlabelled direction,
a destructive label, Ask or Off (no one to tap), an unmakeable room, a missing grant scope.

The second wall is the sentinel's `space-watch` scope, admitting only declared reads. `standing` is asked by the
runner, again before a turn is minted, and a third time where the room is called.
"""

from __future__ import annotations

from core.plugins.adapters import policystore
from core.plugins.adapters.hostd import room_of
from core.plugins.domain.canonical import SpecError
from core.plugins.domain.effects import label
from core.plugins.domain.settings import Posture
from core.plugins.domain.workload_spec import Direction
from core.plugins.ports import Standing

__all__ = ["standing"]


def _how(direction: Direction | None) -> str:
    if direction is Direction.WRITE:
        return "changes something"
    if direction is Direction.SEND:
        return "can carry content out through its connector's host"
    return "it is not labelled a read"


def _off(says: str) -> Standing:
    return Standing(False, says)


def _standing(held: policystore.Plugin | None, plugin: str, tool: str) -> Standing:
    if held is None:
        return _off(f"{plugin} is not installed, or its files are not whole, so its tools cannot be read.")
    if tool not in held.spec.tools:
        return _off(f"{tool} is not one of the tools of {plugin} that you accepted.")
    direction = dict(held.spec.directions or ()).get(tool)
    if direction is not Direction.READ:
        return _off(f"{tool} is not a read ({_how(direction)}), and a watch rule only runs a read.")
    if any(label(advertised) == "destructive" for advertised in held.tools if advertised["name"] == tool):
        return _off(f"{plugin} labels {tool} destructive, so it is not run on a clock even though it is sealed as a read.")
    position = dict(held.settings.tools).get(tool)
    if position is not Posture.ALLOW:
        return _off(f"{tool} is set to {'Ask' if position is Posture.ASK else 'Off'}, and a watch rule only runs a read that is set to Allow, "
                    f"since nobody is there to tap. Set it to Allow on the {plugin} page to turn this rule on.")
    try:
        room = room_of(held)
    except SpecError as exc:
        return _off(str(exc))
    if tool not in room.tools:
        return _off(f"{tool} needs a permission that {plugin}'s sign-in was not granted, so it is off until the sign-in is made again with it.")
    return Standing(True)


def standing(store: policystore.PolicyStore, plugin: str, tool: str) -> Standing:
    """Whether `tool` of `plugin` may be read now, read from `store`. Never raises."""
    try:
        return _standing(store.read(plugin), plugin, tool)
    except (OSError, ValueError):
        return _off(f"{plugin}: its files could not be read, so its tools cannot be read.")

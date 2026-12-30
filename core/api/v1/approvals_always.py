"""`scope: always` on a plugin tool's card (`docs/specs/plugins.md`): the tap approves this call and sets the tool to Allow.

The position is written by `postures.set_posture`, the writer `PUT /plugins/{name}/tools/{tool}` calls, under the same confirm rule, and
it runs as the decision's `effect`: inside the row's transaction, after the card's fingerprint has been checked. It keeps no line of the plugin's
activity (`postures.Unrecorded`): that line is a second connection's write to the database this transaction holds, and the decided card, with who
tapped it and for which call, is the record. So a write that refuses
leaves the card pending and answers its reason, an Allow that needs `confirm` answers its warning and decides nothing, and a tap the
fingerprint refuses writes no position. The agent holds no credential that reaches the decide route.
"""

from __future__ import annotations

from collections.abc import Callable

from fastapi import HTTPException, Request

from core.api.v1 import plugins_pages
from core.api.v1.plugins_settings import refused
from core.plugins.app import postures
from core.plugins.domain.settings import Posture
from core.rooms.domain.ticket import plugin_of, wire_name
from core.security import approval_kind

__all__ = ["Unconfirmed", "allowing"]


class Unconfirmed(Exception):  # noqa: N818
    """The Allow needs the owner's `confirm`: `posture` is where the tool stands (and keeps standing), `reason` the warning."""

    def __init__(self, posture: Posture, reason: str) -> None:
        super().__init__(reason)
        self.posture, self.reason = posture, reason


def allowing(request: Request, rule: str | None, wire: str | None, *, confirm: bool) -> Callable[[], None]:
    """The `effect` of a decision on the card of the call `wire` (`mcp__<plugin>__<tool>`) held by `rule`.

    A card is a plugin tool's by its kind (`approval_kind.kind_of`) and not by the spelling of its tool column, which the agent's container can
    rewrite on a row of any rule; any other card is a 400 and decides nothing."""
    plugin = plugin_of(wire or "")
    if approval_kind.kind_of(rule, wire) != approval_kind.PLUGIN_TOOL or plugin is None or wire is None:
        raise HTTPException(400, {"error": "bad_scope", "detail": "always sets a connector tool's position, and this card is not a connector tool's call"})
    tool = wire.removeprefix(wire_name(plugin, ""))
    wired = plugins_pages.collaborators(request.app.state.openassist_db)

    def write() -> None:
        try:
            done = postures.set_posture(wired["store"], lambda: plugins_pages.listed_of(wired), plugin, tool, Posture.ALLOW, confirm=confirm)
        except postures.Refusal as exc:
            raise refused(exc) from None
        if done.warning:
            raise Unconfirmed(done.posture, done.warning)

    return write

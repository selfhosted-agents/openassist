"""Which image a start runs, and what the plugin store or the checked list says of it. The broker's `start` asks it after the policy and
before it joins the folders."""

from __future__ import annotations

from typing import TYPE_CHECKING

from core.rooms.domain.image import reference
from core.workload.spec import Refused, RoomSpec
from core.rooms.ports import Accepted, Checked, Engine, Plugins

if TYPE_CHECKING:
    from core.rooms.adapters.journal import SqliteJournal

__all__ = ["admit"]


def _is_install_room(spec: RoomSpec, listed: Checked) -> bool:
    """Whether the start is the checked entry's install room: its launch and nothing else (no host, secret). A mount is `Policy.check`'s,
    ahead of this, for every start; an install room is joined no folder (`folders` needs an accepted spec)."""
    return spec.command == listed.command and dict(spec.env) == dict(listed.env) and not (spec.hosts or spec.lan or spec.secret_names)


def admit(spec: RoomSpec, plugins: Plugins, journal: SqliteJournal, engine: Engine) -> tuple[str, str | None, Accepted | None]:
    """The key of the image this start runs, the pin its tools are held to and what the store accepted (None for an install room), or
    `Refused`. A start is admitted against the plugin store when
    its `workload` is the intact `spec.json`'s digest (and the room is then whatever hostd re-derives from it and the ticket is
    on), and otherwise against the checked list as the install room of the entry whose source digest it names, which is exactly
    that entry's launch with no host and no secret and has no pin yet. The image is named from there, never from the start, and
    it has to be one this broker holds under its own tag."""
    accepted = plugins.accepted(spec.plugin)
    if accepted is not None and accepted.workload == spec.workload:
        key, pin = accepted.image, accepted.pin
    else:
        listed = plugins.checked(spec.plugin)
        if listed is None or listed.workload != spec.workload or not _is_install_room(spec, listed):
            raise Refused("not_accepted", "the connector store holds no accepted spec of this connector at this digest, and the "
                                          "checked list has no install room that is this one")
        key, pin, accepted = listed.key or journal.built_key(listed.request) or "", None, None
    if not (key and engine.holds(reference(key))):
        raise Refused("image_not_held", "this connector is not ready on this computer yet: its page in Connectors shows whether it is "
                                         "being prepared, or how to try again")
    return key, pin, accepted

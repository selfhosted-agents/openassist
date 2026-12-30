"""A plugin's room, derived: the RoomSpec core asks the sentinel's ticket on and hostd re-derives from the same files.

The room names no image: the broker fills it from the store's pin and `RoomSpec.digest()` leaves it out. No
agent-posted field reaches a spec.

The store's room (`stored_room`) comes only from one plugin's three files: launch, egress and `lan` hosts,
secrets as files. The spec must hash to its digest, name only advertised tools, and declare no `fs`; mounts
are joined by the broker at start. Offered tools are the spec's not turned off (and within the grant). The
runtime is the owner's pick, else the spec's, and is in the ticket's digest.

The install room (`install_room`) is a checked entry's launch with no hosts or secrets, to list tools. The
tools pin is `toolspin`'s, matched by the bridge from live `tools/list` (`test_tools_pin.py`).
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from core.plugins.domain.canonical import SpecError, intact
from core.plugins.domain import grants, toolspin
from core.plugins.domain.block import SEVERAL_SERVERS, CheckedEntry, install_launch
from core.plugins.domain.launch import Launch
from core.plugins.domain.secret import Secret, SecretKind
from core.plugins.domain.settings import Posture, Settings
from core.plugins.domain.workload_spec import SESSION_CHAT, Isolation, Pins, Runtime, WorkloadSpec
from core.workload import spec as room_spec
from core.workload.lan import Lan

__all__ = ["PluginRoom", "install_room", "stored_room", "tools_pin"]

#: A placeholder `parse` accepts until the digest of the rest exists.
_UNSIGNED = "0" * 64


@dataclass(frozen=True)
class PluginRoom:
    """The room a plugin starts and the tools its spec offers: the sentinel's allow-list for the trace, and what hostd names."""

    spec: room_spec.RoomSpec
    tools: tuple[str, ...]
    #: The spec's secret layout, sent with the values; none means raw files at `/run/secrets/<name>`. Covered via `workload`.
    secrets: tuple[Secret, ...] = ()
    #: The scopes the spec seals for each tool it names some for (`WorkloadSpec.tool_scopes`), which `within` weighs a grant against.
    needs: tuple[tuple[str, tuple[str, ...]], ...] = ()

    def within(self, granted: Collection[str] | None) -> PluginRoom:
        """The same room offering only tools `granted` covers; the digest is unchanged, only the shown list narrows.

        `None` (an unknown grant) keeps every tool; none covered offers none."""
        card = {scope for row in self.secrets if row.kind is SecretKind.OAUTH for scope in row.scopes}
        left = grants.lacking(self.needs, granted, tools=self.tools, card=card)
        return replace(self, tools=tuple(tool for tool in self.tools if tool not in left)) if left else self


def tools_pin(pins: Pins) -> str:
    return toolspin.tools_pin(pins.tools)


def _room(name: str, workload: str, launch: Launch, *, hosts: Sequence[str], secrets: Sequence[str],
          runtime: str = room_spec.DEFAULT_RUNTIME, lan: Sequence[Lan] = (), keep: bool = False) -> room_spec.RoomSpec:
    try:
        spec = room_spec.parse({
            "command": [launch.command, *launch.args], "hosts": list(hosts), "env": dict(launch.env), "plugin": name,
            "workload": workload, "spec_digest": _UNSIGNED, "secret_names": list(secrets), "runtime": runtime,
            **({"lan": [entry.to_dict() for entry in lan]} if lan else {}), **({"keep": True} if keep else {})})
    except room_spec.RoomSpecError as exc:
        raise SpecError(f"{name}: its spec does not make a room ({exc})") from None
    return replace(spec, spec_digest=spec.digest())


def stored_room(spec: WorkloadSpec, tools: Sequence[Mapping[str, Any]], settings: Settings) -> PluginRoom:
    """The room for an installed plugin from its three files, or `SpecError` saying why it starts nothing."""
    name = spec.identity.name
    if not intact(spec):
        raise SpecError(f"{name}: the stored spec does not match its own digest and is not used")
    if spec.launch is None or spec.image is None or spec.tier is None or spec.capabilities is None or spec.pins is None:
        raise SpecError(f"{name}: the stored spec is not a connector's: it names no launch, image, tier, capabilities or pins")
    if spec.isolation is not Isolation.ROOM:
        raise SpecError(f"{name}: the stored spec is not for a room")
    if spec.fs:
        raise SpecError(f"{name}: its spec declares the old lane's files (`fs`), which no room is given")
    rows = spec.secrets or ()
    if spec.secrets is not None and sorted(row.name for row in rows) != sorted(spec.secret_names):
        raise SpecError(f"{name}: its secrets are not laid out by the names it lists")
    posture = dict(settings.tools)
    advertised = {str(t["name"]) for t in tools}
    if stray := sorted(set(spec.tools) - advertised):
        raise SpecError(f"{name}: its spec offers {', '.join(stray)}, which its server did not advertise")
    offered = tuple(t for t in spec.tools if posture.get(t) is not Posture.OFF)
    if not offered:
        raise SpecError(f"{name}: no tool of its spec is on, so it starts nothing")
    runtime = (settings.runtime or spec.runtime or Runtime.RUNC).value
    return PluginRoom(_room(name, spec.identity.digest, spec.launch, hosts=spec.egress, secrets=spec.secret_names, runtime=runtime, lan=spec.lan,
                            keep=spec.session == SESSION_CHAT), offered, rows,
                      spec.tool_scopes or ())


def install_room(entry: CheckedEntry, digest: str) -> PluginRoom:
    """The room listing a checked plugin's tools before install: its launch (`block.install_launch`), no hosts, secrets or tools."""
    if len(entry.block.servers) != 1:
        raise SpecError(f"{entry.name}: {SEVERAL_SERVERS}")
    (server,) = entry.block.servers
    launch = install_launch(server, next(item for item in entry.launch if item.server == server.name))
    return PluginRoom(_room(entry.name, digest, launch, hosts=(), secrets=()), ())

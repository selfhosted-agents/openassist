"""What the broker refuses, whoever asks: the allow-lists it was started with bound every room.

A room's image and folders are its plugin's, chosen by the broker, so a start naming either is refused; its network
is made from the spec's hosts, never named, and an address or private name as a host is refused.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from core.workload.egress import problem
from core.rooms.domain.folders import is_listing
from core.workload.lan import parse_list
from core.rooms.domain.probe import is_probe as is_cert_probe
from core.rooms.domain.links import is_probe
from core.rooms.domain.roomgate import is_fill
from core.workload.spec import RUNTIMES, Refused, RoomSpec

__all__ = ["ENGINE_SOCKET", "PINNED_IMAGE", "Policy"]

#: A digest-pinned image reference (a tag beside it decides nothing); the one place the shape is judged.
PINNED_IMAGE = re.compile(r"\S+@sha256:[0-9a-f]{64}")
#: Where the engine's socket is, on the host the broker's binds are paths of.
ENGINE_SOCKET = "/var/run/docker.sock"


@dataclass(frozen=True)
class Policy:
    #: Where the engine's socket is, on the host the broker's binds are paths of: a folder that is, holds or sits under it is no folder.
    engine_socket: str = ENGINE_SOCKET
    #: The busybox `bases.json` pins for the gate (`roomgate.py`): the one image whose one-shot may mount the gate volume. Empty, none may.
    gate_image: str = ""
    #: The pinned Node image whose one-shot reads an owner-network host's certificate: the one own room that may carry `lan`.
    cert_image: str = ""

    def check(self, spec: RoomSpec) -> None:
        """Raises `Refused` for the first rule the spec breaks."""
        _refuse_its_shape(spec)
        if not spec.plugin:
            raise Refused("plugin_required", "a room names the connector it runs for: its image and its roots are that connector's")
        if spec.image:
            raise Refused("image_named", "a room's image is the broker's to name, from the connector store; a start that names one is refused")
        if spec.mounts:
            raise Refused("mounts_named", "a room's folders are its connector's declared files and the owner's settings (`mounts.py`); "
                                          "a start that names one is refused")

    def check_own(self, spec: RoomSpec, probe_image: str = "") -> None:
        """A broker one-shot (`run_once`): shipped image and hosts, no plugin, ticket or secret, and mounts only for the gate
        fill, the link look, or a folder listing. Hardened like any room, image pinned by digest. `Refused` for the first
        rule broken."""
        _refuse_its_shape(spec)
        if spec.plugin or spec.workload or spec.spec_digest:
            raise Refused("own_names_plugin", "a room of the broker's own runs for no connector")
        if spec.mounts and not (is_fill(spec, self.gate_image) or is_probe(spec, probe_image) or is_listing(spec, probe_image)):
            raise Refused("own_has_mounts", "a room of the broker's own mounts nothing but the gate volume, to fill it, and read-only directories "
                                            "of the host, to look at the way to a folder or to list one")
        if spec.secret_names:
            raise Refused("own_has_secrets", "a room of the broker's own holds no secret")
        if spec.lan and not is_cert_probe(spec, self.cert_image):
            raise Refused("own_has_lan", "a room of the broker's own reaches no host of the owner's network: that is a connector's, after the owner's tap, "
                                         "and the one check that reads a pinned host's certificate")
        if not spec.image:
            raise Refused("own_image_required", "a room of the broker's own names its image: there is no connector to fill it from")
        if not PINNED_IMAGE.fullmatch(spec.image):
            raise Refused("own_image_unpinned", "a room of the broker's own has egress, so its image is pinned by @sha256:<64 hex>, never a tag")
        if not spec.command:
            raise Refused("own_command_required", "a room of the broker's own names the command it runs")


def _refuse_its_shape(spec: RoomSpec) -> None:
    """Privilege, capabilities, networks, hosts (and the entries of `lan`, held to their own rules) and a runtime the vocabulary lacks: what no room may ask for."""
    if spec.runtime not in RUNTIMES:
        raise Refused("runtime_unknown", f"a room runs under one of {', '.join(RUNTIMES)}; the engine is never handed another name")
    if spec.privileged:
        raise Refused("privileged", "a room never runs privileged")
    if spec.cap_add:
        raise Refused("capability_add", "a room is never given a capability")
    if spec.network is not None:
        if spec.network == "host" or spec.network.startswith("container:"):
            raise Refused("host_network", "a room never shares the host's or another container's network")
        raise Refused("network_not_allowed", "a room's network is made from its hosts, never named")
    for host in spec.hosts:
        found = problem(host)
        if found is not None:
            raise Refused(*found)
    try:    # the entries again, from what the spec holds and not from what the caller's parse made of them: the broker is the authority
        parse_list([entry.to_dict() for entry in spec.lan], hosts=spec.hosts, secrets=bool(spec.secret_names), ssh=True)
    except ValueError as exc:
        raise Refused("lan_refused", str(exc)) from None

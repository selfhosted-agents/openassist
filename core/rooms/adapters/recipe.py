"""What every container the broker makes is made as: the `containers.create` arguments; nothing here calls the engine.

The same hardened shape whatever the spec asks: fixed non-root user, no capabilities or new privileges, read-only
root with a small /tmp, bounded memory, processes, CPU and logs. The spec picks only the runtime (the broker checked
the engine lists it). A mount binds an existing path. Secrets are 0400 files on tmpfs-backed volumes, never env;
the shell is the image's `/bin/sh`, or the `roomgate` busybox when none was found.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from docker.types import DriverConfig, LogConfig, Mount

from core.rooms.domain import gate
from core.workload import egress
from core.workload.lan import Lan
from core.workload.layout import TMP_DIR, Delivery
from core.rooms.domain.roomgate import GATE_DIR, volume
from core.workload.spec import READ_WRITE, SECRETS_DIR, RoomSpec, Mount as Folder
from core.rooms.ports import EngineError

__all__ = ["PROXY_USER", "ROOM_GID", "ROOM_UID", "ROOM_USER", "TMP_OPTIONS", "proxy_arguments", "proxy_name", "room_arguments", "room_name", "start_failure"]

#: Every room runs as this uid:gid, which no service holds, so what it writes to a mount is no service's.
ROOM_USER = "65520:65520"
ROOM_UID, ROOM_GID = (int(part) for part in ROOM_USER.split(":"))
NAME_PREFIX, PROXY_SUFFIX = "oa-room-", "-proxy"
#: Neither the room's uid nor any service's in `deploy/uids.table`.
PROXY_USER = "65521:65521"
NO_RESOLVER = "0.0.0.0"
#: One ceiling for every room, sized for the largest server the checked list ships: the browser's Chromium peaked at 511 of 512 MiB.
MEM_LIMIT, PIDS_LIMIT, NANO_CPUS = "768m", 256, 1_000_000_000
TMP_OPTIONS = "rw,noexec,nosuid,size=64m,mode=1777"
#: `/tmp` as a volume, when a secret's file is to be put in it: the same bounds, and the mode a plain tmpfs has.
TMP_VOLUME_OPTIONS = "size=64m,noexec,nosuid,nodev,mode=1777"
#: Log options: a plugin room keeps none, a one-shot `ROOM_LOG`, a proxy `PROXY_LOG`, large enough that only megabytes a
#: second rotate unread lines away (`follower.intact` says when). Every relied-on option is named, since the daemon's
#: `log-opts` fill the rest; a daemon setting `max-buffer-size` refuses every proxy (`start_failure` names it).
ROOM_LOG = MappingProxyType({"max-size": "1m", "max-file": "1"})
PROXY_LOG = MappingProxyType({"max-size": "16m", "max-file": "2", "mode": "blocking"})
#: The secrets directory: bounded, never executable, the room's alone.
SECRETS_OPTIONS = f"size=1m,noexec,nosuid,nodev,uid={ROOM_UID},gid={ROOM_GID},mode=0500"
PROXY_MEM_LIMIT, PROXY_PIDS_LIMIT, PROXY_NANO_CPUS = "128m", 64, 500_000_000


def room_name(room: str) -> str:
    """The room's container, and its network: they are in different namespaces."""
    return NAME_PREFIX + room


def proxy_name(room: str) -> str:
    return room_name(room) + PROXY_SUFFIX


def _tmpfs_volume(target: str, options: str) -> Mount:
    return Mount(target=target, source=None, type="volume", no_copy=True,
                 driver_config=DriverConfig("local", {"type": "tmpfs", "device": "tmpfs", "o": options}))


def _gate_volume(gate_image: str) -> str:
    """The volume of the busybox `gate_image` pins. An engine given no image has no gate to mount."""
    if not gate_image:
        raise EngineError("the engine was given no gate image, so no room can stand behind the gate")
    return volume(gate_image)


def _mount(folder: Folder, gate_image: str) -> Mount:
    """A source is a bind path, or this pin's gate volume (which only its fill mounts writable); any other name would make a
    root-owned volume."""
    read_only = folder.mode != READ_WRITE
    if folder.src.startswith("/"):
        return Mount(target=folder.dst, source=folder.src, type="bind", read_only=read_only)
    if gate_image and folder.src == volume(gate_image):
        return Mount(target=folder.dst, source=folder.src, type="volume", read_only=read_only)
    raise EngineError(f"a mount's source is a path of the engine's host or the gate volume, and {folder.src!r} is neither")


def room_arguments(room: str, spec: RoomSpec, labels: dict[str, str], delivery: Delivery, gate_image: str = "") -> dict[str, Any]:
    """With hosts the room is on its network only, else none; the broker's proxy variables win over the spec's.

    `gate_image` is the pinned busybox: its volume is the one a room may mount."""
    arguments: dict[str, Any] = {
        "name": room_name(room), "labels": labels, "environment": dict(spec.env),
        "mounts": [_mount(folder, gate_image) for folder in spec.mounts],
        "user": ROOM_USER, "cap_drop": ["ALL"], "security_opt": ["no-new-privileges:true"], "privileged": False,
        "runtime": spec.runtime, "read_only": True, "tmpfs": {"/tmp": TMP_OPTIONS}, "init": True,
        "mem_limit": MEM_LIMIT, "pids_limit": PIDS_LIMIT, "nano_cpus": NANO_CPUS,
        # A plugin room keeps no log (stdout holds unstruck answers); a one-shot's capped log is how `Broker.run` reads it.
        "log_config": LogConfig(type=LogConfig.types.NONE) if spec.plugin else _log_config(), "stdin_open": bool(spec.plugin)}
    arguments["environment"].update(dict(delivery.env))
    if any(m["Type"] == "volume" and m["Target"] == TMP_DIR for m in arguments["mounts"]):
        del arguments["tmpfs"]     # a source that is no path is the gate volume, which only its fill (`roomgate.fill`) mounts, at /tmp
    if delivery.files:
        arguments["mounts"].append(_tmpfs_volume(SECRETS_DIR, SECRETS_OPTIONS))
        if delivery.under(TMP_DIR):
            arguments.pop("tmpfs", None)
            arguments["mounts"].append(_tmpfs_volume(TMP_DIR, TMP_VOLUME_OPTIONS))
        if delivery.busybox:                     # read-only, and not the image's own /gate if it has one
            arguments["mounts"].append(Mount(target=GATE_DIR, source=_gate_volume(gate_image), type="volume", read_only=True, no_copy=True))
        arguments["entrypoint"] = gate.entrypoint(delivery.busybox)
        arguments["environment"]["OPENASSIST_SECRETS_DIR"] = SECRETS_DIR
    if spec.hosts or spec.lan:
        arguments["network"] = room_name(room)
        # DNS goes nowhere: Docker answers the proxy's name, and any other name resolving would be a channel out.
        arguments["dns"] = [NO_RESOLVER]
        arguments["environment"].update(egress.proxy_env(proxy_name(room)))
    else:
        arguments["network_mode"] = "none"
    return arguments


def _log_config(options: Mapping[str, str] = ROOM_LOG) -> LogConfig:
    return LogConfig(type=LogConfig.types.JSON, config=dict(options))


def proxy_arguments(room: str, labels: dict[str, str], lan: tuple[Lan, ...] = ()) -> dict[str, Any]:
    """The proxy, hardened as a room; its root is writable only to place the ACL before start, made root-owned and read-only.

    A `lan` entry's name is pinned in its `/etc/hosts` to the address the owner tapped."""
    return {
        "name": proxy_name(room), "labels": labels, "network": room_name(room),
        **({"extra_hosts": {entry.host: entry.address for entry in lan}} if lan else {}),
        "user": PROXY_USER, "cap_drop": ["ALL"], "security_opt": ["no-new-privileges:true"], "privileged": False,
        "init": True, "mem_limit": PROXY_MEM_LIMIT, "pids_limit": PROXY_PIDS_LIMIT, "nano_cpus": PROXY_NANO_CPUS,
        "log_config": _log_config(PROXY_LOG)}


#: The engine's 400 for a daemon whose `log-opts` set `max-buffer-size`; matched on the quote-free part.
_DAEMON_BUFFER = "max-buffer-size option is only supported with"


def start_failure(failed: Exception, delivery: Delivery, gate_image: str) -> str:
    """A refused start's words: the engine's are withheld while a room has secret files; `max-buffer-size` is named in ours."""
    if _DAEMON_BUFFER in str(failed):
        return ("the engine did not start the room: Docker's own settings give its logs a buffer size (`max-buffer-size` under `log-opts`), which the room's proxy "
                "cannot use because it must log without dropping lines. Remove that option from Docker's settings and start the room again.")
    if not delivery.files:
        return f"the engine did not start the room: {failed}"
    return ("the engine did not start the room (" + (f"the busybox of the {volume(gate_image)} volume did not run: pull the connector's image again"
                                                    if delivery.busybox else "a secret's gate needs /bin/sh in the image") + ")")

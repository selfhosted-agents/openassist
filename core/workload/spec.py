"""The RoomSpec: what a caller may ask a room to be, as a closed shape.

A field the shape does not name is refused, never ignored: a caller that sent `devices` must not be told
its room has none by a broker that dropped the key. `privileged` and `cap_add` are named only so that
setting them is a named refusal (`core/rooms/domain/policy.py`). `hosts` is the whole of a room's network: the names its
smokescreen lists (`egress.py`). `runtime` is the container runtime the room asks for by name, one the broker's engine must list.
`secret_names` are vault names and never values: the spec, its digest, the audit
row and every error carry the names, and the values exist only between the vault's reply and the engine's call.
"""

from __future__ import annotations

import json
import posixpath
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from typing import Any

from core.workload import trust
from core.workload.egress import MAX_HOSTS
from core.workload.lan import Lan, parse_list as parse_lan
from core.util.fingerprint import sha256_hex

__all__ = ["DEFAULT_RUNTIME", "ENV_NAME", "MAX_SECRETS", "MODES", "NAME", "Mount", "READ_ONLY", "READ_WRITE", "RUNTIMES", "Refused", "RoomSpec",
           "SECRETS_DIR", "SECRET_NAME", "IDLE_S", "RoomSpecError", "parse"]

#: A room asked nothing this long is stopped by the broker's sweep, a room kept for its chat (`keep`) too; a card for a step in a kept room closes then.
IDLE_S = 600.0

#: A workload's or a server's name. The schema's twin is pinned in `tests/contract/test_workload_spec_schema.py`.
NAME = r"[a-z0-9][a-z0-9-]{0,63}"

ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}")
#: The spellings of a mount's mode, the plugin store's own (`FsMode`, which imports this module, so it cannot be read here:
#: `test_the_rooms_modes_are_the_plugin_stores`).
READ_ONLY, READ_WRITE = "ro", "rw"
MODES = (READ_ONLY, READ_WRITE)
#: The grammar of a secret's name, here and in a WorkloadSpec (`workload_spec.SECRET` is this pattern); hostd's route takes it and a
#: vault slug's wider 64.
SECRET_NAME = re.compile(r"[a-z][a-z0-9_.-]{0,31}")
MAX_SECRETS = 16
#: Where a secret is in the room unless its layout says otherwise, as `<dir>/<name>`; the shim finds them from `OPENASSIST_SECRETS_DIR`.
SECRETS_DIR = "/run/secrets"
#: What a room may ask to run under: the plugin store's `Runtime` and the contract's enum are these three
#: (`tests/rooms/test_runtime.py`). Which one a room gets is its caller's to name and the engine's list to allow, never a mapping here.
RUNTIMES = ("runc", "runsc", "kata")
DEFAULT_RUNTIME = "runc"
_DIGEST = re.compile(r"[0-9a-f]{64}")
FIELDS = ("image", "command", "mounts", "network", "hosts", "env", "privileged", "cap_add", "plugin", "workload",
          "spec_digest", "secret_names", "runtime", "lan", "keep")


class Refused(Exception):  # noqa: N818
    """A spec the policy will not start. `code` is the machine-readable reason."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class RoomSpecError(ValueError):
    """The request is not a RoomSpec. The message names the field and never echoes a value: an
    environment value may be a secret."""


@dataclass(frozen=True)
class Mount:
    src: str
    dst: str
    mode: str = READ_ONLY


@dataclass(frozen=True)
class RoomSpec:
    #: The broker's own to name, so a plugin's room is asked for with none (`digest` leaves it out) and the image is filled
    #: from the broker's list of the plugin's images.
    image: str = ""
    command: tuple[str, ...] = ()
    mounts: tuple[Mount, ...] = ()
    #: A room's network is the broker's to make, so any name here is refused; `hosts` is what it may reach.
    network: str | None = None
    #: Exact hostnames, sorted and without repeats so one set of hosts is one digest. Empty is no network at all.
    hosts: tuple[str, ...] = ()
    env: dict[str, str] = field(default_factory=dict)
    privileged: bool = False
    cap_add: tuple[str, ...] = ()
    #: The plugin this room runs and the digest of its accepted spec, which hostd checks against the stored instance;
    #: and the digest the sentinel's ticket is on: `digest()` of the rest of this spec, which the broker recomputes for
    #: the start it is asked to perform. All three are required with `secret_names`.
    plugin: str = ""
    workload: str = ""
    spec_digest: str = ""
    #: Vault names, sorted and without repeats. Each is a 0400 file on the room's tmpfs (`layout.py`), and the room's command
    #: starts only once they are there.
    secret_names: tuple[str, ...] = ()
    #: One of `RUNTIMES`, passed to the engine by name. It is in the digest, so a ticket buys one runtime.
    runtime: str = DEFAULT_RUNTIME
    #: Hosts of the owner's own network this room may reach, each pinned to an address and port (`lan.py`): allowed in this room's own proxy
    #: alone, and in the digest (so a ticket buys these and no others) only when there are any, so every other room keeps its digest.
    lan: tuple[Lan, ...] = ()
    #: The room outlives a turn and is joined by its chat's next one (the block's `"session": "chat"`, `app/broker.py`). In the digest only when set.
    keep: bool = False

    def digest(self) -> str:
        """sha256 of the canonical JSON: key order and spacing cannot change it, so two requests for
        one room have one digest. It leaves out `spec_digest`, which is this digest as a ticket names it, and `image` and
        `mounts`, which the broker chooses (from the plugin store and the owner's settings) and core's ticket cannot know."""
        fields = {key: value for key, value in asdict(self).items() if key not in ("spec_digest", "image", "mounts", "lan", "keep")}
        if self.keep:
            fields["keep"] = True
        if self.lan:
            fields["lan"] = [entry.to_dict() for entry in self.lan]
        canonical = json.dumps(fields, sort_keys=True, separators=(",", ":"))
        return sha256_hex(canonical)

    def as_request(self) -> dict[str, Any]:
        """The spec as a request body that `parse` reads back to this spec: JSON types, and no `image` when it names none."""
        body: dict[str, Any] = json.loads(json.dumps(asdict(self)))
        if self.lan:
            body["lan"] = [entry.to_dict() for entry in self.lan]
        else:
            del body["lan"]
        if not self.keep:
            del body["keep"]
        if not self.image:
            del body["image"]
        return body


def _strings(raw: object, where: str) -> tuple[str, ...]:
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise RoomSpecError(f"{where}: not a list of strings")
    return tuple(raw)


def _mount(raw: object) -> Mount:
    if not isinstance(raw, Mapping) or set(raw) - {"src", "dst", "mode"} or not {"src", "dst"} <= set(raw):
        raise RoomSpecError("mounts: each is an object of src, dst and an optional mode")
    src, dst, mode = raw["src"], raw["dst"], raw.get("mode", READ_ONLY)
    if not (isinstance(src, str) and isinstance(dst, str) and dst.startswith("/")):
        raise RoomSpecError("mounts: src is a string and dst an absolute path")
    where = posixpath.normpath("/" + dst.lstrip("/"))    # a leading "//" is one "/" to the engine, not to normpath
    if where == SECRETS_DIR or where.startswith(SECRETS_DIR + "/"):
        raise RoomSpecError(f"mounts: dst is not at or below {SECRETS_DIR}, where a room's secrets are and the gate waits")
    if mode not in MODES:
        raise RoomSpecError(f"mounts: mode is one of {', '.join(MODES)}")
    return Mount(src, dst, str(mode))


def _hosts(raw: object) -> tuple[str, ...]:
    names = _strings(raw, "hosts")
    if len(names) > MAX_HOSTS:
        raise RoomSpecError(f"hosts: at most {MAX_HOSTS}")
    return tuple(sorted(set(names)))


def _lan(raw: Mapping[str, Any], hosts: tuple[str, ...], secret_names: tuple[str, ...]) -> tuple[Lan, ...]:
    try:
        # a room spec is sealed from an install the console admitted: whether an `ssh` row may be there is `block.parse` and `WorkloadSpec` to say, and port 22 is held here
        return parse_lan(raw.get("lan", []), hosts=hosts, secrets=bool(secret_names), ssh=True)
    except ValueError as exc:
        raise RoomSpecError(str(exc)) from None


def _label(raw: Mapping[str, Any], key: str, pattern: re.Pattern[str]) -> str:
    value = raw.get(key, "")
    if not isinstance(value, str) or (value and not pattern.fullmatch(value)):
        raise RoomSpecError(f"{key}: not of the form {pattern.pattern}")
    return value


def _secrets(raw: Mapping[str, Any]) -> tuple[str, ...]:
    names = _strings(raw.get("secret_names", []), "secret_names")
    if len(names) > MAX_SECRETS or not all(SECRET_NAME.fullmatch(name) for name in names):
        raise RoomSpecError(f"secret_names: at most {MAX_SECRETS}, each of the form {SECRET_NAME.pattern}")
    return tuple(sorted(set(names)))


def _runtime(raw: Mapping[str, Any]) -> str:
    runtime = raw.get("runtime", DEFAULT_RUNTIME)
    if not (isinstance(runtime, str) and runtime in RUNTIMES):
        raise RoomSpecError(f"runtime: one of {', '.join(RUNTIMES)}")
    return runtime


def _env(raw: object) -> dict[str, str]:
    if not isinstance(raw, Mapping):
        raise RoomSpecError("env: not an object")
    for key, value in raw.items():
        if not (isinstance(key, str) and ENV_NAME.fullmatch(key) and isinstance(value, str)):
            raise RoomSpecError("env: names are identifiers and values are strings")
        if trust.owned(key):
            raise RoomSpecError("env: a TLS trust setting or a switch for verification, which a room's spec never sets")
    return dict(raw)


def parse(raw: Any) -> RoomSpec:
    if not isinstance(raw, Mapping):
        raise RoomSpecError("spec: not an object")
    unknown = sorted(str(key) for key in raw if key not in FIELDS)
    if unknown:
        raise RoomSpecError(f"spec: unknown field {', '.join(unknown)}")
    image = raw.get("image", "")
    if not isinstance(image, str) or ("image" in raw and not image):
        raise RoomSpecError("image: a non-empty string, or absent when the broker names it")
    mounts = raw.get("mounts", [])
    if not isinstance(mounts, list):
        raise RoomSpecError("mounts: not a list")
    network = raw.get("network")
    if network is not None and not (isinstance(network, str) and network):
        raise RoomSpecError("network: a name, or absent for none")
    privileged, keep = raw.get("privileged", False), raw.get("keep", False)
    if not (isinstance(privileged, bool) and isinstance(keep, bool)):
        raise RoomSpecError("privileged, keep: booleans")
    command, env = _strings(raw.get("command", []), "command"), _env(raw.get("env", {}))
    if raw.get("plugin") and any(trust.flag(word) for word in command):    # word 0 too: an image runs its entrypoint on the whole command
        raise RoomSpecError("command: a flag that names a TLS trust store or turns verification off, which a connector's room never runs with")
    if not command:
        raise RoomSpecError("command: a room names the command it runs; the image's own default is never relied on, and a "
                            "room whose secrets are files starts its command behind a gate")
    names = _secrets(raw)
    plugin, workload, digest = (_label(raw, "plugin", re.compile(NAME)), _label(raw, "workload", _DIGEST),
                                _label(raw, "spec_digest", _DIGEST))
    if len({bool(plugin), bool(workload), bool(digest)}) != 1 or (names and not plugin):
        raise RoomSpecError("plugin: a room that names secrets names its plugin, the digest of its accepted spec and the "
                            "digest the ticket is on")
    hosts = _hosts(raw.get("hosts", []))
    return RoomSpec(
        image=image, command=command, mounts=tuple(_mount(m) for m in mounts),
        network=None if network == "none" else network, hosts=hosts, env=env,
        privileged=privileged, cap_add=_strings(raw.get("cap_add", []), "cap_add"), plugin=plugin, workload=workload,
        spec_digest=digest,
        secret_names=names, runtime=_runtime(raw), lan=_lan(raw, hosts, names), keep=keep)

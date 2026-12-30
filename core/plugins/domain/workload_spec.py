"""A WorkloadSpec as data: the effects one workload declares and the isolation it runs in.

`contracts/workload-spec.schema.json` is the contract (`test_workload_spec_schema.py`). This parses and
prints and decides nothing.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from core.plugins.domain import slots as _slots
from core.plugins.domain.fields import choice, exact as _exact, text as _text, texts as _texts
from core.workload.spec import NAME
from core.plugins.domain.patterns import (ARGUMENT, DIGEST, HOST, ORIGIN, REF, REGISTRY_NAME, SECRET, SUMMARY, TOOL, TOOL_PIN, URL_CLASS, VERSION)
from core.plugins.domain.namespace import NAMESPACE, NAMESPACE_PATH, Namespace, ReadMode, WriteMode, parse as _namespaces
from core.plugins.domain.image import IMAGE_DIGEST, IMAGE_REF, PIN, Image, ImageKind
from core.plugins.domain.launch import Launch, one as _one_launch
from core.plugins.domain.secret import SCOPE, Secret, parse_rows as _secret_rows
from core.workload.lan import Lan, parse_list as _lan_rows

__all__ = [
    "WorkloadType", "Trust", "Isolation", "FsMode", "ScopeKind", "Identity", "FsEntry", "Scope",
    "ReadMode", "WriteMode", "Namespace", "Pins", "WorkloadSpec", "NAME", "VERSION", "DIGEST", "TOOL",
    "TOOL_PIN", "ARGUMENT", "HOST", "SECRET", "URL_CLASS", "REF", "NAMESPACE", "NAMESPACE_PATH",
    "Tier", "Runtime", "MemoryAccess", "Capabilities", "Direction", "Image", "ImageKind", "IMAGE_DIGEST", "IMAGE_REF", "PIN",
    "Secret", "ORIGIN", "REGISTRY_NAME", "SUMMARY", "SESSION_CHAT",
]

#: The one value of a server's `session`: its room lasts the chat, not the turn.
SESSION_CHAT = "chat"

class WorkloadType(StrEnum):
    BUNDLED_MCP = "bundled-mcp"
    THIRD_PARTY_MCP = "third-party-mcp"
    CONNECTOR = "connector"
    BROWSER_ROOM = "browser-room"
    BASH_ROOM = "bash-room"
    MEMORY_NAMESPACE_POLICY = "memory-namespace-policy"


class Trust(StrEnum):
    FIRST_PARTY = "first-party"
    ADMITTED = "admitted"
    UNTRUSTED = "untrusted"


class Isolation(StrEnum):
    IN_PROCESS = "in-process"
    RUNNER = "runner"
    ROOM = "room"


class FsMode(StrEnum):
    RO = "ro"
    RW = "rw"


class ScopeKind(StrEnum):
    INSTALL = "install"
    ACCOUNT = "account"
    NAMESPACE = "namespace"
    TASK = "task"


class Tier(StrEnum):
    """How hard a plugin's room is held and how much its card asks of the owner; it never removes a posture. Laxest first: `list(Tier)` ranks."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class Runtime(StrEnum):  # weakest isolation first (a container, gVisor, a VM a room): `list(Runtime).index` ranks them
    RUNC = "runc"
    RUNSC = "runsc"
    KATA = "kata"


class MemoryAccess(StrEnum):
    """A plugin's own access to our memory routes; at P1 no room has one, so `read` and `write` are granted nothing."""

    NONE = "none"
    READ = "read"
    WRITE = "write"


class Direction(StrEnum):
    """What a tool does: a read carries no payload, a write changes something, a send carries content to the host."""

    READ = "read"
    WRITE = "write"
    SEND = "send"


def _flag(value: object, where: str) -> bool:
    if isinstance(value, bool):
        return value
    raise ValueError(f"{where}: not a boolean")


@dataclass(frozen=True)
class Identity:
    name: str
    version: str
    digest: str

    @classmethod
    def from_dict(cls, raw: object, where: str = "identity") -> Identity:
        body = _exact(raw, ("name", "version", "digest"), where)
        return cls(_text(body["name"], NAME, f"{where}.name"),
                   _text(body["version"], VERSION, f"{where}.version"),
                   _text(body["digest"], DIGEST, f"{where}.digest"))

    def to_dict(self) -> dict[str, str]:
        return {"name": self.name, "version": self.version, "digest": self.digest}


@dataclass(frozen=True)
class FsEntry:
    """A room path and the widest mode declared for it; `many` makes it a folder slot, written only when true so old digests hold."""

    path: str
    mode: FsMode
    many: bool = False

    @classmethod
    def from_dict(cls, raw: object) -> FsEntry:
        body = _exact(raw, ("path", "mode"), "fs", optional=("many",))
        path = _text(body["path"], r"/.*", "fs.path")
        if ".." in path.split("/"):
            raise ValueError("fs.path: climbs out of its root")
        if "many" in body and body["many"] is not True:
            raise ValueError("fs.many: written only when true")
        return cls(path, choice(FsMode, body["mode"], "fs.mode"), "many" in body)

    def to_dict(self) -> dict[str, Any]:
        return {"path": self.path, "mode": self.mode.value, **({"many": True} if self.many else {})}


@dataclass(frozen=True)
class Scope:
    kind: ScopeKind
    ref: str

    @classmethod
    def from_dict(cls, raw: object) -> Scope:
        body = _exact(raw, ("kind", "ref"), "scope")
        return cls(ScopeKind(body["kind"]), _text(body["ref"], REF, "scope.ref"))

    def to_dict(self) -> dict[str, str]:
        return {"kind": self.kind.value, "ref": self.ref}


@dataclass(frozen=True)
class Pins:
    """What a plugin spec was derived from: the whole manifest's digest, and every advertised tool's `(name, sha256)`,
    so a server that grows a tool is drift."""

    closure: str
    manifest: str
    tools: tuple[tuple[str, str], ...]

    @classmethod
    def from_dict(cls, raw: object) -> Pins:
        body = _exact(raw, ("closure", "manifest", "tools"), "pins")
        listed = body["tools"]
        if not isinstance(listed, list):
            raise ValueError("pins.tools: not a list")
        pairs = []
        for item in listed:
            entry = _exact(item, ("name", "sha256"), "pins.tools")
            pairs.append((_text(entry["name"], TOOL_PIN, "pins.tools.name"),
                          _text(entry["sha256"], DIGEST, "pins.tools.sha256")))
        if len({name for name, _ in pairs}) != len(pairs):
            raise ValueError("pins.tools: a tool is pinned twice")
        return cls(_text(body["closure"], DIGEST, "pins.closure"),
                   _text(body["manifest"], DIGEST, "pins.manifest"), tuple(sorted(pairs)))

    def to_dict(self) -> dict[str, Any]:
        return {"closure": self.closure, "manifest": self.manifest,
                "tools": [{"name": n, "sha256": h} for n, h in self.tools]}


@dataclass(frozen=True)
class Capabilities:
    """What a plugin reaches beyond its hosts: our memory, and the paths it is given in the room."""

    memory: MemoryAccess = MemoryAccess.NONE
    files: tuple[FsEntry, ...] = ()

    @classmethod
    def from_dict(cls, raw: object, where: str = "capabilities") -> Capabilities:
        body = _exact(raw, (), where, optional=("memory", "files"))
        files = body.get("files", [])
        if not isinstance(files, list):
            raise ValueError(f"{where}.files: not a list")
        entries = tuple(FsEntry.from_dict(f) for f in files)
        _slots.check(entries)
        return cls(choice(MemoryAccess, body.get("memory", "none"), f"{where}.memory"), entries)

    def to_dict(self) -> dict[str, Any]:
        return {"memory": self.memory.value, "files": [f.to_dict() for f in self.files]}


def _directions(raw: object) -> tuple[tuple[str, Direction], ...]:
    if not isinstance(raw, dict):
        raise ValueError("directions: not an object")
    return tuple(sorted((_text(tool, TOOL_PIN, "directions"), choice(Direction, how, "directions")) for tool, how in raw.items()))


def _per_tool(raw: object, directions: object, key: str, pattern: str) -> tuple[tuple[str, tuple[str, ...]], ...]:
    if not isinstance(raw, dict) or not isinstance(directions, dict):
        raise ValueError(f"{key}: an object beside directions")
    rows = tuple(sorted((_text(tool, TOOL_PIN, key), _texts(words, pattern, key)) for tool, words in raw.items()))
    if any(not words or tool not in directions for tool, words in rows):
        raise ValueError(f"{key}: only a tool of directions, and one that needs something")
    return rows


def _held(raw: object, directions: object, key: str) -> tuple[str, ...]:
    tools = tuple(sorted(_texts(raw, TOOL_PIN, key)))
    if not tools or not isinstance(directions, dict) or not set(tools) <= set(directions):
        raise ValueError(f"{key}: at least one tool, each a tool of directions")
    return tools


def _laid_out(raw: object, names: object) -> tuple[Secret, ...]:
    """The rows for exactly the secret names the spec lists: a schema cannot compare the two lists, so this is where they are held."""
    rows = _secret_rows(raw)
    if sorted(r.name for r in rows) != sorted(names if isinstance(names, list) else []):
        raise ValueError("secret_names: not the names of the secrets laid out")
    return rows


_PLUGIN_FIELDS = ("image", "runtime", "tier", "capabilities", "launch")
_FIELDS = ("identity", "workload_type", "trust", "isolation", "tools", "egress", "fs",
           "secret_names", "irreversible", "deny_url_classes", "caveat", "scope")


@dataclass(frozen=True)
class WorkloadSpec:
    identity: Identity
    workload_type: WorkloadType
    trust: Trust
    isolation: Isolation
    tools: tuple[str, ...]
    egress: tuple[str, ...]
    fs: tuple[FsEntry, ...]
    #: Names of vault entries; the value never appears in a spec.
    secret_names: tuple[str, ...]
    irreversible: tuple[str, ...]
    deny_url_classes: tuple[str, ...]
    caveat: str
    scope: Scope
    #: The parent this spec narrows; `None` on a root spec.
    narrows: Identity | None = None
    #: Present on a `memory-namespace-policy` and on no other type.
    namespaces: tuple[Namespace, ...] | None = None
    #: Set on a spec derived from an MCP server; `None` on any other workload.
    pins: Pins | None = None
    #: Whether what the workload returns is filtered for codes and links; written only when false.
    output_filter: bool = True
    #: Set only by a plugin of the store: what its room runs, its runtime, its card's tier and what its block asked
    #: beyond hosts. `pins.closure` is the image digest, `pins.manifest` its source's.
    image: Image | None = None
    runtime: Runtime | None = None
    tier: Tier | None = None
    capabilities: Capabilities | None = None
    #: What each advertised tool does, (tool, direction) sorted by tool, written by the console (`docs/specs/plugins.md`); the sentinel reads it and derives none.
    directions: tuple[tuple[str, Direction], ...] | None = None
    #: The arguments a card must show before an Ask call is allowed, by tool, from the block's `card_requires`; the sentinel enforces it.
    card_requires: tuple[tuple[str, tuple[str, ...]], ...] | None = None
    #: Tools no setting, card or "always" may put at Allow (the block's `ask_only`); an update that drops one is growth.
    ask_only: tuple[str, ...] | None = None
    #: Tools no setting, card, group or "always" may turn on (the block's `off_only`); the sentinel turns the plugin off if its settings do. Dropping one is growth.
    off_only: tuple[str, ...] | None = None
    #: The OAuth scopes each tool needs (the block's `scopes`): a grant that lacks one leaves the tool off (`grants.lacking`). Absent offers every tool.
    tool_scopes: tuple[tuple[str, tuple[str, ...]], ...] | None = None
    #: How the server starts, which the digest of the spec covers: the room's command and environment are this and nothing else.
    launch: Launch | None = None
    #: Where each secret sits in the room, its file and exported variable, under the digest; `None` on old specs (raw files).
    secrets: tuple[Secret, ...] | None = None
    #: Where the install came from, under the digest; `None` on old specs (checked list only).
    origin: str | None = None
    #: Owner-network hosts the room may reach, each pinned to an address and accepted by tap; written only when present.
    lan: tuple[Lan, ...] = ()
    #: The server's own cleaned one-line purpose, under the digest, when there is one; checked plugins use the list's blurb.
    summary: str = ""
    #: `SESSION_CHAT` when the block says its room lasts the chat (`RoomSpec.keep`); under the digest, written only when set.
    session: str = ""

    @property
    def kept(self) -> bool:
        """Whether its room lasts the chat (`session: chat`)."""
        return self.session == SESSION_CHAT

    @classmethod
    def from_dict(cls, raw: object) -> WorkloadSpec:
        body = _exact(raw, _FIELDS, "spec", optional=("narrows", "namespaces", "pins", "output_filter", "directions", "card_requires",
                                                      "tool_scopes", "ask_only", "off_only", "secrets", "origin", "lan", "summary", "session",
                                                      *_PLUGIN_FIELDS))
        origin = _text(body["origin"], ORIGIN, "origin") if "origin" in body else None
        if origin is not None and origin.startswith("checked:") and origin != f"checked:{Identity.from_dict(body['identity']).name}":
            raise ValueError("origin: a connector of the checked list is the list's entry of its own name")
        fs = body["fs"]
        if not isinstance(fs, list):
            raise ValueError("fs: not a list")
        kind = WorkloadType(body["workload_type"])
        if (kind is WorkloadType.MEMORY_NAMESPACE_POLICY) != ("namespaces" in body):
            raise ValueError("namespaces: required by a memory-namespace-policy and by no other type")
        return cls(
            identity=Identity.from_dict(body["identity"]),
            workload_type=kind,
            trust=Trust(body["trust"]),
            isolation=Isolation(body["isolation"]),
            tools=_texts(body["tools"], TOOL, "tools"),
            egress=_texts(body["egress"], HOST, "egress"),
            fs=tuple(FsEntry.from_dict(e) for e in fs),
            secret_names=_texts(body["secret_names"], SECRET, "secret_names"),
            irreversible=_texts(body["irreversible"], TOOL, "irreversible"),
            deny_url_classes=_texts(body["deny_url_classes"], URL_CLASS, "deny_url_classes"),
            caveat=_text(body["caveat"], r".+", "caveat"),
            scope=Scope.from_dict(body["scope"]),
            narrows=(Identity.from_dict(body["narrows"], "narrows")
                     if "narrows" in body else None),
            namespaces=_namespaces(body["namespaces"]) if "namespaces" in body else None,
            pins=Pins.from_dict(body["pins"]) if "pins" in body else None,
            output_filter=_flag(body.get("output_filter", True), "output_filter"),
            image=Image.from_dict(body["image"]) if "image" in body else None,
            runtime=choice(Runtime, body["runtime"], "runtime") if "runtime" in body else None,
            tier=choice(Tier, body["tier"], "tier") if "tier" in body else None,
            capabilities=Capabilities.from_dict(body["capabilities"]) if "capabilities" in body else None,
            directions=_directions(body["directions"]) if "directions" in body else None,
            card_requires=_per_tool(body["card_requires"], body.get("directions"), "card_requires", ARGUMENT) if "card_requires" in body else None,
            tool_scopes=_per_tool(body["tool_scopes"], body.get("directions"), "tool_scopes", SCOPE) if "tool_scopes" in body else None,
            ask_only=_held(body["ask_only"], body.get("directions"), "ask_only") if "ask_only" in body else None,
            off_only=_held(body["off_only"], body.get("directions"), "off_only") if "off_only" in body else None,
            launch=_one_launch(body["launch"]) if "launch" in body else None,
            secrets=_laid_out(body["secrets"], body["secret_names"]) if "secrets" in body else None,
            origin=origin,
            lan=_lan_rows(body["lan"], hosts=_texts(body["egress"], HOST, "egress"), secrets=bool(body["secret_names"]), ssh=origin is None or origin.startswith("checked:")) if "lan" in body else (),
            summary=_text(body["summary"], SUMMARY, "summary") if "summary" in body else "",
            session=_text(body["session"], SESSION_CHAT, "session") if "session" in body else "",
        )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "identity": self.identity.to_dict(), "workload_type": self.workload_type.value,
            "trust": self.trust.value, "isolation": self.isolation.value, "tools": list(self.tools),
            "egress": list(self.egress), "fs": [e.to_dict() for e in self.fs],
            "secret_names": list(self.secret_names), "irreversible": list(self.irreversible),
            "deny_url_classes": list(self.deny_url_classes), "caveat": self.caveat,
            "scope": self.scope.to_dict(),
        }
        if self.narrows is not None:
            out["narrows"] = self.narrows.to_dict()
        if self.namespaces is not None:
            out["namespaces"] = [n.to_dict() for n in self.namespaces]
        if self.pins is not None:
            out["pins"] = self.pins.to_dict()
        if not self.output_filter:
            out["output_filter"] = False
        for key in _PLUGIN_FIELDS:
            value = getattr(self, key)
            if value is not None:
                out[key] = value.value if isinstance(value, StrEnum) else value.to_dict()
        return {**out, **self._recorded()}

    def _recorded(self) -> dict[str, Any]:
        """What the install wrote beside the plugin fields (directions, card and Ask rules, tool scopes, secret layout, origin, lan, summary), each only when set."""
        out: dict[str, Any] = {}
        if self.directions is not None:
            out["directions"] = {tool: how.value for tool, how in self.directions}
        if self.card_requires is not None:
            out["card_requires"] = {tool: list(arguments) for tool, arguments in self.card_requires}
        if self.tool_scopes is not None:
            out["tool_scopes"] = {tool: list(scopes) for tool, scopes in self.tool_scopes}
        if self.ask_only is not None:
            out["ask_only"] = list(self.ask_only)
        if self.off_only is not None:
            out["off_only"] = list(self.off_only)
        if self.secrets is not None:
            out["secrets"] = [row.to_dict() for row in self.secrets]
        if self.origin is not None:
            out["origin"] = self.origin
        if self.lan:
            out["lan"] = [entry.to_dict() for entry in self.lan]
        return {**out, **{key: value for key, value in (("summary", self.summary), ("session", self.session)) if value}}

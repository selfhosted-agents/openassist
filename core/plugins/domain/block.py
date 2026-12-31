"""The `io.openassist/permissions.json` block and a checked-list entry's fixed tier.

An author's text saying what a room is given, parsed closed: unknown keys refuse, widening fields take their
narrowest reading (exact hosts, a tool `default` only `ask`). Tier and launch are not the block's. A refusal
never echoes a value.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from core.plugins.domain.fields import choice, exact, text, texts
from core.plugins.domain.image import IMAGE_DIGEST, Image
from core.plugins.domain.launch import Launch
from core.plugins.domain.launch import parse as parse_launch
from core.plugins.domain.secret import SCOPE, Secret, SecretKind, parse_rows
from core.plugins.domain.upstream import Upstream
from core.plugins.domain.workload_spec import ARGUMENT, HOST, NAME, SESSION_CHAT, TOOL_PIN, VERSION, Capabilities, Direction, Tier
from core.workload import egress
from core.workload.spec import SECRETS_DIR
from core.workload.lan import Lan, parse_list as parse_lan

__all__ = ["BLOCK_VERSION", "CHECKED_TOOL_KEYS", "PACKAGE_DIRECTIONS", "RESERVED", "SERVER_KEYS", "SESSION_CHAT", "SEVERAL_SERVERS", "TOOL_DEFAULT", "TOOL_KEYS", "VERB",
           "Block", "CheckedEntry", "Direction", "Listed", "Secret", "SecretKind", "Server", "Service", "ToolRule",
           "check_name", "install_launch", "parse", "parse_entry"]

#: Why a multi-server checked entry has no install room or spec yet (after `<name>: `).
SEVERAL_SERVERS = "a connector of several servers has no install room yet"

#: Names that are `/plugins/...` routes: a plugin of one would shadow it, or be shadowed.
RESERVED = frozenset({"vault", "install", "checked", "resolve", "registry", "add", "discover"})

#: The one version of the block's format, and the one posture a block may set a tool's start at.
BLOCK_VERSION = 1
TOOL_DEFAULT = "ask"
#: The directions a plugin's own block may tighten a tool to; `read` is the checked list's word alone (`parse`).
PACKAGE_DIRECTIONS = (Direction.WRITE, Direction.SEND)
#: The keys a server of a block may hold beside `image`, and a tool's rule.
SERVER_KEYS = ("hosts", "services", "secrets", "capabilities", "tools", "lan", "session")
TOOL_KEYS = ("direction", "default", "card_requires", "ask_only", "scopes")
#: A checked entry's tool rule may also hold the tool Off for good (`off_only`): the owner's list alone, never a package's own block.
CHECKED_TOOL_KEYS = ("direction", "default", "card_requires", "ask_only", "off_only", "scopes")

#: A blurb is one line of 1 to 160 characters with no control, line or paragraph separator in it.
BLURB = r"[^\x00-\x1f\x7f-\x9f\u2028\u2029]{1,160}"
#: A tool's note for the model: one line, up to two sentences.
NOTE = r"[^\x00-\x1f\x7f-\x9f\u2028\u2029]{1,320}"
#: A tool's verb for the mark and the chat's live line, as the owner reads it ("Searching your mail"): 3 to 40 letters, digits, spaces, hyphens and apostrophes, a capital first. The reader also needs its first word to end "ing".
VERB = r"[A-Z][A-Za-z0-9' -]{2,39}"
#: The words that say a tool reads: only the verb of a tool the block seals to read uses one (a tool with no direction counts as a write), so the mark never says a change is a look.
READING = ("Reading", "Searching", "Looking", "Checking", "Listing", "Finding")
#: An example ask the installed plugin's card shows: one plain line of 1 to 100 characters, and one or two of them.
EXAMPLE = r"[^\x00-\x1f\x7f-\x9f\u2028\u2029]{1,100}"
MAX_EXAMPLES = 2


@dataclass(frozen=True)
class Service:
    provider: str
    scopes: tuple[str, ...]


@dataclass(frozen=True)
class ToolRule:
    name: str
    direction: Direction | None = None
    default: str | None = None
    #: Arguments a card must show, so that a draft names its recipient.
    card_requires: tuple[str, ...] = ()
    #: The list holds this tool at Ask for good: no card, setting or "always" makes it Allow (`postures.set_posture`, `effects.chosen`). Off stays the owner's.
    ask_only: bool = False
    #: The OAuth scopes the tool needs, each one the card asks for: a grant that lacks one leaves the tool off (`grants.lacking`). None named is a tool that needs no scope of the card's.
    scopes: tuple[str, ...] = ()
    #: The checked list holds the tool Off for good; the sentinel turns the plugin off if settings ever say
    #: otherwise. For tools whose answers could carry what the room holds.
    off_only: bool = False


@dataclass(frozen=True)
class Server:
    name: str
    image: Image
    hosts: tuple[str, ...] = ()
    services: tuple[Service, ...] = ()
    secrets: tuple[Secret, ...] = ()
    capabilities: Capabilities = Capabilities()
    tools: tuple[ToolRule, ...] = ()
    #: Hosts of the owner's own network this server's room may reach, each pinned to an address (`core.workload.lan`). The name rule on `hosts` stays.
    lan: tuple[Lan, ...] = ()
    #: `SESSION_CHAT`, or "" for a room per turn.
    session: str = ""


@dataclass(frozen=True)
class Block:
    servers: tuple[Server, ...]


@dataclass(frozen=True)
class CheckedEntry:
    """An entry of `config/plugins/checked/`: block, launch, fixed tier, and the version or digest checked.

    `tier` is what the risk profile should compute (`test_risk.py`); cards and rooms use the computed one."""

    name: str
    tier: Tier
    block: Block
    launch: tuple[Launch, ...]
    version: str = ""
    digest: str = ""
    upstream: Upstream | None = None
    #: The list's one plain sentence about the plugin, excluded from `source_digest`, so rewording moves no pin.
    blurb: str = ""
    #: `(tool, line)` for the model alone, on that tool's description (`core.tools.mcp._notes`): how to use it, never shown to the owner. Not checked either.
    notes: tuple[tuple[str, str], ...] = ()
    #: `(tool, tools)`: a deferred run that loads the tool loads these with it (`core.tools.mcp.Attached`).
    load_with: tuple[tuple[str, tuple[str, ...]], ...] = ()
    #: `(tool, read)`: the read run after the tool, on its own ticket, its answer joined to the tool's (`core.agent.dispatch`).
    then: tuple[tuple[str, str], ...] = ()
    #: One or two things to ask once it is installed, shown on its card. Fictional and generic; not checked, so rewording moves no pin.
    examples: tuple[str, ...] = ()
    #: `(tool, verb)`: what the mark and the chat say while the tool runs (`core.tools.doing`). Reviewed text on the checked list alone; not checked, so rewording moves no pin.
    verbs: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Listed:
    """A source an install room is admitted from: an entry of the checked list, or one the console made from a registry record."""

    entry: CheckedEntry
    #: The digest of the source: the hash of the entry as it is written, which is not the `digest` an entry pins its image at.
    source_digest: str
    #: The entry as it is written, which a staged source (`adapters/pending.py`) records so that the room is admitted on the same digest.
    raw: Mapping[str, Any]
    #: Why it cannot be installed yet, in words, when the owner's lab file does not name it (`core/lab.py`); empty when it can. The entry's own `lan` is then the rows the file named.
    setup: str = ""


def check_name(name: object) -> str:
    """A plugin's name: a workload's, and not a route's."""
    text(name, NAME, "name")
    if name in RESERVED:
        raise ValueError(f"name: {name} is reserved for a route")
    return str(name)


def _rows(raw: object, parse_row: Callable[[object], Any], where: str) -> tuple[Any, ...]:
    if not isinstance(raw, list):
        raise ValueError(f"{where}: not a list")
    return tuple(parse_row(row) for row in raw)


def _hosts(raw: object) -> tuple[str, ...]:
    names = texts(raw, HOST, "hosts")
    if len(names) > egress.MAX_HOSTS:
        raise ValueError(f"hosts: at most {egress.MAX_HOSTS}")
    for name in names:
        if refused := egress.problem(name):
            raise ValueError(f"hosts: {refused[1]}")
    return tuple(sorted(set(names)))


def _service(raw: object) -> Service:
    body = exact(raw, ("provider", "scopes"), "services")
    return Service(text(body["provider"], NAME, "services.provider"), texts(body["scopes"], SCOPE, "services.scopes"))


def _tool(name: object, raw: object, checked: bool) -> ToolRule:
    tool = text(name, TOOL_PIN, "tools")
    body = exact(raw, (), f"tools.{tool}", optional=CHECKED_TOOL_KEYS if checked else TOOL_KEYS)
    if "default" in body and body["default"] != TOOL_DEFAULT:
        raise ValueError(f"tools.{tool}.default: a block may only tighten a tool to ask; allow and off are the owner's")
    for held in ("ask_only", "off_only"):
        if held in body and body[held] is not True:
            raise ValueError(f"tools.{tool}.{held}: true, or leave it out")
    if "off_only" in body and {"default", "ask_only", "card_requires"} & set(body):
        raise ValueError(f"tools.{tool}.off_only: a tool held off is never asked about, so it takes no default, ask_only or card_requires")
    direction = choice(Direction, body["direction"], f"tools.{tool}.direction") if "direction" in body else None
    return ToolRule(tool, direction, TOOL_DEFAULT if "default" in body or "ask_only" in body else None,
                    texts(body.get("card_requires", []), ARGUMENT, f"tools.{tool}.card_requires"), "ask_only" in body,
                    texts(body.get("scopes", []), SCOPE, f"tools.{tool}.scopes"), "off_only" in body)


def _tools(raw: object, checked: bool) -> tuple[ToolRule, ...]:
    if not isinstance(raw, dict):
        raise ValueError("tools: not an object")
    return tuple(_tool(name, rule, checked) for name, rule in sorted(raw.items()))


def _server(name: object, raw: object, checked: bool) -> Server:
    body = exact(raw, ("image",), "servers", optional=SERVER_KEYS)
    secrets, hosts = parse_rows(body.get("secrets", [])), _hosts(body.get("hosts", []))
    services, tools = _rows(body.get("services", []), _service, "services"), _tools(body.get("tools", {}), checked)
    card = {scope for row in secrets if row.kind is SecretKind.OAUTH for scope in row.scopes} | {scope for row in services for scope in row.scopes}
    if body.get("session", SESSION_CHAT) != SESSION_CHAT:
        raise ValueError(f"session: {SESSION_CHAT}, or leave it out")
    for rule in tools:
        if stray := sorted(set(rule.scopes) - card):
            raise ValueError(f"tools.{rule.name}.scopes: {stray[0]} is a scope the card never asks for, so the tool could never be offered")
    return Server(
        text(name, NAME, "servers"), Image.from_dict(body["image"]), hosts, services, secrets,
        Capabilities.from_dict(body.get("capabilities", {})), tools,
        parse_lan(body.get("lan", []), hosts=hosts, secrets=bool(secrets), ssh=checked), str(body.get("session", "")))


def parse(raw: object, *, checked: bool = False) -> Block:
    """A plugin's own block may only tighten a direction to `write` or `send`; the checked list may also say
    `read`, `off_only`, and `ssh` hosts."""
    body = exact(raw, ("version", "servers"), "block")
    if type(body["version"]) is not int or body["version"] != BLOCK_VERSION:
        raise ValueError("version: 1 is the only version")
    servers = body["servers"]
    if not isinstance(servers, dict) or not servers:
        raise ValueError("servers: a non-empty object of servers by name")
    block = Block(tuple(_server(name, server, checked) for name, server in sorted(servers.items())))
    reads = [t.name for s in block.servers for t in s.tools if t.direction is not None and t.direction not in PACKAGE_DIRECTIONS]
    if reads and not checked:
        raise ValueError(f"tools.{reads[0]}.direction: a connector's block may only tighten to write or send; read is the checked list's")
    return block


def parse_entry(raw: object) -> CheckedEntry:
    body = exact(raw, ("name", "tier", "block", "launch"), "entry", optional=("version", "digest", "upstream", "blurb", "notes", "verbs", "load_with", "then", "examples"))
    if ("version" in body) == ("digest" in body):
        raise ValueError("entry.version: exactly one of version and digest")
    block, launches = parse(body["block"], checked=True), parse_launch(body["launch"])
    if {s.name for s in block.servers} != {entry.server for entry in launches}:
        raise ValueError("entry.launch: one launch for each server of the block, by the same name")
    rules = [rule for server in block.servers for rule in server.tools]
    tools = {rule.name for rule in rules}
    then = _linked(body.get("then", {}), tools, "entry.then", many=False)
    if unread := [tool for tool, (follow,) in then if follow not in {rule.name for rule in rules if rule.direction is Direction.READ}]:
        raise ValueError(f"entry.then.{unread[0]}: what follows a tool runs unasked, so the block seals it a read")
    return CheckedEntry(
        check_name(body["name"]), choice(Tier, body["tier"], "entry.tier"), block, launches,
        text(body["version"], VERSION, "entry.version") if "version" in body else "",
        text(body["digest"], IMAGE_DIGEST, "entry.digest") if "digest" in body else "",
        Upstream.from_dict(body["upstream"]) if "upstream" in body else None,
        text(body["blurb"], BLURB, "entry.blurb") if "blurb" in body else "",
        _notes(body.get("notes", {}), tools), _linked(body.get("load_with", {}), tools, "entry.load_with", many=True),
        tuple((tool, follow) for tool, (follow,) in then), _examples(body["examples"]) if "examples" in body else (),
        _verbs(body.get("verbs", {}), {rule.name: rule.direction for rule in rules}))


def _examples(raw: object) -> tuple[str, ...]:
    """The entry's example asks as written: one or `MAX_EXAMPLES` plain lines (the key is left out for none)."""
    found = texts(raw, EXAMPLE, "entry.examples")
    if not 1 <= len(found) <= MAX_EXAMPLES:
        raise ValueError(f"entry.examples: one or {MAX_EXAMPLES} lines")
    return found


def _linked(raw: object, tools: set[str], where: str, *, many: bool) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """A map from a tool of the block to a list of its tools (`many`) or one; a tool the block does not name is refused, since nothing would use it."""
    if not isinstance(raw, dict):
        raise ValueError(f"{where}: not an object")
    found = tuple((tool, texts(value if many else [value], TOOL_PIN, f"{where}.{tool}")) for tool, value in sorted(raw.items()))
    if stray := sorted({name for tool, named in found for name in (tool, *named)} - tools):
        raise ValueError(f"{where}.{stray[0]}: a tool the block does not name")
    return found


def _notes(raw: object, tools: set[str]) -> tuple[tuple[str, str], ...]:
    """The entry's notes by tool; a note for a tool its block does not name is refused, since none would read it."""
    if not isinstance(raw, dict):
        raise ValueError("entry.notes: not an object")
    if stray := sorted(set(raw) - tools):
        raise ValueError(f"entry.notes.{stray[0]}: a tool the block does not name")
    return tuple((tool, text(line, NOTE, f"entry.notes.{tool}")) for tool, line in sorted(raw.items()))


def _verbs(raw: object, directions: Mapping[str, Direction | None]) -> tuple[tuple[str, str], ...]:
    """The entry's verbs by tool; a verb for a tool the block does not name is refused, and so is one that says a tool reads when the block does not seal it to read (no direction counts as a write)."""
    if not isinstance(raw, dict):
        raise ValueError("entry.verbs: not an object")
    if stray := sorted(set(raw) - set(directions)):
        raise ValueError(f"entry.verbs.{stray[0]}: a tool the block does not name")
    found = tuple((tool, text(line, VERB, f"entry.verbs.{tool}")) for tool, line in sorted(raw.items()))
    if unfinished := [tool for tool, line in found if not line.split(" ")[0].endswith("ing")]:
        raise ValueError(f"entry.verbs.{unfinished[0]}: its first word does not end in -ing")
    reading = {word.casefold() for word in READING}
    if lying := [tool for tool, line in found if directions[tool] is not Direction.READ and reading & {word.casefold() for word in line.split()}]:
        raise ValueError(f"entry.verbs.{lying[0]}: only a tool sealed to read is said to read")
    return found


def install_launch(server: Server, launch: Launch) -> Launch:
    """The install room's launch for `server`: its own, without variables pointing at secret files.

    An install room has no secrets, so a server told to read one at start would never list its tools. The
    console and the broker both read this, so they agree."""
    files = {row.path or f"{SECRETS_DIR}/{row.name}" for row in server.secrets}
    return replace(launch, env=tuple((name, value) for name, value in launch.env if value not in files))

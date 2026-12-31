"""The spec an install proposes for a checked entry, from the entry and the broker's report only.

Image key and tool list are the broker's facts, pinned. The tier is the caller's `risk.assess_entry`. A pure function,
so accept rebuilds the same digest.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from core.plugins.domain import toolspin
from core.plugins.domain.block import SEVERAL_SERVERS, CheckedEntry
from core.plugins.domain.canonical import SpecError, seal
from core.plugins.domain.effects import Effect, effects
from core.plugins.domain.origin import Origin
from core.plugins.domain.secret import SecretKind
from core.plugins.domain.workload_spec import Pins, Tier, WorkloadSpec

__all__ = ["propose"]


def _arguments(tool: Mapping[str, Any]) -> set[str]:
    schema = tool.get("inputSchema")
    properties = schema.get("properties") if isinstance(schema, Mapping) else None
    return set(properties) if isinstance(properties, Mapping) else set()


def _requires(entry: CheckedEntry, tools: Sequence[Mapping[str, Any]]) -> dict[str, list[str]]:
    """The card-required arguments, each one its tool takes (one it never takes would block every call)."""
    (server,) = entry.block.servers
    taken = {str(t["name"]): _arguments(t) for t in tools}
    if stray := sorted({rule.name for rule in server.tools} - taken.keys()):
        raise SpecError(f"{entry.name}: its checked entry names {', '.join(stray)}, which the server did not advertise")
    required = {rule.name: list(rule.card_requires) for rule in server.tools if rule.card_requires}
    for tool, arguments in required.items():
        if missing := sorted(set(arguments) - taken[tool]):
            raise SpecError(f"{entry.name}: its checked entry asks the card to show {', '.join(missing)} of {tool}, which {tool} does not take")
    return required


def _account(entry: CheckedEntry) -> None:
    """`{{account}}` is filled per start from an oauth grant's account; a launch using it with no oauth secret is refused."""
    (server,) = entry.block.servers
    launch = next(item for item in entry.launch if item.server == server.name)
    if any("{{account}}" in value for _, value in launch.env) and not any(row.kind is SecretKind.OAUTH for row in server.secrets):
        raise SpecError(f"{entry.name}: its launch uses {{{{account}}}}, which only an oauth secret can fill, and it holds none")


def _caveat(entry: CheckedEntry, origin: Origin) -> str:
    if origin.checked:
        came = "is on the checked list"
    elif origin.registry:
        came = f"comes from the MCP registry as {origin.name} and nothing in it was reviewed"
    elif origin.line:
        came = f"comes from the line you pasted ({origin.name}) and nothing in it was reviewed"
    else:
        came = f"comes from the package at {origin.host} (sha256 {str(origin.pin)[:12]}) and nothing in it was reviewed"
    return f"{entry.name} {came}: it runs in a room of its own with the hosts, secrets and files named here and no others."


def propose(entry: CheckedEntry, digest: str, tools: Sequence[Mapping[str, Any]], closure: str, tier: Tier,
            origin: Origin) -> tuple[WorkloadSpec, tuple[Effect, ...]]:
    """The sealed spec for `entry` over its listed `tools`, image `closure` and `tier`, plus the unsealed effects the card
    shows. `origin` is recorded. `SpecError` says why no spec can be made."""
    if len(entry.block.servers) != 1:
        raise SpecError(f"{entry.name}: {SEVERAL_SERVERS}")
    (server,) = entry.block.servers
    launch = next(item for item in entry.launch if item.server == server.name)
    _account(entry)
    try:
        pins = Pins(closure, digest, toolspin.tool_pins(tools))
    except ValueError as exc:
        raise SpecError(f"{entry.name}: {exc}") from None
    # Only the checked list vouches for a server's read-only label (`effects.direction`).
    shown = effects(tools, server.tools, tier, "checked list" if origin.checked else "package block", vouched=origin.checked)
    raw = {
        "identity": {"name": entry.name, "version": entry.version or "0", "digest": "0" * 64},
        "workload_type": "third-party-mcp", "trust": "admitted", "isolation": "room",
        "tools": [e.name for e in shown], "egress": list(server.hosts), "fs": [],
        "secret_names": sorted(row.name for row in server.secrets), "irreversible": [], "deny_url_classes": [],
        "caveat": _caveat(entry, origin), "origin": origin.text,
        "scope": {"kind": "install", "ref": entry.name}, "pins": pins.to_dict(),
        "image": server.image.to_dict(), "runtime": "runc", "tier": tier.value,
        "capabilities": server.capabilities.to_dict(), "launch": launch.to_dict(), "secrets": [row.to_dict() for row in server.secrets],
        "directions": {e.name: e.direction.value for e in shown}, "card_requires": _requires(entry, tools),
        **({"tool_scopes": {rule.name: list(rule.scopes) for rule in server.tools if rule.scopes}} if any(rule.scopes for rule in server.tools) else {}),
        # THE TOOLS HELD AT ASK FOR GOOD: the list's own, and every tool that sends to people (`effects.sends`), which no setting, card or "always" may put at Allow.
        **({"ask_only": sorted(e.name for e in shown if e.ask_only)} if any(e.ask_only for e in shown) else {}),
        **({"off_only": sorted(rule.name for rule in server.tools if rule.off_only)} if any(rule.off_only for rule in server.tools) else {}),
        **({"lan": [row.to_dict() for row in server.lan]} if server.lan else {}),
        **({"session": server.session} if server.session else {}),
        # The list's own blurb is read from the list; only a registry record's or a package's own words are sealed.
        **({"summary": entry.blurb} if entry.blurb and not origin.checked else {}),
    }
    try:
        return seal(WorkloadSpec.from_dict(raw)), shown
    except ValueError as exc:
        raise SpecError(f"{entry.name}: its tools and checked entry do not make a spec ({exc})") from None

"""Install by registry name or a pasted line, up to the entry: the record read through the edge, then the entry once the broker built it.

`read` is what preview and install share (record, inference, refusals needing no build); `listed` builds the
checked-list-shaped entry over the broker's programs, so the rest is the checked path.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from dataclasses import replace

from core.plugins.domain import describe, infer, paste, registry, registry_entry
from core.plugins.domain.block import Listed, parse_entry
from core.plugins.domain.canonical import SpecError
from core.workload.canonical import sha256_of
from core.plugins.domain.registry import ResolveError
from core.plugins.ports import Registry

__all__ = ["SOURCE_MAX", "listed", "pasted", "read", "source_of"]

#: The longest source an install takes (`POST /plugins/install`).
SOURCE_MAX = 540


def read(name: str, found: Registry, known: infer.KnownHosts, taken: Collection[str] = ()) -> tuple[registry.Resolved, infer.Inference]:
    """What `name`'s record would install and its inferred room, or `ResolveError`; `taken` are checked names it may not use."""
    registry.record_url(name)
    answer = found.record(name)
    if answer is None:
        raise ResolveError("not_found", "Nothing by that name.")
    return _room(registry.parse(name, answer), known, taken)


def pasted(text: str, taken: Collection[str] = ()) -> tuple[registry.Resolved, infer.Inference]:
    """What a pinned line in its canonical spelling would install (a pasted value never reaches a source). Its room is given no host:
    known hosts match a registry name, and a line is nobody's."""
    line = paste.pasted(text)
    if line.text != text:
        raise ResolveError("not_installable", "This line is not in the one spelling an install records: add it again from the Marketplace.")
    return _room(paste.resolved(line), infer.KnownHosts(()), taken)


def source_of(raw: str, latest: Callable[[paste.Line], str] | None = None) -> str:
    """The `line:` source for what a person pasted: its canonical spelling, its pasted values dropped, at the version `latest` looks up
    when the line names none. `ResolveError` says why it cannot be one; `Unavailable` when the lookup cannot be asked."""
    line = paste.pasted(raw)
    if not line.version and latest is not None:
        line = replace(line, version=latest(line))
    found = paste.resolved(line)
    if len(found.source) > SOURCE_MAX:
        raise ResolveError("not_installable", f"This line is longer than an install records ({SOURCE_MAX} characters once its values are dropped).")
    return found.source


def _room(server: registry.Resolved, known: infer.KnownHosts, taken: Collection[str]) -> tuple[registry.Resolved, infer.Inference]:
    try:
        inferred = infer.infer(registry.described(server), known)
    except SpecError as exc:
        raise ResolveError("not_installable", str(exc)) from None
    if (plugin := registry_entry.plugin_name(server.name)) in taken:
        raise ResolveError("not_installable", f"{plugin} is the name of a connector or a space on the checked list, so this server is not installed under it.")
    # The entry computes this again; here it only refuses early, so the preview and the install say the same before anything is built.
    registry_entry.environment(server, {row.var for row in inferred.secrets})
    return server, inferred


def listed(found: registry.Resolved, inferred: infer.Inference, bins: Mapping[str, str]) -> Listed:
    """The source for `found`, whose package the broker built and found `bins` in."""
    raw = registry_entry.entry_of(found, inferred, bins)
    said = describe.summary(found.description)
    try:
        # The record's description is the entry's blurb and no part of what is hashed or staged, as a checked entry's is not: rewording it is not another source.
        entry = parse_entry({**raw, **({"blurb": said} if said else {})})
    except ValueError as exc:
        raise ResolveError("not_installable", f"This server does not make an entry a room can be started from ({exc}).") from None
    return Listed(entry, sha256_of(raw), raw)

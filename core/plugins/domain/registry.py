"""A server of the official MCP Registry, as an install by name reads it: its `server.json`, narrowed to what a room can run.

A name resolves with one GET of `/v0.1/servers/<name>/versions/latest`, the shape the `plugin-install` job's
outbound row admits (`test_registry_resolve.py` ties them). A search finds names and installs nothing. Only
the package and variables are read; the record's words reach a person as one printable line.

Only `npm` packages at an exact version install, built by the broker from a registry-only lock. Anything else
refuses with its reason: other kinds, remote servers, other registries, version ranges, owner-only
arguments, a mismatched name, or more than one npm package.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from core.workload.canonical import sha256_of
from core.plugins.domain.describe import first_line
from core.plugins.domain.image import Image, ImageKind
from core.plugins.domain.infer import Described, Variable
from core.plugins.domain.launch import variable
from core.plugins.domain.workload_spec import REGISTRY_NAME

__all__ = ["HOST", "NAME", "NPM_REGISTRY", "SEARCH_LIMIT", "Option", "Resolved", "ResolveError", "described", "listing", "parse", "publisher_of",
           "record_url", "search_url", "source_of"]

#: The registry's host, and the only one an install by name reaches (`config/policy.json` `tool_hosts.registry_get`).
HOST = "registry.modelcontextprotocol.io"
#: `namespace/name`, each side starting with a letter or digit so that no part of it is a dot segment; the registry's own pattern, narrowed.
NAME = re.compile(REGISTRY_NAME)
#: The one npm registry a package may be named on: the lock room reaches this host alone.
NPM_REGISTRY = "https://registry.npmjs.org"
_META = "io.modelcontextprotocol.registry/official"
_ARGUMENTS_MAX = 16
_ARGUMENT = re.compile(r"[^\x00-\x1f{}]{1,256}")
#: A version with a tag after its numbers: the pin could hold it, a plugin's recorded version (`workload_spec.VERSION`) cannot.
_PRERELEASE = re.compile(r"[0-9]-")
#: Servers per search: the registry's page maximum, fixed by the sentinel's row (`limit=100`).
SEARCH_LIMIT = 100
#: What a search may be: 2 to 64 characters with no control character. Escaped whole, it is at most what the row's value admits.
_TERM = re.compile(r"[^\x00-\x1f\x7f]{2,64}")
_TERM_ESCAPED_MAX = 192


class ResolveError(Exception):
    """A name that installs nothing, and why; `code` is `bad_name`, `not_found`, `ambiguous`, `different_server`,
    `not_installable` or `bad_query`."""

    def __init__(self, code: str, sentence: str) -> None:
        super().__init__(sentence)
        self.code = code


@dataclass(frozen=True)
class Option:
    """An environment variable from the record; `value` is its fixed value (or default when required), else empty."""

    name: str
    secret: bool = False
    required: bool = False
    value: str = ""


@dataclass(frozen=True)
class Resolved:
    name: str
    version: str
    #: The server's own words, each cut to one printable line.
    title: str
    description: str
    #: `active` or `deprecated`: a deleted server resolves to nothing.
    status: str
    #: The package, at the exact version the record names: what the broker builds.
    image: Image
    #: The fixed arguments the record gives the server after its program, in order.
    arguments: tuple[str, ...]
    variables: tuple[Option, ...]
    #: sha256 of the record's server object without the registry's own bookkeeping, so a record that changed is another source.
    digest: str
    repository: str = ""
    #: A pasted line's canonical text (`paste.Line.text`), and the program uvx names; empty for a registry record.
    line: str = ""
    program: str = ""

    @property
    def source(self) -> str:
        return f"line:{self.line}" if self.line else source_of(self.name)


def source_of(name: str) -> str:
    return f"registry:{name}"


def record_url(name: str) -> str:
    """The one URL a name is read at. A name outside `NAME` is refused before any URL exists, so nothing a person typed becomes a path."""
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise ResolveError("bad_name", "A registry name is a namespace and a name, like io.github.owner/server. Nothing is searched for.")
    return f"https://{HOST}/v0.1/servers/{quote(name, safe='')}/versions/latest"


def search_url(term: str) -> str:
    """The one search URL: `term` escaped whole, at most `SEARCH_LIMIT` latest servers; a term outside `_TERM` refuses first."""
    text = term.strip() if isinstance(term, str) else ""
    escaped = quote(text, safe="")
    if not _TERM.fullmatch(text) or len(escaped) > _TERM_ESCAPED_MAX:
        raise ResolveError("bad_query", "Search the registry with 2 to 64 characters of a server's name.")
    return f"https://{HOST}/v0.1/servers?search={escaped}&limit={SEARCH_LIMIT}&version=latest"


def listing(answer: object) -> tuple[tuple[Mapping[str, Any], ...], bool]:
    """The search's records and whether more matched; entries naming no resolvable server are dropped (hits are reread by name)."""
    servers = answer.get("servers") if isinstance(answer, Mapping) else None
    if not isinstance(servers, list):
        raise ResolveError("different_server", "The registry's answer is not a list of servers.")
    found: list[Mapping[str, Any]] = []
    for item in servers[:SEARCH_LIMIT]:
        server = item.get("server") if isinstance(item, Mapping) else None
        name = server.get("name") if isinstance(server, Mapping) else None
        if isinstance(name, str) and NAME.fullmatch(name) and name not in {hit["server"]["name"] for hit in found}:
            found.append(item)
    meta = answer.get("metadata") if isinstance(answer, Mapping) else None
    return tuple(found), isinstance(meta, Mapping) and bool(meta.get("nextCursor"))


def publisher_of(name: str) -> str:
    """Who published a server, as the registry verified it: the `io.github.<account>`, else the namespace's domain read forwards."""
    labels = name.partition("/")[0].split(".")
    if len(labels) == 3 and labels[:2] == ["io", "github"]:
        return f"{labels[2]} on GitHub"
    return ".".join(reversed(labels))


def _no(why: str) -> ResolveError:
    return ResolveError("not_installable", why)


def _npm_package(server: Mapping[str, Any]) -> Mapping[str, Any]:
    raw = server.get("packages")
    packages = [p for p in raw if isinstance(p, Mapping)] if isinstance(raw, list) else []
    npm = [p for p in packages if p.get("registryType") == "npm"]
    if len(npm) > 1:
        raise ResolveError("ambiguous", "This server lists more than one npm package and nothing says which to run, so none is installed.")
    if npm:
        return npm[0]
    kinds = sorted({str(p.get("registryType")) for p in packages if isinstance(p.get("registryType"), str)})
    if kinds:
        raise _no(f"This server is published as {', '.join(kinds)}, and only an npm server installs by its name so far.")
    raise _no("This server runs elsewhere and publishes no package, so it has nothing to run in a room of yours.")


def _word(value: object) -> str | None:
    """A word a room can be started with, or `None` for none given. A word that is not one is `not_installable`."""
    if value is None or value == "":
        return None
    if not (isinstance(value, str) and _ARGUMENT.fullmatch(value)):
        raise _no("This server's fixed arguments or variables are not ones a room can be started with.")
    return value


def _arguments(package: Mapping[str, Any]) -> tuple[str, ...]:
    """The record's fixed arguments; runtime arguments and required ones with no value are never guessed. Required flags go bare."""
    if package.get("runtimeArguments"):
        raise _no("This server asks for runtime arguments (it picks its program through npx), which a room does not guess.")
    out: list[str] = []
    for raw in package.get("packageArguments") or []:
        item = raw if isinstance(raw, Mapping) else {}
        kind, flag, required = item.get("type"), item.get("name"), item.get("isRequired") is True
        value = _word(item.get("value")) or (_word(item.get("default")) if required else None)
        if kind not in ("named", "positional") or (kind == "named" and _word(flag) is None):
            raise _no("This server's fixed arguments are not ones a room can be started with.")
        if value is not None:
            out.extend([flag, value] if kind == "named" else [value])        # type: ignore[list-item]
        elif required and kind == "named" and item.get("format") == "boolean":
            out.append(flag)                                                  # type: ignore[arg-type]
        elif required:
            raise _no("This server needs an argument only you could give, which an install by name cannot ask for yet.")
    if len(out) > _ARGUMENTS_MAX:
        raise _no("This server's fixed arguments are more than a room is started with.")
    return tuple(out)


def _variables(package: Mapping[str, Any]) -> tuple[Option, ...]:
    found: dict[str, Option] = {}
    for raw in package.get("environmentVariables") or []:
        item = raw if isinstance(raw, Mapping) else {}
        try:
            name = variable(item.get("name"), "variable")
        except ValueError:
            raise _no("This server names an environment variable a room cannot set.") from None
        secret, required = item.get("isSecret", False), item.get("isRequired", False)
        if not isinstance(secret, bool) or not isinstance(required, bool) or name in found:
            raise _no("This server describes its environment variables in a form an install cannot read.")
        fixed = None if secret else _word(item.get("value")) or (_word(item.get("default")) if required else None)
        found[name] = Option(name, secret, required, fixed or "")
    return tuple(found.values())


def _image(package: Mapping[str, Any]) -> Image:
    base = package.get("registryBaseUrl")
    if base is not None and (not isinstance(base, str) or base.rstrip("/") != NPM_REGISTRY):
        raise _no("This server's package is not on the npm registry, the only one a room's build reaches.")
    transport = package.get("transport")
    if not isinstance(transport, Mapping) or transport.get("type") != "stdio":
        raise _no("This server does not speak over standard input and output, which is how a room talks to a server.")
    if package.get("runtimeHint") not in (None, "npx", "node"):
        raise _no("This server names a runtime other than Node.")
    identifier, version = package.get("identifier"), package.get("version")
    if not (isinstance(identifier, str) and identifier and isinstance(version, str)):     # an f-string would spell a number into a ref
        raise _no("This server's package has no name or version the install can read.")
    if _PRERELEASE.search(version):
        raise _no("This server's latest version is a prerelease, which an install by name does not take: a connector's version is numbers.")
    try:
        return Image.from_dict({"kind": ImageKind.NPM.value, "ref": f"{identifier}@{version}"})
    except ValueError:
        raise _no("This server's package is not named at one exact version (a range, a tag or latest is not a version to pin).") from None


def parse(name: str, answer: object) -> Resolved:
    """`answer` is what the registry said to `record_url(name)`. `ResolveError` for each way it is not a server to run."""
    server = answer.get("server") if isinstance(answer, Mapping) else None
    if not isinstance(server, Mapping) or not isinstance(server.get("version"), str) or not server["version"]:
        raise ResolveError("different_server", "The registry's answer is not the record of a server.")
    if server.get("name") != name:
        raise ResolveError("different_server", "The registry answered with another server than the one asked for, so nothing is installed.")
    meta = answer.get("_meta") if isinstance(answer, Mapping) else None
    official = meta.get(_META) if isinstance(meta, Mapping) else None
    status = official.get("status", "active") if isinstance(official, Mapping) else "active"
    if status == "deleted":
        raise _no("This server was deleted from the registry.")
    package = _npm_package(server)
    image = _image(package)
    repository = server.get("repository")
    link = repository.get("url") if isinstance(repository, Mapping) else None
    return Resolved(name, str(server["version"]), first_line({"description": server.get("title") or name}),
                    first_line({"description": server.get("description")}), "deprecated" if status == "deprecated" else "active", image,
                    _arguments(package), _variables(package), "sha256:" + sha256_of(dict(server)),
                    link if isinstance(link, str) and link.startswith("https://") and len(link) <= 200 else "")


def described(found: Resolved) -> Described:
    """What inference reads: the registry name (matched whole in `known-hosts.json`) and the variables; no hosts."""
    return Described(found.name, tuple(Variable(option.name, option.secret) for option in found.variables))

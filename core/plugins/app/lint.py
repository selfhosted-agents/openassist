"""What an author's package must be before an owner sees its card: the closed parse, the install's rules and skill
frontmatter, each failure one line naming file and field (`openassist plugins validate`).

Not checked offline: names the server lists, or what the owner's console holds. Nothing runs, reaches the
network or is written. The space parser is handed in.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from core.plugins.domain import package, tarball
from core.plugins.domain.block import SEVERAL_SERVERS, SecretKind
from core.plugins.domain.secret import Secret
from core.plugins.domain.image import PACKAGE_REGISTRIES, ImageKind, registry_of
from core.plugins.domain.package import BLOCK, Package, SpaceParser
from core.skills import frontmatter
from core.skills.registry import NAME_OK
from core.util.fingerprint import sha256_hex

__all__ = ["Problem", "Report", "check", "check_files", "refused", "rules", "summary"]

_SERVERS, _SPACE, _MANIFEST = "mcp.json", "io.openassist/space.json", "plugin.json"
_DESCRIPTION_MAX = 1024
#: The fix a parse refusal points at, by the words the closed parsers refuse with. The parsers name the file and the field; the fix is ours.
_FIXES = (
    ("not JSON this parser reads", "save it as UTF-8 JSON with no repeated key and no NaN or Infinity"),
    ("not a string of the form", "write a value that matches that form"),
    ("missing [", "add the keys named missing and remove the ones named unknown: every object is closed"),
    ("not an object", "write it as a JSON object"),
    ("not a list", "write it as a JSON list"),
    ("not one of", "use one of the values named"),
    (": missing", "add the file at the top of the package"),
    ("a block may only tighten", "leave the posture out, or write \"default\": \"ask\""),
    ("may only tighten to write or send", "use \"write\" or \"send\", or leave direction out"),
    ("one block exactly when it has servers", "ship io.openassist/permissions.json exactly when mcp.json names a server"),
    ("one entry for each server", "name the same servers in mcp.json and io.openassist/permissions.json"),
    ("neither mcp.json nor", "add mcp.json and io.openassist/permissions.json for a server, or io.openassist/space.json for a space"),
    ("a folder with no SKILL.md", "give every folder under skills/ a SKILL.md"),
    ("holds permissions.json and space.json", "move any other file out of io.openassist/"),
    ("version: 1", "write \"version\": 1"),
)
_FIX = "compare it with examples/hello-plugin, which validates clean"


@dataclass(frozen=True)
class Problem:
    """One problem: `<file>: <field>: <what is wrong> (<how to fix>)`; `field` is `(file)` for the whole file."""

    file: str
    field: str
    what: str
    fix: str

    def __str__(self) -> str:
        return f"{self.file}: {self.field}: {self.what} ({self.fix})"


@dataclass(frozen=True)
class Report:
    """What validating found: the package when it parsed (`None` when it did not), the problems, and the sha256 of the tarball read."""

    found: Package[Any] | None
    problems: tuple[Problem, ...]
    sha256: str


#: What a field holds, in words and with a right value, for a refusal that would otherwise show the parser's pattern: by the field's last key.
_FORMS = MappingProxyType({
    "hosts": ("a bare host name", "a name such as api.example.com, with no https://, port or path"),
    "ref": ("an exact image pin", "pkg@1.2.3 for npm (not latest or ^1.2.3), pkg==1.2.3 for pypi, or an oci repository such as ghcr.io/owner/image"),
    "digest": ("an image digest", "sha256: and 64 lowercase hex digits, as docker inspect prints it"),
    "name": ("a name of lowercase letters, digits and hyphens", "a name such as hello-plugin"),
    "version": ("a version", "a version such as 0.1.0"),
    "homepage": ("an https address", "an address such as https://github.com/owner/repo"),
    "repository": ("an https address", "an address such as https://github.com/owner/repo"),
    "license": ("a licence name", "a name such as MIT or Apache-2.0"),
    "icon": ("a lowercase icon name", "a name such as user"),
    "area": ("a lowercase area name", "a name such as notes"),
    "card_requires": ("an argument name of the tool", "a name such as message"),
    "tools": ("a tool name", "the name the server lists, such as echo"),
    "servers": ("a server name", "a name such as everything, the same in mcp.json"),
    "mcpServers": ("a server name", "a name such as everything; the room is <plugin>-<server>, at most 64 characters"),
    "scopes": ("an OAuth scope", "a scope URL as the service documents it"),
})
_SCHEMA = MappingProxyType({_MANIFEST: "contracts/plugin.schema.json", BLOCK: "contracts/permissions.schema.json", _SPACE: "contracts/space.schema.json"})
_FORM = "not a string of the form "


def _fix(said: str) -> str:
    return next((fix for words, fix in _FIXES if words in said), _FIX)


def _server(files: Mapping[str, bytes], field: str) -> str:
    """`field` inside the block's one server, `servers.<name>.<field>`, when the block names one server and the parser left it out."""
    if field.split(".")[0] in ("servers", "version", "block", "(file)"):
        return field
    try:
        servers = json.loads(files[BLOCK])["servers"]
        (name,) = servers
    except (KeyError, ValueError, TypeError):
        return field
    return f"servers.{name}.{field}"


def _plain(file: str, field: str, what: str, fix: str) -> Problem:
    """A refusal that shows a pattern, in words: what the field holds, and a right value."""
    if not what.startswith(_FORM):
        return Problem(file, field, what, fix)
    key = field.split(" ")[0].split(".")[-1]
    if key in _FORMS:
        holds, example = _FORMS[key]
        return Problem(file, field, f"is not {holds}", f"write {example}")
    return Problem(file, field, "is not in the form this field takes", f"see {field} in {_SCHEMA.get(file, 'examples/hello-plugin')}")


def refused(said: str, where: str = "(package)", files: Mapping[str, bytes] | None = None) -> Problem:
    """A parser's refusal (`<file>: <field>: <what>`, or less when the rule is about the whole package) as a problem with its fix."""
    parts = said.split(": ", 2)
    if len(parts) == 3 and ("/" in parts[0] or "." in parts[0]):
        field = _server(files, parts[1]) if files is not None and parts[0] == BLOCK else parts[1]
        return _plain(parts[0], field, parts[2], _fix(said))
    if len(parts) == 2 and ("/" in parts[0] or "." in parts[0]):
        return Problem(parts[0], "(file)", parts[1], _fix(said))
    if len(parts) >= 2:
        return _plain(where, parts[0], ": ".join(parts[1:]), _fix(said))
    return Problem(where, "(file)", said, _fix(said))


def rules(found: Package[Any]) -> list[Problem]:
    """What an install refuses in a parsed package: several servers, a space beside servers or under another name,
    an `oauth` secret or a secret's `label` or `help`, and an image of ours or from outside `PACKAGE_REGISTRIES`."""
    out: list[Problem] = []
    if len(found.launches) > 1:
        out.append(Problem(_SERVERS, "mcpServers", f"names {len(found.launches)} servers, and {SEVERAL_SERVERS}", "keep one server per package"))
    if found.space is not None and found.launches:
        out.append(Problem(_SPACE, "(file)", "a package with a server may not also carry a space: a space installs through its own card, with no room",
                           "ship the space as a package of its own, with plugin.json and io.openassist/space.json and no mcp.json"))
    if found.space is not None and found.skills:
        out.append(Problem("skills/", "(folder)", "a space carries no skills: they would not be installed",
                           "ship skills in a package with a server, beside the tools they use"))
    if found.space is not None and getattr(found.space, "name", found.name) != found.name:
        out.append(Problem(_SPACE, "name", "is not the name plugin.json gives the package", "use the same name in both files"))
    for server in found.block.servers if found.block else ():
        out += [problem for row in server.secrets for problem in _secret(server.name, row)]
        if server.image.kind is ImageKind.BUNDLED:
            out.append(Problem(BLOCK, f"servers.{server.name}.image.kind",
                               "is bundled, first-party source of this product's own, which a package may not name", "use npm, pypi or oci"))
        if server.image.kind is ImageKind.OCI and (host := registry_of(server.image.ref)) not in PACKAGE_REGISTRIES:
            out.append(Problem(BLOCK, f"servers.{server.name}.image.ref", f"is pulled from {host}, which a package may not name",
                               f"publish the image to {' or '.join(PACKAGE_REGISTRIES)}"))
    return out


def _secret(server: str, row: Secret) -> list[Problem]:
    """A package's secret is a token named by its name: a sign-in, and words for its field, are the checked list's alone."""
    out = []
    if row.kind is SecretKind.OAUTH:
        out.append(Problem(BLOCK, f"servers.{server}.secrets.{row.name}.kind",
                           "asks to sign in to a service as you, which a package may not: only the checked list's connectors do",
                           "use a token the owner types into the vault"))
    if row.label or row.help:
        out.append(Problem(BLOCK, f"servers.{server}.secrets.{row.name}.{'label' if row.label else 'help'}",
                           "words the card would show beside a password field as its own, which only the checked list's connectors may set",
                           "leave them out: the card names a package's secret by its name"))
    return out


def _skill(path: str, folder: str, body: bytes) -> list[Problem]:
    """A `SKILL.md` as Agent Skills writes it and the skills registry reads it at accept: a fence, a `name` that is the folder's, a description."""
    try:
        said = body.decode("utf-8")
    except UnicodeDecodeError:
        return [Problem(path, "(file)", "is not UTF-8", "save it as UTF-8")]
    match = frontmatter.FENCE.match(said)
    if match is None:
        return [Problem(path, "(frontmatter)", "has no frontmatter", "start the file with ---, then name: and description:, then ---")]
    meta = frontmatter.parse(match.group(1))
    out: list[Problem] = []
    name = str(meta.get("name") or "").strip()
    if not NAME_OK.match(name):
        out.append(Problem(path, "name", "is missing or not lowercase letters, digits and single hyphens, at most 64",
                           f"write name: {folder}" if NAME_OK.match(folder) else "rename the folder and the name alike, such as greet"))
    elif name != folder:
        out.append(Problem(path, "name", "is not the name of its folder", f"write name: {folder}, or rename the folder"))
    description = meta.get("description")
    if not isinstance(description, str) or not description.strip():
        out.append(Problem(path, "description", "is missing", "say in one line what the skill is for and when to use it"))
    elif len(description) > _DESCRIPTION_MAX:
        out.append(Problem(path, "description", f"is over {_DESCRIPTION_MAX} characters", "shorten it"))
    try:
        frontmatter.declared_tools(said, where=path)
    except ValueError as exc:
        out.append(Problem(path, "allowed-tools", str(exc).removeprefix(f"{path}: "), "write allowed-tools: as one line of tool names"))
    return out


def _skills(files: Mapping[str, bytes]) -> list[Problem]:
    out: list[Problem] = []
    for path, body in sorted(files.items()):
        parts = path.split("/")
        if len(parts) == 3 and parts[0] == "skills" and parts[2] == "SKILL.md":
            out += _skill(path, parts[1], body)
    return out


def check_files(files: Mapping[str, bytes], *, space: SpaceParser[Any] | None = None, sha256: str = "",
                space_rules: Callable[[Any], list[tuple[str, str, str]]] = lambda _: []) -> Report:
    """Every problem in the unpacked `files` at once: each file's own refusals and skill frontmatter, then, once each
    reads, what spans files, the install's rules and the space's (`space_rules`)."""
    alone = [refused(said, files=files) for said in package.each(files, space=space)]
    if alone:
        return Report(None, (*alone, *_skills(files)), sha256)
    try:
        found: Package[Any] = package.parse(files, space=space)
    except ValueError as exc:
        return Report(None, (refused(str(exc), files=files), *_skills(files)), sha256)
    spaced = [Problem(_SPACE, *row) for row in space_rules(found.space)] if found.space is not None else []
    return Report(found, (*rules(found), *spaced, *_skills(files)), sha256)


def check(data: bytes, *, space: SpaceParser[Any] | None = None, where: str = "(package)",
          space_rules: Callable[[Any], list[tuple[str, str, str]]] = lambda _: [],
          file_rules: Callable[[Mapping[str, bytes]], list[Problem]] = lambda _: []) -> Report:
    """`check_files` over a tarball, unpacked by the install's own reader, plus `file_rules` (the CLI's credential net)."""
    sha = sha256_hex(data)
    try:
        files = tarball.unpack(data, sha)
    except tarball.PackageRefused as exc:
        return Report(None, (Problem(where, "(archive)", str(exc), "build it with openassist plugins pack <dir>"),), sha)
    report = check_files(files, space=space, sha256=sha, space_rules=space_rules)
    netted = file_rules(files)
    return Report(report.found, (*netted, *report.problems), sha) if netted else report


def _tools(found: Package[Any]) -> list[str]:
    out: list[str] = []
    for server in found.block.servers if found.block else ():
        for rule in server.tools:
            how = [f"tightened to {rule.direction.value}"] if rule.direction else []
            how += ["starts at Ask"] if rule.default else []
            how += ["only ever at Ask"] if rule.ask_only else []
            how += [f"the card shows {', '.join(rule.card_requires)} before a call"] if rule.card_requires else []
            out.append(f"    {rule.name}: {'; '.join(how) or 'named, with nothing tightened'}")
    return out


def summary(found: Package[Any], space_lines: Callable[[Any], list[str]] = lambda _: []) -> list[str]:
    """What the owner's card will say of `found`: its declared reach, which install never widens; tier and postures come at install."""
    out = [f"{found.name} {found.version or '(no version)'}: {found.description or '(no description)'}"]
    if found.space is not None:
        out += ["  A space, and no server: no host, secret, folder or code of its own. Its card says nobody reviewed it.",
                *(f"  It can {line}" for line in space_lines(found.space))]
    for started, server in zip(found.launches, found.block.servers if found.block else (), strict=False):
        image = server.image
        out += [f"  Server {server.name}: {image.kind.value} {image.ref}, started as {' '.join((started.command, *started.args))}",
                f"  Hosts it may reach: {', '.join(server.hosts) or 'none (its room has no way out)'}",
                f"  Secrets: {', '.join(f'{row.name} ({row.kind.value})' for row in server.secrets) or 'none'}",
                f"  Memory: {server.capabilities.memory.value}",
                f"  Files: {', '.join(f'{f.path} ({f.mode.value})' for f in server.capabilities.files) or 'none'}",
                "  Tools the package tightens:", *(_tools(found) or ["    none"]),
                "  Every other tool starts where the owner's risk profile puts its direction, read from the server at install.",
                "  Tier: worked out at install from the tools the server lists; a package is scored as another publisher's."]
    if found.skills:
        out.append("  Skills: " + ", ".join(s.name + ("" if s.loaded else " (its scripts/ are listed, never installed)") for s in found.skills))
    if found.not_loaded:
        out.append(f"  Not loaded: {', '.join(found.not_loaded)}")
    if found.launches:
        out.append("  Not checked offline: that the tool names and card_requires arguments are the server's, and that allowed-tools names them.")
    return out

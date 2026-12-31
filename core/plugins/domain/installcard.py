"""The install card: the `preview.plugin` of a `PLUGIN:install` approval and its plain text; an update's card adds an `update` section.

Hosts, secrets, tools and files are named exactly as the room gets them, read off the proposed spec and the
checked entry. Can and Can't are a template over fields, never a model's or the server's words. The server's
only words are each tool's first description line and a registry or package plugin's one-line summary,
quoted. Directions come from the sealed spec; starting positions from the proposal's effects. Host admission
is the sentinel's.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from core.plugins.domain.block import CheckedEntry
from core.util.plural import plural
from core.plugins.domain.describe import first_line
from core.plugins.domain.effects import Effect
from core.plugins.domain.image import ImageKind
from core.plugins.domain.legs import legs
from core.plugins.domain.origin import Origin, of, recorded
from core.plugins.domain.risk import Assessment
from core.plugins.domain.scopewords import use_line
from core.plugins.domain.secret import SecretKind
from core.plugins.domain.skill import Bundle
from core.plugins.domain.slots import MANY_MAX
from core.plugins.domain.workload_spec import Direction, FsEntry, FsMode, MemoryAccess, WorkloadSpec
from core.workload import invisible
from core.workload.lan import Lan, colon

__all__ = ["HID", "TRACE_PREFIX", "build", "can", "cant", "checked_at", "label", "noun", "text"]

#: What the card says of a tool whose description, schema or name held characters of the invisible set (`core.workload.invisible`).
HID = "hid invisible characters, which the assistant is not shown"

#: What an install's trace opens with, for its tickets and for its card (`plugin-install:<job>`).
TRACE_PREFIX = "plugin-install:"


def can(spec: WorkloadSpec, directions: Mapping[str, Direction]) -> list[str]:
    counts = Counter(directions.values())
    lines = [use_line(row.service, row.scopes) for row in spec.secrets or () if row.kind is SecretKind.OAUTH]
    if spec.egress or not spec.lan:
        lines.append(f"reach {', '.join(spec.egress)}{_tap(spec)}" if spec.egress else "reach no host")
    lines += [_lan_line(row) for row in spec.lan]
    if spec.secret_names:
        lines.append(f"hold {plural(len(spec.secret_names), 'secret')}: {', '.join(spec.secret_names)}")
    if spec.image and spec.image.kind is ImageKind.NPM and spec.launch:
        lines.append(f"run {' '.join((spec.launch.command, *spec.launch.args))} (npm {spec.image.ref}; its dependencies are not reviewed)")
    caps = spec.capabilities.files if spec.capabilities else ()
    lines += [_folder_line(f) for f in caps]
    lines.append("offer " + plural(len(directions), "tool") + ": " + ", ".join(f"{counts[d]} {d.value}" for d in Direction if counts[d]))
    return [*lines, "run in its own room"]


def _tap(spec: WorkloadSpec) -> str:
    """A package's hosts line: the tap admits them for its room alone, not for other plugins or the agent's fetches."""
    return f" (this tap lets only this connector's room reach {'it' if len(spec.egress) == 1 else 'them'})" if recorded(spec.origin, spec.identity.name).package else ""


def _lan_line(row: Lan) -> str:
    """What a pinned host of the owner's network lets the room do, in the words of the entry's own line, and (for `http`) that it is not encrypted."""
    return (f"reach {row.host} on your own network, at {row.address} port {row.port}"
            + (", unencrypted across your network" if row.scheme == "http" else ""))


def _folder_line(f: FsEntry) -> str:
    """What a declared file lets the plugin do: a single folder, or every file in each of the folders the owner adds to a slot, none until one is."""
    verb = "read" if f.mode is FsMode.RO else "read and write"
    if f.many:
        return f"{verb} every file in each folder you add, up to {MANY_MAX} folders (none until you add one), shown to it under {f.path}"
    return f"{verb} the folder you pick, shown to it as {f.path}"


def _outside(files: Sequence[FsEntry]) -> str:
    """The reach the plugin does not have beyond the folders it is given, in the words of how they are given."""
    many = [f.many for f in files]
    return "touch your files outside the folders you pick or add" if any(many) and not all(many) else (
        "touch your files outside the folders you add" if any(many) else "touch your files outside the folder you pick")


def cant(spec: WorkloadSpec, *, not_loaded: Sequence[str] | None = None, unadmitted: Sequence[str] = ()) -> list[str]:
    """What the plugin will not do: `unadmitted` hosts (it stays off until admitted), and `not_loaded` package parts
    (`None` from a page, which says what is true of every package)."""
    caps = spec.capabilities
    lines = [f"start: this machine does not admit {', '.join(unadmitted)}, so it installs and stays off until it does"] if unadmitted else []
    lines += ["reach any other host" if spec.egress or spec.lan else "reach the network",
              "hold any other secret" if spec.secret_names else "hold any secret",
              _outside(caps.files) if caps and caps.files else "touch your files"]
    if caps and caps.memory is not MemoryAccess.NONE:
        lines.append(f"use your memory (it asks for {caps.memory.value} access; that is not available yet)")
    if not_loaded:
        lines.append(f"load its {', '.join(not_loaded)}: it brings them and they are not loaded")
    elif not_loaded is None and recorded(spec.origin, spec.identity.name).package:
        lines.append("load a package's commands, agents or hooks: only its skills and its server are loaded")
    return lines


def checked_at(entry: CheckedEntry) -> str:
    """The version the entry is checked at, or its build's short digest (a digest-checked spec's `version` is a placeholder)."""
    return entry.version or "sha256:" + entry.digest.removeprefix("sha256:")[:12]


def label(plugin: Mapping[str, Any]) -> str:
    """The plugin as a title names it: `widgets 1.0`, checked at a digest, or a package pinned at the owner's sha256."""
    version = str(plugin["version"])
    if not version.startswith("sha256:"):
        return f"{plugin['name']} {version}".strip()
    return f"{plugin['name']} ({'pinned' if str(plugin.get('source', '')).startswith(('package:', 'line:')) else 'checked'} at {version})"


def build(entry: CheckedEntry, origin: Origin, spec: WorkloadSpec, tools: Sequence[Mapping[str, Any]], shown: Sequence[Effect],
          assessment: Assessment, *, held: Collection[str] = (), skills: Sequence[Bundle] = (), not_loaded: Sequence[str] = (),
          unadmitted: Sequence[str] = (), update: tuple[str, Sequence[str]] | None = None) -> dict[str, Any]:
    """`preview.plugin` for the spec proposed for `entry`, with `tools` and their `shown` starting effects.

    `assessment` says why the tier and marks inferred fields; `held` are vault-held secrets; `skills` the plugin's;
    `unadmitted` the hosts that keep it off; `update` an update's base version and growth. A spec that seals no
    direction makes no card."""
    if spec.image is None or spec.capabilities is None or spec.tier is None or spec.directions is None:
        raise ValueError("the spec is not a connector's: it names no image, capabilities, tier or directions")
    directions = dict(spec.directions)
    starts = {e.name: e for e in shown}
    descriptions = {str(t["name"]): first_line(t) for t in tools}
    # A TOOL WHOSE TEXT HID CHARACTERS (`core.workload.invisible`) is flagged: the agent is listed it without them, and the owner is told they were there.
    hiding = {str(t["name"]) for t in tools if invisible.hid(t)}
    rows = [{"name": name, "description": descriptions[name], "direction": directions[name].value,
             "default_posture": starts[name].default.value, "source": starts[name].source,
             "legs": legs(spec, directions[name]), **({"hid": True} if name in hiding else {}), **({"ask_only": True} if starts[name].ask_only else {})}
            for name in spec.tools]
    card = {
        "name": spec.identity.name, "version": checked_at(entry), "source": origin.text, "publisher": "checked" if origin.checked else "other",
        "image": spec.image.to_dict(), "tier": spec.tier.value, "tier_reason": assessment.reason, "tier_rule": assessment.rule,
        "inferred": list(assessment.inferred),
        "hosts": list(spec.egress),
        "services": [{"provider": row.service, "scopes": list(row.scopes)} for row in spec.secrets or () if row.kind is SecretKind.OAUTH],
        "secrets": [{**row.shown(), "held": row.name in held} for row in spec.secrets or ()],
        "capabilities": spec.capabilities.to_dict(),
        "files": [{"path": f.path, "mode": f.mode.value, "host_dir": None, **({"many": True} if f.many else {})} for f in spec.capabilities.files],
        "tools": rows, "skills": [_skill(b) for b in skills], "can": can(spec, directions), "cant": cant(spec, not_loaded=not_loaded, unadmitted=unadmitted),
        "unadmitted": list(unadmitted), "spec_digest": spec.identity.digest,
    }
    if spec.lan:         # an older card, and one with nothing on the owner's network, has no key
        card["lan"] = [row.to_dict() for row in spec.lan]
    if spec.summary:     # a checked plugin seals none, and so does a record or manifest with no description
        card["summary"] = spec.summary
    return card if update is None else {**card, "update": {"from": update[0], "grown": list(update[1])}}


def _skill(bundle: Bundle) -> dict[str, Any]:
    """A skill as the card shows it: its whole `SKILL.md`, whether it loads, and its tools; the card is compared whole at accept."""
    return {"name": bundle.name, "loaded": bundle.loaded, "text": bundle.text, "always": bundle.always,
            "allowed_tools": list(bundle.asked or ()), "verdict": bundle.verdict, "findings": bundle.findings}


def _came(source: str) -> str:
    """Where the plugin came from, as the card's first line says it: a package by its host and the words the owner's ruling uses."""
    where = of(source)
    if where is None:
        return "a source this console does not read, not the checked list"
    if where.package:
        return f"the package at {where.host}, not reviewed"
    if where.line:
        return f"the line you pasted ({where.name}), not reviewed"
    return "the checked list" if where.checked else "the registry, not the checked list"


def _quoted(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def noun(plugin: Mapping[str, Any]) -> str:
    """What the card installs: a connector, or a space (`docs/specs/spaces.md`), whose card carries the manifest beside the plugin card's fields."""
    return "space" if "space" in plugin else "connector"


def _block_line(b: Mapping[str, Any]) -> str:
    """One block of a space, by its source: a watch rule it reads, the console's own table it shows (a space's chats, memory, tasks or file index), the address its button opens, or what it waits on."""
    kind = f" ({b['kind']})" if "kind" in b else ""
    source = (f"reads {b['from']}" if "from" in b else f"shows the {b['feed']} of this space" if "feed" in b
              else f"opens {b['app']['name']} at {b['app']['open']} in a new tab" if "app" in b
              else f"waits on {b['waits']['on']} and shows nothing yet")
    columns = f": {', '.join(b['columns'])}" if b.get("columns") else ""
    return f"  block {b['id']}{kind} {source}{columns}{' (also on Today)' if b['today'] else ''}"


def _space_lines(space: Mapping[str, Any]) -> list[str]:
    """The space a card writes, as plain text from its fields: each block, watch rule and suggested plugin, as the manifest spells them."""
    lines = [f"Space {_quoted(str(space['title']))}, notes in the {space['memory']['area']} memory area:"]
    lines += [_block_line(b) for b in space["blocks"]]
    lines += [f"  watch {w['id']}: {w['plugin']} {w['tool']} {json.dumps(w['args'], sort_keys=True)} every {w['every']}" for w in space["watch"]]
    lines += [f"  suggests {source}" for source in space["plugins"]]
    lines += [f"  quick ask {_quoted(ask)}" for ask in space["asks"]]
    return lines


def text(plugin: Mapping[str, Any]) -> str:
    """The card as plain text, for the thread and Today: a function of the card's fields alone, ending in the spec's digest."""
    secrets = ", ".join("{} ({}{})".format(s["name"], s["kind"], ", optional" if s.get("optional") else "") for s in plugin["secrets"]) or "none"
    files = ", ".join("{} ({}{})".format(f["path"], f["mode"], f", up to {MANY_MAX} folders you add" if f.get("many") else "") for f in plugin["files"]) or "none"
    update = plugin.get("update")
    came = _came(plugin["source"])
    out = [f"{'Install' if update is None else 'Update'} {'the space ' if 'space' in plugin else ''}{label(plugin)}"
           f"{'' if update is None else ' from ' + update['from']}? "
           f"From {came}, {plugin['tier']} tier ({plugin['tier_reason']})."]
    if update:
        out.append("Wider than before: " + "; ".join(update["grown"]) + ".")
    if plugin["inferred"]:
        out.append(f"Not declared by the connector, guessed: {', '.join(plugin['inferred'])}.")
    if plugin.get("summary"):
        out.append(f"What it says it is for (the server's own words, quoted): {_quoted(plugin['summary'])}")
    out += ["It can:", *(f"  {line}" for line in plugin["can"]), "It cannot:", *(f"  {line}" for line in plugin["cant"])]
    out += [f"The exact {s['provider']} scopes it asks for: {', '.join(s['scopes'])}" for s in plugin.get("services", ()) if s["scopes"]]
    if plugin["tools"]:
        out.append("Tools, with where each starts (the description is the server's own words, quoted):")
        out += [f"  {t['name']} ({t['direction']}, {t['source']}) starts at {t['default_posture']}: {_quoted(t['description'])}"
                + (f" Its text {HID}." if t.get("hid") else "") for t in plugin["tools"]]
    out += [f"Skill {s['name']}: the safety scan {'flags it: ' + s['findings'] if s.get('verdict') == 'concern' else 'found ' + s.get('findings', '')}."
            for s in plugin.get("skills", ()) if s.get("verdict")]
    if plugin.get("lan"):
        out.append("On your own network (only this connector's room reaches it, only at this address):")
        out += [f"  {row.proxy_address} as {row.host} over {row.scheme}" + (", unencrypted across your network" if row.scheme == "http" else "")
                + (f", checked at each start, the host's certificate must have this fingerprint: {colon(row.pin)}" if row.pin else
                   f", the host's certificate must be issued by the CA with this fingerprint: {colon(row.ca_pin)}" if row.ca else "") for row in map(Lan.from_dict, plugin["lan"])]
    if "space" in plugin:
        out += _space_lines(plugin["space"])
    return "\n".join([*out, f"Secrets: {secrets}", f"Files: {files}", f"[{plugin['spec_digest']}]"])

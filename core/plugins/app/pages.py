"""What the Plugins page and a plugin's page read: a row per plugin and one plugin's detail.

Rows come from the store, the checked list, the sentinel's account of what it loaded, and the vault's yes or no.
No secret value or word of a checked block appears: a secret is a name, kind and held-or-not; a description
is the server text's first line; annotations are four booleans. A plugin with broken files is an `off` row
saying why, never missing. The sentinel's reading overrides the console's `state`; without an answer the row
is marked. `update: {to}` offers a newer checked pin, applied only on the owner's tap.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from core.plugins.connectors import manifest
from core.plugins.domain import admission, grants, infer, installcard, levels, levers, origin, paste, registry, registry_entry, scopewords, slots, toolspin, tooltest
from core.plugins.domain.describe import first_line
from core.plugins.domain.effects import does, start
from core.workload import lan
from core.workload.spec import NAME
from core.plugins.domain.legs import hosted, legs
from core.plugins.domain.origin import Origin
from core.plugins.domain.secret import Secret, SecretKind
from core.plugins.domain.settings import Posture
from core.plugins.domain.slots import MANY_MAX, folder_name
from core.plugins.domain.stored import Plugin, version_of, vouched, whole
from core.plugins.domain.workload_spec import WorkloadSpec
from core.plugins.ports import Changes, Health, PluginHealth, Refusals, Runtimes, Vault
from core.types import plugin_title as title_of

if TYPE_CHECKING:
    from core.plugins.adapters.policystore import PolicyStore

if TYPE_CHECKING:
    from core.plugins.domain.block import Listed
    from core.plugins.app.installs import Install

__all__ = ["Activity", "Pages", "checked_row", "flight_name", "folders", "offered", "slot_on_offer", "tightened", "title_of"]

INSTALLING, NEEDS_ACCEPT, INSTALLED, OFF, NEEDS_RECONNECT = "installing", "needs_accept", "installed", "off", "needs_reconnect"
#: The four boolean hints of MCP's tool annotations: the only part of a server's labels a page repeats.
HINTS = ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")
_SOURCE = re.compile(rf"checked:({NAME})")
#: How many of a plugin's latest changes its page carries, and so how many every page that draws them shows.
CHANGES_SHOWN = 5
VOUCHED, LAPSED_VOUCH = "checked list", "installed from the checked list, which no longer vouches for it at this digest"
#: The list still carries the plugin, at another digest: the installed build is not the one it checked, and the list's is on offer (`offered`). "Different", not "newer": the list may as well have gone back.
UPDATE_ON_OFFER = "installed from the checked list; a different checked build is available"
FROM_REGISTRY, FROM_PACKAGE = "from the MCP registry, where nothing in it was reviewed", "from a package, where nothing in it was reviewed"
FROM_LINE = "from a line you pasted, where nothing in it was reviewed"


def _missing(rows: Sequence[Secret], granted: Collection[str] | None) -> list[str]:
    """The scopes the card of `rows` asks for that `granted` lacks, in the card's order; none for a grant nobody knows."""
    if granted is None:
        return []
    return [scope for scope in dict.fromkeys(scope for row in rows if row.kind is SecretKind.OAUTH for scope in row.scopes) if scope not in granted]


def _grant_tap(rows: Sequence[Secret], lacks: Sequence[str], chosen: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The body of `POST /plugins/{name}/connect` that grants a tool what it `lacks`: at a level the owner chose, the narrowest named level above it that
    covers it (a raise lands on a level); after a cut, `add` of the lacking scopes the card holds. None when the card cannot cover it."""
    oauth = next((row for row in rows if row.kind is SecretKind.OAUTH), None)
    wanted = [scope for scope in lacks if oauth is not None and scope in oauth.scopes]
    if oauth is None or not wanted:
        return None
    if chosen is None:
        return {"add": wanted}
    offered = levels.offered(manifest.consent_levels(oauth.name), oauth.scopes, manifest.consent_floor(oauth.name))
    covering = next((level for level in offered if {*chosen["scopes"], *wanted} <= set(level["scopes"])), None)
    return {"level": covering["id"]} if covering else None


def _said(scopes: Sequence[str]) -> str:
    """The scopes in the words a person says them (`scopewords.plain`: "draft and send mail"), or as they are for ones the table does not know."""
    return scopewords.plain(scopes) or ", ".join(scopes)


@dataclass(frozen=True)
class Activity:
    """The gateway record, approvals and latest answer for one plugin; `key_refused` is `(when, tool)` after a key refusal."""

    calls_today: int = 0
    last_call_ms: int | None = None
    waiting: int = 0
    key_refused: tuple[int, str] | None = None


def checked_row(name: str, found: Listed, *, installed: bool) -> dict[str, Any]:
    """One checked-list plugin as the Add picker reads it, without its block; `pack` is `homelab` or null."""
    return {"name": name, "title": title_of(name), "tier": found.entry.tier.value, "version": installcard.checked_at(found.entry),
            "installed": installed, "pack": lan.pack(found.raw), **({"blurb": f"{found.setup} {found.entry.blurb}".strip()} if found.setup or found.entry.blurb else {}),
            **({"by": found.entry.upstream.repository} if found.entry.upstream else {})}


def _hints(tool: Mapping[str, Any]) -> dict[str, bool]:
    raw = tool.get("annotations")
    raw = raw if isinstance(raw, Mapping) else {}
    return {hint: raw[hint] for hint in HINTS if isinstance(raw.get(hint), bool)}


def _tier_reason(plugin: Plugin, *, checked: bool, where: Origin, newer: str | None) -> str:
    """The one sentence on why the plugin sits at its tier: an override names the computed tier; an unvouched checked
    plugin is an update on offer (`newer`) or dropped."""
    assert plugin.spec.tier is not None
    if plugin.settings.tier_override:
        return f"set by you in Settings › Privacy and asking; computed {plugin.spec.tier.value}"
    if not where.checked:
        return FROM_REGISTRY if where.registry else FROM_LINE if where.line else FROM_PACKAGE
    return VOUCHED if checked else UPDATE_ON_OFFER if newer else LAPSED_VOUCH


def tightened(listed: Mapping[str, Listed], name: str, spec: WorkloadSpec) -> frozenset[str]:
    """The tools the checked entry's block tightens to Ask, while the list still vouches for this plugin at this digest."""
    if not vouched(listed, name, spec):
        return frozenset()
    return frozenset(rule.name for server in listed[name].entry.block.servers for rule in server.tools if rule.default == "ask")


def flight_name(source: str) -> str | None:
    """The plugin an in-flight install is for: a checked entry's name or a registry server's; `None` otherwise (a
    package's name is unread yet)."""
    where = origin.of(source)
    if where is None or where.package:
        return None
    if where.checked:
        match = _SOURCE.fullmatch(source)
        return match[1] if match else None
    if where.line:
        try:
            return registry_entry.plugin_name(paste.resolved(paste.pasted(where.name)).name)
        except registry.ResolveError:
            return None
    if not registry.NAME.fullmatch(where.name):
        return None
    try:
        return registry_entry.plugin_name(where.name)
    except registry.ResolveError:
        return None


def offered(listed: Mapping[str, Listed], name: str, spec: WorkloadSpec) -> str | None:
    """The checked version for `name` when the plugin's recorded origin is the checked list and the pin differs: an
    offer, run only on Update. None for registry and package plugins."""
    found = listed.get(name)
    if found is None or spec.pins is None or found.source_digest == spec.pins.manifest or not origin.recorded(spec.origin, name).checked:
        return None
    return installcard.checked_at(found.entry)


def folders(spec: WorkloadSpec, plugin: Plugin) -> list[dict[str, Any]]:
    """Each declared path with the owner's folder and the mode in force (the owner's may only tighten `ceiling`); a
    folder slot is a row, then a row per folder added to it."""
    assert spec.capabilities is not None
    chosen = {folder.path: folder for folder in plugin.settings.files}
    out: list[dict[str, Any]] = []
    for declared in spec.capabilities.files:
        if declared.many:
            out.append({"path": declared.path, "mode": declared.mode.value, "ceiling": declared.mode.value, "host_dir": None, "many": True, "max": MANY_MAX})
            out += [{"path": path, "mode": (folder.mode or declared.mode).value, "ceiling": declared.mode.value, "host_dir": folder.host_dir,
                     "slot": declared.path} for path, folder in sorted(chosen.items()) if folder_name(declared.path, path) is not None]
            continue
        folder = chosen.get(declared.path)
        mode = folder.mode if folder is not None and folder.mode is not None else declared.mode
        out.append({"path": declared.path, "mode": mode.value, "ceiling": declared.mode.value,
                    "host_dir": folder.host_dir if folder is not None else None})
    return out


def slot_on_offer(listed: Mapping[str, Listed], name: str, spec: WorkloadSpec) -> bool:
    """Whether the offered update is what gives the plugin a folder slot it lacks."""
    if (found := listed.get(name)) is None or slots.slot(spec.capabilities.files if spec.capabilities else ()) is not None:
        return False
    return offered(listed, name, spec) is not None and any(slots.slot(server.capabilities.files) for server in found.entry.block.servers)


class Pages:
    def __init__(self, *, store: PolicyStore, listed: Mapping[str, Listed], health: Health, vault: Vault, skills: Callable[[str], Sequence[str]],
                 denied: Collection[str], refusals: Refusals, runtimes: Runtimes, changes: Changes,
                 admitted: Callable[[], Collection[str]] | None = None, spaces: Callable[[], Collection[str]] = lambda: ()) -> None:
        """`denied` are the class levers set to deny; `admitted` is the sentinel's allowlist, naming a blocking host; `spaces` reads the names a space may be installed under (the checked list's and the drafts'): they
        are installed through the same card but are no connector, so an install of one is never a row of this list."""
        self._store, self._listed, self._health, self._vault, self._skills, self._denied = store, listed, health, vault, skills, denied
        self._refusals, self._runtimes, self._changes, self._admitted = refusals, runtimes, changes, admitted
        self._spaces = spaces

    # ------------------------------------------------------------------------------------------------------------------ rows --

    def rows(self, activity: Mapping[str, Activity], installs: Sequence[Install] = ()) -> list[dict[str, Any]]:
        said = self._health.plugins()
        names = self._store.names()
        found = [self._row(name, self._store.read(name), said, activity.get(name, Activity())) for name in names]
        asked = frozenset(self._spaces()) if installs else frozenset()
        return found + [row for install in installs if (row := self._flight(install, asked)) and row["name"] not in names]

    def one(self, name: str, activity: Mapping[str, Activity]) -> dict[str, Any] | None:
        """One plugin's page, or `None`; an off plugin has no tools; `last_refusal` when the broker kept why."""
        if name not in self._store.names():
            return None
        plugin = self._store.read(name)
        row = self._row(name, plugin, self._health.plugins(), activity.get(name, Activity()))
        page = {**row, "tools": []} if plugin is None or not whole(plugin.spec) else {**row, **self._detail(name, plugin)}
        refusal = self._refusals.last(name)
        return page if refusal is None else {**page, "last_refusal": {"at": refusal.at_ms, "code": refusal.code, "sentence": refusal.sentence,
                                                                      **({"until": refusal.until} if refusal.until is not None else {})}}

    def _row(self, name: str, plugin: Plugin | None, said: Mapping[str, PluginHealth] | None, activity: Activity) -> dict[str, Any]:
        """A plugin's row; `needs_folder` when it declares folders and has none."""
        base: dict[str, Any] = {"name": name, "title": title_of(name), "kind": "mcp_server"}
        counts = {"calls_today": activity.calls_today, "last_call_ms": activity.last_call_ms, "waiting": activity.waiting}
        if plugin is None or not whole(plugin.spec):
            state, code = self._off(name, said, "files_not_whole" if plugin is None else "spec_refused")
            return {**base, "state": state, "code": code, "servers": [], "skills": [], **counts}
        spec, settings = plugin.spec, plugin.settings
        assert spec.image is not None and spec.tier is not None and spec.pins is not None
        checked, where = vouched(self._listed, name, spec), origin.recorded(spec.origin, name)
        state, code = self._state(name, spec, said)
        newer = offered(self._listed, name, spec)
        postures = [posture for _, posture in settings.tools]
        # An update on offer keeps the list's one line about the plugin; `publisher` stays what the installed build is, which the list vouches for only at its digest.
        listed = self._listed[name].entry if (checked or newer) and name in self._listed else None
        said_of_it, to_try = (listed.blurb, list(listed.examples)) if listed else ("", [])
        return {
            **base, "version": version_of(spec), "source": where.text, "publisher": "checked" if checked else "other",
            **({"blurb": said_of_it} if said_of_it else {}), **({"examples": to_try} if to_try else {}),
            "checked": checked, "tier": plugin.settings.tier_in_force(spec.tier).value,
            "tier_reason": _tier_reason(plugin, checked=checked, where=where, newer=newer),
            "state": state, **({"code": code} if code else {}), **({"sentinel": "unreachable"} if said is None else {}),
            **self._unadmitted(spec, code),
            **({"update": {"to": newer}} if newer else {}),
            **({"needs_folder": True} if spec.capabilities is not None and spec.capabilities.files and not settings.files else {}),
            # ITS KEY WAS REFUSED on its latest call that answered: every page that draws the plugin says "Key rejected" from this one field.
            **({"key_refused": {"at": activity.key_refused[0], "tool": activity.key_refused[1],
                                **({"sign_in": True} if any(row.kind is SecretKind.OAUTH for row in spec.secrets or ()) else {})}}
               if activity.key_refused and spec.secret_names else {}),
            # What it can reach, computed once for every page, so the safety page never says "offline" beside hosts.
            "hosts": list(spec.egress), **({"lan": [row.to_dict() for row in spec.lan]} if spec.lan else {}),
            "servers": [{"name": name, "image": spec.image.to_dict(), "hosts": list(spec.egress), "tools_total": len(postures),
                         "tools_allow": postures.count(Posture.ALLOW), "tools_ask": postures.count(Posture.ASK),
                         "tools_off": postures.count(Posture.OFF)}],
            "skills": [{"name": skill, "loaded": True} for skill in self._skills(name)], **counts}

    def _unadmitted(self, spec: WorkloadSpec, code: str) -> dict[str, list[str]]:
        """`unadmitted: [host, ...]` for a plugin turned off for a host; empty for another reason or an unreadable list."""
        if code != "host_not_admitted" or self._admitted is None:
            return {}
        return {"unadmitted": list(admission.unadmitted(spec.egress, self._admitted(), spec.origin))}

    @staticmethod
    def _off(name: str, said: Mapping[str, PluginHealth] | None, code: str) -> tuple[str, str]:
        """Off, for the sentinel's reason if it gave one: the console could not read the plugin whole, whatever the sentinel loaded."""
        mine = said.get(name) if said is not None else None
        return OFF, mine.code if mine is not None and not mine.on and mine.code else code

    def _state(self, name: str, spec: WorkloadSpec, said: Mapping[str, PluginHealth] | None) -> tuple[str, str]:
        if said is not None:
            mine = said.get(name)
            if mine is None:
                return OFF, "reload_pending"
            if not mine.on:
                return OFF, mine.code or "files_not_whole"
        return (NEEDS_RECONNECT if self._vault.lapsed(spec.secrets or ()) or self._runs_only_on_the_card(spec) else INSTALLED), ""

    def _runs_only_on_the_card(self, spec: WorkloadSpec) -> bool:
        """A spec sealing no `tool_scopes` narrows nothing, so a short grant is not accepted (hostd refuses it too): ask for the
        whole card or the update."""
        if spec.tool_scopes:
            return False
        rows = spec.secrets or ()
        return bool(_missing(rows, self._vault.granted(rows))) if any(row.kind is SecretKind.OAUTH for row in rows) else False

    def _flight(self, install: Install, spaces: Collection[str] = ()) -> dict[str, Any] | None:
        """The row of an install with no plugin yet, from the checked entry; a registry install has only its name. A space's install is none: it is no connector."""
        name = flight_name(install.source)
        if name is None or name in spaces:
            return None
        row: dict[str, Any] = {"name": name, "title": title_of(name), "kind": "mcp_server", "source": install.source,
                               "state": NEEDS_ACCEPT if install.state == NEEDS_ACCEPT else INSTALLING, "job": install.id, "step": install.step}
        if install.card_id is not None:
            row["card_id"] = install.card_id
        if (where := origin.of(install.source)) is not None and where.inferred:
            row |= {"publisher": "other", "checked": False}
        elif (found := self._listed.get(name)) is not None:
            row |= {"version": installcard.checked_at(found.entry), "publisher": "checked", "checked": True,
                    "tier": found.entry.tier.value, "tier_reason": VOUCHED}
        return row

    # ----------------------------------------------------------------------------------------------------------------- detail --

    def _tightened(self, name: str, spec: WorkloadSpec) -> frozenset[str]:
        return tightened(self._listed, name, spec)

    def _tools(self, name: str, plugin: Plugin, left: Mapping[str, Sequence[str]] | None = None, provider: str = "", chosen: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
        spec = plugin.spec
        assert spec.tier is not None and spec.directions is not None
        directions, postures, tightened = dict(spec.directions), dict(plugin.settings.tools), self._tightened(name, spec)
        out = []
        for tool in plugin.tools:
            tool_name = str(tool["name"])
            how, now = directions[tool_name], postures[tool_name]
            item: dict[str, Any] = {"name": tool_name, "description": first_line(tool), "direction": how.value, "does": does(tool_name, how), "annotations": _hints(tool),
                    "posture": now.value, "default_posture": start(how, plugin.settings.tier_in_force(spec.tier), tool_name in tightened).value, "legs": legs(spec, how)}
            if tool_name in (spec.off_only or ()):
                item["off_only"] = True     # held Off for good by the checked list: the page draws the lock, not a switch
            elif tool_name in (spec.ask_only or ()):
                item["ask_only"] = True     # held at Ask for good (a send to people, or the checked list's word): the page offers Ask and Off, never Allow
            if now is not Posture.OFF and (lever := levers.refused_by(how, hosted(spec), self._denied)):
                item["refused_by"] = lever
            if left and tool_name in left:
                item["not_granted"] = f"Needs permission to {_said(left[tool_name])}, which " + ("you chose not to grant." if chosen else f"{provider} did not grant.")
                if tap := _grant_tap(plugin.spec.secrets or (), left[tool_name], chosen):
                    item["grant"] = tap
            elif "refused_by" not in item and tooltest.refusal(plugin, tool_name) is None:
                # A READ AT ALLOW HAS A TEST (`POST /plugins/{name}/tools/{tool}/test`): its fields when every name is an identifier (`tooltest.inputs`), else the one JSON box.
                fields = tooltest.inputs(tooltest.schema_of(plugin, tool_name))
                item |= {"testable": True, **({"form": "json"} if fields is None else {"form": "fields", "inputs": [field.to_dict() for field in fields]})}
            out.append(item)
        return out

    @staticmethod
    def _chosen(rows: Sequence[Secret], granted: Collection[str] | None, asked: Collection[str] | None) -> dict[str, Any] | None:
        """The level the owner chose, when the grant is exactly that level's scopes; None for any other short grant (`Limited`)."""
        if granted is None or asked is None or set(asked) != set(granted):
            return None
        for row in rows:
            if row.kind is SecretKind.OAUTH:
                for level in levels.offered(manifest.consent_levels(row.name), row.scopes, manifest.consent_floor(row.name)):
                    if set(level["scopes"]) == set(granted):
                        return level
        return None

    @staticmethod
    def _limited(rows: Sequence[Secret], granted: Collection[str] | None, provider: str, narrowed: bool, chosen: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """`limited: {says, scopes, secret}` for a grant short of its card, with the `level` it is at when the owner chose one (a raise goes to a named level above it,
        `POST /plugins/{name}/connect {level}`); nothing for a whole or unknown grant.

        Without sealed `tool_scopes` the page says `needs_update`, never that tools are off."""
        missing = _missing(rows, granted)
        oauth = [row for row in rows if row.kind is SecretKind.OAUTH]
        if not missing or not oauth:
            return {}
        if not narrowed:
            says = (f"{provider} did not grant permission to {_said(missing)}, and this version of the connector needs all of it. "
                    f"Update this connector to use a limited {provider} grant, or sign in again with every permission ticked.")
            return {"limited": {"says": says, "scopes": missing, "secret": oauth[0].name, "needs_update": True}}
        sends = scopewords.sending(missing)       # a tap that asks for what is granted and this one scope: `POST /plugins/{name}/connect` with `add`
        says = (f"{chosen['name']} only (your choice). The tools that need more are off." if chosen
                else f"Limited: {provider} did not grant permission to {_said(missing)}. The tools that need {'it' if len(missing) == 1 else 'them'} are off.")
        return {"limited": {"says": says, "scopes": missing, "secret": oauth[0].name, **({"send": sends[0]} if sends else {}), **({"level": chosen["id"]} if chosen else {})}}

    def _detail(self, name: str, plugin: Plugin) -> dict[str, Any]:
        spec = plugin.spec
        assert spec.capabilities is not None and spec.directions is not None and spec.pins is not None and spec.tier is not None
        rows = spec.secrets or ()
        held = self._vault.held(rows, name, origin.recorded(spec.origin, name).text)
        wanted, override, listed = plugin.settings.runtime or spec.runtime, plugin.settings.tier_override, self._runtimes()
        checked, where = vouched(self._listed, name, spec), origin.recorded(spec.origin, name)
        granted, narrowed = self._vault.granted(rows), bool(spec.tool_scopes)
        if not narrowed and _missing(rows, granted):
            held = held - {row.name for row in rows if row.kind is SecretKind.OAUTH}      # a grant short of the card is not held for a spec that narrows nothing
        provider = next((row.service.title() for row in rows if row.kind is SecretKind.OAUTH), "")
        card = tuple(dict.fromkeys(scope for row in rows if row.kind is SecretKind.OAUTH for scope in row.scopes))
        picked = self._chosen(rows, granted, self._vault.asked(rows)) if narrowed and _missing(rows, granted) else None
        return {
            # THE PAGE'S ON/OFF SWITCH (`PUT /plugins/{name}/switch`): off when no tool of it is on, which the sentinel already enforces, whoever wrote it.
            "on": any(posture is not Posture.OFF for _, posture in plugin.settings.tools),
            "tools": self._tools(name, plugin, grants.lacking(spec.tool_scopes, granted, tools=spec.tools, card=card), provider, picked), **self._limited(rows, granted, provider, narrowed, picked),
            "services": [{"provider": row.service, "scopes": list(row.scopes), **({"levels": chosen} if (chosen := levels.offered(manifest.consent_levels(row.name), row.scopes, manifest.consent_floor(row.name))) else {})}
                         for row in rows if row.kind is SecretKind.OAUTH],
            "secrets": ([{**row.shown(), "held": row.name in held} for row in rows] if spec.secrets is not None
                        else [{"name": secret, "kind": SecretKind.TOKEN.value, "held": False} for secret in spec.secret_names]),
            "capabilities": spec.capabilities.to_dict(), "files": folders(spec, plugin),
            **({"slot_on_offer": True} if slot_on_offer(self._listed, name, spec) else {}),
            "tier": {"computed": spec.tier.value, "override": override.value if override else None,
                     "in_force": plugin.settings.tier_in_force(spec.tier).value,
                     "reason": _tier_reason(plugin, checked=checked, where=where, newer=offered(self._listed, name, spec))},
            **({"runtime": {"wanted": wanted.value, "effective": wanted.value if listed and wanted.value in listed else None,
                            "listed": list(listed) if listed is not None else None}} if wanted else {}),
            "changes": [{"at": change.at_ms, "says": change.says} for change in self._changes.recent(name, CHANGES_SHOWN)],
            "pins": {"image": spec.pins.closure, "source": spec.pins.manifest, "tools": toolspin.tools_pin(spec.pins.tools)},
            "card": {"can": installcard.can(spec, dict(spec.directions)), "cant": installcard.cant(spec),
                     "inferred": list(infer.MARKS) if where.inferred else [],
                     "spec_digest": spec.identity.digest},
        }


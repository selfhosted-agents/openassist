"""What a card is about, for the queue's filters: the kind of act it holds, the plugin it names and the conversation it sits in.

`describe` is the one reading, made on the row's own columns and the run's conversation, so the fields a card carries and the filters that
pick it never disagree. Nothing here reads a conversation's content: a card carries the id of its conversation and nothing else of it.
"""

from __future__ import annotations

from collections.abc import Callable

from core.plugins.adapters import policystore
from core.plugins.domain.effects import sends
from core.rooms.domain.ticket import plugin_of
from core.security.audit import plugin_install_from

__all__ = ["CONVERSATIONS", "KINDS", "ONCE_ONLY_RULES", "PLUGIN_TOOL", "PRIVATE_DATA", "describe", "judged_kind", "kept_room", "held_at_ask", "kind_of", "scopes_of", "sealed_read", "wanted_by"]

PLUGIN_TOOL = "plugin_tool"
PRIVATE_DATA = "private_data"
#: The act a card holds: the three that execute on a tap (a plugin's update is `plugin_install`, the same card for another pin), a model's deletion, a plugin's tool call, a call that carries the owner's private data, and every other held call.
KINDS = ("plugin_install", PLUGIN_TOOL, "task_run", "task_create", "endpoint", "model_delete", PRIVATE_DATA, "other")
CONVERSATIONS = ("any", "none")
#: Cards a tap answers for that call alone: a send to an address the owner did not type (rt-10). The sentinel writes no grant for a tap
#: on one whatever scope is signed (gateway/internal/policy/recipient.go), so the page offers Allow once and Deny only. So does another space's
#: plugin (`core.agent.spacehold`): "always" would set the tool to Allow, which is not what the owner is asked.
ONCE_ONLY_RULES = frozenset({"recipient-from-outside-asks", "SPACE:elsewhere"})
#: The kinds that are a call a run holds, so a tap can reach the rest of that run; the others execute on the tap and leave nothing to scope.
_HELD = (PLUGIN_TOOL, PRIVATE_DATA, "other")
_BY_RULE = {"PLUGIN:install": "plugin_install", "PLUGIN:update": "plugin_install", "TASK:run": "task_run", "TASK:create": "task_create", "PROVIDER:endpoint": "endpoint", "MODEL:delete": "model_delete", "private-data": PRIVATE_DATA}
#: The rules only the console files, each for its own non-plugin tool column (`task`, `plugin`, `providers`): never a plugin tool's card.
_CONSOLE_ONLY = frozenset(_BY_RULE) - {"private-data"}


def _installing(digest: str | None) -> str | None:
    """The plugin an install card proposes: its digest is a claim the room can write, so a name that is not text is none."""
    found = plugin_install_from(digest)
    name = found[1].get("name") if found else None
    return name if isinstance(name, str) else None


def kind_of(rule: str | None, tool: str | None) -> str:
    """The act a card holds. The rule decides first, so a card of another rule whose `tool` column reads like a plugin's is not a plugin tool's:
    it takes no `always` (rt-41). The password classifier reads `judged_kind` instead."""
    return _BY_RULE.get(rule or "") or (PLUGIN_TOOL if plugin_of(tool or "") else "other")


def judged_kind(rule: str | None, tool: str | None) -> str:
    """The kind `core.security.presence` judges an allow on: `kind_of`, except that a console-only rule never takes a plugin tool's card out of
    the plugin checks (destructive label, no label). The room writes the rule column, and a plugin call's row rewritten to `TASK:run` must
    still ask as the plugin call it is. Each reading refuses what the other would let through."""
    if plugin_of(tool or "") and (rule or "") in _CONSOLE_ONLY:
        return PLUGIN_TOOL
    return kind_of(rule, tool)


def scopes_of(kind: str, *, has_run: bool, gap: bool = False, space_read: bool = False, held: bool = False) -> list[str]:
    """The `scope`s a card takes on the decide route, in the order a page lists them: this call; the rest of its run, for a held call
    that has a run; and, for a plugin tool's call alone, that tool from now on. A private-data card takes `mark` where another takes
    `run`: this call and the one mark it named, for the chat or the run. NEVER `always`: it is a card of its own kind whatever tool it names,
    so a plugin tool's private-data pause cannot set that tool to Allow. A card for a chat that can no longer check what it read (`gap`) takes
    this call alone: Allow once and Deny, and no tap on it widens (docs/specs/read-leak.md, "Gaps"). So does a tool its plugin holds at Ask for good
    (`held`, `held_at_ask`: a send to people): each call asks, and no tap makes the next one not. A read of another space's plugin (`space_read`) takes
    `once` and `chat`. The page draws these and works out none."""
    if gap or held:
        return ["once"]
    if space_read:
        # Another space's plugin, read (`core.agent.spacehold`): one yes may cover its reads in this chat until Start clean, never a change or a send.
        return ["once", "chat"]
    wide = (["mark"] if kind == PRIVATE_DATA else ["run"]) if has_run and kind in _HELD else []
    return ["once", *wide, *(["always"] if kind == PLUGIN_TOOL else [])]


def sealed_read(tool: str | None) -> bool:
    """Whether the plugin tool `tool` is one its plugin's accepted spec seals as a read (the console's own store, which no room writes); False for
    any other tool, and when the store cannot be read."""
    plugin = plugin_of(tool or "")
    prefix = f"mcp__{plugin}__"
    if not plugin or not (tool or "").startswith(prefix):
        return False
    try:
        held = policystore.files().read(plugin)
    except Exception:                                                     # noqa: BLE001 -- an unreadable store seals nothing
        return False
    how = dict(held.spec.directions or ()).get((tool or "")[len(prefix):]) if held is not None else None
    return how is not None and how.value == "read"


def held_at_ask(tool: str | None, *, unknown: bool = True) -> bool:
    """Whether the plugin tool `tool` is one its plugin's accepted spec holds at Ask for good (`ask_only`: every tool that sends to people, and the
    ones the checked list holds): its card is Allow once and Deny, and no scope on it reaches past this call. The console's own store, which no room
    writes; False for any other tool. A send is held by what it is, `ask_only` or not, and a store that cannot be read, or holds no whole install of
    the plugin, holds it (`unknown`, True as a card asks it): the card then offers this call alone, the narrow side. "Always" asks with `unknown`
    False, since it is a position write, which answers a plugin it cannot read with its own 404 or 409 and refuses an Allow on a send itself."""
    plugin = plugin_of(tool or "")
    prefix = f"mcp__{plugin}__"
    if not plugin or not (tool or "").startswith(prefix):
        return False
    name = (tool or "")[len(prefix):]
    try:
        held = policystore.files().read(plugin)
        if held is None:                                                  # missing, torn or mismatched files: nothing vouches for a wider scope
            return unknown
        how = dict(held.spec.directions or ()).get(name)
        return name in (held.spec.ask_only or ()) or (how is not None and sends(name, how))
    except Exception:                                                     # noqa: BLE001 -- an unreadable store fails closed
        return unknown


def kept_room(tool: str | None) -> str | None:
    """The plugin of `tool` when its accepted spec keeps a room for the chat between turns (`session: chat`); None for any other tool, and
    when the store cannot be read."""
    plugin = plugin_of(tool or "")
    if not plugin:
        return None
    try:
        held = policystore.files().read(plugin)
    except Exception:                                                     # noqa: BLE001 -- an unreadable store keeps no room
        return None
    return plugin if held is not None and held.spec.kept else None


def describe(rule: str | None, tool: str | None, digest: str | None, conversation: str | None) -> dict:
    """`{kind, plugin, session_id}` of a card: `plugin` is the one its tool call is for, or the one an install card proposes."""
    kind = kind_of(rule, tool)
    plugin = _installing(digest) if kind == "plugin_install" else plugin_of(tool or "")
    return {"kind": kind, "plugin": plugin, "session_id": conversation}


def wanted_by(*, plugin: str | None, kind: str | None, conversation: str) -> Callable[[dict], bool] | None:
    """The test a described card must pass, or `None` when no filter is asked for."""
    if plugin is None and kind is None and conversation == "any":
        return None
    return lambda seen: ((plugin is None or seen["plugin"] == plugin) and (kind is None or seen["kind"] == kind)
                         and (conversation == "any" or seen["session_id"] is None))

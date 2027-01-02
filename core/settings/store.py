"""The levers the owner turns, declared once and rendered anywhere.

The registry is the interface: a `Setting` carries its type, bounds, unit, label and explanation, so `GET
/api/v1/settings` returns a form description and the UI renders itself from it. Adding a lever is one entry
here: no migration, endpoint, React field or CLI flag.

Defaults live here and nowhere else; the `settings` table stores only departures.

Reading never fails a run: an unreadable, unmigrated or corrupt store falls back to the declared default.
Writing is strict, bounded, and refused on anything the registry does not declare.

`config/policy.json` and its rails do not move here: a rail is reviewed in a diff, read by two languages and
pinned by tests. The one policy thing a form writes is `ask.*`, into the gateway's overlay, and it only
narrows.
"""

from __future__ import annotations

import contextlib
import inspect
import json
import sqlite3
from typing import Any

# Re-exported, not re-declared: `Setting` and the constants live in `settingtypes.py`; callers import them
# here.
from core.tools.settingtypes import (                                    # noqa: F401
    BINDINGS, CONVERSATION, GLOBAL, SCOPES, SOURCES,
    BadValue, Override, ReadOnly, Setting, UnknownSetting,
)
from core.tools import overlay as overlay_mod
from core.security import gateway_client
from core.security import rails as rails_mod
from core.settings import retention
from core.settings import tz as tz_mod
from core.tools import rolelevers

__all__ = [
    "Setting", "REGISTRY", "GLOBAL", "CONVERSATION", "SOURCES", "BINDINGS", "RAILS",
    "UnknownSetting", "BadValue", "ReadOnly", "ASK_FAMILIES",
    "describe", "effective", "get", "legacy", "set_value", "set_values", "clear", "registry", "rails",
]


#: The lever that sets how many background tasks run at once, and the policy key that bounds it.
SLOTS_KEY = "subagents.slots"
#: The mode a conversation starts in when its creator names none (`core.agent.loop.mode.default`).
MODE_KEY = "chat.mode"
SLOTS_CEILING_KEY = "max_subagent_slots"


def slots_ceiling() -> int:
    """The policy's ceiling on background tasks at once; refuses, naming the key, without one."""
    return rails_mod.required_positive_int(SLOTS_CEILING_KEY)


def slots_clamp_reason(value) -> str | None:
    """The sentence that makes the clamp visible: set when the stored value is above the
    policy ceiling, None otherwise (and None while the ceiling cannot be read)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        ceiling = slots_ceiling()
    except rails_mod.PolicyKeyError:
        return None
    if value <= ceiling:
        return None
    return (f"{value:g} is more than this machine allows: the policy ceiling "
            f"({SLOTS_CEILING_KEY} in config/policy.json) is {ceiling}, so {ceiling} run at once.")


def _reg(*settings: Setting) -> dict[str, Setting]:
    return {s.key: s for s in settings}


#: The levers on the settings screen: the name, the chat chain, the daily ceiling, and what asks first. A
#: lever returns to this file only with evidence somebody turned it.
REGISTRY: dict[str, Setting] = _reg(
    Setting(
        key="assistant.name",
        label="Name",
        # The one setting that is not a number: what it calls itself is the owner's to pick.
        help="What it calls itself, in chat and in its memory.",
        default="Assistant", kind="string", group="general", scopes=(GLOBAL,),
        featured=True,
    ),
    Setting(
        key="assistant.avatar",
        label="Avatar",
        help="The mark, an initial or a glyph — where the product shows itself.",
        default="mark", kind="enum", choices=("mark", "initial", "glyph"), group="general",
        scopes=(GLOBAL,),
    ),
    Setting(
        key="assistant.proactivity",
        label="Proactivity",
        help="How much it suggests unasked: quiet suggests nothing, balanced a short morning brief and cards worth an interruption, proactive also drafts, ideas and goals. "
             "Whatever it suggests arrives as a card set to Ask, and it never contacts anyone on its own.",
        default="balanced", kind="enum", choices=("quiet", "balanced", "proactive"), group="general", scopes=(GLOBAL,),
    ),
    Setting(
        key="setup.state",
        label="First-run setup",
        help="Whether the first-run steps are finished or skipped. While it is new, a stack with no chats yet opens them from the start page; Settings > Setup runs them again, and nothing they set up is deleted.",
        default="new", kind="enum", choices=("new", "done"), group="general", scopes=(GLOBAL,),
    ),
    Setting(
        key="setup.preset",
        label="Use case",
        help="What the owner said they will use it for in the first-run steps (`GET /spaces/presets`). It starts the install cards of that preset's spaces and suggests its connectors; "
             "it installs nothing and removes nothing, and the spaces and connectors already there stay.",
        # EMPTY UNTIL CHOSEN, and the choices are the ids of `config/spaces/presets/*.json`, which `tests/spaces/test_space_presets.py` holds the same.
        default="", kind="enum", choices=("", "documents", "work", "personal", "custom"), group="general", scopes=(GLOBAL,),
    ),
    Setting(
        key="assistant.owner",
        label="Owner",
        help="Who it's for, in its own words. Blank keeps OPENASSIST_OWNER, or \"the owner\".",
        default="", kind="string", group="general", scopes=(GLOBAL,),
    ),
    Setting(
        key="caps.metered_budget_usd_per_day",
        label="Daily ceiling",
        help="What a day may cost on endpoints that bill you. 0 refuses them. It can lower the vault's own daily cap, never raise it.",
        # Small on purpose: the only number here that stops a real bill on somebody's own key. The screen
        # shows it only while a metered endpoint exists.
        default=5.0, kind="float", minimum=0.0, maximum=1000.0,
        unit=" USD/day", group="budget", scopes=(GLOBAL,), featured=True,
    ),
    Setting(
        key=MODE_KEY,
        label="Mode of a new conversation",
        help="Manual asks before every edit and command; read-only commands run. Accept edits (the default) lets edits in "
             "the sandbox run, Plan shows a plan first, Auto also lets the sandbox's deletes and fetched code run. The sentinel holds "
             "every other line in all four.",
        default="accept_edits", kind="enum", choices=("manual", "accept_edits", "plan", "auto"), group="general",
        scopes=(GLOBAL,), retired=(("ask", "manual"), ("act", "manual")),          # core.agent.loop.mode.LEGACY
        # ON THE POLICY VOLUME, as `approvals.reauth` is: the agent writes openassist.db, and a row there would start every new chat wider.
        binding="routing", nest="chat", field="mode",
    ),
    Setting(
        key=SLOTS_KEY,
        label="Background tasks at once",
        help="How many background tasks may run together. More wait their turn.",
        # No maximum of its own: the bound is the policy's `max_subagent_slots`. A stored value above it is
        # kept, used as the ceiling, and said so in `inert`.
        default=2, kind="int", minimum=1, group="general", scopes=(GLOBAL,),
        inert=lambda value=None: slots_clamp_reason(value),
    ),
    Setting(
        key=retention.KEY,
        label="Keep prompt and response text",
        help="Off: the trace keeps sizes and token counts, not the words. On: the composed "
             "prompt and each call’s text are kept for the days you choose.",
        # 0 is off. `choices` are the policy's day counts as text; the ceiling is clamped and said in `inert`.
        default=0, kind="int", minimum=0, unit=" days", group="general", scopes=(GLOBAL,),
        choices=tuple(str(d) for d in retention.options()),
        inert=lambda value=None: retention.clamp_reason(value),
    ),
    Setting(
        key=retention.LOG_KEY,
        label="Log retention",
        help="How long runs and their traces are kept. Older ones are deleted each night. What they cost stays in Usage's total; By task no longer counts them. The audit chain is kept for ever.",
        # THE RUN ITSELF, not the words of a call (`retention.days`). Three choices, a floor of the first, and 90 until the owner says otherwise.
        default=retention.LOG_DEFAULT, kind="int", minimum=retention.LOG_FLOOR, maximum=retention.LOG_CEILING, unit=" days", group="general", scopes=(GLOBAL,),
        choices=tuple(str(d) for d in retention.LOG_CHOICES),
    ),
    # `approvals.reauth` and `ntfy.topic` live on the policy volume, not the `settings` table: the agent
    # writes openassist.db, and a row there could take the password off every card or silence the chain-break
    # alarm. `ntfy.topic` is drawn on Settings › Security and read by `core/jobs/ntfy.target`; host
    # `tool_hosts.ntfy_post`.
    Setting(
        key="approvals.reauth",
        label="Ask for your password on a card",
        help="Auto (the default): Risky over plain HTTP from another device, Off over HTTPS or on this machine alone. Off: a card's Allow is "
             "one tap; the agent cannot reach it. Risky: a card that can't be undone or that grants more asks for it, the defence against a "
             "copied sign-in. Always: every Allow.",
        default="auto", kind="enum", choices=("auto", "off", "risky", "always"), group="advanced", scopes=(GLOBAL,),
        binding="routing", nest="approvals", field="reauth",
    ),
    Setting(
        key="ntfy.topic",
        label="ntfy topic",
        help="Your own ntfy topic: the chain check posts a break to it, the analyst its criticals.",
        default="", kind="string", group="access", scopes=(GLOBAL,),
        binding="routing", nest="ntfy", field="topic",
        # Empty is "push off": `core/jobs/ntfy.target` reads it as no topic, so no alert is posted.
        allow_empty=True,
    ),
)


#: What asks first, one row per family: `(family, label, what it governs)`. Stored in the gateway's overlay
#: (`binding="policy"`); `spend` is read by the loop's metered-call admission
#: (`core/agent/loop/run.budget_remaining`). The rows are the families `gateway/internal/policy/ask.go` validates;
#: `gateway/testdata/ask-levers.json` holds both. The lever only narrows: `ask` or `deny`; `spend` is `allow`
#: (within the daily ceiling) or `deny`; `read` defaults to `allow`. `unattended`: `park` files a card for the
#: morning (default), `deny` refuses (docs/specs/park-resume.md). No posture lets a paused act through
#: (CLAUDE.md invariant 5).
ASK_FAMILIES: tuple[tuple[str, str, str], ...] = (
    ("read", "Read", "A page from a host this machine does not fetch from without asking."),
    ("write", "Write", "A file write that cannot be undone, outside the run's own scratch."),
    ("send", "Send", "Any tool call that carries content off this machine."),
    ("spend", "Spend", "A model call on an endpoint that bills you, within the daily ceiling."),
    ("shell", "Irreversible shell", "A shell command that cannot be undone, such as rm."),
    ("private", "Private data leaving", "When your private words (an ID number, a line from your notes, text this chat read) would be sent in a search or a web address. "
                                          "A card means the model pasted your words. The check sees only pasted words, so something can leave without a card."),
    ("unattended", "Unattended writes", "A write a task needs your yes for when no one is watching: kept as a card for the morning, or refused."),
)


#: A family's shipped word and the words it offers, where they are not `ask` and `ask` / `deny`.
_ASK_OFFER: dict[str, tuple[str, tuple[str, ...]]] = {
    "read": ("allow", ("allow", "ask", "deny")),
    "spend": ("allow", ("allow", "deny")),
    "unattended": ("park", ("park", "deny")),
}


def _ask_registry() -> dict[str, Setting]:
    out: dict[str, Setting] = {}
    for order, (family, label, what) in enumerate(ASK_FAMILIES, start=1):
        default, choices = _ASK_OFFER.get(family, ("ask", ("ask", "deny")))
        out[f"ask.{family}"] = Setting(
            key=f"ask.{family}", label=label, help=what, default=default, kind="enum", choices=choices,
            group="ask", binding="policy", nest="ask", field=family, order=order,
            featured=True)
    return out


def registry() -> dict[str, Setting]:
    """Every lever, including the ones generated from files that change without a release.

    `REGISTRY` is the declared set; validate an incoming key against this one, or the chain and every ask
    lever read as "unknown setting".
    """
    # The chat chain lives in `core/tools/rolelevers.py`, keeping this file's import graph flat.

    out = dict(REGISTRY)
    out.update(rolelevers.levers(Setting))
    out.update(_ask_registry())
    out[tz_mod.KEY] = _tz_lever()
    return out


def _tz_lever() -> Setting:
    """The owner's timezone (`core.settings.tz`). Generated: its default is the zone in force while none is
    chosen, and its choices are the IANA zones this machine knows. On the routing overlay, since every process
    reads it."""
    return Setting(
        key=tz_mod.KEY, label="Time zone",
        help="Memory's days, quiet hours and tasks on your zone follow this. The daily spend limit still resets at midnight UTC.",
        default=tz_mod.fallback_name(), kind="enum", choices=tz_mod.zones(), group="general",
        scopes=(GLOBAL,), binding="routing", nest=tz_mod.NEST, field=tz_mod.FIELD,
    )


#: Configuration that is deliberately not turnable, shown with its file and reason, so the screen does not
#: under-report the machine.
RAILS: tuple[dict[str, str], ...] = (
    {"name": "What may reach the cloud",
     "file": "config/policy.json",
     "why": "A rail is reviewed in a diff, read by two languages and pinned by tests. This "
            "one decides whether a health question can leave the machine; it is not a "
            "number to type into a form at 10pm."},
    {"name": "Which tools this machine may use, and whether they may leave the box",
     "file": "config/policy.json",
     "why": "Enforced by the Go gateway, which loads it at boot and swaps only on an "
            "explicit reload. Two processes have to agree about it, so it changes in one "
            "place and both are told."},
    {"name": "A provider key lives in the vault, and only the credentials process holds it",
     "file": "AGENTS.md · hostd/",
     "why": "There is no configuration for it on purpose: nothing reads a key from the "
            "process environment, and the only process that ever holds one is hostd. This "
            "build is API-key only: there is no login-based seat, and a screen about a "
            "mechanism that describes a mechanism it replaced is worse than no screen."},
    {"name": "What a scheduled job runs, its caps, and whether it may reach the cloud",
     "file": "config/schedule.json",
     "why": "Only the on/off switch is turnable, on Tasks. An unattended job whose command a "
            "form could rewrite is a run nobody reviewed."},
)


def rails() -> tuple[dict[str, str], ...]:
    return RAILS


# ----------------------------------------------------------------------------- reading

def _file_value(setting: Setting) -> tuple[Any, bool]:
    """(value, overridden) for a file-backed lever, reading the overlay over the default."""

    over = overlay_mod.read(setting.binding)
    holder = overlay_mod.nested(over, setting.nest)
    if isinstance(holder, dict) and setting.field in holder:
        try:
            return setting.coerce(holder[setting.field]), True
        except BadValue:
            return setting.default, False     # a corrupt overlay reads as the default
    return setting.default, False


def _rows(conn: sqlite3.Connection, scope: str, scope_id: str,
          known: dict[str, Setting] | None = None) -> dict[str, Any]:
    """Raw overrides for one scope. Never raises: an unmigrated database has no overrides.

    `known` is the whole registry, generated levers included, or their rows read back as defaults. The caller
    passes it so a read does no disk I/O.
    """
    known = registry() if known is None else known
    try:
        cur = conn.execute(
            "SELECT key, json, source, updated_ms FROM settings "
            "WHERE scope = ? AND scope_id = ?",
            (scope, scope_id))
    except sqlite3.Error:
        return {}
    out: dict[str, Override] = {}
    for row in cur.fetchall():
        seq = tuple(row)
        key, blob, who, when = seq[0], seq[1], seq[2], seq[3]
        setting = known.get(key)
        if setting is None or setting.binding != "store":
            # A file-bound lever is read from its file only: a row here is one the agent wrote.
            continue
        try:
            raw = json.loads(blob)
            value = setting.coerce(dict(setting.retired).get(raw, raw) if isinstance(raw, str) else raw)
        except (ValueError, TypeError):
            continue          # a corrupt row falls back to the default, loudly nowhere
        out[key] = Override(value=value,
                            set_by=who if who in SOURCES else None,
                            updated_ms=when if isinstance(when, int) else None)
    return out


def effective(conn: sqlite3.Connection | None, *, conversation: str | None = None) -> dict:
    """Every setting's current value and where it came from ("the default" vs "you set it")."""
    out: dict[str, dict] = {}
    known = registry()
    for key, setting in known.items():
        if setting.binding == "store":
            out[key] = {"value": setting.default, "source": "default", "scope": None,
                        "set_by": None, "updated_ms": None}
        else:
            # A file-bound lever has no conversation scope or row: the overlay alone says default or changed.
            value, overridden = _file_value(setting)
            # Its provenance is unknowable: the overlay's mtime is any key's, so both halves stay `None`.
            out[key] = {"value": value,
                        "source": "set" if overridden else "default",
                        "scope": GLOBAL if overridden else None,
                        "set_by": None, "updated_ms": None}
    if conn is None:
        return out
    for key, row in _rows(conn, GLOBAL, "", known).items():
        out[key] = {"value": row.value, "source": "set", "scope": GLOBAL,
                    "set_by": row.set_by, "updated_ms": row.updated_ms}
    if conversation:
        for key, row in _rows(conn, CONVERSATION, conversation, known).items():
            # Conversation beats global: the narrower statement.
            out[key] = {"value": row.value, "source": "set", "scope": CONVERSATION,
                        "set_by": row.set_by, "updated_ms": row.updated_ms}
    return out


def get(conn: sqlite3.Connection | None, key: str, *,
        conversation: str | None = None) -> Any:
    """One setting's effective value. Raises `UnknownSetting` for an undeclared key —
    a typo in a caller must not silently read as `None`."""
    if key not in registry():
        raise UnknownSetting(key)
    return effective(conn, conversation=conversation)[key]["value"]


#: File-bound levers whose old `settings` row is still read, narrow-only (`legacy`), with the stored words
#: that name no choice (`act` was the run with no mode).
LEGACY_READ = {MODE_KEY: frozenset({"act"})}


def legacy(conn: sqlite3.Connection | None, key: str) -> Any:
    """The global `settings` row a file-bound lever kept before it moved to its file; None for none or
    unreadable. The agent writes this table, so a caller may only narrow with it (`core.agent.loop.mode.default`);
    the owner's own write or clear drops the row (`_drop_legacy`). Only `LEGACY_READ` levers answer."""
    setting = registry().get(key)
    if conn is None or setting is None or key not in LEGACY_READ:
        return None
    try:
        row = conn.execute("SELECT json FROM settings WHERE scope = ? AND scope_id = '' AND key = ?", (GLOBAL, key)).fetchone()
        raw = json.loads(row[0]) if row is not None else None
        return None if raw is None or raw in LEGACY_READ[key] else setting.coerce(dict(setting.retired).get(raw, raw) if isinstance(raw, str) else raw)
    except (sqlite3.Error, ValueError, TypeError):
        return None


#: Writers whose write is the owner's own choice and may drop the narrowing `legacy` row; the agent's tool
#: writes with no tap, so its write keeps it.
_OWNER_SOURCES = frozenset({"owner", "cli"})


def _drop_legacy(conn: sqlite3.Connection | None, key: str, source: str) -> None:
    if key not in LEGACY_READ or source not in _OWNER_SOURCES:
        return
    with contextlib.suppress(sqlite3.Error, AttributeError):
        conn.execute("DELETE FROM settings WHERE scope = ? AND scope_id = '' AND key = ?", (GLOBAL, key))


def _inert_row(setting: "Setting", value: Any = None) -> dict:
    """`{"inert": "<sentence>"}` when this lever cannot act, `{}` when it can. A raising predicate reads as
    "can act"."""
    check = getattr(setting, "inert", None)
    if not callable(check):
        return {}
    try:
        # A predicate naming a `value` parameter gets the effective value (the slots clamp); others take
        # nothing.
        wants_value = "value" in inspect.signature(check).parameters
        reason = check(value=value) if wants_value else check()
    except Exception:                                                     # noqa: BLE001
        return {}
    return {"inert": reason} if reason else {}


def describe(conn: sqlite3.Connection | None = None, *,
             conversation: str | None = None) -> dict:
    """The whole registry plus current values — everything a UI needs to draw the screen,
    in one call, so a new lever never needs a frontend change."""
    all_settings = registry()
    values = effective(conn, conversation=conversation)
    ordered = sorted(all_settings, key=lambda k: (all_settings[k].order, k))
    return {
        "scopes": list(SCOPES),
        "conversation": conversation,
        "settings": [
            {**all_settings[key].to_dict(), **values[key], **_inert_row(all_settings[key], values[key]["value"])}
            for key in ordered
        ],
        "rails": [dict(rail) for rail in rails()],
    }


# ----------------------------------------------------------------------------- writing

def _prepare(conn: sqlite3.Connection, key: str, value: Any, *,
             scope: str, scope_id: str, source: str) -> tuple[Setting, Any]:
    """Every check before a write (unknown key, scope, conversation id, source, bounds), so a batch validates
    every key before writing any. Raises what `set_value` raises; reads and writes nothing.
    """
    setting = registry().get(key)
    if setting is None:
        raise UnknownSetting(key)
    if setting.read_only:
        raise ReadOnly(setting.read_only)
    if scope not in setting.scopes:
        raise BadValue(f"{key} cannot be set per {scope}")
    if scope == CONVERSATION and not scope_id:
        raise BadValue(f"{key} needs a conversation id to be set per conversation")
    if source not in SOURCES:
        raise BadValue(f"unknown source {source!r}")
    return setting, setting.coerce(value)


#: The chat chain's lever, and the field beside it that records the chain the owner wrote (`core.config.routing.Dial.chain_kept`).
CHAIN_KEY, CHAIN_KEPT_FIELD = "models.chain", "chain_kept"


def _commit(conn: sqlite3.Connection, setting: Setting, coerced: Any, *,
            scope: str, scope_id: str, source: str, now_ms: int | None) -> Any:
    """Write one value `_prepare` already validated; nothing here raises for a reason a caller could catch
    earlier."""
    if setting.binding != "store":
        # Writing the shipped default to the overlay deletes the key, so a later release's default still
        # applies.

        changed = overlay_mod.write_key(setting.binding, setting.field, coerced,
                                        default=setting.default, nest=setting.nest)
        if setting.key == CHAIN_KEY:
            # THE OWNER'S CHAIN IS KEPT AS WRITTEN (`Dial.chain_kept`): its backups answer; one never written here does not.
            overlay_mod.write_key(setting.binding, CHAIN_KEPT_FIELD, coerced, default=setting.default, nest=setting.nest)
        _drop_legacy(conn, setting.key, source)
        if changed and setting.binding == "policy":
            _tell_the_guard()
        return coerced

    if now_ms is None:
        from core.types import now_ms as _now
        now_ms = _now()
    conn.execute(
        "INSERT INTO settings (scope, scope_id, key, json, source, updated_ms) "
        "VALUES (?,?,?,?,?,?) ON CONFLICT(scope, scope_id, key) DO UPDATE SET "
        "json = excluded.json, source = excluded.source, updated_ms = excluded.updated_ms",
        (scope, scope_id if scope == CONVERSATION else "", setting.key,
         json.dumps(coerced), source, now_ms))
    return coerced


def set_value(conn: sqlite3.Connection, key: str, value: Any, *,
              scope: str = GLOBAL, scope_id: str = "", source: str = "owner",
              now_ms: int | None = None) -> Any:
    """Store one override. Validates against the registry and returns the stored value.

    Strict on every axis, because a human is watching; the read path is forgiving for the opposite reason.
    """
    setting, coerced = _prepare(conn, key, value, scope=scope, scope_id=scope_id,
                                source=source)
    return _commit(conn, setting, coerced, scope=scope, scope_id=scope_id, source=source,
                   now_ms=now_ms)


def set_values(conn: sqlite3.Connection, values: dict[str, Any], *,
               scope: str = GLOBAL, scope_id: str = "", source: str = "owner",
               now_ms: int | None = None) -> dict[str, Any]:
    """Store a whole batch, all-or-nothing, as `PUT /api/v1/settings` promises.

    A database rollback cannot undo an overlay file already written for a file-bound lever, so every key is
    validated with `_prepare` before `_commit` writes any of them.
    """
    prepared = {key: _prepare(conn, key, value, scope=scope, scope_id=scope_id,
                              source=source)
               for key, value in values.items()}
    return {key: _commit(conn, setting, coerced, scope=scope, scope_id=scope_id,
                         source=source, now_ms=now_ms)
           for key, (setting, coerced) in prepared.items()}


def clear(conn: sqlite3.Connection, key: str, *,
          scope: str = GLOBAL, scope_id: str = "") -> bool:
    """Drop an override so the declared default applies again. True if a row went."""
    setting = registry().get(key)
    if setting is None:
        raise UnknownSetting(key)
    if setting.binding != "store":
        if scope != GLOBAL:
            return False                     # a file holds one global value: a conversation's clear must not drop it
        cleared = overlay_mod.clear_key(setting.binding, setting.field, nest=setting.nest)
        if setting.key == CHAIN_KEY:
            overlay_mod.clear_key(setting.binding, CHAIN_KEPT_FIELD, nest=setting.nest)
        _drop_legacy(conn, setting.key, "owner")      # reached only from the owner's routes; no tool clears a lever
        if cleared and setting.binding == "policy":
            _tell_the_guard()
        return cleared
    cur = conn.execute(
        "DELETE FROM settings WHERE scope = ? AND scope_id = ? AND key = ?",
        (scope, scope_id if scope == CONVERSATION else "", key))
    return bool(cur.rowcount)


def _tell_the_guard() -> str:
    """Reload the gateway after an `ask` lever moved, and return why not if it did not.

    Never raises into the write: the gateway loads the overlay at its next start, and `core/jobs/security.py`
    reports a gateway whose sha is not the files'.
    """

    try:
        return gateway_client.reload()
    except Exception as exc:                                              # noqa: BLE001
        return f"{type(exc).__name__}: {exc}"

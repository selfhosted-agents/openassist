"""What asks for the owner's password before a browser may do it (rt-31, interim), and the table of every owner route.

THE CLAIM, and no more: a copied session cookie alone cannot (1) make or widen a STANDING permission, or (2) allow an action
marked destructive or irreversible. A single ordinary send or write at Ask stays one tap. The password is checked on the
server, on the very request that does the thing, by one gate (`core/api/v1/account.require_presence`); the operator's bearer
is exempt. What it does not stop: script running in the page reads a typed password, plain HTTP on a LAN shows it, and a
password once seen is replayable. Passkeys over the card's fingerprint are not built.

ONE WINDOW, AND ONLY ONE. A proof is good for the one request that carries it and is never remembered on the session: a remembered
proof is exactly what a copied cookie would ride. The single exception is the first-run grace (`core/security/firstrun.py`): the session
that made the instance's first account from the page may do what `FIRST_RUN` names (the chat model; a provider's first key or address)
with no password, until the first-run steps are done or `setup.state` is written by anyone, 30 minutes pass, or it signs out; once per
instance, never by a sign-in, and never for a card.

THE CARD CLASSIFIER KEYS ON FACTS, never on the rule that happened to mint the card, and fails closed: a card is high-stakes
when ANY of these holds, and a card whose facts are missing, or whose kind or rule is not named here, is high-stakes too. The rule column
is the room's to write (the cell mounts the state database; the decision MAC binds the call, not the rule), so on a card that holds a call
it only ever adds an ask: one tap also needs the sentinel's own word on the call, its verified verdict (`core.security.modeverdict`) or the
park it filed, and a card with neither asks. A console-only rule never takes a plugin tool's card out of the plugin checks (`approval_kind.judged_kind`).
  * the allow writes a grant: `always`, `run` (the rest of this task), `mark`, or `chat` and `chat-prefix` (the rest of this chat);
  * the allow carries an edited call (`amended_input`): an edited call is a different call;
  * a plugin tool its server labels destructive, or one with no read, write or send label at all, under ANY rule;
  * a plugin tool's card under any rule not in `PLUGIN_ONE_TAP_RULES` (a send to an address from outside, an effect the sentinel could
    not read, which it files as that at Ask as at Allow and whichever one-tap pause raised the card, a tap it could not verify, a rule
    nobody has named): its sealed label makes a card ask, and never alone makes one one tap;
  * a plugin tool's mode card (`MODE:ask`, `MODE:plan`) unless the sentinel's verified verdict on the call is an allow or a pause under
    `PLUGIN_ONE_TAP_RULES` (`core.security.modeverdict`): the mode files the card before the sentinel sees the call, so the rule says nothing;
  * a built-in tool the sentinel held as irreversible from its content (`irreversible-needs-approval` on a call that is not a
    plugin tool's: every plugin tool at Ask is filed under that rule, `irreversible = asked`, so for a plugin tool it is the Ask hold),
    but for the loop's own `bash` in the runner on a line held ONLY for code the sentinel cannot read (its signed `unread`, so
    `modeverdict.ordinary`): that code reaches nothing but the runner's scratch, so its Allow once stays one tap;
  * private data leaving, a new endpoint, a task turned on, a plugin installed or updated;
  * a shell card unless the sentinel's verified verdict is ordinary (`modeverdict.ordinary`: the line is not irreversible, or for the loop's
    own `bash` in the runner is held only for code it cannot read) and the card's rule may name one tap (`ONE_TAP_RULES`; for the
    runner's `bash` also `effect-not-understood`, a write the sentinel could not place, and the unread hold): `rm` and `git push` ask,
    `git clone` and `python3 -m pip --version` in the runner do not, and on the `host` driver both ask;
  * a built-in tool's card under any rule not in `ONE_TAP_RULES`;
  * a mode's card (`MODE:ask`, `MODE:plan`) for a built-in tool that is not a read, unless the sentinel's own verdict on the call, asked by
    the console and signed by the sentinel (`core.security.modeverdict`), says the same card in Act would be one tap: `ls` or a write
    inside a granted folder is one tap; a call the sentinel would pause for the shell or a write tool, an irreversible one, or a card with
    no verdict that verifies asks.

`ROUTES` is the closed table of every mutating owner route: gated (and when) or exempt (and why). Loosening needs the
password; tightening never does. `tests/architecture/test_presence_routes.py` fails on a route the table does not name.
"""

from __future__ import annotations

from dataclasses import dataclass

from core.security.approvals import ALWAYS, PRIVATE_DATA_RULE
from core.security.audit import RETIRED_RULES
from core.security.rulewords import rule_name

__all__ = ["CARD_RULES", "ONE_TAP_RULES", "PLUGIN_ONE_TAP_RULES", "MODE_RULES", "BUILTIN_READ_ONLY", "BUILTIN_UNSURE", "BUILTIN_BY_RULE", "SHELLS", "RUNNER_SHELL", "GRANT_SCOPES", "MODE_CONTROLLED_RULES", "CHAT_GRANT_RULES", "REAUTH_KEY", "REAUTH_LEVELS",
           "REAUTH_DEFAULT", "resolve_reauth", "card_asks", "mode_asks", "Gated", "Exempt", "ROUTES", "high_stakes", "password_for"]

#: Cards that ask whatever else is true of them, matched on the raw rule.
CARD_RULES = frozenset({PRIVATE_DATA_RULE, "PROVIDER:endpoint", "TASK:create", "PLUGIN:install", "PLUGIN:update", *RETIRED_RULES})

#: The rules under which a BUILT-IN tool's card may be one tap: an ordinary read, send or write, asked about because of where its
#: words came from or because a mode holds every call. A mode's card (`MODE:ask`, `MODE:plan`) is filed BEFORE the sentinel sees the
#: call, and the sentinel's hold accepts that tap whatever rule filed it, so the rule says nothing about the call: the tool decides
#: (`BUILTIN_READ_ONLY`, `BUILTIN_UNSURE`), and the room can rewrite the rule column anyway. `TASK:run` starts one run of a task already
#: on. Every other rule asks: a new rule arrives high-stakes until it is named here. NO CLOUD-ASK RULE IS HERE: the tier question
#: and the flagged-note one (`route_gate.GATE_RULES`) differ only by the room-writable rule column, the tap on either signs the run's cloud
#: route and `plan_resume` resumes on either, so both ask (`tests/api/test_presence_facts.py`).
ONE_TAP_RULES = frozenset({
    "egress-unlisted-asks", "fetch-url-not-issued", "outbound-string-asks", "tainted-turn-asks",
    "path-outside-namespace-needs-grant", "egress-not-allowlisted", "egress-content-to-fetch-only-host",
    "MODE:ask", "MODE:plan", "TASK:run",
})

#: The mode's own rules, and the card a chat files for another space's plugin (`core.agent.spacehold`): each is filed before the sentinel sees the call, so a
#: card under one is decided by the sentinel's recorded verdict (`ordinary`), never by the rule.
MODE_RULES = frozenset({"MODE:ask", "MODE:plan", "SPACE:elsewhere"})

#: The pauses under which a PLUGIN tool's card may be one tap, if its sealed label is a read, write or send not labelled destructive:
#: the hold its Ask position raises (the sentinel files every plugin tool at Ask under `irreversible-needs-approval`, with
#: `irreversible = asked`: gateway/internal/policy/rules_impl.go `ruleHold`), and the pauses about where its words came from or where
#: they go that are one tap for a built-in tool too. Every other rule asks: `recipient-from-outside-asks` (a send to an address the owner
#: did not type, rt-10), `effect-not-understood`, `approval-unverified`, `outside-span-asks`, and a rule added tomorrow. Held in lockstep
#: with `modeverdict._PLUGIN_PAUSES` and with every rule `gateway/internal/policy/rules.go` mints (`tests/api/test_presence_facts.py`).
PLUGIN_ONE_TAP_RULES = frozenset({
    "irreversible-needs-approval", "egress-unlisted-asks", "fetch-url-not-issued", "outbound-string-asks", "tainted-turn-asks",
    "egress-not-allowlisted", "egress-content-to-fetch-only-host",
})

# EVERY BUILT-IN TOOL IS IN EXACTLY ONE OF THE THREE TABLES BELOW: a tool of the gateway's effect table (gateway/internal/effects/table.go,
# both lanes' spellings) or of the loop's registry (`core.tools.registry.names()`) that is in none, or in two, fails
# `tests/api/test_presence_facts.py`, and so does a name in a table that neither language has.

#: The built-in tools that only read (`core/agent/loop/mode.READ_ONLY`, held in lockstep by `tests/api/test_account.py`): one tap under any
#: rule but the sentinel's irreversible hold.
BUILTIN_READ_ONLY = frozenset({"load_skill", "memory_read", "memory_search", "recall_output", "system_state", "history_read", "tool_search"})

#: The built-in tools whose call may be one that cannot be taken back: the policy's `irreversible_tools` (in lockstep with
#: `config/policy.json`) and every spelling of a shell the gateway knows (gateway/internal/shell `ToolNames`, matched in any case as `IsTool`
#: matches it: `bash` is the loop's, `Bash` a harness's), whose irreversible lines only the sentinel's patterns can tell. A write tool's card
#: asks under any rule but a mode's, where the sentinel's recorded verdict tells the two apart; a shell's card is told apart by that verdict
#: under any one-tap rule (`_shell_one_tap`).
SHELLS = frozenset({"Bash", "bash", "sh", "shell", "run_command", "execute_command"})
BUILTIN_UNSURE = frozenset({"Write", "Edit", "NotebookEdit", "WebFetch", "write_file", "memory_edit_head", "delete_note", "move_note"}) | SHELLS
_SHELLS_ANY_CASE = frozenset(name.lower() for name in SHELLS)
#: The loop's own shell: `modeverdict.RUNNER_SHELL`, in lockstep (`tests/api/test_account.py`; imported, it would be a cycle through `approvals`).
RUNNER_SHELL = "bash"

#: Every other built-in tool: its card is judged by the rule that filed it (`ONE_TAP_RULES`) or, on a mode's card, by the sentinel's verdict.
#: `web_fetch` is here and not with `WebFetch`: it is the fetch this gateway performs itself, one url argument and no body, which the policy
#: lets flow with an audit row and pauses only under the egress, issued-url, outbound-string and tainted-turn rules (effects/table.go);
#: `WebFetch` is a harness's own fetch, with no pinned dial, which the policy holds as irreversible.
BUILTIN_BY_RULE = frozenset({
    "web_fetch", "web_search", "fetch_source", "memory_write", "spawn", "heavy", "join", "create_standing_task", "save_report", "get_settings", "set_setting", "settings",
    "read_note", "search_sources", "edit_note", "write_note", "cve_lookup", "ntfy_post", "registry_get", "registry_search", "npm_get", "pypi_get", "audit_read",
    "Read", "Glob", "Grep", "LS", "NotebookRead", "WebSearch", "Agent", "Task", "TodoWrite", "ToolSearch", "Skill",
})

#: Scopes whose allow writes a grant that outlives this one call. `chat` and `chat-prefix` are "Allow for this chat" (`policy/classgrants.go`).
GRANT_SCOPES = frozenset({ALWAYS, "run", "mark", "chat", "chat-prefix"})

#: The rules a mode may change the ask of (`gateway/internal/policy/modes.go` `modeControlled`): the only cards "Allow for this chat" is
#: offered on. Every other rule is never mode-controlled.
MODE_CONTROLLED_RULES = frozenset({"tainted-turn-asks", "irreversible-needs-approval", "runs-fetched-code-asks", "effect-not-understood", "manual-asks"})
#: The cards "Allow … in this chat" may be on: a mode-controlled card, and the repeatable provenance asks of a chat's research (a private chat's search or
#: page read, a spawn's brief; `policy/classgrants.go` provenanceCase), each only where the sentinel's signed verdict names its case.
CHAT_GRANT_RULES = MODE_CONTROLLED_RULES | {"outbound-string-asks", "outside-span-asks"}

#: `approvals.reauth`, Settings › Advanced: when a card's allow asks for the password. `auto`, the default, is `resolve_reauth` per request:
#: `off` over a private link, `risky` otherwise. `off` never asks (no agent or room credential reaches decide: `_base.require_token`, the bearer
#: table, the decision MAC); `risky` is `high_stakes` (the copied-cookie defence: the cookie is `Secure` only over HTTPS, so on plain HTTP across
#: a LAN it can be sniffed); `always`, every allow. Lowering it asks for the password (`SETTING_RULES`), and every non-card route of `ROUTES`
#: keeps its own whatever it says. A chat-channel decide, when built, reads `risky` at the least.
REAUTH_KEY = "approvals.reauth"
REAUTH_LEVELS = ("auto", "off", "risky", "always")
REAUTH_DEFAULT = "auto"


def resolve_reauth(level: object, *, private_link: bool) -> object:
    """`auto` as this request meets it: `off` over a private link (HTTPS, or a console only this machine reaches: `account.private_link`),
    `risky` otherwise. Every other level is the owner's own."""
    if level == "auto":
        return "off" if private_link else "risky"
    return level


def card_asks(level: object, high: bool) -> bool:
    """Does a card's allow ask for the password, at reauth `level`, when the classifier calls it `high`? An unknown level is `risky`."""
    if level == "off":
        return False
    if level == "always":
        return True
    return high

#: The plugin-tool labels that make a held call an ordinary one (`approval_queue._seal_effects`).
_LABELLED = frozenset({"read", "write", "send"})


def high_stakes(rule: str | None, *, scope: str | None, kind: str | None, effect: str | None = None,
                destructive: bool = False, amended: bool = False, tool: str | None = None, ordinary: bool = False,
                holds_call: bool = True) -> bool:
    """Does an ALLOW of this card, with this scope, need the password from anything but the bearer? See the module. `ordinary` is
    `modeverdict.ordinary(row)` (or `parked_ordinary` for a morning card): the sentinel's own word that the call is neither irreversible nor
    held under a rule that asks. `holds_call` is `modeverdict.holds_call(row)`: False only for the console's own cards (a task's run, the
    cloud ask), whose tool column names no tool, so the sentinel can never spend a tap on one on a held call.

    THE RULE COLUMN ONLY EVER ADDS AN ASK on a card that holds a call: the room writes it and the decision MAC does not bind it, so one
    tap needs `ordinary` as well as a one-tap rule, and a card with no verdict that verifies asks."""
    if scope in GRANT_SCOPES or amended:
        return True
    raw = rule or ""
    if raw in CARD_RULES or rule_name(raw) == PRIVATE_DATA_RULE:
        return True
    if kind == "plugin_tool":
        # THE SEALED LABEL ONLY EVER ADDS AN ASK: one tap needs the call's own facts too, the sentinel's verified verdict on the call
        # (`ordinary`) and, off a mode's card, a pause the rule column names one tap.
        if destructive or effect not in _LABELLED or not ordinary:
            return True
        if raw in MODE_RULES:
            return False
        return raw not in PLUGIN_ONE_TAP_RULES and rule_name(raw) not in PLUGIN_ONE_TAP_RULES
    if kind in ("task_run", "other"):
        shell = (tool or "").lower() in _SHELLS_ANY_CASE
        if rule_name(raw) == "irreversible-needs-approval" and tool != RUNNER_SHELL:
            return True
        if tool in BUILTIN_READ_ONLY:
            return False
        if raw in MODE_RULES:
            return not ordinary
        if shell:
            return not (ordinary and _shell_one_tap(raw))
        if tool in BUILTIN_UNSURE:
            return True
        if holds_call and not ordinary:
            return True
        return raw not in ONE_TAP_RULES and rule_name(raw) not in ONE_TAP_RULES
    return True


#: The pauses the loop's own shell takes in one tap beside `ONE_TAP_RULES`: a write the sentinel could not place (a `cd` before a relative write) and
#: a line held only for code the sentinel cannot read, which `modeverdict.ordinary` counts only for `bash` in the runner on a verdict that verifies;
#: and Manual's ask on a line the sentinel read whole (`manual-asks`).
_SHELL_RUNNER_HOLDS = frozenset({"effect-not-understood", "irreversible-needs-approval", "manual-asks"})


def _shell_one_tap(raw: str) -> bool:
    """May a shell card filed under this rule be one tap? The column is the room's, so it only ever adds an ask: the verdict decides the rest."""
    return raw in ONE_TAP_RULES or rule_name(raw) in ONE_TAP_RULES or rule_name(raw) in _SHELL_RUNNER_HOLDS


def password_for(rule: str | None, scopes: list[str] | None, *, kind: str | None, effect: str | None = None,
                 destructive: bool = False, tool: str | None = None, ordinary: bool = False, holds_call: bool = True,
                 reauth: object = "risky") -> list[str]:
    """The scopes, of the ones this card takes, whose allow asks for the password at `reauth`: what the card draws."""
    return [scope for scope in (scopes or ["once"])
            if card_asks(reauth, high_stakes(rule, scope=None if scope == "once" else scope, kind=kind, effect=effect, destructive=destructive,
                                             tool=tool, ordinary=ordinary, holds_call=holds_call))]


# ------------------------------------------------------------------------------------------------ settings that loosen --

@dataclass(frozen=True)
class Order:
    """An enum whose values run from the strictest to the loosest: a move later in `values` loosens; an unknown value is the loosest. A
    `retired` word a stored row may still hold reads as the strictest, so moving off it to any value asks (rt-31: a stored `ask` cleared to
    Plan was read as a move from the loosest)."""
    values: tuple[str, ...]
    retired: frozenset[str] = frozenset()

    def loosens(self, before: object, after: object) -> bool:
        rank = {value: i for i, value in enumerate(self.values)} | dict.fromkeys(self.retired, 0)
        return rank.get(str(after), len(self.values)) > rank.get(str(before), len(self.values))


@dataclass(frozen=True)
class Higher:
    """A number where more is looser (a spend cap); a value that cannot be read loosens."""

    def loosens(self, before: object, after: object) -> bool:
        try:
            return float(after) > float(before or 0)            # type: ignore[arg-type]
        except (TypeError, ValueError):
            return True


@dataclass(frozen=True)
class Destination:
    """Where words or alerts go: a value, or an item of a list, that was not there before loosens; clearing or removing never does."""

    def loosens(self, before: object, after: object) -> bool:
        had = set(map(str, before)) if isinstance(before, (list, tuple)) else ({str(before)} if before else set())
        now = set(map(str, after)) if isinstance(after, (list, tuple)) else ({str(after)} if after else set())
        return bool(now - had)


@dataclass(frozen=True)
class Free:
    """No value of it lets the assistant do more; `why` says so."""
    why: str

    def loosens(self, before: object, after: object) -> bool:
        return False


_NAME_ONLY = Free("a name, a look or a word the assistant uses; nothing it may do")

#: EVERY SETTING the owner can write (`settings.registry()`, the `setting:` rows of `core/settings/surface.py`), with which change
#: loosens. A key with no row here asks on ANY change, and so does dropping it to a looser default (`setting_loosens`).
#: `tests/api/test_account.py` walks the registry and the surface table and fails on a key with no row.
SETTING_RULES: dict[str, Order | Higher | Destination | Free] = {
    "ask.read": Order(("deny", "ask", "allow")),
    "ask.write": Order(("deny", "ask")),
    "ask.send": Order(("deny", "ask")),
    "ask.shell": Order(("deny", "ask")),
    "ask.private": Order(("deny", "ask")),
    "ask.spend": Order(("deny", "allow")),
    "ask.unattended": Order(("deny", "park")),
    "chat.mode": Order(("manual", "plan", "accept_edits", "auto"), retired=frozenset({"ask", "act"})),   # core.agent.loop.mode.LEGACY
    "approvals.reauth": Order(("always", "risky", "auto", "off")),
    "caps.metered_budget_usd_per_day": Higher(),
    "models.chain": Destination(),
    "models.background": Destination(),
    "models.utility": Destination(),
    "models.summariser": Destination(),
    "models.reviewer": Destination(),
    "models.embedder": Destination(),
    "models.reader_class": Order(("local", "auto", "chat")),
    "ntfy.topic": Destination(),
    **{f"models.effort.{role}": Free("how much a model thinks; billed as output under the daily cap, it reaches nothing new")
       for role in ("chat", "background", "reader", "utility", "summariser")},
    "models.embedder_on": Free("the local index of the owner's notes on or off; it sends nothing anywhere"),
    "subagents.slots": Free("how many background tasks run at once; each one's calls meet the sentinel and its cards"),
    "retention.days": Free("how long a run's words are kept on this machine"),
    "retention.logs_days": Free("how long runs are kept on this machine"),
    "assistant.proactivity": Free("how much it suggests unasked; a suggestion acts on nothing"),
    "assistant.tz": Free("the clock tasks run on"),
    "setup.state": Free("whether the first-run steps are done"),
    "setup.preset": Free("what the owner said they will use it for; it installs nothing"),
    "assistant.name": _NAME_ONLY,
    "assistant.owner": _NAME_ONLY,
    "assistant.avatar": _NAME_ONLY,
}


def mode_asks(level: object, before: object, after: object) -> bool:
    """Does moving a chat's mode from `before` to `after` ask for the password at reauth `level`? Only a widening (`chat.mode`'s order), and
    never at `off`, the default: the mode decides which workspace calls skip a card, so it follows the owner's card setting, not the settings
    page's always-ask. An unknown level is `risky`."""
    return level != "off" and setting_loosens("chat.mode", before, after)


def setting_loosens(key: str, before: object, after: object) -> bool:
    """Does moving `key` from `before` to `after` loosen what the assistant may do? A key with no rule loosens on any change."""
    rule = SETTING_RULES.get(key)
    if rule is None:
        return before != after
    return rule.loosens(before, after)


@dataclass(frozen=True)
class Gated:
    """The route calls `require_presence`; `when` says for which requests (loosening ones), and `action` is what the refusal names in
    the owner's words, with the route's path parameters filled in (`{name}`): the password sheet draws it from the server, never from
    the page."""
    when: str
    action: str


@dataclass(frozen=True)
class Exempt:
    """The route needs no password, and why."""
    why: str


_TIGHTENS = Exempt("only takes something away or narrows it")
_NOT_A_PERMISSION = Exempt("changes content or the owner's own view, not what the assistant may do")
_A_TURN = Exempt("one turn or one run; every action in it meets the sentinel and its cards")
_FILES_A_CARD = Exempt("files a card and changes nothing until the card is allowed, and that allow is gated")
_OWNER_ONLY_SECRET = Exempt("checks the current password itself")
_READS = Exempt("reads or tests and writes no permission")

#: Every mutating route on the owner's routers, by `METHOD path`.
ROUTES: dict[str, Gated | Exempt] = {
    "POST /api/v1/approvals/{approval_id}/decide": Gated("an allow the card classifier calls high-stakes", "Allow the card you tapped"),
    "PUT /api/v1/plugins/{name}/tools/{tool}": Gated("the new position is Allow, or Ask for a tool at Off; Off, and Ask from Allow, never ask", "Set {tool} of {name} to Allow, or turn it back on"),
    "PUT /api/v1/plugins/{name}/tools": Gated("`default`, which puts the tools at Off back to Ask; Off never asks", "Turn {name}'s tools back on"),
    "PUT /api/v1/plugins/{name}/switch": Gated("`on`, which puts the tools at Off back where they stood, an Allow among them; `off` never asks, and a connector that is on already moves nothing", "Turn {name}'s tools back on"),
    "POST /api/v1/plugins/{name}/restart": Exempt("stops the connector's idle rooms, which the next call starts again; grants nothing"),
    "POST /api/v1/plugins/{name}/try-now": Exempt("ends the broker's own wait after failed starts; the next start is the same ticketed start any call makes"),
    "PUT /api/v1/plugins/{name}/settings": Gated("a folder is added or widened to read and write; an override (tier or runtime) can move either way, so any override asks", "Change the folders or the safety level of {name}"),
    "POST /api/v1/plugins/{name}/folders": Gated("always: it adds a folder the connector may reach", "Allow changes in a folder for {name}"),
    "DELETE /api/v1/plugins/{name}/folders": _TIGHTENS,
    "POST /api/v1/plugins/{name}/secrets": Gated("always: it hands the connector's room a credential", "Give {name} a credential"),
    "POST /api/v1/plugins/install": _FILES_A_CARD,
    "POST /api/v1/plugins/install/{job}/cancel": _TIGHTENS,
    "POST /api/v1/plugins/{name}/update": Exempt("a pin that asks for more files an update card, which is gated; one that asks for no more installs at once and gives nothing the accepted pin did not"),
    "POST /api/v1/plugins/{name}/prepare": Exempt("fetches and checks a package; installs nothing"),
    "POST /api/v1/plugins/{name}/tools/{tool}/test": Exempt("runs one read the owner already set to Allow, on the sentinel's decision; grants nothing, files and approves no card, and refuses a bearer"),
    "POST /api/v1/plugins/{name}/connect": Gated("always: a sign-in hands the connector an account to act on, whoever consents at the provider", "Connect an account for {name}"),
    "DELETE /api/v1/plugins/{name}": _TIGHTENS,
    "POST /api/v1/connect/client": Gated("always: it replaces the OAuth client every later sign-in goes through", "Replace the sign-in client"),
    "POST /api/v1/connect/{slug}/start": Gated("always: a sign-in hands the assistant an account to act on, whoever consents at the provider; the callback only completes a flow a gated start began (hostd's single-use state)", "Connect an account: {slug}"),
    "POST /api/v1/connect/{slug}/disconnect": _TIGHTENS,
    "PUT /api/v1/schedule/jobs/{name}/enabled": Gated("it turns a task on", "Turn on a task: {name}"),
    "PUT /api/v1/schedule/jobs/{name}": Gated("always: it changes when a standing task runs", "Change when the task {name} runs"),
    "PUT /api/v1/schedule/tasks/{name}/model": Gated("always: it changes where a standing task's words go", "Change the model the task {name} sends its words to"),
    "POST /api/v1/schedule/tasks": _FILES_A_CARD,
    "POST /api/v1/schedule/tasks/understand": _READS,
    "POST /api/v1/schedule/jobs/{name}/run": _A_TURN,
    "DELETE /api/v1/schedule/tasks/{name}": _TIGHTENS,
    "PUT /api/v1/skills/{sha}/enabled": Gated("it switches a skill on", "Switch a skill on"),
    "POST /api/v1/proposals/{proposal_id}/accept": Gated("a skill draft, which is added switched on", "Add a learned skill, switched on"),
    "POST /api/v1/proposals/{proposal_id}/dismiss": _TIGHTENS,
    "PUT /api/v1/channels/{platform}": Gated("always: it enrols a channel that can talk to the assistant", "Connect a chat channel: {platform}"),
    "DELETE /api/v1/channels/{platform}": _TIGHTENS,
    "POST /api/v1/channels/{platform}/check": _READS,
    "POST /api/v1/channels/{platform}/pair": Exempt("mints a one-time code; the account that sends it is bound only by the gated PUT"),
    "POST /api/v1/providers/{slug}/enrol": Gated("always: it adds a place the owner's words may be sent", "Add a model provider: {slug}"),
    "POST /api/v1/providers/{slug}/window": Exempt("records a provider's context size, a number the router reads"),
    "POST /api/v1/providers/{slug}/test": _READS,
    "DELETE /api/v1/providers/{slug}": _TIGHTENS,
    "POST /api/v1/vault": Gated("always: it stores or replaces a credential the assistant uses", "Store a credential"),
    "PUT /api/v1/vault/{kind}/{name}": Gated("always: it stores or replaces a credential the assistant uses", "Replace the credential {name}"),
    "DELETE /api/v1/vault/{kind}/{name}": _TIGHTENS,
    "POST /api/v1/tokens": Gated("always: it makes a bearer, which is the operator's full authority", "Make an API token"),
    "DELETE /api/v1/tokens/{token_id}": _TIGHTENS,
    "PUT /api/v1/settings": Gated("a value loosens: Act mode, a higher daily spend, a new alert topic", "Loosen a setting"),
    "DELETE /api/v1/settings/{key}": Gated("the key is one whose default is looser than a value it may hold", "Loosen a setting: {key}"),
    "POST /api/v1/backup/restore": Gated("always: a restore puts back every permission the backup held", "Restore a backup"),
    "DELETE /api/v1/backup/restore": _TIGHTENS,
    "POST /api/v1/backup": Exempt("writes a copy into the owner's backup folder; a cookie already reads everything"),
    "POST /api/v1/export": Exempt("hands the caller a copy; a cookie already reads everything"),
    "POST /api/v1/approvals/grants/{grant_id}/revoke": _TIGHTENS,
    "POST /api/v1/password": _OWNER_ONLY_SECRET,
    "POST /api/v1/logout": _TIGHTENS,
    "POST /api/v1/spaces": Exempt("installs nothing: a space that needs a connector points at its install card, which is gated"),
    "POST /api/v1/spaces/presets/{preset_id}": Exempt("installs nothing: it lists the install cards to start, which are gated"),
    "PUT /api/v1/spaces/{name}/plugins": Exempt("names a connector on a space's list; installs nothing"),
    "PUT /api/v1/chat-plugins/{name}": Exempt("which chats are offered a connector, not what it may do: each call still meets its Allow, Ask or Off"),
    "DELETE /api/v1/spaces/{name}": _TIGHTENS,
    "DELETE /api/v1/rooms/{room}": _TIGHTENS,
    "PUT /api/v1/spaces/{name}/layout": _NOT_A_PERMISSION,
    "PUT /api/v1/spaces/{name}/blocks": _NOT_A_PERMISSION,
    "PUT /api/v1/spaces/{name}/files/exclusions": Exempt("what the index leaves out of folders the owner already gave; no new place is reached"),
    "POST /api/v1/spaces/{name}/rules/{rule}/retry": _A_TURN,
    "POST /api/v1/analyst/run": _A_TURN,
    "POST /api/v1/runs/{trace_id}/cancel": _TIGHTENS,
    "POST /api/v1/operations/{operation_id}/ack": _NOT_A_PERMISSION,
    "POST /api/v1/sessions": Gated("a new chat named a mode wider than the new conversation's default at `approvals.reauth` risky or always; "
                                   "no mode, or a narrower one, never asks", "Change this chat's mode"),
    "DELETE /api/v1/sessions/{session_id}": _NOT_A_PERMISSION,
    "PATCH /api/v1/sessions/{session_id}": Gated("a chat's mode widens (Auto and Accept edits run some workspace calls with no card) at `approvals.reauth` risky or always; "
                                                  "a narrower mode, a title or a folder never asks", "Change this chat's mode"),
    "POST /api/v1/sessions/{session_id}/chat": _A_TURN,
    "POST /api/v1/sessions/{session_id}/compact": _NOT_A_PERMISSION,
    "POST /api/v1/sessions/{session_id}/fork": _NOT_A_PERMISSION,
    "POST /api/v1/sessions/{session_id}/start-clean": _TIGHTENS,
    "DELETE /api/v1/sessions/{session_id}/steers/{message_id}": _NOT_A_PERMISSION,
    "DELETE /api/v1/sessions/{session_id}/reports/{report_id}": _NOT_A_PERMISSION,
    "POST /api/v1/chat-folders": _NOT_A_PERMISSION,
    "DELETE /api/v1/chat-folders/{folder_id}": _NOT_A_PERMISSION,
    "PATCH /api/v1/chat-folders/{folder_id}": _NOT_A_PERMISSION,
    "PATCH /api/v1/topics/{topic_id}": _NOT_A_PERMISSION,
    "POST /api/v1/goals": _NOT_A_PERMISSION,
    "POST /api/v1/goals/{goal_id}/finish": _NOT_A_PERMISSION,
    "POST /api/v1/goals/{goal_id}/sessions": _NOT_A_PERMISSION,
    "POST /api/v1/client-errors": _NOT_A_PERMISSION,
    "POST /api/v1/models/refresh": _READS,
    "POST /api/v1/models/choose": Gated("always: it adds a model to the list of models calls may reach", "Let calls use a model"),
    "POST /api/v1/models/enforce": Gated("turning refusing off: calls may then reach models you did not choose; turning it on narrows and never asks",
                                         "Stop refusing models you did not choose"),
    "POST /api/v1/models/unchoose": _TIGHTENS,
    "POST /api/v1/models/reset": Gated("always: every model role goes back to the shipped choices at once", "Reset every model role to the shipped choices"),
    "PUT /api/v1/ui/layout": _NOT_A_PERMISSION,
    "POST /api/v1/settings/ntfy/test": _READS,
    "POST /api/v1/memory-writes/{audit_id}/revert": _NOT_A_PERMISSION,
    "POST /api/v1/memory/changes/{trace_id}/revert": _NOT_A_PERMISSION,
    "PUT /api/v1/memory/areas/{slug}": _NOT_A_PERMISSION,
    "POST /api/v1/today/digest/act": _NOT_A_PERMISSION,
    "POST /api/v1/memory/claims": _NOT_A_PERMISSION,
    "PATCH /api/v1/memory/claims/{claim_id}": _NOT_A_PERMISSION,
    "POST /api/v1/memory/claims/{claim_id}/forget": _NOT_A_PERMISSION,
    "POST /api/v1/memory/remains": _READS,
    "POST /api/v1/memory/claims/{claim_id}/move": _NOT_A_PERMISSION,
    "POST /api/v1/memory/claims/{claim_id}/pin": _NOT_A_PERMISSION,
    "POST /api/v1/memory/claims/{claim_id}/unpin": _NOT_A_PERMISSION,
    "POST /api/v1/memory/curate": _NOT_A_PERMISSION,
    "POST /api/v1/memory/import": _NOT_A_PERMISSION,
    "POST /api/v1/memory/import/plan": _READS,
    "DELETE /api/v1/memory/notes/{path:path}": _NOT_A_PERMISSION,
    "PUT /api/v1/memory/notes/{path:path}": _NOT_A_PERMISSION,
    "POST /api/v1/memory/pending/decide": Exempt("a held note write, which Memory can revert; not a permission"),
    "PUT /api/v1/memory/persona": _NOT_A_PERMISSION,
    "POST /api/v1/memory/persona/preview": _READS,
    "POST /v1/chat/completions": _A_TURN,
    "POST /v1/embeddings": _READS,
}


# ------------------------------------------------------------------------------------------------- the first-run grace --

#: THE CLOSED LIST the first-run grace covers (`core/security/firstrun.py`): the gated routes the first-run steps themselves call, and
#: of each what. Nothing else: a tool to Allow, a task, a sign-in, a token, a folder, an install card, any other setting, all ask.
FIRST_RUN: dict[str, str] = {
    "PUT /api/v1/settings": "the chat model the model step sets: a write whose only loosening key is in FIRST_RUN_SETTINGS",
    "POST /api/v1/providers/{slug}/enrol": "the provider, key or address the model step asks for",
}

#: The settings the first-run steps write that can loosen (`frontend/src/surfaces/welcome/Welcome.tsx`); `setup.preset`,
#: `setup.state` and `assistant.proactivity` are `Free` and never ask.
FIRST_RUN_SETTINGS = frozenset({"models.chain"})


def first_run_covers(route: str, *, loosening: frozenset[str] | set[str] = frozenset()) -> bool:
    """Is this gated request one the first-run grace may let through? `loosening` is the keys of a settings write that loosen."""
    if route not in FIRST_RUN:
        return False
    if route == "PUT /api/v1/settings":
        return bool(loosening) and set(loosening) <= FIRST_RUN_SETTINGS
    return True

"""The four lines an approval card's face reads: What, Why it asks, Risk, Recommends.

ONE TABLE, ON THE SERVER: the queue serves these as `Approval.lines` (`approval_queue._rows`), and the page draws them and works out nothing. The long
sentence of `rulewords.PLAIN_RULES` stays for Details and Audit; these are the face, each at most `MAX_WORDS` words in plain words
(`tests/security/test_card_lines.py` holds every line to that and to `BANNED`).

A SLOT IS FILLED ONLY FROM WHAT THE ROOM CANNOT FORGE: the rule the queue read (`approvals.said_rule`, under the sentinel's verified verdict), the plugin's
sealed `effect`, the plugin and space titles the console keeps, the host parsed from the bound call. NEVER FROM `reason`, a column the agent's container
can rewrite: a card that drew it on its face let the agent write the card.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

__all__ = ["BANNED", "CHAT_WORDS", "MAX_WORDS", "SPACE_RULE", "SPACE_SAYS", "Lines", "Facts", "lines_for"]

#: The most words a line may have, a slot counted as the words it is filled with.
MAX_WORDS = 12
#: Words no line may hold: the console's own vocabulary, which means nothing to the owner ("span", "posture").
BANNED = ("span", "posture", "ns", "namespace", "taint", "tainted", "sentinel", "verdict", "(a reviewer", "egress", "fingerprint", "ticket")
#: Another space's plugin's card (`core.agent.spacehold.RULE`), named here so this table imports nothing of the agent.
SPACE_RULE = "SPACE:elsewhere"
#: The long sentence of that card, for Details: it has no `PLAIN_RULES` entry, since no gateway rule has its name.
SPACE_SAYS = "A chat asks before it uses another space's connector."

#: "Allow {words} in this chat": the words for each case the sentinel may name a chat grant on (`gateway/internal/policy/modes.go` caseWords).
CHAT_WORDS = {"workspace-write": "workspace edits", "unread-code": "the workspace's own programs", "workspace-destroy": "deletes inside the workspace",
              "fetched-code": "fetched code", "computed-target": "unread commands", "command": "commands",
              "searches": "web searches", "task-briefs": "background tasks"}

_SHELLS = frozenset({"bash", "sh", "shell", "run_command", "execute_command"})
_RISK = {"irreversible": "It can't be undone", "unread": "It runs code this machine can't read",
         "leaves-box": "Something leaves this machine", "contained": "Stays in the sandbox; no network"}
_UNCHECKED = "Couldn't be checked. Read Details first"
_ORDINARY = "Fine to allow"
#: Fetched code's own advice, kept over `_ORDINARY`: Allow once admits that one line, so an install would ask at every line.
_FETCHED = "Allow for this task; Allow once asks again on the next line"


@dataclass(frozen=True)
class Lines:
    what: str
    why: str
    risk: str
    recommends: str

    def wire(self) -> dict[str, str]:
        return {"what": self.what, "why": self.why, "risk": self.risk, "recommends": self.recommends}


@dataclass(frozen=True)
class Facts:
    """What a card's lines are filled from; every field is the console's own reading, never the row's `reason`."""

    rule: str                       # the rule the card is read by (`said_rule`): a mode's card reads as the same call's card in Act
    raw_rule: str                   # the row's own rule column (`MODE:ask`, `SPACE:elsewhere`, ...)
    tool: str = ""
    plugin: str = ""                # the plugin's title, "" for no plugin
    effect: str | None = None       # read / write / send, as the plugin's accepted spec seals it
    risk: str | None = None         # `approvals._risk_for`
    checked: bool = True            # the sentinel's verdict verified (`modeverdict.recommendation` source `guard`)
    ordinary: bool = False          # the sentinel's verified word that the call is ordinary
    holds_call: bool = True         # a held call, not one of the console's own cards
    host: str = ""                  # the host of the bound call's address, for a fetch
    spaces: tuple[str, ...] = ()    # the titles of the spaces another space's plugin is in
    here: str = ""                  # the title of the chat's own space, "" for none
    said: str = ""                  # the queue's own words for a shell line read whole ("Create folder notes in work"), from the bound call
    known_host: str = ""            # on a model address card: `another` when another provider already points at the host, `this` when only this one does, "" for a host none does


def host_of(arguments: Mapping[str, object] | None) -> str:
    """The bare host of a call's `url`, or "": a login before the host is dropped, so the card never names one."""
    url = (arguments or {}).get("url")
    if not isinstance(url, str):
        return ""
    try:
        return (urlsplit(url).hostname or "")[:80]
    except ValueError:
        return ""


def _fit(*said: str) -> str:
    """The first of `said` within `MAX_WORDS`; the last, which is written to fit, otherwise."""
    return next((line for line in said if len(line.split()) <= MAX_WORDS), said[-1])


def _what(f: Facts) -> str:
    """What the call does, as a verb and a kind of object: never a value of the call, which the box under it shows whole."""
    tool = f.tool.lower()
    if f.plugin:
        return {"read": f"Read something with {f.plugin}", "write": f"Change something with {f.plugin}",
                "send": f"Send something with {f.plugin}"}.get(f.effect or "", f"Run a {f.plugin} tool")
    if tool in _SHELLS:
        # A line the console read whole says what it does (`rulewords._shell_plain`); any other is "Run this command", over the exact line in the box.
        return f.said if f.said and "—" not in f.said and len(f.said.split()) <= MAX_WORDS else "Run this command"
    return {"web_fetch": "Read a web page", "web_search": "Search the web", "memory_write": "Save a note to memory",
            "memory_read": "Read a note", "memory_search": "Search your notes", "create_standing_task": "Start a task",
            "spawn": "Start a task", "heavy": "Ask helpers"}.get(tool, "Run this step")


def _plugin_risk(f: Facts) -> str:
    return {"read": "It only reads", "write": f"It changes something in {f.plugin}",
            "send": f"It sends something out through {f.plugin}"}.get(f.effect or "") or _RISK.get(f.risk or "", "Unknown: read the exact call")


def _elsewhere(f: Facts) -> Lines:
    homes = " and ".join(f.spaces) or "another"
    who = f.plugin or "This connector"
    # Space titles are the owner's and can be long: the line shortens rather than pass the limit.
    why = _fit(f"{who} belongs to your {homes} space; this chat is in {f.here or 'no space'}",
               f"{who} belongs to your {homes} space, not this chat's", "This connector belongs to another space, not this chat's")
    if f.effect == "read":
        return Lines(_what(f), why, "This chat will see what it reads", "Fine to allow if you want it read here")
    return Lines(_what(f), why, "It changes something in another space", "Check the exact call first")


def _irreversible(f: Facts) -> Lines:
    if f.plugin:
        return Lines(_what(f), "You set this tool to Ask in Connectors", _plugin_risk(f), "Allow if you asked for this")
    if f.risk == "unread":
        return _unread(f)
    return Lines(_what(f), "This deletes or overwrites, and can't be undone", "What it removes is gone for good",
                 "Check the exact command before allowing")


def _unread(f: Facts) -> Lines:
    return Lines(_what(f), "It runs a program this machine can't read first", "The program can do anything inside the sandbox",
                 "Fine if you know the program")


def _not_understood(f: Facts) -> Lines:
    if f.risk == "unread" and f.tool.lower() in _SHELLS:
        return _unread(f)
    return Lines(_what(f), "This machine can't tell what this would do", "Unknown: read the exact call", "Allow only if you recognise it")


def _outbound(f: Facts) -> Lines:
    what = "Search the web" if f.tool.lower() == "web_search" else _what(f)
    return Lines(what, "It sends words you didn't type in this chat", "They could carry something this chat read", "Read what leaves, then allow")


def _copied(f: Facts) -> Lines:
    return Lines(_what(f), "It saves text copied from something this chat read", "Later chats would trust that text as yours",
                 "Read the marked text; allow if it's right")


def _unlisted(f: Facts) -> Lines:
    host = f.host or "this site"
    return Lines(f"Read a page from {host}", f"{host} isn't on your list of sites to read", "The address goes to that site; nothing else does",
                 "Fine if you recognise the site")


def _endpoint(f: Facts) -> Lines:
    """The card a model address files: the host is "new" only where no provider uses it, and the card names a host a provider already uses as that."""
    why = {"another": "Another provider already points at this host", "this": "This provider already points at this host"}.get(f.known_host, "Questions would go to a host you haven't used")
    return Lines("Use a new model address", why, "Your questions and notes go to that host", "Allow if you added this address")


#: THE REWRITE TABLE (design §1), one entry per rule a card can ask under; a rule with cases picks its case from the facts.
_TABLE: dict[str, Lines | Callable[[Facts], Lines]] = {
    SPACE_RULE: _elsewhere,
    "manual-asks": lambda f: Lines(_what(f), "This chat is in Manual: edits and commands ask first", _RISK["contained"], _ORDINARY),
    "MODE:ask": lambda f: Lines(_what(f), "This chat is in Manual: edits and commands ask first", _RISK["contained"], _ORDINARY),
    "MODE:plan": Lines("Approve this plan", "Plan mode: nothing runs until you approve the plan", "Steps marked \"asks\" will still ask",
                       "Read the plan, then approve"),
    "irreversible-needs-approval": _irreversible,
    "effect-not-understood": _not_understood,
    "egress-unlisted-asks": _unlisted,
    "tainted-turn-asks": lambda f: Lines(_what(f), "This chat read outside content, so sends and writes ask",
                                         "Something it read may be steering this step", "Allow if this is what you asked for"),
    "fetch-url-not-issued": Lines("Open a web address", "You didn't type this address, and no page offered it",
                                  "Opening it could tell that site something private", "Deny unless you recognise the address"),
    "outbound-string-asks": _outbound,
    "outside-span-asks": _copied,
    "recipient-from-outside-asks": Lines("Send something to an address you didn't type", "You didn't type this address; it came from something read",
                                         "It would go to someone you didn't choose", "Check the address before allowing"),
    "private-data": Lines("Send something private of yours", "It contains something private of yours",
                          "Something private would leave this machine", "Deny unless you meant to share it"),
    "path-outside-namespace-needs-grant": Lines("Write a file outside this chat's folders", "It writes outside the folders this chat was given",
                                                "One new file at this path; nothing is deleted", "Allow if the path looks right"),
    "runs-fetched-code-asks": lambda f: Lines(_what(f), "It runs code this chat downloaded", "Runs in the sandbox: no network, none of your files",
                                              _FETCHED),
    "approval-unverified": lambda f: Lines(_what(f), "Your earlier yes was for a different call", _RISK.get(f.risk or "", _RISK["contained"]),
                                           "Read it again; it changed"),
    # The console's own cards: no call is held, so no verdict is asked; each says what a tap starts.
    "TASK:create": Lines("Turn on this task", "A task needs your yes before it runs", "It runs on its schedule until you turn it off",
                         "Allow if you set this task up"),
    "TASK:run": Lines("Start one run of this task", "A task needs your yes to start", "It runs now, with the task's own tools",
                      "Allow if you meant to run it"),
    "PROVIDER:endpoint": _endpoint,
    "MODEL:delete": Lines("Delete a downloaded model", "Deleting a model can't be undone", "You'd need to download it again",
                          "Fine if you don't need it"),
    "cloud-ask-needs-grant": Lines("Send this chat to a cloud model", "This chat's model runs outside this machine", "Your words and notes leave this machine",
                                   "Allow if you chose this model"),
    "sensitive-note-leaving-the-box": Lines("Send a private note to a cloud model", "A note marked private would leave this machine",
                                            "That note's words leave this machine", "Deny unless you meant to share it"),
}


def _rule_key(rule: str) -> str:
    """The table's key for a rule in either spelling: a console rule whole (`MODE:ask`), a gateway rule by its name (`P5:irreversible-...`)."""
    if rule in _TABLE:
        return rule
    return rule.rsplit(":", 1)[-1].split("(", 1)[0]


def lines_for(f: Facts) -> Lines | None:
    """The card's four lines, or None for a rule no card asks under (an install card has a page of its own). The Recommends line is the rule's own,
    "Fine to allow" where the sentinel's verified word says the call is ordinary (fetched code keeps its own), and the red "Couldn't be checked" where a held call's verdict did not verify."""
    rule = f.raw_rule if f.raw_rule == SPACE_RULE else f.rule
    entry = _TABLE.get(_rule_key(rule or ""))
    if entry is None:
        if not f.holds_call or not rule or rule.startswith("PLUGIN:"):
            return None
        said = Lines(_what(f), "A rule on this machine asks before this runs", _RISK.get(f.risk or "", "Unknown: read the exact call"),
                     "Read the exact call, then decide")
    else:
        said = entry if isinstance(entry, Lines) else entry(f)
    if f.holds_call and not f.checked:
        return Lines(said.what, said.why, said.risk, _UNCHECKED)
    if f.holds_call and f.ordinary and rule != SPACE_RULE and said.recommends != _FETCHED:
        return Lines(said.what, said.why, said.risk, _ORDINARY)
    return said

"""The sentence a person reads instead of a rule id.

The codes stay in the `rule` column — Audit is the technical record — but a card asking for
a decision speaks these. The owner, verbatim: "what is p5? p5 is our internal coding… so why
are we even mentioning it".

ITS OWN MODULE because it is a VOCABULARY, not audit logic: `core/security/audit.py` is about
rows and queues, and a table of prose that grows every time the gateway learns a new rule
would push it over the 800-line ceiling, which is the ceiling saying a file has acquired a
second job. `core.security.approvals` re-exports these four names, so every caller and every
test that imports them from there is unchanged.

`tests/security/test_approval_truth.py` holds this map against the rules the gateway actually mints,
across every file in `gateway/`, so a new rule cannot leak its code to a card.
"""

from __future__ import annotations

import posixpath
import re

from core.security.cardframe import card_headline

#: Every rule that can put a row in front of a person, as the sentence a person reads
#:. The codes stay in the `rule` column — Audit is the technical record — but a
#: card asking for a decision speaks these. The owner, verbatim: "what is p5? p5 is our
#: internal coding… so why are we even mentioning it". Templates take `{tool}` and `{ns}`.
#: `test_every_gateway_rule_has_a_plain_sentence` holds this map against the rules the
#: gateway actually mints, so a new rule cannot leak its code to a card.
PLAIN_RULES: dict[str, str] = {
    "GRANT:revoke": "You revoked a standing grant. The next call it covered asks again.",
    "MODE:ask":
        "Ask mode: every action asks before it runs. 'Allow for this task' lets the rest of "
        "this turn run.",
    "MODE:plan":
        "Plan mode: you approve the plan, then it runs in Act inside it. Anything the plan "
        "says will ask still asks.",
    "tool-denied": "{tool} is explicitly blocked on this machine.",
    "tool-not-allowed": "This machine has never been allowed to use {tool}.",
    "egress-not-allowlisted":
        "It tried to reach an address this machine has no permission for.",
    "network-tool-destination-unknown":
        "It used a tool that reaches the internet without saying where it was going, so "
        "there was no address to check.",
    # Ahead of the allowlist in the chain: a login before the host name is refused whatever
    # the host is, allowlisted or not, because it is the client that turns it into an
    # Authorization header, not the address it is sent to.
    "egress-userinfo-refused":
        "It tried to fetch an address with a login in front of the host name — a way for "
        "content to leave unseen — so it was refused outright, not asked.",
    "path-outside-namespace": "It tried to touch a file outside this chat's folders.",
    # The same question with the opposite answer, and the difference is the mode. Reading,
    # deleting and moving something outside the granted space are refused outright; putting
    # a file there is the one act the four conditions were written for, so it asks — with
    # the real path on the card, because a grant the owner cannot picture is not one.
    "path-outside-namespace-needs-grant":
        "It wants to write one file outside this chat's folders, at the path shown, for this run only.",
    "brain-write-not-through-safe-write":
        "It tried to change a note without the safe path that makes edits undoable.",
    "policy-file-not-writable":
        "It tried to rewrite the file that decides what is allowed — including what it "
        "itself is allowed to do.",
    # The two the gateway's HTTP layer mints before any policy is consulted. They were
    # outside the sweep that checks this table for years, because the sweep globbed
    # `policy.go` and these live in `main.go`.
    "malformed-request":
        "The request the gateway received could not be read, so nothing ran.",
    # The gateway failing, rather than the call being against policy. Both are denials and
    # the owner should be able to tell them apart on the screen.
    "audit-unwritable":
        "This could not be written to the audit log, so it was not run. Actions like this "
        "one flow without asking you BECAUSE they leave a record — with no record there is "
        "nothing to flow on. Usually a full or unwritable disk.",
    # Doctrine rule 8's own version of the row above: a read that would mark this turn as
    # having seen outside content, where that mark itself could not be written down.
    "taint-ledger-unwritable":
        "This reads something from outside, and the record that this turn did could not be "
        "written — so it was refused rather than let through unrecorded. Usually a full or "
        "unwritable disk.",
    # The approvals ledger's own version, read-side rather than write-side: a presented
    # approval this gateway can no longer tell apart from one already used, because its own
    # record of what is used could not be read back.
    "spent-ledger-unreadable":
        "This approval cannot be used: the record of which approvals are already used could "
        "not be read, so this machine cannot tell a fresh one from an old one. This needs the "
        "file fixed AND the gateway restarted — tapping approve again before the restart "
        "meets the same refusal.",
    "gateway-panic":
        "The gateway failed while deciding this, so nothing was allowed.",
    # The two the broker mints. The first is a configuration fact rather than a judgement
    # about the call; the second is not a refusal at all, and says what happened.
    # The gateway's own bearer, named by a tool call. Not a judgement about the rest of the
    # call: anything holding that token can ask this gateway for anything it will answer.
    "names-this-gateways-own-credential":
        "It named the key this machine's own guard uses to check what may run. Nothing that "
        "runs here reads that, whatever else the step was doing.",
    "broker-unavailable":
        "This asked the gateway to RUN something, and this gateway only answers questions. "
        "Nothing ran.",
    "broker-dispatch":
        "The gateway ran this itself, so the record says what it did as well as that it "
        "was allowed.",
    # A read the gateway made itself, rather than one it decided for somebody else. Its own
    # sentence because a fetch and a shell command are different acts: nothing was sent, and
    # the address it connected to was checked rather than merely the name.
    "broker-fetched":
        "The gateway read that page itself — nothing was sent, and it checked the address "
        "it connected to rather than just the name.",
    # A search sends its query, so it is not `broker-fetched`, whose sentence says nothing was.
    "broker-searched":
        "The gateway sent the approved search query to the search host itself, and nothing "
        "else went with it.",
    # THE FIVE WAYS AN ALLOWED CALL IS NOT RUN. None of them is a refusal: the rules said
    # yes, and the gateway either could not perform it or had already performed it once.
    # They were one prose note, which a reader could only render as "Refused" — so an owner
    # was told a command had been refused and given, as the reason, the sentence that says
    # nothing refused it.
    "broker-cannot-perform":
        "It was allowed, and it is not a command this machine runs for you — so nothing "
        "ran and nothing was recorded as having run.",
    "broker-already-ran":
        "This exact call already ran once. It is not run again, and the output went to "
        "whoever asked first.",
    "broker-in-flight":
        "This exact call is running right now. A second copy was not started.",
    "broker-outcome-unknown":
        "This exact call was in flight when the last gateway stopped, so whether it ran "
        "cannot be recovered. It is not repeated by accident.",
    "broker-dispatch-failed":
        "It was allowed and could not be started — nothing ran.",
    # Not a refusal either: the row that says a room start the gateway approved was
    # spent by the broker, which opened the room's secrets for it. The id keeps its old
    # name so earlier rows still read.
    "connector-ticket-spent":
        "A room start this machine had already approved opened its secrets.",
    # The runner holds no network, so the agent reports what its reply said — these two are
    # outcome rows, not refusals this gateway's own chain decided.
    "runner-exec":
        "The hands ran this shell command after the sentinel's signed ticket for it "
        "checked out.",
    "runner-refused-unsigned":
        "The hands refused to run this shell command: no valid ticket from the sentinel "
        "came with it, so nothing ran.",
    # A call the gateway could not READ. Not a refusal on the merits: it is being shown to
    # the owner precisely because the machine could not work out what it would do.
    # Manual's own ask (gateway/internal/policy/manual.go): only on the loop's shell in the runner, in a chat set to Manual.
    "manual-asks":
        "This chat is in Manual, which asks before every edit and command; read-only commands run. "
        "\"Allow for this chat\" stops asking for this kind.",
    "effect-not-understood":
        "This machine could not tell what this would do (a tool it does not know, or a command "
        "whose target is only decided as it runs), so it is asking you instead of guessing.",
    "bad-method":
        "That address was asked for in a way it does not answer, so nothing ran.",
    # This one never reaches an approval card — it is a deny, and the model is its only
    # reader (in the gateway's own words, not these — `rules_impl.ruleShellNetwork`). It has
    # a sentence anyway, because Audit shows it to the owner, and a bare code on a screen is
    # the exact complaint that produced this table: this rule refuses six NAMED tools, not
    # every command that can reach the network, so you were never going to be asked about
    # one of those six specifically.
    "shell-network-has-a-tool":
        "It tried to reach the network with curl, wget, nc, telnet, ftp or ssh, which this "
        "machine refuses by name; call web_fetch to read a page instead.",
    # ADR-031's two, and both are constant-defined in Go like `cloud-never` was — which
    # is how that one reached the tree with no sentence at all: the sweep matched a quoted
    # literal at the `Rule:` site and could not see a Go constant. Named here on the way in
    # rather than after someone notices a blank row in Audit.
    "namespace-name-unsafe":
        "That name could point outside the memory folder, so it was refused before "
        "anything was read.",
    "tool-not-declared":
        "This run said in advance which tools it would use, and this is not one of them. "
        "That is the job narrowing itself on purpose, not a permission you are missing.",
    "irreversible-needs-approval":
        "This cannot be undone once it runs, so it waits for your tap.",
    "irreversible-allowed-without-pause":
        "This cannot be undone, and this machine is set not to pause for approval, "
        "so it ran without one.",
    # The shell running what fetch_source downloaded (gateway/internal/policy/fetched.go): once per run, and not an irreversible act.
    "runs-fetched-code-asks":
        "It wants to run code this chat downloaded with fetch_source. It runs in the shell's sandbox, with no network "
        "and nothing of yours but its workspace, and \u201cAllow for this task\u201d covers that download for the rest of this run.",
    "approved-by-owner": "You already approved this exact action.",
    "approval-unverified":
        "An earlier approval came with this call and does not verify for these exact "
        "arguments — it was given before approvals covered what a call contains, or for a "
        "different call — so you are asked again.",
    "egress-unlisted-asks":
        "It wants to read a page from a host this machine does not fetch from without "
        "asking. Nothing is sent until you allow it.",
    "approved-for-this-task": "You allowed this for this task earlier in the same run.",
    "what-asks-first":
        "You set this kind of action to deny in Settings, under what asks first, so it was "
        "refused without asking.",
    "park-closed":
        "A call a task asked you about overnight was closed: you decided it, it was too old, or the "
        "task or its run was stopped. Nothing more will happen for it.",
    "park-refused":
        "A task asked you something in the night and the sentinel did not keep it for your morning: this "
        "run, this task or this machine already has the most it will hold, or that exact call is already "
        "waiting for you. Nothing was run.",
    "web-search-query-too-long":
        "That search query was longer than a search sends, so it was refused before you "
        "were asked.",
    # DOCTRINE RULE 8: once this chat read something from outside — a fetched
    # page, a search, a shell's output, a linked skill, a synced mail or calendar note, a plugin's answer — any
    # send or write in the chat, this turn or a later one, is shown to you first, whatever else would have let it
    # through, until you press Start clean. Not a shell: the hands run nothing unticketed, so a card there would protect
    # nothing. Not `memory_write`: the memory door labels or holds it (M9.5). The gateway's own
    # reason names what was read; this sentence only says why it is asking.
    "tainted-turn-asks":
        "This chat read something from outside, so this step waits for "
        "you before it runs. Start clean ends that for the chat.",
    # A chat that has read your notes, mail, a shell or a plugin is handed those results again in every later turn, so a fetch in any
    # turn of it asks unless its address is one you typed in the chat or a link a page or a search in it delivered, unchanged. A link a page
    # offered asks too there, on a host you did not type or past a few on one you did (gateway/internal/policy/picked_link.go).
    "fetch-url-not-issued":
        "This chat has read your private data or something from outside, and this address is none you "
        "typed in this chat, nor a link a page or a search in it delivered, used unchanged, so the fetch waits for you. "
        "Once a chat has read your private data, a link a page offered waits too unless you typed its host: a page can "
        "learn your data from which of its links is opened.",
    # A session that read the internet may send out only words you typed in it: a page cannot
    # choose what a search, a fetch or a connector write carries. The query, address or body
    # value is on the card.
    # A send, in a chat that read outside text, to an address you did not type (rt-10): the address leads the card, and a yes is for this send once.
    "recipient-from-outside-asks":
        "This chat read something from outside, and this send goes to an address you did not type, so it waits for you. "
        "A yes sends it this once; a reply to the same address asks again.",
    # Also a search in a chat that has read your private data: the search host is a third party, so the query may hold only words you typed.
    "outbound-string-asks":
        "This chat read your private data or something from outside, and the words this "
        "call would send are not in anything you typed here, so it waits for you.",
    # Words a later run will read as its own (a memory write, a background task's brief, a standing task) that carry a run of what this chat READ and that
    # you did not type: a note, a mail, a plugin's answer, a shell's output can plant a sentence for the model to copy there. The gateway's own reason says which.
    "outside-span-asks":
        "The words this call writes, which a later run would read as its own, carry a run of text that something this chat read "
        "returned and that you did not type, so it waits for you.",
    # The private-data check (docs/specs/3-gateway.md, "Private-data check"): a search, an address or a request body that carries something
    # private of the owner's. An ID or account number asks in every chat; words of the user's notes ask after a page was read, unless they
    # typed them there; a secret key is refused and never asked. The gateway's own reason names the kind and the note.
    # THE PROMISE (docs/specs/read-leak.md, the promise at the top), in the words it is made in everywhere the owner reads about this check: a card means the assistant pasted
    # the owner's words, and since it sees only pasted words, something can leave without a card. `tests/security/test_private_promise.py` holds every place that says it.
    "private-data":
        "This call would send something private of yours: an ID or account number, "
        "words from your notes, text this chat read, or a secret key. "
        "A card means the model pasted your words. The check sees only pasted words, so something can leave without a card.",
    "spawn-nested":
        "A background task tried to start another one. Background tasks cannot start their "
        "own, so it was refused.",
    "helper-never-asks":
        "A Heavy helper needed something that asks you first. Heavy helpers never ask, so it was refused; "
        "the main chat can do it after the helpers report.",
    # FOUND BY WIDENING THE SWEEP, not by anyone noticing. The two approval spellings are
    # distinct rule ids so the audit log can be grouped by them — "has the old comparison
    # gone quiet" is the question that decides when it may be deleted — but that is a
    # distinction for whoever reads the log, not for whoever is being told what happened.
    # Same sentence, deliberately.
    "unauthenticated": "The caller could not prove it was OpenAssist, so the gateway refused to answer it.",
    "trace-not-yours":
        "A turn tried to act using another turn's own key. Each turn gets its own, so this "
        "was refused.",
    "trace-needs-capability":
        "Something that is not a running turn tried to act as one. Only the turn itself may, so "
        "this was refused.",
    "service-not-granted":
        "One part of OpenAssist asked for something that is not its job, so the gateway refused "
        "it.",
    "scope-outside":
        "This turn was started for a narrower job, and this action is outside it, so it was "
        "refused.",
    "scope-wider-than-parent":
        "A background task tried to hand a helper more than it was allowed to do itself, so "
        "this was refused.",
    "room-tool-unnamed":
        "A connector was asked to run with no room started for it, or to do something its accepted "
        "spec does not list, so the gateway refused it.",
    "plugin-tool-off":
        "That connector tool is switched off, or its connector's settings could not be checked, so "
        "the gateway refused it. Nothing was run.",
    "plugin-argument-missing":
        "That connector tool asks you first, but the call left out something its card has to show "
        "you, so the gateway refused it before asking. Nothing was run.",
    "card-cannot-show-call":
        "That call would have asked you first, but its card cannot show all of it (too many "
        "arguments, a recipient, a subject or an attachment too long to show whole, or the same "
        "recipient spelled twice in different cases), so the "
        "gateway refused it before asking. Nothing was run.",
    "allowed": "Nothing blocked this.",
    "cloud-ask-needs-grant":
        "This wants to reach the cloud carrying the {ns} brain's content.",
    "sensitive-note-leaving-the-box":
        "A note this answer needs looks like it holds an ID or account number, and this "
        "route would send it off this machine.",
    "egress-content-to-fetch-only-host":
        "That host is one this machine downloads from, not one it sends to. Only the "
        "model provider may receive your notes.",
    # CLIENT-SIDE, NEVER GATEWAY-MINTED. `core/security/gateway_client.py` mints these three
    # itself when there is no gateway `Response` to read a rule id OUT of — an unreachable
    # process, a body that is not JSON, or a `decision` string this build does not
    # recognise. They cannot appear in `gateway/testdata/gateway-rules.json` (nothing on the
    # Go side ever sends them) and `test_every_gateway_rule_has_a_plain_sentence`'s "nothing
    # can produce this" check names them explicitly for that reason — a sentence with no
    # rule id behind it reads as a bug there, and here it is the rule id that has no gateway
    # behind it.
    "gateway-error":
        "The gateway answered with something this machine could not read, so the call was "
        "refused rather than guessed at.",
    "gateway-unreachable":
        "This machine's own gateway could not be reached, so nothing was allowed — a "
        "guardrail that fails open when it cannot be asked is not a guardrail.",
    "bad-decision":
        "The gateway's answer did not say allow, deny or need approval, so this was "
        "refused rather than read as a guess.",
}


def rule_name(rule: str) -> str:
    """A rule id reduced to its name, in either spelling. See `plain_rule`."""
    return (rule or "").rsplit(":", 1)[-1].split("(", 1)[0]


def plain_rule(rule: str | None, *, tool: str | None = None, ns: str | None = None) -> str:
    """The rule's sentence, or empty when there is no rule — never the raw code.

    `rule_name` accepts both spellings. Rules carried a short prefix before the colon once
    and are minted as plain `path-outside-namespace`-style names now; every row
    already written carries the old, prefixed form, and taking the part after the last colon
    resolves both to the same key. The prefix was an internal address that reached the
    screen — the Audit table renders this column verbatim — which is what this table was
    compensating for.
    """
    template = PLAIN_RULES.get(rule_name(rule or ""), "")
    return template.format(tool=tool or "this tool", ns=ns or "this") if template else ""


# ------------------------------------------------------------------- action_sentence ----
#
# `PLAIN_RULES` above is byte-identical per RULE: every irreversible card reads the same
# sentence regardless of what it is actually asking about. The owner: "the same wording
# again every approval". This is the fix — a sentence that varies with the ACTION, built
# from the preview `core/security/approvals.py:_rows` already computes for the "an approval must show
# the action" rail. `plain_rule` stays exactly as it is and becomes the FALLBACK: a slot
# this cannot fill degrades to it, whole-template, never a half-invented sentence.

#: The command's consequence, spoken in a few words, for a `tool_call`-preview sentence.
#: Keyed on the RAW rule id first (so a core-minted synthetic rule like `MODEL:delete` —
#: which is not gateway `prefix:name` shorthand and must not be run through `rule_name`,
#: see `_tool_call_sentence` — matches directly) and falls back to `rule_name()` for the
#: gateway's own rules, so both the current unprefixed spelling and every row written
#: before the prefix drop still resolve. A rule with NO entry here has no tail,
#: which means no tool_call sentence — see the whole-template rule above.
_CONSEQUENCE_TAILS: dict[str, str] = {
    "irreversible-needs-approval": "can't be undone",
    "effect-not-understood": "this machine can't tell what it does",
    "runs-fetched-code-asks": "runs downloaded code in the sandbox",
    "MODEL:delete": "frees space; you'd need to re-download it",
}

#: The soft cap `core/api/v1/owner.py` and the design memo both name for the collapsed
#: card's lead line. Enforced here, once, so every dispatch branch below inherits it rather
#: than each composing its own truncation.
_MAX_SENTENCE = 90


def _normalize(text: str) -> str:
    return " ".join(text.split())


def _fits(sentence: str) -> str | None:
    """The whitespace-normalized sentence if it is within budget, else `None`.

    NEVER TRUNCATES. A composed sentence that is still too long after its VARIABLE slot
    was already clipped (see the callers below) is not a sentence this module may chop —
    chopping here is exactly how "Runs `...` — frees space; you'd need to re-download
    it." lost its own tail mid-word. A branch that gets `None` back falls through to the
    next one and finally to `plain_rule`, whole-template, per this module's own rule.
    """
    sentence = _normalize(sentence)
    return sentence if len(sentence) <= _MAX_SENTENCE else None


def _clip_variable(text: str, budget: int, *, keep: str = "head") -> str:
    """Clip ONE slot — a path, a command, a model name — to `budget` characters, before it
    is ever composed into a sentence. `keep="tail"` keeps the end of the text (a long note
    path reads by its filename, not its leading directories); `keep="head"` (the default)
    keeps the start (a command's own name is the part worth keeping when it runs long).

    This is the fix for the amputation bug: the old code composed the WHOLE sentence first
    and clipped the RESULT, which chopped whichever fixed tail happened to sit past
    character 90 — "can't be undone." or "frees space; you'd need to re-download it."
    regardless of what it actually said. Clipping the variable slot first means the fixed
    tail is never at risk; only the part that was always going to vary is shortened.
    """
    text = _normalize(text)
    budget = max(1, budget)
    if len(text) <= budget:
        return text
    if keep == "tail":
        return "…" + text[-(budget - 1):]
    return text[: budget - 1].rstrip() + "…"


def _diff_stat(diff: str) -> str:
    """"4 lines replaced, 2 added" from a unified diff — never the diff itself.

    Replaced = the overlap between what left and what arrived, because a line that is
    simultaneously removed and added at roughly the same place is a person's mental model
    of an EDIT, not of a delete-then-insert. What's left over after pairing off is genuinely
    new or genuinely gone, so it keeps its own word.
    """
    added = removed = 0
    for line in diff.splitlines():
        # `difflib.unified_diff` (`core/memory/adapters/safe_write.py`) headers every diff it writes
        # with exactly `--- a/<label>` and `+++ b/<label>` — the `a/`/`b/` pair it mints and
        # nothing else. Skipping any line that merely STARTS WITH three dashes or three
        # pluses miscounted real content: a line that was itself "---" (a YAML frontmatter
        # fence) being REMOVED renders as the diff line "----" — four dashes — which the old,
        # looser check matched and silently dropped from the count, on line one of exactly
        # the notes most likely to have one. Anchoring on the whole header shape this
        # codebase actually emits closes that gap without touching a line difflib did not
        # write as a header.
        if line.startswith("--- a/") or line.startswith("+++ b/"):
            continue
        if line.startswith("+"):
            added += 1
        elif line.startswith("-"):
            removed += 1
    if not added and not removed:
        return ""
    replaced = min(added, removed)
    added_extra = added - replaced
    removed_extra = removed - replaced
    # "line(s)" said once, on the first clause, matching the design's own worked example
    # ("4 lines replaced, 2 added") — repeating the noun on every clause of a ≤90-char
    # lead sentence is the kind of padding the ux-writing pass exists to cut.
    clauses = [(replaced, "replaced"), (added_extra, "added"), (removed_extra, "removed")]
    parts = []
    for count, label in clauses:
        if not count:
            continue
        noun = f" line{'s' if count != 1 else ''}" if not parts else ""
        parts.append(f"{count}{noun} {label}")
    return ", ".join(parts)


def _note_edit_sentence(preview: dict) -> str | None:
    """"Changes personal/goals.md — 4 lines replaced, 2 added." None if the diff has
    nothing to compute a stat from — the whole-template fallback rule applies to a preview
    that cannot fill this slot, not only to a missing preview."""
    path = str(preview.get("path") or "").strip()
    diff = preview.get("diff") or ""
    if not path:
        return None
    stat = _diff_stat(diff)
    if not stat:
        return None
    ns = str(preview.get("ns") or "").strip()
    label = f"{ns}/{path}" if ns else path
    # The VARIABLE slot (the path) is clipped against what THIS stat actually costs, before
    # composition — a long path can no longer amputate the stat clause the way clipping the
    # finished sentence used to. Tail-kept: the filename at the end is what a person
    # recognises, not a long chain of leading directories.
    fixed = f"Changes  — {stat}."
    label = _clip_variable(label, _MAX_SENTENCE - len(fixed), keep="tail")
    return _fits(f"Changes {label} — {stat}.")


#: The verb a plugin tool's own name opens with, said of the card ("Writes ...", not "Runs ..."): only these are read as a verb, so a tool named
#: `directory_tree` is never turned into "Directory trees ...".
_TOOL_VERBS: dict[str, str] = {
    "write": "Writes", "edit": "Edits", "create": "Creates", "move": "Moves", "rename": "Renames", "copy": "Copies", "delete": "Deletes",
    "remove": "Removes", "append": "Appends to", "replace": "Replaces", "update": "Updates", "save": "Saves", "set": "Sets", "add": "Adds",
    "send": "Sends", "post": "Posts", "upload": "Uploads", "push": "Pushes", "merge": "Merges", "close": "Closes", "open": "Opens",
    "install": "Installs", "start": "Starts", "stop": "Stops", "kill": "Kills", "drop": "Drops", "run": "Runs", "exec": "Runs",
}


def _tool_words(tool: str | None) -> list[str]:
    """`mcp__filesystem__write_file` -> ["write", "file"]: the tool's own name, past the plugin's."""
    return [w for w in re.split(r"[_\-\s]+", (tool or "").split("__")[-1]) if w]


#: The shells whose line a card may say in words (`modeverdict.SHELLS`, lower-cased).
_SHELL_TOOLS = frozenset({"bash", "sh", "shell", "run_command", "execute_command"})
#: The commands whose whole effect is one thing made at one path, with the flags that change nothing of it: said "Create folder notes in …".
_MADE = {"mkdir": ("Create folder", frozenset({"-p", "--parents", "-v", "--verbose"})), "touch": ("Create file", frozenset())}


def _shell_plain(line: str) -> str | None:
    """"Create folder notes in itsdangerous-HEAD" for `mkdir -p itsdangerous-HEAD/notes`, or `cd itsdangerous-HEAD && mkdir -p notes`: what the
    line does, where it is one `_MADE` command on one path after at most one `cd`. None for any other line (a quote, a variable, a glob, a pipe,
    a redirect, a second command), which the card says as it runs: words are only for a line read whole."""
    if re.search(r"[;|&<>`$(){}*?\[\]~\\'\"#!\n]", line.replace("&&", " ")):
        return None
    steps = [step.split() for step in line.split("&&")]
    where = ""
    if len(steps) == 2 and len(steps[0]) == 2 and steps[0][0] == "cd":
        where, steps = steps[0][1], steps[1:]
    if len(steps) != 1 or len(steps[0]) < 2 or steps[0][0] not in _MADE:
        return None
    (verb, flags), args = _MADE[steps[0][0]], steps[0][1:]
    paths = [a for a in args if not a.startswith("-")]
    if len(paths) != 1 or any(a not in flags for a in args if a.startswith("-")):
        return None
    parent, name = posixpath.split(posixpath.normpath(posixpath.join(where, paths[0])))
    if name in ("", ".", "..") or parent.split("/")[0] == "..":
        return None
    return _fits(f"{verb} {name} in {parent}" if parent and parent != "/" else f"{verb} {name}")


def _tool_call_sentence(rule: str, preview: dict) -> str | None:
    """"Runs rm -rf ~/exports/2025 — can't be undone." None when the rule has no
    consequence tail on file — a command with no stated consequence is exactly the
    half-filled sentence the design forbids, so this degrades to the fallback instead.

    THE VERB IS THE CALL'S, NOT ALWAYS "Runs": a plugin tool's name says what it does, so `write_file` on a path reads "Writes /mnt/notes/a.txt"
    and a call whose own head is only `tool(keys)` ("move_file") reads "Moves file". Only a shell command or a tool that does not name a verb
    is "Runs". No backticks: a title is read as it stands, and the exact action is in the box under it."""
    action = str(preview.get("action") or "").strip()
    if not action:
        return None
    # A SHELL LINE WITH PLAIN WORDS IS SAID IN THEM, whatever rule held it: the card's What line is what the call does, and the rule's
    # sentence is its Details' Rule row. The exact line is in the box under it.
    if str(preview.get("tool") or "").lower() in _SHELL_TOOLS and (plain := _shell_plain(" ".join(card_headline(action, preview.get("tool")).split()))):
        return plain
    # A synthesized preview (`core/security/approvals.py:_model_delete_preview`) may carry the row's OWN
    # already-composed consequence — real freed-byte numbers, read from `input_digest` —
    # and that is always better than the constant per-rule tail below when it is there to
    # read. `preview["tail"]` is the only place that ever sets it; nothing here invents one.
    tail = (str(preview.get("tail") or "").strip()
           or _CONSEQUENCE_TAILS.get(rule) or _CONSEQUENCE_TAILS.get(rule_name(rule)))
    if not tail:
        return None
    tool = str(preview.get("tool") or "")
    first_line = " ".join(card_headline(action, preview.get("tool")).split())   # the call's own first row, not the rows that frame it
    if not first_line:
        return None
    # A card whose first row is only the tool's own head, `tool(keys)`, names no target; the tool's words are all there is to say.
    headless = bool(tool) and first_line.startswith(f"{tool}(")
    # A tool of the console's own (`create_standing_task`) has no plugin prefix, and its head is all its card opens with: it is read in words too,
    # where `tool(a, b, c)` would be said as a command. A shell command or a path is never read this way, since only a card that opens with the tool's own head is.
    words = _tool_words(tool) if "__" in tool or headless else []
    verb = _TOOL_VERBS.get(words[0].lower()) if words else None
    if words and not verb:
        verb, rest = "Uses", " ".join(words)
        subject = rest if headless else f"{rest} on {first_line}"
    elif words and verb:
        rest = " ".join(words[1:])
        subject = rest if headless else first_line
    else:
        verb, subject = "Runs", first_line
    # Budget the target against what THIS tail actually costs, rather than a fixed generic
    # cap: a short tail ("can't be undone.") leaves far more room than a long one ("frees
    # 17.0 GB; getting it back is a 17.0 GB download."), and a one-size cap either wastes
    # the short tail's budget or blows the long one's — which is exactly how a realistic
    # Ollama model tag ("qwen2.5-coder:32b-instruct-q8") used to overflow and get its own
    # tail amputated by the old whole-sentence clip. A path keeps its end (the file's name), a command its start.
    fixed = f"{verb}  — {tail}."
    subject = _clip_variable(subject, _MAX_SENTENCE - len(fixed), keep="tail" if subject.startswith("/") else "head")
    return _fits(f"{verb} {subject} — {tail}.")


def _grant_sentence(ns: str | None) -> str | None:
    """"Sends finance notes to the cloud — your yes stands until you revoke it." The
    thing today's constant sentence hid: approving this MINTS a standing grant
    (`core/api/v1/approvals.py`'s `decide_approval`), not a one-time yes."""
    subject = f"{ns.strip()} notes" if ns and ns.strip() else "this brain's notes"
    fixed = "Sends  to the cloud — your yes stands until you revoke it."
    subject = _clip_variable(subject, _MAX_SENTENCE - len(fixed), keep="head")
    return _fits(f"Sends {subject} to the cloud — your yes stands until you revoke it.")


def action_sentence(rule: str | None, *, tool: str | None = None, ns: str | None = None,
                    preview: dict | None = None) -> tuple[str, str]:
    """The sentence a card leads with, and where it came from: `("action", "fallback")`.

    Dispatches on what the PREVIEW actually is — the same "an approval must show the
    action" evidence `core/security/approvals.py:_rows` already gathers — never on the rule alone,
    which is what made every card of one rule read identically. Order matters: a preview's
    `kind` is checked before any rule-specific case, because a note edit or a spooled
    tool call is more specific evidence than a rule id ever is.

    THE WHOLE TEMPLATE, OR NONE OF IT. Each branch below returns `None` rather than a
    string when it cannot fill every slot, and a `None` falls through to the next branch
    and finally to `plain_rule` — a sentence half-built from data that was not there is
    worse than the constant fallback it would replace, because it reads as specific and
    is not.

    `MODEL:delete` reaches the `tool_call` branch exactly like a gateway-spooled action:
    `core/security/approvals.py:_rows` hands this function a synthesized preview
    (`{"kind": "tool_call", "action": "ollama rm <model>"}`) built from the row's own
    trace id rather than a real `approval_previews` row — that table is keyed on
    `span_id`, and every route-level pause (this one included) shares the literal
    sentinel span `core.security.audit.ROUTE_GATE_SPAN`, so writing a real preview row there
    would serve one model's command as the preview for every OTHER pending route-level
    pause sharing that same span id. Composed in memory, per row, instead.
    """
    if preview and preview.get("kind") == "note_edit":
        sentence = _note_edit_sentence(preview)
        if sentence:
            return sentence, "action"

    if preview and preview.get("kind") == "tool_call":
        sentence = _tool_call_sentence(rule or "", preview)
        if sentence:
            return sentence, "action"

    if rule_name(rule or "") == "cloud-ask-needs-grant":
        sentence = _grant_sentence(ns)
        if sentence:
            return sentence, "action"

    return plain_rule(rule, tool=tool, ns=ns), "fallback"

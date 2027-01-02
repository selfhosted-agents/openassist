"""The register of jobs this build ships: what each one is called, says, touches and asks, once.

A leaf that imports nothing: `schedule.py` checks handler names here rather than importing
`core.jobs.builtin`, which imports every job's implementation. `GET /schedule` serves these facts to the
Tasks page, and `tests/reads/test_job_cards.py` holds them to the code and to the words budget.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["CARDS", "GROUPS", "SENDS", "CLOUD_SEND", "JOB_NAMES", "JobCard", "card_for"]


#: The groups the Tasks page folds the shipped jobs into, in order: key and label.
GROUPS = (("memory", "Memory"), ("suggest", "Suggestions"), ("security", "Security"), ("upkeep", "Upkeep"))

#: What can leave the machine from a job, in a reader's words; a card's `sends` holds keys of this.
SENDS = {"phone-alert": "Alert to your phone", "vuln-lookup": "Package versions, for a vulnerability lookup"}
#: What a job sends whatever its card says, when the model it asks is not on this machine (`core.views.reads.schedule._facts` adds it, for a shipped job and a task alike).
CLOUD_SEND = "What it reads, to a cloud model"


@dataclass(frozen=True)
class JobCard:
    """One shipped job as its reader meets it. `title` is up to four words and `summary` up to eight; `icon` names a glyph in
    `frontend/src/contract/icons.ts`; `reads` and `writes` are up to four words each; `sends` holds keys of `SENDS`, and
    empty means nothing leaves. `asks_model` is a fact about the code: whether the job asks the jobs' model at all.
    `how` is the whole account, shown beneath "How it works". `produces` is what the card links to: notes offer
    the diff-and-revert list, proposals the proposals tab, a pure computation neither."""
    title: str = ""
    summary: str = ""
    group: str = ""
    icon: str = ""
    reads: str = ""
    writes: str = ""
    sends: tuple[str, ...] = ()
    asks_model: bool = False
    how: str = ""
    produces: str = ""


#: Not in `config/schedule.json`: what a handler is and does is a property of its code and changes in the same diff.
#: The names live here, the callables in `builtin.py`; `tests/reads/test_job_cards.py` holds them in step both ways.
CARDS: dict[str, JobCard] = {
    "curate": JobCard(
        "Tidy memory", "Files yesterday's chat into memory", "memory", "memory",
        reads="Yesterday's chats", writes="Notes and memory", sends=(), asks_model=True, produces="notes",
        how=("Each night it files yesterday's chat as that day's note, then moves what will still be true "
             "into MEMORY.md or a person's file, striking a line a newer one replaces. It never deletes a "
             "line, and with no local model the run is blocked, not skipped. Run now updates Memory › "
             "Changes now; Today's card shows only the nightly run.")),
    "curation-agreement": JobCard(
        "Tidy-up score", "Weekly check on how often you agreed", "memory", "scale",
        reads="Memory edit trail", writes="One history line", sends=(), asks_model=False, produces="agreement-line",
        how=("Weekly, it writes nothing to memory: one line in the job history of how many promotions you "
             "struck and how many of your own additions curation had evidence for. Read it to judge "
             "whether to trust the nightly tidy-up. No model is asked.")),
    "topics": JobCard(
        "Sort chats into topics", "Gives new chats a short topic", "memory", "tag",
        reads="Chat titles", writes="Topic names", sends=(), asks_model=True, produces="agreement-line",
        how=("Names for your conversations, nightly: the ones in no topic yet are filed under a short "
             "topic name by the model on the class you set for jobs, and the Chats pane's Topics view "
             "groups by them. Only the titles and the last line of each answer are sent to that model. A "
             "topic you renamed or merged keeps what you did, and a conversation already filed is not "
             "asked about again. It changes no conversation, note or setting.")),
    "ideas": JobCard(
        "Suggest ideas", "Up to three ideas on Today", "suggest", "bulb",
        reads="Recent chat titles", writes="Ideas for Today", sends=(), asks_model=True, produces="agreement-line",
        how=("Up to three suggestions for Today's strip, nightly, only when Proactivity is Balanced or "
             "Proactive: each is a title, a line of why, and a link to a place in the app (a page, a space "
             "template, a conversation of yours). A suggestion only goes there when you tap it; it holds "
             "no tool, no argument and no grant, and it never acts. Titles of your recent conversations "
             "are sent to the model on the class you set for jobs.")),
    "skill-learn": JobCard(
        "Suggest skills", "Drafts a skill from repeated work", "suggest", "sparkle",
        reads="Your repeated tasks", writes="Held skill drafts", sends=(), asks_model=True, produces="proposals",
        how=("Proposals only, nightly: a task you started that kept succeeding with the same tools, with "
             "nothing read from outside, becomes one held skill draft, unlisted and unloadable until you "
             "accept it. The model on the class you set for jobs writes when to use it, the steps, the "
             "pitfalls and how to check, from those runs alone: their requests, tool calls and results are "
             "sent to it. A draft that names a tool those runs did not use, carries a script or reads like "
             "a secret is replaced by a census of what ran. The card shows every word that would be added. "
             "A few a week at most; a declined one is not raised again. It installs and enables nothing.")),
    "security-review": JobCard(
        "Re-check add-ons", "Re-scans plugins, skills and packages", "security", "security",
        reads="Plugins, skills, packages", writes="Safety verdicts", sends=("vuln-lookup",), asks_model=False, produces="agreement-line",
        how=("Verdict rows only, daily, so a verdict never reaches the seven-day staleness gate. It "
             "re-scans new or changed artefacts and stale MCP tool-manifest verdicts (installed servers "
             "included); one the scanner now flags is disabled (the gate refuses it) and stays installed, "
             "and re-scans installed skills. No model is asked and nothing is launched. One thing leaves "
             "the machine: the name, version and ecosystem of each pinned dependency whose last lookup has "
             "gone stale, sent to api.osv.dev through the gateway's cve_lookup, which must allow it first. "
             "It also asks the running gateway which policy it is enforcing, and reports a concern if that "
             "is not the file on disk.")),
    "verify-chain": JobCard(
        "Check the audit log", "Confirms no record was altered", "security", "link",
        reads="The audit log", writes="One health row", sends=("phone-alert",), asks_model=False, produces="agreement-line",
        how=("Nothing in memory. It walks the audit chain and records when it last did and which links are "
             "broken, one row the health page shows. On a break it posts the names to the ntfy topic you "
             "set in Settings > Notifications, if you set one, and says on the health page whether that "
             "worked. No model is asked.")),
    "security-reader": JobCard(
        "Daily safety note", "What was allowed, refused or held", "security", "eye",
        reads="Yesterday's decisions", writes="One daily note", sends=(), asks_model=False, produces="notes",
        how=("One note a day under security/, from the sentinel's decisions the day before: how many were "
             "allowed, refused and held, and which rules and tools the refusals were. It reads only "
             "through the scoped audit read a chat turn is refused, and writes no name that is not a plain "
             "identifier. No model is asked and nothing is sent anywhere.")),
    "analyst": JobCard(
        "Spot odd activity", "Flags anything unusual in the logs", "security", "pulse",
        reads="The day's logs", writes="Findings", sends=("phone-alert",), asks_model=True, produces="agreement-line",
        how=("Findings only, nightly and on your tap: what looked out of place in the last day's logs (a "
             "broken chain, an unknown principal, a host no list names, an account gone silent), each with "
             "the rows it read and a suggested step, as critical, warning or note. A critical sends a ntfy "
             "page, a few a night at most. It changes no policy, grant, schedule, memory or run. The model "
             "you set for jobs is asked once, over short digests of those rows; it may raise a finding, "
             "never lower one.")),
    "analyst-controls": JobCard(
        "Test the spotter", "Plants two faults, checks both are caught", "security", "target",
        reads="Copy of the logs", writes="One test result", sends=(), asks_model=True, produces="agreement-line",
        how=("One row a week, on Sundays: it copies the day's logs, plants two faults in the copy (a "
             "broken chain and an unknown principal), and records how many the analyst flagged and which "
             "it missed. The copy is never kept, no finding is made from it and nothing is sent. The model "
             "is asked once, as on the nightly run.")),
    "models-watch": JobCard(
        "Watch model use", "Tells you about unexpected model calls", "security", "models",
        reads="Vault call counts", writes="Bell notes", sends=(), asks_model=False, produces="agreement-line",
        how=("Nothing in memory. It reads the vault's count of model calls and puts a note in the bell for "
             "a call refused or one that used a model you did not choose. After seven days in which every "
             "call used a model you chose, it offers once to turn refusing on; it never turns it on "
             "itself. No model is asked and nothing is sent anywhere.")),
    "call-text-prune": JobCard(
        "Clear old run text", "Deletes old prompts per your settings", "upkeep", "trash",
        reads="Model call text", writes="Empties old text", sends=(), asks_model=False, produces="agreement-line",
        how=("Nothing new. It empties the kept prompt and response text of every model call older than the "
             "days you chose in Settings > Data (Keep the full text of each run), or all of it once you "
             "switch that off, and deletes runs and their traces older than your Log retention, and the "
             "history that lets you undo a note change once it is older than 90 days. Sizes, token counts, "
             "costs, the conversation and the audit chain stay. No model is asked and nothing is sent "
             "anywhere.")),
    "ntfy-test": JobCard(
        "Test phone alert", "Sends one test line to your phone", "upkeep", "bell",
        reads="Your alert topic", writes="Nothing", sends=("phone-alert",), asks_model=False, produces="agreement-line",
        how=("Nothing. On your tap in Settings > Notifications it posts one fixed line to your ntfy topic, "
             "so you can see the topic reaches your phone. The sentinel decides the post. No model is "
             "asked.")),
}


#: Every job name this build has, for the scheduler's membership test.
JOB_NAMES = frozenset(CARDS)


def card_for(name: str) -> JobCard:
    """The card for one job, or a blank rather than an invented description."""
    return CARDS.get(name or "", JobCard())

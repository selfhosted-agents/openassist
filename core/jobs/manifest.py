"""The register of jobs this build ships: their names and what each one writes.

A leaf that imports nothing: `schedule.py` checks handler names here rather than importing
`core.jobs.builtin`, which imports every job's implementation.
"""

from __future__ import annotations

__all__ = ["CARDS", "JOB_NAMES", "card_for"]


#: What each pass WRITES, in the reader's words, plus the shape of what it produces. Not in
#: `config/schedule.json`: what a handler writes is a property of its code and changes in the same diff.
#: The names live here, the callables in `builtin.py`; `tests/reads/test_job_cards.py` holds them in step
#: both ways. `produces` is what the card links to: notes offer the diff-and-revert list, proposals the
#: proposals tab, a pure computation neither.
CARDS: dict[str, dict] = {
    "curate": {
        "writes": "Each night it files yesterday's chat as that day's note, then moves what will still be true into "
                  "MEMORY.md or a person's file, striking a line a newer one replaces. It never deletes a line, and "
                  "with no local model the run is blocked, not skipped. Run now updates Memory › Changes now; Today's card shows only the nightly run.",
        "produces": "notes"},
    "curation-agreement": {
        "writes": "Weekly, it writes nothing to memory: one line in the job history of how many promotions you struck "
                  "and how many of your own additions curation had evidence for. Read it to judge whether to trust "
                  "the nightly tidy-up. No model is asked.",
        "produces": "agreement-line"},
    "security-review": {
        "writes": "Verdict rows only, daily, so a verdict never reaches the seven-day staleness gate. It re-scans new or changed artefacts and stale MCP "
                  "tool-manifest verdicts (installed servers included); one the scanner now flags is disabled "
                  "(the gate refuses it) and stays installed, and re-scans installed skills. "
                  "No model is asked and nothing is launched. One thing leaves the machine: "
                  "the name, version and ecosystem of each pinned dependency whose last "
                  "lookup has gone stale, sent to api.osv.dev through the gateway's cve_lookup, which "
                  "must allow it first. It also asks the running gateway which policy it is enforcing, and "
                  "reports a concern if that is not the file on disk.",
        "produces": "agreement-line"},
    "verify-chain": {
        "writes": "Nothing in memory. It walks the audit chain and records when it last did "
                  "and which links are broken, one row the health page shows. On a break it "
                  "posts the names to the ntfy topic you set in Settings > Notifications, if you set one, "
                  "and says on the health page whether that worked. No model is asked.",
        "produces": "agreement-line"},
    "security-reader": {
        "writes": "One note a day under security/, from the sentinel's decisions the day before: how "
                  "many were allowed, refused and held, and which rules and tools the refusals "
                  "were. It reads only through the scoped audit read a chat turn is refused, and "
                  "writes no name that is not a plain identifier. No model is asked and nothing "
                  "is sent anywhere.",
        "produces": "notes"},
    "analyst": {
        "writes": "Findings only, nightly and on your tap: what looked out of place in the last day's "
                  "logs (a broken chain, an unknown principal, a host no list names, an account gone "
                  "silent), each with the rows it read and a suggested step, as critical, warning or "
                  "note. A critical sends a ntfy page, a few a night at most. It changes no policy, "
                  "grant, schedule, memory or run. No model is asked.",
        "produces": "agreement-line"},
    "analyst-controls": {
        "writes": "One row a week, on Sundays: it copies the day's logs, plants two faults in the copy (a "
                  "broken chain and an unknown principal), and records how many the "
                  "analyst flagged and which it missed. The copy is never kept, no finding is made from it "
                  "and nothing is sent. The model is asked once, as on the nightly run.",
        "produces": "agreement-line"},
    "skill-learn": {
        "writes": "Proposals only, nightly: a task you started that kept succeeding with the same tools, "
                  "with nothing read from outside, becomes one held skill draft, unlisted and unloadable "
                  "until you accept it. The model on the class you set for jobs writes when to use it, the "
                  "steps, the pitfalls and how to check, from those runs alone: their requests, tool calls "
                  "and results are sent to it. A draft that names a tool those runs did not use, carries a "
                  "script or reads like a secret is replaced by a census of what ran. The card shows every "
                  "word that would be added. A few a week at most; a declined one is not raised again. It "
                  "installs and enables nothing.",
        "produces": "proposals"},
    "topics": {
        "writes": "Names for your conversations, nightly: the ones in no topic yet are filed under a short topic name by the model on the class you set "
                  "for jobs, and the Chats pane's Topics view groups by them. Only the titles and the last line of each answer are sent to that model. "
                  "A topic you renamed or merged keeps what you did, and a conversation already filed is not asked about again. It changes no "
                  "conversation, note or setting.",
        "produces": "agreement-line"},
    "ideas": {
        "writes": "Up to three suggestions for Today's strip, nightly, only when Proactivity is Balanced or Proactive: each is a title, a line "
                  "of why, and a link to a place in the app (a page, a space template, a conversation of yours). A suggestion only goes "
                  "there when you tap it; it holds no tool, no argument and no grant, and it never acts. Titles of your recent "
                  "conversations are sent to the model on the class you set for jobs.",
        "produces": "agreement-line"},
    "ntfy-test": {
        "writes": "Nothing. On your tap in Settings > Notifications it posts one fixed line to your ntfy topic, "
                  "so you can see the topic reaches your phone. The sentinel decides the post. No model "
                  "is asked.",
        "produces": "agreement-line"},
    "call-text-prune": {
        "writes": "Nothing new. It empties the kept prompt and response text of every model call "
                  "older than the days you chose in Settings > Data (Keep the full text of each run), or all "
                  "of it once you switch that off, and deletes runs and their traces older than your Log "
                  "retention, and the history that lets you undo a note change once it is "
                  "older than 90 days. Sizes, token counts, costs, the conversation and the "
                  "audit chain stay. No model is asked and nothing is sent anywhere.",
        "produces": "agreement-line"},
    "models-watch": {
        "writes": "Nothing in memory. It reads the vault's count of model calls and puts a note in the bell for a call refused or one that "
                  "used a model you did not choose. After seven days in which every call used a model you chose, it offers once to turn "
                  "refusing on; it never turns it on itself. No model is asked and nothing is sent anywhere.",
        "produces": "agreement-line"},
}


#: Every job name this build has, for the scheduler's membership test.
JOB_NAMES = frozenset(CARDS)


def card_for(name: str) -> dict:
    """The card copy for one job, or a blank rather than an invented description."""
    return CARDS.get(name or "", {"writes": "", "produces": ""})

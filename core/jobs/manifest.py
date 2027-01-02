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
        "writes": "Each night it files yesterday's chats as that day's note and moves what will still be true into your "
                  "lasting notes, leaving what needs your yes in Memory › Suggestions.",
        "produces": "notes"},
    "curation-agreement": {
        "writes": "Each week it adds one line to the job history: how many of the tidy-up's promotions you struck, and "
                  "how many of your own additions it had evidence for.",
        "produces": "agreement-line"},
    "security-review": {
        "writes": "Each day it checks skills, prompts and the policy for problems, turns off a skill it now flags, and sends "
                  "the name, version and ecosystem of pinned packages to api.osv.dev to look for known holes.",
        "produces": "agreement-line"},
    "verify-chain": {
        "writes": "Each day it checks the audit log for broken links and shows the result in Health, with a phone alert on a "
                  "break if you set one up.",
        "produces": "agreement-line"},
    "security-reader": {
        "writes": "Each day it writes one note under security/ on the day before: how many calls were allowed, refused and "
                  "held, and which rules and tools the refusals were.",
        "produces": "notes"},
    "analyst": {
        "writes": "Each night it reads the last day's logs for what looks out of place and lists it with a suggested step, "
                  "with a phone alert for a critical one if you set one up.",
        "produces": "agreement-line"},
    "analyst-controls": {
        "writes": "Each week it plants two faults in a copy of the day's logs and records how many the analyst caught.",
        "produces": "agreement-line"},
    "skill-learn": {
        "writes": "Each night it drafts a skill from a task of yours that keeps succeeding, sending those runs to the model "
                  "you set for jobs, and adds nothing until you accept it.",
        "produces": "proposals"},
    "topics": {
        "writes": "Each night it files conversations in no topic yet under a short topic name, sending their titles and the "
                  "last line of each answer to the model you set for jobs.",
        "produces": "agreement-line"},
    "ideas": {
        "writes": "Each night, when Proactivity is Balanced or Proactive, it puts up to three suggestions on Today, sending "
                  "titles of your recent conversations to the model you set for jobs.",
        "produces": "agreement-line"},
    "ntfy-test": {
        "writes": "It posts one fixed line to your ntfy topic when you ask in Settings, so you can see it reaches your phone.",
        "produces": "agreement-line"},
    "call-text-prune": {
        "writes": "Each day it empties kept model-call text and deletes runs past the ages you chose in Settings, and deletes "
                  "the undo history of notes older than 90 days.",
        "produces": "agreement-line"},
    "models-watch": {
        "writes": "Each day it puts a note in the bell for a model call that was refused or used a model you did not choose, "
                  "and after seven clean days offers once to turn refusing on.",
        "produces": "agreement-line"},
}


#: Every job name this build has, for the scheduler's membership test.
JOB_NAMES = frozenset(CARDS)


def card_for(name: str) -> dict:
    """The card copy for one job, or a blank rather than an invented description."""
    return CARDS.get(name or "", {"writes": "", "produces": ""})

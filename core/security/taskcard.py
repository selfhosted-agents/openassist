"""The card that turns a standing task on (`TASK:create`, docs/specs/4-loop.md, "Standing tasks and reminders").

CREATING A TASK IS NOT AUTHORISING IT. A task written from the New task sheet, or by the assistant from a chat, is born off, and one card
files at once: it shows the instructions as they stand, when the task runs, what one run may spend and what is pre-allowed, and says plainly
that reading the web needs no tap. The owner's tap on it switches the task on and writes its terms for the sentinel (`core.security.taskterms`);
a Deny leaves it off. There is one card per task, and nothing that can file one can approve it.

THE TAP BINDS THE WORDS. The card's text is built from the stored task and the budget, nothing else, and it IS the card: the console draws it whole as the
card's action (`approval_card.executor_inputs`), and the tap's echo is over it. A card whose text is not the one the store writes for the task as it stands
(`matches_store`: rewritten in its column, or the task edited or deleted since) can be denied and not approved, and the executor builds the text again when the
tap lands and acts only if it is the very text the owner saw (`unchanged`). The budget is the one number the store does not hold: it is drawn, and a tap
for another number is refused as a card that changed.

A REMINDER FILES NO CARD. It runs no agent, so there is nothing to authorise (`core.jobs.scheduler.reminder`).
"""

from __future__ import annotations

import re
import sqlite3

from core.jobs.scheduler import authored
from core.jobs.scheduler.job import Job, script_sha256
from core.security import cardwake
from core.security.audit import ROUTE_GATE_SPAN
from core.types import now_ms

__all__ = ["RULE", "TRACE_PREFIX", "DEFAULT_BUDGET_USD", "MAX_BUDGET_USD", "text", "read", "unchanged", "matches_store", "file"]

RULE = "TASK:create"
#: A TASK:create card belongs to no run (the run is what switching the task on will one day create): its trace column holds this prefix and the task's name.
TRACE_PREFIX = "task-create:"
#: What one run may spend on a metered model when the owner names nothing, and the most they may name. 0 is a task that stays on this machine.
DEFAULT_BUDGET_USD = 0.50
MAX_BUDGET_USD = 100.0

_LEAD = re.compile(r"Turn on the standing task '([a-z][a-z0-9_]{0,39})'\?")
_BUDGET = re.compile(r"Each run is held to \$(\d+(?:\.\d{2}))")


def _when(task: dict) -> str:
    return Job.from_dict({**task, "handler": "", "box": "console", "enabled": False}).when_text


def _unnamed(task: dict) -> bool:
    """A task with no model pinned and no leave to spend: the only kind the words cards were filed with before they named a model are true of."""
    return not task.get("model") and not task.get("allow_cloud")


def _budget_line(task: dict, budget_usd: float, *, before_update: bool = False) -> str:
    """The card's line on where a run goes and what it may spend. A task with no model runs on the chat chain, held to this machine (`taskmodel.pick`); one that names a model is shown
    running on it, and a cloud model says its instructions and what it reads are sent there and that it may bill. The words are a function of the model and its leave to spend
    (`allow_cloud`), so a change to either is not the words the owner tapped. `before_update` is the wording cards were filed with before they said a task stays on this machine until
    a cloud model is picked for it: a card filed then and still waiting shows those words, and the owner's tap is for the words shown."""
    model, cloud, spend = str(task.get("model") or ""), bool(task.get("allow_cloud")), f"${float(budget_usd):.2f}"
    if before_update:
        return f"Each run is held to {spend} on a paid model (0.00 keeps it on this machine).\n"
    if cloud:
        who = f"{model}, a cloud model" if model else "your chat models, and may use a cloud one"
        return f"It runs on {who}: the instructions and what it reads are sent there, and it may bill you. Each run is held to {spend}.\n"
    if model:
        return f"It runs on {model}, on this machine, so a run costs nothing. Each run is held to {spend} if you pick a cloud model for it in Tasks.\n"
    return f"Each run is held to {spend} on a paid model, if you pick a cloud model for it in Tasks. Without one it stays on this machine (0.00 keeps it there).\n"


def text(task: dict, budget_usd: float, *, before_update: bool = False) -> str:
    """What the card shows, built from the stored task and the budget alone. A script is shown whole with its digest, and calls no model."""
    if task.get("kind") == "script":
        script = str(task["task"]).strip()
        return (f"Turn on the standing task {str(task['name'])!r}? Its script, verbatim (sha256 {script_sha256(script)}):\n{script}\n"
                f"When it runs: {_when(task)}.\n"
                "Each run is held to $0.00: it calls no model. It runs in the runner, in the workspace, with no network and no secrets.\n"
                "An edit to the script switches it off and asks you again.")
    return (f"Turn on the standing task {str(task['name'])!r}? Its instructions, verbatim: {task['task']}\n"
            f"When it runs: {_when(task)}.\n"
            f"{_budget_line(task, budget_usd, before_update=before_update)}"
            "Pre-allowed: nothing. A write it needs your yes for waits as a card for your morning.\n"
            "Reading the web needs no tap.")


def read(digest: str | None) -> tuple[str, float] | None:
    """The task and the budget a card's text names, or None for text that is not a card of this kind."""
    named, spend = _LEAD.match(digest or ""), _BUDGET.search(digest or "")
    if named is None or spend is None:
        return None
    budget = float(spend.group(1))
    return (named.group(1), budget) if 0 <= budget <= MAX_BUDGET_USD else None


def unchanged(digest: str | None, task: dict | None) -> bool:
    """Whether the task as it stands now is the one this card's text was built from: the text as it is written now (the model and where it runs included), or exactly as it was
    before the budget line changed (a card still waiting across an update) for a task that names no model. Nothing else matches: the task and the budget are compared in either."""
    shown = read(digest)
    if shown is None or task is None or str(task.get("name")) != shown[0]:
        return False
    try:
        return digest in (text(task, shown[1]), *((text(task, shown[1], before_update=True),) if _unnamed(task) else ()))
    except (KeyError, ValueError):
        return False


def matches_store(digest: str | None) -> bool:
    """Whether a card's text is the very text the store would write for the task it names as that task stands now: the card is drawn from this text, so
    a text that is not the store's (rewritten, or for a task that was edited or deleted) is not a card the owner can approve."""
    shown = read(digest)
    if shown is None:
        return False
    return unchanged(digest, next((e for e in authored.entries() if str(e.get("name")) == shown[0]), None))


def file(conn: sqlite3.Connection, task: dict, *, budget_usd: float = DEFAULT_BUDGET_USD, by: str = "owner") -> int | None:
    """File the one card that asks to turn this task on, or None when one is already waiting for it. `task` is the stored entry (`authored.entries()`);
    `by` says who wrote the task (`owner`, or `assistant` for one written from a chat), because the owner reads who is asking."""
    name = str(task["name"])
    waiting = conn.execute("SELECT id FROM approvals WHERE decided_at IS NULL AND rule = ? AND trace_id = ?", (RULE, f"{TRACE_PREFIX}{name}")).fetchone()
    if waiting:
        return None
    cur = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, input_digest, principal) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (f"{TRACE_PREFIX}{name}", ROUTE_GATE_SPAN, task.get("ns") or "maintenance", "task", RULE,
         f"the {name} task is off until you turn it on", now_ms(), text(task, budget_usd), f"{by}:{name}"))
    conn.commit()
    cardwake.filed()
    return int(cur.lastrowid or 0)

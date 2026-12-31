"""The approvals store: the queue a human decides against.

An approval row means "the gateway held a tool call". Whether that paused anything depends on
what was held:

  runs.status = 'needs_approval'  the run is parked; deciding resumes it and the approved call runs.
  runs.status = 'ok'              the run finished around a blocked builtin; nothing to resume.
                                  Shown as history, not as a question.

This module is the package's surface: it holds what the siblings share (the row shape, the
per-rule sentence and risk label) and re-exports `approval_card.py`, `approval_decide.py`,
`approval_queue.py` and `approval_telemetry.py` at the bottom, after its own definitions, so each
sibling's top-level import finds them. `approval_card` and `approval_decide` call each other, so
`approval_card` defers that one import into the two functions that need it.
"""

from __future__ import annotations

import json
import re

from core.security.approval_telemetry import telemetry_classes
from core.security.rulewords import action_sentence, plain_rule, rule_name
from core.security.supersede import CHALLENGED_CALL

__all__ = [
    "asks_about_sending", "spend", "is_spent", "pending_approvals", "stale_approvals", "expire_stale", "decide",
    "close_denied_run", "close_paused_run", "PLAIN_RULES", "ALWAYS", "PRIVATE_DATA_RULE",
    "AmendmentRefused", "prepare_amendment", "ShownChanged", "CHANGED", "shown_sha256",
    "CardUnverified", "UNVERIFIED", "card_view", "executor_inputs",
    "action_sentence", "plain_rule", "rule_name", "said_rule", "telemetry_classes",
    "APPROVAL_CONTRACT",
]

# The plain-sentence vocabulary lives in `core.security.rulewords`, re-exported for callers.
from core.security.rulewords import PLAIN_RULES  # noqa: E402, F401 -- re-exported


APPROVAL_COLUMNS = (
    "id", "trace_id", "span_id", "ns", "tool", "rule", "reason", "requested_at",
    "input_digest", "critic_verdict", "critic_reason", "critic_model",
)

# A queue that cries wolf trains its reader to stop reading it.
_APPROVAL_SELECT = (
    # `input_sha256` rides the SELECT and not the item: a card an open park is for is found by it (`parks.for_row`).
    f"SELECT {', '.join('a.' + c for c in APPROVAL_COLUMNS)}, a.input_sha256 AS input_sha256, a.sentinel_verdict AS sentinel_verdict, "
    "       r.status AS run_status, r.output AS run_output, r.conversation_id AS session_id "
    "FROM approvals a LEFT JOIN runs r ON r.trace_id = a.trace_id "
    "WHERE a.decided_at IS NULL"
)
# Moot only when the run provably ended. A missing run row proves nothing (the audit folds in
# asynchronously); for irreversible actions the safe direction is to show, not hide.
_MOOT = "r.trace_id IS NOT NULL AND r.status NOT IN ('needs_approval', 'running')"
# Not a question yet: a held call (its card carries the fingerprint) whose still-running run has not recorded the pause,
# while the loop's critic may still send it back (`core/agent/dispatch.py`); listing it then makes a card appear and vanish.
# Nor one whose call the critic sent back (`CHALLENGED_CALL`), whatever the run does next: the model was told "Not run". NULL-safe on
# purpose: a card whose run row is not visible yet must stay listed (`_MOOT`), and `NOT (NULL AND ...)` is NULL.
_IN_FLIGHT = ("(COALESCE(r.status, '') = 'running' AND COALESCE(a.input_sha256, '') != '' AND NOT EXISTS (SELECT 1 FROM events e "
              "WHERE e.trace_id = a.trace_id AND e.span_id = a.span_id AND e.kind = 'tool_call' AND e.outcome = 'held')) "
              f"OR {CHALLENGED_CALL}")


def _safe_action_sentence(rule: str | None, *, tool: str | None, ns: str | None,
                          preview: dict | None, verdict: str | None = None) -> tuple[str, str]:
    """`action_sentence`, isolated to the one row it is about.

    A composer that cannot run (a BLOB `diff` makes `_diff_stat` raise) falls back to the per-rule
    sentence, so one malformed row never fails the whole queue.
    """
    rule = said_rule(rule, verdict)
    try:
        return action_sentence(rule, tool=tool, ns=ns, preview=preview)
    except Exception:                                                     # noqa: BLE001
        return plain_rule(rule, tool=tool, ns=ns), "fallback"


def said_rule(rule: str | None, verdict: str | None) -> str | None:
    """The rule a card's words are composed from: its own, or for a mode's card (`MODE:ask`, `MODE:plan`) the rule the sentinel's verdict
    names when that verdict is a pause (`need_approval`), so it reads as the same call's card in Act; an allow or deny keeps the mode's own
    words. Words only: the risk is `_risk_for`'s and the password `presence`'s.

    A shell line held only for code the sentinel cannot read (`unread`) reads as "this machine can't tell what it does", not
    "can't be undone".
    Only a verdict whose tag verifies is passed here (`modeverdict.trusted`, `ask_if_missing`): the room writes the column, and a forged
    verdict would displace the sentinel's real answer."""
    said = _kept(verdict)
    words = rule
    if said is not None and (rule or "") in ("MODE:ask", "MODE:plan") and said.get("decision") == "need_approval":
        judged = str(said.get("rule") or "")
        words = judged if judged and not judged.startswith("MODE:") else rule
    if said is not None and _unread(said) and rule_name(words or "") == "irreversible-needs-approval":
        return "effect-not-understood"
    return words


def _kept(verdict: str | None) -> dict | None:
    """The sentinel's verdict kept on a card, parsed, or None."""
    if not verdict:
        return None
    try:
        said = json.loads(verdict)
    except (TypeError, ValueError):
        return None
    return said if isinstance(said, dict) else None


def _unread(said: dict) -> bool:
    """Did the sentinel hold this call as irreversible only for code it cannot read (`policy.Preview.Unread`)? Under the tag where the caller checked it (`modeverdict.trusted`)."""
    return said.get("irreversible") is True and said.get("unread") is True


# Risk chip mapping: it labels, never decides (the gate stays reversibility); three names, not a
# scale. Core-minted ids with a colon (`_RAW_RULES`) are matched raw: `rule_name()` strips to the
# last colon and would turn `MODEL:delete` into "delete".
_IRREVERSIBLE_RULE_NAMES = {"irreversible-needs-approval"}
_LEAVES_BOX_RULE_NAMES = {"cloud-ask-needs-grant", "may-not-leave-box",
                          "egress-not-allowlisted",
                          # A read from an unlisted host: the request leaves this machine.
                          "egress-unlisted-asks",
                          # The payload, not the host, was refused: content leaving the box.
                          "egress-content-to-fetch-only-host",
                          # The flagged-note stop: content leaving this machine, the one word the chip must get right.
                          "sensitive-note-leaving-the-box",
                          # A query or address in a session that read the internet, not in the
                          # owner's words: it leaves this machine like the two above.
                          "outbound-string-asks",
                          # A send to an address the owner did not type, in a chat that read outside text.
                          "recipient-from-outside-asks",
                          # A fetch of an address the sentinel never issued, in a turn that read something from outside: the model chose
                          # the address, so it can carry something out in its path.
                          "fetch-url-not-issued",
                          # A search, a URL or a body that carries the owner's private data: an ID,
                          # or words of their notes.
                          "private-data"}

#: Rules minted by core with a colon in the id, matched raw because `rule_name()` would collapse
#: them to the word after the colon.
_RAW_RULE_RISK = {"MODEL:delete": "irreversible",
                  # Granting an endpoint widens where content may go (ADR-034 §3); reversible, but never "contained".
                  "PROVIDER:endpoint": "leaves-box",
                  # An install's card names the hosts the plugin's room will reach.
                  "PLUGIN:install": "leaves-box", "PLUGIN:update": "leaves-box"}


#: The risks, least first: a card says the most of what its rule and its verdict say. `unread` is a shell line the sentinel holds as
#: irreversible only for code it cannot read: "Runs code this machine can't read", where `irreversible` says "Can't be undone".
_RISKS = ("contained", "leaves-box", "unread", "irreversible")


def _risk_for(rule: str | None, verdict: str | None = None) -> str:
    """"irreversible" | "unread" | "leaves-box" | "contained": computed, never stored. One reading for every card that holds a call: its
    rule's risk, plus any the sentinel's verdict adds (`modeverdict`). A mode's card has only the verdict. The verdict only adds, except
    `unread`, which names which irreversible hold applies. Never the source of the password. Callers pass only a verdict whose tag
    verifies (`modeverdict.trusted`): a forgery would read the risk from the room's words."""
    by_rule = _rule_risk(rule)
    said = _kept(verdict)
    if said is None:
        return by_rule
    if _unread(said):
        return max("unread", "unread" if by_rule == "irreversible" else by_rule, key=_RISKS.index)
    judged = str(said.get("rule") or "")
    by_verdict = "irreversible" if said.get("irreversible") is True else _rule_risk(judged) if judged and not judged.startswith("MODE:") else "contained"
    return max(by_rule, by_verdict, key=_RISKS.index)


def _rule_risk(rule: str | None) -> str:
    raw = rule or ""
    if raw in ("MODE:ask", "MODE:plan"):
        return "contained"
    if raw in _RAW_RULE_RISK:
        return _RAW_RULE_RISK[raw]
    name = rule_name(raw)
    if name in _IRREVERSIBLE_RULE_NAMES:
        return "irreversible"
    if name in _LEAVES_BOX_RULE_NAMES:
        return "leaves-box"
    return "contained"


# `file_model_delete` writes `input_digest` as a full sentence with real sizes; its first clause
# beats the generic `_CONSEQUENCE_TAILS["MODEL:delete"]` tail, kept for a row with no digest.
_MODEL_DELETE_TAIL_RE = re.compile(r"^ollama rm \S+ — (frees .+? download)\.")


def _model_delete_preview(trace_id: str | None, tool: str | None,
                          digest: str | None = None) -> dict | None:
    """A synthetic `tool_call` preview for a `MODEL:delete` row, built from the row's own
    data rather than read from `approval_previews` — see `action_sentence`'s docstring for
    why that table cannot hold this one safely."""
    trace = trace_id or ""
    if not trace.startswith("model-delete:"):
        return None
    model = trace.split(":", 1)[1].strip()
    if not model:
        return None
    preview = {"kind": "tool_call", "tool": tool or "ollama", "action": f"ollama rm {model}"}
    # Absent key: `rulewords._tool_call_sentence` falls back to the generic tail itself.
    match = _MODEL_DELETE_TAIL_RE.match(digest or "")
    if match:
        preview["tail"] = match.group(1)
    return preview


# The rest of the surface, imported after every name above is defined (see the module docstring).

from core.security.approval_card import (  # noqa: E402
    ShownChanged, CardUnverified, CHANGED, UNVERIFIED, executor_inputs,
    APPROVAL_CONTRACT, card_view, shown_sha256,
    acting_echo,  # noqa: F401 -- re-exported, not in __all__ but a plain module function
    acts_on_approval,  # noqa: F401 -- re-exported, not in __all__ but a plain module function
    approval,  # noqa: F401 -- re-exported, not in __all__ but a plain module function
    approval_detail,  # noqa: F401 -- re-exported, not in __all__ but a plain module function
    host_field,  # noqa: F401 -- re-exported so a reader of the card's spelling imports it through this module, which loads the pair in order
    visible_text,  # noqa: F401 -- re-exported, as host_field
    unreadable_call,  # noqa: F401 -- re-exported, as host_field
)
from core.security.approval_decide import (  # noqa: E402
    ALWAYS, PRIVATE_DATA_RULE, AmendmentRefused, prepare_amendment, decide, spend, is_spent, asks_about_sending, close_denied_run,
    close_paused_run,
    EXPIRED_RUN_SAYS,  # noqa: F401 -- re-exported, not in __all__ but a plain module constant
    GATED_COLUMNS,  # noqa: F401 -- re-exported, not in __all__ but a plain module constant
)
from core.security.approval_queue import (  # noqa: E402
    pending_approvals, stale_approvals, expire_stale,
    facts_of,  # noqa: F401 -- re-exported, not in __all__ but a plain module function
    decided_approvals,  # noqa: F401 -- re-exported, not in __all__ but a plain module function
    count_decided,  # noqa: F401 -- re-exported, not in __all__ but a plain module function
    paused_after_deny_ids, paused_after_deny, approved_unresumed,  # noqa: F401 -- re-exported, not in __all__ but plain module functions
    EXPIRE_AFTER_MS,  # noqa: F401 -- re-exported, not in __all__ but a plain module constant
    waiting_cards,  # noqa: F401 -- re-exported, not in __all__ but a plain module function
    expire_due, next_expiry,  # noqa: F401 -- re-exported, not in __all__ but plain module functions
)

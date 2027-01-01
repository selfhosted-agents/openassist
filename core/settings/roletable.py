"""Settings › Models' role table: for each role, what the owner set, which model answers now, why, and when it
last answered. Every row is `core.inference.resolve.resolve` for its role, so the table cannot name one model
while another answers (invariant 6). The reviewer is the run's first chat model unless named
(`core.security.critic.reviewer_for`); the summariser is the chat's model unless named."""

from __future__ import annotations

import sqlite3

from core.config import routing as dial_mod
from core.inference import model as model_mod
from core.inference import resolve as resolve_mod
from core.security import reviewer as reviewer_mod

__all__ = ["ROLES", "table"]

ROLES = ("chat", "reader", "reviewer", "summariser", "background", "utility")

#: The `events.purpose` a role's calls are booked under; chat calls carry none, and background and utility
#: work books under each job's own purpose.
_PURPOSE = {"chat": None, "reader": "reader", "reviewer": "critic", "summariser": "compaction"}
#: Why a role answers where it does, beyond the rule that picked it.
_MORE = {"background": "background work reads text an attacker can influence, so a model on this machine is the default"}


def _names(members) -> list[str]:
    return ["/".join(member) for member in members]


def _setting(role: str, got: resolve_mod.Resolved) -> str:
    """`auto`, `set` or `none`, never the resolver's rule: the page shows this word. A refusal says only that nobody answers, so who chose is read from the role: chat has
    no default (`none`), a page reader refused without an auto is one the owner picked, and any other role nobody set is on auto."""
    if got.rule == resolve_mod.RULE_REFUSE and not got.auto_means:
        return {"chat": "none", "reader": "set"}.get(role, "auto")
    return "set" if got.rule == resolve_mod.RULE_ROLE_CHAIN else "auto"


def _row(role: str, chat: resolve_mod.Resolved) -> dict:
    if role == "reviewer":
        pick = reviewer_mod.model_pick(strict=False)
        if pick is not None:
            return {"setting": "/".join(pick), "answers": ["/".join(pick)], "why": "the reviewer model in Settings › Models"}
        return {"setting": "auto", "answers": _names(chat.members[:1]),
                "why": "nothing is set, so the reviewer is your chat model, alone: no other model reviews when it does not answer"}
    got = chat if role == "chat" else resolve_mod.resolve(role)
    if role == "summariser" and not got.members:
        return {"setting": "auto", "answers": _names(chat.members[:1]), "why": got.why}
    return {"setting": _setting(role, got), "answers": _names(got.members), "why": got.why, "held_back": _names(got.held_back)}


def _last_used(conn: sqlite3.Connection | None, role: str) -> dict | None:
    if conn is None or role not in _PURPOSE:
        return None
    purpose = _PURPOSE[role]
    where = "purpose IS NULL" if purpose is None else "purpose = ?"
    try:
        row = conn.execute(f"SELECT model, ts FROM events WHERE kind = 'model_call' AND {where} AND model IS NOT NULL "
                           "ORDER BY ts DESC LIMIT 1", () if purpose is None else (purpose,)).fetchone()
    except sqlite3.Error:
        return None
    return {"model": row[0], "ts": row[1]} if row is not None else None


def _effort(role: str, answers: list[str], dial: dial_mod.Dial) -> dict | None:
    """The role's thinking lever: `{key, value, auto_means, refused}`; `auto_means` None is the model's own, `refused` that the answering model refused it."""
    if role not in dial_mod.EFFORT_AUTO:
        return None
    slug, _, model = (answers[0] if answers else "").partition("/")
    return {"key": f"models.effort.{role}", "value": dial.effort(role), "auto_means": dial_mod.EFFORT_AUTO[role],
            "refused": bool(model) and model_mod.refused_effort(slug, model)}


def table(conn: sqlite3.Connection | None) -> list[dict]:
    """`[{role, setting, answers, held_back, why, why_more, last_used, effort}]` in `ROLES` order. `answers` is
    `<slug>/<model>` in asking order; empty means nobody answers and `why` says what to change. `held_back` is
    `resolve.Resolved.held_back`; `effort` is `_effort`, None for a role with no thinking lever."""
    chat, dial = resolve_mod.resolve("chat"), dial_mod.current()
    rows = [{"role": role, "held_back": [], **_row(role, chat), "why_more": _MORE.get(role, ""), "last_used": _last_used(conn, role)} for role in ROLES]
    return [{**row, "effort": _effort(row["role"], row["answers"], dial)} for row in rows]

"""The Presenter: pure composition of a run's ledger into what the UI shows, never a model.

`compose_run` returns a `Presented` (tldr, sections, facts); `did_by_trace` reads the ledger."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from typing import Any

from core.inference.router import route_words
from core.tools.catalog import DID
from core.types import plugin_title
from core.util import stayed
from core.util.plural import plural

__all__ = ["Presented", "Chapter", "compose_run", "did_lines", "did_by_trace"]

#: What the memory door writes in a digest row's namespace when the question was searched and nothing matched (`core.memory.door.NO_MATCH_ROW`; a test holds the two together).
_NO_MATCH_ROW = "no-match"
#: The tool of the row an owner's "forget …" leaves (`core.memory.door.FORGET_TOOL`, held together by the same test).
_FORGET_TOOL = "forget"
#: What the receipt says of one that struck nothing, by the outcome in its row.
_FORGOT = {_NO_MATCH_ROW: "Nothing matched; nothing was forgotten.", "already": "Already forgotten before this message; nothing more was struck.",
           "unread": "Memory could not be read, so nothing was forgotten."}
#: A run that ended without an answer: it says "sent ..." only when a call that left is on record (`stayed.LEFT`). A turn the vault refused before the
#: request was built, or whose connection never opened, sent nothing, whatever its context held.
_NO_ANSWER = ("error", "refused", "failed")


@dataclass
class Chapter:
    heading: str
    body: str
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        out = {"heading": self.heading, "body": self.body}
        if self.detail:
            out["detail"] = self.detail
        return out


@dataclass
class Presented:
    tldr: str
    sections: list[Chapter] = field(default_factory=list)
    facts: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "tldr": self.tldr,
            "sections": [c.to_dict() for c in self.sections],
            "facts": self.facts,
        }

    @staticmethod
    def from_dict(raw: dict[str, Any]) -> "Presented":
        return Presented(
            tldr=str(raw.get("tldr") or ""),
            sections=[Chapter(heading=str(s.get("heading") or ""),
                              body=str(s.get("body") or ""),
                              detail=str(s.get("detail") or ""))
                      for s in (raw.get("sections") or [])],
            facts=dict(raw.get("facts") or {}),
        )


def did_lines(conn, trace_id: str) -> list[str]:
    """`did_by_trace` for one run."""
    return did_by_trace(conn, [trace_id]).get(trace_id, [])


def _used(tool: str) -> str:
    """`used Filesystem: read text file` for `mcp__filesystem__read_text_file`: the connector by the title its page gives it and the tool in words, never the wire name.
    A tool of no connector is named as it is."""
    plugin, sep, rest = tool.removeprefix("mcp__").partition("__")        # a connector's name has no underscore, so the first `__` ends it
    if not (tool.startswith("mcp__") and sep and rest and plugin):
        return f"used {tool}"
    words = " ".join(rest.replace("_", " ").replace("-", " ").split())
    return f"used {plugin_title(plugin)}: {words}" if words else f"used {plugin_title(plugin)}"


def did_by_trace(conn, traces: list[str]) -> dict[str, list[str]]:
    """What each run did, in words, from its own ledger rows, never from the model's account of itself; a run
    that did nothing is absent.

    Only executed calls count (`allowed = 1`), and the failed ones among them are said (", 1 failed"); a
    skill-stamped call names the skill; an unknown tool name shows as itself.
    """
    if not traces:
        return {}
    marks = ",".join("?" * len(traces))
    out: dict[str, list[str]] = {}
    for row in conn.execute(
            f"SELECT trace_id, tool, skill, COUNT(*) AS n, SUM(status = 'error') AS failed FROM events "
            f"WHERE trace_id IN ({marks}) AND tool IS NOT NULL AND tool != '' AND allowed = 1 "
            f"GROUP BY trace_id, tool, skill ORDER BY MIN(id)", traces).fetchall():
        line = f"used the {row['skill']} skill" if row["skill"] else DID.get(row["tool"]) or _used(row["tool"])
        line = f"{line} ×{row['n']}" if row["n"] > 1 else line
        out.setdefault(row["trace_id"], []).append(f"{line}, {row['failed']} failed" if row["failed"] else line)
    handed_a_hit: set[str] = set()
    left = _left(conn, traces)
    for memory in conn.execute(
            f"SELECT trace_id, memory_used, model, route, status FROM runs WHERE trace_id IN ({marks}) AND memory_used IS NOT NULL",
            traces).fetchall():
        try:
            notes = json.loads(memory["memory_used"])
        except (TypeError, ValueError):
            notes = []
        if notes and (memory["status"] not in _NO_ANSWER or memory["trace_id"] in left):
            out.setdefault(memory["trace_id"], []).insert(0, _memory_did_line(notes, _did_model(memory)))
        if isinstance(notes, list) and any(isinstance(i, dict) and i.get("reason") == "hit" for i in notes):
            handed_a_hit.add(memory["trace_id"])
    for trace in _searched_for_nothing(conn, traces) - handed_a_hit:
        lines = out.setdefault(trace, [])
        searched = next((i for i, line in enumerate(lines) if line.startswith(DID["memory_search"])), None)
        if searched is not None:
            lines[searched] += ", nothing matched"
        else:
            lines.insert(1 if lines and lines[0].startswith("sent ") else 0, f"{DID['memory_search']}, nothing matched")
    for trace, outcome in _forgets(conn, traces).items():
        if said := _forget_lines(outcome):
            out.setdefault(trace, []).extend(said)
    return out


def _forget_lines(outcome: str) -> list[str]:
    """What the owner is told of a "forget …" besides the lines it struck, which the chat quotes with their Undo."""
    word, _, rest = outcome.partition(" ")
    if word == "too-long":
        return [f"Nothing was forgotten: a forget can name at most {rest} words."]
    if word != "struck":
        return [_FORGOT[word]] if word in _FORGOT else []
    _struck, _, standing, _, unread = rest.split()
    return [f"{plural(n, 'matching line')} could not be struck {end}" for n, end in (
        (int(standing), "and still stands." if standing == "1" else "and still stand."), (int(unread), "or read again.")) if n]


def _forgets(conn, traces: list[str]) -> dict[str, str]:
    """What each run's own "forget …" came to, from the memory log, for the runs whose owner asked for one."""
    marks = ",".join("?" * len(traces))
    try:
        return {run: namespace for run, namespace in conn.execute(
            f"SELECT run, namespace FROM memory_access WHERE run IN ({marks}) AND tool = ?", (*traces, _FORGET_TOOL))}
    except sqlite3.Error:
        return {}


def _left(conn, traces: list[str]) -> set[str]:
    """The runs among `traces` with a call on record that left: a model call, or a chain member sent the prompt that failed (`stayed.LEFT`). The row that closes a run
    on an error is not one when it says the prompt never left."""
    marks = ",".join("?" * len(traces))
    try:
        return {row[0] for row in conn.execute(f"SELECT DISTINCT e.trace_id FROM events e WHERE e.trace_id IN ({marks}) AND {stayed.LEFT}", traces)}
    except sqlite3.Error:
        return set(traces)                              # an unreadable ledger says nothing new: the line stands as it was


def _searched_for_nothing(conn, traces: list[str]) -> set[str]:
    """The runs that searched memory and were handed no note by any search, from the memory door's own log: the digest's row says its
    question matched nothing (`_NO_MATCH_ROW`), and a search the model made is empty only when the door marked it so (an answer holding no note at all).
    A search that failed said nothing, so it never reads as "nothing matched". Nor does a "forget …": its turn searches after the strike, so finding
    nothing is the forget's doing, and the forget has its own line."""
    marks = ",".join("?" * len(traces))
    try:
        rows = conn.execute(f"SELECT run, kind, namespace, paths, bytes FROM memory_access WHERE run IN ({marks}) AND kind IN ('digest', 'search') AND tool != ?",
                            (*traces, _FORGET_TOOL)).fetchall()
    except sqlite3.Error:
        return set()
    searched: set[str] = set()
    unclear: set[str] = set()
    forgot = _forgets(conn, traces)
    for run, kind, namespace, paths, size in rows:
        if kind == "digest":
            if namespace == _NO_MATCH_ROW:
                searched.add(run)
        else:
            searched.add(run)
            if namespace != _NO_MATCH_ROW or paths or not size:
                unclear.add(run)                              # only the door's own mark says a search found nothing
    return searched - unclear - set(forgot)


def _did_model(row: Any) -> str:
    """The model the router chose (`runs.model`, else `route`'s), or "" when the row predates routing."""
    try:
        route = json.loads(row["route"] or "{}")
    except (TypeError, ValueError):
        route = {}
    return str(row["model"] or route.get("model") or "")


def _memory_did_line(items: list[Any], model: str) -> str:
    """The `did` line for `runs.memory_used`: claims and distinct files counted apart (the head is bytes), said
    as sent, naming the model it went to."""
    claims = [i for i in items if isinstance(i, dict) and i.get("reason") != "head"]
    head = any(isinstance(i, dict) and i.get("reason") == "head" for i in items)
    paths = {i["path"] for i in claims if isinstance(i, dict) and i.get("path")}
    n, m = len(claims), len(paths)
    if n and m:
        body = f"{n} claim{'' if n == 1 else 's'} from {m} note{'' if m == 1 else 's'}"
    elif n:
        body = f"{n} claim{'' if n == 1 else 's'}"
    else:
        body = ""
    what = f"MEMORY.md{' and ' + body if body else ''}" if head else body or "your notes"
    line = f"sent {what}"
    return f"{line} to {model}" if model else line


def compose_run(run: dict[str, Any]) -> Presented:
    """What one run did as a `Presented`: a plain sentence (verdict, place, cost) over the figures and rules."""
    totals = dict(run.get("totals") or {})
    route = dict(run.get("route") or {})
    status = str(run.get("status") or "unknown")
    model = str(run.get("model") or route.get("model") or "") or "no model"
    # What the calls recorded (`core/util/stayed.py`); the adapter's name says nothing about where a call went, so a run no call said anything about stays unsaid.
    local = run.get("calls_local")
    facts: dict[str, Any] = {
        "status": status,
        "model": model,
        "events": int(totals.get("events") or 0),
        "model_calls": int(totals.get("model_calls") or 0),
        "tool_calls": int(totals.get("tool_calls") or 0),
        "cost": round(float(totals.get("cost") or 0.0), 4),
        "local_only": local,
    }
    if run.get("duration_ms"):
        facts["duration_ms"] = int(run["duration_ms"])

    verdict = {
        "ok": f"Answered by {model}",
        "needs_approval": f"Paused for you before {model} could act",
        "refused": "Refused before anything ran",
        "failed": f"Failed on {model}",
        "cancelled": "Cancelled",
    }.get(status, f"{status} on {model}")

    where = {None: "", True: ", without leaving this machine", False: ", through the plan"}[local]
    cost = (f"${facts['cost']:.4f}" if facts["cost"] else "nothing")
    tldr = f"{verdict}{where} — {cost}."

    chapters = [
        Chapter(heading="What it did",
                body=f"{facts['model_calls']} model call(s) and {facts['tool_calls']} "
                     f"tool call(s) across {facts['events']} ledger row(s).",
                detail=str(run.get("reason") or "")),
    ]
    rules = run.get("rules_fired") or route.get("rules_fired") or []
    if rules:
        chapters.append(Chapter(
            heading="Why this route",
            body=str(run.get("reason") or route.get("reason") or "").strip()
                 or f"{len(rules)} routing rule(s) decided this.",
            # Words first, id in parens.
            detail="\n".join(f"- {route_words([r])} ({r})" for r in rules)))
    return Presented(tldr=tldr, sections=chapters, facts=facts)


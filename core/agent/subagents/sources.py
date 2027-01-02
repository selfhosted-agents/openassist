"""The pages a background task read, listed under its report from its own trace.

A report cites what the task fetched, never what its model says it read: the door (`tasks.deliver_leg`)
lists the task's `web_fetch` calls that read a page (url from `tool_inputs`; "read" when the output opens
with `tools.FETCH_SOURCE_HEAD`). Searches are not sources. One trace, the leg's own. A redirect is cited
by where it landed (`ran.final_url`, the second output line).

Rows are keyed by the writing event (migration 094), so every row is considered, never the last per span;
a paused call's row has no `ok` output, and the url de-dup collapses repeats. Bounded: `SOURCES_CAP` urls of
at most `URL_CAP` characters, plus a count; each a code span, never a link. A failed read costs the list,
never the report.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from typing import Sequence

from core import outcome as outcome_mod
from core.agent import toolbox as tools_mod

__all__ = ["SOURCES_CAP", "URL_CAP", "HEAD", "fetched", "section"]

#: The one tool whose calls are sources.
FETCH_TOOL = "web_fetch"

#: How many urls a report lists; the rest are counted and left in the trace.
SOURCES_CAP = 12

#: The longest url shown whole. A call's recorded arguments run to 4,096 characters
#: (`looprecord.INPUT_CAP`), and twelve of those would dwarf the report above them.
URL_CAP = 400

#: The section's first line. `deploy/journey.py`'s `report_sources` reads a report by it.
HEAD = "Sources:"

#: Every fetch the run made, oldest first, with what it was asked and what it was shown.
#: Joined on `trace_id AND event_id`, both side tables' primary key (migration 094): `event_id`
#: alone cannot use that index.
_FETCHES = (
    "SELECT e.id, e.span_id, e.outcome, i.input, o.output FROM events e "
    "LEFT JOIN tool_inputs i ON i.trace_id = e.trace_id AND i.event_id = e.id "
    "LEFT JOIN tool_outputs o ON o.trace_id = e.trace_id AND o.event_id = e.id "
    "WHERE e.trace_id = ? AND e.kind = 'tool_call' AND e.tool = ? ORDER BY e.id")


def fetched(conn: sqlite3.Connection, trace_id: str) -> list[str]:
    """The urls run `trace_id` read a page from, once each, in the order it first read them.
    Empty when it read none, and when the trace cannot be read (logged)."""
    try:
        rows = conn.execute(_FETCHES, (trace_id, FETCH_TOOL)).fetchall()
    except sqlite3.Error as exc:
        logging.getLogger(__name__).warning(
            "subagents: the sources of task %s could not be read (%s: %s); its report goes "
            "out without them", trace_id, type(exc).__name__, exc)
        return []
    urls: list[str] = []
    for row in rows:
        url = _read_a_page(row)
        if url and url not in urls:
            urls.append(url)
    return urls


def _read_a_page(row: sqlite3.Row) -> str:
    """The url this call actually read a page from, or "" for a call that read none.

    A redirect wins over the requested url: `tools._render_fetch` writes the url the model
    ASKED for on the `Source:` line and, only when the gateway's fetch landed somewhere else,
    a second `(redirected to <url>)` line naming the page it actually read (`ran.final_url`)
    — that is the page a citation should name, not the one that bounced.
    """
    said = row["output"] or ""
    if row["outcome"] != outcome_mod.Outcome.RAN or not said.startswith(
            tools_mod.FETCH_SOURCE_HEAD):
        return ""
    # At most the two lines this function ever looks at — the rest can be a whole page of
    # extracted text, and splitting all of it just to throw it away is wasted work.
    lines = said.split("\n", 2)
    redirected = _redirected_to(lines)
    if redirected:
        return redirected
    try:
        asked = json.loads(row["input"]) if row["input"] is not None else None
    except (TypeError, ValueError):
        asked = None
    url = asked.get("url") if isinstance(asked, dict) else None
    if isinstance(url, str) and url.strip():
        return url.strip()
    # No arguments kept (a row older than migration 086, or cut past parsing): the page's own
    # first line names the url it was fetched by.
    return lines[0][len(tools_mod.FETCH_SOURCE_HEAD):].strip()


#: `_render_fetch`'s own bracket around the url a redirect actually landed on.
_REDIRECT_PREFIX, _REDIRECT_SUFFIX = "(redirected to ", ")"


def _redirected_to(lines: list[str]) -> str:
    """The url on `_render_fetch`'s `(redirected to <url>)` line, or "" for a fetch that
    read the url it was asked for. That line, when present, is always the second one — the
    `Source:` line's own follower, ahead of an optional `Title:` line — so a non-redirected
    fetch's output never reaches the prefix check below."""
    if len(lines) < 2:
        return ""
    line = lines[1]
    if line.startswith(_REDIRECT_PREFIX) and line.endswith(_REDIRECT_SUFFIX):
        return line[len(_REDIRECT_PREFIX):-len(_REDIRECT_SUFFIX)].strip()
    return ""


def section(urls: Sequence[str]) -> str:
    """The `Sources:` section for these urls, or "" for none — never a heading over nothing."""
    if not urls:
        return ""
    lines = [f"- `{_shown(url)}`" for url in urls[:SOURCES_CAP]]
    if len(urls) > SOURCES_CAP:
        lines.append(f"- and {len(urls) - SOURCES_CAP} more in the trace")
    return f"{HEAD}\n\n" + "\n".join(lines)


def _shown(url: str) -> str:
    """One url as a code span's text: on one line, with no backtick to close the span early —
    each written as the escape a url already reads it by — and cut at `URL_CAP`."""
    one = "%20".join(url.split()).replace("`", "%60")
    return one if len(one) <= URL_CAP else one[:URL_CAP - 1] + "…"

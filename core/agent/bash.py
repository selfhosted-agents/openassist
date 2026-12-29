"""`bash`'s own home: where a command stands, and where it runs.

Two lanes for an allowed command: down the socket to the runner, or (host driver, dev only) this process,
with the same environment. `perform()` in `toolbox.py` is the one caller.
"""

from __future__ import annotations

import math
import os
import re
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path

from core.agent.livetail import LiveTail
from core.runs.record import ToolResult
from core import sandbox
from core.sandbox import DEFAULT_WORKSPACE, MAX_OUTPUT_BYTES, WORKSPACE_ENV
from core.security import rails
from core.security import exec_outcome as exec_outcome_mod

__all__ = ["BASH_SECONDS_ENV", "BashConfigError", "ceiling_s", "validate", "WORKSPACE_ENV", "DEFAULT_WORKSPACE", "MAX_OUTPUT_BYTES",
           "OFFLINE_NOTE", "failure_note", "workspace"]

#: A command's limit with no wall clock stated: `OPENASSIST_BASH_SECONDS` (600), clamped to
#: `max_bash_seconds`; an invalid value refuses to start.
BASH_SECONDS_ENV = "OPENASSIST_BASH_SECONDS"
BASH_SECONDS_KEY = "max_bash_seconds"
DEFAULT_BASH_SECONDS = 600.0


class BashConfigError(ValueError):
    """The bash wall-clock setting or its policy bound is unusable; the message names the key."""


def ceiling_s() -> float:
    """The longest one command may run, in seconds; read every call, checked at start (`validate`)."""
    try:
        bound = float(rails.required_positive_int(BASH_SECONDS_KEY))
    except rails.PolicyKeyError as exc:
        raise BashConfigError(str(exc)) from exc
    raw = os.environ.get(BASH_SECONDS_ENV)
    if raw is None:
        return min(DEFAULT_BASH_SECONDS, bound)
    try:
        value = int(raw)
    except ValueError:
        value = 0
    if value < 1:
        raise BashConfigError(f"{BASH_SECONDS_ENV}={raw!r} must be a whole number of seconds, at least 1")
    return min(float(value), bound)


def validate() -> None:
    """Refuse at start on an unknown driver name or an unusable wall-clock setting."""
    try:
        sandbox.validate()
    except sandbox.SandboxConfigError as exc:
        raise BashConfigError(str(exc)) from exc
    ceiling_s()


def workspace() -> Path:
    return Path(os.environ.get(WORKSPACE_ENV) or DEFAULT_WORKSPACE)


def _bash_cwd(conn: sqlite3.Connection, trace_id: str) -> Path:
    """Where this run's commands stand: the workspace, or `runs/<short id>/` for a background task.

    A name, not a directory made here: whichever side runs the command creates it.
    """
    from core.agent.subagents import tasks as subagents_mod

    root = workspace()
    if subagents_mod.parent_of(conn, trace_id) is None:
        return root
    return root / subagents_mod.workdir_name(trace_id)


def _bash(arguments: dict, *, wall_s: float | None, where: Path | None = None,
          trace_id: str = "", span_id: str = "", ticket: str = "",
          reauthorize: Callable[[], str] | None = None) -> ToolResult:
    """One already-authorised command at `where` (`_bash_cwd`); denied or held calls never reach here.

    `OPENASSIST_SANDBOX_DRIVER` picks the lane: `compose` sends it to the runner (no bearer, mount or
    network), or `runner_unavailable` without a socket; `host` (dev only, refused in a container) runs it
    here with no ticket. `ticket` is the sentinel's signed permission for this call, verified by the
    runner. `reauthorize` is the one chance for a fresh ticket after `wrong_boot`.
    """
    command = str((arguments or {}).get("command") or "").strip()
    if not command:
        return ToolResult("bash needs a command.", "malformed_call")
    ceiling = ceiling_s()
    budget = max(1.0, ceiling if wall_s is None else min(wall_s, ceiling))
    cwd = where or workspace()

    # THE LANE IS DECIDED ONCE: one read of the environment, then branch on the driver it gave.
    lane = sandbox.current()
    if lane.name != "host":
        return _bash_over_the_socket(command, cwd=cwd, budget=budget, trace_id=trace_id,
                                     span_id=span_id, ticket=ticket,
                                     reauthorize=reauthorize)
    # THE HOST LANE (dev only), through the host driver.
    got = lane.run(command, cwd=cwd, timeout_s=budget, trace_id=trace_id, on_output=_live_tail(trace_id, span_id))
    if got.status == "exception":
        return ToolResult(got.output, "exception", isolated=False)
    if got.status == "timeout":
        return ToolResult(f"timed out after {budget:.0f}s\n{got.output}".rstrip(), "timeout",
                          isolated=False)
    # A NON-ZERO EXIT IS AN ANSWER the model reads (`exit N`) and decides on; the row says it failed (`record.recorded`).
    return ToolResult(f"{exit_header(got.exit, command, got.output)}\n{got.output}", isolated=False, exit=got.exit)


def _live_tail(trace_id: str, span_id: str) -> LiveTail | None:
    """The page's live tail of this call (`livetail`), or None; the model reads only the final reply."""
    return LiveTail(trace_id, span_id) if trace_id and span_id else None


#: What a command that reached for the network prints in a room with no route: git, pip, npm, curl and a resolver's own words.
_NO_ROUTE = re.compile(r"Could not resolve host|Temporary failure in name resolution|Name or service not known|Network is unreachable|"
                       r"getaddrinfo (?:ENOTFOUND|EAI_AGAIN)|Failed to establish a new connection|No address associated with hostname",
                       re.IGNORECASE)

#: The line added under such a failure. The runner has no network on purpose, and the model's next try should be the tool that has one.
OFFLINE_NOTE = ("\n[This shell has no network. To get a repo or a package, call fetch_source (github:owner/repo, pypi:name or "
                "npm:name), then work from the files it saves in sources/.]")

#: The exit codes, the words and the line added under a failed install in the runner: each says the line that works there.
_FAILURE_NOTES = (
    ((), _NO_ROUTE, OFFLINE_NOTE),
    # THE WORKSPACE IS NOEXEC (a tmpfs): a venv's python is a link to the image's, so it runs; its pip and scripts do not.
    ((126,), re.compile(r"(?:^|: )\S*/\S*: Permission denied$", re.MULTILINE),
     "\n[The workspace is mounted noexec: no file in it runs by path, a venv's pip included. Use uv pip install --python <venv>/bin/python "
     "--offline --no-index --find-links sources <folder or name>, and run what it installs as <venv>/bin/python -m <module>.]"),
    # THE IMAGE SHIPS NO PIP (deploy/openassist.Dockerfile): uv installs, and the line that works is uv's.
    ((), re.compile(r"(?:\bpip3?: (?:command )?not found|No module named pip)$", re.MULTILINE),
     "\n[This shell has no pip: uv pip install --python .venv/bin/python --offline --no-index --find-links sources <folder or name> "
     "(uv venv --allow-existing makes .venv first).]"),
    ((), re.compile(r"Building source distributions is disabled"),
     "\n[--only-binary :all: refuses to build from source: for a folder you fetched, drop --only-binary; for a dependency with no wheel, "
     "fetch_source it first.]"),
    # Only the workspace's own venv is kept: a fetched folder can ship a `.venv` with a `.pth` that runs the moment uv inspects it.
    ((), re.compile(r"A virtual environment already exists"),
     "\n[Keep only the workspace's own venv: cd /workspace && uv venv --allow-existing. Never reuse a venv inside a fetched folder.]"),
)


def failure_note(exit_code: int | None, output: str) -> str:
    """The `_FAILURE_NOTES` lines a failed command's output calls for, else ""."""
    if exit_code in (0, None):
        return ""
    return "".join(note for codes, words, note in _FAILURE_NOTES if (not codes or exit_code in codes) and words.search(output or ""))


#: A program the shell could not start: dash's `sh: 1: NAME: not found`, bash's `NAME: command not found`, and 126's `NAME: Permission denied`.
_NOT_STARTED = re.compile(r"(?:^|: )(\S+): (?:command )?not found$|(?:^|: )(\S+): Permission denied$", re.MULTILINE)
#: Line features that could have run something beside a failed program (a second command, pipe,
#: redirect, substitution); only a plain `&&` chain whose first program never started ran nothing.
_MAY_HAVE_RUN = re.compile(r"[;|<>`\n]|\$\(|(?<!&)&(?!&)")


def exit_header(exit_code: int | None, command: str, output: str) -> str:
    """The first line of a shell result, `exit N`, and for a failure a second line nobody can read past.

    `exit N` stays the whole first line (record and compaction read it). "Nothing was changed" is said only
    when provable (126/127 with nothing else on the line, `_MAY_HAVE_RUN`)."""
    if exit_code in (0, None):
        return f"exit {exit_code}"
    line = (command or "").strip()
    first = line.split(maxsplit=1)[0] if line else ""
    missing = {name for pair in _NOT_STARTED.findall(output or "") for name in pair if name}
    if exit_code in (126, 127) and first in missing and not _MAY_HAVE_RUN.search(line):
        return (f"exit {exit_code}\n[FAILED: `{first}` could not be started, so nothing on this line ran: nothing was installed or "
                f"changed. Do not report this step as done.]")
    return (f"exit {exit_code}\n[FAILED with exit {exit_code}: this command did not succeed. What it was meant to do is not done unless "
            f"the output below shows it; part of it may have run. Do not report this step as done.]")


def _run_once(command: str, *, cwd: Path, budget: float, trace_id: str, span_id: str,
              ticket: str) -> sandbox.SandboxResult:
    """One presentation of one ticket to the runner, and its outcome report, so a `wrong_boot` retry reports each attempt.

    The runner has no network, so its verdict reaches the gateway's ledger only through this relay; a
    failed report is logged, never blocking. `runner_unavailable` is no runner reply and reports nothing.
    """
    began = time.monotonic()
    result = sandbox.current(allow_host=False).run(command, cwd=cwd, timeout_s=budget,
                                                   trace_id=trace_id or "unnamed", ticket=ticket,
                                                   on_output=_live_tail(trace_id, span_id))
    # Rounds up, never to 0, which `omitempty` would drop.
    duration_ms = max(1, math.ceil((time.monotonic() - began) * 1000))
    if result.status != "runner_unavailable":
        exec_outcome_mod.report_exec_outcome(
            trace_id=trace_id or "unnamed", span_id=span_id, nonce=result.nonce,
            status=result.status, exit_code=result.exit,
            bytes_out=len(result.output.encode()), duration_ms=duration_ms,
            reason=result.reason)
    return result


def _bash_over_the_socket(command: str, *, cwd: Path, budget: float, trace_id: str,
                          span_id: str = "", ticket: str = "",
                          reauthorize: Callable[[], str] | None = None) -> ToolResult:
    """`_bash`'s runner lane: the runner's answer in the same shape as the host lane.

    On `wrong_boot` the cached boot id is refreshed, and `reauthorize` is asked once for a ticket against
    it: a fresh decision, so a spent approval asks again. One monotonic deadline covers both attempts and
    is read before and after `reauthorize`; any miss reports the original `wrong_boot`.
    """
    deadline = time.monotonic() + budget
    used_budget = budget
    result = _run_once(command, cwd=cwd, budget=budget, trace_id=trace_id, span_id=span_id,
                       ticket=ticket)
    if result.status == "refused" and result.reason == "wrong_boot":
        sandbox.current(allow_host=False).boot_id(refresh=True, trace_id=trace_id or "unnamed")
        if reauthorize is not None and deadline - time.monotonic() > 0:
            retried_ticket = reauthorize()
            remaining = deadline - time.monotonic()
            if retried_ticket and remaining > 0:
                used_budget = remaining
                result = _run_once(command, cwd=cwd, budget=remaining, trace_id=trace_id,
                                   span_id=span_id, ticket=retried_ticket)
    where = {"isolated": result.isolated, "box": result.box}
    if result.status == "ok":
        return ToolResult(f"{exit_header(result.exit, command, result.output)}\n{result.output or '(no output)'}"
                          f"{failure_note(result.exit, result.output)}", exit=result.exit, **where)
    if result.status == "timeout":
        return ToolResult(f"timed out after {used_budget:.0f}s\n{result.output}".rstrip(),
                          "timeout", **where)
    if result.status == "runner_unavailable":
        return ToolResult(f"bash could not reach the runner: {result.output}",
                          "runner_unavailable", **where)
    if result.status == "refused":
        return ToolResult(f"bash was refused by the runner [{result.reason}]: {result.output}",
                          "runner_refused", **where)
    return ToolResult(f"could not run: {result.output}", "exception", **where)

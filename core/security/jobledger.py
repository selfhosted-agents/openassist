"""What the clock and the Run-now button have done, kept where the agent cannot write.

`job_runs` is on the agent-writable state volume, so its rows prove nothing. This ledger, on the
console-only `policy` volume, holds:

* a press: the console's record that the owner (or a model, `tapped` false) asked for an occurrence now.
  The sweep runs a queued row only by `spend`ing its press, so a row put back or forged runs nothing;
* a spent press keeps the row it ran (`spent`, for `KEEP_MS`), so readers can tell a Run-now row from a forged one;
* a claim: the clock took a scheduled occurrence, and the row it made (`run`). The tick trusts an existing row
  only if claimed (an unclaimed row is replaced), and readers take the row the claim names.

The `tapped` column on `job_runs` is not trusted. Presses and claims older than three days are dropped on the
next write, except each job's newest claim (the clock looks back to a job's latest occurrence however old).
No file is empty. An unreadable file means nothing pressed, claims unknown (`claimed` returns None) and no
writes, so a broken file costs a press, never a duplicate run.
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from core import datadir
from core.types import now_ms
from core.util import jsonstate

__all__ = ["FILE", "KEEP_MS", "Claims", "press", "unpress", "pressed", "spend", "claim", "claimed", "read_claims"]

FILE = "job-ledger.json"
KEEP_MS = 3 * 86_400_000


def path() -> Path:
    return datadir.policy_dir() / FILE


_STATE = jsonstate.JsonState(lambda: path(), compact=True)


def _key(job: str, scheduled_for: int) -> str:
    return json.dumps([job, int(scheduled_for)], separators=(",", ":"))


def _read() -> dict | None:
    """The ledger on file: empty where there is no file yet, None where it cannot be read."""
    try:
        found = json.loads(path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"presses": {}, "claims": {}, "runs": {}, "spent": {}}
    except (OSError, ValueError):
        return None
    if not isinstance(found, dict) or not isinstance(found.get("presses"), dict) or not isinstance(found.get("claims"), dict):
        return None
    if not isinstance(found.get("runs"), dict):
        found["runs"] = {}                              # the rows the claims name are advisory (`Claims.run_of`): a ledger from before them, or with them malformed, is still read
    if not isinstance(found.get("spent"), dict):
        found["spent"] = {}                             # the rows spent presses ran, the same: a ledger from before them is read with none
    return found


@contextlib.contextmanager
def _locked() -> Iterator[dict]:
    """The ledger under an exclusive lock (the console's request threads and the scheduler's process both write it), written back on leaving."""
    with _STATE.locked():
        ledger = _read()
        if ledger is None:
            raise OSError(f"{path()} cannot be read; it is left as it is, because writing over it would forget what the clock has taken")
        yield ledger
        cutoff = now_ms() - KEEP_MS
        ledger["presses"] = {k: v for k, v in ledger["presses"].items() if int(v.get("at", 0)) >= cutoff}
        ledger["claims"] = _pruned(ledger["claims"], cutoff)
        ledger["runs"] = {k: v for k, v in ledger["runs"].items() if k in ledger["claims"]}
        ledger["spent"] = {k: v for k, v in ledger["spent"].items() if isinstance(v, dict) and int(v.get("at", 0)) >= cutoff}
        _STATE.write(ledger)


def _parsed(key: str) -> tuple[str | None, int]:
    try:
        job, when = json.loads(key)
        return str(job), int(when)
    except (ValueError, TypeError):
        return None, 0


def _pruned(claims: dict[str, int], cutoff: int) -> dict[str, int]:
    """The claims newer than `cutoff`, and the newest (by the occurrence it took) of every job."""
    newest: dict[str, tuple[int, str]] = {}
    for key in claims:
        try:
            job, when = json.loads(key)
        except (ValueError, TypeError):
            continue
        if job not in newest or int(when) > newest[job][0]:
            newest[job] = (int(when), key)
    keep = {key for _when, key in newest.values()}
    return {k: v for k, v in claims.items() if int(v) >= cutoff or k in keep}


def press(job: str, scheduled_for: int, tapped: bool) -> None:
    """Record that the console queued this occurrence on somebody's say. Raises `OSError` when it cannot be written: a press nobody can spend is
    a queued row that is never run, and the caller should not leave it."""
    with _locked() as ledger:
        ledger["presses"][_key(job, scheduled_for)] = {"tapped": bool(tapped), "at": now_ms()}


def unpress(job: str, scheduled_for: int) -> None:
    with contextlib.suppress(OSError), _locked() as ledger:
        ledger["presses"].pop(_key(job, scheduled_for), None)


def pressed(job: str, scheduled_for: int) -> bool | None:
    """Whether a press is waiting for this occurrence (`tapped` as recorded), or None when there is none. Reads only."""
    entry = ((_read() or {}).get("presses") or {}).get(_key(job, scheduled_for))
    return None if entry is None else bool(entry.get("tapped"))


def spend(job: str, scheduled_for: int, run: int | None = None) -> bool | None:
    """Use the press of this occurrence: its `tapped` bit, and it is gone, so the row it vouched for cannot be run twice. None when there is none.
    `run` is the `job_runs` row the press runs, kept as spent so a reader can vouch for that row (`Claims.spent_run`)."""
    try:
        with _locked() as ledger:
            entry = ledger["presses"].pop(_key(job, scheduled_for), None)
            if entry is not None and run is not None:
                ledger["spent"][_key(job, scheduled_for)] = {"run": int(run), "at": now_ms()}
    except OSError:
        return None
    return None if entry is None else bool(entry.get("tapped"))


def claim(job: str, scheduled_for: int, run: int | None = None) -> bool:
    """Record that the clock (or a start) took this occurrence, and the `job_runs` row `run` it made for it. `False` when it could not be written (a full disk, a file that cannot be read): the
    caller then does not take the occurrence, since a row nobody claimed is a row the next tick deletes and runs again."""
    try:
        with _locked() as ledger:
            ledger["claims"][_key(job, scheduled_for)] = now_ms()
            if run is not None:
                ledger["runs"][_key(job, scheduled_for)] = int(run)
    except OSError:
        return False
    return True


@dataclass(frozen=True)
class Claims:
    """The clock's claims as one read of the ledger: a reader that asks about many occurrences reads the file once and asks this."""

    _found: dict

    def claimed(self, job: str, scheduled_for: int) -> bool:
        return _key(job, scheduled_for) in self._found["claims"]

    def newest(self, job: str) -> int | None:
        """The latest occurrence of `job` the clock took (the newest claim is never pruned), or None for a job it never ran."""
        whens = [int(when) for key in self._found["claims"] for name, when in [_parsed(key)] if name == job]
        return max(whens) if whens else None

    def spent_run(self, job: str, scheduled_for: int) -> int | None:
        """The `job_runs` id a spent press of this occurrence ran (a Run now, an approved task card), or None."""
        named = (self._found.get("spent") or {}).get(_key(job, scheduled_for))
        run = named.get("run") if isinstance(named, dict) else None
        return run if isinstance(run, int) and not isinstance(run, bool) else None

    def run_of(self, job: str, scheduled_for: int) -> int | None:
        """The `job_runs` id the clock made for this occurrence, or None for a claim made without one."""
        named = self._found["runs"].get(_key(job, scheduled_for))
        return named if isinstance(named, int) and not isinstance(named, bool) else None


def read_claims() -> Claims | None:
    """The ledger's claims, read once; None where the ledger cannot say (it cannot be read)."""
    ledger = _read()
    return None if ledger is None else Claims(ledger)


def claimed(job: str, scheduled_for: int) -> bool | None:
    """Whether the clock took this occurrence; None where the ledger cannot say (it cannot be read)."""
    claims = read_claims()
    return None if claims is None else claims.claimed(job, scheduled_for)

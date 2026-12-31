"""A test that dates a row "N minutes ago" and then reads today's day passes at any hour, not only outside the half hour after midnight (#127).

Between 00:00 and 00:30 in the owner's zone a row 30 minutes old is yesterday's, so a test that writes it and then asks for
`folder.today()` finds nothing, on any machine, once a night. Nothing in a daytime run says so. This file runs every test file of
that shape with the clock set to 00:05, so a new one fails the day it is written.

TO FIX ONE THAT THIS NAMES: read the day the row was written (`folder.today(<the row's moment>)`, as `test_flush._day_written` does), or
set the clock for the test (`clock_at("12:00")`, tests/conftest.py). Do not add the file to a skip list: there is none.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

from core.memory.adapters import folder
from core.types import now_ms
from tests import doubles

REPO = Path(__file__).resolve().parents[2]
THIS = Path(__file__).resolve()
MINUTE = 60_000

#: A row dated against the clock now: `ago_min=30`, `now_ms() - ...`, `time.time() - ...`. A fixed `NOW` constant and a count of
#: days back are not in it: neither moves with the hour.
ROW_DATED_FROM_NOW = re.compile(r"ago_min|\bago=|minutes_ago|hours_ago|now_ms\(\)\s*-|time\.time\(\)\s*-")
#: A read of today: the owner's day (`folder.today()`, `memory_day`, a day note's path) or the test's own clock.
READS_TODAY = re.compile(r"folder\.today\(|\.today\(\)|memory_day\(|daily_path\(|datetime\.now|date\.today")


def date_sensitive_files() -> list[str]:
    """Every test file that holds both: a row dated from now and a read of today, as paths from the repository root."""
    found = []
    for path in sorted((REPO / "tests").rglob("test_*.py")):
        text = path.read_text(encoding="utf-8")
        if path != THIS and ROW_DATED_FROM_NOW.search(text) and READS_TODAY.search(text):
            found.append(path.relative_to(REPO).as_posix())
    return found


def test_five_past_midnight_puts_a_row_thirty_minutes_old_on_yesterday(clock_at):
    """The edge exists under the clock this file sets: without it the run below would pass for want of the thing it checks."""
    start = clock_at("00:05")
    assert folder.today() == start.strftime("%Y-%m-%d")
    row = datetime.fromtimestamp((now_ms() - 30 * MINUTE) / 1000, UTC)
    assert folder.today(row) != folder.today(), "a row thirty minutes old is not on today's day at five past midnight"


def test_the_scan_finds_the_files_it_runs():
    """A pattern that stops matching anything turns the run below into a pass over no files."""
    assert date_sensitive_files()


def test_every_file_that_dates_a_row_from_now_and_reads_today_passes_at_five_past_midnight():
    files = date_sensitive_files()
    env = {key: value for key, value in os.environ.items() if not key.startswith(("PYTEST_", "OPENASSIST_"))}
    env |= {doubles.WALL_CLOCK_ENV: "00:05", "OPENASSIST_TZ": "UTC"}
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *files],
        cwd=REPO, env=env, capture_output=True, text=True, timeout=600)
    assert done.returncode == 0, f"at 00:05 UTC, in {files}:\n{done.stdout[-4000:]}{done.stderr[-1000:]}"

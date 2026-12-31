#!/usr/bin/env python3
"""`make ui-journeys` — the built UI, the journeys in `frontend/e2e/`, a real browser at two real viewports.

**WHY IT EXISTS.** jsdom has no viewport, no layout and no scroll, so a card whose buttons were pushed off
the screen passed every frontend test. `frontend/e2e/` drives the built bundle in Chromium at 1366x768
and 390x844 and asserts the control it needs is inside the viewport. Screenshots go to
`ui-journeys/` (gitignored); `ui-journeys/report.json` is Playwright's own account.

**ONE COMMAND, ONE THROWAWAY STACK.** It brings `deploy/journey.py`'s stack up on this machine's Docker (the journey's
own compose project and port, so it never runs beside `make journey`), makes the account the way a browser does,
enrols the stub provider and takes the console's signed-in cookie. Playwright then runs against the stack's loopback port,
and the stack is torn down however the run ends (the one `down -v` here names the journey's project).
`tests/deploy/test_ui_journeys.py` holds the pure parts.

**A REAL ROOM, FOR ONE SPEC.** `frontend/e2e/watch.spec.ts` (W1) installs the filesystem plugin from the checked list through the product's own
routes (as `install.spec.ts` does, which removes it again) and reads a folder with it through the clock, the agent and a real room. The setup
makes the folder and keeps the space that watches it (`seed_the_watch`) and hands Playwright the folder's path and a file name in it.

**THE REGISTRY, AT THE EDGE.** The setup also writes a certificate for `registry.modelcontextprotocol.io` (`journey.write_journey_tls`): the stub answers that
name on the edge's network over TLS and the edge trusts it alone, so `frontend/e2e/real-stack.spec.ts` installs and updates a plugin by its registry name
with the product's own code on every step but the registry's answer. The same spec uses the watched folder below, writable by a room's uid.

**ONE JOURNEY.** `UI_JOURNEYS_GREP=J1 make ui-journeys` runs the specs whose title matches that regular expression (the
stack is built either way, so the saving is the browser's time, not the build's).

**THE BROWSER IS IN THE CHECKOUT.** `PLAYWRIGHT_BROWSERS_PATH=0` for the install and the run (the Makefile and
CONTRIBUTING.md); nothing is written outside the repo and the system temp directory.

The last line it prints is `ui-journeys: <passed>/<total> journeys passed`, then how many planned journeys never ran and why
Playwright stopped, when it did not finish, the `FAILED <viewport> <journey>` texts and the screenshots directory when any failed.
The counts are Playwright's own report when it wrote one; a run that was cut off (the time limit) writes none, so they are then
read from the list reporter's lines as they went by, and "none ran" is said only when no journey finished.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "deploy")]

OUT = Path(os.environ.get("UI_JOURNEYS_OUT") or REPO / "ui-journeys")
# Seconds, each overridable from the environment: the compose bring-up (a cold image build), the Playwright run, and the
# `down -v` at the end.
RUN_TIMEOUT_SECS = int(os.environ.get("OPENASSIST_UI_JOURNEYS_RUN_TIMEOUT_SECS", "2400"))
UP_SECS = int(os.environ.get("OPENASSIST_UI_JOURNEYS_UP_SECS", "3600"))
TEARDOWN_SECS = int(os.environ.get("OPENASSIST_UI_JOURNEYS_TEARDOWN_SECS", "300"))
#: A declared throwaway, like the journey's own owner.
OWNER, PASSWORD = "uijourneys", "ui-journeys-password-7HX2M"


def summarise(report: dict) -> tuple[int, int, list[str]]:
    """`(passed, total, failed)` from Playwright's JSON report: one entry per spec per project."""
    passed, total, failed = 0, 0, []

    def walk(suite: dict) -> None:
        nonlocal passed, total
        for spec in suite.get("specs") or []:
            for test in spec.get("tests") or []:
                total += 1
                if test.get("status") in ("expected", "flaky"):
                    passed += 1
                else:
                    failed.append(f"{test.get('projectName', '?')} {str(spec.get('title', '?')).split(' ')[0]}")
        for child in suite.get("suites") or []:
            walk(child)

    walk({"suites": report.get("suites") or []})
    return passed, total, failed


#: A test the list reporter has finished, as it prints it: `  ✓    1 [desktop] › e2e/answer-bar.spec.ts:6:1 › TH1 the answer bar opens ... (2.9s)`.
#: ✓ passed, ✘ failed, - skipped (which counts as a failure, as in `summarise`). A test inside `describe` blocks has their titles between the file and
#: its own (`… › overview.spec.ts:53:7 › 1440 light › OV2 three chats ...`): the journey is the first word of the LAST title, so every title before it is
#: skipped. The titles are split in Python, not by a repeated group, which could backtrack without end on a long line.
_FINISHED = re.compile(r"^\s*(?P<mark>[✓✘-])\s+\d+\s+\[(?P<project>[^\]]+)\]\s+›\s+\S+\s+›(?P<titles>.*)")


def _journey(titles: str) -> str:
    """The first word of the last ` › ` title: `" 1440 light › OV2 three chats (2s)"` gives `OV2`."""
    words = titles.rsplit("›", 1)[-1].split()
    return words[0] if words else "?"
_PLANNED = re.compile(r"^Running (?P<n>\d+) tests? using")
_COLOUR = re.compile(r"\x1b\[[0-9;]*m")


class Tally:
    """What Playwright's own progress lines say, kept as they go by: the counts of a run that never wrote its report."""

    def __init__(self) -> None:
        self.planned, self.passed, self.failed = 0, 0, []

    def feed(self, line: str) -> None:
        line = _COLOUR.sub("", line)
        if (planned := _PLANNED.match(line)):
            self.planned = int(planned.group("n"))
        elif (done := _FINISHED.match(line)):
            if done.group("mark") == "✓":
                self.passed += 1
            else:
                self.failed.append(f"{done.group('project')} {_journey(done.group('titles'))}")

    @property
    def total(self) -> int:
        return self.passed + len(self.failed)


def last_line(passed: int, total: int, failed: list[str], out: Path, planned: int = 0, stopped: str = "") -> str:
    """`total` journeys finished, `planned` of them were meant to (0 when not known), `stopped` says why Playwright did not finish."""
    line = f"ui-journeys: {passed}/{total} journeys passed"
    unrun = max(planned - total, 0)
    if unrun:
        line += f"; {unrun} of {planned} never ran"
    if stopped:
        line += f"; {stopped}"
    if failed or total == 0:
        line += f"; FAILED {', '.join(failed) or 'none ran'}"
    if failed or total == 0 or unrun:
        line += f"; screenshots {out}"
    return line


def count(report_file: Path, tally: Tally) -> tuple[int, int, list[str], int]:
    """`(passed, total, failed, planned)`: Playwright's report when it wrote a readable one, else what its progress lines said."""
    try:
        passed, total, failed = summarise(json.loads(report_file.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return tally.passed, tally.total, tally.failed, tally.planned
    return passed, total, failed, total


# ------------------------------------------------------------------------------------------ the stack --

def make_the_account(J) -> str:
    """The account, made the way the browser makes it; the cookie it signs in with."""
    code, said, headers = J.form_post(f"http://127.0.0.1:{J.PORT}/api/v1/setup",
                                      {"username": OWNER, "password": PASSWORD, "confirm": PASSWORD})
    cookie = J.cookie_from(headers)
    J.say("the account is made and signed in", code == 303 and bool(cookie), f"HTTP {code}: {said[:120]}")
    return cookie


def enrol_the_stub(J, bearer: str) -> None:
    """The stub's two models in the picker and as the chain: key in, card tapped, chain written."""
    code, out = J._enrol(bearer, free=True)
    card = (J._the_card(bearer).get("rows") or [{}])[0]
    J.say("the stub is enrolled and its card waits", code == 200 and "id" in card, json.dumps(out)[:160])
    tapped = J._approve(bearer, card.get("id", 0))
    rows = sorted(r for r in J._picker_rows(bearer) if r.startswith("custom/"))
    J.say("the tap fills the picker with the stub's models", tapped.get("http") == 200 and rows == sorted(J.CHAIN),
          f"{tapped.get('http')}: {rows}")
    code, said, _ = J.call(J._door("/settings"), method="PUT", bearer=bearer,
                           body={"values": {"models.chain": J.CHAIN}})
    J.say("the chain is the stub's two models", code == 200, f"HTTP {code}: {said[:160]}")
    pin_the_stub_as_the_reader(J, bearer)


#: The model that reads the pages a fetch brings back (`models.reader_class`). Unpicked it is `auto`: the first model
#: installed on this machine's Ollama (`core.inference.autos.reader`), which everything else on the machine shares. A read that
#: queues behind them runs to the reader's 60 s, and the decide that waits on that leg outlasts the 20 s the browser gives it.
READER = "custom/stub-large"


def pin_the_stub_as_the_reader(J, bearer: str) -> None:
    """The stub reads pages, as `make journey`'s wall 6c does: an answer after "Allow once" on a fetch costs the stub's
    own time, never the host's."""
    code, said, _ = J.call(J._door("/settings"), method="PUT", bearer=bearer,
                           body={"values": {"models.reader_class": READER}})
    saved = (J.last_json(said) or {}).get("saved", {}).get("models.reader_class")
    J.say("the stub reads the pages a fetch brings back", code == 200 and saved == READER,
          f"HTTP {code}: {said[:160]}")


#: The space W1 watches a folder with: a rule on the filesystem plugin's `list_directory`, read every five minutes (the least a rule may ask for).
#: The filesystem plugin's `/mnt` is a slot (`core/plugins/domain/slots.py`): it takes folders under it, each at `/mnt/<name>`, so W1 gives the folder
#: `/mnt/watched` and the rule lists that.
WATCH_SPACE = {
    "name": "files", "title": "Files", "icon": "folder", "memory": {"area": "files"},
    "watch": [{"id": "listing", "plugin": "filesystem", "tool": "list_directory", "args": {"path": "/mnt/watched"}, "every": "5m"}],
    "blocks": [{"id": "listing", "kind": "list", "from": "listing", "columns": ["text"]}],
}
#: Run IN the console's container, which holds the database, with the space's manifest on stdin: the product's own store keeps it, as the install's
#: tap would, under a source of its own, since no checked space exists to install.
_KEEP_THE_SPACE = (
    "import json, sys\n"
    "from core.db import migrate\n"
    "from core.spaces.adapters.store import SqliteSpaces\n"
    "from core.spaces.domain.manifest import parse\n"
    "SqliteSpaces(migrate.connect).save(parse(json.loads(sys.stdin.read())), 'journey:watch')\n"
    "print('kept')\n"
)
#: Where the folder goes: the broker refuses a folder at or under the system's places (`/tmp` among them, where the journey's own home is), and
#: `/var/tmp` is none of them. On Docker Desktop the broker gives a room only a folder strictly inside the owner's home (`core/rooms/adapters/desktop.py`),
#: so there the folder goes in the home folder, and the run removes it as it does anywhere.
WATCH_PARENT = Path("/var/tmp")
DESKTOP = "Docker Desktop"


def watch_parent(engine_os: str, home: Path) -> Path:
    """The folder the watched folder is made in, for an engine whose `docker info` says `engine_os`."""
    return home if engine_os.strip() == DESKTOP else WATCH_PARENT


def engine_os() -> str:
    """What the engine calls its system (`docker info`), or "" when it does not say."""
    try:
        said = subprocess.run(["docker", "info", "--format", "{{.OperatingSystem}}"], check=False, timeout=60, capture_output=True, text=True)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return said.stdout if said.returncode == 0 else ""


def seed_the_watch(J, parent: Path = WATCH_PARENT) -> dict[str, str]:
    """A folder with a file in it, where the broker will give a room a folder, and the space that watches it. The plugin that reads it is not
    seeded: W1 installs it, so another journey that removes it cannot leave the rule off. Answers what the host needs: the folder's path and the
    file's name. The run removes the folder when it tears the stack down."""
    folder = Path(tempfile.mkdtemp(prefix="oa-watched-", dir=parent))
    # Everyone can write to it: the uid a room runs as (`deploy/uids.table`) is none of this script's, and `real-stack.spec.ts` has the owner approve a write.
    folder.chmod(0o777)
    marker = f"journey-watch-{secrets.token_hex(4)}.txt"
    (folder / marker).write_text("kept for the watch journey\n", encoding="utf-8")
    (folder / marker).chmod(0o644)
    done = J.compose("exec", "-T", "console", "python", "-c", _KEEP_THE_SPACE, check=False, timeout=60, stdin_text=json.dumps(WATCH_SPACE))
    said = (done.stdout or "") + (done.stderr or "")
    J.say("the space that watches the folder is kept", "kept" in said, said.strip()[-200:])
    return {"watch_dir": str(folder), "watch_marker": marker}


def playwright_env(state: dict) -> dict[str, str]:
    """What the setup hands Playwright for the specs that need more than the door and the cookie."""
    return {name: str(state[key]) for name, key in (("UI_JOURNEYS_WATCH_DIR", "watch_dir"), ("UI_JOURNEYS_WATCH_MARKER", "watch_marker")) if key in state}


def tear_down(J) -> None:
    """The journey's own project, named in this vector: the one `down -v` this script may run."""
    teardown = ["docker", "compose", "-p", J.PROJECT, "-f", str(REPO / "docker-compose.yml"),
                "-f", str(REPO / "deploy" / "journey.override.yml"), "down", "-v", "--remove-orphans"]
    env = {**os.environ, "OPENASSIST_JOURNEY_PORT": str(J.PORT), **J._policy_env()}
    if J.JOURNEY_HOME is not None:
        env["OPENASSIST_HOME"] = str(J.JOURNEY_HOME)
    subprocess.run(teardown, cwd=REPO, check=False, timeout=TEARDOWN_SECS, capture_output=True, text=True, env=env)


def run_playwright(cookie: str, port: int, extra: dict[str, str] | None = None) -> tuple[int, Tally, str]:
    """Playwright against the stack's loopback port, the browser from the checkout. Its output is passed on line by line and tallied;
    past the time limit, and on any interruption (SIGTERM, Ctrl-C), its whole process group is killed (`npx` is only its parent). Answers its
    exit code, the tally and why it stopped early ("" when it did not)."""
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)
    env = {**os.environ, "PLAYWRIGHT_BROWSERS_PATH": "0", "UI_JOURNEYS_URL": f"http://127.0.0.1:{port}",
           "UI_JOURNEYS_COOKIE": cookie, "UI_JOURNEYS_OUT": str(OUT),
           # The account's own password, typed by a journey when a card or a page asks for it (rt-31, `e2e/helpers.ts`).
           "UI_JOURNEYS_PASSWORD": PASSWORD, **(extra or {})}
    tally = Tally()
    proc = subprocess.Popen(["npx", "--no-install", "playwright", "test"], cwd=REPO / "frontend", env=env, text=True, encoding="utf-8", errors="replace",
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)

    def pump() -> None:
        for line in proc.stdout:
            print(line, end="", flush=True)
            tally.feed(line)

    reader = threading.Thread(target=pump, daemon=True)
    reader.start()
    stopped = ""
    try:
        code = proc.wait(timeout=RUN_TIMEOUT_SECS)
    except subprocess.TimeoutExpired:
        code, stopped = 1, f"Playwright did not finish within {RUN_TIMEOUT_SECS}s"
    finally:
        # EVERY way out of the wait, not only the limit: SIGTERM (`J.exit_on_sigterm` raises SystemExit) and Ctrl-C (KeyboardInterrupt) leave here with
        # Playwright and its browsers running in a group of their own, which would outlive the stack the caller then tears down.
        if proc.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
        reader.join(timeout=10)
    return code, tally, stopped


def run() -> int:
    """Bring the journey's stack up, run Playwright against it, tear it down, and say how many journeys passed."""
    from journey import kit as J, preflight  # noqa: PLC0415  (needs the path insert above first)

    J.exit_on_sigterm()
    with tempfile.TemporaryDirectory(prefix="oa-uijourneys-home-") as home:
        J.JOURNEY_HOME = Path(home)
        J.mint_journey_env(J.JOURNEY_HOME)
        J.JOURNEY_POLICY = J.write_journey_policy(J.JOURNEY_HOME)
        J.JOURNEY_TLS = J.write_journey_tls(J.JOURNEY_HOME)
        web_env, gateway_env = J.env_file("console.env"), J.env_file("sentinel.env")
        seed = gateway_env.get("OPENASSIST_EXEC_SIGNING_KEY", "")
        if seed:
            J.JOURNEY_EXEC_PUBLIC_KEY = J._derive_exec_public_key(seed)
        preflight.assert_the_project_is_not_the_real_one()
        bearer = web_env.get("OPENASSIST_API_TOKEN", "")
        watched: Path | None = None
        failure, code, tally, stopped = "", 1, Tally(), ""
        try:
            print("ui-journeys: bringing the stack up (this builds on a cold cache)\n", flush=True)
            J.compose("up", "--remove-orphans", "--wait", "--build", timeout=UP_SECS, capture=False)
            preflight.assert_the_door_answers(bearer)
            preflight.assert_the_door_on_this_port_is_ours(bearer)
            cookie = make_the_account(J)
            enrol_the_stub(J, bearer)
            seeded = seed_the_watch(J, watch_parent(engine_os(), Path.home()))
            watched = Path(seeded["watch_dir"])
            if not cookie or J.FAILURES:
                failure = f"setup did not hold: {J.FAILURES}"
            else:
                code, tally, stopped = run_playwright(cookie, J.PORT, playwright_env(seeded))
        except Exception as exc:  # noqa: BLE001  (any failure of the setup is a red line, and the teardown below still runs)
            failure = f"did not run: {type(exc).__name__}: {str(exc)[:300]}"
        finally:
            print("\nui-journeys: tearing down", flush=True)
            tear_down(J)
            if watched is not None:
                shutil.rmtree(watched, ignore_errors=True)
    if failure:
        return fail_closed(failure)
    passed, total, failed, planned = count(OUT / "report.json", tally)
    print(last_line(passed, total, failed, OUT, planned, stopped), flush=True)
    return 0 if code == 0 and total > 0 and not failed and planned <= total else 1


def fail_closed(why: str) -> int:
    shown = last_line(0, 0, [], OUT).replace("none ran", why)
    print(f"ui-journeys: {why}\n{shown}", flush=True)
    return 1


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(description=__doc__.split("\n\n")[0]).parse_args(argv)
    return run()


if __name__ == "__main__":
    raise SystemExit(main())

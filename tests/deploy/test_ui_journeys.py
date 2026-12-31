"""The UI journeys' parts: Playwright's report as one line, the stack setup, the teardown and the Make target's browser path."""
from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / "deploy")]
SPEC = importlib.util.spec_from_file_location("ui_journeys_under_test", REPO / "deploy" / "ui_journeys.py")
ui = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ui)


def _test(project, status):
    return {"projectName": project, "status": status}


REPORT = {"suites": [{"title": "journeys.spec.ts", "specs": [
    {"title": "J1 a search card is allowed", "tests": [_test("desktop", "expected"), _test("phone", "unexpected")]},
    {"title": "J2 a held head edit", "tests": [_test("desktop", "expected"), _test("phone", "flaky")]},
], "suites": [{"title": "nested", "specs": [
    {"title": "J3 a model switch", "tests": [_test("desktop", "skipped"), _test("phone", "expected")]}]}]}]}


def test_the_report_is_counted_per_spec_per_viewport_and_names_what_failed():
    assert ui.summarise(REPORT) == (4, 6, ["phone J1", "desktop J3"])


def test_a_green_run_is_one_short_line_and_a_red_one_names_failures_and_screenshots():
    assert ui.last_line(6, 6, [], Path("/o")) == "ui-journeys: 6/6 journeys passed"
    assert ui.last_line(4, 6, ["phone J1", "desktop J3"], Path("/o")) == (
        "ui-journeys: 4/6 journeys passed; FAILED phone J1, desktop J3; screenshots /o")


def test_a_run_that_ran_nothing_is_never_green():
    assert ui.summarise({}) == (0, 0, [])
    assert "FAILED none ran" in ui.last_line(0, 0, [], Path("/o"))


#: The list reporter's own lines from the 2026-12-29 weekly: a run that Playwright never finished (the 2400 s limit killed it) and so wrote no report.
CUT_OFF = """\
Running 214 tests using 1 worker

  ✓    1 [desktop] › e2e/answer-bar.spec.ts:6:1 › TH1 the answer bar opens the trace, copies the answer and asks it again (2.9s)
  ✘    2 [desktop] › e2e/card-box.spec.ts:25:3 › C1 a command padded with zero-width spaces, written out as six columns (46.2s)
  ✘    3 [phone] › e2e/card-box.spec.ts:56:1 › C3 on a phone a command that wraps (2.0m)
  -    4 [phone] › e2e/journeys.spec.ts:61:1 › J2 a held head edit (0ms)
\x1b[32m  ✓    5 [desktop] › e2e/chat-composer.spec.ts:57:1 › the model pick sits beside Send (816ms)\x1b[39m
"""


def _tally(text):
    tally = ui.Tally()
    for line in text.splitlines(keepends=True):
        tally.feed(line)
    return tally


def test_a_run_cut_off_before_its_report_is_still_counted_from_its_progress_lines(tmp_path):
    tally = _tally(CUT_OFF)
    assert (tally.planned, tally.passed, tally.failed) == (214, 2, ["desktop C1", "phone C3", "phone J2"])
    assert ui.count(tmp_path / "report.json", tally) == (2, 5, ["desktop C1", "phone C3", "phone J2"], 214)


#: Tests inside `describe` blocks, as `overview.spec.ts` has them (`${size.name} ${scheme}`): the list reporter prints each block's title between the file and the test's own.
NESTED = """\
Running 40 tests using 1 worker

  ✓    1 [desktop] › e2e/overview.spec.ts:57:7 › 1440 light › OV1 idle draws the day's marks dim (1440 light) (3.4s)
  ✘    2 [desktop] › e2e/overview.spec.ts:73:7 › 1440 light › OV2 three chats and two jobs: the chip says the exact action (1440 light) (21.0s)
  ✘    3 [phone] › e2e/overview.spec.ts:274:9 › 390 dark window › OW1 the map does not move when an ask arrives (390 dark) (4.2s)
  ✘    4 [desktop] › e2e/other.spec.ts:3:5 › outer › inner › deeper › ZZ9 a test two blocks down (1ms)
"""


def test_a_test_inside_describe_blocks_is_named_by_its_journey_not_by_the_block_around_it():
    """The first parse took the word after the file, so OV2 in `1440 light` was recorded as `desktop 1440`, and a run cut off before its report
    lost the identifier of every journey that failed inside a suite."""
    tally = _tally(NESTED)
    assert (tally.planned, tally.passed) == (40, 1)
    assert tally.failed == ["desktop OV2", "phone OW1", "desktop ZZ9"], "the first word of the last title, however many blocks sit above it"


def test_the_report_wins_when_there_is_one_and_an_unreadable_one_falls_back_to_the_lines(tmp_path):
    report = tmp_path / "report.json"
    report.write_text(json.dumps(REPORT), encoding="utf-8")
    assert ui.count(report, _tally(CUT_OFF)) == (4, 6, ["phone J1", "desktop J3"], 6)
    report.write_text("{ cut off", encoding="utf-8")
    assert ui.count(report, _tally(CUT_OFF))[1:] == (5, ["desktop C1", "phone C3", "phone J2"], 214)


def test_the_last_line_of_a_cut_off_run_says_what_ran_what_never_did_and_why_it_stopped():
    """The old line read `0/0 journeys passed; FAILED none ran` for a run in which 38 journeys finished."""
    line = ui.last_line(2, 5, ["desktop C1", "phone C3", "phone J2"], Path("/o"), 214, "Playwright did not finish within 2400s")
    assert line == ("ui-journeys: 2/5 journeys passed; 209 of 214 never ran; Playwright did not finish within 2400s; "
                    "FAILED desktop C1, phone C3, phone J2; screenshots /o")
    assert "none ran" not in line
    # Everything that ran passed but the rest never started: red, with no FAILED list to invent.
    assert ui.last_line(5, 5, [], Path("/o"), 214, "x") == "ui-journeys: 5/5 journeys passed; 209 of 214 never ran; x; screenshots /o"
    # Nothing finished at all is the one case that says so.
    assert ui.last_line(0, 0, [], Path("/o"), 214) == "ui-journeys: 0/0 journeys passed; 214 of 214 never ran; FAILED none ran; screenshots /o"


def _fake_npx(tmp_path, monkeypatch, body, child_pid_file=None):
    """An `npx` first on PATH that prints `body` and then hangs, standing in for a Playwright that outlives its limit. With `child_pid_file`
    the hang is a child (a browser, say) whose pid is written there, so a test can ask whether it outlived the run."""
    fake = tmp_path / "bin" / "npx"
    fake.parent.mkdir()
    hang = f'sleep 60 &\necho $! > "{child_pid_file}"\nwait\n' if child_pid_file else "sleep 60\n"
    fake.write_text(f"#!/bin/sh\ncat <<'EOF'\n{body}EOF\n{hang}", encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake.parent}:{os.environ['PATH']}")
    monkeypatch.setattr(ui, "OUT", tmp_path / "out")


def test_a_playwright_past_its_limit_is_killed_whole_and_what_it_printed_is_still_counted(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ui, "RUN_TIMEOUT_SECS", 1)
    _fake_npx(tmp_path, monkeypatch, "Running 3 tests using 1 worker\n  ✓    1 [desktop] › e2e/a.spec.ts:1:1 › A1 one (1ms)\n")
    started = time.monotonic()
    code, tally, stopped = ui.run_playwright("cookie", 1)
    assert time.monotonic() - started < 30, "the `sleep` under the shell was killed with it, not waited for"
    assert (code, stopped) == (1, "Playwright did not finish within 1s")
    assert (tally.planned, tally.passed, tally.failed) == (3, 1, [])
    assert "A1 one" in capsys.readouterr().out, "its lines still reach the log as they come"


@pytest.mark.parametrize("interruption", [KeyboardInterrupt, SystemExit], ids=["ctrl-c", "sigterm"])
def test_a_run_interrupted_by_ctrl_c_or_sigterm_leaves_no_playwright_behind(tmp_path, monkeypatch, interruption):
    """`J.exit_on_sigterm` makes SIGTERM a SystemExit and Ctrl-C is a KeyboardInterrupt: neither is the timeout, and the stack is torn down around
    whatever they leave running. Playwright, and the browser under it, are in a group of their own and die with the run."""
    pid_file = tmp_path / "child.pid"
    _fake_npx(tmp_path, monkeypatch, "Running 1 test using 1 worker\n", pid_file)
    made, real_popen = [], subprocess.Popen

    class Interrupted(real_popen):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            made.append(self)

        def wait(self, timeout=None):
            if timeout is None:   # the reaping after the kill; the run's own wait for Playwright has its limit
                return super().wait()
            for _ in range(100):  # interrupted once the browser stand-in is up, so there is something to leave behind
                if pid_file.exists() and pid_file.read_text(encoding="utf-8").strip():
                    break
                time.sleep(0.1)
            raise interruption

    monkeypatch.setattr(ui.subprocess, "Popen", Interrupted)
    with pytest.raises(interruption):
        ui.run_playwright("cookie", 1)
    (proc,) = made
    assert proc.poll() is not None, "Playwright's own process is reaped"
    child = int(pid_file.read_text(encoding="utf-8"))
    for _ in range(100):
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    else:
        os.kill(child, 9)
        pytest.fail("the browser stand-in was still running after the run was interrupted")


def test_the_one_teardown_names_the_journeys_own_project_in_its_vector():
    src = (REPO / "deploy" / "ui_journeys.py").read_text()
    assert src.count('"down", "-v"') == 1
    assert src.index('"docker", "compose", "-p", J.PROJECT') < src.index('"down", "-v"')
    assert 'J.PROJECT = ' not in src and 'PROJECT = "' not in src  # the project is the journey's, never re-spelled here


def test_the_limits_are_the_documented_ones_and_come_from_one_place():
    assert (ui.UP_SECS, ui.TEARDOWN_SECS, ui.RUN_TIMEOUT_SECS) == (3600, 300, 2400)
    src = (REPO / "deploy" / "ui_journeys.py").read_text()
    assert "timeout=1800" not in src and "timeout=300," not in src and "+ 600" not in src


def test_the_make_target_puts_the_browser_in_the_checkout_for_the_install_and_the_run():
    make = (REPO / "Makefile").read_text()
    body = make.split("\nui-journeys:", 1)[1].split("\n\n", 1)[0]
    lines = [ln for ln in body.splitlines()[1:] if ln.startswith("\t")]
    assert len(lines) == 3
    assert "frontend_deps.py" in lines[0] and "playwright install chromium" in lines[1] and "ui_journeys.py" in lines[2]
    assert all("PLAYWRIGHT_BROWSERS_PATH=0" in ln for ln in lines[1:])


def test_playwright_is_pinned_exactly_installed_by_npm_ci_and_its_output_is_ignored():
    package = json.loads((REPO / "frontend" / "package.json").read_text())
    pinned = package["devDependencies"]["@playwright/test"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", pinned), f"{pinned!r} is a range, not a pin"
    lock = json.loads((REPO / "frontend" / "package-lock.json").read_text())
    assert lock["packages"]["node_modules/@playwright/test"]["version"] == pinned
    assert "/ui-journeys/" in (REPO / ".gitignore").read_text().splitlines()


def test_every_journey_asserts_a_control_is_on_screen_at_both_viewports():
    spec = (REPO / "frontend" / "e2e" / "journeys.spec.ts").read_text()
    config = (REPO / "frontend" / "playwright.config.ts").read_text()
    ids = re.findall(r"^test\(\"(J\d+) ", spec, re.M)
    # Contiguous and in order, so a journey cannot be lost or renumbered silently; a new one appends.
    assert ids == [f"J{i}" for i in range(1, len(ids) + 1)] and len(ids) >= 9, ids
    assert "width: 1366, height: 768" in config and "width: 390, height: 844" in config
    for journey in re.split(r"^test\(", spec, flags=re.M)[1:]:
        assert "expectOnScreen" in journey or "verbsOnScreen" in journey, journey[:60]
    helper = (REPO / "frontend" / "e2e" / "helpers.ts").read_text()
    assert "boundingBox()" in helper and "viewportSize()" in helper


def test_fail_closed_prints_the_ui_journeys_line(capsys):
    assert ui.fail_closed("x") == 1
    assert "ui-journeys: x" in capsys.readouterr().out.splitlines()


class _Journey:
    """The parts of `deploy/journey.py` the UI journeys' stack setup touches, recording what it asks the console."""

    CHAIN = ["custom/stub-large", "custom/stub-small"]

    def __init__(self):
        self.puts, self.said = [], []

    @staticmethod
    def _door(path):
        return f"http://door{path}"

    def call(self, url, *, method="GET", body=None, bearer=""):
        self.puts.append((url, method, body))
        return 200, json.dumps({"saved": dict((body or {}).get("values", {}))}), {}

    @staticmethod
    def last_json(said):
        return json.loads(said)

    def say(self, label, ok, detail=""):
        self.said.append((label, ok))

    @staticmethod
    def _enrol(bearer, free=False):
        return 200, {}

    @staticmethod
    def _the_card(bearer):
        return {"rows": [{"id": 7}]}

    @staticmethod
    def _approve(bearer, card):
        return {"http": 200}

    def _picker_rows(self, bearer):
        return list(self.CHAIN)


def test_the_stub_reads_the_pages_a_fetch_brings_back_so_no_journey_waits_on_the_macs_ollama():
    """Unpicked, `models.reader_class` is `auto`: the first model on this machine's Ollama, which everything else on the machine
    shares. J1 ("Allow once" on a fetch, then the answer) waited on it for over 40 s and failed on a stack that was
    otherwise fine; the reader is the stub, as `make journey`'s wall 6c has it."""
    J = _Journey()
    ui.enrol_the_stub(J, "tok")
    values = {k: v for _url, method, body in J.puts if method == "PUT" for k, v in body["values"].items()}
    assert values["models.reader_class"] == ui.READER == "custom/stub-large"
    assert ui.READER in J.CHAIN, "the reader is a model the journey enrols"
    assert values["models.chain"] == J.CHAIN
    assert ("the stub reads the pages a fetch brings back", True) in J.said


def test_a_reader_the_console_did_not_save_is_a_red_line_not_a_silent_auto():
    J = _Journey()
    J.call = lambda url, *, method="GET", body=None, bearer="": (200, json.dumps({"saved": {}}), {})
    ui.pin_the_stub_as_the_reader(J, "tok")
    assert J.said == [("the stub reads the pages a fetch brings back", False)]


def test_one_journey_can_be_run_alone_by_a_title_pattern():
    config = (REPO / "frontend" / "playwright.config.ts").read_text(encoding="utf-8")
    assert "new RegExp(process.env.UI_JOURNEYS_GREP)" in config and "UI_JOURNEYS_GREP=J1" in ui.__doc__


def test_the_setup_makes_a_folder_and_keeps_the_space_that_watches_it_and_seeds_no_plugin(tmp_path):
    """W1 reads this folder in a real room, so it must be where the engine can mount it, world-readable, and hold the file W1 looks for; the space
    is kept by the product's own store, in the console's container, from stdin. The plugin is W1's to install, since `install.spec.ts` removes it."""
    import subprocess

    from core.spaces.domain.manifest import parse

    J = _Journey()
    asked = []

    def compose(*args, check=True, timeout=0, stdin_text=None):
        asked.append((args, stdin_text))
        return subprocess.CompletedProcess(args, 0, stdout="kept\n", stderr="")

    J.compose = compose
    seeded = ui.seed_the_watch(J, tmp_path)
    folder = Path(seeded["watch_dir"])
    assert folder.parent == tmp_path and (folder / seeded["watch_marker"]).is_file() and oct(folder.stat().st_mode & 0o777) == "0o777"
    ((args, stdin),) = asked
    assert args[:4] == ("exec", "-T", "console", "python")
    assert "SqliteSpaces" in args[5] and "journey:watch" in args[5] and "policystore" not in args[5], "a space, and no connector written to the store"
    assert parse(json.loads(stdin)).watch[0].tool == "list_directory", "the manifest the console is handed parses as the product parses a space"
    assert ("the space that watches the folder is kept", True) in J.said


def test_playwright_is_handed_the_folder_and_the_file_the_setup_made_and_nothing_it_did_not():
    assert ui.playwright_env({"cookie": "c", "port": 1, "watch_dir": "/home/x/oa-watched", "watch_marker": "m.txt"}) == {
        "UI_JOURNEYS_WATCH_DIR": "/home/x/oa-watched", "UI_JOURNEYS_WATCH_MARKER": "m.txt"}
    assert ui.playwright_env({"cookie": "c", "port": 1}) == {}


def test_the_watched_folder_is_a_place_the_rooms_broker_would_give_a_plugin_and_one_a_room_may_write_in():
    """`real-stack.spec.ts` has the owner approve a write into it, so the uid a room runs as must be able to make a file there; and the broker's own
    rule must give it, which a folder under `/tmp` or a bare home is not."""
    from core.rooms.domain.mounts import Grant, mounts

    (mount,) = mounts("filesystem", [Grant("/mnt", "rw", str(ui.WATCH_PARENT / "oa-watched-abc123"), "rw")], {}, reserved=("/var/lib/docker",))
    assert mount.src == str(ui.WATCH_PARENT / "oa-watched-abc123")
    assert "folder.chmod(0o777)" in (REPO / "deploy" / "ui_journeys.py").read_text(encoding="utf-8")


def test_on_docker_desktop_the_watched_folder_is_made_in_the_home_folder_the_broker_gives_a_room_a_folder_in():
    """Docker Desktop shares only the owner's home with its engine, and the broker refuses any folder outside it (`mount_outside_home`), so a
    folder under `/var/tmp` left the install, watch and real-stack journeys with nothing to read on a Mac."""
    from core.rooms.domain.mounts import Grant, mounts
    from core.workload.spec import Refused

    home = Path("/Users/example")
    assert ui.watch_parent("Docker Desktop\n", home) == home
    assert ui.watch_parent("Ubuntu 24.04 LTS", home) == ui.WATCH_PARENT
    assert ui.watch_parent("", home) == ui.WATCH_PARENT
    folder = str(ui.watch_parent("Docker Desktop", home) / "oa-watched-abc123")
    (mount,) = mounts("filesystem", [Grant("/mnt", "rw", folder, "rw")], {}, reserved=("/var/lib/docker",), within=(str(home),))
    assert mount.src == folder
    with pytest.raises(Refused, match="inside your home folder"):
        mounts("filesystem", [Grant("/mnt", "rw", str(ui.WATCH_PARENT / "oa-watched-abc123"), "rw")], {}, reserved=("/var/lib/docker",), within=(str(home),))


def test_a_setup_that_raises_still_tears_the_stack_down_and_ends_on_the_ui_journeys_line(monkeypatch, capsys):
    """The `down -v` is in a `finally`: a stack that fails to come up is torn down, and the verdict is a red line, never a traceback."""
    import types

    taught = types.ModuleType("journey")
    kit = types.ModuleType("journey.kit")
    pre = types.ModuleType("journey.preflight")
    kit.FAILURES, kit.PORT, kit.PROJECT, kit.JOURNEY_HOME = [], 18081, "openassist-journey", None
    kit.exit_on_sigterm = lambda: None
    kit.mint_journey_env = lambda home: None
    kit.write_journey_policy = lambda home: home / "policy.json"
    kit.write_journey_tls = lambda home: home / "tls"
    kit.env_file = lambda name: {}
    kit._policy_env = lambda: {}

    def refuse(*args, **kwargs):
        raise RuntimeError("compose could not start the stack")

    kit.compose = refuse
    pre.assert_the_project_is_not_the_real_one = lambda: None
    taught.kit, taught.preflight = kit, pre
    for name, module in (("journey", taught), ("journey.kit", kit), ("journey.preflight", pre)):
        monkeypatch.setitem(sys.modules, name, module)
    ran = []
    monkeypatch.setattr(ui.subprocess, "run", lambda argv, **kw: ran.append(argv))
    assert ui.run() == 1
    (down,) = ran
    assert down[:4] == ["docker", "compose", "-p", "openassist-journey"] and down[-3:] == ["down", "-v", "--remove-orphans"]
    lines = capsys.readouterr().out.splitlines()
    assert lines[-1].startswith("ui-journeys: 0/0 journeys passed; FAILED did not run: RuntimeError"), lines
    assert "ui-journeys: tearing down" in lines

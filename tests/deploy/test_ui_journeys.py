"""The UI journeys' parts: Playwright's report as one line, the stack setup, the teardown and the Make target's browser path."""
from __future__ import annotations

import importlib.util
import json
import re
import sys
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

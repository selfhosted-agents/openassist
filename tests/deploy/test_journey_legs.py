"""The journey's leg registry: every wall it held before the split still runs, in an order the stack can take."""

from __future__ import annotations

import ast
import inspect
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

from tests.deploy import journey_view

REPO = Path(__file__).resolve().parents[2]
#: The `say`/`_skip` labels of `deploy/journey.py` as it stood before the split into legs, one per call site.
WALL_LABELS = Path(__file__).with_name("journey_walls.txt")


def _labels(module) -> list[str]:
    calls = (n for n in ast.walk(ast.parse(inspect.getsource(module))) if isinstance(n, ast.Call) and n.args)
    return [ast.unparse(c.args[0]) for c in calls
            if (isinstance(c.func, ast.Name) and c.func.id in ("say", "_skip"))
            or (isinstance(c.func, ast.Attribute) and c.func.attr in ("say", "_skip") and getattr(c.func.value, "id", "") == "J")]


@pytest.fixture(scope="module")
def journey():
    return journey_view.load()


def test_the_registered_legs_say_every_wall_label_the_journey_had(journey):
    said = Counter(label for module in (journey.J, sys.modules["journey.chat"], *journey.LEGS) for label in _labels(module))
    assert said == Counter(WALL_LABELS.read_text(encoding="utf-8").splitlines())


def test_every_module_of_the_package_is_a_registered_leg(journey):
    on_disk = {p.stem for p in (REPO / "deploy" / "journey").glob("*.py")} - {"__init__", "kit", "chat"}
    assert on_disk == {leg.__name__.rpartition(".")[2] for leg in journey.LEGS}


def test_every_wall_a_leg_writes_runs(journey):
    run = {step[0] for step in journey.WALLS if callable(step[0])} | {
        f for name, f in vars(journey.preflight).items() if name.startswith("assert_")}
    called_by_another = {journey.lane.assert_a_tool_output_is_masked_on_the_record}
    written = {f for leg in journey.LEGS for name, f in vars(leg).items()
               if name.startswith("assert_") and inspect.isfunction(f) and f.__module__ == leg.__name__}
    assert written - run - called_by_another == set()


@pytest.mark.parametrize("before, after", [
    ("assert_the_rooms_door_is_shut_to_everyone_but_the_door", "assert_the_filesystem_plugin_lists_the_chosen_directory_with_no_network"),
    ("assert_the_google_room_is_let_through_to_its_two_hosts", "assert_a_plugin_rooms_egress_is_kept_on_the_call_that_made_it"),
    ("assert_a_plugin_rooms_egress_is_kept_on_the_call_that_made_it", "assert_the_github_plugin_starts_behind_the_gate_from_a_typed_token"),
    ("assert_the_github_plugin_is_let_through_to_api_github_com", "assert_the_browser_fills_its_saved_password_and_nothing_carries_it"),
    ("assert_a_provider_turn_runs_the_loop_and_the_ledger_says_it_was_free", "assert_the_agent_cannot_write_the_ledger_anchor"),
    ("assert_a_backup_can_be_restored", "assert_a_reset_keeps_what_matters"),
])
def test_a_wall_that_needs_another_runs_after_it(journey, before, after):
    order = [step[0].__name__ for step in journey.WALLS if callable(step[0])]
    assert order.index(before) < order.index(after)
    assert order[-1] == "assert_a_reset_keeps_what_matters", "the reset destroys what every other wall reads"


@pytest.mark.parametrize("card", [None, 7])
def test_the_lane_runs_only_when_its_card_was_filed_and_the_tap_is_handed_it(journey, monkeypatch, card):
    ran = []

    def wall(name):
        return lambda *args: ran.append((name, args)) or (card if name == "enrol" else None)

    monkeypatch.setattr(journey, "WALLS", (
        (wall("isolation"), "gateway", "hostd"), (wall("enrol"), "door", journey.CARD), (wall("tap"), "door", journey.CARD),
        (wall("turn"), "door"), (journey.END_OF_LANE,), (wall("consent"), "door")))
    journey.assert_the_walls({"console": {"OPENASSIST_API_TOKEN": "d", "OPENASSIST_HOST_ADAPTER_TOKEN": "h"},
                              "sentinel": {"OPENASSIST_GATEWAY_TOKEN": "g"}})
    lane = [("tap", ("d", 7)), ("turn", ("d",))] if card else []
    assert ran == [("isolation", ("g", "h")), ("enrol", ("d",)), *lane, ("consent", ("d",))]


def test_the_journey_imports_nothing_but_the_standard_library(tmp_path):
    """It runs in a bare VM guest with a plain python3: no `core`, no third-party package."""
    code = ("import sys; sys.modules['core'] = None; sys.argv = ['journey', '--no-such-flag']\n"
            f"sys.path.insert(0, {str(REPO / 'deploy')!r})\n"
            "import runpy\n"
            f"try:\n    runpy.run_path({str(REPO / 'deploy' / 'journey.py')!r}, run_name='__main__')\n"
            "except SystemExit as e:\n    print('exit', e.code)\n")
    done = subprocess.run([sys.executable, "-I", "-S", "-c", code], cwd=tmp_path, env={"PATH": ""}, capture_output=True, text=True,
                          check=False)
    assert "exit 2" in done.stdout, done.stderr[-400:]


def _run_probe(source: str, monkeypatch, connects: set[tuple[str, int]]) -> str:
    """Runs a probe script with a socket whose dial connects only for `connects`; its stdout."""
    import contextlib
    import io
    import types

    class Sock:
        def settimeout(self, _t): pass
        def connect_ex(self, addr): return 0 if addr in connects else 111
        def close(self): pass

    monkeypatch.setitem(sys.modules, "socket", types.SimpleNamespace(socket=Sock))
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        exec(source, {})                                                    # noqa: S102
    return out.getvalue()


def test_the_port_wall_measures_every_hop_callee_and_holds_when_only_the_tcp_rows_listen(journey, monkeypatch):
    """A callee added to HOP_PORTS is dialled too, so a stack that matches the table passes and one extra listener fails it."""
    import json

    table = journey.read_uid_table()
    unix_rows = {(c, e) for c, e, t in table["hops"] if t == "unix"}
    tcp = {(e, journey.HOP_PORTS[e]) for _c, e, t in table["hops"] if t == "tcp" and e in journey.HOP_PORTS}
    label = "a callee that is only called over its socket has no port, and one with a tcp row keeps it"

    def measure(listening):
        said = {}
        monkeypatch.setattr(journey, "say", lambda lab, ok, detail="": said.__setitem__(lab, ok))

        def compose(*args, **_kw):
            caller, script = args[2], args[-1]
            if "connect_ex" in script:
                return subprocess.CompletedProcess(args, 0, _run_probe(script, monkeypatch, listening), "")
            seen = {e: "admitted" if (caller, e) in unix_rows else "refused" for e in journey.HOP_PORTS}
            return subprocess.CompletedProcess(args, 0, json.dumps(seen), "")

        monkeypatch.setattr(journey, "compose", compose)
        journey.assert_a_peer_at_the_wrong_uid_is_refused()
        return said[label]

    assert measure(tcp)
    assert not measure(tcp | {("channels", journey.HOP_PORTS["channels"])})


def test_the_channels_wall_counts_a_named_secret_with_a_value_and_not_an_emptied_one(journey, monkeypatch):
    """`GPG_KEY` is emptied in the image (deploy/openassist.Dockerfile); a token with a value is still held."""
    import os

    assert journey.network._HELD in journey.network._CHANNELS_PROBE
    monkeypatch.setattr(os, "environ", {"GPG_KEY": "", "DISCORD_BOT_TOKEN": "x", "PATH": "/bin"})
    assert eval(journey.network._HELD, {"os": os}) == ["DISCORD_BOT_TOKEN"]  # noqa: S307
    assert "ENV GPG_KEY=\n" in (REPO / "deploy" / "openassist.Dockerfile").read_text(encoding="utf-8")


@pytest.mark.parametrize("seen, ok", [
    ("answered 401", True), ("answered", True), ("Tunnel connection failed: 502 Bad Gateway", True), ("Tunnel connection failed: 504 Gateway Timeout", True),
    ("Tunnel connection failed: 407 Proxy Authentication Required", False), ("[Errno 111] Connection refused", False),
    ("[Errno -2] Name or service not known", False), ("timed out", False), ("None", False),
])
def test_a_probe_passed_the_proxy_only_when_something_answered_through_it(journey, seen, ok):
    """A restarted smokescreen that is still down answers nothing: a transport error must not read as a pass because it lacks 407."""
    assert sys.modules["journey.network"].passed_the_proxy(seen) is ok

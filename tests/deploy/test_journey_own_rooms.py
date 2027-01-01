"""The journey removes the rooms it started, and only those, whether `_run` returns or raises; a refused removal is said."""

from __future__ import annotations

import json
import re
import secrets
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.deploy.test_journey_room_egress import HELD

REPO = Path(__file__).resolve().parents[2]
STALE = "a4fb11a1713b6092"
MINE = "0f1e2d3c4b5a6978"


class Engine:
    """Containers, networks and volumes by name; a room's container holds two anonymous volumes only `rm -v` removes."""

    def __init__(self) -> None:
        self.containers: dict[str, dict] = {}
        self.networks: dict[str, dict] = {}
        self.volumes: dict[str, str] = {}
        self.events: list[str] = []
        self.touched: list[str] = []
        self.starts: list[tuple[str, list[str], str]] = []
        self.refuses: dict[str, str] = {}
        self.probe_dies = False

    def make(self, room: str, owner: str = "journey") -> None:
        labels = {"openassist.room": room, "openassist.room.owner": owner}
        for name in (f"oa-room-{room}", f"oa-room-{room}-proxy"):
            self.containers[name] = {"labels": labels, "net": f"oa-room-{room}"}
        self.networks[f"oa-room-{room}"] = {"labels": labels}
        self.volumes |= {f"vol-{room}-{n}": f"oa-room-{room}" for n in "ab"}

    def of(self, room: str) -> list[str]:
        return [n for n in (*self.containers, *self.networks) if n.startswith(f"oa-room-{room}")]

    def volumes_of(self, room: str) -> set[str]:
        return {v for v, owner in self.volumes.items() if owner == f"oa-room-{room}"}

    def stop(self, room: str) -> None:
        """What `DockerEngine.remove` does: the room with its volumes, the smokescreen, the network."""
        for name in self.of(room):
            self.containers.pop(name, None)
            self.networks.pop(name, None)
        for volume in self.volumes_of(room):
            del self.volumes[volume]

    def docker(self, *args, **_kw):
        def done(out="", code=0, err=""):
            return subprocess.CompletedProcess(args, code, out, err)

        if args[0] == "rm":
            flags = "".join(a.lstrip("-") for a in args[1:] if a.startswith("-"))
            names = [a for a in args[1:] if not a.startswith("-")]
            self.events.append("rm")
            self.touched += names
            if "rm" in self.refuses:
                return done(code=1, err=self.refuses["rm"])
            missing = []
            for name in names:
                if self.containers.pop(name, None) is None:
                    missing.append(f"Error response from daemon: No such container: {name}")
                elif "v" in flags:
                    for volume in [v for v, owner in self.volumes.items() if owner == name]:
                        del self.volumes[volume]
            return done(code=1 if missing else 0, err="\n".join(missing))
        if args[:2] == ("network", "rm"):
            self.events.append("network rm")
            self.touched += args[2:]
            if "network rm" in self.refuses:
                return done(code=1, err=self.refuses["network rm"] + "\nexit status 1")
            for name in args[2:]:
                if name not in self.networks:      # the CLI (29.x) adds its own exit line after the daemon's answer
                    return done(code=1, err=f"Error response from daemon: network {name} not found\nexit status 1")
                if any(c["net"] == name for c in self.containers.values()):
                    return done(code=1, err=f"Error response from daemon: network {name} has active endpoints")
                del self.networks[name]
            return done()
        if args[0] == "ps" or args[:2] == ("network", "ls"):
            held = self.containers if args[0] == "ps" else self.networks
            label = args[-1].removeprefix("label=")
            key, _, value = label.partition("=")
            return done("".join(f"{n}\n" for n, o in held.items() if o["labels"].get(key) == value or (not value and key in o["labels"])))
        if args[:2] == ("volume", "ls"):
            return done("".join(f"{v}\n" for v in self.volumes))
        if args[0] == "inspect" and args[1] == "-f":
            return done(" ".join(v for v, owner in self.volumes.items() if owner == args[-1]))
        if args[0] == "exec" and args[1].startswith("oa-room-"):
            if self.probe_dies:
                raise RuntimeError("the probe died")
            return done(json.dumps(HELD))
        return done()                        # inspect, run, a listener's exec: the wall's `say` is stubbed, so only the probe's answer matters


def _stack(journey, monkeypatch, tmp_path, engine, *, services="agent\nrooms\n", answer_lost=False, broker_gone=False,
           wall="assert_a_room_reaches_only_its_specs_hosts"):
    """No stack; `rooms` runs the engine class on `engine`, minting an id when the script holds none."""
    def exec_in_rooms(python):
        if "DockerEngine(" not in python:
            return "{}"
        asked = re.search(r"room = '(\w*)'", python)
        starting = "if True:" in python
        if not starting and broker_gone:
            return "service \"rooms\" is not running"
        room = (asked.group(1) if asked else "") or secrets.token_hex(8)
        engine.events.append("start" if starting else "stop")
        if not starting:
            engine.stop(room)
            return json.dumps({"room": room})
        engine.starts.append((room, list(journey.ROOMS_STARTED), python))
        engine.make(room)
        if answer_lost:
            raise subprocess.TimeoutExpired("docker compose exec rooms", 90)
        return json.dumps({"room": room})

    def compose(*args, **_kw):
        out = services if args[0] == "config" else exec_in_rooms(args[-1]) if args[0] == "exec" else ""
        return subprocess.CompletedProcess(args, 0, out, "")

    journey.JOURNEY_HOME = tmp_path
    stubs = {"say": lambda label, ok, detail="": None, "in_rooms": lambda python, **_kw: exec_in_rooms(python),
             "_docker": engine.docker, "_head": lambda: "test", "compose": compose, "mint_journey_env": lambda home: None,
             "write_journey_policy": lambda home: home / "policy.json", "env_file": lambda name: {},
             "assert_the_project_is_not_the_real_one": lambda: None, "assert_one_published_port": lambda: None,
             "assert_the_door_answers": lambda token: None, "assert_the_door_on_this_port_is_ours": lambda token: None,
             "assert_the_walls": lambda envs: getattr(journey, wall)()}
    for name, stub in stubs.items():
        monkeypatch.setattr(journey, name, stub)

    def run(argv, **_kw):
        engine.events.append("down")
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(journey, "subprocess", SimpleNamespace(**{**vars(subprocess), "run": run}))


WALLS = ("assert_a_room_reaches_only_its_specs_hosts", "assert_no_secret_value_in_inspect_env_or_answers",
         "assert_the_proxy_variables_reach_the_server")


@pytest.mark.parametrize("wall", WALLS)
@pytest.mark.parametrize("how", ["answer_lost", "broker_gone"])
def test_a_run_that_dies_part_way_removes_the_rooms_it_started(journey, monkeypatch, tmp_path, how, wall):
    """The answer with the room's id was lost, or the probe died with the stack: the room, its volumes included, still goes."""
    engine = Engine()
    _stack(journey, monkeypatch, tmp_path, engine, answer_lost=how == "answer_lost", broker_gone=how == "broker_gone", wall=wall)
    engine.probe_dies = how == "broker_gone"
    with pytest.raises((subprocess.TimeoutExpired, RuntimeError)):
        journey._run(0.0)
    assert engine.containers == {} and engine.networks == {} and engine.volumes == {}
    assert engine.events[-1] == "down" and "rm" in engine.events and "network rm" in engine.events


def test_a_room_with_the_same_owner_label_that_this_run_did_not_start_is_left_alone(journey, monkeypatch, tmp_path):
    engine = Engine()
    engine.make(STALE)
    _stack(journey, monkeypatch, tmp_path, engine, answer_lost=True)
    with pytest.raises(subprocess.TimeoutExpired):
        journey._run(0.0)
    assert engine.touched, "this run's own room is removed"
    assert not [name for name in engine.touched if STALE in name]
    assert set(engine.containers) == {f"oa-room-{STALE}", f"oa-room-{STALE}-proxy"} and set(engine.networks) == {f"oa-room-{STALE}"}
    assert set(engine.volumes) == engine.volumes_of(STALE) and len(engine.volumes) == 2, "its volumes stay too"


def test_a_clean_run_removes_its_room_and_still_leaves_another_owners_alone(journey, monkeypatch, tmp_path):
    engine = Engine()
    engine.make(STALE, owner="journey")
    engine.make("0123456789abcdef", owner="broker-1")
    _stack(journey, monkeypatch, tmp_path, engine)
    assert journey._run(0.0) == 0
    assert sorted({n.removesuffix("-proxy") for n in (*engine.containers, *engine.networks)}) == [
        "oa-room-0123456789abcdef", f"oa-room-{STALE}"]
    assert not [n for n in engine.touched if STALE in n or "0123456789abcdef" in n]
    assert len(engine.volumes) == 4


@pytest.mark.parametrize("wall", WALLS)
def test_the_room_id_is_chosen_on_the_host_and_recorded_before_the_engine_is_asked(journey, monkeypatch, tmp_path, wall):
    engine = Engine()
    _stack(journey, monkeypatch, tmp_path, engine)
    getattr(journey, wall)()
    assert len(engine.starts) == 1
    room, recorded, python = engine.starts[0]
    assert re.fullmatch(r"[0-9a-f]{16}", room) and room in recorded and "token_hex" not in python
    assert recorded == journey.ROOMS_STARTED, "and it is the only room the run holds"


def test_no_script_run_in_the_broker_container_picks_its_own_room_id(journey):
    """A script that mints its id in the container hides it from `ROOMS_STARTED`, whatever wall it serves."""
    scripts = {name: text for module in journey._modules for name, text in vars(module).items()
               if isinstance(text, str) and "DockerEngine(" in text}
    assert {"_ROOM_BY_ENGINE", "_SECRET_ROOM"} <= set(scripts)
    assert [name for name, text in scripts.items() if "token_hex" in text] == []


def test_a_wall_that_started_no_room_asks_the_engine_to_remove_nothing(journey, monkeypatch, tmp_path):
    engine = Engine()
    _stack(journey, monkeypatch, tmp_path, engine, services="agent\nvault\n")
    assert journey._run(0.0) == 0
    assert engine.events == ["down"] and engine.touched == []


def test_the_teardown_removes_a_rooms_anonymous_volumes_with_its_container(journey, monkeypatch, tmp_path):
    engine = Engine()
    engine.make(STALE)
    engine.make(MINE)
    _stack(journey, monkeypatch, tmp_path, engine)
    journey.ROOMS_STARTED.append(MINE)
    journey.remove_the_rooms_this_run_started()
    assert engine.volumes_of(MINE) == set() and len(engine.volumes_of(STALE)) == 2
    assert engine.containers.keys() == {f"oa-room-{STALE}", f"oa-room-{STALE}-proxy"}


@pytest.mark.parametrize(("command", "said"), [
    ("rm", "Error response from daemon: cannot remove container: removal already in progress"),
    ("network rm", "Error response from daemon: error while removing network: network has active endpoints"),
])
def test_a_removal_the_engine_refuses_is_said_not_swallowed(journey, monkeypatch, tmp_path, capsys, command, said):
    engine = Engine()
    engine.refuses[command] = said
    _stack(journey, monkeypatch, tmp_path, engine)
    journey.ROOMS_STARTED.append(MINE)
    journey.remove_the_rooms_this_run_started()
    out = capsys.readouterr().out
    assert f"could not remove oa-room-{MINE}" in out and said in out


def test_an_object_that_is_already_gone_is_not_a_failure_worth_saying(journey, monkeypatch, tmp_path, capsys):
    """The room the wall's own stop already removed, and the smokescreen with no room (what a start that failed leaves)."""
    engine = Engine()
    engine.make(MINE)
    del engine.containers[f"oa-room-{MINE}"]
    _stack(journey, monkeypatch, tmp_path, engine)
    journey.ROOMS_STARTED.extend([MINE, STALE])
    journey.remove_the_rooms_this_run_started()
    assert capsys.readouterr().out == "" and engine.containers == {} and engine.networks == {}


@pytest.mark.parametrize("failure", [subprocess.TimeoutExpired("docker rm", 60), OSError("no docker"), RuntimeError("anything else")])
def test_a_removal_that_fails_does_not_keep_the_stack_up(journey, monkeypatch, tmp_path, failure):
    engine = Engine()
    _stack(journey, monkeypatch, tmp_path, engine, answer_lost=True)

    def refuses(*args, **kw):
        if args[0] == "rm":
            raise failure
        return engine.docker(*args, **kw)

    monkeypatch.setattr(journey, "_docker", refuses)
    with pytest.raises(subprocess.TimeoutExpired):
        journey._run(0.0)
    assert engine.events[-1] == "down"


# A journey that is cut still leaves its rooms findable: tools/journey-sweep.sh removes exactly the ids in JOURNEY_ROOMS_FILE.


def test_each_room_id_is_written_to_the_rooms_file_before_the_engine_is_asked(journey, tmp_path, monkeypatch):
    rooms = tmp_path / "journey-rooms"
    monkeypatch.setenv("JOURNEY_ROOMS_FILE", str(rooms))
    first, second = journey.new_room_id(), journey.new_room_id()
    assert rooms.read_text().splitlines() == [first, second] == journey.ROOMS_STARTED


def test_with_no_rooms_file_named_nothing_is_written(journey, tmp_path, monkeypatch):
    monkeypatch.delenv("JOURNEY_ROOMS_FILE", raising=False)
    monkeypatch.chdir(tmp_path)
    journey.new_room_id()
    assert list(tmp_path.iterdir()) == []


def test_a_sigterm_unwinds_so_the_teardown_in_finally_runs(tmp_path):
    # `timeout` ends the journey with SIGTERM; Python's default is to die without running a `finally`.
    probe = tmp_path / "probe.py"
    probe.write_text(
        "import importlib.util, os, signal, sys\n"
        f"spec = importlib.util.spec_from_file_location('j', {str(REPO / 'deploy/journey.py')!r})\n"
        "j = importlib.util.module_from_spec(spec); spec.loader.exec_module(j)\n"
        "j.J.exit_on_sigterm()\n"
        "try:\n"
        "    os.kill(os.getpid(), signal.SIGTERM)\n"
        "    import time; time.sleep(5)\n"
        "finally:\n"
        "    print('finally ran', flush=True)\n")
    done = subprocess.run([sys.executable, str(probe)], cwd=REPO, capture_output=True, text=True, timeout=60)
    assert "finally ran" in done.stdout and done.returncode == 143, (done.stdout, done.stderr)

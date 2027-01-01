"""`JsonState`: a JSON file read through a cache keyed on stat and written under a lock by an atomic replace."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from core.util import jsonstate
from core.util.jsonstate import JsonState, file_lock
from tests.opens import aged, counting_opens

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def state(tmp_path) -> JsonState:
    return JsonState(lambda: tmp_path / "volume" / "thing.json", indent=2, sort_keys=True, newline=True)


def test_a_missing_file_is_the_default(state):
    assert state.raw() is None
    assert state.view("none") == "none"
    assert state.read({}) == {}
    assert state.delete() is False


def test_a_file_untouched_for_a_while_is_opened_once_however_often_it_is_read(state, monkeypatch):
    state.write({"a": 1})
    aged(monkeypatch)
    with counting_opens() as opened:
        for _ in range(50):
            assert state.read() == {"a": 1}
            assert state.view() == {"a": 1}
    assert opened[str(state.path())] == 1


def test_a_file_just_written_is_read_again_until_it_is_older_than_the_clock_tick(state):
    """The window `RACY_NS` guards: no cached copy of a file this young is trusted."""
    state.write({"a": 1})
    with counting_opens() as opened:
        for _ in range(5):
            state.view()
    assert opened[str(state.path())] == 5


def test_a_rewrite_in_place_of_the_same_size_inside_one_tick_is_still_seen(state):
    """The case a stat key alone misses: same mtime, same size, same inode."""
    state.write({"a": "x"})
    path = state.path()
    stamp = path.stat().st_mtime_ns
    assert state.view() == {"a": "x"}
    for letter in "yzwvu":
        with open(path, "r+b") as handle:             # in place: the inode stays
            handle.write(state.encode({"a": letter}))
        os.utime(path, ns=(stamp, stamp))
        assert path.stat().st_mtime_ns == stamp
        assert state.view() == {"a": letter}


def test_a_replace_of_the_same_size_and_the_same_mtime_by_another_writer_is_seen_by_its_inode(state, monkeypatch):
    state.write({"a": "x"})
    path = state.path()
    aged(monkeypatch)
    assert state.view() == {"a": "x"}
    stamp = path.stat().st_mtime_ns
    other = path.with_name("other")
    other.write_bytes(state.encode({"a": "y"}))
    os.utime(other, ns=(stamp, stamp))
    os.replace(other, path)
    assert state.view() == {"a": "y"}


def test_a_rewrite_in_place_that_puts_the_old_mtime_back_is_still_seen(state, monkeypatch):
    """`cp -p` or `touch -r` over a file cached long ago: same size, inode and mtime; only the kernel's ctime moves."""
    state.write({"send": "ask"})
    path = state.path()
    aged(monkeypatch)
    assert state.view() == {"send": "ask"}
    assert state.view() == {"send": "ask"}                 # trusted now: the file is old
    old = path.stat()
    with open(path, "r+b") as handle:                      # in place: the inode stays
        handle.write(state.encode({"send": "off"}))
    os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
    now = path.stat()
    assert (now.st_mtime_ns, now.st_size, now.st_ino) == (old.st_mtime_ns, old.st_size, old.st_ino)
    assert state.view() == {"send": "off"}


def test_a_second_rewrite_in_one_coarse_tick_that_puts_the_old_mtime_back_is_still_seen(state, monkeypatch):
    """Where the filesystem's clock is coarse, two such rewrites leave the whole stat key alike, so a copy is trusted only once the ctime is old too."""
    class Coarse:
        def __init__(self, seen):
            self._seen = seen

        def __getattr__(self, name):
            return getattr(self._seen, name)

        st_ctime_ns = 1 + time.time_ns()                   # one tick for every stat below

    real = os.stat
    state.write({"send": "ask"})
    path = state.path()
    old = time.time_ns() - 60_000_000_000
    monkeypatch.setattr(jsonstate.os, "stat", lambda *a, **k: Coarse(real(*a, **k)))
    for word in ("yes", "off"):
        with open(path, "r+b") as handle:
            handle.write(path.read_bytes().replace(b"ask", word.encode()).replace(b"yes", word.encode()))
        os.utime(path, ns=(old, old))
        assert state.view() == {"send": word}


def test_a_write_by_this_process_is_never_older_than_the_read_after_it(state):
    for n in range(300):
        state.write({"n": n % 10})                    # always the same size
        assert state.view() == {"n": n % 10}
        assert state.read() == {"n": n % 10}


def test_a_write_in_another_process_is_seen(state, monkeypatch):
    state.write({"a": 1})
    aged(monkeypatch)
    assert state.view() == {"a": 1}
    code = ("import sys; from pathlib import Path; from core.util.jsonstate import JsonState; "
            "JsonState(lambda: Path(sys.argv[1]), indent=2, sort_keys=True, newline=True).write({'a': 2})")
    subprocess.run([sys.executable, "-c", code, str(state.path())], check=True, cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT)})
    assert state.view() == {"a": 2}


def test_view_is_shared_and_read_is_a_copy(state, monkeypatch):
    state.write({"a": [1]})
    aged(monkeypatch)
    assert state.view() is state.view()
    mine = state.read()
    mine["a"].append(2)
    assert state.view() == {"a": [1]}


def test_a_file_that_is_not_json_raises_value_error_and_its_bytes_still_come_back(state):
    state.path().parent.mkdir(parents=True)
    state.path().write_bytes(b"not json")
    with pytest.raises(ValueError):
        state.view()
    with pytest.raises(ValueError):
        state.read()
    assert state.raw() == b"not json"


def test_a_file_that_goes_missing_is_the_default_again(state, monkeypatch):
    state.write({"a": 1})
    aged(monkeypatch)
    assert state.view() == {"a": 1}
    state.path().unlink()
    assert state.view("gone") == "gone"


def test_delete_removes_the_file_and_forgets_it(state, monkeypatch):
    state.write({"a": 1})
    aged(monkeypatch)
    state.view()
    assert state.delete() is True
    assert not state.path().exists()
    assert state.view("none") == "none"


@pytest.mark.parametrize("spelling,expected", [
    (dict(indent=2, sort_keys=True, newline=True), '{\n  "a": 1,\n  "b": 2\n}\n'),
    (dict(indent=2, newline=True), '{\n  "b": 2,\n  "a": 1\n}\n'),
    (dict(compact=True, sort_keys=True), '{"a":1,"b":2}'),
    (dict(compact=True), '{"b":2,"a":1}'),
    (dict(newline=True), '{"b": 2, "a": 1}\n'),
])
def test_a_write_keeps_the_spelling_the_file_had(tmp_path, spelling, expected):
    thing = JsonState(lambda: tmp_path / "t.json", **spelling)
    thing.write({"b": 2, "a": 1})
    assert (tmp_path / "t.json").read_text() == expected


def test_the_lock_file_is_beside_the_file_unless_told_otherwise(tmp_path):
    assert JsonState(lambda: tmp_path / "t.json").lock_path() == tmp_path / "t.lock"
    assert JsonState(lambda: tmp_path / "t.json", lock=lambda: tmp_path / "x.lock").lock_path() == tmp_path / "x.lock"


def test_a_write_inside_the_lock_does_not_wait_on_it(state):
    done = []

    def run() -> None:
        with state.locked():
            state.write({"a": 1})
            with state.locked():
                state.write({"a": 2})
        done.append(True)

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(10)
    assert done == [True]


def test_threads_that_read_modify_write_lose_no_update(state):
    state.write({"n": 0})

    def bump() -> None:
        for _ in range(60):
            with state.locked():
                state.write({"n": state.read()["n"] + 1})

    threads = [threading.Thread(target=bump) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    assert state.read() == {"n": 360}


def test_processes_that_read_modify_write_lose_no_update(state):
    state.write({"n": 0})
    code = ("import sys; from pathlib import Path; from core.util.jsonstate import JsonState; "
            "s = JsonState(lambda: Path(sys.argv[1]), indent=2, sort_keys=True, newline=True)\n"
            "for _ in range(25):\n"
            "    with s.locked():\n"
            "        s.write({'n': s.read()['n'] + 1})\n")
    workers = [subprocess.Popen([sys.executable, "-c", code, str(state.path())], cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT)})
               for _ in range(4)]
    assert [worker.wait(120) for worker in workers] == [0, 0, 0, 0]
    assert state.read() == {"n": 100}


def test_a_lock_file_that_is_a_link_is_refused_when_asked(tmp_path):
    (tmp_path / "real").write_text("")
    (tmp_path / "t.lock").symlink_to(tmp_path / "real")
    with pytest.raises(OSError):
        with file_lock(tmp_path / "t.lock", nofollow=True):
            pass
    with file_lock(tmp_path / "t.lock"):                # the default follows, as the locks always did
        pass


def test_the_cache_is_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(jsonstate, "_MAX_ENTRIES", 3)
    for n in range(10):
        (tmp_path / f"{n}.json").write_text("{}")
        jsonstate.view(tmp_path / f"{n}.json")
    assert len(jsonstate._entries) <= 3

"""A proxy's log, framed into lines and kept (`core/rooms/adapters/follower.py`): the stream is whatever the engine's chunks cut."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from core.rooms.adapters import follower
from core.rooms.adapters.follower import Followers, feed
from core.rooms.domain import crossing
from core.rooms.ports import EngineError
from tests.rooms.conftest import eventually
from tests.rooms.test_crossing_read import CLOSE, DECISION, HEAD, LINES

CLOCK = lambda: 5.0  # noqa: E731


class Log:
    """An `EgressLog` that remembers what it was told, in order."""

    def __init__(self) -> None:
        self.told: list[object] = []
        self.refuse_gap = False

    def crossed(self, room, seen):
        self.told.append(("crossed", room, seen))

    def unreadable(self, room, at_ms):
        self.told.append(("unreadable", room))

    def gap(self, room, at_ms, why):
        if self.refuse_gap:
            raise OSError("disk full")
        self.told.append(("gap", room, why))

    def drained(self, room, at_ms):
        self.told.append(("drained", room))


def kinds(log):
    return [t[0] if t[0] != "crossed" else type(t[2]).__name__ for t in log.told]


def test_a_line_cut_anywhere_across_chunks_is_one_line():
    text = b"\n".join(LINES) + b"\n"
    whole = Log()
    feed("r1", [text], whole, CLOCK)
    for size in (1, 7, 100, 4096):
        cut = Log()
        feed("r1", [text[i:i + size] for i in range(0, len(text), size)], cut, CLOCK)
        assert cut.told == whole.told, size
    assert kinds(whole) == ["Decision", "Close", "Decision", "Decision", "Decision", "Decision", "Decision", "Close"]


def test_the_last_line_with_no_newline_is_read_and_empty_lines_are_nothing():
    log = Log()
    feed("r1", [b"\n\n", DECISION, b"\n\n   \n", CLOSE], log, CLOCK)
    assert kinds(log) == ["Decision", "Close"]


def test_a_line_longer_than_any_the_proxy_writes_is_one_unreadable_and_what_follows_it_is_still_read():
    long = b"x" * (crossing.LINE_MAX + 5)
    for chunks in ([long + b"\n" + DECISION + b"\n"], [long[:70_000], long[70_000:], b"\n", DECISION, b"\n"], [b"y" * 70_000, b"\n" + DECISION + b"\n"]):
        log = Log()
        feed("r1", chunks, log, CLOCK)
        assert kinds(log) == ["gap", "unreadable", "Decision"], [len(c) for c in chunks]


def test_a_long_line_with_no_end_is_counted_when_the_stream_ends():
    log = Log()
    feed("r1", [b"z" * (crossing.LINE_MAX + 1)], log, CLOCK)
    assert kinds(log) == ["gap", "unreadable"]


def test_the_proxys_own_talk_is_dropped_and_what_is_not_json_is_counted():
    log = Log()
    feed("r1", [HEAD[0] + b"\n", b"panic: runtime error\n", HEAD[1] + b"\n"], log, CLOCK)
    assert log.told == [("unreadable", "r1")]


class Streams:
    """What `Followers` is given for one room: a stream the test ends, and the proxy to stop and read."""

    def __init__(self, *, fail: bool = False) -> None:
        self.fail, self.stopped, self.chunks, self.ended, self.breaks = fail, [], [], threading.Event(), threading.Event()

    def open(self):
        if self.fail:
            raise OSError("the engine would not")
        return self.stream()

    def stream(self):
        """Everything written is read before the stream ends, as the engine's is."""
        while True:
            while self.chunks:
                yield self.chunks.pop(0)
            if self.breaks.is_set():
                raise OSError("connection reset")
            if self.ended.wait(0.01):
                break
        yield from self.chunks


@pytest.fixture
def lost():
    return []


@pytest.fixture
def followers(lost):
    log = Log()
    return Followers(log, CLOCK, lost.append, (OSError,), FileNotFoundError), log


def test_a_proxy_whose_log_cannot_be_followed_refuses_the_room(followers):
    watching, log = followers
    with pytest.raises(EngineError, match="not started"):
        watching.follow("r1", Streams(fail=True).open)
    assert log.told == []


def test_a_stream_that_ends_before_the_room_is_up_refuses_the_start_and_writes_the_gap_without_stopping_anything(followers, lost):
    watching, log = followers
    stream = Streams()
    watching.follow("r1", stream.open)
    stream.ended.set()
    watching._live["r1"].join(3)                         # the thread has finished: either order of it and `arm` ends in a refusal or a stop, never neither
    assert ("gap", "r1", "stream_ended") in log.told
    with pytest.raises(EngineError, match="stopped while the room was starting"):
        watching.arm("r1")
    assert lost == [], "the start's own cleanup removes what it made; the follower stops nothing it was not asked to"


def test_a_stream_that_ends_after_the_room_is_up_is_a_gap_and_stops_the_room(followers, lost):
    watching, log = followers
    stream = Streams()
    watching.follow("r1", stream.open)
    watching.arm("r1")
    stream.ended.set()
    assert eventually(lambda: lost == ["r1"])
    assert ("gap", "r1", "stream_ended") in log.told


def test_a_stream_that_breaks_is_a_gap_too_and_so_is_a_row_that_could_not_be_kept(followers, lost):
    watching, log = followers

    broken = Streams()
    watching.follow("r1", broken.open)
    watching.arm("r1")
    broken.breaks.set()
    assert eventually(lambda: lost == ["r1"]) and ("gap", "r1", "stream_broke") in log.told
    log.refuse_gap = True                               # the log that cannot say so is the thing that failed: the room is stopped all the same
    again = Streams()
    log.crossed = lambda room, seen: (_ for _ in ()).throw(OSError("disk full"))        # type: ignore[method-assign]
    watching.follow("r2", again.open)
    watching.arm("r2")
    again.chunks.append(DECISION + b"\n")
    assert eventually(lambda: lost == ["r1", "r2"])


def test_a_stop_that_was_asked_for_is_not_a_loss_and_reads_the_log_to_the_end_first(followers, lost):
    watching, log = followers
    stream = Streams()
    watching.follow("r1", stream.open)
    watching.arm("r1")
    stream.chunks.append(DECISION + b"\n" + CLOSE + b"\n")
    watching.drain("r1", stream.ended.set, lambda: [b"\n".join(HEAD) + b"\n"])         # only the start of the log is looked at again: it begins as it did
    assert kinds(log) == ["Decision", "Close", "drained"] and lost == [] and not any(t[0] == "gap" for t in log.told)


def test_a_followed_proxys_log_that_has_lost_its_start_when_the_follower_is_joined_is_a_gap_whatever_was_read(followers, lost):
    """The follower read what it was given, and the engine had dropped what it had not got to: no line says so, and the first line of the log is how it is told."""
    watching, log = followers
    stream = Streams()
    watching.follow("r1", stream.open)
    watching.arm("r1")
    stream.chunks.append(DECISION + b"\n" + CLOSE + b"\n")
    watching.drain("r1", stream.ended.set, lambda: [b"\n".join([DECISION, CLOSE]) + b"\n"])
    assert kinds(log) == ["Decision", "Close", "gap", "drained"] and ("gap", "r1", "log_rotated") in log.told and lost == []
    log.told.clear()
    again = Streams()
    watching.follow("r2", again.open)
    watching.arm("r2")
    watching.drain("r2", again.ended.set, lambda: [])
    assert ("gap", "r2", "log_rotated") in log.told, "a log with nothing in it, where smokescreen's first line was written at its start, has been rotated away"


def test_the_first_line_is_looked_at_and_the_rest_of_the_stream_is_let_go():
    closed = []

    def stream():
        try:
            yield b"\n".join(HEAD[:2]) + b"\n"
            yield b"never asked for"
        finally:
            closed.append(True)

    assert follower.intact(stream()) is True and closed == [True]
    assert follower.intact(iter([HEAD[0][:20], HEAD[0][20:] + b"\n"])) is True, "a first line that arrives in two chunks"
    assert follower.intact(iter([DECISION + b"\n"])) is False and follower.intact(iter([])) is False
    assert follower.intact(iter([b"x" * (crossing.LINE_MAX + 1)])) is False


def test_a_proxys_begin_check_is_true_for_no_proxy_and_for_no_log_and_false_when_the_engine_cannot_say(followers):
    watching, log = followers
    assert watching.begins(lambda: None) is True
    assert watching.begins(lambda: SimpleNamespace(logs=lambda **kw: iter([HEAD[0] + b"\n"]))) is True
    assert watching.begins(lambda: SimpleNamespace(logs=lambda **kw: iter([DECISION + b"\n"]))) is False

    def cannot():
        raise OSError("the engine did not answer")

    assert watching.begins(cannot) is False
    assert Followers(None, CLOCK, lambda room: None, (OSError,), FileNotFoundError).begins(cannot) is True, "with no log kept there is nothing to be missing from it"


def test_a_proxy_nobody_followed_is_read_whole_and_a_log_that_cannot_be_read_is_a_gap(followers):
    watching, log = followers
    watching.drain("orphan", lambda: None, lambda: [b"\n".join([*HEAD, DECISION, CLOSE]) + b"\n"])
    assert kinds(log) == ["Decision", "Close", "drained"]
    log.told.clear()

    def unreadable() -> bytes:
        raise OSError("no such container")

    watching.drain("orphan2", lambda: None, unreadable)
    assert log.told == [("gap", "orphan2", "log_unread"), ("drained", "orphan2")]


def test_an_orphans_log_of_many_megabytes_is_streamed_and_not_held(followers):
    """The proxy's log is two files of 16 MiB: it is read as the engine streams it, a chunk at a time, and no more of it is held than a line."""
    watching, log = followers
    talk = b'{"level":"info","msg":"a line that is the proxy\'s own talk"}\n'

    def chunks():
        yield HEAD[0] + b"\n"
        for _ in range(400):
            yield talk * 600
        yield DECISION + b"\n"

    watching.drain("orphan", lambda: None, chunks)
    assert log.told == [("crossed", "orphan", crossing.read(DECISION)), ("drained", "orphan")]


def test_a_proxy_that_will_not_stop_is_still_drained_and_removed_by_the_caller(followers):
    watching, log = followers

    def refuses() -> None:
        raise OSError("the engine would not stop it")

    watching.drain("orphan", refuses, lambda: [])
    assert log.told == [("drained", "orphan")]


def test_with_no_log_a_proxy_is_stopped_and_nothing_is_followed_or_read():
    stopped = []
    watching = Followers(None, CLOCK, lambda room: None, (OSError,), FileNotFoundError)
    watching.follow("r1", lambda: pytest.fail("no log, no stream"))
    watching.arm("r1")
    watching.drain("r1", lambda: stopped.append(1), lambda: pytest.fail("no log, no read"))
    assert stopped == [1]


def test_a_log_that_cannot_be_written_never_stops_a_proxy_being_removed(followers, capsys):
    watching, log = followers
    log.drained = lambda room, at_ms: (_ for _ in ()).throw(OSError("disk full"))        # type: ignore[method-assign]
    stopped = []
    watching.drain("r1", lambda: stopped.append(1), lambda: [])
    assert stopped == [1] and "was not kept: disk full" in capsys.readouterr().err


def long_decision(size: int) -> bytes:
    return DECISION.replace(b'"trace_id":""', b'"trace_id":"' + b"<" * size + b'"') + b"\n"


def in_chunks(data: bytes, size: int = 16_384) -> list[bytes]:
    """The pieces the engine's log frames come in."""
    return [data[i:i + size] for i in range(0, len(data), size)]


def test_a_line_longer_than_an_honest_request_makes_is_read_when_it_parses_and_the_room_is_unwitnessed_all_the_same():
    """The engine's follow cannot vouch for a line that spans several rotations of the proxy's 1 MiB log, so a long line is a gap even when its bytes are intact."""
    log = Log()
    feed("r1", in_chunks(long_decision(100_000)), log, CLOCK)
    assert kinds(log) == ["gap", "Decision"] and log.told[0] == ("gap", "r1", "unreadable")
    short = Log()
    feed("r1", in_chunks(DECISION + b"\n"), short, CLOCK)
    assert kinds(short) == ["Decision"], "an honest line is no gap"


def test_a_line_over_the_most_held_for_one_is_a_gap_and_a_count_and_is_not_read():
    log = Log()
    feed("r1", in_chunks(long_decision(crossing.LINE_MAX)), log, CLOCK)
    assert kinds(log) == ["gap", "unreadable"]


def test_a_line_of_the_most_there_is_costs_framing_two_copies_of_itself_and_reading_it_three():
    """A room's long header is a long line, and rooms are not counted, so what one line holds at its peak is bounded by `LINE_MAX`."""
    import tracemalloc

    data = long_decision(crossing.LINE_MAX - len(DECISION) - 1024)
    assert crossing.LINE_MAX - 4096 < len(data) < crossing.LINE_MAX

    def stream():
        for i in range(0, len(data), 16_384):
            yield data[i:i + 16_384]

    tracemalloc.start()
    try:
        for line in follower._lines(stream()):
            assert line is not None
        framed = tracemalloc.get_traced_memory()[1]
        tracemalloc.reset_peak()
        base = tracemalloc.get_traced_memory()[0]
        feed("r1", stream(), Log(), CLOCK)
        fed = tracemalloc.get_traced_memory()[1] - base
    finally:
        tracemalloc.stop()
    assert framed < 2.1 * crossing.LINE_MAX, framed / crossing.LINE_MAX
    assert fed < 3.1 * crossing.LINE_MAX, fed / crossing.LINE_MAX


def test_a_log_the_engine_rotated_the_start_of_is_a_gap_and_a_whole_one_is_not(followers):
    watching, log = followers
    whole = b"\n".join(LINES) + b"\n"
    watching.drain("whole", lambda: None, lambda: [whole])
    assert not any(t[0] == "gap" for t in log.told)
    log.told.clear()
    watching.drain("rotated", lambda: None, lambda: [whole[len(HEAD[0]) + 1:]])
    assert log.told[0] == ("gap", "rotated", "log_rotated") and kinds(log)[-1] == "drained", "what was read of it is kept, and the room says what is missing"
    log.told.clear()
    watching.drain("quiet", lambda: None, lambda: [])
    assert log.told == [("drained", "quiet")], "a proxy that never wrote has lost nothing"


def test_a_proxy_removed_under_the_read_has_nothing_to_read_and_is_not_a_log_that_could_not_be_read(followers):
    watching, log = followers

    def gone() -> bytes:
        raise FileNotFoundError("no such container")

    watching.drain("r1", lambda: None, gone)
    assert log.told == [("drained", "r1")]


def test_a_second_removal_of_a_room_waits_for_the_first_and_a_room_that_is_gone_can_be_removed_again(followers):
    watching, _ = followers
    order, inside = [], threading.Event()

    def first():
        with watching.exclusive("r1"):
            inside.set()
            order.append("first in")
            threading.Event().wait(0.2)
            order.append("first out")

    def second():
        inside.wait(3)
        with watching.exclusive("r1"):
            order.append("second in")

    threads = [threading.Thread(target=first), threading.Thread(target=second)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    assert order == ["first in", "first out", "second in"]
    with watching.exclusive("r1"), watching.exclusive("r2"):
        pass


def test_any_number_of_removals_of_a_room_run_one_at_a_time_and_the_lock_goes_with_the_last(followers):
    """A lock dropped when the first remover left, while the second was inside, let a third make its own and run beside the second."""
    watching, _ = followers
    inside, highest, guard = [0], [0], threading.Lock()
    entered = [threading.Event() for _ in range(3)]
    hold = [threading.Event() for _ in range(3)]

    def remover(n: int):
        with watching.exclusive("r1"):
            with guard:
                inside[0] += 1
                highest[0] = max(highest[0], inside[0])
            entered[n].set()
            hold[n].wait(5)
            with guard:
                inside[0] -= 1

    threads = [threading.Thread(target=remover, args=(n,)) for n in range(3)]
    threads[0].start()
    assert entered[0].wait(5)
    threads[1].start()
    threading.Event().wait(0.1)                         # the second waits on the first's lock
    hold[0].set()                                       # the first leaves, with the second waiting: its lock is not dropped
    assert entered[1].wait(5)
    threads[2].start()
    threading.Event().wait(0.2)
    assert not entered[2].is_set(), "the third waits for the second, which is inside"
    hold[1].set(), hold[2].set()
    for thread in threads:
        thread.join(5)
    assert highest[0] == 1 and entered[2].is_set()
    assert watching._removing == {}, "nobody holds or waits for it any more: the room's lock is gone"
    with watching.exclusive("r1"):
        assert list(watching._removing) == ["r1"]


def test_a_stop_the_engine_refuses_for_a_lost_room_is_said_on_stderr(stderr_so_far):
    stopped = []

    def refuses(room):
        stopped.append(room)
        raise EngineError("the engine would not")

    watching = Followers(Log(), CLOCK, refuses, (OSError,), FileNotFoundError)
    stream = Streams()
    watching.follow("r1", stream.open)
    watching.arm("r1")
    stream.ended.set()
    assert eventually(lambda: stopped == ["r1"])
    assert eventually(lambda: "lost its egress log and could not be stopped: the engine would not" in stderr_so_far(), seconds=10)


def test_a_follower_still_behind_when_the_stops_wait_is_over_is_a_gap(followers, monkeypatch):
    """Lines the follower had not got to by the time the room was removed are read by no one: the room does not read as whole."""
    monkeypatch.setattr(follower, "DRAIN_S", 0.1)
    watching, log = followers
    stuck = threading.Event()

    def stream():
        stuck.wait(5)                                   # a reader that is busy with a flood
        yield DECISION + b"\n"

    watching.follow("r1", stream)
    watching.arm("r1")
    watching.drain("r1", lambda: None, lambda: [b"\n".join(HEAD) + b"\n"])
    stuck.set()
    assert ("gap", "r1", "stream_behind") in log.told and log.told[-1] == ("drained", "r1")

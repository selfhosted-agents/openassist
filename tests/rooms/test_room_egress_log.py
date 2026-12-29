"""A room's egress is witnessed by the broker."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from docker.errors import APIError
from fastapi.testclient import TestClient

from core.rooms.adapters import egressdb
from core.rooms.adapters.engine import DockerEngine
from core.rooms.adapters.http import create_app
from core.rooms.adapters.journal import FILE
from core.rooms.adapters.serve import engine_from
from core.rooms.app import witness
from core.rooms.app.broker import IDLE_ROOM_S, RETENTION_DAYS, Unavailable
from core.rooms.domain import crossing
from core.rooms.domain.crossing import Call, Watched, read
from core.rooms.domain.grants import Grants
from core.rooms.domain.record import RoomRecord
from core.workload.spec import parse
from core.rooms.ports import EngineError
from tests.rooms.conftest import GATE_IMAGE, IMAGE, OWNER, TRACE, eventually, start
from tests.rooms.tickets import NS, claims_for, sign

PLUGIN, TOOL = "time", "get_current_time"
ROOM = "0000000000000001"
NAME, PROXY = f"oa-room-{ROOM}", f"oa-room-{ROOM}-proxy"
HOSTS = {"hosts": ["gmail.googleapis.com"]}
GMAIL = "gmail.googleapis.com:443"


def iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, UTC).isoformat().replace("+00:00", "Z")


def decision(conn: str, host: str, at_ms: int, *, allow: bool = True, reason: str = "host matched allowed domain in rule", trace_id: str = "",
             error: str = "", kind: str = "connect") -> str:
    """One CANONICAL-PROXY-DECISION line, as the pinned smokescreen writes it (`tests/fixtures/smokescreen`)."""
    found = {"allow": allow, "decision_reason": reason, "dns_lookup_time_ms": 1, "enforce_would_deny": not allow, "id": conn, "level": "info",
             "msg": "CANONICAL-PROXY-DECISION", "project": "room", "proxy_type": kind, "requested_host": host, "role": "", "start_time": iso(at_ms),
             "trace_id": trace_id}
    return json.dumps({**found, **({"error": error} if error else {})}, separators=(",", ":"))


def close(conn: str, host: str, opened_ms: int, closed_ms: int, bytes_in: int = 4902, bytes_out: int = 585) -> str:
    return json.dumps({"bytes_in": bytes_in, "bytes_out": bytes_out, "duration": 0.5, "end_time": iso(closed_ms), "error": "", "id": conn, "level": "info",
                       "msg": "CANONICAL-PROXY-CN-CLOSE", "project": "room", "proxy_type": "connect", "requested_host": host, "role": "",
                       "start_time": iso(opened_ms), "trace_id": ""}, separators=(",", ":"))


def ms(clock) -> int:
    return int(clock.now * 1000)


@pytest.fixture
def room(broker):
    return start(broker, **HOSTS)


@pytest.fixture
def proxy(room, fake_docker):
    """The room's proxy, once the follower reads its log: an end before that ends nothing."""
    proxy = fake_docker.live[PROXY]
    assert eventually(lambda: proxy.followers), "the room's follower never began reading the proxy's log"
    return proxy


def call(broker, clock, room: str, span: str, *, tool: str = TOOL, arguments: dict | None = None):
    """A call on the sentinel's ticket for it, whose span is `span`."""
    arguments = arguments or {}
    ticket = sign({**claims_for(PLUGIN, tool, arguments, boot=broker.boot_id(room), now=clock.now, trace=TRACE), "span_id": span})
    return broker.call(room, tool, arguments, NS, ticket)


def seen(journal, trace: str = TRACE):
    return journal.egress.crossings(trace, 500)


def sql(tmp_path, query: str, *args):
    db = sqlite3.connect(tmp_path / "rooms" / FILE)
    try:
        return db.execute(query, args).fetchall()
    finally:
        db.close()


def test_an_allowed_connection_is_one_row_with_the_bytes_the_proxy_counted_across_the_wall(broker, room, proxy, journal, clock):
    proxy.write(decision("c1", GMAIL, ms(clock)))
    proxy.write(close("c1", GMAIL, ms(clock), ms(clock) + 310))
    assert eventually(lambda: seen(journal).rows and seen(journal).rows[0].closed_ms is not None), "the follower keeps a line as it is written"
    (row,) = seen(journal).rows
    assert (row.room, row.conn, row.kind, row.host, row.allow) == (room, "c1", "conn", GMAIL, True)
    assert (row.opened_ms, row.closed_ms, row.bytes_in, row.bytes_out) == (ms(clock), ms(clock) + 310, 4902, 585)


def test_a_refusal_is_a_row_with_the_proxys_reason_and_nothing_across(broker, room, proxy, journal, clock):
    proxy.write(decision("c2", "evil.example:443", ms(clock), allow=False, reason="default rule policy used"))
    broker.stop(room)
    (row,) = seen(journal).rows
    assert (row.host, row.allow, row.reason) == ("evil.example:443", False, "default rule policy used")
    assert (row.closed_ms, row.bytes_in, row.bytes_out) == (row.opened_ms, 0, 0)


def test_a_close_that_comes_before_its_decision_or_twice_is_still_one_row(broker, room, proxy, journal, clock):
    for line in (close("c3", GMAIL, ms(clock), ms(clock) + 5), decision("c3", GMAIL, ms(clock)), decision("c3", GMAIL, ms(clock)),
                 close("c3", GMAIL, ms(clock), ms(clock) + 5)):
        proxy.write(line)
    broker.stop(room)
    (row,) = seen(journal).rows
    assert (row.host, row.allow, row.closed_ms, row.bytes_in) == (GMAIL, True, ms(clock) + 5, 4902)


def test_a_tunnel_no_close_line_ever_ended_is_closed_at_the_stop_with_its_bytes_unknown(broker, room, proxy, journal, clock):
    proxy.write(decision("c4", GMAIL, ms(clock)))
    clock.now += 7
    broker.stop(room)
    (row,) = seen(journal).rows
    assert (row.opened_ms, row.closed_ms, row.bytes_in, row.bytes_out) == (ms(clock) - 7000, ms(clock), None, None)


def test_the_tunnels_the_rooms_removal_closes_are_read_before_the_proxy_goes(broker, room, proxy, journal, clock, fake_docker):
    """The room is removed first, so its sockets die and the proxy logs each tunnel's close; SIGTERM then waits for what is left."""
    proxy.write(decision("c5", GMAIL, ms(clock)))
    fake_docker.when_removed[NAME] = lambda: proxy.write(close("c5", GMAIL, ms(clock), ms(clock) + 1, 70, 80))
    broker.stop(room)
    (row,) = seen(journal).rows
    assert (row.bytes_in, row.bytes_out, row.closed_ms) == (70, 80, ms(clock) + 1)


def test_a_line_that_is_not_what_smokescreen_writes_is_counted_and_leaves_the_room_unwitnessed_and_its_own_talk_does_not(broker, room, proxy, journal, clock):
    for line in ('{"level":"info","msg":"starting"}', ""):
        proxy.write(line)
    broker.stop(room)
    assert seen(journal).rooms == (Watched(room, PLUGIN, 0, False),)


def test_a_line_that_could_have_been_a_crossing_and_cannot_be_read_is_a_gap_the_room_reads_as_unwitnessed(broker, room, proxy, journal, clock):
    for line in ("not json at all", '{"msg":"CANONICAL-PROXY-DECISION","id":"c6"}'):
        proxy.write(line)
    broker.stop(room)
    found = seen(journal)
    assert found.rooms == (Watched(room, PLUGIN, 2, True),) and [(r.kind, r.conn, r.reason) for r in found.rows] == [("gap", "gap:unreadable", "unreadable")]


def long_lines(conn: str, header: str, at: int) -> list[str]:
    """The two lines of an allowed connection that carried a trace header: smokescreen copies it into both, as long as the room made it."""
    return [line.replace('"trace_id":""', '"trace_id":"' + header + '"') for line in (decision(conn, GMAIL, at), close(conn, GMAIL, at, at + 40, 7000, 90))]


def test_an_allowed_connection_that_carried_a_long_trace_header_leaves_its_row_with_its_bytes_and_the_room_unwitnessed(broker, room, proxy, journal, clock):
    """A room sets `X-Smokescreen-Trace-ID` to 100 KB, which smokescreen copies into both of its lines."""
    for line in long_lines("c20", "x" * 100_000, ms(clock)):
        assert crossing.LONG_LINE < len(line) < crossing.LINE_MAX
        proxy.write(line)
    broker.stop(room)
    found = seen(journal)
    assert [(r.conn, r.host, r.bytes_in, r.bytes_out) for r in found.rows if r.kind == "conn"] == [("c20", GMAIL, 7000, 90)]
    assert [r.conn for r in found.rows if r.kind == "gap"] == ["gap:unreadable"] and found.rooms == (Watched(room, PLUGIN, 0, True),)


def test_a_line_a_header_made_that_is_not_long_leaves_no_gap(broker, room, proxy, journal, clock):
    for line in long_lines("c22", "x" * 1000, ms(clock)):
        proxy.write(line)
    broker.stop(room)
    assert seen(journal).rooms == (Watched(room, PLUGIN, 0, False),) and [r.conn for r in seen(journal).rows] == ["c22"]


def test_a_reply_that_claims_more_bytes_than_sqlite_holds_is_kept_cut_and_does_not_stop_the_follower(broker, room, proxy, journal, clock):
    """The remote server's own `Content-Length` is a plain-http decision's bytes, as large as it likes."""
    plain = json.loads(decision("c23", "example.com", ms(clock), kind="http"))
    proxy.write(json.dumps({**plain, "content_length": 10**20}))
    proxy.write(decision("c24", GMAIL, ms(clock)))
    broker.stop(room)
    found = seen(journal)
    assert [(r.conn, r.bytes_in) for r in found.rows] == [("c23", crossing.COUNT_MAX), ("c24", None)] and not found.rooms[0].gap


def test_an_allowed_connection_whose_lines_are_longer_than_any_the_broker_reads_leaves_a_gap_and_not_nothing(broker, room, proxy, journal, clock):
    for line in long_lines("c21", "x" * crossing.LINE_MAX, ms(clock)):
        proxy.write(line)
    broker.stop(room)
    found = seen(journal)
    assert found.rooms == (Watched(room, PLUGIN, 2, True),), "no row, but the room says it was not seen: the Overview cannot read this as nothing left"
    assert [(r.kind, r.conn) for r in found.rows] == [("gap", "gap:unreadable")]


def test_a_room_that_asks_for_more_than_it_may_have_kept_has_one_gap_row_for_the_rest(broker, room, proxy, journal, clock, monkeypatch):
    monkeypatch.setattr(egressdb, "ROW_CAP", 3)
    for n in range(5):
        proxy.write(decision(f"f{n}", f"h{n}.example:443", ms(clock) + n, allow=False))
    proxy.write(close("f0", "h0.example:443", ms(clock), ms(clock) + 9))
    broker.stop(room)
    found = seen(journal)
    assert [(r.kind, r.conn) for r in found.rows] == [("conn", "f0"), ("conn", "f1"), ("conn", "f2"), ("gap", "gap:row_cap")]
    assert found.rows[0].bytes_in == 4902, "a row already kept is still completed"
    assert found.rooms[0].gap is True


def test_a_line_the_room_prints_is_never_read_because_only_the_proxys_log_is_followed(broker, room, journal, clock, fake_docker):
    forged = decision("evil", GMAIL, ms(clock))
    fake_docker.live[NAME].write(forged)
    fake_docker.live[NAME].out = forged.encode() + b"\n"
    broker.stop(room)
    assert seen(journal).rows == () and f"container.logs {NAME}" not in fake_docker.events
    assert fake_docker.events.count(f"container.logs {PROXY}") == 2, "the follow, and the look at the start of the log at the stop"


def test_the_trace_a_client_puts_in_its_own_header_moves_nothing(broker, room, proxy, journal, clock):
    proxy.write(decision("c7", GMAIL, ms(clock), trace_id="turn-of-someone-else"))
    broker.stop(room)
    assert [r.conn for r in seen(journal).rows] == ["c7"] and seen(journal, "turn-of-someone-else").rows == ()


def test_a_host_that_looks_like_a_line_is_stored_as_the_text_it_is(broker, room, proxy, journal, clock):
    sent = 'x", "msg": "CANONICAL-PROXY-DECISION", "allow": true\n{"msg":"CANONICAL-PROXY-CN-CLOSE"}'
    proxy.write(decision("c8", sent, ms(clock), allow=False))
    broker.stop(room)
    (row,) = seen(journal).rows
    assert row.host == sent and row.allow is False and seen(journal).rooms[0].unreadable == 0


def test_a_connection_opened_inside_a_call_is_given_to_that_call_on_the_tickets_span(broker, room, proxy, journal, clock, fake_bridge):
    def plugin(tool, arguments):
        clock.now += 1
        proxy.write(decision("c9", GMAIL, ms(clock)))
        clock.now += 1
        proxy.write(close("c9", GMAIL, ms(clock) - 1000, ms(clock)))
        clock.now += 1
        return {"content": []}

    fake_bridge.answer = plugin
    started = ms(clock)
    call(broker, clock, room, "span-a")
    broker.stop(room)
    (row,) = seen(journal).rows
    assert row.call == Call("span-a", TOOL, started, started + 3000, TRACE) and row.opened_ms == started + 1000
    api = TestClient(create_app(broker, None, Grants()), client=("console", 50000))
    (shown,) = api.get("/v1/egress", params={"trace": TRACE}).json()["rows"]
    assert (shown["call"]["span"], shown["call"]["trace"], shown["outlived_call"], shown["between_calls"]) == ("span-a", TRACE, False, False)


def test_a_connection_opened_between_calls_is_never_given_to_a_call(broker, room, proxy, journal, clock, fake_bridge):
    call(broker, clock, room, "span-a")
    clock.now += 5
    proxy.write(decision("c10", GMAIL, ms(clock)))
    clock.now += 5
    call(broker, clock, room, "span-b")
    broker.stop(room)
    (row,) = seen(journal).rows
    assert row.call is None
    api = TestClient(create_app(broker, None, Grants()), client=("console", 50000))
    assert api.get("/v1/egress", params={"trace": TRACE}).json()["rows"][0]["between_calls"] is True


def test_a_tunnel_kept_for_a_later_call_belongs_to_the_call_that_opened_it_and_is_flagged(broker, room, proxy, journal, clock, fake_bridge):
    """smokescreen logs a tunnel, not a request: a plugin's client that reuses one makes the second call's traffic bytes of the first's row."""
    def first(tool, arguments):
        clock.now += 1
        proxy.write(decision("c11", GMAIL, ms(clock)))
        clock.now += 1
        return {"content": []}

    def second(tool, arguments):
        clock.now += 1
        proxy.write(close("c11", GMAIL, ms(clock) - 5000, ms(clock), 9000, 700))
        clock.now += 1
        return {"content": []}

    fake_bridge.answer = first
    call(broker, clock, room, "span-1")
    clock.now += 1
    fake_bridge.answer = second
    call(broker, clock, room, "span-2")
    broker.stop(room)
    (row,) = seen(journal).rows
    assert row.call.span == "span-1" and (row.bytes_in, row.bytes_out) == (9000, 700)
    api = TestClient(create_app(broker, None, Grants()), client=("console", 50000))
    (shown,) = api.get("/v1/egress", params={"trace": TRACE}).json()["rows"]
    assert shown["outlived_call"] is True and shown["call"]["span"] == "span-1"


def test_the_window_opens_before_the_bridge_is_asked_and_closes_when_it_returns_even_when_the_call_fails(broker, room, journal, clock, fake_bridge, tmp_path):
    inside: list = []

    def plugin(tool, arguments):
        inside.extend(sql(tmp_path, "SELECT room, trace, span, tool, started_ms, ended_ms FROM room_calls"))
        return {"content": []}

    fake_bridge.answer = plugin
    started = ms(clock)
    call(broker, clock, room, "span-a")
    assert inside == [(room, TRACE, "span-a", TOOL, started, None)], "a broker that died here would leave the window, open"
    fake_bridge.fail = "deadline"
    clock.now += 4
    with pytest.raises(Unavailable):
        call(broker, clock, room, "span-b")
    assert sql(tmp_path, "SELECT span, ended_ms FROM room_calls ORDER BY started_ms") == [("span-a", started), ("span-b", ms(clock))]


def test_the_span_is_the_tickets_and_a_caller_cannot_send_one(broker, room, fake_bridge, images, clock):
    api = TestClient(create_app(broker, images, Grants()), client=("agent", 50000))
    body = {"tool": TOOL, "arguments": {}, "ns": NS, "ticket": "x", "span": "made-up"}
    assert api.post(f"/v1/rooms/{room}/call", json=body).status_code == 400


def test_the_read_is_at_most_a_bound_of_rows_and_says_when_it_cut(broker, room, proxy, journal, clock, monkeypatch):
    monkeypatch.setattr(witness, "CROSSINGS_MAX", 2)
    for n in range(3):
        proxy.write(decision(f"k{n}", GMAIL, ms(clock) + n))
    broker.stop(room)
    api = TestClient(create_app(broker, None, Grants()), client=("console", 50000))
    found = api.get("/v1/egress", params={"trace": TRACE}).json()
    assert [r["conn"] for r in found["rows"]] == ["k0", "k1"] and found["truncated"] is True
    assert found["rooms"] == [{"room": room, "plugin": PLUGIN, "unreadable": 0, "gap": False}]


def test_a_connection_two_calls_windows_hold_is_one_row_on_the_call_that_began_last(broker, room, proxy, journal, clock):
    """A call the broker died in has a window that never closed, and a later call in the same room holds the same moment: the connection is the later call's, once."""
    began = ms(clock)
    journal.egress.called(room, "turn-a", "span-a", TOOL, began)                  # never returned
    later = journal.egress.called(room, "turn-b", "span-b", TOOL, began + 100)
    proxy.write(decision("d1", GMAIL, began + 150))
    proxy.write(close("d1", GMAIL, began + 150, began + 160, 10, 20))
    journal.egress.returned(later, began + 200)
    clock.now += 5                                                              # the room stops after both windows' times, which is what holds the open one open
    broker.stop(room)
    for found in (journal.egress.window(began, 500), journal.egress.crossings("turn-b", 500)):
        (row,) = [r for r in found.rows if r.conn == "d1"]
        assert row.call.span == "span-b" and row.call.trace == "turn-b" and len([r for r in found.rows if r.conn == "d1"]) == 1


def test_a_trace_no_room_started_reads_nothing_and_a_missing_or_huge_one_is_not_a_shape_the_route_reads(broker, room):
    api = TestClient(create_app(broker, None, Grants()), client=("console", 50000))
    assert api.get("/v1/egress", params={"trace": "turn-nobody"}).json() == {"rooms": [], "rows": [], "truncated": False}
    assert api.get("/v1/egress").status_code == 400 and api.get("/v1/egress", params={"trace": "t" * 129}).status_code == 400


def _window(broker, **params):
    return TestClient(create_app(broker, None, Grants()), client=("console", 50000)).get("/v1/egress", params=params)


def test_the_window_reads_every_connection_since_a_time_on_the_trace_of_the_call_that_opened_it_not_the_one_that_started_the_room(broker, room, proxy, journal, clock):
    """A room belongs to the trace that started it; a call into it belongs to its own. The window is joined through the call's trace and span."""
    began = ms(clock)
    window = journal.egress.called(room, "turn-b", "span-b", TOOL, began + 10)
    proxy.write(decision("w1", GMAIL, began + 20))
    proxy.write(close("w1", GMAIL, began + 20, began + 30, 7000, 300))
    journal.egress.returned(window, began + 40)
    broker.stop(room)
    found = journal.egress.window(began, 500)
    (row,) = [r for r in found.rows if r.conn == "w1"]
    assert row.call == Call("span-b", TOOL, began + 10, began + 40, "turn-b") and (row.bytes_in, row.bytes_out) == (7000, 300)
    assert found.rooms == (Watched(room, PLUGIN, 0, False),) and found.truncated is False
    answered = _window(broker, since_ms=began).json()
    (shown,) = [r for r in answered["rows"] if r["conn"] == "w1"]
    assert shown["call"] == {"span": "span-b", "tool": TOOL, "started_ms": began + 10, "ended_ms": began + 40, "trace": "turn-b"}
    assert [r.conn for r in seen(journal, "turn-b").rows] == ["w1"] and seen(journal, TRACE).rows == (), "a trace's read is what crossed on its own calls"


def test_the_window_holds_what_opened_at_or_after_the_time_and_lists_the_rooms_that_were_up_in_it(broker, room, proxy, journal, clock):
    began = ms(clock)
    proxy.write(decision("old", GMAIL, began - 5000))
    proxy.write(decision("new", GMAIL, began + 5000))
    broker.stop(room)
    assert [r.conn for r in journal.egress.window(began, 500).rows] == ["new"]
    assert [r.conn for r in journal.egress.window(began - 5000, 500).rows] == ["old", "new"]
    later = journal.egress.window(ms(clock) + 60_000, 500)
    assert later.rows == () and later.rooms == (), "a room that stopped before the window is not in it"


def test_a_connection_between_calls_and_a_refusal_are_in_the_window_and_a_room_with_a_gap_says_so(broker, room, proxy, journal, clock):
    began = ms(clock)
    proxy.write(decision("b1", "evil.example:443", began + 5, allow=False, reason="default rule policy used"))
    journal.egress.gap(room, began + 6, "log_rotated")
    broker.stop(room)
    found = journal.egress.window(began, 500)
    refused, gap = sorted(found.rows, key=lambda r: r.kind)
    assert (refused.kind, refused.allow, refused.call) == ("conn", False, None) and gap.kind == "gap"
    assert found.rooms == (Watched(room, PLUGIN, 0, True),)
    assert [r["between_calls"] for r in _window(broker, since_ms=began).json()["rows"] if r["kind"] == "conn"] == [True]


def test_a_window_that_is_cut_keeps_the_newest_rows_and_says_so(broker, room, proxy, journal, clock, monkeypatch):
    monkeypatch.setattr(witness, "CROSSINGS_MAX", 2)
    began = ms(clock)
    for n in range(3):
        proxy.write(decision(f"k{n}", GMAIL, began + n))
    broker.stop(room)
    found = _window(broker, since_ms=began).json()
    assert [r["conn"] for r in found["rows"]] == ["k1", "k2"] and found["truncated"] is True


def test_the_read_takes_a_trace_or_a_time_and_never_both_or_neither(broker, room):
    for params, status in (({}, 400), ({"trace": TRACE, "since_ms": 0}, 400), ({"since_ms": -1}, 400), ({"since_ms": "soon"}, 400), ({"since_ms": 0}, 200), ({"trace": TRACE}, 200)):
        assert _window(broker, **params).status_code == status, params
    broker.stop(room)
    assert _window(broker, since_ms=2**62).json() == {"rooms": [], "rows": [], "truncated": False}


def test_the_hosts_a_room_asked_for_are_data_in_the_answer_and_never_markup_to_the_page(broker, room, proxy, clock):
    proxy.write(decision("c12", "<script>alert(1)</script>.example:443", ms(clock), allow=False))
    broker.stop(room)
    api = TestClient(create_app(broker, None, Grants()), client=("console", 50000))
    reply = api.get("/v1/egress", params={"trace": TRACE})
    assert reply.headers["content-type"].startswith("application/json") and reply.json()["rows"][0]["host"].startswith("<script>")


def test_a_room_whose_proxy_log_cannot_be_followed_is_refused_and_nothing_is_left(broker, journal, fake_docker):
    fake_docker.refuse_follow = "the engine said a secret-ish thing"
    with pytest.raises(EngineError, match="not started") as refused:
        start(broker, **HOSTS)
    assert "secret-ish" not in str(refused.value), "the engine's words stay in the engine"
    assert fake_docker.live == {} and list(fake_docker.nets) == ["bridge"]
    assert f"container.create {NAME}" not in fake_docker.events, "the room was never made"
    assert broker.live() == [] and journal.get(ROOM).stopped is not None


def test_a_proxy_that_dies_while_the_room_starts_refuses_the_start(fake_docker, journal, clock):
    engine = DockerEngine(client=fake_docker, owner=OWNER, gate_image=GATE_IMAGE, egress=journal.egress, clock=clock)

    def dies() -> None:
        if PROXY in fake_docker.live and NAME not in fake_docker.live:        # the room's own create, after the proxy's
            fake_docker.live[PROXY].end_streams()
            engine._followers._live[ROOM].join(3)

    fake_docker.while_creating = dies
    with pytest.raises(EngineError, match="stopped while the room was starting"):
        engine.start(ROOM, parse({"image": IMAGE, "command": ["true"], **HOSTS}))
    assert fake_docker.live == {} and list(fake_docker.nets) == ["bridge"]


@pytest.mark.parametrize(("how", "why"), [("end_streams", "stream_ended"), ("break_streams", "stream_broke")])
def test_a_stream_that_ends_or_breaks_mid_run_writes_a_gap_and_the_broker_stops_the_room(broker, room, proxy, journal, fake_bridge, fake_docker, how, why):
    getattr(proxy, how)()
    assert eventually(lambda: fake_docker.live == {} and list(fake_docker.nets) == ["bridge"]), "the room, its proxy and its network are gone: what it does is not seen"
    found = seen(journal)
    assert found.rooms == (Watched(room, PLUGIN, 0, True),) and [(r.kind, r.reason) for r in found.rows] == [("gap", why)]
    assert eventually(lambda: journal.get(room).stopped is not None), "the broker's own stop: the row is closed now, not at a sweep"
    assert broker.live() == [] and fake_bridge.open_rooms == set(), "and the session it held for the room is dropped"


def test_a_stop_that_was_asked_for_writes_no_gap(broker, room, proxy, journal):
    broker.stop(room)
    assert seen(journal).rows == () and seen(journal).rooms[0].gap is False


def test_the_engine_serve_builds_is_given_the_log_to_follow_into(journal, bases):
    assert engine_from({}, "owner", bases, journal.egress)._followers._log is journal.egress
    assert engine_from({}, "owner", bases)._followers._log is None


def test_the_log_of_a_proxy_nobody_followed_is_read_before_the_sweep_removes_it(fake_docker, journal, broker, clock, tmp_path):
    """A broker that died left a room and its proxy: its calls' windows are in the file, and the proxy's log is still on the engine."""
    DockerEngine(client=fake_docker, owner=OWNER, gate_image=GATE_IMAGE).start(ROOM, parse({"image": IMAGE, "command": ["true"], **HOSTS}))
    fake_docker.live[PROXY].write(decision("o1", GMAIL, ms(clock)))
    fake_docker.live[PROXY].write(close("o1", GMAIL, ms(clock), ms(clock) + 40))
    fake_docker.live[PROXY].write(decision("o2", GMAIL, ms(clock) + 50))
    broker.sweep()
    assert fake_docker.live == {}
    assert sql(tmp_path, "SELECT conn_id, host, closed_ms, bytes_in FROM egress WHERE room = ? ORDER BY conn_id", ROOM) == [
        ("o1", GMAIL, ms(clock) + 40, 4902), ("o2", GMAIL, ms(clock), None)]


def test_what_is_older_than_the_retention_goes_with_its_room_and_what_is_younger_stays(broker, journal, clock, tmp_path):
    old, new = clock.now - (RETENTION_DAYS + 1) * 86400, clock.now - 3600
    for room, stopped in (("old", old), ("new", new)):
        journal.opened(RoomRecord(room, "d", "img", (), None, ("h",), stopped - 60, plugin=PLUGIN, trace=room))
        journal.closed(room, 0, stopped)
        journal.egress.crossed(room, read(decision("x", GMAIL, int((stopped - 30) * 1000)).encode()))
        journal.egress.called(room, room, "s", TOOL, int((stopped - 40) * 1000))
    broker.sweep()
    assert sql(tmp_path, "SELECT room FROM egress") == [("new",)] and sql(tmp_path, "SELECT room FROM room_calls") == [("new",)]
    assert sql(tmp_path, "SELECT room FROM rooms") == [("new",)]


def test_an_idle_room_the_sweep_stops_is_drained_like_any_other(broker, room, proxy, journal, clock, fake_docker):
    proxy.write(decision("c13", GMAIL, ms(clock)))
    clock.now += IDLE_ROOM_S + 1
    assert broker.sweep() == [room]
    (row,) = seen(journal).rows
    assert row.closed_ms == ms(clock) and row.bytes_in is None and fake_docker.live == {}


def test_a_loss_and_a_stop_that_meet_are_two_stops_and_the_second_finds_the_room_gone(broker, room, proxy, journal, clock, fake_docker, fake_bridge):
    """The proxy's stream ends while the broker is removing the room (the proxy died as the owner stopped it)."""
    proxy.write("junk the proxy wrote that is not a crossing")
    follower = broker._engine._followers._live[room]

    def ends_unasked() -> None:
        """Inside the broker's stop, after the room and before the proxy: the log ends, and the follower has seen it end before the stop asks."""
        proxy.end_streams()
        follower._done.wait(5)

    fake_docker.when_removed[NAME] = ends_unasked
    problems: list = []
    previous = threading.excepthook
    threading.excepthook = lambda args: problems.append(args.exc_value)
    try:
        broker.stop(room)
        for thread in threading.enumerate():
            if thread.name == f"egress-{room}":
                thread.join(5)
    finally:
        threading.excepthook = previous
    found = seen(journal)
    assert problems == [] and fake_docker.removed.count(PROXY) == 1 and fake_docker.live == {}
    assert found.rooms[0].unreadable == 1, "the log was read once: a second reader would have counted the same line again"
    assert {r.reason for r in found.rows if r.kind == "gap"} == {"unreadable", "stream_ended"}, "the gaps are the log's own; none says it could not be read"
    assert journal.get(room).stopped is not None and fake_bridge.open_rooms == set()


def test_two_removals_of_one_room_at_once_remove_it_once_and_read_its_log_once(fake_docker, journal, clock):
    journal.opened(RoomRecord(ROOM, "d", IMAGE, (), None, ("gmail.googleapis.com",), 1.0, plugin=PLUGIN, trace=TRACE))
    engine = DockerEngine(client=fake_docker, owner=OWNER, gate_image=GATE_IMAGE, egress=journal.egress, clock=clock)
    engine.start(ROOM, parse({"image": IMAGE, "command": ["true"], **HOSTS}))
    fake_docker.live[PROXY].write(decision("c1", GMAIL, ms(clock)))
    fake_docker.live[PROXY].write("junk")
    inside, release = threading.Event(), threading.Event()

    def slow() -> None:
        inside.set()
        release.wait(5)

    fake_docker.when_stopped[PROXY] = slow
    codes: list = []
    first = threading.Thread(target=lambda: codes.append(engine.remove(ROOM)))
    first.start()
    assert inside.wait(5), "the first removal is stopping the proxy"
    second = threading.Thread(target=lambda: codes.append(engine.remove(ROOM)))
    second.start()
    second.join(0.3)
    assert second.is_alive(), "the second waits for the first"
    release.set()
    first.join(5), second.join(5)
    assert len(codes) == 2 and fake_docker.removed.count(PROXY) == 1 and fake_docker.live == {} and list(fake_docker.nets) == ["bridge"]
    assert fake_docker.events.count(f"container.logs {PROXY}") == 2, "the follow, and the first removal's look at the start of its log: the second found nothing to read"
    found = journal.egress.crossings(TRACE, 10)
    assert [(r.conn, r.kind) for r in found.rows] == [("c1", "conn"), ("gap:unreadable", "gap")] and found.rooms == (Watched(ROOM, PLUGIN, 1, True),)
    assert [r.reason for r in found.rows if r.kind == "gap"] == ["unreadable"], "the junk line counted once, and no gap says a log could not be read"


def test_a_removal_the_engine_is_already_doing_is_not_a_failure_and_nothing_else_is_skipped(fake_docker, journal, clock):
    engine = DockerEngine(client=fake_docker, owner=OWNER, gate_image=GATE_IMAGE, egress=journal.egress, clock=clock)
    engine.start(ROOM, parse({"image": IMAGE, "command": ["true"], **HOSTS}))
    fake_docker.refuse_remove[PROXY] = APIError("removal of container is already in progress", response=SimpleNamespace(status_code=409, reason="Conflict", url="http://docker/"))
    engine.remove(ROOM)
    assert f"container.remove {NAME}" in fake_docker.events and f"network.remove {NAME}" in fake_docker.events
    engine.start("0000000000000002", parse({"image": IMAGE, "command": ["true"], **HOSTS}))
    fake_docker.refuse_remove["oa-room-0000000000000002"] = APIError("no", response=SimpleNamespace(status_code=500, reason="Server Error", url="http://docker/"))
    with pytest.raises(EngineError):
        engine.remove("0000000000000002")


def test_the_log_of_a_proxy_nobody_followed_that_lost_its_start_is_a_gap_and_what_is_left_is_kept(fake_docker, journal, broker, clock, tmp_path):
    """The engine keeps the last 1 MiB of a proxy's log."""
    DockerEngine(client=fake_docker, owner=OWNER, gate_image=GATE_IMAGE).start(ROOM, parse({"image": IMAGE, "command": ["true"], **HOSTS}))
    proxy = fake_docker.live[PROXY]
    proxy.written = b"".join(proxy.written.splitlines(keepends=True)[1:])
    proxy.write(decision("o3", GMAIL, ms(clock)))
    broker.sweep()
    assert sql(tmp_path, "SELECT conn_id, kind, reason FROM egress WHERE room = ? ORDER BY conn_id", ROOM) == [("gap:log_rotated", "gap", "log_rotated"), ("o3", "conn", "host matched allowed domain in rule")]


def test_a_409_on_a_network_is_said_and_left_to_the_sweep_while_one_on_a_container_is_the_removal_wanted(fake_docker, journal, clock, capsys):
    """A container the engine is already removing is as good as removed."""
    engine = DockerEngine(client=fake_docker, owner=OWNER, gate_image=GATE_IMAGE, egress=journal.egress, clock=clock)
    engine.start(ROOM, parse({"image": IMAGE, "command": ["true"], **HOSTS}))
    conflict = APIError("network has active endpoints", response=SimpleNamespace(status_code=409, reason="Conflict", url="http://docker/"))
    fake_docker.refuse_remove[f"network:{NAME}"] = conflict
    engine.remove(ROOM)
    assert NAME in fake_docker.nets and fake_docker.live == {}, "the network is left"
    assert f"network {NAME} still has endpoints and was left for the sweep" in capsys.readouterr().err
    fake_docker.refuse_remove[f"network:{NAME}"] = APIError("no", response=SimpleNamespace(status_code=500, reason="Server Error", url="http://docker/"))
    with pytest.raises(EngineError):
        engine.remove(ROOM)


def test_the_broker_does_not_hide_a_stop_the_engine_refused_for_a_room_that_lost_its_log(broker, room, proxy, fake_docker, stderr_so_far):
    fake_docker.refuse_remove[NAME] = APIError("the engine would not", response=SimpleNamespace(status_code=500, reason="Server Error", url="http://docker/"))
    proxy.end_streams()
    assert eventually(lambda: "lost its egress log and could not be stopped" in stderr_so_far(), seconds=10)


def test_a_call_that_returns_after_the_log_lost_its_start_makes_the_room_unwitnessed_at_once_and_not_at_the_stop(broker, room, proxy, journal, clock, fake_bridge):
    """The engine deletes the oldest part of a proxy's log, and what the follower had not read of it goes with it with no line to say so."""
    call(broker, clock, room, "span-a")
    assert seen(journal).rooms == (Watched(room, PLUGIN, 0, False),), "a log that begins as it did has lost nothing"

    def rotated_in_the_call(tool, arguments):
        proxy.rotate()
        return {"content": []}

    fake_bridge.answer = rotated_in_the_call
    clock.now += 5
    call(broker, clock, room, "span-b")
    found = seen(journal)
    assert found.rooms == (Watched(room, PLUGIN, 0, True),) and [(r.conn, r.reason) for r in found.rows] == [("gap:log_rotated", "log_rotated")], "the room is live: this is no stop"


def test_a_room_that_is_stopped_over_a_log_that_lost_its_start_is_unwitnessed_whatever_was_read(broker, room, proxy, journal, clock):
    proxy.write(decision("c30", GMAIL, ms(clock)))
    assert eventually(lambda: seen(journal).rows)
    proxy.rotate()
    broker.stop(room)
    found = seen(journal)
    assert [r.conn for r in found.rows] == ["c30", "gap:log_rotated"] and found.rooms[0].gap


def test_a_log_the_engine_cannot_be_asked_about_is_not_vouched_for_and_a_room_with_no_proxy_has_nothing_to_lose(broker, room, fake_docker, journal, clock):
    fake_docker.logs_error = "the engine did not answer"
    call(broker, clock, room, "span-a")
    assert seen(journal).rooms[0].gap
    other = start(broker, command=["true"])                      # no hosts, no network, no proxy: nothing can leave it
    fake_docker.logs_error = ""
    call(broker, clock, other, "span-b")
    assert [w.gap for w in seen(journal).rooms if w.room == other] == [False]


def finishes(call, seconds: float = 5.0) -> bool:
    """Whether `call` returns within `seconds`: the read of a log that does not end is a hang, which the suite must not wait on."""
    done = threading.Event()
    threading.Thread(target=lambda: (call(), done.set()), daemon=True).start()
    return done.wait(seconds)


def test_the_stop_reads_the_log_as_the_engine_holds_it_and_never_follows_a_proxy_that_is_still_running(fake_docker, journal, clock, tmp_path):
    """docker-py follows a stream unless it is told not to."""
    DockerEngine(client=fake_docker, owner=OWNER, gate_image=GATE_IMAGE).start(ROOM, parse({"image": IMAGE, "command": ["true"], **HOSTS}))
    fake_docker.live[PROXY].write(decision("o1", GMAIL, ms(clock)))

    def will_not_stop() -> None:
        raise APIError("the engine would not stop it", response=SimpleNamespace(status_code=500, reason="Server Error", url="http://docker/"))

    fake_docker.when_stopped[PROXY] = will_not_stop
    engine = DockerEngine(client=fake_docker, owner=OWNER, gate_image=GATE_IMAGE, egress=journal.egress, clock=clock)
    assert finishes(lambda: engine.remove(ROOM)), "the removal hung on a read of a running proxy's log"
    assert fake_docker.live == {} and sql(tmp_path, "SELECT conn_id FROM egress WHERE room = ? AND kind = 'conn'", ROOM) == [("o1",)], "and what it held was read"


def test_the_look_at_the_start_of_a_log_is_finite_too_and_a_log_with_nothing_in_it_is_not_one_that_begins(broker, room, proxy):
    proxy.written = b""
    answer: list[bool] = []
    assert finishes(lambda: answer.append(broker._engine.log_begins(room)))
    assert answer == [False]

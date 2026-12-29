"""A room's smokescreen lines, read (`core/rooms/domain/crossing.py`)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from core.rooms.domain import crossing
from core.rooms.domain.crossing import Call, Close, Decision, Skipped, outlived, read

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "tests" / "fixtures" / "smokescreen" / "v1.0.1.stderr.jsonl"
LINES = FIXTURE.read_bytes().splitlines()
#: Named, so a bump that adds a line of talk moves no test: the first allowed tunnel's decision and its close, and the talk before them.
DECISION = next(line for line in LINES if b"CANONICAL-PROXY-DECISION" in line)
CLOSE = next(line for line in LINES if b"CANONICAL-PROXY-CN-CLOSE" in line)
HEAD = LINES[:LINES.index(DECISION)]


def test_the_fixture_is_of_the_binary_the_image_pins():
    """A smokescreen bump (`deploy/smokescreen.Dockerfile`, `config/vendors.json`) recaptures the fixture under its new tag, or this stays red."""
    (tag,) = re.findall(r"github\.com/stripe/smokescreen@(v\d+\.\d+\.\d+)\s", (REPO / "deploy" / "smokescreen.Dockerfile").read_text(encoding="utf-8"))
    assert FIXTURE.name.startswith(f"{tag}."), f"recapture the fixture from smokescreen {tag}: the lines the broker reads are that version's"


def lines_of(conn: str) -> list[Decision | Close]:
    return [seen for line in LINES if conn in line.decode() and isinstance(seen := read(line), Decision | Close)]


def crossings_to(host: str) -> list[Decision | Close]:
    return [seen for line in LINES if isinstance(seen := read(line), Decision | Close) and seen.host == host]


def test_an_allowed_tunnel_is_a_decision_that_is_open_and_a_close_that_has_its_bytes():
    first = crossings_to("example.com:443")[0]
    decision, close = lines_of(first.conn)
    assert (decision.host, decision.allow, decision.reason, decision.error) == ("example.com:443", True, "host matched allowed domain in rule", "")
    assert (decision.closed_ms, decision.bytes_in, decision.bytes_out) == (None, None, None), "a tunnel is open until its close line"
    assert (close.conn, close.host, close.opened_ms, close.bytes_in, close.bytes_out, close.error) == (decision.conn, "example.com:443", decision.opened_ms,
                                                                                                      4902, 585, "")
    assert close.closed_ms > close.opened_ms and close.closed_ms % 1000 == 932, "the image writes nanoseconds (`...28.932794884Z`), and they are read"


def test_a_host_off_the_list_is_a_refusal_with_nothing_across():
    (decision,) = crossings_to("blocked.invalid.org:443")
    assert (decision.allow, decision.reason) == (False, "default rule policy used")
    assert (decision.closed_ms, decision.bytes_in, decision.bytes_out) == (decision.opened_ms, 0, 0), "a refusal has no close line and no bytes"


def test_a_listed_name_that_resolves_to_a_private_address_is_a_refusal_with_the_proxys_reason():
    (decision,) = crossings_to("localhost:443")
    assert not decision.allow and "denied by rule 'Deny: Self Connection'" in decision.reason and decision.closed_ms == decision.opened_ms


def test_a_dns_failure_is_allowed_by_the_list_but_nothing_crossed():
    (decision,) = crossings_to("no-such-host-zz9.example.com:443")
    assert decision.allow and "no such host" in decision.error
    assert (decision.closed_ms, decision.bytes_in, decision.bytes_out) == (decision.opened_ms, 0, 0), "the proxy never opened a tunnel, so it logs no close"


def test_plain_http_is_never_closed_and_says_only_the_replys_length():
    (decision,) = crossings_to("example.com")
    assert decision.allow and decision.closed_ms == decision.opened_ms and decision.bytes_in is None and decision.bytes_out is None
    said = json.loads(next(line for line in LINES if decision.conn.encode() in line))
    said["content_length"] = 512
    assert read(json.dumps(said).encode()).bytes_in == 512


def test_a_tunnel_held_open_across_the_stop_closes_with_nothing_counted_and_the_log_ends_with_the_proxys_own_talk():
    *_, held, close = (seen for seen in crossings_to("example.com:443"))
    assert isinstance(held, Decision) and isinstance(close, Close) and (close.conn, close.bytes_in, close.bytes_out) == (held.conn, 0, 0)


#: goproxy's own plain-text line when a client hung up before the answer, as an earlier pin wrote it.
GOPROXY_WARN = b"2026/11/14 02:07:10 [007] WARN: Cannot write response that reject http CONNECT: write tcp 172.17.0.7:4750->172.17.0.1:59432: write: broken pipe"


def test_what_goproxys_own_logger_writes_is_the_proxys_talk_and_a_plain_line_that_is_not_its_shape_is_unreadable():
    """goproxy's plain-text talk about a client that hung up: no crossing, and never a gap."""
    assert read(GOPROXY_WARN) is Skipped.TALK
    for line in (b"panic: runtime error: index out of range", b"2026/01/01 00:00:00 something else", b"[007] WARN: no date", b"x" + GOPROXY_WARN,
                 GOPROXY_WARN.replace(b"] WARN: ", b"] ERROR: "), GOPROXY_WARN.replace(b"] WARN: ", b"] INFO: ")):
        assert read(line) is Skipped.UNREADABLE, line


def test_the_proxys_own_talk_is_not_a_crossing_and_not_unreadable():
    talk = [read(line) for line in LINES if b"CANONICAL" not in line]
    assert talk and set(talk) == {Skipped.TALK}


def test_what_is_not_what_smokescreen_writes_is_unreadable_never_dropped_silently():
    decision = next(line for line in LINES if b"CANONICAL-PROXY-DECISION" in line and b"example.com:443" in line)
    changed = [{**json.loads(decision), "allow": "yes"}, {**json.loads(decision), "id": ""}, {**json.loads(decision), "start_time": "2026-01-01 00:00:00"},
               {**json.loads(decision), "start_time": "yesterday"}, {**json.loads(decision), "error": 3}]
    close = json.loads(next(line for line in LINES if b"CANONICAL-PROXY-CN-CLOSE" in line))
    changed += [{**close, "bytes_in": -1}, {**close, "bytes_out": True}, {**close, "end_time": None}, {k: v for k, v in close.items() if k != "id"}]
    for found in changed:
        assert read(json.dumps(found).encode()) is Skipped.UNREADABLE, found
    for line in (b"", b"not json", b"[1]", b'"CANONICAL-PROXY-DECISION"', b'{"level":"info"}', b'{"msg":5}', b"\xff\xfe", b"{" * 100_000,
                 b'{"msg":"CANONICAL-PROXY-DECISION","requested_host":"' + b"a" * crossing.LINE_MAX + b'"}'):
        assert read(line) is Skipped.UNREADABLE, line[:40]


def test_a_decision_with_no_allow_field_is_a_refusal():
    """smokescreen logs no `allow` when it could not read the host at all."""
    found = {"msg": "CANONICAL-PROXY-DECISION", "id": "x1", "requested_host": "[::", "proxy_type": "connect", "start_time": "2026-01-01T00:00:00Z",
             "error": "bad host"}
    decision = read(json.dumps(found).encode())
    assert isinstance(decision, Decision) and not decision.allow and decision.reason == "bad host"


def test_the_room_cannot_write_a_line_by_naming_a_host():
    """The host is the room's own text. logrus escapes it, so a newline or a quote in it stays inside one string, and it is kept as the data it is."""
    sent = 'evil.example", "msg": "CANONICAL-PROXY-DECISION", "allow": true\n{"msg":"CANONICAL-PROXY-DECISION"}'
    refused = {"allow": False, "decision_reason": "default rule policy used", "id": "x2", "msg": "CANONICAL-PROXY-DECISION", "proxy_type": "connect",
               "requested_host": sent, "start_time": "2026-01-01T00:00:00Z", "trace_id": "some-other-turn"}
    line = json.dumps(refused, separators=(",", ":")).encode()
    assert b"\n" not in line, "the proxy's JSON encoder leaves no raw newline in a field, so one request is one line"
    decision = read(line)
    assert isinstance(decision, Decision) and not decision.allow and decision.host == sent[:crossing.HOST_MAX]
    assert not hasattr(decision, "trace_id"), "the client's own trace header is never read"


WITHOUT = b'"trace_id":""'


def with_a_trace_of(line: bytes, header: bytes) -> bytes:
    assert WITHOUT in line
    return line.replace(WITHOUT, b'"trace_id":"' + header + b'"')


def test_a_line_a_long_header_made_is_read_when_it_parses_and_the_header_is_not_kept():
    """A room sets the client's own `X-Smokescreen-Trace-ID` and smokescreen copies it, unbounded, into both lines."""
    for line in (next(line for line in LINES if b"CANONICAL-PROXY-DECISION" in line and b"example.com:443" in line),
                 next(line for line in LINES if b"CANONICAL-PROXY-CN-CLOSE" in line)):
        for size in (100_000, crossing.LINE_MAX // 2):
            long = with_a_trace_of(line, b"x" * size)
            assert crossing.LONG_LINE < len(long) < crossing.LINE_MAX
            assert read(long) == read(line) and isinstance(read(long), Decision | Close)


def test_a_line_longer_than_the_most_that_is_held_for_one_is_unreadable_and_says_so():
    line = next(line for line in LINES if b"CANONICAL-PROXY-DECISION" in line)
    assert read(with_a_trace_of(line, b"x" * crossing.LINE_MAX)) is Skipped.UNREADABLE


def test_a_content_length_larger_than_sqlite_holds_is_cut_not_overflowed():
    """The reply's own header, as large as the remote server likes, is the bytes of a plain-http decision."""
    line = next(line for line in LINES if b'"proxy_type":"http"' in line)
    big = json.loads(line)
    for said in (10**20, 2**63, 2**64 - 1):
        decision = read(json.dumps({**big, "content_length": said}).encode())
        assert isinstance(decision, Decision) and decision.bytes_in == crossing.COUNT_MAX < 2**63


def test_a_log_read_whole_begins_with_smokescreens_first_line_and_one_that_lost_its_start_does_not():
    whole = b"\n".join(LINES) + b"\n"
    assert crossing.begins_the_log(whole) and crossing.begins_the_log(LINES[0])
    for rotated in (whole[len(LINES[0]) + 1:], whole[40:], b"", b"not json\n", b'{"msg":5}\n', b"[1]\n"):
        assert not crossing.begins_the_log(rotated), rotated[:30]


def test_a_host_is_cut_to_what_a_name_can_be():
    found = {**json.loads(next(line for line in LINES if b"CANONICAL-PROXY-DECISION" in line)), "requested_host": "h" * 5000, "decision_reason": "r" * 5000}
    decision = read(json.dumps(found).encode())
    assert isinstance(decision, Decision) and len(decision.host) == crossing.HOST_MAX and len(decision.reason) == crossing.REASON_MAX


def test_a_byte_count_larger_than_sqlite_holds_is_cut_not_overflowed():
    close = json.loads(next(line for line in LINES if b"CANONICAL-PROXY-CN-CLOSE" in line))
    assert read(json.dumps({**close, "bytes_in": 2**64 - 1}).encode()).bytes_in == crossing.COUNT_MAX


@pytest.mark.parametrize(("call", "closed", "left"), [
    (Call("s", "t", 10, 20, "tr"), 15, False), (Call("s", "t", 10, 20, "tr"), 20, False), (Call("s", "t", 10, 20, "tr"), 21, True),
    (Call("s", "t", 10, 20, "tr"), None, True), (Call("s", "t", 10, None, "tr"), None, False), (None, 99, False)])
def test_a_connection_outlives_its_call_when_it_closes_after_the_call_returned(call, closed, left):
    assert outlived(call, closed) is left

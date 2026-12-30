"""The call route: a plugin's call runs in its room on the sentinel's ticket for that call and on nothing else."""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.rooms.bridge.domain.protocol import MAX_ROOMS
from core.rooms.adapters.bridge import HopBridge
from core.rooms.adapters.http import create_app
from core.rooms.app import sweep as sweep_mod
from core.rooms.app.broker import IDLE_ROOM_S, ROOM_MAX_AGE_S, START_GRACE_S, TOKEN_ROOM_MAX_AGE_S
from core.rooms.domain import ticket as ticket_mod
from core.rooms.domain.answer import STRUCK, clean, needles
from core.rooms.domain.grants import Grants
from core.workload.spec import Refused
from core.rooms.ports import BridgeFailed
from core.tools import outputfilter
from core.util.fingerprint import canonical_json, input_sha256
from tests.rooms.conftest import DIGEST, TICKET, TOOLS, TRACE, VALUES, derived, make_broker
from tests.rooms.fakes import PIN, FakePlugins
from tests.rooms.tickets import CWD, NS, STRANGER, claims_for, sign, wire
from tests.security.attacks import attack

PLUGIN = "time"
HEADERS = {"X-Room-Ticket": TICKET, "X-Room-Trace": TRACE}
SEARCH = "get_current_time"
OTHER_TOOL = "convert_time"
GOLDEN = Path(__file__).resolve().parents[2] / "gateway" / "testdata" / "exec-ticket.json"
CAP = 64 * 1024
BIG = 5_000_000


@pytest.fixture
def api(broker, images):
    return TestClient(create_app(broker, images, Grants()), client=("agent", 50000))


@pytest.fixture
def api_for(fake_docker, journal, clock, policy, vault, images):
    """The call route over a broker wired as the test says."""
    return lambda **change: TestClient(create_app(make_broker(fake_docker, journal, clock, policy, vault, **change), images, Grants()),
                                       client=("agent", 50000))


def begin(api, **change):
    reply = api.post("/v1/rooms", json=derived(**change), headers=HEADERS)
    assert reply.status_code == 201, reply.text
    return reply.json()


def ticket(room, tool, arguments, clock, **change):
    """The sentinel's ticket for this call in this room, with `change` to the claims that make it another."""
    return sign({**claims_for(PLUGIN, tool, arguments, boot=room["boot_id"], now=clock.now, trace=TRACE), **change})


def call(api, room, tool, arguments, signed, ns=NS):
    return api.post(f"/v1/rooms/{room['room']}/call", json={"tool": tool, "arguments": arguments, "ns": ns, "ticket": signed})


def code(reply):
    return reply.json()["error"]["code"]


def is_refused(reply, why):
    return reply.status_code == 403 and code(reply) == why


def test_the_start_reply_carries_the_rooms_boot_id_and_the_tools_hostd_named(api, images, fake_docker, journal, clock, policy, vault):
    one, two = begin(api), begin(api)
    assert one["tools"] == list(TOOLS)
    assert re.fullmatch(r"[A-Za-z0-9_-]{16,}:" + one["room"], one["boot_id"]), "the broker's boot, then the room"
    assert one["boot_id"].split(":")[0] == two["boot_id"].split(":")[0] and one["boot_id"] != two["boot_id"]
    restarted = TestClient(create_app(make_broker(fake_docker, journal, clock, policy, vault, first_id=100), images, Grants()),
                           client=("agent", 50000))
    assert begin(restarted)["boot_id"].split(":")[0] != one["boot_id"].split(":")[0], "a restarted broker is another boot"


def test_the_live_list_names_each_rooms_plugin_and_whether_a_call_is_running_in_it(api, clock, fake_bridge):
    """The console removes a plugin only when no call of its is running, and asks the broker, which holds the session, to say so."""
    room = begin(api)
    assert [(r["room"], r["plugin"], r["busy"]) for r in api.get("/v1/rooms").json()["rooms"]] == [(room["room"], PLUGIN, False)]
    entered, release, answered = threading.Event(), threading.Event(), []

    def slow(tool, arguments):
        entered.set()
        assert release.wait(10), "the test never released the call"
        return {"content": [{"type": "text", "text": "late"}]}

    fake_bridge.answer = slow
    caller = threading.Thread(target=lambda: answered.append(call(api, room, SEARCH, {}, ticket(room, SEARCH, {}, clock))))
    caller.start()
    try:
        assert entered.wait(10)
        assert [r["busy"] for r in api.get("/v1/rooms").json()["rooms"]] == [True]
    finally:
        release.set()
        caller.join(10)
    assert answered[0].status_code == 200 and [r["busy"] for r in api.get("/v1/rooms").json()["rooms"]] == [False]


def test_a_call_runs_on_the_ticket_for_that_tool_and_those_arguments(api, clock, fake_bridge):
    room = begin(api)
    asked = {"timezone": "Europe/London", "nested": {"b": 1, "a": [1, 2.5]}}
    reply = call(api, room, SEARCH, asked, ticket(room, SEARCH, asked, clock))
    assert reply.status_code == 200 and reply.json()["result"]["content"][0]["text"] == f"{SEARCH} ran"
    ((_, tool, forwarded, _, _),) = fake_bridge.calls
    assert tool == SEARCH and forwarded == asked


def refusals():
    """A ticket that is not for this call: the claim that makes it another, and the refusal that names it."""
    other = "mcp__other__" + SEARCH
    return [
        pytest.param({"tool": wire(PLUGIN, OTHER_TOOL)}, "wrong_tool", id="another tool of the connector"),
        pytest.param({"tool": other}, "wrong_tool", id="the same tool of another connector"),
        pytest.param({"runner_boot": "stale-boot:" + "0" * 16}, "wrong_boot", id="a room from before a broker restart"),
        pytest.param({"trace_id": "turn-2"}, "trace_mismatch", id="another turn's trace"),
        pytest.param({"kind": "shell", "tool": None}, "wrong_kind", id="a shell ticket"),
        pytest.param({"kind": None}, "wrong_kind", id="a ticket that names no kind"),
        pytest.param({"v": 2}, "bad_signature", id="a version this broker cannot read"),
        pytest.param({"expires_ms": 1_000_000_000 - 120_000}, "expired", id="an expired ticket"),
        pytest.param({"nonce": ""}, "bad_signature", id="a ticket with no nonce"),
    ]


@attack("rt-45")
@pytest.mark.parametrize(("change", "why"), refusals())
def test_a_ticket_for_another_tool_room_or_trace_or_of_another_kind_is_refused(api, clock, fake_bridge, change, why):
    room = begin(api)
    claims = {**claims_for(PLUGIN, SEARCH, {}, boot=room["boot_id"], now=clock.now, trace=TRACE), **change}
    refused = call(api, room, SEARCH, {}, sign({key: value for key, value in claims.items() if value is not None}))
    assert is_refused(refused, why), refused.text
    assert fake_bridge.calls == [], "nothing was asked of the bridge"
    assert call(api, room, SEARCH, {}, ticket(room, SEARCH, {}, clock)).status_code == 200, "the same call on its own ticket runs"


@attack("rt-45")
def test_a_ticket_for_another_room_is_refused(api, clock, fake_bridge):
    here, there = begin(api), begin(api)
    elsewhere = ticket(there, SEARCH, {}, clock)
    assert is_refused(call(api, here, SEARCH, {}, elsewhere), "wrong_boot")
    assert fake_bridge.calls == []
    assert call(api, there, SEARCH, {}, elsewhere).status_code == 200


@attack("rt-45")
def test_a_ticket_signed_by_anyone_but_the_sentinel_and_a_broker_with_no_key_refuse(api, images, broker, clock, fake_bridge,
                                                                                   fake_docker, journal, policy, vault):
    room = begin(api)
    claims = claims_for(PLUGIN, SEARCH, {}, boot=room["boot_id"], now=clock.now, trace=TRACE)
    assert is_refused(call(api, room, SEARCH, {}, sign(claims, STRANGER)), "bad_signature")
    body, _, signature = ticket(room, SEARCH, {}, clock).partition(".")
    assert is_refused(call(api, room, SEARCH, {}, f"{body}A.{signature}"), "bad_signature"), "a changed claim keeps the old signature"
    keyless = TestClient(create_app(make_broker(fake_docker, journal, clock, policy, vault, first_id=100, exec_key=None), images,
                                    Grants()), client=("agent", 50000))
    kept = begin(keyless)
    assert is_refused(call(keyless, kept, SEARCH, {}, ticket(kept, SEARCH, {}, clock)), "no_public_key")
    assert fake_bridge.calls == []


@attack("rt-45")
def test_a_replayed_nonce_is_refused_and_a_refused_call_spends_none(api, clock, fake_bridge):
    room = begin(api)
    asked = {"timezone": "UTC"}
    good = ticket(room, SEARCH, asked, clock)
    assert is_refused(call(api, room, SEARCH, {"timezone": "Asia/Tokyo"}, good), "fingerprint_mismatch")
    assert call(api, room, SEARCH, asked, good).status_code == 200, "a call refused for its arguments left the ticket whole"
    assert is_refused(call(api, room, SEARCH, asked, good), "replayed")
    assert len(fake_bridge.calls) == 1


@attack("rt-45")
def test_a_shell_ticket_whose_hash_is_the_plugin_fingerprint_is_still_a_shell_ticket(api, clock, fake_bridge):
    """The two fingerprints hash alike when a command is spelled as the plugin call's preimage; only the signed kind tells them apart."""
    room = begin(api)
    asked = {"timezone": "UTC"}
    preimage = f"{wire(PLUGIN, SEARCH)}\x00{NS}\x00{CWD}\x00{canonical_json(asked)}"
    claims = {**claims_for(PLUGIN, SEARCH, asked, boot=room["boot_id"], now=clock.now, trace=TRACE), "kind": "shell",
              "command_sha256": hashlib.sha256(preimage.encode()).hexdigest()}
    assert claims["command_sha256"] == input_sha256(wire(PLUGIN, SEARCH), asked, NS, CWD)
    assert is_refused(call(api, room, SEARCH, asked, sign(claims)), "wrong_kind") and fake_bridge.calls == []


@attack("rt-45")
def test_a_tool_hostd_did_not_name_is_refused_whatever_the_ticket(api, clock, fake_bridge):
    room = begin(api)
    assert is_refused(call(api, room, "delete_everything", {}, ticket(room, "delete_everything", {}, clock)), "tool_not_offered")
    assert fake_bridge.calls == []


@attack("rt-41")
def test_the_fingerprint_is_over_the_forwarded_bytes(api, clock, fake_bridge):
    """The ticket is for the arguments the owner tapped."""
    room = begin(api)
    tapped = {"to": ["a@example.com"], "subject": "hi"}
    claims = claims_for(PLUGIN, OTHER_TOOL, tapped, boot=room["boot_id"], now=clock.now, trace=TRACE)
    signed = sign(claims)
    for forwarded, ns in [({"to": ["b@example.com"], "subject": "hi"}, NS), ({**tapped, "bcc": ["c@example.com"]}, NS),
                          ({}, NS), (tapped, "elsewhere"), ({"n": 2 ** 60}, NS)]:
        assert is_refused(call(api, room, OTHER_TOOL, forwarded, signed, ns), "fingerprint_mismatch"), (forwarded, ns)
    assert fake_bridge.calls == [], "nothing was forwarded that the fingerprint was not taken over"
    reordered = {"subject": "hi", "to": ["a@example.com"]}
    assert call(api, room, OTHER_TOOL, reordered, signed).status_code == 200
    ((_, _, forwarded, _, _),) = fake_bridge.calls
    assert input_sha256(wire(PLUGIN, OTHER_TOOL), forwarded, NS, CWD) == claims["command_sha256"]


def test_a_lone_surrogate_in_the_arguments_is_a_mismatch_and_not_a_server_error(api, clock, fake_bridge):
    """JSON's `\\ud800` parses, and the fingerprint cannot encode it: the sentinel's encoder could not have signed this call."""
    room = begin(api)
    body = ('{"tool": "%s", "arguments": {"s": "\\ud800"}, "ns": "%s", "ticket": "%s"}'
            % (OTHER_TOOL, NS, ticket(room, OTHER_TOOL, {}, clock)))
    reply = api.post(f"/v1/rooms/{room['room']}/call", content=body, headers={"Content-Type": "application/json"})
    assert is_refused(reply, "fingerprint_mismatch") and fake_bridge.calls == []


@attack("rt-45")
def test_a_ticket_with_no_arguments_names_its_tool_and_runs_no_other(api, clock, fake_bridge):
    room = begin(api)
    listing = ticket(room, SEARCH, {}, clock)
    assert is_refused(call(api, room, OTHER_TOOL, {}, listing), "wrong_tool") and fake_bridge.calls == []
    assert is_refused(call(api, room, SEARCH, {"timezone": "UTC"}, listing), "fingerprint_mismatch")


@attack("rt-45")
def test_a_ticket_the_go_sentinel_signed_is_read_by_the_broker():
    """The signature, the claim names and the kind agree across the languages."""
    fixture = json.loads(GOLDEN.read_text(encoding="utf-8"))
    key = ticket_mod.public_key(fixture["public_key_base64"])
    where = dict(trace=fixture["trace_id"], boot=fixture["runner_boot"], ns=NS, now_ms=1_800_000_000_000)
    with pytest.raises(Refused) as shell:
        ticket_mod.check(fixture["valid_ticket"], key=key, plugin="gmail-mcp", tool="list_accounts", arguments={}, **where)
    assert shell.value.code == "wrong_kind"
    with pytest.raises(Refused) as plugin:
        ticket_mod.check(fixture["plugin_ticket"], key=key, plugin="gmail-mcp", tool="list_accounts", arguments={}, **where)
    assert plugin.value.code == "fingerprint_mismatch"
    with pytest.raises(Refused) as another:
        ticket_mod.check(fixture["plugin_ticket"], key=key, plugin="gmail-mcp", tool="search_messages", arguments={}, **where)
    assert another.value.code == "wrong_tool"


def test_the_fingerprint_the_broker_checks_is_the_one_the_approval_code_signs():
    from core.security import approval_decide
    from core.util import fingerprint

    assert approval_decide.fingerprint_mod is fingerprint and fingerprint.input_sha256 is input_sha256


def test_a_call_into_an_unknown_or_stopped_room_is_a_404(api, clock):
    room = begin(api)
    signed = ticket(room, SEARCH, {}, clock)
    api.delete(f"/v1/rooms/{room['room']}")
    assert call(api, room, SEARCH, {}, signed).status_code == 404
    assert api.post("/v1/rooms/" + "0" * 16 + "/call", json={"tool": SEARCH, "ticket": signed}).status_code == 404


@pytest.mark.parametrize(("failure", "status"), [("flood", 502), ("closed", 502), ("protocol", 502), ("memory", 502), ("deadline", 504)])
def test_a_failure_that_ends_the_session_stops_the_room_and_says_why_in_plain_words(api, clock, fake_bridge, fake_docker, failure, status):
    room = begin(api)
    fake_bridge.fail = failure
    reply = call(api, room, SEARCH, {}, ticket(room, SEARCH, {}, clock))
    assert reply.status_code == status and code(reply) == failure and "stopped" in reply.json()["error"]["msg"]
    assert fake_docker.live == {} and api.get(f"/v1/rooms/{room['room']}").json()["state"] == "stopped"
    assert fake_bridge.open_rooms == set(), "the bridge's slot is free"


def test_an_answer_over_the_size_limit_is_said_in_the_owners_words(api, clock, fake_bridge):
    room = begin(api)
    fake_bridge.fail = "flood"
    said = call(api, room, SEARCH, {}, ticket(room, SEARCH, {}, clock)).json()["error"]["msg"]
    assert said == "the connector's answer was too large to read, so its room was stopped"


def test_a_server_that_answers_with_an_error_leaves_the_room_standing_and_the_ticket_spent(api, clock, fake_bridge, fake_docker):
    room = begin(api)
    fake_bridge.fail, fake_bridge.fail_detail = "server_error", "no such mailbox"
    signed = ticket(room, SEARCH, {}, clock)
    reply = call(api, room, SEARCH, {}, signed)
    assert reply.status_code == 502 and code(reply) == "server_error" and "no such mailbox" in reply.json()["error"]["msg"]
    assert len(fake_docker.live) == 1 and fake_bridge.open_rooms == {room["room"]}
    assert is_refused(call(api, room, SEARCH, {}, signed), "replayed")


TOKEN = "ya29.fixture-access-token-not-a-real-one"
ACCOUNT = "owner@example.com"
OAUTH = json.dumps({"access_token": TOKEN, "scopes": ["gmail.readonly"], "account": ACCOUNT, "expiry": "2026-10-31T12:00:00"})


@attack("rt-43")
def test_the_token_is_in_no_answer(api, clock, fake_bridge, vault):
    """A server that echoes what it holds (an error that quotes its Authorization header, a result that lists its credentials file) puts the room's own secret in the broker's hand."""
    vault.values = {"a": OAUTH, "b": VALUES["b"]}
    room = begin(api, secret_names=["a", "b"])
    plain = VALUES["b"]
    fake_bridge.answer = lambda tool, arguments: {
        "content": [{"type": "text", "text": f"signed in as {ACCOUNT} with Bearer {TOKEN}, key={plain}"}],
        "structuredContent": {"headers": {"Authorization": f"Bearer {TOKEN}"}, "files": [{"body": OAUTH}, [plain]]}, "isError": False}
    answered = call(api, room, SEARCH, {}, ticket(room, SEARCH, {}, clock))
    fake_bridge.fail, fake_bridge.fail_detail = "server_error", f"401 for Bearer {TOKEN} ({plain})"
    errored = call(api, room, SEARCH, {}, ticket(room, SEARCH, {}, clock))
    assert answered.status_code == 200 and errored.status_code == 502
    for reply in (answered, errored, api.get(f"/v1/rooms/{room['room']}")):
        for secret in (TOKEN, plain, OAUTH):
            assert secret not in reply.text and json.dumps(secret)[1:-1] not in reply.text
    assert STRUCK in answered.text and ACCOUNT in answered.text, "what is not a secret is left"
    assert STRUCK == outputfilter.SECRET_MARKER


def test_a_secret_a_server_writes_inside_json_text_is_struck_in_its_escaped_spelling_too():
    """A tool that answers JSON as a string spells a quote or a non-ASCII character in the secret as an escape, which the exact value never matches."""
    secret = 'pa"ss\\word-é-12345'
    inner = json.dumps({"key": secret})
    for text in (inner, json.dumps({"key": secret}, ensure_ascii=False)):
        assert secret not in text
        kept = clean({"content": [{"type": "text", "text": text}]}, needles([secret]), lambda t: (t, {}), {})
        assert "word" not in json.dumps(kept) and STRUCK in json.dumps(kept)


@attack("rt-39")
def test_the_output_filter_runs_on_every_answer(api, clock, fake_bridge):
    room = begin(api)
    fake_bridge.answer = lambda tool, arguments: {"content": [
        {"type": "text", "text": "Your verification code is 482913. Reset: https://accounts.example.com/reset?token=Abc123Def456Ghi789Jkl"}]}
    reply = call(api, room, SEARCH, {}, ticket(room, SEARCH, {}, clock))
    text = reply.json()["result"]["content"][0]["text"]
    assert "482913" not in text and "Abc123Def456" not in text and "[code removed]" in text and "[link removed]" in text
    assert reply.json()["stripped"] == {"code": 1, "link": 1}


def test_a_reply_the_bridge_client_cannot_read_ends_the_room_and_not_the_broker(api_for, fake_docker, clock):
    class Garbled:
        pin, tools, instructions = PIN, [], ""

        def call(self, *_args, **_kwargs):
            raise ValueError("not json")

        def close(self):
            pass

    class Client:
        def open(self, *_args, **_kwargs):
            return Garbled()

    api = api_for(bridge=HopBridge(Client()), plugins=FakePlugins(DIGEST, PIN))
    room = begin(api)
    reply = call(api, room, SEARCH, {}, ticket(room, SEARCH, {}, clock))
    assert reply.status_code == 502 and code(reply) == "closed" and fake_docker.live == {}


def test_a_busy_bridge_is_a_plain_reason_that_names_the_limit_and_leaves_nothing_behind(api, fake_docker, journal, fake_bridge, vault):
    held = [begin(api) for _ in range(fake_bridge.capacity)]
    refused = api.post("/v1/rooms", json=derived(), headers=HEADERS)
    assert refused.status_code == 503 and code(refused) == "busy"
    assert refused.json()["error"]["msg"] == "4 connectors are already running; one must finish first"
    assert len(fake_docker.live) == 4 and len(journal.live()) == 4, "the room that was refused is gone, container and row"
    assert len(vault.asked) == 4 and len(fake_docker.created) == 4, "a full bridge is known before hostd spends the start ticket"
    api.delete(f"/v1/rooms/{held[0]['room']}")
    assert api.post("/v1/rooms", json=derived(), headers=HEADERS).status_code == 201, "a stop frees the slot at once"


def test_a_bridge_another_client_filled_is_still_busy_and_the_room_it_refused_is_removed(api, fake_docker, journal, fake_bridge):
    """The broker counts only its own sessions, so the bridge's `busy` stays the authority under a race."""
    fake_bridge.open_rooms |= {"other-1", "other-2", "other-3", "other-4"}
    refused = api.post("/v1/rooms", json=derived(), headers=HEADERS)
    assert refused.status_code == 503 and code(refused) == "busy"
    assert fake_docker.live == {} and journal.live() == [] and len(fake_docker.created) == 1


@attack("rt-43")
def test_a_failed_attach_on_a_room_that_holds_a_secret_answers_no_engine_text(api, fake_docker, vault, journal):
    """The engine's words may quote what it was sent; the fake's quote the container's name and the event, and the real engine's can quote more."""
    vault.values = {"a": OAUTH, "b": VALUES["b"]}
    fake_docker.failing.add("container.attach oa-room-0000000000000001")
    refused = api.post("/v1/rooms", json=derived(secret_names=["a", "b"]), headers=HEADERS)
    assert refused.status_code == 502 and code(refused) == "engine"
    assert "cannot" not in refused.text and "container.attach" not in refused.text and TOKEN not in refused.text
    assert refused.json()["error"]["msg"] == "the engine would not attach to the room"
    assert fake_docker.live == {} and journal.live() == [], "the room is gone, container and row"


@attack("rt-43")
def test_an_error_at_open_that_carries_a_secret_never_reaches_the_agent_with_it(api, fake_bridge, vault, fake_docker, journal):
    """The bridge maps an open-time server error to `protocol` without its words today."""
    vault.values = {"a": OAUTH, "b": VALUES["b"]}
    fake_bridge.refuse, fake_bridge.refuse_detail = "server_error", f"401 for Bearer {TOKEN} ({VALUES['b']})"
    refused = api.post("/v1/rooms", json=derived(secret_names=["a", "b"]), headers=HEADERS)
    assert refused.status_code == 502 and code(refused) == "server_error"
    assert TOKEN not in refused.text and VALUES["b"] not in refused.text and OAUTH not in refused.text and STRUCK in refused.text
    assert fake_docker.live == {} and journal.live() == []


def test_the_limit_in_the_reason_is_the_bridges_own():
    assert HopBridge().capacity == MAX_ROOMS == 8


def test_an_idle_room_is_closed_by_the_sweep_and_a_call_keeps_it_open(api, broker, clock, fake_bridge, fake_docker):
    busy, idle = begin(api), begin(api)
    clock.now += IDLE_ROOM_S - 1
    assert call(api, busy, SEARCH, {}, ticket(busy, SEARCH, {}, clock)).status_code == 200
    clock.now += 2
    assert broker.sweep() == [idle["room"]]
    assert fake_bridge.open_rooms == {busy["room"]} and sorted(fake_docker.live) == [f"oa-room-{busy['room']}"]


def test_a_room_this_broker_never_opened_a_session_for_is_stopped_by_the_sweep_once_the_grace_has_passed(
        api, clock, fake_docker, journal, policy, vault):
    begin(api)
    restarted = make_broker(fake_docker, journal, clock, policy, vault, first_id=100)
    assert restarted.sweep() == []
    clock.now += START_GRACE_S + 1
    assert len(restarted.sweep()) == 1 and fake_docker.live == {}


@attack("rt-43")
def test_a_room_holding_a_secret_is_stopped_at_fifty_minutes_and_one_holding_none_lives_its_hour(
        api, broker, clock, fake_docker, monkeypatch):
    monkeypatch.setattr(sweep_mod, "IDLE_ROOM_S", 10 * ROOM_MAX_AGE_S)
    held, bare = begin(api, secret_names=["a"]), begin(api)
    assert TOKEN_ROOM_MAX_AGE_S == 50 * 60 < ROOM_MAX_AGE_S
    clock.now += TOKEN_ROOM_MAX_AGE_S - 1
    assert broker.sweep() == []
    clock.now += 2
    assert broker.sweep() == [held["room"]]
    assert sorted(fake_docker.live) == [f"oa-room-{bare['room']}"]
    clock.now += ROOM_MAX_AGE_S
    assert broker.sweep() == [bare["room"]]


def test_a_start_whose_plugin_is_not_in_the_store_or_not_at_its_accepted_digest_is_refused_before_anything_is_asked(
        api, fake_plugins, fake_docker, journal, vault):
    fake_plugins.absent.add(PLUGIN)
    gone = api.post("/v1/rooms", json=derived(), headers=HEADERS)
    assert is_refused(gone, "not_accepted")
    fake_plugins.absent.clear()
    moved = api.post("/v1/rooms", json=derived(workload="ee" * 32), headers=HEADERS)
    assert is_refused(moved, "not_accepted")
    assert fake_docker.created == [] and vault.asked == [] and journal.live() == []
    assert api.post("/v1/rooms", json=derived(), headers=HEADERS).status_code == 201


@pytest.fixture
def real(start_bridge, fake_docker, journal, clock, policy, vault, images):
    """A broker over the real bridge service, and for each room it starts a probe server behind the engine's attach framing."""
    running = start_bridge()
    vault.tools = ("echo", "big", "hang")

    def pin_of(mode):
        engine, opened = running.attach(mode)
        opened.close()
        return opened.pin

    def build(mode, pin=None, rooms=1, **change):
        """The app and, for each of `rooms` rooms to be started, its engine (a probe server), in the order they start."""
        pinned = FakePlugins(DIGEST, pin or pin_of(mode))
        engines = [running.engine(mode) for _ in range(rooms)]
        fresh = iter(engines)
        fake_docker.attach = lambda box: next(fresh).there
        broker = make_broker(fake_docker, journal, clock, policy, vault, bridge=HopBridge(), plugins=pinned, **change)
        return TestClient(create_app(broker, images, Grants()), client=("agent", 50000)), engines

    return build


@pytest.mark.slow
def test_a_call_over_its_deadline_stops_the_room(real, clock, fake_docker):
    api, (engine,) = real("ok", call_deadline_s=0.5)
    room = begin(api)
    late = call(api, room, "hang", {}, ticket(room, "hang", {}, clock))
    assert late.status_code == 504 and code(late) == "deadline"
    assert api.get(f"/v1/rooms/{room['room']}").json()["state"] == "stopped" and fake_docker.live == {}
    assert engine.closed_within(60), "the bridge let go of the room's stream"
    assert call(api, room, "echo", {"text": "again"}, ticket(room, "echo", {"text": "again"}, clock)).status_code == 404


@pytest.mark.slow
def test_a_stop_during_a_hanging_call_returns_at_once_frees_the_slot_and_blocks_no_other_stop(real, clock, fake_docker):
    """The turn that ends, or is cancelled, while a call hangs must not wait for the call's deadline."""
    deadline_s = 300
    api, (hung, _) = real("ok", rooms=2, call_deadline_s=deadline_s)
    stuck, other = begin(api), begin(api)
    answered = []
    caller = threading.Thread(target=lambda: answered.append(call(api, stuck, "hang", {}, ticket(stuck, "hang", {}, clock))))
    caller.start()
    assert hung.heard_within(b"tools/call", 60), "the call never reached the server"         # which never answers it
    began = time.monotonic()
    assert api.delete(f"/v1/rooms/{stuck['room']}").status_code == 200
    assert api.delete(f"/v1/rooms/{other['room']}").status_code == 200
    assert time.monotonic() - began < deadline_s / 10, "a stop waited for the hanging call"
    caller.join(60)
    assert not caller.is_alive() and answered[0].status_code == 502 and code(answered[0]) == "closed"
    assert hung.closed_within(60) and fake_docker.live == {}


@pytest.mark.slow
def test_a_flood_is_cut_at_the_cap_and_stops_the_room(real, clock, fake_docker):
    api, (engine,) = real("ok", call_bytes=CAP)
    room = begin(api)
    flooded = call(api, room, "big", {"n": BIG}, ticket(room, "big", {"n": BIG}, clock))
    assert flooded.status_code == 502 and code(flooded) == "flood"
    assert engine.sent < BIG // 4, "the cap held before the answer was read"
    assert api.get(f"/v1/rooms/{room['room']}").json()["state"] == "stopped" and fake_docker.live == {}


@pytest.mark.slow
def test_a_live_list_off_the_pin_stops_the_room(real, fake_docker, journal, vault):
    api, _ = real("ok")
    pinned = begin(api)                                    # control: the list the pin was taken over starts
    drifted, _ = real("ok", pin="0" * 64, first_id=100)
    assert is_refused(drifted.post("/v1/rooms", json=derived(), headers=HEADERS), "drift")
    assert list(fake_docker.live) == [f"oa-room-{pinned['room']}"] and [row.room for row in journal.live()] == [pinned["room"]], \
        "the room that started on the pin is the only one left, container and row"


@pytest.mark.slow
def test_the_bridge_adapter_reports_a_full_bridge_as_busy(start_bridge):
    running = start_bridge(max_rooms=1)
    held, opened = running.attach("ok")
    engine = running.engine("ok")
    with pytest.raises(BridgeFailed) as full:
        HopBridge().open("room2", engine.there.fileno(), deadline_s=10)
    assert full.value.code == "busy"
    opened.close()
    assert held.closed_within(60)

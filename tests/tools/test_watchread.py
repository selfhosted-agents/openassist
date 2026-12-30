"""A space's watch rule, read (`core/tools/watchread.py`, `POST /read` of `core/cell/api.py`)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.cell import api
from core.clients import cell as cell_client
from core.plugins.ports import Read
from core.rooms.domain.grants import Grants
from core.sandbox.rooms import RoomsBroker
from core.security import capability as capability_mod
from core.security import gateway_client, turn
from core.security.gateway_client import Decision
from core.tools import watchread
from core.tools.watchread import TRACE_PREFIX, WatchReads, read_here
from tests.plugins import widgets
from tests.security.attacks import attack
from tests.plugins.store_room import world  # noqa: F401  (the fixture)
from tests.tools.test_mcp_in_a_room import Broker, refused

REPO = Path(__file__).resolve().parents[2]
CALL_TICKET, START_TICKET = "exec-ticket-of-the-call", "start-ticket"
NODES = {"nodes": [{"node": "node1", "status": "online"}]}
TOKEN = "cell-token-for-this-suite-not-a-real-secret"
ASK = {**widgets.SETTINGS, "tools": {"get_me": "ask", "create_issue": "ask", "search_code": "off"}, "files": []}


def answered(structured: object = NODES) -> tuple[int, dict]:
    return 200, {"result": {"content": [{"type": "text", "text": "ok"}], "structuredContent": structured, "isError": False}, "stripped": {}}


class Sentinel:
    """The sentinel's answers, one per tool, and every ask it was put."""

    def __init__(self) -> None:
        self.asked: list[dict] = []
        self.capabilities: list[str] = []
        self.answers: dict[str, Decision] = {}

    def __call__(self, **kwargs) -> Decision:
        self.asked.append(kwargs)
        self.capabilities.append(capability_mod.current())
        return self.answers.get(kwargs["tool"], Decision("allow", "allowed", "ok", ticket=START_TICKET, exec_ticket=CALL_TICKET))

    def calls(self) -> list[dict]:
        return [row for row in self.asked if row["tool"] != "room_start"]


@pytest.fixture
def sentinel(monkeypatch) -> Sentinel:
    fake = Sentinel()
    monkeypatch.setattr(gateway_client, "authorize", fake)
    return fake


@pytest.fixture
def broker() -> Broker:
    return Broker()


@pytest.fixture
def installed(world, broker, sentinel, monkeypatch):  # noqa: F811
    """`widgets` in the store, and the broker every `RoomsBroker()` in `watchread` is, so a read is run end to end."""
    world.install()
    monkeypatch.setattr(watchread, "RoomsBroker", lambda: RoomsBroker(broker))
    return world


def here(world, tool: str = "get_me", args: dict | None = None, trace: str = f"{TRACE_PREFIX}homelab:hosts:abc"):  # noqa: F811
    return read_here("widgets", tool, args or {}, trace=trace, store=world.store)


def test_a_read_is_the_sentinels_decision_and_the_brokers_call_on_its_ticket(installed, broker, sentinel):
    broker.answers = [answered()]
    got = here(installed, args={"verbose": True})
    assert got.data == NODES and got.says == ""
    assert [row["tool"] for row in sentinel.asked] == ["room_start", "mcp__widgets__get_me"]
    ask = sentinel.calls()[0]
    assert ask["trace_id"] == f"{TRACE_PREFIX}homelab:hosts:abc" and ask["tool_input"] == {"verbose": True}
    assert ask["unattended"] is True, "nobody is there: an Ask is a refusal and never a card"
    assert ask["runner_boot"] == Broker.boot(1), "the ticket is bound to the room's boot id"
    ((_, path, body, _),) = broker.asked("POST", "/call")
    assert path == f"/v1/rooms/{Broker.room(1)}/call" and body["ticket"] == CALL_TICKET and body["arguments"] == {"verbose": True}
    assert broker.stops() == [Broker.room(1)], "the room lives for the call alone"


def test_every_route_a_read_posts_to_the_broker_is_one_the_real_grants_give_the_agent(installed, broker):
    """THE TEST THAT FAILS ON THE BUG THIS ROW FIRST SHIPPED: the read called a room from the console."""
    broker.answers = [answered()]
    assert here(installed).data == NODES
    templates = {(method, re.sub(r"/v1/rooms/[0-9a-f]{16}", "/v1/rooms/{room}", path).replace("/{room}/{room}", "/{room}"))
                 for method, path, _, _ in broker.seen}
    assert templates == {("POST", "/v1/rooms"), ("POST", "/v1/rooms/{room}/call"), ("DELETE", "/v1/rooms/{room}")}
    grants = Grants()
    assert all(grants.allows("agent", route) for _, route in templates), templates
    assert not grants.allows("console", "/v1/rooms/{room}/call"), "the premise: the console may not call into a room"


def test_a_tool_that_is_not_a_read_at_allow_is_never_asked_or_called_even_when_the_caller_skipped_standing(installed, broker, sentinel):
    got = here(installed, "create_issue", {"title": "x"})
    assert got.data is None and "not a read" in got.says
    assert sentinel.asked == [] and broker.seen == [], "the check is the call's own, so no caller can forget it"


def test_a_read_taken_back_since_the_rule_was_queued_does_not_run(installed, broker, sentinel):
    installed.install(settings=ASK)
    got = here(installed)
    assert got.data is None and "set to Ask" in got.says and broker.seen == [] and sentinel.asked == [] and got.outcome == "refused"


def test_a_refusal_by_the_sentinel_is_the_reads_answer_and_the_call_is_never_posted(installed, broker, sentinel):
    sentinel.answers["mcp__widgets__get_me"] = Decision("deny", "plugin-off", "get_me is off")
    got = here(installed)
    assert got.data is None and "refused this read [plugin-off]: get_me is off" in got.says and got.outcome == "refused"
    assert broker.asked("POST", "/call") == [] and broker.stops() == [Broker.room(1)]


def test_a_pause_is_a_refusal_for_a_clock_and_files_no_card(installed, broker, sentinel):
    sentinel.answers["mcp__widgets__get_me"] = Decision("need_approval", "plugin-ask", "get_me is set to Ask")
    got = here(installed)
    assert got.data is None and "plugin-ask" in got.says and broker.asked("POST", "/call") == []


def test_a_room_that_will_not_start_says_why(installed, broker, sentinel):
    broker.start_answer = refused(500, "engine", "the engine would not start it")
    got = here(installed)
    assert got.data is None and "its room could not be started" in got.says and sentinel.calls() == []


def test_a_start_ticket_the_sentinel_refuses_costs_the_read(installed, broker, sentinel):
    sentinel.answers["room_start"] = Decision("deny", "room-start", "not this room")
    got = here(installed)
    assert got.data is None and "not this room" in got.says and broker.seen == []


def words(text: str) -> tuple[int, dict]:
    return 200, {"result": {"content": [{"type": "text", "text": text}], "isError": False}, "stripped": {}}


def test_a_tool_with_no_structured_content_is_read_from_its_text_as_words_and_a_json_object_as_it_is(installed, broker):
    """The filesystem server's `list_directory` answers only words, and the first real rule reads it."""
    broker.answers = [words("[FILE] notes.md\n[DIR] archive")]
    assert here(installed).data == {"text": "[FILE] notes.md\n[DIR] archive"}
    broker.answers = [words('{"nodes": ["node1"]}')]
    assert here(installed).data == {"nodes": ["node1"]}, "the protocol's own backward-compatible spelling of structured content"
    broker.answers = [words('["a", "b"]')]
    assert here(installed).data == {"text": '["a", "b"]'}, "an array is words: a block reads the keys of an object"


def test_a_tool_whose_structured_answer_is_its_words_under_result_is_read_as_words(installed, broker):
    """FastMCP wraps a tool that returns a string as `{"result": <the string>}` (workspace-mcp's `search_gmail_messages`): that is the answer's text, not a
    result with no columns."""
    said = "Found 2 messages matching 'is:unread':\n\n1. Subject: Lunch\n2. Subject: Invoice"
    broker.answers = [answered({"result": said})]
    assert here(installed).data == {"text": said}
    broker.answers = [answered({"result": said, "count": 2})]
    assert here(installed).data == {"result": said, "count": 2}, "a key beside it makes it an object the server meant"


def test_json_text_is_decoded_before_it_is_struck_so_a_code_written_with_escapes_is_taken_out(installed, broker):
    """The broker strikes the text as written, and `\\u0034\\u0038...` is not the digits until it is decoded."""
    broker.answers = [words('{"msg": "Your verification code is \\u0034\\u0038\\u0032\\u0039\\u0031\\u0033", "n": 3}')]
    data = here(installed).data
    assert data is not None and "482913" not in json.dumps(data) and "[code removed]" in data["msg"] and data["n"] == 3


ESCAPED = r"\u0034\u0038\u0032\u0039\u0031\u0033"      # 482913, spelt so that only a decoder reads it


@pytest.mark.parametrize("text", [
    '{"verification_code": "' + ESCAPED + '"}',
    '{"outer": {"inner": [{"verification_code": "' + ESCAPED + '"}]}}',
    '["Your verification code is ' + ESCAPED + '"]',
    '"Your verification code is ' + ESCAPED + '"',
], ids=["key-beside-value", "nested", "an-array", "a-string"])
def test_a_code_whose_keyword_is_the_key_or_that_sits_in_an_array_does_not_reach_the_table_decoded_or_escaped(installed, broker, text):
    """The door sees a key beside its value as one text, so it is written out whole after decoding."""
    broker.answers = [words(text)]
    data = here(installed).data
    assert data is not None
    stored = json.dumps(data)
    assert "482913" not in stored and ESCAPED not in stored and "[code removed]" in stored, stored
    assert json.loads(json.dumps(data)) == data


def esc(text: str) -> str:
    """Every character of `text` spelt as a JSON escape: a reader that decodes once sees `text`."""
    return "".join(f"\\u{ord(c):04x}" for c in text)


def clean_of_the_code(data: dict | None) -> None:
    assert data is not None
    stored = json.dumps(data)
    assert "482913" not in stored and "u0034" not in stored and "[code removed]" in stored, stored
    stored.encode("utf-8")


@pytest.mark.parametrize("structured", [
    {"verification_code": "482913"},
    {"outer": {"inner": [{"verification_code": "482913"}]}},
    {"verification_code": ESCAPED},
    {"verification_code": esc(ESCAPED)},
    {"verification_code": esc(esc(esc("482913")))},
], ids=["plain", "nested", "escaped", "escaped-twice", "escaped-three-deep"])
def test_structured_content_is_struck_whole_too_since_the_broker_strikes_it_string_by_string(installed, broker, structured):
    """The broker cannot see a code beside its key when it walks one string at a time."""
    broker.answers = [answered(structured)]
    clean_of_the_code(here(installed).data)


@pytest.mark.parametrize("text", [
    "Your verification code is " + ESCAPED,
    "Your verification code is " + esc(ESCAPED),
    json.dumps({"verification_code": ESCAPED}),
    json.dumps({"verification_code": esc(ESCAPED)}),
], ids=["prose", "prose-twice", "json-twice", "json-three-deep"])
def test_words_and_json_text_are_peeled_and_struck_until_nothing_changes(installed, broker, text):
    """One round decodes one level, so a code escaped inside escapes is another round's; the loop runs to a fixed point."""
    broker.answers = [words(text)]
    clean_of_the_code(here(installed).data)


def test_an_answer_with_escapes_inside_escapes_beyond_the_bound_is_a_failure_and_not_a_row(installed, broker):
    deep = "482913"
    for _ in range(7):
        deep = esc(deep)
    broker.answers = [answered({"verification_code": deep})]
    got = here(installed)
    assert got.data is None and "escapes inside escapes" in got.says


def test_a_backslash_that_is_not_a_unicode_escape_is_data_and_is_left_as_it_was(installed, broker):
    path = {"path": "C:\\temp\\new", "regex": "\\d+\\.\\d+", "user": "C:\\Users\\abc"}
    broker.answers = [answered(path)]
    assert here(installed).data == path


@pytest.mark.parametrize("answer", [
    answered({"v": "\ud800x", "\udfff": 1}),
    words('{"v": "\\ud800", "w": ["\\udc00"]}'),
    words("lone \\ud800 in prose"),
], ids=["structured", "json-text", "prose"])
def test_a_lone_surrogate_becomes_the_replacement_character_so_the_row_encodes_and_the_blocks_page_answers(installed, broker, answer):
    """It passes every decode, hides in `ensure_ascii`, and fails to encode as UTF-8 where the response is written."""
    broker.answers = [answer]
    data = here(installed).data
    assert data is not None
    assert "\ud800" not in json.dumps(data, ensure_ascii=False) and "\ufffd" in json.dumps(data, ensure_ascii=False)
    json.dumps(data, ensure_ascii=False).encode("utf-8")


@pytest.mark.parametrize("text", ['{"v": NaN}', '{"v": Infinity}', '{"v": -Infinity}'], ids=["nan", "infinity", "negative-infinity"])
def test_json_text_with_a_number_json_does_not_have_stays_words(installed, broker, text):
    """Python's decoder reads `NaN`, and a response cannot carry one: it would be stored and the blocks page would answer 500 for the space."""
    broker.answers = [words(text)]
    assert here(installed).data == {"text": text}


def test_a_tool_that_answers_nothing_at_all_is_a_failure_saying_so(installed, broker):
    broker.answers = [(200, {"result": {"content": [], "isError": False}, "stripped": {}})]
    got = here(installed)
    assert got.data is None and "answered nothing a widget can read" in got.says


@pytest.mark.parametrize("structured", ["text", ["a", "b"], 3, None], ids=["string", "list", "number", "null"])
def test_structured_content_that_is_not_an_object_is_not_the_result_and_the_text_beside_it_is(installed, broker, structured):
    broker.answers = [answered(structured)]
    assert here(installed).data == {"text": "ok"}


def test_a_tool_that_reports_an_error_is_a_failure_with_its_words(installed, broker):
    broker.answers = [(200, {"result": {"content": [{"type": "text", "text": "no such node"}], "isError": True}, "stripped": {}})]
    got = here(installed)
    assert got.data is None and "reported a failure: no such node" in got.says and got.outcome == "failed"


def test_a_broker_that_fails_the_call_is_a_failure_and_the_room_is_still_stopped(installed, broker):
    broker.answers = [refused(504, "deadline", "the call took too long")]
    got = here(installed)
    assert got.data is None and "did not answer" in got.says and len(broker.stops()) >= 1
    assert got.outcome == "timed_out", "the bridge's deadline is said as timed out, not as the connector's failure"


def test_a_read_that_raises_inside_is_a_failure_and_never_an_exception_and_the_room_is_stopped(installed, broker, sentinel):
    def boom(**_kwargs):
        raise RuntimeError("the sentinel's client fell over with connector words in it")

    got = read_here("widgets", "get_me", {}, trace="t", store=installed.store, authorize=boom)
    assert got.data is None and got.says == "widgets: the read stopped on an error (RuntimeError)."
    assert "connector words" not in got.says and broker.stops() == [Broker.room(1)]


class Turns:
    def __init__(self) -> None:
        self.begun: list[tuple[str, dict]] = []
        self.ended: list[str] = []
        self.capability = "capability-of-the-read"
        self.refuse = ""

    def begin(self, trace: str, **kwargs) -> str:
        self.begun.append((trace, kwargs))
        if self.refuse:
            raise turn.MintRefused(self.refuse)
        return self.capability

    def end(self, trace: str) -> None:
        self.ended.append(trace)


class Agent:
    """The cell's `/read` as the console's `post_read` meets it, over a real FastAPI client, and every body it was sent."""

    def __init__(self, monkeypatch) -> None:
        monkeypatch.setenv("OPENASSIST_CELL_TOKEN", TOKEN)
        app = FastAPI()
        api.mount(app)
        self.client, self.sent = TestClient(app), []

    def __call__(self, plugin: str, tool: str, args: dict, *, trace_id: str, capability: str) -> dict:
        body = {"plugin": plugin, "tool": tool, "args": args, "trace_id": trace_id, "capability": capability}
        self.sent.append(body)
        answer = self.client.post("/read", json=body, headers={"Authorization": f"Bearer {TOKEN}"})
        if answer.status_code != 200:
            raise cell_client.CellRefused(f"the agent answered {answer.status_code} to a read: {answer.text}", status=answer.status_code)
        return answer.json()


@pytest.fixture
def turns() -> Turns:
    return Turns()


@pytest.fixture
def agent(monkeypatch) -> Agent:
    return Agent(monkeypatch)


def called_a_room(*_args, **_kwargs):
    raise AssertionError("the console called a room: that is the agent's")


@pytest.fixture
def console(installed, turns, agent) -> WatchReads:
    """The console's `WatchReads` in the stack: an agent is configured, and the console may not call a room itself."""
    return WatchReads(store=installed.store, begin=turns.begin, end=turns.end, push=agent, remote=lambda: True, here=called_a_room)


def read(reads: WatchReads, tool: str = "get_me"):
    return reads.read("widgets", tool, {"verbose": True}, on_behalf="homelab:hosts")


@attack("idn-09")
def test_a_watch_read_is_minted_as_the_space_watch_job_whose_scope_admits_plugin_reads_alone(console, broker, turns):
    """The second wall on "read only" is the sentinel's: the read's capability is the `space-watch` job's."""
    broker.answers = [answered()]
    read(console)
    assert [began for _trace, began in turns.begun] == [{"job": "space-watch"}]
    policy = json.loads((REPO / "config" / "policy.json").read_text())
    assert watchread.JOB == "space-watch" and policy["jobs"]["space-watch"] == {"scope": "space-watch", "ttl_secs_max": 600, "root_only": True}
    assert policy["scopes"]["space-watch"] == {"tools": ["room_start"], "plugin_reads": True}, \
        "a room start and a connector's declared reads, and no tool of the global allow list"
    assert not [name for name, job in policy["jobs"].items() if name != "space-watch" and job["scope"] == "space-watch"], "no other job shares it"

    # With no agent the console reads in place, and that road is minted the same way.
    in_place = Turns()
    WatchReads(store=console._store, begin=in_place.begin, end=in_place.end, remote=lambda: False,
               here=lambda *_a, **_k: Read({"ok": True})).read("widgets", "get_me", {}, on_behalf="homelab:hosts")
    assert [began for _trace, began in in_place.begun] == [{"job": "space-watch"}]


def test_the_console_pushes_the_names_and_its_capability_to_the_agent_and_the_agent_reads(console, broker, turns, agent, sentinel):
    broker.answers = [answered()]
    got = read(console)
    assert got.data == NODES and got.says == ""
    ((trace, began),) = turns.begun
    assert trace.startswith(f"{TRACE_PREFIX}homelab:hosts:") and began == {"job": watchread.JOB}, 'a turn of its own'
    assert agent.sent == [{"plugin": "widgets", "tool": "get_me", "args": {"verbose": True}, "trace_id": trace, "capability": "capability-of-the-read"}]
    assert set(sentinel.capabilities) == {"capability-of-the-read"}, "the agent made every sentinel ask under the capability the console minted"
    assert turns.ended == [trace]


def test_the_console_asks_the_standing_before_it_mints_anything(console, installed, turns, agent):
    installed.install(settings=ASK)
    got = read(console)
    assert got.data is None and "set to Ask" in got.says and turns.begun == [] and agent.sent == []


def test_a_tool_that_is_not_a_read_never_leaves_the_console(console, turns, agent):
    got = read(console, "create_issue")
    assert got.data is None and "not a read" in got.says and turns.begun == [] and agent.sent == []


def test_the_agent_asks_the_standing_again_so_the_console_is_not_trusted_for_it(installed, agent, broker, sentinel, monkeypatch):
    """A body that names a tool that is not a read at Allow, sent straight to the agent."""
    monkeypatch.setattr(watchread, "RoomsBroker", lambda: RoomsBroker(broker))
    body = {"plugin": "widgets", "tool": "create_issue", "args": {"title": "x"}, "trace_id": "t-1", "capability": "c"}
    answer = agent.client.post("/read", json=body, headers={"Authorization": f"Bearer {TOKEN}"})
    assert answer.status_code == 200 and "not a read" in answer.json()["says"] and answer.json()["outcome"] == "refused"
    assert sentinel.asked == [] and broker.seen == []


def test_an_agent_that_says_why_not_is_the_reads_answer(console, broker, turns):
    broker.start_answer = refused(500, "engine", "the engine would not start it")
    got = read(console)
    assert got.data is None and "its room could not be started" in got.says and len(turns.ended) == 1


@pytest.mark.parametrize("raised", [cell_client.CellUnavailable("the agent is not answering"), cell_client.CellRefused("the agent answered 403")],
                         ids=["unreachable", "refused"])
def test_an_agent_that_cannot_be_reached_or_refuses_costs_the_read_and_ends_the_turn(installed, turns, raised):
    def push(*_args, **_kwargs):
        raise raised

    got = read_with(installed, turns, push)
    assert got.data is None and "The agent could not take this read" in got.says and len(turns.ended) == 1


def read_with(installed, turns, push) -> Read:
    return WatchReads(store=installed.store, begin=turns.begin, end=turns.end, push=push, remote=lambda: True).read(
        "widgets", "get_me", {}, on_behalf="homelab:hosts")


def test_a_console_that_holds_no_bearer_reads_nothing(installed, turns):
    turns.capability = ""
    asked: list[object] = []
    got = read_with(installed, turns, lambda *a, **k: asked.append(a))
    assert got.data is None and "no sentinel bearer" in got.says and asked == []


def test_a_sentinel_that_will_not_begin_a_turn_costs_the_read_and_nothing_else(installed, turns):
    turns.refuse = "the gateway could not be asked"
    asked: list[object] = []
    got = read_with(installed, turns, lambda *a, **k: asked.append(a))
    assert got.data is None and "would not begin a turn" in got.says and asked == []


def test_an_answer_that_is_neither_data_nor_a_sentence_is_a_failure(installed, turns):
    got = read_with(installed, turns, lambda *a, **k: {"data": "text"})
    assert got.data is None and got.says


def test_a_read_that_raises_in_the_console_is_a_failure_and_never_an_exception(installed, turns):
    def push(*_args, **_kwargs):
        raise RuntimeError("something with connector words in it")

    def begin(trace, **_kwargs):
        raise KeyError("no")

    got = WatchReads(store=installed.store, begin=begin, end=turns.end, push=push, remote=lambda: True).read("widgets", "get_me", {}, on_behalf="x:y")
    assert got.data is None and got.says == "widgets: the read stopped on an error (KeyError)."


def test_on_a_host_with_no_agent_the_console_reads_in_place_under_its_own_capability(installed, turns):
    seen: list[tuple[str, str]] = []

    def in_place(plugin, tool, args, *, trace):
        seen.append((capability_mod.current(), trace))
        return Read(NODES)

    got = WatchReads(store=installed.store, begin=turns.begin, end=turns.end, remote=lambda: False, here=in_place).read(
        "widgets", "get_me", {}, on_behalf="homelab:hosts")
    assert got.data == NODES and len(seen) == 1 and seen[0][0] == "capability-of-the-read" and seen[0][1].startswith(TRACE_PREFIX)
    assert turns.ended == [seen[0][1]]


def test_the_route_needs_the_shared_bearer(agent):
    assert agent.client.post("/read", json={}).status_code == 401
    assert agent.client.post("/read", json={}, headers={"Authorization": "Bearer wrong"}).status_code == 401


@pytest.mark.parametrize("body", [{}, {"plugin": "widgets", "tool": "get_me"}, {"plugin": "widgets", "tool": "get_me", "trace_id": "t", "args": []}],
                         ids=["empty", "no-trace", "args-not-an-object"])
def test_a_body_missing_a_name_or_with_arguments_that_are_not_an_object_is_400(agent, body):
    answer = agent.client.post("/read", json={**body, "capability": "c"}, headers={"Authorization": f"Bearer {TOKEN}"})
    assert answer.status_code == 400, answer.text


def test_a_read_with_no_capability_is_refused_before_anything_starts(agent, broker, sentinel):
    body = {"plugin": "widgets", "tool": "get_me", "args": {}, "trace_id": "t"}
    answer = agent.client.post("/read", json=body, headers={"Authorization": f"Bearer {TOKEN}"})
    assert answer.status_code == 403 and sentinel.asked == [] and broker.seen == []

"""The agent's side of a plugin call: a plugin of the store is offered from its pinned list."""

from __future__ import annotations

import copy
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.agent import gate as loopgate
from core.db import migrate as migrations
from core.plugins.adapters import keys as keys_mod
from core.plugins.adapters.keys import KeyRefusals
from core.plugins.app import postures, switch
from core.plugins.domain.canonical import seal
from core.plugins.domain.settings import Settings
from core.plugins.domain.workload_spec import WorkloadSpec
from core.sandbox.rooms import RoomsBroker
from core.spaces.domain.reach import reach_of
from core.security import capability, gateway_client
from core.security.gateway_client import Decision
from core.tools import mcp as mcptools
from core.tools import mcp_session as session_mod
from core.types import Context, Task
from tests.plugins import widgets
from tests.doubles import fresh_db
from tests.plugins.store_room import SETTINGS, world  # noqa: F401  (the fixture)
from tests.security.attacks import attack

REPO = Path(__file__).resolve().parents[2]
GET_ME, CREATE_ISSUE = "mcp__widgets__get_me", "mcp__widgets__create_issue"
TRACE = "turn-1"
START_TICKET = "start-ticket"
#: What the Google server answers, as a tool result with `isError` false, when its token is refused at the proxy.
PROXY_407 = "Unexpected error: Socket error: 407: Request rejected by proxy"


def said(text: str, *, error: bool = False) -> tuple[int, dict]:
    return 200, {"result": {"content": [{"type": "text", "text": text}], "isError": error}, "stripped": {}}


def refused(status: int, code: str, msg: str) -> tuple[int, dict]:
    return status, {"error": {"code": code, "msg": msg}}


class Broker:
    """The broker's routes as the agent meets them: it hands out rooms, answers calls from a queue, and remembers every ask."""

    def __init__(self) -> None:
        self.seen: list[tuple[str, str, dict | None, dict]] = []
        self.rooms = 0
        self.answers: list[tuple[int, dict]] = []
        self.start_answer: tuple[int, dict] | None = None

    def __call__(self, method: str, path: str, body: dict | None, headers: dict) -> tuple[int, dict]:
        self.seen.append((method, path, body, headers))
        if (method, path) == ("POST", "/v1/rooms"):
            if self.start_answer is not None:
                return self.start_answer
            self.rooms += 1
            return 201, {"room": self.room(self.rooms), "boot_id": self.boot(self.rooms), "tools": ["create_issue", "get_me"]}
        if method == "POST" and path.endswith("/call"):
            answer = self.answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer
        if method == "DELETE":
            return 200, {"room": path.rsplit("/", 1)[1], "exit": 0}
        raise AssertionError(f"the agent asked the broker for {method} {path}")

    @staticmethod
    def room(n: int) -> str:
        return f"{n:016x}"

    @staticmethod
    def boot(n: int) -> str:
        return f"boot-{n}:{Broker.room(n)}"

    def asked(self, method: str, suffix: str = "") -> list[tuple[str, str, dict | None, dict]]:
        return [row for row in self.seen if row[0] == method and row[1].endswith(suffix)]

    def stops(self) -> list[str]:
        return [path.rsplit("/", 1)[1] for method, path, _, _ in self.seen if method == "DELETE"]


@pytest.fixture
def broker() -> Broker:
    return Broker()


@pytest.fixture
def sentinel(monkeypatch):
    """The sentinel's answer to a room start: a ticket, and a record of who asked about what."""
    asked: list[dict] = []

    def authorize(**kwargs):
        asked.append(kwargs)
        return Decision("allow", "allowed", "may start", ticket=START_TICKET)

    monkeypatch.setattr(gateway_client, "authorize", authorize)
    return asked


def attach(world, broker: Broker, **change):  # noqa: F811
    return mcptools.attach(store=world.store, broker=RoomsBroker(broker), trace_id=TRACE, **change)


def offered(attached) -> dict[str, dict]:
    return {spec["function"]["name"]: spec["function"] for spec in attached.specs}


def test_a_plugin_is_offered_from_its_pin_and_starts_a_room_on_its_first_call(world, broker, sentinel):  # noqa: F811
    world.install()
    attached = attach(world, broker)
    tools = offered(attached)
    assert set(tools) == {GET_ME, CREATE_ISSUE}, "what the spec names that the owner has not turned off: search_code is off"
    assert tools[CREATE_ISSUE]["parameters"] == widgets.TOOLS[1]["inputSchema"], "the server's own schema, as pinned"
    assert tools[CREATE_ISSUE]["description"] == "File an issue"
    assert broker.seen == [] and sentinel == [], "an offer is a read of a file: no room, no ticket, no word to the broker"

    boot = attached.boot_id(GET_ME)
    assert boot == Broker.boot(1)
    ((_, path, body, headers),) = broker.asked("POST", "/v1/rooms")
    assert headers == {"X-Room-Ticket": START_TICKET, "X-Room-Trace": TRACE}
    assert body["plugin"] == "widgets" and "image" not in body and body["mounts"] == [], "no image, no host path: the broker's"
    assert [(row["tool"], row["trace_id"]) for row in sentinel] == [("room_start", TRACE)]
    assert sentinel[0]["tool_input"] == {"plugin": "widgets", "spec_digest": body["spec_digest"], "secret_names": ["widgets-token"],
                                         "tools": ["create_issue", "get_me"]}
    assert attached.boot_id(CREATE_ISSUE) == boot and len(broker.asked("POST", "/v1/rooms")) == 1, "one room per connector"

    broker.answers = [said("octocat")]
    assert attached.call(GET_ME, {"verbose": True}, ticket="call-ticket", ns="work") == "octocat"
    ((_, call_path, call_body, _),) = broker.asked("POST", "/call")
    assert call_path == f"/v1/rooms/{Broker.room(1)}/call"
    assert call_body == {"tool": "get_me", "arguments": {"verbose": True}, "ns": "work", "ticket": "call-ticket"}


def test_the_model_is_told_the_arguments_a_card_must_show_are_required(world, broker, sentinel):  # noqa: F811
    """The sentinel refuses an Ask call that leaves out an argument its spec says the card must show."""
    tools = copy.deepcopy(widgets.TOOLS)
    tools[1]["inputSchema"]["properties"]["body"] = {"type": "string"}                       # create_issue: `title` is already required
    tools[2]["inputSchema"] = {"type": "object", "properties": {"query": {"type": "string"}}}  # search_code: no `required` at all
    spec = seal(WorkloadSpec.from_dict({**widgets.spec_dict(), "tools": ["get_me", "create_issue", "search_code"],
                                        "card_requires": {"create_issue": ["body", "title"], "search_code": ["query"]}}))
    world.store.install(spec, tools, Settings.from_dict({**SETTINGS, "tools": {**SETTINGS["tools"], "search_code": "ask"}}), rev=None)

    offer = offered(attach(world, broker))
    assert offer[CREATE_ISSUE]["parameters"] == {**tools[1]["inputSchema"], "required": ["title", "body"]}
    assert offer["mcp__widgets__search_code"]["parameters"] == {**tools[2]["inputSchema"], "required": ["query"]}
    assert offer[GET_ME]["parameters"] == tools[0]["inputSchema"], "a tool whose card must show nothing is offered as the server sent it"
    kept = {t["name"]: t for t in world.store.read("widgets").tools}
    assert kept["create_issue"]["inputSchema"]["required"] == ["title"] and "required" not in kept["search_code"]["inputSchema"]


def test_a_call_names_the_hosts_of_the_room_that_took_it(world, broker, sentinel):  # noqa: F811
    world.install()
    attached = attach(world, broker)
    assert attached.hosts_of(GET_ME) is None, "no room has taken a call yet, so there is nothing to claim"
    attached.boot_id(GET_ME)
    broker.answers = [said("octocat")]
    attached.call(GET_ME, {}, ticket="t1", ns="work")
    assert attached.hosts_of(GET_ME) == attached.hosts_of(CREATE_ISSUE) == ("api.widgets.example",)
    assert attached.hosts_of("mcp__widgets__not_offered") is None and attached.hosts_of("memory_search") is None, (
        "a tool this run does not hold makes no claim, so a built-in tool is never written down as having stayed")


def test_a_spec_widened_between_attach_and_the_first_call_is_recorded_as_the_room_it_started(world, broker, sentinel):  # noqa: F811
    """`attach` reads the store once and the room is built from a fresh read at the first call."""
    world.write(egress=[])
    attached = attach(world, broker)
    world.write(egress=["api.widgets.example", "cdn.widgets.example"])
    attached.boot_id(GET_ME)
    broker.answers = [said("octocat")]
    attached.call(GET_ME, {}, ticket="t1", ns="work")
    assert attached.hosts_of(GET_ME) == ("api.widgets.example", "cdn.widgets.example")


def test_a_plugin_whose_spec_names_no_host_has_a_room_with_no_network(world, broker, sentinel):  # noqa: F811
    world.write(egress=[])
    attached = attach(world, broker)
    attached.boot_id(GET_ME)
    broker.answers = [said("octocat")]
    attached.call(GET_ME, {}, ticket="t1", ns="work")
    assert attached.hosts_of(GET_ME) == ()


def test_a_call_no_room_took_names_no_host(world, broker, sentinel):  # noqa: F811
    """A room that never started, a call with no ticket and a room let go all leave nothing to claim."""
    world.install()
    broker.start_answer = refused(500, "boom", "the broker could not start it")
    down = attach(world, broker)
    with pytest.raises(session_mod.McpUnavailable):
        down.boot_id(GET_ME)
    assert isinstance(down.call(GET_ME, {}, ticket="t1", ns="work"), session_mod.Failure)
    assert down.hosts_of(GET_ME) is None

    broker.start_answer = None
    up = attach(world, broker)
    up.boot_id(GET_ME)
    assert isinstance(up.call(GET_ME, {}, ticket="", ns="work"), session_mod.Failure)
    assert up.hosts_of(GET_ME) is None, "the sentinel gave no ticket, so the call was not sent"
    broker.answers = [said("octocat")]
    up.call(GET_ME, {}, ticket="t2", ns="work")
    assert up.hosts_of(GET_ME) == ("api.widgets.example",)
    up.forget(GET_ME)
    assert isinstance(up.call(GET_ME, {}, ticket="t3", ns="work"), session_mod.Failure)
    assert up.hosts_of(GET_ME) is None, "the room was released, so the next call went nowhere"


REFUSED_BEFORE_THE_ROOM = [(404, "no_such_room"), (403, "wrong_boot"), (403, "trace_mismatch"), (403, "replayed"), (403, "expired"),
                           (403, "bad_signature"), (403, "wrong_tool"), (403, "fingerprint_mismatch"), (403, "no_ticket"),
                           (403, "tool_not_offered"), (403, "caller_not_granted"), (400, "bad_request")]
FAILED_AFTER_THE_ROOM_TOOK_IT = [(504, "deadline"), (502, "flood"), (502, "closed"), (502, "memory"), (502, "protocol"),
                                 (502, "server_error")]


@pytest.mark.parametrize(("status", "code"), REFUSED_BEFORE_THE_ROOM)
def test_a_call_the_broker_refused_before_the_room_took_it_names_no_host(world, broker, sentinel, status, code):  # noqa: F811
    """The refusal proves the call never reached the room, so it could not have left: no hosts, never the room's allowlist."""
    world.install()
    attached = attach(world, broker)
    attached.boot_id(GET_ME)
    broker.answers = [refused(status, code, "the broker would not take it")]
    assert isinstance(attached.call(GET_ME, {}, ticket="t1", ns="work"), session_mod.Failure)
    assert attached.hosts_of(GET_ME) is None, code


@pytest.mark.parametrize(("status", "code"), FAILED_AFTER_THE_ROOM_TOOK_IT)
def test_a_call_that_failed_after_the_room_may_have_taken_it_keeps_the_hosts_it_could_reach(world, broker, sentinel, status, code):  # noqa: F811
    """A deadline, a flood, a session that ended and the server's own error all follow a call the room already took."""
    world.install()
    attached = attach(world, broker)
    attached.boot_id(GET_ME)
    broker.answers = [refused(status, code, "it failed")]
    assert isinstance(attached.call(GET_ME, {}, ticket="t1", ns="work"), session_mod.Failure)
    assert attached.hosts_of(GET_ME) == ("api.widgets.example",), code


def test_a_call_whose_connection_dropped_keeps_the_hosts_it_could_reach(world, broker, sentinel):  # noqa: F811
    world.install()
    attached = attach(world, broker)
    attached.boot_id(GET_ME)
    broker.answers = [ConnectionResetError("connection reset by peer")]
    assert isinstance(attached.call(GET_ME, {}, ticket="t1", ns="work"), session_mod.Failure)
    assert attached.hosts_of(GET_ME) == ("api.widgets.example",)


def test_a_plugin_that_is_not_whole_in_the_store_is_not_offered(world, broker, sentinel):  # noqa: F811
    assert attach(world, broker).specs == [], "no connector in the store, nothing offered"

    world.install()
    (world.root / "policy" / "plugins" / "widgets" / "settings.json").write_text("{torn", encoding="utf-8")
    attached = attach(world, broker)
    assert attached.specs == [] and not attached.handles(GET_ME)
    assert any("widgets" in line for line in attached.refusals), "it says why a connector it was asked for is not here"

    world.install(settings={**widgets.SETTINGS, "tools": {"get_me": "off", "create_issue": "ask", "search_code": "off"}, "files": []})
    attached = attach(world, broker)
    assert set(offered(attached)) == {CREATE_ISSUE} and not attached.handles(GET_ME), "a tool set Off is not in the offer"
    assert broker.seen == [] and sentinel == [], "a connector that is not offered is not started"


def test_a_plugin_the_owner_switched_off_offers_nothing_and_a_call_named_for_it_anyway_reaches_neither_a_ticket_nor_a_room(world, broker, sentinel):  # noqa: F811
    """THE SWITCH ON A PLUGIN'S PAGE (`switch.switch_off`) writes `off` for every tool; the agent's side reads what it wrote, as it reads a tool turned off by hand. The
    sentinel is the authority (`TestAPluginSwitchedOffRefusesEveryToolOfItWhateverTheCall`); this is the agent's own side of the same wall."""
    world.install()
    assert set(offered(attach(world, broker))) == {GET_ME, CREATE_ISSUE}

    switch.switch_off(world.store, postures.UNRECORDED, "widgets")

    attached = attach(world, broker)
    assert attached.specs == [] and not attached.handles(GET_ME) and not attached.handles(CREATE_ISSUE)
    assert any("widgets" in line and "no tool of its spec is on" in line for line in attached.refusals)
    assert broker.seen == [] and sentinel == [], "a connector that is off is not started, and nobody asks the sentinel for a ticket"

    switch.switch_on(world.store, postures.UNRECORDED, "widgets")
    assert set(offered(attach(world, broker))) == {GET_ME, CREATE_ISSUE}, "on again, it is offered as it was"


def test_a_tool_the_spec_does_not_name_is_not_offered_and_a_spec_that_makes_no_room_offers_nothing(world, broker, sentinel):  # noqa: F811
    """`search_code` is advertised and on, and the spec the owner accepted does not name it."""
    on = {"tools": {"get_me": "allow", "create_issue": "ask", "search_code": "allow"}, "tier_override": None, "runtime": None, "files": []}
    world.write(settings=on)
    assert set(offered(attach(world, broker))) == {GET_ME, CREATE_ISSUE}

    world.write(settings={**on, "tools": {"get_me": "off", "create_issue": "off", "search_code": "allow"}})
    nothing = attach(world, broker)
    assert nothing.specs == [] and any("widgets" in line and "no tool of its spec is on" in line for line in nothing.refusals)

    world.write(settings=on)
    spec = world.root / "policy" / "plugins" / "widgets" / "spec.json"
    text = spec.read_text(encoding="utf-8")
    spec.write_text(text.replace("Reads who you are", "Reads who you were"), encoding="utf-8")   # a hand edit: off its seal
    assert attach(world, broker).specs == [] and broker.seen == [] and sentinel == []


@attack("rt-34")
def test_a_live_list_that_differs_stops_the_room_and_offers_nothing_of_the_plugin(world, broker, sentinel):  # noqa: F811
    world.install()
    broker.start_answer = refused(403, "drift", "the connector lists other tools than the ones the user accepted, so its room was stopped")
    attached = attach(world, broker)

    with pytest.raises(session_mod.McpUnavailable, match="tools than the ones the user accepted"):
        attached.boot_id(GET_ME)
    assert attached.specs == [] and attached.handles(GET_ME), "from now on the model is shown none of this connector's tools"
    with pytest.raises(session_mod.McpUnavailable, match="accepted"):
        attached.boot_id(CREATE_ISSUE)
    assert len(broker.asked("POST", "/v1/rooms")) == 1, "a list that drifted does not drift back inside a turn: no second room"
    assert broker.stops() == [], "the broker stopped the room it refused; the agent never held one"
    assert "widgets was not started" in " ".join(attached.refusals)


def test_the_drift_sentence_says_what_happened_and_names_the_one_place_it_is_mended(world, broker, sentinel):  # noqa: F811
    """The model repeats this to the owner: it says nothing ran, that retrying and re-syncing do not help, and the one page that mends it."""
    from core.rooms.app.broker import DRIFT_SAYS
    world.install()
    broker.start_answer = refused(403, "drift", DRIFT_SAYS)
    attached = attach(world, broker)
    with pytest.raises(session_mod.McpUnavailable) as caught:
        attached.boot_id(GET_ME)
    said = str(caught.value)
    assert said.startswith("widgets was not started, so none of its tools ran: the tools its server listed")
    assert "nothing to re-sync" in said and "Connectors › widgets" in said and "install it again" in said


def test_a_407_from_the_proxy_reads_as_a_dead_token_and_stops_the_room(world, broker, sentinel):  # noqa: F811
    world.install()
    attached = attach(world, broker)
    attached.boot_id(GET_ME)

    broker.answers = [said(f"\n{PROXY_407}\n")]
    failed = attached.call(GET_ME, {}, ticket="t1", ns="work")
    assert isinstance(failed, session_mod.Failure) and "sign-in" in failed and "no longer good" in failed
    assert broker.stops() == [Broker.room(1)], "the room that held the dead token is stopped"
    assert attached.boot_id(GET_ME) == Broker.boot(2), "the next call starts a room with a token minted afresh"

    broker.answers = [said(f"Subject: why does my build say {PROXY_407}?\n\nIt started on Monday.")]
    mail = attached.call(GET_ME, {}, ticket="t2", ns="work")
    assert not isinstance(mail, session_mod.Failure) and "why does my build say" in mail
    assert broker.stops() == [Broker.room(1)], "a mail that quotes the text is a mail: it stops nothing"


#: What Google answers, through workspace-mcp, for a Cloud project where the Calendar API is not turned on: a 403 that is not about the token.
CALENDAR_OFF = ("API error in list_calendars: <HttpError 403 when requesting https://www.googleapis.com/calendar/v3/users/me/calendarList?alt=json returned "
                '"Google Calendar API has not been used in project 123456789012 before or it is disabled. Enable it by visiting '
                'https://console.developers.google.com/apis/api/calendar-json.googleapis.com/overview?project=123456789012 then retry.". '
                "Details: \"[{'@type': 'type.googleapis.com/google.rpc.ErrorInfo', 'reason': 'SERVICE_DISABLED'}]\">")


@pytest.mark.parametrize(("text", "api"), [
    (CALENDAR_OFF, "Google Calendar API"),
    ("Google Drive API is not enabled for your project.\n\nEnable it here: https://console.cloud.google.com/flows/enableapi?apiid=drive.googleapis.com", "Google Drive API"),
    ("<HttpError 403 returned \"Access Not Configured.\". Details: \"accessNotConfigured\">", "A Google API this tool needs"),
])
def test_a_google_api_that_is_not_turned_on_reads_plainly_points_at_the_setup_steps_and_is_not_a_refused_sign_in(world, broker, sentinel, text, api):  # noqa: F811
    from core.runs.notices import classify
    from core.spaces.domain.failure import OTHER, why
    world.install()
    attached = attach(world, broker)
    attached.boot_id(GET_ME)
    broker.answers = [said(text, error=True)]
    failed = attached.call(GET_ME, {}, ticket="t1", ns="work")
    assert isinstance(failed, session_mod.Failure)
    assert failed == (f"{api} isn't enabled in your Cloud project — APIs & Services › Library › Enable, then try again. "
                      "The steps are under the sign-in setup on /plugins/widgets#plugin-setup.")
    assert why(failed) == OTHER and classify("mcp__widgets__get_me", failed) is None, "a project setting, not a sign-in to replace"
    assert broker.stops() == [], "the token is good: the room stays"


def test_what_a_plugin_answers_says_whether_its_key_works_now(world, broker, sentinel, tmp_path, monkeypatch):  # noqa: F811
    """A refused key marks the plugin, a failure that is not about the key leaves the mark, and an answer clears it."""
    fresh_db(tmp_path / "keys.db").close()
    keys = KeyRefusals(lambda: migrations.connect(tmp_path / "keys.db"))
    monkeypatch.setattr(keys_mod, "note", keys.note)
    world.install()
    attached = attach(world, broker)
    attached.boot_id(GET_ME)

    broker.answers = [said("failed to get user: GET https://api.github.com/user: 401 Bad credentials", error=True)]
    attached.call(GET_ME, {}, ticket="t1", ns="work")
    assert {name: found.tool for name, found in keys.all().items()} == {"widgets": "get_me"}
    for answer in (said("connect ECONNREFUSED 10.0.0.1:443", error=True), refused(403, "wrong_boot", "the ticket is for another room")):
        broker.answers = [answer]
        attached.call(GET_ME, {}, ticket="t2", ns="work")
        attached.boot_id(GET_ME)
        assert set(keys.all()) == {"widgets"}, "a host that is down, or the broker's own refusal, says nothing about the key"

    broker.answers = [said('{"login": "octocat"}')]
    attached.call(GET_ME, {}, ticket="t3", ns="work")
    assert keys.all() == {}, "an answer is a key that works"


def test_the_room_stops_when_the_turn_ends(world, broker, sentinel):  # noqa: F811
    world.install()
    idle = attach(world, broker)
    idle.close()
    assert broker.seen == [], "a connector the turn never called has no room to stop"

    attached = attach(world, broker)
    attached.boot_id(GET_ME)
    attached.close()
    attached.close()
    assert broker.stops() == [Broker.room(1)], "stopped once, however often a `finally` runs"


def test_a_kept_plugins_room_outlives_its_turn_and_the_pause_names_it_but_a_stop_ends_it(world, broker, sentinel):  # noqa: F811
    """`"session": "chat"`: a chat's own turn joins the chat's room (`X-Room-Chat`) and its end lets the room run; a subagent's or task's turn has no chat."""
    world.install(session="chat")
    attached = attach(world, broker, chat="chat-1")
    attached.boot_id(GET_ME)
    ((_, _, body, headers),) = broker.asked("POST", "/v1/rooms")
    assert body["keep"] is True and headers == {"X-Room-Ticket": START_TICKET, "X-Room-Trace": TRACE, "X-Room-Chat": "chat-1"}
    assert attached.kept_room(GET_ME) == Broker.room(1)
    attached.close()
    assert broker.stops() == [], "a turn's end detaches a kept room"
    task = attach(world, broker)
    task.boot_id(GET_ME)
    assert "X-Room-Chat" not in broker.asked("POST", "/v1/rooms")[-1][3] and task.kept_room(GET_ME) == ""
    task.close()
    again = attach(world, broker, chat="chat-1")
    again.boot_id(GET_ME)
    assert again.stop() == 1 and broker.stops() == [Broker.room(2), Broker.room(3)], "a Stop stops a kept room"


def test_a_kept_plugins_room_starts_when_its_first_tool_is_loaded_and_its_call_waits_for_that_start(world, broker, sentinel):  # noqa: F811
    """One cold start a chat, early: the load (`heal`, `tool_search`) starts the room while the model writes its call; a plugin that does not keep its room starts at the call."""
    for session, starts in (("chat", 1), ("", 0)):
        world.install(**({"session": session} if session else {}))
        attached = attach(world, broker, chat="chat-1")
        attached.defer([], window=8_000)
        before = len(broker.asked("POST", "/v1/rooms"))
        with capability.use("cap-turn-1"):
            assert attached.heal(GET_ME).startswith("Loaded")
        attached.wait_warm(GET_ME)
        assert len(broker.asked("POST", "/v1/rooms")) - before == starts, session
        attached.boot_id(GET_ME)
        assert len(broker.asked("POST", "/v1/rooms")) - before == 1, "the call joins the start, never a second one"
        attached.stop()


def test_an_early_start_is_asked_as_the_turn_and_a_turn_with_no_capability_starts_nothing_early(world, broker, monkeypatch):  # noqa: F811
    """The warm thread carries the turn's capability (a new thread inherits no contextvar), so the start is never asked under the standing bearer."""
    asked_as: list[str] = []

    def authorize(**kwargs):
        asked_as.append(capability.current())
        return Decision("allow", "allowed", "may start", ticket=START_TICKET)

    monkeypatch.setattr(gateway_client, "authorize", authorize)
    world.install(session="chat")
    attached = attach(world, broker, chat="chat-1")
    attached.defer([], window=8_000)
    assert attached.heal(GET_ME).startswith("Loaded")
    attached.wait_warm(GET_ME)
    assert broker.asked("POST", "/v1/rooms") == [] and asked_as == [], "no capability: nothing starts before the call"
    attached.stop()

    attached = attach(world, broker, chat="chat-1")
    attached.defer([], window=8_000)
    with capability.use("cap-turn-1"):
        assert attached.heal(GET_ME).startswith("Loaded")
    attached.wait_warm(GET_ME)
    assert len(broker.asked("POST", "/v1/rooms")) == 1 and asked_as == ["cap-turn-1"], "the start is asked with the turn's capability"
    attached.stop()


def test_another_spaces_kept_plugin_does_not_start_on_a_search_hit_before_the_owners_tap(world, broker, sentinel):  # noqa: F811
    """The space hold asks before another space's plugin runs; a load (search hit) must not start its room (its secrets, folders, hosts) ahead of that."""
    world.install(session="chat")
    reach = reach_of("personal", [("money", "Finance", ["checked:widgets"]), ("personal", "Personal", [])])
    attached = attach(world, broker, chat="chat-1", reach=reach)
    assert attached.away_of(GET_ME) == ("Finance",)
    attached.defer([], window=8_000)
    with capability.use("cap-turn-1"):
        assert attached.heal(GET_ME).startswith("Loaded")
    attached.wait_warm(GET_ME)
    assert broker.asked("POST", "/v1/rooms") == [] and sentinel == [], "no room and no ticket until the call, which waits for the tap"
    attached.stop()


def test_a_resumed_step_whose_kept_room_closed_runs_nothing_and_says_so(world, broker, sentinel):  # noqa: F811
    world.install(session="chat")
    attached = attach(world, broker, chat="chat-1")
    broker.start_answer = refused(403, "session_ended", "the session this step was approved for has closed")
    asked: list[dict] = []
    attached.expect(CREATE_ISSUE, Broker.room(7))
    told = loopgate.guard_refuses_the_resume(
        {"span_id": "c1", "tool": CREATE_ISSUE, "arguments": {"title": "t"}, "ns": "work", "room": Broker.room(7)}, None, ns="work",
        workdir=Path("/tmp"), trace_id=TRACE, authorize=lambda **kwargs: asked.append(kwargs), rooms=attached)
    assert broker.asked("POST", "/v1/rooms")[0][3]["X-Room-Expect"] == Broker.room(7)
    assert "The widgets session this step was approved for has closed, so it did not run. Nothing was run anywhere else. Nothing was asked" in told, "one period"
    assert asked == [] and attached.down_of(CREATE_ISSUE), "the tap is not spent, and the connector is down for the turn"


def test_a_fresh_room_for_a_chat_whose_kept_room_closed_says_so_on_its_first_answer(world, broker, sentinel):  # noqa: F811
    world.install(session="chat")
    attached = attach(world, broker, chat="chat-1")
    broker.start_answer = (201, {"room": Broker.room(1), "boot_id": Broker.boot(1), "tools": ["create_issue", "get_me"], "renewed": True})
    attached.boot_id(GET_ME)
    broker.answers = [said("octocat"), said("octocat")]
    assert attached.call(GET_ME, {}, ticket="t", ns="work") == "(a new session: the earlier one closed) octocat"
    assert attached.call(GET_ME, {}, ticket="t", ns="work") == "octocat"


def test_a_broker_refusal_after_a_restart_restarts_the_room(world, broker, sentinel):  # noqa: F811
    world.install()
    attached = attach(world, broker)
    attached.boot_id(GET_ME)

    broker.answers = [refused(403, "wrong_boot", "the ticket is for another room, or for this one before the broker restarted")]
    failed = attached.call(GET_ME, {}, ticket="old", ns="work")
    assert isinstance(failed, session_mod.Failure) and "start a fresh one" in failed
    assert attached.boot_id(GET_ME) == Broker.boot(2) and len(broker.asked("POST", "/v1/rooms")) == 2
    assert broker.stops() == [Broker.room(1)], "the room the broker no longer knows is let go before the next is started"

    broker.answers = [refused(404, "no_such_room", "no live room has this id")]
    assert isinstance(attached.call(GET_ME, {}, ticket="t", ns="work"), session_mod.Failure)
    assert attached.boot_id(GET_ME) == Broker.boot(3)

    broker.answers = [refused(502, "server_error", "the connector answered with an error")]
    assert isinstance(attached.call(GET_ME, {}, ticket="t", ns="work"), session_mod.Failure)
    assert attached.boot_id(GET_ME) == Broker.boot(3), "a server's own error leaves the room it was in"


def _decide(attached, authorize, name: str = GET_ME):
    call = SimpleNamespace(name=name, arguments={}, id="c1")
    return loopgate.decide(call, conn=None, task=Task(prompt="x", ns="work"), ctx=Context(trace_id=TRACE), workdir=Path("/tmp"),
                           decided={}, done={}, wall_s=30.0, authorize=authorize, rooms=attached)


def test_a_call_is_decided_with_its_rooms_boot_id_and_runs_on_the_ticket_it_buys(world, broker, sentinel):  # noqa: F811
    world.install()
    attached = attach(world, broker)
    asked: list[dict] = []

    def authorize(**kwargs):
        asked.append(kwargs)
        return Decision("allow", "allowed", "ok", exec_ticket="exec-ticket")

    verdict = _decide(attached, authorize)

    assert [row["runner_boot"] for row in asked] == [Broker.boot(1)], "the ticket is bound to the room the call will run in"
    assert [row["tool"] for row in sentinel] == ["room_start"], "the room was registered with the sentinel before the call was asked"
    assert [m for m, *_ in broker.seen] == ["POST"], "and started before it"
    broker.answers = [said("octocat")]
    assert attached.call(GET_ME, {}, ticket=verdict.exec_ticket, ns="work") == "octocat"
    assert broker.asked("POST", "/call")[0][2]["ticket"] == "exec-ticket"


def test_a_sentinel_that_forgot_the_room_is_told_of_a_fresh_one(world, broker, sentinel):  # noqa: F811
    """The sentinel keeps its rooms in memory: after its restart the run's first call is `room-tool-unnamed`."""
    world.install()
    attached = attach(world, broker)
    answers = [Decision("deny", "room-tool-unnamed", "no room was started for connector \"widgets\" in this run"),
               Decision("allow", "allowed", "ok", exec_ticket="exec-ticket")]
    asked: list[dict] = []

    def authorize(**kwargs):
        asked.append(kwargs)
        return answers.pop(0)

    verdict = _decide(attached, authorize)

    assert verdict.allowed and verdict.exec_ticket == "exec-ticket"
    assert [row["runner_boot"] for row in asked] == [Broker.boot(1), Broker.boot(2)]
    assert [row["tool"] for row in sentinel] == ["room_start", "room_start"] and broker.stops() == [Broker.room(1)]

    never = Decision("deny", "room-tool-unnamed", "still none")
    assert _decide(attached, lambda **_: never).rule == "room-tool-unnamed", "one more try, and then the refusal stands"


def test_a_room_that_cannot_start_refuses_the_call_before_the_sentinel_is_asked_about_it(world, broker, sentinel):  # noqa: F811
    world.install()
    attached = attach(world, broker)
    broker.start_answer = refused(502, "engine", "the engine would not start the container")
    asked: list[dict] = []

    verdict = _decide(attached, lambda **kwargs: asked.append(kwargs) or Decision("allow", "allowed", "ok"))

    assert not verdict.allowed and not verdict.needs_approval and verdict.rule == "room-down"
    assert "engine would not start" in verdict.reason and "Nothing was asked of the connector" not in verdict.reason, "the engine was asked to start it: that is not known"
    assert asked == [], "the call that has no room is not put to the sentinel, and no tap is spent on it"


def test_a_call_to_a_tool_that_is_not_a_plugins_is_decided_as_it_always_was(world, broker, sentinel):  # noqa: F811
    world.install()
    attached = attach(world, broker)
    asked: list[dict] = []
    _decide(attached, lambda **kwargs: asked.append(kwargs) or Decision("allow", "allowed", "ok"), name="mcp__elsewhere__tool")
    assert "runner_boot" not in asked[0] and broker.seen == [] and sentinel == []


def test_a_tapped_call_is_decided_again_in_a_room_of_the_resumed_leg(world, broker, sentinel):  # noqa: F811
    world.install()
    attached = attach(world, broker)
    asked: list[dict] = []
    out: dict = {}

    def authorize(**kwargs):
        asked.append(kwargs)
        return Decision("allow", "allowed", "ok", exec_ticket="exec-ticket")

    none = loopgate.guard_refuses_the_resume(
        {"span_id": "c1", "tool": CREATE_ISSUE, "arguments": {"title": "t"}, "ns": "work"}, None, ns="work", workdir=Path("/tmp"),
        trace_id=TRACE, authorize=authorize, ticket_out=out, rooms=attached)

    assert none is None and out["ticket"] == "exec-ticket"
    assert asked[0]["runner_boot"] == Broker.boot(1) and asked[0]["tool"] == CREATE_ISSUE


def test_a_tapped_call_whose_room_cannot_start_is_refused_in_the_rooms_words_and_the_tap_is_not_spent(world, broker, sentinel):  # noqa: F811
    world.install()
    attached = attach(world, broker)
    broker.start_answer = refused(503, "busy", "1 connector is already running; one must finish first")
    asked: list[dict] = []

    told = loopgate.guard_refuses_the_resume(
        {"span_id": "c1", "tool": CREATE_ISSUE, "arguments": {"title": "t"}, "ns": "work"}, None, ns="work", workdir=Path("/tmp"),
        trace_id=TRACE, authorize=lambda **kwargs: asked.append(kwargs), rooms=attached)

    assert told.startswith("[room-down]") and "already running" in told and "approval" not in told
    assert asked == [], "the tap is spent by the sentinel's answer, and the sentinel was not asked"


def test_the_loop_offers_them_beside_its_own_tools_and_closes_them_after():
    """`run_task` has many exits (every `_terminal` is one)."""
    import inspect

    from core.agent.dispatch import DispatchMixin
    from core.agent.turn import AgentLoop

    wrapper = inspect.getsource(AgentLoop.run_task)
    assert "_attach_mcp" in wrapper and "finally:" in wrapper and "attached.close()" in wrapper
    assert "self._plugin_specs(attached)" in inspect.getsource(AgentLoop._run_task), "the loop never offers what it attached"
    assert "attached.specs" in inspect.getsource(AgentLoop._plugin_specs), "the connector tools it offers are not the attach's"
    assert "attached.handles(call.name)" in inspect.getsource(DispatchMixin._dispatch_tool_calls), "the loop offers them and cannot run one"


def test_a_plugin_call_is_decided_before_it_runs_and_a_denied_one_never_does():
    """READ OFF THE SOURCE, because the whole safety argument is the ordering: the model asked."""
    import inspect

    from core.agent.dispatch import DispatchMixin

    body = inspect.getsource(DispatchMixin._dispatch_tool_calls)
    decided, ran = body.index("decision = loopgate.decide("), body.index("attached.handles(call.name)")
    assert decided < ran, "a connector tool is executed before the gate has decided about it"
    assert body.index("if not decision.allowed:") < ran, "a denied connector call is reachable past the deny branch"


def test_the_loop_attaches_the_plugins_of_the_store_for_its_turn(monkeypatch):
    from core.agent import turn as turn_mod

    seen: list = []
    monkeypatch.setattr(turn_mod.sources_mod, "attach_mcp", lambda conn, trace_id=None: seen.append(trace_id) or "attached")
    loop = turn_mod.AgentLoop.__new__(turn_mod.AgentLoop)
    loop.conn = object()
    assert loop._attach_mcp("t7") == "attached" and seen == ["t7"], "no box driver is asked for: a room is the broker's"


def _started(world, broker, sentinel):  # noqa: F811
    world.install()
    attached = attach(world, broker)
    attached.boot_id(GET_ME)
    return attached


def test_a_tool_that_reports_a_failure_is_forwarded_as_words(world, broker, sentinel):  # noqa: F811
    attached = _started(world, broker, sentinel)
    broker.answers = [said("that path is outside the allowed roots", error=True)]
    failed = attached.call(GET_ME, {}, ticket="t", ns="work")
    assert isinstance(failed, session_mod.Failure) and "outside the allowed roots" in failed and "reported a failure" in failed


@pytest.mark.parametrize("code, status", [("expired", 403), ("replayed", 403), ("deadline", 504), ("flood", 502), ("busy", 503)])
def test_a_refusal_the_broker_makes_is_a_result_and_not_an_exception(world, broker, sentinel, code, status):  # noqa: F811
    attached = _started(world, broker, sentinel)
    broker.answers = [refused(status, code, "in the broker's own words")]
    failed = attached.call(GET_ME, {}, ticket="t", ns="work")
    assert isinstance(failed, session_mod.Failure) and "in the broker's own words" in failed


def test_a_broker_that_cannot_be_reached_is_a_result_too(world, sentinel):  # noqa: F811
    world.install()

    def down(*_):
        raise OSError("no route to rooms")

    attached = mcptools.attach(store=world.store, broker=RoomsBroker(down), trace_id=TRACE)
    with pytest.raises(session_mod.McpUnavailable, match="no route to rooms"):
        attached.boot_id(GET_ME)
    attached.close()


def test_a_call_with_no_ticket_is_not_sent_and_an_unstarted_room_answers_rather_than_raises(world, broker, sentinel):  # noqa: F811
    world.install()
    attached = attach(world, broker)
    assert "not running" in attached.call(GET_ME, {}, ticket="t", ns="work")
    attached.boot_id(GET_ME)
    unticketed = attached.call(GET_ME, {}, ticket="", ns="work")
    assert isinstance(unticketed, session_mod.Failure) and "ticket" in unticketed and broker.asked("POST", "/call") == []


def test_non_text_content_is_named_rather_than_dropped():
    assert "image returned" in session_mod._text_of({"content": [{"type": "image", "data": "..."}]})


@pytest.mark.parametrize("content", [5, True, "text", {"type": "text"}])
def test_a_result_whose_content_is_not_a_list_answers_rather_than_raises(world, broker, sentinel, content):  # noqa: F811
    assert "not a list" in session_mod._text_of({"content": content})
    attached = _started(world, broker, sentinel)
    broker.answers = [(200, {"result": {"content": content}, "stripped": {}})]
    assert "not a list" in attached.call(GET_ME, {}, ticket="t", ns="work")


def test_the_box_half_and_the_second_encoding_of_the_pin_are_gone():
    """The tools pin has one home (`core/plugins/domain/toolspin.py`), and a server is run in a room and nowhere else."""
    for root in ("core", "hostd"):
        for path in sorted((REPO / root).rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            assert "canonical_tools_sha256" not in text, f"{path.relative_to(REPO)} holds a second encoding of the tools pin"
    session = (REPO / "core" / "tools" / "mcp_session.py").read_text(encoding="utf-8")
    assert not re.search(r"run_in_box|openassist-mcp|\bshlex\b|closure_sha256", session), "the session speaks to a room and to nothing else"


@attack("rt-61")
def test_only_a_tool_the_spec_seals_as_a_read_has_its_answer_withheld_when_the_sentinel_is_not_told(world, broker, sentinel, monkeypatch):  # noqa: F811
    """The wiring of `Attached._reads` from the product's own store (docs/specs/read-leak.md, "How core tells the sentinel"): `get_me` is a read and `create_issue` is not. With the post to the
    sentinel failing, the read is withheld and the write's answer reaches the model, so a send that went out is never reported as failed and sent again."""
    from core.security import capability as capability_mod
    from core.security import turn as turn_mod

    world.install()
    attached = attach(world, broker)
    assert attached._reads == {GET_ME}, "the tools whose spec seals them as reads, by wire name"
    attached.boot_id(GET_ME)
    monkeypatch.setattr(turn_mod, "read_posted", lambda *a, **k: False)
    with capability_mod.use("turn-cap"):
        broker.answers = [said("octocat"), said("created issue 7")]
        assert attached.call(GET_ME, {}, ticket="t1", ns="work", span="s1") == turn_mod.NOT_RECORDED
        assert attached.call(CREATE_ISSUE, {"title": "x"}, ticket="t2", ns="work", span="s2") == "created issue 7"


def test_a_subagents_room_start_says_the_lineage_its_capability_was_minted_under(world, broker, sentinel):  # noqa: F811
    """Both children of a spawn were refused their first plugin read."""
    world.install()
    child = {"parent_trace_id": "parent-trace", "parent_span_id": "toolu_spawn", "depth": 1}
    attach(world, broker, lineage=child).boot_id(GET_ME)
    attach(world, broker).boot_id(GET_ME)
    ours, foreground = sentinel
    assert {k: ours[k] for k in ("parent_trace_id", "parent_span_id", "depth")} == child
    assert not {"parent_trace_id", "parent_span_id", "depth"} & set(foreground)


READ_SCOPE, SEND_SCOPE = "https://x.example/auth/mail.read", "https://x.example/auth/mail.send"


def granted(*scopes: str, connected: bool = True):
    return lambda: {"widgets-token": {"connected": connected, "scopes": list(scopes)}}


@pytest.fixture
def partial(world, monkeypatch):  # noqa: F811
    """`widgets` as it is when the owner signed in to a service and unticked what `create_issue` needs: its secret is an oauth row, the spec seals the scopes each tool needs."""
    from core.clients import hostd

    row = {"name": "widgets-token", "kind": "oauth", "service": "widgets", "scopes": [READ_SCOPE, SEND_SCOPE]}
    world.install(secrets=[row], tool_scopes={"get_me": [READ_SCOPE], "create_issue": [READ_SCOPE, SEND_SCOPE]})
    monkeypatch.setattr(hostd, "connector_status", granted(READ_SCOPE))
    return world


def test_a_tool_whose_scopes_the_grant_lacks_is_not_offered_to_the_model_and_the_others_are(partial, broker, sentinel):  # noqa: F811
    tools = offered(attach(partial, broker))

    assert GET_ME in tools and CREATE_ISSUE not in tools


def test_the_room_is_started_on_a_ticket_that_names_only_the_tools_the_grant_covers(partial, broker, sentinel):  # noqa: F811
    attached = attach(partial, broker)
    attached.boot_id(GET_ME)

    assert sentinel[0]["tool_input"]["tools"] == ["get_me"], "the sentinel's allow-list for the trace is what the grant covers"


def test_with_the_whole_grant_or_a_hostd_that_does_not_answer_every_tool_the_owner_has_on_is_offered(partial, broker, sentinel, monkeypatch):  # noqa: F811
    from core.clients import hostd

    monkeypatch.setattr(hostd, "connector_status", granted(READ_SCOPE, SEND_SCOPE))
    assert {GET_ME, CREATE_ISSUE} <= set(offered(attach(partial, broker)))

    def silent():
        raise hostd.HostdUnavailable("hostd is not running")

    monkeypatch.setattr(hostd, "connector_status", silent)
    assert {GET_ME, CREATE_ISSUE} <= set(offered(attach(partial, broker))), "a grant nobody knows leaves nothing off; hostd's start is the wall"


def test_a_grant_that_covers_none_of_the_tools_that_are_on_offers_the_plugin_nothing_and_says_why(partial, broker, sentinel, monkeypatch):  # noqa: F811
    from core.clients import hostd

    monkeypatch.setattr(hostd, "connector_status", granted(SEND_SCOPE))
    attached = attach(partial, broker)
    assert offered(attached) == {} and any("covers none of its tools" in line for line in attached.refusals)


def test_a_spec_that_seals_no_tool_scopes_is_offered_every_tool_and_hostd_is_not_asked_what_was_granted(world, broker, sentinel, monkeypatch):  # noqa: F811
    """Nothing is narrowed for the plugin installed before the entry sealed the scopes: every tool is offered."""
    from core.clients import hostd

    row = {"name": "widgets-token", "kind": "oauth", "service": "widgets", "scopes": [READ_SCOPE, SEND_SCOPE]}
    world.install(secrets=[row])
    asked: list[str] = []
    monkeypatch.setattr(hostd, "connector_status", lambda: asked.append("status") or granted(READ_SCOPE)())

    assert {GET_ME, CREATE_ISSUE} <= set(offered(attach(world, broker))) and asked == []


def test_a_broker_that_cannot_be_reached_may_have_taken_the_start_and_the_refusal_does_not_say_nothing_was_asked(world, sentinel):  # noqa: F811
    """The start request left, and nothing says it did not arrive: "Nothing was asked of the plugin" was a claim nobody could prove."""
    world.install()

    def down(*_):
        raise OSError("connection reset by peer")

    attached = mcptools.attach(store=world.store, broker=RoomsBroker(down), trace_id=TRACE)
    verdict = _decide(attached, lambda **_: pytest.fail("the sentinel was asked about a call with no room"))
    assert verdict.rule == "room-down" and verdict.transport is True
    assert "Nothing was asked" not in verdict.reason and "connection reset by peer" in verdict.reason
    assert "not known whether" in verdict.reason and "was not sent" in verdict.reason
    attached.close()


@pytest.mark.parametrize("answer", [refused(502, "engine", "the engine would not start the container"), refused(500, "boom", "it broke")])
def test_a_broker_that_failed_after_taking_the_start_is_a_transport_failure_too(world, broker, sentinel, answer):  # noqa: F811
    world.install()
    attached = attach(world, broker)
    broker.start_answer = answer
    verdict = _decide(attached, lambda **_: pytest.fail("asked"))
    assert verdict.transport is True and "Nothing was asked" not in verdict.reason


@pytest.mark.parametrize("answer", [
    refused(503, "busy", "1 connector is already running; one must finish first"),
    refused(403, "drift", "the connector lists other tools than the ones the user accepted, so its room was stopped"),
    refused(400, "digest_mismatch", "the ticket is on another spec than the room being started")])
def test_a_refusal_the_broker_made_before_anything_started_still_says_nothing_was_asked_and_is_not_a_transport_failure(
        world, broker, sentinel, answer):  # noqa: F811
    world.install()
    attached = attach(world, broker)
    broker.start_answer = answer
    verdict = _decide(attached, lambda **_: pytest.fail("asked"))
    assert verdict.transport is False and verdict.reason.endswith("Nothing was asked of the connector.")


def test_deleting_a_chat_stops_the_rooms_kept_for_it_and_no_other():
    seen: list[tuple[str, str]] = []

    def transport(method, path, body, headers):
        seen.append((method, path))
        if method == "GET":
            return 200, {"rooms": [{"room": Broker.room(1), "chat": "chat-1"}, {"room": Broker.room(2), "chat": ""}, {"room": Broker.room(3), "chat": "chat-2"}]}
        return 200, {"room": path.rsplit("/", 1)[1], "exit": 0}

    RoomsBroker(transport).stop_chat("chat-1")
    assert seen == [("GET", "/v1/rooms?stats=0"), ("DELETE", f"/v1/rooms/{Broker.room(1)}")]

"""Another space's plugin (a Personal chat called the Finance space's books)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from core.agent import gate as loopgate
from core.agent import spacehold
from core.spaces.domain.reach import reach_of
from core.tools import mcp as mcptools
from core.types import Context, Task
from tests.doubles import fresh_db, parent_run
from tests.plugins.store_room import world  # noqa: F401  (the fixture)

GET_ME, CREATE_ISSUE = "mcp__widgets__get_me", "mcp__widgets__create_issue"


def test_another_spaces_plugin_is_found_marked_with_its_space_and_a_call_to_it_waits_for_a_tap_on_a_card_naming_it(world, tmp_path):  # noqa: F811
    world.install()                                    # widgets: get_me (a read) at Allow, create_issue (a send) at Ask
    world.write("gazette")                             # the same tools, in no space: every chat's
    reach = reach_of("personal", [("money", "Finance", ["checked:widgets"]), ("personal", "Personal", [])])
    held = mcptools.attach(store=world.store, reach=reach)
    assert set(held.offered) == {"gazette"} and held.away_plugins == {"widgets"} and held.away_of(GET_ME) == ("Finance",)
    held.defer(window=200_000, hold=False)             # the chat's own plugins fit: they stay whole, and tool_search is there for the other space's

    first = [spec["function"]["name"] for spec in held.specs]
    assert first == ["tool_search", "mcp__gazette__get_me", "mcp__gazette__create_issue"], "the chat's own whole, another space's neither listed nor pinned"
    assert "widgets (2 tools; Finance space, asks the user first)" in held.specs[0]["function"]["description"]
    found = held.find({"queries": ["get_me"]})
    assert f"{GET_ME}: Who am I [loaded; Finance space, asks the user first]" in found and held.specs[-1]["function"]["name"] == GET_ME
    assert held.heal(CREATE_ISSUE).startswith(f"Loaded {CREATE_ISSUE}"), "a call by name loads it, as for any tool held back"

    conn = fresh_db(tmp_path / "t.db")
    trace = parent_run(conn)

    def decide(span: str, name: str, arguments: dict):
        return loopgate.decide(SimpleNamespace(id=span, name=name, arguments=arguments), conn=conn, task=Task(prompt="x", ns="work"),
                               ctx=Context(trace_id=trace), workdir=tmp_path, decided={}, done={}, wall_s=60.0,
                               authorize=lambda **_: pytest.fail("the sentinel is asked only after the tap"), rooms=held)

    verdict = decide("span-1", GET_ME, {})
    assert verdict.needs_approval and verdict.rule == spacehold.RULE
    assert verdict.reason == ("Widgets is a connector of your Finance space, and this chat is in Personal. "
                              "A yes lets this turn read it; a change or a send asks again.")
    assert [tuple(row) for row in conn.execute("SELECT tool, rule, reason FROM approvals WHERE trace_id = ?", (trace,))] == [(GET_ME, spacehold.RULE, verdict.reason)]

    with conn:
        conn.execute("UPDATE approvals SET decision = 'approved', decided_at = 1 WHERE trace_id = ?", (trace,))
    read_again = SimpleNamespace(id="span-2", name=GET_ME, arguments={})
    assert spacehold.hold_for(conn, read_again, rooms=held, trace_id=trace, ns="work", cwd="/w") is None, "the yes covers the connector's reads for the turn"
    send = decide("span-3", CREATE_ISSUE, {"title": "x"})
    assert send.needs_approval and send.reason.endswith("A yes is for this one call."), "a send asks again"
    refused = spacehold.hold_for(conn, read_again, rooms=held, trace_id=trace, ns="work", cwd="/w", unattended=True)
    assert not refused.allowed and not refused.needs_approval and "nobody is here to ask" in refused.reason
    assert spacehold.hold_for(conn, SimpleNamespace(id="s", name="mcp__gazette__get_me", arguments={}), rooms=held, trace_id=trace, ns="work", cwd="/w") is None


def test_a_plugin_whose_room_is_known_down_this_turn_is_refused_before_any_card(world, tmp_path):  # noqa: F811
    """A room that drifted, or whose start was refused, earlier in the turn cannot run the call a tap would allow, so no card is filed for it."""
    world.install()
    reach = reach_of("personal", [("money", "Finance", ["checked:widgets"]), ("personal", "Personal", [])])
    held = mcptools.attach(store=world.store, reach=reach)
    conn = fresh_db(tmp_path / "t.db")
    trace = parent_run(conn)

    def decide(span: str):
        return loopgate.decide(SimpleNamespace(id=span, name=GET_ME, arguments={}), conn=conn, task=Task(prompt="x", ns="work"),
                               ctx=Context(trace_id=trace), workdir=tmp_path, decided={}, done={}, wall_s=60.0,
                               authorize=lambda **_: pytest.fail("a room known down is not asked about"), rooms=held)

    session = held._by_tool[GET_ME][0]

    def refuse() -> str:
        raise mcptools.McpUnavailable("widgets: its room was not started: the broker refused the spec")

    session.boot_id = refuse
    with pytest.raises(mcptools.McpUnavailable):
        held.boot_id(GET_ME)
    verdict = decide("span-1")
    assert not verdict.needs_approval and not verdict.allowed and verdict.rule == "room-down"
    assert "the broker refused the spec" in verdict.reason
    session.down = "widgets was not started, so none of its tools ran: its tools changed"
    assert "its tools changed" in decide("span-2").reason
    assert conn.execute("SELECT COUNT(*) FROM approvals").fetchone()[0] == 0, "no card the owner could approve for nothing"


def test_a_chat_in_no_space_reads_any_spaces_plugin_with_no_card_and_a_change_still_asks(world, tmp_path):  # noqa: F811
    """Two folder listings in a chat with no space each raised a card. Such a chat crosses no line the owner drew by reading."""
    world.install()
    held = mcptools.attach(store=world.store, reach=reach_of(None, [("money", "Finance", ["checked:widgets"])]))
    assert held.away_of(GET_ME) == ("Finance",), "the connector is still another space's, found through tool_search"
    conn = fresh_db(tmp_path / "t.db")
    trace = parent_run(conn)

    def hold(name: str, **kw):
        return spacehold.hold_for(conn, SimpleNamespace(id=f"s-{name}", name=name, arguments={}), rooms=held, trace_id=trace, ns="work", cwd="/w", **kw)

    assert hold(GET_ME) is None and hold(GET_ME, unattended=True) is None
    send = hold(CREATE_ISSUE)
    assert send.needs_approval and send.reason.startswith("Widgets is a connector of your Finance space, and this chat is in no space.")
    named = mcptools.attach(store=world.store, reach=reach_of("personal", [("money", "Finance", ["checked:widgets"]), ("personal", "Personal", [])]))
    assert spacehold.hold_for(conn, SimpleNamespace(id="s-x", name=GET_ME, arguments={}), rooms=named, trace_id=trace, ns="work",
                              cwd="/w").needs_approval, "a read from another named space still asks"

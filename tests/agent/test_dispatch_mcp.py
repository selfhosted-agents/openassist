"""The MCP branch of `_dispatch_tool_calls` keeps the loop's two promises: the wall clock is checked after the call, and the ledger row says whether the call failed."""

from __future__ import annotations

import contextlib

import asyncio
from types import SimpleNamespace

from core.agent import citations
from core.agent import dispatch as dispatch_mod
from core.security import metered
from core.tools import folders, mcp_session
from core.types import Caps
from core.agent.dispatch import DispatchMixin
from core.agent.repeats import Refusals


class _Loop(DispatchMixin):
    def __init__(self):
        self.conn = None
        self.messages, self.events, self.reasons, self.hosts, self.allowed = [], [], [], [], []
        self._tool_calls_made = 0
        self._refusals = Refusals()
        self.unattended, self.offered, self.influenced_by = False, None, None

    def _stop_requested(self, ctx):
        return False

    def _append(self, message):
        self.messages.append(message)

    def _in_flight(self, name):
        self.flying = [*getattr(self, "flying", ()), name]
        return contextlib.nullcontext()

    def _tool_event(self, call, task, ctx, parent, began, **kw):
        self.events.append(("tool", kw["status"]))
        self.allowed.append(kw["allowed"])
        self.reasons.append(kw.get("reason"))
        self.hosts.append(kw.get("hosts"))
        return self.events[-1]

    def _terminal(self, task, ctx, status, started, note, detail=""):
        self.events.append(("terminal", status))
        return self.events[-1]


class _Attached:
    then = ""

    def __init__(self, output):
        self.output, self.ran = output, []

    def handles(self, name):
        return True

    def heal(self, name, arguments=None):
        return ""

    def then_of(self, name):
        return self.then if name != self.then else ""

    def hosts_of(self, name):
        return ("api.echo.example",)

    def roots_of(self, name):
        return ("/mnt/docs",)

    def spelled_bare(self, name, arguments):
        return folders.only_bare(arguments, (folders.Grant("echo", "/mnt/docs", "/Users/example/docs", False),))

    def call(self, name, arguments, *, ticket="", ns="", span=""):
        self.ran.append((name, arguments, ticket, ns))
        self.span = span
        return self.output


def _drive(monkeypatch, output, wall, ticket="", arguments=None):
    asked = []
    monkeypatch.setattr(dispatch_mod.loopgate, "decide", lambda *a, **kw: asked.append(kw) or SimpleNamespace(
        allowed=True, needs_approval=False, rule="ok", reason="", exec_ticket=ticket))
    loop = _Loop()
    loop.asked, loop.attached = asked, _Attached(output)
    call = SimpleNamespace(id="c1", name="mcp__echo__shout", arguments=arguments or {"text": "hi"})

    async def run():
        async for _ in loop._dispatch_tool_calls(
                [call], SimpleNamespace(ns="work"), SimpleNamespace(trace_id="t"), "/tmp",
                Caps(max_wall_clock_s=600), 0.0, "span", loop.attached, lambda: wall,
                None, {}, {}):
            pass

    asyncio.run(run())
    return loop


def test_an_mcp_call_runs_on_the_ticket_the_sentinel_minted_for_it_and_is_decided_with_the_attached_rooms(monkeypatch):
    loop = _drive(monkeypatch, "ok", wall=1, ticket="exec-ticket")
    assert loop.attached.ran == [("mcp__echo__shout", {"text": "hi"}, "exec-ticket", "work")]
    assert loop.asked[0]["rooms"] is loop.attached, "the gate starts the connector's room and binds the ticket to it"


def test_an_mcp_call_that_ends_past_the_wall_clock_ends_the_turn(monkeypatch):
    loop = _drive(monkeypatch, "ok", wall=999)
    assert loop.events[-1] == ("terminal", "budget_exceeded")
    assert loop._turn_ended is True


def test_an_mcp_call_is_ledgered_with_the_hosts_its_room_could_reach(monkeypatch):
    """The receipt names where a call could have gone, so the row the call writes carries what the plugin's accepted spec names."""
    assert _drive(monkeypatch, "HI", wall=1).hosts == [("api.echo.example",)]
    assert _drive(monkeypatch, mcp_session.Failure("boom"), wall=1).hosts == [("api.echo.example",)], "a failed call may have left too"


def test_a_plugin_that_failed_on_its_sign_in_is_filed_under_that_reason_and_the_model_is_handed_one_fixed_sentence(monkeypatch):
    """The platform says it (`core.runs.notices`): the row's reason names the cause, and the model is not given the plugin's words to narrate."""
    sentence = "shout reported a failure: failed to search: GET [link removed]: 401 Bad credentials []"
    loop = _drive(monkeypatch, mcp_session.Failure(sentence), wall=1)
    assert loop.events == [("tool", "error")] and loop.reasons == ["credential_refused"]
    told = loop.messages[0]["content"]
    assert "rejected its key or sign-in" in told and "Do not explain this error" in told
    assert "401" not in told and "Bad credentials" not in told and "<plugin-output" not in told


def test_a_plugin_that_failed_on_a_folder_it_was_given_is_filed_under_that_reason(monkeypatch):
    loop = _drive(monkeypatch, mcp_session.Failure("Error: ENOENT: no such file or directory, scandir '/mnt/docs'"), wall=1)
    assert loop.reasons == ["folder_missing"] and "ENOENT" not in loop.messages[0]["content"]
    assert "already been shown" in loop.messages[0]["content"], "a notice is drawn for this one, so it is true"


OUTSIDE = "write_file reported a failure: Error: Access denied - path outside allowed directories: {path} not in /mnt/docs"


def test_a_name_with_no_folder_in_front_is_the_models_to_fix_so_no_notice_is_drawn_and_it_is_told_where_to_call_again(monkeypatch):
    """#115: "todo.txt" was read against the room's own folder, refused as outside the folders, and the owner was told to "Choose folders"."""
    for given in ({"path": "todo.txt", "content": "x"}, {"path": "Projects/todo.txt", "content": "x"}):
        loop = _drive(monkeypatch, mcp_session.Failure(OUTSIDE.format(path="/app/" + given["path"])), wall=1, arguments=given)
        assert loop.reasons == ["folder_elsewhere"], "the row a surface draws no notice from"
        told = loop.messages[0]["content"]
        assert "/mnt/docs" in told and "full path" in told and "do not ask the user to add a folder" in told
        assert "already been shown" not in told, "the owner is shown nothing, so the model is not told they were"


def test_a_move_from_a_given_folder_to_a_bare_name_is_the_models_spelling_too(monkeypatch):
    """#124 review: `/mnt/docs/a.txt` to `b.txt` was read as the owner's "Choose folders" because the granted source was an absolute path."""
    given = {"source": "/mnt/docs/a.txt", "destination": "b.txt"}
    loop = _drive(monkeypatch, mcp_session.Failure(OUTSIDE.format(path="/app/b.txt")), wall=1, arguments=given)
    assert loop.reasons == ["folder_elsewhere"]
    told = loop.messages[0]["content"]
    assert "/mnt/docs" in told and "full path" in told and "already been shown" not in told


def test_an_absolute_path_outside_every_folder_is_still_the_owners_notice(monkeypatch):
    for given in ({"path": "/Users/example/elsewhere/todo.txt", "content": "x"}, {"path": "~/todo.txt", "content": "x"},
                  {"source": "a.txt", "destination": "/tmp/b.txt"}):
        loop = _drive(monkeypatch, mcp_session.Failure(OUTSIDE.format(path="/tmp/b.txt")), wall=1, arguments=given)
        assert loop.reasons == ["folder_not_allowed"], given
        assert "already been shown" in loop.messages[0]["content"] and "full path" not in loop.messages[0]["content"]


def test_a_tool_call_says_it_has_begun_before_the_sentinel_is_asked_so_a_web_fetch_the_gateway_performs_is_seen_while_it_is_under_way(monkeypatch):
    seen = []
    monkeypatch.setattr(metered, "_LIVE_TOOL", lambda trace_id, span_id, tool, *_: seen.append(("began", trace_id, span_id, tool)))
    monkeypatch.setattr(dispatch_mod.loopgate, "decide", lambda *a, **kw: seen.append("decide") or SimpleNamespace(
        allowed=True, needs_approval=False, rule="ok", reason="", exec_ticket=""))
    loop = _Loop()
    loop.attached = _Attached("ok")
    call = SimpleNamespace(id="c1", name="mcp__echo__shout", arguments={})

    async def run():
        async for _ in loop._dispatch_tool_calls([call], SimpleNamespace(ns="work"), SimpleNamespace(trace_id="t"), "/tmp", Caps(max_wall_clock_s=600), 0.0, "span",
                                                 loop.attached, lambda: 1, None, {}, {}):
            pass

    asyncio.run(run())

    assert seen == [("began", "t", "c1", "mcp__echo__shout"), "decide"]


class _Reads(_Attached):
    """A turn whose plugin has no tools of its own: the built-in tools go through the gate and `perform`."""
    reads: frozenset = frozenset()

    def handles(self, name):
        return False


def _announced(monkeypatch, decision, *, done=None, name="memory_search", critic=None):
    """One call through `_dispatch_tool_calls` with the gate answering `decision`; `seen` is, in order, what the loop said was happening and what it recorded."""
    seen = []
    monkeypatch.setattr(metered, "_LIVE_TOOL", lambda trace_id, span_id, tool, *_: seen.append(("began", span_id)))
    monkeypatch.setattr(metered, "_LIVE_SETTLE", lambda trace_id, span_id: seen.append(("settled", span_id)))
    monkeypatch.setattr(dispatch_mod.loopgate, "decide", lambda *a, **kw: seen.append("decide") or decision)
    monkeypatch.setattr(dispatch_mod.tools_mod, "refused_by_the_door", lambda *a, **kw: None)
    monkeypatch.setattr(dispatch_mod.reads_mod, "shown", lambda tool, span, result, arguments=None: result)
    monkeypatch.setattr(dispatch_mod.tools_mod, "perform", lambda *a, **kw: seen.append("perform") or SimpleNamespace(text="ok", reason=None, status="ok"))
    monkeypatch.setattr(dispatch_mod.looprecord, "recorded", lambda result: {"says": "ok", "status": "ok"})
    monkeypatch.setattr(dispatch_mod.critic_mod, "reviewer_for", lambda client, model: (client, model))
    monkeypatch.setattr(dispatch_mod.goal_mod, "task_for", lambda conn, trace, prompt: prompt)
    monkeypatch.setattr(dispatch_mod.critic_mod, "review", lambda *a, **kw: seen.append("critic") or critic or SimpleNamespace(challenged=False, discarded=False, reason=""))
    monkeypatch.setattr(_Loop, "_tool_event", lambda self, call, *a, **kw: seen.append(("event", kw["status"])) or ("tool", kw["status"]))
    monkeypatch.setattr(_Loop, "_result_message", lambda self, call, text, number: {"role": "tool", "content": text}, raising=False)
    monkeypatch.setattr(_Loop, "_claim", lambda self, worked: None, raising=False)
    monkeypatch.setattr(_Loop, "_conversation_of", lambda self, trace: "", raising=False)
    monkeypatch.setattr(_Loop, "_past_the_wall", lambda *a, **kw: None, raising=False)
    monkeypatch.setattr(_Loop, "_checkpoint", lambda *a, **kw: None, raising=False)
    loop = _Loop()
    loop.attached, loop.client, loop.model, loop._challenged, loop.pending_approval = _Reads("unused"), None, "m", {}, None
    call = SimpleNamespace(id="c1", name=name, arguments={"query": "x"})

    async def run():
        async for _ in loop._dispatch_tool_calls([call], SimpleNamespace(ns="work", prompt="p"), SimpleNamespace(trace_id="t"), "/tmp", Caps(max_wall_clock_s=600), 0.0, "span",
                                                 loop.attached, lambda: 1, None, {}, done if done is not None else {}):
            pass

    asyncio.run(run())
    return seen


def _verdict(**kw):
    return SimpleNamespace(**{"allowed": True, "needs_approval": False, "rule": "ok", "reason": "", "exec_ticket": "", **kw})


def test_a_call_the_gate_refuses_is_settled_the_moment_it_is_known_not_to_run_and_before_its_row_lands(monkeypatch):
    seen = _announced(monkeypatch, _verdict(allowed=False, rule="egress-not-allowlisted", reason="no"))
    assert seen == [("began", "c1"), "decide", ("settled", "c1"), ("event", "denied")]


def test_a_listener_that_breaks_never_fails_the_settle(monkeypatch):
    monkeypatch.setattr(metered, "_LIVE_SETTLE", None)
    metered.tool_settled("t", "c1")
    monkeypatch.setattr(metered, "_LIVE_SETTLE", lambda *a: 1 / 0)
    metered.tool_settled("t", "c1")


def test_a_start_nobody_listens_for_or_a_listener_that_breaks_never_fails_the_call(monkeypatch):
    monkeypatch.setattr(metered, "_LIVE_TOOL", None)
    metered.tool_started("t", "c1", "bash")
    monkeypatch.setattr(metered, "_LIVE_TOOL", lambda *a: 1 / 0)
    metered.tool_started("t", "c1", "bash")


class Healing(_Attached):
    def heal(self, name, arguments=None):
        return f"Loaded {name}; call it again with the same arguments."


def _heal(monkeypatch, *, offered=None, narrowed=None):
    """One call to a tool the run holds back, with `decide` recording whether it was asked."""
    decided = []
    monkeypatch.setattr(dispatch_mod.loopgate, "decide", lambda *a, **kw: decided.append(a) or SimpleNamespace(
        allowed=True, needs_approval=False, rule="ok", reason="", exec_ticket=""))
    monkeypatch.setattr(dispatch_mod.loopgate, "narrowed", lambda trace, name, offered: narrowed)
    loop, call = _Loop(), SimpleNamespace(id="c1", name="mcp__echo__shout", arguments={"text": "hi"})
    loop.attached, loop.offered = Healing("unused"), offered
    asyncio.run(_run(loop, call))
    return loop, decided


def test_a_call_to_a_tool_the_run_holds_back_loads_it_and_runs_nothing_and_asks_the_sentinel_nothing(monkeypatch):
    """The model knew the tool by name and was not shown it. Nothing runs on this call, so there is nothing to decide: the repeat is the call the sentinel sees."""
    loop, decided = _heal(monkeypatch)

    assert decided == [] and loop.attached.ran == [], "no gate, no room"
    assert loop.events == [("tool", "loaded")] and loop.allowed == [None], "a row of its own, decided by nobody: it never counts as a call that ran"
    assert loop.messages == [{"role": "tool", "tool_call_id": "c1", "name": "mcp__echo__shout",
                              "content": citations.told("Loaded mcp__echo__shout; call it again with the same arguments.")}]


async def _run(loop, call, trace_id="t"):
    async for _ in loop._dispatch_tool_calls(
            [call], SimpleNamespace(ns="work"), SimpleNamespace(trace_id=trace_id), "/tmp",
            Caps(max_wall_clock_s=600), 0.0, "span", loop.attached, lambda: 1, None, {}, {}):
        pass


def test_a_big_plugin_answer_reaches_the_model_cut_inside_its_fence_with_the_platforms_line_after_it(monkeypatch):
    """The fence is what makes a stranger's words data. The cut keeps both its tags, and the line that says how to read the rest is outside them."""
    from core.config import fence

    with fence.use("a-chat"):
        loop = _drive(monkeypatch, "page " + "p" * 80_000, wall=1)
    said = loop.messages[0]["content"]
    assert said.count("<" + fence.STEM) == 1 and said.count("</" + fence.STEM) == 1
    assert said.index("</" + fence.STEM) < said.index("recall_output(") and len(said) < 3_000


def test_a_call_a_turns_group_already_ran_is_not_announced_again_by_the_loop(monkeypatch):
    """A call the group already ran is recorded, not announced or run again."""
    seen = _announced(monkeypatch, _verdict(), done={"c1": SimpleNamespace(text="ok", reason=None)})
    assert ("began", "c1") not in seen and ("event", "ok") in seen and "perform" not in seen
    seen = _announced(monkeypatch, _verdict())
    assert seen[:3] == [("began", "c1"), "decide", "perform"], "a call nothing ran before is announced, then decided, then run"


def test_a_tool_search_is_answered_from_the_attached_plugins_and_runs_no_room(monkeypatch):
    """A tool search is answered from the attached plugins and runs no room."""
    class Searching(_Attached):
        def handles(self, name):
            return name != "tool_search"

        def find(self, arguments):
            self.asked = arguments
            return "mcp__echo__shout: Shout [loaded]"

    monkeypatch.setattr(dispatch_mod.loopgate, "decide", lambda *a, **kw: SimpleNamespace(
        allowed=True, needs_approval=False, rule="ok", reason="", exec_ticket=""))
    loop, call = _Loop(), SimpleNamespace(id="c1", name="tool_search", arguments={"queries": ["shout"]})
    loop.attached = Searching("unused")

    asyncio.run(_run(loop, call))
    assert loop.events == [("tool", "ok")] and loop.attached.ran == [] and loop.attached.asked == {"queries": ["shout"]}
    assert "mcp__echo__shout" in str(loop.messages[0]) and "[Source" not in str(loop.messages[0]), "nothing in it to cite"


def test_a_turn_that_offers_no_plugin_tool_or_a_tool_a_skill_narrowed_away_is_not_told_it_was_loaded(monkeypatch):
    """A tool the turn never offered goes to the gate, not to a loaded answer."""
    loop, decided = _heal(monkeypatch, offered=frozenset({"memory_search"}))
    assert loop.events == [("tool", "ok")] and len(decided) == 1, "tools=memory: the call goes to the gate, which refuses it in its own words"
    loop, decided = _heal(monkeypatch, narrowed="shout is not offered while the skill is loaded")
    assert loop.events == [("tool", "ok")] and len(decided) == 1


def test_a_missing_file_is_the_plugins_own_error_with_a_way_on_and_never_the_folder_notice(monkeypatch):
    """A missing file is the plugin's own error with a way on, never the folder notice."""
    said = "Error: ENOENT: no such file or directory, open '/mnt/docs/notes.md'"
    loop = _drive(monkeypatch, mcp_session.Failure(said), wall=1)
    assert loop.reasons == ["exception"], "no notice is drawn, so none is claimed"
    told = loop.messages[0]["content"]
    assert "notes.md" in told and "ENOENT" in told, "the model reads what the connector said"
    assert "already been shown" not in told and "Do not explain" not in told
    assert "List the folder" in told and told.index("ENOENT") < told.index("nearest"), "the way on follows the connector's words"
    assert told.rindex("</plugin-output") < told.index("List the folder"), "and sits outside their data"


def _clicked(monkeypatch, follow_on, trace_id="t"):
    """A click whose checked entry runs a read after it (`then`); `follow_on` is the gate's verdict for that read."""
    asked = []
    monkeypatch.setattr(dispatch_mod.loopgate, "decide", lambda call, **kw: asked.append((call, kw)) or (
        follow_on if call.name == "mcp__web__look" else _verdict(exec_ticket="click-ticket")))
    loop = _Loop()
    loop.attached = _Attached("Clicked the link.")
    loop.attached.then, loop.attached.call = "mcp__web__look", lambda name, arguments, **kw: (
        loop.attached.ran.append((name, arguments, kw["ticket"], kw["span"])) or ("PAGE heading Checkboxes" if name.endswith("look") else "Clicked the link."))
    asyncio.run(_run(loop, SimpleNamespace(id="c1", name="mcp__web__click", arguments={"ref": "e5"}), trace_id))
    return loop, asked


def test_a_click_result_carries_the_page_once_read_on_its_own_ticket_and_fenced_as_outside_text(monkeypatch):
    """One call instead of action and snapshot. The read is its own call to the sentinel, asked as unattended so it files no card."""
    from core.config import fence

    with fence.use("a-chat"):
        loop, asked = _clicked(monkeypatch, _verdict(exec_ticket="look-ticket"))
    assert loop.attached.ran == [("mcp__web__click", {"ref": "e5"}, "click-ticket", "c1"), ("mcp__web__look", {}, "look-ticket", "c1" + dispatch_mod.inline_mod.THEN)]
    (_, first), (then, kw) = asked
    assert (then.id, then.arguments, kw["unattended"], kw["consume_hold"], kw["rooms"]) == ("c1" + dispatch_mod.inline_mod.THEN, {}, True, False, loop.attached)
    assert loop.events == [("tool", "ok"), ("tool", "ok")] and len(loop.messages) == 1, "two rows, one answer"
    assert loop.flying == ["mcp__web__click", "mcp__web__look"], "a Stop names the read as cut, as it does the click"
    told = loop.messages[0]["content"]
    assert told.count("PAGE heading Checkboxes") == 1 and told.count("<" + fence.STEM) == 2 and told.count("</" + fence.STEM) == 2
    assert told.index("Clicked the link.") < told.index("Output of look from the web connector.") < told.index("PAGE heading")


def test_a_read_the_sentinel_would_ask_about_or_refuse_is_not_run_after_the_click(monkeypatch):
    for verdict in (_verdict(needs_approval=True, allowed=False), _verdict(allowed=False, rule="no")):
        loop, _ = _clicked(monkeypatch, verdict)
        assert [name for name, *_ in loop.attached.ran] == ["mcp__web__click"] and loop.events == [("tool", "ok")]
        assert "PAGE" not in loop.messages[0]["content"]


def test_a_tasks_click_asks_no_read_after_it_so_the_sentinel_never_parks_one_for_the_morning(monkeypatch):
    from core.util import parkfiles

    loop, asked = _clicked(monkeypatch, _verdict(exec_ticket="look-ticket"), trace_id=f"{parkfiles.TASK_LEG_PREFIX}abc")
    assert [call.name for call, _ in asked] == ["mcp__web__click"] and [name for name, *_ in loop.attached.ran] == ["mcp__web__click"]
    assert loop.events == [("tool", "ok")]

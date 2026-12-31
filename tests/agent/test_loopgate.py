"""Which of the four answers decides one tool call, and that only one of them does."""

from __future__ import annotations

from pathlib import Path

import pytest

from core.sandbox.runner import client as runner_client

from core.agent import gate as loopgate
from core.agent import toolbox as tools_mod
from core.runs.record import ToolResult
from core.security.gateway_client import Decision, Run
from core.types import Context, Task
from tests.security.attacks import attack


class _Call:
    """One tool call, in the shape the model's own client produces."""

    def __init__(self, name: str, arguments: dict, id: str = "c1") -> None:
        self.name, self.arguments, self.id = name, arguments, id


@pytest.fixture()
def world(tmp_path, monkeypatch):
    """A gate with nothing arranged: no group verdict, and a gateway that refuses."""
    calls: dict[str, list] = {"authorize": [], "gateway": []}

    def refusing_authorize(**kwargs):
        calls["authorize"].append(kwargs)
        return Decision("deny", "tool-not-allowed", "nothing arranged this")

    def refusing_gateway(name, arguments, **kwargs):
        calls["gateway"].append((name, arguments, kwargs))
        return Run(decision=Decision("deny", "tool-denied", "nothing arranged this"),
                   ran=False), None

    monkeypatch.setattr(tools_mod, "run_through_the_gateway", refusing_gateway)
    return {"calls": calls, "authorize": refusing_authorize, "workdir": tmp_path}


def _decide(world, call, *, decided=None, done=None):
    return loopgate.decide(
        call, conn=None, task=Task(prompt="x", ns="work"), ctx=Context(trace_id="t"),
        workdir=Path(world["workdir"]),
        decided=decided if decided is not None else {},
        done=done if done is not None else {},
        wall_s=30.0, authorize=world["authorize"])


def test_a_verdict_already_taken_for_the_group_is_not_asked_for_twice(world):
    already = Decision("allow", "allowed", "decided with its siblings")

    got = _decide(world, _Call("memory_search", {"query": "x"}), decided={"c1": already})

    assert got is already
    assert world["calls"]["authorize"] == [], "a call already decided was decided again"


def test_a_fetch_is_decided_and_performed_in_one_round_trip(world, monkeypatch):
    def performing(name, arguments, **kwargs):
        world["calls"]["gateway"].append((name, arguments, kwargs))
        return Run(decision=Decision("allow", "allowed", "ok"), ran=True,
                   status=200, body="hello"), "HTTP 200\nhello"

    monkeypatch.setattr(tools_mod, "run_through_the_gateway", performing)
    done: dict = {}

    got = _decide(world, _Call("web_fetch", {"url": "https://example.com/x"}), done=done)

    assert got.allowed
    assert world["calls"]["authorize"] == [], (
        "the gate asked twice for one call: once to decide it and once to perform it, which "
        "is the second decision this shape exists to remove")
    assert done["c1"] == ToolResult("HTTP 200\nhello"), (
        "the answer the gateway already produced was not carried forward, so the loop would "
        "make the request a second time to get it")


def test_an_allow_the_gateway_did_not_perform_is_reported_and_not_re_run(world, monkeypatch):
    def not_performed(name, arguments, **kwargs):
        return Run(decision=Decision("allow", "allowed", "no policy rule blocked this call"),
                   ran=False, not_run="already_ran",
                   note="this exact call has already run on this machine"), None

    monkeypatch.setattr(tools_mod, "run_through_the_gateway", not_performed)
    done: dict = {}

    got = _decide(world, _Call("web_fetch", {"url": "https://example.com/x"}), done=done)

    assert got.allowed
    assert done["c1"].text.startswith("Not run [already_ran]: this exact call"), (
        f"an allow the gateway did not perform was reported as {done['c1']!r}. `Refused` is "
        f"reserved for a rule saying no, and the reason on an allow is the terminal rule's "
        f"own words — that nothing blocked it.")
    assert done["c1"].reason == "not_run"


def test_a_call_with_nothing_to_decide_is_not_a_refusal(world, monkeypatch):
    """`web_fetch` with no url never reaches the gateway, so no rule ran."""
    monkeypatch.setattr(tools_mod, "run_through_the_gateway",
                        lambda name, arguments, **kwargs: (None, "web_fetch needs a url."))
    done: dict = {}

    got = _decide(world, _Call("web_fetch", {}), done=done)

    assert got.allowed and not got.needs_approval, (
        "a malformed call was recorded as refused, which attributes it to a rule")
    assert done["c1"] == ToolResult("web_fetch needs a url.", "malformed_call")


#: the call an endpoint handed over when the model wrote its call's markup into the arguments.
MARKUP_IN_THE_ARGUMENTS = {"arguments": '{"command":"cd project-HEAD && python -m pip list | grep pytest"}}\n</invoke>'}


@pytest.mark.parametrize("arguments", [MARKUP_IN_THE_ARGUMENTS, {}, {"arguments": "arguments"}, {"_raw": "bash(command=ls"}, {"command": None}])
def test_a_shell_call_that_leaves_out_its_command_is_told_to_the_model_and_never_becomes_a_card(world, arguments):
    """No gate is asked and nothing runs: the model reads which argument it left out and sends the call again."""
    done: dict = {}
    got = _decide(world, _Call("bash", arguments), done=done)
    assert got is loopgate.MALFORMED_CALL and not got.needs_approval
    assert done["c1"].reason == "malformed_call" and "was not run and nobody was asked" in done["c1"].text and "again" in done["c1"].text
    assert world["calls"] == {"authorize": [], "gateway": []}, "a call with nothing to decide was asked about"


@pytest.mark.parametrize("tool", ["web_fetch", "mcp__filesystem__write_file"])
def test_arguments_that_were_not_json_are_told_to_the_model_on_any_tool(world, tool):
    """A user was offered Allow on calls nothing could read. A plugin's tool and one the gateway performs are refused alike."""
    done: dict = {}
    got = _decide(world, _Call(tool, {"_raw": '{"path": "/x"'}), done=done)
    assert got is loopgate.MALFORMED_CALL and "not valid JSON" in done["c1"].text
    assert world["calls"] == {"authorize": [], "gateway": []}


def test_negative_control_a_shell_call_with_its_command_goes_to_the_gate(world):
    done: dict = {}
    got = _decide(world, _Call("bash", {"command": "python -m pip list"}), done=done)
    assert got is not loopgate.MALFORMED_CALL and done == {}, "a call that carries its command was taken for one that left it out"


def test_everything_else_goes_through_the_ordinary_gate(world):
    """The tools this process performs: the gateway answers whether they may, and this process does them."""
    got = _decide(world, _Call("memory_search", {"query": "x"}))

    assert not got.allowed and got.rule == "tool-not-allowed"
    assert len(world["calls"]["authorize"]) == 1, "the gate was not asked at all"
    asked = world["calls"]["authorize"][0]
    assert asked["tool"] == "memory_search"
    assert asked["ns"] == "work"
    assert "brains" not in asked, "a granted set reached the gate; there is one folder"
    assert world["calls"]["gateway"] == [], (
        "a tool this process performs was handed to the gateway to run")


@pytest.mark.parametrize("tool", sorted(tools_mod.PERFORMED_BY_THE_GATEWAY))
def test_every_tool_the_gateway_performs_takes_the_one_round_trip(tool, world):
    """The set and the branch agree."""
    _decide(world, _Call(tool, {}))
    assert world["calls"]["gateway"], f"{tool} did not go to the gateway to be performed"
    assert world["calls"]["authorize"] == [], f"{tool} was decided twice"


# --------------------------------------------- the resume path's own boot id (round-1 review) --


@attack("gh-580")
def test_the_resume_path_fetches_the_boot_id_fresh_so_a_restart_while_pending_still_runs(
        monkeypatch):
    from core.agent import gate as loopgate

    # A FAKE THAT TELLS THE TWO ASKS APART: refresh=True (the resume path, after this fix)
    # answers with the boot the runner rotated TO; refresh=False (the cache a `decide()` call
    # made before the wait would still be holding) answers with the one it rotated AWAY FROM.
    def fake_boot_id(*, refresh=False):
        return "boot-after-restart" if refresh else "boot-before-restart"
    monkeypatch.setattr(runner_client, "boot_id", fake_boot_id)

    captured: dict = {}

    def fake_authorize(**kwargs):
        captured.update(kwargs)
        return Decision("allow", "allowed", "ok", exec_ticket="tkt-fresh")

    ticket_out: dict = {}
    refused = loopgate.guard_refuses_the_resume(
        {"tool": "bash", "span_id": "s1", "arguments": {"command": "echo hi"}},
        approval=None, ns="work", workdir=Path("/workspace"), trace_id="t1",
        authorize=fake_authorize, conn=None, ticket_out=ticket_out)

    assert refused is None, refused
    assert captured["runner_boot"] == "boot-after-restart", (
        "guard_refuses_the_resume authorized against the stale cached boot id — the ticket "
        "it mints would verify wrong_boot at the runner it is actually about to reach, and "
        "resume.py has no retry for that: the tap is already spent by the time it finds out")
    assert ticket_out["ticket"] == "tkt-fresh"


def test_a_passing_twin_proves_the_cached_path_would_have_burned_the_tap(monkeypatch):
    from core.agent import gate as loopgate

    def fake_boot_id(*, refresh=False):
        return "boot-after-restart" if refresh else "boot-before-restart"
    monkeypatch.setattr(runner_client, "boot_id", fake_boot_id)

    assert loopgate._runner_boot_for("bash") == {"runner_boot": "boot-before-restart"}


# ------------------------------------ a resume checks the runner is there BEFORE it spends --


def _resume_bash(monkeypatch, *, boot: str, tool: str = "bash"):
    monkeypatch.setattr(runner_client, "boot_id", lambda *, refresh=False: boot)
    presented: list[dict] = []

    def recording_authorize(**kwargs):
        presented.append(kwargs)
        return Decision("allow", "allowed", "ok", exec_ticket="tkt")

    ticket_out: dict = {}
    refused = loopgate.guard_refuses_the_resume(
        {"tool": tool, "span_id": "s1", "arguments": {"command": "echo hi"}},
        approval=None, ns="work", workdir=Path("/workspace"), trace_id="t1",
        authorize=recording_authorize, conn=None, ticket_out=ticket_out)
    return refused, presented, ticket_out


def test_a_resume_while_the_runner_is_down_is_refused_and_the_tap_is_not_spent(monkeypatch):
    monkeypatch.setenv("OPENASSIST_RUNNER_SOCKET", "/run/runner.sock")
    monkeypatch.setattr("core.sandbox.registry.in_container", lambda: False)  # the socket alone decides
    refused, presented, ticket_out = _resume_bash(monkeypatch, boot="")

    assert refused is not None and "runner" in refused, refused
    assert "not spent" in refused, refused
    assert presented == [], "the tap was presented to the sentinel while the runner was down"
    assert ticket_out == {}


def test_a_tapped_call_an_edit_left_without_a_required_argument_is_not_said_to_be_unverified(monkeypatch):
    monkeypatch.setenv("OPENASSIST_SANDBOX_DRIVER", "host")
    monkeypatch.setattr("core.sandbox.registry.in_container", lambda: False)
    reason = 'mcp__widgets__create_issue is set to Ask, and its card must show "title", which this call leaves out.'

    def refusing(**kwargs):
        return Decision("deny", "plugin-argument-missing", reason)

    refused = loopgate.guard_refuses_the_resume(
        {"tool": "write_note", "span_id": "s1", "arguments": {"title": ""}}, approval=None, ns="work",
        workdir=Path("/workspace"), trace_id="t1", authorize=refusing, conn=None)
    assert refused == f"Refused by the guard [plugin-argument-missing]: {reason}"


def test_a_passing_twin_proves_a_resume_with_the_runner_up_spends_the_tap_as_before(
        monkeypatch):
    monkeypatch.setenv("OPENASSIST_RUNNER_SOCKET", "/run/runner.sock")
    refused, presented, ticket_out = _resume_bash(monkeypatch, boot="boot-1")

    assert refused is None, refused
    assert len(presented) == 1 and presented[0]["runner_boot"] == "boot-1"
    assert ticket_out == {"ticket": "tkt", "posture": None}


def test_a_resume_with_no_runner_lane_at_all_is_not_refused_for_a_missing_boot_id(
        monkeypatch):
    """The refusal is for a runner that SHOULD be there."""
    monkeypatch.delenv("OPENASSIST_RUNNER_SOCKET", raising=False)
    monkeypatch.setenv("OPENASSIST_SANDBOX_DRIVER", "host")
    monkeypatch.setattr("core.sandbox.registry.in_container", lambda: False)

    refused, presented, _ = _resume_bash(monkeypatch, boot="")
    assert refused is None and len(presented) == 1

    monkeypatch.setenv("OPENASSIST_RUNNER_SOCKET", "/run/runner.sock")
    refused, presented, _ = _resume_bash(monkeypatch, boot="", tool="write_note")
    assert refused is None and len(presented) == 1


def test_a_resume_inside_a_container_with_no_socket_configured_is_refused_too(monkeypatch):
    monkeypatch.delenv("OPENASSIST_RUNNER_SOCKET", raising=False)
    monkeypatch.setattr("core.sandbox.registry.in_container", lambda: True)

    refused, presented, _ = _resume_bash(monkeypatch, boot="")
    assert refused is not None and presented == []


# ----------------------- the first leg checks the runner is there BEFORE it asks the sentinel --


def _first_leg_bash(world, monkeypatch, *, boot: str, tool: str = "bash"):
    monkeypatch.setattr(runner_client, "boot_id", lambda *, refresh=False: boot)
    args = {"command": "echo hi"} if tool == "bash" else {"query": "x"}
    return _decide(world, _Call(tool, args))


def test_a_first_leg_while_the_runner_is_down_is_refused_before_the_guard_is_asked(
        world, monkeypatch):
    monkeypatch.setenv("OPENASSIST_RUNNER_SOCKET", "/run/runner.sock")
    monkeypatch.setattr("core.sandbox.registry.in_container", lambda: False)

    got = _first_leg_bash(world, monkeypatch, boot="")

    assert not got.allowed and not got.needs_approval, got
    assert got.rule == "runner-down" and "runner" in got.reason, got.reason
    assert world["calls"]["authorize"] == [], "the sentinel was asked while the runner was down"


def test_a_passing_twin_proves_a_first_leg_with_the_runner_up_is_asked_as_before(
        world, monkeypatch):
    monkeypatch.setenv("OPENASSIST_RUNNER_SOCKET", "/run/runner.sock")
    _first_leg_bash(world, monkeypatch, boot="boot-1")
    assert [c["runner_boot"] for c in world["calls"]["authorize"]] == ["boot-1"]

    world["calls"]["authorize"].clear()
    _first_leg_bash(world, monkeypatch, boot="", tool="memory_search")
    assert len(world["calls"]["authorize"]) == 1


def test_the_resume_refusal_carries_its_rule_in_brackets_and_logs_trace_and_span(
        monkeypatch, caplog):
    monkeypatch.setenv("OPENASSIST_RUNNER_SOCKET", "/run/runner.sock")
    monkeypatch.setattr("core.sandbox.registry.in_container", lambda: False)
    with caplog.at_level("WARNING", logger=loopgate.log.name):
        refused, presented, _ = _resume_bash(monkeypatch, boot="")

    assert refused is not None and "[runner-down]" in refused, refused
    assert presented == []
    assert any("t1" in r.getMessage() and "s1" in r.getMessage() for r in caplog.records), (
        "the refusal wrote no log line naming its trace and span")

"""A tool call that failed says why as a value, never only as prose in `says`."""

from __future__ import annotations

import pytest

from core.runs import record as looprecord
from core.agent import toolbox as tools_mod
from core.security import gateway_client
from core.security.gateway_client import Decision, Run
from tests.doubles import fresh_db, use_page_reader

ALLOW = Decision("allow", "approved-by-owner", "the owner tapped approve")
#: `gateway/internal/broker/search.go`'s own sentence for an engine that refused.
REFUSED = ("the search engine refused (HTTP 403); nothing was found, so say so rather "
           "than guess")
RESULTS = "Fernhollow forecast · https://weather.example/bd · rain after noon"


def _gateway_answers(monkeypatch, run: Run) -> None:
    monkeypatch.setattr(gateway_client, "execute", lambda **_: run)


def _search(tmp_path) -> looprecord.ToolResult:
    return tools_mod.perform("web_search", {"query": "fernhollow weather"}, conn=None,
                             ns="work", cwd=tmp_path)


def _fetch(tmp_path) -> looprecord.ToolResult:
    return tools_mod.perform("web_fetch", {"url": "https://weather.example/bd", "prompt": "will it rain?"},
                             conn=None, ns="work", cwd=tmp_path)


def test_a_refused_search_answers_search_refused_and_the_engines_sentence(monkeypatch,
                                                                         tmp_path):
    """The owner's own failure: an approved search the engine refused."""
    _gateway_answers(monkeypatch, Run(decision=ALLOW, ran=True, status=403,
                                      outcome="refused", note=REFUSED))
    refused = _search(tmp_path)
    assert refused == looprecord.ToolResult(f"Search: {REFUSED}.", "search_refused")
    assert looprecord.recorded(refused)["status"] == "error"

    _gateway_answers(monkeypatch, Run(decision=ALLOW, ran=True, status=202,
                                      outcome="anomaly", note=REFUSED))
    assert _search(tmp_path).reason == "search_refused"

    _gateway_answers(monkeypatch, Run(decision=ALLOW, ran=True, status=200,
                                      outcome="anomaly", body=RESULTS,
                                      final_url="https://html.duckduckgo.com/html/?q=x"))
    answered = _search(tmp_path)
    assert answered.reason is None and RESULTS in answered.text


def test_a_search_that_found_nothing_is_ok_not_a_failure(monkeypatch, tmp_path):
    """An honest nothing is an answer: the model was told the truth, and a step drawn as a failure would say something went wrong when nothing did."""
    _gateway_answers(monkeypatch, Run(decision=ALLOW, ran=True, status=200, outcome="empty",
                                      note="no results for that query"))
    nothing = _search(tmp_path)
    assert nothing == looprecord.ToolResult("Search: no results for that query.")
    assert looprecord.recorded(nothing)["status"] == "ok"

    _gateway_answers(monkeypatch, Run(decision=ALLOW, ran=True, status=200,
                                      outcome="refused", note="no results for that query"))
    assert _search(tmp_path).reason == "search_refused"


def test_an_allow_the_gateway_did_not_perform_answers_not_run(monkeypatch, tmp_path):
    """Allowed and not performed is a call that did not happen: `not_run`, with the gateway's own word for which of the five it was kept in the sentence."""
    _gateway_answers(monkeypatch, Run(decision=ALLOW, ran=False, not_run="already_ran",
                                      note="this exact call has already run on this machine"))
    got = _search(tmp_path)
    assert got == looprecord.ToolResult(
        "Not run [already_ran]: this exact call has already run on this machine", "not_run")

    _gateway_answers(monkeypatch, Run(decision=ALLOW, ran=True, status=200, outcome="ok",
                                      body=RESULTS, final_url="https://html.duckduckgo.com/"))
    assert _search(tmp_path).reason is None


def test_a_fetch_fails_on_its_status_or_its_clock_and_not_otherwise(monkeypatch, tmp_path):
    """A 4xx/5xx page is `http_error` and a page that never answered is `timeout`; a 200 is `ok`, and what it says is the reader's answer, not the page."""
    use_page_reader(monkeypatch, "Rain after noon, says the page.")
    _gateway_answers(monkeypatch, Run(decision=ALLOW, ran=True, status=404,
                                      content_type="text/plain", body="no such page"))
    missing = _fetch(tmp_path)
    assert missing.reason == "http_error"
    assert missing.text.startswith("Fetch failed: HTTP 404 from weather.example")

    _gateway_answers(monkeypatch, Run(decision=ALLOW, ran=True, timed_out=True))
    assert _fetch(tmp_path).reason == "timeout"

    _gateway_answers(monkeypatch, Run(decision=ALLOW, ran=True, status=200,
                                      content_type="text/plain", body="rain after noon"))
    read = _fetch(tmp_path)
    assert read.reason is None and "Rain after noon, says the page." in read.text


def test_a_tool_that_raised_or_was_called_wrong_says_so(monkeypatch, tmp_path):
    """A tool that raised is `exception`; a call naming no tool this room has, or carrying nothing to decide, is `malformed_call`."""
    def boom(_conn, _arguments):
        raise RuntimeError("the settings table is locked")

    monkeypatch.setattr(tools_mod, "_get_settings", boom)
    raised = tools_mod.perform("get_settings", {}, conn=None, ns="work", cwd=tmp_path)
    assert raised == looprecord.ToolResult(
        "Tool get_settings failed: RuntimeError: the settings table is locked", "exception")
    assert tools_mod.perform("no_such_tool", {}, conn=None, ns="work",
                             cwd=tmp_path).reason == "malformed_call"
    assert tools_mod.perform("web_fetch", {}, conn=None, ns="work",
                             cwd=tmp_path) == looprecord.ToolResult(
        "web_fetch needs a url.", "malformed_call")

    monkeypatch.setattr(tools_mod, "_get_settings", lambda _conn, _arguments: "tier = 'fast'")
    assert tools_mod.perform("get_settings", {}, conn=None, ns="work",
                             cwd=tmp_path) == looprecord.ToolResult("tier = 'fast'")
    assert tools_mod.execute("get_settings", {}, conn=None, ns="work",
                             cwd=tmp_path) == "tier = 'fast'"


def test_every_search_outcome_read_as_a_refusal_is_one_the_gateway_can_send():
    """`toolrender._SEARCH_REFUSALS` names the `Run.outcome` values that make a search `search_refused`."""
    import json
    from pathlib import Path

    from core.agent import render as toolrender

    schema = json.loads((Path(__file__).resolve().parents[2] / "gateway" / "api" / "v1" /
                         "schema.json").read_text(encoding="utf-8"))
    outcomes = set(schema["$defs"]["Response"]["properties"]["outcome"]["enum"])
    assert len(outcomes) >= 4, f"only {sorted(outcomes)} read — the schema read narrowed"
    assert set(toolrender._SEARCH_REFUSALS) <= outcomes, (
        f"{sorted(set(toolrender._SEARCH_REFUSALS) - outcomes)} can never arrive, so a search "
        f"refused that way would be recorded as one that worked")
    assert "ok" in outcomes and "ok" not in toolrender._SEARCH_REFUSALS


def test_an_in_process_tool_called_without_its_argument_says_malformed_call(monkeypatch,
                                                                            tmp_path):
    """The in-process tools answer in sentences and never raise, so "needs a query" was recorded as a call that worked."""
    from core.memory.adapters import looptools as memory_tools

    for name in ("memory_search", "memory_read", "memory_write", "recall_output",
                 "load_skill"):
        answered = tools_mod.perform(name, {}, conn=None, ns="work", cwd=tmp_path)
        assert answered.reason == "malformed_call", (name, answered)
        assert looprecord.recorded(answered)["status"] == "error"
        assert type(answered.text) is str, "the marker leaked past the result into the record"

    missing = tools_mod.perform("memory_read", {"path": "memory/no-such-day.md"}, conn=None,
                                ns="work", cwd=tmp_path)
    assert missing.reason is None and "No file at" in missing.text

    def breaks(*_args):
        raise OSError("the folder is unmounted")

    monkeypatch.setattr(memory_tools, "_read", breaks)
    raised = tools_mod.perform("memory_read", {"path": "memory/x.md"}, conn=None, ns="work",
                               cwd=tmp_path)
    assert raised == looprecord.ToolResult(
        "Tool memory_read failed: OSError: the folder is unmounted", "exception")


# ======================================================= refusals the gateway never sees ==
# In-process tools that decide for themselves record a refusal they answer in a sentence as refused, not `ok`.


@pytest.mark.parametrize(
    "name, arguments, scheduler_on, expected_reason, sentence_has",
    [
        pytest.param("create_standing_task", {}, False, "malformed_call",
                     "needs the instructions", id="create_task_missing_instructions"),
        pytest.param("create_standing_task",
                     {"instructions": "Say what changed.", "name": "!!!"},
                     False, "not_run", "Refused:", id="create_task_task_refused"),
        pytest.param("set_setting",
                     {"key": "caps.metered_budget_usd_per_day", "value": "not a number"},
                     False, "not_run", "refused:", id="set_setting_refuse_verdict"),
        pytest.param("create_standing_task",
                     {"instructions": "Say what changed this week.", "name": "weekly_update"},
                     False, None, "Wrote the task", id="create_task_ok_control"),
    ],
)
def test_an_in_process_refusal_is_recorded_as_its_reason_with_its_sentence(
        db_conn, tmp_path, monkeypatch, name, arguments, scheduler_on, expected_reason,
        sentence_has):
    """`create_standing_task` and `set_setting` answer every failure in a sentence and never raise past `perform`."""
    if scheduler_on:
        monkeypatch.setenv("OPENASSIST_SCHEDULER", "1")
    else:
        monkeypatch.delenv("OPENASSIST_SCHEDULER", raising=False)
    result = tools_mod.perform(name, arguments, conn=db_conn, ns="work", cwd=tmp_path)
    assert result.reason == expected_reason, (name, arguments, result)
    assert sentence_has in result.text
    assert looprecord.recorded(result)["status"] == ("ok" if expected_reason is None
                                                      else "error")


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))

    conn = fresh_db(tmp_path / "m.db")
    yield conn
    conn.close()


@pytest.mark.parametrize(
    "name, arguments, expected_reason, sentence_has",
    [
        pytest.param("memory_read", {"path": "../outside.md"}, "not_run", "Denied:",
                     id="memory_read_outside_folder"),
        pytest.param("memory_write", {"text": "the wifi password is Str0ngP@ssw0rd123!"},
                     "not_run", "Nothing was written", id="memory_write_safe_write_error"),
        pytest.param("memory_write",
                     {"text": "The NAS is called wrenlow, at 10.123.0.40"},
                     None, "Kept in", id="memory_write_ok_control"),
    ],
)
def test_a_memory_tool_refusal_is_recorded_as_not_run_with_its_sentence(
        mem, tmp_path, name, arguments, expected_reason, sentence_has):
    """`core/memory/adapters/looptools.py`'s `handle` catches two expected exceptions right above its catch-all."""
    result = tools_mod.perform(name, arguments, conn=mem, ns="work", cwd=tmp_path,
                               trace_id="t-reasons")
    assert result.reason == expected_reason, (name, arguments, result)
    assert sentence_has in result.text
    assert looprecord.recorded(result)["status"] == ("ok" if expected_reason is None
                                                      else "error")

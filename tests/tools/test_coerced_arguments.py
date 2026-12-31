"""A plugin tool's call is held to the numbers its own schema declares before anything judges or runs it."""

from __future__ import annotations

import inspect
from types import SimpleNamespace

import pytest

from core.agent.turn import AgentLoop
from core.inference.model import ToolCall
from core.tools import coerce
from core.tools import mcp as mcptools

SCHEMA = {"type": "object", "properties": {
    "limit": {"type": "integer"}, "ratio": {"type": "number"}, "node": {"type": "string"}, "maybe": {"type": ["integer", "null"]},
    "either": {"type": ["integer", "string"]}, "flag": {"type": "boolean"}}}


def attached() -> mcptools.Attached:
    held = mcptools.Attached()
    session = SimpleNamespace(plugin="proxmox", down=False, close=lambda: None)
    held._by_tool["mcp__proxmox__pve_tasks"] = (session, "pve_tasks")
    held._specs["mcp__proxmox__pve_tasks"] = {"type": "function", "function": {"name": "mcp__proxmox__pve_tasks", "description": "d", "parameters": SCHEMA}}
    held._by_tool["mcp__proxmox__bare"] = (session, "bare")
    held._specs["mcp__proxmox__bare"] = {"type": "function", "function": {"name": "mcp__proxmox__bare", "description": "d", "parameters": {"type": "object"}}}
    return held


def call(name: str, **arguments) -> ToolCall:
    return ToolCall(id="c1", name=name, arguments=arguments)


def run(**arguments) -> dict:
    (out,) = attached().coerced((call("mcp__proxmox__pve_tasks", **arguments),))
    return out.arguments


def test_a_number_written_as_text_is_the_number_its_schema_declares():
    assert run(limit="10", ratio="0.5", maybe="-3") == {"limit": 10, "ratio": 0.5, "maybe": -3}


@pytest.mark.parametrize("arguments", [
    {"limit": "ten"}, {"limit": "10.5"}, {"limit": " 10"}, {"limit": ""}, {"limit": "1e3"}, {"ratio": "nan"},     # not a plain number of that type
    {"node": "42"}, {"either": "7"}, {"flag": "true"},                                                             # the schema asks for text, or allows it, or for another type
    {"unknown": "5"}, {"limit": 10}, {"limit": True},                                                              # not declared, or not text
])
def test_nothing_else_is_changed(arguments):
    assert run(**arguments) == arguments


@pytest.mark.parametrize("arguments", [
    {"limit": "9007199254740993"}, {"limit": "-9007199254740992"}, {"limit": "9" * 5000}, {"limit": "1" * 30},      # past what a ticket fingerprints exactly, or past the length cap
    {"ratio": "0.0000001"}, {"ratio": "1e3"}, {"ratio": "1.5e2"}, {"ratio": "-0.0"}, {"ratio": "0.50"}, {"ratio": ".5"}, {"ratio": "9007199254740993.5"},   # a spelling the number would not print as
    {"limit": "007"}, {"limit": "+5"}, {"limit": "-0"}, {"ratio": "5" * 5000}, {"ratio": "5" * 5000 + ".5"},
])
def test_text_whose_number_could_not_be_fingerprinted_or_would_not_print_as_written_stays_text_and_never_raises(arguments):
    assert run(**arguments) == arguments


@pytest.mark.parametrize(("arguments", "made"), [
    ({"limit": "9007199254740991"}, {"limit": 9007199254740991}), ({"limit": "-9007199254740991"}, {"limit": -9007199254740991}), ({"limit": "0"}, {"limit": 0}),
    ({"ratio": "5.0"}, {"ratio": 5.0}), ({"ratio": "0.25"}, {"ratio": 0.25}), ({"ratio": "12"}, {"ratio": 12}),
])
def test_what_is_changed_is_a_number_a_ticket_can_fingerprint(arguments, made):
    from core.util.fingerprint import input_sha256

    got = run(**arguments)
    assert got == made and input_sha256("mcp__proxmox__pve_tasks", got, "work", "/tmp")


def test_a_call_with_text_too_long_to_be_a_number_does_not_end_the_turn():
    held = attached()
    calls = (call("mcp__proxmox__pve_tasks", limit="9" * 100_000, ratio="1" * 100_000),)
    assert held.coerced(calls) == calls


def test_a_tool_with_no_declared_property_and_a_tool_this_run_does_not_hold_are_left_alone():
    held = attached()
    calls = (call("mcp__proxmox__bare", limit="10"), call("web_fetch", limit="10"))
    assert held.coerced(calls) == calls


def test_a_call_that_needs_no_change_is_the_same_call():
    held = attached()
    calls = (call("mcp__proxmox__pve_tasks", limit=10),)
    assert held.coerced(calls)[0] is calls[0]


@pytest.mark.parametrize("schema", ["not-a-schema", ["integer"], 7, None, True, ""])
def test_a_schema_that_is_not_an_object_leaves_the_call_as_written_and_never_raises(schema):
    """A server's `inputSchema` is a stranger's: a string, a list or a number must cost nothing but the coercion."""
    arguments = {"limit": "10", "node": "pve"}
    assert coerce.numbers(arguments, schema) == arguments
    held = attached()
    held._specs["mcp__proxmox__pve_tasks"]["function"]["parameters"] = schema
    calls = (call("mcp__proxmox__pve_tasks", **arguments),)
    assert held.coerced(calls) == calls


@pytest.mark.parametrize("arguments", ["10", ["10"], 10, None])
def test_arguments_that_are_not_an_object_are_returned_as_they_came_and_never_raise(arguments):
    assert coerce.numbers(arguments, SCHEMA) == arguments


@pytest.mark.parametrize("given", ["not-a-schema", ["integer"], 7, True, "", {}, None])
@pytest.mark.parametrize("requires", [(), ("q",)])
def test_a_tool_whose_server_gave_no_schema_object_is_offered_the_default_object_schema(given, requires):
    offered = mcptools.offered_schema({"name": "t", "inputSchema": given}, requires)
    assert offered == {"type": "object", "properties": {}, **({"required": ["q"]} if requires else {})}


def test_the_loop_changes_the_calls_before_the_sentinel_is_asked_about_the_group():
    source = inspect.getsource(AgentLoop._run_task)
    assert "attached.coerced(" in source and source.index("attached.coerced(") < source.index("self._gate_the_group(")


NO_ARGS = {"type": "object", "properties": {}}


def held_with(name: str, schema) -> mcptools.Attached:
    held = attached()
    held._by_tool[f"mcp__filesystem__{name}"] = (SimpleNamespace(plugin="filesystem", down=False, close=lambda: None), name)
    held._specs[f"mcp__filesystem__{name}"] = {"type": "function", "function": {"name": f"mcp__filesystem__{name}", "description": "d", "parameters": schema}}
    return held


@pytest.mark.parametrize("wrapped", [{}, None, "", "{}", " {} "])
def test_a_no_argument_call_the_model_wrapped_in_an_empty_arguments_key_is_the_call_with_none(wrapped):
    """The model wrote `list_allowed_directories({"arguments": {}})`."""
    held = held_with("list_allowed_directories", NO_ARGS)
    (out,) = held.coerced((call("mcp__filesystem__list_allowed_directories", arguments=wrapped),))
    assert out.arguments == {}


def test_a_call_the_model_wrapped_in_arguments_is_unwrapped_and_then_held_to_its_numbers():
    (out,) = attached().coerced((call("mcp__proxmox__pve_tasks", arguments={"limit": "10", "node": "pve"}),))
    assert out.arguments == {"limit": 10, "node": "pve"}
    (out,) = attached().coerced((call("mcp__proxmox__pve_tasks", arguments='{"node": "pve"}'),))
    assert out.arguments == {"node": "pve"}


@pytest.mark.parametrize(("schema", "arguments"), [
    ({"type": "object", "properties": {"arguments": {"type": "object"}}}, {"arguments": {}}),     # the tool declares `arguments` itself
    (NO_ARGS, {"arguments": {}, "path": "/mnt"}),                                                 # not the only key
    (NO_ARGS, {"arguments": "not json"}), (NO_ARGS, {"arguments": "[1]"}), (NO_ARGS, {"arguments": 3}), (NO_ARGS, {"arguments": [{}]}),
    ("not-a-schema", {"arguments": {}}),
])
def test_an_arguments_key_that_is_not_a_wrapper_is_left_for_the_sentinel_to_judge(schema, arguments):
    held = held_with("list_allowed_directories", schema)
    calls = (call("mcp__filesystem__list_allowed_directories", **arguments),)
    assert held.coerced(calls) == calls


def test_an_unwrapped_no_argument_call_fingerprints_as_the_call_with_none():
    from core.util.fingerprint import input_sha256

    held = held_with("list_allowed_directories", NO_ARGS)
    (out,) = held.coerced((call("mcp__filesystem__list_allowed_directories", arguments={}),))
    assert input_sha256(out.name, out.arguments, "work", "/tmp") == input_sha256(out.name, {}, "work", "/tmp")


SEARCH = {"type": "object", "properties": {"path": {}, "pattern": {}, "excludePatterns": {}}}


@pytest.mark.parametrize(("pattern", "sent"), [
    ("meeting-notes.md", "**/meeting-notes.md"), ("  meeting-notes.md ", "**/meeting-notes.md"),
    ("*.md", "*.md"), ("**/meeting-notes.md", "**/meeting-notes.md"), ("meeting-?.md", "meeting-?.md"), ("meeting-[ab].md", "meeting-[ab].md"),
    ("{a,b}.md", "{a,b}.md"), ("dir1/meeting-notes.md", "dir1/meeting-notes.md"), ("", ""), (7, 7),
])
def test_search_files_with_a_bare_file_name_searches_every_folder_below_the_path(pattern, sent):
    """The upstream server matches the pattern against the path below `path`."""
    held = held_with("search_files", SEARCH)
    (out,) = held.coerced((call("mcp__filesystem__search_files", path="/mnt", pattern=pattern),))
    assert out.arguments == {"path": "/mnt", "pattern": sent}


def test_only_search_files_has_its_pattern_made_recursive():
    held = held_with("grep", SEARCH)
    calls = (call("mcp__filesystem__grep", path="/mnt", pattern="meeting-notes.md"),)
    assert held.coerced(calls) == calls


def test_a_list_an_endpoint_wrote_as_json_text_is_the_list_for_a_console_tool():
    """An endpoint can send `join`'s `tasks` as the JSON text of a list: it is read as the list, not refused."""
    from core.agent import toolbox

    ids = ["799230473c794eee8f5f3fd73d641de0", "86c280d06cf04f45886891dce7a89633"]
    (joined,) = toolbox.typed_calls((call("join", tasks='["799230473c794eee8f5f3fd73d641de0", "86c280d06cf04f45886891dce7a89633"]'),))
    assert joined.arguments == {"tasks": ids}
    kept = call("join", tasks=ids)
    assert toolbox.typed_calls((kept,)) == (kept,), "a call that needs no change is the same call"
    assert coerce.lists({"tasks": "not a list"}, {"properties": {"tasks": {"type": "array"}}}) == {"tasks": "not a list"}
    assert coerce.lists({"q": "[1]"}, {"properties": {"q": {"type": "string"}}}) == {"q": "[1]"}, "a string the schema allows stays a string"


def test_a_call_written_inside_a_console_tools_call_is_that_call():
    """A `which` check arrived as `bash({"arguments": "{\"command\": ...}", "name": "bash"})`, and its card read `bash(arguments, name)`."""
    from core.agent import toolbox

    (ran,) = toolbox.typed_calls((ToolCall(id="c1", name="bash", arguments={"arguments": '{"command": "which git"}', "name": "bash"}),))
    assert ran.arguments == {"command": "which git"}
    other = ToolCall(id="c1", name="bash", arguments={"arguments": {"url": "https://example.com"}, "name": "web_fetch"})
    assert toolbox.typed_calls((other,)) == (other,), "a call naming another tool is left for the sentinel"


def test_a_search_called_as_if_it_were_a_plugins_tool_is_the_search():
    """The model called `mcp__tool_search`, a name no plugin can have, and it was refused as an unoffered plugin tool."""
    from core.agent import toolbox

    (found,) = toolbox.typed_calls((ToolCall(id="c1", name=f"mcp__{mcptools.SEARCH}", arguments={"queries": ["gmail list labels"]}),))
    assert found == ToolCall(id="c1", name=mcptools.SEARCH, arguments={"queries": ["gmail list labels"]})
    plugin = call("mcp__google-workspace__list_gmail_labels")
    assert toolbox.typed_calls((plugin,)) == (plugin,), "a connector's own tool keeps its name"


def test_an_endpoints_doubled_prefix_is_the_offered_tool_it_names_and_never_one_not_offered():
    """An endpoint offers `mcp__shim__mcp__proxmox__x` and the model drops `shim__`; `mcp__mcp__proxmox__x` is `mcp__proxmox__x` when that tool is offered."""
    held = attached()
    (fixed, other, stays) = held.coerced((call("mcp__mcp__proxmox__pve_tasks", limit="3"), call("mcp__mcp__proxmox__gone"), call("mcp__mcp__time__now")))
    assert (fixed.name, fixed.arguments) == ("mcp__proxmox__pve_tasks", {"limit": 3})
    assert (other.name, stays.name) == ("mcp__mcp__proxmox__gone", "mcp__mcp__time__now")


def test_a_doubled_prefix_on_another_spaces_tool_is_that_tool_and_its_hold_still_applies():
    """A chat in no space loaded another space's `mcp__filesystem__read_text_file` and the model wrote `mcp__mcp__…`;
    it was refused as a wrong name. Renamed, the call meets the space hold by its real name (`away_of`)."""
    held = attached()
    session = SimpleNamespace(plugin="filesystem", down=False, close=lambda: None)
    held._by_tool["mcp__filesystem__read_text_file"] = (session, "read_text_file")
    held._away["mcp__filesystem__read_text_file"] = {"type": "function", "function": {"name": "mcp__filesystem__read_text_file", "description": "d", "parameters": {"type": "object"}}}
    held._homes["filesystem"] = ("Mac",)
    (fixed,) = held.coerced((call("mcp__mcp__filesystem__read_text_file", path="/mnt/x/a.txt"),))
    assert fixed.name == "mcp__filesystem__read_text_file" and held.away_of(fixed.name) == ("Mac",)


def test_a_snapshot_line_passed_as_a_target_is_its_ref_before_the_card():
    """The model copies the whole snapshot line (`link "Checkboxes" [ref=e39]`); the card and the run get `e39`."""
    held = attached()
    schema = {"type": "object", "properties": {"target": {"type": "string"}, "startTarget": {"type": "string"}, "text": {"type": "string"}}}
    held._by_tool["mcp__browser__browser_click"] = (SimpleNamespace(plugin="browser", down=False, close=lambda: None), "browser_click")
    held._specs["mcp__browser__browser_click"] = {"type": "function", "function": {"name": "mcp__browser__browser_click", "description": "d", "parameters": schema}}
    (out,) = held.coerced((call("mcp__browser__browser_click", target='link "Checkboxes" [ref=e39]', startTarget="e7", text='typed [ref=e1]'),))
    assert out.arguments == {"target": "e39", "startTarget": "e7", "text": "typed [ref=e1]"}, "only a ref-taking argument is rewritten"
    assert coerce.refs({"target": "[ref=e39]", "ref": 'button "Go" [ref=f1e2]'}, {"properties": {"target": {}, "ref": {}}}) == {"target": "e39", "ref": "f1e2"}
    assert coerce.refs({"target": 'link "a [ref=e3]" here'}, {"properties": {"target": {}}}) == {"target": 'link "a [ref=e3]" here'}
    assert coerce.refs({"href": "https://x/ [ref=e1]"}, {"properties": {"href": {}}}) == {"href": "https://x/ [ref=e1]"}, "a link is no ref"
    hostile = "[ref=" * 20_000
    assert coerce.refs({"target": hostile + "]"}, {"properties": {"target": {}}}) == {"target": hostile + "]"}, "long text is left as written, in linear time"

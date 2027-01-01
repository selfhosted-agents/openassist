"""Channel-format markers (Harmony's `<|channel|>`, `<|call|>`, `<|constrain|>`) that leak into a tool call's fields are the model's framing, not the call."""

import random
import re
import time

import pytest

from core.inference.model import _parse_tool_calls, strip_trailing_markers


def _call(name, arguments):
    return [{"id": "c1", "function": {"name": name, "arguments": arguments}}]


@pytest.mark.parametrize("raw_name,clean", [
    ("spawn<|channel|>commentary", "spawn"),
    ("memory_search<|channel|>commentary", "memory_search"),
    ("bash<|constrain|>json", "bash"),
    ("web_search<|call|>", "web_search"),
    ("memory_read", "memory_read"),
])
def test_a_marker_after_the_tool_name_is_dropped(raw_name, clean):
    """A channel marker after a tool's name is cut, leaving the tool."""
    (got,) = _parse_tool_calls(_call(raw_name, {"query": "x"}))
    assert got.name == clean


def test_a_marker_in_the_middle_of_real_text_is_left_alone():
    """A marker-like string inside a real argument is not rewritten."""
    (got,) = _parse_tool_calls(_call("bash", {"command": "echo '<|' | grep x"}))
    assert got.arguments == {"command": "echo '<|' | grep x"}


def test_a_name_that_is_only_a_marker_is_skipped():
    assert _parse_tool_calls(_call("<|channel|>commentary", {})) == ()


@pytest.mark.parametrize("raw,clean", [
    ('{"query": "weather"}<|call|>', {"query": "weather"}),
    ('{"query": "a<|channel|>commentary"}', {"query": "a"}),
    ({"query": "weather<|call|>"}, {"query": "weather"}),
    ({"nested": {"q": ["x<|end|>"]}}, {"nested": {"q": ["x"]}}),
])
def test_a_trailing_marker_in_the_arguments_is_dropped(raw, clean):
    (got,) = _parse_tool_calls(_call("web_search", raw))
    assert got.arguments == clean


#: The single regex the linear strip replaced; the oracle for "the same bytes out on every input".
_OLD_TRAILING_MARKER = re.compile(r"(?:<\|[A-Za-z0-9_]+\|>[ \t]*[A-Za-z0-9_]*)+\s*$")


def test_the_linear_strip_gives_the_old_regexs_answer_on_random_strings():
    pieces = ["<|", "|>", "<|a|>", "<|end|>", "<", "|", ">", "x", "9", "_", " ", "\t", "\n", "\u00a0", "-", "{", "}"]
    rng = random.Random(161)
    for _ in range(20000):
        text = "".join(rng.choice(pieces) for _ in range(rng.randint(0, 14)))
        assert strip_trailing_markers(text) == _OLD_TRAILING_MARKER.sub("", text).rstrip(), repr(text)


@pytest.mark.parametrize("tail", ["", "!", " word and more", "\n", "\n\n  "])
def test_fifty_thousand_markers_strip_in_seconds(tail):
    """A long argument that echoes chat-template tokens stalled the turn: 16,000 took 11 s."""
    text = "keep this" + "<|a|>" * 50_000 + tail
    started = time.perf_counter()
    got = strip_trailing_markers(text)
    assert time.perf_counter() - started < 5.0  # 1.02 s once on a busy runner; the old regex took minutes
    assert got == ("keep this" if tail.strip() == "" else text.rstrip())


def test_fifty_thousand_markers_inside_a_tool_call_argument_parse_in_seconds():
    argument = "<|channel|>commentary " * 50_000 + "tail"
    started = time.perf_counter()
    (got,) = _parse_tool_calls(_call("web_search", {"query": argument}))
    assert time.perf_counter() - started < 5.0  # 1.02 s once on a busy runner; the old regex took minutes
    assert got.arguments == {"query": argument}

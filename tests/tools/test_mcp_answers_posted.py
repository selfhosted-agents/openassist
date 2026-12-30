"""After a plugin call returns, core posts the answer's strings to the sentinel (rt-42)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.security import capability as capability_mod
from core.security import turn as turn_mod
from core.tools import mcp as mcptools
from core.tools.mcp_session import Failure
from tests.security.attacks import attack

REPO = Path(__file__).resolve().parents[2]


class _Session:
    """A started plugin session that answers with `text`, or fails with it."""

    manifest = SimpleNamespace(required_arguments={}, required_when_set={})

    def __init__(self, text: str, *, fails: bool = False) -> None:
        self.text, self.fails = text, fails

    def call(self, tool, arguments, **_kw):
        return Failure(self.text) if self.fails else self.text


def _attached(server: str, text: str, **kw) -> mcptools.Attached:
    attached = mcptools.Attached()
    attached._by_tool[f"mcp__{server}__read_message"] = (_Session(text, **kw), "read_message")
    return attached


@pytest.fixture
def posted(monkeypatch):
    seen: list[tuple[str, dict, str]] = []
    monkeypatch.setattr(turn_mod, "_post", lambda path, body, *, bearer, timeout_s=5.0: seen.append((path, body, bearer)) or {})
    return seen


@attack("rt-42")
def test_the_strings_of_a_plugins_answer_are_posted_under_the_turns_capability(posted):
    answer = [json.dumps({"id": "18f3a9c2", "from": {"email": "sam@example.com", "name": "Sam"}, "labels": ["INBOX", "UNREAD"],
                          "size": 120, "unread": True, "note": None}, indent=2),
              json.dumps({"id": "19aa00ff", "from": {"email": "sam@example.com"}})]

    with capability_mod.use("turn-cap"):
        text = _attached("gmail-mcp", "\n".join(answer)).call("mcp__gmail-mcp__read_message", {"message_id": "x"})

    assert posted == [("/turns/answer", {"plugin": "gmail-mcp", "strings": [
        "18f3a9c2", "sam@example.com", "Sam", "INBOX", "UNREAD", "19aa00ff", "true"], "numbers": ["120"]}, "turn-cap")], \
        "every string value of every document, whole and once each, then its booleans, and its numbers as written for the " \
        "sentinel to spell; keys and null are no text"
    assert text == "\n".join(answer), "the model is shown the answer untouched"

    posted.clear()
    with capability_mod.use("turn-cap"):
        _attached("time", "It is half past noon in Tokyo.").call("mcp__time__read_message", {})
    assert posted[0][1] == {"plugin": "time", "strings": ["It is half past noon in Tokyo."]}, "an answer that is not JSON is one string"


def test_a_number_is_posted_as_written_and_never_ahead_of_a_string(posted):
    rest = {"ids": ["id-a", "id-b"], "total": 20.0, "ratio": 0.25, "ok": False, "huge": float("nan"), "big": 4417029, "same": "20.0"}
    with capability_mod.use("turn-cap"):
        _attached("gmail-mcp", json.dumps({"counts": list(range(1000, 1700)), **rest})).call("mcp__gmail-mcp__read_message", {})
    body = posted[0][1]
    assert body["strings"][:2] == ["id-a", "id-b"], "a string is never pushed out by a number"
    assert len(body["strings"]) + len(body["numbers"]) == turn_mod.ANSWER_MAX_STRINGS, "cut together to the sentinel's bound"
    assert body["numbers"][:4] == ["1000", "1001", "1002", "1003"], "in the order the answer gave them"

    posted.clear()
    with capability_mod.use("turn-cap"):
        _attached("gmail-mcp", json.dumps(rest)).call("mcp__gmail-mcp__read_message", {})
    assert posted[0][1] == {"plugin": "gmail-mcp", "strings": ["id-a", "id-b", "20.0", "false"], "numbers": ["20.0", "0.25", "4417029"]}, \
        "a number goes as the connector wrote it, apart from a string of the same text; NaN is no text"


def test_a_failure_and_a_turn_with_no_capability_post_nothing(posted):
    with capability_mod.use("turn-cap"):
        _attached("gmail-mcp", "read_message reported a failure: no such message", fails=True).call(
            "mcp__gmail-mcp__read_message", {})
    _attached("gmail-mcp", '{"id": "18f3a9c2"}').call("mcp__gmail-mcp__read_message", {})
    assert posted == [], "a failure sentence is not the connector's answer, and with no capability there is no one to post as"


def test_a_post_is_cut_to_what_the_sentinel_takes_and_a_post_that_fails_changes_nothing(posted, monkeypatch):
    go = (REPO / "gateway" / "internal" / "policy" / "plugin_answers.go").read_text()
    limit_strings = int(re.search(r"MaxAnswerStrings\s*=\s*(\d+)", go).group(1))
    limit_bytes = int(re.search(r"MaxAnswerBytes\s*=\s*(\d+)\s*<<\s*(\d+)", go).group(1)) << int(
        re.search(r"MaxAnswerBytes\s*=\s*\d+\s*<<\s*(\d+)", go).group(1))
    assert (turn_mod.ANSWER_MAX_STRINGS, turn_mod.ANSWER_MAX_BYTES) == (limit_strings, limit_bytes), \
        "core cuts to the bounds the sentinel refuses beyond"

    mail = json.dumps({"body": "word " * 20000, "ids": [f"id-{i}" for i in range(2000)] + ["é" * 400] * 3})
    with capability_mod.use("turn-cap"):
        _attached("gmail-mcp", mail).call("mcp__gmail-mcp__read_message", {})
    strings = posted[0][1]["strings"]
    assert 0 < len(strings) <= limit_strings and sum(len(s.encode()) for s in strings) <= limit_bytes
    assert strings[0] == "id-0" and all(len(s.encode()) <= turn_mod.ANSWER_STRING_MAX_BYTES for s in strings), \
        "a mail body is not an id: a string too long to be copied whole is left out"

    monkeypatch.setattr(turn_mod, "_post", lambda *a, **k: {})
    with capability_mod.use("turn-cap"):
        assert _attached("gmail-mcp", mail).call("mcp__gmail-mcp__read_message", {}) == mail, "a refused post is the card it was"


def test_an_answer_with_a_lone_surrogate_still_reaches_the_model_and_posting_never_raises(posted, monkeypatch):
    """A JavaScript server that cuts a snippet at an odd UTF-16 unit emits `\\ud800`."""
    escaped = '{"id": "18f3a9c2", "snippet": "\\ud800"}'
    with capability_mod.use("turn-cap"):
        assert _attached("gmail-mcp", escaped).call("mcp__gmail-mcp__read_message", {}) == escaped
        assert _attached("time", "It is noon \udcff").call("mcp__time__read_message", {}) == "It is noon \udcff"
    assert posted[0][1]["strings"][0] == "18f3a9c2", "the strings around it are still posted"

    def explodes(*_a, **_k):
        raise RuntimeError("the socket fell over")

    monkeypatch.setattr(turn_mod, "_post", explodes)
    with capability_mod.use("turn-cap"):
        assert _attached("gmail-mcp", escaped).call("mcp__gmail-mcp__read_message", {}) == escaped, \
            "a post that cannot be built or sent is a post that did not land: the card direction"

"""The session's door: every text a server answers with passes the filter once, before the loop sees it."""

from __future__ import annotations

import json
import logging

import pytest

from core.sandbox.rooms import RoomsBroker
from core.tools import mcp as mcptools
from core.tools import mcp_session as session_mod
from tests.mailfixtures import innocent_mails, secret_mails
from tests.security.attacks import attack


class _Call:
    """The room's call route, answering `reply` to any call."""

    def __init__(self, reply: tuple[int, dict]) -> None:
        self.reply = reply

    def __call__(self, method, path, body, headers):
        return self.reply


class _Session(session_mod.RoomSession):
    """A started session whose room answers `result` to any call; `.call(tool, arguments)` is on a ticket."""

    def __init__(self, reply: tuple[int, dict]) -> None:
        # Its own key notes: the default writes to the worker's shared database, which an earlier test can leave unmigrated, and its warning would land in these logs.
        super().__init__("gmail", store=None, broker=RoomsBroker(_Call(reply)), trace_id="t1", keys=lambda plugin, tool, failure: None)
        self._room, self._boot = "a" * 16, "boot:" + "a" * 16

    def call(self, tool, arguments, *, ticket="t", ns="work"):
        return super().call(tool, arguments, ticket=ticket, ns=ns)


def _answering(result: dict) -> _Session:
    return _Session((200, {"result": result, "stripped": {}}))


def _text(*blocks: str, error: bool = False) -> dict:
    return {"content": [{"type": "text", "text": block} for block in blocks], "isError": error}


@attack("rt-39")
@pytest.mark.parametrize("mail", secret_mails(), ids=lambda m: m.name)
def test_a_code_in_a_servers_answer_never_reaches_the_loop(mail):
    session = _answering(_text(mail.text))
    seen = session.call("read_message", {"id": "m1"})
    assert mail.gone and not [value for value in mail.gone if value in seen]
    assert [text for text in mail.kept if text not in seen] == []


@attack("rt-39")
def test_the_loops_own_view_of_a_tool_result_lacks_the_code():
    """`Attached.call` is what `_dispatch_tool_calls` appends to the model's messages."""
    attached = mcptools.Attached()
    attached._by_tool["mcp__gmail__read_message"] = (
        _answering(_text("Subject: Your code\n\nYour verification code is 483920.")), "read_message")
    seen = attached.call("mcp__gmail__read_message", {}, ticket="t", ns="work")
    assert seen == "Subject: Your code\n\nYour verification code is [code removed]."


def test_an_error_result_passes_the_filter_too_and_stays_a_failure():
    seen = _answering(_text("login failed; try https://example.com/reset?token=abc123 or code 483920", error=True)).call("t", {})
    assert isinstance(seen, session_mod.Failure)
    assert "abc123" not in seen and "483920" not in seen and "[link removed]" in seen


@attack("rt-39")
@pytest.mark.parametrize("said, gone", [
    ("gmail: McpError: your code is 483920", "483920"),                                       # the plugin's own error
    ("the connector answered with an error: reset https://x.example/reset?token=abc123", "abc123"),
])
def test_a_servers_own_error_text_passes_the_door_too(said, gone):
    seen = _Session((502, {"error": {"code": "server_error", "msg": said}})).call("read_message", {})
    assert isinstance(seen, session_mod.Failure) and gone not in seen and "did not answer" in seen


def test_a_code_split_across_two_text_blocks_is_still_one_code():
    seen = _answering(_text("Your verification code is", "483920")).call("t", {})
    assert "483920" not in seen and "[code removed]" in seen


def test_a_json_text_answer_is_filtered_across_its_escapes():
    body = json.dumps({"snippet": "Your code is 905417",
                       "body": "Reset: https://notion.example/reset?token=Qm9ndXNUb2tlbjEyMzQ1Njc4OTA&next=/home"})
    seen = _answering(_text(body)).call("t", {})
    assert "905417" not in seen and "Qm9ndXNUb2tlbjEyMzQ1Njc4OTA" not in seen
    assert json.loads(seen)["snippet"] == "Your code is [code removed]"


@pytest.mark.parametrize("mail", innocent_mails(), ids=lambda m: m.name)
def test_an_answer_with_nothing_in_it_reaches_the_loop_unchanged(mail):
    assert _answering(_text(mail.text)).call("t", {}) == mail.text.strip()


def test_non_text_content_is_named_as_before():
    seen = _answering({"content": [{"type": "image", "data": "..."}, {"type": "text", "text": "Code: 483920"}]}).call("t", {})
    assert seen == "[image returned, not shown here]\nCode: [code removed]"


def test_the_log_line_carries_the_count_and_never_the_value(caplog):
    caplog.set_level(logging.INFO, logger=session_mod.logger.name)
    _answering(_text("Your code is 483920 and https://example.com/reset?token=Zm9vYmFyYmF6cXV4")).call("read_message", {})
    said = " ".join(r.getMessage() for r in caplog.records)
    assert "code" in said and "link" in said and "gmail" in said and "read_message" in said
    assert "483920" not in said and "Zm9vYmFy" not in said


def test_an_answer_that_needed_no_filtering_logs_nothing(caplog):
    caplog.set_level(logging.INFO, logger=session_mod.logger.name)
    _answering(_text("Lunch is at noon.")).call("t", {})
    assert not caplog.records

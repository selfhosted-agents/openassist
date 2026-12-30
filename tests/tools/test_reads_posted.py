"""The words of a read are told to the sentinel before the model is shown them (docs/specs/read-leak.md, "How core
tells the sentinel")."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.agent import reads as reads_mod
from core.runs.record import ToolResult
from core.security import capability as capability_mod
from core.security import turn as turn_mod
from core.tools import mcp as mcptools
from core.tools.mcp_session import Failure, NotRecorded
from tests.security.attacks import attack

REPO = Path(__file__).resolve().parents[2]
#: The real post, captured before the suite's autouse stub replaces `turn_mod.read_posted` for every test.
REAL_READ_POSTED = turn_mod.read_posted
FILE_LINE = "The NAS warranty ends on 14 March 2028 and the receipt is in the blue folder."


class _Session:
    manifest = SimpleNamespace(required_arguments={}, required_when_set={})

    def __init__(self, text: str, *, fails: bool = False) -> None:
        self.text, self.fails = text, fails

    def call(self, tool, arguments, **_kw):
        return Failure(self.text) if self.fails else self.text


def _attached(server: str, text: str, *, read: bool = True, **kw) -> mcptools.Attached:
    """One plugin tool, `read_file`, sealed as a read unless `read` is False: then it is a tool whose spec seals no read, a send as far as the sentinel is concerned."""
    attached = mcptools.Attached()
    wire = f"mcp__{server}__read_file"
    attached._by_tool[wire] = (_Session(text, **kw), "read_file")
    if read:
        attached._reads.add(wire)
    return attached


@pytest.fixture
def posted(monkeypatch):
    """The real post, with the wire replaced by a recorder that answers as a sentinel taking every chunk does."""
    monkeypatch.setattr(turn_mod, "read_posted", REAL_READ_POSTED)
    seen: list[tuple[str, dict, str, float]] = []

    def fake(path, body, *, bearer, timeout_s=5.0):
        seen.append((path, body, bearer, timeout_s))
        return {"version": 1, "kept": 0, "prints": 1} if "text" in body or "span" in body else {"version": 1, "kept": 1, "prints": 0}

    monkeypatch.setattr(turn_mod, "_post", fake)
    return seen


def _texts(seen) -> list[dict]:
    return [body for path, body, *_ in seen if path == "/turns/answer" and "span" in body]


def test_a_file_body_reaches_the_post(posted):
    """A body over 1,024 bytes is left out of the strings post (an id is copied whole, a body is not) and is exactly what the print check needs."""
    body = (FILE_LINE + " ") * 40
    assert len(body.encode()) > turn_mod.ANSWER_STRING_MAX_BYTES
    with capability_mod.use("turn-cap"):
        shown = _attached("filesystem", body).call("mcp__filesystem__read_file", {}, span="c1")
    assert shown == body, "the model is shown the answer untouched"
    sent = _texts(posted)
    assert sent == [{"source": "plugin", "plugin": "filesystem", "span": "c1", "text": body}], "the words, whole, under the call's span"
    assert [b for p, b, *_ in posted if "strings" in b] == [], "a body too long to be copied whole is no string"


def test_json_strings_are_joined_not_escaped(posted):
    """A JSON answer is posted as its decoded strings and whole numbers: the escaped `\\n` of a string would glue two lines into one token."""
    answer = json.dumps({"path": "notes.md", "text": "the warranty on the NAS\nends on 14 March 2028", "account": 12345678})
    with capability_mod.use("turn-cap"):
        _attached("filesystem", answer).call("mcp__filesystem__read_file", {}, span="c1")
    text = _texts(posted)[0]["text"]
    assert "\\n" not in text and "the warranty on the NAS\nends on 14 March 2028" in text, "decoded, a real newline between the lines"
    assert "12345678" in text.split("\n"), "a whole number is a line of its own, so a long account number is a print"
    assert turn_mod.answer_text("It is half past noon.") == "It is half past noon.", "an answer that is not JSON is itself"


def test_a_long_answer_goes_in_overlapping_chunks(posted):
    limit = int(re.search(r"MaxReadChunkBytes\s*=\s*(\d+)\s*<<\s*(\d+)", (REPO / "gateway/internal/policy/read_prints.go").read_text()).group(1))
    shift = int(re.search(r"MaxReadChunkBytes\s*=\s*\d+\s*<<\s*(\d+)", (REPO / "gateway/internal/policy/read_prints.go").read_text()).group(1))
    assert turn_mod.READ_CHUNK_BYTES == limit << shift, "core cuts to the chunk the sentinel refuses beyond"

    words = " ".join(f"word{i:06d}" for i in range(30000))                    # about 330 KB
    chunks = turn_mod.read_chunks(words)
    assert len(chunks) > 4 and all(len(c.encode()) <= turn_mod.READ_CHUNK_BYTES for c in chunks)
    overlap = turn_mod.READ_CHUNK_OVERLAP
    for a, b in zip(chunks, chunks[1:], strict=False):
        assert a.encode()[-overlap:].decode("utf-8", "ignore").strip()[-30:] in b, "the end of one chunk is the start of the next"
    # A run of five words cut by a chunk's end is whole in the next one.
    cut = chunks[0].split()[-1]
    assert any(cut in b and len(b.split()) > 5 for b in chunks[1:2])
    with capability_mod.use("turn-cap"):
        _attached("filesystem", words).call("mcp__filesystem__read_file", {}, span="big")
    assert len(_texts(posted)) == len(chunks) and {b["span"] for b in _texts(posted)} == {"big"}, "every chunk under the one span"
    assert turn_mod.read_chunks("é" * 200_000)[0].encode().decode() and all(
        len(c.encode()) <= turn_mod.READ_CHUNK_BYTES for c in turn_mod.read_chunks("é" * 200_000)), "a cut inside a character is dropped, never sent broken"
    assert sum(len(c.encode()) for c in turn_mod.read_chunks("x" * (3 << 20))) < (1 << 20) + 20 * 512, "cut at the broker's 1 MiB"


@attack("rt-61")
def test_a_failed_post_shows_nothing(posted, monkeypatch):
    """The sentinel was not told, so the check cannot see this read: the model is told so and shown none of its words."""
    monkeypatch.setattr(turn_mod, "_post", lambda *a, **k: {})                # unreachable, or a refusal with no body
    with capability_mod.use("turn-cap"):
        shown = _attached("filesystem", FILE_LINE).call("mcp__filesystem__read_file", {}, span="c1")
    assert isinstance(shown, NotRecorded) and shown == turn_mod.NOT_RECORDED and "warranty" not in shown
    monkeypatch.setattr(turn_mod, "_post", lambda *a, **k: {"error": "this session has not read that connector"})
    with capability_mod.use("turn-cap"):
        assert isinstance(_attached("filesystem", FILE_LINE).call("mcp__filesystem__read_file", {}, span="c1"), NotRecorded)

    def explodes(*_a, **_k):
        raise RuntimeError("the socket fell over, holding " + FILE_LINE)

    monkeypatch.setattr(turn_mod, "_post", explodes)
    with capability_mod.use("turn-cap"):
        assert isinstance(_attached("filesystem", FILE_LINE).call("mcp__filesystem__read_file", {}, span="c1"), NotRecorded), "never raises"


@attack("rt-61")
def test_a_write_whose_post_failed_still_returns_its_answer(posted, monkeypatch):
    """A send that went out and then read as failed would be sent again."""
    receipt = "Message 18f3a9c2 was sent to sam@example.com."

    def timed_out(*_a, **_k):
        raise TimeoutError("timed out")

    for name, post in {"a timeout": timed_out, "a refusal": lambda *a, **k: {"error": "no"}, "nothing back": lambda *a, **k: {}}.items():
        monkeypatch.setattr(turn_mod, "_post", post)
        with capability_mod.use("turn-cap"):
            sent = _attached("gmail", receipt, read=False).call("mcp__gmail__read_file", {}, span="w1")
            looked = _attached("gmail", receipt, read=True).call("mcp__gmail__read_file", {}, span="r1")
        assert sent == receipt and not isinstance(sent, (Failure, NotRecorded)), f"a send answered after {name} reads as {sent!r}"
        assert isinstance(looked, NotRecorded) and looked == turn_mod.NOT_RECORDED, f"a read after {name} is shown"
    # With no capability at all, a write is still shown and a read is not.
    assert _attached("gmail", receipt, read=False).call("mcp__gmail__read_file", {}, span="w2") == receipt
    assert isinstance(_attached("gmail", receipt).call("mcp__gmail__read_file", {}, span="r2"), NotRecorded)


def test_the_sentence_a_withheld_read_gets_is_true_of_a_read(posted):
    """It says what happened, that nothing is shown, and that asking again is safe because a read changes nothing; it never says a thing was lost or sent."""
    said = turn_mod.NOT_RECORDED
    assert "not shown" in said and "changes nothing" in said and "ask again" in said
    for untrue in ("Nothing was lost", "failed", "did not happen", "was not sent", "was not run"):
        assert untrue not in said, f"the sentence for a withheld read says {untrue!r}"


def test_no_capability_shows_nothing(posted):
    """No capability is a failure, not a skip: every call that got here was decided by the sentinel, which needs a bearer."""
    shown = _attached("filesystem", FILE_LINE).call("mcp__filesystem__read_file", {}, span="c1")
    assert isinstance(shown, NotRecorded) and posted == []


def test_the_timeout_covers_every_chunk(posted, monkeypatch):
    """Sixteen chunks may not each take the whole wait: the post as a whole has a budget under the sentinel's 35 s, and each chunk gets what is left."""
    clock = [0.0]
    monkeypatch.setattr(turn_mod.time, "monotonic", lambda: clock[0])

    def slow(path, body, *, bearer, timeout_s=5.0):
        posted.append((path, body, bearer, timeout_s))
        clock[0] += 12.0                                                      # each chunk takes 12 s
        return {"version": 1, "kept": 0, "prints": 1}

    monkeypatch.setattr(turn_mod, "_post", slow)
    with capability_mod.use("turn-cap"):
        ok = turn_mod.read_posted("shell", "w " * 100_000, span="c1")
    assert ok is False, "a post that is not done in its budget has failed"
    assert len(posted) <= 3 and all(t <= turn_mod.READ_CHUNK_WAIT_S for *_, t in posted)
    assert turn_mod.READ_POST_BUDGET_S < 35, "under the sentinel's wait for a post (readPostWait)"
    assert "readPostWait = 35 * time.Second" in (REPO / "gateway/internal/policy/read_prints.go").read_text()


def test_a_failed_call_clears_its_span(posted):
    """A server's failure is not the plugin's answer, but the sentinel saw the call and is waiting for its post: it gets the span with no words."""
    with capability_mod.use("turn-cap"):
        shown = _attached("filesystem", "read_file reported a failure: no such file", fails=True).call("mcp__filesystem__read_file", {}, span="c1")
    assert isinstance(shown, Failure) and not isinstance(shown, NotRecorded)
    assert _texts(posted) == [{"source": "plugin", "plugin": "filesystem", "span": "c1"}], "the span, no text"
    with capability_mod.use("turn-cap"):
        failed = reads_mod.shown("bash", "c2", ToolResult("bash failed: boom", "exception"))
    assert failed.reason == "exception" and _texts(posted)[-1] == {"source": "shell", "span": "c2"}


@attack("rt-61")
@pytest.mark.parametrize("tool,source", [("memory_read", "memory"), ("memory_search", "memory"), ("bash", "shell")])
def test_memory_and_shell_are_posted(posted, tool, source):
    with capability_mod.use("turn-cap"):
        shown = reads_mod.shown(tool, "c1", ToolResult(FILE_LINE))
    assert shown == ToolResult(FILE_LINE), "the model is shown what the tool said"
    assert _texts(posted) == [{"source": source, "span": "c1", "text": FILE_LINE}]


@pytest.mark.parametrize("tool", ["memory_read", "memory_search"])
def test_an_in_process_read_that_is_not_recorded_is_withheld_and_ledgered_as_such(posted, monkeypatch, tool):
    monkeypatch.setattr(turn_mod, "_post", lambda *a, **k: {})
    with capability_mod.use("turn-cap"):
        shown = reads_mod.shown(tool, "c1", ToolResult(FILE_LINE))
    assert shown.reason == "unrecorded" and shown.text == turn_mod.NOT_RECORDED and "warranty" not in shown.text


@attack("rt-61")
def test_a_shell_that_ran_is_shown_whether_or_not_its_post_landed(posted, monkeypatch):
    """A shell command may have done something: the model told it did not run would run it again."""
    monkeypatch.setattr(turn_mod, "_post", lambda *a, **k: {})
    with capability_mod.use("turn-cap"):
        shown = reads_mod.shown("bash", "c1", ToolResult("deployed 3 services"))
    assert shown == ToolResult("deployed 3 services"), "the answer of a call that may have changed something reaches the model"
    assert not turn_mod.only_looks("bash")


@pytest.mark.parametrize("tool", ["recall_output", "load_skill", "get_settings", "system_state", "join", "cve_lookup", "tool_search"])
def test_a_result_that_is_not_a_read_the_sentinel_keeps_prints_of_is_never_posted(posted, tool):
    """`recall_output` is this run's own words (a page, a note or a shell that was posted when it was read), a skill is not the owner's, and the rest post nothing today (docs/specs/read-leak.md, "Read paths that post nothing")."""
    with capability_mod.use("turn-cap"):
        shown = reads_mod.shown(tool, "c1", ToolResult("a public page " * 50))
    assert shown == ToolResult("a public page " * 50) and posted == []


@pytest.mark.parametrize("tool", ["web_fetch", "web_search", "WebFetch", "WebSearch"])
def test_a_web_page_and_a_search_are_posted_as_web_and_shown_whatever_becomes_of_the_post(posted, monkeypatch, tool):
    """THE WEB IS POSTED FOR A FUTURE PROMPT'S SAKE (`outside-span-asks`), AND FOR NOTHING ELSE."""
    page = "Glowmark 2.4 adds a dark theme, faster indexing and a new export command. " * 3
    with capability_mod.use("turn-cap"):
        shown = reads_mod.shown(tool, "c1", ToolResult(page))
    assert shown == ToolResult(page) and _texts(posted) == [{"source": "web", "span": "c1", "text": page}]
    for name, answer in {"a refusal": {"error": "this session has not made a read of that kind"}, "nothing back": {}}.items():
        monkeypatch.setattr(turn_mod, "_post", lambda *a, _a=answer, **k: _a)
        with capability_mod.use("turn-cap"):
            assert reads_mod.shown(tool, "c1", ToolResult(page)) == ToolResult(page), f"a page was withheld after {name}"
    monkeypatch.setattr(turn_mod, "_post", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("the socket fell over")))
    with capability_mod.use("turn-cap"):
        assert reads_mod.shown(tool, "c1", ToolResult(page)) == ToolResult(page), "a post that raised withheld a page"
    before = len(posted)
    with capability_mod.use("turn-cap"):
        failed = reads_mod.shown(tool, "c2", ToolResult("the fetch failed", "http_error"))
    assert failed.reason == "http_error" and len(posted) == before, "a failed web call tells the sentinel nothing: it waits for no post"


def test_the_set_the_loop_posts_is_the_notes_a_shell_and_the_web_and_the_sentinel_knows_each_by_name():
    assert turn_mod.READ_SOURCES == {"memory_read": "memory", "memory_search": "memory", "bash": "shell",
                                     "web_fetch": "web", "web_search": "web", "WebFetch": "web", "WebSearch": "web"}
    go = (REPO / "gateway/internal/policy/read_prints.go").read_text() + (REPO / "gateway/internal/policy/future_prints.go").read_text()
    classify = (REPO / "gateway/internal/policy/classify.go").read_text() + (REPO / "gateway/internal/policy/taint.go").read_text()
    for tool_name, source in turn_mod.READ_SOURCES.items():
        if source != "web":
            assert f'"{tool_name}"' in go, f"{tool_name} is posted here and the sentinel does not count it"
        else:
            assert tool_name in classify, f"{tool_name} is posted as a web read and the sentinel does not name it one"
    assert 'ReadSourceWeb    = "web"' in go.replace("  ", " ") or 'ReadSourceWeb = "web"' in go, "the sentinel's name for the source is the one core sends"


def test_every_tool_the_loop_offers_is_posted_or_named_here_as_posting_nothing():
    """THE READ PATHS THAT POST NOTHING, named and not fixed (docs/specs/read-leak.md, "Read paths that post nothing")."""
    from core.agent import specs as specs_mod
    from core.agent import toolbox

    offered = set(toolbox.tool_names()) | {specs_mod.RECALL_SPEC["function"]["name"]}
    posted = set(turn_mod.READ_SOURCES)
    #: Returns outside words and posts nothing as a read (`join` tells the sentinel of the reports it returns through the thread door instead: `tests/subagents/test_join_label.py`), and `recall_output`, which pages back a
    #: result whose own tool posted it (a page, a note, a shell, a plugin) and posts nothing of a result of a tool that did not.
    #: `fetch_source` answers with file names and sizes a registry chose; the files' own words reach the model only through `bash`, which is posted as a shell read.
    POSTS_NOTHING_OUTSIDE_WORDS = {"join", "recall_output", "fetch_source"}
    #: Writes, spawns, and reads of the product's own state or a public feed: nothing the owner did not already hold or no one chose.
    NOT_A_READ_OF_OUTSIDE_WORDS = {"create_standing_task", "delete_note", "memory_edit_head", "memory_write", "move_note", "spawn", "heavy", "system_state", "history_read", "load_skill", "tool_search", "cve_lookup", "save_report"}
    assert offered - posted - POSTS_NOTHING_OUTSIDE_WORDS - NOT_A_READ_OF_OUTSIDE_WORDS == set(), "a tool the loop offers is neither posted nor named as posting nothing"
    assert not (posted & (POSTS_NOTHING_OUTSIDE_WORDS | NOT_A_READ_OF_OUTSIDE_WORDS)), "a tool that is posted is listed as posting nothing"
    # Conversation search is `memory_search` with `scope="conversations"`: one tool, one source, so its excerpts are posted as `memory`.
    from core.memory.adapters import looptools
    spec = next(t for t in looptools.SPECS if t["function"]["name"] == "memory_search")
    assert "conversations" in spec["function"]["parameters"]["properties"]["scope"]["enum"] and turn_mod.READ_SOURCES["memory_search"] == "memory"


def _loop_with(monkeypatch, name: str, *, output=None, done=None, handles=False, page=None):
    """The owned loop's dispatch, driven for one call: `output` is what the plugin room answers, `done` what the group had already run."""
    import asyncio

    from core.agent import dispatch as dispatch_mod
    from core.types import Caps
    from tests.agent.test_dispatch_mcp import _Attached, _Loop

    monkeypatch.setattr(dispatch_mod.loopgate, "decide", lambda *a, **kw: SimpleNamespace(
        allowed=True, needs_approval=False, rule="ok", reason="", exec_ticket=""))
    monkeypatch.setattr(dispatch_mod.tools_mod, "perform", lambda *a, **kw: ToolResult(FILE_LINE if page is None else page))
    loop = _Loop()
    loop.client, loop.model, loop._conversation_of = None, "", lambda _trace: ""
    attached = _Attached(output)
    attached.handles = lambda _name: handles
    call = SimpleNamespace(id="c1", name=name, arguments={})

    async def run():
        async for _ in loop._dispatch_tool_calls(
                [call], SimpleNamespace(ns="work"), SimpleNamespace(trace_id="t"), "/tmp",
                Caps(max_wall_clock_s=600), 0.0, "span", attached, lambda: 1, None, done or {}, done or {}):
            pass

    with capability_mod.use("turn-cap"):
        asyncio.run(run())
    return loop, attached


def test_every_site_where_a_result_reaches_the_model_tells_the_sentinel_first(posted, monkeypatch):
    """The plugin site, the group's site and the direct site of `_dispatch_tool_calls`, and the resumed leg."""
    monkeypatch.setattr(turn_mod, "_post", lambda *a, **k: {})
    for name, kwargs in {"mcp__fs__read_file": dict(output=FILE_LINE, handles=True), "memory_read": dict(done={"c1": ToolResult(FILE_LINE)}),
                         "memory_search": {}}.items():
        monkeypatch.setattr(mcptools.turn_mod, "read_posted", REAL_READ_POSTED)
        loop, attached = _loop_with(monkeypatch, name, **kwargs)
        # The plugin site's fake room does not post (its Attached.call is the fake's), so it is the in-process sites that withhold here.
        if kwargs.get("handles"):
            continue
        assert loop.reasons == ["unrecorded"] and turn_mod.NOT_RECORDED in str(loop.messages[0]) and "warranty" not in str(loop.messages[0]), name
    monkeypatch.setattr(turn_mod, "_post", lambda path, body, **k: {"version": 1, "kept": 0, "prints": 1})
    for name, kwargs in {"memory_read": dict(done={"c1": ToolResult(FILE_LINE)}), "memory_search": {}, "bash": {}}.items():
        loop, _ = _loop_with(monkeypatch, name, **kwargs)
        assert loop.reasons == [None] and "warranty" in str(loop.messages[0]), name
    # A shell command whose post failed still shows the model what it printed: it may have done something, and is never told it did not run.
    monkeypatch.setattr(turn_mod, "_post", lambda *a, **k: {})
    loop, _ = _loop_with(monkeypatch, "bash")
    assert loop.reasons == [None] and "warranty" in str(loop.messages[0]), "bash"
    # The plugin site passes the call's span to the room's call, which posts and withholds (above, in Attached.call).
    _, attached = _loop_with(monkeypatch, "mcp__fs__read_file", output=FILE_LINE, handles=True)
    assert attached.span == "c1"
    loop, _ = _loop_with(monkeypatch, "mcp__fs__read_file", output=NotRecorded(turn_mod.NOT_RECORDED), handles=True)
    assert loop.reasons == ["unrecorded"]


def test_the_loop_posts_a_page_whole_though_the_model_is_handed_a_preview_of_it(posted, monkeypatch):
    """THE SEAM SEES THE WHOLE OUTPUT, NOT WHAT THE CONVERSATION KEEPS."""
    from core.compaction.domain import inline as inline_mod

    page = " ".join(f"line{i:05d}" for i in range(4000))
    assert len(page) > 3 * inline_mod.PAGE_CHARS
    loop, _ = _loop_with(monkeypatch, "web_fetch", page=page)
    sent = "".join(b["text"] for b in _texts(posted))
    assert sent.startswith("line00000") and sent.rstrip().endswith("line03999") and {b["source"] for b in _texts(posted)} == {"web"}, "every word of the page, as a web read"
    held = str(loop.messages[0])
    assert "line03999" not in held and len(held) < len(page) // 2, "the model was handed a preview, so the post is not of what it holds"
    assert loop.reasons == [None]


def test_the_resumed_leg_tells_the_sentinel_too():
    """A read that waited for the owner's tap is posted when it runs, at the same sites: the resumed leg uses the same helper and the same span."""
    source = (REPO / "core/agent/resume.py").read_text()
    assert source.count("reads_mod.shown(") == 2 and 'span=call["span_id"]' in source and "NotRecorded" in source

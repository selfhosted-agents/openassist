"""The ladder: rung 1 clears old tool output and commits only if it pays; rung 2 asks for a checkpoint; a second pass waits for the prompt to regrow; passes that do not help stop."""

from __future__ import annotations

import dataclasses

from core.compaction.adapters import loop as loop_adapter
from core.agent import citations
from core.compaction.domain import checkpoint, clear, numbers, units
from core.config import fence
from core.compaction.app import engine
from tests.compaction.fakes import SYSTEM, Stub, ask, call, conversation, owner, round_, talk, tokens

WINDOW = 32_768


def _just_over(rounds_result_chars: int, window: int = WINDOW):
    """A conversation a few rounds past the trigger, tool results of the given size."""
    trigger = numbers.sizes(window, reserve=2_048).trigger
    messages = conversation(2, rounds_result_chars)
    n = 2
    while tokens(messages) <= trigger:
        messages += round_(n, rounds_result_chars)
        n += 1
    return messages


def test_rung_one_clears_old_results_to_stubs_when_that_pays_and_asks_no_model():
    messages = _just_over(4_000)
    result, stub = ask(messages)

    assert result.record.rung == "clear" and result.record.outcome == "cleared" and not stub.requests
    assert result.record.freed >= numbers.sizes(WINDOW, reserve=2_048).payoff
    cleared = [m for m in result.messages if m.get("role") == "tool" and clear.is_stub(m["content"])]
    assert cleared and all(m["tool_call_id"] and m["name"] == "bash" for m in cleared)
    assert "recall_output" in cleared[0]["content"] and "step 0" in cleared[0]["content"], "a stub names what ran and how to read it back"
    assert result.messages[-2:] == messages[-2:], "the newest round is the tail and stays whole"
    calls = [m for m in result.messages if m.get("tool_calls")]
    assert len(calls) == len([m for m in messages if m.get("tool_calls")]), "a clear keeps every call's name and arguments"


def test_rung_one_that_cannot_pay_edits_nothing_and_rung_two_follows():
    """Results of 300 characters cannot free a quarter of the trigger, so the old results stay as they are in the request and the checkpoint is asked for."""
    messages = conversation(2, 300)
    n = 2
    while tokens(messages) <= numbers.sizes(WINDOW, reserve=2_048).trigger:
        messages += round_(n, 300, parallel=1) * 1 + [{"role": "user", "content": "more " * 400}] * 1 + [{"role": "assistant", "content": "ok " * 100}]
        n += 1
    result, stub = ask(messages)

    assert result.record.rung == "summary" and stub.requests
    assert not any(clear.is_stub(str(m.get("content"))) for m in stub.requests[0]), "rung 1 edited nothing in the request the summariser was sent"
    assert stub.requests[0][:-1] == messages


def test_rung_one_that_pays_but_still_leaves_the_prompt_over_the_trigger_is_not_taken():
    """A pass that frees a quarter of the trigger and still ends over it would fire again at the next call: rung 2 runs on the real history instead."""
    messages = [*talk(10, 3_000), *conversation(12, 4_000)[2:], *talk(12, 3_000)[1:]]
    cleared = clear.clear(messages, units.tail_start(messages, numbers.sizes(WINDOW, reserve=2_048).tail))
    sizes = numbers.sizes(WINDOW, reserve=2_048)
    assert cleared.freed >= sizes.payoff and tokens(messages) - cleared.freed > sizes.trigger
    result, stub = ask(messages)
    assert result.record.rung == "summary" and stub.requests


def test_a_second_pass_cannot_fire_until_the_prompt_has_regrown_to_the_trigger():
    result, _ = ask(talk(24, 3_000))
    after = result.messages
    assert result.record.rung == "summary" and tokens(after) < numbers.sizes(WINDOW, reserve=2_048).trigger
    again, stub = ask(after)
    assert again.record is None and not stub.requests
    grown = [*after, *talk(24, 3_000)[1:]]
    assert ask(grown)[0].record is not None


def test_a_forced_pass_runs_whatever_the_size_and_a_manual_one_is_always_rung_two():
    messages = talk(8, 3_000)
    assert ask(messages)[0].record is None
    overflow, stub = ask(messages, caller="overflow")
    assert overflow.record is not None and overflow.record.caller == "overflow"
    manual, stub = ask(messages, caller="manual", instructions="keep the invoice numbers")
    assert manual.record.rung == "summary" and manual.record.caller == "manual"
    assert "FOCUS" in stub.requests[0][-1]["content"] and "keep the invoice numbers" in stub.requests[0][-1]["content"]
    assert all("keep the invoice numbers" not in str(m.get("content")) for m in manual.messages), "what /compact was told is used in the one request and stored nowhere"


def test_two_ineffective_summary_passes_stop_the_automatic_ones_and_a_manual_one_still_runs():
    messages = _just_over(4_000)
    assert ask(messages, stopped=True)[0].record is None
    assert ask(messages, stopped=True, caller="manual")[0].record is not None
    assert ask(messages, stopped=True, caller="overflow")[0].record is not None


def test_a_pass_is_judged_on_the_providers_own_count_after_it():
    record = ask(talk(24, 3_000))[0].record
    line = int(record.trigger * numbers.INEFFECTIVE_SHARE)
    bad = loop_adapter.judged(record, line + 1)
    good = loop_adapter.judged(record, line - 1)
    assert (bad.outcome, bad.measured_after) == ("ineffective", line + 1) and good.outcome == record.outcome
    assert loop_adapter.judged(dataclasses.replace(record, rung="clear", outcome="cleared"), line + 1).outcome == "cleared", "only a summary pass can be ineffective"


def test_the_prefix_is_read_again_at_a_summary_pass_and_never_at_a_clear():
    class Spy:
        def __init__(self):
            self.calls = 0

        def reread(self, system):
            self.calls += 1
            return {**system, "content": "a fresher system message"}

    spy = Spy()
    cleared, _ = ask(_just_over(4_000), prefix=spy)
    assert cleared.record.rung == "clear" and spy.calls == 0 and cleared.messages[0]["content"] == "You are the assistant."
    summarised, _ = ask(talk(24, 3_000), prefix=spy)
    assert summarised.record.rung == "summary" and spy.calls == 1 and summarised.record.prefix_reread
    assert summarised.messages[0]["content"] == "a fresher system message"


def test_the_summary_comes_first_the_owners_rows_follow_it_oldest_first_and_the_tail_ends_the_context():
    messages = talk(24, 3_000)
    result, _ = ask(messages)
    out = result.messages
    summary = next(i for i, m in enumerate(out) if checkpoint.is_summary(m))
    assert summary == 1 and out[summary]["content"].startswith(checkpoint.SUMMARY_OPEN)
    assert out[summary]["origin"] == {"kind": "", "source": "summary", "receipt": ""}
    tail = messages[result.tail:]
    rows = out[summary + 1:len(out) - len(tail)]
    assert rows and all(m["role"] == "user" and m["origin"]["receipt"] for m in rows), "the owner's own rows stay real rows, receipt and all"
    assert [r["content"] for r in rows] == sorted((r["content"] for r in rows), key=lambda c: int(c.split()[1])), "oldest first"
    assert out[len(out) - len(tail):] == tail and tail[-2:] == messages[-2:], "the newest exchange is the tail, whole"
    assert units.unpaired(out) == set()


def test_a_pass_with_nothing_old_enough_to_fold_does_nothing_and_says_so():
    small = [dict(conversation(0)[0]), owner("hi")]
    result, stub = ask(small, caller="manual")
    assert result.record is None and result.reason == "nothing to compact" and result.messages == small and not stub.requests


def test_an_owner_compact_on_a_chat_shorter_than_the_kept_tail_folds_all_but_the_newest_exchange():
    """A chat inside the kept tail: the owner's /compact folds all but the newest exchange; an automatic pass still waits."""
    messages = talk(8, 2_000, plain=True)
    assert units.tail_start(messages, numbers.sizes(200_000, reserve=2_048).tail) <= 1, "the fixture must fit inside the ordinary tail"
    manual, stub = ask(messages, window=200_000, caller="manual")
    assert manual.record is not None and manual.record.rung == "summary" and stub.requests
    assert manual.tail == len(messages) - 2 and manual.messages[-2:] == messages[-2:]
    assert ask(messages, window=200_000)[0].record is None
    assert engine.kept_tail(talk(1, 600, plain=True), 25_000, "manual") <= 1, "one exchange has nothing older to fold"


def test_what_the_system_looked_up_for_the_turn_and_a_recalled_output_are_never_stubbed():
    messages = conversation(30, 4_000)
    note = [{"role": "assistant", "content": "", "tool_calls": [call("ctx", "turn_context")]}, {"role": "tool", "tool_call_id": "ctx", "name": "turn_context", "content": "notes " + "n" * 4_000}]
    recalled = [{"role": "assistant", "content": "", "tool_calls": [call("rec", "recall_output", ref="x")]}, {"role": "tool", "tool_call_id": "rec", "name": "recall_output", "content": "whole " + "w" * 4_000}]
    out = clear.clear([*messages[:2], *note, *recalled, *messages[2:]], tail=len(messages))
    assert out.messages[3] == note[1] and out.messages[5] == recalled[1] and out.count > 0


def test_an_earlier_turn_s_notes_and_a_report_become_stubs_with_no_ref_and_the_report_keeps_its_ending():
    def pair(i, name, text):
        return [{"role": "assistant", "content": "", "tool_calls": [call(i, name)]}, {"role": "tool", "tool_call_id": i, "name": name, "content": text}]
    report = "Background · check the ledger · done.\n" + "r" * 4_000
    earlier = [{"role": "user", "content": "first"}, *pair("ctx1", "turn_context", "notes " + "n" * 4_000), *pair("rep", "background_report", report)]
    newest = [{"role": "user", "content": "second"}, *pair("ctx2", "turn_context", "notes " + "n" * 4_000)]
    messages = [{"role": "system", "content": "s"}, *earlier, *newest]
    out = clear.clear(messages, tail=len(messages)).messages
    assert clear.is_stub(out[3]["content"]) and "recall_output" not in out[3]["content"]
    assert clear.is_stub(out[5]["content"]) and out[5]["content"].endswith("Background · check the ledger · done.") and "recall_output" not in out[5]["content"]
    assert out[-1] == messages[-1], "the newest turn keeps what it was handed"


def test_a_summary_that_came_back_no_smaller_is_still_charged_and_leaves_the_conversation_alone():
    huge = Stub("x" * 400_000)
    result, _ = ask(talk(24, 3_000), summariser=huge)
    assert result.record is None and result.reason == "not smaller" and len(result.messages) == len(talk(24, 3_000))
    assert result.spent["units"] == 300 and result.spent["calls"] == 1, "the call was made and is the run's spend"


def test_no_call_is_made_when_what_would_be_folded_cannot_come_out_smaller_than_its_checkpoint():
    """One enormous unread result and a one-line question before it: the question stays as an owner row and nothing else is old enough to be worth 180 seconds of a model's time."""
    messages = [dict(conversation(0)[0]), owner("read it"), *round_(0, 400_000)]
    for caller in ("auto", "overflow", "manual"):
        result, stub = ask(messages, caller=caller)
        assert not stub.requests and result.spent == {}, caller


def test_a_page_the_model_answered_from_is_a_stub_on_every_later_turn():
    """A research chat re-sent every page and listing on each of its later calls."""
    def pair(i, name, text, **args):
        return [{"role": "assistant", "content": "", "tool_calls": [call(i, name, **args)]}, {"role": "tool", "tool_call_id": i, "name": name, "content": text}]
    earlier = [owner("first", 1), *pair("f1", "web_fetch", "page " + "p" * 3_000, url="https://a.example/x"), *pair("b1", "bash", "out " + "o" * 3_000),
               {"role": "assistant", "content": "answered from the page"}]
    now = [owner("second", 2), *pair("s2", "web_search", "listing " + "l" * 3_000, query="tides"), *pair("f2", "web_fetch", "page " + "q" * 3_000, url="https://b.example/y")]
    messages = [dict(SYSTEM), *earlier, *now]
    result = engine.run(engine.Request(messages=messages, window=200_000, reserve=1_000), Stub())
    out = result.messages
    assert clear.is_stub(out[3]["content"]) and 'recall_output("f1")' in out[3]["content"] and '"https://a.example/x"' in out[3]["content"]
    assert out[5] == messages[5], "a command's output is not a page"
    assert out[9:] == messages[9:], "this turn's listing and page have not been answered from yet"
    assert result.record is not None and result.record.rung == "clear" and result.record.folded == 1
    again = engine.run(engine.Request(messages=out, window=200_000, reserve=1_000), Stub())
    assert again.messages == out and again.record is None, "a stub is not cut again: the next call's prefix stays the same bytes"


def _pair(i, name, text, **args):
    return [{"role": "assistant", "content": "", "tool_calls": [call(i, name, **args)]}, {"role": "tool", "tool_call_id": i, "name": name, "content": text}]


def test_a_stale_clear_that_pays_stubs_the_answered_pages_in_the_same_pass():
    """Two rewrites in one turn are two prefixes and two cache writes: the stale clear and the answered pages go in one pass."""
    messages = [dict(SYSTEM), owner("first", 1), *_pair("b1", "bash", "out " + "o" * 30_000, command="ls"), {"role": "assistant", "content": "listed"},
                owner("second", 2), *_pair("f2", "web_fetch", "page " + "p" * 3_000, url="https://a.example/x"), {"role": "assistant", "content": "read it"},
                owner("third", 3)]
    result = engine.run(engine.Request(messages=messages, window=200_000, reserve=1_000), Stub())
    out = result.messages
    assert clear.is_stub(out[3]["content"]) and clear.is_stub(out[7]["content"]), "the old output and the answered page are both stubs"
    assert result.record is not None and result.record.folded == 2
    again = engine.run(engine.Request(messages=out, window=200_000, reserve=1_000), Stub())
    assert again.messages == out and again.record is None, "the next call of the turn rewrites nothing"


def test_a_search_stub_keeps_each_result_s_title_and_address():
    """"Open the second result" needs its address: a search stub keeps the results' titles and URLs, and still names how long the listing was."""
    lines = [f"Result {n} title · https://site{n}.example/page{n} · a snippet that goes on " + "s" * 200 for n in range(1, 4)]
    listing = "Search results from html.duckduckgo.com.\n" + "\n".join(lines)
    messages = [dict(SYSTEM), owner("first", 1), *_pair("s1", "web_search", listing, query="tides"), {"role": "assistant", "content": "found"}, owner("second", 2)]
    stubbed = clear.read_pages(messages).messages[3]["content"]
    assert clear.is_stub(stubbed) and clear.stub_chars(stubbed) == len(listing)
    for n in range(1, 4):
        assert f"Result {n} title" in stubbed and f"https://site{n}.example/page{n}" in stubbed
    assert "snippet" not in stubbed and len(stubbed) < len(listing)


def _page(url: str, title: str, body_chars: int) -> str:
    """A Playwright MCP snapshot as the browser plugin returns it."""
    return f"### Page\n- Page URL: {url}\n- Page Title: {title}\n### Snapshot\n```yaml\n- main [ref=e1]:\n" + "  - link [ref=e2]\n" * (body_chars // 18) + "```"


def _browsed(i: str, tool: str, own: str, then: str = "", **args) -> list[dict]:
    """A browser call and its message as the loop appends it: numbered, the plugin's words fenced, and the follow-on snapshot after them (`dispatch._page_after`)."""
    told = fence.plugin_data(tool, own) + (f"\n{fence.plugin_data('mcp__browser__browser_snapshot', then)}" if then else "")
    return [{"role": "assistant", "content": "", "tool_calls": [call(i, tool, **args)]},
            {"role": "tool", "tool_call_id": i, "name": tool, "content": citations.numbered(int(i[-1]), told), "ref": f"a1b2c3d4:{i}"}]


def _three_pages() -> list[dict]:
    """One turn, no answer yet: a snapshot, a navigate that brought one, a command, a click that brought one."""
    return [dict(SYSTEM), owner("walk the site", 1),
            *_browsed("c1", "mcp__browser__browser_snapshot", _page("https://site.example/", "Home", 15_000)),
            *_browsed("c2", "mcp__browser__browser_navigate", "### Page\n- Page URL: https://site.example/boxes", _page("https://site.example/boxes", "Boxes", 15_000),
                      url="https://site.example/boxes"),
            *_pair("b3", "bash", "out " + "o" * 3_000, command="ls"),
            *_browsed("c4", "mcp__browser__browser_click", "### Page\n- Page URL: https://site.example/list", _page("https://site.example/list", "List", 15_000), target="e2")]


def test_only_the_newest_browser_page_is_sent_whole_and_an_older_one_is_a_stale_stub_naming_its_page():
    """A browser walk: two 12-21K snapshots rode each of a turn's later calls. An older page is one line that names it and how to read it back."""
    messages = _three_pages()
    result = engine.run(engine.Request(messages=messages, window=200_000, reserve=1_000), Stub())
    out = result.messages
    first, second = out[3]["content"], out[5]["content"]
    assert clear.is_stub(first) and clear.is_stub(second) and len(first) < 400 and len(second) < 400 and "\n" not in first
    assert '"https://site.example/"' in first and '"Home"' in first and "stale page" in first and 'recall_output("a1b2c3d4:c1")' in first
    assert '"https://site.example/boxes"' in second and '"Boxes"' in second, "the page the follow-on read, not only what the navigate said"
    assert 'recall_output("a1b2c3d4:c2-then")' in second and out[5]["ref"] == "a1b2c3d4:c2-then", "a follow-on's words are read back under its own span"
    assert clear.stub_chars(second) > 15_000, "its size is the snapshot's"
    assert out[7] == messages[7] and out[9] == messages[9], "a command's output is untouched, and the newest page stays whole"
    assert result.record is not None and result.record.folded == 2
    again = engine.run(engine.Request(messages=[*out, *_pair("b5", "bash", "out", command="pwd")], window=200_000, reserve=1_000), Stub())
    assert again.record is None, "no newer page, no rewrite: the next call's cached prefix holds"


def test_a_browser_walk_stored_before_0_3_still_splits_at_its_follow_on_page():
    """Answers stored before 0.3 open with "from the browser plugin."; the follow-on page in one is still found, so it keeps its own ref."""
    messages = [{**m, "content": m["content"].replace(" from the browser connector.", " from the browser plugin.")} if m.get("role") == "tool" else m
                for m in _three_pages()]
    assert any(" from the browser plugin." in str(m.get("content")) for m in messages)
    out = engine.run(engine.Request(messages=messages, window=200_000, reserve=1_000), Stub()).messages
    assert '"Boxes"' in out[5]["content"] and out[5]["ref"] == "a1b2c3d4:c2-then"


def test_a_stub_names_a_hostile_pages_title_and_a_results_title_in_ascii():
    """A page's title is a stranger's text: a right-to-left override or a zero-width space it plants is an escape in the stub, never the character."""
    planted = "Home\u202etxt.exe\u200b"
    page = clear._page(_page("https://site.example/", planted, 100))
    results = clear._results(f"{planted} · https://site.example/a")
    for stub in (page, results):
        assert stub and stub.isascii() and "\\u202e" in stub and "\\u200b" in stub, stub


def test_a_page_the_stale_clear_cuts_is_read_back_under_its_follow_on_ref():
    """A follow-on page cut by any rung is named by its own span, never by the call it followed, whose words are a line."""
    messages = [*_three_pages(), {"role": "assistant", "content": "walked"}, owner("next", 2)]
    out = clear.clear(messages, len(messages) - 1).messages
    assert 'recall_output("a1b2c3d4:c4-then")' in out[9]["content"] and '"List"' in out[9]["content"]

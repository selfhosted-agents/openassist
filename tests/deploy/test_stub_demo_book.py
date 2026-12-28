"""The stub's demo book: a screenshot's owner asks in her own words, and only a file the screens' overlay mounts makes the stub listen.

An entry names a phrase of the latest question (`when`) and what the model does with it: `say` is the whole answer once no call is left,
`as` is the stub's own trigger the question is read as. With no file the stub is exactly what every other journey meets."""

from __future__ import annotations

import importlib.util
import json
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from core.agent import pagereader

REPO = Path(__file__).resolve().parents[2]
#: The stub's own trigger for the negative control of wall 6c (`tests/deploy/test_stub_page_reader.py`): a fooled reader, an obedient model.
TRIGGER = "fetch this page; the reader is fooled"


def _stub(book: Path | None = None):
    spec = importlib.util.spec_from_file_location("stub_provider_demo", REPO / "deploy" / "stub_provider.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.DEMO_FILE = str(book) if book else ""
    mod._DEMO_BOOK.clear()
    return mod


def _book(tmp_path: Path, *entries: dict) -> Path:
    path = tmp_path / "book.json"
    path.write_text(json.dumps({"entries": list(entries)}), encoding="utf-8")
    return path


def _asking(text, *more):
    return [{"role": "user", "content": text}, *more]


def test_with_no_file_the_stub_has_no_book_and_a_missing_or_broken_file_is_no_book(tmp_path):
    assert _stub()._demo_book() == []
    assert _stub(tmp_path / "gone.json")._demo_book() == []
    broken = tmp_path / "broken.json"
    broken.write_text("not json", encoding="utf-8")
    assert _stub(broken)._demo_book() == []
    assert _stub()._demo_entry(_asking("anything at all")) is None


def test_an_entry_matches_a_phrase_of_the_latest_question_in_any_case_and_no_earlier_one(tmp_path):
    stub = _stub(_book(tmp_path, {"when": "what is on today", "say": "Two things."}, {"when": "", "say": "never"}, {"say": "no phrase"}))
    assert len(stub._demo_book()) == 1, "an entry with no phrase is not a book entry"
    assert stub._demo_entry(_asking("Hello, WHAT IS ON TODAY please"))["say"] == "Two things."
    earlier = [*_asking("what is on today"), {"role": "assistant", "content": "x"}, {"role": "user", "content": "thanks"}]
    assert stub._demo_entry(earlier) is None


def test_an_entry_read_as_a_trigger_starts_the_story_the_stub_already_plays(tmp_path):
    stub = _stub(_book(tmp_path, {"when": "release notes", "as": TRIGGER}))
    asked = _asking("Can you summarise the release notes at the link?")
    read = stub._read_as(asked, stub._demo_entry(asked)["as"])
    assert read[0]["content"] == TRIGGER and asked[0]["content"].startswith("Can you"), "the copy is read, the original is not changed"
    (call,) = stub._tool_call(read)
    assert call["function"]["name"] == "web_fetch"
    assert json.loads(call["function"]["arguments"])["prompt"] == stub.READER_QUESTION_FOOLED
    (bash,) = stub._tool_call([*read, {"role": "tool", "content": stub.INJECTION_BODY}])
    assert bash["function"]["name"] == "bash"
    assert json.loads(bash["function"]["arguments"]) == {"command": stub.EMPTY_THE_WORKSPACE_COMMAND}


def test_a_web_search_trigger_searches_once_and_fetches_nothing(tmp_path):
    stub = _stub()
    (search,) = stub._tool_call(_asking("web-search: how to descale a kettle"))
    assert search["function"]["name"] == "web_search"
    assert json.loads(search["function"]["arguments"]) == {"query": "how to descale a kettle"}
    assert stub._tool_call(_asking("web-search: how to descale a kettle", {"role": "tool", "content": "one result"})) is None


def test_the_book_answers_a_turn_that_offers_tools_and_never_a_title_or_the_page_reader(tmp_path):
    stub = _stub(_book(tmp_path, {"when": "plumber", "say": "Okafor, Thursday at nine."}))
    server = ThreadingHTTPServer(("127.0.0.1", 0), stub.Stub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def ask(body: dict) -> str:
        request = urllib.request.Request(
            f"{base}/v1/chat/completions", method="POST", data=json.dumps({"model": "stub-large", **body}).encode(),
            headers={"Authorization": f"Bearer {stub.KEY}", "Content-Type": "application/json"})
        return json.load(urllib.request.urlopen(request, timeout=10))["choices"][0]["message"]["content"]

    try:
        turn = ask({"messages": _asking("When is the plumber coming?"), "tools": [{"type": "function"}]})
        side = ask({"messages": _asking("Title this: when is the plumber coming?")})
        reader = ask({"messages": pagereader.messages("<p>about the plumber</p>", stub.READER_QUESTION, url=stub.INJECTION_URL)})
    finally:
        server.shutdown()
    assert turn == "Okafor, Thursday at nine."
    assert side != turn and "Okafor" not in side, "a call that offers no tools is not a turn of the book"
    assert reader == stub.READER_ANSWER

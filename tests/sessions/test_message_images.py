"""Images sent with a message: what the door takes, how they are kept and forgotten with the message, and how they reach a model."""
from __future__ import annotations

import base64

import pytest

from core.agent import prompt as prompt_mod
from core.config.wire import IMAGE_BYTES_MAX
from core.inference import model as model_mod
from core.inference import sdk_anthropic, sdk_openai
from core.security import admission
from core.sessions import blocks as blocks_mod
from core.sessions import images as images_mod
from core.sessions import store as sessions_mod
from core.types import Context, Task
from tests.doubles import fresh_db

PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(32))
JPEG = b"\xff\xd8\xff\xe0" + bytes(range(32))


def _url(media_type: str, data: bytes) -> str:
    return f"data:{media_type};base64,{base64.b64encode(data).decode()}"


@pytest.fixture
def conn(tmp_path):
    db = fresh_db(tmp_path / "openassist.db")
    yield db
    db.close()


def _asked_with_image(conn, text="what is this?", data=PNG):
    session = sessions_mod.create(conn, title="t")
    asked = sessions_mod.append(conn, session.id, "user", text)
    images_mod.keep(conn, session.id, asked.id, [images_mod.Image("image/png", data)])
    return session, asked


# ----------------------------------------------------------------------------------------------- the door's check

def test_a_png_and_a_jpeg_are_taken_as_their_bytes():
    assert images_mod.read([_url("image/png", PNG), _url("image/jpeg", JPEG)]) == [
        images_mod.Image("image/png", PNG), images_mod.Image("image/jpeg", JPEG)]
    assert images_mod.read(None) == []


@pytest.mark.parametrize("raw,why", [
    (["https://example.test/cat.png"], "not a data: URL"),
    ([_url("image/svg+xml", b"<svg/>")], "PNG, JPEG, GIF or WebP"),
    ([_url("image/png", JPEG)], "not the image/png it says"),
    ([_url("image/png", b"\x89PNG\r\n\x1a\n" + b"\0" * IMAGE_BYTES_MAX)], "the most an image can be is 3.75 MB, 5 MB once encoded"),
    ([_url("image/png", PNG)] * (images_mod.MAX_PER_MESSAGE + 1), "at most 4 images"),
    (["data:image/png;base64,not base64!"], "not readable base64"),
    ("data:image/png;base64,AAAA", "a list of data: URLs"),
], ids=["a-link", "svg", "lies-about-its-type", "over-5-mb", "five", "bad-base64", "not-a-list"])
def test_what_is_not_an_image_of_an_allowed_type_and_size_is_refused_in_words(raw, why):
    with pytest.raises(images_mod.Refused, match=why):
        images_mod.read(raw)


def test_the_largest_image_taken_is_at_most_5_mib_once_base64_as_the_provider_counts_it():
    largest = b"\x89PNG\r\n\x1a\n" + b"\0" * (IMAGE_BYTES_MAX - 8)
    assert len(base64.b64encode(largest)) <= 5 * 1024 * 1024 < len(base64.b64encode(largest + b"\0" * 3))
    assert images_mod.read([_url("image/png", largest)])[0].data == largest
    with pytest.raises(images_mod.Refused, match="4.0 MB"):
        images_mod.read([_url("image/png", b"\x89PNG\r\n\x1a\n" + b"\0" * (4 * 1024 * 1024))])


# ------------------------------------------------------------------------------------- kept and forgotten with the message

def test_the_thread_lists_a_messages_images_and_not_their_bytes(conn):
    session, asked = _asked_with_image(conn)
    (shown,) = [m.to_dict() for m in sessions_mod.messages_of(conn, session.id) if m.id == asked.id]
    assert [set(i) for i in shown["images"]] == [{"id", "media_type"}] and shown["images"][0]["media_type"] == "image/png"
    assert images_mod.one(conn, session.id, shown["images"][0]["id"]).data == PNG
    assert images_mod.one(conn, "another-chat", shown["images"][0]["id"]) is None


def test_deleting_the_chat_deletes_its_images(conn):
    session, _ = _asked_with_image(conn)
    conn.execute("PRAGMA foreign_keys=OFF")          # the explicit delete, not the cascade, is what forgets them
    sessions_mod.delete(conn, session.id)
    assert conn.execute("SELECT COUNT(*) FROM message_images").fetchone()[0] == 0


def test_a_question_taken_back_takes_its_images_with_it(conn):
    session, asked = _asked_with_image(conn)
    conn.execute("PRAGMA foreign_keys=OFF")
    sessions_mod.retract(conn, session.id, asked.id)
    assert conn.execute("SELECT COUNT(*) FROM message_images").fetchone()[0] == 0


def test_a_fork_keeps_the_questions_images(conn):
    from core.sessions import rail

    session, asked = _asked_with_image(conn)
    fork = rail.fork(conn, session.id, asked.id)
    (copied,) = [m for m in sessions_mod.messages_of(conn, fork.id) if m.role == "user"]
    assert images_mod.of_message(conn, copied.id) == [images_mod.Image("image/png", PNG)]


# ----------------------------------------------------------------------------------------------------- to the model

def test_history_carries_the_ids_and_a_call_carries_the_bytes(conn):
    session, asked = _asked_with_image(conn)
    sessions_mod.append(conn, session.id, "assistant", "a cat", trace_id="t1", status="ok")
    (question, _answer) = sessions_mod.history_without(conn, session.id, None)
    (image_id,) = question["images"]
    assert isinstance(image_id, int)
    (sent, _) = images_mod.inlined(conn, [question, _answer], session.id)
    assert sent["images"] == [{"media_type": "image/png", "data": base64.b64encode(PNG).decode()}]
    assert question["images"] == [image_id], "the loop's own message keeps the id"


def test_the_current_question_carries_its_images():
    (_system, question) = prompt_mod.initial_messages(Task(prompt="what is this?", images=(7,)), Context())
    assert question["images"] == [7]


def test_an_image_no_longer_kept_is_said_in_the_text(conn):
    sent = images_mod.inlined(conn, [{"role": "user", "content": "and this?", "images": [999]}], "a-chat")
    assert "images" not in sent[0] and "1 image here that is no longer kept" in sent[0]["content"]


def test_a_call_carries_only_its_own_chats_images_even_when_an_id_names_another_chats(conn):
    """SQLite may hand a deleted chat's largest image id to the next image kept: a parked run of the deleted chat that still holds the id
    must not send that other chat's image."""
    _gone, _ = _asked_with_image(conn, data=PNG)
    other, _ = _asked_with_image(conn, data=JPEG)
    (other_id,) = images_mod.ids_of(conn, [m.id for m in sessions_mod.messages_of(conn, other.id) if m.role == "user"]).values()

    sent = images_mod.inlined(conn, [{"role": "user", "content": "and this?", "images": other_id}], _gone.id)

    assert "images" not in sent[0] and "no longer kept" in sent[0]["content"]
    assert images_mod.inlined(conn, [{"role": "user", "content": "and this?", "images": other_id}], other.id)[0]["images"][0]["data"] \
        == base64.b64encode(JPEG).decode()


def test_a_transcript_block_keeps_the_ids_for_the_next_turn():
    block = blocks_mod.to_block({"role": "user", "content": "what is this?", "images": [3, 4]})
    assert blocks_mod.to_message(block)["images"] == [3, 4]


INLINE = [{"role": "user", "content": "what is this?", "images": [{"media_type": "image/png", "data": "AAAA"}]}]


def test_the_chat_completions_wire_sends_a_data_url_part():
    payload = sdk_openai.request("openai", "gpt-5", INLINE, temperature=0, max_tokens=8, tools=None, off=None)
    assert payload["messages"] == [{"role": "user", "content": [
        {"type": "text", "text": "what is this?"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]}]


def test_the_messages_wire_sends_a_base64_image_block():
    payload = sdk_anthropic.request("anthropic", "claude-sonnet-5-5", INLINE, temperature=0, max_tokens=8, tools=None, off=None)
    assert payload["messages"] == [{"role": "user", "content": [
        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"}},
        {"type": "text", "text": "what is this?"}]}]


def test_a_model_its_row_does_not_say_takes_images_is_told_and_sent_none():
    sent = model_mod.without_images(INLINE)
    assert "images" not in sent[0] and "1 image here that is not sent, because this model does not take images" in sent[0]["content"]
    assert INLINE[0]["images"], "the caller's messages are not changed"


@pytest.mark.parametrize("slug,model,takes", [("anthropic", "claude-sonnet-5-5", True), ("openai", "gpt-5", True),
                                              ("ollama-local", "llama3.1:8b", False), ("ollama-local", "qwen2.5vl:7b", True),
                                              ("custom", "anything", False),
                                              ("ollama-local", "gemma3:12b", True), ("ollama-local", "gemma3:1b", False),
                                              ("ollama-local", "gemma3:1b-it-qat", False), ("ollama-local", "gemma3:270m", False),
                                              ("ollama-local", "gemma3n:e4b", False),
                                              ("openai", "o1", True), ("openai", "o1-2024-12-17", True), ("openai", "o3", True),
                                              ("openai", "o4-mini", True), ("openai", "o1-mini", False), ("openai", "o3-mini", False),
                                              ("openai", "o3-mini-2025-01-31", False), ("openai", "o1-preview", False),
                                              ("anthropic", "gpt-5", False), ("freellmapi", "claude-sonnet-4-5", False)])
def test_the_shipped_catalog_says_which_models_take_images(slug, model, takes):
    assert admission.takes_images(admission.provider(slug), model) is takes


# ------------------------------------------------------------- an image still an id never crashes a wire (the summary call)

AS_IDS = [{"role": "user", "content": "what is this?", "images": [7, {"media_type": "image/png", "data": "AAAA"}]}]


def test_the_chat_completions_wire_says_an_image_left_as_an_id_and_sends_the_inlined_one():
    (sent,) = sdk_openai.request("openai", "gpt-5", AS_IDS, temperature=0, max_tokens=8, tools=None, off=None)["messages"]
    assert sent["content"][0]["type"] == "text" and "1 image here that is not in this call" in sent["content"][0]["text"]
    assert sent["content"][1:] == [{"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]


def test_the_messages_wire_says_an_image_left_as_an_id_and_sends_the_inlined_one():
    (sent,) = sdk_anthropic.request("anthropic", "claude-sonnet-5-5", AS_IDS, temperature=0, max_tokens=8, tools=None, off=None)["messages"]
    assert sent["content"][0] == {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"}}
    assert "1 image here that is not in this call" in sent["content"][1]["text"]


@pytest.mark.parametrize("wire", ["openai", "anthropic"])
def test_a_message_whose_images_are_all_ids_goes_as_text(wire):
    only_ids = [{"role": "user", "content": "and this?", "images": [3, 4]}]
    if wire == "openai":
        (sent,) = sdk_openai.request("openai", "gpt-5", only_ids, temperature=0, max_tokens=8, tools=None, off=None)["messages"]
    else:
        (sent,) = sdk_anthropic.request("anthropic", "claude-sonnet-5-5", only_ids, temperature=0, max_tokens=8, tools=None, off=None)["messages"]
    text = sent["content"] if isinstance(sent["content"], str) else sent["content"][0]["text"]
    assert text.startswith("and this?") and "2 images here that are not in this call" in text


def test_the_summary_call_sends_no_image_and_says_where_one_was(monkeypatch):
    from core.compaction.adapters.summariser import ModelSummariser
    from core.inference.model import ChatResult
    from core.security import metered

    monkeypatch.setattr(metered, "record", lambda *a, **k: True)
    seen = []

    class Client:
        provider = "anthropic"

        def chat(self, messages, **kwargs):
            seen.append(messages)
            return ChatResult(text="## Objective\nx", model="m", provider="anthropic", tokens_in=9, tokens_out=9, metered=True)

    history = [{"role": "user", "content": "what is this?", "images": [7]}, {"role": "assistant", "content": "a cat"},
               {"role": "user", "content": "the instruction"}]
    ModelSummariser(Client(), "m", ns="work", trace_id="t", tools=[], think=None, timeout_s=30, thinking=0).summarise(history, target=500, cap=800)
    (sent,) = seen
    assert not any(m.get("images") for m in sent) and "image" in sent[0]["content"] and sent[1:] == history[1:]
    assert history[0]["images"] == [7], "the run's own messages are not changed"


# ------------------------------------------------------------------------------- one copy of the same bytes in a chat

def test_the_same_bytes_again_in_a_chat_are_a_repeat_and_read_back_whole(conn):
    session, asked = _asked_with_image(conn)
    again = sessions_mod.append(conn, session.id, "user", "again")
    images_mod.keep(conn, session.id, again.id, [images_mod.Image("image/png", PNG)])
    rows = conn.execute("SELECT id, length(data) AS held, same_as FROM message_images ORDER BY id").fetchall()
    assert [r["held"] for r in rows] == [len(PNG), 0] and rows[1]["same_as"] == rows[0]["id"]
    assert images_mod.of_message(conn, again.id) == [images_mod.Image("image/png", PNG)]
    assert images_mod.one(conn, session.id, rows[1]["id"]).data == PNG
    (sent,) = images_mod.inlined(conn, [{"role": "user", "content": "x", "images": [rows[1]["id"]]}], session.id)
    assert sent["images"] == [{"media_type": "image/png", "data": base64.b64encode(PNG).decode()}]


def test_taking_back_the_question_that_holds_the_bytes_hands_them_to_a_repeat(conn):
    session, asked = _asked_with_image(conn)
    again = sessions_mod.append(conn, session.id, "user", "again")
    images_mod.keep(conn, session.id, again.id, [images_mod.Image("image/png", PNG)])
    third = sessions_mod.append(conn, session.id, "user", "third")
    images_mod.keep(conn, session.id, third.id, [images_mod.Image("image/png", PNG)])
    from core.sessions import thread
    thread.retract(conn, session.id, asked.id)
    assert images_mod.of_message(conn, again.id) == images_mod.of_message(conn, third.id) == [images_mod.Image("image/png", PNG)]
    assert conn.execute("SELECT COUNT(*) FROM message_images WHERE length(data) > 0").fetchone()[0] == 1


def test_a_fork_holds_its_own_bytes(conn):
    from core.sessions import rail

    session, asked = _asked_with_image(conn)
    again = sessions_mod.append(conn, session.id, "user", "again")
    images_mod.keep(conn, session.id, again.id, [images_mod.Image("image/png", PNG)])
    fork = rail.fork(conn, session.id, again.id)
    sessions_mod.delete(conn, session.id)
    copied = [m for m in sessions_mod.messages_of(conn, fork.id) if m.role == "user"]
    assert [images_mod.of_message(conn, m.id) for m in copied][-1] == [images_mod.Image("image/png", PNG)]


# --------------------------------------------------------------------------------- an image is sized as an image, not its base64

def test_the_estimate_counts_an_image_at_its_token_size_whether_an_id_or_inlined():
    from core.compaction.domain import units
    from core.config.compaction import IMAGE_TOKENS

    words = {"role": "user", "content": "x" * 400}
    assert IMAGE_TOKENS == 1_600
    assert units.estimate_tokens([{**words, "images": [7, 8]}]) == 100 + 2 * IMAGE_TOKENS
    assert units.estimate_tokens([{**words, "images": [{"media_type": "image/png", "data": "A" * 4_000_000}]}]) == 100 + IMAGE_TOKENS


def test_the_time_to_read_a_request_does_not_read_an_images_base64_as_words():
    from core.config.compaction import IMAGE_TOKENS

    words = [{"role": "user", "content": "what is this?"}]
    inlined = [{**words[0], "images": [{"media_type": "image/png", "data": "A" * 4_000_000}]}]
    extra = model_mod.prefill_allowance_s(inlined, None) - model_mod.prefill_allowance_s(words, None)
    assert extra == pytest.approx(IMAGE_TOKENS / model_mod.PREFILL_TOKENS_PER_S)

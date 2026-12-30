"""A tool answer that is not text is one line in the conversation."""

from __future__ import annotations

import json
import zlib
from pathlib import Path

import pytest

from core.compaction.domain import inline
from core.config import fence

TOOL = "mcp__filesystem__read_text_file"
REF = "7c1e0000:call_9"


def _pdf_as_text() -> str:
    """A PDF with a compressed stream, as a text tool hands it over: decoded as UTF-8 with replacement characters."""
    stream = zlib.compress(bytes(range(256)) * 400)
    raw = b"%PDF-1.7\n1 0 obj\n<< /Length " + str(len(stream)).encode() + b" /Filter /FlateDecode >>\nstream\n" + stream + b"\nendstream\nendobj\n%%EOF"
    return raw.decode("utf-8", errors="replace")


def _tokens(text: str) -> int:
    return len(text) // 4 + 1


def test_a_pdf_read_through_a_plugin_costs_under_100_tokens():
    text = fence.plugin_data(TOOL, _pdf_as_text())

    said = inline.shown(text, ref=REF, allowed=30_000, failed=False, tool=TOOL)

    assert _tokens(said) < 100, said
    assert "PDF" in said and "not text" in said
    assert "�" not in said and "FlateDecode" not in said


def test_a_document_is_pointed_at_the_shipped_reader_and_never_called_unreadable():
    """A pdf_text answer once said "binary data" for a user's PDFs, the line having said the reader was not installed. The line names the checked
    documents plugin's own tool, and what to tell the owner when it is not there."""
    entry = json.loads((Path(__file__).resolve().parents[2] / "config/plugins/checked/documents.json").read_text())
    (server,) = entry["block"]["servers"]
    (tool,) = entry["block"]["servers"][server]["tools"]
    zipped = (b"PK\x03\x04" + bytes(range(256)) * 50).decode("utf-8", errors="replace")
    for text, tool_name in ((fence.plugin_data(TOOL, _pdf_as_text()), TOOL), (zipped, "bash")):
        said = inline.shown(text, ref=REF, allowed=30_000, failed=False, tool=tool_name)
        assert f"mcp__{entry['name']}__{tool}" in said and "Connectors page" in said and "not installed" not in said, said
    image = (b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 50).decode("utf-8", errors="replace")
    assert "documents" not in inline.shown(image, ref=REF, allowed=30_000, failed=False, tool="bash"), "an image is no document"


@pytest.mark.parametrize("head, kind", [(b"\x89PNG\r\n\x1a\n", "PNG"), (b"PK\x03\x04", "ZIP"), (b"\x1f\x8b\x08", "gzip"),
                                        (b"\xff\xd8\xff\xe0", "binary")])
def test_other_binary_answers_are_named_too(head, kind):
    text = (head + bytes(range(256)) * 50).decode("utf-8", errors="replace")
    said = inline.shown(text, ref=REF, allowed=30_000, failed=False, tool="bash")
    assert kind in said and len(said) < 400, said


def test_japanese_text_is_text():
    text = "吾輩は猫である。名前はまだ無い。どこで生れたかとんと見当がつかぬ。\n" * 40
    assert inline.binary_kind(text) is None
    assert inline.shown(text, ref=REF, allowed=30_000, failed=False, tool=TOOL) == text


def test_a_short_answer_with_a_tab_and_an_accent_is_text():
    assert inline.binary_kind("name\tcafé\nprice\t3€\n") is None


def test_a_dense_text_is_capped_in_tokens_not_characters():
    """20,000 characters of Japanese are about 20,000 tokens, past a 30,000-character cap's 7,500; the same length of English fits."""
    japanese = "吾輩は猫である。名前はまだ無い。" * 1_250
    english = "The library opens at nine on weekdays. " * 512

    cut = inline.shown(japanese, ref=REF, allowed=30_000, failed=False, tool="bash")

    assert len(cut) < 4_000 and "recall_output" in cut
    assert inline.shown(english[:20_000], ref=REF, allowed=30_000, failed=False, tool="bash") == english[:20_000]


def test_a_cap_in_tokens_never_goes_below_a_preview():
    assert inline.token_aware(30_000, "あ" * 50_000) >= inline.PREVIEW_CHARS

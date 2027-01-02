"""One list of recipient names (gateway/vocabulary/words.json), read in any spelling; the browser still keeps a copy."""

from __future__ import annotations

import re
from pathlib import Path

from core.inference.toolsummary import SEND_KEYS, address_text, fold_key, summarise

ROOT = Path(__file__).resolve().parents[2]


def test_an_object_recipient_is_read_by_the_fields_the_gateway_reads():
    graph = [{"emailAddress": {"name": "Eve", "address": "eve@outside.example"}}, {"Email": "kim@example.com"}, "sam@example.com", 7, {"name": "nobody"}]
    assert address_text(graph) == "eve@outside.example, kim@example.com, sam@example.com"


def test_the_consoles_mail_card_reads_the_same_list():
    source = (ROOT / "frontend" / "src" / "kernel" / "shell" / "mailfields.ts").read_text(encoding="utf-8")
    body = re.search(r"export const SEND_KEYS = \[(.*?)\];", source, re.DOTALL)
    assert body and tuple(re.findall(r'"([^"]*)"', body.group(1))) == SEND_KEYS


def test_every_spelling_folds_to_one_key_as_go_folds_it():
    for spelled in ("bcc_recipients", "bccRecipients", "BCC-Recipients", "BccRecipients"):
        assert fold_key(spelled) == "bccrecipients"
    assert fold_key("Reply-To") == fold_key("replyTo") == fold_key("reply_to") == "replyto"
    # Go's strings.ToLower maps one rune to one rune: a dotted capital I is an i, a final capital sigma a medial one, a Kelvin sign a k.
    assert fold_key("recİpient") == "recipient" and fold_key("ΑΣ") == "ασ" and fold_key("\u212aey") == "key"


def test_a_recipient_under_any_listed_key_in_any_spelling_is_named_on_the_trace_line():
    """The line a call is recorded by names every recipient the card shows: `{"to": owner, "bcc_recipients": [eve]}` read `to owner: hi`."""
    for key in SEND_KEYS:
        if key == "to":
            continue
        for spelled in {key, key.upper(), key.title()}:
            line = summarise("send_email", {"to": "alice@example.com", spelled: "eve@outside.example", "body": "hi"})
            assert "eve@outside.example" in line, (spelled, line)

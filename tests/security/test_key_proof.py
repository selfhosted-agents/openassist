"""What the forward record proves about a model call: "hostd put the key on exactly this call"."""

from __future__ import annotations

import time

import httpx
import pytest

from core.clients import hostd as hostd_client
from core.inference.model import ProviderClient
from core.security import keyproof, metered, vault
from tests.provider_replies import anthropic_stream

# Forwarding, not choosing: the vault holds an install that turned refusing unchosen models off (rt-75 has its own tests).
pytestmark = pytest.mark.usefixtures("refusing_off")

TRACE, SPAN, OTHER = "trace-1", "a" * 32, "b" * 32


def row(status="200", *, span=SPAN, trace=TRACE, gate=200, **more) -> dict:
    return {"fwd": "f", "ts_ms": 1, "trace": trace, "span": span, "slug": "anthropic", "path": "v1/messages", "reservation": 7,
            "gate": gate, "status": status, "head_ms": 5, "end_ms": 9, **more}


def answer(rows, *, truncated=False) -> dict:
    return {"forwards": rows, "truncated": truncated}


def proved(rows, span=SPAN, trace=TRACE, slug="anthropic", **more):
    return keyproof.proof(answer(rows, **more), trace=trace, span=span, slug=slug)


def test_one_success_row_naming_the_span_proves_it_and_hands_back_that_row():
    mine = row()
    assert proved([row(span=OTHER), mine, row(trace="elsewhere")]) is mine


@pytest.mark.parametrize("rows", [
    [],
    [row(span=OTHER)],
    [row(trace="elsewhere")],
    [row("200"), row("200")],
    [row("200"), row("204")],
    [row("500")],
    [row(keyproof._PENDING, gate=None)],
    [row(keyproof._PENDING), row("200")],
    [row("unreachable", gate=403)],
    [row("301")],
    [row("2xx")],
    [row("")],
], ids=lambda rows: "-".join(r["status"] or "empty" for r in rows) or "no rows")
def test_everything_but_exactly_one_success_with_no_unrecorded_sibling_is_not_proven(rows):
    assert proved(rows) is None


def test_a_rate_limit_the_sdk_waited_out_does_not_unprove_the_call_that_then_answered():
    answered = row("200")
    assert proved([row("429"), answered]) is answered


def test_a_call_with_no_span_is_never_proven():
    assert proved([row(span="")], span="") is None


@pytest.mark.parametrize("path", ["v1/models", "v1/messages/count_tokens", "embeddings", "api/ps", "models"])
def test_a_success_on_a_route_that_is_not_a_generation_does_not_prove_a_chat_that_failed(path):
    """The agent picks the label: a 2xx read of the model list under the span of a chat call that returned 500 is not the key put on that call."""
    failed_chat = row("500")
    assert proved([failed_chat, row("200", path=path)]) is None
    assert proved([failed_chat, row("200", path=path), row("200")]) is not None, "control: the chat's own 200 still proves it"


def test_a_success_from_another_provider_does_not_prove_the_call_of_this_one():
    assert proved([row("200", slug="openai")]) is None
    answered = row("200", slug="openai", path="chat/completions")
    assert proved([row("200", slug="anthropic"), answered], slug="openai") is answered


def test_a_chain_that_asked_a_second_member_of_one_provider_proves_neither():
    """A member that answered a head and then said nothing is passed over for the next under the same span; two members of one provider look alike."""
    assert proved([row("200"), row("200")]) is None


def test_a_fallback_to_another_provider_proves_the_member_that_answered():
    slow, answered = row("200", slug="openai", path="chat/completions"), row("200")
    assert proved([slow, answered]) is answered
    assert proved([slow, answered], slug="openai") is slow


def test_an_answer_cut_at_the_ceiling_proves_nothing():
    """A later row may be missing, and a missing duplicate is exactly what would make a claim false."""
    assert proved([row()], truncated=True) is None
    assert proved([row()]) is not None, "control: the same row in a whole answer proves"


def test_an_answer_that_does_not_say_it_is_whole_is_read_as_cut():
    assert keyproof.proof({"forwards": [row()]}, trace=TRACE, span=SPAN, slug="anthropic") is None


def test_the_pending_word_is_the_one_hostd_writes():
    from hostd import forwards

    assert keyproof._PENDING == forwards.PENDING


# ------------------------------------------------------------------------- the whole road --

KEY = "sk-ant-api03-a-key-that-must-never-appear-anywhere-ZZZ"
CAPABILITY = "a-capability-not-a-real-one"


def test_the_span_the_agent_sent_is_proven_by_the_row_the_console_reads_back(credentials_process, tmp_path, monkeypatch):
    from hostd.routes import forward

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    vault.LocalEncryptedStore().put("providers", "anthropic", {"key": KEY})
    monkeypatch.setattr(hostd_client, "_token", lambda: CAPABILITY)
    monkeypatch.setattr("hostd.server.turn_mod.who_holds_turn", lambda token, **_: (token == CAPABILITY, TRACE, "svc:console"))
    reply = anthropic_stream("ok")
    seen: list[httpx.Request] = []

    async def stream():
        yield reply.content

    def provider(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=stream())

    monkeypatch.setattr(forward, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(provider)))

    with metered.streaming(metered.ANSWER, span=SPAN):
        ProviderClient("anthropic", metered=True).chat([{"role": "user", "content": "hi"}], model="claude-sonnet-5-5")
    with metered.streaming(metered.ANSWER, span=OTHER):
        ProviderClient("anthropic", metered=True).chat([{"role": "user", "content": "again"}], model="claude-sonnet-5-5")

    read = hostd_client.forwards(TRACE)
    rows = read["forwards"]
    assert [r["span"] for r in rows] == [SPAN, OTHER] and read["truncated"] is False
    first = keyproof.proof(read, trace=TRACE, span=SPAN, slug="anthropic")
    assert first is not None and (first["status"], first["slug"], first["path"]) == ("200", "anthropic", "v1/messages")
    assert keyproof.proof(read, trace=TRACE, span=OTHER, slug="anthropic") is not None
    assert keyproof.proof(read, trace=TRACE, span="c" * 32, slug="anthropic") is None
    only = hostd_client.forwards(TRACE, span=OTHER)
    assert [r["span"] for r in only["forwards"]] == [OTHER] and keyproof.proof(only, trace=TRACE, span=OTHER, slug="anthropic") is not None
    assert hostd_client.forwards("another-trace") == {"forwards": [], "truncated": False}
    window = hostd_client.forwards(since_ms=0)
    assert [r["span"] for r in window["forwards"]] == [SPAN, OTHER] and window["truncated"] is False
    assert keyproof.proof(window, trace=TRACE, span=SPAN, slug="anthropic") is not None
    assert hostd_client.forwards(since_ms=int(time.time() * 1000) + 60_000) == {"forwards": [], "truncated": False}
    assert all("x-oa-span" not in sent.headers for sent in seen), "the label reached the provider"
    assert KEY not in str(rows) and CAPABILITY not in str(rows)

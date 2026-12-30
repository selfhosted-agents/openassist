"""One real call to prove a provider works: `ProviderClient.chat` with the smallest answerable question.

The call takes the turn path (gate, then SDK through hostd), so a pass proves the product can use the key."""

from __future__ import annotations

import re

from core.clients import hostd as hostd_client
from core.inference import model as model_mod
from core.inference.model import ModelUnavailable

TIMEOUT_S = 90.0

#: THE TOOL TEST: one tool definition, offered and never run, and the first-run guide's own task to use it on. The model's answer is read only for whether it holds a call.
#: It goes through `ProviderClient.chat`, not the loop, so no tool runs and no card is filed. The room for words is wider than the plain probe's: a model that
#: thinks first must not run out of tokens before the call.
NOOP_TOOL = {"type": "function", "function": {
    "name": "make_file", "description": "Makes a file with this text in it. Offered for a test, never run.",
    "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"]}}}
TOOL_MESSAGES = [{"role": "user", "content": "Create a file called hello.txt that says hello."}]
TOOL_MAX_TOKENS = 1024


def probe(slug: str, model: str, *, contained: bool = False, budget_remaining_usd: float | None = None,
          tool: dict | None = None) -> dict:
    """`{model, wire, tokens_in, tokens_out, latency_ms, text, priced}`; `priced` is the gate's verdict
    (`on-machine`, `declared-free` or `book`). Raises `NotAdmitted` or `ModelUnavailable`; a rate limit is
    reported. With a `tool` the model is offered it and asked to call it, and the answer also holds `tool_calls`, the names it called."""
    from core.security.admission import provider as catalog_row

    client = model_mod.client_for(provider=slug, model=model, contained=contained,
                                  budget_remaining_usd=budget_remaining_usd)
    client.wait_budget_s = 0.0
    result = client.chat(TOOL_MESSAGES if tool else hostd_client.PROBE_MESSAGES, model=model,
                         max_tokens=TOOL_MAX_TOKENS if tool else hostd_client.PROBE_MAX_TOKENS, timeout_s=TIMEOUT_S,
                         tools=[tool] if tool else None, think=False if tool else None)
    return {"model": result.model, "wire": (catalog_row(slug) or {}).get("wire"), "tokens_in": result.tokens_in,
            "tokens_out": result.tokens_out, "latency_ms": result.latency_ms, "text": result.text,
            "priced": "on-machine" if client.on_machine else "book" if client.metered else "declared-free",
            **({"tool_calls": [call.name for call in result.tool_calls], "status": result.status} if tool else {})}


#: A server's own words that it will not take the `tools` field (Ollama: "... does not support tools"). Any other 400 or 422 says nothing about the model.
REFUSES_TOOLS = re.compile(r"(?:does not|doesn't|do not|cannot) (?:support|use|accept) tools|tools? (?:are|is) not supported|tool[ _-]?(?:use|calling|choice)\b.{0,40}\bnot supported", re.I)


def takes_tools(slug: str, model: str, *, contained: bool = False, budget_remaining_usd: float | None = None) -> bool | None:
    """Whether the model answers with a call to `NOOP_TOOL` when offered it: True when it called that tool, False when it answered in words or its server
    said it takes no tools (`REFUSES_TOOLS`), None when the test said nothing about the model (an answer cut off by its length, a call to a tool never
    offered, a timeout, any other error). The gate's refusal (`NotAdmitted`) is the caller's to read: the route turns it into None."""
    try:
        answer = probe(slug, model, contained=contained, budget_remaining_usd=budget_remaining_usd, tool=NOOP_TOOL)
    except ModelUnavailable as exc:
        refused = not exc.by_hostd and exc.status in (400, 422) and REFUSES_TOOLS.search(f"{exc.account} {exc}")
        return False if refused else None
    if NOOP_TOOL["function"]["name"] in answer["tool_calls"]:
        return True
    return None if answer["tool_calls"] or answer["status"] == "truncated" else False

"""The one road a memory text takes to a vector: this machine's embedder, via hostd's `ollama-local` route.

On this machine or not at all: a vector is the owner's text in another form (partly invertible), so any
other provider is refused. The model, its width and whether meaning search is on are the owner's. A model
may want a task prefix (`PREFIXES`); vectors are cut to width and renormalised (`fit`).

A query has a deadline: a turn waits `embed_wait_ms`, then ranks by keyword alone, the call finishing on
its own thread to warm the model. A search tool call waits `SEARCH_WAIT_S`. A claim has none. After a miss,
for `MISS_REMEMBER_S`, waits are short and none starts while the late call runs.
"""

from __future__ import annotations

import contextvars
import json
import math
import re
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import Future
from concurrent.futures import TimeoutError as DeadlineMissed
from dataclasses import dataclass
from typing import Any, TypeVar

from core.clients import hostd as hostd_client
from core.inference import embeddings as embeddings_mod
from core.memory.domain import caps as caps_mod

__all__ = ["EmbedderUnavailable", "Plan", "PREFIXES", "QUERY_CHARS", "SEARCH_WAIT_S", "refusal", "switched_off", "plan", "prefixed", "fit", "embed", "embed_query", "probe",
           "running", "forget"]

#: `(claim prefix, question prefix)` by model name; a model not here takes its text as it is.
PREFIXES: dict[str, tuple[str, str]] = {"nomic-embed-text": ("search_document: ", "search_query: ")}

#: A pasted document makes a poor question vector: only the first of it is embedded.
QUERY_CHARS = 400
#: How long the memory_search tool waits for its question's vector before it searches by keyword alone.
SEARCH_WAIT_S = 5.0
#: How long a question's call is let run on its own thread after the turn has stopped waiting for it.
QUERY_CALL_S = 10.0
#: How long a missed deadline is remembered, process-wide.
MISS_REMEMBER_S = 60.0

_T = TypeVar("_T")


class EmbedderUnavailable(RuntimeError):
    """The embedder did not answer in time, refused, or is switched off. The sentence is the reason."""


@dataclass(frozen=True)
class Plan:
    """What the arm is set to: the model and the width kept."""

    model: str
    dim: int


def refusal() -> str:
    """Why meaning search is off right now, or `""`: the owner's switch, an off-machine `ollama-local`, or a cloud model."""
    chosen = embeddings_mod.chosen()
    if not chosen.on:
        return "the embedder is off (Models)"
    if not embeddings_mod.on_this_machine():
        return "the embedder answers off this machine, and a vector is your text in another form"
    if chosen.model.casefold().endswith(embeddings_mod.CLOUD_SUFFIXES):
        return f"{chosen.model} is a cloud model, and an embedding is made on this machine only"
    return ""


def switched_off() -> bool:
    """Whether the owner turned meaning search off (`refusal`'s first case, which is a choice and not a fault)."""
    return not embeddings_mod.chosen().on


def plan() -> Plan | None:
    """The embedder as the owner set it, or `None` when it may not be asked (`refusal`)."""
    return None if refusal() else Plan(embeddings_mod.chosen().model, caps_mod.caps()["embed_dim"])


def prefixed(model: str, texts: Sequence[str], *, query: bool) -> list[str]:
    prefix = PREFIXES.get(model, ("", ""))[1 if query else 0]
    return [prefix + text for text in texts]


def fit(vector: Sequence[float], dim: int) -> list[float]:
    """`vector` cut to its first `dim` values and scaled to unit length."""
    cut = [float(x) for x in vector[:dim]]
    norm = math.sqrt(sum(x * x for x in cut))
    return [x / norm for x in cut] if norm else cut


def embed(texts: Sequence[str], *, model: str, dim: int, query: bool, timeout_s: float = embeddings_mod.TIMEOUT_S) -> list[list[float]]:
    """One unit vector of at most `dim` values per text, in order. `EmbedderUnavailable` when hostd or the model said no."""
    try:
        answer = embeddings_mod.embed({"model": model, "input": prefixed(model, texts, query=query)}, timeout_s=timeout_s)
    except (hostd_client.HostdRefused, hostd_client.HostdUnavailable) as exc:
        raise EmbedderUnavailable(f"{model} did not embed: {_plain(exc)}") from exc
    return [fit(row["embedding"], dim) for row in answer["data"]]


_BODY = re.compile(r"\s*(\{.*\})\s*$", re.DOTALL)


def _plain(exc: Exception) -> str:
    """A refusal's words without the JSON it came in: `the provider answered 502: {"detail": "x could not be reached."}` reads `the provider answered 502: x could not be reached.`
    Health and Today show this sentence, and the owner has no use for braces."""
    text = str(exc)
    if not (found := _BODY.search(text)):
        return text
    try:
        body = json.loads(found.group(1))
    except ValueError:
        return text
    words = body.get("detail") or body.get("error") or body.get("message") if isinstance(body, dict) else None
    if isinstance(words, dict):
        words = words.get("detail") or words.get("error") or words.get("message")
    return f"{text[:found.start()]} {words.strip()}".strip() if isinstance(words, str) and words.strip() else text


def probe(model: str, dim: int) -> int:
    """The width this model really gives at `dim` (a model narrower than `dim` keeps its own), asking it once: what the job stores under, and a check that it answers at all."""
    return len(embed(["ping"], model=model, dim=dim, query=True, timeout_s=QUERY_CALL_S)[0])


_lock = threading.Lock()
_late: dict[str, Any] = {"missed": None, "call": None}


def running() -> bool:
    """Whether a question's call is still running on its own thread."""
    call = _late["call"]
    return call is not None and not call.done()


def forget() -> None:
    """No miss remembered (a test's start)."""
    with _lock:
        _late.update(missed=None, call=None)


def _within(call: Callable[[], _T], wait_s: float) -> _T:
    """`call()` on its own daemon thread with the caller's context, waited `wait_s`; `EmbedderUnavailable` if longer.

    Also at once while an earlier call runs; within `MISS_REMEMBER_S` of a miss the wait is the push's."""
    with _lock:
        if running():
            raise EmbedderUnavailable("the embedder is still answering an earlier question")
        if _late["missed"] is not None and time.monotonic() - _late["missed"] < MISS_REMEMBER_S:
            wait_s = min(wait_s, caps_mod.caps()["embed_wait_ms"] / 1000)
        done: Future[_T] = Future()
        _late["call"] = done
    context = contextvars.copy_context()

    def run() -> None:
        try:
            done.set_result(context.run(call))
        except BaseException as exc:                                          # noqa: BLE001
            done.set_exception(exc)

    threading.Thread(target=run, name="memory-embed-query", daemon=True).start()
    try:
        return done.result(timeout=wait_s)
    except DeadlineMissed:
        _late["missed"] = time.monotonic()
        raise EmbedderUnavailable(f"the embedder took more than {round(wait_s * 1000)} ms") from None


def embed_query(text: str, *, model: str, dim: int, wait_s: float) -> list[float]:
    """The vector of a question within `wait_s` seconds, or `EmbedderUnavailable`."""
    return _within(lambda: embed([text[:QUERY_CHARS]], model=model, dim=dim, query=True, timeout_s=QUERY_CALL_S)[0], wait_s)

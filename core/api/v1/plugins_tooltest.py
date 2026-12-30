"""`POST /api/v1/plugins/{name}/tools/{tool}/test {args}`: the owner's Test of one read of a plugin, from its page (`docs/specs/plugins.md`, "Test").
The use case is `core.plugins.app.tooltest`; this module is who may ask and how the answer is shown.

**THE OWNER'S SIGNED-IN BROWSER ALONE.** `guarded` already refuses the agent (it holds no bearer that opens it), a turn capability and a client
token (`require_token` takes neither); a request that presents the operator's bearer is refused here too (`session_required`), so a test is a
person at the console and never a script. The cookie's same-origin check is `require_token`'s.

**THE ANSWER IS OUTSIDE TEXT.** It is written out with the card's character rules (`approval_card.visible_text`: what acts spelled as its escape,
lookalikes spelled out), cut at `RESULT_CHARS` and returned to this request only: no chat, memory, prompt or audit line holds it. The page draws
it as plain text in a box marked as the tool's, never as markdown or HTML.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from fastapi import Body, HTTPException, Request

from core.api.v1 import _base, plugins_pages
from core.api.v1._base import guarded
from core.plugins.app import tooltest
from core.plugins.domain import tooltest as tooltest_domain
from core.security import approvals  # noqa: F401  (approval_card imports from it: loaded first, whatever the package's own order)
from core.security.approval_card import visible_text
from core.tools.watchread import WatchReads

__all__ = ["RESULT_CHARS", "RUNNING_MAX", "SAYS_CHARS", "run_tool_test", "shown"]

#: The most characters of a tool's answer the page is given, after its characters are written out.
RESULT_CHARS = 4000
#: The most characters of why a test has no answer (the plugin's own error can be long).
SAYS_CHARS = 1000

#: How many tests may run at once in this console, one per plugin at most: each holds a worker thread for as long as its room takes.
RUNNING_MAX = 2

_STATUS = {"missing": 404, "state": 409, "invalid": 400}


class _Running:
    """The plugins with a test in flight. A press while that plugin's test runs, or while `RUNNING_MAX` run, is a 409 and starts nothing."""

    def __init__(self) -> None:
        self._lock, self._names = threading.Lock(), set[str]()

    @contextmanager
    def one(self, name: str) -> Iterator[None]:
        with self._lock:
            if name in self._names or len(self._names) >= RUNNING_MAX:
                said = (f"A test of {name} is already running." if name in self._names
                        else "Other tests are running; try again when one has finished.")
                raise HTTPException(409, {"error": "test_running", "detail": said})
            self._names.add(name)
        try:
            yield
        finally:
            with self._lock:
                self._names.discard(name)


_RUNNING = _Running()


def reads() -> Any:
    """The read path a test takes: the space-watch reads, which a test replaces."""
    return WatchReads()


def _text_of(data: dict[str, Any]) -> str:
    if set(data) == {"text"} and isinstance(data["text"], str):
        return data["text"]
    return json.dumps(data, ensure_ascii=False, indent=2)


def shown(text: str, limit: int) -> dict[str, Any]:
    """`text` as the page may draw it, with its size before anything: CUT FIRST to `limit` characters (writing out only lengthens it, so nothing
    past that could be shown, and an answer may be a megabyte), then written out by the card's rules, then cut to `limit` again."""
    spelled, flagged = visible_text(text[:limit])
    return {"text": spelled[:limit], "bytes": len(text.encode("utf-8", "replace")), "truncated": len(text) > limit or len(spelled) > limit,
            **({"lookalike": True} if flagged else {})}


def _written(said: Any) -> Any:
    """Every string of an outline written out by the card's character rules, as the raw answer is."""
    if isinstance(said, str):
        return visible_text(said)[0]
    if isinstance(said, list):
        return [_written(item) for item in said]
    if isinstance(said, dict):
        return {key: _written(value) for key, value in said.items()}
    return said


@guarded.post("/plugins/{name}/tools/{tool}/test")
def run_tool_test(name: str, tool: str, request: Request, body: Any = Body(default=None)) -> dict:
    if _base.supplied_token(request):
        raise HTTPException(403, {"error": "session_required",
                                  "detail": "A tool is tested from the connector's page in a signed-in browser, not with a bearer."})
    args = body.get("args", {}) if isinstance(body, dict) else None
    wired = plugins_pages.collaborators(request.app.state.openassist_db)
    try:
        with _RUNNING.one(name):
            done = tooltest.run(wired["store"], reads(), wired["changes"], name, tool, args)
    except tooltest.TestRefused as exc:
        raise HTTPException(_STATUS[exc.kind], {"error": exc.code, "detail": str(exc)}) from None
    out: dict[str, Any] = {"outcome": done.outcome, "elapsed_ms": done.elapsed_ms, "limit": RESULT_CHARS}
    if done.data is not None:
        # A READABLE OUTLINE BESIDE THE RAW TEXT (`tooltest.outline`): outside text too, so every name and value is written out by the card's rules.
        said = tooltest_domain.outline(done.data)
        return {**out, "result": shown(_text_of(done.data), RESULT_CHARS), **({"outline": _written(said)} if said else {})}
    return {**out, "says": shown(done.says, SAYS_CHARS)}

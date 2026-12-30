"""What a model is shown of a call the gateway performed, and why it failed if it did.

Nothing here decides or performs: `toolbox.run_through_the_gateway` hands the answer here to be put into
words and into the `ToolResult` the loop records (`gateway_result`).
"""

from __future__ import annotations

import html
from html.parser import HTMLParser
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from core.config import fence
from core.runs.record import ToolResult
from core.security import pagewords
from core.types import FailedAnswer
from core.agent.web.extract import Trafilatura

if TYPE_CHECKING:
    from core.agent.toolbox import Approval

__all__ = ["DATA_BANNER", "EXTRACTOR", "FETCH_SOURCE_HEAD", "PAGE_NOT_KEPT", "approval_fields", "page_text",
           "not_run_sentence", "gateway_result", "plugin_data", "tool_listing", "reader_data"]

#: Search outcomes meaning the engine would not answer; `empty` is not one, an honest nothing is an answer.
_SEARCH_REFUSALS = ("refused", "anomaly")

def _approval_fields(approval: "Approval | None") -> dict:
    """The fields a re-presented tap travels as, or nothing.

    The first four go all or none, as the gateway requires. The tag and its timestamp go together or not
    at all: they make the four a proof, since a bearer holder could mint the id and fingerprint.
    """
    if approval is None:
        return {}
    fields = {"approval_id": approval.approval_id, "approved_tool": approval.tool,
              "approved_digest": approval.digest, "approved_sha256": approval.sha256}
    # Only both: half a proof cannot be verified and reads as an attempt.
    if approval.mac and approval.decided_at:
        fields["approval_mac"] = approval.mac
        fields["approval_decided_at"] = approval.decided_at
        if approval.scope:
            fields["approval_scope"] = approval.scope
    return fields


def approval_fields(approval: "Approval | None") -> dict:
    """The tap fields for a resumed call the room performs itself (via `authorize`)."""
    return _approval_fields(approval)


def not_run_sentence(ran) -> str:
    """What to tell a model about a call that was allowed and did not happen.

    Not a refusal: "Refused" with the rule's "nothing blocked this" would invite a retry. The gateway's
    word rides in brackets (`Not run [already_ran]: …`), since all five record `not_run`.
    """
    if not ran.decision.allowed:
        return f"Refused: {ran.decision.reason or ran.decision.rule}"
    fallback = "the gateway allowed this call and did not perform it"
    word = f" [{ran.not_run}]" if ran.not_run else ""
    return f"Not run{word}: {ran.note or fallback}"


def _render_search(ran, budget: float) -> str:
    """A search's result lines under the DATA banner, or its own sentence why there are none (an empty list invites a guess)."""
    if ran.timed_out:
        return f"The search did not answer within {budget:.0f}s. Nothing was found."
    if ran.note and not (ran.body or "").strip():
        return f"Search: {ran.note}."
    return fence.wrap(f"Search results from {urlsplit(ran.final_url).hostname or 'the search host'}.", "web", "web_search",
                   ran.body.strip(), prose=True)


#: `_render_fetch`'s DATA banner; also repeated over a pinned section from outside content.
DATA_BANNER = fence.BANNER


#: A plugin tool's answer, fenced as data (`core.config.fence.plugin_data`, which compaction's re-fence shares).
plugin_data = fence.plugin_data


#: `tool_listing`'s first words: a search that worked and is no source, so never `citations.NOT_A_SOURCE` (`core.agent.messages`).
LISTING = "Connector tools found by tool_search; their descriptions are each connector's own words."


def tool_listing(text: str) -> str:
    """`tool_search`'s answer, fenced as data: the descriptions in it are each plugin's own words, as the same text in the tool list is."""
    return fence.wrap(LISTING, "plugins", "tool_search", text)


def reader_data(title: str, text: str) -> str:
    """A reader fork's report about a plugin, fenced as data (it may carry the plugin's words); never datamarked."""
    return fence.wrap(f"Report of the reader that read a connector for: {' '.join(title.split())[:120]}",
                   *fence.READER, text)


#: The first line of `_render_fetch`'s answer only for a page it read; task reports list sources by it.
FETCH_SOURCE_HEAD = "Source: "

#: Said above a read's answer, outside its fence: the page is gone after reading, so a later question needs a re-read.
PAGE_NOT_KEPT = "Only this answer is kept, not the page: for another question about it, call web_fetch again with the same address."


class _TextExtractor(HTMLParser):
    """A page's visible text: tags dropped, entities decoded, paragraph breaks kept. Stdlib only.

    `<script>`, `<style>`, `<noscript>` and `<template>` bodies are skipped entirely, so a page cannot plant
    a codeword there for the model (`test_render_fetch.py`).
    """

    _SKIP_TAGS = frozenset({"script", "style", "noscript", "template"})
    #: Tags whose boundary is a paragraph break.
    _BREAK_TAGS = frozenset({
        "p", "div", "br", "li", "tr", "table", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6",
        "section", "article", "header", "footer", "main", "nav", "blockquote", "pre",
    })

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        #: Depth inside `<svg>`: an icon's `<title>` is not the page's.
        self._svg_depth = 0
        self._parts: list[str] = []
        self._title_parts: list[str] | None = None
        self._src = ""
        #: (line, col, tag length) of the armed `<title>`, turned into an offset only in `finish`.
        self._title_at = (1, 0, 0)
        #: The first `<title>` wins; a later one must not overwrite it.
        self._title_done = False
        self._title_keeps = False
        self.title = ""

    def handle_starttag(self, tag: str, attrs) -> None:                    # noqa: ARG002
        if tag == "svg":
            self._svg_depth += 1
        if tag in self._SKIP_TAGS:
            self._skip_depth += 1
        elif self._skip_depth:
            return
        elif tag == "title":
            # Every `<title>` is armed, so script bodies inside one never leak; only the first non-svg one is kept.
            self._title_keeps = not self._title_done and not self._svg_depth
            self._title_parts = []
            self._title_at = (*self.getpos(), len(self.get_starttag_text() or ""))
        elif tag in self._BREAK_TAGS:
            self._parts.append("\n")

    def handle_startendtag(self, tag: str, attrs) -> None:                 # noqa: ARG002
            # A browser opens `<script/>` as a script, so a self-closing skip tag opens a skip; with no closer the
            # tail is dropped, never leaked.
        if tag in self._SKIP_TAGS:
            self._skip_depth += 1
        elif not self._skip_depth and tag in self._BREAK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == "svg":
            self._svg_depth = max(0, self._svg_depth - 1)
        if tag in self._SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
        elif self._skip_depth:
            return
        elif tag == "title" and self._title_parts is not None:
            if self._title_keeps:
                self.title = " ".join("".join(self._title_parts).split())
                self._title_done = True
            self._title_parts = None
        elif tag in self._BREAK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        if self._title_parts is not None:
            self._title_parts.append(data)
            return
        self._parts.append(data)

    def feed(self, data: str) -> None:
        self._src += data
        super().feed(data)

    def finish(self) -> None:
        """Flush at EOF: an unclosed `<title>`'s held text is page text; loops, since a re-fed tail can hold another."""
        self.close()
        while self._title_parts is not None:
            # Raw source, not decoded title data: a re-fed `&lt;/script&gt;` would close a script early.
            line, col, width = self._title_at
            at = sum(len(x) + 1 for x in self._src.split("\n")[:line - 1]) + col + width
            rest, self._title_parts, self._title_done = self._src[at:], None, True
            self.reset()
            # `_src` follows the re-fed tail, so the next offset is relative to it.
            self._src = rest
            super().feed(rest)
            self.close()

    def text(self) -> str:
        """Whitespace folded within a line; one blank line between paragraphs."""
        lines = [" ".join(line.split()) for line in "".join(self._parts).split("\n")]
        out: list[str] = []
        for line in lines:
            if line or (out and out[-1]):
                out.append(line)
        return "\n".join(out).strip()


def _extract(body: str, content_type: str) -> tuple[str, str]:
    """(text, title) for one fetched body: HTML stripped and decoded, any other type its raw text."""
    if "html" not in (content_type or "").lower():
        return (body or "").strip(), ""
    extractor = _TextExtractor()
    try:
        extractor.feed(body or "")
        extractor.finish()
    except Exception:                                                     # noqa: BLE001
        # A parser-breaking page still shows its raw body, bannered.
        return (body or "").strip(), ""
    return extractor.text(), extractor.title


#: What cleans a page before the reader sees it (`core/agent/web`); a test swaps the adapter's method, never this name.
EXTRACTOR = Trafilatura()


def page_text(body: str, content_type: str, url: str) -> str:
    """What the reader is given: an HTML page's main content as markdown (`EXTRACTOR`), else `_extract`'s text."""
    return _page_texts(body, content_type, url)[0]


def _page_texts(body: str, content_type: str, url: str) -> tuple[str, str]:
    """`(reader text, stripper text)`: the injection scan reads both, so text the extractor dropped is still caught."""
    stripped, _title = _extract(body, content_type)
    if "html" not in (content_type or "").lower():
        return stripped, stripped
    cleaned = _sanitised(body or "")
    if cleaned is None:
        return stripped, stripped
    try:
        clean = (EXTRACTOR.markdown(cleaned, url=url) or "").strip()
    except Exception:                                                     # noqa: BLE001 -- a page the extractor cannot read keeps the stripper's text
        clean = ""
    return (clean or stripped), stripped


class _Sanitiser(HTMLParser):
    """The page as HTML again, minus everything `_TextExtractor` skips, by the same rules.

    The extractor (lxml) only ever gets this, since lxml closes `<script/>` and keeps `<template>` text.
    Comments and processing instructions are dropped; text is re-escaped."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._title_open = False
        self._out: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:                    # noqa: ARG002
        if tag in _TextExtractor._SKIP_TAGS:
            self._skip_depth += 1
        elif not self._skip_depth:
            self._title_open = self._title_open or tag == "title"
            self._out.append(self.get_starttag_text() or "")

    def handle_startendtag(self, tag: str, attrs) -> None:                 # noqa: ARG002
        if tag in _TextExtractor._SKIP_TAGS:
            self._skip_depth += 1
        elif not self._skip_depth:
            self._out.append(self.get_starttag_text() or "")

    def handle_endtag(self, tag: str) -> None:
        if tag in _TextExtractor._SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
        elif not self._skip_depth:
            self._title_open = self._title_open and tag != "title"
            self._out.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        if not self._skip_depth:
            self._out.append(html.escape(data, quote=False))

    def html(self) -> str | None:
        """The cleaned page, or None when a `<title>` never closed."""
        self.close()
        return None if self._title_open else "".join(self._out)


def _sanitised(body: str) -> str | None:
    cleaner = _Sanitiser()
    try:
        cleaner.feed(body)
        return cleaner.html()
    except Exception:                                                     # noqa: BLE001 -- the stripper's text stands
        return None


def _render_fetch(ran, url: str, budget: float, read) -> str:
    """What the main model sees of a read page: `Source`, the data banner and the reader's answer.

    Nothing the page wrote is here. The reader's answer (or its `FailedAnswer`, a fetch error) is still a
    model's reading of a stranger's words, so it rides under the banner and fence. `Source: <url>` anchors
    citations and task source lists.
    """
    if ran.timed_out:
        return f"That page did not answer within {budget:.0f}s. Nothing was read."
    host = urlsplit(ran.final_url or url).hostname or "the host"
    if ran.status and ran.status >= 400:
        return f"Fetch failed: HTTP {ran.status} from {host}; nothing was read."

    text, stripped = _page_texts(ran.body or "", ran.content_type or "", ran.final_url or url)
    answer = read(text)
    if isinstance(answer, FailedAnswer):
        return answer
    lines = [f"{FETCH_SOURCE_HEAD}{url}"]
    if ran.final_url and ran.final_url != url:
        lines.append(f"(redirected to {ran.final_url})")
    # A page that held instructions for an assistant is said in the platform's words before the fence
    # (`fence.IGNORED`); the model is told not to act on them.
    tried = list(dict.fromkeys([*pagewords.found(text), *pagewords.found(stripped)]))
    held = f"{fence.IGNORED} It {'; it '.join(tried)}. " if tried else ""
    lines.append(fence.wrap(f"What the reader made of the page. {held}{PAGE_NOT_KEPT}", "web", "web_fetch", answer, prose=True))
    if ran.dropped:
        lines.append(f"[the gateway read only the first {len((ran.body or '').encode('utf-8'))} bytes of the page]")
    return "\n".join(lines)


def gateway_result(name: str, ran, rendered: str | None) -> ToolResult:
    """`run_through_the_gateway`'s `(ran, rendered)` as the result the loop records.

    The reason comes from typed fields, never the sentence: `malformed_call`, `not_run`, or a performed
    call's timeout, 4xx/5xx or refused search. An honestly empty search is `ok`.
    """
    if ran is None:
        return ToolResult(rendered, getattr(rendered, "reason", "malformed_call"))
    if rendered is None:
        return ToolResult(not_run_sentence(ran), "not_run")
    if ran.timed_out:
        return ToolResult(rendered, "timeout")
    return ToolResult(rendered, _FAILED_BY.get(name, _page_failed)(ran, rendered))


def _search_failed(ran, rendered) -> str | None:
    """A search fails when the engine refused and found nothing."""
    return "search_refused" if ran.outcome in _SEARCH_REFUSALS and not (ran.body or "").strip() else None


def _page_failed(ran, rendered) -> str | None:
    """A page fails with the reader's own reason, or on a 4xx/5xx."""
    return getattr(rendered, "reason", None) or ("http_error" if ran.status and ran.status >= 400 else None)


#: How a performed call failed, by tool: a page's way unless named here.
_FAILED_BY = {"web_search": _search_failed}

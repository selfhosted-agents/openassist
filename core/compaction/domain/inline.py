"""What the model is shown of a tool's output. The whole output stays in `tool_outputs`; the conversation holds it whole under the inline cap, and over it a preview and a ref.
Done before the result is first sent, so it never breaks a cached prefix. `recall_output` reads the rest in pages."""

from __future__ import annotations

import re

from core.compaction.domain.numbers import Sizes
from core.config import fence

__all__ = ["THEN", "BINARY_LINE", "binary_kind", "token_aware", "PREVIEW_CHARS", "FAILED_CHARS", "PAGE_CHARS", "PAGE_MAX", "ref_of", "parse_ref", "failed_command", "fence_of", "allowance", "shown", "whole_length", "was_cut", "page", "page_parts"]

#: A result over the cap is shown as this many characters from its start (Claude Code's 2,000), and a failed command as this many from both ends (its ~10,000).
PREVIEW_CHARS = 2_000
FAILED_CHARS = 10_000
#: `recall_output` returns this many characters unless asked for another number, and never more than `PAGE_MAX`: under the inline cap of the smallest window (19,660).
PAGE_CHARS = 8_000
PAGE_MAX = 16_000

#: The span of the read a checked entry runs after a call (`core.agent.dispatch`, `_page_after`): the call's own id and this.
THEN = "-then"

_RUN = 8
_REF = re.compile(rf"^([0-9a-f]{{{_RUN}}}):(.+)$", re.DOTALL)


def ref_of(trace_id: str, call_id: str) -> str:
    """The name a stub and a preview give an output: the run's first eight characters and the call's id. A model's call ids repeat across runs (`call_0`), a run's do not."""
    return f"{trace_id[:_RUN]}:{call_id}"


def parse_ref(ref: str) -> tuple[str, str]:
    """`(run prefix, call id)`; a bare ref (no run) is the asking run's own."""
    found = _REF.match(ref)
    return (found.group(1), found.group(2)) if found else ("", ref)


def failed_command(tool: str, text: str) -> bool:
    """A command whose output ends with the reason it failed: `bash` that did not exit 0."""
    return tool == "bash" and not text.startswith("exit 0")


#: THE TOOLS THE PLATFORM FENCES, by name, and what each fence names (`plugin`, `tool`) and whether it is the whole of the result. What a text says of itself decides nothing: a command's or a file's
#: output is not escaped and can spell a fence, and a result is treated as fenced only because of the tool that made it.
_FENCED = (("web_search", ("web", "web_search"), True), ("web_fetch", ("web", "web_fetch"), False), ("fetch_source", ("web", "fetch_source"), False), ("join", fence.TASK, False))


def fence_of(tool: str) -> tuple[tuple[str, str], bool] | None:
    """`((plugin, tool) the fence names, whether the fence is all of the result)` for a tool whose answer reaches the model fenced as data, else None. A plugin's answer is fenced whole."""
    if tool.startswith("mcp__"):
        plugin, _, name = tool.removeprefix("mcp__").partition("__")
        return (plugin, name), True
    return next(((named, whole) for name, named, whole in _FENCED if name == tool), None)


def allowance(sizes: Sizes, *, left: int, later: int) -> int:
    """The characters one result may take: the inline cap, or what the round has left once a preview is kept for each call still to come, never under a preview."""
    return max(PREVIEW_CHARS, min(sizes.inline_chars, left - later * PREVIEW_CHARS))


def _how(ref: str, offset: int) -> str:
    """How to read what a cut left out. THE OFFSET IS THE STORED TEXT'S, never the length of what was shown: defusing a fence tag writes `&lt;` for `<`, three characters more each, so a
    preview and its note could not otherwise agree on where the rest begins."""
    return f'recall_output("{ref}", offset={offset}) reads it {PAGE_CHARS:,} characters at a time (offset, limit).'


def _cut(hidden: int, total: int, what: str = "more characters") -> str:
    return f"… {hidden:,} {what} are not shown ({total:,} in all)."


#: A tool answer that starts with one of these is that kind of file, whatever else it holds. The text arrives decoded, so a byte that is
#: not UTF-8 may be U+FFFD: a PNG's first byte is.
_MAGIC = (("%PDF-", "a PDF"), ("PK\x03\x04", "a ZIP archive (a Word, Excel or PowerPoint file is one)"), ("\x89PNG", "a PNG image"),
          ("\ufffdPNG", "a PNG image"), ("\x1f\x8b", "a gzip archive"), ("\x1f\ufffd", "a gzip archive"))
#: How much of an answer is looked at, and the share of it that may be unprintable before it is called binary.
_SNIFF_CHARS, _UNPRINTABLE_SHARE = 4_096, 0.10
#: What the model is shown instead of an answer that is not text. The bytes stay in `tool_outputs`.
BINARY_LINE = "[This answer is {kind} (about {size}), not text, so it is not shown. {reader} Do not ask for it again as text.]"
#: THE READER OF A DOCUMENT'S WORDS is the checked `documents` plugin (`config/plugins/checked/documents.json`), a read with no card. Never "not
#: installed": whether it is depends on the owner, and a model told so says "binary data" with the reader one install away.
_DOCUMENTS = ("Read its words with mcp__documents__convert_to_markdown (uri file:// plus its path, in a folder Documents was given; tool_search "
              "finds it); with no such tool, tell the user to add Documents on the Connectors page and give it the folder.")
_DOCUMENT_KINDS = frozenset(kind for magic, kind in _MAGIC if magic in ("%PDF-", "PK\x03\x04"))
#: Characters a token, below which a text is dense (a CJK script, base64, bytes) and a cap counts its tokens; the caps assume 4.
_DENSE_CHARS_PER_TOKEN, _CAP_CHARS_PER_TOKEN, _SAMPLE_CHARS = 2.5, 4.0, 8_000


def binary_kind(text: str) -> str | None:
    """What `text` is when it is not text ("a PDF", "binary data"), else None: a known file's first bytes, or more than a tenth of its
    first 4 KB unprintable (a control character or U+FFFD; tabs, line ends and every printable script are text)."""
    head = text[:_SNIFF_CHARS]
    start = head.lstrip(" \t\r\n")                    # never `lstrip()`: Python counts \x1c-\x1f as space, and gzip opens with \x1f
    for magic, kind in _MAGIC:
        if start.startswith(magic):
            return kind
    bad = sum(1 for c in head if c == "\ufffd" or (ord(c) < 32 and c not in "\t\n\r\f\v") or 0x7f <= ord(c) < 0xa0)
    return "binary data" if head and bad > len(head) * _UNPRINTABLE_SHARE else None


def _size(text: str) -> str:
    n = len(text)
    return f"{n / 1_000_000:.1f} MB" if n >= 1_000_000 else f"{max(n // 1_000, 1)} KB"


def token_aware(allowed: int, text: str) -> int:
    """`allowed` characters as the cap means them (four a token), for `text`: fewer when its first 8,000 characters estimate under 2.5 a
    token (ASCII at four a token, anything else one each), never under a preview."""
    sample = text[:_SAMPLE_CHARS]
    if not sample:
        return allowed
    wide = sum(1 for c in sample if ord(c) > 127)
    tokens = (len(sample) - wide) / _CAP_CHARS_PER_TOKEN + wide
    per_token = len(sample) / tokens
    if per_token >= _DENSE_CHARS_PER_TOKEN:
        return allowed
    return max(PREVIEW_CHARS, int(allowed * per_token / _CAP_CHARS_PER_TOKEN))


def _not_text(text: str, tool: str) -> str | None:
    """The line that stands for an answer that is not text, or None. A fenced answer is judged by what is inside its fence."""
    kind = fence_of(tool)
    inside = fence.spans(text, whole=kind[1]) if kind is not None else None
    body = text[inside[0]:inside[1]].lstrip("\n") if inside is not None else text
    what = binary_kind(body)
    if what is None:
        return None
    return BINARY_LINE.format(kind=what, size=_size(body), reader=_DOCUMENTS if what in _DOCUMENT_KINDS else "No tool here reads it as text.")


def shown(text: str, *, ref: str, allowed: int, failed: bool, recalled: bool = False, tool: str = "") -> str:
    """`text` for the conversation: whole when it fits `allowed`, else a preview that says what is left out and how to read it. A recalled page is never cut again.

    A result of a tool the platform fences as data (`fence_of`, which `core.config.fence` wrote) is cut INSIDE its fence, both tags kept, and the platform's line stands after the closing tag,
    so the line is never read as part of the data and no fence is left open. Every other cut is of raw text, and any spelling of the fence's tag in what it keeps is defused
    (`fence.escape`), so no preview holds an opener the cut left unclosed. A failed command keeps its two ends, the line between them.

    AN ANSWER THAT IS NOT TEXT IS ONE LINE (`binary_kind`), whatever its length; a dense text's cap counts tokens (`token_aware`)."""
    if recalled:
        return text
    if (line := _not_text(text, tool)) is not None:
        return line
    allowed = token_aware(allowed, text)
    if len(text) <= allowed:
        return text
    kind = None if failed else fence_of(tool)
    if kind is not None and (inside := fence.spans(text, whole=kind[1])) is not None:
        start, end, tag_end = inside
        if end - start <= PREVIEW_CHARS:
            return text                                     # the fence's own words are what made it long
        note = f"{_cut(end - start - PREVIEW_CHARS, len(text))} {_how(ref, start + PREVIEW_CHARS)}"
        return f"{text[:start + PREVIEW_CHARS]}{text[end:tag_end]}\n{note}{text[tag_end:]}"
    keep = min(FAILED_CHARS if failed else PREVIEW_CHARS, max(allowed, PREVIEW_CHARS))
    hidden = len(text) - keep
    if failed:
        head = keep // 2
        return f"{fence.escape(text[:head])}\n{_cut(hidden, len(text), 'characters from the middle')} {_how(ref, head)}\n{fence.escape(text[-(keep - head):])}"
    return f"{fence.escape(text[:keep])}\n{_cut(hidden, len(text))} {_how(ref, keep)}"


_NOTE = re.compile(r"… (\d[\d,]*) (more characters|characters from the middle) are not shown(?: \((\d[\d,]*) in all\))?\. recall_output\(\"[^\"]*\"(?:, offset=\d+)?\) reads it [\d,]+ characters at a time \(offset, limit\)\.")


def was_cut(content: str) -> bool:
    """Did `shown` cut this result: does it end in the note that says how much was left out?"""
    return _NOTE.search(content) is not None


def whole_length(content: str) -> int:
    """How long the result was before `shown` cut it: what a stub says the tool returned. A result that was not cut is its own length. The note says the whole length itself ("N in all"), which
    is exact whatever the cut defused; a note written before it did is read as it was, from the preview's length and what it left out."""
    found = _NOTE.search(content)
    if found is None:
        return len(content)
    if found.group(3):
        return int(found.group(3).replace(",", ""))
    before = 1 if found.start() and content[found.start() - 1] == "\n" else 0
    after = 1 if found.group(2).endswith("middle") and content[found.end():found.end() + 1] == "\n" else 0
    return len(content) - (found.end() - found.start()) - before - after + int(found.group(1).replace(",", ""))


def page_parts(text: str, *, ref: str, offset: int, limit: int | None) -> tuple[str, str]:
    """`(the characters asked for, the line saying which they are and where the next page starts)` of a stored output; the line is "" for an output that fits one page.

    A PAGE IS AN OFFSET INTO THE STORED TEXT, which `tool_outputs` keeps with its secrets redacted (`core.db.tool_input.redacted_tool_output`): the preview's "more characters" counts the text
    the model was handed, so a redaction in the part it saw moves an offset by a few characters."""
    size = len(text)
    take = min(limit if limit and limit > 0 else PAGE_CHARS, PAGE_MAX)
    start = max(offset, 0)
    if start == 0 and size <= take:
        return text, ""
    if start >= size:
        return "", f"[offset {start:,} is past the end: this output is {size:,} characters.]"
    body = text[start:start + take]
    end = start + len(body)
    more = f'recall_output("{ref}", offset={end}) reads the next page.' if end < size else "That is the end."
    return body, f"[chars {start:,}-{end:,} of {size:,}. {more}]"


def page(text: str, *, ref: str, offset: int, limit: int | None) -> str:
    """One page of a stored output, its line after it."""
    body, note = page_parts(text, ref=ref, offset=offset, limit=limit)
    return f"{body}\n{note}" if note and body else (body or note)

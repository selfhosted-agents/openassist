"""Reports: what a long run leaves behind, filed as local documents.

Core writes the report, not the model: the run's answer is the report, stamped and filed by code (a model
asked to `Write` a file would trip the approval pause). Markdown on disk, rendered by `Markdown.tsx`, which
never uses `dangerouslySetInnerHTML`; model-authored HTML is never served verbatim. Reports are not written
into a brain, where a document a day would drown retrieval.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from html import escape
from html.parser import HTMLParser
from datetime import datetime
from pathlib import Path

from core import outcome as outcome_mod
from core.types import new_id, now_ms
from core import datadir
from core.util import rootfd, shape
from core.util import redact

__all__ = ["Report", "reports_dir", "slug_for", "write", "listing", "read", "filed_for",
           "should_report", "file_if_earned", "MIN_REPORT_CHARS",
           "PageRefused", "MAX_PAGE_BYTES", "save_page", "pages", "page", "drop_page", "drop_pages"]

# Below this an answer is a message, not a document. A floor, never a signal: a long answer is not
# thereby a report. A length rather than a classifier, which would be a model call every turn.
MIN_REPORT_CHARS = 1200

_SLUG_SAFE = re.compile(r"[^a-z0-9]+")

#: How much of a report's head is read to find its front matter when a name is taken.
_HEAD_BYTES = 8192


def reports_dir() -> Path:
    """Where reports are filed: the documents volume, which only the console mounts."""
    return datadir.documents_dir("OPENASSIST_REPORTS_DIR", "reports")


@dataclass
class Report:
    slug: str
    title: str
    created_ms: int
    trace_id: str = ""
    ns: str = ""
    model: str = ""
    question: str = ""
    body: str = ""
    bytes: int = 0
    charts: int = 0
    #: What asked for this when not a person (`dump:<id>`), in the front matter so the trail survives without
    #: a database.
    source: str = ""

    def to_dict(self) -> dict:
        out = {k: getattr(self, k) for k in
               ("slug", "title", "created_ms", "trace_id", "ns", "model", "question",
                "bytes", "charts", "source")}
        return out


def slug_for(title: str, created_ms: int) -> str:
    """Date first, then words, so files sort chronologically. The owner's local day, not UTC: a person reads
    this name (the gateway's machine-read audit files stay UTC)."""
    day = datetime.fromtimestamp(created_ms / 1000).strftime("%Y-%m-%d")
    words = _SLUG_SAFE.sub("-", (title or "report").lower()).strip("-")
    return f"{day}-{words[:60].strip('-') or 'report'}"


def _title_from(question: str, output: str) -> str:
    """The report's name: the answer's first heading, else the question, else the day."""
    for line in (output or "").splitlines():
        line = line.strip()
        if line.startswith("#"):
            candidate = line.lstrip("#").strip()
            if candidate:
                return candidate[:120]
        if line:
            break
    clean = " ".join((question or "").split())
    return (clean[:117] + "…") if len(clean) > 120 else (clean or "Report")


def should_report(output: str, *, status: str, interactive: bool,
                  tool_calls: int = 0) -> bool:
    """Whether this answer is worth a document: did the turn do something, or just talk?

    Only a finished, interactive, substantial answer that ran a tool. Time and cost do not discriminate
    (every cloud turn is slow and costly); whether anything ran does. A tool count is arithmetic already on
    the turn, not a classifier.
    """
    return (interactive and status.startswith("ok")
            and tool_calls > 0
            and len((output or "").strip()) >= MIN_REPORT_CHARS)


def file_if_earned(conn, *, trace_id: str, question: str, output: str, status: str,
                   interactive: bool, ns: str = "", model: str = "") -> str:
    """Decide and file in one place; returns the slug, or "" when it is a message. The decision, the count and
    the write stay together. The tool count comes from the `events` ledger, which survives a reattach or
    retry.
    """
    ran = conn.execute(
        f"SELECT COUNT(*) AS n FROM events WHERE trace_id = ? AND kind = 'tool_call' AND {outcome_mod.not_sql(outcome_mod.Outcome.LOADED)}",
        (trace_id,)).fetchone()
    if not should_report(output, status=status, interactive=interactive,
                         tool_calls=int(ran["n"] if ran else 0)):
        return ""
    return write(question=question, output=output, trace_id=trace_id, ns=ns,
                 model=model).slug


def write(*, question: str, output: str, trace_id: str = "", ns: str = "",
          model: str = "", created_ms: int | None = None, source: str = "") -> Report:
    """File one report and return it; overwrites its own slug, never another's. The front matter links the
    report back to the trace that produced it."""
    created = created_ms if created_ms is not None else now_ms()
    title = _title_from(question, output)
    slug = slug_for(title, created)
    directory = reports_dir()
    shape.ensure_folder(directory)

    charts = len(re.findall(r"^```chart\b", output or "", flags=re.M))
    header = {
        "title": title, "created_ms": created, "trace_id": trace_id, "ns": ns,
        "model": model, "question": " ".join((question or "").split())[:500],
        "charts": charts,
    }
    # What asked for this, when not a person: `dump:<id>`, the other half of `todos.report_slug`. Absent, not
    # empty, on an ordinary report.
    if source:
        header["source"] = source
    document = "---\n" + json.dumps(header, indent=2, ensure_ascii=False) + "\n---\n\n" + \
               (output or "").strip() + "\n"

    # The folder is opened once, without following a link; files are read and written relative to it. A
    # same-day same-title report gets a suffix rather than overwriting; the same trace overwrites its own
    # slug.
    with rootfd.opened(directory) as fd:
        if fd is None:
            raise OSError(f"{directory} is not a plain folder")
        first, n = slug, 1
        while True:
            held = _held_by(fd, f"{slug}.md")
            if held is None:
                rootfd.write(fd, (f"{slug}.md",), document.encode("utf-8"))
                break
            if held.get("trace_id") in ("", trace_id):
                rootfd.write(fd, (f"{slug}.md",), document.encode("utf-8"), replace=True)
                break
            n += 1
            slug = f"{first}-{n}"
    return Report(slug=slug, title=title, created_ms=created, trace_id=trace_id, ns=ns,
                  model=model, question=header["question"], body=output or "",
                  bytes=len(document.encode("utf-8")), charts=charts, source=source)


def filed_for(trace_id: str) -> str:
    """The slug of the report already filed for the run `trace_id`, or "" when none is. Read from each report's own front matter, relative to a handle on the folder that follows no link."""
    if not trace_id:
        return ""
    with rootfd.opened(reports_dir()) as fd:
        for name in sorted(rootfd.children(fd) if fd is not None else ()):
            if name.endswith(".md") and (_held_by(fd, name) or {}).get("trace_id") == trace_id:
                return name.removesuffix(".md")
    return ""


def _held_by(fd: int, name: str) -> dict | None:
    """The front matter of the report `name` in the opened folder (`{}` when it has none), or `None` when no such file is there. A link, a pipe or anything but a file
    at the name reads as taken (`{"trace_id": "?"}`, no trace of ours), so it is never written through."""
    try:
        out = rootfd.open_file(fd, (name,), os.O_RDONLY)
    except FileNotFoundError:
        return None
    except OSError:
        return {"trace_id": "?"}
    with os.fdopen(out, "rb") as handle:
        return _front_matter_of(handle.read(_HEAD_BYTES).decode("utf-8", "replace"))


def _front_matter(path: Path) -> dict:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return {}
    return _front_matter_of(text)


def _front_matter_of(text: str) -> dict:
    if not text.startswith("---\n"):
        return {}
    end = text.find("\n---\n", 4)
    if end < 0:
        return {}
    try:
        loaded = json.loads(text[4:end])
        return loaded if isinstance(loaded, dict) else {}
    except ValueError:
        return {}


def _body_of(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return ""
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end >= 0:
            return text[end + 5:].lstrip("\n")
    return text


def _safe_slug(slug: str) -> str:
    """A slug names a file, so it is validated rather than sanitised — silently rewriting
    a caller-supplied path component is how you read a file you did not intend to."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,120}", slug or ""):
        raise ValueError(f"{slug!r} is not a report slug")
    return slug


def listing(limit: int = 100) -> list[Report]:
    directory = reports_dir()
    if not directory.is_dir():
        return []
    out: list[Report] = []
    for path in sorted(directory.glob("*.md"), reverse=True)[:limit]:
        head = _front_matter(path)
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        out.append(Report(
            slug=path.stem, title=str(head.get("title") or path.stem),
            created_ms=int(head.get("created_ms") or 0),
            trace_id=str(head.get("trace_id") or ""), ns=str(head.get("ns") or ""),
            model=str(head.get("model") or ""), question=str(head.get("question") or ""),
            bytes=size, charts=int(head.get("charts") or 0),
            source=str(head.get("source") or "")))
    out.sort(key=lambda r: r.created_ms, reverse=True)
    return out


def read(slug: str) -> Report | None:
    path = reports_dir() / f"{_safe_slug(slug)}.md"
    resolved = path.resolve()
    if not resolved.is_relative_to(reports_dir().resolve()) or not resolved.is_file():
        return None
    head = _front_matter(resolved)
    return Report(
        slug=slug, title=str(head.get("title") or slug),
        created_ms=int(head.get("created_ms") or 0),
        trace_id=str(head.get("trace_id") or ""), ns=str(head.get("ns") or ""),
        model=str(head.get("model") or ""), question=str(head.get("question") or ""),
        body=_body_of(resolved), bytes=resolved.stat().st_size,
        charts=int(head.get("charts") or 0), source=str(head.get("source") or ""))


def since(ms: int) -> list[Report]:
    """Reports written since a moment — what the briefing needs to say "this is ready"."""
    return [r for r in listing(limit=200) if r.created_ms >= ms]


# ------------------------------------------------------------------ pages a chat saved ----
# `save_report`'s HTML at `<reports>/<chat>/<id>.html`, one folder per chat so a delete takes its pages. The
# JSON front matter (`_front_matter_of`) is the record and is never served.

#: The largest page kept, in UTF-8 bytes: under the sentinel's 1 MiB request body
#: (`gateway/internal/server/server.go` maxBodyBytes) with room for JSON escaping.
MAX_PAGE_BYTES = 512 * 1024
#: The most pages one chat keeps, so a loop of calls cannot fill the volume.
MAX_PAGES_PER_CHAT = 50
MAX_TITLE_CHARS = 200
_PAGE_ID = re.compile(r"[0-9a-f]{32}")
_CHAT_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


#: What a page loses before it is kept, under a CSP that blocks it anyway: a script or embed with what it holds, an element that only loads or
#: redirects (`link`, `base`, any `meta`), an event handler, and an address outside the page in an attribute that loads with no click (a link's
#: `href` stays: it opens only on a click). The page is parsed and written back, so the kept text is exactly what the parser saw.
#: `<style>` text is kept raw only with no `<` in it: inside `<svg>`/`<math>` a browser reads it as markup, not CSS.
_DROP_WHOLE = frozenset({"script", "iframe", "frame", "frameset", "object", "embed", "applet", "noembed"})
_VOID = frozenset({"embed", "frame"})   # dropped, but with no end tag to wait for
_DROP_TAG = frozenset({"meta", "link", "base"})
_LOADS = frozenset({"src", "srcset", "href", "xlink:href", "poster", "background", "data", "action", "formaction", "ping", "manifest", "lowsrc", "dynsrc"})
_NAME = re.compile(r"[a-z][a-z0-9:-]*")


class _Inert(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self._hidden = 0     # depth inside a dropped-whole element

    def _tag(self, tag: str, attrs: list[tuple[str, str | None]], close: str) -> None:
        if tag in _DROP_WHOLE:
            self._hidden += close == ">" and tag not in _VOID
            return
        if self._hidden or tag in _DROP_TAG or not _NAME.fullmatch(tag):
            return
        link = tag in ("a", "area")
        kept = []
        for name, value in attrs:
            value = value or ""
            if not _NAME.fullmatch(name) or name.startswith("on"):
                continue
            if name in _LOADS and not (link and name == "href") and not value.strip().lower().startswith(("data:", "#")):
                continue
            kept.append(f' {name}="{escape(value, quote=True)}"')
        self.out.append(f"<{tag}{''.join(kept)}{close}")

    def handle_starttag(self, tag, attrs):
        self._tag(tag, attrs, ">")

    def handle_startendtag(self, tag, attrs):
        self._tag(tag, attrs, "/>")

    def handle_endtag(self, tag):
        if tag in _DROP_WHOLE:
            self._hidden = max(0, self._hidden - (tag not in _VOID))
        elif not self._hidden and tag not in _DROP_TAG and _NAME.fullmatch(tag):
            self.out.append(f"</{tag}>")

    def handle_data(self, data):
        if self._hidden:
            return
        if self.lasttag == "style" and self.cdata_elem:
            self.out.append("" if "<" in data else data)
        else:
            self.out.append(escape(data, quote=False))

    def handle_decl(self, decl):
        if decl.strip().lower() == "doctype html":
            self.out.append("<!doctype html>")


def _inert(html: str) -> str:
    """`html` parsed and written back with only what `_Inert` keeps."""
    parser = _Inert()
    parser.feed(html)
    parser.close()
    return "".join(parser.out)


class PageRefused(ValueError):
    """A page that is not saved, with the sentence the model is told."""


def _page_parts(chat: str, page_id: str = "") -> tuple[str, ...] | None:
    if not _CHAT_ID.fullmatch(chat or "") or (page_id and not _PAGE_ID.fullmatch(page_id)):
        return None
    return (chat, f"{page_id}.html") if page_id else (chat,)


def save_page(*, chat: str, trace_id: str, title: str, html: str) -> dict:
    """Keep one HTML page in `chat`'s folder and answer its record. The page is text the model wrote: it is kept inert (`_inert`), a secret shape in it is
    redacted, and it is never run here. `PageRefused` for a run in no chat, a missing title or body, a NUL, a page over `MAX_PAGE_BYTES` or a chat holding `MAX_PAGES_PER_CHAT`."""
    title = " ".join(str(title or "").split())[:MAX_TITLE_CHARS] if isinstance(title, str) else ""
    if _page_parts(chat) is None:
        raise PageRefused("a report is saved into a chat, and this run is in none")
    if not title or not isinstance(html, str) or not html.strip():
        raise PageRefused("save_report needs a title and the page's HTML")
    if "\0" in html:
        raise PageRefused("that page is not text")
    body = redact.own(_inert(html)).encode("utf-8", "replace")
    if len(body) > MAX_PAGE_BYTES:
        raise PageRefused(f"that page is over {MAX_PAGE_BYTES // 1024} KB; keep it smaller")
    if len(pages(chat)) >= MAX_PAGES_PER_CHAT:
        raise PageRefused(f"this chat already keeps {MAX_PAGES_PER_CHAT} reports")
    record = {"id": new_id(), "title": title, "trace_id": trace_id, "created_ms": now_ms(), "bytes": len(body)}
    head = ("---\n" + json.dumps({k: v for k, v in record.items() if k != "id"}, ensure_ascii=False) + "\n---\n").encode("utf-8")
    directory = reports_dir()
    shape.ensure_folder(directory)
    with rootfd.opened(directory) as fd:
        if fd is None:
            raise OSError(f"{directory} is not a plain folder")
        rootfd.write(fd, _page_parts(chat, record["id"]), head + body)
    return record


def _read_page(fd: int, chat: str, page_id: str) -> tuple[dict, bytes] | None:
    try:
        out = rootfd.open_file(fd, _page_parts(chat, page_id), os.O_RDONLY, make_folders=False)
    except OSError:
        return None
    with os.fdopen(out, "rb") as handle:
        raw = handle.read(MAX_PAGE_BYTES + _HEAD_BYTES)
    end = raw.find(b"\n---\n", 4)
    head = _front_matter_of(raw[:end + 5].decode("utf-8", "replace")) if raw.startswith(b"---\n") and end > 0 else {}
    return {"id": page_id, "title": str(head.get("title") or "Report"), "trace_id": str(head.get("trace_id") or ""),
            "created_ms": int(head.get("created_ms") or 0), "bytes": int(head.get("bytes") or 0)}, (raw[end + 5:] if head else raw)


def pages(chat: str) -> list[dict]:
    """The records of the pages `chat` keeps, oldest first; none for a chat with no folder or a name that is not a chat's."""
    if _page_parts(chat) is None:
        return []
    out = []
    with rootfd.opened(reports_dir()) as fd:
        if fd is None:
            return []
        try:
            here = rootfd.descend(fd, (chat,))
        except OSError:
            return []
        try:
            names = [name.removesuffix(".html") for name in rootfd.children(here) if name.endswith(".html")]
        finally:
            os.close(here)
        for page_id in names:
            if _PAGE_ID.fullmatch(page_id) and (found := _read_page(fd, chat, page_id)) is not None:
                out.append(found[0])
    return sorted(out, key=lambda record: record["created_ms"])


def page(chat: str, page_id: str) -> tuple[dict, bytes] | None:
    """`(record, html)` of one page of `chat`, or `None`: another chat's page, a name that is not a page's and a link all read as missing."""
    if _page_parts(chat, page_id) is None:
        return None
    with rootfd.opened(reports_dir()) as fd:
        return _read_page(fd, chat, page_id) if fd is not None else None


def drop_page(chat: str, page_id: str) -> bool:
    """Delete one page of `chat`; whether one was there."""
    parts = _page_parts(chat, page_id)
    if parts is None:
        return False
    with rootfd.opened(reports_dir()) as fd:
        if fd is None:
            return False
        try:
            here = rootfd.descend(fd, parts[:1])
        except OSError:
            return False
        try:
            os.unlink(parts[1], dir_fd=here)
            return True
        except OSError:
            return False
        finally:
            os.close(here)


def drop_pages(chat: str) -> None:
    """Delete `chat`'s folder of pages, with the chat."""
    if _page_parts(chat) is not None:
        with rootfd.opened(reports_dir()) as fd:
            if fd is not None:
                rootfd.remove(fd, chat)

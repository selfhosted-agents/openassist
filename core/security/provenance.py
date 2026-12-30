"""Where the words in a conversation came from: the receipts the console stores, and the check a turn and the thread draw.

A `role` column proves nothing (the agent's half can write the table), so origin is kept out of band: when the console writes the
owner's words, a steered message or a task's report, it asks the sentinel for a receipt (`POST /provenance/mint`, the console's
bearer) and stores it beside the row (`messages.origin`) and, for the question a run answers, beside the block
(`core.sessions.blocks`). The receipt is the sentinel's MAC over the session, run, place, source and text digest: not liftable,
not surviving an edit, never rendered into a prompt.

The sentinel mints and verifies; the console only stores and shows (the one MAC is `gateway/internal/provenance`). Unsigned
means outside, whatever the database says, and no receipt turns a word into an instruction.

Two readers ask: the thread's draw (`unverified`, `/provenance/verify`) to mark a user row "not verified as yours", and a turn
(`presented`, `/turns/thread`), whose verified owner rows feed the owner-words exemption; unverified rows go to the model as
outside data (`core.agent.loop.threadorigin`).

A sentinel that does not answer did not say yes: with a capability held, only a 200 saying `enforced: false` means nothing to
check; anything else leaves every span unverified. With no capability and no bearer (a host, a test) every function is a no-op.

Rows that predate receipts are vouched for once (`backfill`, source `legacy`); the "once" is the sentinel's own latch, so nothing
the agent can write decides it. A compaction summary gets a `system` receipt only from a run the sentinel never saw tainted
(`vouch_summary`, `/turns/summary`); otherwise a replay reads it as outside text.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from collections import OrderedDict
from collections.abc import Iterable

from core.config import fence
from core.security import capability as capability_mod
from core.security import gateway_client
from core.security import sentinel_wire as wire
from core.security import turn as turn_mod
from core.util.fingerprint import sha256_hex

logger = logging.getLogger(__name__)

__all__ = ["OWNER", "CHILD", "SOURCE_API", "EXCERPT_MAX_BYTES", "EXCERPTS_BUDGET_BYTES", "THREAD_BODY_MAX_BYTES", "excerpt_of", "report_words", "wire_text", "SOURCE_LEGACY", "NO_ORIGIN", "STORED_KEYS", "digest", "enforced", "Refused", "mint", "stamp", "stamp_report", "stamp_reports", "parse", "unverified", "vouched", "presented",
           "span_of", "steer_span", "backfill", "vouch_summary", "vouch_summaries", "vouch_folded", "joined", "DEMOTED", "SYSTEM", "SOURCE_SUMMARY", "SOURCE_MAX_CHARS", "PRESENT_MAX_SPANS", "THREAD_TIMEOUT_S"]

OWNER, CHILD, SYSTEM = "owner", "child", "system"

#: An owner span that came in by the API face: vouched for under the owner's bearer, its words assembled by a client. It verifies and is never the owner's words for the
#: exemption (`gateway/internal/provenance.SourceAPI`).
SOURCE_API = "api"

#: An owner span the console vouched for once, for a row that predates receipts (`backfill`).
SOURCE_LEGACY = "legacy"

#: What a compaction summary calls itself, and the source of the `system` receipt a clean run's summary carries (`vouch_summary`). A summary that says so and has no receipt is outside text.
SOURCE_SUMMARY = "summary"

#: The in-memory mark on a message that nothing vouches for, set by the turn that replays it (`core.agent.loop.threadorigin`) and by a pass that could not vouch for its summary. It is never stored
#: (`core.sessions.blocks.stored_origin` keeps only a receipt's keys) and never read as trust: it only withholds a summary's receipt.
DEMOTED = "demoted"

#: The place a summary's receipt is bound to within its run: a summary is the run's own and has no row in the thread.
SUMMARY_SEQ = 0

#: The place of a span whose stored `seq` is not a whole number. No receipt is ever minted for it (a place is an id from 0 up), so such a span verifies for nothing and raises nowhere.
MALFORMED_SEQ = -1

#: The origin of a span nothing vouches for: no kind and no receipt.
NO_ORIGIN: dict = {"kind": "", "source": "", "receipt": ""}

#: What of an origin is kept on a block and read back: the receipt, what it is a receipt for and the place it is bound to. The receipt makes the place a fact, so a copied place
#: with another's receipt verifies for nothing. No verdict is ever stored (`legacy`, `demoted` were, and an agent could write either), and no reader trusts one.
STORED_KEYS = ("kind", "source", "receipt", "trace", "seq")

#: A task's title is its receipt's source and rides the sentinel's taint row and a card: cut, so a long one names its task and no more.
SOURCE_MAX_CHARS = 80

#: How long a turn waits for the sentinel's word on a thread before it reads the silence as no.
THREAD_TIMEOUT_S = 5.0

#: THE WORDS A SPAN CARRIES FOR A FUTURE PROMPT (`excerpt`, `gateway/internal/policy/future_prints.go`): a user row or a task's report that has no `text` sends the words the model is
#: handed, so the sentinel can keep prints of them for a spawn's brief, a standing task or a memory write that copies five. At most EXCERPT_MAX_BYTES a span (a longer one sends its first and
#: last halves of what the cap leaves once the line between them is counted, so the whole is never over it: the sentinel ignores an excerpt over the cap), EXCERPTS_BUDGET_BYTES a presentation (the newest spans first), and never so many that the body passes THREAD_BODY_MAX_BYTES (the sentinel's own limit): a span
#: that cannot keep its excerpt sends without it, and a body over the limit would be a 413 that reads every owner row as unverified.
EXCERPT_MAX_BYTES = 64 * 1024
EXCERPTS_BUDGET_BYTES = 256 * 1024
THREAD_BODY_MAX_BYTES = 2 << 20


def digest(text: str) -> str:
    """The lowercase hex SHA-256 of `text`, the only form a receipt binds a text by."""
    return sha256_hex(text or "", "surrogatepass")


def enforced() -> bool:
    """Is a sentinel configured in this process, as the turn's capability or the console's standing bearer? Without one nothing here has anything to check."""
    return bool(capability_mod.current() or gateway_client._standing_bearer())


class Refused(Exception):
    """The sentinel read a mint request and refused it (HTTP 400, 413 or 422): that row's answer and no other's, so a caller that walks many rows goes on to the next. Raised only to a
    caller that asks for it (`mint(strict=True)`); a sentinel that did not answer, answered 5xx, held no key or refused the console itself is never this."""


#: What a sentinel that read the request and refused it answers with: the one answer that is about the row asked for, so it is skipped and the walk goes on.
_REFUSED_STATUSES = (400, 413, 422)


def mint(session_id: str, trace_id: str, seq: int, kind: str, source: str, text: str, *, timeout_s: float = 2.0, strict: bool = False) -> dict | None:
    """The origin to store for a span the console is writing, `{kind, source, receipt, trace, seq}`, or None where none could be made: no standing bearer (this is not the
    console), a deployment with no key, or a sentinel that did not answer. None is NO receipt and reads as outside text, which is the strict direction, so a failed mint costs
    a warning on the thread and never a wrong claim. Never raises, unless `strict` asks to be told a refusal of this very request (`Refused`)."""
    bearer = gateway_client._standing_bearer()
    if not bearer or not session_id or not trace_id:
        return None
    status, payload = turn_mod.post_status("/provenance/mint", wire.encode(wire.ProvenanceMintRequest(
        session_id=session_id, trace_id=trace_id, seq=int(seq), kind=kind, source=source, sha256=digest(text))), bearer=bearer, timeout_s=timeout_s)
    if strict and status in _REFUSED_STATUSES:
        raise Refused(str(payload.get("error") or f"HTTP {status}"))
    receipt = payload.get("receipt") if status == 200 else None
    if not isinstance(receipt, str) or not receipt:
        return None
    return {"kind": kind, "source": source, "receipt": receipt, "trace": trace_id, "seq": int(seq)}


def parse(raw: str | None) -> dict | None:
    """The origin a row stores, only as far as it is a receipt's shape: the keys a receipt is made of and nothing else, or None for a row with none."""
    if not raw:
        return None
    try:
        found = json.loads(raw)
    except ValueError:
        return None
    if isinstance(found, dict) and isinstance(found.get("receipt"), str) and found.get("receipt"):
        return {k: found[k] for k in STORED_KEYS if k in found}
    return None


def stamp(conn: sqlite3.Connection, message_id: int, session_id: str, kind: str, source: str, trace_id: str, text: str, *, strict: bool = False) -> dict | None:
    """Mint the receipt for thread row `message_id` and store it on the row. The row is the one the console has just written, so its id is the receipt's place. `strict` is `mint`'s."""
    origin = mint(session_id, trace_id, message_id, kind, source, text, strict=strict)
    if origin is not None:
        with conn:
            conn.execute("UPDATE messages SET origin = ? WHERE id = ?", (json.dumps(origin), message_id))
    return origin


def stamp_report(conn: sqlite3.Connection, message_id: int, session_id: str, trace_id: str, text: str, *, strict: bool = False) -> dict | None:
    """The receipt for a background task's report, which names the task: the sentinel then knows whose own taint comes up with it. The receipt says WHO spoke and never
    that its words are safe; the report is outside text either way."""
    row = conn.execute("SELECT title FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
    title = " ".join(str((row["title"] if row is not None else "") or "").split())[:SOURCE_MAX_CHARS]
    return stamp(conn, message_id, session_id, CHILD, title, trace_id, text, strict=strict)


#: How many reports one start stamps; the rest wait for the next start.
STAMP_REPORTS_BATCH = 256


def stamp_reports(conn: sqlite3.Connection) -> int:
    """Stamp the background task reports that were written with no receipt, at start (a delivery that could not reach the sentinel
    leaves one unstamped, `core.agent.subagents.delivery._vouch_for`). Only a report naming a run of its own conversation is asked about, as a
    `child` receipt bound to the row and its words. Nothing here raises trust: a report is outside text with or without it. Stops at the
    sentinel's first failure; a report it refused (`Refused`) is skipped and logged once per start. Returns how many were stamped."""
    if not gateway_client._standing_bearer():
        return 0
    rows = conn.execute("SELECT m.id, m.session_id, m.trace_id, m.content FROM messages m WHERE m.kind = 'subagent' AND m.role = 'assistant' AND m.origin IS NULL AND m.trace_id IS NOT NULL "
                        "AND EXISTS (SELECT 1 FROM runs r WHERE r.trace_id = m.trace_id AND r.conversation_id = m.session_id) ORDER BY m.id LIMIT ?", (STAMP_REPORTS_BATCH,)).fetchall()
    done, refused = 0, []
    for row in rows:
        try:
            if stamp_report(conn, int(row["id"]), row["session_id"], row["trace_id"], row["content"] or "", strict=True) is None:
                break
        except Refused as exc:
            refused.append((row["id"], exc))
            continue
        done += 1
    if refused:
        # ONE LINE PER START: a refusal that is the console's own mistake (a 400) is the same answer for every row of the batch, and a line each would fill the log at every start.
        first, why = refused[0]
        logger.warning("the sentinel refused a receipt for %d task report rows (the first, row %s: %s) and they stay unstamped; they are asked again at the next start", len(refused), first, why)
    return done


def _place(stored, fallback: int | None) -> int:
    """The place a span sits: what its origin stores, the row's own where it stores none, and `MALFORMED_SEQ` for a stored value that is not a whole number the sentinel can read. A stored
    value is JSON the agent can write, so `"boom"`, an object, a float and a bool are a span nothing vouches for and never an exception in the thread view or a turn."""
    if stored is None:
        return int(fallback or 0)
    if isinstance(stored, int) and not isinstance(stored, bool) and -(2 ** 63) <= stored < 2 ** 63:
        return stored
    return MALFORMED_SEQ


def wire_text(words: str) -> str:
    """`words` as the sentinel's JSON decoder reads them back: a surrogate pair joined, a lone surrogate (which `json.dumps` writes as an escape and Go reads as U+FFFD, three bytes) the
    replacement character. A byte count taken of this is the one the sentinel takes of the excerpt it receives; one taken of the str (`encode(..., "replace")` makes a lone surrogate one
    byte) would let a cut that is under the cap here be over it there, and the sentinel ignores an excerpt over its cap."""
    return words.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


def excerpt_of(words: str) -> str:
    """`words` as an excerpt: whole up to EXCERPT_MAX_BYTES, else the first and the last half of that, on lines of their own so no word of one is run into a word of the other. The bytes are
    counted as the sentinel counts them (`wire_text`)."""
    words = wire_text(words)
    data = words.encode("utf-8")
    if len(data) <= EXCERPT_MAX_BYTES:
        return words
    half = (EXCERPT_MAX_BYTES - 1) // 2          # head, the line between and tail make at most EXCERPT_MAX_BYTES: the sentinel ignores an excerpt over it
    return data[:half].decode("utf-8", "ignore") + "\n" + data[-half:].decode("utf-8", "ignore")


#: THE ENVELOPE THE CONSOLE WRITES AROUND A TASK'S REPORT (`core.agent.subagents.delivery.report_text`, `core.agent.render.reader_data`): the header that names the task by the title the
#: parent gave it, the stop line under a stopped task's header, and a reader's fence line naming the title again. They are the system's words, so a spawn whose brief repeats a
#: helper's title is not "words from a background task's report"; only the body is excerpted. ONLY WHAT THE CONSOLE PLACED IS STRIPPED: at the head of the report (or of
#: the fence `fence.report` puts it in), each line exactly as the console builds it from the task's own title, so a body line shaped like one (a page told the task to write
#: `stuck: ` lines) stays outside words. A stuck line names no title and is kept (`tests/security/test_thread_excerpts.py`).
_FENCE_HEAD = re.compile(r"\A[^\n]*\n" + re.escape(fence.BANNER) + r"\n(?:[^\n]*\n)?<[^\n<>]*\btrust=\"untrusted\">\n")
_HEADER = re.compile(r"Background · (?P<name>[^\n]*) · (?P<status>[a-z_]+)(?:\n\n|\Z)")
_LOST = re.compile(r"Background task '(?P<name>[^\n]*)' was lost when the assistant restarted\.(?:\n\n|\Z)")
_STOP = re.compile(r"(?:Stopped by the user, who pressed Stop before it finished\. No time limit, no join and no step of the assistant's stopped it; \"stopped by you\" in it means the user\."
                   r"|Stopped before it finished, by a stop request(?: \([^\n()]{1,60}\))?; no time limit and no join stopped it\.)(?:\n\n|\Z)")
_STUCK = re.compile(r"stuck: [^\n]*\n\n")
#: The reader label as written now, then before 0.3: reports stored earlier and replayed by `core.sessions.compacthistory` still carry the old one.
_READERS = ("Report of the reader that read a connector for: ", "Report of the reader that read a plugin for: ")
#: What `fence.wrap` writes under a reader report's label: the banner, the datamarking note when on, and the opening of a fence for the reader.
_READER_FENCE = re.compile(rf'{re.escape(fence.BANNER)}\n(?:Each space below[^\n]*\n)?<{fence.STEM}(?:-[0-9a-f]{{16}})? plugin="{re.escape(fence.READER[0])}" ')
#: The status a stop line sits under (`core.runs.cancel.STATUS`), and the ones a stuck line may (`core.agent.subagents.escalate.STUCK_STATUSES`, pinned equal by test).
CANCELLED = "cancelled"
STUCK_STATUSES = ("budget_exceeded", "error")


def _named(name: str, title: str) -> bool:
    """Is `name`, as a report's envelope spells it, the task's own `title`? A receipt's source is the title cut to `SOURCE_MAX_CHARS`, so a cut one names its prefix."""
    title = " ".join(str(title or "").split()) or "a background task"
    return name == title or (len(title) >= SOURCE_MAX_CHARS and name.startswith(title))


def report_words(text: str, title: str) -> str:
    """A task's report without the envelope the console wrote around it (`_HEADER`): the words of the task itself, which is what a copy is placed against."""
    fenced = _FENCE_HEAD.match(text)
    at = fenced.end() if fenced else 0
    head = text[:at]
    if (lost := _LOST.match(text, at)) and _named(lost["name"], title):
        return head + text[lost.end():]
    header = _HEADER.match(text, at)
    if header is None or not _named(header["name"], title):
        return text
    at = header.end()
    if header["status"] == CANCELLED and (stop := _STOP.match(text, at)):
        at = stop.end()
    kept = ""
    if header["status"] in STUCK_STATUSES and (stuck := _STUCK.match(text, at)):
        kept, at = stuck.group(), stuck.end()
    line_end = text.find("\n", at)
    line = text[at:] if line_end < 0 else text[at:line_end]
    reader = next((label for label in _READERS if line.startswith(label)), "")
    if (reader and line_end >= 0 and _READER_FENCE.match(text, line_end + 1)
            and _named(line[len(reader):], " ".join(str(title or "").split())[:120] or "a background task")):
        # ONLY A LABEL THE CONSOLE WROTE: `render.reader_data` puts the banner and a reader fence's opening under it, which `fence.escape` defuses in any
        # task's own words, so a body line spelled like the label (a long title passes `_named` on its prefix) keeps its words.
        at = line_end + 1
    return head + kept + text[at:]


def span_of(role: str, content: str, origin: dict, *, seq: int | None = None, trace: str = "", words: bool = True, live: bool = False, shown: str | None = None) -> dict:
    """One span as the sentinel is shown it: the place (`trace`, `seq`), the origin the console stored and the digest of what is replayed. An owner span carries its words
    too (`words`), so the sentinel can learn them again after a restart (they must hash to the digest); one that came by the API face does not, since a client assembled them.
    The digest is the origin's own where it names one (a task's report is replayed inside a fence, so the words handed over are not the row's), and the digest of `content`
    otherwise. `live` says the span is a message from this run's inbox, whose receipt must be bound to this turn's own trace.

    A user row or a task's report that sends no `text` sends its words as an `excerpt` (`words` again: the console's own question of a row's receipt does not): `shown` where the
    words the model is handed are not `content` (a report's call has none, and its result holds them), else `content`. The excerpt is bound to nothing: the digest still covers the whole."""
    kind = str(origin.get("kind") or "")
    span = {"role": role, "trace": str(origin.get("trace") or trace), "seq": _place(origin.get("seq"), seq),
            "kind": kind, "source": str(origin.get("source") or ""), "receipt": str(origin.get("receipt") or ""),
            "sha256": str(origin.get("sha256") or digest(content))}
    if kind == OWNER and words and span["source"] != SOURCE_API:
        span["text"] = content
    elif words and (role == "user" or kind == CHILD) and (said := _said(kind, content if shown is None else shown, span["source"])).strip():
        span["excerpt"] = excerpt_of(said)
    if live:
        span["live"] = True
    return span


def _said(kind: str, words: str, title: str) -> str:
    return report_words(words, title) if kind == CHILD else words


def steer_span(conn: sqlite3.Connection, steer) -> dict:
    """The span of one message in a run's inbox, as the sentinel is shown it: the words the inbox holds, at the thread row the inbox says they are, with the receipt that row
    holds. The inbox is a table the agent can write, so a row there is the owner's only if (1) the row it names is a steered message of this conversation, (2) its receipt is the
    sentinel's MAC over THESE words, and (3) the receipt is bound to THIS run's trace, which the sentinel compares with the turn's own (`live`): a genuine message of an earlier
    run, copied in, verifies as a message and as nothing here. A row that names no thread row, one that names another's, and one whose words are not the row's carry no receipt
    that fits."""
    row = conn.execute("SELECT origin, kind FROM messages WHERE id = ? AND session_id = ?", (steer.message_id, steer.session_id)).fetchone() if steer.message_id else None
    origin = parse(row["origin"]) if row is not None and row["kind"] == "steer" else None
    return span_of("user", steer.text, origin or NO_ORIGIN, seq=int(steer.message_id or 0), trace=steer.trace_id, live=True)


#: Verdicts by (session, row, receipt, digest of the words): a receipt that verified once verifies again, so a thread opened a hundred times asks once.
_CACHE: "OrderedDict[tuple, bool]" = OrderedDict()
_CACHE_MAX = 4096


def _verdicts(session_id: str, spans: list[dict], bearer: str) -> list[bool] | None:
    """The sentinel's verdict on each of `spans`, or None where it did not say: no 200, a deployment that holds no key (`enforced` is not true), or an answer of the wrong length. Asked with
    no span at all it still says whether a key is held."""
    status, payload = turn_mod.post_status("/provenance/verify", wire.encode(wire.ProvenanceVerifyRequest(session_id=session_id, spans=_typed(spans))),
                                           bearer=bearer, timeout_s=3.0)
    verified = payload.get("verified") or []
    if status != 200 or payload.get("enforced") is not True or (spans and (not isinstance(verified, list) or len(verified) != len(spans))):
        return None
    return [ok is True for ok in verified] if spans else []


def unverified(session_id: str, rows: Iterable[sqlite3.Row | dict]) -> set[int]:
    """The ids of the user rows among `rows` that nothing vouches for, for the thread to say so (the console's API edge asks; the store does not). A user row with no receipt is
    one, whatever its age: nothing about a row is trusted that the sentinel's MAC does not seal. Nothing is marked where the sentinel cannot be asked or says it holds no key: no
    verdict is no warning, because a warning that cries wolf is one nobody reads. Only a user row is asked about, and an assistant row never draws a mark."""
    bearer = gateway_client._standing_bearer()
    users = [r for r in rows if r["role"] == "user"] if bearer else []
    if not users:
        return set()
    out: set[int] = set()
    asking: list[tuple[int, dict, tuple]] = []
    cached: set[int] = set()
    for row in users:
        origin = parse(row["origin"] if "origin" in row.keys() else None)
        row_id = int(row["id"])
        if origin is None:
            out.add(row_id)
            continue
        span = span_of("user", row["content"] or "", origin, seq=row_id, words=False)
        key = (session_id, row_id, span["receipt"], span["sha256"])
        if key in _CACHE:
            _CACHE.move_to_end(key)
            cached.add(row_id)
            if not _CACHE[key]:
                out.add(row_id)
            continue
        asking.append((row_id, span, key))
    if not asking and cached:
        return out                                   # a verdict this process drew is one the sentinel gave under its key
    # Even with nothing to ask, the sentinel is asked: whether it holds a key at all is what says a row with no receipt is outside text and not just a deployment with none.
    verdicts = _verdicts(session_id, [span for _, span, _ in asking], bearer)
    if verdicts is None:
        return set()
    for (row_id, _, key), ok in zip(asking, verdicts):
        _CACHE[key] = ok
        if len(_CACHE) > _CACHE_MAX:
            _CACHE.popitem(last=False)
        if not ok:
            out.add(row_id)
    return out


def vouched(session_id: str, rows: Iterable[sqlite3.Row | dict]) -> set[int] | None:
    """The ids of the user rows among `rows` that the sentinel POSITIVELY vouches for (a receipt it holds a key for, over these words in this place), for a reader that keeps them as the owner's
    own words (the night's extraction, the idle flush): where `unverified` reads no verdict as no warning, here no verdict is no vouching. A row with no receipt is never one. None where the
    sentinel could not be asked (no standing bearer, no 200, a deployment that holds no key, an answer of the wrong length): nothing is vouched for then, and the caller says so."""
    bearer = gateway_client._standing_bearer()
    if not bearer:
        return None
    out: set[int] = set()
    asking: list[tuple[int, dict, tuple]] = []
    for row in rows:
        origin = parse(row["origin"] if "origin" in row.keys() else None)
        if row["role"] != "user" or origin is None:
            continue
        row_id = int(row["id"])
        span = span_of("user", row["content"] or "", origin, seq=row_id, words=False)
        key = (session_id, row_id, span["receipt"], span["sha256"])
        if key in _CACHE:
            _CACHE.move_to_end(key)
            if _CACHE[key]:
                out.add(row_id)
            continue
        asking.append((row_id, span, key))
    if not asking:
        return out
    verdicts = _verdicts(session_id, [span for _, span, _ in asking], bearer)
    if verdicts is None:
        return None
    for (row_id, _, key), ok in zip(asking, verdicts):
        _CACHE[key] = ok
        if len(_CACHE) > _CACHE_MAX:
            _CACHE.popitem(last=False)
        if ok:
            out.add(row_id)
    return out


#: What one presentation carries (`policy.MaxThreadSpans`); a longer thread is presented in turns, oldest first, so none is left out.
PRESENT_MAX_SPANS = 512


def _typed(spans: list[dict]) -> list[wire.ThreadSpan]:
    """`spans` as the wire's `ThreadSpan`: the keys `span_of` writes are its fields, so a key it does not name fails here and is never sent."""
    return [wire.ThreadSpan(**span) for span in spans]


def _thread(spans: list[dict]) -> dict:
    """The `/turns/thread` body for `spans`; its size is what `_fitted` measured of `{"spans": spans}`."""
    return wire.encode(wire.TurnThreadRequest(spans=_typed(spans)))


def _without_excerpt(span: dict) -> dict:
    return {k: v for k, v in span.items() if k != "excerpt"}


def _within_excerpt_budget(spans: list[dict]) -> list[dict]:
    """`spans` with the excerpts of the newest that fit EXCERPTS_BUDGET_BYTES kept, and the older ones sent without: a span is never left out of a presentation, so a verdict never depends on one."""
    left, out = EXCERPTS_BUDGET_BYTES, list(spans)
    for i in range(len(out) - 1, -1, -1):
        if "excerpt" not in out[i]:
            continue
        size = len(wire_text(out[i]["excerpt"]).encode("utf-8"))
        if size > left:
            out[i] = _without_excerpt(out[i])
        else:
            left -= size
    return out


def _fitted(chunk: list[dict]) -> list[dict]:
    """`chunk` with its oldest excerpts dropped, one by one, until the body the sentinel will read is under its limit. A body that is still over it with none left is today's, not this field's."""
    chunk = list(chunk)
    size = len(json.dumps({"spans": chunk}))
    for i, span in enumerate(chunk):
        if size <= THREAD_BODY_MAX_BYTES:
            break
        if "excerpt" in span:
            size -= len(json.dumps(span["excerpt"])) + len(', "excerpt": ')
            chunk[i] = _without_excerpt(span)
    return chunk


def presented(spans: list[dict]) -> list[bool] | None:
    """Present the spans a turn is about to replay under its own capability and say which verified, in order. None means there is NOTHING TO CHECK: no capability (a process with
    no sentinel) or a 200 that says the deployment holds no key. EVERYTHING ELSE IS A NO: a timeout, a refused connection, a 401 or 403 (whose body also says `enforced: false`),
    a 5xx, a body that is not an answer and an answer of the wrong length are every span of that presentation unverified, because a turn that holds a capability has a sentinel,
    and one that does not answer has not said yes."""
    answer = presented_reads(spans)
    return None if answer is None else answer[0]


def presented_reads(spans: list[dict]) -> tuple[list[bool], bool | None] | None:
    """`presented`, and whether the sentinel raised the turn's label for what it was shown (`outside` on its answer): a user row or a report nothing vouches for, or the report of a task
    that read anything. True for any chunk it did not answer, which reads every span unverified; None where an answer did not say (a sentinel older than the field), for the caller to judge."""
    bearer = capability_mod.current()
    if not bearer or not spans:
        return None
    verdicts: list[bool] = []
    raised: bool | None = False
    spans = _within_excerpt_budget(spans)
    for start in range(0, len(spans), PRESENT_MAX_SPANS):
        chunk = _fitted(spans[start:start + PRESENT_MAX_SPANS])
        status, payload = turn_mod.post_status("/turns/thread", _thread(chunk), bearer=bearer, timeout_s=THREAD_TIMEOUT_S)
        if status == 400 and any("excerpt" in span for span in chunk):
            # A sentinel older than the field decodes strictly and refuses a body that names it: an excerpt never costs a verdict, so the same spans go again without them.
            chunk = [_without_excerpt(span) for span in chunk]
            status, payload = turn_mod.post_status("/turns/thread", _thread(chunk), bearer=bearer, timeout_s=THREAD_TIMEOUT_S)
        if status == 200 and payload.get("enforced") is False:
            return None
        verified = payload.get("verified")
        if status == 200 and payload.get("enforced") is True and isinstance(verified, list) and len(verified) == len(chunk):
            verdicts.extend(v is True for v in verified)
            said = payload.get("outside")
            raised = True if raised or said is True else (None if raised is None or not isinstance(said, bool) else False)
            continue
        logger.warning("the sentinel did not vouch for a thread (%s %s); every row of it is read as outside text", status or "no answer", str(payload.get("error") or "")[:120])
        verdicts.extend([False] * len(chunk))
        raised = True
    return verdicts, raised


#: How many old rows one backfill call asks about (`maxBackfillRows` in the gateway).
BACKFILL_BATCH = 512


def backfill(conn: sqlite3.Connection) -> int:
    """Ask the sentinel to vouch for the user rows that predate receipts, and store what it gives. Asked at every start; whether the
    one-time vouching is still open is the sentinel's own latch (shut by the last batch, or the first turn begun), so nothing the agent
    can write changes it. Each owner row with no receipt gets a `legacy` one; when the sentinel cannot be asked, holds no key or says no,
    those rows stay outside text. Returns how many rows were vouched for."""
    bearer = gateway_client._standing_bearer()
    if not bearer:
        return 0
    done, after = 0, 0
    while True:
        rows = conn.execute("SELECT id, session_id, content FROM messages WHERE role = 'user' AND origin IS NULL AND id > ? ORDER BY id LIMIT ?", (after, BACKFILL_BATCH + 1)).fetchall()
        chunk, last = rows[:BACKFILL_BATCH], len(rows) <= BACKFILL_BATCH
        status, payload = turn_mod.post_status("/provenance/backfill", wire.encode(wire.ProvenanceBackfillRequest(
            rows=[wire.BackfillRow(session_id=r["session_id"], seq=int(r["id"]), sha256=digest(r["content"] or "")) for r in chunk], done=last)),
                                bearer=bearer, timeout_s=30.0)
        if status == 409 and payload.get("closed"):
            return done                                                  # the ordinary answer at every start after the first
        receipts = payload.get("receipts") or []
        if status != 200 or not payload.get("enforced") or not isinstance(receipts, list) or len(receipts) != len(chunk):
            if status != 200 or payload.get("enforced"):
                logger.warning("the rows that predate receipts were not vouched for (%s): they read as outside text", status or "no answer")
            return done
        with conn:
            for row, receipt in zip(chunk, receipts):
                if isinstance(receipt, str) and receipt:
                    conn.execute("UPDATE messages SET origin = ? WHERE id = ? AND origin IS NULL", (json.dumps(
                        {"kind": OWNER, "source": SOURCE_LEGACY, "receipt": receipt, "trace": "legacy", "seq": int(row["id"])}), int(row["id"])))
                    done += 1
        if last:
            return done
        after = int(chunk[-1]["id"])


def vouch_summary(trace_id: str, text: str) -> dict | None:
    """The origin of a compaction summary a run has just written: the sentinel's `system` receipt over its words, `{kind, source, receipt, trace, seq}`, asked for under the run's own
    capability. The sentinel gives one only when it saw the run begin and its own ledger has never had anything recorded against the run (never tainted, not merely nothing live now), so a summary of a
    clean conversation replays untainted and one of a run that read a page does not. None where there is nothing to give: no capability (no sentinel), no key, a run that is not clean, a sentinel that did not answer. None is no receipt and reads as outside text.
    Never raises."""
    bearer = capability_mod.current()
    if not bearer or not trace_id:
        return None
    status, payload = turn_mod.post_status("/turns/summary", wire.encode(wire.TurnSummaryRequest(seq=SUMMARY_SEQ, sha256=digest(text))), bearer=bearer,
                                           timeout_s=THREAD_TIMEOUT_S)
    receipt = payload.get("receipt") if status == 200 else None
    if not isinstance(receipt, str) or not receipt:
        return None
    return {"kind": SYSTEM, "source": SOURCE_SUMMARY, "receipt": receipt, "trace": trace_id, "seq": SUMMARY_SEQ}


def joined(reports: Iterable[tuple[str, str, str]]) -> bool | None:
    """Tell the sentinel what an in-run `join` is about to hand the model: each ended task's report, `(the task's run id,
    its title, its words)`,
    presented under the turn's capability with no receipt. The sentinel raises the turn's label (and the chat's posture) and
    keeps the words'
    prints for a spawn's brief, a standing task or a memory write; the task's own reads are not brought up with it.

    True when the sentinel took every one; None where there is nothing to tell (no capability, no reports, no key); False
    for any other answer,
    which the caller reads as unknown to the sentinel: the reports are not shown. Never raises."""
    bearer = capability_mod.current()
    spans = [{"role": "assistant", "trace": trace, "seq": 0, "kind": CHILD, "source": " ".join(str(title or "").split())[:SOURCE_MAX_CHARS], "receipt": "", "sha256": digest(words),
              **({"excerpt": excerpt_of(body)} if (body := report_words(words, title)).strip() else {})} for trace, title, words in reports if words.strip()]
    if not bearer or not spans:
        return None
    spans = _within_excerpt_budget(spans)
    for start in range(0, len(spans), PRESENT_MAX_SPANS):
        chunk = _fitted(spans[start:start + PRESENT_MAX_SPANS])
        status, payload = turn_mod.post_status("/turns/thread", _thread(chunk), bearer=bearer, timeout_s=THREAD_TIMEOUT_S)
        if status == 400 and any("excerpt" in span for span in chunk):
            status, payload = turn_mod.post_status("/turns/thread", _thread([_without_excerpt(span) for span in chunk]), bearer=bearer, timeout_s=THREAD_TIMEOUT_S)
        verified = payload.get("verified")
        if status == 200 and payload.get("enforced") is False:
            return None
        if not (status == 200 and payload.get("enforced") is True and isinstance(verified, list) and len(verified) == len(chunk)):
            logger.warning("the sentinel was not told of a join's reports (%s %s): they are not shown", status or "no answer", str(payload.get("error") or "")[:120])
            return False
    return True


#: The most spans a manual summary's range may present (`policy.MaxFoldedSpans`); a conversation that folds more is not asked about, and its summary replays as outside text.
FOLDED_MAX_SPANS = 4096

#: A range of many rows is a body of some hundred kilobytes and the sentinel checks each receipt.
FOLDED_TIMEOUT_S = 15.0


def vouch_folded(session_id: str, trace_id: str, text: str, spans: list[dict]) -> dict | None:
    """The origin of the summary a manual `/compact` has just written, `{kind, source, receipt, trace, seq}`, or None where
    the sentinel will
    not sign. No run wrote it, so the console presents the folded `spans` (`core.agent.loop.threadorigin.folded_spans`) under the
    standing bearer; the
    sentinel signs only when every claimed origin verifies, no task report is folded and nothing outside was read since the last clean start
    (`/provenance/summary`). Only digests are sent. None reads as outside text. Never raises."""
    bearer = gateway_client._standing_bearer()
    if not bearer or not session_id or not trace_id or len(spans) > FOLDED_MAX_SPANS:
        return None
    body = wire.encode(wire.ProvenanceSummaryRequest(session_id=session_id, trace_id=trace_id, sha256=digest(text), spans=_typed(
        [{k: v for k, v in span.items() if k not in ("text", "excerpt", "live")} for span in spans])))
    status, payload = turn_mod.post_status("/provenance/summary", body, bearer=bearer, timeout_s=FOLDED_TIMEOUT_S)
    receipt = payload.get("receipt") if status == 200 else None
    if not isinstance(receipt, str) or not receipt:
        if status == 200 and payload.get("enforced") is True:
            logger.info("the sentinel did not sign a manual compaction's summary, which replays as outside text: %s", str(payload.get("why") or "no reason given")[:200])
        elif status not in (0, 200):
            logger.warning("the sentinel refused to be asked about a manual compaction's summary (%s): it replays as outside text", status)
        return None
    return {"kind": SYSTEM, "source": SOURCE_SUMMARY, "receipt": receipt, "trace": trace_id, "seq": SUMMARY_SEQ}


def vouch_summaries(before: list[dict], after: list[dict], trace_id: str) -> list[dict]:
    """`after` (the messages a compaction pass produced from `before`) with each summary that carries no receipt given the sentinel's, where the sentinel gives one (`vouch_summary`).

    A run that has had outside text in context (`DEMOTED`, possibly because the sentinel did not answer and no taint was
    recorded) vouches for
    no summary, and the unvouched summary is marked so later passes cannot vouch for it either. The mark only withholds;
    nothing reads it as trust."""
    withheld = any(isinstance(m.get("origin"), dict) and m["origin"].get(DEMOTED) for m in before)
    out = []
    for message in after:
        origin = message.get("origin") if isinstance(message.get("origin"), dict) else None
        if origin is not None and origin.get("source") == SOURCE_SUMMARY and not origin.get("receipt") and message.get("role") == "user":
            vouched = None if withheld else vouch_summary(trace_id, str(message.get("content") or ""))
            message = {**message, "origin": {**vouched, "role": "user"} if vouched is not None else {**origin, DEMOTED: True}}
        out.append(message)
    return out

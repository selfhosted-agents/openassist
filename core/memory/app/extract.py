"""Extraction: turning a day's conversation into claims without being asked.

Nightly, for yesterday, this proposes the facts said as new lines in that day's note; curation then
takes them to `MEMORY.md` through its usual checks. This never writes `MEMORY.md`.

It applies curation's checks (secret shape, grounding, echo, forget, cap), with grounding per message so
a model cannot borrow a quote from another one; it also drops claims about the box
(`dropped-trivia`) and quotes that were only asked or are a one-off task (`dropped-question`).

The transcript is untrusted and these checks are not a wall: it is framed as data, the output is only
proposals, and an assistant message restating a page was "said". What stands against injection is the
closed schema, the audited revertible write, the local model, and the owner reading the decisions.

Sessions with `overhead = 1` (smoke and probe buckets) are skipped; everything else is read, since
`attribution == 'owner'` is reached only by a manual claim. A failed call, unusable JSON or an exception
mid-write sets `failed`; decisions already made stand.
"""

from __future__ import annotations

import logging
import functools
import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field

from core.memory import ports
from core.memory.domain import caps as caps_mod
from core.memory.adapters import clock
from core.memory.app import curate as curate_mod
from core.memory.adapters import folder
from core.memory.domain import lineage as lineage_mod
from core.memory.app import proposal, spacescope
from core.memory.domain import claimtext, oneoff, ownerfacts, secondperson
from core.memory.adapters import safe_write as sw
from core.security import provenance as provenance_mod
from core.sessions import store as sessions_mod

__all__ = ["Extracted", "extract", "transcript", "vouched", "cut_listing", "ASSISTANT_WORDS", "MAX_EXTRACTED", "MAX_TRANSCRIPT_CHARS",
           "NO_MODEL", "UNUSABLE"]

log = logging.getLogger(__name__)

#: A day yielding more is one to read by hand; the rest get `dropped-beyond-cap`. `caps.caps()["facts_per_day"]` overrides.
MAX_EXTRACTED = 12

#: The transcript handed to the model is capped here, earliest messages kept; `caps.caps()["extract_chars"]` overrides.
MAX_TRANSCRIPT_CHARS = 24_000

#: What a run says when there is no local model to extract with (mirrors `curate.NO_MODEL`).
NO_MODEL = "nothing extracted: no local model"
#: What a run says when the local model answered with something that is not the JSON asked for.
UNUSABLE = proposal.UNUSABLE["extract"]

#: What a source says after the conversation when the assistant's message made the claim in a chat that read no outside text, so no web page is blamed
#: for words the model composed (`frontend/src/kernel/ui/claims/words.ts` draws it). The label stays `tainted-derived`: only a message the owner typed in
#: such a chat is `[own]`.
ASSISTANT_WORDS = "assistant's reply"

_WS = re.compile(r"\s+")


@dataclass
class Extracted:
    """What one extraction pass did — mirrors `curate.Curated`'s shape."""

    day: str
    extracted: list[str] = field(default_factory=list)
    ungrounded: int = 0
    echoes: int = 0
    #: Claims whose quote was only ever asked, never said (`claimtext.asked`, `dropped-question`).
    asked: int = 0
    #: Claims kept out because the owner struck them on or after the day (`dropped-struck`).
    forgotten: int = 0
    #: Appends a concurrent edit refused past every attempt (`dropped-diverged`).
    diverged: int = 0
    #: Refusals an append met before it landed, summed over the run.
    retried: int = 0
    #: Claims proposed past `MAX_EXTRACTED`, each a `dropped-beyond-cap` decision.
    capped: int = 0
    why: str = ""
    #: Why the pass failed, in words; decisions made before it stand.
    failed: str = ""
    #: One `{"claim", "decision", "audit_id"}` per candidate, shaped like `curate.Curated.decisions`.
    decisions: list[dict] = field(default_factory=list)

    def summary(self) -> str:
        if self.why:
            return self.why
        parts = [f"extracted {len(self.extracted)} claim(s) from conversation into "
                 f"{folder.daily_path(self.day)}"]
        if self.ungrounded or self.echoes:
            parts.append(f"dropped {self.ungrounded} ungrounded and {self.echoes} already "
                         f"known")
        if self.asked:
            parts.append(f"kept out {self.asked} only asked, never said")
        if self.forgotten:
            parts.append(f"kept out {self.forgotten} you had struck")
        if self.capped:
            parts.append(f"{self.capped} more claim(s) not extracted, over the cap")
        if self.diverged:
            parts.append(f"{self.diverged} write(s) refused: the note kept changing under "
                         f"them")
        if self.retried:
            parts.append(f"retried {self.retried} write(s) a concurrent edit had refused")
        if self.failed:
            parts.append(f"stopped early: {self.failed}")
        return " · ".join(parts)


def vouched(rows: list[dict]) -> list[dict]:
    """`rows`, with a steered message kept only where the sentinel positively vouches for it (`provenance.vouched`).

    A receipt is a claim until checked, and an unvouched agent row would otherwise read as the owner's."""
    steered = [r for r in rows if r["kind"] == "steer"]
    kept: set[int] = set()
    for session_id in {r["session_id"] for r in steered}:
        found = provenance_mod.vouched(session_id, [r for r in steered if r["session_id"] == session_id])
        if found is None:
            log.warning("the sentinel could not be asked about the messages the owner steered into a run of conversation %s: they are left out of memory this pass", session_id[:8])
        kept |= found or set()
    # `receipt` is the sentinel's receipt; `prefs` reads it, extraction does not.
    return [{**{k: v for k, v in r.items() if k not in ("kind", "origin")}, "receipt": r["origin"] is not None}
            for r in rows if r["kind"] != "steer" or r["id"] in kept]


def _day_messages(conn: sqlite3.Connection, start_ms: int, end_ms: int) -> list[dict]:
    """The day's own words, oldest first — see the module docstring for the session filter, and `sessions_mod.OWN_WORDS` for which rows are words."""
    rows = conn.execute(
        "SELECT m.id, m.session_id, m.role, m.content, m.created_ms, m.kind, m.origin "
        "FROM messages m JOIN sessions s ON s.id = m.session_id "
        "WHERE m.created_ms >= ? AND m.created_ms < ? "
        "AND m.role IN ('user', 'assistant') AND m.content != '' "
        f"AND {sessions_mod.OWN_WORDS} AND COALESCE(s.overhead, 0) = 0 "
        "ORDER BY m.created_ms ASC",
        (start_ms, end_ms)).fetchall()
    return vouched([dict(r) for r in rows])


def _session_messages(conn: sqlite3.Connection, session_id: str, since_ms: int) -> list[dict]:
    """One conversation's words newer than `since_ms`, oldest first, filtered as `_day_messages` filters."""
    rows = conn.execute(
        "SELECT m.id, m.session_id, m.role, m.content, m.created_ms, m.kind, m.origin "
        "FROM messages m JOIN sessions s ON s.id = m.session_id "
        "WHERE m.session_id = ? AND m.created_ms > ? "
        "AND m.role IN ('user', 'assistant') AND m.content != '' "
        f"AND {sessions_mod.OWN_WORDS} AND COALESCE(s.overhead, 0) = 0 "
        "ORDER BY m.created_ms ASC, m.id ASC",
        (session_id, since_ms)).fetchall()
    return vouched([dict(r) for r in rows])


def transcript(conn: sqlite3.Connection, *, day: str, session_id: str = "",
               since_ms: int = 0) -> list[dict]:
    """The words a pass reads (one conversation after `since_ms`, else `day`'s), oldest first."""
    if session_id:
        return _session_messages(conn, session_id, since_ms)
    return _day_messages(conn, *clock.day_window(day))


def _short(session_id: str) -> str:
    return (session_id or "")[:8] or "unknown"


def extract(conn: sqlite3.Connection, *, day: str, trace_id: str,
            asker: ports.Asker | None = None, session_id: str = "", since_ms: int = 0,
            tainted: bool | Callable[[str], bool] = False) -> Extracted:
    """Extract a day's passing facts into that day's note.

    `asker` None is `NO_MODEL`. `session_id` reads one conversation after `since_ms` instead (the flush);
    `tainted` means its runs read outside content, so nothing it yields is `[own]`: a bool for that one
    conversation, or, for a whole day, a function of a conversation's id (asked once for each)."""
    report = Extracted(day=day)
    messages = transcript(conn, day=day, session_id=session_id, since_ms=since_ms)
    if not messages:
        report.why = f"nothing said on {day} to extract from"
        return report

    if asker is None:
        report.why = NO_MODEL
        return report

    system, refused = curate_mod.recipe("extract")
    if refused:
        report.why = refused
        return report

    plan, failure = asker.ask("extract", system.replace("{max_claims}", str(caps_mod.caps()["facts_per_day"])),
                              _listing(messages))
    claims_list = curate_mod.usable_list(plan.get("claims")) if plan is not None else None
    if failure or claims_list is None:
        # A string iterated is characters: the JSON shape was not usable at all.
        report.why = report.failed = failure or UNUSABLE
        return report

    by_message = {f"M{i}": m for i, m in enumerate(messages, start=1)}
    turns = _owner_turns(by_message)
    in_day = folder.claims(folder.daily_path(day))
    # The places a fact the owner asked to have remembered is saved: the day's note, MEMORY.md, a person's file.
    people = [e["path"] for e in folder.tree() if e["path"].startswith(f"{folder.PEOPLE_DIR}/")]
    lasting = [c for path in (folder.MEMORY_FILE, *people) for c in folder.claims(path)]
    standing = [c.text for c in (*in_day, *lasting) if not c.struck]
    # A pass-start snapshot: an owner strike landing mid-pass never stops a write in flight.
    forgotten = [c.text for c in (*in_day, *lasting)
                 if c.struck and (c.struck_on or "") >= day]

    facts_per_day = caps_mod.caps()["facts_per_day"]
    read_outside = functools.cache(tainted) if callable(tainted) else (lambda _session: tainted)
    try:
        for item in claims_list[:facts_per_day]:
            _decide(conn, item, day=day, trace_id=trace_id, by_message=by_message,
                    standing=standing, forgotten=forgotten, report=report, read_outside=read_outside, turns=turns)
        for item in claims_list[facts_per_day:]:
            item = item if isinstance(item, dict) else {}
            claim = _WS.sub(" ", str(item.get("claim") or "")).strip()
            report.decisions.append({"claim": claim, "decision": "dropped-beyond-cap",
                                     "audit_id": ""})
            report.capped += 1
    except Exception as exc:                                              # noqa: BLE001
        # A write that raised for another reason fails the pass; earlier decisions stand.
        report.failed = f"{type(exc).__name__}: {(str(exc).splitlines() or [''])[0][:200]}"
    return report


def _decide(conn, item, *, day: str, trace_id: str, by_message: dict, standing: list[str],
            forgotten: list[str], report: Extracted, read_outside: Callable[[str], bool] = lambda _session: False,
            turns: dict[str, tuple[str, int]] | None = None) -> None:
    """One proposed claim through the checks, written when it passes; appends one decision to `report`."""
    item = item if isinstance(item, dict) else {}
    origin = by_message.get(str(item.get("message") or ""))
    quotes = _quotes(item, by_message, turns or {})
    # A claim is told to the owner whose page it lands on: "You are allergic to penicillin". The prompt asks for it, and a model that wrote "The owner is ..." is read here (`secondperson.second_person`).
    claim = secondperson.second_person(_WS.sub(" ", str(item.get("claim") or "")).strip())
    if curate_mod.is_sensitive(claim):
        report.decisions.append({"claim": curate_mod.SENSITIVE_PLACEHOLDER,
                                 "decision": "dropped-sensitive", "audit_id": ""})
        return
    if ownerfacts.is_runtime_trivia(claim) or ownerfacts.is_permission_claim(claim):
        # ABOUT THE BOX, NOT THE OWNER: a pinned line of it is read as something the owner said, and a line on what a tool may do as the policy.
        report.decisions.append({"claim": claim, "decision": "dropped-trivia", "audit_id": ""})
        return
    quote = " ".join(said for said, _ in quotes or ())
    if origin is None or not claim or quotes is None or not curate_mod.faithful(claim, quote) or not _one_thing(claim, quotes) \
            or not all(curate_mod.grounded(said, str(where.get("content") or "")) for said, where in quotes):
        report.ungrounded += 1
        report.decisions.append({"claim": claim, "decision": "dropped-ungrounded",
                                 "audit_id": ""})
        return
    if any(claimtext.asked(said, str(where.get("content") or "")) or oneoff.requested(said, str(where.get("content") or "")) for said, where in quotes):
        # A question's presupposition is not a fact, whoever asked it, nor is a one-off task ("create a file ...").
        report.asked += 1
        report.decisions.append({"claim": claim, "decision": "dropped-question", "audit_id": ""})
        return
    # An echo either way: the claim is already in a standing line, or a standing line is in the
    # proposal's own quote (a third-person rewrite would miss the first test).
    if any(curate_mod.containment(claim, said) >= curate_mod.ECHO_AT
           or curate_mod.containment(said, quote) >= curate_mod.ECHO_AT
           for said in standing):
        report.echoes += 1
        report.decisions.append({"claim": claim, "decision": "echo", "audit_id": ""})
        return
    if any(curate_mod.content_share(claim, gone) >= curate_mod.ECHO_AT for gone in forgotten):
        report.forgotten += 1
        report.decisions.append({"claim": claim, "decision": "dropped-struck", "audit_id": ""})
        return
    session = str(origin.get("session_id") or "")
    # Only the owner's own message is the owner's word; an assistant's may paraphrase a page. Where the chat read none, the source says whose words it is: no page is blamed.
    outside = read_outside(session)
    owners_word = all(where.get("role") == "user" for _, where in quotes) and not outside
    said_by = "" if owners_word or outside else f", {ASSISTANT_WORDS}"
    source = spacescope.tagged(conn, f"extracted from conversation {_short(session)}{said_by}", session=session)
    try:
        written = folder.append_claim(
            conn, day, claim, source, actor="curation", trace_id=trace_id,
            lineage=lineage_mod.OWN if owners_word else lineage_mod.DERIVED)
    except sw.Diverged:
        report.diverged += 1
        report.decisions.append({"claim": claim, "decision": "dropped-diverged",
                                 "audit_id": ""})
        return
    report.retried += written.retries
    standing.append(claim)
    report.extracted.append(claim)
    report.decisions.append({"claim": claim, "decision": "extracted",
                             "audit_id": written.audit_id})


def _owner_turns(by_message: dict[str, dict]) -> dict[str, tuple[str, int]]:
    """Each owner message's `(conversation, place among that conversation's owner messages)`: what says two of them are consecutive."""
    seen: dict[str, int] = {}
    turns = {}
    for label, message in by_message.items():
        if message.get("role") == "user":
            session = str(message.get("session_id") or "")
            turns[label] = (session, seen.get(session, 0))
            seen[session] = seen.get(session, 0) + 1
    return turns


def _quotes(item: dict, by_message: dict, turns: dict[str, tuple[str, int]]) -> list[tuple[str, dict]] | None:
    """`(quote, its message)` for each quote the claim leans on, or `None` when the set is not allowed.

    One quote is the rule. A fact told over more owner messages may add `also` (at most two more), ONLY IF every quote is from a message the
    owner typed in the same conversation and no other message of theirs sits between them: the 60% test then runs on the quotes together
    (`faithful`), as strict as for one. An assistant's message is never one of several, and tool and imported text is not in `by_message`."""
    label = str(item.get("message") or "")
    first = by_message.get(label)
    if first is None:
        return None
    chosen = [(str(item.get("quote") or ""), first)]
    labels = [label]
    for one in item.get("also") or ():
        more = str(one.get("message") or "") if isinstance(one, dict) else ""
        if by_message.get(more) is None:
            return None
        chosen.append((str(one.get("quote") or ""), by_message[more]))
        labels.append(more)
    if len(chosen) == 1:
        return chosen
    places = [turns.get(one) for one in labels]
    if None in places or len({session for session, _ in places}) != 1:
        return None
    at = sorted({place for _, place in places})
    return chosen if at == list(range(at[0], at[-1] + 1)) else None


#: A reply that only adds when, where or how long to what was just said ("In March.", "On Fridays at 9", "Until June"): a few words, opening on such a word, with no
#: subject or verb of its own to say a fact by itself.
_ADDS_WHEN = re.compile(r"(?:in|on|at|by|from|until|till|after|before|around|about|next|this|every|each|starting|beginning|during|within|for)\b", re.IGNORECASE)
_HAS_A_SUBJECT = frozenset("i i'm i've i'd i'll my we we're our you your he she they it is are was were am do does did don't doesn't not no".split())
#: The noun a quote opens on when it is about a person's own thing: "My sister ...", "Our landlord ...".
_OWN_THING = re.compile(r"\s*(?:my|our)\s+(\w+)", re.IGNORECASE)


def _adds_when(quote: str) -> bool:
    words = quote.strip(" .!,;").lower().split()
    return 0 < len(words) <= 5 and bool(_ADDS_WHEN.match(words[0])) and not _HAS_A_SUBJECT.intersection(words)


def _one_thing(claim: str, quotes: list[tuple[str, dict]]) -> bool:
    """Do the quotes of a claim that leans on several say one thing? Each is about the one before it (`claimtext.related`), or only says when or where ("In March.") to
    what it follows; each gives the claim a word no other quote gives; none takes a word of the claim back ("not Oslo"); and one about someone's own thing ("My boss lives
    in Paris") has that thing in the claim, not a sister's fact moved onto a boss: the 60% test counts words in the quotes put together, and two messages can add up to a
    claim neither says."""
    said = [quote for quote, _ in quotes]
    if len(said) < 2:
        return True
    gives = [claimtext.carried(claim, quote) for quote in said]
    about = [m.group(1) for quote in said if (m := _OWN_THING.match(quote))]
    return (all(_adds_when(b) or claimtext.related(a, b) for a, b in zip(said, said[1:], strict=False))
            and all(give - set().union(*(other for j, other in enumerate(gives) if j != i)) for i, give in enumerate(gives))
            and all(claimtext.carried(thing, claim) for thing in about)
            and not any(claimtext.negates(quote, claim) for quote in said))


def _listing(messages: list[dict]) -> str:
    """The numbered transcript the model is handed, cut at `extract_chars`."""
    return cut_listing("\n".join(f"M{i}: {m['content']}" for i, m in enumerate(messages, start=1)))


def cut_listing(listing: str) -> str:
    """A numbered transcript cut at `extract_chars`, earliest messages kept."""
    extract_chars = caps_mod.caps()["extract_chars"]
    if len(listing) > extract_chars:
        listing = listing[:extract_chars] + "\n[...truncated...]"
    return listing

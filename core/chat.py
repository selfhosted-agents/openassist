"""One turn, one home: write down what was asked, hand the run to the runbus, write down what came back.

Shared by the native `/api/v1/sessions/{id}/chat` (`core/api/v1/chat.py`) and the OpenAI-compatible
`/v1/chat/completions` (`core/api/v1/openai_compat.py`). The deliberate differences are arguments:

* `answer_text`: the assistant row's text on a non-ok outcome. Compat has one channel and no card, so
  it prefixes `⛔ Refused by policy:` on a refusal and adds a pause paragraph.
* `after`: only the native face names the conversation afterwards.
* `source`, `kind`, `label`, `workdir_key`: per face by definition (`workdir_key` is `session.id`).

Which session is the face's own question (native resolves by id and 404s; compat gets-or-creates by
the first message's hash): each face hands in its `Session`. Nothing here knows about HTTP, so
neither face imports the other.
"""

from __future__ import annotations

import logging
import sqlite3
from collections import Counter, OrderedDict
from contextlib import closing
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable

from core.clients import cell as cell_client
from core.compaction.adapters import thread as compaction_thread
from core.db import migrate as migrations
from core.jobs import marks as marks_mod
from core.agent.loop import compacting as compacting_mod
from core.agent.loop import relay as relay_mod
from core.agent.loop import replay as replay_mod
from core.agent.loop import runbus as runbus_mod
from core.agent.loop.run import RunRequest, transcript_text
from core.runs import capped as capped_mod
from core.runs import inbox as inbox_mod
from core.runs import inflight as inflight_mod
from core.runs import stopfacts as stopfacts_mod
from core.security import provenance as provenance_mod
from core.security import supersede as supersede_mod
from core.security import turn as turn_mod
from core.sessions import automation as automation_mod
from core.sessions import filings as filings_mod
from core.sessions import images as images_mod
from core.sessions import moderecord as moderecord_mod
from core.sessions import store as sessions_mod
from core.agent.subagents import followup as followup_mod
from core.types import MEMORY_NS, new_id, now_ms
from core.memory import ports as memory_types
from core.memory.door import NO_MATCH_ROW
from core.memory.factory import service as memory_service

if TYPE_CHECKING:                                          # pragma: no cover - typing only
    import concurrent.futures

    from core.agent.loop.run import RunOutcome
    from core.sessions.store import Message, Session

__all__ = ["ClaimContended", "Turn", "Written", "Steered", "NotAnswering", "Unread", "default_answer_text", "turn", "steer", "seen", "answering", "withdraw",
           "on_the_runs_model", "into_the_going_run"]

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Written:
    """The two rows one turn writes: the question, and the answer to it, so a face's `extras` hook can send real row ids in the `done` frame."""

    asked: "Message"
    answered: "Message"


@dataclass(frozen=True)
class Turn:
    """A turn that is already under way. The run outlives whoever holds this."""

    trace_id: str
    asked: "Message"
    future: "concurrent.futures.Future"


@dataclass(frozen=True)
class Steered:
    """A message the owner sent while a run was going, taken into that run: its thread row, and whether the sentinel confirmed the words
    as the owner's (a message it did not confirm still reaches the model, and an outbound string quoting it asks)."""

    trace_id: str
    message_id: int | None
    trusted: bool
    duplicate: bool = False


#: WHAT THIS PROCESS ITSELF TOOK FROM THE OWNER, mid-run: `(trace, message row) -> the owner's words`. The agent can write the inbox and any row of the thread, so what an
#: inbox holds when a run ends is not evidence of what the owner typed; this is. Only a message recorded here is carried on as theirs, with the words recorded here. Bounded,
#: and gone with the process: a console that restarted carries on with nothing it cannot vouch for (the owner sees "not delivered" and sends it again).
_TOOK: "OrderedDict[tuple[str, int], str]" = OrderedDict()
_TOOK_MAX = 1024


def _record(trace_id: str, message_id: int, text: str) -> None:
    _TOOK[(trace_id, message_id)] = text
    while len(_TOOK) > _TOOK_MAX:
        _TOOK.popitem(last=False)


def answering(trace_id: str) -> bool:
    """Is anyone reading this run's inbox? A run this process holds no topic for, or whose room stream was lost, reads nothing until the reaper settles it, and a
    message put in front of it would wait for that."""
    return runbus_mod.is_answering(trace_id)


def steer(conn: sqlite3.Connection, session: "Session", text: str, *, trace_id: str, client_msg_id: str | None = None,
          owner_typed: bool = False) -> Steered | None:
    """Hand `text` to the run that is going in this conversation, to be read at its next step boundary; None when that run no longer
    takes messages (it ended, was stopped, or closed its inbox), and the caller starts a new one with it.

    The sentinel first, the row second: the sentinel learns the words from this call (`/turns/say`), only when `owner_typed`, never
    from the agent-writable inbox. A message the run stopped taking in between takes its row back (`retract`). A retry with the same
    `client_msg_id` is the same message and answers what the first did."""
    if again := seen(conn, session, client_msg_id):
        return again
    if not inbox_mod.accepts(conn, trace_id):
        return None
    trusted = turn_mod.say(trace_id, session.id, text) if owner_typed else False
    row = sessions_mod.append(conn, session.id, "user", text, trace_id=trace_id, kind="steer")
    if owner_typed:
        provenance_mod.stamp(conn, row.id, session.id, provenance_mod.OWNER, "steer", trace_id, text)
    posted = inbox_mod.post(conn, trace_id, session.id, text, message_id=row.id, client_msg_id=client_msg_id, trusted=trusted)
    if posted.status != inbox_mod.POSTED:
        sessions_mod.retract(conn, session.id, row.id)
        return seen(conn, session, client_msg_id)
    if owner_typed:
        _record(trace_id, row.id, text)
    runbus_mod.publish_steered(trace_id, row.id, client_msg_id, trusted, text)
    return Steered(trace_id, row.id, trusted)


def withdraw(conn: sqlite3.Connection, session: "Session", message_id: int) -> bool:
    """Take back a message the owner sent a running turn, if the run has not read it: its inbox row goes and its thread row with it. False when the run already has it."""
    row = conn.execute("SELECT trace_id FROM messages WHERE id = ? AND session_id = ? AND kind = 'steer'", (message_id, session.id)).fetchone()
    if row is None or not inbox_mod.withdraw(conn, session.id, message_id):
        return False
    _TOOK.pop((row["trace_id"], message_id), None)
    sessions_mod.retract(conn, session.id, message_id)
    return True


def _taken(conn: sqlite3.Connection, session: "Session", client_msg_id: str | None) -> inbox_mod.Steer | None:
    """The console's row for this client message (`inbox.seen`), unless it is a claim that never became a turn (`_unstarted`)."""
    again = inbox_mod.seen(conn, session.id, client_msg_id)
    return None if again is None or _unstarted(conn, again) else again


def seen(conn: sqlite3.Connection, session: "Session", client_msg_id: str | None) -> Steered | None:
    """The message a retry is, when this conversation has already taken it, whichever run it was sent to."""
    again = _taken(conn, session, client_msg_id)
    return Steered(again.trace_id, again.message_id, again.trusted, duplicate=True) if again is not None else None


#: How long a claim may stand with no run under its name before it is a turn that never started (a console that died while launching it): a
#: retry of its message then starts it. A launch writes its run row long before this.
CLAIM_STALE_MS = 60_000


def _unstarted(conn: sqlite3.Connection, claim: inbox_mod.Steer) -> bool:
    """A claim no run was ever started under, older than `CLAIM_STALE_MS`."""
    return (claim.message_id is None and not claim.text and claim.created_ms < now_ms() - CLAIM_STALE_MS
            and conn.execute("SELECT 1 FROM runs WHERE trace_id = ?", (claim.trace_id,)).fetchone() is None)


#: How many guarded claims a delivery tries before it starts nothing (`ClaimContended`).
_CLAIM_TRIES = 4


class ClaimContended(RuntimeError):
    """`claim_turn` could neither claim the message nor find the turn it started: rows kept landing under its id. Nothing was started, and a
    retry of the same message claims it once they stop."""


def claim_turn(conn: sqlite3.Connection, session: "Session", client_msg_id: str | None, trace_id: str) -> Steered | None:
    """Mark the client message that starts the run `trace_id`, so a retry of it finds this turn (`seen`) instead of starting a second one.
    None when it is claimed (or there is no id): the caller starts the turn under `trace_id`. A retry that lost the claim gets the first.

    The mark is an inbox row born taken and marked as the console's (`inbox.mark`): it only answers `seen`. Claimed in one statement, so
    two racing deliveries start one turn. An unstarted claim (`_unstarted`) is reaped first; a row the console did not mark is claimed
    beside, never followed. Every insert is guarded: failing `_CLAIM_TRIES` raises `ClaimContended` and starts nothing."""
    if not client_msg_id:
        return None
    stale = inbox_mod.seen(conn, session.id, client_msg_id)
    if stale is not None and _unstarted(conn, stale):
        with conn:
            conn.execute("DELETE FROM run_inbox WHERE id = ? AND message_id IS NULL", (stale.id,))
    claimed = ("INSERT INTO run_inbox (trace_id, session_id, message_id, client_msg_id, text, created_ms, taken_ms, trusted, mark) "
               "SELECT ?, ?, NULL, ?, '', ?, ?, 1, ?")
    args = (trace_id, session.id, client_msg_id, now_ms(), now_ms(), inbox_mod.mark(session.id, client_msg_id, trace_id, None))
    # NO ROW NEWER THAN THE ONES LOOKED AT: first none at all, then none past the rows that stood in the way, so two deliveries racing past a
    # planted row still start one turn. The newest id is read BEFORE `seen`: a claim that lands between the two is either seen or newer.
    newest = 0
    for _ in range(_CLAIM_TRIES):
        with conn:
            cur = conn.execute(claimed + " WHERE NOT EXISTS (SELECT 1 FROM run_inbox WHERE session_id = ? AND client_msg_id = ? AND id > ?)",
                               (*args, session.id, client_msg_id, newest))
        if cur.rowcount:
            return None
        newest = conn.execute("SELECT COALESCE(MAX(id), 0) FROM run_inbox WHERE session_id = ? AND client_msg_id = ?",
                              (session.id, client_msg_id)).fetchone()[0]
        if (first := seen(conn, session, client_msg_id)) is not None:
            return first
    raise ClaimContended(f"message {client_msg_id!r} could not be claimed: rows kept landing under its id")


def release_turn(conn: sqlite3.Connection, session: "Session", client_msg_id: str | None, trace_id: str) -> None:
    """Undo `claim_turn` for a turn that did not start, so a retry of the message starts it."""
    if client_msg_id:
        with conn:
            conn.execute("DELETE FROM run_inbox WHERE trace_id = ? AND session_id = ? AND client_msg_id = ? AND message_id IS NULL",
                         (trace_id, session.id, client_msg_id))


def bind_turn(conn: sqlite3.Connection, session: "Session", client_msg_id: str | None, trace_id: str, message_id: int) -> None:
    """Name, on the mark `claim_turn` made, the row of the question the turn wrote, so `sent` can say the message is stored. Never raises: the
    turn is launched by now, and a claim left unbound still answers for it through its run row (`sent`)."""
    if not client_msg_id:
        return
    try:
        with conn:
            conn.execute("UPDATE run_inbox SET message_id = ?, mark = ? WHERE trace_id = ? AND session_id = ? AND client_msg_id = ? AND message_id IS NULL",
                         (message_id, inbox_mod.mark(session.id, client_msg_id, trace_id, message_id), trace_id, session.id, client_msg_id))
    except sqlite3.Error as exc:
        log.warning("the claim of run %s was not bound to its question: %s", trace_id, exc)


@dataclass(frozen=True)
class Sent:
    """What became of the message a client sent with this id: the run it went to, its thread row (None while the turn is still being written),
    whether it STARTED that run (else it was a steer into a run already going), and that run's state when it is the conversation's live run."""

    trace_id: str
    message_id: int | None
    started: bool
    live: str | None


def sent(conn: sqlite3.Connection, session: "Session", client_msg_id: str | None) -> Sent | None:
    """The message a client sent with `client_msg_id`, if this conversation took it; None when it did not. BY ID ONLY: two messages with the
    same words are two ids, so the earlier one never answers for the later."""
    again = _taken(conn, session, client_msg_id)
    if again is None:
        return None
    message_id = again.message_id
    if message_id is None and not again.text:
        # A CLAIM THE BIND NEVER REACHED (it failed, or the console died between the launch and it) still answers: the run it started names its question.
        run = conn.execute("SELECT anchor_message_id FROM runs WHERE trace_id = ?", (again.trace_id,)).fetchone()
        message_id, started = (run["anchor_message_id"] if run is not None else None), True
    else:
        started = message_id is not None and conn.execute(
            "SELECT 1 FROM runs WHERE trace_id = ? AND anchor_message_id = ?", (again.trace_id, message_id)).fetchone() is not None
    live = inflight_mod.live_run(conn, session.id)
    return Sent(again.trace_id, message_id, started, str(live["state"]) if live is not None and live["trace_id"] == again.trace_id else None)


@dataclass(frozen=True)
class NotAnswering:
    """A run is going in the conversation and nothing reads its inbox: nothing was written, so the words stay with whoever sent them."""

    trace_id: str


def on_the_runs_model(conn: sqlite3.Connection, trace_id: str, picked: Any) -> bool:
    """Does the model the owner picked for this message answer the run that is going? A message that names another is not a steer: it would be read by the wrong
    model (invariant 6), so it is a turn of its own. Auto, and a run whose model is not yet known, steer."""
    pinned = (picked or {}).get("provider_model") if isinstance(picked, dict) else None
    if not pinned:
        return True
    row = conn.execute("SELECT model FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
    ran = str(row["model"] or "") if row is not None else ""
    return not ran or ran == pinned


def into_the_going_run(conn: sqlite3.Connection, session: "Session", text: str, *, client_msg_id: str | None, picked: Any,
                       steerable: bool = True) -> Steered | NotAnswering | None:
    """THE ONE STEER-OR-TURN DECISION, the browser's and every chat channel's (`core/api/v1/chat.py`, `core/channels/adapters/door.py`), for words
    the owner typed. A retry of a message this conversation already took is that message. A run going on the model picked takes the words as a
    steer; a going run nothing reads takes nothing (`NotAnswering`). None means the caller starts a new turn: no run is going, it is paused, it
    runs another model, it stopped taking messages, or the message is not `steerable` (an edit, a plan accepted, a narrowed tool set: each is a
    turn of its own and waits behind the one in front)."""
    again = seen(conn, session, client_msg_id)
    if again is not None:
        return again
    if not steerable:
        return None
    live = inflight_mod.live_run(conn, session.id)
    if live is None or live["state"] == "paused" or not on_the_runs_model(conn, live["trace_id"], picked):
        return None
    if not answering(live["trace_id"]):
        return NotAnswering(live["trace_id"])
    return steer(conn, session, text, trace_id=live["trace_id"], client_msg_id=client_msg_id, owner_typed=True)


@dataclass(frozen=True)
class Unread:
    """What a run left unread, as one question: every message the owner sent it that it did not read, in the order sent, and the last one's row, which the run
    that carries on answers."""

    text: str
    asked: "Message"


def _unread(conn: sqlite3.Connection, session: "Session", trace_id: str, next_trace: str) -> Unread | None:
    """The question a run left unread: what the owner sent it that it ended without reading (a Stop with a message waiting, a run that ended as one arrived), all of
    it, in order, as ONE question for the run that carries on, anchored on the last. Read once the run's status has left `running`, when nothing more can be put
    in its inbox.

    ONLY WHAT THIS PROCESS TOOK FROM THE OWNER COUNTS (`_TOOK`), and the words are the ones it recorded, never the row's: an inbox row, or the thread row it names,
    can be written by the agent, and carrying on with one as the owner's would hand the owner's words to a stranger. A row it cannot vouch for is dropped, and the rest
    carry on."""
    left = inbox_mod.leftovers(conn, trace_id)
    ours = [(s.message_id, _TOOK.get((trace_id, s.message_id))) for s in left if s.message_id is not None]
    # what this process cannot vouch for (a console that restarted since, or a row the agent wrote) is not carried on, and the thread says it was not delivered
    sessions_mod.mark_not_delivered(conn, [mid for mid, words in ours if words is None])
    ours = [(mid, words) for mid, words in ours if words is not None]
    if not ours:
        return None
    last_id = ours[-1][0]
    sessions_mod.adopt_steers(conn, [mid for mid, _ in ours], into_trace=next_trace, anchor_id=last_id)
    asked = sessions_mod.message(conn, session.id, last_id)
    return Unread("\n\n".join(words for _, words in ours), asked) if asked is not None else None


def default_answer_text(conn: sqlite3.Connection, outcome: "RunOutcome") -> str:
    """What a conversation shows for this outcome, with no protocol dressing.

    `transcript_text` (never a bare `(status)`), plus the note when an answer says it saved something in a
    turn that kept nothing (`core.memory.app.saidsaved`). The compat face needs `conn` for its pause paragraph.
    """
    text = transcript_text(outcome)
    if outcome.ok and outcome.output:
        try:
            note = memory_service(conn).unkept_note(outcome.trace_id, text)
        except Exception:                                                 # noqa: BLE001
            note = ""           # a note is a courtesy: an unreadable log must not cost the answer
        if note:
            return f"{text.rstrip()}\n\n{note}"
    return text


#: The actor an owner's own "remember …" / "forget …" is written under — the owner, in chat.
ASKED_BY_THE_OWNER = "owner:chat"

#: How the turn confirms what was kept or struck: the chat already shows the save, with its Undo, under the answer, so the answer says it once and
#: names no file. A line that named the note and its line number was answered with a raw `[memory/….md]` citation and a second confirmation.
SAY_ONCE = "Your answer confirms it once, in one short plain sentence; name no file or path."


def _do_what_was_asked(conn: sqlite3.Connection, text: str, *, trace_id: str,
                       session_id: str = "") -> str:
    """Carry out an explicit "remember …" or "forget …" before the run, and say what the owner's words ask of
    memory that is not the turn's to do: a tidy-up, which is their tap, and MEMORY.md, which is their file
    (`core.memory.domain.asks`). Never raises; "" when the message asks none of it."""
    told = memory_types.asks_told(text)
    return "\n".join(line for line in (_remember_or_forget(conn, text, trace_id=trace_id, session_id=session_id), told) if line)


def _remember_or_forget(conn: sqlite3.Connection, text: str, *, trace_id: str, session_id: str = "") -> str:
    """Carry out an explicit "remember …" or "forget …" before the run.

    Returns one line for the turn's prompt saying what was done ("" when neither), so the answer confirms it
    once (`SAY_ONCE`). Before the run, so the answer sees the change and a dying turn still kept it. A failure
    is said in that line (`memory_writes` answers "was it kept"). A kept claim names its conversation.
    """

    memory = memory_service(conn)
    fact = memory.fact_in(text)
    # A MACHINE'S CHAT KEEPS AND FORGETS NOTHING (`core.sessions.automation`): the turn is told, so its answer does not say it kept anything.
    if (fact or memory.forget_in(text)) and automation_mod.by_automation(conn, session_id=session_id, trace_id=trace_id):
        return "(This conversation was started by automation, so nothing was kept or forgotten in memory. Say so.)"
    if fact:
        try:
            done = memory.append_claim(memory.today(), fact,
                                    memory.area_tagged(f"you, chat {session_id[:8]}" if session_id else "you, chat", session=session_id),
                                    actor=ASKED_BY_THE_OWNER, trace_id=trace_id,
                                    lineage=memory_types.LINEAGE_OWN)
        except Exception as exc:                                          # noqa: BLE001
            return f"(The system could not keep that: {type(exc).__name__}: {exc}. Say so.)"
        kept = "already kept" if not done.audit_id else "kept"
        return (f"(Before this turn the system {kept} it in memory: {fact} {SAY_ONCE})")
    what = memory.forget_in(text)
    if not what:
        return ""
    return _forget(memory, what, trace_id=trace_id, session_id=session_id)


def _forget(memory: memory_types.MemoryService, what: str, *, trace_id: str, session_id: str) -> str:
    """Strike the claims `what` is about, record what came of it, and say it for the turn's prompt. The owner reads the same from the record, whatever the model writes.

    COUNTS AND NEVER A LINE'S TEXT, NOR AN ERROR'S OWN WORDS (they quote the line or name its file): this rides in `RunRequest.framing`, which is not told to the
    sentinel as a found note is (`/turns/recalled`), and a line may be sealed from this chat."""
    def came_to(outcome: str, said: str) -> str:
        memory.record_forget(trace_id, outcome, what=what, session_id=session_id)
        return f"({said})"

    already = ("already", f"What that names was already forgotten before this message, so the system struck nothing more. {SAY_ONCE}")
    try:
        # A RETRY STRIKES ONLY A LINE THAT HOLDS EVERY WORD: the best match is gone by then, and the next best is a line the owner never named.
        before = memory.forgotten_before(what, session_id=session_id)
        found = memory.find_claims(what, every=before)
    except memory_types.InvalidInput:
        most = memory_types.FORGET_WORDS_MAX
        return came_to(f"too-long {most}", f"The owner asked to forget something in more than {most} words, the most a forget can name, so nothing was forgotten. Say so.")
    except Exception as exc:                                              # noqa: BLE001
        return came_to("unread", f"The system could not read memory ({type(exc).__name__}), so nothing was forgotten. Say so.")
    if not found:
        return came_to(*already) if before else came_to(
            NO_MATCH_ROW, f"Before this turn the system looked for a claim about {what!r} to supersede and found none. Say that nothing was forgotten.")
    struck, refused = 0, Counter()
    for c in found:
        try:
            done = memory.supersede(c.path, c.line_no, memory_types.fate.FORGOT_IN_CHAT,
                                    actor=ASKED_BY_THE_OWNER, trace_id=trace_id, expect=c.text)
            struck += bool(done.audit_id)                                 # none: another forget struck it first
        except Exception:                                                 # noqa: BLE001
            refused[c.path, c.text] += 1
    standing = unread = 0
    for (path, line), count in refused.items():                           # a refusal is no proof the line stands: another forget may have struck it
        try:
            standing += min(count, sum(c.text == line and not c.struck for c in memory.note_claims(path)))
        except Exception:                                                 # noqa: BLE001
            unread += count
    if not struck and not standing and not unread:
        return came_to(*already)
    left = " and ".join(([f"could not strike {standing}, which still stand"] if standing else [])
                        + ([f"could not strike or read again {unread}"] if unread else []))
    return came_to(f"struck {struck} standing {standing} unread {unread}",
                   f"Before this turn the system superseded {struck} claim(s) about {what!r}{f', but {left}: say both' if left else ''}. "
                   f"What it superseded is struck through, not deleted. {SAY_ONCE}" if struck else
                   f"The system struck nothing about {what!r}: it {left}. Say so.")


def _vouched(conn: sqlite3.Connection, session: "Session", asked: "Message", trace_id: str, typed: str, *, owner_typed: bool, via_api: bool = False,
             written: bool, said_via: str = "chat") -> dict | None:
    """The receipt for the question this run answers, from the sentinel: what the owner typed, in the conversation, answered by this run, at the row's place
    (`core.security.provenance`). THE RECEIPT COVERS THE OWNER'S WORDS ONLY: a line the system adds (a remember or forget it did first, an edited turn's preamble, a Today block) is
    never part of what it vouches for, so it is never owner words on a replay; it rides beside the question (`RunRequest.framing`). The row it was written to carries the same
    receipt for the same words. None for a face that is not the owner's console, and where no sentinel is configured: the words then read as outside text.

    `via_api` is the OpenAI-compatible face: the newest message arrives under the owner's own bearer, so it is vouched for with the source `api`, which verifies and is never
    the words an outbound string is traced to (a client assembled them). Earlier rows its client sent are not written, and so are not vouched for."""
    if not owner_typed and not via_api:
        return None
    source = provenance_mod.SOURCE_API if via_api else said_via
    row = provenance_mod.stamp(conn, asked.id, session.id, provenance_mod.OWNER, source, trace_id, typed) if written else None
    return row or provenance_mod.mint(session.id, trace_id, asked.id, provenance_mod.OWNER, source, typed)


def turn(
    conn: sqlite3.Connection,
    db_path,
    session: "Session",
    text: str,
    *,
    picked: dict,
    source: str,
    kind: str,
    label: str,
    fork: dict[str, Any] | None = None,
    answer_text: Callable[[sqlite3.Connection, "RunOutcome"], str] = default_answer_text,
    extras: Callable[[sqlite3.Connection, "RunOutcome", Written], dict] | None = None,
    after: Callable[[], None] | None = None,
    mode: str | None = None,
    plan_approved: bool = False,
    tools: str | None = None,
    owner_typed: bool = False,
    via_api: bool = False,
    framing: str = "",
    asked: "Message | None" = None,
    trace_id: str | None = None,
    said_via: str = "chat",
    pinned_space: tuple[str | None] | None = None,
    images: list | None = None,
) -> Turn:
    """Write down the ask, start the run, and arrange for the answer to be written down.

    Returns once the run is launched: it runs on its own thread and connection, so a client that hangs up
    loses the reply, never the run, and `finish` writes the transcript.

    `conn` is the caller's writable connection, used only for what must land before the run (the question,
    taken back if the launch fails); the caller closes it. `framing` is what the console adds beside the
    question (an edit's preamble, a Today block): the row and receipt keep the owner's words only, and the
    framing goes to the model like a search result. `mode` is manual | accept_edits | plan | auto
    (`core.agent.loop.mode`), None for the conversation's own; `plan_approved` says the owner approved the plan;
    `tools` narrows the tool set (`core.agent.loop.toolflag`). `asked` is a question already a row; `trace_id` a
    run already named.

    `owner_typed` says `text` is what the owner typed in the console; only then does the sentinel take it as
    the owner's words (the compat face's client assembles its own `user` message). `pinned_space`, a one-item tuple,
    is the space the console vouches for (None inside: no space), held for the run's life
    (`core.runs.spacepin`); None pins the space the console's record files the conversation under
    (`core.sessions.filings`). `said_via` is the receipt's source: `chat`, or a channel's platform name.
    """
    # Name the run first, so its topic exists before the first frame and the question can carry it.
    trace_id = trace_id or new_id()

    # No `trace_id` on the question: `trace_id IS NULL` is what keeps the namespace recompute to
    # questions (`sessions.append`).
    #
    written = asked is None
    head = conn.execute("SELECT head_id FROM sessions WHERE id = ?", (session.id,)).fetchone() if written else None
    asked = asked or sessions_mod.append(conn, session.id, "user", text, **(fork or {}))
    if written and images:
        images_mod.keep(conn, session.id, asked.id, images)
    # A NEW MESSAGE ANSWERS THE HELD ONE: its run and cards are closed, not left for a day.
    supersede_mod.supersede_held_runs(conn, session.id, asked.id)
    prior = sessions_mod.history_without(conn, session.id, asked.id, starting=trace_id)   # the turn just added is the task

    # AND IF THEY SAID "REMEMBER" OR "FORGET", DO IT — before the model gets a say. See
    # `core/memory/app/asked.py` for why this is a script rather than a prompt.
    done = _do_what_was_asked(conn, text, trace_id=trace_id, session_id=session.id)
    vouched = _vouched(conn, session, asked, trace_id, text, owner_typed=owner_typed, via_api=via_api, written=written, said_via=said_via)

    if pinned_space is None:
        # EVERY CHAT TURN HOLDS THE SPACE THE CONSOLE FILED ITS CONVERSATION UNDER: from the console's own record (`core.sessions.filings`), never
        # the row the agent can write, and for the run's whole life (`core.runs.spacepin`). A record that does not read pins nothing: the run's own reads
        # of it then fail closed.
        try:
            known, filed = filings_mod.space_of(session.id)
        except sqlite3.Error:
            known, filed = False, None
        if known:
            pinned_space = (filed,)
    request = RunRequest(
        trace_id=trace_id,
        text=text,
        framing="\n\n".join(part for part in (framing, done) if part),
        origin=vouched,
        ns=MEMORY_NS,
        tier=session.tier or picked.get("tier"),
        allow_cloud=picked.get("allow_cloud", True),
        # `provider` is on the spec only for a row `core/inference/rows` built.
        provider=((picked["provider"], picked["provider_model"])
                  if picked.get("provider") and picked.get("provider_model") else None),
        history=prior,
        # And WHERE it came from, so the run can take it again when it actually starts —
        # a queued turn may have waited behind the answer it needs to have seen.
        history_of=session.id,
        asked_id=asked.id,
        # One directory per conversation: `--resume` is scoped to the working directory's project.
        workdir_key=session.id,
        source=source,
        # Spoken is a source, derived here, so "read aloud" and the door it came in by cannot disagree.
        spoken=source == "talk",
        # A person is waiting, so the interactive floor applies to the tier. Both faces set
        # it and the scheduler does not: it marks who asked, not which door they came in by.
        interactive=True,
        mode=mode or session.mode,
        plan_approved=plan_approved,
        tools=tools,
        # THE SPACE THE CONSOLE VOUCHES FOR, held by the run for its life (`core.runs.spacepin`): a channel conversation's turn names it.
        pinned_space=pinned_space[0] if pinned_space is not None else None,
        space_is_pinned=pinned_space is not None,
    )

    following: list[tuple[str, Unread]] = []

    def _continue() -> None:
        """Launch the run `bookkeeping` named for what this one left unread, after this one has let go of the conversation; with nothing left unread, the
        chat is free, and a follow-up that waited for it starts (`core.agent.subagents.followup.when_free`)."""
        try:
            if after is not None:
                after()
        finally:
            if not following:
                followup_mod.when_free(db_path, session.id)
            else:
                next_trace, unread = following[0]
                try:
                    with closing(migrations.connect(db_path)) as next_conn:
                        turn(next_conn, db_path, session, unread.text, picked=picked, source=source, kind=kind,
                             label=label, answer_text=answer_text, extras=extras, after=after, mode=mode, tools=tools,
                             owner_typed=True, asked=unread.asked, trace_id=next_trace, pinned_space=pinned_space)
                except Exception as exc:                                  # noqa: BLE001
                    runbus_mod.publish_the_end(next_trace, {"trace_id": next_trace, "status": "error", "output":
                                                            f"The message you sent while this ran could not be started ({type(exc).__name__}).",
                                                            "error": f"{type(exc).__name__}: {exc}"})

    def bookkeeping(work_conn: sqlite3.Connection, outcome) -> dict:
        """The transcript, written on the run's thread with the run's connection, so a closed tab never loses the answer.
        The return is merged into the `done` frame."""
        sessions_mod.remember_cli_session(work_conn, session.id, outcome.trace_id)
        try:
            answered = sessions_mod.append_answer(
                work_conn, session.id, answer_text(work_conn, outcome),
                trace_id=outcome.trace_id, status=outcome.status, asked_id=asked.id)
        except sqlite3.IntegrityError:
            # The conversation was deleted while it ran (the delete stopped this run): nothing to record.
            # Any other refusal is re-raised.
            if sessions_mod.get(work_conn, session.id) is not None:
                raise
            return {}
        # A SUMMARY PASS THIS RUN MADE IS A DIVIDER AFTER ITS ANSWER, written once; a locked database costs the line and not the turn's bookkeeping.
        try:
            compaction_thread.divide(work_conn, session.id, outcome.trace_id)
        except sqlite3.Error as exc:
            log.warning("the divider for run %s was not written: %s", outcome.trace_id, exc)
        # A LONG CONVERSATION IS SUMMARISED WHILE THE OWNER READS THIS ANSWER (`core.agent.loop.compacting`), registered before the `done` frame so the next turn is held for the rest of it.
        if outcome.status == "ok":
            compacting_mod.start(db_path, session.id, outcome.trace_id, pinned=request.provider,
                                 ended=lambda pass_trace: runbus_mod.publish_the_end(pass_trace, {"trace_id": pass_trace, "status": "ok"}))
        frame = {}
        if extras is not None:
            frame.update(extras(work_conn, outcome, Written(asked=asked, answered=answered)))
        # WHAT THE RUN LEFT UNREAD IS THE NEXT RUN, named here so the `done` frame can tell the tab to follow it: a Stop pressed with a message
        # waiting reads as one flow. The run is launched when this one has let go of the conversation (`_continue`).
        next_trace = new_id()
        unread = _unread(work_conn, session, outcome.trace_id, next_trace)
        if unread is not None:
            following[:] = [(next_trace, unread)]
            runbus_mod.register(next_trace)
            frame["continues"] = {"trace_id": next_trace, "message_id": unread.asked.id, "text": unread.text}
            # A STOP WITH A MESSAGE WAITING IS AN INTERRUPT: said on the stopped run's own facts, which the thread row carries, so a reload draws the line the tab drew.
            # A locked database costs the line and not the rest of the bookkeeping: the `done` frame below still says `continues`, so the tab follows the run that carries on.
            if outcome.status == "cancelled":
                try:
                    replay_mod.checkpoint(work_conn, outcome.trace_id, stopfacts_mod.KIND, stopfacts_mod.interrupted(work_conn, outcome.trace_id))
                except sqlite3.Error as exc:
                    log.warning("the interrupt of run %s was not written to its checkpoints: %s", outcome.trace_id, exc)
        # A TURN THAT REACHED ITS STEP LIMIT says so, so the tab offers Continue as a reload does (`core.runs.capped`).
        if outcome.status == "ok" and (capped := capped_mod.read_many(work_conn, [outcome.trace_id])):
            frame["capped"] = capped[outcome.trace_id]
        # WHAT A STOP CUT, as facts the screen words and a reload can draw again (`core.runs.stopfacts`).
        if outcome.status == "cancelled" and (stopped := stopfacts_mod.read(work_conn, outcome.trace_id)):
            frame["stopped"] = stopped
        # Last: the approval lookup calls `audit.ingest`, and a cost read before it differs on turns that pause.
        frame["cost"] = sessions_mod.cost_of(work_conn, session.id)
        return frame

    # The one dispatch point, so both faces move together. Which process runs the turn is the deployment's
    # (a room or not); `launch_in_the_room` hands back the same future over the same topic.
    start = relay_mod.launch_in_the_room if cell_client.configured() else runbus_mod.launch
    try:
        future = _launch(start, db_path, request, kind, label, bookkeeping, session, asked, text if owner_typed else "", _continue,
                         stated_mode=mode or moderecord_mod.of(session.id), plan_approved=plan_approved)
    except BaseException:
        # A LAUNCH THAT FAILED TAKES ITS QUESTION BACK, and the head with it: no run will answer the row, and a retry of the message writes it again.
        if written:
            sessions_mod.retract(conn, session.id, asked.id)
            with conn:
                conn.execute("UPDATE sessions SET head_id = ? WHERE id = ? AND head_id IS ?",
                             (head["head_id"] if head is not None else None, session.id, asked.parent_id))
        raise
    # AT THE TURN'S END, SO A CLAIM IT WROTE IS MARKED: asked for here, built on a thread of its own.
    future.add_done_callback(lambda _done: marks_mod.request_rebuild())
    return Turn(trace_id=trace_id, asked=asked, future=future)


def _launch(start, db_path, request: RunRequest, kind: str, label: str, bookkeeping, session: "Session", asked: "Message", owner_text: str,
            after: Callable[[], None], *, stated_mode: str = "", plan_approved: bool = False):
    return start(
        db_path, request,
        kind=kind,
        label=label,
        finish=bookkeeping,
        # The link is written once, by `queue_run`, as the run row is created, so a process dying mid-turn
        # leaves an accountable row.
        conversation_id=session.id,
        # THE QUESTION, so a background task this turn starts reports under this turn's
        # branch rather than under whatever the owner is viewing when it ends.
        anchor_message_id=asked.id,
        # ONLY WHAT THE OWNER TYPED issues URLs to the turn and seeds its words, never the prompt
        # built around it and never a caller that merely says it is the owner.
        owner_text=owner_text,
        # THE MODE THE OWNER'S OWN REQUEST NAMED, else the one the console's record holds for the conversation (`core.sessions.moderecord`), stated to
        # the sentinel at the mint (`core.security.turn.begin_turn`); never the session row's, which the agent can write. None states none: the
        # sentinel keeps the chat's last stated mode, else Manual.
        mode=stated_mode, plan_approved=plan_approved,
        after=after)

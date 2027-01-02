"""When a person says "remember this" or "forget …", it happens: not left to the model.

Local models often skip the write tool, and someone typing "remember this: …" has already chosen the fact.
So an explicit imperative is carried out by script before the turn (`core/chat.py`), and the turn is told.
High precision, low recall: only an imperative at the start ("Remember …", "Also remember …") or a closing
"Please remember that." after one short fact matches; a miss costs nothing, as `memory_write` is still the
model's. It is the owner's instruction, not a model's, so it does not pass the gateway, and it is recorded in
`memory_writes` like every write.
"""

from __future__ import annotations

import re
import sqlite3

from core.memory.app import extract as extract_mod
from core.memory.domain import claimtext, oneoff
from core.sessions import clean as clean_mod

__all__ = ["FACTS_MAX", "fact_in", "facts_in", "forget_in", "owner_words", "owner_said", "answered", "PREAMBLES", "FORGETS"]

#: The imperatives, anchored at the start ("I should remember to…" does not match); the rest is the note.
PREAMBLES = (
    r"remember(?:\s+(?:this|that|it))?",
    r"please\s+(?:also\s+)?remember(?:\s+(?:this|that|it))?",
    r"keep\s+(?:this|that|it)(?:\s+in\s+mind)?",
    r"note\s+(?:this|that|it)\s+down",
    r"make\s+a\s+note(?:\s+(?:of|that))?",
    r"save\s+(?:this|that|it)",
    r"don'?t\s+forget(?:\s+that)?",
    r"file\s+(?:this|that|it)(?:\s+away)?",
)

#: Asides that belong to the instruction, not the fact ("for me", "please", a following "that").
_ASIDES = r"(?:(?:\s*,\s*|\s+)(?:for\s+(?:me|later|next\s+time|the\s+future)|please)\b)*(?:\s+that\b)?"

#: What an instruction may follow: "Also remember …", "And remember …", "Oh, and remember …".
_LEAD_IN = r"(?:(?:(?:and|oh)\s+)?also|and|oh(?:,?\s+and)?)(?:\s*,\s*|\s+)"

_ASKED = re.compile(
    r"^\s*(?:" + _LEAD_IN + r")?(?:" + "|".join(PREAMBLES) + r")" + _ASIDES + r"\s*(?:[:,\-—]\s*)?(?P<fact>.+)$",
    re.IGNORECASE | re.DOTALL)

#: "I'm allergic to penicillin. Please remember that." or "…penicillin, please remember that.": a remember instruction closing the message, after a sentence end or a
#: comma. It is read on the last `_CLOSING_TAIL_CHARS` of the message alone, and every run of white space in it is bounded, so no input can make it backtrack
#: more than a few hundred steps (CodeQL's polynomial-regex alert on the unbounded `\s*` pair this replaced). Only "remember" closes a message: "Save it." does not,
#: since that is as likely a file instruction as a fact to keep.
_CLOSING_TAIL_CHARS = 64
_CLOSING_ASK = re.compile(
    r"(?:(?<=[.!?])\s{1,8}|\s{0,8}[,;\u2014-]\s{0,8}(?:and\s{1,8})?)(?:please\s{1,8})?remember\s{1,8}(?:this|that|it)"
    r"(?:\s{1,8}(?:please|for\s{1,8}(?:me|later)))?$", re.IGNORECASE)

#: A fact said first and kept on a closing "remember that" is one short paragraph: a longer one is a pasted text, and keeping it whole is the owner's to ask for.
CLOSING_FACT_CHARS_MAX = 300

#: A question people type with no "?" ("What's my sister's birthday, remember that"): a question word and its verb, or a verb and its pronoun. "What I like most is tea" is a fact.
_QUESTION = re.compile(
    r"(?:(?:what|where|who|when|why|how|which)(?:['’]s|\s{1,8}(?:is|are|was|were|do|does|did|can|could|would|will|should|has|have))"
    r"|(?:is|are|am|was|were|do|does|did|can|could|would|will|should|has|have)\s{1,8}(?:i|you|he|she|it|we|they|there))\b", re.IGNORECASE)

#: Shorter than this, the "fact" is a fragment of the instruction.
MIN_FACT_CHARS = 12

#: A sentence already ended: a full stop, "!", "?" or "…", and any closing quote or bracket after it.
_ENDED = re.compile(r"[.!?…][\"'”’)\]]*$")


def _sentence(fact: str) -> str:
    """`fact` as a sentence: an all-lowercase first word capitalised, a full stop added."""
    first = fact.split(" ", 1)[0]
    if first.islower() and first[:1].isalpha():
        fact = fact[:1].upper() + fact[1:]
    return fact if _ENDED.search(fact) else f"{fact}."


def _said_before_a_closing_ask(text: str) -> str | None:
    """The fact a message states before it closes with "Please remember that." (a sentence of its own, or a clause after a comma), or `None`: none, a pasted
    text (`CLOSING_FACT_CHARS_MAX`, one paragraph), an instruction inside a quoted line ("> ..."), a question, or nothing before the instruction."""
    body = text.rstrip().rstrip(".!").rstrip()
    tail = body[-_CLOSING_TAIL_CHARS:]
    if not (closing := _CLOSING_ASK.search(tail)):
        return None
    head = body[:len(body) - len(tail) + closing.start()].strip()
    if body[body.rfind("\n") + 1:].lstrip().startswith(">") or _QUESTION.match(head):
        return None
    return head if head and "\n" not in head and len(head) <= CLOSING_FACT_CHARS_MAX else None


def fact_in(text: str) -> str | None:
    """The fact in an explicit remember instruction, as one sentence, or `None`. A question is never a fact, even behind the imperative."""
    fact = _payload(text)
    return None if fact is None or fact.endswith("?") else _sentence(fact)


def _payload(text: str) -> str | None:
    """The person's own words without the imperative, its asides or a closing "just save it"; never rephrased."""
    match = _ASKED.match(text or "")
    said = match.group("fact") if match else _said_before_a_closing_ask(text or "")
    if said is None:
        return None
    fact = claimtext.without_save_tail(" ".join(said.split())).strip(" .,:;-—")
    # A MESSAGE THAT IS ONLY AN INSTRUCTION HAS NO FACT IN IT: "remember: just save it" keeps nothing, and the turn goes to the model as it would have.
    if claimtext.only_tells_how_to_save(fact):
        return None
    return fact if len(fact) >= MIN_FACT_CHARS else None


#: More facts than this in one message is a pasted text, kept as one line.
FACTS_MAX = 5
#: Words whose full stop ends no sentence ("St. Mary's"); a single letter or a word with a stop inside it ("5 p.m.") ends none either.
_SHORTENED = frozenset("st dr mr mrs ms prof jr sr mt ft no vs etc approx apt ave rd blvd bldg ext inc ltd co dept".split())
#: What a later sentence may open with before its fact, the words that lean on the sentence before, and one that says nothing.
_OPENS = frozenset(("oh", "and", "also", "please", "remember"))
_LEANS = frozenset("he she it they his her hers its their this that these those".split())
_THANKS = frozenset(("thanks", "thank you", "many thanks", "thanks a lot", "thank you so much", "cheers"))
#: "remember to call Ada. Book the dentist.": a list of the owner's own errands, so the next one is no request to the assistant.
_ERRAND = re.compile(r"(?:to|call|ring|text|buy|pay|get|pick up|drop off|cancel|renew|return|finish) ", re.IGNORECASE)


def _sentences(fact: str) -> list[str]:
    said: list[list[str]] = [[]]
    for word in fact.split():
        said[-1].append(word)
        bare = word.strip("(.").lower()
        if word[-1] in "!?" or (word[-1] == "." and not (bare in _SHORTENED or "." in bare or (len(bare) == 1 and bare.isalpha()))):
            said.append([])
    return [" ".join(words) for words in said if words]


def _opened(sentence: str) -> str:
    """`sentence` without what it opens with: "Oh, and", "Also remember that"."""
    words, at = sentence.split(), 0
    while at < len(words) and ((word := words[at].strip(",:").lower()) in _OPENS or (word == "that" and at and words[at - 1].lower() == "remember")):
        at += 1
    return " ".join(words[at:])


def facts_in(text: str) -> list[str]:
    """The facts in an explicit remember instruction, one for each sentence, so each can be corrected or forgotten alone; `[]` for none.

    A question, and a later sentence that orders something, is the turn's and not a fact. In doubt a sentence is kept: a short one, or one
    leaning on the sentence before, joins it, and a quote or more than `FACTS_MAX` sentences stay whole. Cut here and not by the model, which
    may skip the write and, in a chat that read the internet, cannot keep the owner's words as their own."""
    said = _sentences(_payload(text) or "")
    if len(said) > FACTS_MAX or any(mark in sentence for sentence in said for mark in '"“('):
        return [fact] if (fact := fact_in(text)) else []
    facts: list[str] = []
    errands = bool(said and _ERRAND.match(said[0]))
    for i, sentence in enumerate(said):
        if i:
            sentence = _opened(sentence)
            if sentence.rstrip(".!").lower() in _THANKS or (oneoff.requested(sentence, sentence) and not errands):
                continue
        if not sentence or sentence.endswith("?"):
            continue
        if facts and (len(sentence) < MIN_FACT_CHARS or re.split("['’ ]", sentence, maxsplit=1)[0].lower() in _LEANS):
            facts[-1] = _sentence(f"{facts[-1]} {sentence}")
        else:
            facts.append(_sentence(sentence))
    return facts


#: "forget …" and its plain synonyms, anchored at the start like the preambles above.
FORGETS = (
    r"forget(?:\s+(?:about|that))?",
    r"please\s+forget(?:\s+(?:about|that))?",
    r"(?:that'?s|this\s+is)\s+(?:no\s+longer|not)\s+true\s*:",
    r"stop\s+remembering(?:\s+that)?",
)

_FORGET = re.compile(
    r"^\s*(?:" + "|".join(FORGETS) + r")\s*(?:[:,\-—]\s*)?(?P<what>.+)$",
    re.IGNORECASE | re.DOTALL)


def forget_in(text: str) -> str | None:
    """The words an explicit "forget …" names, or `None`; `folder.find_claims` decides what they strike."""
    match = _FORGET.match(text or "")
    if not match:
        return None
    what = " ".join(match.group("what").split()).strip(" .,:;-—?")
    return what if len(what) >= 3 else None


def owner_words(conn: sqlite3.Connection, trace_id: str) -> str | None:
    """What the owner said to this run: the message that started it, and the messages they steered in while it worked that the sentinel vouches for (`extract.vouched`, the
    rule the flush reads the conversation by). None for a run answering no owner message. `run_inbox` is no source: the agent can write it.
    A read that fails raises, and every caller refuses: None would read as "no owner message" and let a write through."""
    started = conn.execute("SELECT m.content FROM runs r JOIN messages m ON m.id = r.anchor_message_id "
                           "WHERE r.trace_id = ? AND m.role = 'user'", (trace_id,)).fetchone()
    if started is None:
        return None
    steered = [dict(row) for row in conn.execute(
        "SELECT id, session_id, role, content, kind, origin FROM messages WHERE trace_id = ? AND role = 'user' AND kind = 'steer' "
        "AND origin IS NOT NULL AND content != '' ORDER BY id", (trace_id,))]
    sent = extract_mod.vouched(steered) if steered else []
    return "\n".join((str(started[0] or ""), *(row["content"] for row in sent)))


#: The most an owner message may hold and still be taken for their own typing, not a paste; a `>` quote line is never theirs.
OWNER_SAID_CHARS_MAX = 2000
#: What stands before a colon that says "keep what follows": "save this", "then remember that", "please note it". Nothing else before a colon (a quote, an attribution, a
#: "not true") makes the words after it the owner's, and a negation or a question in front of it is no such instruction.
_KEEP_BEFORE_COLON = re.compile(
    r"(?:(?:please|also|then|and|just)\s+)*(?:remember|save|store|keep|note|record|add|write\s+down)(?:\s+(?:this|that|it|down|the\s+following))*"
    r"(?:\s+(?:to|in|into)\s+(?:my\s+)?memory)?", re.IGNORECASE)


def _plain(text: str) -> str:
    """`text` with case, white space and its final punctuation set aside."""
    return " ".join((text or "").split()).casefold().rstrip(".!? ")


def _kept_after_colon(sentence: str) -> str:
    """What follows a colon when what stands before it (its last comma-clause) only says to keep it; "" otherwise."""
    before, colon, after = sentence.partition(":")
    return after.strip() if colon and _KEEP_BEFORE_COLON.fullmatch(before.rsplit(",", 1)[-1].strip()) else ""


def _typed_lines(words: str) -> list[str]:
    """The lines of `words` that are the owner's own statement: what follows a line ending in a colon that is no keep instruction ("The site says:") is that line's
    quotation, up to the next blank line, as it is when the colon is mid-line."""
    lines, quoting = [], False
    for line in words.splitlines():
        if not line.strip():
            quoting = False
        elif not quoting:
            lines.append(line)
            quoting = line.rstrip().endswith(":") and not _KEEP_BEFORE_COLON.fullmatch(line.rstrip()[:-1].rsplit(",", 1)[-1].strip())
    return lines


def owner_said(text: str, words: str | None) -> bool:
    """Is `text` word for word what the owner typed in `words` (`owner_words`): one or more consecutive whole sentences of it, or what a keep instruction ("remember: ...",
    "save this: ...") introduces?

    Not from a paste (`OWNER_SAID_CHARS_MAX`, no quote line), never a question, and a part of a sentence is never theirs: "not on Fridays" cut from "class is not on
    Fridays" is the opposite of what they said. This is the one test that lets a chat that read outside text keep a line as `[own]`."""
    want = _plain(text)
    if not want or str(text).rstrip().endswith("?") or not words or len(words) > OWNER_SAID_CHARS_MAX or any(line.lstrip().startswith(">") for line in words.splitlines()):
        return False
    if claimtext.asked(text, words):        # a question typed with no mark ("Is my class on Fridays") is no fact, even after "remember:"
        return False
    sentences = [s for line in _typed_lines(words) for s in _sentences(line)]
    for i, sentence in enumerate(sentences):
        governed = _ASKED.match(sentence)
        for head in (sentence, _kept_after_colon(sentence), governed.group("fact") if governed else ""):
            run = head
            for later in (*sentences[i + 1:], None):
                if not run or "?" in run:
                    break
                if _plain(run) == want:
                    return True
                run = f"{run} {later}" if later else ""
    return False


def answered(conn: sqlite3.Connection, trace_id: str) -> tuple[str, tuple[str, ...]]:
    """`(text, runs)`: the assistant's own message the owner's message of this run replies to, and the run of every answer of the chat the model may
    still see, on any branch, since the offer can restate what one of them read. A run that is gone is `""`, which nothing vouches for.
    A summary has no run of its own: the messages it covers answer for it, while the last of them is above Start clean's line.
    `("", ())` when there is no such message, or Start clean has since hidden it (`core/sessions/thread.py`): an offer the model cannot see is no offer."""
    row = conn.execute("SELECT p.content, p.session_id, p.seq FROM runs r JOIN messages m ON m.id = r.anchor_message_id "
                       "JOIN messages p ON p.id = m.parent_id "
                       "WHERE r.trace_id = ? AND p.role = 'assistant' AND p.kind IS NULL", (trace_id,)).fetchone()
    cut = clean_mod.floor(conn, str(row[1])) if row else 0
    if not row or int(row[2]) <= cut:
        return "", ()
    runs = conn.execute("SELECT DISTINCT r.trace_id FROM messages m LEFT JOIN runs r ON r.trace_id = m.trace_id "
                        "WHERE m.session_id = ?1 AND m.seq > ?2 AND m.role <> 'user' AND NOT (m.kind IS 'compaction' AND m.trace_id IS NULL AND EXISTS "
                        "(SELECT 1 FROM messages b WHERE b.id = m.compaction_boundary_id AND b.session_id = ?1 AND b.seq > ?2))", (row[1], cut))
    return str(row[0] or ""), tuple(str(run or "") for (run,) in runs)

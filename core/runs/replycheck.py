"""A finished reply measured by fixed rules, with no model: length, how it opens, an offer at its end, question marks.

Each figure is named for what a rule can see. No rule knows whether the first sentence answers, so `opening` says
only which known wind-up the reply starts with, and "plain" is the absence of one, never proof of an answer. An
offer is a phrase: a permission the task does need, worded as one, counts too. Both phrase rules know English only
and say None for anything else. Code blocks and block quotes are not the reply's own prose and count nowhere.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from core.runs import markup

__all__ = ["KIND", "OPENINGS", "RULES", "ReplyCheck", "check"]

#: The checkpoint kind a run keeps its reply's figures under (`core.agent.loop.replyfigures`).
KIND = "reply_check"
#: Kept beside the figures. Raise it when a rule changes what it counts, so a reader never mixes the two.
RULES = 1

OPENINGS = ("plain", "greeting", "acknowledgement", "announcement", "restatement")


@dataclass(frozen=True)
class ReplyCheck:
    """One reply's figures; None is "the rules cannot tell", never a no."""

    words: int | None             # None for a script written without spaces
    opening: str | None           # one of OPENINGS
    ends_in_offer: bool | None
    question_marks: int           # a run of marks is one; those in code, quotes, links and headings are not counted
    cut_off: bool                 # the model hit its length limit, so the reply's end was never written


#: What stands for a part that is not the reply's own words, so a reply that opens or ends on one is seen to.
_APART = "\N{OBJECT REPLACEMENT CHARACTER}"
#: The most of a line the phrase rules read, from the end they judge.
_READ = 1_000
#: The words read to tell the language, and the share that must be `_ENGLISH`.
_SAMPLE, _SHARE = 200, 0.1
#: Words common in English and rare in its neighbours: "is", "of", "in", "was" and "to" are left out, being Dutch, German or Polish words as well.
_ENGLISH = frozenset(
    "the and you your you're you'd are this that that's with have has it it's its i'm i'd i'll i've from were would could can can't cannot not don't been what "
    "which how if when where there here here's they their we're about because should".split())
#: A reply this short that asks nothing is no offer in any language.
_TOO_SHORT_TO_OFFER = 3

_URL = re.compile(r"(?:https?://|www\.)[^\s<>()\[\]]*[^\s<>()\[\].,;:!?*_'\"]")
_LINK = re.compile(r"\[([^\[\]\n]{0,300})\]\([^()\s]{0,2000}\)")
_CITED = re.compile(r"\[(?:Sources?:? )?\d[\d ,–-]{0,40}\]")
_QUOTED = re.compile(r"\"[^\"\n]{1,500}\"|“[^“”\n]{1,500}”|«[^«»\n]{1,500}»")
_HEADING = re.compile(r"#{1,6}\s")
_LEAD = re.compile(r"(?:[-+*•]\s+|\d{1,3}[.)]\s+)?[*_~\s]*")
_ASKS = re.compile(r"\?[?!]*(?![\w/=&])|[？؟]+")
_STOP = re.compile(r"[.!?…]+[*_)\]”’]*\s+")
_SHORTENED = frozenset("e.g i.e dr mr mrs ms prof st vs".split())
_UNSPACED = ("CJK", "HIRAGANA", "KATAKANA", "THAI", "LAO", "KHMER", "MYANMAR")

_OPENS = (
    ("greeting", re.compile(r"(?:(?:hi|hello|hey|greetings)(?: (?:there|again|all|everyone)| [A-Z][\w'-]{0,30})?|good (?:morning|afternoon|evening))\s*[!,.]")),
    ("acknowledgement", re.compile(
        r"(?:sure(?: thing)?|certainly|absolutely|definitely|of course|okay|ok|alright|got it|understood|no problem"
        r"|(?:that's an? |what an? )?(?:great|good|excellent|interesting) question)\s*[!,.:—–]"
        r"|(?:thanks|thank you) for (?:asking|your|the|reaching|sharing)\b")),
    ("announcement", re.compile(
        r"let me (?:explain|break|walk|help|start|outline|go (?:through|over))\b|i(?:'ll| will) (?:explain|walk|break|outline|go (?:through|over)|start by)\b"
        r"|i(?:'d| would) be (?:happy|glad) to\b|i(?:'m| am) (?:happy|glad) to\b|i can (?:certainly |definitely )?help (?:you )?with\b"
        r"|here(?:'s| is) (?:an? |the |your )?(?:(?:quick|brief|short|detailed|simple|complete) )?(?:overview|summary|breakdown|explanation|rundown|answer|look)\b")),
    ("restatement", re.compile(r"you(?:'re| are|'ve)? ask(?:ed|ing)\b|you want(?:ed)? to know\b|(?:to answer|regarding|as for|about) your question\b|your question (?:is|was)\b")),
)
_MORE = r"(?:help|check|draft|write|show|walk|explain|provide|create|add|make|turn|set|give|look|book|suggest|share|put|do)"
_OFFER = re.compile(
    r"(?:(?:and|or|also|so|otherwise|but|please|then),?\s+)?(?:"
    r"(?:would|do) you (?:like|want|prefer) (?:me to|help|more|another|a|an|any|some)\b|want me to\b|shall i\b"
    r"|let me know if (?:you|there|i can|that|this|it|any)\b|feel free to (?:ask|reach|let|message)\b|just (?:ask|say the word|let me know)\b"
    r"|if you(?:'d| would)? (?:like|want|need|prefer|have)\b.{0,300}?\b(?:i can|i could|i'll|i'd be|let me know|just ask|just say|feel free)\b"
    rf"|i can (?:also )?{_MORE}\b.{{0,300}}?\bif you(?:'d| would)? (?:like|want|prefer|need)\b|i can also {_MORE}\b"
    rf"|i(?:'m| am|'d be| would be) (?:also )?(?:happy|glad|here) to {_MORE}\b|happy to {_MORE}\b"
    r"|(?:is there )?anything else\b.{0,300}?\?)")


def check(reply: str, asked: str = "", *, cut_off: bool = False) -> ReplyCheck:
    """`reply`'s figures. `asked` is the message it answers, read only to tell a question said back."""
    lines = _prose(reply)
    text = "\n".join(line for _, line in lines)
    words = _words(text)
    if not words:
        return ReplyCheck(0, None, None, 0, cut_off)
    own = [(heading, line) for heading, line in ((h, _QUOTED.sub(_APART, line)) for h, line in lines) if _says(line)]
    marks = sum(len(_ASKS.findall(line)) for heading, line in own if not heading)
    english = _english(words)
    offer = None
    if english and not cut_off:
        offer = _offers(own[-1][1])
    elif not cut_off and len(words) <= _TOO_SHORT_TO_OFFER and not marks and not _unspaced(text):
        offer = False
    return ReplyCheck(None if _unspaced(text) else len(words), _opening(own, asked, english), offer, marks, cut_off)


def _prose(reply: str) -> list[tuple[bool, str]]:
    """`(is a heading, line)` for each line the reply says in its own words; a code block or a block quote is one `_APART` line."""
    out: list[tuple[bool, str]] = []
    for raw in markup.without_code(reply, block=_APART, span="code").split("\n"):
        line = raw.strip()
        if not line:
            continue
        if line.startswith(">"):
            line = _APART
        line = _CITED.sub("", _LINK.sub(r"\1", _URL.sub("link", line))).replace("’", "'")
        out.append((bool(_HEADING.match(line)), line))
    return out


def _says(line: str) -> bool:
    return _APART in line or any(map(str.isalnum, line))


def _words(text: str) -> list[str]:
    """The runs between spaces that hold a letter or a digit, so `3.50`, `e.g.` and `state-of-the-art` are one word each."""
    return [token for token in re.split(r"[\s|—]+", text) if any(map(str.isalnum, token))]


def _unspaced(text: str) -> bool:
    """Is a tenth of the reply's letters in a script that puts no space between words? Counting runs would then say a page is a few words."""
    letters = [ch for ch in text[:_READ] if ch.isalpha()]
    return sum(ch > "\u0dff" and unicodedata.name(ch, "").startswith(_UNSPACED) for ch in letters) * 10 > len(letters)


def _plain(text: str) -> list[str]:
    return [word.strip(".,;:!?()[]*_\"") for word in text.casefold().split()]


def _english(words: list[str]) -> bool:
    sample = _plain(" ".join(words[:_SAMPLE]))
    return sum(word in _ENGLISH for word in sample) >= max(1, len(sample) * _SHARE)


def _sentences(line: str) -> list[str]:
    """`line` cut where a sentence ends, and not after a shortened word (`Dr.`, `e.g.`) or a full stop a small letter follows (`3 p.m. on`)."""
    out, start = [], 0
    for stop in _STOP.finditer(line):
        before = line[start:stop.start()].rsplit(None, 1)
        last = before[-1].lstrip("(*_").casefold() if before else ""
        if line[stop.start()] == "." and (last in _SHORTENED or line[stop.end():stop.end() + 1].islower()):
            continue
        out.append(line[start:stop.end()].strip())
        start = stop.end()
    return [part for part in (*out, line[start:].strip()) if _says(part)]


def _opening(own: list[tuple[bool, str]], asked: str, english: bool) -> str | None:
    """Which wind-up the first line under any heading starts with; outside English only the owner's message said back whole can be told. A name after a greeting needs its
    capital, so only the first letter's case is ignored."""
    first = next((line for heading, line in own if not heading), "")[:_READ]
    first = _LEAD.sub("", first, count=1)
    sentences = _sentences(first)
    if sentences and len(words := _plain(sentences[0])) > 2 and words == _plain(asked[:_READ]):
        return "restatement"
    if not english:
        return None
    lowered = first[:1].lower() + first[1:]
    for name, rule in _OPENS:
        if rule.match(lowered):
            return name
    return "restatement" if _asked_back(sentences, asked) else "plain"


def _asked_back(sentences: list[str], asked: str) -> bool:
    """Is the first sentence a question made of little but the owner's own words, with more after it?"""
    if len(sentences) < 2 or not sentences[0].rstrip("*_ ").endswith("?"):
        return False
    words, theirs = _plain(sentences[0]), set(_plain(asked[:_READ * 4]))
    return len(words) > 2 and sum(word in theirs for word in words) >= 0.8 * len(words)


def _offers(line: str) -> bool:
    """Does the reply's last sentence start with an offer?"""
    last = _sentences(line[-_READ:])[-1:]
    return bool(last and _OFFER.match(_LEAD.sub("", last[0], count=1).casefold()))

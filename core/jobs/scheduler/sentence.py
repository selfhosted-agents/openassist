"""A task said in a sentence, read as a task's fields: "every Friday at 17:00, list the PRs I owe a review".

No model reads it: a fixed grammar reads the same twice, costs nothing and cannot be talked into anything.
"Understood as" is exactly what is saved, and an unreadable sentence is refused with what to say instead.
The grammar is `core.jobs.scheduler.job`'s cadences, a time of day, and the instruction left over. Nothing here
writes: `authored.check` validates and `authored.create` stores.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta

from core.settings import tz as tz_mod

__all__ = ["Unclear", "Reading", "read", "slug", "names"]

WEEKDAYS = {"monday": "mon", "tuesday": "tue", "wednesday": "wed", "thursday": "thu", "friday": "fri", "saturday": "sat", "sunday": "sun",
            "mon": "mon", "tue": "tue", "tues": "tue", "wed": "wed", "thu": "thu", "thur": "thu", "thurs": "thu", "fri": "fri", "sat": "sat", "sun": "sun"}
MONTHS = {m: i + 1 for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"))}
_DAY = "|".join(sorted(WEEKDAYS, key=len, reverse=True))
_TIME = re.compile(r"\b(?:at\s+)?(?:(noon|midnight)|(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)?)\b", re.I)
#: The phrasings of a cadence, most specific first. Each names where in the sentence it sits, so what is left over is the instruction.
_ONCE_ISO = re.compile(r"\b(?:once\s+)?on\s+(\d{4})-(\d{2})-(\d{2})\b", re.I)
_ONCE_NAMED = re.compile(rf"\b(?:once\s+)?on\s+({'|'.join(MONTHS)})[a-z]*\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?\b", re.I)
_TOMORROW = re.compile(r"\btomorrow\b", re.I)
_WEEKDAYS = re.compile(r"\b(?:every\s+weekday|weekdays|on\s+weekdays|(?:monday|mon)\s+(?:to|through|-)\s+(?:friday|fri))\b", re.I)
_WEEKLY = re.compile(rf"\b(?:every|on|each)\s+({_DAY})s?\b|\b({_DAY})s\b", re.I)
_INTERVAL = re.compile(r"\b(?:every\s+\d+\s*(?:minutes?|mins?|hours?|hrs?)|every\s+hour|hourly)\b", re.I)
_DAILY = re.compile(r"\b(?:every\s+day|daily|each\s+day|every\s+(?:morning|afternoon|evening|night))\b", re.I)

SAY_A_WHEN = ("Say when it runs, like “every day at 7”, “weekdays at 08:30”, “every Friday at 17:00”, “every 2 hours” or “once on 2026-12-01 at 09:00”.")
SAY_A_TIME = "Say a time of day, like “at 7”, “at 17:30” or “at 9pm”."
SAY_WHAT = "Say what it should do as well as when."


class Unclear(ValueError):
    """The sentence was not read, and the message says what to say instead."""


@dataclass(frozen=True)
class Reading:
    every: str
    on: str
    at: str
    #: The instruction: the sentence with its schedule words taken out.
    rest: str


#: Where an instruction's name stops: the word that starts a second thing it says, and the words a name must not end on.
_NAME_BREAKS = frozenset({"and", "then", "to", "so", "that", "with", "for", "from", "but", "because", "when", "while",
                          # A question word opens a clause the name would leave half said: "give me a two line summary of what ..." is named for the summary.
                          "what", "which", "who", "where", "how", "if", "whether"})
_NAME_TAILS = _NAME_BREAKS | {"a", "an", "the", "of", "in", "on", "at", "by", "or", "my", "me", "i", "it", "is", "are", "be", "still", "each"}
#: The most words a name takes, the word a break may not come before (`remind me | to call Dana` is one thought), and the fewest a trailing-word trim leaves.
_NAME_WORDS, _NAME_BREAK_AFTER, _NAME_LEAST = 8, 3, 2
#: "Use the filesystem write file tool to": how an instruction sometimes opens, saying which tool and not what it is for. The name is what comes after it.
_TOOL_LEAD = re.compile(r"^(?:please\s+)?(?:use|using)\s+(?:the\s+)?(?:[\w-]+\s+){1,4}?tools?\s+to\s+", re.IGNORECASE)


_OPENING, _CLOSING = "\"\u201c", "\"\u201d"
_CLAUSE_END = ",;:"


def _quote_span(raw: list[str]) -> tuple[int, int] | None:
    """The first quoted phrase that is not the name's own start, as the token indexes it opens and closes at; an unclosed one runs to the end."""
    for i, token in enumerate(raw):
        if i >= _NAME_LEAST and token[:1] in _OPENING:
            close = i if len(token) > 1 and token[-1] in _CLOSING else next((k for k in range(i + 1, len(raw)) if raw[k][-1:] in _CLOSING), None)
            return i, close if close is not None else len(raw)
    return None


def slug(words: str, *, limit: int = 40, more: int = 0) -> str:
    """A task's name from its instruction: lower case, underscores, starting with a letter.

    The words up to where the instruction says a second thing (`and`, `then`, `to`) or its first clause
    ends, or its first few words; never cut inside a word or a quoted phrase, or after a word that leads
    into the next. `more` takes that many extra words, for a name another task already has (`names`)."""
    words = _TOOL_LEAD.sub("", words, count=1).strip() or words
    raw = words.split()
    if more:
        # A name another task has: the instruction's words run on past where the name stopped, and a path is its last part (`/mnt/docs/a.txt` is `a.txt`).
        raw = [token.rstrip("/").rsplit("/", 1)[-1] if token.startswith(("/", "~/", "./")) or "://" in token else token for token in raw]
        named_to = len(raw)
    else:
        # A word that is a path or an address (`/mnt/docs/a.txt`) is a thing the task touches, not what it is called, so it ends the name where it stands.
        named_to = next((i for i, word in enumerate(raw) if i >= _NAME_LEAST and "/" in word), len(raw))
        # A clause that ends in punctuation is a thought of its own: the name ends with it once it has said something.
        named_to = min(named_to, next((i + 1 for i, word in enumerate(raw) if i + 1 >= _NAME_BREAK_AFTER and word[-1:] in _CLAUSE_END), len(raw)))
    quoted = _quote_span(raw[:named_to])
    found: list[tuple[str, bool]] = []
    for i, token in enumerate(raw[:named_to]):
        inside = quoted is not None and quoted[0] <= i <= quoted[1]
        found.extend((word, inside) for word in re.sub(r"[^a-z0-9]+", " ", token.lower()).split())
    cut = len(found) if more else next((i for i, (word, inside) in enumerate(found) if i >= _NAME_BREAK_AFTER and word in _NAME_BREAKS and not inside), len(found))
    kept: list[tuple[str, bool]] = []
    for word, inside in found[:min(cut, _NAME_WORDS + more)]:
        if len("_".join([w for w, _ in kept] + [word])) > limit:
            break
        kept.append((word, inside))
    # A quoted phrase is in the name whole or not at all: one cut part-way through it names half of what was said.
    if quoted is not None and kept and kept[-1][1] and sum(1 for _, inside in kept if inside) < sum(1 for _, inside in found if inside):
        while kept and kept[-1][1]:
            kept.pop()
    while len(kept) > _NAME_LEAST and kept[-1][0] in _NAME_TAILS and not kept[-1][1]:
        kept.pop()
    named = "_".join(word for word, _ in kept or found[:1]).strip("_")
    named = named if named[:1].isalpha() else f"task_{named}".rstrip("_")
    return (named[:limit].rstrip("_")) or "task"


def names(words: str, *, distinct: bool = True, tries: int = 20, room: int = 36) -> list[str]:
    """The names to try for an instruction, best first: `slug`'s, then (when `distinct`) longer ones taking
    the next words of the instruction, then the first with a number, which marks a second copy."""
    base = slug(words)
    out = [base]
    for more in range(1, _NAME_WORDS + 1) if distinct else ():
        longer = slug(words, more=more)
        if longer not in out:
            out.append(longer)
    out.extend(f"{base[:room]}_{n}" for n in range(2, tries))
    return out


def _time(text: str, start: int) -> tuple[str, tuple[int, int]]:
    """The first time of day from `start` on: `HH:MM` and the span it was written in."""
    m = _TIME.search(text, start)
    while m and not (m.group(1) or "at" in m.group(0).lower() or m.group(4) or m.group(3)):
        m = _TIME.search(text, m.end())              # a bare number is not a time unless it says `at`, am or pm, or has minutes
    if not m:
        raise Unclear(SAY_A_TIME)
    if m.group(1):
        return ("12:00" if m.group(1).lower() == "noon" else "00:00"), m.span()
    hour, minute, ampm = int(m.group(2)), int(m.group(3) or 0), (m.group(4) or "").lower().replace(".", "")
    if ampm:
        if not 1 <= hour <= 12:
            raise Unclear(SAY_A_TIME)
        hour = hour % 12 + (12 if ampm == "pm" else 0)
    if hour > 23 or minute > 59:
        raise Unclear(SAY_A_TIME)
    return f"{hour:02d}:{minute:02d}", m.span()


def _cadence(text: str, now: datetime) -> tuple[str, str, tuple[int, int]]:
    """`(every, on, span)` for the first cadence the sentence names."""
    if m := _INTERVAL.search(text):
        return m.group(0).lower(), "mon", m.span()
    if m := _ONCE_ISO.search(text):
        y, mo, d = map(int, m.groups())
        try:
            datetime(y, mo, d)
        except ValueError:
            raise Unclear(f"{m.group(0).split('on ')[-1]} is not a date. {SAY_A_WHEN}") from None
        return "once", f"{y:04d}-{mo:02d}-{d:02d}", m.span()
    if m := _ONCE_NAMED.search(text):
        month, day = MONTHS[m.group(1).lower()[:3]], int(m.group(2))
        for year in (now.year, now.year + 1):
            try:
                when = datetime(year, month, day, tzinfo=now.tzinfo)
            except ValueError:
                raise Unclear(f"{m.group(0)} is not a date. {SAY_A_WHEN}") from None
            if when.date() >= now.date():
                return "once", when.strftime("%Y-%m-%d"), m.span()
        raise Unclear(SAY_A_WHEN)
    if m := _TOMORROW.search(text):
        return "once", (now + timedelta(days=1)).strftime("%Y-%m-%d"), m.span()
    if m := _WEEKDAYS.search(text):
        return "weekday", "mon", m.span()
    if m := _WEEKLY.search(text):
        return "week", WEEKDAYS[(m.group(1) or m.group(2)).lower()], m.span()
    if m := _DAILY.search(text):
        return "day", "mon", m.span()
    raise Unclear(SAY_A_WHEN)


def read(sentence: str, *, tz: str, now: datetime | None = None) -> Reading:
    """The fields a sentence says, or `Unclear` with what to say instead. `tz` is the owner's zone: "tomorrow" and a date without a year are
    read in it, and a task is always saved with one (a task that follows a laptop to another city fires at 3am there)."""
    text = " ".join(str(sentence or "").split())
    if not text:
        raise Unclear(SAY_A_WHEN)
    zone = tz_mod.zone_of(tz)
    here = (now or datetime.now(zone)).astimezone(zone)
    every, on, span = _cadence(text, here)
    # An interval has no time of day; "every 5 minutes" is not "at 5".
    at, tspan = ("00:00", span) if every.startswith(("every ", "hourly")) else _time(text, span[0])
    cut = sorted({span, tspan})
    rest = text
    for a, b in reversed(cut):
        rest = rest[:a] + " " + rest[b:]
    rest = re.sub(r"\s+", " ", rest).strip(" ,;:.-–—")
    rest = re.sub(r"^(?:and|then|please)\s+", "", rest, flags=re.I).strip(" ,;:.-–—")
    if len(rest) < 3:
        raise Unclear(SAY_WHAT)
    return Reading(every=every, on=on, at=at, rest=rest[0].upper() + rest[1:])

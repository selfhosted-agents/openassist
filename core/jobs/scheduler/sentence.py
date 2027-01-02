"""A task said in a sentence, read as a task's fields: "every Friday at 17:00, list the PRs I owe a review".

No model reads it: a fixed grammar reads the same twice, costs nothing and cannot be talked into anything.
"Understood as" is exactly what is saved, and an unreadable sentence is refused with what to say instead.
The grammar is `core.jobs.scheduler.job`'s cadences, a time of day, and the instruction left over. Nothing here
writes: `authored.check` validates and `authored.create` stores.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from core.jobs.scheduler.job import Job, once_at
from core.settings import tz as tz_mod

__all__ = ["Unclear", "Reading", "read", "reminder", "slug", "names"]

WEEKDAYS = {"monday": "mon", "tuesday": "tue", "wednesday": "wed", "thursday": "thu", "friday": "fri", "saturday": "sat", "sunday": "sun",
            "mon": "mon", "tue": "tue", "tues": "tue", "wed": "wed", "thu": "thu", "thur": "thu", "thurs": "thu", "fri": "fri", "sat": "sat", "sun": "sun"}
MONTHS = {m: i + 1 for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"))}
_DAY = "|".join(sorted(WEEKDAYS, key=len, reverse=True))
_MONTH = "|".join(MONTHS)
#: `read` collapses whitespace first, so each pattern here says one literal space: `\s+` beside another repeat backtracks on a run of them.
_TIME = re.compile(r"\b(?:at )?(?:(noon|midnight)|(\d{1,2})(?::(\d{2}))? ?(a\.?m\.?|p\.?m\.?)?)\b", re.I)
#: After a number: it counts what follows ("3 facts", "2000 steps"), so it is no time and no year.
_COUNTS = r"(?= \w*[^\W\ds]s\b)"
#: The words before "day after tomorrow" that count or pick a day ("a week after", "the second day after"): the whole phrase is read, so none of them is dropped.
#: A plural ("two days after") and a time ("at 9 the day after tomorrow") need none of them here.
_HOW_MANY = r"(?:the|an?|one|first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth)"
#: The phrasings of a cadence by kind, most specific first: the order decides between two that start at the same word.
_CADENCES = tuple((kind, re.compile(pattern, re.I)) for kind, pattern in (
    ("interval", r"\b(?:every \d+ ?(?:minutes?|mins?|hours?|hrs?)|every hour|hourly)\b"),
    ("iso", r"\b(?:once )?on (\d{4})-(\d{2})-(\d{2})\b"),
    ("named", rf"\b(?:once )?on ({_MONTH})[a-z]*\.? (\d{{1,2}})(?:st|nd|rd|th)?\b(?:,? (20\d\d)\b(?!:|{_COUNTS}))?"),
    ("tomorrow", rf"\b(?:(?:on )?(?:{_HOW_MANY} ){{0,3}}(?:(?:day|week|month|year|night|morning|afternoon|evening)s?[ -])?(?:after|before|from)[ -])*tomorrow\b(?!['’])(?: week\b)?"),
    ("weekday", r"\b(?:every weekday|(?:on )?weekdays|(?:(?:every|on) )?(?:monday|mon)s? ?(?:to|through|-) ?(?:friday|fri)s?)\b"),
    ("week", rf"\b(?:every|on|each) ({_DAY})s?\b|\b({_DAY})s\b"),
    ("day", r"\b(?:every day|daily|each day|every (?:morning|afternoon|evening|night))\b"),
))
#: The part of a day said beside a day ("Monday evening") or a time ("at 8 in the evening"): it says which 8 o'clock is meant.
_PART = re.compile(r"\b(morning|afternoon|evening|night)s?$", re.I)
_PART_OF_DAY = re.compile(r" (?:morning|afternoon|evening|night)s?\b", re.I)
_PART_OF_TIME = re.compile(r" (?:in the (?:morning|afternoon|evening)|at night)\b", re.I)
#: A word that is a schedule only when nothing else is: "the daily report", "tomorrow's meetings".
_THE = re.compile(r"\b(?:the|a|an|my|our|your|their|this|that) $", re.I)
#: "after 5pm", "by 9": a time the instruction is about, not when it runs.
_ABOUT = re.compile(r"\b(?:after|before|by|until|till|from|since|than) $", re.I)
_TIME_NEXT = re.compile(r" ?(?:[,:]|$|(?:at|on|every|noon|midnight)\b|\d)", re.I)

#: What a task cannot hold, refused and never half read: a second day, a second time, or a period longer than a week.
_AND = r"(?:, ?(?:(?:and|or) )?| (?:and|or|plus|to|through|until|except|but not) | ?[&/+–-] ?)(?:(?:on|every|each) )?"
_ON_THE_CLOCK = r"(?:noon|midnight|\d{1,2}:\d{2}(?: ?[ap]\.?m)?|\d{1,2} ?[ap]\.?m)\b"
_A_TIME = rf"(?:(?:at )?{_ON_THE_CLOCK}|at \d{{1,2}}\b)"
_BESIDE_AFTER = re.compile(rf" ?[,:]? {_A_TIME}", re.I)
_BESIDE_BEFORE = re.compile(rf"(?<![\w:]){_A_TIME}(?= ?,? ?$)", re.I)
_OPENS = re.compile(r"at (?:\d|noon|midnight)", re.I)
_AT_A_TIME = re.compile(r"\bat (?:\d|noon|midnight)", re.I)
#: "weekend" and "weekday" before a word are about the instruction ("and weekend plans"); a plural, or one that ends the phrase, is a day.
_DAY_AFTER = re.compile(rf"{_AND}(?:(?:{_DAY})s?|week(?:day|end)(?:s|(?= at| ?[,:]|$)))\b(?!['’])", re.I)
_DAY_BEFORE = re.compile(rf"\b(?:{_DAY})s?(?!, ?$){_AND}$", re.I)
_DATE_AFTER = re.compile(rf"{_AND}(?:(?:{_MONTH})[a-z]*\.? \d{{1,2}}|\d{{4}}-\d{{2}}-\d{{2}})"
                         r"|(?: (?:and|or|to|through|until) | ?[&–-] ?)\d{1,2}(?:st|nd|rd|th)?\b(?! ?(?::|[ap]\.?m\b))", re.I)
_TIME_AFTER = re.compile(rf"{_AND}(?:at )?{_ON_THE_CLOCK}|(?:{_AND}at |(?:, ?\d{{1,2}})*,? ?(?:\b(?:and|or) |[&/] ?))\d{{1,2}}\b(?!{_COUNTS})", re.I)
_TIME_BEFORE = re.compile(rf"{_A_TIME}{_AND}$", re.I)
_PERIOD = re.compile(rf"""\b(?:every|each)[ ](?:\d+(?:st|nd|rd|th)?|two|three|four|five|six|other|second|third|fourth|first|last|few)[ ]
                              (?:days?|weeks?|weekdays?|weekends?|months?|quarters?|years?|mornings?|afternoons?|evenings?|nights?|(?:{_DAY})s?)\b
                          |\b(?:every|each|once[ ]a)[ ](?:fortnight|weekend|month|quarter|year)\b
                          |\b(?:twice|\w+[ ]times)[ ](?:a|per|each|every)[ ](?:day|week|month|year)\b
                          |\b(?:fortnightly|bi-?weekly|monthly|quarterly|yearly|annually)\b(?=[ ]?(?:,|(?:on|at|every)\b))""", re.I | re.X)

#: A ONE-OFF COUNTED FROM NOW, read only where no cadence above is: one of these phrases, first (after "remind me") or last, in a sentence that says
#: nothing else like a time, a day or a repeat (`_TIMELY`) before a colon. A refusal costs one retype and a wrong schedule is silent, so `_TIMELY` is wide.
_ON = rf"(?:today|tonight|(?:on )?next (?:{_DAY}))"
_AT = rf"at (?:{_ON_THE_CLOCK}|\d{{1,2}})"
_SOON = rf"(?P<soon>in (?:[1-9]\d{{0,3}}|an?) ?(?:min(?:ute)?|hr|hour)s?|{_ON},? {_AT}|{_AT}\.?,? {_ON}|at {_ON_THE_CLOCK})\.?"
_FIRST = re.compile(rf"(?:please )?(?:(?:remind|tell|ask|show|send|give|email|message|text|wake) me )?{_SOON}(?=[ ,;–-]|$)", re.I)
_LAST = re.compile(rf"(?:^|[ ,;]){_SOON}$", re.I)
_TIMELY = re.compile(rf"""\b(?:(?:{_DAY})s?|to(?:day|night|morrow)|yesterday|noon|midnight|half|quarter|o['’]?clock|every|each|twice|once|always|again|regularly|repeatedly
                              |(?:(?:bi|fort)?-?(?:night|week)|dai|hour|month|quarter|year|annual)ly|(?:over|week)?nights?|week(?:day|end)s?|mornings?|afternoons?|evenings?
                              |(?:sec(?:ond)?|min(?:ute)?|h(?:ou)?r|day|week|fortnight|month|quarter|year)s?|christmas|easter|holidays?|birthday|spring|summer|autumn|winter
                              |january|february|march|april|may|june|july|august|september|october|november|december|(?:{_MONTH})\.?[ ]\d+|\d+[ ](?:{_MONTH})
                              |(?:at|by|until|till|after|before|from|since|past)[ ]\d+|\d+[ ]?(?:[ap]\.?m|st|nd|rd|th|m|h|s))\b
                          |\d[:/]\d|\d{{4}}-\d\d|^[ ,&/+–-]*(?:(?:and|or|to|until)[ ])?\d""", re.I | re.X)

ONE_DAY = "A task runs every day, on weekdays, or on one day of the week or one date. Make one task for each day, like “every Monday at 09:00”."
ONE_TIME = "A task runs at one time of day. Make one task for each time, like “every day at 08:00”."
ONE_SCHEDULE = "That says two schedules. Make one task for each, like “every Monday at 09:00”."
WHICH_TIME = "That says two times, and not which one the task runs at. Put its time straight after its day, like “every day at 17:00”."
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
    return f"{hour:02d}:{minute:02d}", (m.start(), m.start() + len(m.group(0).rstrip()))


def _say_a_when(now: datetime) -> str:
    """What to say instead, with a date still ahead, so the example is never refused itself."""
    return ("Say when it runs, at the start or the end, like “in 2 hours”, “tonight at 8”, “next Friday at 10”, “every day at 7”, “weekdays at 08:30”, “every Friday at 17:00”, “every 2 hours” or "
            f"“once on {now + timedelta(days=7):%Y-%m-%d} at 09:00”.")


def _no_such_period(period: re.Match[str], now: datetime) -> str:
    return f"“{period.group(0)}” is not a schedule a task can have. {_say_a_when(now)}"


def _part(phrase: str) -> str:
    """The part of the day a phrase ends in ("every evening", "at night"), or ""."""
    m = _PART.search(phrase)
    return m.group(1).lower() if m else ""


@dataclass(frozen=True)
class _Said:
    """A cadence phrase where it stands in the sentence."""
    kind: str
    m: re.Match[str]

    @property
    def span(self) -> tuple[int, int]:
        return self.m.span()

    def aside(self, text: str) -> bool:
        """Is it a word of the instruction that only looks like a schedule: "the daily report", "tomorrow's meetings"?"""
        start, end = self.span
        if text[end:end + 1] in ("'", "’") or _THE.search(text[:start]):
            return True
        return self.m.group(0).lower() in (("daily", "hourly") if start else ("daily",)) and not _TIME_NEXT.match(text, end)


def _cadence(text: str) -> _Said | None:
    """The first cadence phrase the sentence says: the one it opens with wins over one later in the instruction."""
    found = [(said.aside(text), said.span[0], order, said) for order, (kind, pattern) in enumerate(_CADENCES)
             for said in (_Said(kind, m) for m in pattern.finditer(text))]
    return min(found, key=lambda f: f[:3])[3] if found else None


def _and_then(text: str, said: _Said, start: int) -> _Said | None:
    """The cadence phrase that goes straight on from `start`, where it and `said` are one schedule ("every morning on
    weekdays"). Two that are not are refused."""
    start += len(text[start:]) - len(text[start:].lstrip())
    more = next((_Said(kind, m) for kind, pattern in _CADENCES if (m := pattern.match(text, start))), None)
    if more is None or more.aside(text):
        return None
    if "day" not in (said.kind, more.kind) or {"iso", "named", "tomorrow"} & {said.kind, more.kind}:
        raise Unclear(ONE_SCHEDULE)
    return more


def _second(joined: str, what: str, rule: str) -> Unclear:
    """The refusal of a second day or time, quoting the words read as one: they may be the instruction's, so it says how to write that."""
    return Unclear(f"“{joined.strip(' ,/&')}” reads as a second {what}. {rule} If it is part of what the task should do, put a colon before it, "
                   "like “every Monday at 09:00: Friday report”.")


def _refuse_a_second_day(text: str, said: _Said, end: int, *, timed: bool = False) -> None:
    """Refuse a day, a date or an exception joined on to the phrase, or to its time when `timed`. A comma joins only
    weekdays said together ("Mondays, Fridays"); after anything else it opens the instruction."""
    joined = _DAY_AFTER.match(text, end) or (_DATE_AFTER.match(text, end) if said.kind in ("iso", "named") and not timed else None)
    word = joined.group(0).lstrip().lower() if joined else ""
    if word.startswith(("except", "but")):
        raise Unclear(ONE_DAY)
    if said.kind in ("day", "interval"):
        return
    if not timed and (before := _DAY_BEFORE.search(text[:said.span[0]])):
        raise _second(before.group(0), "day", ONE_DAY)
    if joined and (word.startswith(("and", "or", "plus", "&")) if timed else said.kind == "week" or not word.startswith(",")):
        raise _second(joined.group(0), "day", ONE_DAY)


def _refuse_a_second_time(text: str, first: int, last: int, end: int) -> None:
    """Refuse a time joined on to the one at `first`..`last`, or to the cadence that ends at `end` after it."""
    late = _TIME_AFTER.match(text, end) if first < end else None
    if joined := _TIME_AFTER.match(text, last) or _TIME_BEFORE.search(text[:first]) or late:
        raise _second(joined.group(0), "time", ONE_TIME)


def _time_beside(text: str, span: tuple[int, int]) -> tuple[str, tuple[int, int]]:
    """The time of day said with the cadence at `span`: straight after it, across a comma or a colon too; else straight before
    it, or the one the sentence opens with; else the first one after it. Two that could each be the task's are refused."""
    start, end = span
    after, before = _BESIDE_AFTER.match(text, end), _BESIDE_BEFORE.search(text[:start])
    opens = before is not None and before.start() == 0                            # "At 9am every day, ...": the schedule in the other order
    if after and not opens:
        return _time(text, end)
    if before and not _ABOUT.search(text[:before.start()]):
        at = before.start()
    elif start and _OPENS.match(text):
        at = 0
    else:
        return _time(text, end)
    if after:
        raise _second(after.group(0).strip(" ,:"), "time", ONE_TIME)
    if not opens and _AT_A_TIME.search(text, end):
        raise Unclear(WHICH_TIME)
    return _time(text, at)


def _without(text: str, spans: list[tuple[int, int]]) -> str:
    """`text` with `spans` taken out, and no more than one mark of punctuation left where one was."""
    for a, b in sorted(spans, reverse=True):
        left, right = text[:a].rstrip(" "), text[b:].lstrip(" ")
        if not left or left[-1] in _CLAUSE_END:
            right = right.lstrip(" ,;:")
        text = left + ("" if right[:1] in _CLAUSE_END else " ") + right
    return text.strip(" ,;:.-–—")


def _on_the_clock(at: str, written: str, part: str, one_day: bool) -> str:
    """`at` with the part of the day it was said with: "evening at 8" is 20:00. A time said with am, pm, noon or a 24-hour
    clock stands. The small hours are at night too, so 1 to 5 stay; on a single day they could be either night's."""
    hour = int(at[:2])
    if part not in ("afternoon", "evening", "night") or hour > 12 or re.search(r"[ap]\.?m|noon|midnight", written, re.I):
        return at
    if part == "night" and (hour == 12 or 1 <= hour <= 5) and one_day:
        raise Unclear(f"“{written.strip()}” at night could be either of two days. Say the day it falls on and am or pm, like “at 2am”.")
    if hour == 12:
        return at if part == "afternoon" else f"00{at[2:]}"
    return at if hour == 0 or (part == "night" and hour <= 5) else f"{hour + 12:02d}{at[2:]}"


def _every_on(said: _Said, now: datetime) -> tuple[str, str]:
    """A cadence phrase as a task's `every` and `on`."""
    m = said.m
    if said.kind == "interval":
        return m.group(0).lower(), "mon"
    if said.kind == "tomorrow":
        days = 1 if m.group(0).lower() == "tomorrow" else 2
        if days == 2 and not re.fullmatch(r"(?:on )?(?:the )?day[ -]after[ -]tomorrow", m.group(0), re.I):
            raise Unclear("Say the day as “tomorrow at 9”, “the day after tomorrow at 9” or "
                          f"“on {now + timedelta(days=7):%Y-%m-%d} at 09:00”.")
        return "once", (now + timedelta(days=days)).strftime("%Y-%m-%d")
    if said.kind == "week":
        return "week", WEEKDAYS[(m.group(1) or m.group(2)).lower()]
    if said.kind in ("weekday", "day"):
        return said.kind, "mon"
    try:
        if said.kind == "iso":
            return "once", datetime(*map(int, m.groups())).strftime("%Y-%m-%d")
        month, day = MONTHS[m.group(1).lower()[:3]], int(m.group(2))
        when = datetime(int(m.group(3) or now.year), month, day, tzinfo=now.tzinfo)
        if not m.group(3) and when.date() < now.date():
            when = datetime(now.year + 1, month, day, tzinfo=now.tzinfo)
    except ValueError:
        raise Unclear(f"{m.group(0).split('on ')[-1]} is not a date. {_say_a_when(now)}") from None
    return "once", when.strftime("%Y-%m-%d")


def _rest(text: str, cut: list[tuple[int, int]]) -> str:
    """The instruction: `text` without its schedule."""
    rest = re.sub(r"^(?:and|then|please) ", "", _without(text, cut), flags=re.I).strip(" ,;:.-–—")
    if len(rest) < 3:
        raise Unclear(SAY_WHAT)
    return rest[0].upper() + rest[1:]


def _one_off(text: str, now: datetime, tz: str) -> Reading | None:
    """The one-off from now that `text` says (`_SOON`), or None where it says none in its place."""
    head = re.split(r":(?!\d)", text)[0]
    m, head = next(((m, said) for said in (head, text) if (m := _FIRST.match(said) or _LAST.search(said))), (None, head))
    if m is None:
        return None
    soon, span = m["soon"], m.span("soon")
    if other := _TIMELY.search(head[:span[0]]) or _TIMELY.search(head[span[1]:]):
        raise Unclear(f"“{other.group(0).strip()}” reads as a second time beside “{soon}”. If it is part of what the task should do, put the time first and a "
                      "colon after it, like “at 8pm: send the Friday report”. If it is when to run, say it like “next Friday at 10” or “every Friday at 17:00”.")
    rest = _rest(text, [span])
    if count := re.match(r"in (\w+?) ?([mh])", soon, re.I):
        length = timedelta(**{"hours" if count[2].lower() == "h" else "minutes": int(count[1]) if count[1].isdigit() else 1})
        # Up to the whole minute, so it is never early and is still ahead when it is saved.
        when = (now.astimezone(UTC) + length + timedelta(seconds=59, microseconds=999999)).replace(second=0, microsecond=0).astimezone(now.tzinfo)
        if when.fold:
            raise Unclear(f"The clocks go back then, so {when:%H:%M} comes twice. Say a time after that hour, like “at 9:00”.")
        return Reading(every="once", on=f"{when:%Y-%m-%d}", at=f"{when:%H:%M}", rest=rest)
    at = _on_the_clock(_time(soon, 0)[0], soon, "night" if "tonight" in soon.lower() else "", one_day=True)
    day = re.search(rf"next ({_DAY})", soon, re.I)
    on = now + timedelta(days=(list(WEEKDAYS.values()).index(WEEKDAYS[day[1].lower()]) - now.weekday() - 1) % 7 + 1 if day else 0)
    if once_at(Job(name="", task="", every="once", on=f"{on:%Y-%m-%d}", at=at, tz=tz, box="console")).timestamp() <= now.timestamp():
        if re.search(_ON, soon, re.I):
            raise Unclear(f"{at} has passed today. Say “tomorrow at {at}”, or say am or pm if it is still to come, like “at 4pm”.")
        on += timedelta(days=1)
    return Reading(every="once", on=f"{on:%Y-%m-%d}", at=at, rest=rest)


def read(sentence: str, *, tz: str, now: datetime | None = None) -> Reading:
    """The fields a sentence says, or `Unclear` with what to say instead. `tz` is the owner's zone: "tomorrow" and a date without a year are
    read in it, and a task is always saved with one (a task that follows a laptop to another city fires at 3am there)."""
    text = " ".join(str(sentence or "").split())
    zone = tz_mod.zone_of(tz)
    here = (now or datetime.now(zone)).astimezone(zone)
    asked = re.sub(r"^(?:can|could|would|will) you |,? please[.!?]*$|\?$", "", text, flags=re.I)
    opens = _FIRST.match(re.split(r":(?!\d)", asked)[0])
    if opens and re.search(_ON, opens["soon"], re.I) and (soon := _one_off(asked, here, tz)):
        return soon                                                               # "at 5pm today ...": the time is today's, whatever day comes later
    try:
        return _scheduled(text, here)
    except Unclear as no:
        try:
            soon = _one_off(asked, here, tz)
        except Unclear:
            if str(no) in (SAY_A_TIME, _say_a_when(here)):
                raise
            soon = None                                                           # what the cadence was refused for says more
        if soon is None:
            raise no from None
        return soon


def _scheduled(text: str, here: datetime) -> Reading:
    """The cadence `text` says, with its time of day."""
    said, period = _cadence(text), _PERIOD.search(text)
    if period and (said is None or period.start() <= said.span[0] or not text[said.span[1]:period.start()].strip(" ,")):
        raise Unclear(_no_such_period(period, here))
    if said is None:
        raise Unclear(_say_a_when(here))
    end, cut, part = said.span[1], [said.span], _part(said.m.group(0))
    if m := _PART_OF_DAY.match(text, end):
        part = _part(m.group(0))
        if _TIME_NEXT.match(text, m.end()):                                       # "Monday evening at 8", not "Friday night shift"
            end = m.end()
            cut.append(m.span())
    if more := _and_then(text, said, end):
        said, end, part = more if said.kind == "day" else said, more.span[1], part or _part(more.m.group(0))
        cut.append(more.span)
    _refuse_a_second_day(text, said, end)
    if said.kind == "interval":                                                   # no time of day: "every 5 minutes" is not "at 5"
        at = "00:00"
    else:
        at, (first, last) = _time_beside(text, (cut[0][0], end))
        written = text[first:last]
        if m := _PART_OF_TIME.match(text, last):
            part, last = _part(m.group(0)), m.end()
        cut.append((first, last))
        if first >= end and (more := _and_then(text, said, last)):
            said, last, part = more if said.kind == "day" else said, more.span[1], part or _part(more.m.group(0))
            cut.append(more.span)
        _refuse_a_second_time(text, first, last, end)
        if first >= end:
            _refuse_a_second_day(text, said, last, timed=True)
        if period and not text[last:period.start()].strip(" ,"):
            raise Unclear(_no_such_period(period, here))
        at = _on_the_clock(at, written, part, one_day=said.kind != "day")
    every, on = _every_on(said, here)
    return Reading(every=every, on=on, at=at, rest=_rest(text, cut))


#: Only "to" says an act of the owner's: "remind me what is due" and "remind me about dinner" may want an answer.
_REMIND = re.compile(r"remind me to (?=\S)", re.I)
#: What showing the words may not do: weigh a condition, or take a second step a model would ("... and summarise it").
_MORE_THAN_WORDS = re.compile(
    r"\b(?:if|unless|when|whenever|whether|depending|based on)\b|[;?]|:(?!\d)|(?<!\bdr)(?<!\bmr)(?<!\bms)(?<!\bst)(?<!\bmrs)(?<!\bprof)[.!] "
    r"|(?:,| and| then| &) (?:(?:then|also|please|just) )?(?:summari[sz]e|list|draft|write|tell|show|give|find|search|look up|check|explain|compare"
    r"|include|suggest|report|read|translate|count)\b", re.I)


def reminder(rest: str) -> tuple[str, bool] | None:
    """What a "remind me to ..." instruction reminds of, and whether those words alone are plainly enough; None for anything else.
    False is a doubt, and the caller keeps the AI task."""
    m = _REMIND.match(rest)
    if m is None:
        return None
    words = rest[m.end():]
    return words[0].upper() + words[1:], _MORE_THAN_WORDS.search(words) is None

"""The text checks a model's claim goes through: was the quote said (`grounded`), does the claim say
only what it says (`faithful`), does memory already say it (`containment`, `content_share`), can one claim
supersede another (`related`), was the quote asked rather than said (`asked`), or a one-off task
(`requested`). Pure string functions.
"""

from __future__ import annotations

import bisect
import re
import unicodedata
from types import MappingProxyType

#: A claim taking less than this share of its content words from its quote says more and is dropped
#: (`faithful`). Measured on a 7B: grounded rewrites scored 0.75+, an injected one 0.5.
CLAIM_IN_QUOTE_AT = 0.6
_STOPWORDS = frozenset([
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has", "have", "in", "is",
    "it", "its", "of", "on", "or", "that", "the", "to", "was", "were", "with"])
#: Words a third-person rewrite adds ("my NAS" -> "the owner's NAS"); not counted against a claim.
_REWRITE_WORDS = frozenset([
    "owner", "owners", "their", "theirs", "they", "them", "he", "him", "his", "she", "her",
    "hers", "user", "person"])
_WS = re.compile(r"\s+")
_WORD = re.compile(r"[A-Za-z0-9]+")
#: The letter an apostrophe leaves behind: Dana's, isn't, I'm, he'd.
_CONTRACTION = re.compile(r"(?<=[A-Za-z])['\u2019][A-Za-z]\b")
#: One spelling for the words two spellings of English split: -our/-or ("favourite"), -ise/-ize and -re/-er (`_spell`), so a fact and its other spelling are one fact. The endings are the ones a word that merely contains "our" or "ise" ("four", "hour", "rise") does not carry.
_OUR = re.compile(r"(?<=[a-z]{3})our(?=(?:s|ed|ing|ite|ites|ful|able|less|ers?|hood|ist|y)?$)")
_IZE = re.compile(r"(?<=[a-z]{3})is(?=(?:e|es|ed|ing|ation|ations)$)")
_ER = re.compile(r"(?<=[a-z][bcdfghjklmnpqrstvwxz])re$")
_US = MappingProxyType({"grey": "gray", "tyre": "tire", "licence": "license", "defence": "defense", "offence": "offense", "catalogue": "catalog", "programme": "program",
       "judgement": "judgment", "ageing": "aging", "mum": "mom", "aluminium": "aluminum", "plough": "plow", "cosy": "cozy", "pyjamas": "pajamas",
       "travelling": "traveling", "travelled": "traveled", "cancelled": "canceled"})


def _spell(word: str) -> str:
    """`word` (lower case) in one spelling: the American one for the pairs above."""
    word = _US.get(word, word)
    return _ER.sub("er", _IZE.sub("iz", _OUR.sub("or", word)))


def _plain(text: str) -> str:
    """`text` without accents ("café" is "cafe")."""
    return "".join(c for c in unicodedata.normalize("NFKD", text or "") if not unicodedata.combining(c))


def _words(text: str) -> list[str]:
    """The content words of `text` in order: stopwords out, rewrite words kept, each in one spelling (`_spell`).

    One-letter words and single digits count ("vitamin D", "plan b"), except i, a, a leading A and the
    letter an apostrophe leaves. Merging less is safe: a repeat beats a lost correction."""
    words = []
    for i, token in enumerate(_WORD.findall(_CONTRACTION.sub("", _plain(text)))):
        w = token.lower()
        if len(token) == 1 and not token.isdigit():
            if w != "i" and token != "a" and not (token == "A" and i == 0):
                words.append(w)
        elif w not in _STOPWORDS:
            words.append(_spell(w))
    return words


def _tokens(text: str) -> set[str]:
    return set(_words(text))


def words(text: str) -> set[str]:
    """The content words of `text` (`_words`), as a set: what two texts are compared on."""
    return _tokens(text)


def containment(new: str, existing: str) -> float:
    """How much of `new` `existing` already says, 0..1 — "does this add anything"."""
    wanted = _tokens(new)
    return len(wanted & _tokens(existing)) / len(wanted) if wanted else 0.0


def _same_word(a: str, b: str) -> bool:
    """One word, allowing an ending at four letters or more; a number matches only exactly."""
    # A digit on either side means an exact match ("8080" is not "8080x").
    if a.isdigit() or b.isdigit():
        return a == b
    if a == b:
        return True
    shortest = min(len(a), len(b))
    if shortest < 4:
        return False
    common = 0
    for x, y in zip(a, b, strict=False):
        if x != y:
            break
        common += 1
    return common >= min(shortest, 5)


def content_share(claim: str, text: str) -> float:
    """How much of `claim`'s content `text` says, 0..1, rewrite words aside and endings allowed."""
    wanted = _tokens(claim) - _REWRITE_WORDS
    if not wanted:
        return 0.0
    said = _tokens(text)
    return sum(1 for w in wanted if any(_same_word(w, s) for s in said)) / len(wanted)


def novel_words(text: str, source: str) -> list[str]:
    """The content words of `text` that `source` does not say, in order: what a rewrite added."""
    said = _tokens(source)
    return [w for w in dict.fromkeys(_words(text))
            if w not in _REWRITE_WORDS and not any(_same_word(w, s) for s in said)]


def related(held: str, newer: str) -> bool:
    """Whether `newer` can supersede `held` at all: they share a content word of 4+ letters or a number of 3+ digits.

    A supersede is the same fact restated, and local models invent them between unrelated claims.
    Refusing is the safe failure: a stale claim stays visible, a struck true one is lost."""
    wanted = _tokens(held) - _REWRITE_WORDS
    said = _tokens(newer)
    shared = {w for w in wanted if any(_same_word(w, s) for s in said)}
    # A shared number anchors only at 3+ digits; "room 42" is common between unrelated claims.
    return any(len(w) >= 4 or (w.isdigit() and len(w) >= 3) for w in shared)


def _without_numbers(text: str) -> str:
    """`text` with its numbers left out: a figure changing is the update, not a new subject."""
    # Case and apostrophes are kept for `_words`, which reads them: a capital A is a word and an a is the article, and the s of "Dana's" is not a word.
    return " ".join(w for w in _WORD.findall(_CONTRACTION.sub("", text)) if not w.isdigit())


def restates(held: str, newer: str, pct: int) -> bool:
    """`newer` restates `held`: related, and numbers aside each says `pct` percent of the other's words."""
    if not related(held, newer):
        return False
    a, b = _without_numbers(held), _without_numbers(newer)
    bar = pct / 100
    return content_share(a, b) >= bar and content_share(b, a) >= bar


_FIGURE = re.compile(r"\d+(?:[.,]\d+)*")
#: Words and endings that turn a fact round: "allergic" and "NOT allergic" share every content word of the shorter, and one is the other's opposite.
_NEGATION = re.compile(r"\b(?:not|no|never|none|nobody|nothing|neither|nor|cannot|without)\b|n['\u2019]t\b", re.IGNORECASE)


def _sequence(text: str) -> list[str]:
    """The content words of `text` in the order they are said: what `content_share` counts, with its order kept."""
    return [w for w in _words(text) if w not in _REWRITE_WORDS]


def repeats(held: str, newer: str) -> bool:
    """`newer` is `held` said again: the same content words in the same order, every figure and negation equal.

    Most of the words is not enough: "Tuesday" vs "Thursday" or a "NOT" is a correction, and "Dana manages
    Theo" is not "Theo manages Dana"."""
    ours, theirs = _sequence(held), _sequence(newer)
    return (bool(ours) and len(ours) == len(theirs) and all(_same_word(a, b) for a, b in zip(ours, theirs, strict=True))
            and sorted(_FIGURE.findall(held)) == sorted(_FIGURE.findall(newer)) and len(_NEGATION.findall(held)) == len(_NEGATION.findall(newer)))


def faithful(claim: str, quote: str) -> bool:
    """The claim says what its quote says and not much more (`content_share >= CLAIM_IN_QUOTE_AT`)."""
    return content_share(claim, quote) >= CLAIM_IN_QUOTE_AT


def grounded(quote: str, source: str) -> bool:
    """The quote appears in the source, whitespace and case aside, and says something."""
    flat = _WS.sub(" ", quote or "").strip().casefold()
    return len(flat) >= 8 and flat in _WS.sub(" ", source or "").casefold()


# Said, or asked.
#: Where a sentence ends: . ! ? (and closing quotes) before a space or the end, or 。！？ anywhere. A
#: bracket closing after the mark does not end one.
_SENTENCE_END = re.compile(r"[.!?。！？]+[\"'”’]*(?=\s|$)|[。！？]+")
#: Where a clause ends inside a sentence: a comma, semicolon, colon or dash before a space, or a full-width ，；： anywhere.
_CLAUSE_END = re.compile(r"[,;:—](?=\s)|[，；：]")
_SEPARATORS = " ,;:—，；："
#: A closer and its opener. A mark before a closer ends the clause only when the closer's span opened
#: at or before the clause; one opened inside it is an aside or quote.
_CLOSING, _OPENING = ")]”’\"'", "([“‘\"'"
_OPENERS = "\"'(“‘¿¡["
#: The characters `_pairs` visits: a sentence with none costs it one regex scan.
_QUOTING = re.compile("[()\\[\\]“”‘’\"']")
#: A question mark and the separators and closers after it: each closer in the run that pairs ends an aside or a quote that asks.
_ASK_CLOSED = re.compile(r"[?？][ ,;:—，；：)\]”’\"']+")
#: A question typed without its mark: a wh-word (not "when"), at most one non-pronoun word, then an
#: asking verb; or "is/are/am" before a subject, "do/does/did/have/has" before a pronoun. A modal or
#: "you" is how a fact is told, so those do not match.
_ASKS = re.compile(
    r"(?:what|which|whose|who|whom|where|why|how)(?:\s+(?!(?:i|you|we|they|he|she|it|my|your|our|their)\b)[a-z]+)?\s+"
    r"(?:is|are|was|were|am|do|does|did|can|could|will|would|should|shall|may|might|has|have|had)\b"
    r"|(?:what|which|who|where|how)['’]s\b"
    r"|(?:is|are|am)(?:n['’]t)?\s+(?:i|we|he|she|it|they|my|our|his|her|their|the|this|that|these|those)\b"
    r"|(?:do|does|did|have|has)(?:n['’]t)?\s+(?:i|we|he|she|they)\b", re.IGNORECASE)
#: A clause opening on the verb asks only in a sentence whose last question mark ends it or its trailing aside.
_VERB_FIRST = re.compile(
    r"(?:is|are|was|were|am|do|does|did|can|could|will|would|should|shall|may|might|has|have|had)(?:n['’]t)?\b|(?:can['’]t|won['’]t)\b",
    re.IGNORECASE)


def _apostrophe(text: str, i: int) -> bool:
    """A `'` or `’` between two letters is an apostrophe ("isn't", "isn’t", "Dana's"), not a quote mark, and pairs with nothing."""
    return text[i] in "'’" and 0 < i < len(text) - 1 and text[i - 1].isalpha() and text[i + 1].isalpha()


def _pairs(text: str) -> dict[int, int]:
    """Each closer in `text` that closes something, and where it opened; one pass, since `text` is untrusted and uncapped."""
    opened_at: dict[int, int] = {}
    stacks: dict[str, list[int]] = {}
    last: dict[str, int] = {}
    for found in _QUOTING.finditer(text):
        i, char = found.start(), found.group()
        if _apostrophe(text, i):
            continue
        if char in "\"'":
            if char in last:
                opened_at[i] = last[char]
            last[char] = i
        elif char in "([“‘":
            stacks.setdefault(char, []).append(i)
        elif stacks.get(opener := _OPENING[_CLOSING.index(char)]):
            opened_at[i] = stacks[opener].pop()
    return opened_at


def _lead(text: str) -> int:
    return len(text) - len(text.lstrip(_OPENERS + _SEPARATORS))


def _end_mark(text: str, pairs: dict[int, int], at: int = 0) -> str:
    """The mark `text` really ends in, ignoring a closer whose span opened inside it. `pairs` is `_pairs` of its sentence."""
    lead = at + _lead(text)
    end = len(text)
    while end and text[end - 1] in _SEPARATORS:
        end -= 1
    while end and text[end - 1] in _CLOSING:
        if pairs.get(at + end - 1, -1) > lead:
            return text[end - 1]                                     # opened inside the text, after words: an aside or a quote
        end -= 1
        while end and text[end - 1] in _SEPARATORS:
            end -= 1
    return text[end - 1:end]


def _clauses(line: str) -> list[tuple[str, bool]]:
    """`line` cut into its clauses, in order, each with whether it asks.

    The unit is the clause: "I'm vegetarian, what should I cook?" says the first and asks the rest. A
    saying clause is cut again round an asking aside or quote inside it."""
    out, start = [], 0
    ends = [m.end() for m in _SENTENCE_END.finditer(line)]
    for stop in [*ends, len(line)]:
        sentence = line[start:stop]
        start = stop
        if not sentence:
            continue
        pairs = _pairs(sentence)
        mark, bare = _end_mark(sentence, pairs), sentence.rstrip(_SEPARATORS + _CLOSING)[-1:]
        spans = sorted((pairs[c], c + 1) for m in _ASK_CLOSED.finditer(sentence) for c in range(m.start() + 1, m.end()) if c in pairs)
        opens = [o for o, _ in spans]
        cut = [0, *(m.end() for m in _CLAUSE_END.finditer(sentence)), len(sentence)]
        for a, b in zip(cut, cut[1:], strict=False):
            clause = sentence[a:b]
            said = clause.strip().lstrip("\"'(“‘¿¡")
            if (_end_mark(clause, pairs, a) in ("?", "？")
                    or (mark not in (".", "!", "。", "！") and bool(_ASKS.match(said)))
                    or (bare in ("?", "？") and bool(_VERB_FIRST.match(said)))):
                out.append((clause, True))
                continue
            at = a
            for o, c in spans[bisect.bisect_left(opens, a + _lead(clause)):bisect.bisect_left(opens, b)]:
                if o >= at and c <= b:                               # inside this clause, and not inside the last one taken
                    out += [*([(sentence[at:o], False)] if o > at else []), (sentence[o:c], True)]
                    at = c
            if at < b:
                out.append((sentence[at:b], False))
    return out


def asked(quote: str, source: str) -> bool:
    """`quote` was asked in `source`, not said: every place it is found lies in an asking clause.

    A question's presupposition is not a fact, and a claim drawn from one would be filed as the owner's
    words. A quote also found in a statement was said; one not found is `grounded`'s refusal. The owner's
    own presuppositions are dropped too: a lost true fact is recoverable, a false one filed as the owner's is not.
    Linear in the source (bisect over clause bounds), since the transcript is untrusted and uncapped."""
    flat_quote = _WS.sub(" ", quote or "").strip().casefold()
    if not flat_quote:
        return False
    starts, ends, asking, pieces, at = [], [], [0], [], 0
    for n, line in enumerate(s for s in (_WS.sub(" ", raw).strip() for raw in (source or "").split("\n")) if s):
        for clause, asks in [*([(" ", False)] if n else []), *_clauses(line)]:
            folded = clause.casefold()
            pieces.append(folded)
            starts.append(at)
            at += len(folded)
            ends.append(at)
            asking.append(asking[-1] + asks)
    flat = "".join(pieces)
    size, i, found = len(flat_quote), flat.find(flat_quote), False
    while i >= 0:
        found = True
        first = bisect.bisect_right(ends, i)                  # the first clause ending after the quote starts
        last = bisect.bisect_left(starts, i + size)           # one past the last clause starting before it ends
        if asking[last] - asking[first] == 0:
            return False                                      # this place is wholly in what was said
        i = flat.find(flat_quote, i + 1)
    return found


# Said, asked, or told to do.
#: What a sentence that is only a task for the assistant starts with, after its "please" and "can you": a verb of work done once ("create a file called hello.txt"). A verb that saves, remembers or sets a standing rule is not here.
_LEADS = (r"(?:(?:ok(?:ay)?|hey|hi|so|now|then|also|and|but|please|just|kindly|go\s+ahead\s+and"
          r"|(?:can|could|would|will)\s+you(?:\s+please)?|i(?:['\u2019]d|\s+would)?\s+(?:want|need|like)\s+you\s+to)\s*[,:]?\s+)*")
_TASKS = (r"create|make|write|generate|draw|run|execute|open|delete|remove|send|email|find|look\s+up|search|show|list|summari[sz]e|translate|fix|build"
          r"|install|download|upload|fetch|print|convert|rename|move|copy|compile|deploy|check|read|plot|calculate|compose|draft|book|order|schedule"
          r"|tell\s+me|give\s+me|explain")
_A_TASK = re.compile(rf"{_LEADS}(?:{_TASKS})\b", re.IGNORECASE)
#: A sentence that sets a rule for later, or says to save something, is a fact about the owner, not a task.
_NOT_ONE_OFF = re.compile(r"\b(?:always|never|from\s+now\s+on|going\s+forward|from\s+here\s+on|every\s+time|each\s+time|whenever|by\s+default|in\s+(?:the\s+)?future|henceforth|memory|remember)\b",
                          re.IGNORECASE)


def requested(quote: str, source: str) -> bool:
    """`quote` is a one-off task for the assistant ("create a file called hello.txt"), not a fact: every sentence of `source` that holds it starts with a task verb and sets no rule for later.
    A quote also found in a sentence that says something else was said; one not found is `grounded`'s refusal."""
    flat_quote = _WS.sub(" ", quote or "").strip().casefold()
    if not flat_quote:
        return False
    found = False
    for line in (source or "").split("\n"):
        for sentence in _SENTENCES.split(line.strip()):
            flat = _WS.sub(" ", sentence).strip()
            if flat_quote in flat.casefold():
                found = True
                if not _A_TASK.match(flat) or _NOT_ONE_OFF.search(flat):
                    return False
    return found


# What a claim is typed inside.
#: A reference mark an answer cites with (`[1]`, `[2][3]`, `[1, 2]`, `[4-6]`): digits only.
_MARK = r"\[\s*\d{1,3}(?:\s*[,\u2013-]\s*\d{1,3})*\s*\]"
_MARKS = rf"(?:{_MARK})+"
#: WHERE AN ANSWER CITES: right after closing punctuation ("…Dr Wen.[1]", "…Dr Wen. [1]"), or at the very end after a word. A mark before the full stop ("number [12].") or glued to a word ("a[1]") is not told from a figure the fact is about.
_AFTER_PUNCTUATION = re.compile(rf"(?<=[.!?)\"\u201d\u2019]) ?{_MARKS}(?=\s|$)")
_AT_THE_END = re.compile(rf" {_MARKS}\s*$")
#: A word that names a numbered thing: "room [4]" is where Pete is, not a citation.
_NUMBERED = frozenset(["number", "no", "num", "id", "ref", "code", "pin", "room", "page", "line", "item", "step", "section", "chapter", "figure", "table", "gate", "flight", "route", "bus", "unit", "floor", "row", "seat", "locker", "box", "suite", "platform", "channel", "level", "version", "plan", "order", "case", "bay", "lane", "track", "apartment", "apt", "ticket", "invoice", "policy", "area"])


def without_citation_marks(text: str) -> str:
    """`text` less citation marks, for model-composed text only; a bracketed number that is the fact stays."""
    kept = _AFTER_PUNCTUATION.sub("", text or "")
    end = _AT_THE_END.search(kept)
    if end:
        before = kept[:end.start()]
        word = before.split()[-1] if before.split() else ""
        if word[-1:].isalpha() and word.casefold() not in _NUMBERED:
            kept = before
    return kept if kept.strip() else (text or "")


_SAVED = r"(?:now|please|down|away|to\s+memory|in\s+memory|for\s+me|for\s+later|(?:to|in|into)\s+(?:my\s+)?memory\.md)"
_NOUN = r"(?:it|this|that)"
_SAVE = r"(?:save|store|remember|note|write|keep|record|log)"
#: A whole sentence that only tells the assistant to save ("Just save it."); one saying more is a fact.
_TELLS_HOW_TO_SAVE = re.compile(
    rf"(?:please\s+)?(?:and\s+)?(?:"
    rf"(?:just|only|simply)\s+{_SAVE}\s+{_NOUN}(?:\s+{_SAVED})*"
    rf"|(?:save|store|remember|note|write)\s+{_NOUN}(?:\s+{_SAVED})*"
    rf"|(?:do\s+not|don'?t)\s+(?:search|browse|look\s+(?:anything\s+|it\s+)?up)(?:\s+(?:anything|for\s+(?:anything|it|this)|online|the\s+web))?\s*[,;\u2014-]\s*(?:and\s+)?(?:just\s+)?{_SAVE}\s+{_NOUN}(?:\s+{_SAVED})*"
    rf")",
    re.IGNORECASE)
#: A sentence starts after a full stop, "!" or "?" and the white space after it, a line break included. A comma, a dash or a semicolon starts none.
_SENTENCES = re.compile(r"(?<=[.!?])\s+")
#: What must be left for the claim to be worth keeping.
_WORTH_KEEPING = 8


def _tells(sentence: str) -> bool:
    return bool(_TELLS_HOW_TO_SAVE.fullmatch(sentence.strip().rstrip(".!?").strip()))


def only_tells_how_to_save(text: str) -> bool:
    """Whether every sentence of `text` only says how to save: a message with no fact in it."""
    sentences = [s for s in _SENTENCES.split((text or "").strip()) if s.strip()]
    return bool(sentences) and all(_tells(s) for s in sentences)


def without_save_tail(text: str) -> str:
    """`text` less closing save-instruction sentences, unchanged when nothing (or under `_WORTH_KEEPING`) would be left."""
    text = text or ""
    breaks = list(_SENTENCES.finditer(text))
    starts, ends = [0, *(m.end() for m in breaks)], [*(m.start() for m in breaks), len(text)]
    last = len(starts) - 1
    while last > 0 and _tells(text[starts[last]:ends[last]]):
        last -= 1
    head = text[:ends[last]]
    return head if last < len(starts) - 1 and len(head.strip(" .")) >= _WORTH_KEEPING and not only_tells_how_to_save(head) else text

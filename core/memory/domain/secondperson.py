"""A claim about the owner told to the owner: "The owner is allergic to penicillin." reads "You are allergic to penicillin.".

Pure string functions. Extraction (`core.memory.app.extract`) calls `second_person` on every claim a model proposes, so what lands on the Memory page speaks to the person reading it.
"""

from __future__ import annotations

import re
from types import MappingProxyType

__all__ = ["second_person"]

#: A claim opening on the owner in the third person, as a model writes it: "The owner is ...", "The owner's ...".
_OWNER_LEAD = re.compile(r"^the owner(?P<poss>['\u2019]s)?(?=\s)\s*", re.IGNORECASE)
_OWNER_MID = re.compile(r"\bthe owner(?P<poss>['\u2019]s)?\b", re.IGNORECASE)
#: Adverbs that sit between "The owner" and its verb: "The owner also likes tea" is "You also like tea".
_ADVERBS = frozenset(["also", "still", "currently", "now", "usually", "always", "never", "often", "recently", "really", "only", "just", "rarely", "sometimes", "generally", "typically"])
#: The verbs that change for "you" apart from the plain -s ending, with the negations: is/are, was/were, has/have, does/do.
_AGREE = MappingProxyType({"is": "are", "was": "were", "has": "have", "does": "do", "isn't": "aren't", "wasn't": "weren't", "hasn't": "haven't", "doesn't": "don't"})


def _you_verb(word: str) -> str:
    """The form of a third-person verb after "you": `likes` is `like`, `goes` is `go`, `tries` is `try`, `is` is `are`; a word that does not end like one is left."""
    low = word.lower().replace("\u2019", "'")
    if low in _AGREE:
        return _AGREE[low]
    if not low.isalpha() or len(low) < 3 or not low.endswith("s") or low.endswith(("ss", "us", "is")):
        return word
    if low.endswith("ies") and len(low) > 4:
        return word[:-3] + "y"
    if low.endswith(("shes", "ches", "xes", "zes", "oes", "sses")):
        return word[:-2]
    return word[:-1]


def second_person(claim: str) -> str:
    """A claim about the owner told to the owner: "The owner is allergic to penicillin." is "You are allergic to penicillin.", "The owner's sister ..." is "Your sister ...".

    Only what a model writes of the owner is changed, and only when the verb after "The owner" is plain to read; any other claim comes back as it was. A name the owner goes by is not known here, so a claim that
    uses it stays in the third person."""
    text = claim.strip()
    lead = _OWNER_LEAD.match(text)
    if lead is None:
        return claim
    rest = text[lead.end():]
    if lead.group("poss"):
        out = "Your " + rest if rest else claim
    else:
        words = rest.split(" ", 2)
        skipped = 1 if words and words[0].lower() in _ADVERBS and len(words) > 1 else 0
        if not words or not words[skipped][:1].isalpha():
            return claim                                             # "The owner, Dana, ..." or nothing after: not a sentence it can read
        words[skipped] = _you_verb(words[skipped])
        out = "You " + " ".join(words)
    return _OWNER_MID.sub(lambda m: "your" if m.group("poss") else "you", out)

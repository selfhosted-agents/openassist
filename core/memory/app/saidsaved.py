"""An answer that says it kept something when nothing was kept gets a plain note (`NOTE`).

A model can say "I've noted that…" without calling `memory_write`, and the chat shows no chip for a write
that did not happen. The test is narrow: a first-person keeping verb at a clause head, or a keeping verb
beside memory. Observations and saving files are not claims. A miss costs nothing; a false note would
teach the owner to ignore it.
"""

from __future__ import annotations

import re

__all__ = ["NOTE", "claims_saved"]

#: What an answer that claims a save, in a turn that kept nothing, ends with. Plain words, no markup.
NOTE = "Nothing was saved to memory in this turn."

#: Where a keeping claim may begin: the start, a sentence, or after an interjection; not after "as" or "and".
_LEAD = r"(?:^|[.!?:]\s+|\n|\b(?:sure|ok|okay|got it|yes|of course|certainly|absolutely|done|thanks|thank you)\s*[,!.\u2014\u2013-]*\s+)"
#: A clause about the owner, which is what "I've noted that ..." keeps; about anything else ("I've noted that the build fails") it observes.
_ABOUT_YOU = r"[^.!?\n]*\b(?:you|your|you['’]re|you['’]ve)\b"
_CLAIM = re.compile(
    # Present perfect is a keep; simple past is an observation, and a colon means the answer follows.
    rf"{_LEAD}(?:i['’]ve|i have)\s+(?:noted\b(?!\s+that\s+(?!{_ABOUT_YOU})(?!down\b))|made a (?:quick )?note|(?:jotted|written) down\b(?![^.!?\n]*:)|memori[sz]ed)\b"
    rf"|{_LEAD}i\s+(?:made a (?:quick )?note|jotted down|memori[sz]ed)\b"
    # "I'll remember that ...", "I will remember it": a promise to keep, at the head of its clause.
    rf"|{_LEAD}(?:i['’]ll|i will|i['’]ve|i have)\s+remember(?:ed)?\s+(?:that|it|this)\b"
    # Bare "Noted." or "Noted!" standing alone, or "Noted, thanks!"; "Noted: the API returns 404" is a label.
    rf"|{_LEAD}noted\s*(?:[.!]|,\s*(?:thanks|thank you|will do|understood)\b)"
    # "I've updated my record", the assistant's own; "your records" may be a connector's, and a file is a place on disk.
    rf"|{_LEAD}(?:i['’]ve|i have|i)\s+(?:(?:now|also|just)\s+)?updated my (?:records?|notes|memory)\b(?!\.\w|\s+(?:folder|directory|dir|file|app)\b)"
    # A keeping verb with memory named in the same sentence: "saved that to memory", "stored in your notes" (not the notes folder, a place on disk).
    r"|\b(?:saved|stored|recorded|added|kept|filed)\b[^.!?\n]{0,60}\b(?:in|to|into)\s+(?:my |your |the )?(?:memory|notes)\b(?!\s+(?:folder|directory|dir|file|app)\b)",
    re.IGNORECASE)


def claims_saved(text: str) -> bool:
    """Does `text` say, in the first person, that something was noted, remembered or saved to memory?"""
    return bool(_CLAIM.search(text or ""))

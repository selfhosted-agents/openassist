"""What the owner's words ask of memory besides remember and forget: a tidy-up, or MEMORY.md as a fact's home.

Neither is a turn's to do, so the turn is told the truth first (`told`): tidy-up is the owner's tap, and
MEMORY.md is the owner's file. A turn that rewrites a block of MEMORY.md is refused before any card
(`BLOCK_EDIT`). High precision: a false hit adds one sentence.
"""

from __future__ import annotations

import re

__all__ = ["TIDY_TOLD", "HEAD_TOLD", "BLOCK_EDIT", "UNASKED", "tidy_asked", "head_named", "told", "block_edit", "keep_asked", "keep_offered", "said_yes", "FORGET_WORDS_MAX"]

#: The most words a "forget …" can name: each is looked for in every claim. A longer one is a pasted text, and strikes nothing rather than what part of it says.
FORGET_WORDS_MAX = 50

#: After "memory": the hardware and the software that are not the assistant's.
_NOT_A_PART = r"(?!\s*(?:card|stick|chip|module|leak|usage|use|footprint|limit)s?\b)"
#: "tidy up my memory", "clean up memory", "dedupe my memories", "consolidate the memory"; never a memory card or a memory leak.
_TIDY = re.compile(
    r"\b(?:(?:tidy|clean|sort)(?:\s+up)?|declutter|de-?dup(?:e|licate)|consolidate)\s+(?:up\s+)?(?:my\s+|the\s+|your\s+)?"
    r"memor(?:y|ies)\b" + _NOT_A_PART, re.IGNORECASE)
#: A verb of keeping, then `MEMORY.md` as where it goes, in one sentence: "save one fact from it to my MEMORY.md".
_HEAD = re.compile(
    r"\b(?:save|add|put|write|store|keep|remember|note|record|pin|file|copy|move)\b[^.!?\n]*?"
    r"\b(?:to|in|into|on)\s+(?:my\s+|the\s+|your\s+)?memory\.md\b", re.IGNORECASE)

TIDY_TOLD = ("(The owner asked to tidy memory. That is their tap, not an edit in this turn: Tidy memory now, under this "
             "answer and on the Memory page, merges repeats and retires what is out of date, and History undoes any change "
             "it makes. Say that in one or two sentences, and change nothing in memory yourself.)")
HEAD_TOLD = ("(MEMORY.md is the owner's own file: do not call memory_edit_head for it in this turn. Keep the fact with "
             "memory_write, which puts it in today's note, and say plainly that MEMORY.md is theirs to edit on the Memory page, "
             "and that Add to MEMORY.md under this answer copies the line there when they tap it.)")
#: "update your memory", "correct my memory: ...", "update memory, ...": the memory itself is what changes, never a document.
_CHANGE = (r"\b(?:update|correct|change|fix|amend)\s+(?:(?:my|your)\s+memor(?:y|ies)\b" + _NOT_A_PART
           + r"|memor(?:y|ies)\b(?=\s*(?:[:,.;!?\u2014-]|$)))")
#: Words asking for something to be kept, anywhere in the message. High recall: a miss refuses a wanted
#: save. A verb needs an object, so a log line's "saved" is no ask.
_KEEP = re.compile(
    r"\b(?:remember|memori[sz]e|forget)\b"
    r"|\b(?:save|store|keep|note|record|write|jot|log|add|put|pin|file|track)\s+(?:it|this|that|these|those|them|down|one|my|our|his|her|their"
    r"|the\s+fact|a\s+note|in\s+mind)\b"
    r"|\b(?:(?:to|into)\s+(?:my\s+|your\s+|the\s+)?|in\s+(?:my|your)\s+)(?:memory|memories|notes)\b|\bmemory\.md\b"
    r"|" + _CHANGE + r"|\bmake\s+a\s+note\b|\btake\s+note\b|\bfor\s+(?:future\s+)?reference\b|\bfrom\s+now\s+on\b", re.IGNORECASE)

#: The assistant's offer to keep something in memory, a question of its own: "Would you like me to update my memory with that?" Narrow on
#: purpose: a yes that is missed costs a repeat, and one that is wrong keeps what nobody asked for.
_OFFER = re.compile(
    r"(?:(?:(?:would|do)\s+you\s+)?(?:like|want)\s+me\s+to|(?:shall|should|can|may)\s+i)\s+(?:remember\b"
    r"|(?:save|store|keep|note|record|add|put|write)\b[^.!?]*\b(?:to|in|into)\s+(?:my\s+|your\s+)?memory\b" + _NOT_A_PART + r"|" + _CHANGE + r")[^.!?]*\?", re.IGNORECASE)
_OFFER_CHARS = 400
_QUOTES = re.compile(r"[>`\"\u201c\u201d]|(?<!\w)['\u2018]")
_AFFIRM = (r"(?:yes|yeah|yep|yup|sure|ok(?:ay)?|please|go\s+ahead|do\s+(?:it|that|so)|save\s+(?:it|that)|update\s+it|absolutely|definitely"
           r"|of\s+course|sounds\s+good)")
#: Courtesy is allowed beside a yes ("yes, thanks"), and is no yes by itself: "thanks" says the answer was read, not that it is to be saved.
_THANKS = r"(?:thanks|thank\s+you)"
_YES = re.compile(rf"\s*(?:{_THANKS}[\s,.!]+)*{_AFFIRM}(?:[\s,.!]+(?:{_AFFIRM}|{_THANKS}))*[\s.!]*", re.IGNORECASE)
#: Words that make an offer conditional or one of several, so a bare yes does not say which: "save this only if you say so, otherwise book the train?"
_EITHER = re.compile(r"\b(?:or|otherwise|instead|unless|if|whether|else|rather|alternatively)\b", re.IGNORECASE)
_SINGLE_OPEN, _SINGLE_CLOSE = re.compile(r"(?<!\w)['\u2018]"), re.compile(r"(?<=\w)['\u2019](?!\w)")

UNASKED = ("memory_write keeps what the owner asks to keep, and nothing they said in this turn asks that. Nothing was written. "
           "A fact they told in passing is filed from the chat overnight, so answer without saying anything was saved.")
BLOCK_EDIT = ("memory_edit_head changes one line, and this call names several lines or a heading. Tidying memory is the "
              "owner's tap: Tidy memory now, on the Memory page, merges repeats and retires what is out of date, and History "
              "undoes any change it makes. Tell them that plainly; nothing was changed.")


def tidy_asked(text: str) -> bool:
    """Do these words ask for memory to be tidied?"""
    return bool(_TIDY.search(text or ""))


def head_named(text: str) -> bool:
    """Do these words ask for something to be kept in MEMORY.md?"""
    return bool(_HEAD.search(text or ""))


def told(text: str) -> str:
    """What a turn is told before it runs about these words of the owner's, "" when they ask neither."""
    return "\n".join(said for asked, said in ((tidy_asked(text), TIDY_TOLD), (head_named(text), HEAD_TOLD)) if asked)


def block_edit(old_text: object, new_text: object, *, head: bool = True) -> bool:
    """Does a `memory_edit_head` call name more than one line: a line break, or a heading in the head?"""
    return any(isinstance(text, str) and ("\n" in text.strip() or (head and text.lstrip().startswith("#")))
               for text in (old_text, new_text))


def keep_asked(text: str) -> bool:
    """Do these words of the owner's ask for anything to be kept in memory?"""
    return bool(_KEEP.search(text or ""))


def said_yes(text: str) -> bool:
    """Are these words of the owner's a yes and nothing more?"""
    return bool(_YES.fullmatch(text or ""))


def _unclosed(text: str) -> bool:
    """Does `text` open a quote, a backtick or a code fence that it does not close, so that what comes next is inside it?"""
    bare = text.replace("```", "")
    return bool(text.count("```") % 2 or bare.count('"') % 2 or bare.count("`") % 2 or text.count("\u201c") > text.count("\u201d")
                or len(_SINGLE_OPEN.findall(text)) > len(_SINGLE_CLOSE.findall(text)))


def keep_offered(answer: str) -> bool:
    """Does this answer end by offering to keep something in memory? Its last sentence is the offer, in a last line that quotes nothing, after lines that leave no quote open,
    and it is a plain offer: not one that names another action or a condition beside the saving."""
    earlier, _, last = (answer or "").rstrip().rpartition("\n")
    offer = re.split(r"(?<=[.!?])\s", last)[-1]
    return (not _QUOTES.search(last) and not _unclosed(earlier) and len(offer) <= _OFFER_CHARS and not _EITHER.search(offer)
            and bool(_OFFER.fullmatch(offer.strip())))

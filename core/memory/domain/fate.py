"""What became of a struck claim, read from the reason its strike gives: `- ~~<claim>~~ superseded <day> (<why>)`. No disk, database or network.

ONLY A REPLACEMENT IS HISTORY. A claim the owner forgot (`forgotten by the owner`, `the owner asked to forget it`, the copy struck with the day line it came from: `struck in <day note>`)
never comes back, through a search with `history` or any other; a claim moved elsewhere is live there; a pin unpinned copies a claim that still stands. A reason this module does not
know is not history either: the safe failure is a past fact not shown, never a forgotten one shown. Each reason here is written by one writer (`core.memory.app.curate`,
`core.memory.app.claim_actions`, `core.memory.adapters.looptools`); a new writer's reason is added here or it stays out of history.
"""

from __future__ import annotations

import re

__all__ = ["SUPERSEDED", "GONE", "FORGOT", "FORGOT_IN_CHAT", "UNDONE", "WRONG", "STRUCK_IN", "REPEAT_PIN", "of", "forgot", "owner_word",
           "superseded_by", "superseded_parts", "superseded_reason", "change_of", "CORRECTED", "NEWER", "routine"]

#: A strike that replaced the claim with another: what a `Before` question and `memory_search(history=true)` may show, with its successor.
SUPERSEDED = "superseded"
#: Any other strike: forgotten, moved, unpinned, or a reason not known.
GONE = "gone"

#: What curation says of a line struck with the day-note line the owner forgot (`struck in <day note>`), and of a pin a pin above it repeats word for word.
STRUCK_IN = "struck in "
REPEAT_PIN = "the same words are pinned above"

#: Read first, and it wins over any replacement word the rest of the reason holds: `forgotten with the claim it was built on (<that claim's text>)` quotes a claim, which may say anything.
_FORGOTTEN = ("forgot", "forget", STRUCK_IN)
_REPLACED = ("superseded by", "replaced by", "merged by", "superseded during consolidation", "edited by the owner")


def of(why: str) -> str:
    """`SUPERSEDED` for a strike whose reason says the claim was replaced, else `GONE`."""
    said = " ".join((why or "").split()).casefold()
    if not said or any(word in said for word in _FORGOTTEN):
        return GONE
    return SUPERSEDED if said.startswith(_REPLACED) else GONE


#: The owner's own forget, the reason `claim_actions.ForgetClaim` writes. The digest's two acts add why: `forgotten by the owner: undone`, or `: wrong`; both start as a forget does, so `of` reads
#: them `GONE` and the Changes sentence says "You removed a fact" with no reader of its own, and `agreement._reason` sorts `wrong` where it always has.
FORGOT = "forgotten by the owner"
UNDONE, WRONG = "undone", "wrong"
#: The reason of a strike a chat's own "forget …" made (`core.chat`): the line under that answer quotes the strikes that carry it, and no other.
FORGOT_IN_CHAT = "the owner asked to forget it"

_OWNER_WORD = re.compile(rf"^{FORGOT}: (?P<word>{UNDONE}|{WRONG})$")
_SUPERSEDED_BY = re.compile(r"^superseded by \S+\.md, claim (?P<id>[0-9a-f]{16})(?:, chat (?P<chat>[0-9a-f]{8}))?(?:: (?P<why>corrected|newer))?$")
#: How a replacing claim was made: the owner's own words, or an extracted claim.
CORRECTED, NEWER = "corrected", "newer"
_CHAT_OF = re.compile(r"\b(?P<said>you, chat|extracted from conversation) (?P<chat>[0-9a-f]{8})\b")


def forgot(word: str = "") -> str:
    """The reason of a forget, with the owner's word for it when the digest gave one."""
    return f"{FORGOT}: {word}" if word else FORGOT


def owner_word(why: str) -> str:
    """`UNDONE` or `WRONG` for a reason the digest's acts wrote, else ''."""
    found = _OWNER_WORD.match(" ".join((why or "").split()))
    return found.group("word") if found else ""


def routine(why: str) -> bool:
    """Whether a curate strike is housekeeping that changes nothing memory knew: the owner's own forget followed through, or a repeated pin."""
    said = " ".join((why or "").split())
    return said.startswith(STRUCK_IN) or said == REPEAT_PIN


def superseded_reason(day_note: str, claim_id: str = "", chat: str = "", why: str = "") -> str:
    """What every writer of a replacement strikes with, the one place it is worded: the note, the claim so the digest can pair them, the chat it was said in and
    whether it `CORRECTED` the line or is a `NEWER` extracted claim, so a search can say when and where a fact changed."""
    if not claim_id:
        return f"superseded by {day_note}"
    return f"superseded by {day_note}, claim {claim_id}" + (f", chat {chat}" if chat else "") + (f": {why}" if chat and why else "")


def change_of(source: str) -> tuple[str, str]:
    """`(chat, how)` of the claim a line was replaced by, from its source: `("1a2b3c4d", CORRECTED)` for the owner's own words (`you, chat <id8>`), `NEWER` for an extracted
    claim (`extracted from conversation <id8>`), `("", "")` for any other."""
    found = _CHAT_OF.search(source or "")
    if found is None:
        return "", ""
    return found["chat"], CORRECTED if found["said"] == "you, chat" and (source or "").lstrip().startswith("[own]") else NEWER


def superseded_parts(why: str) -> tuple[str, str, str]:
    """`(claim id, chat, how)` a strike's reason names; each "" when it names none."""
    found = _SUPERSEDED_BY.match(" ".join((why or "").split()))
    return (found["id"], found["chat"] or "", found["why"] or "") if found else ("", "", "")


def superseded_by(why: str) -> str:
    """The id of the day claim a curate strike names as the one that replaced the line (`superseded by <day note>, claim <id>`), else ''."""
    return superseded_parts(why)[0]

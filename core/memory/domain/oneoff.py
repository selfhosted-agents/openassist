"""A one-off task for the assistant ("create a file called hello.txt") is not a fact about the owner: extraction drops it as it drops a question (`extract._decide`)."""

from __future__ import annotations

import re

from core.memory.domain.claimtext import _SENTENCES, _WS

__all__ = ["requested"]

#: What a sentence that is only a task for the assistant starts with, after its "please" and "can you": a verb of work done once ("create a file called hello.txt"). A verb that saves, remembers or sets a standing rule is not here.
_LEADS = (r"(?:(?:ok(?:ay)?|hey|hi|so|now|then|also|and|but|please|just|kindly|go\s+ahead\s+and"
          r"|(?:can|could|would|will)\s+you(?:\s+please)?|i(?:['\u2019]d|\s+would)?\s+(?:want|need|like)\s+you\s+to)\s*[,:]?\s+)*")
_TASKS = (r"create|make|write|generate|draw|run|execute|open|delete|remove|send|email|find|look\s+up|search|show|list|summari[sz]e|translate|fix|build"
          r"|install|download|upload|fetch|print|convert|rename|move|copy|compile|deploy|check|read|plot|calculate|compose|draft|book|order|schedule"
          r"|tell\s+me|give\s+me|explain")
#: The verb starts an order, not a statement: "Email is my preferred contact" names a thing, "Email me the report" asks.
_A_TASK = re.compile(rf"{_LEADS}(?:{_TASKS})\b(?!\s+(?:is|are|was|were|has|have|had)\b|['\u2019]s\b)", re.IGNORECASE)
#: A sentence that sets a rule for later, or says to save something, is a fact about the owner, not a task.
_NOT_ONE_OFF = re.compile(r"\b(?:always|never|from\s+now\s+on|going\s+forward|from\s+here\s+on|whenever|by\s+default|in\s+(?:the\s+)?future|henceforth|remember|keep\s+in\s+mind"
                          r"|(?:to|in|into)\s+(?:your\s+)?memory|(?:every|each)\s+(?:time|day|night|morning|evening|week|weekday|weekend|month|year|quarter|monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
                          r"|daily|nightly|weekly|monthly|yearly|annually|on\s+(?:mondays|tuesdays|wednesdays|thursdays|fridays|saturdays|sundays|weekdays|weekends))\b", re.IGNORECASE)
#: Where one sentence holds a task and a fact ("Create a file called hello.txt, and my cat is called Mimi"), each part is judged alone.
_PARTS = re.compile(r"\s*(?:[,;:]\s*(?:and|but|also|plus|while)?|\s(?:and|but)\s)\s*", re.IGNORECASE)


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
            if flat_quote not in flat.casefold():
                continue
            found = True
            if _NOT_ONE_OFF.search(flat):
                return False                                  # a rule for later anywhere in the sentence: kept
            part = next((p for p in _PARTS.split(flat) if flat_quote in p.casefold()), flat)   # the part that holds it, else the sentence
            if not _A_TASK.match(part):
                return False
    return found

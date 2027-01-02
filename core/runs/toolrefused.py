"""The reason a refused tool call gives, for the chat's "Refused" row and Activity's Refused reading (what makes a call refused is `core.outcome`).

The reason is the sentence the model was given, minus the lead that names the rule ("Denied by policy [no-secret-paths]: ..."): a rule's id is for the log, never for the
owner's eyes. The browser cuts it to its first clause.
"""

from __future__ import annotations

import re

__all__ = ["why", "WHY_CHARS"]

#: The most characters of a reason a row carries.
WHY_CHARS = 300

_LEAD = re.compile(r"^(?:Denied by policy|Refused|Not run)(?:\s*\[[^\]\n]*\])?\s*[:.]\s*")
_RULE_ID = re.compile(r"\s*\[[a-z][a-z0-9_.:-]*\]")


def why(says: str | None) -> str:
    """The reason a refused call was given, in the model's own words without the rule that said it, cut at `WHY_CHARS`; empty when there are none."""
    text = _RULE_ID.sub("", _LEAD.sub("", " ".join(str(says or "").split()), count=1))
    return text[:WHY_CHARS].strip()

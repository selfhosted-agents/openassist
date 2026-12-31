"""A tool the same refusal has met three times in one turn is not offered again in it, and the model is told to say what it could not do.

A model that is refused a call tends to send it again, unchanged, in the same words: one turn retried a refused call 22 times. `Refusals` counts the refusals of a turn by tool and
reason (the rule that said no); at `CAP` the tool is withdrawn: it leaves the tools the next request offers (`ContextOpsMixin._offered`), and a call to it anyway is refused here
without asking the gate (`DispatchMixin`), under a row of its own so the receipt shows it. A tool refused for another reason has a count of its own; a reviewer's challenges count as one reason whatever the arguments, since a model that changes a word each time is never "again unchanged". A reply's calls to a withdrawn tool are left out of the groups run side by side (`AgentLoop._run_task`). The count lives with the turn:
a resumed leg starts it again.
"""

from __future__ import annotations

__all__ = ["CAP", "Refusals", "said_at_cap", "still_withdrawn"]

#: How many times the same tool may be refused for the same reason in one turn before it is withdrawn.
CAP = 3


def said_at_cap(tool: str) -> str:
    """What the model reads after the refusal that reaches `CAP`: added to that refusal's own words."""
    return (f" {tool} has now been refused {CAP} times for this reason in this turn, so it is not offered again in it. Do not call it; "
            f"say in your answer what you could not do.")


def still_withdrawn(tool: str) -> str:
    """What a call to a withdrawn tool is told, and its row says: nothing ran, and the gate was not asked."""
    return (f"Not run: {tool} was refused {CAP} times for the same reason in this turn and is not offered again in it. Do not call it; "
            f"say in your answer what you could not do.")


class Refusals:
    """The refusals one turn has met, and the tools it will not offer again."""

    def __init__(self) -> None:
        self._seen: dict[tuple[str, str], int] = {}
        self._withdrawn: set[str] = set()

    def note(self, tool: str, reason: str) -> bool:
        """Count one refusal of `tool` for `reason`; True when it is the one that reaches `CAP`, the one that withdraws the tool."""
        key = (tool, reason)
        self._seen[key] = self._seen.get(key, 0) + 1
        if self._seen[key] == CAP:
            self._withdrawn.add(tool)
            return True
        return False

    def withdrawn(self, tool: str) -> bool:
        return tool in self._withdrawn

    def names(self) -> frozenset[str]:
        """The tools this turn no longer offers."""
        return frozenset(self._withdrawn)

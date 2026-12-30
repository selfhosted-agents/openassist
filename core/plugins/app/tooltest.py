"""`POST /plugins/{name}/tools/{tool}/test`: the owner runs one read of a plugin with typed arguments; no model, chat, memory or card.

The call takes a model read's path (`Reads.read`, the `space-watch` job, the sentinel's ticket, the broker's
bounds); there is no second way to a plugin. Kept: one activity line with the outcome word, never the arguments or
the answer.
"""

from __future__ import annotations

import contextlib
import time
from collections.abc import Callable
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, TYPE_CHECKING

from core.plugins.domain import tooltest
from core.plugins.ports import Changes, Reads, StoreError

if TYPE_CHECKING:
    from core.plugins.adapters.policystore import PolicyStore

__all__ = ["ON_BEHALF", "Tested", "TestRefused", "WORKED", "run"]

#: The outcome words: `Read.outcome`'s three, and `worked` for a read that answered.
WORKED, REFUSED, FAILED, TIMED_OUT = "worked", "refused", "failed", "timed_out"
#: What the sentinel's audit names a test's read by (`space-watch:plugin-test:<plugin>:<nonce>`).
ON_BEHALF = "plugin-test"
_SAID = MappingProxyType({WORKED: "worked", REFUSED: "refused by policy", FAILED: "the connector failed", TIMED_OUT: "timed out"})


class TestRefused(ValueError):  # noqa: N818
    """Nothing was run: `kind` is `missing` (no such plugin), `state` (the tool has no Test) or `invalid` (the arguments)."""

    __test__ = False

    def __init__(self, kind: str, code: str, sentence: str) -> None:
        super().__init__(sentence)
        self.kind, self.code = kind, code


@dataclass(frozen=True)
class Tested:
    __test__ = False

    #: `worked`, `refused`, `failed` or `timed_out`.
    outcome: str
    elapsed_ms: int
    #: The tool's answer when it worked: outside text, for the page that asked alone.
    data: dict[str, Any] | None
    #: Why there is no answer, when there is none.
    says: str = ""


def run(store: PolicyStore, reads: Reads, changes: Changes, name: str, tool: str, args: object,
        clock: Callable[[], float] = time.monotonic) -> Tested:
    """Check `tool` may be tested and `args` fit its form, then read it once. `TestRefused` before anything runs; after, every outcome is a `Tested`."""
    plugin = store.read(name)
    if plugin is None:
        raise TestRefused("missing", "no_such_plugin", f"No connector named {name} is installed whole.")
    if (why := tooltest.refusal(plugin, tool)) is not None:
        raise TestRefused("state", "not_testable", why)
    try:
        checked = tooltest.checked_args(tooltest.schema_of(plugin, tool), args)
    except ValueError as exc:
        raise TestRefused("invalid", "bad_args", str(exc)) from None
    began = clock()
    got = reads.read(name, tool, checked, on_behalf=f"{ON_BEHALF}:{name}")
    elapsed = max(0, round((clock() - began) * 1000))
    tested = (Tested(WORKED, elapsed, dict(got.data)) if got.data is not None
              else Tested(got.outcome if got.outcome in (REFUSED, TIMED_OUT) else FAILED, elapsed, None, got.says))
    with contextlib.suppress(StoreError):      # the read has run; a line that could not be kept does not turn its answer into an error
        changes.record(name, f"You tested {tool}: {_SAID[tested.outcome]}.")
    return tested

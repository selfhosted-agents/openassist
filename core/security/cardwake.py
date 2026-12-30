"""A card filed while the door's sweep sleeps. The sweep sleeps until the next deadline it knows (`approval_queue.next_expiry`), an hour at most,
so a card due sooner than that waits to be closed unless the filer says so here: `filed` after the row is committed, from any thread.
A process with no sweep (the CLI) has no listener, and `filed` does nothing there."""

from __future__ import annotations

import logging
from collections.abc import Callable

__all__ = ["filed", "subscribe", "unsubscribe"]

_log = logging.getLogger(__name__)
_listeners: set[Callable[[], None]] = set()


def subscribe(wake: Callable[[], None]) -> None:
    """Call `wake` whenever a card is filed. It runs on the filer's thread, so it must only hand the news on (`loop.call_soon_threadsafe`)."""
    _listeners.add(wake)


def unsubscribe(wake: Callable[[], None]) -> None:
    """Stop calling `wake`."""
    _listeners.discard(wake)


def filed() -> None:
    """A card was filed. NEVER RAISES: a wake that fails costs a late sweep, never a card."""
    for wake in tuple(_listeners):
        try:
            wake()
        except Exception:                                                   # noqa: BLE001
            _log.debug("the approvals sweep could not be woken", exc_info=True)

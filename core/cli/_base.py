"""The small things every command shares: the dotenv loader and the clock stamp."""

from __future__ import annotations

import asyncio
from datetime import datetime
from core import profile as profile_mod
from datetime import timezone





def load_dotenv(path=None) -> None:
    """The `.env` loader, which used to be implemented here.

    It moved to `core.util.dotenv` because `core/profile.py` needed the record of which keys
    a file had set and was reaching UP into this 3,900-line module to get it — one edge that
    put the whole command surface inside the package's dependency cycle. Asked of `profile`
    rather than of the leaf directly, because precedence is profile's subject and this file
    already has the widest fan-out in the package: one import, not two.
    """

    profile_mod.load_dotenv(path)


def await_sync(coro) -> int:

    return asyncio.run(coro)


def _stamp(ms: int | None) -> str:
    if not ms:
        return "-"

    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).astimezone().strftime("%a %d %b %H:%M")

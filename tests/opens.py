"""A meter for the files a block of code opens: `sys.addaudithook`'s `open` event, which every `open()`, `Path.read_*` and `os.open` raises.

Source files are left out (an import opens its `.py` or `.pyc` once per process, so a count that included them would depend on which tests ran
before), and so are descriptors that were not opened by name.
"""

from __future__ import annotations

import collections
import contextlib
import os
import sys
from collections.abc import Iterator
from pathlib import Path

_meters: list[collections.Counter] = []
_CODE = (".py", ".pyc", ".so", ".pth")


def _hook(event: str, args: tuple) -> None:
    if event != "open" or not _meters:
        return
    named = args[0]
    if not isinstance(named, (str, bytes, os.PathLike)):
        return
    name = os.fsdecode(named)
    if name.endswith(_CODE):
        return
    for meter in _meters:
        meter[name] += 1


sys.addaudithook(_hook)


@contextlib.contextmanager
def counting_opens() -> Iterator[collections.Counter]:
    """The files opened inside the block, by path, in every thread of this process."""
    meter: collections.Counter = collections.Counter()
    _meters.append(meter)
    try:
        yield meter
    finally:
        _meters.remove(meter)


def aged(root, seconds: float = 60.0) -> None:
    """Make every `.json` and `.lock` file under `root` look untouched for a while, as a config file is in a running instance: `jsonstate` reads
    a file younger than `RACY_NS` every time, so a test that wrote its setup a moment ago would otherwise count a state no instance lives in."""
    import time
    then = time.time_ns() - int(seconds * 1e9)
    for path in Path(root).rglob("*"):
        if path.is_file() and path.suffix in (".json", ".lock"):
            os.utime(path, ns=(then, then))


def assert_under(meter: collections.Counter, *, total: int, per_file: int) -> None:
    """At most `total` opens in all and `per_file` of any one config file (`.json`), or an `AssertionError` that lists the files by count."""
    worst = [f"{count:3d}  {path}" for path, count in meter.most_common(12)]
    assert sum(meter.values()) <= total, f"{sum(meter.values())} opens, over {total}:\n" + "\n".join(worst)
    again = sorted(f"{count:3d}  {path}" for path, count in meter.items() if path.endswith(".json") and count > per_file)
    assert not again, f"a config file was opened more than {per_file} times:\n" + "\n".join(again)
